# -*- coding: utf-8 -*-
"""Descoberta de bandas individuais (Sentinel-2 Copernicus .SAFE/.zip/pasta e drones multiespectrais)
e construção de empilhamento virtual GDAL VRT alinhado sem duplicação em disco."""
import math
import os
import re
import xml.etree.ElementTree as ET
import zipfile
import numpy as np
from osgeo import gdal, osr


_VALID_RASTER_EXTS = (".jp2", ".tif", ".tiff")
_SKIP_TOKENS = ("_tci", "_pvi", "_aot", "_wvp", ".aux.xml", ".ovr")

# Classes inválidas na banda SCL (Scene Classification Layer) do Sentinel-2 L2A:
# 0=NoData, 1=Saturado/Defeituoso, 3=Sombra de nuvem, 8=Nuvem média, 9=Nuvem alta, 10=Cirrus, 11=Neve/Gelo
SCL_INVALID_CLASSES = (0, 1, 3, 8, 9, 10, 11)

_S2_PATTERNS = {
    "B": [re.compile(r"(?:^|[_\-\.])B0?2(?:[_\-\.\(]|$)", re.IGNORECASE)],
    "G": [re.compile(r"(?:^|[_\-\.])B0?3(?:[_\-\.\(]|$)", re.IGNORECASE)],
    "R": [re.compile(r"(?:^|[_\-\.])B0?4(?:[_\-\.\(]|$)", re.IGNORECASE)],
    "NIR": [
        re.compile(r"(?:^|[_\-\.])B0?8(?:[_\-\.\(]|$)", re.IGNORECASE),
        re.compile(r"(?:^|[_\-\.])B8A(?:[_\-\.\(]|$)", re.IGNORECASE),
    ],
    "RE": [
        re.compile(r"(?:^|[_\-\.])B0?5(?:[_\-\.\(]|$)", re.IGNORECASE),
        re.compile(r"(?:^|[_\-\.])B0?6(?:[_\-\.\(]|$)", re.IGNORECASE),
        re.compile(r"(?:^|[_\-\.])B0?7(?:[_\-\.\(]|$)", re.IGNORECASE),
    ],
    "SCL": [re.compile(r"(?:^|[_\-\.])SCL(?:[_\-\.\(]|$)", re.IGNORECASE)],
}

_DRONE_PATTERNS = {
    "B": [re.compile(r"(?:^|[_\-\.])(blue|ms_b|blu)(?:[_\-\.\(]|$)", re.IGNORECASE)],
    "G": [re.compile(r"(?:^|[_\-\.])(green|ms_g|gre)(?:[_\-\.\(]|$)", re.IGNORECASE)],
    "R": [re.compile(r"(?:^|[_\-\.])(red|ms_r)(?:[_\-\.\(]|$)", re.IGNORECASE)],
    "RE": [re.compile(r"(?:^|[_\-\.])(rededge|red_edge|ms_re|reg)(?:[_\-\.\(]|$)", re.IGNORECASE)],
    "NIR": [re.compile(r"(?:^|[_\-\.])(nir|ms_nir)(?:[_\-\.\(]|$)", re.IGNORECASE)],
}


def _gdal_open_safe(path):
    try:
        return gdal.Open(path)
    except Exception:
        return None


def _resolution_rank(path_str):
    """Prioriza 10m > 20m > 60m > sem sufixo em pacotes .SAFE Sentinel-2."""
    low = path_str.lower()
    if "r10m" in low or "_10m" in low:
        return 0
    if "r20m" in low or "_20m" in low:
        return 1
    if "r60m" in low or "_60m" in low:
        return 3
    return 2


def extract_date_ddmmaa_from_text(text):
    """Extrai data DDMMAA a partir de nomes Sentinel-2 (YYYYMMDDTHHMMSS) ou ISO (YYYY-MM-DD)."""
    if not text:
        return None
    s = str(text)
    m_s2 = re.search(r"(20\d{2})(\d{2})(\d{2})T\d{6}", s)
    if m_s2:
        yy, mm, dd = m_s2.group(1)[2:4], m_s2.group(2), m_s2.group(3)
        if 1 <= int(mm) <= 12 and 1 <= int(dd) <= 31:
            return f"{dd}{mm}{yy}"
    m_iso = re.search(r"(20\d{2})[-_](\d{2})[-_](\d{2})", s)
    if m_iso:
        yy, mm, dd = m_iso.group(1)[2:4], m_iso.group(2), m_iso.group(3)
        if 1 <= int(mm) <= 12 and 1 <= int(dd) <= 31:
            return f"{dd}{mm}{yy}"
    m_6 = re.search(r"_(\d{6})(?:[_\.]|$)", s)
    if m_6:
        d6 = m_6.group(1)
        if 1 <= int(d6[:2]) <= 31 and 1 <= int(d6[2:4]) <= 12:
            return d6
    return None


def _parse_sentinel2_mtd_xml_bytes(xml_bytes):
    """Lê BOA_ADD_OFFSET / RADIO_ADD_OFFSET e QUANTIFICATION_VALUE de MTD_MSIL2A.xml / MTD_MSIL1C.xml."""
    boa_offset = None
    quant_val = None
    try:
        root = ET.fromstring(xml_bytes)
        for elem in root.iter():
            tag = elem.tag.split("}")[-1].upper()
            txt = (elem.text or "").strip()
            if not txt:
                continue
            if tag in ("BOA_ADD_OFFSET", "RADIO_ADD_OFFSET") and boa_offset is None:
                try:
                    boa_offset = float(txt)
                except ValueError:
                    pass
            elif tag in ("BOA_QUANTIFICATION_VALUE", "QUANTIFICATION_VALUE") and quant_val is None:
                try:
                    quant_val = float(txt)
                except ValueError:
                    pass
    except Exception:
        pass
    return boa_offset, quant_val


def _list_candidate_files(source_path):
    """Retorna (lista_rasters, lista_xmls_ou_bytes, texto_referencia_data)."""
    raster_entries = []
    xml_payloads = []
    src_str = str(source_path or "").strip()
    if not src_str or not os.path.exists(src_str):
        return raster_entries, xml_payloads, src_str

    if os.path.isfile(src_str) and src_str.lower().endswith(".zip"):
        abs_zip = os.path.abspath(src_str).replace("\\", "/")
        try:
            with zipfile.ZipFile(src_str, "r") as zf:
                for member in sorted(zf.namelist()):
                    if member.endswith("/"):
                        continue
                    low_m = member.lower()
                    base_m = os.path.basename(member)
                    if base_m.upper() in ("MTD_MSIL2A.XML", "MTD_MSIL1C.XML"):
                        try:
                            xml_payloads.append(zf.read(member))
                        except Exception:
                            pass
                    elif low_m.endswith(_VALID_RASTER_EXTS) and not any(tok in low_m for tok in _SKIP_TOKENS):
                        vsi_path = f"/vsizip/{abs_zip}/{member}"
                        raster_entries.append((base_m, vsi_path))
        except Exception:
            pass
        return raster_entries, xml_payloads, os.path.basename(src_str)

    if os.path.isdir(src_str):
        for root_d, _dirs, files in os.walk(src_str):
            for fn in sorted(files):
                full_p = os.path.join(root_d, fn)
                low_f = fn.lower()
                if fn.upper() in ("MTD_MSIL2A.XML", "MTD_MSIL1C.XML"):
                    try:
                        with open(full_p, "rb") as fh:
                            xml_payloads.append(fh.read())
                    except Exception:
                        pass
                elif low_f.endswith(_VALID_RASTER_EXTS) and not any(tok in low_f for tok in _SKIP_TOKENS):
                    raster_entries.append((fn, full_p))
        return raster_entries, xml_payloads, os.path.basename(os.path.normpath(src_str))

    return raster_entries, xml_payloads, os.path.basename(src_str)


def discover_bands_in_source(source_spec):
    """Identifica automaticamente bandas individuais em pasta .SAFE, .zip Copernicus, pasta de bandas ou dict."""
    if isinstance(source_spec, dict):
        bands = {k: source_spec.get(k) for k in ("R", "G", "B", "NIR", "RE", "SCL")}
        joined_nm = " ".join(str(v) for v in bands.values() if v)
        is_s2 = bool(re.search(r"B0?[23458]|S2[AB]|MSIL2A|SCL", joined_nm, re.IGNORECASE))
        return {
            "bands": bands,
            "is_sentinel2": is_s2,
            "boa_offset_xml": None,
            "quantification_xml": 10000.0 if is_s2 else None,
            "detected_date": extract_date_ddmmaa_from_text(joined_nm),
            "source_label": "Bandas Mapeadas",
        }

    raster_entries, xml_payloads, ref_text = _list_candidate_files(source_spec)
    boa_offset_xml = None
    quant_xml = None
    for xb in xml_payloads:
        bo, qv = _parse_sentinel2_mtd_xml_bytes(xb)
        if bo is not None:
            boa_offset_xml = bo
        if qv is not None:
            quant_xml = qv

    bands_s2 = {k: None for k in ("R", "G", "B", "NIR", "RE", "SCL")}
    for slot, pat_list in _S2_PATTERNS.items():
        for pat_idx, pat in enumerate(pat_list):
            matches = [
                (pat_idx, _resolution_rank(full_p), full_p)
                for base_nm, full_p in raster_entries
                if pat.search(os.path.splitext(base_nm)[0])
            ]
            if matches:
                matches.sort(key=lambda it: (it[0], it[1], it[2]))
                bands_s2[slot] = matches[0][2]
                break

    s2_found_cnt = sum(1 for k in ("R", "G", "B", "NIR", "RE") if bands_s2[k])
    if s2_found_cnt >= 2:
        bands = bands_s2
        is_s2 = True
    else:
        bands_drone = {k: None for k in ("R", "G", "B", "NIR", "RE", "SCL")}
        for slot, pat_list in _DRONE_PATTERNS.items():
            for pat in pat_list:
                matches = [
                    full_p
                    for base_nm, full_p in raster_entries
                    if pat.search(os.path.splitext(base_nm)[0])
                    and not (slot == "R" and "edge" in base_nm.lower())
                ]
                if matches:
                    bands_drone[slot] = sorted(matches)[0]
                    break
        bands = bands_drone
        is_s2 = False

    detected_date = extract_date_ddmmaa_from_text(ref_text)
    if not detected_date:
        for _, full_p in raster_entries:
            detected_date = extract_date_ddmmaa_from_text(full_p)
            if detected_date:
                break

    return {
        "bands": bands,
        "is_sentinel2": is_s2,
        "boa_offset_xml": boa_offset_xml,
        "quantification_xml": quant_xml,
        "detected_date": detected_date,
        "source_label": ref_text or "Bandas Individuais",
    }


def _make_gis_srs_from_wkt(wkt_str):
    srs = osr.SpatialReference()
    if wkt_str:
        srs.ImportFromWkt(wkt_str)
    if hasattr(osr, "OAMS_TRADITIONAL_GIS_ORDER"):
        srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return srs


def transform_bbox_traditional(bbox_xy, src_wkt, dst_wkt):
    """Transforma bbox (xmin, ymin, xmax, ymax) garantindo ordem tradicional X,Y (GDAL 3/4)."""
    xmin, ymin, xmax, ymax = [float(v) for v in bbox_xy]
    if not src_wkt or not dst_wkt:
        return (xmin, ymin, xmax, ymax)
    src_srs = _make_gis_srs_from_wkt(src_wkt)
    dst_srs = _make_gis_srs_from_wkt(dst_wkt)
    if src_srs.IsSame(dst_srs):
        return (xmin, ymin, xmax, ymax)
    ct = osr.CoordinateTransformation(src_srs, dst_srs)
    corners = [
        ct.TransformPoint(xmin, ymin),
        ct.TransformPoint(xmin, ymax),
        ct.TransformPoint(xmax, ymin),
        ct.TransformPoint(xmax, ymax),
    ]
    xs = [c[0] for c in corners]
    ys = [c[1] for c in corners]
    return (min(xs), min(ys), max(xs), max(ys))


def compute_roi_bounds_in_raster_crs(vector_bbox_xy, vector_wkt, target_wkt, margin_m=30.0):
    """Transforma extensão do vetor para o CRS do raster e aplica margem de segurança."""
    xmin, ymin, xmax, ymax = transform_bbox_traditional(vector_bbox_xy, vector_wkt, target_wkt)
    dst_srs = _make_gis_srs_from_wkt(target_wkt)
    if dst_srs.IsGeographic():
        lat_c = 0.5 * (ymin + ymax)
        m_deg_y = float(margin_m) / 110540.0
        cos_l = max(0.1, math.cos(math.radians(lat_c)))
        m_deg_x = float(margin_m) / (111320.0 * cos_l)
        return (xmin - m_deg_x, ymin - m_deg_y, xmax + m_deg_x, ymax + m_deg_y)
    return (xmin - float(margin_m), ymin - float(margin_m), xmax + float(margin_m), ymax + float(margin_m))


def _dataset_bounds(ds):
    gt = ds.GetGeoTransform()
    c, r = ds.RasterXSize, ds.RasterYSize
    x0 = gt[0]
    x1 = gt[0] + c * gt[1]
    y0 = gt[3]
    y1 = gt[3] + r * gt[5]
    return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))


def build_aligned_multiband_vrt(discovered_info, tmp_ws, roi_bounds_ref=None):
    """Constrói stack.vrt alinhado em maior resolução (NearestNeighbour) e scl.vrt opcional."""
    bands_dict = discovered_info.get("bands", {}) if isinstance(discovered_info, dict) else {}
    spectral_order = ["R", "G", "B", "NIR", "RE"]
    present = [(k, bands_dict[k]) for k in spectral_order if bands_dict.get(k)]
    if not present:
        raise ValueError("Nenhuma banda espectral válida localizada na fonte de entrada.")

    # Escolhe banda de referência de maior resolução (menor pixel)
    ref_path = None
    ref_wkt = ""
    ref_bounds = None
    best_px = float("inf")
    for _k, p in present:
        d = _gdal_open_safe(p)
        if d is None:
            continue
        gt = d.GetGeoTransform()
        px_sz = abs(gt[1]) if gt and gt[1] != 0 else float("inf")
        if px_sz < best_px:
            best_px = px_sz
            ref_path = p
            ref_wkt = d.GetProjection()
            ref_bounds = _dataset_bounds(d)
        d = None

    if not ref_path or ref_bounds is None:
        raise ValueError("Não foi possível abrir as bandas espectrais informadas com GDAL.")

    ref_srs = _make_gis_srs_from_wkt(ref_wkt)
    aligned_paths = []
    band_slot_map = {"R": 0, "G": 0, "B": 0, "NIR": 0, "RE": 0}

    for slot_idx, (k_band, p_band) in enumerate(present, start=1):
        d_b = _gdal_open_safe(p_band)
        if d_b is None:
            raise ValueError(f"Falha ao abrir banda {k_band}: {p_band}")
        b_wkt = d_b.GetProjection()
        d_b = None

        use_path = p_band
        if ref_wkt and b_wkt:
            b_srs = _make_gis_srs_from_wkt(b_wkt)
            if not b_srs.IsSame(ref_srs):
                warped_vrt = os.path.join(tmp_ws, f"_reproj_{k_band}.vrt")
                wds = gdal.Warp(warped_vrt, p_band, format="VRT", dstSRS=ref_wkt, resampleAlg="near")
                if wds is None:
                    raise ValueError(f"Falha ao reprojetar banda {k_band} para o CRS de referência.")
                wds = None
                use_path = warped_vrt

        aligned_paths.append(use_path)
        band_slot_map[k_band] = slot_idx

    eff_bounds = None
    if roi_bounds_ref is not None:
        ix0 = max(ref_bounds[0], float(roi_bounds_ref[0]))
        iy0 = max(ref_bounds[1], float(roi_bounds_ref[1]))
        ix1 = min(ref_bounds[2], float(roi_bounds_ref[2]))
        iy1 = min(ref_bounds[3], float(roi_bounds_ref[3]))
        if ix1 > ix0 and iy1 > iy0:
            eff_bounds = (ix0, iy0, ix1, iy1)

    vrt_path = os.path.join(tmp_ws, "stack.vrt")
    vrt_kwargs = {
        "separate": True,
        "resolution": "highest",
        "resampleAlg": "nearest",
    }
    if eff_bounds is not None:
        vrt_kwargs["outputBounds"] = eff_bounds

    vds = gdal.BuildVRT(vrt_path, aligned_paths, **vrt_kwargs)
    if vds is None:
        raise ValueError("Falha ao construir Raster Virtual (GDAL BuildVRT) a partir das bandas.")
    out_cols = vds.RasterXSize
    out_rows = vds.RasterYSize
    out_bounds = _dataset_bounds(vds)
    out_wkt = vds.GetProjection() or ref_wkt
    vds = None

    scl_vrt_path = None
    scl_src = bands_dict.get("SCL")
    if scl_src:
        scl_vrt_cand = os.path.join(tmp_ws, "scl_aligned.vrt")
        scl_ds = gdal.Warp(
            scl_vrt_cand,
            scl_src,
            format="VRT",
            dstSRS=out_wkt if out_wkt else None,
            outputBounds=out_bounds,
            width=out_cols,
            height=out_rows,
            resampleAlg="near",
        )
        if scl_ds is not None:
            scl_ds = None
            scl_vrt_path = scl_vrt_cand

    return vrt_path, band_slot_map, scl_vrt_path


def read_scl_valid_mask(scl_vrt_path, target_shape=None):
    """Lê camada SCL alinhada e retorna (máscara booleana de superfície válida, % de nuvem/sombra/inválido)."""
    if not scl_vrt_path:
        return None, 0.0
    sds = _gdal_open_safe(scl_vrt_path)
    if sds is None:
        return None, 0.0
    try:
        bnd = sds.GetRasterBand(1)
        if target_shape is not None:
            rows, cols = int(target_shape[0]), int(target_shape[1])
            arr = bnd.ReadAsArray(buf_xsize=cols, buf_ysize=rows)
        else:
            arr = bnd.ReadAsArray()
        if arr is None or arr.size == 0:
            return None, 0.0
        invalid = np.isin(arr, SCL_INVALID_CLASSES)
        valid_mask = ~invalid
        # Calcula % de nuvens/sombras (3,8,9,10,11) sobre pixels não-NoData (arr != 0)
        non_nd = arr != 0
        cloud_only = np.isin(arr, (1, 3, 8, 9, 10, 11))
        denom = int(np.sum(non_nd))
        cloud_pct = (float(np.sum(cloud_only & non_nd)) * 100.0 / float(denom)) if denom > 0 else 0.0
        return valid_mask, round(cloud_pct, 2)
    finally:
        sds = None
