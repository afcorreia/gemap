# -*- coding: utf-8 -*-
"""Manifesto canônico JSON (ReportBundle Schema 1.0) e persistência de metadados do estudo."""
import datetime as _dt
import hashlib
import json
import math
import os
import platform
import numpy as np

from .qt_compat import load_project_setting, save_project_setting
from .raster_ops import parse_layer_index_and_date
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
        "date_tag": str(date_tag or ""),
        "study_metadata": meta,
        "provenance": {
            "sha256": prov_hash,
            "python": platform.python_version(),
            "qgis": str(_QGIS_VER),
            "gdal": str(_GDAL_VER),
            "numpy": str(np.__version__),
            "scipy": str(_SCIPY_VER),
            "source_paths": [str(p) for p in (source_paths or []) if p],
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
