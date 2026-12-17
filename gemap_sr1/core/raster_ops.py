# -*- coding: utf-8 -*-
import datetime as _dt
import math
import os
import re as _re
import numpy as np
from osgeo import gdal, ogr, osr

from .band_stacker import (
    build_aligned_multiband_vrt,
    compute_roi_bounds_in_raster_crs,
    discover_bands_in_source,
    read_scl_valid_mask,
)
from .exporters import write_native_xlsx
from .qt_compat import (
    cleanup_temp_workspace,
    create_vector_writer,
    make_qgs_field,
    make_temp_workspace,
    set_interpolated_color_ramp,
)
from .tile_engine import (
    build_overviews_if_large,
    create_optimized_geotiff,
    get_geotiff_creation_options,
    sample_raster_values,
)

try:
    import processing
    from qgis.core import (
        QgsApplication as _QgsApp,
        QgsColorRampShader,
        QgsFeature,
        QgsFields,
        QgsGradientColorRamp,
        QgsGradientStop,
        QgsProcessingException,
        QgsRasterLayer,
        QgsRasterShader,
        QgsSingleBandPseudoColorRenderer,
    )
    from qgis.PyQt.QtGui import QColor
    HAS_QGIS_ENV = True
except ImportError:
    processing = None
    _QgsApp = None
    HAS_QGIS_ENV = False

    class QgsProcessingException(Exception):
        pass

try:
    from scipy.ndimage import (
        find_objects as sp_find_objects,
        label as sp_label,
        median_filter as sp_med,
    )
    HAS_SCIPY = True
except ImportError:
    sp_find_objects = None
    HAS_SCIPY = False


ALL_INDICES_LIST = [
    "NGRDI",
    "VARI",
    "GLI",
    "EXG",
    "EXGR",
    "BI",
    "NDVI",
    "GNDVI",
    "NDRE",
    "OSAVI",
    "SAVI",
    "MSAVI",
    "CIRE",
]

# Configuração agronômica efetiva por perfil de cultura (1..6)
AGRONOMIC_PROFILES = {
    1: {
        "name": "Soja / Feijão: Estádios Iniciais (V2–V5)",
        "rgb_indices": ["EXGR", "GLI"],
        "ms_indices": ["OSAVI", "GNDVI"],
        "remove_soil": True,
        "rgb_mask": "EXGR",
        "ms_mask": "OSAVI",
        "filter_mode": 0,
        "median_kernel": 3,
        "sieve_pixels": 25,
    },
    2: {
        "name": "Soja / Feijão: Dossel Fechado (R1–R5)",
        "rgb_indices": ["VARI", "NGRDI", "EXGR"],
        "ms_indices": ["NDVI", "GNDVI", "NDRE"],
        "remove_soil": False,
        "rgb_mask": "EXGR",
        "ms_mask": "OSAVI",
        "filter_mode": 0,
        "median_kernel": 3,
        "sieve_pixels": 25,
    },
    3: {
        "name": "Milho / Sorgo: Vigor e Nitrogênio (V4–VT)",
        "rgb_indices": ["GLI", "EXGR", "VARI"],
        "ms_indices": ["NDRE", "CIRE", "GNDVI", "OSAVI"],
        "remove_soil": True,
        "rgb_mask": "EXGR",
        "ms_mask": "OSAVI",
        "filter_mode": 0,
        "median_kernel": 3,
        "sieve_pixels": 25,
    },
    4: {
        "name": "Trigo / Aveia / Cevada / Cana-de-Açúcar",
        "rgb_indices": ["EXGR", "NGRDI", "VARI"],
        "ms_indices": ["NDVI", "OSAVI", "NDRE"],
        "remove_soil": False,
        "rgb_mask": "EXGR",
        "ms_mask": "OSAVI",
        "filter_mode": 0,
        "median_kernel": 3,
        "sieve_pixels": 25,
    },
    5: {
        "name": "Satélite Sentinel-2",
        "sensor_override": 2,
        "rgb_indices": ["EXGR", "NGRDI"],
        "ms_indices": ["OSAVI", "NDVI", "GNDVI", "NDRE"],
        "remove_soil": False,
        "rgb_mask": "EXGR",
        "ms_mask": "OSAVI",
        "filter_mode": 3,
        "median_kernel": 3,
        "sieve_pixels": 2,
    },
    6: {
        "name": "Mandioca: Brotação, Falhas e Dossel",
        "rgb_indices": ["EXGR", "GLI", "EXG"],
        "ms_indices": ["OSAVI", "SAVI", "NDVI"],
        "remove_soil": True,
        "rgb_mask": "EXGR",
        "ms_mask": "OSAVI",
        "filter_mode": 0,
        "median_kernel": 3,
        "sieve_pixels": 15,
    },
}


def resolve_agronomic_profile_defaults(profile_code, sensor_preset):
    """Retorna dicionário de configuração agronômica para o perfil e sensor informados."""
    cfg = AGRONOMIC_PROFILES.get(int(profile_code))
    eff_sensor = int(cfg["sensor_override"]) if (cfg and "sensor_override" in cfg) else int(sensor_preset)
    is_ms = eff_sensor in (1, 2, 3)

    if not cfg:
        return {
            "sensor_preset": eff_sensor,
            "indices": ["OSAVI"] if is_ms else ["EXGR"],
            "remove_soil": not is_ms,
            "mask_index_name": "OSAVI" if is_ms else "EXGR",
            "filter_mode": 3 if eff_sensor == 2 else 0,
            "median_kernel": 3,
            "sieve_pixels": 2 if eff_sensor == 2 else 25,
        }

    mask_nm = cfg["ms_mask"] if is_ms else cfg["rgb_mask"]
    return {
        "sensor_preset": eff_sensor,
        "indices": list(cfg["ms_indices"] if is_ms else cfg["rgb_indices"]),
        "remove_soil": bool(cfg["remove_soil"]),
        "mask_index_name": mask_nm,
        "filter_mode": 3 if eff_sensor == 2 else int(cfg["filter_mode"]),
        "median_kernel": int(cfg["median_kernel"]),
        "sieve_pixels": 2 if eff_sensor == 2 else int(cfg["sieve_pixels"]),
    }


def normalize_img_date_ddmmaa(raw_str=None):
    """Normaliza data para o padrão DDMMAA (6 dígitos). Se vazia, usa a data atual."""
    if raw_str:
        s = str(raw_str).strip()
        # 1. ISO explícito YYYY-MM-DD ou YYYY/MM/DD (prioritário sobre DDMM para evitar ambiguidade em anos 2001..2031)
        m_iso = _re.match(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?:[T\s].*)?$", s)
        if m_iso:
            y, m, d = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
            if 1900 <= y <= 2199 and 1 <= m <= 12 and 1 <= d <= 31:
                return f"{d:02d}{m:02d}{y % 100:02d}"
        # 2. DMY explícito DD/MM/AA ou DD/MM/AAAA (ou com hífen)
        m_dmy = _re.match(r"^(\d{1,2})[/-](\d{1,2})[/-](\d{2}|\d{4})$", s)
        if m_dmy:
            d, m = int(m_dmy.group(1)), int(m_dmy.group(2))
            y_raw = m_dmy.group(3)
            if 1 <= d <= 31 and 1 <= m <= 12:
                yy = int(y_raw[-2:])
                return f"{d:02d}{m:02d}{yy:02d}"
        # 3. Somente dígitos (6 ou 8 dígitos)
        digits = "".join(ch for ch in s if ch.isdigit())
        if len(digits) == 6:
            return digits
        if len(digits) == 8:
            y_first = int(digits[:4])
            if 1900 <= y_first <= 2199 and 1 <= int(digits[4:6]) <= 12 and 1 <= int(digits[6:8]) <= 31:
                return digits[6:8] + digits[4:6] + digits[2:4]
            if 1 <= int(digits[:2]) <= 31 and 1 <= int(digits[2:4]) <= 12 and 1900 <= int(digits[4:8]) <= 2199:
                return digits[:4] + digits[6:8]
    return _dt.date.today().strftime("%d%m%y")


def _expand_two_digit_year(yy):
    yi = int(yy)
    return (2000 + yi) if yi <= 79 else (1900 + yi)


def format_date_ddmmaaaa(raw_str=""):
    """Converte data (DDMMAA, DD/MM/AA, DDMMAAAA, YYYY-MM-DD ou ISO) para exibição DD/MM/AAAA."""
    s = str(raw_str or "").strip()
    if not s:
        return ""

    # 1. ISO (YYYY-MM-DD ou YYYY/MM/DD, com ou sem sufixo de hora)
    m_iso = _re.match(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?:[T\s].*)?$", s)
    if m_iso:
        y, m, d = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        if 1900 <= y <= 2199 and 1 <= m <= 12 and 1 <= d <= 31:
            return f"{d:02d}/{m:02d}/{y:04d}"

    # 2. Barra ou hífen DD/MM/AA ou DD/MM/AAAA
    m_dmy = _re.match(r"^(\d{1,2})[/-](\d{1,2})[/-](\d{2}|\d{4})$", s)
    if m_dmy:
        d, m = int(m_dmy.group(1)), int(m_dmy.group(2))
        y_raw = m_dmy.group(3)
        y = int(y_raw) if len(y_raw) == 4 else _expand_two_digit_year(y_raw)
        if 1900 <= y <= 2199 and 1 <= m <= 12 and 1 <= d <= 31:
            return f"{d:02d}/{m:02d}/{y:04d}"

    # 3. Somente dígitos puros (6 ou 8 dígitos)
    if _re.fullmatch(r"\d{6}|\d{8}", s):
        if len(s) == 6:
            d, m, y = int(s[0:2]), int(s[2:4]), _expand_two_digit_year(s[4:6])
            if 1 <= m <= 12 and 1 <= d <= 31:
                return f"{d:02d}/{m:02d}/{y:04d}"
        else:
            y_first = int(s[0:4])
            if 1900 <= y_first <= 2199 and 1 <= int(s[4:6]) <= 12 and 1 <= int(s[6:8]) <= 31:
                return f"{int(s[6:8]):02d}/{int(s[4:6]):02d}/{y_first:04d}"
            d_first, m_first, y_last = int(s[0:2]), int(s[2:4]), int(s[4:8])
            if 1900 <= y_last <= 2199 and 1 <= m_first <= 12 and 1 <= d_first <= 31:
                return f"{d_first:02d}/{m_first:02d}/{y_last:04d}"

    return s


def format_date_display_pt(raw_str=""):
    """Formata data simples ou intervalo de série temporal para exibição PT-BR (DD/MM/AAAA ou DD/MM/AAAA a DD/MM/AAAA)."""
    s = str(raw_str or "").strip()
    if not s:
        return ""

    # Intervalo DDMMAA_a_DDMMAA ou 'DD/MM/AA a DD/MM/AA'
    m_span = _re.match(
        r"^(\d{6}|\d{8}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2})"
        r"(?:_a_|\s+a\s+)"
        r"(\d{6}|\d{8}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2})$",
        s,
        flags=_re.IGNORECASE,
    )
    if m_span:
        return f"{format_date_ddmmaaaa(m_span.group(1))} a {format_date_ddmmaaaa(m_span.group(2))}"

    # Comparação de passos 'DD/MM/AA -> DD/MM/AA' ou com seta unicode
    m_arrow = _re.match(
        r"^(\d{6}|\d{8}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2})"
        r"\s*(->|→)\s*"
        r"(\d{6}|\d{8}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2})$",
        s,
    )
    if m_arrow:
        return f"{format_date_ddmmaaaa(m_arrow.group(1))} {m_arrow.group(2)} {format_date_ddmmaaaa(m_arrow.group(3))}"

    return format_date_ddmmaaaa(s)


def format_iso_datetime_pt(iso_str=""):
    """Converte timestamp ISO (YYYY-MM-DDTHH:MM:SS) para formato brasileiro DD/MM/AAAA HH:MM:SS."""
    s = str(iso_str or "").strip()
    if not s:
        return ""
    m = _re.match(r"^(\d{4})-(\d{2})-(\d{2})(?:[T\s](\d{2}:\d{2}(?::\d{2})?))?", s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1900 <= y <= 2199 and 1 <= mo <= 12 and 1 <= d <= 31:
            dt_pt = f"{d:02d}/{mo:02d}/{y:04d}"
            tm = m.group(4)
            return f"{dt_pt} {tm}" if tm else dt_pt
    return format_date_display_pt(s)


def _gdal_open_safe(path):
    """Abre dataset GDAL de forma compatível com GDAL 3.x (retorna None) e GDAL 4.x (UseExceptions)."""
    try:
        return gdal.Open(path)
    except Exception:
        return None


def clip_raster_by_mask_safe(raster_input, mask_gpkg, out_tif, context, feedback):
    """Recorta raster por máscara usando gdal:cliprasterbymasklayer com fallback via gdal.Warp."""
    safe_remove_file(out_tif)
    alg = _QgsApp.processingRegistry().algorithmById("gdal:cliprasterbymasklayer") if _QgsApp else None
    if alg is not None and processing is not None:
        clip_res = processing.run(
            "gdal:cliprasterbymasklayer",
            {
                "INPUT": raster_input,
                "MASK": mask_gpkg,
                "NODATA": None,
                "ALPHA_BAND": True,
                "CROP_TO_CUTLINE": True,
                "KEEP_RESOLUTION": True,
                "OUTPUT": out_tif,
            },
            context=context,
            feedback=feedback,
        )
        return clip_res["OUTPUT"]

    if feedback:
        feedback.pushWarning(
            "Algoritmo 'gdal:cliprasterbymasklayer' indisponível no Processing; usando recorte direto via GDAL Warp."
        )
    if HAS_QGIS_ENV and isinstance(raster_input, QgsRasterLayer):
        src_uri = raster_input.dataProvider().dataSourceUri().split("|")[0]
    else:
        src_uri = str(raster_input).split("|")[0]

    src_ds = _gdal_open_safe(src_uri)
    if src_ds is None:
        raise QgsProcessingException("Não foi possível abrir o raster de origem para recorte.")
    px_w = abs(src_ds.GetGeoTransform()[1]) if src_ds.GetGeoTransform() else None
    px_h = abs(src_ds.GetGeoTransform()[5]) if src_ds.GetGeoTransform() else None
    src_ds = None

    warp_kwargs = {
        "format": "GTiff",
        "cutlineDSName": mask_gpkg,
        "cropToCutline": True,
        "dstAlpha": True,
        "creationOptions": ["COMPRESS=LZW", "TILED=YES", "BIGTIFF=IF_SAFER"],
    }
    if px_w and px_h:
        warp_kwargs["xRes"] = px_w
        warp_kwargs["yRes"] = px_h

    w_ds = gdal.Warp(out_tif, src_uri, **warp_kwargs)
    if w_ds is None:
        raise QgsProcessingException("Falha no recorte via GDAL Warp.")
    w_ds.FlushCache()
    w_ds = None
    return out_tif


def safe_remove_file(path):
    if not path or not os.path.exists(path):
        return
    try:
        drv = ogr.GetDriverByName("GPKG")
        if drv and path.lower().endswith(".gpkg"):
            drv.DeleteDataSource(path)
    except Exception:
        pass
    if os.path.exists(path):
        try:
            os.remove(path)
        except Exception:
            pass


def apply_raster_qml_style(rlayer, vmin, vmax, invert=False, trigger_repaint=True):
    """Aplica rampa RdYlGn (ou RdYlGn invertida para Termal/CWSI) em camada raster."""
    if not HAS_QGIS_ENV or not rlayer or not rlayer.isValid():
        return
    lo, hi = float(vmin), float(vmax)
    if abs(hi - lo) < 1e-6:
        hi = lo + 1.0

    sh = QgsRasterShader()
    rmp = QgsColorRampShader()
    set_interpolated_color_ramp(rmp)

    palette_hex = ["#d7191c", "#fdae61", "#ffffc0", "#a6d96a", "#1a9641"]
    if invert:
        palette_hex = list(reversed(palette_hex))

    stops_cfg = list(zip((0.00, 0.25, 0.50, 0.75, 1.00), palette_hex))
    items = [
        QgsColorRampShader.ColorRampItem(lo + frac * (hi - lo), QColor(hex_c), f"{lo + frac * (hi - lo):.3f}")
        for frac, hex_c in stops_cfg
    ]
    rmp.setColorRampItemList(items)

    grad_stops = [
        QgsGradientStop(0.25, QColor(palette_hex[1])),
        QgsGradientStop(0.50, QColor(palette_hex[2])),
        QgsGradientStop(0.75, QColor(palette_hex[3])),
    ]
    rmp.setSourceColorRamp(
        QgsGradientColorRamp(QColor(palette_hex[0]), QColor(palette_hex[4]), False, grad_stops)
    )
    try:
        rmp.setLabelPrecision(3)
        leg_cfg = rmp.legendSettings()
        if leg_cfg is not None and leg_cfg.numericFormat() is not None:
            nf = leg_cfg.numericFormat().clone()
            nf.setNumberDecimalPlaces(3)
            leg_cfg.setNumericFormat(nf)
            rmp.setLegendSettings(leg_cfg)
    except Exception:
        pass
    sh.setRasterShaderFunction(rmp)

    rnd = QgsSingleBandPseudoColorRenderer(rlayer.dataProvider(), 1, sh)
    rnd.setClassificationMin(lo)
    rnd.setClassificationMax(hi)
    rlayer.setRenderer(rnd)
    if trigger_repaint:
        rlayer.triggerRepaint()


def save_rdylgn_qml(tif_path, vmin, vmax, invert=False):
    if not HAS_QGIS_ENV:
        return
    rl = QgsRasterLayer(tif_path, "r_tmp")
    if not rl.isValid():
        return
    apply_raster_qml_style(rl, vmin, vmax, invert=invert, trigger_repaint=False)
    qml = os.path.splitext(tif_path)[0] + ".qml"
    rl.saveNamedStyle(qml)


def compute_pixel_area_m2(ref_ds):
    """Calcula a área real de 1 pixel em m², convertendo graus para metros em SRC geográfico (WGS84/SIRGAS)."""
    if ref_ds is None:
        return 0.0009
    gt = ref_ds.GetGeoTransform()
    if not gt:
        return 0.0009
    # Suporta rasters com ou sem rotação (gt[2]/gt[4])
    px_x = math.hypot(float(gt[1]), float(gt[2]))
    px_y = math.hypot(float(gt[4]), float(gt[5]))
    if px_x <= 0.0 or px_y <= 0.0:
        return 0.0009

    wkt = ref_ds.GetProjection() or ""
    if wkt.strip():
        try:
            srs = osr.SpatialReference()
            srs.ImportFromWkt(wkt)
            if srs.IsGeographic():
                cols = max(1, int(ref_ds.RasterXSize))
                rows = max(1, int(ref_ds.RasterYSize))
                lat_c = float(gt[3]) + 0.5 * rows * float(gt[5]) + 0.5 * cols * float(gt[4])
                lat_rad = math.radians(max(-89.5, min(89.5, lat_c)))
                # Aproximação elipsoidal WGS84/GRS80 precisa para metros/grau
                m_per_deg_lat = (
                    111132.92
                    - 559.82 * math.cos(2.0 * lat_rad)
                    + 1.175 * math.cos(4.0 * lat_rad)
                )
                m_per_deg_lon = (
                    111412.84 * math.cos(lat_rad)
                    - 93.5 * math.cos(3.0 * lat_rad)
                )
                return max(1e-10, (px_x * max(1.0, m_per_deg_lon)) * (px_y * max(1.0, m_per_deg_lat)))
        except Exception:
            pass
    return max(1e-10, px_x * px_y)


def convert_thermal_array_to_celsius(raw_arr, conv_mode=0, scale_factor=1.0, offset_value=0.0, clamp_physical=True):
    """Converte matriz termal bruta (Celsius, Centikelvin DJI, Decikelvin ou Linear) para °C (float32)."""
    arr = np.asarray(raw_arr, dtype=np.float32)
    cm = int(conv_mode)
    if cm == 1:
        tc = (arr / np.float32(100.0)) - np.float32(273.15)
    elif cm == 2:
        tc = (arr / np.float32(10.0)) - np.float32(273.15)
    elif cm == 3:
        tc = arr * np.float32(scale_factor) + np.float32(offset_value)
    else:
        tc = arr.copy()
    if clamp_physical:
        tc = np.where((tc < np.float32(-40.0)) | (tc > np.float32(120.0)), np.nan, tc).astype(np.float32)
    return tc


def otsu_thr(arr):
    v = sample_raster_values(arr, max_samples=250000)
    if v.size == 0:
        return 0.0
    p1, p99 = np.percentile(v, [1, 99])
    v = np.clip(v, p1, p99)
    h, ed = np.histogram(v, bins=256)
    ct = (ed[:-1] + ed[1:]) / 2.0
    w1 = np.cumsum(h)
    w2 = np.cumsum(h[::-1])[::-1]
    m1 = np.cumsum(h * ct) / np.where(w1 > 0, w1, 1)
    m2 = (np.cumsum((h * ct)[::-1]) / np.where(w2 > 0, w2, 1))[::-1]
    v12 = w1[:-1] * w2[1:] * (m1[:-1] - m2[1:]) ** 2
    return float(ct[np.argmax(v12)])


def med_flt(arr, k=3):
    if k <= 1:
        return arr
    if k % 2 == 0:
        k += 1
    nans = ~np.isfinite(arr)
    if np.all(nans):
        return arr
    fld = np.where(nans, float(np.nanmedian(arr)), arr)
    if HAS_SCIPY:
        out = sp_med(fld, size=k, mode="nearest")
    else:
        p = k // 2
        pad = np.pad(fld, p, mode="edge")
        H, W = arr.shape
        vws = [pad[r:r + H, c:c + W] for r in range(k) for c in range(k)]
        out = np.median(np.stack(vws, 0), 0)
    return np.where(nans, np.nan, out).astype(np.float32)


def calc_idx(name, R, G, B, NIR=None, RE=None):
    e = 1e-7
    idx = name.upper().strip()
    with np.errstate(divide="ignore", invalid="ignore"):
        if idx == "NGRDI":
            if G is None or R is None:
                raise QgsProcessingException("NGRDI requer bandas R e G.")
            return (G - R) / (G + R + e)
        if idx == "VARI":
            if G is None or R is None or B is None:
                raise QgsProcessingException("VARI requer bandas R, G e B.")
            return (G - R) / (G + R - B + e)
        if idx == "GLI":
            if G is None or R is None or B is None:
                raise QgsProcessingException("GLI requer bandas R, G e B.")
            return (2.0 * G - R - B) / (2.0 * G + R + B + e)
        if idx == "EXG":
            if G is None or R is None or B is None:
                raise QgsProcessingException("EXG requer bandas R, G e B.")
            return (2.0 * G - R - B) / (R + G + B + e)
        if idx == "EXGR":
            if G is None or R is None or B is None:
                raise QgsProcessingException("EXGR requer bandas R, G e B.")
            s = R + G + B + e
            exg = (2.0 * G - R - B) / s
            exr = (1.4 * R - G) / s
            return exg - exr
        if idx == "BI":
            if G is None or R is None or B is None:
                raise QgsProcessingException("BI requer bandas R, G e B.")
            return np.sqrt((R ** 2 + G ** 2 + B ** 2) / 3.0)
        if idx == "NDVI":
            if NIR is None or R is None:
                raise QgsProcessingException("NDVI requer bandas R e NIR.")
            return (NIR - R) / (NIR + R + e)
        if idx == "GNDVI":
            if NIR is None or G is None:
                raise QgsProcessingException("GNDVI requer bandas G e NIR.")
            return (NIR - G) / (NIR + G + e)
        if idx == "NDRE":
            if NIR is None or RE is None:
                raise QgsProcessingException("NDRE requer bandas NIR e RedEdge.")
            return (NIR - RE) / (NIR + RE + e)
        if idx == "CIRE":
            if NIR is None or RE is None:
                raise QgsProcessingException("CIRE requer bandas NIR e RedEdge.")
            return (NIR / (RE + e)) - 1.0
        if idx == "OSAVI":
            if NIR is None or R is None:
                raise QgsProcessingException("OSAVI requer bandas R e NIR.")
            return (1.16 * (NIR - R)) / (NIR + R + 0.16 + e)
        if idx == "SAVI":
            if NIR is None or R is None:
                raise QgsProcessingException("SAVI requer bandas R e NIR.")
            return ((NIR - R) / (NIR + R + 0.5 + e)) * 1.5
        if idx == "MSAVI":
            if NIR is None or R is None:
                raise QgsProcessingException("MSAVI requer bandas R e NIR.")
            t = np.maximum(0.0, (2.0 * NIR + 1.0) ** 2 - 8.0 * (NIR - R))
            return (2.0 * NIR + 1.0 - np.sqrt(t)) / 2.0
        raise QgsProcessingException(f"Índice inválido: {idx}")


_INT_GDAL_TYPES = (
    gdal.GDT_Byte,
    gdal.GDT_UInt16,
    gdal.GDT_Int16,
    gdal.GDT_UInt32,
    gdal.GDT_Int32,
)


def normalize_raw_bands(
    raw_bands,
    band_dtypes,
    sensor_preset=0,
    has_alpha_mask=False,
    boa_offset=0.0,
    boa_offset_mode=0,
):
    """Normaliza bandas de forma consistente em nível de sensor (fator único entre bandas),
    suportando compensação BOA_ADD_OFFSET (-1000 DN) para Sentinel-2 PB 04.00+."""
    present_keys = [k for k, arr in raw_bands.items() if arr is not None]
    if not present_keys:
        return dict(raw_bands), 1.0

    out = {k: (arr.astype(np.float32, copy=False) if arr is not None else None) for k, arr in raw_bands.items()}

    # Quando não há banda alfa, mascara apenas pixels onde TODAS as bandas carregadas valem simultaneamente 0 (borda do ortomosaico)
    if not has_alpha_mask:
        all_zero = np.ones(out[present_keys[0]].shape, dtype=bool)
        for k in present_keys:
            all_zero &= (out[k] == 0.0)
        if np.any(all_zero):
            for k in present_keys:
                out[k] = np.where(all_zero, np.nan, out[k])

    int_keys = [k for k in present_keys if band_dtypes.get(k) in _INT_GDAL_TYPES]
    if not int_keys:
        return out, 1.0

    max_vals = []
    p999_vals = []
    pos_p05_vals = []
    for k in int_keys:
        finite_v = sample_raster_values(out[k], max_samples=250000)
        if finite_v.size > 0:
            max_vals.append(float(np.max(finite_v)))
            p999_vals.append(float(np.percentile(finite_v, 99.9)))
            pos_v = finite_v[finite_v > 0.0]
            if pos_v.size > 0:
                pos_p05_vals.append(float(np.percentile(pos_v, 0.5)))

    if not max_vals:
        return out, 1.0

    global_max = max(max_vals)
    global_p999 = max(p999_vals)
    all_byte = all(band_dtypes.get(k) == gdal.GDT_Byte for k in int_keys)
    all_u16 = all(band_dtypes.get(k) == gdal.GDT_UInt16 for k in int_keys)

    # Resolve offset radiométrico BOA Sentinel-2 (-1000 DN em Processing Baseline 04.00+)
    # Nunca aplica offset BOA em sensores de drone (sensor_preset != 2), exceto se forçado explicitamente (boa_offset_mode == 1)
    eff_boa = 0.0
    if int(boa_offset_mode) == 1 and not all_byte:
        eff_boa = -1000.0
    elif int(boa_offset_mode) == 2:
        eff_boa = 0.0
    elif int(sensor_preset) == 2 and not all_byte:
        if float(boa_offset) != 0.0:
            eff_boa = float(boa_offset)
        elif all_u16 and pos_p05_vals:
            min_p05 = min(pos_p05_vals)
            if 850.0 <= min_p05 <= 2500.0 and global_max > 1200.0:
                eff_boa = -1000.0

    if eff_boa < 0.0:
        for k in int_keys:
            # No Sentinel-2 UInt16, DN == 0 é NoData de borda; mascara ANTES de aplicar -1000
            a_k = np.where(out[k] == 0.0, np.nan, out[k])
            # Limita piso pós-offset em 1.0 DN (0.0001 de reflectância) evitando divisão por zero (NIR + R ≈ 0)
            out[k] = np.where(np.isfinite(a_k), np.maximum(1.0, a_k + eff_boa), np.nan)

    if int(sensor_preset) == 2:
        if all_byte and global_max <= 255.0 and global_max > 1.5:
            shared_scale = 255.0
        elif global_max > 1.5:
            shared_scale = 10000.0
        else:
            shared_scale = 1.0
    elif all_byte:
        shared_scale = 255.0 if global_max > 1.5 else 1.0
    elif global_p999 > 10500.0 or global_max > 15000.0:
        shared_scale = 65535.0
    elif global_max > 255.0:
        shared_scale = 10000.0
    elif global_max > 1.5:
        shared_scale = 255.0
    else:
        shared_scale = 1.0

    if shared_scale > 1.0:
        for k in int_keys:
            out[k] = out[k] / shared_scale

    return out, shared_scale


def resolve_sensor_band_mapping(pr, in_r=-1, in_g=-1, in_b=-1, in_nir=-1, in_re=-1):
    preset_map = {
        0: (1, 2, 3, 0, 0),
        1: (1, 2, 0, 3, 4),
        2: (4, 3, 2, 8, 9),
        3: (3, 2, 1, 7, 5),
        4: (1, 2, 3, 0, 0),
    }
    def_r, def_g, def_b, def_nir, def_re = preset_map.get(int(pr), (1, 2, 3, 0, 0))
    return (
        in_r if in_r >= 0 else def_r,
        in_g if in_g >= 0 else def_g,
        in_b if in_b >= 0 else def_b,
        in_nir if in_nir >= 0 else def_nir,
        in_re if in_re >= 0 else def_re,
    )


def prepare_clipped_raster_and_bands(
    rl,
    sl,
    pr,
    in_r,
    in_g,
    in_b,
    in_nir,
    in_re,
    out_dir,
    context,
    feedback,
    bands_source_path=None,
    boa_offset_mode=0,
    apply_scl_mask=True,
):
    br, bg, bb, bnir, bre = resolve_sensor_band_mapping(pr, in_r, in_g, in_b, in_nir, in_re)

    tmp_ws = make_temp_workspace("gemap_sr1_clip_")
    ctmp = os.path.join(tmp_ws, "clip.tif")
    tmp_mask_gpkg = os.path.join(tmp_ws, "mask.gpkg")
    ds = None
    scl_vrt_path = None
    boa_xml_offset = 0.0
    eff_pr = int(pr)

    try:
        if bands_source_path and str(bands_source_path).strip():
            discovered = discover_bands_in_source(bands_source_path)
            if discovered.get("is_sentinel2"):
                eff_pr = 2
            if discovered.get("boa_offset_xml") is not None:
                boa_xml_offset = float(discovered["boa_offset_xml"])

            roi_bounds_ref = None
            if sl is not None and sl.isValid() and sl.featureCount() > 0:
                ref_p = next((p for p in discovered["bands"].values() if p), None)
                d_ref = _gdal_open_safe(ref_p) if ref_p else None
                if d_ref is not None:
                    ref_wkt = d_ref.GetProjection()
                    d_ref = None
                    ext_s = sl.extent()
                    v_bbox = (ext_s.xMinimum(), ext_s.yMinimum(), ext_s.xMaximum(), ext_s.yMaximum())
                    v_wkt = sl.crs().toWkt() if sl.crs().isValid() else ""
                    roi_bounds_ref = compute_roi_bounds_in_raster_crs(v_bbox, v_wkt, ref_wkt, margin_m=30.0)

            vrt_path, slot_map, scl_vrt_path = build_aligned_multiband_vrt(
                discovered, tmp_ws, roi_bounds_ref=roi_bounds_ref
            )
            br = slot_map.get("R", 0)
            bg = slot_map.get("G", 0)
            bb = slot_map.get("B", 0)
            bnir = slot_map.get("NIR", 0)
            bre = slot_map.get("RE", 0)
            src_input = vrt_path
            src_path = vrt_path
            if feedback:
                found_str = ", ".join(f"{k}=B{v}" for k, v in slot_map.items() if v > 0)
                feedback.pushInfo(f"Stack virtual GDAL VRT construído: {found_str}.")
        else:
            if rl is None or not rl.isValid():
                raise QgsProcessingException("Selecione um raster multibanda ou informe uma pasta/ZIP de bandas.")
            src_input = rl
            src_path = rl.dataProvider().dataSourceUri().split("|")[0]

        orig_ds = _gdal_open_safe(src_path)
        orig_bcount = orig_ds.RasterCount if orig_ds else 0
        orig_ds = None

        w_path = src_path
        clipped_with_alpha = False

        if sl:
            if sl.featureCount() == 0:
                raise QgsProcessingException("A camada de parcelas informada está vazia.")
            processing.run(
                "native:savefeatures",
                {"INPUT": sl, "OUTPUT": tmp_mask_gpkg},
                context=context,
                feedback=feedback,
            )
            w_path = clip_raster_by_mask_safe(src_input, tmp_mask_gpkg, ctmp, context, feedback)
            clipped_with_alpha = True

        ds = _gdal_open_safe(w_path)
        if ds is None:
            raise QgsProcessingException("Não foi possível abrir o raster de trabalho.")
        total_bands = ds.RasterCount

        # Detecção robusta da banda Alpha (recorte gdal.Warp ou ortofotos RGBA 4 bandas do WebODM/Metashape)
        alpha_band_idx = None
        for b_i in range(1, total_bands + 1):
            try:
                if ds.GetRasterBand(b_i).GetColorInterpretation() == gdal.GCI_AlphaBand:
                    alpha_band_idx = b_i
                    break
            except Exception:
                pass
        if alpha_band_idx is None and clipped_with_alpha and total_bands > orig_bcount:
            alpha_band_idx = total_bands

        alpha_mask = None
        if alpha_band_idx is not None:
            ab = ds.GetRasterBand(alpha_band_idx).ReadAsArray()
            if ab is not None:
                alpha_mask = ab > 0

        raw_bands = {}
        band_dtypes = {}
        band_nums = {"R": br, "G": bg, "B": bb, "NIR": bnir, "RE": bre}
        for label_b, n in band_nums.items():
            if n <= 0 or n > total_bands or (alpha_band_idx is not None and n == alpha_band_idx):
                raw_bands[label_b] = None
                continue
            b = ds.GetRasterBand(n)
            nd = b.GetNoDataValue()
            raw_a = b.ReadAsArray()
            if raw_a is None:
                raw_bands[label_b] = None
                continue
            if nd is not None:
                if isinstance(nd, float) and math.isnan(nd):
                    nd_mask = np.isnan(raw_a)
                elif np.issubdtype(raw_a.dtype, np.floating):
                    nd_mask = np.isclose(raw_a.astype(np.float64), float(nd), rtol=1e-6, atol=1e-7)
                else:
                    nd_mask = (raw_a == nd)
                a = raw_a.astype(np.float32)
                a[nd_mask] = np.nan
            else:
                a = raw_a.astype(np.float32)
            if alpha_mask is not None and alpha_mask.shape == a.shape:
                a = np.where(alpha_mask, a, np.nan)
            raw_bands[label_b] = a
            band_dtypes[label_b] = b.DataType

        norm_bands, scale_used = normalize_raw_bands(
            raw_bands,
            band_dtypes,
            sensor_preset=eff_pr,
            has_alpha_mask=(alpha_mask is not None),
            boa_offset=boa_xml_offset,
            boa_offset_mode=boa_offset_mode,
        )
        R = norm_bands["R"]
        G = norm_bands["G"]
        B = norm_bands["B"]
        NIR = norm_bands["NIR"]
        RE = norm_bands["RE"]

        if scale_used > 1.0 and feedback:
            loaded_lbls = [f"{k}(B{band_nums[k]})" for k in ("R", "G", "B", "NIR", "RE") if norm_bands[k] is not None]
            boa_note = f" + BOA({int(boa_xml_offset)})" if boa_xml_offset < 0 else ""
            feedback.pushInfo(
                f"Normalização radiométrica uniforme aplicada (1/{int(scale_used)}{boa_note}): {', '.join(loaded_lbls)}."
            )

        active_bands = [arr for arr in (R, G, B, NIR, RE) if arr is not None]
        if not active_bands:
            raise QgsProcessingException(
                f"Nenhuma banda válida foi carregada (o raster possui {total_bands} banda(s)). Verifique o preset ou mapeamento manual."
            )
        vm = np.isfinite(active_bands[0]).copy()
        for ab in active_bands[1:]:
            vm = vm & np.isfinite(ab)

        # Aplica máscara de nuvens/sombras (SCL) apenas para cenas Sentinel-2 com banda SCL
        if apply_scl_mask and scl_vrt_path and eff_pr == 2:
            gt_d = ds.GetGeoTransform()
            c_d, r_d = ds.RasterXSize, ds.RasterYSize
            x0, x1 = gt_d[0], gt_d[0] + c_d * gt_d[1]
            y0, y1 = gt_d[3], gt_d[3] + r_d * gt_d[5]
            scl_fit_vrt = os.path.join(tmp_ws, "scl_fit.vrt")
            sds_fit = gdal.Warp(
                scl_fit_vrt,
                scl_vrt_path,
                format="VRT",
                dstSRS=ds.GetProjection() or None,
                outputBounds=(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)),
                width=c_d,
                height=r_d,
                resampleAlg="near",
            )
            if sds_fit is not None:
                sds_fit = None
                scl_valid, cld_pct = read_scl_valid_mask(scl_fit_vrt, target_shape=(r_d, c_d))
                if scl_valid is not None:
                    vm = vm & scl_valid
                    if feedback:
                        feedback.pushInfo(
                            f"Máscara de nuvens/sombras SCL aplicada ({cld_pct:.1f}% de pixels afetados removidos)."
                        )

        return ds, R, G, B, NIR, RE, vm, [tmp_ws]
    except Exception:
        ds = None
        cleanup_temp_workspace(tmp_ws)
        raise


def save_geotiff(path, arr, ref_ds, nd=-9999.0):
    R, C = arr.shape
    ds = create_optimized_geotiff(
        path,
        C,
        R,
        bands=1,
        gdal_dtype=gdal.GDT_Float32,
        ref_ds=ref_ds,
        nodata=float(nd),
    )
    b = ds.GetRasterBand(1)
    b.WriteArray(np.where(np.isfinite(arr), arr, nd).astype(np.float32))
    b.FlushCache()
    ds = None
    build_overviews_if_large(path, min_dim=2048, resampling="AVERAGE")


def classify_std_sieve(arr, k_std, fmode, m_sz, s_px, ref_ds, out_tif=None, manual_bounds=None):
    w = med_flt(arr.copy(), m_sz) if (fmode in (0, 1) and m_sz > 1) else arr
    v = sample_raster_values(w, max_samples=250000)
    if v.size == 0:
        return np.zeros_like(w, dtype=np.uint8), 0.0, 1.0, 0.0, 1.0
    gm, gs = float(np.mean(v)), float(np.std(v))
    p2, p98 = np.percentile(v, [2, 98])
    if manual_bounds is not None and len(manual_bounds) == 2 and manual_bounds[0] < manual_bounds[1]:
        lo, hi = float(manual_bounds[0]), float(manual_bounds[1])
    else:
        lo, hi = gm - k_std * gs, gm + k_std * gs

    cls = np.zeros(w.shape, dtype=np.uint8)
    vm = np.isfinite(w)
    cls[vm & (w < lo)] = 1
    cls[vm & (w >= lo) & (w <= hi)] = 2
    cls[vm & (w > hi)] = 3

    R, C = cls.shape
    if fmode in (0, 2) and s_px > 1:
        # Executa SieveFilter em memória RAM (MEM driver) sem criar arquivos temporários na pasta do usuário
        ds_mem = gdal.GetDriverByName("MEM").Create("", C, R, 1, gdal.GDT_Byte)
        b = ds_mem.GetRasterBand(1)
        b.SetNoDataValue(0)
        b.WriteArray(cls)
        mds = gdal.GetDriverByName("MEM").Create("", C, R, 1, gdal.GDT_Byte)
        mb = mds.GetRasterBand(1)
        mb.WriteArray(vm.astype(np.uint8))
        gdal.SieveFilter(srcBand=b, maskBand=mb, dstBand=b, threshold=int(s_px), connectedness=8)
        cls = b.ReadAsArray()
        cls[~vm] = 0
        mds = None
        ds_mem = None

    if out_tif:
        ds = create_optimized_geotiff(
            out_tif,
            C,
            R,
            bands=1,
            gdal_dtype=gdal.GDT_Byte,
            ref_ds=ref_ds,
            nodata=0,
        )
        b_out = ds.GetRasterBand(1)
        b_out.WriteArray(cls)
        b_out.FlushCache()
        ds = None
        build_overviews_if_large(out_tif, min_dim=2048, resampling="NEAREST")

    return cls, gm, gs, float(p2), float(p98)


def detect_and_count_weeds(
    idx_arr,
    veg_mask,
    ref_ds,
    out_gpkg,
    min_cm2,
    max_m2,
    ctx,
    fb,
    layer_name="focos_daninhas",
    append_to_gpkg=False,
):
    px_area_m2 = compute_pixel_area_m2(ref_ds)
    px_area_cm2 = max(1e-8, px_area_m2 * 10000.0)

    min_px = max(1, int(math.ceil(float(min_cm2) / px_area_cm2)))
    max_px = max(min_px + 1, int((float(max_m2) * 10000.0) / px_area_cm2))

    valid_vals = sample_raster_values(idx_arr, max_samples=250000, valid_mask=veg_mask)
    weed_bool = np.zeros(idx_arr.shape, dtype=bool)
    if valid_vals.size > 0:
        med_v = float(np.median(valid_vals))
        mad_v = float(np.median(np.abs(valid_vals - med_v))) * 1.4826
        thr = med_v + max(0.03, 1.5 * mad_v)
        weed_bool = veg_mask & np.isfinite(idx_arr) & (idx_arr >= thr)

    labeled_arr = np.zeros(idx_arr.shape, dtype=np.int32)
    n_comp = 0
    if HAS_SCIPY and np.any(weed_bool):
        raw_lbl, raw_n = sp_label(weed_bool)
        if raw_n > 0:
            counts = np.bincount(raw_lbl.ravel())
            keep = (counts >= min_px) & (counts <= max_px)
            keep[0] = False
            n_comp = int(np.count_nonzero(keep))
            if n_comp > 0:
                lut = np.zeros(len(counts), dtype=np.int32)
                lut[keep] = np.arange(1, n_comp + 1, dtype=np.int32)
                labeled_arr = lut[raw_lbl]
    elif np.any(weed_bool):
        labeled_arr = weed_bool.astype(np.int32)
        n_comp = 1

    final_weed_mask = labeled_arr > 0
    R, C = labeled_arr.shape
    mem_ds = gdal.GetDriverByName("MEM").Create("", C, R, 1, gdal.GDT_Int32)
    mem_ds.SetGeoTransform(ref_ds.GetGeoTransform())
    mem_ds.SetProjection(ref_ds.GetProjection())
    tb = mem_ds.GetRasterBand(1)
    tb.SetNoDataValue(0)
    tb.WriteArray(labeled_arr)

    if os.path.dirname(out_gpkg):
        os.makedirs(os.path.dirname(out_gpkg), exist_ok=True)

    drv = ogr.GetDriverByName("GPKG")
    if append_to_gpkg and os.path.exists(out_gpkg):
        ds_out = drv.Open(out_gpkg, 1)
        if ds_out is None:
            ds_out = drv.CreateDataSource(out_gpkg)
    else:
        safe_remove_file(out_gpkg)
        ds_out = drv.CreateDataSource(out_gpkg)

    srs = osr.SpatialReference()
    if ref_ds.GetProjection():
        srs.ImportFromWkt(ref_ds.GetProjection())
    lyr = ds_out.CreateLayer(str(layer_name or "focos_daninhas"), srs, ogr.wkbPolygon, ["OVERWRITE=YES"])
    lyr.CreateField(ogr.FieldDefn("Foco_ID", ogr.OFTInteger))
    gdal.Polygonize(tb, tb, lyr, 0, [], None)
    mem_ds = None
    ds_out = None

    if fb:
        fb.pushInfo(f"Plantas Daninhas identificadas: {n_comp} foco(s)/mancha(s).")
    return final_weed_mask, out_gpkg


def _fmt_pt_pct(val):
    return f"{float(val):5.1f}%".replace(".", ",")


def _fmt_pt_mean(val):
    fv = float(val)
    if abs(fv) >= 10.0:
        return f"{fv:.1f}".replace(".", ",")
    return f"{fv:.3f}".replace(".", ",")


def _clean_attr_str(qf, col_name):
    try:
        val = qf[col_name]
    except Exception:
        return ""
    if val is None:
        return ""
    s = str(val).strip()
    return "" if (not s or s.upper() == "NULL") else s


def _extract_unit_ident_label(qf, fnames):
    """Extrai identificação curta da parcela (Tratamento • Bloco / Fatores) ou do talhão."""
    fset = set(fnames or [])
    if "Talhao" in fset and "Tratamento" not in fset:
        for cand in ("Talhao", "TALHAO", "Codigo", "Plot_ID"):
            if cand in fset:
                v = _clean_attr_str(qf, cand)
                if v:
                    return v
        return ""

    t_part = ""
    if "Fator_A" in fset and "Fator_B" in fset:
        fa = _clean_attr_str(qf, "Fator_A")
        fb = _clean_attr_str(qf, "Fator_B")
        if fa and fb:
            t_part = f"{fa}×{fb}"
    if not t_part:
        if "Tratamento" in fset:
            tv = _clean_attr_str(qf, "Tratamento")
            if tv:
                t_part = f"T{tv}" if tv.isdigit() else tv
        elif "Trat_Cod" in fset:
            t_part = _clean_attr_str(qf, "Trat_Cod")
        elif "Codigo" in fset:
            t_part = _clean_attr_str(qf, "Codigo")
        elif "Plot_ID" in fset:
            pv = _clean_attr_str(qf, "Plot_ID")
            if pv:
                t_part = f"P{pv}"

    b_part = ""
    if "Bloco" in fset:
        bv = _clean_attr_str(qf, "Bloco")
        if bv:
            b_part = f"B{bv}" if bv.isdigit() else bv

    parts = [p for p in (t_part, b_part) if p]
    return " • ".join(parts)


def _compile_plot_label(metrics_summary_list, soil_pct=None, unit_id=""):
    """Compila rótulo compacto com identificação (Tratamento/Bloco ou Talhão), média e classes A/M/B."""
    items = []
    for entry in (metrics_summary_list or []):
        if len(entry) >= 5:
            idx_name, v_med, p_alto, p_med, p_bxo = entry[:5]
        else:
            idx_name, p_alto, p_med, p_bxo = entry[:4]
            v_med = None
        items.append((str(idx_name), v_med, float(p_alto), float(p_med), float(p_bxo)))

    if not items:
        return str(unit_id or "").strip()

    uid = str(unit_id or "").strip()
    if len(items) == 1:
        idx_name, v_med, p_alto, p_med, p_bxo = items[0]
        med_str = f" ({_fmt_pt_mean(v_med)})" if (v_med is not None and math.isfinite(float(v_med))) else ""
        hdr = f"{uid}{med_str}" if uid else f"{idx_name}{med_str}"
        cls_line = f"A:{round(p_alto):.0f}% M:{round(p_med):.0f}% B:{round(p_bxo):.0f}%"
        return f"{hdr}\n{cls_line}"

    lines = [uid] if uid else []
    for idx_name, v_med, p_alto, p_med, p_bxo in items:
        med_str = f" ({_fmt_pt_mean(v_med)})" if (v_med is not None and math.isfinite(float(v_med))) else ""
        lines.append(f"{idx_name}{med_str} A:{round(p_alto):.0f}% M:{round(p_med):.0f}% B:{round(p_bxo):.0f}%")
    return "\n".join(lines)


def rasterize_plots_grid(shape_layer, ref_ds, all_touched=False):
    """Rasteriza a camada poligonal uma única vez para reutilização entre múltiplos índices."""
    C, R = ref_ds.RasterXSize, ref_ds.RasterYSize
    ids = gdal.GetDriverByName("MEM").Create("", C, R, 1, gdal.GDT_Int32)
    ids.SetGeoTransform(ref_ds.GetGeoTransform())
    ids.SetProjection(ref_ds.GetProjection())
    ib = ids.GetRasterBand(1)
    ib.Fill(0)
    vds = ogr.GetDriverByName("Memory").CreateDataSource("pm")
    srs = osr.SpatialReference()
    if ref_ds.GetProjection():
        srs.ImportFromWkt(ref_ds.GetProjection())
    ol = vds.CreateLayer("p", srs, ogr.wkbPolygon)
    ol.CreateField(ogr.FieldDefn("BID", ogr.OFTInteger))
    flist = []
    plot_centers = {}
    for i, qf in enumerate(shape_layer.getFeatures(), 1):
        flist.append((i, qf))
        g = qf.geometry()
        if g and not g.isEmpty():
            if not g.isGeosValid():
                g = g.makeValid()
            pt_c = g.pointOnSurface().asPoint()
            plot_centers[i] = (float(pt_c.x()), float(pt_c.y()))
            og = ogr.CreateGeometryFromWkt(g.asWkt())
            if og:
                of = ogr.Feature(ol.GetLayerDefn())
                of.SetGeometry(og)
                of.SetField("BID", i)
                ol.CreateFeature(of)
    rast_opts = ["ATTRIBUTE=BID"]
    if all_touched:
        rast_opts.append("ALL_TOUCHED=TRUE")
    gdal.RasterizeLayer(ids, [1], ol, options=rast_opts)
    grid = ib.ReadAsArray()
    ids = None
    vds = None
    return grid, flist, plot_centers


def export_plot_stats(
    shape_layer,
    out_path,
    out_xlsx,
    ref_ds,
    metrics,
    fcv_arr=None,
    adv_metrics=True,
    weed_mask=None,
    precomputed_grid=None,
    layer_name=None,
    overwrite_file=True,
):
    if precomputed_grid is not None:
        grid, flist, plot_centers = precomputed_grid
    else:
        grid, flist, plot_centers = rasterize_plots_grid(shape_layer, ref_ds)

    px_area_m2 = compute_pixel_area_m2(ref_ds)

    weed_lbl_grid = None
    if weed_mask is not None and np.any(weed_mask):
        weed_lbl_grid, _ = sp_label(weed_mask.astype(bool)) if HAS_SCIPY else (weed_mask.astype(np.int32), 1)

    plot_bboxes = sp_find_objects(grid) if (HAS_SCIPY and sp_find_objects is not None and grid.size > 0) else None

    out_f = QgsFields(shape_layer.fields())
    names = set(out_f.names())

    def add_f(bn, kind="double", flen=0):
        c = bn
        k = 1
        while c in names:
            c = f"{bn}_{k}"
            k += 1
        out_f.append(make_qgs_field(c, kind=kind, length=flen))
        names.add(c)

    if fcv_arr is not None:
        add_f("FCV_Pct", "double")
        add_f("Solo_Sup_Pct", "double")
    if weed_mask is not None:
        add_f("Dan_Cont", "int")
        add_f("Dan_Area_m2", "double")
        add_f("Dan_Pct", "double")

    stat_suffixes = ["Med", "Mdn", "DP", "Min", "Max"]
    if adv_metrics:
        stat_suffixes.extend(["P10", "P90", "IUD"])
    stat_suffixes.extend(["P_Baixo", "P_Medio", "P_Alto"])

    for m in metrics:
        for s in stat_suffixes:
            add_f(f"{m}_{s}", "double")

    is_shp = bool(out_path and str(out_path).lower().endswith(".shp"))
    add_f("Label_X", "double")
    add_f("Label_Y", "double")
    add_f("Rotulo", "string", flen=(254 if is_shp else 0))

    wr = None
    if out_path:
        if overwrite_file:
            safe_remove_file(out_path)
        if os.path.dirname(out_path):
            os.makedirs(os.path.dirname(out_path), exist_ok=True)
        wr = create_vector_writer(
            out_path,
            out_f,
            shape_layer.wkbType(),
            shape_layer.crs(),
            layer_name=layer_name,
            overwrite_file=overwrite_file,
        )

    headers = [fld.name() for fld in out_f]
    xlsx_rows = []
    metric_tracker = {
        m: {"med": [], "p10": [], "p90": [], "iud": [], "bxo": [], "med_c": [], "alt": [], "solo": []}
        for m in metrics
    }
    weed_tracker = {"cont": [], "area": [], "pct": []}
    in_fnames = shape_layer.fields().names()

    for bid, qf in flist:
        slc = None
        if plot_bboxes is not None and 1 <= int(bid) <= len(plot_bboxes):
            slc = plot_bboxes[int(bid) - 1]
        if slc is not None:
            pm = grid[slc] == bid
        else:
            pm = grid == bid
        tot_px_plot = int(np.sum(pm))
        at = list(qf.attributes())
        soil_pct_val = 0.0
        has_soil_col = False
        fcv_factor = 1.0
        if fcv_arr is not None:
            has_soil_col = True
            fv_sub = fcv_arr[slc] if slc is not None else fcv_arr
            fv = fv_sub[pm]
            fv = fv[np.isfinite(fv)]
            if fv.size > 0:
                fcv_val = round(float(np.mean(fv)), 2)
                soil_pct_val = round(max(0.0, 100.0 - fcv_val), 2)
                fcv_factor = max(0.0, min(1.0, fcv_val / 100.0))
                at.extend([fcv_val, soil_pct_val])
            else:
                at.extend([None, None])

        w_cnt_lbl = None
        w_pct_lbl = None
        if weed_mask is not None:
            wm_sub = weed_mask[slc] if slc is not None else weed_mask
            wm_p = wm_sub[pm]
            w_px = int(np.sum(wm_p))
            w_area = round(w_px * px_area_m2, 4)
            w_pct = round((w_px * 100.0) / float(tot_px_plot), 2) if tot_px_plot > 0 else 0.0
            if weed_lbl_grid is not None:
                wl_sub = weed_lbl_grid[slc] if slc is not None else weed_lbl_grid
                sub_ids = wl_sub[pm]
                w_cnt = len([int(x) for x in np.unique(sub_ids) if x > 0])
            else:
                w_cnt = 1 if w_px > 0 else 0
            at.extend([w_cnt, w_area, w_pct])
            weed_tracker["cont"].append(w_cnt)
            weed_tracker["area"].append(w_area)
            weed_tracker["pct"].append(w_pct)
            w_cnt_lbl = w_cnt
            w_pct_lbl = w_pct

        lbl_entries = []
        for m, (ca, cla) in metrics.items():
            ca_sub = ca[slc] if slc is not None else ca
            pv = ca_sub[pm]
            pv = pv[np.isfinite(pv)]
            if pv.size > 0:
                v_med = round(float(np.mean(pv)), 4)
                v_mdn = round(float(np.median(pv)), 4)
                v_dp = round(float(np.std(pv)), 4)
                v_min = round(float(np.min(pv)), 4)
                v_max = round(float(np.max(pv)), 4)
                st = [v_med, v_mdn, v_dp, v_min, v_max]
                metric_tracker[m]["med"].append(v_med)

                if adv_metrics:
                    p10_v, p90_v = np.percentile(pv, [10, 90])
                    v_p10 = round(float(p10_v), 4)
                    v_p90 = round(float(p90_v), 4)
                    cv_intra = abs(v_dp) / max(abs(v_med), 0.05)
                    raw_unif = max(0.0, min(100.0, (1.0 - min(1.0, cv_intra)) * 100.0))
                    v_iud = round(raw_unif * fcv_factor, 2)
                    st.extend([v_p10, v_p90, v_iud])
                    metric_tracker[m]["p10"].append(v_p10)
                    metric_tracker[m]["p90"].append(v_p90)
                    metric_tracker[m]["iud"].append(v_iud)
            else:
                st = [None] * (8 if adv_metrics else 5)

            cla_sub = cla[slc] if slc is not None else cla
            pc = cla_sub[pm]
            pc = pc[pc > 0]
            if pc.size > 0:
                pr = [round(float(np.sum(pc == c)) * 100.0 / float(pc.size), 2) for c in (1, 2, 3)]
                metric_tracker[m]["bxo"].append(pr[0])
                metric_tracker[m]["med_c"].append(pr[1])
                metric_tracker[m]["alt"].append(pr[2])
                metric_tracker[m]["solo"].append(soil_pct_val)
            else:
                pr = [0.0, 0.0, 0.0]
            at.extend(st + pr)
            lbl_entries.append((str(m).upper(), (st[0] if st else None), pr[2], pr[1], pr[0]))

        cx, cy = plot_centers.get(bid, (None, None))
        unit_id = _extract_unit_ident_label(qf, in_fnames)
        if lbl_entries:
            rot_txt = _compile_plot_label(
                lbl_entries,
                soil_pct=(soil_pct_val if has_soil_col else None),
                unit_id=unit_id,
            )
        elif w_cnt_lbl is not None:
            pref = f"{unit_id}\n" if unit_id else ""
            rot_txt = f"{pref}Focos:{w_cnt_lbl} Cob:{_fmt_pt_pct(w_pct_lbl).strip()}"
        else:
            rot_txt = unit_id

        if is_shp and len(rot_txt) > 254:
            rot_txt = rot_txt[:254]

        at.extend([cx, cy, rot_txt])
        xlsx_rows.append(at)
        if wr is not None:
            nf = QgsFeature(out_f)
            nf.setGeometry(qf.geometry())
            nf.setAttributes(at)
            wr.addFeature(nf)

    if wr is not None:
        del wr

    sum_headers = [
        "Variavel_Indice", "N_Parcelas", "Media_Geral", "Mediana_Geral",
        "Desvio_Padrao", "CV_Pct", "Minimo_Parcela", "Maximo_Parcela",
        "Media_P10_Base", "Media_P90_Topo", "Media_IUD_Uniformidade_Pct",
        "Media_Pct_Baixo", "Media_Pct_Medio", "Media_Pct_Alto", "Media_Pct_Solo_Suprimido",
    ]
    sum_rows = []
    for m, tk in metric_tracker.items():
        vals = np.array(tk["med"], dtype=np.float64)
        if vals.size > 0:
            n_p = int(vals.size)
            m_g = float(np.mean(vals))
            dp_g = float(np.std(vals, ddof=1)) if n_p > 1 else 0.0
            cv_g = round(abs(dp_g / m_g) * 100.0, 2) if abs(m_g) > 1e-7 else 0.0
            sum_rows.append([
                m, n_p, round(m_g, 4), round(float(np.median(vals)), 4),
                round(dp_g, 4), cv_g, round(float(np.min(vals)), 4), round(float(np.max(vals)), 4),
                round(float(np.mean(tk["p10"])), 4) if tk["p10"] else None,
                round(float(np.mean(tk["p90"])), 4) if tk["p90"] else None,
                round(float(np.mean(tk["iud"])), 2) if tk["iud"] else None,
                round(float(np.mean(tk["bxo"])), 2) if tk["bxo"] else 0.0,
                round(float(np.mean(tk["med_c"])), 2) if tk["med_c"] else 0.0,
                round(float(np.mean(tk["alt"])), 2) if tk["alt"] else 0.0,
                round(float(np.mean(tk["solo"])), 2) if tk["solo"] else 0.0,
            ])

    if weed_tracker["cont"]:
        w_arr = np.array(weed_tracker["cont"], dtype=np.float64)
        w_mean = float(np.mean(w_arr))
        w_sd = float(np.std(w_arr, ddof=1)) if len(w_arr) > 1 else 0.0
        w_cv = round((w_sd / w_mean) * 100.0, 2) if w_mean > 1e-7 else 0.0
        sum_rows.append([
            "Plantas_Daninhas_Contagem", int(len(w_arr)), round(w_mean, 2),
            round(float(np.median(w_arr)), 2), round(w_sd, 2), w_cv,
            round(float(np.min(w_arr)), 2), round(float(np.max(w_arr)), 2),
            None, None, None, None, None, None,
            round(float(np.mean(weed_tracker["pct"])), 2),
        ])

    if out_xlsx:
        if not out_xlsx.lower().endswith(".xlsx"):
            out_xlsx += ".xlsx"
        write_native_xlsx(out_xlsx, headers, xlsx_rows, sum_headers, sum_rows)

    return {
        "n_plots": len(flist),
        "headers": headers,
        "summary_headers": sum_headers,
        "summary_rows": sum_rows,
    }


def export_single_metric_plot_stats(
    shape_layer,
    out_path,
    ref_ds,
    metric_name,
    metric_tuple,
    fcv_arr=None,
    adv_metrics=True,
    precomputed_grid=None,
    layer_name=None,
    overwrite_file=True,
):
    """Gera uma tabela vetorial de estatísticas dedicada a um único índice (arquivo próprio ou subcamada GPKG)."""
    if not shape_layer or not out_path or not metric_tuple:
        return
    export_plot_stats(
        shape_layer,
        out_path,
        out_xlsx=None,
        ref_ds=ref_ds,
        metrics={metric_name: metric_tuple},
        fcv_arr=fcv_arr,
        adv_metrics=adv_metrics,
        weed_mask=None,
        precomputed_grid=precomputed_grid,
        layer_name=layer_name,
        overwrite_file=overwrite_file,
    )


def infer_metric_name_from_layer(layer_name):
    """Infere um rótulo curto (ex.: NDVI, NDRE, CHM) a partir do nome de um raster pronto."""
    clean = os.path.splitext(os.path.basename(str(layer_name or "").strip()))[0]
    clean = _re.sub(r"_(?:20\d{6}|\d{6})$", "", clean)
    for pref in ("Parcelas_", "Indice_", "Mapa_", "WebODM_", "Copernicus_"):
        if clean.lower().startswith(pref.lower()):
            clean = clean[len(pref):]
    # Se contiver algum índice conhecido no nome, prioriza-o
    up = clean.upper()
    for known in ("OSAVI", "MSAVI", "GNDVI", "NGRDI", "EXGR", "NDVI", "NDRE", "SAVI", "VARI", "CIRE", "CWSI", "CHM", "GLI", "EXG", "LAI"):
        if _re.search(rf"(?:^|[_\-\s]){known}(?:[_\-\s]|$)", up):
            return known
    tok = _sanitize_index_token(clean)
    return tok[:16] if tok else "INDICE"


def _sanitize_index_token(raw_prefix):
    cleaned = _re.sub(r"[^A-Za-z0-9_]+", "_", str(raw_prefix or "")).strip("_").upper()
    return cleaned or "INDICE"


_REPORT_STRIP_PREFIXES = (
    "Relatorio_Serie_Temporal_",
    "Relatorio_Estatistico_",
    "Relatorio_Experimental_",
    "Relatorio_Talhoes_",
    "Relatorio_Extracao_",
    "Laudo_Agronomico_",
    "Planilha_Indices_Parcelas_",
    "Planilha_Indices_Prontos_",
    "Planilha_Termal_Parcelas_",
    "Planilha_Plantas_Daninhas_",
    "Planilha_Daninhas_Parcelas_",
    "Planilha_Pronto_Parcelas_",
    "Planilha_",
    "Parcelas_",
)

_REPORT_STRIP_TAGS = (
    "_Dentro_Talhoes",
    "_Entre_Talhoes",
)


def _strip_report_prefixes(raw_name):
    txt = str(raw_name or "").strip()
    changed = True
    while changed:
        changed = False
        for pref in _REPORT_STRIP_PREFIXES:
            if txt.lower().startswith(pref.lower()):
                txt = txt[len(pref):].lstrip("_")
                changed = True
    for tag in _REPORT_STRIP_TAGS:
        txt = _re.sub(_re.escape(tag), "", txt, flags=_re.IGNORECASE)
    return txt.strip("_")


def parse_layer_index_and_date(layer_name, fallback_date=""):
    """Extrai o nome do índice (sanitizado, sem duplicação de prefixos) e a data DDMMAA."""
    clean = os.path.splitext(os.path.basename(str(layer_name or "").strip()))[0]
    clean = _re.sub(r"_r\d+$", "", clean, flags=_re.IGNORECASE)
    clean = _strip_report_prefixes(clean)
    m_span = _re.search(r"_(\d{6}_a_\d{6})$", clean)
    if m_span:
        prefix = _strip_report_prefixes(clean[:m_span.start(0)])
        return _sanitize_index_token(prefix), m_span.group(1)
    m = _re.match(r"^([A-Za-z0-9]+)_(\d{6})$", clean)
    if m:
        return _sanitize_index_token(m.group(1)), m.group(2)
    m2 = _re.search(r"_(\d{6})$", clean)
    if m2:
        prefix = _strip_report_prefixes(clean[:m2.start(0)])
        return _sanitize_index_token(prefix), m2.group(1)
    prefix = _strip_report_prefixes(clean)
    return _sanitize_index_token(prefix), normalize_img_date_ddmmaa(fallback_date)


def _ogr_srs_from_wkt_traditional(wkt_str):
    srs = osr.SpatialReference()
    if wkt_str:
        srs.ImportFromWkt(wkt_str)
    if hasattr(osr, "OAMS_TRADITIONAL_GIS_ORDER"):
        srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return srs


def _rasterize_ogr_geom_mask(ogr_geom, win_gt, buf_w, buf_h, srs):
    mem_drv = gdal.GetDriverByName("MEM")
    mask_ds = mem_drv.Create("", int(buf_w), int(buf_h), 1, gdal.GDT_Byte)
    mask_ds.SetGeoTransform(win_gt)
    if srs is not None:
        mask_ds.SetProjection(srs.ExportToWkt())
    mask_ds.GetRasterBand(1).Fill(0)

    vec_drv = ogr.GetDriverByName("MEM") or ogr.GetDriverByName("Memory")
    vds = vec_drv.CreateDataSource("mem_poly")
    vlyr = vds.CreateLayer("poly", srs, ogr.wkbPolygon)
    ft = ogr.Feature(vlyr.GetLayerDefn())
    ft.SetGeometry(ogr_geom)
    vlyr.CreateFeature(ft)
    gdal.RasterizeLayer(mask_ds, [1], vlyr, burn_values=[1], options=["ALL_TOUCHED=TRUE"])
    mask_arr = mask_ds.GetRasterBand(1).ReadAsArray()
    mask_ds = None
    vds = None
    return mask_arr


def extract_paired_spatial_grid_series(series_items, index_name="", id_col="Plot_ID", target_cells=36):
    """Extrai malha fixa de sub-blocos espaciais pareados (coordenadas físicas idênticas X,Y)
    dentro de cada talhão/unidade a partir dos rasters analíticos de cada data da série temporal.
    Permite testes longitudinais pareados (t pareado, Wilcoxon, Friedman+Holm e r espacial)
    mesmo quando há apenas 1 único talhão (N = 1 polígono)."""
    if not series_items or len(series_items) < 2:
        return {"by_unit": {}, "n_rasters_matched": 0, "index_name": str(index_name or "")}

    n_dates = len(series_items)
    # Coleta geometria de referência (WKB + CRS WKT) por unidade uid
    unit_geom_ref = {}
    for it in series_items:
        gmap = it.get("unit_geoms") or {}
        for uid, ginfo in gmap.items():
            if uid not in unit_geom_ref and ginfo and ginfo.get("wkb"):
                unit_geom_ref[uid] = ginfo
        if not gmap and it.get("ref_layer") is not None:
            vl = it["ref_layer"]
            try:
                fnames = [f.name() for f in vl.fields()]
                crs_wkt = vl.crs().toWkt() if vl.crs().isValid() else ""
                for r_i, ft in enumerate(vl.getFeatures()):
                    if not ft.hasGeometry() or ft.geometry().isEmpty():
                        continue
                    raw_uid = ft[id_col] if (id_col and id_col in fnames) else None
                    uid = (
                        str(raw_uid).strip()
                        if (raw_uid is not None and str(raw_uid).strip() != "")
                        else f"Unidade_{r_i + 1:02d}"
                    )
                    if uid not in unit_geom_ref:
                        unit_geom_ref[uid] = {"wkb": bytes(ft.geometry().asWkb()), "crs_wkt": crs_wkt}
            except Exception:
                pass

    if not unit_geom_ref:
        return {"by_unit": {}, "n_rasters_matched": 0, "index_name": str(index_name or "")}

    # Define a grade determinística fixa Gx x Gy no envelope nativo de cada polígono
    unit_specs = {}
    for uid, ginfo in unit_geom_ref.items():
        og = ogr.CreateGeometryFromWkb(ginfo["wkb"])
        if og is None or og.IsEmpty():
            continue
        xmin, xmax, ymin, ymax = og.GetEnvelope()
        w_env = max(float(xmax - xmin), 1e-9)
        h_env = max(float(ymax - ymin), 1e-9)
        aspect = min(4.0, max(0.25, w_env / h_env))
        gx = int(max(3, min(10, round(math.sqrt(float(target_cells) * aspect)))))
        gy = int(max(3, min(10, round(float(target_cells) / float(gx)))))
        unit_specs[uid] = {
            "geom": og,
            "crs_wkt": ginfo.get("crs_wkt", ""),
            "xmin": float(xmin),
            "xmax": float(xmax),
            "ymin": float(ymin),
            "ymax": float(ymax),
            "gx": gx,
            "gy": gy,
            "n_cells": gx * gy,
        }

    by_unit = {uid: {} for uid in unit_specs}
    n_rasters_matched = 0

    for d_i, it in enumerate(series_items):
        rpath = str(it.get("raster_path") or "").strip()
        if not rpath or not os.path.isfile(rpath):
            continue
        ds = _gdal_open_safe(rpath)
        if ds is None:
            continue
        try:
            gt = ds.GetGeoTransform()
            if not gt:
                continue
            inv_gt = gdal.InvGeoTransform(gt)
            if not inv_gt:
                continue
            ras_w = int(ds.RasterXSize)
            ras_h = int(ds.RasterYSize)
            ras_srs = _ogr_srs_from_wkt_traditional(ds.GetProjection())
            band = ds.GetRasterBand(1)
            nd = band.GetNoDataValue()
            n_rasters_matched += 1

            for uid, spec in unit_specs.items():
                poly_srs = _ogr_srs_from_wkt_traditional(spec["crs_wkt"]) if spec["crs_wkt"] else ras_srs
                need_xform = bool(
                    spec["crs_wkt"]
                    and ds.GetProjection()
                    and not poly_srs.IsSame(ras_srs)
                )
                og_work = spec["geom"].Clone()
                inv_ct = None
                if need_xform:
                    try:
                        ct = osr.CoordinateTransformation(poly_srs, ras_srs)
                        og_work.Transform(ct)
                        inv_ct = osr.CoordinateTransformation(ras_srs, poly_srs)
                    except Exception:
                        continue

                r_xmin, r_xmax, r_ymin, r_ymax = og_work.GetEnvelope()
                corners_px = [
                    gdal.ApplyGeoTransform(inv_gt, cx, cy)
                    for cx, cy in ((r_xmin, r_ymin), (r_xmax, r_ymin), (r_xmax, r_ymax), (r_xmin, r_ymax))
                ]
                px_xs = [c[0] for c in corners_px]
                px_ys = [c[1] for c in corners_px]
                xoff = max(0, int(math.floor(min(px_xs))))
                yoff = max(0, int(math.floor(min(px_ys))))
                xend = min(ras_w, int(math.ceil(max(px_xs))))
                yend = min(ras_h, int(math.ceil(max(px_ys))))
                win_w = xend - xoff
                win_h = yend - yoff
                if win_w <= 0 or win_h <= 0:
                    continue

                max_dim = 512
                scale_f = max(win_w / float(max_dim), win_h / float(max_dim), 1.0)
                buf_w = max(1, int(round(win_w / scale_f)))
                buf_h = max(1, int(round(win_h / scale_f)))

                raw_arr = band.ReadAsArray(xoff, yoff, win_w, win_h, buf_xsize=buf_w, buf_ysize=buf_h)
                if raw_arr is None:
                    continue
                arr = raw_arr.astype(np.float64)
                sx = win_w / float(buf_w)
                sy = win_h / float(buf_h)
                win_gt = (
                    gt[0] + xoff * gt[1] + yoff * gt[2],
                    gt[1] * sx,
                    gt[2] * sy,
                    gt[3] + xoff * gt[4] + yoff * gt[5],
                    gt[4] * sx,
                    gt[5] * sy,
                )

                mask_arr = _rasterize_ogr_geom_mask(og_work, win_gt, buf_w, buf_h, ras_srs)
                valid = (mask_arr == 1) & np.isfinite(arr) & (arr > -9000.0)
                if nd is not None and math.isfinite(float(nd)):
                    valid &= ~np.isclose(arr, float(nd), rtol=0.0, atol=1e-6)
                if not np.any(valid):
                    continue

                rows_v, cols_v = np.nonzero(valid)
                vals_v = arr[rows_v, cols_v]
                rx = win_gt[0] + (cols_v + 0.5) * win_gt[1] + (rows_v + 0.5) * win_gt[2]
                ry = win_gt[3] + (cols_v + 0.5) * win_gt[4] + (rows_v + 0.5) * win_gt[5]

                if inv_ct is not None:
                    try:
                        pts_t = inv_ct.TransformPoints(list(zip(rx.tolist(), ry.tolist())))
                        px_arr = np.asarray([p[0] for p in pts_t], dtype=np.float64)
                        py_arr = np.asarray([p[1] for p in pts_t], dtype=np.float64)
                    except Exception:
                        continue
                else:
                    px_arr, py_arr = rx, ry

                gx, gy = spec["gx"], spec["gy"]
                w_env = max(spec["xmax"] - spec["xmin"], 1e-9)
                h_env = max(spec["ymax"] - spec["ymin"], 1e-9)
                u_idx = np.clip(np.floor(gx * (px_arr - spec["xmin"]) / w_env).astype(np.int32), 0, gx - 1)
                v_idx = np.clip(np.floor(gy * (py_arr - spec["ymin"]) / h_env).astype(np.int32), 0, gy - 1)
                c_ids = v_idx * gx + u_idx

                counts = np.bincount(c_ids, minlength=spec["n_cells"])
                sums = np.bincount(c_ids, weights=vals_v, minlength=spec["n_cells"])
                for cid in range(spec["n_cells"]):
                    if counts[cid] > 0:
                        cell_vec = by_unit[uid].setdefault(cid, [None] * n_dates)
                        cell_vec[d_i] = float(sums[cid] / counts[cid])
        finally:
            ds = None

    return {
        "by_unit": by_unit,
        "n_rasters_matched": n_rasters_matched,
        "index_name": str(index_name or ""),
    }


def build_temporal_difference_raster(raster_first_path, raster_last_path, out_tif_path, ref_vlayer=None):
    """Gera o mapa raster de Diferença Temporal (Δ = Data Final − Data Inicial) alinhado
    sobre a mesma grade, salvando GeoTIFF Float32 tiled/LZW e calculando % de área em
    Ganho, Estável e Queda (com limites simétricos [-lim, +lim] centrados em zero)."""
    if not raster_first_path or not raster_last_path:
        return None
    if not os.path.isfile(raster_first_path) or not os.path.isfile(raster_last_path):
        return None

    ds_first = _gdal_open_safe(raster_first_path)
    ds_last = _gdal_open_safe(raster_last_path)
    if ds_first is None or ds_last is None:
        ds_first = None
        ds_last = None
        return None

    v_f = f"/vsimem/gemap_diff_f_{os.getpid()}_{id(out_tif_path)}.tif"
    v_l = f"/vsimem/gemap_diff_l_{os.getpid()}_{id(out_tif_path)}.tif"
    try:
        proj_wkt = ds_last.GetProjection() or ds_first.GetProjection()
        gt_l = ds_last.GetGeoTransform()
        gt_f = ds_first.GetGeoTransform()
        if not gt_l or not gt_f:
            return None

        l_xmin = gt_l[0]
        l_ymax = gt_l[3]
        l_xmax = gt_l[0] + ds_last.RasterXSize * gt_l[1]
        l_ymin = gt_l[3] + ds_last.RasterYSize * gt_l[5]
        l_xmin, l_xmax = min(l_xmin, l_xmax), max(l_xmin, l_xmax)
        l_ymin, l_ymax = min(l_ymin, l_ymax), max(l_ymin, l_ymax)

        t_xmin, t_ymin, t_xmax, t_ymax = l_xmin, l_ymin, l_xmax, l_ymax
        poly_union = None
        ras_srs = _ogr_srs_from_wkt_traditional(proj_wkt) if proj_wkt else None

        if ref_vlayer is not None and hasattr(ref_vlayer, "isValid") and ref_vlayer.isValid():
            try:
                p_srs = _ogr_srs_from_wkt_traditional(ref_vlayer.crs().toWkt()) if ref_vlayer.crs().isValid() else ras_srs
                need_xf = bool(p_srs is not None and ras_srs is not None and not p_srs.IsSame(ras_srs))
                ct = osr.CoordinateTransformation(p_srs, ras_srs) if need_xf else None
                u_geom = None
                for ft in ref_vlayer.getFeatures():
                    if not ft.hasGeometry() or ft.geometry().isEmpty():
                        continue
                    og = ogr.CreateGeometryFromWkb(bytes(ft.geometry().asWkb()))
                    if og is None or og.IsEmpty():
                        continue
                    if ct is not None:
                        og.Transform(ct)
                    u_geom = og if u_geom is None else u_geom.Union(og)
                if u_geom is not None and not u_geom.IsEmpty():
                    poly_union = u_geom
                    ex0, ex1, ey0, ey1 = u_geom.GetEnvelope()
                    mx = max((ex1 - ex0) * 0.08, abs(gt_l[1]) * 2.0)
                    my = max((ey1 - ey0) * 0.08, abs(gt_l[5]) * 2.0)
                    cand_x0 = max(l_xmin, ex0 - mx)
                    cand_x1 = min(l_xmax, ex1 + mx)
                    cand_y0 = max(l_ymin, ey0 - my)
                    cand_y1 = min(l_ymax, ey1 + my)
                    if cand_x1 > cand_x0 and cand_y1 > cand_y0:
                        t_xmin, t_ymin, t_xmax, t_ymax = cand_x0, cand_y0, cand_x1, cand_y1
            except Exception:
                poly_union = None

        px_x = abs(gt_l[1])
        px_y = abs(gt_l[5])
        est_w = max(1, int(round((t_xmax - t_xmin) / max(px_x, 1e-9))))
        est_h = max(1, int(round((t_ymax - t_ymin) / max(px_y, 1e-9))))
        max_side = 3072
        if max(est_w, est_h) > max_side:
            sc = max(est_w, est_h) / float(max_side)
            px_x *= sc
            px_y *= sc
            est_w = max(1, int(round((t_xmax - t_xmin) / px_x)))
            est_h = max(1, int(round((t_ymax - t_ymin) / px_y)))

        warp_opts = {
            "format": "GTiff",
            "outputBounds": (t_xmin, t_ymin, t_xmax, t_ymax),
            "width": est_w,
            "height": est_h,
            "outputType": gdal.GDT_Float32,
            "resampleAlg": gdal.GRA_Bilinear,
            "dstNodata": -9999.0,
        }
        if proj_wkt:
            warp_opts["dstSRS"] = proj_wkt

        w_l = gdal.Warp(v_l, ds_last, **warp_opts)
        w_f = gdal.Warp(v_f, ds_first, **warp_opts)
        if w_l is None or w_f is None:
            return None

        arr_l = w_l.GetRasterBand(1).ReadAsArray().astype(np.float32)
        arr_f = w_f.GetRasterBand(1).ReadAsArray().astype(np.float32)
        valid = (
            np.isfinite(arr_l)
            & np.isfinite(arr_f)
            & (arr_l > -9000.0)
            & (arr_f > -9000.0)
        )
        if not np.any(valid):
            return None

        diff = np.full(arr_l.shape, -9999.0, dtype=np.float32)
        diff[valid] = arr_l[valid] - arr_f[valid]

        os.makedirs(os.path.dirname(os.path.abspath(out_tif_path)), exist_ok=True)
        out_ds = create_optimized_geotiff(
            out_tif_path,
            w_l.RasterXSize,
            w_l.RasterYSize,
            bands=1,
            gdal_dtype=gdal.GDT_Float32,
            ref_ds=w_l,
            nodata=-9999.0,
        )
        out_ds.GetRasterBand(1).WriteArray(diff)
        out_ds.FlushCache()
        out_gt = out_ds.GetGeoTransform()
        out_ds = None

        # Estatísticas de Ganho / Estável / Queda (priorizando pixels dentro dos talhões)
        stat_mask = valid
        if poly_union is not None:
            try:
                pm = _rasterize_ogr_geom_mask(poly_union, out_gt, w_l.RasterXSize, w_l.RasterYSize, ras_srs)
                if np.any(valid & (pm == 1)):
                    stat_mask = valid & (pm == 1)
            except Exception:
                pass

        d_vals = diff[stat_mask].astype(np.float64)
        f_vals = arr_f[stat_mask].astype(np.float64)
        sd_ref = float(np.std(f_vals)) if f_vals.size > 1 else 0.0
        sd_del = float(np.std(d_vals)) if d_vals.size > 1 else 0.0
        tau = max(0.01, 0.25 * (sd_ref if sd_ref > 1e-6 else sd_del))

        n_tot = float(d_vals.size)
        pct_gain = float(np.sum(d_vals > tau) / n_tot * 100.0)
        pct_loss = float(np.sum(d_vals < -tau) / n_tot * 100.0)
        pct_stable = max(0.0, 100.0 - pct_gain - pct_loss)

        p02, p98 = np.percentile(d_vals, [2, 98])
        lim = max(abs(float(p02)), abs(float(p98)), 1e-3)
        w_l = None
        w_f = None
        return {
            "tif_path": out_tif_path,
            "n_valid_pixels": int(d_vals.size),
            "mean_delta": float(np.mean(d_vals)),
            "median_delta": float(np.median(d_vals)),
            "sd_delta": sd_del,
            "p02": float(p02),
            "p98": float(p98),
            "tau_stable": float(tau),
            "pct_gain": round(pct_gain, 2),
            "pct_stable": round(pct_stable, 2),
            "pct_loss": round(pct_loss, 2),
            "vmin": float(-lim),
            "vmax": float(lim),
        }
    finally:
        ds_first = None
        ds_last = None
        for vp in (v_f, v_l):
            try:
                gdal.Unlink(vp)
            except Exception:
                pass
