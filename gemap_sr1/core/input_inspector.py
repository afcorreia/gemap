# -*- coding: utf-8 -*-
"""Inspetor Pré-Voo (Pre-Flight QA) para validação rápida (< 50 ms) de SRC,
densidade de pixels (GSD vs parcelas), integridade radiométrica, nuvens (SCL) e NoData."""
import math
import os
from xml.sax.saxutils import escape as _esc
import numpy as np
from osgeo import gdal, ogr, osr

from .band_stacker import (
    SCL_INVALID_CLASSES,
    discover_bands_in_source,
    transform_bbox_traditional,
)
from .raster_ops import format_date_ddmmaaaa

try:
    from qgis.core import QgsRasterLayer, QgsVectorLayer
    HAS_QGIS_LAYERS = True
except ImportError:
    QgsRasterLayer = None
    QgsVectorLayer = None
    HAS_QGIS_LAYERS = False


_DTYPE_NAMES = {
    gdal.GDT_Byte: "Byte (8-bit)",
    gdal.GDT_UInt16: "UInt16 (16-bit)",
    gdal.GDT_Int16: "Int16 (16-bit)",
    gdal.GDT_UInt32: "UInt32 (32-bit)",
    gdal.GDT_Int32: "Int32 (32-bit)",
    gdal.GDT_Float32: "Float32",
    gdal.GDT_Float64: "Float64",
}

_PRESET_REQUIRED_BANDS = {
    0: (1, 2, 3, 0, 0),
    1: (1, 2, 0, 3, 4),
    2: (4, 3, 2, 8, 9),
    3: (3, 2, 1, 7, 5),
    4: (1, 2, 3, 0, 0),
}

SENSOR_PRESET_LABELS_PT = {
    0: "VANT / Drone RGB (WebODM)",
    1: "VANT Multiespectral (RGN / MS)",
    2: "Satélite Sentinel-2 L2A (BOA 10000)",
    3: "VANT Multiespectral (Metashape 8 Bandas)",
    4: "Sensor Multibanda Customizado",
}

_QA_STATUS_LABELS_PT = {
    "ok": "Aprovada (Pré-Voo OK)",
    "warn": "Aprovada com Alertas",
    "error": "Bloqueio Crítico",
    "info": "Inspeção Parcial",
}


def _gdal_open_safe(path):
    try:
        return gdal.Open(path)
    except Exception:
        return None


def _extract_srs_info(wkt_str):
    srs = osr.SpatialReference()
    if not wkt_str or not str(wkt_str).strip():
        return None, False, "Sem SRC"
    try:
        srs.ImportFromWkt(wkt_str)
        if hasattr(osr, "OAMS_TRADITIONAL_GIS_ORDER"):
            srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        try:
            srs.AutoIdentifyEPSG()
        except Exception:
            pass
        auth_n = srs.GetAuthorityName(None)
        auth_c = srs.GetAuthorityCode(None)
        authid = f"{auth_n}:{auth_c}" if (auth_n and auth_c) else (srs.GetName() or "CRS Projetado")
        return srs, bool(srs.IsGeographic()), authid
    except Exception:
        return None, False, "SRC Inválido"


def _extract_vector_info(vector_source):
    """Extrai (bbox_xy, wkt, is_geo, feat_count, median_area_m2) de QgsVectorLayer ou caminho OGR."""
    if vector_source is None:
        return None

    if HAS_QGIS_LAYERS and isinstance(vector_source, QgsVectorLayer):
        if not vector_source.isValid():
            return None
        fcnt = int(vector_source.featureCount())
        if fcnt <= 0:
            return {"count": 0, "bbox": None, "wkt": "", "median_area_m2": 0.0}
        ext = vector_source.extent()
        bbox = (float(ext.xMinimum()), float(ext.yMinimum()), float(ext.xMaximum()), float(ext.yMaximum()))
        wkt = vector_source.crs().toWkt() if vector_source.crs().isValid() else ""
        is_geo = bool(vector_source.crs().isValid() and vector_source.crs().isGeographic())
        lat_c = 0.5 * (bbox[1] + bbox[3])
        deg2_to_m2 = (111320.0 * max(0.1, math.cos(math.radians(lat_c)))) * 110540.0
        areas = []
        for idx_f, ft in enumerate(vector_source.getFeatures()):
            if idx_f >= 200:
                break
            g = ft.geometry()
            if g and not g.isEmpty():
                a = float(g.area())
                if a > 0:
                    areas.append(a * deg2_to_m2 if is_geo else a)
        med_a = float(np.median(areas)) if areas else 0.0
        return {"count": fcnt, "bbox": bbox, "wkt": wkt, "is_geo": is_geo, "median_area_m2": med_a}

    if isinstance(vector_source, str) and vector_source.strip():
        parts = vector_source.split("|layername=")
        fpath = parts[0]
        lname = parts[1] if len(parts) > 1 else None
        if not os.path.exists(fpath):
            return None
        try:
            ods = ogr.Open(fpath)
        except Exception:
            ods = None
        if ods is None:
            return None
        try:
            lyr = ods.GetLayerByName(lname) if lname else ods.GetLayer(0)
            if lyr is None:
                return None
            fcnt = int(lyr.GetFeatureCount())
            if fcnt <= 0:
                return {"count": 0, "bbox": None, "wkt": "", "median_area_m2": 0.0}
            # OGR GetExtent retorna (minX, maxX, minY, maxY)
            o_ext = lyr.GetExtent()
            bbox = (float(o_ext[0]), float(o_ext[2]), float(o_ext[1]), float(o_ext[3]))
            srs = lyr.GetSpatialRef()
            wkt = srs.ExportToWkt() if srs else ""
            is_geo = bool(srs and srs.IsGeographic())
            lat_c = 0.5 * (bbox[1] + bbox[3])
            deg2_to_m2 = (111320.0 * max(0.1, math.cos(math.radians(lat_c)))) * 110540.0
            areas = []
            lyr.ResetReading()
            for idx_f in range(min(fcnt, 200)):
                ft = lyr.GetNextFeature()
                if ft is None:
                    break
                geom = ft.GetGeometryRef()
                if geom is not None:
                    a = float(geom.GetArea())
                    if a > 0:
                        areas.append(a * deg2_to_m2 if is_geo else a)
            med_a = float(np.median(areas)) if areas else 0.0
            return {"count": fcnt, "bbox": bbox, "wkt": wkt, "is_geo": is_geo, "median_area_m2": med_a}
        finally:
            ods = None
    return None


def _compute_read_window(ds, roi_bbox_in_ds_crs):
    """Converte bbox de interseção em janela de pixels (xoff, yoff, xsize, ysize)."""
    cols, rows = ds.RasterXSize, ds.RasterYSize
    if roi_bbox_in_ds_crs is None:
        return 0, 0, cols, rows
    gt = ds.GetGeoTransform()
    if not gt or gt[1] == 0 or gt[5] == 0:
        return 0, 0, cols, rows
    ix0, iy0, ix1, iy1 = roi_bbox_in_ds_crs
    c0 = int(math.floor((ix0 - gt[0]) / gt[1]))
    c1 = int(math.ceil((ix1 - gt[0]) / gt[1]))
    r0 = int(math.floor((iy1 - gt[3]) / gt[5]))
    r1 = int(math.ceil((iy0 - gt[3]) / gt[5]))
    xoff = max(0, min(cols - 1, min(c0, c1)))
    xend = max(xoff + 1, min(cols, max(c0, c1)))
    yoff = max(0, min(rows - 1, min(r0, r1)))
    yend = max(yoff + 1, min(rows, max(r0, r1)))
    return xoff, yoff, max(1, xend - xoff), max(1, yend - yoff)


def inspect_inputs(
    raster_source=None,
    input_mode="multiband",
    vector_source=None,
    sensor_preset=0,
    profile_code=0,
    edge_buffer_m=0.0,
    weed_min_cm2=25.0,
    band_number=1,
):
    """Executa diagnóstico pré-voo (< 50 ms) das entradas raster/bandas e polígono de parcelas/talhões."""
    issues = []
    metrics = {
        "gsd_x_m": None,
        "gsd_y_m": None,
        "px_area_m2": None,
        "crs_authid": "N/D",
        "is_geographic": False,
        "band_count": 0,
        "dtype_name": "N/D",
        "est_px_per_plot": None,
        "nodata_pct": 0.0,
        "cloud_pct": None,
        "saturation_pct": 0.0,
        "est_ram_mb": 0.0,
        "discovered_bands": [],
        "has_scl": False,
        "is_sentinel2": False,
        "width_px": 0,
        "height_px": 0,
        "source_name": "",
        "source_path": "",
    }
    auto_adj = {
        "boa_offset": 0.0,
        "detected_date_ddmmaa": None,
        "disable_spatial_filters": False,
        "use_all_touched": False,
        "thermal_conversion_mode": None,
        "sensor_preset_hint": None,
    }

    def add_issue(level, category, message, suggestion=""):
        issues.append({
            "level": level,
            "category": category,
            "message": message,
            "suggestion": suggestion,
        })

    if raster_source is None or (isinstance(raster_source, str) and not raster_source.strip()):
        add_issue("info", "Entrada", "Nenhum raster ou pasta de bandas selecionado.", "Selecione uma fonte na Etapa 1.")
        return {
            "status": "info",
            "summary_line": "Selecione um raster ou pasta de bandas para diagnóstico.",
            "issues": issues,
            "metrics": metrics,
            "auto_adjustments": auto_adj,
        }

    eff_mode = "thermal" if (input_mode == "multiband" and int(profile_code) == 8) else str(input_mode)
    discovered = None
    inspect_path = None
    scl_path = None

    if eff_mode == "bands_folder":
        src_clean_p = str(raster_source or "").strip()
        metrics["source_path"] = src_clean_p
        metrics["source_name"] = os.path.basename(os.path.normpath(src_clean_p)) if src_clean_p else ""
        discovered = discover_bands_in_source(raster_source)
        bands_d = discovered.get("bands", {})
        found_keys = [k for k in ("R", "G", "B", "NIR", "RE") if bands_d.get(k)]
        metrics["discovered_bands"] = found_keys
        metrics["is_sentinel2"] = bool(discovered.get("is_sentinel2"))
        metrics["has_scl"] = bool(bands_d.get("SCL"))
        auto_adj["detected_date_ddmmaa"] = discovered.get("detected_date")
        if discovered.get("is_sentinel2"):
            auto_adj["sensor_preset_hint"] = 2
        elif "NIR" in found_keys:
            auto_adj["sensor_preset_hint"] = 1
        if discovered.get("boa_offset_xml") is not None:
            auto_adj["boa_offset"] = float(discovered["boa_offset_xml"])

        if len(found_keys) < 2:
            add_issue(
                "error",
                "Bandas",
                f"Menos de 2 bandas espectrais localizadas na fonte informada (encontradas: {', '.join(found_keys) or 'nenhuma'}).",
                "Aponte para uma pasta .SAFE, um .zip do Copernicus Browser ou uma pasta contendo arquivos B02/B03/B04/B08/B05 ou MS_G/MS_R/MS_RE/MS_NIR.",
            )
            return {
                "status": "error",
                "summary_line": "🔴 Bandas insuficientes na pasta/ZIP selecionado.",
                "issues": issues,
                "metrics": metrics,
                "auto_adjustments": auto_adj,
            }
        # Seleciona banda de referência (preferência para R ou NIR de maior resolução)
        best_px = float("inf")
        for k_b in found_keys:
            p_cand = bands_d[k_b]
            d_tmp = _gdal_open_safe(p_cand)
            if d_tmp is not None:
                gt_t = d_tmp.GetGeoTransform()
                px_t = abs(gt_t[1]) if gt_t and gt_t[1] != 0 else float("inf")
                if px_t < best_px:
                    best_px = px_t
                    inspect_path = p_cand
                d_tmp = None
        scl_path = bands_d.get("SCL")
    else:
        if HAS_QGIS_LAYERS and isinstance(raster_source, QgsRasterLayer):
            if not raster_source.isValid():
                add_issue("error", "Entrada", "A camada raster selecionada é inválida.", "Recarregue o arquivo no QGIS.")
                return {
                    "status": "error",
                    "summary_line": "🔴 Camada raster inválida.",
                    "issues": issues,
                    "metrics": metrics,
                    "auto_adjustments": auto_adj,
                }
            inspect_path = raster_source.dataProvider().dataSourceUri().split("|")[0]
        else:
            inspect_path = str(raster_source).split("|")[0]
        src_clean_p = str(inspect_path or "").strip()
        metrics["source_path"] = src_clean_p
        metrics["source_name"] = os.path.basename(os.path.normpath(src_clean_p)) if src_clean_p else ""

    ds = _gdal_open_safe(inspect_path)
    if ds is None:
        add_issue(
            "error",
            "Entrada",
            f"Não foi possível abrir o raster com GDAL: {os.path.basename(str(inspect_path or ''))}",
            "Verifique se o arquivo existe e não está corrompido.",
        )
        return {
            "status": "error",
            "summary_line": "🔴 Falha ao abrir o raster com GDAL.",
            "issues": issues,
            "metrics": metrics,
            "auto_adjustments": auto_adj,
        }

    try:
        cols, rows = ds.RasterXSize, ds.RasterYSize
        metrics["width_px"] = int(cols)
        metrics["height_px"] = int(rows)
        nbands = ds.RasterCount
        wkt = ds.GetProjection() or ""
        gt = ds.GetGeoTransform()
        b_idx_check = max(1, min(nbands, int(band_number))) if eff_mode == "precomputed_index" else 1
        bnd1 = ds.GetRasterBand(b_idx_check)
        dtype = bnd1.DataType
        nd_val = bnd1.GetNoDataValue()

        metrics["band_count"] = len(metrics["discovered_bands"]) if eff_mode == "bands_folder" else nbands
        metrics["dtype_name"] = _DTYPE_NAMES.get(dtype, f"GDAL({dtype})")

        # 1. Georreferenciamento e SRC
        is_default_gt = (not gt) or (tuple(gt) == (0.0, 1.0, 0.0, 0.0, 0.0, 1.0))
        if (not wkt.strip()) and is_default_gt:
            add_issue(
                "error",
                "SRC",
                "Imagem sem georreferenciamento / ortorretificação (SRC e GeoTransform ausentes).",
                "Não utilize fotos individuais brutas de drone (ex.: DJI_0001.JPG); importe um ortomosaico georreferenciado.",
            )

        srs, is_geo, authid = _extract_srs_info(wkt)
        metrics["crs_authid"] = authid
        metrics["is_geographic"] = is_geo

        x0 = gt[0]
        x1 = gt[0] + cols * gt[1]
        y0 = gt[3]
        y1 = gt[3] + rows * gt[5]
        r_bbox = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))

        if is_geo:
            lat_c = 0.5 * (r_bbox[1] + r_bbox[3])
            gsd_x_m = abs(gt[1]) * 111320.0 * max(0.1, math.cos(math.radians(lat_c)))
            gsd_y_m = abs(gt[5]) * 110540.0
            add_issue(
                "warn",
                "SRC",
                f"Raster em coordenadas geográficas ({authid}, em graus).",
                "O recuo de bordadura será aplicado automaticamente em projeção métrica UTM antes de cruzar com o raster.",
            )
        else:
            gsd_x_m = abs(gt[1]) if gt and gt[1] != 0 else 0.0
            gsd_y_m = abs(gt[5]) if gt and gt[5] != 0 else 0.0

        px_area_m2 = max(1e-10, gsd_x_m * gsd_y_m)
        metrics["gsd_x_m"] = gsd_x_m
        metrics["gsd_y_m"] = gsd_y_m
        metrics["px_area_m2"] = px_area_m2

        if gsd_x_m >= 1.0:
            auto_adj["disable_spatial_filters"] = True

        # 2. Sobreposição Espacial e Densidade (Raster x Parcelas)
        vec_info = _extract_vector_info(vector_source)
        roi_bbox = None
        if vec_info is not None:
            if vec_info["count"] == 0:
                add_issue("error", "Densidade", "A camada de parcelas/talhões está vazia (0 feições).", "Selecione uma camada poligonal válida.")
            elif vec_info["bbox"] is not None:
                vb_in_r = transform_bbox_traditional(vec_info["bbox"], vec_info["wkt"], wkt)
                ix0 = max(r_bbox[0], vb_in_r[0])
                iy0 = max(r_bbox[1], vb_in_r[1])
                ix1 = min(r_bbox[2], vb_in_r[2])
                iy1 = min(r_bbox[3], vb_in_r[3])
                if ix1 <= ix0 or iy1 <= iy0:
                    add_issue(
                        "error",
                        "SRC",
                        "A camada de parcelas/talhões não intercepta espacialmente a área da imagem.",
                        "Verifique se o fuso UTM / SRC das parcelas corresponde ao local da imagem.",
                    )
                else:
                    roi_bbox = (ix0, iy0, ix1, iy1)
                    med_a = vec_info["median_area_m2"]
                    if med_a > 0 and px_area_m2 > 0:
                        side_eff = max(0.0, math.sqrt(med_a) - 2.0 * max(0.0, float(edge_buffer_m)))
                        eff_area_m2 = side_eff * side_eff
                        est_px = eff_area_m2 / px_area_m2
                        metrics["est_px_per_plot"] = round(est_px, 1)
                        if est_px < 0.8:
                            add_issue(
                                "error",
                                "Densidade",
                                f"Resolução espacial insuficiente: parcela útil (~{eff_area_m2:.1f} m²) é menor que 1 pixel ({px_area_m2:.1f} m²/px).",
                                "Use uma imagem de maior resolução (VANT) ou talhões maiores compatíveis com o GSD.",
                            )
                        elif est_px < 15.0:
                            auto_adj["disable_spatial_filters"] = True
                            if est_px < 9.0:
                                auto_adj["use_all_touched"] = True
                            add_issue(
                                "warn",
                                "Densidade",
                                f"Baixa densidade amostral (~{est_px:.1f} px/parcela).",
                                "Filtros Mediana/Sieve serão desativados automaticamente para preservar os pixels úteis.",
                            )

        if int(profile_code) == 7 and eff_mode != "precomputed_index":
            px_area_cm2 = px_area_m2 * 10000.0
            if gsd_x_m >= 0.50:
                add_issue(
                    "error",
                    "Densidade",
                    f"Detecção isolada de plantas daninhas requer ortofoto de alta resolução (< 50 cm/px); GSD atual é {gsd_x_m:.2f} m/px.",
                    "Utilize imagem de drone para a ferramenta 02C (Plantas Daninhas).",
                )
            elif px_area_cm2 > float(weed_min_cm2):
                add_issue(
                    "warn",
                    "Densidade",
                    f"Área mínima de foco ({weed_min_cm2:.0f} cm²) é menor que 1 pixel da imagem ({px_area_cm2:.1f} cm²).",
                    "Aumente a área mínima de planta/foco ou utilize voo em menor altura.",
                )

        # Estimativa de RAM na região a ser processada
        wx, wy, ww, wh = _compute_read_window(ds, roi_bbox)
        est_ram_mb = (float(ww) * float(wh) * max(1, metrics["band_count"]) * 4.0 * 4.5) / (1024.0 * 1024.0)
        metrics["est_ram_mb"] = round(est_ram_mb, 1)
        if roi_bbox is None and est_ram_mb > 2500.0:
            add_issue(
                "warn",
                "Desempenho",
                f"Raster extenso sem camada de recorte (consumo estimado de RAM: ~{est_ram_mb / 1024.0:.1f} GB).",
                "Informe uma camada de parcelas/talhões na Etapa 1 para recortar a área de estudo antes do cálculo.",
            )

        # 3. Verificação Radiométrica Decimada (256x256 na ROI)
        bx = max(1, min(256, ww))
        by = max(1, min(256, wh))
        sample = bnd1.ReadAsArray(wx, wy, ww, wh, buf_xsize=bx, buf_ysize=by).astype(np.float32)
        if nd_val is not None:
            sample = np.where(sample == nd_val, np.nan, sample)
        sample = np.where(sample <= -9000.0, np.nan, sample)

        if eff_mode == "precomputed_index":
            if nbands in (3, 4) and dtype == gdal.GDT_Byte:
                add_issue(
                    "error",
                    "Radiometria",
                    f"Falso índice detectado: imagem visual colorida com {nbands} bandas de 8 bits (RGB/RGBA).",
                    "No WebODM, Pix4D ou Copernicus Browser, exporte o índice na aba 'Analytical' como GeoTIFF monobanda Float32 ou Int16.",
                )
        elif eff_mode == "thermal":
            if dtype == gdal.GDT_Byte or (nbands in (3, 4) and dtype == gdal.GDT_Byte):
                add_issue(
                    "error",
                    "Radiometria",
                    "Imagem termal de 8 bits sem temperatura radiométrica real.",
                    "Exporte o ortomosaico termal radiométrico (1 banda Float32 em Celsius ou UInt16 em Centikelvin/Decikelvin).",
                )
            else:
                fin_t = sample[np.isfinite(sample)]
                if fin_t.size > 0:
                    p5, p95 = [float(x) for x in np.percentile(fin_t, [5, 95])]
                    if -25.0 <= p5 and p95 <= 85.0:
                        auto_adj["thermal_conversion_mode"] = 0
                    elif 24000.0 <= p5 and p95 <= 36000.0:
                        auto_adj["thermal_conversion_mode"] = 1
                    elif 2400.0 <= p5 and p95 <= 3600.0:
                        auto_adj["thermal_conversion_mode"] = 2
        elif eff_mode == "multiband":
            req_b = _PRESET_REQUIRED_BANDS.get(int(sensor_preset), (1, 2, 3, 0, 0))
            max_req = max(req_b)
            if max_req > nbands:
                if nbands >= 3:
                    auto_adj["sensor_preset_hint"] = 0
                add_issue(
                    "warn",
                    "Radiometria",
                    f"O preset de sensor selecionado espera até a banda {max_req}, mas o raster possui apenas {nbands} banda(s).",
                    "Ajuste o seletor de Sensor na Etapa 2 (ex.: RGB WebODM para imagens de 3 bandas) ou mapeie as bandas manualmente.",
                )

        # Verifica NoData e Saturação na amostra decimada
        tot_s = int(sample.size)
        if eff_mode in ("multiband", "bands_folder") and nd_val is None and dtype in (gdal.GDT_Byte, gdal.GDT_UInt16):
            # Em cenas inteiras sem NoData explícito, 0 é borda típica em banda isolada Sentinel-2
            if eff_mode == "bands_folder" and discovered and discovered.get("is_sentinel2"):
                sample = np.where(sample == 0.0, np.nan, sample)
        fin = sample[np.isfinite(sample)]
        nodata_pct = (1.0 - (float(fin.size) / float(max(1, tot_s)))) * 100.0
        metrics["nodata_pct"] = round(nodata_pct, 1)

        if nodata_pct >= 99.5:
            add_issue(
                "error",
                "Cobertura",
                "Praticamente 100% dos pixels na área avaliada são NoData.",
                "Verifique o recorte da imagem e a sobreposição com a camada de parcelas.",
            )
        elif nodata_pct > 25.0:
            add_issue(
                "warn",
                "Cobertura",
                f"Alta fração de pixels NoData na área ({nodata_pct:.1f}%).",
                "Parcelas sobre bordas vazias podem apresentar estatísticas nulas.",
            )

        if fin.size > 0 and eff_mode in ("multiband", "bands_folder"):
            if dtype == gdal.GDT_Byte:
                sat_pct = float(np.sum(fin >= 254.0)) * 100.0 / float(fin.size)
            elif dtype == gdal.GDT_UInt16:
                sat_pct = float(np.sum(fin >= 65500.0)) * 100.0 / float(fin.size)
            else:
                sat_pct = 0.0
            metrics["saturation_pct"] = round(sat_pct, 1)
            if sat_pct > 8.0:
                add_issue(
                    "warn",
                    "Radiometria",
                    f"Superexposição radiométrica detectada ({sat_pct:.1f}% dos pixels saturados).",
                    "Pixels saturados podem achatar os índices espectrais nas áreas mais claras.",
                )

            # Heurística de Offset BOA -1000 em Sentinel-2 UInt16 quando não há MTD_MSIL2A.xml
            is_s2_ctx = (int(sensor_preset) == 2) or (discovered is not None and discovered.get("is_sentinel2"))
            if is_s2_ctx and dtype == gdal.GDT_UInt16 and auto_adj["boa_offset"] == 0.0:
                p05 = float(np.percentile(fin, 0.5))
                fmax = float(np.max(fin))
                if 850.0 <= p05 <= 2500.0 and fmax > 1200.0:
                    auto_adj["boa_offset"] = -1000.0

            if auto_adj["boa_offset"] < 0:
                add_issue(
                    "info",
                    "Radiometria",
                    f"Offset radiométrico Sentinel-2 detectado (BOA_ADD_OFFSET = {int(auto_adj['boa_offset'])} DN).",
                    "Será compensado automaticamente antes da divisão por 10000 para preservar a acurácia de NDVI/OSAVI.",
                )

        # 4. Nuvens/Sombras na camada SCL (Copernicus Sentinel-2 L2A)
        if scl_path:
            sds = _gdal_open_safe(scl_path)
            if sds is not None:
                try:
                    swx, swy, sww, swh = _compute_read_window(sds, roi_bbox)
                    sbx = max(1, min(256, sww))
                    sby = max(1, min(256, swh))
                    s_arr = sds.GetRasterBand(1).ReadAsArray(swx, swy, sww, swh, buf_xsize=sbx, buf_ysize=sby)
                    if s_arr is not None and s_arr.size > 0:
                        non_zero = s_arr != 0
                        denom = int(np.sum(non_zero))
                        if denom > 0:
                            cld = np.isin(s_arr, (1, 3, 8, 9, 10, 11)) & non_zero
                            c_pct = round(float(np.sum(cld)) * 100.0 / float(denom), 1)
                            metrics["cloud_pct"] = c_pct
                            if c_pct >= 95.0:
                                add_issue(
                                    "error",
                                    "Cobertura",
                                    f"Área quase totalmente encoberta por nuvens/sombras na camada SCL ({c_pct:.1f}%).",
                                    "Escolha outra data livre de nuvens no Copernicus Browser.",
                                )
                            elif c_pct >= 10.0:
                                add_issue(
                                    "warn",
                                    "Cobertura",
                                    f"Nuvens/sombras detectadas na camada SCL ({c_pct:.1f}% da área).",
                                    "A máscara automática SCL removerá esses pixels antes das estatísticas.",
                                )
                finally:
                    sds = None
    finally:
        ds = None

    has_err = any(it["level"] == "error" for it in issues)
    has_warn = any(it["level"] == "warn" for it in issues)
    status = "error" if has_err else ("warn" if has_warn else "ok")

    # Constrói linha-resumo compacta para a Etapa 1
    icon = "🔴" if status == "error" else ("🟡" if status == "warn" else "🟢")
    gsd_str = (
        f"{metrics['gsd_x_m'] * 100.0:.1f} cm/px"
        if (metrics["gsd_x_m"] is not None and metrics["gsd_x_m"] < 1.0)
        else (f"{metrics['gsd_x_m']:.1f} m/px" if metrics["gsd_x_m"] is not None else "GSD N/D")
    )
    parts = [f"{icon} {gsd_str}", metrics["crs_authid"], f"{metrics['band_count']}b {metrics['dtype_name'].split()[0]}"]
    if metrics["est_px_per_plot"] is not None:
        parts.append(f"~{metrics['est_px_per_plot']:.0f} px/parc")
    if metrics["cloud_pct"] is not None:
        parts.append(f"Nuvens {metrics['cloud_pct']:.0f}%")
    if auto_adj["boa_offset"] < 0:
        parts.append("BOA -1000")

    if has_err:
        first_err = next(it["message"] for it in issues if it["level"] == "error")
        summary_line = f"🔴 {first_err}"
    else:
        summary_line = " • ".join(parts)

    return {
        "status": status,
        "summary_line": summary_line,
        "issues": issues,
        "metrics": metrics,
        "auto_adjustments": auto_adj,
    }


def build_qa_summary_dict(
    qa_rep,
    input_mode="",
    sensor_preset="",
    source_path="",
    derived_raster_path="",
    scl_applied=False,
):
    """Consolida o diagnóstico de inspect_inputs() em (raster_source, qa_summary_enriched)
    para gravação no ReportBundle JSON e exibição na Prancha Cartográfica / Relatório."""
    rep = qa_rep if isinstance(qa_rep, dict) else {}
    metrics = dict(rep.get("metrics") or {})
    adj = dict(rep.get("auto_adjustments") or {})
    issues = list(rep.get("issues") or [])
    status = str(rep.get("status") or "info").strip().lower()
    if status not in _QA_STATUS_LABELS_PT:
        status = "info"

    sp_int = None
    sp_custom_label = ""
    if isinstance(sensor_preset, bool):
        sp_int = None
    elif isinstance(sensor_preset, int):
        sp_int = sensor_preset
    elif isinstance(sensor_preset, str) and sensor_preset.strip():
        sp_txt = sensor_preset.strip()
        if sp_txt.isdigit():
            sp_int = int(sp_txt)
        else:
            sp_custom_label = sp_txt

    mode_low = str(input_mode or "").strip().lower()
    src_p = str(source_path or metrics.get("source_path") or "").strip()
    src_nm = (
        os.path.basename(os.path.normpath(src_p))
        if src_p
        else str(metrics.get("source_name") or "").strip()
    )
    der_p = str(derived_raster_path or "").strip()
    der_nm = os.path.basename(os.path.normpath(der_p)) if der_p else ""

    gsd_x = metrics.get("gsd_x_m")
    try:
        gsd_f = float(gsd_x) if gsd_x is not None else None
    except Exception:
        gsd_f = None

    is_s2 = bool(metrics.get("is_sentinel2") or sp_int == 2)
    if is_s2 or (gsd_f is not None and gsd_f >= 3.0):
        platform_hint = "Orbital / Satélite"
    elif gsd_f is not None and gsd_f < 0.50:
        platform_hint = "VANT / Drone"
    elif gsd_f is not None:
        platform_hint = "Aéreo / Orbital"
    else:
        platform_hint = "Indefinido"

    if sp_custom_label:
        sensor_label = sp_custom_label
    elif mode_low == "thermal":
        sensor_label = "VANT Termal DJI Radiométrico"
    elif mode_low == "precomputed_index":
        sensor_label = "Raster Analítico Pré-Processado (02D)"
    elif is_s2:
        sensor_label = SENSOR_PRESET_LABELS_PT[2]
    elif sp_int in SENSOR_PRESET_LABELS_PT:
        sensor_label = SENSOR_PRESET_LABELS_PT[sp_int]
    elif mode_low == "bands_folder":
        sensor_label = "Bandas Separadas Multiespectrais"
    else:
        sensor_label = (
            f"Raster Analítico — {platform_hint} (Inspeção Direta)"
            if platform_hint != "Indefinido"
            else "Raster Analítico (Inspeção Direta)"
        )

    origin = (
        "extracao"
        if mode_low in ("multiband", "bands_folder", "thermal", "precomputed_index")
        else "inspecao_direta"
    )

    raster_source = {
        "sensor_label": sensor_label,
        "sensor_preset": sp_int,
        "input_mode": mode_low,
        "source_name": src_nm,
        "source_path": src_p,
        "derived_raster_name": der_nm,
        "crs_authid": str(metrics.get("crs_authid") or "N/D"),
        "bands_used": list(metrics.get("discovered_bands") or []),
        "band_count": int(metrics.get("band_count") or 0),
        "platform_hint": platform_hint,
        "origin": origin,
    }

    err_cnt = sum(1 for it in issues if it.get("level") == "error")
    warn_cnt = sum(1 for it in issues if it.get("level") == "warn")
    info_cnt = sum(1 for it in issues if it.get("level") == "info")
    warnings_list = [
        f"[{it.get('category', 'QA')}] {it.get('message', '')}".strip()
        for it in issues
        if it.get("level") in ("warn", "error") and str(it.get("message") or "").strip()
    ][:6]
    info_notes = [
        f"[{it.get('category', 'QA')}] {it.get('message', '')}".strip()
        for it in issues
        if it.get("level") == "info" and str(it.get("message") or "").strip()
    ][:4]

    qa_enriched = dict(metrics)
    qa_enriched.update({
        "status": status,
        "status_label": _QA_STATUS_LABELS_PT.get(status, "Inspeção Parcial"),
        "summary_line": str(rep.get("summary_line") or ""),
        "boa_offset": float(adj.get("boa_offset") or 0.0),
        "scl_applied": bool(scl_applied and metrics.get("has_scl")),
        "warnings": warnings_list,
        "info_notes": info_notes,
        "issues_count": {"error": err_cnt, "warn": warn_cnt, "info": info_cnt},
    })
    return raster_source, qa_enriched


def format_inspection_html(report):
    """Formata o relatório do Inspetor Pré-Voo em HTML legível para exibição em diálogo Qt."""
    if not report:
        return "<p>Sem diagnóstico disponível.</p>"
    m = report.get("metrics", {})
    adj = report.get("auto_adjustments", {})
    gsd_v = m.get("gsd_x_m")
    gsd_txt = f"{gsd_v * 100.0:.2f} cm/px" if (gsd_v is not None and gsd_v < 1.0) else (f"{gsd_v:.2f} m/px" if gsd_v is not None else "N/D")

    rows = [
        ("Resolução Espacial (GSD)", gsd_txt),
        ("Sistema de Referência (SRC)", str(m.get("crs_authid", "N/D"))),
        ("Bandas / Tipo de Dado", f"{m.get('band_count', 0)} banda(s) — {m.get('dtype_name', 'N/D')}"),
        ("Densidade Estimada", f"{m['est_px_per_plot']:.1f} pixels/parcela" if m.get("est_px_per_plot") is not None else "Sem camada de parcelas"),
        ("Pixels NoData na ROI", f"{m.get('nodata_pct', 0.0):.1f}%"),
        ("Saturação Radiométrica", f"{m.get('saturation_pct', 0.0):.1f}%"),
    ]
    if m.get("discovered_bands"):
        rows.append(("Bandas Identificadas", ", ".join(m["discovered_bands"])))
    if m.get("cloud_pct") is not None:
        rows.append(("Nuvens / Sombras (SCL)", f"{m['cloud_pct']:.1f}%"))
    if adj.get("boa_offset", 0.0) < 0:
        rows.append(("Offset Sentinel-2 (BOA)", f"{int(adj['boa_offset'])} DN (compensação automática)"))
    if adj.get("detected_date_ddmmaa"):
        d6 = adj["detected_date_ddmmaa"]
        rows.append(("Data Extraída", format_date_ddmmaaaa(d6)))

    tbl_rows = "".join(
        f"<tr><td style='padding:4px 8px; font-weight:bold; color:#373A68; border:1px solid #CFD8DC;'>{_esc(k)}</td>"
        f"<td style='padding:4px 8px; border:1px solid #CFD8DC;'>{_esc(v)}</td></tr>"
        for k, v in rows
    )

    iss_html = []
    badge_map = {"error": ("🔴 BLOQUEIO", "#B71C1C"), "warn": ("🟡 ALERTA", "#E65100"), "info": ("🔵 INFO", "#1565C0")}
    for it in report.get("issues", []):
        lbl, col = badge_map.get(it["level"], ("INFO", "#333"))
        sug = f"<br><span style='color:#444;'><i>Recomendação: {_esc(it['suggestion'])}</i></span>" if it.get("suggestion") else ""
        iss_html.append(
            f"<li style='margin-bottom:6px;'><b style='color:{col};'>{lbl} [{_esc(it['category'])}]:</b> "
            f"{_esc(it['message'])}{sug}</li>"
        )
    if not iss_html:
        iss_html.append("<li style='color:#1B5E20;'><b>🟢 Tudo certo:</b> nenhum problema de SRC, densidade ou radiometria encontrado.</li>")

    return (
        "<h3 style='color:#373A68; margin-top:2px;'>Diagnóstico Pré-Voo — GEMAP SR1</h3>"
        f"<table cellspacing='0' style='width:100%; border-collapse:collapse; margin-bottom:10px; font-size:9pt;'>{tbl_rows}</table>"
        "<h4 style='color:#157006; margin-bottom:4px;'>Verificações e Recomendações</h4>"
        f"<ul style='padding-left:18px; font-size:9pt;'>{''.join(iss_html)}</ul>"
    )
