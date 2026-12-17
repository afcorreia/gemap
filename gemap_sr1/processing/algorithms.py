# -*- coding: utf-8 -*-
import math
import os
import random
import re
import shutil
import numpy as np
from osgeo import gdal
import processing
from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsFeature,
    QgsFields,
    QgsFillSymbol,
    QgsGeometry,
    QgsPointXY,
    QgsProcessingAlgorithm,
    QgsProcessingContext,
    QgsProcessingException,
    QgsProcessingLayerPostProcessorInterface,
    QgsProcessingParameterBoolean,
    QgsProcessingParameterDefinition,
    QgsProcessingParameterEnum,
    QgsProcessingParameterFeatureSink,
    QgsProcessingParameterField,
    QgsProcessingParameterFileDestination,
    QgsProcessingParameterFolderDestination,
    QgsProcessingParameterMultipleLayers,
    QgsProcessingParameterNumber,
    QgsProcessingParameterPoint,
    QgsProcessingParameterRasterLayer,
    QgsProcessingParameterString,
    QgsProcessingParameterVectorDestination,
    QgsProcessingParameterVectorLayer,
    QgsProject,
    QgsRasterLayer,
    QgsSingleSymbolRenderer,
    QgsVectorLayer,
)
from ..core.band_stacker import discover_bands_in_source
from ..core.cartographic_layout import export_bundle_to_cartographic_pdf
from ..core.chart_engine import (
    HAS_MPL_ENGINE,
    render_between_fields_chart,
    render_factorial_or_splitplot_chart,
    render_factorial_regression_chart,
    render_ml_zones_chart,
    render_polynomial_regression_chart,
    render_spatiotemporal_patterns_chart,
    render_time_series_chart,
    render_unifactor_chart,
    render_within_field_chart,
)
from ..core.exporters import (
    build_regression_xlsx_sheets,
    r_escape_string,
    r_quote_col,
    sanitize_filename_token,
    write_expdes_r_script,
    write_multi_sheet_xlsx,
    write_safe_r_csv,
)
from ..core.input_inspector import build_qa_summary_dict, inspect_inputs
from ..core.layer_group_ops import (
    detect_layer_indices_and_date,
    find_paired_index_raster_path,
    iter_vector_sublayers_from_path,
    load_or_update_raster_in_group,
    load_outputs_into_qgis_group,
    prepare_execution_subdirs,
    prepare_reports_dir,
    resolve_unlocked_gpkg_path,
    score_raster_name_match,
)
from ..core.ml_ops import (
    GI_STAR_LABELS,
    GI_STAR_PALETTE,
    SPATIOTEMPORAL_LABELS,
    SPATIOTEMPORAL_PALETTE,
    build_multidate_raster_cube,
    classify_spatiotemporal_patterns,
    cluster_temporal_trajectories,
    extract_single_date_spatial_grid,
    polygonize_pattern_zones,
    run_kmeans_management_zones,
    run_spatial_hotspot_analysis,
    save_categorical_pattern_geotiff,
    strip_ml_arrays_for_json,
)
from ..core.qt_compat import (
    PARAM_NUM_DOUBLE,
    PARAM_NUM_INT,
    PROC_SOURCE_ANY_VECTOR,
    PROC_SOURCE_POLYGON,
    PROC_SOURCE_RASTER,
    WKB_POLYGON,
    cleanup_temp_workspace,
    make_temp_workspace,
)
from ..core.raster_ops import (
    ALL_INDICES_LIST,
    apply_raster_qml_style,
    build_temporal_difference_raster,
    calc_idx,
    classify_std_sieve,
    clip_raster_by_mask_safe,
    convert_thermal_array_to_celsius,
    detect_and_count_weeds,
    export_plot_stats,
    export_single_metric_plot_stats,
    extract_paired_spatial_grid_series,
    format_date_ddmmaaaa,
    format_date_display_pt,
    infer_metric_name_from_layer,
    normalize_img_date_ddmmaa,
    otsu_thr,
    parse_layer_index_and_date,
    prepare_clipped_raster_and_bands,
    rasterize_plots_grid,
    resolve_agronomic_profile_defaults,
    safe_remove_file,
    save_geotiff,
    save_rdylgn_qml,
)
from ..core.report_bundle import (
    build_clean_report_stem,
    create_report_bundle,
    load_persisted_study_metadata,
    resolve_raster_source_and_qa,
    save_persisted_study_metadata,
    save_report_bundle_json,
)
from ..core.stats_ops import (
    STRUCTURAL_NON_RESPONSE_FIELDS,
    _ddmmaa_to_ordinal,
    build_expdes_r_commands,
    run_anova_and_tukey,
    run_between_fields_analysis,
    run_factorial2_anova,
    run_latin_square_anova,
    run_splitplot_anova,
    run_time_series_analysis,
    run_within_field_analysis,
)
from ..core.vector_ops import (
    AREA_MODE_EXPERIMENTO,
    AREA_MODE_TALHAO,
    apply_plot_summary_style,
    assign_block_treat,
    build_design_fields,
    compute_feature_area_ha,
    configure_fast_layer_rendering,
    extract_numeric_dose,
    format_dose_label,
    generate_bilinear_grid,
    infer_treatment_nature_from_layer,
    infer_vector_area_mode,
    parse_dose_values,
    prepare_metric_buffered_plots,
    warn_if_geographic_crs,
)
from ..core.version import PLUGIN_VERSION

_POST_PROCESSORS_KEEPALIVE = []
_ACTIVE_REPORT_DIALOGS = []


def _discard_post_processor(pp):
    try:
        _POST_PROCESSORS_KEEPALIVE.remove(pp)
    except ValueError:
        pass


def clear_runtime_caches():
    _POST_PROCESSORS_KEEPALIVE.clear()
    for dlg in list(_ACTIVE_REPORT_DIALOGS):
        try:
            dlg.close()
        except Exception:
            pass
    _ACTIVE_REPORT_DIALOGS.clear()


def _check_canceled(feedback):
    if feedback is not None and feedback.isCanceled():
        raise QgsProcessingException("Processamento cancelado pelo usuário.")


def _set_progress(feedback, pct):
    if feedback is not None:
        try:
            feedback.setProgress(max(0, min(100, int(pct))))
        except Exception:
            pass


def _get_qgis_iface():
    try:
        from qgis.utils import iface as _q_iface
        return _q_iface
    except Exception:
        return None


def _persist_study_responsible(study_resp, study_inst=""):
    """Persiste o responsável técnico e a instituição de pesquisa (Main Thread, ex.: prepareAlgorithm)."""
    resp = str(study_resp or "").strip()
    inst = str(study_inst or "").strip()
    if not resp and not inst:
        return ""
    try:
        meta = load_persisted_study_metadata()
        changed = False
        if resp and meta.get("responsavel", "") != resp:
            meta["responsavel"] = resp
            changed = True
        if inst and meta.get("instituicao", "") != inst:
            meta["instituicao"] = inst
            changed = True
        if changed:
            save_persisted_study_metadata(meta)
    except Exception:
        pass
    return resp


def _build_study_meta_override(study_resp, study_inst):
    out = {}
    if str(study_resp or "").strip():
        out["responsavel"] = str(study_resp).strip()
    if str(study_inst or "").strip():
        out["instituicao"] = str(study_inst).strip()
    return out or None


def _fmt_ddmmaa_slash(d6):
    return format_date_display_pt(d6)


def _detect_alpha_band_index(ds, orig_bcount, clipped_with_alpha):
    if ds is None:
        return None
    total_bands = ds.RasterCount
    for b_i in range(1, total_bands + 1):
        try:
            if ds.GetRasterBand(b_i).GetColorInterpretation() == gdal.GCI_AlphaBand:
                return b_i
        except Exception:
            pass
    if clipped_with_alpha and orig_bcount > 0 and total_bands > orig_bcount:
        return total_bands
    return None


def _read_band_float32_masked(ds, band_idx, alpha_idx=None):
    bnd = ds.GetRasterBand(int(band_idx))
    nd = bnd.GetNoDataValue()
    raw = bnd.ReadAsArray()
    if raw is None:
        raise QgsProcessingException(f"Falha ao ler banda {band_idx} do raster.")
    mask_nd = np.zeros(raw.shape, dtype=bool)
    if np.issubdtype(raw.dtype, np.floating):
        mask_nd |= ~np.isfinite(raw)
        if nd is not None and math.isfinite(float(nd)):
            mask_nd |= np.isclose(raw, float(nd), rtol=0.0, atol=1e-6)
    elif nd is not None and math.isfinite(float(nd)):
        mask_nd |= (raw == nd)
    arr = raw.astype(np.float32)
    arr[mask_nd] = np.nan
    if alpha_idx is not None and 1 <= int(alpha_idx) <= ds.RasterCount and int(alpha_idx) != int(band_idx):
        ab = ds.GetRasterBand(int(alpha_idx)).ReadAsArray()
        if ab is not None and ab.shape == arr.shape:
            arr = np.where(ab > 0, arr, np.nan)
    arr = np.where(arr <= -9000.0, np.nan, arr)
    return arr


def _ensure_transparent_vector_over_raster(v_lyr, metric_name=None):
    """Garante preenchimento transparente com contorno nítido no vetor sobreposto a raster na prancha PDF."""
    if v_lyr is None or not v_lyr.isValid():
        return False
    try:
        rnd = v_lyr.renderer()
        alpha_fill = 255.0
        if rnd is not None and hasattr(rnd, "symbol") and rnd.symbol() is not None:
            sym = rnd.symbol()
            c_alpha = float(sym.color().alpha()) if hasattr(sym, "color") else 255.0
            s_op = float(sym.opacity()) if hasattr(sym, "opacity") else 1.0
            alpha_fill = c_alpha * s_op
        elif rnd is not None and hasattr(rnd, "categories"):
            cats = rnd.categories() or []
            alphas = [
                float(c.symbol().color().alpha()) * float(c.symbol().opacity())
                for c in cats
                if c.symbol() is not None and hasattr(c.symbol(), "color")
            ]
            alpha_fill = max(alphas) if alphas else 255.0
        elif rnd is not None and hasattr(rnd, "ranges"):
            rngs = rnd.ranges() or []
            alphas = [
                float(rg.symbol().color().alpha()) * float(rg.symbol().opacity())
                for rg in rngs
                if rg.symbol() is not None and hasattr(rg.symbol(), "color")
            ]
            alpha_fill = max(alphas) if alphas else 255.0
        if alpha_fill > 80.0:
            apply_plot_summary_style(
                v_lyr,
                metric_name=metric_name or None,
                enable_labels=True,
            )
            return True
    except Exception:
        pass
    return False


def _find_matching_raster_in_project(project, vl=None, parsed_idx="", img_date=""):
    """Localiza o raster analítico mais compatível no projeto QGIS usando fronteiras exatas de token
    (evita colisões NDVI/GNDVI, EXG/EXGR, SAVI/OSAVI e exclui rasters derivados Delta_/Manchas_/Zonas_ML_)."""
    if project is None:
        return None
    rasters = [
        lyr for lyr in project.mapLayers().values()
        if isinstance(lyr, QgsRasterLayer) and lyr.isValid()
    ]
    if not rasters:
        return None

    idx_u = str(parsed_idx or "").strip().upper()
    dt_s = "".join(ch for ch in str(img_date or "") if ch.isdigit())
    if len(dt_s) == 8:
        if 1900 <= int(dt_s[:4]) <= 2199 and 1 <= int(dt_s[4:6]) <= 12 and 1 <= int(dt_s[6:8]) <= 31:
            dt_s = dt_s[6:8] + dt_s[4:6] + dt_s[2:4]
        else:
            dt_s = dt_s[:4] + dt_s[6:8]
    elif len(dt_s) != 6:
        dt_s = ""

    idx_aliases = {idx_u} if idx_u else set()
    if idx_aliases & {"TEMPC", "TEMP_C", "TEMP_CELSIUS"}:
        idx_aliases.update({"TEMPC", "TEMP_C", "TEMP_CELSIUS"})

    if idx_aliases:
        best_r = None
        best_sc = 0
        for r in rasters:
            try:
                rp = str(r.dataProvider().dataSourceUri() or "").split("|")[0].strip()
            except Exception:
                rp = ""
            sc = max(
                score_raster_name_match(r.name(), idx_aliases, dt_s),
                score_raster_name_match(rp, idx_aliases, dt_s),
            )
            if sc > best_sc:
                best_sc = sc
                best_r = r
                if sc >= 3:
                    return best_r
        if best_r is not None:
            return best_r
        # Segunda tentativa sem restringir data (ainda respeitando fronteira de token e exclusões)
        if dt_s:
            for r in rasters:
                try:
                    rp = str(r.dataProvider().dataSourceUri() or "").split("|")[0].strip()
                except Exception:
                    rp = ""
                sc = max(
                    score_raster_name_match(r.name(), idx_aliases, ""),
                    score_raster_name_match(rp, idx_aliases, ""),
                )
                if sc > 0:
                    return r

    excluded_pref = ("DELTA_", "DIF_TEMPORAL_", "MANCHAS_", "ZONAS_ML_")
    non_derived = [r for r in rasters if not str(r.name() or "").strip().upper().startswith(excluded_pref)]
    pool = non_derived if non_derived else rasters

    root = project.layerTreeRoot()
    for r in pool:
        node = root.findLayer(r.id()) if root is not None else None
        if node is not None and node.isVisible():
            return r
    return pool[0]


def _set_sink_dynamic_name(context, dest_id, dynamic_name):
    """Define nome descritivo dinâmico no LayerDetails de um FeatureSink (01A/01B/01C)."""
    if context is None or not dest_id or not dynamic_name:
        return
    try:
        if hasattr(context, "willLoadLayerOnCompletion") and context.willLoadLayerOnCompletion(dest_id):
            details = context.layerToLoadOnCompletionDetails(dest_id)
            if details is not None:
                details.name = str(dynamic_name)
    except Exception:
        pass


def _configure_explicit_output_shape(context, user_out_shp, layer_name, metric_name=None):
    """Configura nome limpo (<INDICE>_<DATA>) e simbologia para OUTPUT_SHAPE explicitamente informado."""
    if context is None or not user_out_shp:
        return
    clean_nm = str(layer_name or "").strip() or os.path.splitext(os.path.basename(str(user_out_shp)))[0]
    try:
        p_pp = PlotSummaryPostProcessor(metric_name)
        _POST_PROCESSORS_KEEPALIVE.append(p_pp)
        if hasattr(context, "willLoadLayerOnCompletion") and context.willLoadLayerOnCompletion(user_out_shp):
            details = context.layerToLoadOnCompletionDetails(user_out_shp)
            if details is not None:
                details.name = clean_nm
                details.setPostProcessor(p_pp)
                return
        details = QgsProcessingContext.LayerDetails(clean_nm, context.project(), "")
        details.setPostProcessor(p_pp)
        context.addLayerToLoadOnCompletion(user_out_shp, details)
    except Exception:
        pass


def _refine_index_and_date_for_layer(vl, raw_dt_param=""):
    """Refina (index_name, img_date_ddmmaa) combinando nome da camada e campos reais (detect_layer_indices_and_date)."""
    lname = vl.name() if (vl is not None and hasattr(vl, "name")) else ""
    parsed_idx, parsed_dt = parse_layer_index_and_date(lname, raw_dt_param)
    det_idxs, det_dt, _has_exp = detect_layer_indices_and_date(vl, fallback_date=raw_dt_param) if vl is not None else ([], "", False)

    eff_dt = normalize_img_date_ddmmaa(raw_dt_param) if str(raw_dt_param or "").strip() else (det_dt if len(det_dt) == 6 else parsed_dt)
    eff_idx = "TEMPC" if parsed_idx in ("TEMP_C", "TEMP_CELSIUS") else parsed_idx
    if det_idxs:
        if eff_idx not in det_idxs:
            eff_idx = det_idxs[0]
    return eff_idx, eff_dt


def _load_or_update_vector_in_group(
    uri,
    layer_name,
    group_name,
    subgroup_name="Vetores (Manchas ML)",
    project=None,
    visible=False,
    outline_hex="#B71C1C",
    fill_rgba="183,28,28,90",
):
    """Carrega ou atualiza uma camada vetorial de manchas/zonas ML em grupo dedicado no QGIS sem duplicar."""
    if not uri:
        return None
    proj = project if project is not None else QgsProject.instance()
    if proj is None:
        return None
    disp_name = str(layer_name or "").strip() or "Manchas_ML"
    norm_uri = str(uri).strip()
    norm_base = os.path.normcase(os.path.abspath(norm_uri.split("|")[0]))
    norm_ln = norm_uri.split("|layername=", 1)[1].split("|")[0].strip().lower() if "|layername=" in norm_uri else ""

    def _style_vec(vlyr):
        configure_fast_layer_rendering(vlyr)
        sym = QgsFillSymbol.createSimple({
            "color": fill_rgba,
            "outline_color": outline_hex,
            "outline_width": "0.55",
            "outline_width_unit": "MM",
        })
        vlyr.setRenderer(QgsSingleSymbolRenderer(sym))

    for lyr in proj.mapLayers().values():
        if isinstance(lyr, QgsVectorLayer) and lyr.isValid():
            try:
                cur_u = str(lyr.dataProvider().dataSourceUri() or "").strip()
                cur_base = os.path.normcase(os.path.abspath(cur_u.split("|")[0])) if cur_u else ""
                cur_ln = cur_u.split("|layername=", 1)[1].split("|")[0].strip().lower() if "|layername=" in cur_u else ""
                same_source = (cur_base == norm_base and cur_ln == norm_ln)
                same_table_name = bool(norm_ln and cur_ln == norm_ln and lyr.name() == disp_name)
                if same_source or same_table_name:
                    if not same_source and hasattr(lyr, "setDataSource"):
                        lyr.setDataSource(norm_uri, disp_name, "ogr")
                    else:
                        lyr.setName(disp_name)
                        lyr.reload()
                    _style_vec(lyr)
                    lyr.triggerRepaint()
                    return lyr
            except Exception:
                continue

    vlyr = QgsVectorLayer(norm_uri, disp_name, "ogr")
    if not vlyr.isValid():
        return None
    _style_vec(vlyr)
    root = proj.layerTreeRoot()
    main_grp = None
    for ch in root.children():
        if hasattr(ch, "addGroup") and ch.name() == str(group_name):
            main_grp = ch
            break
    if main_grp is None:
        main_grp = root.insertGroup(0, str(group_name))
    sub_grp = main_grp
    if subgroup_name:
        found_sub = None
        for ch in main_grp.children():
            if hasattr(ch, "addGroup") and ch.name() == str(subgroup_name):
                found_sub = ch
                break
        sub_grp = found_sub if found_sub is not None else main_grp.addGroup(str(subgroup_name))
    proj.addMapLayer(vlyr, False)
    node = sub_grp.addLayer(vlyr)
    if node is not None:
        node.setItemVisibilityChecked(bool(visible))
        try:
            node.setExpanded(False)
        except Exception:
            pass
    return vlyr


def _read_single_date_raster_for_ml(raster_path, ref_vlayer=None, id_col="Talhao", max_side=768):
    """Lê raster de 1 data alinhado e mascarado aos talhões (em /vsimem/) para ML (K-Means++ / Gi* / LISA)."""
    from osgeo import ogr as _ogr, osr as _osr
    from ..core.ml_ops import _collect_unit_geoms_from_vlayer, _compute_gt_pixel_area_m2, _ogr_srs_traditional, _rasterize_geom_mask

    rpath = str(raster_path or "").strip()
    if not rpath or not os.path.isfile(rpath):
        return None
    try:
        ds_in = gdal.Open(rpath)
    except Exception:
        ds_in = None
    if ds_in is None:
        return None

    v_out = f"/vsimem/gemap_ml1d_{os.getpid()}_{id(rpath)}.tif"
    try:
        proj_wkt = ds_in.GetProjection() or ""
        gt_r = ds_in.GetGeoTransform()
        if not gt_r:
            return None
        r_x0, r_y1 = gt_r[0], gt_r[3]
        r_x1 = gt_r[0] + ds_in.RasterXSize * gt_r[1]
        r_y0 = gt_r[3] + ds_in.RasterYSize * gt_r[5]
        t_xmin, t_xmax = min(r_x0, r_x1), max(r_x0, r_x1)
        t_ymin, t_ymax = min(r_y0, r_y1), max(r_y0, r_y1)
        ras_srs = _ogr_srs_traditional(proj_wkt) if proj_wkt else None

        unit_geoms_raw = _collect_unit_geoms_from_vlayer(ref_vlayer, id_col=id_col) if ref_vlayer is not None else {}
        unit_geoms_ras = {}
        poly_union = None
        for uid, ginfo in unit_geoms_raw.items():
            og = _ogr.CreateGeometryFromWkb(ginfo["wkb"])
            if og is None or og.IsEmpty():
                continue
            p_srs = _ogr_srs_traditional(ginfo.get("crs_wkt", "")) if ginfo.get("crs_wkt") else ras_srs
            if p_srs is not None and ras_srs is not None and not p_srs.IsSame(ras_srs):
                try:
                    ct = _osr.CoordinateTransformation(p_srs, ras_srs)
                    og.Transform(ct)
                except Exception:
                    continue
            unit_geoms_ras[uid] = og
            poly_union = og.Clone() if poly_union is None else poly_union.Union(og)

        if poly_union is not None and not poly_union.IsEmpty():
            ex0, ex1, ey0, ey1 = poly_union.GetEnvelope()
            mx = max((ex1 - ex0) * 0.04, abs(gt_r[1]) * 2.0)
            my = max((ey1 - ey0) * 0.04, abs(gt_r[5]) * 2.0)
            cx0, cx1 = max(t_xmin, ex0 - mx), min(t_xmax, ex1 + mx)
            cy0, cy1 = max(t_ymin, ey0 - my), min(t_ymax, ey1 + my)
            if cx1 > cx0 and cy1 > cy0:
                t_xmin, t_ymin, t_xmax, t_ymax = cx0, cy0, cx1, cy1

        px_x = abs(gt_r[1])
        px_y = abs(gt_r[5])
        est_w = max(1, int(round((t_xmax - t_xmin) / max(px_x, 1e-9))))
        est_h = max(1, int(round((t_ymax - t_ymin) / max(px_y, 1e-9))))
        lim = max(32, int(max_side))
        if max(est_w, est_h) > lim:
            sc = max(est_w, est_h) / float(lim)
            est_w = max(1, int(round(est_w / sc)))
            est_h = max(1, int(round(est_h / sc)))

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

        w_ds = gdal.Warp(v_out, ds_in, **warp_opts)
        if w_ds is None:
            return None
        out_gt = w_ds.GetGeoTransform()
        W, H = int(w_ds.RasterXSize), int(w_ds.RasterYSize)
        arr = w_ds.GetRasterBand(1).ReadAsArray().astype(np.float32)
        w_ds = None
        valid = np.isfinite(arr) & (arr > -9000.0)
        arr = np.where(valid, arr, np.nan).astype(np.float32)

        talhao_masks = {}
        if unit_geoms_ras:
            union_m = np.zeros((H, W), dtype=bool)
            for uid, og in unit_geoms_ras.items():
                pm = _rasterize_geom_mask(og, out_gt, W, H, ras_srs) == 1
                if np.any(pm):
                    talhao_masks[str(uid)] = pm
                    union_m |= pm
            if np.any(union_m):
                valid &= union_m
                arr = np.where(valid, arr, np.nan).astype(np.float32)

        if int(np.sum(valid)) < 8:
            return None
        return {
            "arr": arr,
            "valid_mask": valid,
            "geotransform": out_gt,
            "projection": proj_wkt,
            "width": W,
            "height": H,
            "talhao_masks": talhao_masks,
            "pixel_area_m2": float(_compute_gt_pixel_area_m2(out_gt, proj_wkt, W, H)),
        }
    finally:
        ds_in = None
        try:
            gdal.Unlink(v_out)
        except Exception:
            pass


def _build_spatial_context(vl=None, rl=None):
    ctx = {}
    if vl is not None and hasattr(vl, "isValid") and vl.isValid():
        crs = vl.crs()
        ext = vl.extent()
        ctx.update({
            "layer_name": vl.name(),
            "feature_count": int(vl.featureCount()),
            "area_mode": infer_vector_area_mode(vl),
            "crs_authid": crs.authid() if crs.isValid() else "",
            "crs_description": crs.description() if crs.isValid() else "",
            "extent": [
                round(float(ext.xMinimum()), 6),
                round(float(ext.yMinimum()), 6),
                round(float(ext.xMaximum()), 6),
                round(float(ext.yMaximum()), 6),
            ],
        })
    if rl is not None and hasattr(rl, "isValid") and rl.isValid():
        ctx["raster_name"] = rl.name()
        if not ctx.get("crs_authid") and rl.crs().isValid():
            ctx["crs_authid"] = rl.crs().authid()
            ctx["crs_description"] = rl.crs().description()
    return ctx


def _check_preflight_or_raise(report, feedback):
    """Registra alertas do Inspetor Pré-Voo no log e interrompe execução se houver bloqueio crítico."""
    if not report:
        return
    errs = []
    for it in report.get("issues", []):
        lvl = it.get("level")
        msg = f"[{it.get('category', 'QA')}] {it.get('message', '')}"
        if it.get("suggestion"):
            msg += f" ({it['suggestion']})"
        if lvl == "error":
            errs.append(msg)
        elif lvl == "warn" and feedback:
            feedback.pushWarning(f"Pré-voo: {msg}")
        elif lvl == "info" and feedback:
            feedback.pushInfo(f"Pré-voo: {msg}")
    if errs:
        raise QgsProcessingException(
            "Verificação Pré-Voo bloqueou o processamento:\n- " + "\n- ".join(errs)
        )


def _crs_from_bands_source(bands_source_path):
    disc = discover_bands_in_source(bands_source_path)
    for k in ("R", "G", "B", "NIR", "RE"):
        p = disc.get("bands", {}).get(k)
        if not p:
            continue
        try:
            d = gdal.Open(p)
        except Exception:
            d = None
        if d is not None:
            wkt = d.GetProjection()
            d = None
            if wkt:
                c = QgsCoordinateReferenceSystem()
                c.createFromWkt(wkt)
                if c.isValid():
                    return c
    return QgsCoordinateReferenceSystem()


CROP_PROFILES_LIST = [
    "0 - Modo Personalizado (Todas as Opcoes)",
    "1 - Soja / Feijao: Estadios Iniciais (V2-V5)",
    "2 - Soja / Feijao: Dossel Fechado & Reprodutivo (R1-R5)",
    "3 - Milho / Sorgo: Vigor e Nitrogenio (V4-VT)",
    "4 - Trigo / Aveia / Cevada / Cana-de-Acucar",
    "5 - Satelite Sentinel-2",
    "6 - Mandioca: Brotacao, Falhas de Estande e Dossel",
]

EXPERIMENTAL_DESIGNS_LIST = [
    "0 - DIC (Delineamento Inteiramente Casualizado)",
    "1 - DBC (Delineamento em Blocos Casualizados)",
    "2 - DQL (Delineamento em Quadrado Latino)",
    "3 - Fatorial Duplo (A x B) em DIC",
    "4 - Fatorial Duplo (A x B) em DBC",
    "5 - Parcelas Subdivididas (Split-Plot) em DIC",
    "6 - Parcelas Subdivididas (Split-Plot) em DBC",
    "7 - Outros Delineamentos (Exportar Script R / ExpDes.pt)",
]


class RasterStylePostProcessor(QgsProcessingLayerPostProcessorInterface):
    def __init__(self, vmin, vmax, invert=False, qml_path=None):
        super().__init__()
        self.vmin = vmin
        self.vmax = vmax
        self.invert = bool(invert)
        self.qml_path = qml_path

    def postProcessLayer(self, layer, context, feedback):
        try:
            if isinstance(layer, QgsRasterLayer):
                apply_raster_qml_style(layer, self.vmin, self.vmax, invert=self.invert)
                if self.qml_path:
                    try:
                        layer.saveNamedStyle(self.qml_path)
                    except Exception:
                        pass
        finally:
            _discard_post_processor(self)


class PlotSummaryPostProcessor(QgsProcessingLayerPostProcessorInterface):
    def __init__(self, metric_name=None):
        super().__init__()
        self.metric_name = metric_name

    def postProcessLayer(self, layer, context, feedback):
        try:
            if isinstance(layer, QgsVectorLayer):
                apply_plot_summary_style(layer, self.metric_name, enable_labels=True)
        finally:
            _discard_post_processor(self)


class WeedVectorPostProcessor(QgsProcessingLayerPostProcessorInterface):
    def postProcessLayer(self, layer, context, feedback):
        try:
            if isinstance(layer, QgsVectorLayer):
                configure_fast_layer_rendering(layer)
                sym = QgsFillSymbol.createSimple({
                    "color": "176,40,75,110",
                    "outline_color": "#B0284B",
                    "outline_width": "0.5",
                    "outline_width_unit": "MM",
                })
                layer.setRenderer(QgsSingleSymbolRenderer(sym))
                layer.triggerRepaint()
        finally:
            _discard_post_processor(self)


def add_common_grid_params(alg):
    alg.addParameter(
        QgsProcessingParameterEnum(
            "AREA_MODE",
            "Tipo de Area (Talhoes Comerciais como padrao ou Experimento)",
            [
                "Experimento Agronomico (Parcelas e Tratamentos)",
                "Talhoes Comerciais / Zonas de Manejo (Padrao)",
            ],
            defaultValue=AREA_MODE_TALHAO,
        )
    )
    alg.addParameter(QgsProcessingParameterNumber("N_ROWS", "Numero de Linhas (Blocos B01..Bn)", PARAM_NUM_INT, 4, False, 1))
    alg.addParameter(QgsProcessingParameterNumber("N_COLS", "Numero de Colunas", PARAM_NUM_INT, 5, False, 1))
    alg.addParameter(QgsProcessingParameterNumber("N_TREATS", "Numero de Tratamentos (T01..Tn)", PARAM_NUM_INT, 5, False, 1))
    alg.addParameter(QgsProcessingParameterEnum("TREAT_MODE", "Distribuicao dos Tratamentos", ["Sequencial Ciclico", "Sorteio Casualizado por Linha/Bloco"], defaultValue=0))
    alg.addParameter(QgsProcessingParameterNumber("RANDOM_SEED", "Semente de Casualizacao (0 = Aleatoria)", PARAM_NUM_INT, 0, False, 0))
    alg.addParameter(
        QgsProcessingParameterEnum(
            "TRAT_NATURE",
            "Natureza dos Tratamentos (Modo Experimento)",
            [
                "Qualitativo (T1, T2, ...)",
                "Quantitativo (Doses + Unidade)",
            ],
            defaultValue=0,
            optional=True,
        )
    )
    alg.addParameter(
        QgsProcessingParameterString(
            "DOSE_VALUES",
            "Doses Quantitativas (ex.: 0; 50; 100; 150; 200)",
            "",
            optional=True,
        )
    )
    alg.addParameter(
        QgsProcessingParameterString(
            "DOSE_UNIT",
            "Unidade da Dose (ex.: kg/ha, L/ha, DAS)",
            "",
            optional=True,
        )
    )
    alg.addParameter(QgsProcessingParameterNumber("BUFFER_X", "Espacamento / Corredor X (m)", PARAM_NUM_DOUBLE, 0.5, False, 0.0))
    alg.addParameter(QgsProcessingParameterNumber("BUFFER_Y", "Espacamento / Corredor Y (m)", PARAM_NUM_DOUBLE, 0.5, False, 0.0))
    alg.addParameter(QgsProcessingParameterBoolean("CLOCKWISE_ORDER", "Numeracao em Sentido Horario / Serpentina", True))
    alg.addParameter(QgsProcessingParameterFeatureSink("OUTPUT", "Malha de Talhoes / Parcelas"))


def _extract_grid_quant_params(alg, parameters, context, area_mode):
    """Extrai (trat_nature, dose_values, dose_unit) dos parametros de 01A/01B/01C (ativo em Experimento)."""
    if int(area_mode) != AREA_MODE_EXPERIMENTO:
        return "Qualitativo", None, ""
    tn_idx = alg.parameterAsEnum(parameters, "TRAT_NATURE", context)
    trat_nature = "Quantitativo" if int(tn_idx) == 1 else "Qualitativo"
    dose_raw = alg.parameterAsString(parameters, "DOSE_VALUES", context).strip()
    dose_vals = parse_dose_values(dose_raw) if (trat_nature == "Quantitativo" and dose_raw) else None
    dose_unit = alg.parameterAsString(parameters, "DOSE_UNIT", context).strip() if trat_nature == "Quantitativo" else ""
    return trat_nature, dose_vals, dose_unit


class GemapFieldShape4PtsAlgorithm(QgsProcessingAlgorithm):
    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterPoint("PT_1", "1. Vertice 1 (Superior Esquerdo)"))
        self.addParameter(QgsProcessingParameterPoint("PT_2", "2. Vertice 2 (Superior Direito)"))
        self.addParameter(QgsProcessingParameterPoint("PT_3", "3. Vertice 3 (Inferior Direito)"))
        self.addParameter(QgsProcessingParameterPoint("PT_4", "4. Vertice 4 (Inferior Esquerdo)"))
        add_common_grid_params(self)

    def processAlgorithm(self, parameters, context, feedback):
        crs = context.project().crs()
        warn_if_geographic_crs(crs, feedback, "criacao de malha por 4 cantos")
        p1 = self.parameterAsPoint(parameters, "PT_1", context, crs)
        p2 = self.parameterAsPoint(parameters, "PT_2", context, crs)
        p3 = self.parameterAsPoint(parameters, "PT_3", context, crs)
        p4 = self.parameterAsPoint(parameters, "PT_4", context, crs)
        area_mode = self.parameterAsEnum(parameters, "AREA_MODE", context)
        seed = self.parameterAsInt(parameters, "RANDOM_SEED", context)
        trat_nature, dose_vals, dose_unit = _extract_grid_quant_params(self, parameters, context, area_mode)
        flds = build_design_fields(area_mode=area_mode, trat_nature=trat_nature)
        sink, did = self.parameterAsSink(parameters, "OUTPUT", context, flds, WKB_POLYGON, crs)
        nr = self.parameterAsInt(parameters, "N_ROWS", context)
        nc = self.parameterAsInt(parameters, "N_COLS", context)
        generate_bilinear_grid(
            p1, p2, p3, p4,
            nr,
            nc,
            self.parameterAsDouble(parameters, "BUFFER_X", context),
            self.parameterAsDouble(parameters, "BUFFER_Y", context),
            self.parameterAsBool(parameters, "CLOCKWISE_ORDER", context),
            self.parameterAsInt(parameters, "N_TREATS", context),
            self.parameterAsEnum(parameters, "TREAT_MODE", context),
            flds, sink,
            area_mode=area_mode,
            seed=(seed if seed > 0 else None),
            crs=crs,
            trat_nature=trat_nature,
            dose_values=dose_vals,
            dose_unit=dose_unit,
        )
        dyn_nm = f"{'Talhoes' if int(area_mode) == AREA_MODE_TALHAO else 'Parcelas'}_{nr}x{nc}"
        _set_sink_dynamic_name(context, did, dyn_nm)
        return {"OUTPUT": did}

    def name(self):
        return "fieldshape_4pts"

    def displayName(self):
        return "01A. Malha de Parcelas: Clicando nos 4 Cantos"

    def group(self):
        return "GEMAP SR1 - Fenotipagem e Estatistica"

    def groupId(self):
        return "gemap_sr1_group"

    def createInstance(self):
        return GemapFieldShape4PtsAlgorithm()


class GemapFieldShapeDimsAlgorithm(QgsProcessingAlgorithm):
    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterPoint("ORIGIN_PT", "1. Ponto de Origem"))
        self.addParameter(QgsProcessingParameterNumber("TOTAL_LEN_X", "2. Comprimento Total X (m)", PARAM_NUM_DOUBLE, 30.0, False, 0.5))
        self.addParameter(QgsProcessingParameterNumber("TOTAL_WID_Y", "3. Largura Total Y (m)", PARAM_NUM_DOUBLE, 20.0, False, 0.5))
        self.addParameter(QgsProcessingParameterNumber("ANGLE", "4. Angulo de Rotacao (graus)", PARAM_NUM_DOUBLE, 0.0))
        add_common_grid_params(self)

    def processAlgorithm(self, parameters, context, feedback):
        crs = context.project().crs()
        warn_if_geographic_crs(crs, feedback, "criacao de malha por dimensoes (m)")
        orig = self.parameterAsPoint(parameters, "ORIGIN_PT", context, crs)
        len_x = self.parameterAsDouble(parameters, "TOTAL_LEN_X", context)
        wid_y = self.parameterAsDouble(parameters, "TOTAL_WID_Y", context)
        rad = -math.radians(self.parameterAsDouble(parameters, "ANGLE", context))
        cos_a, sin_a = math.cos(rad), math.sin(rad)

        def rot_pt(dx, dy):
            return QgsPointXY(orig.x() + (dx * cos_a - dy * sin_a), orig.y() + (dx * sin_a + dy * cos_a))

        area_mode = self.parameterAsEnum(parameters, "AREA_MODE", context)
        seed = self.parameterAsInt(parameters, "RANDOM_SEED", context)
        trat_nature, dose_vals, dose_unit = _extract_grid_quant_params(self, parameters, context, area_mode)
        flds = build_design_fields(area_mode=area_mode, trat_nature=trat_nature)
        sink, did = self.parameterAsSink(parameters, "OUTPUT", context, flds, WKB_POLYGON, crs)
        nr = self.parameterAsInt(parameters, "N_ROWS", context)
        nc = self.parameterAsInt(parameters, "N_COLS", context)
        generate_bilinear_grid(
            rot_pt(0.0, 0.0), rot_pt(len_x, 0.0), rot_pt(len_x, -wid_y), rot_pt(0.0, -wid_y),
            nr,
            nc,
            self.parameterAsDouble(parameters, "BUFFER_X", context),
            self.parameterAsDouble(parameters, "BUFFER_Y", context),
            self.parameterAsBool(parameters, "CLOCKWISE_ORDER", context),
            self.parameterAsInt(parameters, "N_TREATS", context),
            self.parameterAsEnum(parameters, "TREAT_MODE", context),
            flds, sink,
            area_mode=area_mode,
            seed=(seed if seed > 0 else None),
            crs=crs,
            trat_nature=trat_nature,
            dose_values=dose_vals,
            dose_unit=dose_unit,
        )
        dyn_nm = f"{'Talhoes' if int(area_mode) == AREA_MODE_TALHAO else 'Parcelas'}_{nr}x{nc}"
        _set_sink_dynamic_name(context, did, dyn_nm)
        return {"OUTPUT": did}

    def name(self):
        return "fieldshape_dims"

    def displayName(self):
        return "01B. Malha de Parcelas: Tamanho (m), Angulo e Origem"

    def group(self):
        return "GEMAP SR1 - Fenotipagem e Estatistica"

    def groupId(self):
        return "gemap_sr1_group"

    def createInstance(self):
        return GemapFieldShapeDimsAlgorithm()


class GemapFieldShapePolyAlgorithm(QgsProcessingAlgorithm):
    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterVectorLayer("INPUT_POLY", "1. Camada Vetorial de Poligono", [PROC_SOURCE_POLYGON]))
        self.addParameter(QgsProcessingParameterBoolean("POLY_SUBDIVIDE", "2. Subdividir poligono externo em Linhas x Colunas (Grade Experimental)", False))
        add_common_grid_params(self)

    def processAlgorithm(self, parameters, context, feedback):
        poly_lyr = self.parameterAsVectorLayer(parameters, "INPUT_POLY", context)
        if not poly_lyr or not poly_lyr.isValid():
            raise QgsProcessingException("Selecione uma camada poligonal valida.")
        crs = poly_lyr.crs()
        warn_if_geographic_crs(crs, feedback, "subdivisao de poligono com corredores em metros")
        subdiv = self.parameterAsBool(parameters, "POLY_SUBDIVIDE", context)
        area_mode = self.parameterAsEnum(parameters, "AREA_MODE", context)
        nr = self.parameterAsInt(parameters, "N_ROWS", context)
        nc = self.parameterAsInt(parameters, "N_COLS", context)
        nt = self.parameterAsInt(parameters, "N_TREATS", context)
        tm = self.parameterAsEnum(parameters, "TREAT_MODE", context)
        seed = self.parameterAsInt(parameters, "RANDOM_SEED", context)
        bx = self.parameterAsDouble(parameters, "BUFFER_X", context)
        by = self.parameterAsDouble(parameters, "BUFFER_Y", context)
        serp = self.parameterAsBool(parameters, "CLOCKWISE_ORDER", context)
        trat_nature, dose_vals, dose_unit = _extract_grid_quant_params(self, parameters, context, area_mode)

        feats = [f for f in poly_lyr.getFeatures() if f.hasGeometry() and not f.geometry().isEmpty()]
        if not feats:
            raise QgsProcessingException("Camada poligonal sem feicoes validas.")

        design_flds = build_design_fields(area_mode=area_mode, trat_nature=trat_nature)

        if subdiv:
            sink, did = self.parameterAsSink(parameters, "OUTPUT", context, design_flds, WKB_POLYGON, crs)
            union_g = QgsGeometry.unaryUnion([f.geometry() for f in feats])
            obb_res = union_g.orientedMinimumBoundingBox()
            obb_geom = obb_res[0] if isinstance(obb_res, tuple) else obb_res
            poly_xy = obb_geom.asPolygon()
            if not poly_xy or len(poly_xy[0]) < 4:
                ext = union_g.boundingBox()
                p1 = QgsPointXY(ext.xMinimum(), ext.yMaximum())
                p2 = QgsPointXY(ext.xMaximum(), ext.yMaximum())
                p3 = QgsPointXY(ext.xMaximum(), ext.yMinimum())
                p4 = QgsPointXY(ext.xMinimum(), ext.yMinimum())
            else:
                ring = poly_xy[0][:4]
                s_y = sorted(ring, key=lambda p: p.y(), reverse=True)
                top2 = sorted(s_y[:2], key=lambda p: p.x())
                bot2 = sorted(s_y[2:], key=lambda p: p.x())
                p1, p2 = top2[0], top2[1]
                p4, p3 = bot2[0], bot2[1]
            generate_bilinear_grid(
                p1, p2, p3, p4, nr, nc, bx, by, serp, nt, tm, design_flds, sink,
                area_mode=area_mode,
                seed=(seed if seed > 0 else None),
                crs=crs,
                trat_nature=trat_nature,
                dose_values=dose_vals,
                dose_unit=dose_unit,
            )
        else:
            # Preserva geometrias e atributos originais (inclusive para 1 único talhão comercial)
            merged_flds = QgsFields()
            existing_names = set()
            for orig_fld in poly_lyr.fields():
                merged_flds.append(orig_fld)
                existing_names.add(orig_fld.name())
            for dfld in design_flds:
                if dfld.name() not in existing_names:
                    merged_flds.append(dfld)
                    existing_names.add(dfld.name())

            sink, did = self.parameterAsSink(parameters, "OUTPUT", context, merged_flds, WKB_POLYGON, crs)
            orig_field_names = poly_lyr.fields().names()
            out_field_names = merged_flds.names()

            items = [(f, f.geometry().centroid().asPoint().x(), f.geometry().centroid().asPoint().y()) for f in feats]
            items.sort(key=lambda it: (-round(it[2], 2), round(it[1], 2)))
            rng_cache = {}
            rng = random.Random(int(seed)) if (seed is not None and int(seed) > 0) else random.Random()
            eff_nt = len(dose_vals) if (trat_nature == "Quantitativo" and dose_vals) else max(1, int(nt))

            def _is_empty(val):
                return val is None or str(val).strip() == "" or str(val).upper() == "NULL"

            for pid, (orig_f, _, _) in enumerate(items, 1):
                vals_map = {fn: orig_f[fn] for fn in orig_field_names}
                area_ha = compute_feature_area_ha(orig_f.geometry(), crs=crs)
                if int(area_mode) == AREA_MODE_TALHAO:
                    defaults = {
                        "Plot_ID": pid,
                        "Talhao": f"Talhao_{pid:02d}",
                        "Cultivar": "",
                        "Safra": "",
                        "Zona_Manejo": "",
                        "Area_ha": area_ha,
                        "Codigo": f"TAL_{pid:03d}",
                    }
                else:
                    r_pos = ((pid - 1) // max(1, nc)) + 1
                    c_pos = ((pid - 1) % max(1, nc)) + 1
                    blk, trt_cod, cod = assign_block_treat(pid, r_pos, c_pos, nr, nc, eff_nt, tm, rng_cache, rng=rng)
                    if trat_nature == "Quantitativo" and dose_vals:
                        try:
                            t_idx = max(0, int(re.sub(r"\D+", "", trt_cod) or "1") - 1)
                        except Exception:
                            t_idx = (pid - 1) % len(dose_vals)
                        dose_v = float(dose_vals[t_idx % len(dose_vals)])
                        trt_disp = format_dose_label(dose_v, dose_unit)
                        t_tipo = "Quantitativo"
                        d_val = dose_v
                        d_unid = dose_unit
                    else:
                        trt_disp = trt_cod
                        t_tipo = "Qualitativo"
                        d_val = None
                        d_unid = ""
                    defaults = {
                        "Plot_ID": pid,
                        "Linha": r_pos,
                        "Coluna": c_pos,
                        "Bloco": blk,
                        "Tratamento": trt_disp,
                        "Trat_Cod": trt_cod,
                        "Trat_Tipo": t_tipo,
                        "Dose_Val": d_val,
                        "Dose_Unid": d_unid,
                        "Codigo": cod,
                        "Area_ha": area_ha,
                    }
                for dk, dv in defaults.items():
                    if dk not in vals_map or _is_empty(vals_map.get(dk)):
                        vals_map[dk] = dv

                ft = QgsFeature(merged_flds)
                ft.setGeometry(orig_f.geometry())
                ft.setAttributes([vals_map.get(fn) for fn in out_field_names])
                sink.addFeature(ft)

        orig_stem = sanitize_filename_token(poly_lyr.name(), "Area")
        if subdiv:
            dyn_nm = f"{orig_stem}_Grade_{nr}x{nc}"
        else:
            dyn_nm = f"{orig_stem}_{'Talhoes' if int(area_mode) == AREA_MODE_TALHAO else 'Parcelas'}"
        _set_sink_dynamic_name(context, did, dyn_nm)
        return {"OUTPUT": did}

    def name(self):
        return "fieldshape_poly"

    def displayName(self):
        return "01C. Malha de Parcelas: Importar Camada Poligonal"

    def group(self):
        return "GEMAP SR1 - Fenotipagem e Estatistica"

    def groupId(self):
        return "gemap_sr1_group"

    def createInstance(self):
        return GemapFieldShapePolyAlgorithm()


class GemapUnifiedPipelineAlgorithm(QgsProcessingAlgorithm):
    CROP_PROFILE = "CROP_PROFILE"
    IMG_DATE = "IMG_DATE"
    INPUT_RASTER = "INPUT_RASTER"
    INPUT_BANDS_SOURCE = "INPUT_BANDS_SOURCE"
    BOA_OFFSET_MODE = "BOA_OFFSET_MODE"
    APPLY_SCL_MASK = "APPLY_SCL_MASK"
    INPUT_SHAPE = "INPUT_SHAPE"
    USE_EDGE_BUFFER = "USE_EDGE_BUFFER"
    EDGE_BUFFER_DIST = "EDGE_BUFFER_DIST"
    SENSOR_PRESET = "SENSOR_PRESET"
    BAND_R = "BAND_R"
    BAND_G = "BAND_G"
    BAND_B = "BAND_B"
    BAND_NIR = "BAND_NIR"
    BAND_RE = "BAND_RE"
    CALC_NGRDI = "CALC_NGRDI"
    CALC_VARI = "CALC_VARI"
    CALC_GLI = "CALC_GLI"
    CALC_EXG = "CALC_EXG"
    CALC_EXGR = "CALC_EXGR"
    CALC_BI = "CALC_BI"
    CALC_NDVI = "CALC_NDVI"
    CALC_GNDVI = "CALC_GNDVI"
    CALC_NDRE = "CALC_NDRE"
    CALC_OSAVI = "CALC_OSAVI"
    CALC_SAVI = "CALC_SAVI"
    CALC_MSAVI = "CALC_MSAVI"
    CALC_CIRE = "CALC_CIRE"
    EXTRA_INDICES = "EXTRA_INDICES"
    CALC_ADVANCED_METRICS = "CALC_ADVANCED_METRICS"
    REMOVE_SOIL = "REMOVE_SOIL"
    MASK_INDEX = "MASK_INDEX"
    STD_MULTIPLIER = "STD_MULTIPLIER"
    USE_MANUAL_BOUNDS = "USE_MANUAL_BOUNDS"
    MANUAL_LOW_THR = "MANUAL_LOW_THR"
    MANUAL_HIGH_THR = "MANUAL_HIGH_THR"
    FILTER_MODE = "FILTER_MODE"
    MEDIAN_KERNEL = "MEDIAN_KERNEL"
    SIEVE_PIXELS = "SIEVE_PIXELS"
    GROUP_OUTPUTS = "GROUP_OUTPUTS"
    EXPORT_XLSX = "EXPORT_XLSX"
    OUTPUT_FOLDER = "OUTPUT_FOLDER"
    OUTPUT_SHAPE = "OUTPUT_SHAPE"
    OUTPUT_XLSX = "OUTPUT_XLSX"
    OUTPUT_JSON = "OUTPUT_JSON"

    def __init__(self):
        super().__init__()
        self._pending_qmls = []
        self._grouped_payload = None

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterEnum(self.CROP_PROFILE, "0. Perfil de Cultura", CROP_PROFILES_LIST, defaultValue=0))
        self.addParameter(QgsProcessingParameterString(self.IMG_DATE, "Data da Imagem (DD/MM/AAAA ou DDMMAA)", "", optional=True))
        self.addParameter(QgsProcessingParameterRasterLayer(self.INPUT_RASTER, "1A. Ortofoto ou Imagem Multibanda (Opcional se usar 1B)", optional=True))
        self.addParameter(QgsProcessingParameterString(self.INPUT_BANDS_SOURCE, "1B. Pasta .SAFE / Pasta de Bandas ou .ZIP Copernicus (Opcional)", "", optional=True))
        self.addParameter(
            QgsProcessingParameterEnum(
                self.BOA_OFFSET_MODE,
                "Offset Radiometrico Sentinel-2 (BOA)",
                [
                    "Automatico (Detecta MTD_MSIL2A / PB 04.00+)",
                    "Aplicar -1000 DN (Sentinel-2 PB 04.00+)",
                    "Sem Offset (0)",
                ],
                defaultValue=0,
            )
        )
        self.addParameter(QgsProcessingParameterBoolean(self.APPLY_SCL_MASK, "Mascarar Nuvens e Sombras via Banda SCL (Copernicus)", True))
        self.addParameter(QgsProcessingParameterVectorLayer(self.INPUT_SHAPE, "2. Camada de Parcelas / Talhoes (Opcional)", [PROC_SOURCE_POLYGON], optional=True))
        self.addParameter(QgsProcessingParameterBoolean(self.USE_EDGE_BUFFER, "Aplicar Recuo de Bordadura Interna", False))
        self.addParameter(QgsProcessingParameterNumber(self.EDGE_BUFFER_DIST, "Recuo de Bordadura Interna (m)", PARAM_NUM_DOUBLE, 0.20, False, 0.0, 10.0))
        self.addParameter(
            QgsProcessingParameterEnum(
                self.SENSOR_PRESET,
                "3. Sensor",
                [
                    "RGB WebODM (R=1, G=2, B=3 — Padrao ExGR + Otsu)",
                    "RGN WebODM (R=1, G=2, NIR=3, RE=4 — Inclui OSAVI)",
                    "Sentinel-2 (B=2, G=3, R=4, NIR=8, RE=9 — Escala BOA 10000)",
                    "Agisoft Metashape 8 Bandas (B=1, G=2, R=3, RE=5, NIR=7)",
                    "Customizado (0 = inexistente)",
                ],
                defaultValue=0,
            )
        )
        self.addParameter(QgsProcessingParameterNumber(self.BAND_R, "Banda R (-1 = Preset | 0 = Ausente)", PARAM_NUM_INT, -1, False, -1))
        self.addParameter(QgsProcessingParameterNumber(self.BAND_G, "Banda G (-1 = Preset | 0 = Ausente)", PARAM_NUM_INT, -1, False, -1))
        self.addParameter(QgsProcessingParameterNumber(self.BAND_B, "Banda B (-1 = Preset | 0 = Ausente)", PARAM_NUM_INT, -1, False, -1))
        self.addParameter(QgsProcessingParameterNumber(self.BAND_NIR, "Banda NIR (-1 = Preset | 0 = Ausente)", PARAM_NUM_INT, -1, False, -1))
        self.addParameter(QgsProcessingParameterNumber(self.BAND_RE, "Banda RedEdge (-1 = Preset | 0 = Ausente)", PARAM_NUM_INT, -1, False, -1))

        for k, lbl, def_v in [
            (self.CALC_EXGR, "[RGB] Indice: EXGR (Padrao RGB + Otsu)", True),
            (self.CALC_NGRDI, "[RGB] Indice: NGRDI", False),
            (self.CALC_VARI, "[RGB] Indice: VARI", False),
            (self.CALC_GLI, "[RGB] Indice: GLI", False),
            (self.CALC_EXG, "[RGB] Indice: EXG", False),
            (self.CALC_BI, "[RGB] Indice: BI", False),
            (self.CALC_OSAVI, "[NIR] Indice: OSAVI (Multiespectral)", False),
            (self.CALC_NDVI, "[NIR] Indice: NDVI", False),
            (self.CALC_GNDVI, "[NIR] Indice: GNDVI", False),
            (self.CALC_NDRE, "[NIR+RE] Indice: NDRE", False),
            (self.CALC_SAVI, "[NIR] Indice: SAVI", False),
            (self.CALC_MSAVI, "[NIR] Indice: MSAVI", False),
            (self.CALC_CIRE, "[NIR+RE] Indice: CIRE", False),
        ]:
            self.addParameter(QgsProcessingParameterBoolean(k, lbl, def_v))

        self.addParameter(QgsProcessingParameterString(self.EXTRA_INDICES, "Indices Adicionais Manuais (separados por virgula)", "", optional=True))
        self.addParameter(QgsProcessingParameterBoolean(self.CALC_ADVANCED_METRICS, "Calcular P10, P90 e Uniformidade (IUD%)", True))
        self.addParameter(QgsProcessingParameterBoolean(self.REMOVE_SOIL, "4. Remover Solo Exposto (Limiar de Otsu)", True))
        self.addParameter(QgsProcessingParameterEnum(self.MASK_INDEX, "Indice Base para Mascara de Solo (Otsu)", ALL_INDICES_LIST, defaultValue=4))
        self.addParameter(QgsProcessingParameterNumber(self.STD_MULTIPLIER, "Multiplicador DP (k)", PARAM_NUM_DOUBLE, 0.5, False, 0.1, 3.0))
        self.addParameter(QgsProcessingParameterBoolean(self.USE_MANUAL_BOUNDS, "Usar Limiares Manuais Assimetricos [Baixo / Alto]", False))
        self.addParameter(QgsProcessingParameterNumber(self.MANUAL_LOW_THR, "Limiar Manual: Baixo <", PARAM_NUM_DOUBLE, 0.15, optional=True))
        self.addParameter(QgsProcessingParameterNumber(self.MANUAL_HIGH_THR, "Limiar Manual: Medio ate", PARAM_NUM_DOUBLE, 0.35, optional=True))
        self.addParameter(QgsProcessingParameterEnum(self.FILTER_MODE, "Filtro Espacial no Raster", ["Hibrido (Mediana + Sieve)", "Apenas Mediana", "Apenas Sieve", "Sem Filtro"], defaultValue=0))
        self.addParameter(QgsProcessingParameterNumber(self.MEDIAN_KERNEL, "Janela Mediana", PARAM_NUM_INT, 3, False, 3, 15))
        self.addParameter(QgsProcessingParameterNumber(self.SIEVE_PIXELS, "Minimo de Pixels Isolados (Sieve)", PARAM_NUM_INT, 25, False, 2, 5000))
        self.addParameter(QgsProcessingParameterBoolean(self.GROUP_OUTPUTS, "Agrupar Camadas Geradas no Topo do Projeto (Subpastas + GPKG Unico)", True))
        self.addParameter(QgsProcessingParameterBoolean(self.EXPORT_XLSX, "Exportar Planilha Excel (.xlsx) [Opcional]", False))
        self.addParameter(QgsProcessingParameterFolderDestination(self.OUTPUT_FOLDER, "Pasta de Resultados"))
        self.addParameter(QgsProcessingParameterVectorDestination(self.OUTPUT_SHAPE, "Exportar Copia Vetorial (.gpkg/.shp) [Opcional]", optional=True, createByDefault=False))
        self.addParameter(QgsProcessingParameterFileDestination(self.OUTPUT_XLSX, "Exportar Planilha (.xlsx) [Opcional]", fileFilter="Planilha Excel (*.xlsx)", optional=True, createByDefault=False))

    def processAlgorithm(self, parameters, context, feedback):
        self._pending_qmls = []
        self._grouped_payload = None
        _check_canceled(feedback)
        _set_progress(feedback, 2)

        crop_prof = self.parameterAsEnum(parameters, self.CROP_PROFILE, context)
        rl = self.parameterAsRasterLayer(parameters, self.INPUT_RASTER, context)
        bands_source = self.parameterAsString(parameters, self.INPUT_BANDS_SOURCE, context).strip()
        boa_mode = self.parameterAsEnum(parameters, self.BOA_OFFSET_MODE, context)
        apply_scl = self.parameterAsBool(parameters, self.APPLY_SCL_MASK, context)
        group_outputs = self.parameterAsBool(parameters, self.GROUP_OUTPUTS, context)
        export_xlsx = self.parameterAsBool(parameters, self.EXPORT_XLSX, context)

        using_bands_dir = bool(bands_source)
        if not using_bands_dir and (not rl or not rl.isValid()):
            raise QgsProcessingException("Selecione uma camada raster valida (1A) ou informe uma pasta/.zip de bandas (1B).")

        sl_orig = self.parameterAsVectorLayer(parameters, self.INPUT_SHAPE, context)
        use_ebuf = self.parameterAsBool(parameters, self.USE_EDGE_BUFFER, context)
        ebuf_dist = self.parameterAsDouble(parameters, self.EDGE_BUFFER_DIST, context)
        pr = self.parameterAsEnum(parameters, self.SENSOR_PRESET, context)

        qa_rep = inspect_inputs(
            raster_source=(bands_source if using_bands_dir else rl),
            input_mode=("bands_folder" if using_bands_dir else "multiband"),
            vector_source=sl_orig,
            sensor_preset=pr,
            profile_code=crop_prof,
            edge_buffer_m=(ebuf_dist if use_ebuf else 0.0),
        )
        _check_preflight_or_raise(qa_rep, feedback)
        qa_adj = qa_rep.get("auto_adjustments", {})

        if using_bands_dir and qa_adj.get("sensor_preset_hint") is not None and pr == 0:
            pr = int(qa_adj["sensor_preset_hint"])

        prof_cfg = resolve_agronomic_profile_defaults(crop_prof, pr)
        pr = prof_cfg["sensor_preset"]

        is_s2_run = bool(pr == 2 or qa_rep.get("metrics", {}).get("is_sentinel2"))
        if not is_s2_run:
            boa_mode = 2
            apply_scl = False

        in_r = self.parameterAsInt(parameters, self.BAND_R, context)
        in_g = self.parameterAsInt(parameters, self.BAND_G, context)
        in_b = self.parameterAsInt(parameters, self.BAND_B, context)
        in_nir = self.parameterAsInt(parameters, self.BAND_NIR, context)
        in_re = self.parameterAsInt(parameters, self.BAND_RE, context)

        checked_idxs = [
            n
            for k, n in [
                (self.CALC_EXGR, "EXGR"),
                (self.CALC_NGRDI, "NGRDI"),
                (self.CALC_VARI, "VARI"),
                (self.CALC_GLI, "GLI"),
                (self.CALC_EXG, "EXG"),
                (self.CALC_BI, "BI"),
                (self.CALC_OSAVI, "OSAVI"),
                (self.CALC_NDVI, "NDVI"),
                (self.CALC_GNDVI, "GNDVI"),
                (self.CALC_NDRE, "NDRE"),
                (self.CALC_SAVI, "SAVI"),
                (self.CALC_MSAVI, "MSAVI"),
                (self.CALC_CIRE, "CIRE"),
            ]
            if self.parameterAsBool(parameters, k, context)
        ]

        idxs = list(checked_idxs)
        ex = self.parameterAsString(parameters, self.EXTRA_INDICES, context)
        if ex:
            for it in ex.split(","):
                c = sanitize_filename_token(it.strip().upper(), "")
                if c in ALL_INDICES_LIST and c not in idxs:
                    idxs.append(c)
                elif c and c not in ALL_INDICES_LIST:
                    feedback.pushWarning(f"Indice adicional desconhecido ignorado: '{c}'.")

        if not idxs:
            raise QgsProcessingException(
                "Nenhum indice espectral foi marcado para calculo. Marque ao menos um indice."
            )

        adv_m = self.parameterAsBool(parameters, self.CALC_ADVANCED_METRICS, context)
        rem_soil = self.parameterAsBool(parameters, self.REMOVE_SOIL, context)
        m_idx = ALL_INDICES_LIST[self.parameterAsEnum(parameters, self.MASK_INDEX, context)]
        k_std = self.parameterAsDouble(parameters, self.STD_MULTIPLIER, context)
        use_man = self.parameterAsBool(parameters, self.USE_MANUAL_BOUNDS, context)
        man_lo = self.parameterAsDouble(parameters, self.MANUAL_LOW_THR, context)
        man_hi = self.parameterAsDouble(parameters, self.MANUAL_HIGH_THR, context)
        manual_bounds = (man_lo, man_hi) if (use_man and man_lo < man_hi) else None

        fmode = self.parameterAsEnum(parameters, self.FILTER_MODE, context)
        mk = self.parameterAsInt(parameters, self.MEDIAN_KERNEL, context)
        spx = self.parameterAsInt(parameters, self.SIEVE_PIXELS, context)
        if crop_prof == 5 or qa_adj.get("disable_spatial_filters"):
            if fmode != 3:
                feedback.pushInfo("Filtro espacial desativado automaticamente (GSD orbital ou baixa densidade de pixels/parcela).")
            fmode = 3
            spx = 2

        raw_date_in = self.parameterAsString(parameters, self.IMG_DATE, context).strip()
        if not raw_date_in and qa_adj.get("detected_date_ddmmaa"):
            img_date = qa_adj["detected_date_ddmmaa"]
        else:
            img_date = normalize_img_date_ddmmaa(raw_date_in)

        out_dir = self.parameterAsString(parameters, self.OUTPUT_FOLDER, context)
        rasters_dir, vetores_dir, relatorios_dir = prepare_execution_subdirs(out_dir)

        user_out_shp = self.parameterAsOutputLayer(parameters, self.OUTPUT_SHAPE, context)
        user_out_xlsx = self.parameterAsFileOutput(parameters, self.OUTPUT_XLSX, context)
        if user_out_xlsx:
            out_xlsx = user_out_xlsx
        elif export_xlsx and sl_orig:
            out_xlsx = os.path.join(relatorios_dir, f"Planilha_Indices_Parcelas_{img_date}.xlsx")
        else:
            out_xlsx = ""

        target_crs = _crs_from_bands_source(bands_source) if using_bands_dir else rl.crs()
        sl = prepare_metric_buffered_plots(sl_orig, target_crs, use_ebuf, ebuf_dist, context, feedback) if sl_orig else None

        tmp_workspaces = []
        ds = None
        vector_specs = []
        raster_specs = []
        bundle_gpkg = None
        plot_summary = {}
        otsu_used_val = None
        calculated_names = []

        try:
            _check_canceled(feedback)
            _set_progress(feedback, 12)
            ds, R, G, B, NIR, RE, vm, tmp_workspaces = prepare_clipped_raster_and_bands(
                rl, sl, pr, in_r, in_g, in_b, in_nir, in_re, out_dir, context, feedback,
                bands_source_path=(bands_source if using_bands_dir else None),
                boa_offset_mode=boa_mode,
                apply_scl_mask=apply_scl,
            )

            _check_canceled(feedback)
            fcv = None
            if rem_soil:
                try:
                    mm_raw = calc_idx(m_idx, R, G, B, NIR, RE)
                except QgsProcessingException:
                    fallback_m = "OSAVI" if (NIR is not None and R is not None) else "EXGR"
                    feedback.pushWarning(f"Mascara Otsu '{m_idx}' indisponivel para as bandas carregadas; usando '{fallback_m}'.")
                    mm_raw = calc_idx(fallback_m, R, G, B, NIR, RE)
                    m_idx = fallback_m
                mm = np.where(vm, mm_raw, np.nan)
                thr_otsu = otsu_thr(mm)
                otsu_used_val = float(thr_otsu)
                feedback.pushInfo(f"Limiar de Otsu ({m_idx}) calculado: {thr_otsu:.4f}")
                vg = mm >= thr_otsu
                fcv = np.where(vm, np.where(vg, 100.0, 0.0), np.nan)
                vm = vm & vg
                del mm_raw, mm, vg

            metrics = {}
            total_i = max(1, len(idxs))
            for r_i, name in enumerate(idxs):
                _check_canceled(feedback)
                _set_progress(feedback, 20 + int((r_i / float(total_i)) * 50))
                safe_name = sanitize_filename_token(name, "INDICE")
                try:
                    idx_raw = calc_idx(name, R, G, B, NIR, RE)
                except QgsProcessingException as e_idx:
                    feedback.pushWarning(f"Pulando indice {name}: {str(e_idx)}")
                    continue

                arr = np.where(vm, idx_raw, np.nan)
                del idx_raw
                tif = os.path.join(rasters_dir, f"{safe_name}_{img_date}.tif")
                qml_file = os.path.splitext(tif)[0] + ".qml"
                save_geotiff(tif, arr, ds, -9999.0)
                cls_a, gm, gs, p2, p98 = classify_std_sieve(
                    arr, k_std, fmode, mk, spx, ds, out_tif=None, manual_bounds=manual_bounds
                )
                calculated_names.append(safe_name)
                if sl is not None:
                    metrics[safe_name] = (arr, cls_a)
                else:
                    # Sem camada vetorial, libera imediatamente cada matriz da RAM
                    del arr, cls_a
                self._pending_qmls.append((tif, qml_file, p2, p98, False))

                r_spec = {
                    "path": tif,
                    "name": f"{safe_name}_{img_date}",
                    "vmin": p2,
                    "vmax": p98,
                    "invert": False,
                    "qml_path": qml_file,
                    "visible": (len(raster_specs) == 0),
                }
                raster_specs.append(r_spec)
                if not group_outputs:
                    r_details = QgsProcessingContext.LayerDetails(r_spec["name"], context.project(), "")
                    r_pp = RasterStylePostProcessor(p2, p98, invert=False, qml_path=qml_file)
                    _POST_PROCESSORS_KEEPALIVE.append(r_pp)
                    r_details.setPostProcessor(r_pp)
                    context.addLayerToLoadOnCompletion(tif, r_details)

            if sl:
                _check_canceled(feedback)
                _set_progress(feedback, 74)
                grid_cache = rasterize_plots_grid(sl, ds, all_touched=bool(qa_adj.get("use_all_touched")))
                plot_summary = export_plot_stats(
                    sl, None, out_xlsx or None, ds, metrics, fcv,
                    adv_metrics=adv_m, weed_mask=None, precomputed_grid=grid_cache
                ) or {}
                if metrics:
                    bundle_gpkg = resolve_unlocked_gpkg_path(
                        vetores_dir, f"GEMAP_{img_date}.gpkg", context.project()
                    )
                    m_total = max(1, len(metrics))
                    for idx_i, (m_key, m_tup) in enumerate(metrics.items()):
                        _check_canceled(feedback)
                        _set_progress(feedback, 78 + int((idx_i / float(m_total)) * 18))
                        tbl_name = f"{m_key}_{img_date}"
                        export_single_metric_plot_stats(
                            sl,
                            bundle_gpkg,
                            ds,
                            m_key,
                            m_tup,
                            fcv_arr=fcv,
                            adv_metrics=adv_m,
                            precomputed_grid=grid_cache,
                            layer_name=tbl_name,
                            overwrite_file=(idx_i == 0),
                        )
                        v_uri = f"{bundle_gpkg}|layername={tbl_name}"
                        v_spec = {
                            "uri": v_uri,
                            "name": tbl_name,
                            "kind": "plot",
                            "metric": m_key,
                            "visible": (idx_i == 0),
                        }
                        vector_specs.append(v_spec)
                        if not group_outputs:
                            p_details = QgsProcessingContext.LayerDetails(tbl_name, context.project(), "")
                            p_pp = PlotSummaryPostProcessor(m_key)
                            _POST_PROCESSORS_KEEPALIVE.append(p_pp)
                            p_details.setPostProcessor(p_pp)
                            context.addLayerToLoadOnCompletion(v_uri, p_details)

                    if user_out_shp and os.path.abspath(user_out_shp) != os.path.abspath(bundle_gpkg):
                        first_key = next(iter(metrics.keys()))
                        first_tbl = f"{first_key}_{img_date}"
                        if user_out_shp.lower().endswith(".gpkg"):
                            safe_remove_file(user_out_shp)
                            shutil.copy2(bundle_gpkg, user_out_shp)
                        else:
                            export_single_metric_plot_stats(
                                sl, user_out_shp, ds, first_key, metrics[first_key],
                                fcv_arr=fcv, adv_metrics=adv_m, precomputed_grid=grid_cache
                            )
                        _configure_explicit_output_shape(context, user_out_shp, first_tbl, first_key)

            ds = None
        finally:
            ds = None
            for ws_clean in tmp_workspaces:
                cleanup_temp_workspace(ws_clean)

        # Manifesto JSON canônico da extração (sempre gerado; XLSX opcional)
        primary_src_path = bands_source if using_bands_dir else (rl.source().split("|")[0] if rl else "")
        src_paths = [primary_src_path]
        if sl_orig:
            src_paths.append(sl_orig.source().split("|")[0])
        rs_meta, qa_enriched = build_qa_summary_dict(
            qa_rep,
            input_mode=("bands_folder" if using_bands_dir else "multiband"),
            sensor_preset=pr,
            source_path=primary_src_path,
            derived_raster_path=(raster_specs[0]["path"] if raster_specs else ""),
            scl_applied=bool(apply_scl and is_s2_run),
        )
        json_path = os.path.join(relatorios_dir, f"Relatorio_Extracao_Indices_{img_date}.json")
        ext_bundle = create_report_bundle(
            scope="EXTRACAO",
            index_name=(calculated_names[0] if len(calculated_names) == 1 else "INDICES"),
            date_tag=img_date,
            results={
                "indices_calculated": calculated_names,
                "otsu_threshold": otsu_used_val,
                "n_plots": plot_summary.get("n_plots", 0),
                "summary_headers": plot_summary.get("summary_headers", []),
                "summary_rows": plot_summary.get("summary_rows", []),
                "rasters": [r["path"] for r in raster_specs],
                "gpkg_bundle": bundle_gpkg or "",
            },
            spatial_context=_build_spatial_context(sl_orig, rl),
            qa_summary=qa_enriched,
            raster_source=rs_meta,
            processing_params={
                "crop_profile": crop_prof,
                "sensor_preset": pr,
                "remove_soil": rem_soil,
                "mask_index": m_idx,
                "filter_mode": fmode,
                "k_std": k_std,
                "export_xlsx": bool(out_xlsx),
            },
            source_paths=src_paths,
            optional_outputs={"xlsx": out_xlsx} if (sl and out_xlsx and os.path.exists(out_xlsx)) else {},
        )
        save_report_bundle_json(ext_bundle, json_path)
        _set_progress(feedback, 100)

        if group_outputs and (vector_specs or raster_specs):
            prof_short = CROP_PROFILES_LIST[crop_prof].split("-", 1)[-1].split(":")[0].strip() if 0 <= crop_prof < len(CROP_PROFILES_LIST) else "Indices"
            self._grouped_payload = {
                "title": f"GEMAP SR1 — {_fmt_ddmmaa_slash(img_date)} ({prof_short})",
                "vectors": vector_specs,
                "rasters": raster_specs,
            }

        res = {self.OUTPUT_FOLDER: out_dir, self.OUTPUT_JSON: json_path}
        if sl and user_out_shp:
            res[self.OUTPUT_SHAPE] = user_out_shp
        if sl and out_xlsx and os.path.exists(out_xlsx):
            res[self.OUTPUT_XLSX] = out_xlsx
        return res

    def postProcessAlgorithm(self, context, feedback):
        if self._grouped_payload:
            load_outputs_into_qgis_group(
                context.project(),
                self._grouped_payload["title"],
                self._grouped_payload["vectors"],
                self._grouped_payload["rasters"],
                feedback=feedback,
            )
            self._grouped_payload = None
        for tif_p, qml_p, lo, hi, inv in self._pending_qmls:
            if not os.path.exists(qml_p) and os.path.exists(tif_p):
                save_rdylgn_qml(tif_p, lo, hi, invert=inv)
        self._pending_qmls = []
        return super().postProcessAlgorithm(context, feedback)

    def name(self):
        return "unified_pipeline"

    def displayName(self):
        return "02A. Indices Espectrais por Cultura"

    def group(self):
        return "GEMAP SR1 - Fenotipagem e Estatistica"

    def groupId(self):
        return "gemap_sr1_group"

    def createInstance(self):
        return GemapUnifiedPipelineAlgorithm()


class GemapWeedsAlgorithm(QgsProcessingAlgorithm):
    IMG_DATE = "IMG_DATE"
    INPUT_RASTER = "INPUT_RASTER"
    INPUT_BANDS_SOURCE = "INPUT_BANDS_SOURCE"
    INPUT_SHAPE = "INPUT_SHAPE"
    USE_EDGE_BUFFER = "USE_EDGE_BUFFER"
    EDGE_BUFFER_DIST = "EDGE_BUFFER_DIST"
    SENSOR_PRESET = "SENSOR_PRESET"
    BAND_R = "BAND_R"
    BAND_G = "BAND_G"
    BAND_B = "BAND_B"
    BAND_NIR = "BAND_NIR"
    BAND_RE = "BAND_RE"
    MASK_INDEX = "MASK_INDEX"
    WEED_MIN_CM2 = "WEED_MIN_CM2"
    WEED_MAX_M2 = "WEED_MAX_M2"
    CALC_FCV = "CALC_FCV"
    GROUP_OUTPUTS = "GROUP_OUTPUTS"
    EXPORT_XLSX = "EXPORT_XLSX"
    OUTPUT_FOLDER = "OUTPUT_FOLDER"
    OUTPUT_SHAPE = "OUTPUT_SHAPE"
    OUTPUT_XLSX = "OUTPUT_XLSX"
    OUTPUT_JSON = "OUTPUT_JSON"

    def __init__(self):
        super().__init__()
        self._grouped_payload = None

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterRasterLayer(self.INPUT_RASTER, "1A. Ortofoto ou Imagem (Opcional se usar 1B)", optional=True))
        self.addParameter(QgsProcessingParameterString(self.INPUT_BANDS_SOURCE, "1B. Pasta de Bandas Individuais (Opcional)", "", optional=True))
        self.addParameter(QgsProcessingParameterString(self.IMG_DATE, "Data da Imagem (DD/MM/AAAA ou DDMMAA)", "", optional=True))
        self.addParameter(QgsProcessingParameterVectorLayer(self.INPUT_SHAPE, "2. Camada de Parcelas (Opcional)", [PROC_SOURCE_POLYGON], optional=True))
        self.addParameter(QgsProcessingParameterBoolean(self.USE_EDGE_BUFFER, "Aplicar Recuo de Bordadura Interna", False))
        self.addParameter(QgsProcessingParameterNumber(self.EDGE_BUFFER_DIST, "Recuo de Bordadura Interna (m)", PARAM_NUM_DOUBLE, 0.20, False, 0.0, 10.0))
        self.addParameter(
            QgsProcessingParameterEnum(
                self.SENSOR_PRESET,
                "3. Sensor",
                [
                    "RGB WebODM (R=1, G=2, B=3)",
                    "RGN WebODM (R=1, G=2, NIR=3, RE=4)",
                    "Sentinel-2 (B=2, G=3, R=4, NIR=8, RE=9)",
                    "Agisoft Metashape 8 Bandas (B=1, G=2, R=3, RE=5, NIR=7)",
                    "Customizado (0 = inexistente)",
                ],
                defaultValue=0,
            )
        )
        self.addParameter(QgsProcessingParameterNumber(self.BAND_R, "Banda R (-1 = Preset | 0 = Ausente)", PARAM_NUM_INT, -1, False, -1))
        self.addParameter(QgsProcessingParameterNumber(self.BAND_G, "Banda G (-1 = Preset | 0 = Ausente)", PARAM_NUM_INT, -1, False, -1))
        self.addParameter(QgsProcessingParameterNumber(self.BAND_B, "Banda B (-1 = Preset | 0 = Ausente)", PARAM_NUM_INT, -1, False, -1))
        self.addParameter(QgsProcessingParameterNumber(self.BAND_NIR, "Banda NIR (-1 = Preset | 0 = Ausente)", PARAM_NUM_INT, -1, False, -1))
        self.addParameter(QgsProcessingParameterNumber(self.BAND_RE, "Banda RedEdge (-1 = Preset | 0 = Ausente)", PARAM_NUM_INT, -1, False, -1))
        self.addParameter(QgsProcessingParameterEnum(self.MASK_INDEX, "Indice Base para Segmentacao", ALL_INDICES_LIST, defaultValue=4))
        self.addParameter(QgsProcessingParameterNumber(self.WEED_MIN_CM2, "Area Minima de Planta / Foco (cm2)", PARAM_NUM_DOUBLE, 25.0, False, 1.0, 5000.0))
        self.addParameter(QgsProcessingParameterNumber(self.WEED_MAX_M2, "Area Maxima de Mancha Individual (m2)", PARAM_NUM_DOUBLE, 2.50, False, 0.01, 100.0))
        self.addParameter(QgsProcessingParameterBoolean(self.CALC_FCV, "Incluir Cobertura Vegetal Geral da Parcela (FCV_Pct / Solo_Sup_Pct)", True))
        self.addParameter(QgsProcessingParameterBoolean(self.GROUP_OUTPUTS, "Agrupar Camadas Geradas no Topo do Projeto (Subpastas + GPKG Unico)", True))
        self.addParameter(QgsProcessingParameterBoolean(self.EXPORT_XLSX, "Exportar Planilha Excel (.xlsx) [Opcional]", False))
        self.addParameter(QgsProcessingParameterFolderDestination(self.OUTPUT_FOLDER, "Pasta de Focos de Daninhas"))
        self.addParameter(QgsProcessingParameterVectorDestination(self.OUTPUT_SHAPE, "Exportar Copia Vetorial Daninhas (.gpkg/.shp) [Opcional]", optional=True, createByDefault=False))
        self.addParameter(QgsProcessingParameterFileDestination(self.OUTPUT_XLSX, "Exportar Planilha (.xlsx) [Opcional]", fileFilter="Planilha Excel (*.xlsx)", optional=True, createByDefault=False))

    def processAlgorithm(self, parameters, context, feedback):
        self._grouped_payload = None
        _check_canceled(feedback)
        _set_progress(feedback, 5)

        rl = self.parameterAsRasterLayer(parameters, self.INPUT_RASTER, context)
        bands_source = self.parameterAsString(parameters, self.INPUT_BANDS_SOURCE, context).strip()
        using_bands_dir = bool(bands_source)
        if not using_bands_dir and (not rl or not rl.isValid()):
            raise QgsProcessingException("Selecione uma camada raster valida (1A) ou pasta de bandas (1B).")

        sl_orig = self.parameterAsVectorLayer(parameters, self.INPUT_SHAPE, context)
        use_ebuf = self.parameterAsBool(parameters, self.USE_EDGE_BUFFER, context)
        ebuf_dist = self.parameterAsDouble(parameters, self.EDGE_BUFFER_DIST, context)
        pr = self.parameterAsEnum(parameters, self.SENSOR_PRESET, context)
        in_r = self.parameterAsInt(parameters, self.BAND_R, context)
        in_g = self.parameterAsInt(parameters, self.BAND_G, context)
        in_b = self.parameterAsInt(parameters, self.BAND_B, context)
        in_nir = self.parameterAsInt(parameters, self.BAND_NIR, context)
        in_re = self.parameterAsInt(parameters, self.BAND_RE, context)
        m_idx = ALL_INDICES_LIST[self.parameterAsEnum(parameters, self.MASK_INDEX, context)]
        w_min_cm2 = self.parameterAsDouble(parameters, self.WEED_MIN_CM2, context)
        w_max_m2 = self.parameterAsDouble(parameters, self.WEED_MAX_M2, context)
        calc_fcv = self.parameterAsBool(parameters, self.CALC_FCV, context)
        group_outputs = self.parameterAsBool(parameters, self.GROUP_OUTPUTS, context)
        export_xlsx = self.parameterAsBool(parameters, self.EXPORT_XLSX, context)

        qa_rep = inspect_inputs(
            raster_source=(bands_source if using_bands_dir else rl),
            input_mode=("bands_folder" if using_bands_dir else "multiband"),
            vector_source=sl_orig,
            sensor_preset=pr,
            profile_code=7,
            edge_buffer_m=(ebuf_dist if use_ebuf else 0.0),
            weed_min_cm2=w_min_cm2,
        )
        _check_preflight_or_raise(qa_rep, feedback)

        img_date = normalize_img_date_ddmmaa(self.parameterAsString(parameters, self.IMG_DATE, context))
        out_dir = self.parameterAsString(parameters, self.OUTPUT_FOLDER, context)
        _rasters_dir, vetores_dir, relatorios_dir = prepare_execution_subdirs(out_dir)

        user_out_shp = self.parameterAsOutputLayer(parameters, self.OUTPUT_SHAPE, context)
        user_out_xlsx = self.parameterAsFileOutput(parameters, self.OUTPUT_XLSX, context)
        if user_out_xlsx:
            out_xlsx = user_out_xlsx
        elif export_xlsx and sl_orig:
            out_xlsx = os.path.join(relatorios_dir, f"Planilha_Plantas_Daninhas_{img_date}.xlsx")
        else:
            out_xlsx = ""

        target_crs = _crs_from_bands_source(bands_source) if using_bands_dir else rl.crs()
        sl = prepare_metric_buffered_plots(sl_orig, target_crs, use_ebuf, ebuf_dist, context, feedback) if sl_orig else None

        bundle_gpkg = resolve_unlocked_gpkg_path(vetores_dir, f"GEMAP_{img_date}.gpkg", context.project())
        foci_tbl = f"Focos_Daninhas_{img_date}"
        plots_tbl = f"Daninhas_{img_date}"
        vector_specs = []
        tmp_workspaces = []
        ds = None
        plot_summary = {}
        weed_px_total = 0

        try:
            _check_canceled(feedback)
            _set_progress(feedback, 20)
            ds, R, G, B, NIR, RE, vm, tmp_workspaces = prepare_clipped_raster_and_bands(
                rl, sl, pr, in_r, in_g, in_b, in_nir, in_re, out_dir, context, feedback,
                bands_source_path=(bands_source if using_bands_dir else None),
                boa_offset_mode=2,
                apply_scl_mask=False,
            )
            _check_canceled(feedback)
            _set_progress(feedback, 45)
            mm = np.where(vm, calc_idx(m_idx, R, G, B, NIR, RE), np.nan)
            vg = mm >= otsu_thr(mm)
            fcv = np.where(vm, np.where(vg, 100.0, 0.0), np.nan) if calc_fcv else None

            weed_mask_arr, wgpkg_out = detect_and_count_weeds(
                mm, vm & vg, ds, bundle_gpkg, w_min_cm2, w_max_m2, context, feedback,
                layer_name=foci_tbl, append_to_gpkg=False,
            )
            weed_px_total = int(np.sum(weed_mask_arr > 0)) if weed_mask_arr is not None else 0
            if os.path.exists(wgpkg_out):
                f_uri = f"{wgpkg_out}|layername={foci_tbl}"
                vector_specs.append({"uri": f_uri, "name": foci_tbl, "kind": "weed_foci", "metric": None, "visible": True})
                if not group_outputs:
                    w_details = QgsProcessingContext.LayerDetails(foci_tbl, context.project(), "")
                    w_pp = WeedVectorPostProcessor()
                    _POST_PROCESSORS_KEEPALIVE.append(w_pp)
                    w_details.setPostProcessor(w_pp)
                    context.addLayerToLoadOnCompletion(f_uri, w_details)

            if sl:
                _check_canceled(feedback)
                _set_progress(feedback, 75)
                plot_summary = export_plot_stats(
                    sl, bundle_gpkg, out_xlsx or None, ds, {}, fcv,
                    adv_metrics=False, weed_mask=weed_mask_arr,
                    layer_name=plots_tbl, overwrite_file=False,
                ) or {}
                p_uri = f"{bundle_gpkg}|layername={plots_tbl}"
                vector_specs.insert(0, {"uri": p_uri, "name": plots_tbl, "kind": "plot", "metric": None, "visible": True})
                if not group_outputs:
                    p_details = QgsProcessingContext.LayerDetails(plots_tbl, context.project(), "")
                    p_pp = PlotSummaryPostProcessor()
                    _POST_PROCESSORS_KEEPALIVE.append(p_pp)
                    p_details.setPostProcessor(p_pp)
                    context.addLayerToLoadOnCompletion(p_uri, p_details)

                if user_out_shp and os.path.abspath(user_out_shp) != os.path.abspath(bundle_gpkg):
                    export_plot_stats(sl, user_out_shp, None, ds, {}, fcv, adv_metrics=False, weed_mask=weed_mask_arr)
                    _configure_explicit_output_shape(context, user_out_shp, plots_tbl, None)
            ds = None
        finally:
            ds = None
            for ws_clean in tmp_workspaces:
                cleanup_temp_workspace(ws_clean)

        json_path = os.path.join(relatorios_dir, f"Relatorio_Extracao_Daninhas_{img_date}.json")
        primary_src_path = bands_source if using_bands_dir else (rl.source().split("|")[0] if rl else "")
        src_paths = [primary_src_path]
        if sl_orig:
            src_paths.append(sl_orig.source().split("|")[0])
        rs_meta, qa_enriched = build_qa_summary_dict(
            qa_rep,
            input_mode=("bands_folder" if using_bands_dir else "multiband"),
            sensor_preset=pr,
            source_path=primary_src_path,
            derived_raster_path="",
            scl_applied=False,
        )
        w_bundle = create_report_bundle(
            scope="EXTRACAO",
            index_name="DANINHAS",
            date_tag=img_date,
            results={
                "mask_index": m_idx,
                "weed_pixels": weed_px_total,
                "n_plots": plot_summary.get("n_plots", 0),
                "summary_headers": plot_summary.get("summary_headers", []),
                "summary_rows": plot_summary.get("summary_rows", []),
                "gpkg_bundle": bundle_gpkg,
            },
            spatial_context=_build_spatial_context(sl_orig, rl),
            qa_summary=qa_enriched,
            raster_source=rs_meta,
            processing_params={"weed_min_cm2": w_min_cm2, "weed_max_m2": w_max_m2, "calc_fcv": calc_fcv, "export_xlsx": bool(out_xlsx)},
            source_paths=src_paths,
            optional_outputs={"xlsx": out_xlsx} if (sl and out_xlsx and os.path.exists(out_xlsx)) else {},
        )
        save_report_bundle_json(w_bundle, json_path)
        _set_progress(feedback, 100)

        if group_outputs and vector_specs:
            self._grouped_payload = {
                "title": f"GEMAP SR1 — {_fmt_ddmmaa_slash(img_date)} (Plantas Daninhas)",
                "vectors": vector_specs,
                "rasters": [],
            }

        res = {self.OUTPUT_FOLDER: out_dir, self.OUTPUT_JSON: json_path}
        if sl and user_out_shp:
            res[self.OUTPUT_SHAPE] = user_out_shp
        if sl and out_xlsx and os.path.exists(out_xlsx):
            res[self.OUTPUT_XLSX] = out_xlsx
        return res

    def postProcessAlgorithm(self, context, feedback):
        if self._grouped_payload:
            load_outputs_into_qgis_group(
                context.project(),
                self._grouped_payload["title"],
                self._grouped_payload["vectors"],
                self._grouped_payload["rasters"],
                feedback=feedback,
            )
            self._grouped_payload = None
        return super().postProcessAlgorithm(context, feedback)

    def name(self):
        return "weeds_pipeline"

    def displayName(self):
        return "02C. Plantas Daninhas (Identificacao e Contagem Isolada)"

    def group(self):
        return "GEMAP SR1 - Fenotipagem e Estatistica"

    def groupId(self):
        return "gemap_sr1_group"

    def createInstance(self):
        return GemapWeedsAlgorithm()


class GemapDJIThermalAlgorithm(QgsProcessingAlgorithm):
    IMG_DATE = "IMG_DATE"
    INPUT_THERMAL = "INPUT_THERMAL"
    THERMAL_BAND = "THERMAL_BAND"
    INPUT_SHAPE = "INPUT_SHAPE"
    USE_EDGE_BUFFER = "USE_EDGE_BUFFER"
    EDGE_BUFFER_DIST = "EDGE_BUFFER_DIST"
    CONVERSION_MODE = "CONVERSION_MODE"
    SCALE_FACTOR = "SCALE_FACTOR"
    OFFSET_VALUE = "OFFSET_VALUE"
    CALC_TEMP_C = "CALC_TEMP_C"
    CALC_CWSI = "CALC_CWSI"
    CWSI_MODE = "CWSI_MODE"
    T_WET_MANUAL = "T_WET_MANUAL"
    T_DRY_MANUAL = "T_DRY_MANUAL"
    CALC_ADVANCED_METRICS = "CALC_ADVANCED_METRICS"
    STD_MULTIPLIER = "STD_MULTIPLIER"
    USE_MANUAL_BOUNDS = "USE_MANUAL_BOUNDS"
    MANUAL_LOW_THR = "MANUAL_LOW_THR"
    MANUAL_HIGH_THR = "MANUAL_HIGH_THR"
    FILTER_MODE = "FILTER_MODE"
    MEDIAN_KERNEL = "MEDIAN_KERNEL"
    SIEVE_PIXELS = "SIEVE_PIXELS"
    GROUP_OUTPUTS = "GROUP_OUTPUTS"
    EXPORT_XLSX = "EXPORT_XLSX"
    OUTPUT_FOLDER = "OUTPUT_FOLDER"
    OUTPUT_SHAPE = "OUTPUT_SHAPE"
    OUTPUT_XLSX = "OUTPUT_XLSX"
    OUTPUT_JSON = "OUTPUT_JSON"

    def __init__(self):
        super().__init__()
        self._pending_qmls = []
        self._grouped_payload = None

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterRasterLayer(self.INPUT_THERMAL, "1. Ortomosaico Termal DJI"))
        self.addParameter(QgsProcessingParameterString(self.IMG_DATE, "Data da Imagem (DD/MM/AAAA ou DDMMAA)", "", optional=True))
        self.addParameter(QgsProcessingParameterNumber(self.THERMAL_BAND, "Banda Termal", PARAM_NUM_INT, 1, False, 1))
        self.addParameter(QgsProcessingParameterVectorLayer(self.INPUT_SHAPE, "2. Camada de Parcelas (Opcional)", [PROC_SOURCE_POLYGON], optional=True))
        self.addParameter(QgsProcessingParameterBoolean(self.USE_EDGE_BUFFER, "Aplicar Recuo de Bordadura Interna", False))
        self.addParameter(QgsProcessingParameterNumber(self.EDGE_BUFFER_DIST, "Recuo de Bordadura Interna (m)", PARAM_NUM_DOUBLE, 0.20, False, 0.0, 10.0))
        self.addParameter(QgsProcessingParameterEnum(self.CONVERSION_MODE, "3. Conversao Radiometrica para Celsius", ["Celsius Direto", "Centikelvin (DN/100-273.15)", "Decikelvin (DN/10-273.15)", "Linear"], defaultValue=0))
        self.addParameter(QgsProcessingParameterNumber(self.SCALE_FACTOR, "Ganho", PARAM_NUM_DOUBLE, 1.0))
        self.addParameter(QgsProcessingParameterNumber(self.OFFSET_VALUE, "Offset", PARAM_NUM_DOUBLE, 0.0))
        self.addParameter(QgsProcessingParameterBoolean(self.CALC_TEMP_C, "4A. Gerar Mapa e Estatisticas de Temperatura (Celsius)", True))
        self.addParameter(QgsProcessingParameterBoolean(self.CALC_CWSI, "4B. Calcular Indice de Estresse Hidrico (CWSI)", True))
        self.addParameter(QgsProcessingParameterEnum(self.CWSI_MODE, "Calibracao CWSI", ["Automatico (P5/P95)", "Manual"], defaultValue=0))
        self.addParameter(QgsProcessingParameterNumber(self.T_WET_MANUAL, "T_wet (C)", PARAM_NUM_DOUBLE, 22.0))
        self.addParameter(QgsProcessingParameterNumber(self.T_DRY_MANUAL, "T_dry (C)", PARAM_NUM_DOUBLE, 38.0))
        self.addParameter(QgsProcessingParameterBoolean(self.CALC_ADVANCED_METRICS, "Calcular P10, P90 e Uniformidade (IUD%)", True))
        self.addParameter(QgsProcessingParameterNumber(self.STD_MULTIPLIER, "Multiplicador DP (k)", PARAM_NUM_DOUBLE, 0.5, False, 0.1, 3.0))
        self.addParameter(QgsProcessingParameterBoolean(self.USE_MANUAL_BOUNDS, "Usar Limiares Manuais Assimetricos para Temp_C", False))
        self.addParameter(QgsProcessingParameterNumber(self.MANUAL_LOW_THR, "Limiar Manual Temp_C: Baixo <", PARAM_NUM_DOUBLE, 24.0, optional=True))
        self.addParameter(QgsProcessingParameterNumber(self.MANUAL_HIGH_THR, "Limiar Manual Temp_C: Medio ate", PARAM_NUM_DOUBLE, 32.0, optional=True))
        self.addParameter(QgsProcessingParameterEnum(self.FILTER_MODE, "Filtro", ["Hibrido", "Mediana", "Sieve", "Sem Filtro"], defaultValue=0))
        self.addParameter(QgsProcessingParameterNumber(self.MEDIAN_KERNEL, "Janela Mediana", PARAM_NUM_INT, 3, False, 3, 15))
        self.addParameter(QgsProcessingParameterNumber(self.SIEVE_PIXELS, "Minimo Sieve", PARAM_NUM_INT, 25, False, 2, 5000))
        self.addParameter(QgsProcessingParameterBoolean(self.GROUP_OUTPUTS, "Agrupar Camadas Geradas no Topo do Projeto (Subpastas + GPKG Unico)", True))
        self.addParameter(QgsProcessingParameterBoolean(self.EXPORT_XLSX, "Exportar Planilha Excel (.xlsx) [Opcional]", False))
        self.addParameter(QgsProcessingParameterFolderDestination(self.OUTPUT_FOLDER, "Pasta Termal"))
        self.addParameter(QgsProcessingParameterVectorDestination(self.OUTPUT_SHAPE, "Exportar Copia Vetorial Termal (.gpkg/.shp) [Opcional]", optional=True, createByDefault=False))
        self.addParameter(QgsProcessingParameterFileDestination(self.OUTPUT_XLSX, "Exportar Planilha Termal (.xlsx) [Opcional]", fileFilter="Planilha Excel (*.xlsx)", optional=True, createByDefault=False))

    def processAlgorithm(self, parameters, context, feedback):
        self._pending_qmls = []
        self._grouped_payload = None
        _check_canceled(feedback)
        _set_progress(feedback, 5)

        tl = self.parameterAsRasterLayer(parameters, self.INPUT_THERMAL, context)
        if not tl or not tl.isValid():
            raise QgsProcessingException("Selecione uma camada termal valida.")
        tb = self.parameterAsInt(parameters, self.THERMAL_BAND, context)
        sl_orig = self.parameterAsVectorLayer(parameters, self.INPUT_SHAPE, context)
        use_ebuf = self.parameterAsBool(parameters, self.USE_EDGE_BUFFER, context)
        ebuf_dist = self.parameterAsDouble(parameters, self.EDGE_BUFFER_DIST, context)
        cm = self.parameterAsEnum(parameters, self.CONVERSION_MODE, context)
        gn = self.parameterAsDouble(parameters, self.SCALE_FACTOR, context)
        of = self.parameterAsDouble(parameters, self.OFFSET_VALUE, context)
        calc_tc = self.parameterAsBool(parameters, self.CALC_TEMP_C, context)
        ccw = self.parameterAsBool(parameters, self.CALC_CWSI, context)
        if not calc_tc and not ccw:
            raise QgsProcessingException(
                "Marque ao menos uma variavel termal (Temperatura Celsius e/ou CWSI) para calcular."
            )
        cwm = self.parameterAsEnum(parameters, self.CWSI_MODE, context)
        twm = self.parameterAsDouble(parameters, self.T_WET_MANUAL, context)
        tdm = self.parameterAsDouble(parameters, self.T_DRY_MANUAL, context)
        adv_m = self.parameterAsBool(parameters, self.CALC_ADVANCED_METRICS, context)
        ks = self.parameterAsDouble(parameters, self.STD_MULTIPLIER, context)
        use_man = self.parameterAsBool(parameters, self.USE_MANUAL_BOUNDS, context)
        man_lo = self.parameterAsDouble(parameters, self.MANUAL_LOW_THR, context)
        man_hi = self.parameterAsDouble(parameters, self.MANUAL_HIGH_THR, context)
        manual_bounds = (man_lo, man_hi) if (use_man and man_lo < man_hi) else None

        fm = self.parameterAsEnum(parameters, self.FILTER_MODE, context)
        mk = self.parameterAsInt(parameters, self.MEDIAN_KERNEL, context)
        spx = self.parameterAsInt(parameters, self.SIEVE_PIXELS, context)
        group_outputs = self.parameterAsBool(parameters, self.GROUP_OUTPUTS, context)
        export_xlsx = self.parameterAsBool(parameters, self.EXPORT_XLSX, context)

        qa_rep = inspect_inputs(
            raster_source=tl,
            input_mode="thermal",
            vector_source=sl_orig,
            profile_code=8,
            edge_buffer_m=(ebuf_dist if use_ebuf else 0.0),
        )
        _check_preflight_or_raise(qa_rep, feedback)
        qa_adj = qa_rep.get("auto_adjustments", {})
        if qa_adj.get("disable_spatial_filters"):
            fm = 3
            spx = 2

        img_date = normalize_img_date_ddmmaa(self.parameterAsString(parameters, self.IMG_DATE, context))
        out_dir = self.parameterAsString(parameters, self.OUTPUT_FOLDER, context)
        rasters_dir, vetores_dir, relatorios_dir = prepare_execution_subdirs(out_dir)

        user_out_shp = self.parameterAsOutputLayer(parameters, self.OUTPUT_SHAPE, context)
        user_out_xlsx = self.parameterAsFileOutput(parameters, self.OUTPUT_XLSX, context)
        if user_out_xlsx:
            out_xlsx = user_out_xlsx
        elif export_xlsx and sl_orig:
            out_xlsx = os.path.join(relatorios_dir, f"Planilha_Termal_Parcelas_{img_date}.xlsx")
        else:
            out_xlsx = ""

        sl = prepare_metric_buffered_plots(sl_orig, tl.crs(), use_ebuf, ebuf_dist, context, feedback) if sl_orig else None

        src_path = tl.dataProvider().dataSourceUri().split("|")[0]
        try:
            orig_ds = gdal.Open(src_path)
        except Exception:
            orig_ds = None
        orig_bcount = orig_ds.RasterCount if orig_ds else 0
        orig_ds = None

        wp = src_path
        clipped_with_alpha = False
        tmp_ws = make_temp_workspace("gemap_sr1_tclip_")
        ct = os.path.join(tmp_ws, "tclip.tif")
        tmp_mask_gpkg = os.path.join(tmp_ws, "tmask.gpkg")
        ds = None
        vector_specs = []
        raster_specs = []
        bundle_gpkg = None
        plot_summary = {}

        try:
            _check_canceled(feedback)
            if sl:
                if sl.featureCount() == 0:
                    raise QgsProcessingException("A camada de parcelas informada esta vazia.")
                processing.run(
                    "native:savefeatures",
                    {"INPUT": sl, "OUTPUT": tmp_mask_gpkg},
                    context=context,
                    feedback=feedback,
                )
                wp = clip_raster_by_mask_safe(tl, tmp_mask_gpkg, ct, context, feedback)
                clipped_with_alpha = True

            try:
                ds = gdal.Open(wp)
            except Exception:
                ds = None
            if ds is None:
                raise QgsProcessingException("Nao foi possivel abrir o raster termal.")
            total_bands = ds.RasterCount
            if tb < 1 or tb > total_bands:
                raise QgsProcessingException(
                    f"Banda termal {tb} inexistente no raster (total de bandas: {total_bands})."
                )
            alpha_idx = _detect_alpha_band_index(ds, orig_bcount, clipped_with_alpha)
            dn = _read_band_float32_masked(ds, tb, alpha_idx=alpha_idx)
            tc = convert_thermal_array_to_celsius(dn, conv_mode=cm, scale_factor=gn, offset_value=of)
            del dn
            _set_progress(feedback, 35)

            metrics = {}
            if calc_tc:
                _check_canceled(feedback)
                ttif = os.path.join(rasters_dir, f"TempC_{img_date}.tif")
                tqml = os.path.splitext(ttif)[0] + ".qml"
                save_geotiff(ttif, tc, ds, -9999.0)
                tcls, tm, ts, p2, p98 = classify_std_sieve(
                    tc, ks, fm, mk, spx, ds, out_tif=None, manual_bounds=manual_bounds
                )
                metrics["TempC"] = (tc, tcls)
                self._pending_qmls.append((ttif, tqml, p2, p98, True))
                raster_specs.append({
                    "path": ttif,
                    "name": f"TempC_{img_date}",
                    "vmin": p2,
                    "vmax": p98,
                    "invert": True,
                    "qml_path": tqml,
                    "visible": True,
                })
                if not group_outputs:
                    rt_details = QgsProcessingContext.LayerDetails(f"TempC_{img_date}", context.project(), "")
                    rt_pp = RasterStylePostProcessor(p2, p98, invert=True, qml_path=tqml)
                    _POST_PROCESSORS_KEEPALIVE.append(rt_pp)
                    rt_details.setPostProcessor(rt_pp)
                    context.addLayerToLoadOnCompletion(ttif, rt_details)

            if ccw:
                _check_canceled(feedback)
                _set_progress(feedback, 55)
                vt = tc[np.isfinite(tc)]
                if vt.size > 0:
                    tw, td = np.percentile(vt, [5, 95]) if cwm == 0 else (twm, tdm)
                    cw = np.where(np.isfinite(tc), np.clip((tc - tw) / max(1e-5, td - tw), 0.0, 1.0), np.nan)
                    cwtif = os.path.join(rasters_dir, f"CWSI_{img_date}.tif")
                    cwqml = os.path.splitext(cwtif)[0] + ".qml"
                    save_geotiff(cwtif, cw, ds, -9999.0)
                    ccls, cmn, csd, cp2, cp98 = classify_std_sieve(
                        cw, ks, fm, mk, spx, ds, out_tif=None,
                        manual_bounds=(manual_bounds if not calc_tc else None),
                    )
                    metrics["CWSI"] = (cw, ccls)
                    self._pending_qmls.append((cwtif, cwqml, 0.0, 1.0, True))
                    raster_specs.append({
                        "path": cwtif,
                        "name": f"CWSI_{img_date}",
                        "vmin": 0.0,
                        "vmax": 1.0,
                        "invert": True,
                        "qml_path": cwqml,
                        "visible": (len(raster_specs) == 0),
                    })
                    if not group_outputs:
                        rc_details = QgsProcessingContext.LayerDetails(f"CWSI_{img_date}", context.project(), "")
                        rc_pp = RasterStylePostProcessor(0.0, 1.0, invert=True, qml_path=cwqml)
                        _POST_PROCESSORS_KEEPALIVE.append(rc_pp)
                        rc_details.setPostProcessor(rc_pp)
                        context.addLayerToLoadOnCompletion(cwtif, rc_details)

            if sl and metrics:
                _check_canceled(feedback)
                _set_progress(feedback, 75)
                grid_cache = rasterize_plots_grid(sl, ds, all_touched=bool(qa_adj.get("use_all_touched")))
                plot_summary = export_plot_stats(
                    sl, None, out_xlsx or None, ds, metrics, adv_metrics=adv_m, precomputed_grid=grid_cache
                ) or {}
                bundle_gpkg = resolve_unlocked_gpkg_path(vetores_dir, f"GEMAP_{img_date}.gpkg", context.project())
                for idx_i, (m_key, m_tup) in enumerate(metrics.items()):
                    tbl_name = f"{m_key}_{img_date}"
                    export_single_metric_plot_stats(
                        sl, bundle_gpkg, ds, m_key, m_tup, fcv_arr=None, adv_metrics=adv_m,
                        precomputed_grid=grid_cache, layer_name=tbl_name, overwrite_file=(idx_i == 0),
                    )
                    v_uri = f"{bundle_gpkg}|layername={tbl_name}"
                    vector_specs.append({
                        "uri": v_uri,
                        "name": tbl_name,
                        "kind": "plot",
                        "metric": m_key,
                        "visible": (idx_i == 0),
                    })
                    if not group_outputs:
                        p_details = QgsProcessingContext.LayerDetails(tbl_name, context.project(), "")
                        p_pp = PlotSummaryPostProcessor(m_key)
                        _POST_PROCESSORS_KEEPALIVE.append(p_pp)
                        p_details.setPostProcessor(p_pp)
                        context.addLayerToLoadOnCompletion(v_uri, p_details)

                if user_out_shp and os.path.abspath(user_out_shp) != os.path.abspath(bundle_gpkg):
                    first_key = next(iter(metrics.keys()))
                    first_tbl = f"{first_key}_{img_date}"
                    if user_out_shp.lower().endswith(".gpkg"):
                        safe_remove_file(user_out_shp)
                        shutil.copy2(bundle_gpkg, user_out_shp)
                    else:
                        export_single_metric_plot_stats(
                            sl, user_out_shp, ds, first_key, metrics[first_key],
                            fcv_arr=None, adv_metrics=adv_m, precomputed_grid=grid_cache
                        )
                    _configure_explicit_output_shape(context, user_out_shp, first_tbl, first_key)

            ds = None
        finally:
            ds = None
            cleanup_temp_workspace(tmp_ws)

        json_path = os.path.join(relatorios_dir, f"Relatorio_Extracao_Termal_{img_date}.json")
        src_paths = [src_path] + ([sl_orig.source().split("|")[0]] if sl_orig else [])
        rs_meta, qa_enriched = build_qa_summary_dict(
            qa_rep,
            input_mode="thermal",
            sensor_preset="",
            source_path=src_path,
            derived_raster_path=(raster_specs[0]["path"] if raster_specs else ""),
            scl_applied=False,
        )
        th_bundle = create_report_bundle(
            scope="EXTRACAO",
            index_name=("TempC" if calc_tc else "CWSI"),
            date_tag=img_date,
            results={
                "calc_temp_c": calc_tc,
                "calc_cwsi": ccw,
                "n_plots": plot_summary.get("n_plots", 0),
                "summary_headers": plot_summary.get("summary_headers", []),
                "summary_rows": plot_summary.get("summary_rows", []),
                "rasters": [r["path"] for r in raster_specs],
                "gpkg_bundle": bundle_gpkg or "",
            },
            spatial_context=_build_spatial_context(sl_orig, tl),
            qa_summary=qa_enriched,
            raster_source=rs_meta,
            processing_params={"conversion_mode": cm, "cwsi_mode": cwm, "export_xlsx": bool(out_xlsx)},
            source_paths=src_paths,
            optional_outputs={"xlsx": out_xlsx} if (sl and out_xlsx and os.path.exists(out_xlsx)) else {},
        )
        save_report_bundle_json(th_bundle, json_path)
        _set_progress(feedback, 100)

        if group_outputs and (vector_specs or raster_specs):
            self._grouped_payload = {
                "title": f"GEMAP SR1 — {_fmt_ddmmaa_slash(img_date)} (Termal / CWSI)",
                "vectors": vector_specs,
                "rasters": raster_specs,
            }

        res = {self.OUTPUT_FOLDER: out_dir, self.OUTPUT_JSON: json_path}
        if sl and user_out_shp:
            res[self.OUTPUT_SHAPE] = user_out_shp
        if sl and out_xlsx and os.path.exists(out_xlsx):
            res[self.OUTPUT_XLSX] = out_xlsx
        return res

    def postProcessAlgorithm(self, context, feedback):
        if self._grouped_payload:
            load_outputs_into_qgis_group(
                context.project(),
                self._grouped_payload["title"],
                self._grouped_payload["vectors"],
                self._grouped_payload["rasters"],
                feedback=feedback,
            )
            self._grouped_payload = None
        for tif_p, qml_p, lo, hi, inv in self._pending_qmls:
            if not os.path.exists(qml_p) and os.path.exists(tif_p):
                save_rdylgn_qml(tif_p, lo, hi, invert=inv)
        self._pending_qmls = []
        return super().postProcessAlgorithm(context, feedback)

    def name(self):
        return "dji_thermal_pipeline"

    def displayName(self):
        return "02B. Processamento Termico DJI (Mavic 3T / CWSI)"

    def group(self):
        return "GEMAP SR1 - Fenotipagem e Estatistica"

    def groupId(self):
        return "gemap_sr1_group"

    def createInstance(self):
        return GemapDJIThermalAlgorithm()


class GemapPrecomputedIndexAlgorithm(QgsProcessingAlgorithm):
    """Importa 1 ou múltiplos rasters analíticos já processados (NDVI, NDRE, OSAVI, CHM, etc.),
    classifica em 3 zonas e extrai estatísticas por parcela/talhão no padrão das Etapas 3A/3B/3C."""

    INPUT_RASTER = "INPUT_RASTER"
    INPUT_RASTERS_MULTI = "INPUT_RASTERS_MULTI"
    METRIC_NAME = "METRIC_NAME"
    BAND_NUMBER = "BAND_NUMBER"
    IMG_DATE = "IMG_DATE"
    INPUT_SHAPE = "INPUT_SHAPE"
    USE_EDGE_BUFFER = "USE_EDGE_BUFFER"
    EDGE_BUFFER_DIST = "EDGE_BUFFER_DIST"
    APPLY_OTSU_MASK = "APPLY_OTSU_MASK"
    INVERT_COLOR_RAMP = "INVERT_COLOR_RAMP"
    CALC_ADVANCED_METRICS = "CALC_ADVANCED_METRICS"
    STD_MULTIPLIER = "STD_MULTIPLIER"
    USE_MANUAL_BOUNDS = "USE_MANUAL_BOUNDS"
    MANUAL_LOW_THR = "MANUAL_LOW_THR"
    MANUAL_HIGH_THR = "MANUAL_HIGH_THR"
    FILTER_MODE = "FILTER_MODE"
    MEDIAN_KERNEL = "MEDIAN_KERNEL"
    SIEVE_PIXELS = "SIEVE_PIXELS"
    GROUP_OUTPUTS = "GROUP_OUTPUTS"
    EXPORT_XLSX = "EXPORT_XLSX"
    OUTPUT_FOLDER = "OUTPUT_FOLDER"
    OUTPUT_SHAPE = "OUTPUT_SHAPE"
    OUTPUT_XLSX = "OUTPUT_XLSX"
    OUTPUT_JSON = "OUTPUT_JSON"

    def __init__(self):
        super().__init__()
        self._pending_qmls = []
        self._grouped_payload = None

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterRasterLayer(self.INPUT_RASTER, "1A. Raster de Indice Ja Processado (Ex.: NDVI, CHM)", optional=True))
        self.addParameter(
            QgsProcessingParameterMultipleLayers(
                self.INPUT_RASTERS_MULTI,
                "1B. Multiplos Rasters de Indices Prontos (Opcional)",
                layerType=PROC_SOURCE_RASTER,
                optional=True,
            )
        )
        self.addParameter(QgsProcessingParameterString(self.METRIC_NAME, "Nome Curto da Variavel (Vazio = Automatico pelo nome do arquivo)", "", optional=True))
        self.addParameter(QgsProcessingParameterNumber(self.BAND_NUMBER, "Numero da Banda do Indice", PARAM_NUM_INT, 1, False, 1))
        self.addParameter(QgsProcessingParameterString(self.IMG_DATE, "Data da Imagem (DD/MM/AAAA ou DDMMAA)", "", optional=True))
        self.addParameter(QgsProcessingParameterVectorLayer(self.INPUT_SHAPE, "2. Camada de Parcelas / Talhoes (Opcional)", [PROC_SOURCE_POLYGON], optional=True))
        self.addParameter(QgsProcessingParameterBoolean(self.USE_EDGE_BUFFER, "Aplicar Recuo de Bordadura Interna", False))
        self.addParameter(QgsProcessingParameterNumber(self.EDGE_BUFFER_DIST, "Recuo de Bordadura Interna (m)", PARAM_NUM_DOUBLE, 0.20, False, 0.0, 10.0))
        self.addParameter(QgsProcessingParameterBoolean(self.APPLY_OTSU_MASK, "Aplicar Corte de Fundo/Solo por Otsu sobre o Proprio Indice", False))
        self.addParameter(QgsProcessingParameterBoolean(self.INVERT_COLOR_RAMP, "Inverter Paleta de Cores (Menor = Melhor, ex.: CWSI / Estresse)", False))
        self.addParameter(QgsProcessingParameterBoolean(self.CALC_ADVANCED_METRICS, "Calcular P10, P90 e Uniformidade (IUD%)", True))
        self.addParameter(QgsProcessingParameterNumber(self.STD_MULTIPLIER, "Multiplicador DP (k)", PARAM_NUM_DOUBLE, 0.5, False, 0.1, 3.0))
        self.addParameter(QgsProcessingParameterBoolean(self.USE_MANUAL_BOUNDS, "Usar Limiares Manuais Assimetricos [Baixo / Alto]", False))
        self.addParameter(QgsProcessingParameterNumber(self.MANUAL_LOW_THR, "Limiar Manual: Baixo <", PARAM_NUM_DOUBLE, 0.15, optional=True))
        self.addParameter(QgsProcessingParameterNumber(self.MANUAL_HIGH_THR, "Limiar Manual: Medio ate", PARAM_NUM_DOUBLE, 0.35, optional=True))
        self.addParameter(QgsProcessingParameterEnum(self.FILTER_MODE, "Filtro Espacial no Raster", ["Hibrido (Mediana + Sieve)", "Apenas Mediana", "Apenas Sieve", "Sem Filtro"], defaultValue=3))
        self.addParameter(QgsProcessingParameterNumber(self.MEDIAN_KERNEL, "Janela Mediana", PARAM_NUM_INT, 3, False, 3, 15))
        self.addParameter(QgsProcessingParameterNumber(self.SIEVE_PIXELS, "Minimo de Pixels Isolados (Sieve)", PARAM_NUM_INT, 25, False, 2, 5000))
        self.addParameter(QgsProcessingParameterBoolean(self.GROUP_OUTPUTS, "Agrupar Camadas Geradas no Topo do Projeto (Subpastas + GPKG Unico)", True))
        self.addParameter(QgsProcessingParameterBoolean(self.EXPORT_XLSX, "Exportar Planilha Excel (.xlsx) [Opcional]", False))
        self.addParameter(QgsProcessingParameterFolderDestination(self.OUTPUT_FOLDER, "Pasta de Resultados"))
        self.addParameter(QgsProcessingParameterVectorDestination(self.OUTPUT_SHAPE, "Exportar Copia Vetorial (.gpkg/.shp) [Opcional]", optional=True, createByDefault=False))
        self.addParameter(QgsProcessingParameterFileDestination(self.OUTPUT_XLSX, "Exportar Planilha (.xlsx) [Opcional]", fileFilter="Planilha Excel (*.xlsx)", optional=True, createByDefault=False))

    def processAlgorithm(self, parameters, context, feedback):
        self._pending_qmls = []
        self._grouped_payload = None
        _check_canceled(feedback)

        r_single = self.parameterAsRasterLayer(parameters, self.INPUT_RASTER, context)
        r_multi = self.parameterAsLayerList(parameters, self.INPUT_RASTERS_MULTI, context) or []

        input_rasters = []
        seen_ids = set()
        for r_item in ([r_single] if r_single else []) + list(r_multi):
            if r_item and isinstance(r_item, QgsRasterLayer) and r_item.isValid():
                if r_item.id() not in seen_ids:
                    seen_ids.add(r_item.id())
                    input_rasters.append(r_item)

        if not input_rasters:
            raise QgsProcessingException("Selecione ao menos um raster analitico ja processado (1A ou 1B).")

        metric_override = self.parameterAsString(parameters, self.METRIC_NAME, context).strip()
        b_num = self.parameterAsInt(parameters, self.BAND_NUMBER, context)
        sl_orig = self.parameterAsVectorLayer(parameters, self.INPUT_SHAPE, context)
        use_ebuf = self.parameterAsBool(parameters, self.USE_EDGE_BUFFER, context)
        ebuf_dist = self.parameterAsDouble(parameters, self.EDGE_BUFFER_DIST, context)
        apply_otsu = self.parameterAsBool(parameters, self.APPLY_OTSU_MASK, context)
        invert_ramp = self.parameterAsBool(parameters, self.INVERT_COLOR_RAMP, context)
        adv_m = self.parameterAsBool(parameters, self.CALC_ADVANCED_METRICS, context)
        k_std = self.parameterAsDouble(parameters, self.STD_MULTIPLIER, context)
        use_man = self.parameterAsBool(parameters, self.USE_MANUAL_BOUNDS, context)
        man_lo = self.parameterAsDouble(parameters, self.MANUAL_LOW_THR, context)
        man_hi = self.parameterAsDouble(parameters, self.MANUAL_HIGH_THR, context)
        manual_bounds = (man_lo, man_hi) if (use_man and man_lo < man_hi) else None
        fmode = self.parameterAsEnum(parameters, self.FILTER_MODE, context)
        mk = self.parameterAsInt(parameters, self.MEDIAN_KERNEL, context)
        spx = self.parameterAsInt(parameters, self.SIEVE_PIXELS, context)
        group_outputs = self.parameterAsBool(parameters, self.GROUP_OUTPUTS, context)
        export_xlsx = self.parameterAsBool(parameters, self.EXPORT_XLSX, context)

        raw_date_in = self.parameterAsString(parameters, self.IMG_DATE, context).strip()
        if raw_date_in:
            img_date = normalize_img_date_ddmmaa(raw_date_in)
        else:
            _, parsed_d = parse_layer_index_and_date(input_rasters[0].name(), "")
            img_date = parsed_d

        out_dir = self.parameterAsString(parameters, self.OUTPUT_FOLDER, context)
        rasters_dir, vetores_dir, relatorios_dir = prepare_execution_subdirs(out_dir)
        user_out_shp = self.parameterAsOutputLayer(parameters, self.OUTPUT_SHAPE, context)
        user_out_xlsx = self.parameterAsFileOutput(parameters, self.OUTPUT_XLSX, context)
        if user_out_xlsx:
            out_xlsx = user_out_xlsx
        elif export_xlsx and sl_orig:
            out_xlsx = os.path.join(relatorios_dir, f"Planilha_Indices_Prontos_{img_date}.xlsx")
        else:
            out_xlsx = ""

        bundle_gpkg = resolve_unlocked_gpkg_path(vetores_dir, f"GEMAP_{img_date}.gpkg", context.project()) if sl_orig else None
        vector_specs = []
        raster_specs = []
        used_metric_names = set()
        first_written = False
        all_summary_rows = []
        summary_hdrs = []
        last_qa_rep = {}
        src_paths = []
        written_xlsx_paths = []

        total_r = max(1, len(input_rasters))
        for r_idx, rl in enumerate(input_rasters):
            _check_canceled(feedback)
            _set_progress(feedback, int((r_idx / float(total_r)) * 90))

            qa_rep = inspect_inputs(
                raster_source=rl,
                input_mode="precomputed_index",
                vector_source=sl_orig,
                edge_buffer_m=(ebuf_dist if use_ebuf else 0.0),
                band_number=b_num,
            )
            _check_preflight_or_raise(qa_rep, feedback)
            qa_adj = qa_rep.get("auto_adjustments", {})
            last_qa_rep = qa_rep

            eff_fmode = 3 if qa_adj.get("disable_spatial_filters") else fmode
            eff_spx = 2 if qa_adj.get("disable_spatial_filters") else spx

            if len(input_rasters) == 1 and metric_override:
                base_m = sanitize_filename_token(metric_override.upper(), "INDICE")
            else:
                base_m = infer_metric_name_from_layer(rl.name())
            m_key = base_m
            sfx = 2
            while m_key in used_metric_names:
                m_key = f"{base_m}_{sfx}"
                sfx += 1
            used_metric_names.add(m_key)

            sl = prepare_metric_buffered_plots(sl_orig, rl.crs(), use_ebuf, ebuf_dist, context, feedback) if sl_orig else None
            src_path = rl.dataProvider().dataSourceUri().split("|")[0]
            src_paths.append(src_path)
            try:
                orig_ds = gdal.Open(src_path)
            except Exception:
                orig_ds = None
            orig_bcount = orig_ds.RasterCount if orig_ds else 0
            orig_ds = None

            tmp_ws = make_temp_workspace("gemap_sr1_ready_")
            ct = os.path.join(tmp_ws, "rclip.tif")
            tmp_mask_gpkg = os.path.join(tmp_ws, "rmask.gpkg")
            ds = None
            try:
                wp = src_path
                clipped_with_alpha = False
                if sl:
                    if sl.featureCount() == 0:
                        raise QgsProcessingException("A camada de parcelas informada esta vazia.")
                    processing.run(
                        "native:savefeatures",
                        {"INPUT": sl, "OUTPUT": tmp_mask_gpkg},
                        context=context,
                        feedback=feedback,
                    )
                    wp = clip_raster_by_mask_safe(rl, tmp_mask_gpkg, ct, context, feedback)
                    clipped_with_alpha = True

                try:
                    ds = gdal.Open(wp)
                except Exception:
                    ds = None
                if ds is None:
                    raise QgsProcessingException(f"Nao foi possivel abrir o raster '{rl.name()}'.")
                total_bands = ds.RasterCount
                if b_num < 1 or b_num > total_bands:
                    raise QgsProcessingException(
                        f"Banda {b_num} inexistente em '{rl.name()}' (total de bandas: {total_bands})."
                    )
                alpha_idx = _detect_alpha_band_index(ds, orig_bcount, clipped_with_alpha)
                arr = _read_band_float32_masked(ds, b_num, alpha_idx=alpha_idx)

                fcv = None
                if apply_otsu:
                    vm = np.isfinite(arr)
                    thr_o = otsu_thr(arr)
                    feedback.pushInfo(f"Limiar de Otsu sobre '{m_key}': {thr_o:.4f}")
                    vg = arr >= thr_o
                    fcv = np.where(vm, np.where(vg, 100.0, 0.0), np.nan)
                    arr = np.where(vg, arr, np.nan)

                tif = os.path.join(rasters_dir, f"{m_key}_{img_date}.tif")
                qml_file = os.path.splitext(tif)[0] + ".qml"
                save_geotiff(tif, arr, ds, -9999.0)
                cls_a, _gm, _gs, p2, p98 = classify_std_sieve(
                    arr, k_std, eff_fmode, mk, eff_spx, ds, out_tif=None, manual_bounds=manual_bounds
                )
                self._pending_qmls.append((tif, qml_file, p2, p98, invert_ramp))
                raster_specs.append({
                    "path": tif,
                    "name": f"{m_key}_{img_date}",
                    "vmin": p2,
                    "vmax": p98,
                    "invert": invert_ramp,
                    "qml_path": qml_file,
                    "visible": (r_idx == 0),
                })
                if not group_outputs:
                    r_details = QgsProcessingContext.LayerDetails(f"{m_key}_{img_date}", context.project(), "")
                    r_pp = RasterStylePostProcessor(p2, p98, invert=invert_ramp, qml_path=qml_file)
                    _POST_PROCESSORS_KEEPALIVE.append(r_pp)
                    r_details.setPostProcessor(r_pp)
                    context.addLayerToLoadOnCompletion(tif, r_details)

                if sl and bundle_gpkg:
                    grid_cache = rasterize_plots_grid(sl, ds, all_touched=bool(qa_adj.get("use_all_touched")))
                    tbl_name = f"{m_key}_{img_date}"
                    if user_out_xlsx:
                        per_xlsx = user_out_xlsx if len(input_rasters) == 1 else os.path.join(
                            os.path.dirname(user_out_xlsx) or relatorios_dir,
                            f"Planilha_{m_key}_{img_date}.xlsx",
                        )
                    elif export_xlsx:
                        per_xlsx = out_xlsx if len(input_rasters) == 1 else os.path.join(
                            relatorios_dir, f"Planilha_{m_key}_{img_date}.xlsx"
                        )
                    else:
                        per_xlsx = ""

                    ps = export_plot_stats(
                        sl,
                        bundle_gpkg,
                        per_xlsx or None,
                        ds,
                        {m_key: (arr, cls_a)},
                        fcv_arr=fcv,
                        adv_metrics=adv_m,
                        precomputed_grid=grid_cache,
                        layer_name=tbl_name,
                        overwrite_file=(not first_written),
                    ) or {}
                    if per_xlsx and os.path.exists(per_xlsx):
                        written_xlsx_paths.append(per_xlsx)
                    if ps.get("summary_headers"):
                        summary_hdrs = ps["summary_headers"]
                    all_summary_rows.extend(ps.get("summary_rows", []))
                    first_written = True
                    v_uri = f"{bundle_gpkg}|layername={tbl_name}"
                    vector_specs.append({
                        "uri": v_uri,
                        "name": tbl_name,
                        "kind": "plot",
                        "metric": m_key,
                        "visible": (r_idx == 0),
                    })
                    if not group_outputs:
                        p_details = QgsProcessingContext.LayerDetails(tbl_name, context.project(), "")
                        p_pp = PlotSummaryPostProcessor(m_key)
                        _POST_PROCESSORS_KEEPALIVE.append(p_pp)
                        p_details.setPostProcessor(p_pp)
                        context.addLayerToLoadOnCompletion(v_uri, p_details)

                    if r_idx == 0 and user_out_shp and os.path.abspath(user_out_shp) != os.path.abspath(bundle_gpkg):
                        export_single_metric_plot_stats(
                            sl, user_out_shp, ds, m_key, (arr, cls_a),
                            fcv_arr=fcv, adv_metrics=adv_m, precomputed_grid=grid_cache
                        )
                        _configure_explicit_output_shape(context, user_out_shp, tbl_name, m_key)
                ds = None
            finally:
                ds = None
                cleanup_temp_workspace(tmp_ws)

        if sl_orig:
            src_paths.append(sl_orig.source().split("|")[0])
        rs_meta, qa_enriched = build_qa_summary_dict(
            last_qa_rep,
            input_mode="precomputed_index",
            sensor_preset="",
            source_path=(src_paths[0] if src_paths else ""),
            derived_raster_path=(raster_specs[0]["path"] if raster_specs else ""),
            scl_applied=False,
        )
        json_path = os.path.join(relatorios_dir, f"Relatorio_Extracao_IndicesProntos_{img_date}.json")
        rd_bundle = create_report_bundle(
            scope="EXTRACAO",
            index_name=(next(iter(used_metric_names)) if len(used_metric_names) == 1 else "MULTI"),
            date_tag=img_date,
            results={
                "metrics_processed": sorted(list(used_metric_names)),
                "summary_headers": summary_hdrs,
                "summary_rows": all_summary_rows,
                "rasters": [r["path"] for r in raster_specs],
                "gpkg_bundle": bundle_gpkg or "",
            },
            spatial_context=_build_spatial_context(sl_orig, input_rasters[0]),
            qa_summary=qa_enriched,
            raster_source=rs_meta,
            processing_params={
                "apply_otsu": apply_otsu,
                "invert_ramp": invert_ramp,
                "k_std": k_std,
                "export_xlsx": bool(written_xlsx_paths),
            },
            source_paths=src_paths,
            optional_outputs={"xlsx": written_xlsx_paths} if written_xlsx_paths else {},
        )
        save_report_bundle_json(rd_bundle, json_path)
        _set_progress(feedback, 100)

        if group_outputs and (vector_specs or raster_specs):
            lbl_grp = next(iter(used_metric_names)) if len(used_metric_names) == 1 else "Indices Prontos"
            self._grouped_payload = {
                "title": f"GEMAP SR1 — {_fmt_ddmmaa_slash(img_date)} ({lbl_grp})",
                "vectors": vector_specs,
                "rasters": raster_specs,
            }

        res = {self.OUTPUT_FOLDER: out_dir, self.OUTPUT_JSON: json_path}
        if sl_orig and user_out_shp:
            res[self.OUTPUT_SHAPE] = user_out_shp
        if written_xlsx_paths:
            res[self.OUTPUT_XLSX] = written_xlsx_paths[0]
        return res

    def postProcessAlgorithm(self, context, feedback):
        if self._grouped_payload:
            load_outputs_into_qgis_group(
                context.project(),
                self._grouped_payload["title"],
                self._grouped_payload["vectors"],
                self._grouped_payload["rasters"],
                feedback=feedback,
            )
            self._grouped_payload = None
        for tif_p, qml_p, lo, hi, inv in self._pending_qmls:
            if not os.path.exists(qml_p) and os.path.exists(tif_p):
                save_rdylgn_qml(tif_p, lo, hi, invert=inv)
        self._pending_qmls = []
        return super().postProcessAlgorithm(context, feedback)

    def name(self):
        return "precomputed_index_pipeline"

    def displayName(self):
        return "02D. Extrair Dados de Indices / Rasters Ja Processados"

    def group(self):
        return "GEMAP SR1 - Fenotipagem e Estatistica"

    def groupId(self):
        return "gemap_sr1_group"

    def createInstance(self):
        return GemapPrecomputedIndexAlgorithm()


class GemapStatisticalAnalysisAlgorithm(QgsProcessingAlgorithm):
    IMG_DATE = "IMG_DATE"
    INPUT_LAYER = "INPUT_LAYER"
    DESIGN_TYPE = "DESIGN_TYPE"
    TREAT_FIELD = "TREAT_FIELD"
    BLOCK_FIELD = "BLOCK_FIELD"
    ROW_FIELD = "ROW_FIELD"
    COL_FIELD = "COL_FIELD"
    FACTOR_A_FIELD = "FACTOR_A_FIELD"
    FACTOR_B_FIELD = "FACTOR_B_FIELD"
    TREATMENT_NATURE = "TREATMENT_NATURE"
    MAX_POLY_DEGREE = "MAX_POLY_DEGREE"
    DOSE_UNIT = "DOSE_UNIT"
    FACTOR_A_NATURE = "FACTOR_A_NATURE"
    FACTOR_B_NATURE = "FACTOR_B_NATURE"
    ALPHA_LEVEL = "ALPHA_LEVEL"
    RESPONSE_FIELDS = "RESPONSE_FIELDS"
    STUDY_RESPONSIBLE = "STUDY_RESPONSIBLE"
    STUDY_INSTITUTION = "STUDY_INSTITUTION"
    SHOW_INTERACTIVE_REPORT = "SHOW_INTERACTIVE_REPORT"
    GENERATE_CHARTS = "GENERATE_CHARTS"
    AUTO_EXPORT_PDF = "AUTO_EXPORT_PDF"
    EXPORT_XLSX = "EXPORT_XLSX"
    EXPORT_R_SCRIPT = "EXPORT_R_SCRIPT"
    OUTPUT_FOLDER = "OUTPUT_FOLDER"
    OUTPUT_XLSX = "OUTPUT_XLSX"
    OUTPUT_JSON = "OUTPUT_JSON"
    OUTPUT_PDF = "OUTPUT_PDF"

    def __init__(self):
        super().__init__()
        self._last_results = []
        self._last_charts = []
        self._last_out_dir = ""
        self._last_out_xlsx = ""
        self._last_json_path = ""
        self._last_bundle = None
        self._last_vector_layer = None
        self._last_raster_layer = None
        self._last_vector_id = None
        self._last_raster_id = None
        self._last_return_dict = {}
        self._show_report = True
        self._auto_export_pdf = False
        self._deferred_xlsx_payload = None
        self._deferred_r_payload = None

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterVectorLayer(self.INPUT_LAYER, "1. Camada de Parcelas com Estatisticas", [PROC_SOURCE_ANY_VECTOR]))
        self.addParameter(QgsProcessingParameterString(self.IMG_DATE, "Data da Imagem (DD/MM/AAAA ou DDMMAA)", "", optional=True))
        self.addParameter(QgsProcessingParameterEnum(self.DESIGN_TYPE, "2. Delineamento Experimental", EXPERIMENTAL_DESIGNS_LIST, defaultValue=1))
        self.addParameter(QgsProcessingParameterField(self.TREAT_FIELD, "3. Coluna de Tratamento (DIC / DBC / DQL)", defaultValue="Tratamento", parentLayerParameterName=self.INPUT_LAYER, optional=True))
        self.addParameter(QgsProcessingParameterField(self.BLOCK_FIELD, "4. Coluna de Bloco / Repeticao (DBC / Fatorial DBC / Split-Plot)", defaultValue="Bloco", parentLayerParameterName=self.INPUT_LAYER, optional=True))
        self.addParameter(QgsProcessingParameterField(self.ROW_FIELD, "Coluna de Linha (DQL)", defaultValue="Linha", parentLayerParameterName=self.INPUT_LAYER, optional=True))
        self.addParameter(QgsProcessingParameterField(self.COL_FIELD, "Coluna de Coluna (DQL)", defaultValue="Coluna", parentLayerParameterName=self.INPUT_LAYER, optional=True))
        self.addParameter(QgsProcessingParameterField(self.FACTOR_A_FIELD, "Coluna Fator A / Parcela Principal (Fatorial / Split-Plot)", defaultValue="Fator_A", parentLayerParameterName=self.INPUT_LAYER, optional=True))
        self.addParameter(QgsProcessingParameterField(self.FACTOR_B_FIELD, "Coluna Fator B / Subparcela (Fatorial / Split-Plot)", defaultValue="Fator_B", parentLayerParameterName=self.INPUT_LAYER, optional=True))
        self.addParameter(
            QgsProcessingParameterEnum(
                self.TREATMENT_NATURE,
                "Natureza dos Tratamentos",
                [
                    "Automático (detectar camada)",
                    "Qualitativo (Tukey-Kramer)",
                    "Quantitativo (Regressão Polinomial)",
                ],
                defaultValue=0,
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterEnum(
                self.MAX_POLY_DEGREE,
                "Grau Máximo da Regressão Polinomial",
                [
                    "Automático (até 3º grau)",
                    "Linear (1º grau)",
                    "Quadrático (2º grau)",
                    "Cúbico (3º grau)",
                ],
                defaultValue=0,
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterString(
                self.DOSE_UNIT,
                "Unidade da Dose (Opcional — sobrescreve detecção)",
                "",
                optional=True,
            )
        )
        p_fa_nat = QgsProcessingParameterEnum(
            self.FACTOR_A_NATURE,
            "Natureza do Fator A (Fatorial / Split-Plot)",
            ["Automático", "Qualitativo", "Quantitativo"],
            defaultValue=0,
            optional=True,
        )
        p_fb_nat = QgsProcessingParameterEnum(
            self.FACTOR_B_NATURE,
            "Natureza do Fator B (Fatorial / Split-Plot)",
            ["Automático", "Qualitativo", "Quantitativo"],
            defaultValue=0,
            optional=True,
        )
        try:
            adv_flag = getattr(QgsProcessingParameterDefinition, "FlagAdvanced", None)
            if adv_flag is None and hasattr(QgsProcessingParameterDefinition, "Flag"):
                adv_flag = getattr(QgsProcessingParameterDefinition.Flag, "FlagAdvanced", None)
            if adv_flag is not None:
                p_fa_nat.setFlags(p_fa_nat.flags() | adv_flag)
                p_fb_nat.setFlags(p_fb_nat.flags() | adv_flag)
        except Exception:
            pass
        self.addParameter(p_fa_nat)
        self.addParameter(p_fb_nat)
        self.addParameter(QgsProcessingParameterEnum(self.ALPHA_LEVEL, "Nivel de Significancia (α)", ["5% (α = 0,05)", "1% (α = 0,01)"], defaultValue=0))
        self.addParameter(QgsProcessingParameterString(self.RESPONSE_FIELDS, "5. Variaveis Resposta (Vazio = Automatico)", "", optional=True))
        self.addParameter(QgsProcessingParameterString(self.STUDY_RESPONSIBLE, "Responsavel Tecnico (Descricao do Relatorio)", "", optional=True))
        self.addParameter(QgsProcessingParameterString(self.STUDY_INSTITUTION, "Instituicao de Pesquisa (Descricao do Relatorio)", "", optional=True))
        self.addParameter(QgsProcessingParameterBoolean(self.SHOW_INTERACTIVE_REPORT, "6. Abrir Painel de Relatorio Interativo na Tela", True))
        self.addParameter(QgsProcessingParameterBoolean(self.GENERATE_CHARTS, "7. Gerar Graficos 300 DPI", True))
        self.addParameter(QgsProcessingParameterBoolean(self.AUTO_EXPORT_PDF, "8. Gerar PDF Cartografico (300 DPI) Automaticamente", False))
        self.addParameter(QgsProcessingParameterBoolean(self.EXPORT_XLSX, "Exportar Planilha Excel (.xlsx) [Opcional]", False))
        self.addParameter(QgsProcessingParameterBoolean(self.EXPORT_R_SCRIPT, "Exportar .CSV e Script .R (ExpDes.pt) [Opcional]", False))
        self.addParameter(QgsProcessingParameterFolderDestination(self.OUTPUT_FOLDER, "Pasta de Relatorios (JSON / PDF / Graficos)"))
        self.addParameter(QgsProcessingParameterFileDestination(self.OUTPUT_XLSX, "Exportar Planilha Estatistica (.xlsx) [Opcional]", fileFilter="Planilha Excel (*.xlsx)", optional=True, createByDefault=False))

    def prepareAlgorithm(self, parameters, context, feedback):
        proj = context.project() if context is not None else QgsProject.instance()
        vl = self.parameterAsVectorLayer(parameters, self.INPUT_LAYER, context)
        self._last_vector_layer = vl
        self._last_vector_id = vl.id() if (vl is not None and vl.isValid()) else None
        raw_dt_param = self.parameterAsString(parameters, self.IMG_DATE, context).strip()
        p_idx, p_dt = _refine_index_and_date_for_layer(vl, raw_dt_param)
        rl = _find_matching_raster_in_project(proj, vl=vl, parsed_idx=p_idx, img_date=p_dt)
        self._last_raster_layer = rl
        self._last_raster_id = rl.id() if (rl is not None and rl.isValid()) else None
        _persist_study_responsible(
            self.parameterAsString(parameters, self.STUDY_RESPONSIBLE, context),
            self.parameterAsString(parameters, self.STUDY_INSTITUTION, context),
        )
        return True

    @staticmethod
    def _write_r_bundle(payload):
        return write_expdes_r_script(
            r_script_path=payload["r_script_path"],
            csv_path=payload["csv_path"],
            headers=payload["all_fields"],
            rows=payload["raw_rows"],
            design_code=payload["d_type"],
            target_vars=payload["target_vars"],
            rel_dir=payload["rel_dir"],
            f_treat=payload["f_treat"],
            f_block=payload["f_block"],
            f_row=payload["f_row"],
            f_col=payload["f_col"],
            f_a=payload["f_a"],
            f_b=payload["f_b"],
            alpha=payload["alpha"],
            treatment_nature=payload.get("treatment_nature", "Qualitativo"),
            factor_a_nature=payload.get("factor_a_nature", "Qualitativo"),
            factor_b_nature=payload.get("factor_b_nature", "Qualitativo"),
            dose_map=payload.get("dose_map"),
            factor_a_doses=payload.get("factor_a_doses"),
            factor_b_doses=payload.get("factor_b_doses"),
            results=payload.get("results"),
        )

    def processAlgorithm(self, parameters, context, feedback):
        _check_canceled(feedback)
        _set_progress(feedback, 5)

        vl = self.parameterAsVectorLayer(parameters, self.INPUT_LAYER, context)
        if not vl or not vl.isValid():
            raise QgsProcessingException("Selecione uma camada valida.")
        if self._last_vector_layer is None:
            self._last_vector_layer = vl
            self._last_vector_id = vl.id()

        d_type = self.parameterAsEnum(parameters, self.DESIGN_TYPE, context)
        f_treat = self.parameterAsString(parameters, self.TREAT_FIELD, context).strip() or "Tratamento"
        f_block = self.parameterAsString(parameters, self.BLOCK_FIELD, context).strip() or "Bloco"
        f_row = self.parameterAsString(parameters, self.ROW_FIELD, context).strip() or "Linha"
        f_col = self.parameterAsString(parameters, self.COL_FIELD, context).strip() or "Coluna"
        f_a = self.parameterAsString(parameters, self.FACTOR_A_FIELD, context).strip() or "Fator_A"
        f_b = self.parameterAsString(parameters, self.FACTOR_B_FIELD, context).strip() or "Fator_B"
        tn_enum = self.parameterAsEnum(parameters, self.TREATMENT_NATURE, context)
        deg_enum = self.parameterAsEnum(parameters, self.MAX_POLY_DEGREE, context)
        unit_override = self.parameterAsString(parameters, self.DOSE_UNIT, context).strip()
        fa_nat_enum = self.parameterAsEnum(parameters, self.FACTOR_A_NATURE, context)
        fb_nat_enum = self.parameterAsEnum(parameters, self.FACTOR_B_NATURE, context)
        alpha_idx = self.parameterAsEnum(parameters, self.ALPHA_LEVEL, context)
        alpha_val = 0.01 if alpha_idx == 1 else 0.05

        _nat_map = {0: "Auto", 1: "Qualitativo", 2: "Quantitativo"}
        _deg_map = {0: 3, 1: 1, 2: 2, 3: 3}
        req_trt_nature = _nat_map.get(int(tn_enum), "Auto")
        max_poly_deg = _deg_map.get(int(deg_enum), 3)
        req_fa_nature = _nat_map.get(int(fa_nat_enum), "Auto")
        req_fb_nature = _nat_map.get(int(fb_nat_enum), "Auto")

        resp_str = self.parameterAsString(parameters, self.RESPONSE_FIELDS, context)
        study_resp = self.parameterAsString(parameters, self.STUDY_RESPONSIBLE, context).strip()
        study_inst = self.parameterAsString(parameters, self.STUDY_INSTITUTION, context).strip()
        self._show_report = self.parameterAsBool(parameters, self.SHOW_INTERACTIVE_REPORT, context)
        gen_charts = self.parameterAsBool(parameters, self.GENERATE_CHARTS, context)
        self._auto_export_pdf = self.parameterAsBool(parameters, self.AUTO_EXPORT_PDF, context)
        export_xlsx = self.parameterAsBool(parameters, self.EXPORT_XLSX, context)
        exp_r = self.parameterAsBool(parameters, self.EXPORT_R_SCRIPT, context)

        raw_dt_param = self.parameterAsString(parameters, self.IMG_DATE, context).strip()
        parsed_idx, img_date = _refine_index_and_date_for_layer(vl, raw_dt_param)
        out_dir = self.parameterAsString(parameters, self.OUTPUT_FOLDER, context)
        rel_dir = prepare_reports_dir(out_dir)

        user_out_xlsx = self.parameterAsFileOutput(parameters, self.OUTPUT_XLSX, context)
        default_xlsx_path = os.path.join(rel_dir, f"Relatorio_Estatistico_{parsed_idx}_{img_date}.xlsx")
        if user_out_xlsx:
            out_xlsx = user_out_xlsx
            should_write_xlsx = True
        elif export_xlsx:
            out_xlsx = default_xlsx_path
            should_write_xlsx = True
        else:
            out_xlsx = ""
            should_write_xlsx = False

        all_fields = [fld.name() for fld in vl.fields()]
        structural_exclude = set(STRUCTURAL_NON_RESPONSE_FIELDS) | {
            f_treat, f_block, f_row, f_col, f_a, f_b,
        }
        num_fields = [
            fld.name()
            for fld in vl.fields()
            if fld.isNumeric() and fld.name() not in structural_exclude
        ]

        if resp_str.strip():
            target_vars = [s.strip() for s in resp_str.split(",") if s.strip() in [f.name() for f in vl.fields() if f.isNumeric()]]
        else:
            target_vars = [
                fn
                for fn in num_fields
                if fn.endswith("_Med")
                or fn.endswith("_P90")
                or fn.endswith("_IUD")
                or fn in ("FCV_Pct", "Solo_Sup_Pct", "Dan_Cont", "Dan_Pct")
            ]
            if not target_vars:
                target_vars = num_fields

        if not target_vars:
            raise QgsProcessingException("Nenhuma variavel numerica encontrada na camada.")

        records = []
        raw_rows = []
        for ft in vl.getFeatures():
            rec = {fn: ft[fn] for fn in all_fields}
            records.append(rec)
            raw_rows.append([ft[fn] for fn in all_fields])

        # Deteccao automatica de natureza/doses/unidades (com suporte a override manual)
        layer_nat = infer_treatment_nature_from_layer(vl, col_trat=f_treat, col_fa=f_a, col_fb=f_b)

        def _supplement_dose_map(base_map, col_lbl, col_val_fallback):
            dmap = dict(base_map or {})
            inferred_u = ""
            for rec in records:
                raw_lbl = rec.get(col_lbl)
                if raw_lbl is None:
                    continue
                lbl_s = str(raw_lbl).strip()
                if not lbl_s or lbl_s.upper() == "NULL" or lbl_s in dmap:
                    continue
                if col_val_fallback and rec.get(col_val_fallback) is not None:
                    try:
                        fv = float(str(rec.get(col_val_fallback)).replace(",", "."))
                        if math.isfinite(fv):
                            dmap[lbl_s] = fv
                            continue
                    except Exception:
                        pass
                dv, du = extract_numeric_dose(lbl_s)
                if dv is not None:
                    dmap[lbl_s] = float(dv)
                    if du and not inferred_u:
                        inferred_u = du
            return dmap, inferred_u

        eff_trt_nature = req_trt_nature if req_trt_nature != "Auto" else layer_nat.get("treatment_nature", "Qualitativo")
        eff_dose_map, trt_u_fb = _supplement_dose_map(
            layer_nat.get("dose_map"), f_treat, "Dose_Val" if "Dose_Val" in all_fields else None
        ) if eff_trt_nature == "Quantitativo" else ({}, "")
        eff_dose_unit = unit_override or layer_nat.get("dose_unit") or trt_u_fb

        eff_fa_nature = req_fa_nature if req_fa_nature != "Auto" else layer_nat.get("factor_a_nature", "Qualitativo")
        eff_fb_nature = req_fb_nature if req_fb_nature != "Auto" else layer_nat.get("factor_b_nature", "Qualitativo")
        eff_fa_doses, fa_u_fb = _supplement_dose_map(
            layer_nat.get("factor_a_doses"), f_a, "FatorA_Val" if "FatorA_Val" in all_fields else None
        ) if eff_fa_nature == "Quantitativo" else ({}, "")
        eff_fb_doses, fb_u_fb = _supplement_dose_map(
            layer_nat.get("factor_b_doses"), f_b, "FatorB_Val" if "FatorB_Val" in all_fields else None
        ) if eff_fb_nature == "Quantitativo" else ({}, "")

        eff_fa_unit = layer_nat.get("factor_a_unit") or fa_u_fb
        eff_fb_unit = layer_nat.get("factor_b_unit") or fb_u_fb
        if unit_override:
            if eff_fa_nature == "Quantitativo" and eff_fb_nature != "Quantitativo":
                eff_fa_unit = unit_override
            elif eff_fb_nature == "Quantitativo" and eff_fa_nature != "Quantitativo":
                eff_fb_unit = unit_override
            else:
                if eff_fa_nature == "Quantitativo" and not eff_fa_unit:
                    eff_fa_unit = unit_override
                if eff_fb_nature == "Quantitativo" and not eff_fb_unit:
                    eff_fb_unit = unit_override

        csv_name = f"Dados_R_ExpDes_{parsed_idx}_{img_date}.csv"
        csv_path = os.path.join(rel_dir, csv_name)
        r_script_path = os.path.join(rel_dir, f"Analise_R_ExpDes_{parsed_idx}_{img_date}.R")

        anova_headers = [
            "Variavel", "Delineamento", "Fonte_Variacao", "GL", "SQ", "QM",
            "F_Calc", "p_valor", "Significancia", "Media_Geral",
            "CV_Pct", "DMS_Tukey", "Shapiro_p", "Bartlett_p", "Levene_p",
        ]
        anova_rows = []
        tukey_headers = [
            "Variavel", "Delineamento", "Ordem_Ref", "Tratamento_Nivel", "N_Rep",
            "Media", "Desvio_Padrao", "Grupo_Tukey", "Media_Com_Letra",
        ]
        tukey_rows = []
        results_obj = []
        chart_items = []

        if d_type in (0, 1, 2, 3, 4, 5, 6):
            total_v = max(1, len(target_vars))
            for v_i, tv in enumerate(target_vars):
                _check_canceled(feedback)
                _set_progress(feedback, 15 + int((v_i / float(total_v)) * 65))
                if d_type in (0, 1):
                    res_st = run_anova_and_tukey(
                        records, tv, f_treat, f_block, d_type,
                        alpha=alpha_val,
                        treatment_nature=eff_trt_nature,
                        dose_map=(eff_dose_map or None),
                        dose_unit=eff_dose_unit,
                        max_poly_degree=max_poly_deg,
                    )
                elif d_type == 2:
                    res_st = run_latin_square_anova(
                        records, tv, f_treat, row_col=f_row, col_col=f_col,
                        alpha=alpha_val,
                        treatment_nature=eff_trt_nature,
                        dose_map=(eff_dose_map or None),
                        dose_unit=eff_dose_unit,
                        max_poly_degree=max_poly_deg,
                    )
                elif d_type in (3, 4):
                    res_st = run_factorial2_anova(
                        records, tv, f_a, f_b,
                        block_col=(f_block if d_type == 4 else None),
                        design_mode=(1 if d_type == 4 else 0),
                        alpha=alpha_val,
                        factor_a_nature=eff_fa_nature,
                        factor_b_nature=eff_fb_nature,
                        factor_a_doses=(eff_fa_doses or None),
                        factor_b_doses=(eff_fb_doses or None),
                        factor_a_unit=eff_fa_unit,
                        factor_b_unit=eff_fb_unit,
                        max_poly_degree=max_poly_deg,
                    )
                else:
                    res_st = run_splitplot_anova(
                        records, tv, f_a, f_b,
                        block_col=f_block,
                        design_mode=(1 if d_type == 6 else 0),
                        alpha=alpha_val,
                        factor_a_nature=eff_fa_nature,
                        factor_b_nature=eff_fb_nature,
                        factor_a_doses=(eff_fa_doses or None),
                        factor_b_doses=(eff_fb_doses or None),
                        factor_a_unit=eff_fa_unit,
                        factor_b_unit=eff_fb_unit,
                        max_poly_degree=max_poly_deg,
                    )
                if not res_st:
                    continue
                results_obj.append(res_st)

                des_lbl = res_st["design"]
                for r_a_idx, row_a in enumerate(res_st.get("anova_table") or []):
                    is_first = (r_a_idx == 0)
                    anova_rows.append([
                        tv,
                        des_lbl,
                        row_a.get("source", ""),
                        row_a.get("df"),
                        round(row_a["ss"], 5) if row_a.get("ss") is not None else None,
                        round(row_a["ms"], 5) if row_a.get("ms") is not None else None,
                        round(row_a["f"], 4) if row_a.get("f") is not None else None,
                        round(row_a["p"], 5) if row_a.get("p") is not None else None,
                        row_a.get("sig", ""),
                        round(res_st["grand_mean"], 4) if is_first else None,
                        round(res_st["cv_pct"], 2) if is_first else None,
                        round(res_st.get("hsd_alpha", res_st.get("hsd_5pct", 0.0)), 4) if is_first else None,
                        round(res_st.get("shapiro_p", 1.0), 4) if is_first else None,
                        round(res_st.get("bartlett_p", 1.0), 4) if is_first else None,
                        round(res_st.get("levene_p", 1.0), 4) if is_first else None,
                    ])

                if d_type in (3, 4, 5, 6) and res_st.get("interaction_significant") and res_st.get("cell_means"):
                    for c_key, c_obj in res_st["cell_means"].items():
                        let_c = f"{c_obj.get('letter_col', '')}{c_obj.get('letter_row', '')}"
                        tukey_rows.append([
                            tv, des_lbl, "Interacao", c_key, c_obj["n"],
                            round(c_obj["mean"], 4), round(c_obj["sd"], 4), let_c,
                            f"{c_obj['mean']:.4f} {let_c}".strip(),
                        ])
                elif d_type in (3, 4, 5, 6):
                    for m_key, m_lbl in [("marginal_a", f_a), ("marginal_b", f_b)]:
                        marg = res_st.get(m_key) or {}
                        for rk_i, lv in enumerate(marg.get("sorted_levels", []), 1):
                            mv = marg["means"][lv]
                            sv = marg["sds"][lv]
                            nv = marg["ns"][lv]
                            lt = marg["letters"][lv]
                            tukey_rows.append([
                                tv, des_lbl, f"{m_lbl} #{rk_i}", lv, nv,
                                round(mv, 4), round(sv, 4), lt, f"{mv:.4f} {lt}",
                            ])
                else:
                    for r_idx, t_name in enumerate(res_st["sorted_treats"], 1):
                        m_val = res_st["means"][t_name]
                        sd_val = res_st["sds"][t_name]
                        n_val = res_st["ns"][t_name]
                        let = res_st["letters"][t_name]
                        tukey_rows.append([
                            tv, des_lbl, f"#{r_idx}", t_name, n_val, round(m_val, 4),
                            round(sd_val, 4), let, f"{m_val:.4f} {let}",
                        ])

                if gen_charts and HAS_MPL_ENGINE:
                    safe_tv = sanitize_filename_token(tv, "var")
                    if d_type in (3, 4, 5, 6):
                        reg_eff = res_st.get("regression_effects") if isinstance(res_st.get("regression_effects"), dict) else {}
                        has_fact_reg = any(
                            (isinstance(reg_eff.get(k), dict) and reg_eff[k].get("applicable"))
                            for k in ("main_A", "main_B")
                        ) or any(
                            isinstance(reg_eff.get(k), dict) and any(
                                isinstance(sub, dict) and sub.get("applicable") for sub in reg_eff[k].values()
                            )
                            for k in ("A_within_B", "B_within_A")
                        )
                        if has_fact_reg:
                            c_path = os.path.join(rel_dir, f"Grafico_Regressao_{des_lbl}_{safe_tv}_{img_date}.png")
                            saved_c = render_factorial_regression_chart(res_st, c_path, img_date=img_date)
                            if not saved_c:
                                saved_c = render_factorial_or_splitplot_chart(res_st, c_path, img_date=img_date)
                        else:
                            c_path = os.path.join(rel_dir, f"Grafico_{des_lbl}_{safe_tv}_{img_date}.png")
                            saved_c = render_factorial_or_splitplot_chart(res_st, c_path, img_date=img_date)
                    else:
                        reg_obj = res_st.get("regression") if isinstance(res_st.get("regression"), dict) else None
                        if reg_obj and reg_obj.get("applicable"):
                            c_path = os.path.join(rel_dir, f"Grafico_Regressao_{des_lbl}_{safe_tv}_{img_date}.png")
                            saved_c = render_polynomial_regression_chart(res_st, c_path, img_date=img_date)
                            if not saved_c:
                                saved_c = render_unifactor_chart(res_st, c_path, img_date=img_date)
                        else:
                            c_path = os.path.join(rel_dir, f"Grafico_{des_lbl}_{safe_tv}_{img_date}.png")
                            saved_c = render_unifactor_chart(res_st, c_path, img_date=img_date)
                    if saved_c:
                        chart_items.append({"path": saved_c, "variable": tv, "field_label": "", "mode": des_lbl})

        self._deferred_r_payload = {
            "csv_name": csv_name,
            "csv_path": csv_path,
            "r_script_path": r_script_path,
            "rel_dir": rel_dir,
            "all_fields": all_fields,
            "raw_rows": raw_rows,
            "d_type": d_type,
            "target_vars": target_vars,
            "f_treat": f_treat,
            "f_block": f_block,
            "f_row": f_row,
            "f_col": f_col,
            "f_a": f_a,
            "f_b": f_b,
            "alpha": alpha_val,
            "treatment_nature": eff_trt_nature,
            "factor_a_nature": eff_fa_nature,
            "factor_b_nature": eff_fb_nature,
            "dose_map": eff_dose_map,
            "factor_a_doses": eff_fa_doses,
            "factor_b_doses": eff_fb_doses,
            "results": results_obj,
        }
        written_r_path = ""
        if exp_r or d_type == 7:
            written_r_path = self._write_r_bundle(self._deferred_r_payload)

        sheets_out = [("Dados_Parcelas", all_fields, raw_rows)]
        if anova_rows:
            sheets_out.append(("ANOVA_Quadros", anova_headers, anova_rows))
        if tukey_rows:
            sheets_out.append(("Tukey_Medias", tukey_headers, tukey_rows))
        reg_sheets = build_regression_xlsx_sheets(results_obj)
        if reg_sheets:
            sheets_out.extend(reg_sheets)
        self._deferred_xlsx_payload = {"path": (out_xlsx or default_xlsx_path), "sheets": sheets_out}

        if should_write_xlsx and out_xlsx:
            write_multi_sheet_xlsx(out_xlsx, sheets_out)

        stem = build_clean_report_stem("Relatorio_Experimental", vl.name(), img_date)
        json_path = os.path.join(rel_dir, f"{stem}.json")
        opt_out = {}
        if should_write_xlsx and out_xlsx and os.path.exists(out_xlsx):
            opt_out["xlsx"] = out_xlsx
        if written_r_path and os.path.exists(written_r_path):
            opt_out["r_script"] = written_r_path
            opt_out["r_csv"] = csv_path

        rs_meta, qa_meta = resolve_raster_source_and_qa(
            vector_layer=vl,
            raster_layer=self._last_raster_layer,
            img_date=img_date,
            index_name=parsed_idx,
            out_dir=out_dir,
        )
        src_paths_3b = [vl.source().split("|")[0]]
        if self._last_raster_layer is not None and self._last_raster_layer.isValid():
            try:
                rp_3b = str(self._last_raster_layer.dataProvider().dataSourceUri() or "").split("|")[0].strip()
                if rp_3b and rp_3b not in src_paths_3b:
                    src_paths_3b.append(rp_3b)
            except Exception:
                pass
        elif rs_meta.get("source_path") and rs_meta["source_path"] not in src_paths_3b:
            src_paths_3b.append(rs_meta["source_path"])

        bundle = create_report_bundle(
            scope="EXPERIMENTAL",
            index_name=parsed_idx,
            date_tag=img_date,
            results=results_obj,
            study_metadata=_build_study_meta_override(study_resp, study_inst),
            chart_items=chart_items,
            spatial_context=_build_spatial_context(vl, self._last_raster_layer),
            qa_summary=qa_meta,
            raster_source=rs_meta,
            processing_params={
                "design_code": d_type,
                "design_label": EXPERIMENTAL_DESIGNS_LIST[d_type] if 0 <= d_type < len(EXPERIMENTAL_DESIGNS_LIST) else str(d_type),
                "alpha": alpha_val,
                "treat_field": f_treat,
                "block_field": f_block,
                "row_field": f_row,
                "col_field": f_col,
                "factor_a_field": f_a,
                "factor_b_field": f_b,
                "treatment_nature": eff_trt_nature,
                "dose_unit": eff_dose_unit,
                "max_poly_degree": max_poly_deg,
                "factor_a_nature": eff_fa_nature,
                "factor_b_nature": eff_fb_nature,
                "factor_a_unit": eff_fa_unit,
                "factor_b_unit": eff_fb_unit,
                "variables": target_vars,
            },
            source_paths=src_paths_3b,
            optional_outputs=opt_out,
        )
        save_report_bundle_json(bundle, json_path)

        self._last_results = results_obj
        self._last_charts = chart_items
        self._last_out_dir = rel_dir
        self._last_out_xlsx = out_xlsx if (should_write_xlsx and out_xlsx) else ""
        self._last_json_path = json_path
        self._last_bundle = bundle
        _set_progress(feedback, 100)

        ret = {self.OUTPUT_FOLDER: rel_dir, self.OUTPUT_JSON: json_path}
        if self._last_out_xlsx:
            ret[self.OUTPUT_XLSX] = self._last_out_xlsx
        self._last_return_dict = dict(ret)
        return ret

    def postProcessAlgorithm(self, context, feedback):
        proj = context.project() if context is not None else QgsProject.instance()
        v_lyr = proj.mapLayer(self._last_vector_id) if (proj and self._last_vector_id) else self._last_vector_layer
        r_lyr = proj.mapLayer(self._last_raster_id) if (proj and self._last_raster_id) else self._last_raster_layer
        plugin_dir = os.path.dirname(os.path.dirname(__file__))

        pdf_out = ""
        if self._auto_export_pdf and self._last_bundle and self._last_json_path:
            has_bg_raster = (
                (r_lyr is not None and r_lyr.isValid())
                or bool((self._last_bundle.get("raster_source") or {}).get("source_path"))
            )
            if has_bg_raster and v_lyr is not None and v_lyr.isValid():
                _ensure_transparent_vector_over_raster(
                    v_lyr,
                    metric_name=self._last_bundle.get("index_name") or None,
                )
            try:
                pdf_target = os.path.splitext(self._last_json_path)[0] + ".pdf"
                export_bundle_to_cartographic_pdf(
                    self._last_bundle,
                    pdf_target,
                    project=proj,
                    vector_layer=v_lyr,
                    raster_layer=r_lyr,
                    include_charts=True,
                    plugin_dir=plugin_dir,
                    dpi=300,
                )
                pdf_out = pdf_target
                self._last_return_dict[self.OUTPUT_PDF] = pdf_out
            except Exception as e_pdf:
                feedback.pushWarning(f"Erro ao gerar PDF Cartografico automatico: {e_pdf}")

        if self._show_report and self._last_results:
            try:
                from ..gui.report_dialog import RelatorioEstatisticoDialog

                xlsx_payload = self._deferred_xlsx_payload
                r_payload = self._deferred_r_payload

                def _on_export_xlsx():
                    if not xlsx_payload:
                        return ""
                    write_multi_sheet_xlsx(xlsx_payload["path"], xlsx_payload["sheets"])
                    return xlsx_payload["path"]

                def _on_export_r():
                    if not r_payload:
                        return ""
                    return self._write_r_bundle(r_payload)

                dlg = RelatorioEstatisticoDialog(
                    self._last_results,
                    self._last_charts,
                    self._last_out_dir,
                    self._last_out_xlsx,
                    plugin_dir,
                    report_bundle=self._last_bundle,
                    json_path=self._last_json_path,
                    vector_layer=v_lyr,
                    raster_layer=r_lyr,
                    iface=_get_qgis_iface(),
                    on_export_xlsx=_on_export_xlsx,
                    on_export_r=_on_export_r,
                )
                _ACTIVE_REPORT_DIALOGS.append(dlg)
                dlg.finished.connect(
                    lambda _res, d=dlg: _ACTIVE_REPORT_DIALOGS.remove(d)
                    if d in _ACTIVE_REPORT_DIALOGS
                    else None
                )
                dlg.show()
                dlg.raise_()
                dlg.activateWindow()
            except Exception as e_ui:
                feedback.pushWarning(f"Erro ao abrir relatorio interativo: {e_ui}")

        if pdf_out:
            return dict(self._last_return_dict)
        return super().postProcessAlgorithm(context, feedback)

    def name(self):
        return "stats_graphics_pipeline"

    def displayName(self):
        return "03B. Estatistica Experimental (DIC / DBC / DQL / Fatorial / Split-Plot)"

    def group(self):
        return "GEMAP SR1 - Fenotipagem e Estatistica"

    def groupId(self):
        return "gemap_sr1_group"

    def createInstance(self):
        return GemapStatisticalAnalysisAlgorithm()


class GemapFieldPlotAnalysisAlgorithm(QgsProcessingAlgorithm):
    """Análise estatística de talhões sem ANOVA (Dentro de cada Talhão por ID ou Comparação Entre Talhões)."""

    INPUT_LAYER = "INPUT_LAYER"
    IMG_DATE = "IMG_DATE"
    ANALYSIS_MODE = "ANALYSIS_MODE"
    FIELD_ID_COL = "FIELD_ID_COL"
    RESPONSE_FIELDS = "RESPONSE_FIELDS"
    STD_MULTIPLIER = "STD_MULTIPLIER"
    SPATIAL_SUBSAMPLING = "SPATIAL_SUBSAMPLING"
    RUN_ML_PATTERNS = "RUN_ML_PATTERNS"
    ML_K_CLUSTERS = "ML_K_CLUSTERS"
    STUDY_RESPONSIBLE = "STUDY_RESPONSIBLE"
    STUDY_INSTITUTION = "STUDY_INSTITUTION"
    SHOW_INTERACTIVE_REPORT = "SHOW_INTERACTIVE_REPORT"
    GENERATE_CHARTS = "GENERATE_CHARTS"
    AUTO_EXPORT_PDF = "AUTO_EXPORT_PDF"
    EXPORT_XLSX = "EXPORT_XLSX"
    EXPORT_R_SCRIPT = "EXPORT_R_SCRIPT"
    OUTPUT_FOLDER = "OUTPUT_FOLDER"
    OUTPUT_XLSX = "OUTPUT_XLSX"
    OUTPUT_JSON = "OUTPUT_JSON"
    OUTPUT_PDF = "OUTPUT_PDF"
    OUTPUT_ML_ZONES_RASTER = "OUTPUT_ML_ZONES_RASTER"
    OUTPUT_GISTAR_RASTER = "OUTPUT_GISTAR_RASTER"

    def __init__(self):
        super().__init__()
        self._last_mode = 0
        self._last_results = []
        self._last_charts = []
        self._last_out_dir = ""
        self._last_out_xlsx = ""
        self._last_json_path = ""
        self._last_bundle = None
        self._last_vector_layer = None
        self._last_raster_layer = None
        self._last_vector_id = None
        self._last_raster_id = None
        self._project_ras_snapshot = None
        self._pending_ml_rasters = []
        self._pending_ml_vectors = []
        self._ml_group_name = ""
        self._last_return_dict = {}
        self._show_report = True
        self._auto_export_pdf = False
        self._deferred_xlsx_payload = None
        self._deferred_r_payload = None

    def initAlgorithm(self, config=None):
        self.addParameter(
            QgsProcessingParameterVectorLayer(
                self.INPUT_LAYER,
                "1. Camada Vetorial de Talhões / Subunidades",
                [PROC_SOURCE_ANY_VECTOR],
            )
        )
        self.addParameter(
            QgsProcessingParameterString(
                self.IMG_DATE,
                "Data da Imagem (DD/MM/AAAA ou DDMMAA)",
                "",
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterEnum(
                self.ANALYSIS_MODE,
                "2. Modalidade de Análise (Sem ANOVA)",
                [
                    "Dentro de Cada Talhão (Relatório Individual por ID, Zonas e Gradiente)",
                    "Comparação Entre Talhões (Por ID: Teste t / Mann-Whitney / Kruskal-Wallis)",
                ],
                defaultValue=0,
            )
        )
        self.addParameter(
            QgsProcessingParameterField(
                self.FIELD_ID_COL,
                "3. Coluna Identificadora do Talhão (Vazio = Auto: Talhao / Plot_ID)",
                defaultValue="",
                parentLayerParameterName=self.INPUT_LAYER,
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterString(
                self.RESPONSE_FIELDS,
                "4. Variáveis Resposta (Vazio = Automático)",
                "",
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                self.STD_MULTIPLIER,
                "Multiplicador DP (k) para Diagnóstico de Zonas Internas",
                PARAM_NUM_DOUBLE,
                0.5,
                False,
                0.1,
                3.0,
            )
        )
        self.addParameter(
            QgsProcessingParameterBoolean(
                self.SPATIAL_SUBSAMPLING,
                "Subamostragem Espacial Intra-Talhão (habilita inferência e boxplots em N=1 com raster)",
                True,
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterBoolean(
                self.RUN_ML_PATTERNS,
                "Zonas de Manejo (K-Means++) e Detecção de Manchas Espaciais (Gi*)",
                True,
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterEnum(
                self.ML_K_CLUSTERS,
                "Número de Zonas de Manejo (K-Means++)",
                ["Auto (Silhouette)", "2 Zonas", "3 Zonas", "4 Zonas", "5 Zonas"],
                defaultValue=0,
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterString(
                self.STUDY_RESPONSIBLE,
                "Responsável Técnico (Descrição do Relatório)",
                "",
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterString(
                self.STUDY_INSTITUTION,
                "Instituição de Pesquisa (Descrição do Relatório)",
                "",
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterBoolean(
                self.SHOW_INTERACTIVE_REPORT,
                "5. Abrir Painel de Relatório Interativo na Tela",
                True,
            )
        )
        self.addParameter(
            QgsProcessingParameterBoolean(
                self.GENERATE_CHARTS,
                "6. Gerar Gráficos 300 DPI",
                True,
            )
        )
        self.addParameter(
            QgsProcessingParameterBoolean(
                self.AUTO_EXPORT_PDF,
                "7. Gerar PDF Cartográfico (300 DPI) Automaticamente",
                False,
            )
        )
        self.addParameter(
            QgsProcessingParameterBoolean(
                self.EXPORT_XLSX,
                "Exportar Planilha Excel (.xlsx) [Opcional]",
                False,
            )
        )
        self.addParameter(
            QgsProcessingParameterBoolean(
                self.EXPORT_R_SCRIPT,
                "Exportar .CSV e Script .R [Opcional]",
                False,
            )
        )
        self.addParameter(
            QgsProcessingParameterFolderDestination(
                self.OUTPUT_FOLDER,
                "Pasta de Resultados de Talhões",
            )
        )
        self.addParameter(
            QgsProcessingParameterFileDestination(
                self.OUTPUT_XLSX,
                "Exportar Planilha de Talhões (.xlsx) [Opcional]",
                fileFilter="Planilha Excel (*.xlsx)",
                optional=True,
                createByDefault=False,
            )
        )

    def prepareAlgorithm(self, parameters, context, feedback):
        proj = context.project() if context is not None else QgsProject.instance()
        vl = self.parameterAsVectorLayer(parameters, self.INPUT_LAYER, context)
        self._last_vector_layer = vl
        self._last_vector_id = vl.id() if (vl is not None and vl.isValid()) else None
        ras_snap = []
        if proj is not None:
            for lyr in proj.mapLayers().values():
                if isinstance(lyr, QgsRasterLayer) and lyr.isValid():
                    try:
                        rp = str(lyr.dataProvider().dataSourceUri() or "").split("|")[0].strip()
                        ras_snap.append((lyr.name(), rp))
                    except Exception:
                        pass
        self._project_ras_snapshot = ras_snap
        raw_dt_param = self.parameterAsString(parameters, self.IMG_DATE, context).strip()
        p_idx, p_dt = _refine_index_and_date_for_layer(vl, raw_dt_param)
        rl = _find_matching_raster_in_project(proj, vl=vl, parsed_idx=p_idx, img_date=p_dt)
        self._last_raster_layer = rl
        self._last_raster_id = rl.id() if (rl is not None and rl.isValid()) else None
        _persist_study_responsible(
            self.parameterAsString(parameters, self.STUDY_RESPONSIBLE, context),
            self.parameterAsString(parameters, self.STUDY_INSTITUTION, context),
        )
        return True

    def _resolve_id_column(self, requested_col, all_fields, vlayer=None):
        req = str(requested_col or "").strip()
        if req and req in all_fields:
            return req
        if vlayer is not None and infer_vector_area_mode(vlayer) == "TALHAO" and "Talhao" in all_fields:
            return "Talhao"
        for cand in ("Talhao", "TALHAO", "Plot_ID", "Codigo", "ID", "id", "fid"):
            if cand in all_fields:
                return cand
        return None

    @staticmethod
    def _write_r_talhoes(payload):
        csv_cols = write_safe_r_csv(payload["csv_path"], payload["all_fields"], payload["raw_rows"], exclude_cols=("Rotulo",))
        r_lines = [
            f"# GEMAP SR1 v{PLUGIN_VERSION} - Análise Estatística de Talhões (Sem ANOVA)",
            f'setwd("{r_escape_string(payload["rel_dir"])}")',
            f'dados <- read.csv("{r_escape_string(payload["csv_name"])}", sep=";", dec=".", stringsAsFactors=TRUE, check.names=FALSE)',
        ]
        f_col = payload["f_col"]
        mode_code = payload["mode_code"]
        for tv in payload["target_vars"]:
            if tv not in csv_cols:
                continue
            qv = r_quote_col(tv)
            if mode_code == 0:
                if f_col and f_col in csv_cols:
                    qg = r_quote_col(f_col)
                    r_lines.append(f"by(dados${qv}, dados${qg}, summary)")
                else:
                    r_lines.append(f"summary(dados${qv})")
                    r_lines.append(f"shapiro.test(dados${qv})")
            else:
                if f_col and f_col in csv_cols:
                    qg = r_quote_col(f_col)
                    r_lines.append(f"kruskal.test(dados${qv} ~ dados${qg})")
                    r_lines.append(f'pairwise.wilcox.test(dados${qv}, dados${qg}, p.adjust.method="holm")')
        with open(payload["r_script_path"], "w", encoding="utf-8") as fr:
            fr.write("\n".join(r_lines) + "\n")
        return payload["r_script_path"]

    def processAlgorithm(self, parameters, context, feedback):
        _check_canceled(feedback)
        _set_progress(feedback, 5)

        vl = self.parameterAsVectorLayer(parameters, self.INPUT_LAYER, context)
        if not vl or not vl.isValid():
            raise QgsProcessingException("Selecione uma camada vetorial válida.")
        if self._last_vector_layer is None:
            self._last_vector_layer = vl
            self._last_vector_id = vl.id()

        mode_code = self.parameterAsEnum(parameters, self.ANALYSIS_MODE, context)
        req_col = self.parameterAsString(parameters, self.FIELD_ID_COL, context)
        resp_str = self.parameterAsString(parameters, self.RESPONSE_FIELDS, context)
        k_std = self.parameterAsDouble(parameters, self.STD_MULTIPLIER, context)
        use_spatial_sub = self.parameterAsBool(parameters, self.SPATIAL_SUBSAMPLING, context)
        run_ml = self.parameterAsBool(parameters, self.RUN_ML_PATTERNS, context)
        ml_k_enum = self.parameterAsEnum(parameters, self.ML_K_CLUSTERS, context)
        ml_k_val = 0 if int(ml_k_enum) == 0 else int(ml_k_enum) + 1
        study_resp = self.parameterAsString(parameters, self.STUDY_RESPONSIBLE, context).strip()
        study_inst = self.parameterAsString(parameters, self.STUDY_INSTITUTION, context).strip()
        self._show_report = self.parameterAsBool(parameters, self.SHOW_INTERACTIVE_REPORT, context)
        gen_charts = self.parameterAsBool(parameters, self.GENERATE_CHARTS, context)
        self._auto_export_pdf = self.parameterAsBool(parameters, self.AUTO_EXPORT_PDF, context)
        export_xlsx = self.parameterAsBool(parameters, self.EXPORT_XLSX, context)
        exp_r = self.parameterAsBool(parameters, self.EXPORT_R_SCRIPT, context)

        raw_dt_param = self.parameterAsString(parameters, self.IMG_DATE, context).strip()
        parsed_idx, img_date = _refine_index_and_date_for_layer(vl, raw_dt_param)
        out_dir = self.parameterAsString(parameters, self.OUTPUT_FOLDER, context)
        rel_dir = prepare_reports_dir(out_dir)
        tag_m = "Dentro_Talhoes" if mode_code == 0 else "Entre_Talhoes"

        user_out_xlsx = self.parameterAsFileOutput(parameters, self.OUTPUT_XLSX, context)
        default_xlsx_path = os.path.join(rel_dir, f"Relatorio_Talhoes_{parsed_idx}_{tag_m}_{img_date}.xlsx")
        if user_out_xlsx:
            out_xlsx = user_out_xlsx
            should_write_xlsx = True
        elif export_xlsx:
            out_xlsx = default_xlsx_path
            should_write_xlsx = True
        else:
            out_xlsx = ""
            should_write_xlsx = False

        all_fields = [fld.name() for fld in vl.fields()]
        f_col = self._resolve_id_column(req_col, all_fields, vlayer=vl)

        exclude_f = set(STRUCTURAL_NON_RESPONSE_FIELDS) | ({f_col} if f_col else set())
        num_fields = [
            fld.name()
            for fld in vl.fields()
            if fld.isNumeric() and fld.name() not in exclude_f
        ]

        if resp_str.strip():
            target_vars = [s.strip() for s in resp_str.split(",") if s.strip() in [f.name() for f in vl.fields() if f.isNumeric()]]
        else:
            target_vars = [
                fn
                for fn in num_fields
                if fn.endswith("_Med")
                or fn.endswith("_P90")
                or fn.endswith("_IUD")
                or fn in ("FCV_Pct", "Solo_Sup_Pct", "Dan_Cont", "Dan_Pct")
            ]
            if not target_vars:
                target_vars = num_fields

        if not target_vars:
            raise QgsProcessingException("Nenhuma variável numérica encontrada na camada.")

        records = []
        raw_rows = []
        xs = []
        ys = []
        for idx_ft, ft in enumerate(vl.getFeatures(), 1):
            rec = {fn: ft[fn] for fn in all_fields}
            if f_col is None:
                rec["__talhao_auto_id"] = f"Talhao_{idx_ft:02d}"
            records.append(rec)
            raw_rows.append([ft[fn] for fn in all_fields])
            g = ft.geometry()
            if g and not g.isEmpty():
                pt = g.centroid().asPoint()
                xs.append(float(pt.x()))
                ys.append(float(pt.y()))
            else:
                xs.append(None)
                ys.append(None)

        effective_id_col = f_col if f_col is not None else "__talhao_auto_id"

        csv_name = f"Dados_R_Talhoes_{parsed_idx}_{img_date}.csv"
        csv_path = os.path.join(rel_dir, csv_name)
        r_script_path = os.path.join(rel_dir, f"Analise_R_Talhoes_{parsed_idx}_{img_date}.R")
        self._deferred_r_payload = {
            "csv_name": csv_name,
            "csv_path": csv_path,
            "r_script_path": r_script_path,
            "rel_dir": rel_dir,
            "all_fields": all_fields,
            "raw_rows": raw_rows,
            "f_col": f_col,
            "mode_code": mode_code,
            "target_vars": target_vars,
        }
        written_r_path = self._write_r_talhoes(self._deferred_r_payload) if exp_r else ""

        results_obj = []
        sheets_out = [("Dados_Talhoes", all_fields, raw_rows)]
        chart_items = []
        self._pending_ml_rasters = []
        self._pending_ml_vectors = []
        self._ml_group_name = f"GEMAP SR1 — Talhões ({parsed_idx} • {format_date_display_pt(img_date)})"

        # Resolve raster pareado (thread-safe via snapshot capturado em prepareAlgorithm)
        paired_ras_path = find_paired_index_raster_path(
            vl, parsed_idx, img_date, project=None, raster_layers_snapshot=self._project_ras_snapshot
        )
        if not paired_ras_path and self._last_raster_layer is not None and self._last_raster_layer.isValid():
            try:
                cand_rp = str(self._last_raster_layer.dataProvider().dataSourceUri() or "").split("|")[0].strip()
                if cand_rp and os.path.isfile(cand_rp):
                    paired_ras_path = cand_rp
            except Exception:
                pass

        # 1. Subamostragem Espacial Intra-Talhão (habilita inferência e boxplots reais mesmo com N=1 polígono/talhão)
        spatial_grid_info = None
        if use_spatial_sub and paired_ras_path and os.path.isfile(paired_ras_path):
            try:
                feedback.pushInfo(f"Extraindo malha espacial intra-talhão no raster pareado ({os.path.basename(paired_ras_path)})...")
                spatial_grid_info = extract_single_date_spatial_grid(
                    vl, paired_ras_path, id_col=effective_id_col, target_cells=36, index_name=parsed_idx
                )
            except Exception as e_sg:
                feedback.pushWarning(f"Subamostragem espacial intra-talhão indisponível: {e_sg}")
                spatial_grid_info = None

        # 2. Machine Learning (Zonas de Manejo K-Means++ + Hotspots Getis-Ord Gi* / Moran's I)
        ml_summary_clean = None
        hotspot_global_clean = None
        ml_zones_tif = ""
        gistar_tif = ""
        anomalies_gpkg = ""
        anomalies_layer_name = ""
        if run_ml and paired_ras_path and os.path.isfile(paired_ras_path):
            try:
                base_parent = os.path.dirname(rel_dir) if os.path.basename(os.path.normpath(rel_dir)).lower() == "relatorios" else rel_dir
                ml_ras_dir = os.path.join(base_parent, "Rasters") if base_parent != rel_dir else rel_dir
                ml_vet_dir = os.path.join(base_parent, "Vetores") if base_parent != rel_dir else rel_dir
                os.makedirs(ml_ras_dir, exist_ok=True)
                os.makedirs(ml_vet_dir, exist_ok=True)

                ml_ras_data = _read_single_date_raster_for_ml(
                    paired_ras_path, ref_vlayer=vl, id_col=effective_id_col, max_side=768
                )
                if ml_ras_data is not None:
                    ml_raw = run_kmeans_management_zones(
                        ml_ras_data["arr"],
                        valid_mask=ml_ras_data["valid_mask"],
                        k=ml_k_val,
                        sieve_pixels=9,
                        feature_names=[parsed_idx],
                    )
                    if ml_raw is not None and ml_raw.get("class_map") is not None:
                        z_name = f"Zonas_ML_{parsed_idx}_{img_date}"
                        z_tif_cand = os.path.join(ml_ras_dir, f"{z_name}.tif")
                        ml_zones_tif, z_qml = save_categorical_pattern_geotiff(
                            z_tif_cand,
                            ml_raw["class_map"],
                            ml_ras_data["geotransform"],
                            ml_ras_data["projection"],
                            ml_raw.get("palette") or {},
                        )
                        self._pending_ml_rasters.append({
                            "path": ml_zones_tif,
                            "name": z_name,
                            "qml_path": z_qml,
                            "visible": False,
                        })
                        ml_summary_clean = strip_ml_arrays_for_json(ml_raw)
                        ml_summary_clean["variable"] = parsed_idx
                        ml_summary_clean["index_name"] = parsed_idx
                        ml_summary_clean["tif_path"] = ml_zones_tif
                        ml_summary_clean["qml_path"] = z_qml
                        feedback.pushInfo(
                            f"Zonas de Manejo ML (K-Means++): k={ml_summary_clean['k_selected']} | "
                            f"Silhouette={ml_summary_clean['silhouette']:.3f} | R²={ml_summary_clean['r2_explained'] * 100.0:.1f}%."
                        )
                        if gen_charts and HAS_MPL_ENGINE:
                            ml_c_path = os.path.join(rel_dir, f"Grafico_Zonas_ML_{parsed_idx}_{img_date}.png")
                            ml_c_meta = render_ml_zones_chart(ml_summary_clean, ml_c_path, img_date=img_date)
                            if ml_c_meta:
                                chart_items.append(ml_c_meta)

                    hs_raw = run_spatial_hotspot_analysis(
                        ml_ras_data["arr"], valid_mask=ml_ras_data["valid_mask"], kernel_size=3, include_lisa=True
                    )
                    if hs_raw is not None and hs_raw.get("class_map") is not None:
                        gs_name = f"Manchas_GiStar_{parsed_idx}_{img_date}"
                        gs_tif_cand = os.path.join(ml_ras_dir, f"{gs_name}.tif")
                        gistar_tif, gs_qml = save_categorical_pattern_geotiff(
                            gs_tif_cand,
                            hs_raw["class_map"],
                            ml_ras_data["geotransform"],
                            ml_ras_data["projection"],
                            GI_STAR_PALETTE,
                        )
                        self._pending_ml_rasters.append({
                            "path": gistar_tif,
                            "name": gs_name,
                            "qml_path": gs_qml,
                            "visible": False,
                        })
                        hotspot_global_clean = strip_ml_arrays_for_json(hs_raw)
                        hotspot_global_clean["tif_path"] = gistar_tif
                        hotspot_global_clean["qml_path"] = gs_qml

                        if (hs_raw.get("pct_coldspot_total", 0.0) + hs_raw.get("pct_hotspot_total", 0.0)) > 0.0:
                            an_gpkg_path = resolve_unlocked_gpkg_path(
                                ml_vet_dir, f"GEMAP_ML_{img_date}.gpkg", context.project()
                            )
                            an_layer = f"Manchas_Anomalas_{parsed_idx}_{img_date}"
                            poly_res = polygonize_pattern_zones(
                                hs_raw["class_map"],
                                ml_ras_data["geotransform"],
                                ml_ras_data["projection"],
                                an_gpkg_path,
                                an_layer,
                                GI_STAR_LABELS,
                                min_area_m2=max(4.0, ml_ras_data.get("pixel_area_m2", 1.0) * 4.0),
                                talhao_vlayer=vl,
                                keep_classes=[1, 2, 4, 5],
                                append_to_gpkg=True,
                                z_mean_map=hs_raw.get("z_map"),
                                id_col=effective_id_col,
                            )
                            if poly_res.get("n_polygons", 0) > 0 and poly_res.get("gpkg_path"):
                                anomalies_gpkg = poly_res["gpkg_path"]
                                anomalies_layer_name = an_layer
                                hotspot_global_clean["anomalies_gpkg"] = anomalies_gpkg
                                hotspot_global_clean["anomalies_layer"] = an_layer
                                hotspot_global_clean["n_anomaly_polygons"] = poly_res["n_polygons"]
                                hotspot_global_clean["anomalies_area_ha"] = poly_res["total_area_ha"]
                                self._pending_ml_vectors.append({
                                    "uri": f"{anomalies_gpkg}|layername={an_layer}",
                                    "name": an_layer,
                                    "visible": False,
                                })

                        if ml_summary_clean is None:
                            ml_summary_clean = {"variable": parsed_idx, "index_name": parsed_idx}
                        ml_summary_clean["hotspot_summary"] = hotspot_global_clean
            except Exception as e_ml:
                feedback.pushWarning(f"Análise ML / Manchas Gi* indisponível: {e_ml}")

        if mode_code == 0:
            grouped_indices = {}
            ordered_field_ids = []
            for idx_r, rec in enumerate(records):
                raw_id = rec.get(effective_id_col)
                fid_str = str(raw_id).strip() if (raw_id is not None and str(raw_id).strip() != "") else f"Talhao_{idx_r + 1:02d}"
                if fid_str not in grouped_indices:
                    grouped_indices[fid_str] = []
                    ordered_field_ids.append(fid_str)
                grouped_indices[fid_str].append(idx_r)

            within_headers = [
                "Talhao", "Variavel", "Base_Amostral", "N_Amostras", "Media", "Mediana", "Desvio_Padrao", "CV_Pct",
                "Minimo", "P10", "P25", "P75", "P90", "Maximo", "IQR", "IUD_Pct",
                "Shapiro_W", "Shapiro_p", "Pct_Zona_Baixo", "Pct_Zona_Medio", "Pct_Zona_Alto",
                "Corr_Seq", "Corr_X", "Corr_Y", "Moran_I", "Moran_p", "Padrao_Espacial",
            ]
            within_rows = []
            total_steps = max(1, len(ordered_field_ids) * len(target_vars))
            done_steps = 0
            sp_by_unit = (spatial_grid_info.get("by_unit") or {}) if isinstance(spatial_grid_info, dict) else {}
            for fid_str in ordered_field_ids:
                idxs_sub = grouped_indices[fid_str]
                sub_recs = [records[i] for i in idxs_sub]
                sub_xs = [xs[i] for i in idxs_sub]
                sub_ys = [ys[i] for i in idxs_sub]
                clean_fid = sanitize_filename_token(fid_str, "Talhao")
                unit_sp = sp_by_unit.get(fid_str)
                unit_hs_clean = None
                if unit_sp is not None and unit_sp.get("grid_2d") is not None and run_ml:
                    try:
                        uh_raw = run_spatial_hotspot_analysis(unit_sp["grid_2d"], kernel_size=3, include_lisa=True)
                        if uh_raw is not None:
                            unit_hs_clean = strip_ml_arrays_for_json(uh_raw)
                    except Exception:
                        unit_hs_clean = None
                if unit_hs_clean is None:
                    unit_hs_clean = hotspot_global_clean

                for tv in target_vars:
                    _check_canceled(feedback)
                    done_steps += 1
                    _set_progress(feedback, 15 + int((done_steps / float(total_steps)) * 75))
                    safe_tv = sanitize_filename_token(tv, "var")
                    is_primary_var = tv.upper().startswith(f"{parsed_idx.upper()}_") or len(target_vars) == 1
                    res_w = run_within_field_analysis(
                        sub_recs,
                        tv,
                        sub_xs,
                        sub_ys,
                        k_std=k_std,
                        field_label=fid_str,
                        spatial_grid_2d=(unit_sp if is_primary_var else None),
                        hotspot_summary=(unit_hs_clean if is_primary_var else None),
                        ml_summary=(ml_summary_clean if is_primary_var else None),
                    )
                    if not res_w:
                        continue
                    results_obj.append(res_w)
                    mi_v = res_w.get("moran_i")
                    mp_v = res_w.get("moran_p")
                    within_rows.append([
                        fid_str, tv, res_w.get("sampling_basis", "FEICOES"), res_w["N"], round(res_w["mean"], 4), round(res_w["median"], 4),
                        round(res_w["sd"], 4), round(res_w["cv_pct"], 2), round(res_w["min"], 4),
                        round(res_w["p10"], 4), round(res_w["p25"], 4), round(res_w["p75"], 4),
                        round(res_w["p90"], 4), round(res_w["max"], 4), round(res_w["iqr"], 4),
                        round(res_w["iud_pct"], 2), round(res_w["shapiro_w"], 4), round(res_w["shapiro_p"], 4),
                        round(res_w["pct_baixo"], 2), round(res_w["pct_medio"], 2), round(res_w["pct_alto"], 2),
                        round(res_w["r_seq"], 3), round(res_w["r_x"], 3), round(res_w["r_y"], 3),
                        round(mi_v, 4) if mi_v is not None else None,
                        round(mp_v, 5) if mp_v is not None else None,
                        res_w.get("spatial_pattern", ""),
                    ])

                    if gen_charts and HAS_MPL_ENGINE:
                        c_path = os.path.join(rel_dir, f"Grafico_Dentro_Talhao_{clean_fid}_{safe_tv}_{img_date}.png")
                        c_meta = render_within_field_chart(res_w, c_path, img_date=img_date)
                        if c_meta:
                            chart_items.append(c_meta)

            if within_rows:
                sheets_out.append(("Resumo_Dentro_Talhoes", within_headers, within_rows))
        else:
            global_headers = [
                "Variavel", "Coluna_Talhao", "Base_Amostral", "N_Talhoes", "Teste_Aplicado",
                "Estatistica", "p_valor", "Epsilon_Sq", "Cramers_V", "Levene_p", "Significancia_5pct",
            ]
            global_rows = []
            group_headers = [
                "Variavel", "Talhao", "N", "Media", "Desvio_Padrao", "CV_Pct", "Mediana", "IQR",
                "P10", "P90", "IUD_Pct", "Pct_Baixo", "Pct_Medio", "Pct_Alto",
                "Deficit_vs_Lider_Pct", "Minimo", "Maximo", "Grupo",
            ]
            group_rows = []
            pair_headers = [
                "Variavel", "Comparacao", "Dif_Medias", "Dif_Medianas", "Estatistica",
                "p_bruto", "p_ajustado_Holm", "Cliffs_Delta", "Efeito", "IC_95_Welch",
            ]
            pair_rows = []

            total_v = max(1, len(target_vars))
            for v_i, tv in enumerate(target_vars):
                _check_canceled(feedback)
                _set_progress(feedback, 15 + int((v_i / float(total_v)) * 75))
                safe_tv = sanitize_filename_token(tv, "var")
                is_primary_var = tv.upper().startswith(f"{parsed_idx.upper()}_") or len(target_vars) == 1
                res_b = run_between_fields_analysis(
                    records,
                    tv,
                    effective_id_col,
                    spatial_grid_info=(spatial_grid_info if is_primary_var else None),
                    ml_summary=(ml_summary_clean if is_primary_var else None),
                )
                if not res_b:
                    continue
                res_b["field_col"] = f_col if f_col else "ID_Feicao"
                results_obj.append(res_b)
                pv = res_b["global_p"]
                sig_txt = "** (p < 0.01)" if pv < 0.01 else ("* (p < 0.05)" if pv < 0.05 else "ns")
                global_rows.append([
                    tv, res_b["field_col"], res_b.get("sampling_basis", "FEICOES"), res_b["k"], res_b["test_name"],
                    round(res_b["global_stat"], 4), round(pv, 5),
                    round(res_b.get("epsilon_sq", 0.0), 4), round(res_b.get("cramers_v", 0.0), 4),
                    round(res_b.get("levene_p", 1.0), 5), sig_txt,
                ])
                for g_nm in res_b["sorted_groups"]:
                    gs = res_b["group_stats"][g_nm]
                    group_rows.append([
                        tv, g_nm, gs["n"], round(gs["mean"], 4), round(gs["sd"], 4),
                        round(gs["cv_pct"], 2), round(gs["median"], 4), round(gs["iqr"], 4),
                        round(gs["p10"], 4) if gs.get("p10") is not None else None,
                        round(gs["p90"], 4) if gs.get("p90") is not None else None,
                        round(gs["iud_pct"], 2) if gs.get("iud_pct") is not None else None,
                        round(gs["pct_baixo"], 2) if gs.get("pct_baixo") is not None else None,
                        round(gs["pct_medio"], 2) if gs.get("pct_medio") is not None else None,
                        round(gs["pct_alto"], 2) if gs.get("pct_alto") is not None else None,
                        round(gs.get("gap_to_best_pct", 0.0), 2),
                        round(gs["min"], 4), round(gs["max"], 4), res_b["letters"][g_nm],
                    ])
                for prw in res_b["pairwise"]:
                    cd_v = prw.get("cliffs_delta")
                    pair_rows.append([
                        tv, prw["pair"], round(prw["diff_mean"], 4), round(prw["diff_median"], 4),
                        prw["stat_label"], round(prw["p_raw"], 5), round(prw["p_adj"], 5),
                        round(cd_v, 4) if cd_v is not None else None,
                        prw.get("effect_label", ""), prw["ci_95"],
                    ])

                if gen_charts and HAS_MPL_ENGINE:
                    c_path = os.path.join(rel_dir, f"Grafico_Entre_Talhoes_{safe_tv}_{img_date}.png")
                    c_meta = render_between_fields_chart(res_b, c_path, img_date=img_date)
                    if c_meta:
                        chart_items.append(c_meta)

            if global_rows:
                sheets_out.append(("Teste_Global_Talhoes", global_headers, global_rows))
            if group_rows:
                sheets_out.append(("Resumo_Por_Talhao", group_headers, group_rows))
            if pair_rows:
                sheets_out.append(("Comparacoes_Pareadas", pair_headers, pair_rows))

        if ml_summary_clean and ml_summary_clean.get("clusters"):
            ml_headers = ["Zona_ML", "Rotulo", "N_Amostras", "Area_Pct", "Media", "Mediana", "DP", "Minimo", "Maximo"]
            ml_rows = [
                [
                    c["cluster_id"], c["label"], c["n_samples"], c["pct_area"],
                    c["mean"], c["median"], c["sd"], c["min"], c["max"],
                ]
                for c in ml_summary_clean["clusters"]
            ]
            sheets_out.append(("Padroes_ML_Manchas", ml_headers, ml_rows))

        self._deferred_xlsx_payload = {"path": (out_xlsx or default_xlsx_path), "sheets": sheets_out}
        if should_write_xlsx and out_xlsx:
            write_multi_sheet_xlsx(out_xlsx, sheets_out)

        stem = build_clean_report_stem(f"Relatorio_Talhoes_{tag_m}", vl.name(), img_date)
        json_path = os.path.join(rel_dir, f"{stem}.json")
        opt_out = {}
        if should_write_xlsx and out_xlsx and os.path.exists(out_xlsx):
            opt_out["xlsx"] = out_xlsx
        if written_r_path and os.path.exists(written_r_path):
            opt_out["r_script"] = written_r_path
            opt_out["r_csv"] = csv_path
        if ml_zones_tif and os.path.isfile(ml_zones_tif):
            opt_out["ml_zones_raster"] = ml_zones_tif
        if gistar_tif and os.path.isfile(gistar_tif):
            opt_out["gistar_raster"] = gistar_tif
        if anomalies_gpkg and os.path.isfile(anomalies_gpkg):
            opt_out["anomalies_gpkg"] = anomalies_gpkg

        rs_meta, qa_meta = resolve_raster_source_and_qa(
            vector_layer=vl,
            raster_layer=self._last_raster_layer,
            img_date=img_date,
            index_name=parsed_idx,
            out_dir=out_dir,
        )
        src_paths_3c = [vl.source().split("|")[0]]
        if paired_ras_path and paired_ras_path not in src_paths_3c:
            src_paths_3c.append(paired_ras_path)
        elif rs_meta.get("source_path") and rs_meta["source_path"] not in src_paths_3c:
            src_paths_3c.append(rs_meta["source_path"])

        bundle = create_report_bundle(
            scope="TALHOES",
            index_name=parsed_idx,
            date_tag=img_date,
            results=results_obj,
            study_metadata=_build_study_meta_override(study_resp, study_inst),
            chart_items=chart_items,
            spatial_context=_build_spatial_context(vl, self._last_raster_layer),
            qa_summary=qa_meta,
            raster_source=rs_meta,
            processing_params={
                "analysis_mode": tag_m,
                "field_id_col": f_col or "ID_Feicao",
                "k_std": k_std,
                "spatial_subsampling": bool(use_spatial_sub and spatial_grid_info is not None and spatial_grid_info.get("n_units_extracted", 0) > 0),
                "run_ml_patterns": bool(run_ml and ml_summary_clean is not None),
                "ml_k_clusters": ml_k_val,
                "variables": target_vars,
            },
            source_paths=src_paths_3c,
            optional_outputs=opt_out,
        )
        save_report_bundle_json(bundle, json_path)

        self._last_mode = mode_code
        self._last_results = results_obj
        self._last_charts = chart_items
        self._last_out_dir = rel_dir
        self._last_out_xlsx = out_xlsx if (should_write_xlsx and out_xlsx) else ""
        self._last_json_path = json_path
        self._last_bundle = bundle
        _set_progress(feedback, 100)

        ret = {self.OUTPUT_FOLDER: rel_dir, self.OUTPUT_JSON: json_path}
        if self._last_out_xlsx:
            ret[self.OUTPUT_XLSX] = self._last_out_xlsx
        if ml_zones_tif and os.path.isfile(ml_zones_tif):
            ret[self.OUTPUT_ML_ZONES_RASTER] = ml_zones_tif
        if gistar_tif and os.path.isfile(gistar_tif):
            ret[self.OUTPUT_GISTAR_RASTER] = gistar_tif
        self._last_return_dict = dict(ret)
        return ret

    def postProcessAlgorithm(self, context, feedback):
        proj = context.project() if context is not None else QgsProject.instance()
        v_lyr = proj.mapLayer(self._last_vector_id) if (proj and self._last_vector_id) else self._last_vector_layer
        r_lyr = proj.mapLayer(self._last_raster_id) if (proj and self._last_raster_id) else self._last_raster_layer
        plugin_dir = os.path.dirname(os.path.dirname(__file__))

        # Carrega camadas ML (Zonas K-Means++, Manchas Gi* e Polígonos Anômalos) no projeto QGIS sem duplicar
        for mr in list(self._pending_ml_rasters or []):
            try:
                load_or_update_raster_in_group(
                    mr["path"],
                    mr["name"],
                    self._ml_group_name or "GEMAP SR1 — Talhões (ML)",
                    subgroup_name="Mapas Raster (ML)",
                    qml_path=mr.get("qml_path", ""),
                    project=proj,
                    visible=bool(mr.get("visible", False)),
                )
            except Exception as e_mlr:
                feedback.pushWarning(f"Aviso ao carregar raster ML '{mr.get('name', '')}': {e_mlr}")
        for mv in list(self._pending_ml_vectors or []):
            try:
                _load_or_update_vector_in_group(
                    mv["uri"],
                    mv["name"],
                    self._ml_group_name or "GEMAP SR1 — Talhões (ML)",
                    subgroup_name="Vetores (Manchas ML)",
                    project=proj,
                    visible=bool(mv.get("visible", False)),
                )
            except Exception as e_mlv:
                feedback.pushWarning(f"Aviso ao carregar polígonos ML '{mv.get('name', '')}': {e_mlv}")
        self._pending_ml_rasters = []
        self._pending_ml_vectors = []
        self._project_ras_snapshot = None

        pdf_out = ""
        if self._auto_export_pdf and self._last_bundle and self._last_json_path:
            has_bg_raster = (
                (r_lyr is not None and r_lyr.isValid())
                or bool((self._last_bundle.get("raster_source") or {}).get("source_path"))
            )
            if has_bg_raster and v_lyr is not None and v_lyr.isValid():
                _ensure_transparent_vector_over_raster(
                    v_lyr,
                    metric_name=self._last_bundle.get("index_name") or None,
                )
            try:
                pdf_target = os.path.splitext(self._last_json_path)[0] + ".pdf"
                export_bundle_to_cartographic_pdf(
                    self._last_bundle,
                    pdf_target,
                    project=proj,
                    vector_layer=v_lyr,
                    raster_layer=r_lyr,
                    include_charts=True,
                    plugin_dir=plugin_dir,
                    dpi=300,
                )
                pdf_out = pdf_target
                self._last_return_dict[self.OUTPUT_PDF] = pdf_out
            except Exception as e_pdf:
                feedback.pushWarning(f"Erro ao gerar PDF Cartográfico automático: {e_pdf}")

        if self._show_report and self._last_results:
            try:
                from ..gui.field_report_dialog import RelatorioTalhoesDialog

                xlsx_payload = self._deferred_xlsx_payload
                r_payload = self._deferred_r_payload

                def _on_export_xlsx():
                    if not xlsx_payload:
                        return ""
                    write_multi_sheet_xlsx(xlsx_payload["path"], xlsx_payload["sheets"])
                    return xlsx_payload["path"]

                def _on_export_r():
                    if not r_payload:
                        return ""
                    return self._write_r_talhoes(r_payload)

                dlg = RelatorioTalhoesDialog(
                    self._last_mode,
                    self._last_results,
                    self._last_charts,
                    self._last_out_dir,
                    self._last_out_xlsx,
                    plugin_dir,
                    report_bundle=self._last_bundle,
                    json_path=self._last_json_path,
                    vector_layer=v_lyr,
                    raster_layer=r_lyr,
                    iface=_get_qgis_iface(),
                    on_export_xlsx=_on_export_xlsx,
                    on_export_r=_on_export_r,
                )
                _ACTIVE_REPORT_DIALOGS.append(dlg)
                dlg.finished.connect(
                    lambda _res, d=dlg: _ACTIVE_REPORT_DIALOGS.remove(d)
                    if d in _ACTIVE_REPORT_DIALOGS
                    else None
                )
                dlg.show()
                dlg.raise_()
                dlg.activateWindow()
            except Exception as e_ui:
                feedback.pushWarning(f"Erro ao abrir relatório de talhões: {e_ui}")

        if pdf_out:
            return dict(self._last_return_dict)
        return super().postProcessAlgorithm(context, feedback)

    def name(self):
        return "field_plot_stats_pipeline"

    def displayName(self):
        return "03C. Analise Estatistica de Talhoes (Sem ANOVA)"

    def group(self):
        return "GEMAP SR1 - Fenotipagem e Estatistica"

    def groupId(self):
        return "gemap_sr1_group"

    def createInstance(self):
        return GemapFieldPlotAnalysisAlgorithm()


class GemapTimeSeriesAnalysisAlgorithm(QgsProcessingAlgorithm):
    """Análise de séries temporais (mesmo local em 2 ou mais datas) com Modo Talhões como padrão,
    seleção por Índice e Camadas, malha espacial pareada intra-talhão e mapa Δ Índice."""

    LAYERS_OR_DIR = "LAYERS_OR_DIR"
    TARGET_INDEX = "TARGET_INDEX"
    ANALYSIS_MODE = "ANALYSIS_MODE"
    ID_COL = "ID_COL"
    TREAT_COL = "TREAT_COL"
    BLOCK_COL = "BLOCK_COL"
    RESPONSE_FIELDS = "RESPONSE_FIELDS"
    SPATIAL_SUBSAMPLING = "SPATIAL_SUBSAMPLING"
    GENERATE_DIFF_RASTER = "GENERATE_DIFF_RASTER"
    DETECT_PERSISTENT_PATCHES = "DETECT_PERSISTENT_PATCHES"
    MIN_PATCH_AREA_M2 = "MIN_PATCH_AREA_M2"
    STUDY_RESPONSIBLE = "STUDY_RESPONSIBLE"
    STUDY_INSTITUTION = "STUDY_INSTITUTION"
    SHOW_INTERACTIVE_REPORT = "SHOW_INTERACTIVE_REPORT"
    GENERATE_CHARTS = "GENERATE_CHARTS"
    AUTO_EXPORT_PDF = "AUTO_EXPORT_PDF"
    EXPORT_XLSX = "EXPORT_XLSX"
    EXPORT_R_SCRIPT = "EXPORT_R_SCRIPT"
    OUTPUT_FOLDER = "OUTPUT_FOLDER"
    OUTPUT_XLSX = "OUTPUT_XLSX"
    OUTPUT_JSON = "OUTPUT_JSON"
    OUTPUT_PDF = "OUTPUT_PDF"
    OUTPUT_DIFF_RASTER = "OUTPUT_DIFF_RASTER"
    OUTPUT_PERSISTENCE_RASTER = "OUTPUT_PERSISTENCE_RASTER"
    OUTPUT_PERSISTENCE_GPKG = "OUTPUT_PERSISTENCE_GPKG"

    def __init__(self):
        super().__init__()
        self._last_results = []
        self._last_charts = []
        self._last_out_dir = ""
        self._last_out_xlsx = ""
        self._last_json_path = ""
        self._last_bundle = None
        self._last_vector_layer = None
        self._last_raster_layer = None
        self._diff_raster_layer = None
        self._diff_raster_info = None
        self._diff_raster_idx_label = ""
        self._diff_raster_span_tag = ""
        self._persistence_raster_info = None
        self._persistence_vector_info = None
        self._last_return_dict = {}
        self._project_vec_snapshot = None
        self._project_ras_snapshot = None
        self._show_report = True
        self._auto_export_pdf = False
        self._deferred_xlsx_payload = None
        self._deferred_r_payload = None

    def initAlgorithm(self, config=None):
        self.addParameter(
            QgsProcessingParameterEnum(
                self.ANALYSIS_MODE,
                "Modo da Série Temporal (Talhões como Padrão ou Experimento)",
                [
                    "0 - Talhoes Comerciais (Padrao - Sem Delineamento)",
                    "1 - Experimento Multi-Datas (Curvas por Tratamento + AACVV)",
                ],
                defaultValue=0,
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterString(
                self.TARGET_INDEX,
                "Índice Analisado (ex.: EXGR, NDVI, OSAVI — Vazio = Automático)",
                "",
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterString(
                self.LAYERS_OR_DIR,
                "1. Camadas Selecionadas (id_ou_uri@DDMMAA separadas por ;) ou Pasta",
                "",
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterString(
                self.ID_COL,
                "2. Coluna Identificadora do Talhão / Unidade (ex.: Talhao, Plot_ID, id)",
                "Talhao",
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterString(
                self.TREAT_COL,
                "3. Coluna de Tratamento (Opcional — apenas Modo Experimental)",
                "",
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterString(
                self.BLOCK_COL,
                "4. Coluna de Bloco (Opcional — apenas Modo Experimental)",
                "",
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterString(
                self.RESPONSE_FIELDS,
                "5. Variáveis Resposta (Vazio = Automático pelo Índice)",
                "",
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterBoolean(
                self.SPATIAL_SUBSAMPLING,
                "Subamostragem Espacial Pareada Intra-Talhão (Rasters)",
                True,
            )
        )
        self.addParameter(
            QgsProcessingParameterBoolean(
                self.GENERATE_DIFF_RASTER,
                "Gerar Mapa Raster de Diferença Temporal (Δ = Final − Inicial)",
                True,
            )
        )
        self.addParameter(
            QgsProcessingParameterBoolean(
                self.DETECT_PERSISTENT_PATCHES,
                "Detectar Manchas Persistentes e Padrões Espaço-Temporais (GeoTIFF + Polígonos)",
                True,
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                self.MIN_PATCH_AREA_M2,
                "Área Mínima de Mancha Crônica para Poligonização (m²)",
                PARAM_NUM_DOUBLE,
                25.0,
                True,
                1.0,
                100000.0,
            )
        )
        self.addParameter(
            QgsProcessingParameterString(
                self.STUDY_RESPONSIBLE,
                "Responsável Técnico (Descrição do Relatório)",
                "",
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterString(
                self.STUDY_INSTITUTION,
                "Instituição de Pesquisa (Descrição do Relatório)",
                "",
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterBoolean(
                self.SHOW_INTERACTIVE_REPORT,
                "6. Abrir Painel de Série Temporal na Tela",
                True,
            )
        )
        self.addParameter(
            QgsProcessingParameterBoolean(
                self.GENERATE_CHARTS,
                "7. Gerar Gráficos Temporais 300 DPI",
                True,
            )
        )
        self.addParameter(
            QgsProcessingParameterBoolean(
                self.AUTO_EXPORT_PDF,
                "8. Gerar PDF Cartográfico (300 DPI) Automaticamente",
                False,
            )
        )
        self.addParameter(
            QgsProcessingParameterBoolean(
                self.EXPORT_XLSX,
                "Exportar Planilha Excel (.xlsx) [Opcional]",
                False,
            )
        )
        self.addParameter(
            QgsProcessingParameterBoolean(
                self.EXPORT_R_SCRIPT,
                "Exportar .CSV e Script .R Longitudinal [Opcional]",
                False,
            )
        )
        self.addParameter(
            QgsProcessingParameterFolderDestination(
                self.OUTPUT_FOLDER,
                "Pasta de Série Temporal",
            )
        )
        self.addParameter(
            QgsProcessingParameterFileDestination(
                self.OUTPUT_XLSX,
                "Exportar Planilha de Série Temporal (.xlsx) [Opcional]",
                fileFilter="Planilha Excel (*.xlsx)",
                optional=True,
                createByDefault=False,
            )
        )

    def prepareAlgorithm(self, parameters, context, feedback):
        """Captura snapshot seguro das camadas vetoriais e rasters do projeto na Main Thread."""
        proj = context.project() if (context is not None and context.project() is not None) else QgsProject.instance()
        proj_layers = list(proj.mapLayers().values()) if proj else []
        self._project_vec_snapshot = [
            l for l in proj_layers if isinstance(l, QgsVectorLayer) and l.isValid()
        ]
        ras_snap = []
        for l in proj_layers:
            if isinstance(l, QgsRasterLayer) and l.isValid():
                try:
                    rp = str(l.dataProvider().dataSourceUri() or "").split("|")[0].strip()
                    ras_snap.append((l.name(), rp))
                except Exception:
                    pass
        self._project_ras_snapshot = ras_snap
        target_idx = self.parameterAsString(parameters, self.TARGET_INDEX, context).strip()
        self._last_raster_layer = _find_matching_raster_in_project(proj, parsed_idx=target_idx)
        _persist_study_responsible(
            self.parameterAsString(parameters, self.STUDY_RESPONSIBLE, context),
            self.parameterAsString(parameters, self.STUDY_INSTITUTION, context),
        )
        return True

    @staticmethod
    def _split_series_tokens(raw_spec):
        """Divide tokens de camadas preservando URIs '|layername=...' e sufixos '@DDMMAA'."""
        tokens = []
        for seg in str(raw_spec or "").split(";"):
            s = seg.strip()
            if not s:
                continue
            if "|layername=" in s.lower():
                tokens.append(s)
            elif "|" in s:
                for sub in s.split("|"):
                    sub_c = sub.strip()
                    if sub_c:
                        tokens.append(sub_c)
            else:
                tokens.append(s)
        return tokens

    @staticmethod
    def _layer_matches_target_index(lyr, target_index):
        t_idx = str(target_index or "").strip().upper()
        if not t_idx or t_idx in ("MULTI", "AUTO", "TODOS"):
            return True
        if t_idx in ("TEMP_C", "TEMP_CELSIUS"):
            t_idx = "TEMPC"
        idxs, _, _ = detect_layer_indices_and_date(lyr)
        if t_idx in [ix.upper() for ix in idxs]:
            return True
        fset = {f.name().upper() for f in lyr.fields()}
        if t_idx == "DANINHAS":
            return ("DAN_PCT" in fset) or ("DAN_CONT" in fset)
        if t_idx == "TEMPC":
            return ("TEMP_C_MED" in fset) or ("TEMPC_MED" in fset)
        return f"{t_idx}_MED" in fset

    def _collect_series_layers(self, raw_spec, id_col, context, target_index=""):
        """Coleta e consolida camadas vetoriais por data DDMMAA, suportando seleção explícita
        por Índice + Camadas (com datas editáveis via @DDMMAA) e pareamento automático de rasters."""
        proj = context.project() if (context is not None and context.project() is not None) else QgsProject.instance()
        if self._project_vec_snapshot is not None:
            vec_layers = list(self._project_vec_snapshot)
        else:
            proj_layers = list(proj.mapLayers().values()) if proj else []
            vec_layers = [l for l in proj_layers if isinstance(l, QgsVectorLayer) and l.isValid()]

        ras_snap = self._project_ras_snapshot
        if ras_snap is None and proj is not None:
            ras_snap = []
            for l in proj.mapLayers().values():
                if isinstance(l, QgsRasterLayer) and l.isValid():
                    try:
                        rp = str(l.dataProvider().dataSourceUri() or "").split("|")[0].strip()
                        ras_snap.append((l.name(), rp))
                    except Exception:
                        pass

        candidates = []
        spec_clean = (raw_spec or "").strip()

        def _append_from_file(fpath, dt_override=""):
            parent_base = os.path.basename(fpath)
            _, parent_dt = parse_layer_index_and_date(parent_base, "")
            for sub_uri, sub_nm in iter_vector_sublayers_from_path(fpath):
                if sub_nm.lower().startswith("focos_daninhas"):
                    continue
                vl_sub = QgsVectorLayer(sub_uri, sub_nm, "ogr")
                if vl_sub.isValid():
                    candidates.append((vl_sub, parent_dt, dt_override))

        if spec_clean and os.path.isdir(spec_clean):
            scan_dirs = [spec_clean]
            vet_sub = os.path.join(spec_clean, "Vetores")
            if os.path.isdir(vet_sub):
                scan_dirs.append(vet_sub)
            seen_files = set()
            for sdir in scan_dirs:
                for fn in sorted(os.listdir(sdir)):
                    if fn.lower().endswith((".gpkg", ".shp", ".geojson")):
                        full_p = os.path.abspath(os.path.join(sdir, fn))
                        if full_p not in seen_files:
                            seen_files.add(full_p)
                            _append_from_file(full_p)
        elif spec_clean:
            tokens = self._split_series_tokens(spec_clean)
            by_id = {l.id(): l for l in vec_layers}
            by_nm = {l.name().lower(): l for l in vec_layers}
            for raw_tok in tokens:
                dt_override = ""
                tok = raw_tok
                m_at = re.search(r"@([0-9/\-]{6,10})$", tok)
                if m_at:
                    dt_override = normalize_img_date_ddmmaa(m_at.group(1))
                    tok = tok[:m_at.start(0)].strip()
                if tok in by_id:
                    candidates.append((by_id[tok], "", dt_override))
                elif tok.lower() in by_nm:
                    candidates.append((by_nm[tok.lower()], "", dt_override))
                elif "|layername=" in tok.lower():
                    f_only = tok.split("|", 1)[0]
                    sub_nm = tok.split("|layername=", 1)[1].split("|")[0].strip()
                    if os.path.exists(f_only):
                        vl_sub = QgsVectorLayer(tok, sub_nm or os.path.splitext(os.path.basename(f_only))[0], "ogr")
                        if vl_sub.isValid():
                            _, parent_dt = parse_layer_index_and_date(os.path.basename(f_only), "")
                            candidates.append((vl_sub, parent_dt, dt_override))
                elif os.path.exists(tok):
                    _append_from_file(tok, dt_override=dt_override)
        else:
            seen_lids = set()
            for l in vec_layers:
                if l.id() in seen_lids or l.name().lower().startswith("focos_daninhas"):
                    continue
                idxs_l, dt_c, has_exp = detect_layer_indices_and_date(l)
                if idxs_l and has_exp and len(dt_c) == 6:
                    seen_lids.add(l.id())
                    candidates.append((l, "", ""))

        # Filtra pelo índice alvo se informado
        t_idx_clean = str(target_index or "").strip().upper()
        if t_idx_clean:
            candidates = [c for c in candidates if self._layer_matches_target_index(c[0], t_idx_clean)]

        if not candidates:
            return []

        # Auto-resolve coluna ID efetiva se id_col padrão não existir nas camadas
        eff_id_col = None if id_col == "__feature_order__" else (str(id_col or "").strip() or None)
        first_fnames = [f.name() for f in candidates[0][0].fields()]
        if eff_id_col and eff_id_col not in first_fnames:
            matched_alt = None
            for cand_id in ("Talhao", "TALHAO", "Nome", "Codigo", "Plot_ID", "id", "ID", "fid"):
                if cand_id in first_fnames:
                    matched_alt = cand_id
                    break
            eff_id_col = matched_alt

        by_date = {}
        numeric_fields_union = []
        seen_num = set()
        index_names_seen = []

        for lyr, fallback_dt, dt_override in candidates:
            idxs_l, dt_det, _ = detect_layer_indices_and_date(lyr, fallback_date=fallback_dt)
            idx_nm_p, dt_c_p = parse_layer_index_and_date(lyr.name(), fallback_dt)
            idx_nm = t_idx_clean if t_idx_clean else (idxs_l[0] if idxs_l else idx_nm_p)
            dt_c = dt_override if dt_override else (dt_det if len(dt_det) == 6 else dt_c_p)
            if idx_nm and idx_nm not in index_names_seen:
                index_names_seen.append(idx_nm)

            flds_all = [f.name() for f in lyr.fields()]
            for f_obj in lyr.fields():
                fn = f_obj.name()
                if f_obj.isNumeric() and fn not in seen_num:
                    seen_num.add(fn)
                    numeric_fields_union.append(fn)

            r_path = find_paired_index_raster_path(
                lyr, idx_nm, dt_c, project=proj, raster_layers_snapshot=ras_snap
            )
            entry = by_date.setdefault(dt_c, {
                "date": dt_c,
                "date_label": format_date_display_pt(dt_c),
                "sort_key": (dt_c[4:6] + dt_c[2:4] + dt_c[0:2]) if len(dt_c) == 6 else dt_c,
                "records_by_uid": {},
                "ordered_uids": [],
                "unit_geoms": {},
                "ref_layer": lyr,
                "raster_path": r_path,
            })
            if not entry.get("raster_path") and r_path:
                entry["raster_path"] = r_path

            crs_wkt = lyr.crs().toWkt() if lyr.crs().isValid() else ""
            for r_i, ft in enumerate(lyr.getFeatures()):
                rec = {fn: ft[fn] for fn in flds_all}
                raw_uid = rec.get(eff_id_col) if (eff_id_col and eff_id_col in rec) else None
                uid = (
                    str(raw_uid).strip()
                    if (raw_uid is not None and str(raw_uid).strip() != "")
                    else f"Talhao_{r_i + 1:02d}"
                )
                if eff_id_col is None or eff_id_col not in rec:
                    rec["__auto_uid__"] = uid
                if uid not in entry["records_by_uid"]:
                    entry["records_by_uid"][uid] = dict(rec)
                    entry["ordered_uids"].append(uid)
                else:
                    existing = entry["records_by_uid"][uid]
                    for k_rec, v_rec in rec.items():
                        if k_rec not in existing or existing[k_rec] is None:
                            existing[k_rec] = v_rec
                if uid not in entry["unit_geoms"] and ft.hasGeometry() and not ft.geometry().isEmpty():
                    try:
                        entry["unit_geoms"][uid] = {
                            "wkb": bytes(ft.geometry().asWkb()),
                            "crs_wkt": crs_wkt,
                        }
                    except Exception:
                        pass

        eff_index_label = t_idx_clean if t_idx_clean else (index_names_seen[0] if len(index_names_seen) == 1 else "MULTI")
        parsed_items = []
        for dt_c, entry in by_date.items():
            recs = [entry["records_by_uid"][u] for u in entry["ordered_uids"]]
            parsed_items.append({
                "index_name": eff_index_label,
                "date": dt_c,
                "date_label": entry["date_label"],
                "sort_key": entry["sort_key"],
                "records": recs,
                "numeric_fields": list(numeric_fields_union),
                "ref_layer": entry.get("ref_layer"),
                "raster_path": entry.get("raster_path", ""),
                "unit_geoms": entry.get("unit_geoms", {}),
                "resolved_id_col": eff_id_col or "__auto_uid__",
            })

        parsed_items.sort(key=lambda it: it["sort_key"])
        return parsed_items

    @staticmethod
    def _write_r_ts(payload):
        write_safe_r_csv(payload["r_csv"], payload["unit_headers"], payload["unit_rows"], exclude_cols=())
        r_lines = [
            f"# GEMAP SR1 v{PLUGIN_VERSION} - Série Temporal",
            f'setwd("{r_escape_string(payload["rel_dir"])}")',
            f'ts_df <- read.csv("{r_escape_string(payload["r_csv_name"])}", sep=";", dec=".", stringsAsFactors=TRUE, check.names=FALSE)',
            "summary(ts_df)",
        ]
        with open(payload["r_scr"], "w", encoding="utf-8") as fr:
            fr.write("\n".join(r_lines) + "\n")
        return payload["r_scr"]

    def processAlgorithm(self, parameters, context, feedback):
        _check_canceled(feedback)
        _set_progress(feedback, 5)

        raw_spec = self.parameterAsString(parameters, self.LAYERS_OR_DIR, context)
        target_index = self.parameterAsString(parameters, self.TARGET_INDEX, context).strip().upper()
        explicit_mode = self.ANALYSIS_MODE in parameters and parameters.get(self.ANALYSIS_MODE) is not None
        ts_analysis_mode = self.parameterAsEnum(parameters, self.ANALYSIS_MODE, context) if explicit_mode else None
        id_col_raw = self.parameterAsString(parameters, self.ID_COL, context).strip()
        treat_col = self.parameterAsString(parameters, self.TREAT_COL, context).strip() or None
        block_col = self.parameterAsString(parameters, self.BLOCK_COL, context).strip() or None
        resp_str = self.parameterAsString(parameters, self.RESPONSE_FIELDS, context)
        use_spatial_sub = self.parameterAsBool(parameters, self.SPATIAL_SUBSAMPLING, context)
        gen_diff_raster = self.parameterAsBool(parameters, self.GENERATE_DIFF_RASTER, context)
        detect_patches = self.parameterAsBool(parameters, self.DETECT_PERSISTENT_PATCHES, context)
        min_patch_m2 = self.parameterAsDouble(parameters, self.MIN_PATCH_AREA_M2, context)
        study_resp = self.parameterAsString(parameters, self.STUDY_RESPONSIBLE, context).strip()
        study_inst = self.parameterAsString(parameters, self.STUDY_INSTITUTION, context).strip()
        self._show_report = self.parameterAsBool(parameters, self.SHOW_INTERACTIVE_REPORT, context)
        gen_charts = self.parameterAsBool(parameters, self.GENERATE_CHARTS, context)
        self._auto_export_pdf = self.parameterAsBool(parameters, self.AUTO_EXPORT_PDF, context)
        export_xlsx = self.parameterAsBool(parameters, self.EXPORT_XLSX, context)
        exp_r = self.parameterAsBool(parameters, self.EXPORT_R_SCRIPT, context)

        out_dir = self.parameterAsString(parameters, self.OUTPUT_FOLDER, context)
        rel_dir = prepare_reports_dir(out_dir)
        user_out_xlsx = self.parameterAsFileOutput(parameters, self.OUTPUT_XLSX, context)

        series_items = self._collect_series_layers(raw_spec, id_col_raw or "Talhao", context, target_index=target_index)
        if len(series_items) < 2:
            raise QgsProcessingException(
                "Selecione ao menos 2 camadas de datas distintas do mesmo Índice (ex.: EXGR_261026 e EXGR_101126). "
                "Dica: se duas camadas estiverem com a mesma data no nome, edite a coluna 'Data (DD/MM/AAAA)' na tabela."
            )

        id_col = series_items[0].get("resolved_id_col") or id_col_raw or "Plot_ID"
        self._last_vector_layer = series_items[-1].get("ref_layer")
        idx_label = sanitize_filename_token(target_index or series_items[0]["index_name"], "INDICE")
        dt_ini = sanitize_filename_token(series_items[0]["date"], "D1")
        dt_fim = sanitize_filename_token(series_items[-1]["date"], "D2")
        span_tag = f"{dt_ini}_a_{dt_fim}"

        default_xlsx_path = os.path.join(rel_dir, f"Relatorio_Serie_Temporal_{idx_label}_{span_tag}.xlsx")
        if user_out_xlsx:
            out_xlsx = user_out_xlsx
            should_write_xlsx = True
        elif export_xlsx:
            out_xlsx = default_xlsx_path
            should_write_xlsx = True
        else:
            out_xlsx = ""
            should_write_xlsx = False

        # Modo Talhões (0) é o padrão e bloqueia ANOVA experimental; Modo Experimental (1) ou chamada legada com TREAT_COL ativa AACVV ANOVA
        sample_recs = [r for it in series_items for r in it.get("records", [])]
        eff_treat_col = None
        eff_block_col = None
        ts_design_mode = 0

        allow_experimental = (ts_analysis_mode == 1) or (ts_analysis_mode is None and bool(treat_col))
        if allow_experimental:
            cand_t = treat_col or "Tratamento"
            non_empty_t = {
                str(r.get(cand_t)).strip()
                for r in sample_recs
                if cand_t in r and r.get(cand_t) is not None and str(r.get(cand_t)).strip() != ""
            }
            if len(non_empty_t) >= 2:
                eff_treat_col = cand_t
            if block_col:
                non_empty_b = {
                    str(r.get(block_col)).strip()
                    for r in sample_recs
                    if block_col in r and r.get(block_col) is not None and str(r.get(block_col)).strip() != ""
                }
                if len(non_empty_b) >= 2:
                    eff_block_col = block_col
                    ts_design_mode = 1

        common_num_flds = list(series_items[0]["numeric_fields"])
        excl = set(STRUCTURAL_NON_RESPONSE_FIELDS) | {id_col, id_col_raw or "", eff_treat_col or "", eff_block_col or "", "id", "ID"}
        num_cands = [fn for fn in common_num_flds if fn not in excl]

        if resp_str.strip():
            target_vars = [s.strip() for s in resp_str.split(",") if s.strip() in common_num_flds]
        else:
            if target_index:
                t_up = target_index.upper()
                if t_up == "DANINHAS":
                    target_vars = [fn for fn in num_cands if fn in ("Dan_Pct", "Dan_Cont")]
                elif t_up in ("TEMPC", "TEMP_C"):
                    target_vars = [fn for fn in num_cands if fn.upper() in ("TEMP_C_MED", "TEMPC_MED")]
                else:
                    target_vars = [fn for fn in num_cands if fn.upper() == f"{t_up}_MED"]
                    if not target_vars:
                        target_vars = [fn for fn in num_cands if fn.upper().startswith(f"{t_up}_")]
            else:
                target_vars = []

            if not target_vars:
                target_vars = [
                    fn for fn in num_cands
                    if fn.endswith("_Med") or fn.endswith("_P90") or fn.endswith("_IUD")
                    or fn in ("FCV_Pct", "Solo_Sup_Pct", "Dan_Cont", "Dan_Pct")
                ]
            if not target_vars:
                target_vars = num_cands

        if not target_vars:
            raise QgsProcessingException("Nenhuma variável numérica encontrada nas camadas da série temporal.")

        # 1. Subamostragem Espacial Pareada Intra-Talhão nos Rasters (quando pareados)
        spatial_grid_info = None
        if use_spatial_sub:
            n_with_ras = sum(1 for it in series_items if it.get("raster_path") and os.path.isfile(it["raster_path"]))
            if n_with_ras >= 2:
                try:
                    feedback.pushInfo(f"Extraindo malha espacial pareada intra-talhão em {n_with_ras} raster(s)...")
                    spatial_grid_info = extract_paired_spatial_grid_series(
                        series_items, index_name=idx_label, id_col=id_col, target_cells=36
                    )
                except Exception as e_sp:
                    feedback.pushWarning(f"Malha espacial intra-talhão indisponível (usando fallback vetorial): {e_sp}")
                    spatial_grid_info = None

        # 2. Mapa Raster de Diferença Temporal (Δ = Data Final − Data Inicial)
        self._diff_raster_info = None
        self._diff_raster_layer = None
        self._diff_raster_idx_label = idx_label
        self._diff_raster_span_tag = span_tag
        self._persistence_raster_info = None
        self._persistence_vector_info = None
        diff_summary = None
        base_parent = os.path.dirname(rel_dir) if os.path.basename(os.path.normpath(rel_dir)).lower() == "relatorios" else rel_dir
        diff_dir = os.path.join(base_parent, "Rasters") if base_parent != rel_dir else rel_dir
        vet_ts_dir = os.path.join(base_parent, "Vetores") if base_parent != rel_dir else rel_dir
        r_first = series_items[0].get("raster_path", "")
        r_last = series_items[-1].get("raster_path", "")
        if gen_diff_raster and r_first and r_last and os.path.isfile(r_first) and os.path.isfile(r_last):
            try:
                os.makedirs(diff_dir, exist_ok=True)
                diff_tif_path = os.path.join(diff_dir, f"Delta_{idx_label}_{span_tag}.tif")
                diff_summary = build_temporal_difference_raster(
                    r_first, r_last, diff_tif_path, ref_vlayer=self._last_vector_layer
                )
                if diff_summary:
                    self._diff_raster_info = diff_summary
                    feedback.pushInfo(
                        f"Mapa Δ {idx_label} gerado: Ganho={diff_summary['pct_gain']:.1f}%, "
                        f"Estável={diff_summary['pct_stable']:.1f}%, Queda={diff_summary['pct_loss']:.1f}%."
                    )
            except Exception as e_df:
                feedback.pushWarning(f"Não foi possível gerar mapa de diferença temporal Δ {idx_label}: {e_df}")

        # 3. Detecção de Manchas Persistentes e Padrões Espaço-Temporais (GeoTIFF + Polígonos Crônicos)
        persistence_summary_clean = None
        paired_ts_items = [it for it in series_items if it.get("raster_path") and os.path.isfile(it["raster_path"])]
        if detect_patches and len(paired_ts_items) >= 2:
            try:
                feedback.pushInfo(f"Analisando manchas persistentes espaço-temporais em {len(paired_ts_items)} data(s)...")
                cube_res = build_multidate_raster_cube(
                    [it["raster_path"] for it in paired_ts_items],
                    ref_vlayer=self._last_vector_layer,
                    max_side=1536,
                    id_col=id_col,
                )
                if cube_res is not None:
                    dates_ord = [_ddmmaa_to_ordinal(it["date"]) for it in paired_ts_items]
                    pers_raw = classify_spatiotemporal_patterns(
                        cube_res["cube"],
                        dates_ordinal=dates_ord,
                        talhao_mask_dict=cube_res.get("talhao_masks"),
                        pixel_area_m2=cube_res.get("pixel_area_m2", 1.0),
                    )
                    if pers_raw is not None and pers_raw.get("class_map") is not None:
                        if cube_res.get("n_dates", 0) >= 3 and pers_raw.get("z_cube") is not None:
                            traj_raw = cluster_temporal_trajectories(pers_raw["z_cube"], cube_res.get("all_valid_mask"))
                            if traj_raw is not None:
                                pers_raw["trajectories"] = strip_ml_arrays_for_json(traj_raw)

                        os.makedirs(diff_dir, exist_ok=True)
                        pers_name = f"Manchas_Persistentes_{idx_label}_{span_tag}"
                        pers_tif_cand = os.path.join(diff_dir, f"{pers_name}.tif")
                        pers_tif, pers_qml = save_categorical_pattern_geotiff(
                            pers_tif_cand,
                            pers_raw["class_map"],
                            cube_res["geotransform"],
                            cube_res["projection"],
                            SPATIOTEMPORAL_PALETTE,
                        )
                        self._persistence_raster_info = {
                            "tif_path": pers_tif,
                            "qml_path": pers_qml,
                            "name": pers_name,
                        }

                        os.makedirs(vet_ts_dir, exist_ok=True)
                        pers_gpkg_cand = resolve_unlocked_gpkg_path(
                            vet_ts_dir, f"GEMAP_Manchas_{span_tag}.gpkg", context.project()
                        )
                        pers_vec_layer = f"Manchas_Cronicas_{idx_label}_{span_tag}"
                        poly_p = polygonize_pattern_zones(
                            pers_raw["class_map"],
                            cube_res["geotransform"],
                            cube_res["projection"],
                            pers_gpkg_cand,
                            pers_vec_layer,
                            SPATIOTEMPORAL_LABELS,
                            min_area_m2=float(min_patch_m2 if min_patch_m2 > 0 else 25.0),
                            talhao_vlayer=self._last_vector_layer,
                            keep_classes=[1, 2],
                            append_to_gpkg=True,
                            z_mean_map=pers_raw.get("z_mean_map"),
                            slope_map=pers_raw.get("slope_abs_map"),
                            id_col=id_col,
                        )
                        if poly_p.get("n_polygons", 0) > 0 and poly_p.get("gpkg_path"):
                            self._persistence_vector_info = {
                                "gpkg_path": poly_p["gpkg_path"],
                                "layer_name": pers_vec_layer,
                                "uri": f"{poly_p['gpkg_path']}|layername={pers_vec_layer}",
                                "n_polygons": poly_p["n_polygons"],
                                "total_area_ha": poly_p["total_area_ha"],
                            }

                        persistence_summary_clean = strip_ml_arrays_for_json(pers_raw)
                        persistence_summary_clean["index_name"] = idx_label
                        persistence_summary_clean["tif_path"] = pers_tif
                        persistence_summary_clean["qml_path"] = pers_qml
                        if self._persistence_vector_info:
                            persistence_summary_clean["gpkg_path"] = self._persistence_vector_info["gpkg_path"]
                            persistence_summary_clean["gpkg_layer_name"] = pers_vec_layer
                            persistence_summary_clean["n_chronic_polygons"] = self._persistence_vector_info["n_polygons"]
                            persistence_summary_clean["chronic_polygons_ha"] = self._persistence_vector_info["total_area_ha"]
                        gs_p = persistence_summary_clean.get("global_summary") or {}
                        feedback.pushInfo(
                            f"Manchas Persistentes ({idx_label}): Crônica={gs_p.get('pct_cronica', 0.0):.1f}% "
                            f"({gs_p.get('area_cronica_ha', 0.0):.2f} ha) | Queda={gs_p.get('pct_queda', 0.0):.1f}% | "
                            f"Alto Persistente={gs_p.get('pct_alto_persistente', 0.0):.1f}%."
                        )
            except Exception as e_pers:
                feedback.pushWarning(f"Detecção de manchas persistentes indisponível: {e_pers}")
                persistence_summary_clean = None

        results_obj = []
        sheets_out = []
        chart_items = []

        evo_headers = ["Variavel", "Data_DDMMAA", "Data", "Dias", "N", "Media", "Mediana", "DP", "P10", "P90", "Zonas_B_M_A", "Grupo_Temporal"]
        evo_rows = []
        step_headers = ["Variavel", "Intervalo_Datas", "Dias", "N_Pares", "Dif_Media", "Taxa_Diaria", "r_Espacial", "t_Pareado", "p_t", "Wilcoxon_W", "p_Wilcoxon"]
        step_rows = []
        unit_headers = ["Variavel", "Unidade_ID", "Tratamento", "Bloco", "Valor_Inicial", "Valor_Final", "Pico", "Data_Pico", "Delta_Abs", "Delta_Pct", "Taxa_Diaria", "AACVV", "p_Intra_Talhao"]
        unit_rows = []

        total_v = max(1, len(target_vars))
        for v_i, tv in enumerate(target_vars):
            _check_canceled(feedback)
            _set_progress(feedback, 20 + int((v_i / float(total_v)) * 70))
            safe_tv = sanitize_filename_token(tv, "var")
            res_ts = run_time_series_analysis(
                series_items,
                tv,
                id_col=id_col,
                treat_col=eff_treat_col,
                block_col=eff_block_col,
                design_mode=ts_design_mode,
                spatial_grid_info=spatial_grid_info,
                diff_raster_summary=diff_summary,
                persistence_summary=(persistence_summary_clean if v_i == 0 else None),
            )
            if not res_ts:
                continue
            results_obj.append(res_ts)
            d_letters = res_ts.get("date_letters", {})

            for ds_it in res_ts["date_summary"]:
                z_txt = (
                    f"{ds_it['pct_baixo']:.1f}/{ds_it['pct_medio']:.1f}/{ds_it['pct_alto']:.1f}"
                    if (ds_it.get("pct_baixo") is not None and ds_it.get("pct_medio") is not None and ds_it.get("pct_alto") is not None)
                    else "-"
                )
                evo_rows.append([
                    tv, ds_it["date_code"], ds_it["date_label"], int(round(ds_it.get("days_elapsed", 0.0))), ds_it["n"],
                    round(ds_it["mean"], 4) if math.isfinite(ds_it["mean"]) else None,
                    round(ds_it["median"], 4) if math.isfinite(ds_it["median"]) else None,
                    round(ds_it["sd"], 4),
                    round(ds_it["p10"], 4) if (ds_it.get("p10") is not None and math.isfinite(ds_it["p10"])) else None,
                    round(ds_it["p90"], 4) if (ds_it.get("p90") is not None and math.isfinite(ds_it["p90"])) else None,
                    z_txt,
                    d_letters.get(ds_it["date_label"], "-"),
                ])

            for sc_it in res_ts["step_comparisons"]:
                rp = sc_it.get("r_pearson")
                step_rows.append([
                    tv, sc_it["pair"], int(round(sc_it.get("days_gap", 0.0))), sc_it["n_pairs"],
                    round(sc_it["diff_mean"], 4), round(sc_it["daily_rate"], 5),
                    round(rp, 4) if (rp is not None and math.isfinite(rp)) else None,
                    round(sc_it["t_stat"], 4), round(sc_it["p_t"], 5),
                    round(sc_it["w_stat"], 2), round(sc_it["p_w"], 5),
                ])

            for um_it in res_ts["unit_metrics"]:
                pi = um_it.get("p_intra")
                unit_rows.append([
                    tv, um_it["unit_id"], um_it.get("treat"), um_it.get("block"),
                    round(um_it["first_val"], 4), round(um_it["last_val"], 4),
                    round(um_it["peak_val"], 4), um_it["peak_date"],
                    round(um_it["delta_abs"], 4), round(um_it["delta_pct"], 2),
                    round(um_it["daily_rate"], 5), round(um_it["aacvv"], 4),
                    round(pi, 5) if (pi is not None and math.isfinite(pi)) else None,
                ])

            if gen_charts and HAS_MPL_ENGINE:
                c_path = os.path.join(rel_dir, f"Grafico_Serie_Temporal_{safe_tv}_{span_tag}.png")
                c_meta = render_time_series_chart(res_ts, c_path)
                if c_meta:
                    chart_items.append(c_meta)
                if v_i == 0 and persistence_summary_clean is not None:
                    p_chart_path = os.path.join(rel_dir, f"Grafico_Manchas_Persistentes_{idx_label}_{span_tag}.png")
                    p_chart_meta = render_spatiotemporal_patterns_chart(res_ts, p_chart_path)
                    if p_chart_meta:
                        chart_items.append(p_chart_meta)

        if evo_rows:
            sheets_out.append(("Evolucao_Por_Data", evo_headers, evo_rows))
        if step_rows:
            sheets_out.append(("Comparacoes_Entre_Datas", step_headers, step_rows))
        if unit_rows:
            sheets_out.append(("Metricas_Longitudinais_AACVV", unit_headers, unit_rows))
        if persistence_summary_clean is not None:
            pers_headers = [
                "Talhao_Escopo", "Area_Total_ha", "Pct_Cronica", "Area_Cronica_ha",
                "Pct_Queda", "Pct_Instavel", "Pct_Estavel", "Pct_Ganho",
                "Pct_Alto_Persistente", "Z_Medio", "Slope_Dia",
            ]
            pers_rows = []
            by_u_p = persistence_summary_clean.get("by_unit") or {}
            if by_u_p:
                for u_nm, u_st in by_u_p.items():
                    pers_rows.append([
                        u_nm, u_st.get("total_area_ha"), u_st.get("pct_cronica"), u_st.get("area_cronica_ha"),
                        u_st.get("pct_queda"), u_st.get("pct_instavel"), u_st.get("pct_estavel"),
                        u_st.get("pct_ganho"), u_st.get("pct_alto_persistente"),
                        u_st.get("mean_z"), u_st.get("mean_slope_day"),
                    ])
            gs_p = persistence_summary_clean.get("global_summary") or {}
            if gs_p:
                pers_rows.append([
                    "GERAL", gs_p.get("total_area_ha"), gs_p.get("pct_cronica"), gs_p.get("area_cronica_ha"),
                    gs_p.get("pct_queda"), gs_p.get("pct_instavel"), gs_p.get("pct_estavel"),
                    gs_p.get("pct_ganho"), gs_p.get("pct_alto_persistente"),
                    gs_p.get("mean_z"), gs_p.get("mean_slope_day"),
                ])
            if pers_rows:
                sheets_out.append(("Manchas_Persistentes", pers_headers, pers_rows))

        r_csv_name = f"Dados_R_Serie_Temporal_{idx_label}_{span_tag}.csv"
        r_csv = os.path.join(rel_dir, r_csv_name)
        r_scr = os.path.join(rel_dir, f"Analise_R_Serie_Temporal_{idx_label}_{span_tag}.R")
        self._deferred_r_payload = {
            "r_csv_name": r_csv_name,
            "r_csv": r_csv,
            "r_scr": r_scr,
            "rel_dir": rel_dir,
            "unit_headers": unit_headers,
            "unit_rows": unit_rows,
        }
        written_r_path = self._write_r_ts(self._deferred_r_payload) if exp_r else ""

        self._deferred_xlsx_payload = {"path": (out_xlsx or default_xlsx_path), "sheets": sheets_out}
        if should_write_xlsx and out_xlsx:
            write_multi_sheet_xlsx(out_xlsx, sheets_out)

        json_path = os.path.join(rel_dir, f"Relatorio_Serie_Temporal_{idx_label}_{span_tag}.json")
        opt_out = {}
        if should_write_xlsx and out_xlsx and os.path.exists(out_xlsx):
            opt_out["xlsx"] = out_xlsx
        if written_r_path and os.path.exists(written_r_path):
            opt_out["r_script"] = written_r_path
            opt_out["r_csv"] = r_csv
        if diff_summary and diff_summary.get("tif_path") and os.path.exists(diff_summary["tif_path"]):
            opt_out["diff_raster"] = diff_summary["tif_path"]
        if self._persistence_raster_info and os.path.isfile(self._persistence_raster_info["tif_path"]):
            opt_out["persistence_raster"] = self._persistence_raster_info["tif_path"]
        if self._persistence_vector_info and os.path.isfile(self._persistence_vector_info["gpkg_path"]):
            opt_out["persistence_gpkg"] = self._persistence_vector_info["gpkg_path"]

        sp_ctx = _build_spatial_context(self._last_vector_layer, self._last_raster_layer)
        if diff_summary and diff_summary.get("tif_path"):
            sp_ctx["diff_raster_path"] = diff_summary["tif_path"]
            sp_ctx["raster_name"] = os.path.splitext(os.path.basename(diff_summary["tif_path"]))[0]
        if self._persistence_raster_info and self._persistence_raster_info.get("tif_path"):
            sp_ctx["persistence_raster_path"] = self._persistence_raster_info["tif_path"]

        rs_meta, qa_meta = resolve_raster_source_and_qa(
            series_items=series_items,
            index_name=idx_label,
            out_dir=out_dir,
        )
        src_paths_3d = [raw_spec] if raw_spec else []
        for it_s in series_items:
            rp_s = str(it_s.get("raster_path") or "").strip()
            if rp_s and rp_s not in src_paths_3d:
                src_paths_3d.append(rp_s)

        bundle = create_report_bundle(
            scope="SERIE_TEMPORAL",
            index_name=idx_label,
            date_tag=span_tag,
            results=results_obj,
            study_metadata=_build_study_meta_override(study_resp, study_inst),
            chart_items=chart_items,
            spatial_context=sp_ctx,
            qa_summary=qa_meta,
            raster_source=rs_meta,
            processing_params={
                "analysis_mode": ("EXPERIMENTAL" if eff_treat_col else "TALHOES"),
                "target_index": idx_label,
                "id_col": id_col,
                "treat_col": eff_treat_col,
                "block_col": eff_block_col,
                "aacvv_design_mode": ("DBC" if ts_design_mode == 1 else "DIC"),
                "dates": [it["date"] for it in series_items],
                "variables": target_vars,
                "spatial_subsampling": bool(use_spatial_sub and spatial_grid_info is not None),
                "diff_raster_generated": bool(diff_summary is not None),
                "detect_persistent_patches": bool(detect_patches and persistence_summary_clean is not None),
                "min_patch_area_m2": float(min_patch_m2),
            },
            source_paths=src_paths_3d,
            optional_outputs=opt_out,
        )
        save_report_bundle_json(bundle, json_path)

        self._last_results = results_obj
        self._last_charts = chart_items
        self._last_out_dir = rel_dir
        self._last_out_xlsx = out_xlsx if (should_write_xlsx and out_xlsx) else ""
        self._last_json_path = json_path
        self._last_bundle = bundle
        _set_progress(feedback, 100)

        ret = {self.OUTPUT_FOLDER: rel_dir, self.OUTPUT_JSON: json_path}
        if self._last_out_xlsx:
            ret[self.OUTPUT_XLSX] = self._last_out_xlsx
        if diff_summary and diff_summary.get("tif_path"):
            ret[self.OUTPUT_DIFF_RASTER] = diff_summary["tif_path"]
        if self._persistence_raster_info and os.path.isfile(self._persistence_raster_info["tif_path"]):
            ret[self.OUTPUT_PERSISTENCE_RASTER] = self._persistence_raster_info["tif_path"]
        if self._persistence_vector_info and os.path.isfile(self._persistence_vector_info["gpkg_path"]):
            ret[self.OUTPUT_PERSISTENCE_GPKG] = self._persistence_vector_info["gpkg_path"]
        self._last_return_dict = dict(ret)
        return ret

    def postProcessAlgorithm(self, context, feedback):
        proj = context.project() if context is not None else QgsProject.instance()
        plugin_dir = os.path.dirname(os.path.dirname(__file__))

        # Garante estilo transparente com contorno nítido nos talhões/parcelas sobre o mapa Δ Índice
        if self._last_vector_layer is not None and self._last_vector_layer.isValid():
            _ensure_transparent_vector_over_raster(
                self._last_vector_layer,
                metric_name=self._diff_raster_idx_label or None,
            )

        ts_grp_name = f"GEMAP SR1 — Série Temporal ({self._diff_raster_idx_label or 'Índice'})"

        # Carrega e estiliza o raster Δ Índice na Main Thread dentro do projeto QGIS (sem duplicação)
        if self._diff_raster_info and self._diff_raster_info.get("tif_path") and os.path.isfile(self._diff_raster_info["tif_path"]):
            try:
                dtif = self._diff_raster_info["tif_path"]
                dname = f"Delta_{self._diff_raster_idx_label}_{self._diff_raster_span_tag}"
                qml_p = os.path.splitext(dtif)[0] + ".qml"
                inv_flag = self._diff_raster_idx_label.upper() in ("CWSI", "TEMPC", "TEMP_C", "DANINHAS")
                rl_diff = load_or_update_raster_in_group(
                    dtif,
                    dname,
                    ts_grp_name,
                    subgroup_name="Mapas Raster",
                    qml_path=qml_p,
                    project=proj,
                    vmin=self._diff_raster_info["vmin"],
                    vmax=self._diff_raster_info["vmax"],
                    invert=inv_flag,
                    visible=True,
                )
                if rl_diff is None:
                    rl_diff = QgsRasterLayer(dtif, dname)
                    if rl_diff.isValid():
                        apply_raster_qml_style(
                            rl_diff,
                            self._diff_raster_info["vmin"],
                            self._diff_raster_info["vmax"],
                            invert=inv_flag,
                            trigger_repaint=False,
                        )
                        try:
                            rl_diff.saveNamedStyle(qml_p)
                        except Exception:
                            pass
                if rl_diff is not None and rl_diff.isValid():
                    self._diff_raster_layer = rl_diff
                    self._last_raster_layer = rl_diff
            except Exception as e_rl:
                feedback.pushWarning(f"Aviso ao carregar/estilizar raster de diferença temporal: {e_rl}")

        # Carrega mapa raster de Manchas Persistentes e polígonos crônicos no grupo da série temporal
        if self._persistence_raster_info and os.path.isfile(self._persistence_raster_info.get("tif_path", "")):
            try:
                load_or_update_raster_in_group(
                    self._persistence_raster_info["tif_path"],
                    self._persistence_raster_info["name"],
                    ts_grp_name,
                    subgroup_name="Mapas Raster",
                    qml_path=self._persistence_raster_info.get("qml_path", ""),
                    project=proj,
                    visible=False,
                )
            except Exception as e_pr:
                feedback.pushWarning(f"Aviso ao carregar raster de manchas persistentes: {e_pr}")
        if self._persistence_vector_info and self._persistence_vector_info.get("uri"):
            try:
                _load_or_update_vector_in_group(
                    self._persistence_vector_info["uri"],
                    self._persistence_vector_info["layer_name"],
                    ts_grp_name,
                    subgroup_name="Vetores (Manchas Crônicas)",
                    project=proj,
                    visible=False,
                )
            except Exception as e_pv:
                feedback.pushWarning(f"Aviso ao carregar polígonos de manchas crônicas: {e_pv}")

        pdf_out = ""
        if self._auto_export_pdf and self._last_bundle and self._last_json_path:
            try:
                pdf_target = os.path.splitext(self._last_json_path)[0] + ".pdf"
                export_bundle_to_cartographic_pdf(
                    self._last_bundle,
                    pdf_target,
                    project=proj,
                    vector_layer=self._last_vector_layer,
                    raster_layer=self._last_raster_layer,
                    include_charts=True,
                    plugin_dir=plugin_dir,
                    dpi=300,
                )
                pdf_out = pdf_target
                self._last_return_dict[self.OUTPUT_PDF] = pdf_out
            except Exception as e_pdf:
                feedback.pushWarning(f"Erro ao gerar PDF Cartográfico de série temporal: {e_pdf}")

        if self._show_report and self._last_results:
            try:
                from ..gui.field_report_dialog import RelatorioTalhoesDialog

                xlsx_payload = self._deferred_xlsx_payload
                r_payload = self._deferred_r_payload

                def _on_export_xlsx():
                    if not xlsx_payload:
                        return ""
                    write_multi_sheet_xlsx(xlsx_payload["path"], xlsx_payload["sheets"])
                    return xlsx_payload["path"]

                def _on_export_r():
                    if not r_payload:
                        return ""
                    return self._write_r_ts(r_payload)

                dlg = RelatorioTalhoesDialog(
                    2,
                    self._last_results,
                    self._last_charts,
                    self._last_out_dir,
                    self._last_out_xlsx,
                    plugin_dir,
                    report_bundle=self._last_bundle,
                    json_path=self._last_json_path,
                    vector_layer=self._last_vector_layer,
                    raster_layer=self._last_raster_layer,
                    iface=_get_qgis_iface(),
                    on_export_xlsx=_on_export_xlsx,
                    on_export_r=_on_export_r,
                )
                _ACTIVE_REPORT_DIALOGS.append(dlg)
                dlg.finished.connect(
                    lambda _res, d=dlg: _ACTIVE_REPORT_DIALOGS.remove(d)
                    if d in _ACTIVE_REPORT_DIALOGS
                    else None
                )
                dlg.show()
                dlg.raise_()
                dlg.activateWindow()
            except Exception as e_ui:
                feedback.pushWarning(f"Erro ao abrir painel de série temporal: {e_ui}")

        self._project_vec_snapshot = None
        self._project_ras_snapshot = None
        if pdf_out or self._diff_raster_info or self._persistence_raster_info:
            return dict(self._last_return_dict)
        return super().postProcessAlgorithm(context, feedback)

    def name(self):
        return "time_series_pipeline"

    def displayName(self):
        return "03D. Analise de Series Temporais (Multi-Datas)"

    def group(self):
        return "GEMAP SR1 - Fenotipagem e Estatistica"

    def groupId(self):
        return "gemap_sr1_group"

    def createInstance(self):
        return GemapTimeSeriesAnalysisAlgorithm()
