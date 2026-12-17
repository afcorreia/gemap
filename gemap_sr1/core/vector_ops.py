# -*- coding: utf-8 -*-
import math
import random
import re
import processing
from qgis.core import (
    Qgis,
    QgsCategorizedSymbolRenderer,
    QgsCoordinateReferenceSystem,
    QgsDistanceArea,
    QgsExpression,
    QgsExpressionContext,
    QgsExpressionContextUtils,
    QgsFeature,
    QgsFields,
    QgsFillSymbol,
    QgsGeometry,
    QgsPalLayerSettings,
    QgsPointXY,
    QgsProject,
    QgsProperty,
    QgsPropertyCollection,
    QgsRendererCategory,
    QgsSingleSymbolRenderer,
    QgsTextBackgroundSettings,
    QgsTextBufferSettings,
    QgsTextFormat,
    QgsUnitTypes,
    QgsVectorLayerSimpleLabeling,
)
from qgis.PyQt.QtCore import QSizeF
from qgis.PyQt.QtGui import QColor, QFont
from .qt_compat import (
    LABEL_MULTILINE_LEFT,
    WKB_POLYGON,
    _resolve_enum_chain,
    create_memory_layer_preserve_crs,
    make_qgs_field,
)

AREA_MODE_EXPERIMENTO = 0
AREA_MODE_TALHAO = 1

DOSE_UNIT_PRESETS = [
    "",
    "kg/ha",
    "L/ha",
    "t/ha",
    "g/L",
    "mL/ha",
    "mL/L",
    "g/planta",
    "mg/L",
    "dias",
    "horas",
    "DAS",
    "DAE",
    "DAP",
    "mm",
    "%",
    "plantas/m",
    "sementes/m",
]

_DOSE_EXTRACT_RE = re.compile(
    r"^\s*(?:dose\s*[:=]?\s*)?([-+\u2212]?\d+(?:[.,]\d+)?(?:[eE][+-]?\d+)?)\s*(.*)$",
    re.IGNORECASE,
)
_DOSE_REJECT_UNIT_RE = re.compile(r"^([/:\._-]\s*\d|[xX×]\s*\d)")


def parse_dose_values(raw_str):
    """Interpreta lista de doses quantitativas a partir de texto livre (aceita ';', ',' ou espacos e virgula pt-BR).

    Exemplos:
      '0; 2,5; 5; 7,5'      -> [0.0, 2.5, 5.0, 7.5]
      '0, 50, 100, 150'     -> [0.0, 50.0, 100.0, 150.0]
      '0 2,5 5 7,5'         -> [0.0, 2.5, 5.0, 7.5]
      '0,50,100,150'        -> [0.0, 50.0, 100.0, 150.0]
    """
    if raw_str is None:
        return []
    if isinstance(raw_str, (list, tuple)):
        vals = []
        for item in raw_str:
            v, _u = extract_numeric_dose(item)
            if v is not None and math.isfinite(v):
                vals.append(float(v))
        return vals

    s = str(raw_str).strip()
    if not s:
        return []

    if any(sep in s for sep in (";", "\n", "\t", "|")):
        raw_tokens = re.split(r"[;\n\t|]+", s)
        tokens = []
        for tok in raw_tokens:
            tok = tok.strip()
            if not tok:
                continue
            # Se o usuario digitou '0 50' dentro de um segmento, divide quando ambos sao numericos
            if " " in tok and re.fullmatch(r"[-+\u2212\d.,eE\s]+", tok):
                tokens.extend(t for t in tok.split() if t)
            else:
                tokens.append(tok)
        decimal_comma = True
    elif "," in s:
        has_space = bool(re.search(r"\s", s))
        comma_followed_by_space = bool(re.search(r",\s+", s))
        if has_space and not comma_followed_by_space and re.search(r"\d,\d", s):
            # Ex.: '0 2,5 5 7,5' -> espaco e separador, virgula e decimal pt-BR
            tokens = [t for t in s.split() if t]
            decimal_comma = True
        elif not has_space and s.count(",") == 1 and re.search(r"^\s*[-+\u2212]?\d+,\d+\s*$", s):
            # Ex.: '2,5' (valor unico com virgula decimal)
            tokens = [s]
            decimal_comma = True
        else:
            # Ex.: '0, 50, 100, 150' ou '0,50,100' ou '0, 2.5, 5.0'
            tokens = [t.strip() for t in s.split(",") if t.strip()]
            decimal_comma = False
    else:
        tokens = [t for t in s.split() if t]
        decimal_comma = False

    out = []
    for tok in tokens:
        t_norm = tok.replace("\u2212", "-").strip()
        if decimal_comma:
            t_norm = t_norm.replace(",", ".")
        m = re.match(r"^([-+]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)", t_norm)
        if not m:
            continue
        try:
            fv = float(m.group(1))
            if math.isfinite(fv):
                out.append(fv)
        except Exception:
            continue
    return out


def format_dose_label(val, unit=""):
    """Formata rotulo limpo de dose para atributo vetorial (ex.: '0 kg/ha', '2.5 L/ha', '50')."""
    if val is None:
        return ""
    try:
        fv = float(val)
    except (TypeError, ValueError):
        return str(val).strip()
    if not math.isfinite(fv):
        return ""
    if abs(fv - round(fv)) < 1e-9:
        num_s = str(int(round(fv)))
    else:
        num_s = f"{fv:.6f}".rstrip("0").rstrip(".")
    if num_s == "-0":
        num_s = "0"
    u = str(unit or "").strip()
    if not u:
        return num_s
    if u == "%":
        return f"{num_s}%"
    return f"{num_s} {u}"


def extract_numeric_dose(raw_text):
    """Extrai (valor_float | None, unidade_str) de texto de tratamento ou dose (inclui camadas legadas).

    Nao confunde codigos qualitativos como 'T1', 'T01', 'A1', 'Testemunha' nem datas '10/11/2026'.
    """
    if raw_text is None or isinstance(raw_text, bool):
        return None, ""
    if isinstance(raw_text, (int, float)):
        fv = float(raw_text)
        return (fv, "") if math.isfinite(fv) else (None, "")

    s = str(raw_text).strip()
    if not s or s.upper() == "NULL":
        return None, ""

    m = _DOSE_EXTRACT_RE.match(s)
    if not m:
        return None, ""
    num_raw = m.group(1).replace("\u2212", "-").replace(",", ".")
    unit_raw = str(m.group(2) or "").strip()
    if unit_raw and _DOSE_REJECT_UNIT_RE.match(unit_raw):
        return None, ""
    # Evita confundir codigos tipo '100_A' ou '1-B' com doses
    if unit_raw and unit_raw[0] in ("_",):
        return None, ""
    try:
        fv = float(num_raw)
        if not math.isfinite(fv):
            return None, ""
    except (TypeError, ValueError):
        return None, ""
    return fv, unit_raw


def _inspect_axis_nature(feats, fset, label_col, tipo_col, val_col, unit_col):
    """Inspeciona um eixo experimental (Tratamento, Fator_A ou Fator_B) para detectar natureza e doses."""
    has_label = bool(label_col and label_col in fset)
    has_tipo = bool(tipo_col and tipo_col in fset)
    has_val = bool(val_col and val_col in fset)
    has_unit = bool(unit_col and unit_col in fset)
    has_explicit_cols = has_tipo or has_val

    tipo_vals = []
    unit_counts = {}
    dose_map = {}
    distinct_labels = []
    seen_labels = set()
    explicit_val_missing = False

    def _clean_str(v):
        if v is None:
            return ""
        s = str(v).strip()
        return "" if s.upper() == "NULL" else s

    for ft in feats:
        lbl = _clean_str(ft[label_col]) if has_label else ""
        if has_tipo:
            tv = _clean_str(ft[tipo_col])
            if tv:
                tipo_vals.append(tv)
        if has_unit:
            uv = _clean_str(ft[unit_col])
            if uv:
                unit_counts[uv] = unit_counts.get(uv, 0) + 1

        ev = None
        if has_val:
            raw_v = ft[val_col]
            if raw_v is not None and str(raw_v).strip().upper() not in ("", "NULL"):
                try:
                    fv = float(str(raw_v).replace(",", "."))
                    if math.isfinite(fv):
                        ev = fv
                except (TypeError, ValueError):
                    ev = None

        if lbl:
            if lbl not in seen_labels:
                seen_labels.add(lbl)
                distinct_labels.append(lbl)
            if ev is not None:
                dose_map[lbl] = ev
            elif has_val:
                explicit_val_missing = True
        elif ev is not None:
            key = format_dose_label(ev, "")
            if key not in seen_labels:
                seen_labels.add(key)
                distinct_labels.append(key)
            dose_map[key] = ev

    def _top_unit(counts):
        if not counts:
            return ""
        return max(counts.items(), key=lambda kv: kv[1])[0]

    explicit_quant = any(t.lower().startswith("quant") for t in tipo_vals)
    explicit_quali = bool(tipo_vals) and all(t.lower().startswith("quali") for t in tipo_vals)

    inferred = False
    nature = "Qualitativo"
    unit_out = _top_unit(unit_counts)

    if explicit_quant:
        nature = "Quantitativo"
        # Completa dose_map a partir dos rotulos caso alguma feicao nao tenha Dose_Val preenchido
        inferred_units = dict(unit_counts)
        for lbl in distinct_labels:
            if lbl not in dose_map:
                dv, du = extract_numeric_dose(lbl)
                if dv is not None:
                    dose_map[lbl] = dv
                if du:
                    inferred_units[du] = inferred_units.get(du, 0) + 1
        if not unit_out:
            unit_out = _top_unit(inferred_units)
    elif has_val and dose_map and not explicit_quali and not explicit_val_missing:
        nature = "Quantitativo"
    elif not explicit_quali and distinct_labels:
        # Inferencia automatica em camadas legadas sem Trat_Tipo/Dose_Val:
        # somente quantitativo se TODOS os niveis distintos forem numericos e houver >= 2 doses distintas
        parsed_map = {}
        inferred_units = {}
        all_ok = True
        for lbl in distinct_labels:
            dv, du = extract_numeric_dose(lbl)
            if dv is None:
                all_ok = False
                break
            parsed_map[lbl] = dv
            if du:
                inferred_units[du] = inferred_units.get(du, 0) + 1
        uniq_doses = sorted({round(v, 9) for v in parsed_map.values()})
        if all_ok and len(uniq_doses) >= 2:
            nature = "Quantitativo"
            inferred = True
            dose_map = parsed_map
            if not unit_out:
                unit_out = _top_unit(inferred_units)

    if nature != "Quantitativo":
        dose_map = {}
        doses_sorted = []
    else:
        doses_sorted = sorted({float(v) for v in dose_map.values()})

    return {
        "nature": nature,
        "unit": unit_out if nature == "Quantitativo" else "",
        "dose_map": dose_map,
        "doses": doses_sorted,
        "has_explicit_cols": has_explicit_cols,
        "inferred": inferred,
    }


def infer_treatment_nature_from_layer(vlayer, col_trat="Tratamento", col_fa="Fator_A", col_fb="Fator_B"):
    """Detecta natureza (Qualitativo vs Quantitativo), doses e unidades a partir da camada vetorial.

    Suporta colunas explicitas v0.50 (Trat_Tipo/Dose_Val/Dose_Unid, FatorA_*/FatorB_*) e
    inferencia retrocompativel em camadas legadas quando todos os tratamentos forem numericos.
    """
    empty = {
        "treatment_nature": "Qualitativo",
        "dose_unit": "",
        "dose_map": {},
        "doses": [],
        "has_explicit_cols": False,
        "inferred_from_labels": False,
        "factor_a_nature": "Qualitativo",
        "factor_a_unit": "",
        "factor_a_doses": {},
        "factor_a_dose_list": [],
        "factor_b_nature": "Qualitativo",
        "factor_b_unit": "",
        "factor_b_doses": {},
        "factor_b_dose_list": [],
    }
    if not vlayer or not hasattr(vlayer, "isValid") or not vlayer.isValid():
        return empty
    try:
        fset = set(vlayer.fields().names())
        feats = list(vlayer.getFeatures())
    except Exception:
        return empty

    t_col = str(col_trat or "Tratamento").strip()
    if t_col not in fset and "Tratamento" in fset:
        t_col = "Tratamento"
    fa_col = str(col_fa or "Fator_A").strip()
    fb_col = str(col_fb or "Fator_B").strip()

    trt_info = _inspect_axis_nature(feats, fset, t_col, "Trat_Tipo", "Dose_Val", "Dose_Unid")
    fa_info = _inspect_axis_nature(feats, fset, fa_col, "FatorA_Tipo", "FatorA_Val", "FatorA_Unid")
    fb_info = _inspect_axis_nature(feats, fset, fb_col, "FatorB_Tipo", "FatorB_Val", "FatorB_Unid")

    return {
        "treatment_nature": trt_info["nature"],
        "dose_unit": trt_info["unit"],
        "dose_map": trt_info["dose_map"],
        "doses": trt_info["doses"],
        "has_explicit_cols": trt_info["has_explicit_cols"],
        "inferred_from_labels": trt_info["inferred"],
        "factor_a_nature": fa_info["nature"],
        "factor_a_unit": fa_info["unit"],
        "factor_a_doses": fa_info["dose_map"],
        "factor_a_dose_list": fa_info["doses"],
        "factor_b_nature": fb_info["nature"],
        "factor_b_unit": fb_info["unit"],
        "factor_b_doses": fb_info["dose_map"],
        "factor_b_dose_list": fb_info["doses"],
    }

_CATEGORICAL_PALETTE = [
    "#373A68", "#157006", "#B0284B", "#0277BD", "#EF6C00",
    "#6A1B9A", "#00695C", "#C62828", "#2E7D32", "#4527A0",
    "#AD1457", "#00838F", "#558B2F", "#D84315", "#283593",
]


def warn_if_geographic_crs(crs, feedback, context_label="operacao metrica"):
    if crs and crs.isValid() and crs.isGeographic():
        feedback.pushWarning(
            f"Aviso de CRS: '{crs.authid()}' esta em graus (geografico) durante {context_label}. "
            "Para precisao metrica exata em corredores/bordaduras, utilize um projeto ou camada em CRS projetado (ex.: UTM / SIRGAS 2000)."
        )


def compute_feature_area_ha(geom, crs=None, project=None):
    """Calcula área geodésica/elipsoidal em hectares (ha) via QgsDistanceArea."""
    if not geom or geom.isEmpty():
        return 0.0
    try:
        da = QgsDistanceArea()
        if crs is not None and crs.isValid():
            da.setSourceCrs(crs, (project or QgsProject.instance()).transformContext())
        ell = (project or QgsProject.instance()).ellipsoid() if QgsProject.instance() else "WGS84"
        da.setEllipsoid(ell if ell and ell != "NONE" else "WGS84")
        area_m2 = float(da.measureArea(geom))
        if math.isfinite(area_m2) and area_m2 >= 0.0:
            return round(area_m2 / 10000.0, 4)
    except Exception:
        pass
    try:
        a = float(geom.area())
        return round(a / 10000.0, 4) if math.isfinite(a) and a >= 0.0 else 0.0
    except Exception:
        return 0.0


def infer_vector_area_mode(vlayer):
    """Infere o modo da camada ('TALHAO' vs 'EXPERIMENTO') a partir do esquema real de campos.
    Adota 'TALHAO' como padrão quando não há colunas experimentais explícitas."""
    if not vlayer or not hasattr(vlayer, "fields"):
        return "TALHAO"
    fnames = set(vlayer.fields().names())
    exp_cols = ("Tratamento", "Trat_Cod", "Fator_A", "Fator_B")
    try:
        prop = str(vlayer.customProperty("gemap_area_mode", "") or "").upper()
        if prop == "TALHAO" and not any(c in fnames for c in exp_cols):
            return "TALHAO"
        if prop == "EXPERIMENTO" and any(c in fnames for c in exp_cols + ("Bloco",)):
            return "EXPERIMENTO"
    except Exception:
        pass
    if any(c in fnames for c in exp_cols):
        return "EXPERIMENTO"
    return "TALHAO"


def ensure_matching_crs(vlayer, target_crs, context, feedback):
    if not vlayer or not vlayer.isValid():
        return vlayer
    if not target_crs or not target_crs.isValid():
        return vlayer
    if vlayer.crs() == target_crs:
        return vlayer
    feedback.pushInfo(
        f"Reprojetando camada de parcelas de '{vlayer.crs().authid()}' para '{target_crs.authid()}'."
    )
    res = processing.run(
        "native:reprojectlayer",
        {
            "INPUT": vlayer,
            "TARGET_CRS": target_crs,
            "OUTPUT": "memory:",
        },
        context=context,
        feedback=feedback,
    )
    return res["OUTPUT"]


def apply_edge_buffer_to_layer(shape_layer, buf_dist, feedback):
    if not shape_layer or not shape_layer.isValid() or buf_dist <= 0:
        return shape_layer
    warn_if_geographic_crs(shape_layer.crs(), feedback, "recuo de bordadura interna")
    mem = create_memory_layer_preserve_crs(
        "parcelas_util_bordadura",
        shape_layer.crs(),
        fields=shape_layer.fields(),
        wkb_type=WKB_POLYGON,
    )
    dp = mem.dataProvider()

    new_feats = []
    warn_count = 0
    for f in shape_layer.getFeatures():
        g = f.geometry()
        if not g or g.isEmpty():
            continue
        if not g.isGeosValid():
            g = g.makeValid()
        bg = g.buffer(-abs(buf_dist), 5)
        if not bg or bg.isEmpty() or bg.area() <= 1e-4:
            bg = g
            warn_count += 1
        nf = QgsFeature(mem.fields())
        nf.setGeometry(bg)
        nf.setAttributes(f.attributes())
        new_feats.append(nf)

    dp.addFeatures(new_feats)
    mem.updateExtents()
    if warn_count > 0:
        feedback.pushWarning(
            f"Recuo de bordadura ({buf_dist} m) excedeu {warn_count} parcela(s)."
        )
    return mem


def prepare_metric_buffered_plots(shape_layer, target_crs, use_edge_buffer, edge_buffer_dist, context, feedback):
    """Aplica recuo interno de bordadura em CRS métrico antes de alinhar ao CRS do raster.
    Previne recuos em graus quando o raster de destino está em EPSG:4326."""
    if not shape_layer or not shape_layer.isValid():
        return None

    work_lyr = shape_layer
    if use_edge_buffer and edge_buffer_dist and float(edge_buffer_dist) > 0.0:
        buf_m = float(edge_buffer_dist)
        if work_lyr.crs().isValid() and work_lyr.crs().isGeographic():
            ext = work_lyr.extent()
            lon = 0.5 * (ext.xMinimum() + ext.xMaximum())
            lat = 0.5 * (ext.yMinimum() + ext.yMaximum())
            zone = max(1, min(60, int((lon + 180.0) // 6.0) + 1))
            utm_epsg = (32700 + zone) if lat < 0.0 else (32600 + zone)
            utm_crs = QgsCoordinateReferenceSystem.fromEpsgId(utm_epsg)
            if utm_crs.isValid():
                if feedback:
                    feedback.pushInfo(
                        f"Aplicando recuo de bordadura ({buf_m:.2f} m) em projeção métrica local EPSG:{utm_epsg}."
                    )
                work_lyr = ensure_matching_crs(work_lyr, utm_crs, context, feedback)
        work_lyr = apply_edge_buffer_to_layer(work_lyr, buf_m, feedback)

    if target_crs and target_crs.isValid():
        work_lyr = ensure_matching_crs(work_lyr, target_crs, context, feedback)
    return work_lyr


def configure_fast_layer_rendering(vlayer):
    if not vlayer or not vlayer.isValid():
        return
    vlayer.updateExtents()


def _q_expr_lit(col_name):
    return str(col_name or "").replace("'", "''")


def _prefixed_id_expr(col_name, digit_prefix=None):
    qcol = _q_expr_lit(col_name)
    raw = f"trim(coalesce(to_string(attribute('{qcol}')), ''))"
    if not digit_prefix:
        return raw
    qp = _q_expr_lit(digit_prefix)
    return f"CASE WHEN regexp_match({raw}, '^[0-9]+$') > 0 THEN '{qp}' || {raw} ELSE {raw} END"


def _has_non_empty_values(vlayer, col_name, sample_n=25):
    if not vlayer or not vlayer.isValid() or col_name not in vlayer.fields().names():
        return False
    try:
        for i, ft in enumerate(vlayer.getFeatures()):
            if i >= int(sample_n):
                break
            v = ft[col_name]
            if v is not None:
                s = str(v).strip()
                if s and s.upper() != "NULL":
                    return True
    except Exception:
        return False
    return False


def _resolve_metric_prefix(fnames, metric_name=None, variables=None):
    fset = set(fnames)
    med_bases = [fn[:-4] for fn in fnames if fn.endswith("_Med") and len(fn) > 4]
    if metric_name:
        m_clean = str(metric_name).strip()
        if f"{m_clean}_Med" in fset:
            return m_clean
        m_low = m_clean.lower()
        for base in med_bases:
            if base.lower() == m_low:
                return base
    for var in (variables or []):
        vs = str(var or "").strip()
        for suf in ("_Med", "_Mdn", "_P90", "_P10", "_IUD", "_P_Alto", "_P_Medio", "_P_Baixo"):
            if vs.endswith(suf) and len(vs) > len(suf):
                cand = vs[:-len(suf)]
                if f"{cand}_Med" in fset or f"{cand}_P_Alto" in fset:
                    return cand
    if med_bases:
        return med_bases[0]
    for fn in fnames:
        if fn.endswith("_P_Alto") and len(fn) > 7:
            return fn[:-7]
    return None


def build_compact_plot_label_expression(vlayer, metric_name=None, label_context=None):
    """Monta expressão QGIS compacta: Identificação contextual (Tratamento/Bloco ou Talhão) + Média + Classes A/M/B."""
    if not vlayer or not vlayer.isValid():
        return None, False

    fnames = list(vlayer.fields().names())
    fset = set(fnames)
    ctx = label_context if isinstance(label_context, dict) else {}
    scope = str(ctx.get("scope") or "").upper()
    params = ctx.get("processing_params") if isinstance(ctx.get("processing_params"), dict) else {}

    is_talhao = (
        (scope == "TALHOES")
        or (scope == "SERIE_TEMPORAL" and not params.get("treat_col"))
        or (scope not in ("EXPERIMENTAL",) and infer_vector_area_mode(vlayer) == "TALHAO")
    )

    id_expr = None
    if is_talhao:
        id_col = None
        req_fc = str(params.get("field_id_col") or params.get("id_col") or "").strip()
        if req_fc and req_fc in fset:
            id_col = req_fc
        else:
            for cand in ("Talhao", "TALHAO", "Nome", "Codigo", "Plot_ID", "ID", "id"):
                if cand in fset:
                    id_col = cand
                    break
        if id_col:
            tal_pref = "Talhão " if id_col in ("id", "ID", "Plot_ID") else None
            id_expr = _prefixed_id_expr(id_col, digit_prefix=tal_pref)
    else:
        design_code = params.get("design_code")
        fa_col = str(params.get("factor_a_field") or "Fator_A").strip()
        fb_col = str(params.get("factor_b_field") or "Fator_B").strip()
        use_factors = (
            (design_code in (3, 4, 5, 6) and fa_col in fset and fb_col in fset)
            or (
                design_code is None
                and fa_col in fset
                and fb_col in fset
                and _has_non_empty_values(vlayer, fa_col)
                and _has_non_empty_values(vlayer, fb_col)
            )
        )

        # Expressão de tratamento base
        t_col = None
        req_tf = str(params.get("treat_field") or "").strip()
        if req_tf and req_tf in fset:
            t_col = req_tf
        else:
            for cand in ("Tratamento", "Trat_Cod", "Codigo", "Plot_ID"):
                if cand in fset:
                    t_col = cand
                    break

        t_fallback_expr = None
        if t_col:
            # Evita prefixar "T" quando o tratamento ja e uma dose quantitativa (ex.: "100" ou "100 kg/ha")
            is_quant_trt = str(params.get("treatment_nature") or "").strip().lower().startswith("quant")
            if not is_quant_trt:
                try:
                    t_info = infer_treatment_nature_from_layer(vlayer, col_trat=t_col)
                    is_quant_trt = t_info.get("treatment_nature") == "Quantitativo"
                except Exception:
                    is_quant_trt = False
            t_pref = None if is_quant_trt else ("T" if t_col in (req_tf, "Tratamento", "Trat_Cod") else None)
            t_fallback_expr = _prefixed_id_expr(t_col, digit_prefix=t_pref)

        if use_factors:
            fa_e = _prefixed_id_expr(fa_col, digit_prefix=None)
            fb_e = _prefixed_id_expr(fb_col, digit_prefix=None)
            if t_fallback_expr:
                t_expr = f"CASE WHEN length({fa_e}) > 0 AND length({fb_e}) > 0 THEN ({fa_e}) || '×' || ({fb_e}) ELSE ({t_fallback_expr}) END"
            else:
                t_expr = f"CASE WHEN length({fa_e}) > 0 AND length({fb_e}) > 0 THEN ({fa_e}) || '×' || ({fb_e}) ELSE coalesce({fa_e}, {fb_e}, '') END"
        else:
            t_expr = t_fallback_expr

        # Expressão de bloco / posição DQL
        b_expr = None
        if design_code == 2:
            rf = str(params.get("row_field") or "Linha").strip()
            cf = str(params.get("col_field") or "Coluna").strip()
            if rf in fset and cf in fset:
                re = _prefixed_id_expr(rf, digit_prefix="L")
                ce = _prefixed_id_expr(cf, digit_prefix="C")
                b_expr = f"CASE WHEN length({re}) > 0 AND length({ce}) > 0 THEN ({re}) || '-' || ({ce}) ELSE '' END"
        elif design_code not in (0, 3):
            bf_col = str(params.get("block_field") or "").strip()
            if not bf_col or bf_col not in fset:
                bf_col = "Bloco" if "Bloco" in fset else ""
            if bf_col and bf_col in fset:
                b_expr = _prefixed_id_expr(bf_col, digit_prefix="B")

        if t_expr and b_expr:
            id_expr = (
                f"CASE WHEN length({t_expr}) > 0 AND length({b_expr}) > 0 "
                f"THEN ({t_expr}) || ' • ' || ({b_expr}) "
                f"WHEN length({t_expr}) > 0 THEN ({t_expr}) ELSE ({b_expr}) END"
            )
        else:
            id_expr = t_expr or b_expr

    if not id_expr:
        if "Rotulo" in fset:
            return "Rotulo", False
        return None, False

    base_m = _resolve_metric_prefix(fnames, metric_name=metric_name, variables=params.get("variables"))
    line1 = id_expr
    if base_m and f"{base_m}_Med" in fset:
        qm = _q_expr_lit(f"{base_m}_Med")
        med_expr = (
            f"CASE WHEN attribute('{qm}') IS NOT NULL THEN ' (' || "
            f"replace(CASE WHEN abs(attribute('{qm}')) >= 10 THEN format_number(attribute('{qm}'), 1) "
            f"ELSE format_number(attribute('{qm}'), 3) END, '.', ',') || ')' ELSE '' END"
        )
        line1 = f"({id_expr}) || ({med_expr})"

    line2 = None
    if base_m and all(f"{base_m}_{s}" in fset for s in ("P_Alto", "P_Medio", "P_Baixo")):
        qa = _q_expr_lit(f"{base_m}_P_Alto")
        qm2 = _q_expr_lit(f"{base_m}_P_Medio")
        qb = _q_expr_lit(f"{base_m}_P_Baixo")
        line2 = (
            f"CASE WHEN attribute('{qa}') IS NOT NULL THEN "
            f"'A:' || format_number(attribute('{qa}'), 0) || '% M:' || "
            f"format_number(attribute('{qm2}'), 0) || '% B:' || "
            f"format_number(attribute('{qb}'), 0) || '%' ELSE '' END"
        )
    elif "Dan_Cont" in fset and "Dan_Pct" in fset:
        line2 = (
            "CASE WHEN attribute('Dan_Cont') IS NOT NULL THEN "
            "'Focos:' || to_string(attribute('Dan_Cont')) || ' Cob:' || "
            "replace(format_number(attribute('Dan_Pct'), 1), '.', ',') || '%' ELSE '' END"
        )

    if line2:
        full_expr = f"CASE WHEN length({line2}) > 0 THEN ({line1}) || '\\n' || ({line2}) ELSE ({line1}) END"
        return full_expr, True
    return line1, True


def _safe_label_expression(fnames, metric_name=None, allow_rotulo=True):
    """Monta expressão QGIS segura usando attribute(...) sem falhar se colunas opcionais não existirem."""
    if allow_rotulo and "Rotulo" in fnames:
        return "Rotulo", False
    if metric_name and f"{metric_name}_Med" in fnames:
        safe_m = _q_expr_lit(metric_name)
        expr = (
            "coalesce(to_string(attribute('Tratamento')), to_string(attribute('Talhao')), to_string(attribute('Codigo')), '') "
            "|| '\\n' || replace(format_number(attribute('" + safe_m + "_Med'), 3), '.', ',')"
        )
        return expr, True
    if "Tratamento" in fnames:
        return "coalesce(to_string(attribute('Tratamento')), to_string(attribute('Codigo')), '')", True
    if "Talhao" in fnames:
        return "coalesce(to_string(attribute('Talhao')), to_string(attribute('Codigo')), '')", True
    if "Codigo" in fnames:
        return "to_string(attribute('Codigo'))", True
    return None, False


def _is_polygon_vector_layer(vlayer):
    if not vlayer or not vlayer.isValid():
        return False
    poly_geom = _resolve_enum_chain((Qgis, "GeometryType.Polygon"))
    try:
        if poly_geom is not None and vlayer.geometryType() == poly_geom:
            return True
    except Exception:
        pass
    try:
        return int(vlayer.geometryType()) == 2
    except Exception:
        return False


def _quantile_sorted(values, q=0.25):
    if not values:
        return 0.0
    s = sorted(values)
    idx = max(0.0, min(float(len(s) - 1), float(q) * float(len(s) - 1)))
    lo = int(math.floor(idx))
    hi = int(math.ceil(idx))
    if lo == hi:
        return float(s[lo])
    frac = idx - lo
    return float(s[lo]) * (1.0 - frac) + float(s[hi]) * frac


def _sample_rendered_label_shape(vlayer, lbl_field, is_expr, max_features=60):
    """Amostra até max_features feições para medir (max_lines, max_chars) do rótulo real."""
    fallback = (2, 17)
    if not vlayer or not vlayer.isValid() or not lbl_field:
        return fallback

    max_lines = 0
    max_chars = 0
    expr = None
    ctx = None
    if is_expr:
        try:
            expr = QgsExpression(str(lbl_field))
            ctx = QgsExpressionContext()
            ctx.appendScopes(QgsExpressionContextUtils.globalProjectLayerScopes(vlayer))
            if expr.hasParserError():
                return fallback
        except Exception:
            return fallback

    fnames = set(vlayer.fields().names())
    try:
        for i, ft in enumerate(vlayer.getFeatures()):
            if i >= int(max_features):
                break
            txt = ""
            if is_expr and expr is not None and ctx is not None:
                ctx.setFeature(ft)
                val = expr.evaluate(ctx)
                txt = "" if val is None else str(val)
            elif lbl_field in fnames:
                val = ft[lbl_field]
                txt = "" if val is None else str(val)
            txt = txt.strip()
            if not txt:
                continue
            lns = [ln for ln in txt.splitlines() if ln.strip() != ""]
            if not lns:
                continue
            max_lines = max(max_lines, len(lns))
            max_chars = max(max_chars, max(len(ln) for ln in lns))
    except Exception:
        return fallback

    if max_lines <= 0 or max_chars <= 0:
        return fallback
    return max(1, max_lines), max(3, max_chars)


def _analyze_oriented_plot_geometry(vlayer):
    """Analisa dimensões reais (largura, comprimento, razão de aspecto e inclinação) via orientedMinimumBoundingBox."""
    short_widths = []
    long_lengths = []
    bb_widths = []
    bb_heights = []
    aspects = []
    abs_tilts = []

    if vlayer and vlayer.isValid():
        try:
            for i, ft in enumerate(vlayer.getFeatures()):
                if i >= 300:
                    break
                g = ft.geometry()
                if not g or g.isEmpty():
                    continue
                bb = g.boundingBox()
                if bb.width() <= 0.0 or bb.height() <= 0.0:
                    continue
                bb_widths.append(float(bb.width()))
                bb_heights.append(float(bb.height()))

                short_mu = min(float(bb.width()), float(bb.height()))
                long_mu = max(float(bb.width()), float(bb.height()))
                ombb_ang = 0.0 if float(bb.height()) >= float(bb.width()) else 90.0
                try:
                    _ombb_g, _area, ang, ow, oh = g.orientedMinimumBoundingBox()
                    if ow > 0.0 and oh > 0.0:
                        if ow <= oh:
                            short_mu, long_mu = float(ow), float(oh)
                            ombb_ang = float(ang)
                        else:
                            short_mu, long_mu = float(oh), float(ow)
                            ombb_ang = (float(ang) + 90.0) % 180.0
                except Exception:
                    pass

                rot_deg = (ombb_ang % 180.0) - 90.0
                short_widths.append(short_mu)
                long_lengths.append(long_mu)
                aspects.append(long_mu / max(1e-12, short_mu))
                abs_tilts.append(abs(rot_deg))
        except Exception:
            pass

    if not short_widths:
        return {
            "short_mu": 0.0,
            "long_mu": 0.0,
            "bb_w_mu": 0.0,
            "bb_h_mu": 0.0,
            "med_aspect": 1.0,
            "med_tilt": 0.0,
            "use_rotation": False,
        }

    med_aspect = _quantile_sorted(aspects, 0.5)
    med_tilt = _quantile_sorted(abs_tilts, 0.5)
    use_rot = bool(
        (med_aspect >= 1.28 and 10.0 <= med_tilt <= 80.0)
        or (med_aspect >= 1.85 and med_tilt > 80.0)
    )
    return {
        "short_mu": _quantile_sorted(short_widths, 0.25),
        "long_mu": _quantile_sorted(long_lengths, 0.25),
        "bb_w_mu": _quantile_sorted(bb_widths, 0.25),
        "bb_h_mu": _quantile_sorted(bb_heights, 0.25),
        "med_aspect": med_aspect,
        "med_tilt": med_tilt,
        "use_rotation": use_rot,
    }


def compute_optimal_plot_label_point_size(
    vlayer,
    view_extent=None,
    target_w_mm=193.5,
    target_h_mm=183.5,
    n_lines=2,
    n_chars=17,
    min_pt=2.8,
    max_pt=7.2,
    geom_info=None,
):
    """Calcula o tamanho de fonte em pontos (pt) a partir das dimensões orientadas reais de cada parcela."""
    if not vlayer or not vlayer.isValid():
        return round(min(max_pt, 6.2), 2), 18.0, 18.0

    gi = geom_info if isinstance(geom_info, dict) else _analyze_oriented_plot_geometry(vlayer)
    if gi.get("short_mu", 0.0) <= 0.0 or gi.get("long_mu", 0.0) <= 0.0:
        return round(min(max_pt, 6.2), 2), 18.0, 18.0

    ext = view_extent if (view_extent is not None and not view_extent.isEmpty()) else vlayer.extent()
    if ext is None or ext.isEmpty() or ext.width() <= 0.0 or ext.height() <= 0.0:
        return round(min(max_pt, 6.2), 2), 18.0, 18.0

    ext_w = float(ext.width())
    ext_h = float(ext.height())
    if view_extent is None:
        ext_w *= 1.12
        ext_h *= 1.12

    mm_per_mu = min(float(target_w_mm) / max(1e-12, ext_w), float(target_h_mm) / max(1e-12, ext_h))
    short_mm = gi["short_mu"] * mm_per_mu
    long_mm = gi["long_mu"] * mm_per_mu

    if gi.get("use_rotation"):
        usable_w_mm = max(1.4, long_mm * 0.80)
        usable_h_mm = max(1.2, short_mm * 0.72)
    else:
        eff_w_mu = min(gi["bb_w_mu"], gi["long_mu"])
        eff_h_mu = min(gi["bb_h_mu"], gi["long_mu"])
        if gi.get("med_tilt", 0.0) >= 10.0:
            cap_mu = gi["short_mu"] * 1.15
            if eff_w_mu > cap_mu and eff_h_mu > cap_mu:
                eff_w_mu = cap_mu
                eff_h_mu = cap_mu
        usable_w_mm = max(1.4, eff_w_mu * mm_per_mu * 0.80)
        usable_h_mm = max(1.2, eff_h_mu * mm_per_mu * 0.72)

    pt_w = usable_w_mm / (max(3, int(n_chars)) * 0.58 * 0.35278)
    pt_h = usable_h_mm / (max(1, int(n_lines)) * 1.28 * 0.35278)
    opt_pt = max(float(min_pt), min(float(max_pt), min(pt_w, pt_h)))
    return round(opt_pt, 2), short_mm, long_mm


def configure_plot_layer_labeling(
    vlayer,
    metric_name=None,
    view_extent=None,
    target_w_mm=200.0,
    target_h_mm=165.0,
    preserve_existing_field=False,
    label_context=None,
):
    """Configura rotulagem transparente com halo fino, alinhamento orientado e identificação + classes compactas."""
    if not _is_polygon_vector_layer(vlayer):
        return False

    fnames = list(vlayer.fields().names())
    lbl_field, is_expr = None, False
    if preserve_existing_field and vlayer.labeling() is not None:
        try:
            old_s = vlayer.labeling().settings()
            old_fn = str(old_s.fieldName or "").strip() if old_s is not None else ""
            # Mantém apenas fórmulas personalizadas pelo usuário; rótulos padrão/legados evoluem para o formato v0.32.1
            if old_fn and old_fn != "Rotulo" and "attribute('" not in old_fn:
                lbl_field = old_fn
                is_expr = bool(old_s.isExpression)
        except Exception:
            lbl_field, is_expr = None, False

    if not lbl_field:
        lbl_field, is_expr = build_compact_plot_label_expression(
            vlayer, metric_name=metric_name, label_context=label_context
        )
    if not lbl_field:
        return False

    geom_info = _analyze_oriented_plot_geometry(vlayer)
    n_lines, n_chars = _sample_rendered_label_shape(vlayer, lbl_field, is_expr)

    opt_pt, _short_mm, _long_mm = compute_optimal_plot_label_point_size(
        vlayer,
        view_extent=view_extent,
        target_w_mm=target_w_mm,
        target_h_mm=target_h_mm,
        n_lines=n_lines,
        n_chars=n_chars,
        geom_info=geom_info,
    )

    ls = QgsPalLayerSettings()
    ls.fieldName = lbl_field
    ls.isExpression = bool(is_expr)
    ls.enabled = True

    over_pt = _resolve_enum_chain(
        (QgsPalLayerSettings, "Placement.OverPoint"),
        (QgsPalLayerSettings, "OverPoint"),
    )
    if over_pt is not None:
        try:
            ls.placement = over_pt
        except Exception:
            pass
    try:
        ls.centroidWhole = True
        ls.centroidInside = True
    except Exception:
        pass

    multi_center = _resolve_enum_chain(
        (QgsPalLayerSettings, "MultiLineAlign.MultiCenter"),
        (QgsPalLayerSettings, "MultiCenter"),
    )
    target_align = multi_center if multi_center is not None else LABEL_MULTILINE_LEFT
    if target_align is not None:
        try:
            ls.multilineAlign = target_align
        except Exception:
            pass

    try:
        ls.displayAll = True
    except Exception:
        pass
    try:
        ls.obstacle = False
    except Exception:
        pass
    try:
        ps = ls.placementSettings()
        ov_allow = _resolve_enum_chain((Qgis, "LabelOverlapHandling.AllowOverlapIfRequired"))
        if ov_allow is not None and hasattr(ps, "setOverlapHandling"):
            ps.setOverlapHandling(ov_allow)
        if hasattr(ps, "setAllowDegradedPlacement"):
            ps.setAllowDegradedPlacement(True)
        ls.setPlacementSettings(ps)
    except Exception:
        pass

    use_rot = bool(geom_info.get("use_rotation"))
    has_xy_cols = ("Label_X" in fnames and "Label_Y" in fnames)
    if has_xy_cols or use_rot:
        props = QgsPropertyCollection("lbl_props")

        def _set_pal_prop(prop_key, qprop):
            try:
                attr = getattr(QgsPalLayerSettings, prop_key, None)
                if attr is None and hasattr(QgsPalLayerSettings, "Property"):
                    attr = getattr(QgsPalLayerSettings.Property, prop_key, None)
                if attr is not None:
                    props.setProperty(attr, qprop)
            except Exception:
                pass

        if has_xy_cols:
            _set_pal_prop("PositionX", QgsProperty.fromField("Label_X"))
            _set_pal_prop("PositionY", QgsProperty.fromField("Label_Y"))
        elif use_rot:
            _set_pal_prop("PositionX", QgsProperty.fromExpression("x(point_on_surface($geometry))"))
            _set_pal_prop("PositionY", QgsProperty.fromExpression("y(point_on_surface($geometry))"))

        _set_pal_prop("Hali", QgsProperty.fromValue("Center"))
        _set_pal_prop("Vali", QgsProperty.fromValue("Half"))
        _set_pal_prop("AlwaysShow", QgsProperty.fromValue(True))
        if use_rot:
            _set_pal_prop(
                "LabelRotation",
                QgsProperty.fromExpression(
                    "(main_angle($geometry) - floor(main_angle($geometry) / 180.0) * 180.0) - 90.0"
                ),
            )
        ls.setDataDefinedProperties(props)

    tf = QgsTextFormat()
    fnt = QFont("DejaVu Sans")
    fnt.setBold(opt_pt >= 3.6)
    fnt.setPointSizeF(opt_pt)
    tf.setFont(fnt)
    pts_unit = _resolve_enum_chain(
        (QgsUnitTypes, "RenderUnit.Points"),
        (QgsUnitTypes, "RenderPoints"),
    )
    if pts_unit is not None:
        try:
            tf.setSizeUnit(pts_unit)
        except Exception:
            pass
    tf.setSize(opt_pt)
    tf.setColor(QColor("#111111"))

    bf = QgsTextBufferSettings()
    bf.setEnabled(True)
    bf.setSize(0.68 if opt_pt >= 4.5 else 0.48)
    bf.setColor(QColor("#FFFFFF"))
    try:
        bf.setOpacity(0.88)
    except Exception:
        pass
    tf.setBuffer(bf)

    # Sem retângulo branco opaco: limpa qualquer fundo herdado para exibir o mapa do índice integralmente
    try:
        bg = QgsTextBackgroundSettings()
        bg.setEnabled(False)
        tf.setBackground(bg)
    except Exception:
        pass

    ls.setFormat(tf)
    vlayer.setLabeling(QgsVectorLayerSimpleLabeling(ls))
    vlayer.setLabelsEnabled(True)
    return True


def apply_plot_summary_style(vlayer, metric_name=None, enable_labels=True):
    if not vlayer or not vlayer.isValid():
        return
    configure_fast_layer_rendering(vlayer)
    sym = QgsFillSymbol.createSimple({
        "color": "55,58,104,12",
        "outline_color": "#373A68",
        "outline_width": "0.60",
        "outline_width_unit": "MM",
    })
    vlayer.setRenderer(QgsSingleSymbolRenderer(sym))

    if enable_labels:
        ok = configure_plot_layer_labeling(
            vlayer,
            metric_name=metric_name,
            view_extent=None,
            target_w_mm=200.0,
            target_h_mm=165.0,
            preserve_existing_field=False,
        )
        if not ok:
            vlayer.setLabelsEnabled(False)
    else:
        vlayer.setLabelsEnabled(False)

    vlayer.triggerRepaint()


def apply_categorized_plot_style(vlayer, field_name=None, enable_labels=True):
    """Aplica simbologia categorizada por Tratamento ou Talhao (preservando transparência do mapa de fundo)."""
    if not vlayer or not vlayer.isValid():
        return
    fnames = vlayer.fields().names()
    target = field_name
    if not target or target not in fnames:
        for cand in ("Tratamento", "Talhao", "Zona_Manejo", "Bloco"):
            if cand in fnames:
                target = cand
                break
    if not target:
        apply_plot_summary_style(vlayer, enable_labels=enable_labels)
        return

    uniq_vals = sorted({str(ft[target]).strip() for ft in vlayer.getFeatures() if ft[target] is not None and str(ft[target]).strip() != ""})
    categories = []
    for idx, val in enumerate(uniq_vals):
        hex_c = _CATEGORICAL_PALETTE[idx % len(_CATEGORICAL_PALETTE)]
        qc = QColor(hex_c)
        sym = QgsFillSymbol.createSimple({
            "color": f"{qc.red()},{qc.green()},{qc.blue()},58",
            "outline_color": hex_c,
            "outline_width": "0.70",
            "outline_width_unit": "MM",
        })
        categories.append(QgsRendererCategory(val, sym, val))

    if categories:
        apply_plot_summary_style(vlayer, enable_labels=enable_labels)
        vlayer.setRenderer(QgsCategorizedSymbolRenderer(target, categories))
        vlayer.triggerRepaint()


def bilerp_pt(p1, p2, p3, p4, u, v):
    top_x = (1.0 - u) * p1.x() + u * p2.x()
    top_y = (1.0 - u) * p1.y() + u * p2.y()
    bot_x = (1.0 - u) * p4.x() + u * p3.x()
    bot_y = (1.0 - u) * p4.y() + u * p3.y()
    return QgsPointXY((1.0 - v) * top_x + v * bot_x, (1.0 - v) * top_y + v * bot_y)


def build_design_fields(area_mode=AREA_MODE_TALHAO, include_factors=False, trat_nature="Qualitativo"):
    """Constrói QgsFields para Modo TALHAO (1 — padrão, sem Bloco/Tratamento) ou Modo EXPERIMENTO (0).

    Em Modo EXPERIMENTO (v0.50+), inclui colunas retrocompativeis de natureza/dose
    (Trat_Tipo, Dose_Val, Dose_Unid e, com include_factors=True, FatorA/B_Tipo/Val/Unid).
    """
    flds = QgsFields()
    if int(area_mode) == AREA_MODE_TALHAO:
        spec = [
            ("Plot_ID", "int"),
            ("Talhao", "string"),
            ("Cultivar", "string"),
            ("Safra", "string"),
            ("Zona_Manejo", "string"),
            ("Area_ha", "double"),
            ("Codigo", "string"),
        ]
    else:
        spec = [
            ("Plot_ID", "int"),
            ("Linha", "int"),
            ("Coluna", "int"),
            ("Bloco", "string"),
            ("Tratamento", "string"),
            ("Trat_Cod", "string"),
            ("Trat_Tipo", "string"),
            ("Dose_Val", "double"),
            ("Dose_Unid", "string"),
            ("Codigo", "string"),
            ("Area_ha", "double"),
        ]
        if include_factors:
            spec.extend([
                ("Fator_A", "string"),
                ("Fator_B", "string"),
                ("FatorA_Tipo", "string"),
                ("FatorA_Val", "double"),
                ("FatorA_Unid", "string"),
                ("FatorB_Tipo", "string"),
                ("FatorB_Val", "double"),
                ("FatorB_Unid", "string"),
            ])

    for n, k in spec:
        flds.append(make_qgs_field(n, k))
    return flds


def generate_latin_square_matrix(k, seed=None):
    """Gera matriz k x k de Quadrado Latino casualizado (permutação de linhas, colunas e rótulos)."""
    n = max(2, int(k))
    rng = random.Random(seed) if (seed is not None and int(seed) > 0) else random.Random()
    base = [[(r + c) % n for c in range(n)] for r in range(n)]
    row_perm = list(range(n))
    col_perm = list(range(n))
    sym_perm = list(range(n))
    rng.shuffle(row_perm)
    rng.shuffle(col_perm)
    rng.shuffle(sym_perm)
    return [[f"T{sym_perm[base[r][c]] + 1:02d}" for c in col_perm] for r in row_perm]


def assign_block_treat(pid, r_idx, c_idx, nr, nc, n_treats, rand_mode, rng_cache, rng=None):
    nt = max(1, int(n_treats))
    blk = f"B{r_idx:02d}"
    rgen = rng if rng is not None else random
    if rand_mode == 1:
        if r_idx not in rng_cache:
            pool = [f"T{(i % nt) + 1:02d}" for i in range(nc)]
            rgen.shuffle(pool)
            rng_cache[r_idx] = pool
        pos = min(max(0, c_idx - 1), len(rng_cache[r_idx]) - 1)
        trt = rng_cache[r_idx][pos]
    else:
        trt = f"T{((pid - 1) % nt) + 1:02d}"
    return blk, trt, f"P{pid:03d}_{blk}_{trt}"


def generate_bilinear_grid(
    p1, p2, p3, p4, nr, nc, bx, by, serp, n_treats, rand_mode, flds, sink,
    area_mode=AREA_MODE_TALHAO, seed=None, crs=None, include_factors=False,
    trat_nature="Qualitativo", dose_values=None, dose_unit="",
):
    w_top = math.hypot(p2.x() - p1.x(), p2.y() - p1.y())
    w_bot = math.hypot(p3.x() - p4.x(), p3.y() - p4.y())
    h_left = math.hypot(p4.x() - p1.x(), p4.y() - p1.y())
    h_right = math.hypot(p3.x() - p2.x(), p3.y() - p2.y())
    avg_w = max(1e-3, (w_top + w_bot) / 2.0)
    avg_h = max(1e-3, (h_left + h_right) / 2.0)

    du_buf = (bx / 2.0) / avg_w
    dv_buf = (by / 2.0) / avg_h
    pid = 1
    rng_cache = {}
    rng = random.Random(int(seed)) if (seed is not None and int(seed) > 0) else random.Random()
    fnames = flds.names()

    is_quant = str(trat_nature or "").strip().lower().startswith("quant")
    parsed_doses = parse_dose_values(dose_values) if dose_values is not None else []
    clean_unit = str(dose_unit or "").strip() if is_quant else ""
    eff_n_treats = len(parsed_doses) if (is_quant and parsed_doses) else max(1, int(n_treats))

    for r in range(nr):
        v0 = (r / float(nr)) + dv_buf
        v1 = ((r + 1) / float(nr)) - dv_buf
        if v1 <= v0:
            v0, v1 = r / float(nr), (r + 1) / float(nr)
        cs = range(nc) if (not serp or r % 2 == 0) else range(nc - 1, -1, -1)
        for c in cs:
            u0 = (c / float(nc)) + du_buf
            u1 = ((c + 1) / float(nc)) - du_buf
            if u1 <= u0:
                u0, u1 = c / float(nc), (c + 1) / float(nc)
            c1 = bilerp_pt(p1, p2, p3, p4, u0, v0)
            c2 = bilerp_pt(p1, p2, p3, p4, u1, v0)
            c3 = bilerp_pt(p1, p2, p3, p4, u1, v1)
            c4 = bilerp_pt(p1, p2, p3, p4, u0, v1)
            g = QgsGeometry.fromPolygonXY([[c1, c2, c3, c4, c1]])
            area_ha = compute_feature_area_ha(g, crs=crs)
            ft = QgsFeature(flds)
            ft.setGeometry(g)

            if int(area_mode) == AREA_MODE_TALHAO:
                t_lbl = f"Talhao_{pid:02d}"
                cod = f"TAL_{pid:03d}"
                vals_map = {
                    "Plot_ID": pid,
                    "Talhao": t_lbl,
                    "Cultivar": "",
                    "Safra": "",
                    "Zona_Manejo": "",
                    "Area_ha": area_ha,
                    "Codigo": cod,
                }
            else:
                blk, trt_cod, cod = assign_block_treat(
                    pid, r + 1, c + 1, nr, nc, eff_n_treats, rand_mode, rng_cache, rng=rng
                )
                if is_quant and parsed_doses:
                    try:
                        t_idx = max(0, int(re.sub(r"\D+", "", trt_cod) or "1") - 1)
                    except Exception:
                        t_idx = (pid - 1) % len(parsed_doses)
                    dose_v = float(parsed_doses[t_idx % len(parsed_doses)])
                    trt_display = format_dose_label(dose_v, clean_unit)
                    t_tipo = "Quantitativo"
                    d_val = dose_v
                    d_unid = clean_unit
                else:
                    trt_display = trt_cod
                    t_tipo = "Qualitativo"
                    d_val = None
                    d_unid = ""

                vals_map = {
                    "Plot_ID": pid,
                    "Linha": r + 1,
                    "Coluna": c + 1,
                    "Bloco": blk,
                    "Tratamento": trt_display,
                    "Trat_Cod": trt_cod,
                    "Trat_Tipo": t_tipo,
                    "Dose_Val": d_val,
                    "Dose_Unid": d_unid,
                    "Codigo": cod,
                    "Area_ha": area_ha,
                    "Fator_A": "",
                    "Fator_B": "",
                    "FatorA_Tipo": "",
                    "FatorA_Val": None,
                    "FatorA_Unid": "",
                    "FatorB_Tipo": "",
                    "FatorB_Val": None,
                    "FatorB_Unid": "",
                }
            ft.setAttributes([vals_map.get(fn) for fn in fnames])
            sink.addFeature(ft)
            pid += 1
