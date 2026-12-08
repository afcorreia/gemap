# -*- coding: utf-8 -*-
"""Motor de leitura/escrita raster em blocos (tiling), amostragem leve e GeoTIFF otimizado."""
import math
import os
import numpy as np
from osgeo import gdal

try:
    from qgis.core import QgsProcessingException
except ImportError:
    QgsProcessingException = RuntimeError


_FLOAT_GDAL_TYPES = {
    getattr(gdal, "GDT_Float32", 6),
    getattr(gdal, "GDT_Float64", 7),
}


def iter_raster_windows(width, height, tile_size=1024, halo=0):
    """Gera janelas em blocos (tiling) com halo opcional para filtros de vizinhança.

    Retorna tuplas:
        (read_xoff, read_yoff, read_xsize, read_ysize,
         write_xoff, write_yoff, write_xsize, write_ysize,
         core_slice_y, core_slice_x)
    """
    w = max(1, int(width))
    h = max(1, int(height))
    ts = max(32, int(tile_size))
    pad = max(0, int(halo))

    for wy in range(0, h, ts):
        wysize = min(ts, h - wy)
        ry0 = max(0, wy - pad)
        ry1 = min(h, wy + wysize + pad)
        rysize = ry1 - ry0
        cs_y = slice(wy - ry0, (wy - ry0) + wysize)

        for wx in range(0, w, ts):
            wxsize = min(ts, w - wx)
            rx0 = max(0, wx - pad)
            rx1 = min(w, wx + wxsize + pad)
            rxsize = rx1 - rx0
            cs_x = slice(wx - rx0, (wx - rx0) + wxsize)
            yield (rx0, ry0, rxsize, rysize, wx, wy, wxsize, wysize, cs_y, cs_x)


def sample_raster_values(arr_or_band, max_samples=250000, nodata=None, valid_mask=None):
    """Extrai amostra representativa de pixels finitos em 1D sem duplicar matrizes multi-GB."""
    max_s = max(1024, int(max_samples))
    if isinstance(arr_or_band, np.ndarray):
        total = arr_or_band.size
        if total == 0:
            return np.empty(0, dtype=np.float32)
        if arr_or_band.ndim == 2 and total > max_s:
            step = max(1, int(math.sqrt(float(total) / float(max_s))))
            sub = arr_or_band[::step, ::step]
            sub_vm = valid_mask[::step, ::step] if (valid_mask is not None and valid_mask.shape == arr_or_band.shape) else None
        else:
            step = max(1, total // max_s)
            sub = arr_or_band.ravel()[::step]
            sub_vm = valid_mask.ravel()[::step] if valid_mask is not None else None

        mask = np.isfinite(sub)
        if nodata is not None:
            if isinstance(nodata, float) and math.isnan(nodata):
                mask &= ~np.isnan(sub)
            else:
                mask &= (sub != nodata)
        if sub_vm is not None:
            mask &= sub_vm.astype(bool)
        return np.asarray(sub[mask], dtype=np.float32)

    band = arr_or_band
    if band is None:
        return np.empty(0, dtype=np.float32)
    cols = int(band.XSize)
    rows = int(band.YSize)
    if cols <= 0 or rows <= 0:
        return np.empty(0, dtype=np.float32)
    scale = min(1.0, math.sqrt(float(max_s) / float(max(1, cols * rows))))
    buf_x = max(1, min(cols, int(round(cols * scale))))
    buf_y = max(1, min(rows, int(round(rows * scale))))
    raw = band.ReadAsArray(0, 0, cols, rows, buf_x, buf_y)
    if raw is None:
        return np.empty(0, dtype=np.float32)
    nd = nodata if nodata is not None else band.GetNoDataValue()
    mask = np.isfinite(raw)
    if nd is not None:
        if isinstance(nd, float) and math.isnan(nd):
            mask &= ~np.isnan(raw)
        else:
            mask &= ~np.isclose(raw.astype(np.float64), float(nd), rtol=0.0, atol=1e-7)
    return np.asarray(raw[mask], dtype=np.float32)


def get_geotiff_creation_options(cols, rows, gdal_dtype=gdal.GDT_Float32):
    """Monta opções profissionais de criação GeoTIFF (TILED, LZW, PREDICTOR e BIGTIFF)."""
    opts = ["COMPRESS=LZW", "BIGTIFF=IF_SAFER"]
    if int(cols) >= 32 and int(rows) >= 32:
        bx = 256 if int(cols) >= 256 else 64
        by = 256 if int(rows) >= 256 else 64
        opts.extend(["TILED=YES", f"BLOCKXSIZE={bx}", f"BLOCKYSIZE={by}"])
    predictor = 3 if int(gdal_dtype) in _FLOAT_GDAL_TYPES else 2
    opts.append(f"PREDICTOR={predictor}")
    return opts


def create_optimized_geotiff(
    path,
    cols,
    rows,
    bands=1,
    gdal_dtype=gdal.GDT_Float32,
    ref_ds=None,
    nodata=None,
):
    """Cria dataset GeoTIFF otimizado (TILED + PREDICTOR + BIGTIFF) validando falhas de E/S."""
    if os.path.dirname(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
    drv = gdal.GetDriverByName("GTiff")
    if drv is None:
        raise QgsProcessingException("Driver GDAL 'GTiff' indisponível.")
    opts = get_geotiff_creation_options(cols, rows, gdal_dtype)
    ds = drv.Create(str(path), int(cols), int(rows), int(bands), int(gdal_dtype), options=opts)
    if ds is None:
        raise QgsProcessingException(f"Falha ao criar arquivo GeoTIFF em: {path}")
    if ref_ds is not None:
        gt = ref_ds.GetGeoTransform()
        proj = ref_ds.GetProjection()
        if gt:
            ds.SetGeoTransform(gt)
        if proj:
            ds.SetProjection(proj)
    if nodata is not None:
        for b_idx in range(1, int(bands) + 1):
            ds.GetRasterBand(b_idx).SetNoDataValue(float(nodata))
    return ds


def build_overviews_if_large(path, min_dim=2048, resampling="AVERAGE"):
    """Gera pirâmides internas rápidas para ortomosaicos grandes (>= 2048 px)."""
    if not path or not os.path.isfile(path):
        return
    ds = None
    try:
        ds = gdal.Open(str(path), gdal.GA_Update)
        if ds is None:
            return
        if max(int(ds.RasterXSize), int(ds.RasterYSize)) >= int(min_dim):
            ds.BuildOverviews(str(resampling), [2, 4, 8])
    except Exception:
        pass
    finally:
        ds = None
