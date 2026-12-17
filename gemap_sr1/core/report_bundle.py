# -*- coding: utf-8 -*-
"""Manifesto canônico JSON (ReportBundle Schema 1.0) e persistência de metadados do estudo."""
import datetime as _dt
import hashlib
import json
import math
import os
import platform
import numpy as np

from .input_inspector import (
    SENSOR_PRESET_LABELS_PT,
    build_qa_summary_dict,
    inspect_inputs,
)
from .qt_compat import load_project_setting, save_project_setting
from .raster_ops import (
    format_date_display_pt,
    normalize_img_date_ddmmaa,
    parse_layer_index_and_date,
)
from .version import INSTITUTION_FULL, INSTITUTION_SHORT, PLUGIN_NAME, PLUGIN_VERSION, ZENODO_DOI, ZENODO_URL

try:
    from qgis.core import Qgis
    _QGIS_VER = Qgis.QGIS_VERSION
except Exception:
    _QGIS_VER = "N/D"

try:
    from osgeo import gdal
    _GDAL_VER = gdal.__version__
except Exception:
    _GDAL_VER = "N/D"

try:
    import scipy
    _SCIPY_VER = scipy.__version__
except Exception:
    _SCIPY_VER = "N/D"


STUDY_META_DEFAULTS = {
    "projeto": "",
    "local": "",
    "terreno": "",
    "cultivo": "",
    "responsavel": "",
    "instituicao": INSTITUTION_SHORT,
    "pesquisa": "",
}


def load_persisted_study_metadata():
    """Carrega metadados descritivos salvos no projeto QGIS (.qgz) com fallback global."""
    saved = load_project_setting("study_metadata", default={}, scope="gemap_sr1")
    out = dict(STUDY_META_DEFAULTS)
    has_saved_inst = False
    if isinstance(saved, dict):
        for k in out:
            if k in saved and saved[k] is not None:
                out[k] = str(saved[k])
                if k == "instituicao":
                    has_saved_inst = True
    if out.get("responsavel", "").strip() == INSTITUTION_FULL:
        out["responsavel"] = ""
    elif "\n" in out.get("responsavel", ""):
        parts = [ln.strip() for ln in out["responsavel"].splitlines() if ln.strip()]
        if parts:
            out["responsavel"] = parts[0]
            if (not has_saved_inst or not out.get("instituicao", "").strip()) and len(parts) > 1:
                out["instituicao"] = " — ".join(parts[1:])
    if not has_saved_inst:
        out["instituicao"] = INSTITUTION_SHORT
    return out


def save_persisted_study_metadata(meta_dict):
    """Salva metadados descritivos do estudo no projeto QGIS (.qgz) e em QSettings."""
    src = meta_dict or {}
    clean = {}
    for k, default_v in STUDY_META_DEFAULTS.items():
        if k in src and src[k] is not None:
            clean[k] = str(src[k]).strip()
        else:
            clean[k] = str(default_v).strip()
    save_project_setting("study_metadata", clean, scope="gemap_sr1")
    return clean


def sanitize_for_json(obj):
    """Converte recursivamente arrays NumPy, NaN/Inf e tipos não-serializáveis para JSON estrito."""
    if obj is None or isinstance(obj, (bool, str)):
        return obj
    if isinstance(obj, (int, np.integer)):
        return int(obj)
    if isinstance(obj, (float, np.floating)):
        fv = float(obj)
        return fv if math.isfinite(fv) else None
    if isinstance(obj, np.ndarray):
        return [sanitize_for_json(v) for v in obj.tolist()]
    if isinstance(obj, dict):
        return {str(k): sanitize_for_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [sanitize_for_json(v) for v in obj]
    return str(obj)


def compute_provenance_sha256(source_paths=None, extra_info=None):
    """Calcula hash SHA-256 de auditoria combinando metadados das fontes de entrada e parâmetros."""
    h = hashlib.sha256()
    for p in (source_paths or []):
        ps = str(p or "").strip()
        if not ps:
            continue
        h.update(ps.encode("utf-8", errors="ignore"))
        if os.path.isfile(ps):
            try:
                st = os.stat(ps)
                h.update(f"|{st.st_size}|{int(st.st_mtime)}".encode("utf-8"))
            except OSError:
                pass
    if extra_info:
        h.update(json.dumps(sanitize_for_json(extra_info), sort_keys=True, ensure_ascii=False).encode("utf-8"))
    return h.hexdigest()


def build_clean_report_stem(scope_prefix, layer_or_index_name, date_or_span=""):
    """Constrói nome-base limpo (sem duplicação de prefixos) para arquivos .json e .pdf."""
    idx_clean, dt_clean = parse_layer_index_and_date(layer_or_index_name, date_or_span)
    eff_dt = str(date_or_span or "").strip() or dt_clean
    scope_tok = str(scope_prefix or "Relatorio_GEMAP").strip("_")
    return f"{scope_tok}_{idx_clean}_{eff_dt}"


def _layer_file_path(layer_or_path):
    """Extrai o caminho em disco de uma camada QGIS (vetor/raster) ou string de caminho."""
    if layer_or_path is None:
        return ""
    if isinstance(layer_or_path, str):
        return layer_or_path.split("|")[0].strip()
    try:
        if hasattr(layer_or_path, "dataProvider") and layer_or_path.dataProvider() is not None:
            uri = str(layer_or_path.dataProvider().dataSourceUri() or "")
            if uri:
                return uri.split("|")[0].strip()
    except Exception:
        pass
    try:
        if hasattr(layer_or_path, "source"):
            return str(layer_or_path.source() or "").split("|")[0].strip()
    except Exception:
        pass
    return ""


def _layer_name_safe(layer_or_path):
    if layer_or_path is None:
        return ""
    if isinstance(layer_or_path, str):
        return os.path.splitext(os.path.basename(layer_or_path.split("|")[0].strip()))[0]
    try:
        if hasattr(layer_or_path, "name"):
            return str(layer_or_path.name() or "").strip()
    except Exception:
        pass
    return ""


def _layer_crs_authid(layer_or_path):
    if layer_or_path is None or isinstance(layer_or_path, str):
        return ""
    try:
        if hasattr(layer_or_path, "crs") and layer_or_path.crs().isValid():
            return str(layer_or_path.crs().authid() or "")
    except Exception:
        pass
    return ""


def _norm_abs_path(path_str):
    p = str(path_str or "").split("|")[0].strip()
    if not p:
        return ""
    try:
        return os.path.normcase(os.path.abspath(p))
    except Exception:
        return p.lower()


def _detect_raster_band_count_safe(raster_layer_or_path):
    if raster_layer_or_path is None:
        return 0
    if not isinstance(raster_layer_or_path, str) and hasattr(raster_layer_or_path, "bandCount"):
        try:
            return int(raster_layer_or_path.bandCount())
        except Exception:
            pass
    rp = _layer_file_path(raster_layer_or_path)
    if rp and os.path.isfile(rp):
        try:
            from osgeo import gdal as _gdal
            ds = _gdal.Open(rp)
            if ds is not None:
                bc = int(ds.RasterCount)
                ds = None
                return bc
        except Exception:
            pass
    return 0


def find_extraction_manifest_for_layers(
    vector_layer=None,
    raster_layer=None,
    img_date="",
    index_name="",
    out_dir="",
    raster_path="",
):
    """Localiza o manifesto JSON de extração da Etapa 2 (Relatorio_Extracao_*.json)
    mais compatível com a camada vetorial, raster pareado, data e índice."""
    vec_file = _layer_file_path(vector_layer)
    ras_file = str(raster_path or "").split("|")[0].strip() or _layer_file_path(raster_layer)

    vec_norm = _norm_abs_path(vec_file) if (vec_file and os.path.isfile(vec_file)) else ""
    ras_norm = _norm_abs_path(ras_file) if (ras_file and os.path.isfile(ras_file)) else ""
    ras_base = os.path.basename(ras_file).lower() if ras_file else ""

    dt6 = ""
    if str(img_date or "").strip():
        dt_digits = "".join(ch for ch in str(img_date) if ch.isdigit())
        if len(dt_digits) in (6, 8):
            dt6 = normalize_img_date_ddmmaa(str(img_date))
    if not dt6:
        for cand_nm in (_layer_name_safe(vector_layer), _layer_name_safe(raster_layer), os.path.basename(ras_file)):
            if not cand_nm:
                continue
            _, parsed_d = parse_layer_index_and_date(cand_nm, "")
            if parsed_d and len(parsed_d) == 6 and parsed_d in cand_nm:
                dt6 = parsed_d
                break

    idx_u = str(index_name or "").strip().upper()

    # Coleta diretórios candidatos a conter Relatorios/Relatorio_Extracao_*.json
    scan_dirs = []

    def _push_dir(d):
        if not d:
            return
        try:
            ad = os.path.abspath(str(d))
        except Exception:
            return
        for cand in (
            os.path.join(ad, "Relatorios"),
            ad,
            os.path.join(os.path.dirname(ad), "Relatorios"),
        ):
            nc = os.path.normcase(cand)
            if os.path.isdir(cand) and nc not in {os.path.normcase(x) for x in scan_dirs}:
                scan_dirs.append(cand)

    if vec_file and os.path.exists(vec_file):
        _push_dir(os.path.dirname(vec_file))
    if ras_file and os.path.exists(ras_file):
        _push_dir(os.path.dirname(ras_file))
    if out_dir and os.path.exists(str(out_dir)):
        _push_dir(str(out_dir))

    best_score = 0
    best_pair = (None, None)

    for sdir in scan_dirs:
        try:
            fnames = sorted(os.listdir(sdir))
        except OSError:
            continue
        for fn in fnames:
            if not (fn.startswith("Relatorio_Extracao_") and fn.lower().endswith(".json")):
                continue
            fp = os.path.join(sdir, fn)
            try:
                with open(fp, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
            except Exception:
                continue
            if not isinstance(data, dict):
                continue

            score = 0
            res_d = data.get("results") if isinstance(data.get("results"), dict) else {}
            m_dt = str(data.get("date_tag") or "").strip()
            m_idx = str(data.get("index_name") or "").strip().upper()

            gpkg_b = str(res_d.get("gpkg_bundle") or "").strip()
            if vec_norm and gpkg_b and _norm_abs_path(gpkg_b) == vec_norm:
                score += 100

            m_rasters = res_d.get("rasters") or []
            if ras_norm:
                for mr in m_rasters:
                    if _norm_abs_path(mr) == ras_norm:
                        score += 90
                        break
                    if ras_base and os.path.basename(str(mr)).lower() == ras_base:
                        score += 50
                        break

            if dt6:
                if m_dt == dt6:
                    score += 40
                elif m_dt and m_dt != dt6:
                    score -= 60
            elif m_dt:
                score += 5

            calc_list = {
                str(x).strip().upper()
                for x in (res_d.get("indices_calculated") or res_d.get("metrics_processed") or [])
                if x
            }
            if idx_u and idx_u not in ("INDICE", "INDICES", "MULTI"):
                if m_idx == idx_u or idx_u in calc_list:
                    score += 25
                elif idx_u in ("TEMPC", "TEMP_C", "CWSI") and (res_d.get("calc_temp_c") or res_d.get("calc_cwsi")):
                    score += 25
                elif idx_u == "DANINHAS" and m_idx == "DANINHAS":
                    score += 25

            if score > best_score:
                best_score = score
                best_pair = (fp, data)

    return best_pair if best_score > 0 else (None, None)


def _extract_source_and_qa_from_manifest(manifest, manifest_path="", derived_raster_path=""):
    """Extrai/reconstrói (raster_source, qa_summary) a partir de um Relatorio_Extracao_*.json
    (suportando manifestos v0.42+ e legados v0.32–v0.41)."""
    prov = (manifest or {}).get("provenance") or {}
    qa_raw = dict(prov.get("qa_summary") or {})
    rs_raw = dict(prov.get("raster_source") or {})
    pp = dict(prov.get("processing_params") or {})
    src_paths = list(prov.get("source_paths") or [])
    m_fn = os.path.basename(str(manifest_path or "")).lower()
    der_nm = os.path.basename(os.path.normpath(str(derived_raster_path or "").strip())) if derived_raster_path else ""

    if rs_raw and rs_raw.get("sensor_label"):
        rs = dict(rs_raw)
        rs["origin"] = "extracao_json"
        if der_nm and not rs.get("derived_raster_name"):
            rs["derived_raster_name"] = der_nm
    else:
        raw_src_p = str(src_paths[0] if src_paths else qa_raw.get("source_path") or "").strip()
        raw_src_nm = os.path.basename(os.path.normpath(raw_src_p)) if raw_src_p else str(qa_raw.get("source_name") or "")
        sp_raw = pp.get("sensor_preset")
        sp_int = int(sp_raw) if isinstance(sp_raw, int) or (isinstance(sp_raw, str) and sp_raw.isdigit()) else None
        is_s2 = bool(qa_raw.get("is_sentinel2") or sp_int == 2)
        gsd_x = qa_raw.get("gsd_x_m")
        try:
            gsd_f = float(gsd_x) if gsd_x is not None else None
        except Exception:
            gsd_f = None

        if "termal" in m_fn or str(manifest.get("index_name", "")).upper() in ("TEMPC", "CWSI"):
            sensor_lbl = "VANT Termal DJI Radiométrico"
            in_mode = "thermal"
            plat = "VANT / Drone"
        elif "indicesprontos" in m_fn:
            sensor_lbl = "Raster Analítico Pré-Processado (02D)"
            in_mode = "precomputed_index"
            plat = "Orbital / Satélite" if (gsd_f is not None and gsd_f >= 3.0) else ("VANT / Drone" if (gsd_f is not None and gsd_f < 0.50) else "Aéreo / Orbital")
        elif is_s2:
            sensor_lbl = SENSOR_PRESET_LABELS_PT[2]
            in_mode = "bands_folder" if raw_src_p.lower().endswith(".zip") or ".safe" in raw_src_p.lower() else "multiband"
            plat = "Orbital / Satélite"
        elif sp_int in SENSOR_PRESET_LABELS_PT:
            sensor_lbl = SENSOR_PRESET_LABELS_PT[sp_int]
            in_mode = "multiband"
            plat = "VANT / Drone" if (gsd_f is None or gsd_f < 0.50) else "Aéreo / Orbital"
        else:
            plat = "Orbital / Satélite" if (gsd_f is not None and gsd_f >= 3.0) else ("VANT / Drone" if (gsd_f is not None and gsd_f < 0.50) else "Indefinido")
            sensor_lbl = f"Raster Analítico ({plat})" if plat != "Indefinido" else "Raster Analítico"
            in_mode = "multiband"

        rs = {
            "sensor_label": sensor_lbl,
            "sensor_preset": sp_int,
            "input_mode": in_mode,
            "source_name": raw_src_nm,
            "source_path": raw_src_p,
            "derived_raster_name": der_nm,
            "crs_authid": str(qa_raw.get("crs_authid") or ((manifest.get("spatial_context") or {}).get("crs_authid")) or "N/D"),
            "bands_used": list(qa_raw.get("discovered_bands") or []),
            "band_count": int(qa_raw.get("band_count") or 0),
            "platform_hint": plat,
            "origin": "extracao_json",
        }

    qa = dict(qa_raw)
    if not qa.get("status"):
        warns = []
        nd = qa.get("nodata_pct")
        sat = qa.get("saturation_pct")
        cld = qa.get("cloud_pct")
        ep = qa.get("est_px_per_plot")
        if nd is not None and float(nd) > 25.0:
            warns.append(f"[Cobertura] Alta fração de pixels NoData ({float(nd):.1f}%).")
        if sat is not None and float(sat) > 8.0:
            warns.append(f"[Radiometria] Superexposição detectada ({float(sat):.1f}% saturados).")
        if cld is not None and float(cld) >= 10.0:
            warns.append(f"[Cobertura] Nuvens/sombras SCL ({float(cld):.1f}%).")
        if ep is not None and float(ep) < 15.0:
            warns.append(f"[Densidade] Baixa densidade amostral (~{float(ep):.1f} px/unidade).")
        if qa.get("is_geographic"):
            warns.append(f"[SRC] Raster original em coordenadas geográficas ({qa.get('crs_authid', 'N/D')}).")
        st = "warn" if warns else ("ok" if qa.get("gsd_x_m") is not None else "info")
        qa["status"] = st
        qa["status_label"] = (
            "Aprovada com Alertas" if st == "warn"
            else ("Aprovada (Pré-Voo OK)" if st == "ok" else "Inspeção Parcial")
        )
        qa.setdefault("warnings", warns)
        qa.setdefault("info_notes", [])
        qa.setdefault("boa_offset", 0.0)
        qa.setdefault("scl_applied", bool(qa.get("has_scl")))
        qa.setdefault("issues_count", {"error": 0, "warn": len(warns), "info": 0})
    return rs, qa


def _resolve_single_date_source_and_qa(
    vector_layer=None,
    raster_layer=None,
    img_date="",
    index_name="",
    out_dir="",
    raster_path="",
):
    ras_p = str(raster_path or "").split("|")[0].strip() or _layer_file_path(raster_layer)

    # Nível 1: Manifesto da Etapa 2 (Relatorio_Extracao_*.json)
    m_path, manifest = find_extraction_manifest_for_layers(
        vector_layer=vector_layer,
        raster_layer=raster_layer,
        img_date=img_date,
        index_name=index_name,
        out_dir=out_dir,
        raster_path=ras_p,
    )
    if manifest is not None:
        rs, qa = _extract_source_and_qa_from_manifest(manifest, manifest_path=m_path, derived_raster_path=ras_p)
        if m_path:
            rs["manifest_json"] = m_path
        return rs, qa

    # Nível 2: Inspeção sob demanda via input_inspector (quando não há JSON da Etapa 2)
    ras_target = raster_layer if (raster_layer is not None and hasattr(raster_layer, "isValid") and raster_layer.isValid()) else (ras_p if (ras_p and os.path.isfile(ras_p)) else None)
    if ras_target is not None:
        try:
            bc = _detect_raster_band_count_safe(ras_target)
            in_mode = "precomputed_index" if bc == 1 else "multiband"
            qa_rep = inspect_inputs(
                raster_source=ras_target,
                input_mode=in_mode,
                vector_source=vector_layer,
            )
            rs, qa = build_qa_summary_dict(
                qa_rep,
                input_mode="direct_inspect",
                sensor_preset="",
                source_path=ras_p,
                derived_raster_path=ras_p,
                scl_applied=False,
            )
            rs["origin"] = "inspecao_direta"
            return rs, qa
        except Exception:
            pass

    # Nível 3: Fallback somente vetor (sem raster vinculado)
    vec_crs = _layer_crs_authid(vector_layer) or "N/D"
    vec_nm = _layer_name_safe(vector_layer)
    rs = {
        "sensor_label": "Camada vetorial (sem raster vinculado)",
        "sensor_preset": None,
        "input_mode": "vector_only",
        "source_name": vec_nm,
        "source_path": _layer_file_path(vector_layer),
        "derived_raster_name": "",
        "crs_authid": vec_crs,
        "bands_used": [],
        "band_count": 0,
        "platform_hint": "Indefinido",
        "origin": "somente_vetor",
    }
    qa = {
        "gsd_x_m": None,
        "gsd_y_m": None,
        "crs_authid": vec_crs,
        "band_count": 0,
        "dtype_name": "N/D",
        "est_px_per_plot": None,
        "nodata_pct": None,
        "cloud_pct": None,
        "saturation_pct": None,
        "status": "info",
        "status_label": "Sem raster vinculado",
        "summary_line": "Nenhum raster analítico vinculado para inspeção radiométrica.",
        "boa_offset": 0.0,
        "scl_applied": False,
        "warnings": [],
        "info_notes": [],
        "issues_count": {"error": 0, "warn": 0, "info": 0},
    }
    return rs, qa


def resolve_raster_source_and_qa(
    vector_layer=None,
    raster_layer=None,
    img_date="",
    index_name="",
    out_dir="",
    series_items=None,
):
    """Resolve (raster_source, qa_summary) na Etapa 3 ou na Prancha Cartográfica:
    1) Lê manifesto Relatorio_Extracao_*.json da Etapa 2 (preservando sensor, SCL, saturação e BOA);
    2) Caso não exista, executa inspeção sob demanda (<50 ms) via input_inspector;
    3) Em séries temporais (series_items), consolida todas as datas e checa consistência de sensor/GSD."""
    if series_items and isinstance(series_items, (list, tuple)) and len(series_items) > 0:
        per_date = []
        sensors_ord = []
        src_names = []
        bands_union = []
        gsds = []
        est_pxs = []
        nodatas = []
        sats = []
        clouds = []
        boa_vals = []
        any_scl = False
        any_s2 = False
        max_bands = 0
        first_crs = ""
        first_dtype = ""
        all_warnings = []
        sev_rank = {"info": 0, "ok": 1, "warn": 2, "error": 3}
        worst_status = "info"

        for it in series_items:
            if not isinstance(it, dict):
                continue
            dt_i = str(it.get("date") or "").strip()
            dt_disp = format_date_display_pt(it.get("date_label") or dt_i)
            vl_i = it.get("ref_layer") or vector_layer
            rp_i = str(it.get("raster_path") or "").strip()
            idx_i = str(index_name or it.get("index_name") or "").strip()
            rs_i, qa_i = _resolve_single_date_source_and_qa(
                vector_layer=vl_i,
                raster_layer=None,
                img_date=dt_i,
                index_name=idx_i,
                out_dir=out_dir,
                raster_path=rp_i,
            )

            s_lbl = str(rs_i.get("sensor_label") or "N/D")
            if s_lbl and s_lbl not in sensors_ord and "sem raster" not in s_lbl.lower():
                sensors_ord.append(s_lbl)
            snm = str(rs_i.get("source_name") or rs_i.get("derived_raster_name") or "").strip()
            if snm and snm not in src_names:
                src_names.append(snm)
            for b_k in (rs_i.get("bands_used") or []):
                if b_k not in bands_union:
                    bands_union.append(b_k)
            if not first_crs and rs_i.get("crs_authid") and rs_i.get("crs_authid") != "N/D":
                first_crs = str(rs_i["crs_authid"])
            if not first_dtype and qa_i.get("dtype_name") and qa_i.get("dtype_name") != "N/D":
                first_dtype = str(qa_i["dtype_name"])
            max_bands = max(max_bands, int(qa_i.get("band_count") or rs_i.get("band_count") or 0))
            if qa_i.get("gsd_x_m") is not None:
                gsds.append(float(qa_i["gsd_x_m"]))
            if qa_i.get("est_px_per_plot") is not None:
                est_pxs.append(float(qa_i["est_px_per_plot"]))
            if qa_i.get("nodata_pct") is not None:
                nodatas.append(float(qa_i["nodata_pct"]))
            if qa_i.get("saturation_pct") is not None:
                sats.append(float(qa_i["saturation_pct"]))
            if qa_i.get("cloud_pct") is not None:
                clouds.append(float(qa_i["cloud_pct"]))
            if qa_i.get("boa_offset") is not None and float(qa_i["boa_offset"]) < 0:
                boa_vals.append(float(qa_i["boa_offset"]))
            if qa_i.get("scl_applied"):
                any_scl = True
            if qa_i.get("is_sentinel2"):
                any_s2 = True

            st_i = str(qa_i.get("status") or "info").lower()
            if sev_rank.get(st_i, 0) > sev_rank.get(worst_status, 0):
                worst_status = st_i
            for w_txt in (qa_i.get("warnings") or []):
                tagged = f"({dt_disp}) {w_txt}" if dt_disp else str(w_txt)
                if tagged not in all_warnings:
                    all_warnings.append(tagged)

            per_date.append({
                "date_code": dt_i,
                "date_display": dt_disp,
                "sensor_label": s_lbl,
                "source_name": snm or "N/D",
                "crs_authid": str(rs_i.get("crs_authid") or "N/D"),
                "gsd_x_m": qa_i.get("gsd_x_m"),
                "nodata_pct": qa_i.get("nodata_pct"),
                "saturation_pct": qa_i.get("saturation_pct"),
                "cloud_pct": qa_i.get("cloud_pct"),
                "status": st_i,
                "status_label": str(qa_i.get("status_label") or "Inspeção Parcial"),
            })

        n_scenes = len(per_date)
        if len(sensors_ord) == 1:
            comb_sensor = f"{sensors_ord[0]} ({n_scenes} cenas)"
        elif len(sensors_ord) > 1:
            comb_sensor = " + ".join(sensors_ord[:2]) + (f" (+{len(sensors_ord) - 2})" if len(sensors_ord) > 2 else "")
            all_warnings.insert(0, "[Série] Sensores distintos combinados nas datas analisadas.")
            if sev_rank[worst_status] < sev_rank["warn"]:
                worst_status = "warn"
        else:
            comb_sensor = f"Série Temporal ({n_scenes} datas — sem raster vinculado)"

        gsd_min = min(gsds) if gsds else None
        gsd_max = max(gsds) if gsds else None
        gsd_med = float(np.median(gsds)) if gsds else None
        if gsd_min is not None and gsd_max is not None and gsd_min > 1e-9:
            if (gsd_max - gsd_min) / gsd_min > 0.20:
                all_warnings.insert(0, f"[Série] Variação de GSD > 20% entre datas ({gsd_min:.2f} a {gsd_max:.2f} m/px).")
                if sev_rank[worst_status] < sev_rank["warn"]:
                    worst_status = "warn"

        if len(src_names) <= 2:
            comb_src_name = " / ".join(src_names)
        else:
            comb_src_name = f"{len(src_names)} cenas ({src_names[0]} … {src_names[-1]})"

        bands_ordered = [b for b in ("R", "G", "B", "NIR", "RE") if b in bands_union] + [
            b for b in bands_union if b not in ("R", "G", "B", "NIR", "RE")
        ]
        status_labels_map = {
            "ok": "Aprovada (Pré-Voo OK)",
            "warn": "Aprovada com Alertas",
            "error": "Bloqueio Crítico",
            "info": "Inspeção Parcial",
        }
        rs_out = {
            "sensor_label": comb_sensor,
            "sensor_preset": None,
            "input_mode": "time_series",
            "source_name": comb_src_name,
            "source_path": "",
            "derived_raster_name": _layer_name_safe(raster_layer),
            "crs_authid": first_crs or _layer_crs_authid(vector_layer) or "N/D",
            "bands_used": bands_ordered,
            "band_count": max_bands,
            "platform_hint": "Orbital / Satélite" if (any_s2 or (gsd_med is not None and gsd_med >= 3.0)) else ("VANT / Drone" if (gsd_med is not None and gsd_med < 0.50) else "Aéreo / Orbital"),
            "origin": "serie_temporal",
            "n_scenes": n_scenes,
            "per_date_sources": per_date,
        }
        qa_out = {
            "n_scenes": n_scenes,
            "gsd_x_m": gsd_med,
            "gsd_min_m": gsd_min,
            "gsd_max_m": gsd_max,
            "crs_authid": rs_out["crs_authid"],
            "band_count": max_bands,
            "dtype_name": first_dtype or "N/D",
            "discovered_bands": bands_ordered,
            "est_px_per_plot": round(float(min(est_pxs)), 1) if est_pxs else None,
            "nodata_pct": round(float(max(nodatas)), 1) if nodatas else None,
            "saturation_pct": round(float(max(sats)), 1) if sats else None,
            "cloud_pct": round(float(max(clouds)), 1) if clouds else None,
            "boa_offset": float(min(boa_vals)) if boa_vals else 0.0,
            "scl_applied": any_scl,
            "is_sentinel2": any_s2,
            "status": worst_status,
            "status_label": status_labels_map.get(worst_status, "Inspeção Parcial"),
            "warnings": all_warnings[:6],
            "info_notes": [],
            "issues_count": {"error": 0, "warn": len(all_warnings), "info": 0},
        }
        return rs_out, qa_out

    return _resolve_single_date_source_and_qa(
        vector_layer=vector_layer,
        raster_layer=raster_layer,
        img_date=img_date,
        index_name=index_name,
        out_dir=out_dir,
    )


def create_report_bundle(
    scope,
    index_name,
    date_tag,
    results,
    study_metadata=None,
    chart_items=None,
    spatial_context=None,
    qa_summary=None,
    processing_params=None,
    source_paths=None,
    optional_outputs=None,
    raster_source=None,
):
    """Monta o dicionário canônico do ReportBundle (Schema 1.0) para JSON e PDF Cartográfico."""
    meta = dict(load_persisted_study_metadata())
    if isinstance(study_metadata, dict):
        for k, v in study_metadata.items():
            if v is not None and str(v).strip() != "":
                meta[k] = str(v).strip()

    prov_hash = compute_provenance_sha256(
        source_paths=source_paths,
        extra_info={"scope": scope, "index": index_name, "date": date_tag, "params": processing_params or {}},
    )

    dt_tag_str = str(date_tag or "")
    bundle = {
        "schema_version": "1.0",
        "software": {
            "name": PLUGIN_NAME,
            "version": PLUGIN_VERSION,
            "doi": ZENODO_DOI,
            "doi_url": ZENODO_URL,
            "institution": INSTITUTION_FULL,
        },
        "generated_at_iso": _dt.datetime.now().isoformat(timespec="seconds"),
        "scope": str(scope or "EXPERIMENTAL").upper(),
        "index_name": str(index_name or "INDICE"),
        "date_tag": dt_tag_str,
        "date_display": format_date_display_pt(dt_tag_str),
        "study_metadata": meta,
        "provenance": {
            "sha256": prov_hash,
            "python": platform.python_version(),
            "qgis": str(_QGIS_VER),
            "gdal": str(_GDAL_VER),
            "numpy": str(np.__version__),
            "scipy": str(_SCIPY_VER),
            "source_paths": [str(p) for p in (source_paths or []) if p],
            "raster_source": raster_source or {},
            "qa_summary": qa_summary or {},
            "processing_params": processing_params or {},
        },
        "spatial_context": spatial_context or {},
        "chart_items": chart_items or [],
        "optional_outputs": optional_outputs or {},
        "results": results if results is not None else [],
    }
    return sanitize_for_json(bundle)


def save_report_bundle_json(bundle, json_path):
    """Grava o manifesto canônico JSON em disco (UTF-8, indentado, allow_nan=False)."""
    if os.path.dirname(json_path):
        os.makedirs(os.path.dirname(json_path), exist_ok=True)
    clean_bundle = sanitize_for_json(bundle)
    payload = json.dumps(clean_bundle, ensure_ascii=False, indent=2, allow_nan=False)
    with open(json_path, "w", encoding="utf-8") as fh:
        fh.write(payload + "\n")
    return json_path


def load_report_bundle_json(json_path):
    """Carrega um ReportBundle JSON previamente salvo."""
    with open(json_path, "r", encoding="utf-8") as fh:
        return json.load(fh)
