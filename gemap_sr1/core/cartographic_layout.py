# -*- coding: utf-8 -*-
"""Gerador nativo de PDF Cartográfico Multipáginas (300 DPI) via QgsPrintLayout.

Página 1 (A4 Paisagem 297 x 210 mm): Prancha cartográfica completa (mapa, grade, seta norte SVG,
barra de escala, legenda manual e carimbo institucional GEMAP/CCA/Unioeste).
Páginas 2..N (A4 Retrato 210 x 297 mm): Laudo técnico-estatístico vetorial usando exclusivamente
QgsLayoutItemTextTable + QgsLayoutFrame + QgsLayoutItemPicture (nunca QgsLayoutItemHtml).
"""
import glob
import json
import math
import os

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor, QFont
from qgis.core import (
    Qgis,
    QgsApplication,
    QgsFillSymbol,
    QgsLayoutExporter,
    QgsLayoutFrame,
    QgsLayoutItemLabel,
    QgsLayoutItemLegend,
    QgsLayoutItemMap,
    QgsLayoutItemMapGrid,
    QgsLayoutItemPage,
    QgsLayoutItemPicture,
    QgsLayoutItemScaleBar,
    QgsLayoutItemShape,
    QgsLayoutItemTextTable,
    QgsLayoutPoint,
    QgsLayoutSize,
    QgsLayoutTable,
    QgsLayoutTableColumn,
    QgsLayoutTableStyle,
    QgsLegendStyle,
    QgsMapLayerLegendUtils,
    QgsPrintLayout,
    QgsProject,
    QgsRectangle,
    QgsTextFormat,
    QgsUnitTypes,
)

from .locale_br import fmt_br, fmt_p_br, localize_decimal_text
from .qt_compat import _resolve_enum_chain
from .raster_ops import format_date_display_pt, format_iso_datetime_pt
from .report_bundle import resolve_raster_source_and_qa
from .vector_ops import configure_plot_layer_labeling, infer_vector_area_mode
from .version import INSTITUTION_SHORT, PLUGIN_TITLE, ZENODO_DOI
from .workflow_specs import resolve_index_technical_info

try:
    from .assumption_alerts import build_assumption_alerts
except Exception:
    build_assumption_alerts = None


_MM = _resolve_enum_chain(
    (QgsUnitTypes, "LayoutUnit.LayoutMillimeters"),
    (QgsUnitTypes, "LayoutMillimeters"),
)
_ORIENT_LANDSCAPE = _resolve_enum_chain(
    (QgsLayoutItemPage, "Orientation.Landscape"),
    (QgsLayoutItemPage, "Landscape"),
)
_ORIENT_PORTRAIT = _resolve_enum_chain(
    (QgsLayoutItemPage, "Orientation.Portrait"),
    (QgsLayoutItemPage, "Portrait"),
)
_SHAPE_RECT = _resolve_enum_chain(
    (QgsLayoutItemShape, "Shape.Rectangle"),
    (QgsLayoutItemShape, "Rectangle"),
)
_ALIGN_CENTER = _resolve_enum_chain((Qt, "AlignmentFlag.AlignCenter"), (Qt, "AlignCenter"))
_ALIGN_LEFT = _resolve_enum_chain((Qt, "AlignmentFlag.AlignLeft"), (Qt, "AlignLeft"))
_ALIGN_RIGHT = _resolve_enum_chain((Qt, "AlignmentFlag.AlignRight"), (Qt, "AlignRight"))
_ALIGN_VCENTER = _resolve_enum_chain((Qt, "AlignmentFlag.AlignVCenter"), (Qt, "AlignVCenter"))


def _mm_pt(x, y):
    return QgsLayoutPoint(float(x), float(y), _MM)


def _mm_sz(w, h):
    return QgsLayoutSize(float(w), float(h), _MM)


def _find_plugin_icon(plugin_dir=None):
    base = plugin_dir or os.path.dirname(os.path.dirname(__file__))
    for rel in (os.path.join("resources", "icon.png"), "icon.png"):
        p = os.path.join(base, rel)
        if os.path.isfile(p):
            return p
    return None


def _find_north_arrow_svg():
    try:
        for svg_dir in QgsApplication.svgPaths():
            if not svg_dir or not os.path.isdir(svg_dir):
                continue
            for pat in ("arrows/NorthArrow_02.svg", "arrows/NorthArrow_04.svg", "arrows/NorthArrow_*.svg", "*NorthArrow*.svg"):
                matches = sorted(glob.glob(os.path.join(svg_dir, pat)))
                if matches:
                    return matches[0]
    except Exception:
        pass
    return None


def _nice_grid_interval(span):
    s = abs(float(span or 0.0))
    if s <= 1e-9:
        return 1.0
    raw = s / 4.0
    exp = math.floor(math.log10(raw))
    base = raw / (10.0 ** exp)
    if base <= 1.5:
        nice = 1.0
    elif base <= 3.0:
        nice = 2.0
    elif base <= 7.0:
        nice = 5.0
    else:
        nice = 10.0
    return nice * (10.0 ** exp)


def _fmt_num(val, dec=4):
    if val is None or isinstance(val, bool):
        return "-"
    try:
        fv = float(val)
        if not math.isfinite(fv):
            return "-"
        return fmt_br(fv, decimals=dec, default="-")
    except Exception:
        return localize_decimal_text(str(val))


def _fmt_signed(val, dec=2, suffix=""):
    if val is None or isinstance(val, bool):
        return "-"
    try:
        fv = float(val)
        if not math.isfinite(fv):
            return "-"
        sign = "+" if fv > 0.0 else ("-" if fv < 0.0 else "")
        return f"{sign}{fmt_br(abs(fv), decimals=dec, default='-')}{suffix}"
    except Exception:
        return "-"


def _fmt_p(val):
    return fmt_p_br(val, default="-")


def _fmt_p_eq(val):
    s = fmt_p_br(val, default="-")
    if s.startswith("<"):
        return f"p {s}"
    return f"p = {s}"


def _is_p_below(val, threshold=0.05):
    if val is None or isinstance(val, bool):
        return False
    try:
        fv = float(val)
        return math.isfinite(fv) and fv < float(threshold)
    except Exception:
        return False


def _fmt_gsd_pt(gsd_m):
    if gsd_m is None:
        return "N/D"
    try:
        fv = float(gsd_m)
        if not math.isfinite(fv) or fv <= 0.0:
            return "N/D"
        if fv < 1.0:
            return f"{fmt_br(fv * 100.0, decimals=2)} cm/px"
        return f"{fmt_br(fv, decimals=2)} m/px"
    except Exception:
        return "N/D"


def _fmt_pct_pt(val, dec=1):
    if val is None:
        return "N/D"
    try:
        fv = float(val)
        if not math.isfinite(fv):
            return "N/D"
        return f"{fmt_br(fv, decimals=dec)}%"
    except Exception:
        return "N/D"


def _resolve_classification_k_and_bounds(bundle, raster_source=None):
    """Obtém o multiplicador k (Média ± k·DP) ou limiares manuais usados na classificação A/M/B."""
    k_val = None
    manual_bounds = None

    def _inspect_dict(d):
        nonlocal k_val, manual_bounds
        if not isinstance(d, dict):
            return
        if k_val is None:
            for key in ("k_std", "std_multiplier", "class_k", "zone_k"):
                v = d.get(key)
                if v is not None and not isinstance(v, bool):
                    try:
                        fv = float(v)
                        if math.isfinite(fv) and fv > 0.0:
                            k_val = fv
                            break
                    except Exception:
                        pass
        if manual_bounds is None:
            mb = d.get("manual_bounds") or d.get("class_bounds")
            if isinstance(mb, (list, tuple)) and len(mb) == 2:
                try:
                    lo, hi = float(mb[0]), float(mb[1])
                    if math.isfinite(lo) and math.isfinite(hi) and lo < hi:
                        manual_bounds = (lo, hi)
                except Exception:
                    pass

    prov = (bundle or {}).get("provenance") or {}
    _inspect_dict(prov.get("processing_params"))
    _inspect_dict(prov)

    res = (bundle or {}).get("results")
    if isinstance(res, list):
        for item in res:
            _inspect_dict(item)
            if k_val is not None or manual_bounds is not None:
                break
    elif isinstance(res, dict):
        _inspect_dict(res)

    if k_val is None and manual_bounds is None and isinstance(raster_source, dict):
        mpath = raster_source.get("manifest_json")
        if mpath and os.path.isfile(str(mpath)):
            try:
                with open(mpath, "r", encoding="utf-8") as fh:
                    mdata = json.load(fh)
                if isinstance(mdata, dict):
                    _inspect_dict((mdata.get("provenance") or {}).get("processing_params"))
                    _inspect_dict(mdata)
            except Exception:
                pass

    if k_val is None:
        k_val = 0.5
    return k_val, manual_bounds


def _build_label_guide_lines(bundle, raster_source=None):
    """Monta as 3 linhas compactas do quadro 'COMO LER OS RÓTULOS NO MAPA' na Página 1."""
    k_val, manual_bounds = _resolve_classification_k_and_bounds(bundle, raster_source=raster_source)
    line1 = "Rótulo: ID (Média) e classes A / M / B (%) na unidade."
    if manual_bounds is not None:
        lo_s = fmt_br(manual_bounds[0], decimals=2)
        hi_s = fmt_br(manual_bounds[1], decimals=2)
        line2 = f"Baixo (B): < {lo_s} | Médio (M): {lo_s}–{hi_s} | Alto (A): > {hi_s}"
    else:
        dec_k = 1 if abs(k_val - round(k_val, 1)) < 1e-6 else 2
        k_s = fmt_br(k_val, decimals=dec_k)
        line2 = f"Baixo: < Média−{k_s}·DP | Médio: ±{k_s}·DP | Alto: > Média+{k_s}·DP"
    line3 = "Solo (%): fração exposta/suprimida pela máscara de Otsu."
    return [line1, line2, line3]


def _collect_assumption_alerts(res, kind=""):
    """Obtém a lista de alertas de pressupostos/parâmetros para um resultado (já em pt-BR)."""
    if not isinstance(res, dict):
        return []
    existing = res.get("assumption_alerts")
    if isinstance(existing, list) and existing:
        return [a for a in existing if isinstance(a, dict) and str(a.get("text") or "").strip()]
    if build_assumption_alerts is not None:
        try:
            return build_assumption_alerts(res, kind=kind)
        except Exception:
            return []
    return []


def _truncate_txt(txt, max_len):
    s = str(txt or "").strip()
    if len(s) <= int(max_len):
        return s
    return s[: max(1, int(max_len) - 1)].rstrip() + "…"


def _resolve_bundle_source_and_qa(bundle, vector_layer=None, raster_layer=None):
    """Obtém (raster_source, qa_summary) do bundle, acionando inspeção sob demanda
    em memória caso o bundle venha de uma execução legada sem esses blocos preenchidos."""
    prov = (bundle or {}).get("provenance") or {}
    rs_in = prov.get("raster_source") if isinstance(prov.get("raster_source"), dict) else {}
    qa_in = prov.get("qa_summary") if isinstance(prov.get("qa_summary"), dict) else {}

    has_rs = bool(rs_in.get("sensor_label"))
    has_qa = bool(qa_in.get("status") or qa_in.get("gsd_x_m") is not None)
    if has_rs and has_qa:
        return dict(rs_in), dict(qa_in)

    rs_auto, qa_auto = resolve_raster_source_and_qa(
        vector_layer=vector_layer,
        raster_layer=raster_layer,
        img_date=str((bundle or {}).get("date_tag") or ""),
        index_name=str((bundle or {}).get("index_name") or ""),
    )
    rs_out = dict(rs_auto)
    for k, v in rs_in.items():
        if v not in (None, "", [], {}):
            rs_out[k] = v
    qa_out = dict(qa_auto)
    for k, v in qa_in.items():
        if v not in (None, "", [], {}):
            qa_out[k] = v
    return rs_out, qa_out


def _format_raster_source_compact(rs, max_len=68):
    sensor = str((rs or {}).get("sensor_label") or "").strip()
    src_nm = str((rs or {}).get("source_name") or (rs or {}).get("derived_raster_name") or "").strip()
    if sensor and src_nm and src_nm.lower() not in sensor.lower():
        short_s = sensor
        for redundant in (" (Inspeção Direta)", " (BOA 10000)", " (02D)"):
            short_s = short_s.replace(redundant, "")
        short_s = short_s.strip()
        cand = f"{short_s} ({src_nm})"
        if len(cand) <= int(max_len):
            return cand
        # Preserva o nome do arquivo/cena e compacta o rótulo do sensor quando necessário
        room_s = max(14, int(max_len) - len(src_nm) - 3)
        return _truncate_txt(f"{_truncate_txt(short_s, room_s)} ({src_nm})", max_len)
    txt = sensor or src_nm or "Não informada"
    return _truncate_txt(txt, max_len)


def _build_qa_plate_block(rs, qa, scope):
    """Formata badge de status e 4 linhas compactas para o card QA da Página 1."""
    status = str((qa or {}).get("status") or "info").strip().lower()
    badge_cfg = {
        "ok": ("OK", "#E8F5E9", "#1B5E20"),
        "warn": ("ALERTAS", "#FFF3E0", "#E65100"),
        "error": ("CRÍTICO", "#FFEBEE", "#B71C1C"),
        "info": ("PARCIAL", "#ECEFF1", "#455A64"),
    }
    badge_txt, badge_bg, badge_fg = badge_cfg.get(status, badge_cfg["info"])

    scope_u = str(scope or "").upper()
    unit_lbl = "px/talhão" if ("TALH" in scope_u or "SERIE" in scope_u) else "px/parc."

    n_sc = (qa or {}).get("n_scenes")
    gsd_x = (qa or {}).get("gsd_x_m")
    gsd_min = (qa or {}).get("gsd_min_m")
    gsd_max = (qa or {}).get("gsd_max_m")
    if n_sc and gsd_min is not None and gsd_max is not None and float(gsd_min) > 0 and abs(float(gsd_max) - float(gsd_min)) / float(gsd_min) > 0.05:
        gsd_part = f"GSD: {_fmt_gsd_pt(gsd_min)}–{_fmt_gsd_pt(gsd_max)} ({int(n_sc)} cenas)"
    elif n_sc:
        gsd_part = f"GSD: {_fmt_gsd_pt(gsd_x)} ({int(n_sc)} cenas)"
    else:
        gsd_part = f"GSD: {_fmt_gsd_pt(gsd_x)}"

    est_px = (qa or {}).get("est_px_per_plot")
    if est_px is not None:
        try:
            l1 = f"{gsd_part}  |  ~{float(est_px):.0f} {unit_lbl}"
        except Exception:
            l1 = gsd_part
    else:
        l1 = gsd_part

    b_cnt = (qa or {}).get("band_count") or (rs or {}).get("band_count") or 0
    b_list = (qa or {}).get("discovered_bands") or (rs or {}).get("bands_used") or []
    if b_list:
        b_txt = f"{b_cnt or len(b_list)} ({','.join(str(x) for x in b_list[:5])})"
    elif b_cnt:
        b_txt = f"{int(b_cnt)}"
    else:
        b_txt = "N/D"
    dt_short = str((qa or {}).get("dtype_name") or "N/D").split()[0]
    w_px = int((qa or {}).get("width_px") or 0)
    h_px = int((qa or {}).get("height_px") or 0)
    dim_part = f"  |  {w_px}×{h_px} px" if (w_px > 0 and h_px > 0) else ""
    l2 = f"Bandas: {b_txt}  |  {dt_short}{dim_part}"

    parts3 = [
        f"NoData: {_fmt_pct_pt((qa or {}).get('nodata_pct'))}",
        f"Sat.: {_fmt_pct_pt((qa or {}).get('saturation_pct'))}",
    ]
    if (qa or {}).get("cloud_pct") is not None:
        parts3.append(f"SCL: {_fmt_pct_pt(qa.get('cloud_pct'))}")
    boa_v = (qa or {}).get("boa_offset")
    if boa_v is not None and float(boa_v) < 0:
        parts3.append("BOA -1000")
    l3 = "  |  ".join(parts3)

    warns = (qa or {}).get("warnings") or []
    if warns:
        w_joined = "; ".join(str(w) for w in warns[:2])
        l4 = _truncate_txt(f"Avisos: {w_joined}", 86)
    elif status == "info":
        l4 = _truncate_txt(f"Status: {(qa or {}).get('status_label') or 'Inspeção parcial'}", 86)
    else:
        l4 = "Avisos QA: Nenhum alerta crítico detectado"

    return badge_txt, badge_bg, badge_fg, [l1, l2, l3, l4]


def _add_label(layout, text, x, y, w, h, page_idx, size_pt=9.0, bold=False, color="#1F2937", halign=None, bg_hex=None):
    lbl = QgsLayoutItemLabel(layout)
    lbl.setText(localize_decimal_text(str(text)))
    fnt = QFont("DejaVu Sans", int(round(size_pt)))
    fnt.setPointSizeF(float(size_pt))
    fnt.setBold(bool(bold))
    try:
        tf = QgsTextFormat()
        tf.setFont(fnt)
        tf.setSize(float(size_pt))
        tf.setColor(QColor(color))
        lbl.setTextFormat(tf)
    except Exception:
        lbl.setFont(fnt)
        lbl.setFontColor(QColor(color))
    if halign is not None:
        try:
            lbl.setHAlign(halign)
        except Exception:
            pass
    if bg_hex:
        lbl.setBackgroundEnabled(True)
        lbl.setBackgroundColor(QColor(bg_hex))
    lbl.setMarginX(1.5)
    lbl.setMarginY(1.0)
    layout.addLayoutItem(lbl)
    lbl.attemptMove(_mm_pt(x, y), page=page_idx)
    lbl.attemptResize(_mm_sz(w, h))
    return lbl


def _add_rect(layout, x, y, w, h, page_idx, fill_hex="#FFFFFF", stroke_hex="#CFD8DC", stroke_w="0.3"):
    shp = QgsLayoutItemShape(layout)
    if _SHAPE_RECT is not None:
        shp.setShapeType(_SHAPE_RECT)
    sym = QgsFillSymbol.createSimple({
        "color": fill_hex,
        "outline_color": stroke_hex,
        "outline_width": str(stroke_w),
        "outline_width_unit": "MM",
    })
    shp.setSymbol(sym)
    layout.addLayoutItem(shp)
    shp.attemptMove(_mm_pt(x, y), page=page_idx)
    shp.attemptResize(_mm_sz(w, h))
    return shp


def _make_text_format(size_pt, bold=False, color="#263238", family="DejaVu Sans"):
    """Cria QgsTextFormat padronizado em pontos (pt) na família tipográfica da prancha."""
    tf = QgsTextFormat()
    fnt = QFont(family)
    fnt.setBold(bool(bold))
    fnt.setPointSizeF(float(size_pt))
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
    tf.setSize(float(size_pt))
    tf.setColor(QColor(color))
    return tf


def _apply_standard_legend_typography(leg):
    """Padroniza todas as fontes da legenda no mesmo padrão DejaVu Sans da Prancha Cartográfica."""
    specs = [
        ("Title", 8.2, True, "#373A68"),
        ("Group", 7.4, True, "#263238"),
        ("Subgroup", 7.4, True, "#263238"),
        ("SymbolLabel", 7.2, False, "#263238"),
    ]
    for name, sz, is_bold, col in specs:
        st_enum = _resolve_enum_chain(
            (QgsLegendStyle, f"Style.{name}"),
            (QgsLegendStyle, name),
        )
        if st_enum is None:
            continue
        tf = _make_text_format(sz, bold=is_bold, color=col)
        try:
            rs = leg.rstyle(st_enum)
            if hasattr(rs, "setTextFormat"):
                rs.setTextFormat(tf)
            else:
                leg.setStyleFont(st_enum, tf.font())
                leg.setFontColor(QColor("#263238"))
        except Exception:
            try:
                leg.setStyleFont(st_enum, tf.font())
                leg.setFontColor(QColor("#263238"))
            except Exception:
                pass
    try:
        side_bot = _resolve_enum_chain((QgsLegendStyle, "Side.Bottom"), (QgsLegendStyle, "Bottom"))
        side_top = _resolve_enum_chain((QgsLegendStyle, "Side.Top"), (QgsLegendStyle, "Top"))
        st_title = _resolve_enum_chain((QgsLegendStyle, "Style.Title"), (QgsLegendStyle, "Title"))
        st_sub = _resolve_enum_chain((QgsLegendStyle, "Style.Subgroup"), (QgsLegendStyle, "Subgroup"))
        if st_title is not None and side_bot is not None:
            leg.rstyle(st_title).setMargin(side_bot, 1.5)
        if st_sub is not None and side_top is not None:
            leg.rstyle(st_sub).setMargin(side_top, 1.2)
    except Exception:
        pass
    try:
        leg.setSymbolWidth(5.0)
        leg.setSymbolHeight(3.2)
        leg.setBoxSpace(1.5)
        leg.setBackgroundEnabled(False)
    except Exception:
        pass


def _clean_and_configure_legend_layers(leg, vl, rl, scope, tech_info):
    """Popula a legenda manual com nomes limpos, rampa de 3 decimais e sem subitem 'Banda 1 (Gray)'."""
    root = leg.model().rootGroup()
    root.clear()

    if vl is not None and hasattr(vl, "isValid") and vl.isValid():
        nv = root.addLayer(vl)
        try:
            rnd_nm = type(vl.renderer()).__name__ if vl.renderer() is not None else ""
            if "TALH" in str(scope or "").upper() or (str(scope or "").upper() != "EXPERIMENTAL" and infer_vector_area_mode(vl) == "TALHAO"):
                vec_title = "Limites dos Talhões"
            elif "Categorized" in rnd_nm:
                vec_title = "Tratamentos (Parcelas)"
            else:
                vec_title = "Parcelas Experimentais"
            nv.setCustomProperty("legend/title-label", vec_title)
            if "Categorized" not in rnd_nm:
                QgsMapLayerLegendUtils.setLegendNodeUserLabel(nv, 0, vec_title)
            leg.model().refreshLayerLegend(nv)
        except Exception:
            pass

    if rl is not None and hasattr(rl, "isValid") and rl.isValid():
        # Garante precisão de 3 casas decimais com vírgula decimal (pt-BR) na rampa de cores
        try:
            rnd = rl.renderer()
            if rnd is not None and hasattr(rnd, "shader") and rnd.shader() is not None:
                sf = rnd.shader().rasterShaderFunction()
                if sf is not None:
                    if hasattr(sf, "setLabelPrecision"):
                        sf.setLabelPrecision(3)
                    if hasattr(sf, "legendSettings") and hasattr(sf, "setLegendSettings"):
                        lcfg = sf.legendSettings()
                        if lcfg is not None and lcfg.numericFormat() is not None:
                            nf = lcfg.numericFormat().clone()
                            if hasattr(nf, "setNumberDecimalPlaces"):
                                nf.setNumberDecimalPlaces(3)
                            if hasattr(nf, "setDecimalSeparator"):
                                nf.setDecimalSeparator(",")
                            if hasattr(nf, "setThousandsSeparator"):
                                nf.setThousandsSeparator(".")
                            lcfg.setNumericFormat(nf)
                            sf.setLegendSettings(lcfg)
                    if hasattr(sf, "colorRampItemList") and hasattr(sf, "setColorRampItemList"):
                        items = list(sf.colorRampItemList() or [])
                        changed = False
                        for it in items:
                            old_lbl = str(getattr(it, "label", "") or "")
                            new_lbl = localize_decimal_text(old_lbl)
                            if new_lbl != old_lbl:
                                it.label = new_lbl
                                changed = True
                        if changed:
                            sf.setColorRampItemList(items)
        except Exception:
            pass

        nr = root.addLayer(rl)
        try:
            code = str((tech_info or {}).get("code") or "INDICE")
            if code.startswith("Δ "):
                r_title = f"Mapa {code}"
            elif code in ("Temp °C", "Daninhas", "FCV%"):
                r_title = code
            else:
                r_title = f"Índice {code}"
            nr.setCustomProperty("legend/title-label", r_title)
        except Exception:
            pass
        try:
            nodes_r = leg.model().layerLegendNodes(nr)
            if len(nodes_r) >= 2:
                keep_idxs = []
                for idx_n, nd in enumerate(nodes_r):
                    lbl_low = str(nd.data(0) or "").strip().lower()
                    is_band_hdr = (
                        type(nd).__name__ == "QgsSimpleLegendNode"
                        and ("band " in lbl_low or "banda " in lbl_low)
                    )
                    if not is_band_hdr:
                        keep_idxs.append(idx_n)
                if 0 < len(keep_idxs) < len(nodes_r):
                    QgsMapLayerLegendUtils.setLegendNodeOrder(nr, keep_idxs)
                    leg.model().refreshLayerLegend(nr)
        except Exception:
            pass


def _resolve_layers(project, bundle, vector_layer=None, raster_layer=None):
    vl = vector_layer
    rl = raster_layer
    sc = (bundle or {}).get("spatial_context") or {}
    if project is not None:
        if vl is None and sc.get("vector_layer_id"):
            vl = project.mapLayer(sc["vector_layer_id"])
        if rl is None and sc.get("raster_layer_id"):
            rl = project.mapLayer(sc["raster_layer_id"])
    layers = []
    if vl is not None and hasattr(vl, "isValid") and vl.isValid():
        layers.append(vl)
    if rl is not None and hasattr(rl, "isValid") and rl.isValid():
        layers.append(rl)
    return vl, rl, layers


def _build_page1_cartographic_plate(layout, project, bundle, vector_layer=None, raster_layer=None, plugin_dir=None):
    """Monta a Página 1 (A4 Paisagem 297 x 210 mm): Prancha Cartográfica + Carimbo Institucional."""
    pc = layout.pageCollection()
    page0 = pc.page(0)
    page0.setPageSize("A4", _ORIENT_LANDSCAPE)

    # Moldura externa da prancha
    _add_rect(layout, 6.0, 6.0, 285.0, 198.0, 0, fill_hex="#FFFFFF", stroke_hex="#373A68", stroke_w="0.55")

    vl, rl, layers = _resolve_layers(project, bundle, vector_layer, raster_layer)
    meta = (bundle or {}).get("study_metadata") or {}
    scope = str((bundle or {}).get("scope", "EXPERIMENTAL")).upper()
    idx_nm = str((bundle or {}).get("index_name", "INDICE"))
    dt_tag = str((bundle or {}).get("date_tag", ""))

    # Área do Mapa (Esquerda: 193.5 x 183.5 mm — corredores limpos à direita, na base e no topo para a grade)
    map_x, map_y, map_w, map_h = 10.0, 11.5, 193.5, 183.5
    map_item = QgsLayoutItemMap(layout)
    map_item.setFrameEnabled(True)
    map_item.setFrameStrokeColor(QColor("#373A68"))
    map_item.setBackgroundEnabled(True)
    map_item.setBackgroundColor(QColor("#F5F7FA"))
    layout.addLayoutItem(map_item)
    map_item.attemptMove(_mm_pt(map_x, map_y), page=0)
    map_item.attemptResize(_mm_sz(map_w, map_h))

    if layers:
        map_item.setKeepLayerSet(True)
        map_item.setLayers(layers)
        primary = vl if vl is not None else rl
        if primary.crs().isValid():
            map_item.setCrs(primary.crs())
        ext = QgsRectangle(primary.extent())
        if not ext.isEmpty() and ext.width() > 0 and ext.height() > 0:
            ext.scale(1.12)
            map_item.zoomToExtent(ext)
            # Calibração adaptativa de rótulos das parcelas/talhões para exibir 100% sem sobreposição
            if (
                vl is not None
                and vl.isValid()
                and not vl.name().lower().startswith("focos_daninhas")
                and 0 < vl.featureCount() <= 300
            ):
                try:
                    proc_params = ((bundle or {}).get("provenance") or {}).get("processing_params") or {}
                    lbl_ctx = {"scope": scope, "processing_params": proc_params}
                    fnames_vl = set(vl.fields().names())
                    req_fcol = str(proc_params.get("field_id_col") or "").strip()
                    has_lbl_field = any(
                        c in fnames_vl
                        for c in ("Rotulo", "Tratamento", "Talhao", "TALHAO", "Fator_A", "Codigo", "Plot_ID")
                    ) or (bool(req_fcol) and req_fcol in fnames_vl)
                    should_label = vl.labelsEnabled() or (vl.labeling() is None and has_lbl_field)
                    if should_label:
                        configure_plot_layer_labeling(
                            vl,
                            metric_name=idx_nm,
                            view_extent=map_item.extent(),
                            target_w_mm=map_w,
                            target_h_mm=map_h,
                            preserve_existing_field=bool(vl.labelsEnabled() and vl.labeling() is not None),
                            label_context=lbl_ctx,
                        )
                except Exception:
                    pass
            # Grade de coordenadas: apenas Inferior (horizontal) e Direita (vertical), sem decimais e fonte 6.5 pt
            try:
                is_geo = bool(primary.crs().isValid() and primary.crs().isGeographic())
                grid = QgsLayoutItemMapGrid("Grade_Coordenadas", map_item)
                map_item.grids().addGrid(grid)
                grid.setEnabled(True)
                ix = _nice_grid_interval(ext.width())
                iy = _nice_grid_interval(ext.height())
                if not is_geo:
                    ix = max(1.0, float(round(ix)))
                    iy = max(1.0, float(round(iy)))
                grid.setIntervalX(ix)
                grid.setIntervalY(iy)
                grid.setAnnotationEnabled(True)
                grid.setAnnotationPrecision(0)

                fmt_target = (
                    _resolve_enum_chain(
                        (QgsLayoutItemMapGrid, "AnnotationFormat.DegreeMinuteSecond"),
                        (QgsLayoutItemMapGrid, "DegreeMinuteSecond"),
                    )
                    if is_geo
                    else _resolve_enum_chain(
                        (QgsLayoutItemMapGrid, "AnnotationFormat.Decimal"),
                        (QgsLayoutItemMapGrid, "Decimal"),
                    )
                )
                if fmt_target is not None:
                    grid.setAnnotationFormat(fmt_target)

                side_top = _resolve_enum_chain((QgsLayoutItemMapGrid, "BorderSide.Top"), (QgsLayoutItemMapGrid, "Top"))
                side_left = _resolve_enum_chain((QgsLayoutItemMapGrid, "BorderSide.Left"), (QgsLayoutItemMapGrid, "Left"))
                side_bottom = _resolve_enum_chain((QgsLayoutItemMapGrid, "BorderSide.Bottom"), (QgsLayoutItemMapGrid, "Bottom"))
                side_right = _resolve_enum_chain((QgsLayoutItemMapGrid, "BorderSide.Right"), (QgsLayoutItemMapGrid, "Right"))
                disp_hide = _resolve_enum_chain((QgsLayoutItemMapGrid, "DisplayMode.HideAll"), (QgsLayoutItemMapGrid, "HideAll"))
                disp_show = _resolve_enum_chain((QgsLayoutItemMapGrid, "DisplayMode.ShowAll"), (QgsLayoutItemMapGrid, "ShowAll"))
                dir_horiz = _resolve_enum_chain((QgsLayoutItemMapGrid, "AnnotationDirection.Horizontal"), (QgsLayoutItemMapGrid, "Horizontal"))
                dir_vert = _resolve_enum_chain((QgsLayoutItemMapGrid, "AnnotationDirection.Vertical"), (QgsLayoutItemMapGrid, "Vertical"))

                if disp_hide is not None and side_top is not None:
                    grid.setAnnotationDisplay(disp_hide, side_top)
                if disp_hide is not None and side_left is not None:
                    grid.setAnnotationDisplay(disp_hide, side_left)
                if disp_show is not None and side_bottom is not None:
                    grid.setAnnotationDisplay(disp_show, side_bottom)
                if disp_show is not None and side_right is not None:
                    grid.setAnnotationDisplay(disp_show, side_right)
                if dir_horiz is not None and side_bottom is not None:
                    grid.setAnnotationDirection(dir_horiz, side_bottom)
                if dir_vert is not None and side_right is not None:
                    grid.setAnnotationDirection(dir_vert, side_right)

                fstyle = _resolve_enum_chain(
                    (QgsLayoutItemMapGrid, "FrameStyle.ExteriorTicks"),
                    (QgsLayoutItemMapGrid, "ExteriorTicks"),
                )
                if fstyle is not None:
                    grid.setFrameStyle(fstyle)
                fs_top = _resolve_enum_chain((QgsLayoutItemMapGrid, "FrameSideFlag.Top"), (QgsLayoutItemMapGrid, "FrameTop"))
                fs_left = _resolve_enum_chain((QgsLayoutItemMapGrid, "FrameSideFlag.Left"), (QgsLayoutItemMapGrid, "FrameLeft"))
                fs_bottom = _resolve_enum_chain((QgsLayoutItemMapGrid, "FrameSideFlag.Bottom"), (QgsLayoutItemMapGrid, "FrameBottom"))
                fs_right = _resolve_enum_chain((QgsLayoutItemMapGrid, "FrameSideFlag.Right"), (QgsLayoutItemMapGrid, "FrameRight"))
                if hasattr(grid, "setFrameSideFlag"):
                    if fs_top is not None:
                        grid.setFrameSideFlag(fs_top, False)
                    if fs_left is not None:
                        grid.setFrameSideFlag(fs_left, False)
                    if fs_bottom is not None:
                        grid.setFrameSideFlag(fs_bottom, True)
                    if fs_right is not None:
                        grid.setFrameSideFlag(fs_right, True)
                grid.setFrameWidth(1.3)
                grid.setFramePenSize(0.25)
                grid.setFramePenColor(QColor("#373A68"))
                grid.setAnnotationFrameDistance(1.1)

                gf = QFont("DejaVu Sans", 6)
                gf.setPointSizeF(6.5)
                if hasattr(grid, "setAnnotationTextFormat"):
                    gtf = QgsTextFormat()
                    gtf.setFont(gf)
                    gtf.setSize(6.5)
                    gtf.setColor(QColor("#263238"))
                    grid.setAnnotationTextFormat(gtf)
                else:
                    grid.setAnnotationFont(gf)
                    grid.setAnnotationFontColor(QColor("#263238"))

                grid.setGridLineColor(QColor(55, 58, 104, 65))
                grid.setGridLineWidth(0.16)
            except Exception:
                pass
    else:
        _add_label(
            layout,
            "Prancha Cartográfica — Sem camada espacial ativa vinculada.\n(Abra a camada de parcelas/raster no QGIS para visualização do mapa.)",
            map_x + 18, map_y + 82, map_w - 36, 22, 0, size_pt=9.5, bold=True, color="#607D8B", halign=_ALIGN_CENTER,
        )

    # Seta Norte (canto superior direito do mapa)
    svg_north = _find_north_arrow_svg()
    if svg_north:
        pic_n = QgsLayoutItemPicture(layout)
        pic_n.setPicturePath(svg_north)
        pic_n.setBackgroundEnabled(True)
        pic_n.setBackgroundColor(QColor(255, 255, 255, 215))
        layout.addLayoutItem(pic_n)
        pic_n.attemptMove(_mm_pt(map_x + map_w - 16.0, map_y + 4.0), page=0)
        pic_n.attemptResize(_mm_sz(12.0, 15.0))
    else:
        _add_label(layout, "N\n▲", map_x + map_w - 15.0, map_y + 4.0, 11.0, 12.0, 0, size_pt=10.0, bold=True, color="#373A68", halign=_ALIGN_CENTER, bg_hex="#FFFFFF")

    # Barra de Escala métrica (canto inferior esquerdo do mapa)
    if layers:
        try:
            sb = QgsLayoutItemScaleBar(layout)
            sb.setLinkedMap(map_item)
            sb.setStyle("Single Box")
            sb.setNumberOfSegments(3)
            sb.setNumberOfSegmentsLeft(0)
            sb.setBackgroundEnabled(True)
            sb.setBackgroundColor(QColor(255, 255, 255, 220))
            sb_tf = _make_text_format(7.0, bold=False, color="#263238")
            if hasattr(sb, "setTextFormat"):
                sb.setTextFormat(sb_tf)
            else:
                sb.setFont(sb_tf.font())
            sb.applyDefaultSize()
            layout.addLayoutItem(sb)
            sb.attemptMove(_mm_pt(map_x + 4.0, map_y + map_h - 14.0), page=0)
        except Exception:
            pass

    # Painel Lateral Direito (X=212..287 mm; Y=9.5..201.5 mm — 6 blocos balanceados sem sobreposição)
    px, pw = 212.0, 75.0
    dt_disp = format_date_display_pt(dt_tag) or str((bundle or {}).get("date_display") or "")
    raster_source, qa_summary = _resolve_bundle_source_and_qa(bundle, vector_layer=vl, raster_layer=rl)

    # Bloco 1: Cabeçalho Institucional (Y=9.5..29.5, h=20.0 mm)
    _add_rect(layout, px, 9.5, pw, 20.0, 0, fill_hex="#373A68", stroke_hex="#B0284B", stroke_w="0.6")

    icon_p = _find_plugin_icon(plugin_dir)
    if icon_p:
        pic_logo = QgsLayoutItemPicture(layout)
        pic_logo.setPicturePath(icon_p)
        layout.addLayoutItem(pic_logo)
        pic_logo.attemptMove(_mm_pt(px + 2.2, 12.2), page=0)
        pic_logo.attemptResize(_mm_sz(14.5, 14.5))
        tx_off = 18.5
    else:
        tx_off = 3.0

    _add_label(layout, PLUGIN_TITLE, px + tx_off, 10.6, pw - tx_off - 2.0, 5.8, 0, size_pt=9.4, bold=True, color="#FFFFFF")
    _add_label(layout, INSTITUTION_SHORT, px + tx_off, 16.5, pw - tx_off - 2.0, 4.6, 0, size_pt=6.9, bold=False, color="#DCE1F9")
    _add_label(layout, f"PRANCHA • {scope} • {idx_nm}", px + tx_off, 21.4, pw - tx_off - 2.0, 7.4, 0, size_pt=6.7, bold=True, color="#FFF59D")

    # Bloco 2: Descrição do Estudo + Data DD/MM/AAAA + Fonte do Raster (Y=30.8..75.8, h=45.0 mm)
    _add_rect(layout, px, 30.8, pw, 45.0, 0, fill_hex="#F8FAFC", stroke_hex="#CFD8DC", stroke_w="0.3")
    _add_label(layout, "DESCRIÇÃO DO ESTUDO", px + 2.0, 31.4, pw - 4.0, 4.4, 0, size_pt=7.6, bold=True, color="#373A68")

    crs_txt = (
        vl.crs().authid() if (vl is not None and vl.crs().isValid())
        else (rl.crs().authid() if (rl is not None and rl.crs().isValid()) else ((bundle or {}).get("spatial_context") or {}).get("crs_authid", "N/D"))
    )
    resp_tecnico = str(meta.get("responsavel") or "").strip() or "Não informado"
    inst_pesquisa = str(meta.get("instituicao") or "").strip() or INSTITUTION_SHORT
    src_compact = _format_raster_source_compact(raster_source, max_len=60)
    meta_lines = [
        f"Responsável Técnico: {resp_tecnico}",
        f"Instituição de Pesquisa: {inst_pesquisa}",
        f"Projeto: {meta.get('projeto') or 'Não informado'}",
        f"Local: {meta.get('local') or '-'}  |  Cultivo: {meta.get('cultivo') or '-'}",
        f"Terreno/Solo: {meta.get('terreno') or '-'}",
        f"Data: {dt_disp or '-'}  |  SRC: {crs_txt}",
        f"Fonte Raster: {src_compact}",
    ]
    if meta.get("pesquisa"):
        obs = str(meta["pesquisa"]).strip()
        meta_lines.append(f"Obs.: {_truncate_txt(obs, 65)}")
    _add_label(layout, "\n".join(meta_lines), px + 2.0, 35.8, pw - 4.0, 39.4, 0, size_pt=6.1, bold=False, color="#263238")

    # Bloco 3: Análise de Qualidade da Imagem Raster — QA Pré-Voo (Y=77.1..99.6, h=22.5 mm)
    badge_txt, badge_bg, badge_fg, qa_lines = _build_qa_plate_block(raster_source, qa_summary, scope)
    _add_rect(layout, px, 77.1, pw, 22.5, 0, fill_hex="#F8FAFC", stroke_hex="#CFD8DC", stroke_w="0.3")
    _add_rect(layout, px, 77.1, 1.4, 22.5, 0, fill_hex=badge_fg, stroke_hex=badge_fg, stroke_w="0.1")
    _add_label(layout, "QUALIDADE DA IMAGEM RASTER", px + 2.4, 77.7, pw - 21.0, 4.2, 0, size_pt=7.1, bold=True, color="#373A68")
    _add_label(
        layout, badge_txt, px + pw - 18.5, 77.8, 16.5, 4.0, 0,
        size_pt=6.0, bold=True, color=badge_fg, halign=_ALIGN_CENTER, bg_hex=badge_bg,
    )
    _add_label(layout, "\n".join(qa_lines), px + 2.4, 82.1, pw - 4.4, 16.9, 0, size_pt=5.85, bold=False, color="#263238")

    # Bloco 4: Legenda + Ficha Técnica do Índice (Y=100.9..167.9, h=67.0 mm)
    tech = resolve_index_technical_info(idx_nm, bundle=bundle, raster_layer=rl)
    _add_rect(layout, px, 100.9, pw, 67.0, 0, fill_hex="#FFFFFF", stroke_hex="#CFD8DC", stroke_w="0.3")
    if layers:
        try:
            leg = QgsLayoutItemLegend(layout)
            leg.setTitle("LEGENDA")
            leg.setLinkedMap(map_item)
            sync_manual = _resolve_enum_chain((Qgis, "LegendSyncMode.Manual"))
            if sync_manual is not None and hasattr(leg, "setSyncMode"):
                leg.setSyncMode(sync_manual)
            else:
                leg.setAutoUpdateModel(False)
            _clean_and_configure_legend_layers(leg, vl, rl, scope, tech)
            _apply_standard_legend_typography(leg)
            try:
                if vl is not None and vl.renderer() is not None and "Categorized" in type(vl.renderer()).__name__:
                    cats = vl.renderer().categories() if hasattr(vl.renderer(), "categories") else []
                    if len(cats) > 5:
                        leg.setColumnCount(2)
                        leg.setSplitLayer(True)
            except Exception:
                pass
            layout.addLayoutItem(leg)
            leg.attemptMove(_mm_pt(px + 2.0, 101.6), page=0)
            leg.attemptResize(_mm_sz(pw - 4.0, 37.0))
            if hasattr(leg, "setResizeToContents"):
                leg.setResizeToContents(False)
                leg.attemptResize(_mm_sz(pw - 4.0, 37.0))
        except Exception:
            _add_label(layout, "LEGENDA\n" + "\n".join(f"• {l.name()}" for l in layers), px + 2.5, 101.8, pw - 5.0, 36.0, 0, size_pt=6.8)
    else:
        _add_label(layout, "LEGENDA\n• Camadas vetoriais/rasters exibidas quando carregadas no projeto.", px + 2.5, 101.8, pw - 5.0, 36.0, 0, size_pt=6.8, color="#607D8B")

    # Subcartão explicativo do índice da prancha dentro do quadro de Legenda (Y=139.4..166.9, h=27.5 mm)
    _add_rect(layout, px + 1.8, 139.4, pw - 3.6, 27.5, 0, fill_hex="#F8FAFC", stroke_hex="#CFD8DC", stroke_w="0.25")
    _add_label(
        layout,
        f"{tech['code']} — {tech['title']}",
        px + 3.0, 140.0, pw - 6.0, 6.3, 0, size_pt=6.35, bold=True, color="#373A68",
    )
    _add_label(
        layout,
        f"Fórmula: {tech['formula']}\nBase lógica: {tech['rationale']} Ref.: {tech['reference']}.",
        px + 3.0, 146.3, pw - 6.0, 20.0, 0, size_pt=5.85, bold=False, color="#263238",
    )

    # Bloco 5: Guia de Leitura dos Rótulos e Classes no Mapa (Y=169.2..185.7, h=16.5 mm)
    guide_lines = _build_label_guide_lines(bundle, raster_source=raster_source)
    _add_rect(layout, px, 169.2, pw, 16.5, 0, fill_hex="#FFFDF5", stroke_hex="#CFD8DC", stroke_w="0.3")
    _add_rect(layout, px, 169.2, 1.4, 16.5, 0, fill_hex="#157006", stroke_hex="#157006", stroke_w="0.1")
    _add_label(layout, "COMO LER OS RÓTULOS NO MAPA", px + 2.4, 169.8, pw - 4.4, 3.8, 0, size_pt=6.9, bold=True, color="#157006")
    _add_label(layout, "\n".join(guide_lines), px + 2.4, 173.6, pw - 4.4, 11.6, 0, size_pt=5.75, bold=False, color="#263238")

    # Bloco 6: Carimbo de Auditoria / DOI Zenodo (Y=187.0..201.5, h=14.5 mm — folga 2.5 mm até moldura)
    sha_short = str(((bundle or {}).get("provenance") or {}).get("sha256", ""))[:12]
    gen_pt = format_iso_datetime_pt((bundle or {}).get("generated_at_iso", ""))
    _add_rect(layout, px, 187.0, pw, 14.5, 0, fill_hex="#EEF2F7", stroke_hex="#373A68", stroke_w="0.35")
    _add_label(
        layout,
        f"DOI: {ZENODO_DOI}\nAuditoria SHA-256: {sha_short or 'N/D'}\nGerado em: {gen_pt or 'N/D'}",
        px + 2.0, 187.7, pw - 4.0, 13.0, 0, size_pt=6.2, bold=False, color="#373A68",
    )


class _PortraitPaginator:
    """Gerencia a paginação automática em páginas A4 Retrato (210 x 297 mm) com cabeçalho, tabelas vetoriais e gráficos."""

    def __init__(self, layout, title_banner):
        self.layout = layout
        self.title_banner = title_banner
        self.page_idx = -1
        self.y = 0.0
        self.margin_x = 12.0
        self.content_w = 186.0
        self.max_y = 280.0
        self._new_page()

    def _new_page(self):
        p = QgsLayoutItemPage(self.layout)
        p.setPageSize("A4", _ORIENT_PORTRAIT)
        self.layout.pageCollection().addPage(p)
        self.page_idx = self.layout.pageCollection().pageCount() - 1
        _add_rect(self.layout, self.margin_x, 9.0, self.content_w, 10.5, self.page_idx, fill_hex="#373A68", stroke_hex="#B0284B", stroke_w="0.45")
        _add_label(self.layout, self.title_banner, self.margin_x + 2.5, 10.5, self.content_w - 5.0, 7.5, self.page_idx, size_pt=8.8, bold=True, color="#FFFFFF")
        self.y = 23.0

    def ensure_space(self, needed_mm):
        if self.y + float(needed_mm) > self.max_y:
            self._new_page()

    def add_section_heading(self, text, color="#373A68"):
        self.ensure_space(12.0)
        _add_rect(self.layout, self.margin_x, self.y, 2.2, 7.0, self.page_idx, fill_hex=color, stroke_hex=color, stroke_w="0.1")
        _add_label(self.layout, text, self.margin_x + 3.5, self.y, self.content_w - 3.5, 7.5, self.page_idx, size_pt=10.0, bold=True, color=color)
        self.y += 9.0

    def add_paragraph(self, text, size_pt=8.2, bold=False, color="#263238"):
        lines = max(1, len(str(text).splitlines()) + sum(len(ln) // 95 for ln in str(text).splitlines()))
        h_mm = max(6.0, lines * 4.3 + 2.0)
        self.ensure_space(h_mm + 2.0)
        _add_label(self.layout, text, self.margin_x, self.y, self.content_w, h_mm, self.page_idx, size_pt=size_pt, bold=bold, color=color)
        self.y += h_mm + 2.0

    def add_alert_box(self, alerts, title=None):
        """Renderiza quadro de destaque vetorial (âmbar/vermelho/azul) para alertas de pressupostos e parâmetros."""
        valid = [a for a in (alerts or []) if isinstance(a, dict) and str(a.get("text") or "").strip()]
        if not valid:
            return
        levels = {str(a.get("level") or "warning").lower() for a in valid}
        if "critical" in levels:
            fill_hex, stroke_hex, accent_hex, title_hex = "#FFEBEE", "#E57373", "#C62828", "#B71C1C"
        elif "warning" in levels:
            fill_hex, stroke_hex, accent_hex, title_hex = "#FFF8E1", "#FFB74D", "#E65100", "#BF360C"
        else:
            fill_hex, stroke_hex, accent_hex, title_hex = "#E3F2FD", "#64B5F6", "#1565C0", "#0D47A1"

        body_lines = []
        for a in valid:
            txt = str(a.get("text") or "").strip()
            if "⚠" not in txt:
                txt = f"⚠ Atenção: {txt}"
            body_lines.append(txt)

        est_lines = sum(max(1, math.ceil(len(ln) / 108.0)) for ln in body_lines)
        title_h = 4.6 if title else 0.0
        body_h = max(5.2, est_lines * 3.45 + 1.8)
        box_h = title_h + body_h + 1.6

        self.ensure_space(box_h + 2.5)
        y0 = self.y
        _add_rect(self.layout, self.margin_x, y0, self.content_w, box_h, self.page_idx, fill_hex=fill_hex, stroke_hex=stroke_hex, stroke_w="0.35")
        _add_rect(self.layout, self.margin_x, y0, 1.8, box_h, self.page_idx, fill_hex=accent_hex, stroke_hex=accent_hex, stroke_w="0.1")
        if title:
            _add_label(
                self.layout, title, self.margin_x + 3.2, y0 + 0.8, self.content_w - 4.8, 4.4,
                self.page_idx, size_pt=7.8, bold=True, color=title_hex,
            )
        _add_label(
            self.layout, "\n".join(body_lines), self.margin_x + 3.2, y0 + 0.8 + title_h,
            self.content_w - 4.8, body_h, self.page_idx, size_pt=7.5, bold=False, color="#263238",
        )
        self.y += box_h + 2.5

    def add_highlight_box(
        self,
        title,
        lines,
        accent_hex="#157006",
        fill_hex="#F1F8E9",
        stroke_hex="#A5D6A7",
        title_hex="#1B5E20",
    ):
        """Renderiza quadro vetorial destacado (ex.: Equação Ajustada e Dose Ótima da Regressão Polinomial)."""
        body_lines = [str(ln).strip() for ln in (lines or []) if str(ln).strip()]
        if not body_lines and not title:
            return
        est_lines = sum(max(1, math.ceil(len(ln) / 104.0)) for ln in body_lines) if body_lines else 0
        title_h = 4.8 if title else 0.0
        body_h = max(5.2, est_lines * 3.7 + 2.4) if body_lines else 0.0
        box_h = title_h + body_h + 1.8

        self.ensure_space(box_h + 2.5)
        y0 = self.y
        _add_rect(self.layout, self.margin_x, y0, self.content_w, box_h, self.page_idx, fill_hex=fill_hex, stroke_hex=stroke_hex, stroke_w="0.35")
        _add_rect(self.layout, self.margin_x, y0, 1.8, box_h, self.page_idx, fill_hex=accent_hex, stroke_hex=accent_hex, stroke_w="0.1")
        if title:
            _add_label(
                self.layout, title, self.margin_x + 3.2, y0 + 0.8, self.content_w - 4.8, 4.4,
                self.page_idx, size_pt=7.9, bold=True, color=title_hex,
            )
        if body_lines:
            _add_label(
                self.layout, "\n".join(body_lines), self.margin_x + 3.2, y0 + 0.8 + title_h,
                self.content_w - 4.8, body_h, self.page_idx, size_pt=7.6, bold=False, color="#1F2937",
            )
        self.y += box_h + 2.5

    def add_table(self, headers, rows, max_rows_per_chunk=22):
        """Insere tabela vetorial nativa QgsLayoutItemTextTable + QgsLayoutFrame fatiada por página."""
        if not headers:
            return
        safe_headers = [localize_decimal_text(str(h)) for h in headers]
        safe_rows = [
            [localize_decimal_text(str(c)) if c is not None else "-" for c in r]
            for r in (rows or [])
        ]
        if not safe_rows:
            return

        row_h_est = 6.2
        hdr_h_est = 7.5
        offset = 0
        while offset < len(safe_rows):
            avail_h = self.max_y - self.y - 3.0
            fit_rows = int((avail_h - hdr_h_est) // row_h_est)
            if fit_rows < 3:
                self._new_page()
                avail_h = self.max_y - self.y - 3.0
                fit_rows = max(4, int((avail_h - hdr_h_est) // row_h_est))
            chunk_n = min(max_rows_per_chunk, fit_rows, len(safe_rows) - offset)
            chunk = safe_rows[offset:offset + chunk_n]
            offset += chunk_n

            tbl = QgsLayoutItemTextTable(self.layout)
            self.layout.addMultiFrame(tbl)
            cols = [QgsLayoutTableColumn(h) for h in safe_headers]
            tbl.setColumns(cols)
            for row_vals in chunk:
                tbl.addRow(row_vals)

            hdr_bg_applied = False
            try:
                hdr_group = _resolve_enum_chain(
                    (QgsLayoutTable, "CellStyleGroup.HeaderRow"),
                    (QgsLayoutTable, "HeaderRow"),
                )
                if hdr_group is not None and hasattr(tbl, "setCellStyle"):
                    hdr_style = QgsLayoutTableStyle()
                    hdr_style.enabled = True
                    hdr_style.cellBackgroundColor = QColor("#373A68")
                    tbl.setCellStyle(hdr_group, hdr_style)
                    hdr_bg_applied = True
            except Exception:
                hdr_bg_applied = False
            try:
                even_group = _resolve_enum_chain(
                    (QgsLayoutTable, "CellStyleGroup.EvenRows"),
                    (QgsLayoutTable, "EvenRows"),
                )
                if even_group is not None and hasattr(tbl, "setCellStyle"):
                    even_style = QgsLayoutTableStyle()
                    even_style.enabled = True
                    even_style.cellBackgroundColor = QColor("#F8FAFC")
                    tbl.setCellStyle(even_group, even_style)
            except Exception:
                pass
            try:
                tbl.setBackgroundColor(QColor("#FFFFFF"))
                tbl.setGridColor(QColor("#B0BEC5"))
                tbl.setGridStrokeWidth(0.2)
                tbl.setShowGrid(True)
                tbl.setCellMargin(1.0)
            except Exception:
                pass
            try:
                hf = QFont("DejaVu Sans", 7)
                hf.setBold(True)
                cf = QFont("DejaVu Sans", 7)
                hdr_fg = QColor("#FFFFFF") if hdr_bg_applied else QColor("#373A68")
                if hasattr(tbl, "setHeaderTextFormat"):
                    htf = QgsTextFormat(); htf.setFont(hf); htf.setSize(7.2); htf.setColor(hdr_fg)
                    ctf = QgsTextFormat(); ctf.setFont(cf); ctf.setSize(7.0); ctf.setColor(QColor("#1F2937"))
                    tbl.setHeaderTextFormat(htf)
                    tbl.setContentTextFormat(ctf)
                else:
                    tbl.setHeaderFontColor(hdr_fg)
                    tbl.setHeaderFont(hf)
                    tbl.setContentFont(cf)
            except Exception:
                pass

            frame_h = min(self.max_y - self.y - 1.0, hdr_h_est + len(chunk) * row_h_est + 3.0)
            frame = QgsLayoutFrame(self.layout, tbl)
            tbl.addFrame(frame)
            frame.attemptMove(_mm_pt(self.margin_x, self.y), page=self.page_idx)
            frame.attemptResize(_mm_sz(self.content_w, frame_h))
            self.y += frame_h + 3.5

    def add_chart_image(self, img_path, caption="", height_mm=78.0):
        if not img_path or not os.path.isfile(img_path):
            return
        total_h = float(height_mm) + (6.5 if caption else 0.0) + 3.0
        self.ensure_space(total_h)
        if caption:
            _add_label(self.layout, caption, self.margin_x, self.y, self.content_w, 5.5, self.page_idx, size_pt=8.0, bold=True, color="#373A68")
            self.y += 5.5
        pic = QgsLayoutItemPicture(self.layout)
        pic.setPicturePath(img_path)
        rm = _resolve_enum_chain((QgsLayoutItemPicture, "ResizeMode.Zoom"), (QgsLayoutItemPicture, "Zoom"))
        if rm is not None:
            pic.setResizeMode(rm)
        pic.setFrameEnabled(True)
        pic.setFrameStrokeColor(QColor("#CFD8DC"))
        self.layout.addLayoutItem(pic)
        pic.attemptMove(_mm_pt(self.margin_x, self.y), page=self.page_idx)
        pic.attemptResize(_mm_sz(self.content_w, float(height_mm)))
        self.y += float(height_mm) + 4.0


def _format_regression_equation(model):
    """Retorna a equação polinomial formatada em pt-BR (vírgula decimal)."""
    if not isinstance(model, dict):
        return "-"
    eq_pt = str(model.get("equation_pt") or "").strip()
    if eq_pt:
        return localize_decimal_text(eq_pt)
    eq_en = str(model.get("equation_en") or "").strip()
    if eq_en:
        return localize_decimal_text(eq_en)
    coeffs = model.get("coeffs") or []
    if not coeffs:
        return "-"
    terms = []
    for deg_i, c in enumerate(coeffs):
        try:
            fv = float(c)
            if not math.isfinite(fv):
                continue
        except Exception:
            continue
        mag = fmt_br(abs(fv), decimals=4)
        if deg_i == 0:
            terms.append(f"-{mag}" if fv < 0 else mag)
        else:
            sign = " − " if fv < 0 else " + "
            var_part = "x" if deg_i == 1 else (f"x²" if deg_i == 2 else f"x^{deg_i}")
            terms.append(f"{sign}{mag}·{var_part}")
    return f"ŷ = {''.join(terms)}" if terms else "-"


def _format_optimum_text(opt, fallback_unit=""):
    """Retorna (texto_completo_card, texto_compacto_tabela) para a Dose Ótima (x*, ŷ*)."""
    if not isinstance(opt, dict) or opt.get("x_opt") is None:
        return "", "-"
    typ = str(opt.get("type") or "Ótimo")
    x_s = _fmt_num(opt.get("x_opt"), 2)
    y_s = _fmt_num(opt.get("y_opt"), 4)
    u = str(opt.get("unit") or fallback_unit or "").strip()
    u_part = f" {u}" if u else ""
    in_rng = bool(opt.get("in_range", True))
    if in_rng:
        full = f"Dose Ótima ({typ}): x* = {x_s}{u_part}  →  ŷ* = {y_s} (dentro da faixa testada)"
        compact = f"{typ}: {x_s}{u_part}"
    else:
        full = f"⚠ Dose Ótima Extrapolada ({typ}): x* = {x_s}{u_part}  →  ŷ* = {y_s} (fora da faixa testada — evitar extrapolação)"
        compact = f"{typ}: {x_s}{u_part} ⚠ (fora)"
    return full, compact


def _get_regression_lof(reg):
    """Extrai (lack_of_fit_dict, ref_degree) prioritariamente do modelo selecionado ou do maior grau."""
    if not isinstance(reg, dict):
        return None, None
    sel_deg = int(reg.get("selected_degree") or 0)
    sel_mod = reg.get("selected_model") if isinstance(reg.get("selected_model"), dict) else None
    models = reg.get("models") or []
    if sel_mod is None and sel_deg > 0:
        for m in models:
            if isinstance(m, dict) and int(m.get("degree") or 0) == sel_deg:
                sel_mod = m
                break
    if isinstance(sel_mod, dict):
        lof = sel_mod.get("lack_of_fit")
        if isinstance(lof, dict) and int(lof.get("df") or 0) > 0:
            return lof, int(sel_mod.get("degree") or sel_deg or 0) or None
    for m in reversed(models):
        if isinstance(m, dict):
            lof = m.get("lack_of_fit")
            if isinstance(lof, dict) and int(lof.get("df") or 0) > 0:
                return lof, int(m.get("degree") or 0) or None
    return None, None


def _build_poly_anova_rows(reg, level_prefix=None):
    """Monta as linhas da tabela de desdobramento polinomial (1º/2º/3º grau + Desvio da Regressão)."""
    models = (reg or {}).get("models") or []
    sel_deg = int((reg or {}).get("selected_degree") or 0)
    rows = []
    for m in models:
        if not isinstance(m, dict):
            continue
        deg = int(m.get("degree") or 0)
        raw_nm = str(m.get("name") or f"{deg}º grau").strip()
        src_nm = raw_nm if raw_nm.lower().startswith("reg") else f"Reg. {raw_nm}"
        if deg > 0 and deg == sel_deg:
            src_nm = f"{src_nm} ★"
        r_vals = [
            src_nm,
            str(m.get("df", 1)),
            _fmt_num(m.get("sq"), 5),
            _fmt_num(m.get("qm"), 5),
            _fmt_num(m.get("f_val"), 4),
            _fmt_p(m.get("p_val")),
            _fmt_num(m.get("r2"), 4),
        ]
        if level_prefix is not None:
            rows.append([str(level_prefix)] + r_vals)
        else:
            rows.append(r_vals)

    lof, ref_deg = _get_regression_lof(reg)
    if isinstance(lof, dict) and int(lof.get("df") or 0) > 0:
        p_lof = lof.get("p_val")
        p_lof_s = f"{_fmt_p(p_lof)} ⚠" if _is_p_below(p_lof, 0.05) else _fmt_p(p_lof)
        lof_nm = f"Desvio da Regressão ({ref_deg}º grau)" if ref_deg else "Desvio da Regressão"
        lof_vals = [
            lof_nm,
            str(lof.get("df", "")),
            _fmt_num(lof.get("sq"), 5),
            _fmt_num(lof.get("qm"), 5),
            _fmt_num(lof.get("f_val"), 4),
            p_lof_s,
            "-",
        ]
        if level_prefix is not None:
            rows.append([str(level_prefix)] + lof_vals)
        else:
            rows.append(lof_vals)
    return rows


def _append_polynomial_regression_block(pag, reg, context_label="", alpha_pct=5, show_dose_table=True):
    """Renderiza Equação Ajustada + Dose Ótima + Quadro de Desdobramento Polinomial + Médias por Dose."""
    if not isinstance(reg, dict) or not reg.get("applicable"):
        return False

    unit = str(reg.get("unit") or "").strip()
    models = reg.get("models") or []
    sel_deg = int(reg.get("selected_degree") or 0)
    sel_mod = reg.get("selected_model") if isinstance(reg.get("selected_model"), dict) else None
    if sel_mod is None and sel_deg > 0:
        for m in models:
            if isinstance(m, dict) and int(m.get("degree") or 0) == sel_deg:
                sel_mod = m
                break

    ctx_s = f" — {context_label}" if context_label else ""
    if sel_deg > 0 and isinstance(sel_mod, dict):
        mod_nm = str(sel_mod.get("name") or f"{sel_deg}º grau")
        eq_txt = _format_regression_equation(sel_mod)
        metrics_parts = [f"R² = {_fmt_num(sel_mod.get('r2'), 4)}"]
        if sel_mod.get("r2_adj") is not None:
            metrics_parts.append(f"R²_aj = {_fmt_num(sel_mod.get('r2_adj'), 4)}")
        if sel_mod.get("r2_total") is not None:
            metrics_parts.append(f"R²_total = {_fmt_num(sel_mod.get('r2_total'), 4)}")
        if sel_mod.get("rmse") is not None:
            metrics_parts.append(f"RMSE = {_fmt_num(sel_mod.get('rmse'), 4)}")
        metrics_parts.append(f"F = {_fmt_num(sel_mod.get('f_val'), 3)} ({_fmt_p_eq(sel_mod.get('p_val'))})")

        card_lines = [eq_txt, " | ".join(metrics_parts)]
        is_warn = False
        opt = sel_mod.get("optimum")
        if isinstance(opt, dict) and opt.get("x_opt") is not None:
            opt_full, _ = _format_optimum_text(opt, fallback_unit=unit)
            if opt_full:
                card_lines.append(opt_full)
            if not bool(opt.get("in_range", True)):
                is_warn = True
        lof = sel_mod.get("lack_of_fit")
        if isinstance(lof, dict) and _is_p_below(lof.get("p_val"), 0.05):
            card_lines.append(
                f"⚠ Desvio da Regressão significativo ({_fmt_p_eq(lof.get('p_val'))}): "
                f"parte da curvatura entre doses não foi explicada pelo polinômio."
            )
            is_warn = True

        if is_warn:
            pag.add_highlight_box(
                f"Equação Ajustada ({mod_nm}){ctx_s}",
                card_lines,
                accent_hex="#E65100", fill_hex="#FFF8E1", stroke_hex="#FFB74D", title_hex="#BF360C",
            )
        else:
            pag.add_highlight_box(
                f"Equação Ajustada ({mod_nm}){ctx_s}",
                card_lines,
                accent_hex="#157006", fill_hex="#F1F8E9", stroke_hex="#A5D6A7", title_hex="#1B5E20",
            )
    else:
        summary_msg = str(reg.get("best_summary_pt") or "").strip()
        if not summary_msg:
            summary_msg = (
                f"Nenhum grau polinomial significativo (α = {alpha_pct}%). "
                f"Adota-se a média geral: ŷ = {_fmt_num(reg.get('overall_mean'), 4)}."
            )
        pag.add_highlight_box(
            f"Regressão Polinomial — Sem Ajuste Significativo{ctx_s}",
            [summary_msg],
            accent_hex="#546E7A", fill_hex="#ECEFF1", stroke_hex="#B0BEC5", title_hex="#37474F",
        )

    poly_rows = _build_poly_anova_rows(reg)
    if poly_rows:
        pag.ensure_space(34.0)
        pag.add_paragraph(
            f"Desdobramento da Regressão Polinomial{ctx_s} (★ = grau selecionado):",
            size_pt=8.0, bold=True, color="#373A68",
        )
        pag.add_table(["Fonte / Grau", "GL", "SQ", "QM", "F", "p-valor", "R²"], poly_rows)

    if show_dose_table:
        d_means = reg.get("dose_means") or []
        if d_means:
            dm_rows = []
            for dm in d_means:
                if not isinstance(dm, dict):
                    continue
                nv_d = dm.get("n", "")
                try:
                    n_txt = f"{int(nv_d)} ⚠" if int(nv_d) < 3 else str(int(nv_d))
                except Exception:
                    n_txt = str(nv_d)
                d_lbl = str(dm.get("label") or _fmt_num(dm.get("dose"), 2))
                dm_rows.append([
                    d_lbl,
                    n_txt,
                    _fmt_num(dm.get("mean"), 4),
                    _fmt_num(dm.get("sd"), 4),
                    _fmt_num(dm.get("pred"), 4),
                ])
            if dm_rows:
                dose_hdr = f"Dose ({unit})" if unit else "Dose"
                pag.add_table([dose_hdr, "N", "Média Obs.", "DP", "Predito (ŷ)"], dm_rows)
    return True


def _append_factorial_regression_slice(pag, slice_dict, quant_factor_name, within_factor_name, alpha_pct=5):
    """Renderiza tabela resumo de equações por nível e desdobramento polinomial de interação (A_within_B / B_within_A)."""
    if not isinstance(slice_dict, dict) or not slice_dict:
        return False
    valid_entries = [
        (lv_nm, reg)
        for lv_nm, reg in slice_dict.items()
        if isinstance(reg, dict) and reg.get("applicable")
    ]
    if not valid_entries:
        return False

    pag.ensure_space(36.0)
    pag.add_paragraph(
        f"Desdobramento Quantitativo — Regressão Polinomial de {quant_factor_name} dentro de cada nível de {within_factor_name} (α = {alpha_pct}%):",
        size_pt=8.2, bold=True, color="#157006",
    )

    eq_rows = []
    anova_rows = []
    for lv_nm, reg in valid_entries:
        unit = str(reg.get("unit") or "").strip()
        models = reg.get("models") or []
        sel_deg = int(reg.get("selected_degree") or 0)
        sel_mod = reg.get("selected_model") if isinstance(reg.get("selected_model"), dict) else None
        if sel_mod is None and sel_deg > 0:
            for m in models:
                if isinstance(m, dict) and int(m.get("degree") or 0) == sel_deg:
                    sel_mod = m
                    break

        if sel_deg > 0 and isinstance(sel_mod, dict):
            mod_short = f"{sel_deg}º grau"
            eq_s = _format_regression_equation(sel_mod)
            r2_s = _fmt_num(sel_mod.get("r2"), 4)
            p_s = _fmt_p(sel_mod.get("p_val"))
            lof = sel_mod.get("lack_of_fit")
            _, opt_compact = _format_optimum_text(sel_mod.get("optimum"), fallback_unit=unit)
        else:
            mod_short = "NS (Média)"
            eq_s = f"ŷ = {_fmt_num(reg.get('overall_mean'), 4)}"
            r2_s = "-"
            p_s = "NS"
            lof, _ = _get_regression_lof(reg)
            opt_compact = "-"

        if isinstance(lof, dict) and int(lof.get("df") or 0) > 0:
            p_lof = lof.get("p_val")
            lof_s = f"{_fmt_p(p_lof)} ⚠" if _is_p_below(p_lof, 0.05) else _fmt_p(p_lof)
        else:
            lof_s = "-"

        eq_rows.append([str(lv_nm), mod_short, eq_s, r2_s, p_s, lof_s, opt_compact])
        anova_rows.extend(_build_poly_anova_rows(reg, level_prefix=lv_nm))

    pag.add_table(
        [within_factor_name, "Grau Sel.", "Equação Ajustada", "R²", "p (Reg.)", "Desvio (p)", "Dose Ótima (x*)"],
        eq_rows,
    )
    if anova_rows:
        pag.ensure_space(34.0)
        pag.add_paragraph(
            f"Quadro de Desdobramento Polinomial por Nível ({quant_factor_name} / {within_factor_name}):",
            size_pt=7.9, bold=True, color="#373A68",
        )
        pag.add_table(
            [within_factor_name, "Fonte / Grau", "GL", "SQ", "QM", "F", "p-valor", "R²"],
            anova_rows,
        )
    return True


def _append_experimental_pages(pag, bundle, selected_vars=None, include_charts=True):
    results = (bundle or {}).get("results") or []
    chart_items = (bundle or {}).get("chart_items") or (bundle or {}).get("charts") or []
    sel_set = set(selected_vars) if selected_vars else None
    rendered_paths = set()

    for res in results:
        tv = str(res.get("variable", ""))
        if sel_set is not None and tv not in sel_set:
            continue
        design = str(res.get("design", "DIC"))
        alpha_pct = int(round(float(res.get("alpha", 0.05)) * 100))
        reg_uni = res.get("regression") if isinstance(res.get("regression"), dict) else None
        reg_eff = res.get("regression_effects") if isinstance(res.get("regression_effects"), dict) else {}
        is_quant_uni = (
            str(res.get("treatment_nature") or "").strip().lower() == "quantitativo"
            or (isinstance(reg_uni, dict) and bool(reg_uni.get("applicable")))
        )
        has_quant_fact = any(
            isinstance(reg_eff.get(k), dict) and bool(reg_eff.get(k))
            for k in ("main_A", "main_B", "A_within_B", "B_within_A")
        )
        dose_unit = str(res.get("dose_unit") or (reg_uni.get("unit") if isinstance(reg_uni, dict) else "") or "").strip()
        nat_tag = ""
        if is_quant_uni and "FATORIAL" not in design and "SPLITPLOT" not in design:
            nat_tag = f" • Quantitativo{f' ({dose_unit})' if dose_unit else ''}"
        elif has_quant_fact:
            nat_tag = " • Regressão Polinomial"
        pag.add_section_heading(f"Variável: {tv} — Delineamento: {design} (α = {alpha_pct}%){nat_tag}")

        # Resumo & Pressupostos completos (Shapiro-Wilk, Bartlett, Levene)
        cv_info = (
            f"CVa = {_fmt_num(res.get('cv_a_pct'), 2)}% | CVb = {_fmt_num(res.get('cv_b_pct'), 2)}%"
            if "SPLITPLOT" in design
            else f"CV = {_fmt_num(res.get('cv_pct'), 2)}%"
        )
        sh_p = res.get("shapiro_p")
        ba_p = res.get("bartlett_p")
        lv_p = res.get("levene_p")
        sh_flag = " ⚠" if _is_p_below(sh_p, 0.05) else ""
        ba_flag = " ⚠" if _is_p_below(ba_p, 0.05) else ""
        lv_flag = " ⚠" if _is_p_below(lv_p, 0.05) else ""
        assump = (
            f"Média Geral = {_fmt_num(res.get('grand_mean'), 4)} | {cv_info} | N = {res.get('N', '-')}\n"
            f"Pressupostos — Shapiro-Wilk: W = {_fmt_num(res.get('shapiro_w'), 4)} ({_fmt_p_eq(sh_p)}{sh_flag}) | "
            f"Bartlett: {_fmt_p_eq(ba_p)}{ba_flag} | Levene (mediana): {_fmt_p_eq(lv_p)}{lv_flag}"
        )
        if res.get("satterthwaite_df"):
            assump += f"\nErro Composto Satterthwaite (A/B): QM = {_fmt_num(res.get('satterthwaite_ms'), 5)} | GL efetivo = {_fmt_num(res.get('satterthwaite_df'), 2)}"
        pag.add_paragraph(assump)

        exp_alerts = _collect_assumption_alerts(res, kind="EXPERIMENTAL")
        if exp_alerts:
            pag.add_alert_box(exp_alerts, title=f"Alertas de Pressupostos e Parâmetros — {tv} ({design})")

        # Quadro completo da ANOVA
        atbl = res.get("anova_table") or []
        if atbl:
            a_rows = [
                [
                    r.get("source", ""),
                    str(r.get("df", "")),
                    _fmt_num(r.get("ss"), 5),
                    _fmt_num(r.get("ms"), 5),
                    _fmt_num(r.get("f"), 4),
                    _fmt_p(r.get("p")),
                    str(r.get("sig", "")),
                ]
                for r in atbl
            ]
            pag.add_table(["Fonte de Variação", "GL", "SQ", "QM", "F", "p-valor", "Sig."], a_rows)

        # Médias / Desdobramentos (Qualitativo vs. Quantitativo / Regressão Polinomial)
        if "FATORIAL" in design or "SPLITPLOT" in design:
            fa_nm = res.get("factor_a_name", "Fator A")
            fb_nm = res.get("factor_b_name", "Fator B")
            fa_quant = str(res.get("factor_a_nature") or "").strip().lower() == "quantitativo"
            fb_quant = str(res.get("factor_b_nature") or "").strip().lower() == "quantitativo"

            if res.get("interaction_significant"):
                if res.get("cell_means"):
                    lvs_a = res.get("levels_a") or []
                    lvs_b = res.get("levels_b") or []
                    cells = res["cell_means"]
                    if fa_quant or fb_quant:
                        inter_desc = (
                            f"Interação significativa ({fa_nm} × {fb_nm}, {_fmt_p_eq(res.get('p_ab'))}): "
                            f"médias observadas nas células e desdobramento por regressão polinomial abaixo."
                        )
                    else:
                        inter_desc = (
                            f"Interação significativa ({fa_nm} × {fb_nm}, {_fmt_p_eq(res.get('p_ab'))}): "
                            f"letras minúsculas comparam {fa_nm} na coluna; MAIÚSCULAS comparam {fb_nm} na linha (Tukey {alpha_pct}%)."
                        )
                    pag.ensure_space(36.0)
                    pag.add_paragraph(inter_desc, bold=True, color="#157006")
                    mat_hdr = [f"{fa_nm} \\ {fb_nm}"] + [str(b) for b in lvs_b]
                    mat_rows = []
                    for ai in lvs_a:
                        row_c = [str(ai)]
                        for bj in lvs_b:
                            c_obj = cells.get(f"{ai} | {bj}", {})
                            row_c.append(str(c_obj.get("label", "-")))
                        mat_rows.append(row_c)
                    pag.add_table(mat_hdr, mat_rows)

                # Desdobramento quantitativo na interação significativa
                a_in_b = reg_eff.get("A_within_B")
                if isinstance(a_in_b, dict) and a_in_b:
                    _append_factorial_regression_slice(pag, a_in_b, fa_nm, fb_nm, alpha_pct=alpha_pct)
                b_in_a = reg_eff.get("B_within_A")
                if isinstance(b_in_a, dict) and b_in_a:
                    _append_factorial_regression_slice(pag, b_in_a, fb_nm, fa_nm, alpha_pct=alpha_pct)
            else:
                for m_key, reg_key, lbl_f in [
                    ("marginal_a", "main_A", fa_nm),
                    ("marginal_b", "main_B", fb_nm),
                ]:
                    main_reg = reg_eff.get(reg_key)
                    if isinstance(main_reg, dict) and main_reg.get("applicable"):
                        _append_polynomial_regression_block(
                            pag, main_reg, context_label=f"{lbl_f} (Efeito Principal)", alpha_pct=alpha_pct, show_dose_table=True
                        )
                        continue
                    marg = res.get(m_key) or {}
                    s_lv = marg.get("sorted_levels") or []
                    if s_lv:
                        m_rows = []
                        for lv in s_lv:
                            nv_lv = marg["ns"].get(lv, "")
                            try:
                                n_txt = f"{int(nv_lv)} ⚠" if int(nv_lv) < 3 else str(int(nv_lv))
                            except Exception:
                                n_txt = str(nv_lv)
                            m_rows.append([
                                str(lv),
                                n_txt,
                                _fmt_num(marg["means"].get(lv), 4),
                                _fmt_num(marg["sds"].get(lv), 4),
                                str(marg["letters"].get(lv, "")),
                            ])
                        pag.add_table([f"{lbl_f} (Efeito Principal)", "N", "Média", "DP", f"Tukey ({alpha_pct}%)"], m_rows)
        elif isinstance(reg_uni, dict) and reg_uni.get("applicable"):
            _append_polynomial_regression_block(
                pag, reg_uni, context_label=tv, alpha_pct=alpha_pct, show_dose_table=True
            )
        else:
            s_trts = res.get("sorted_treats") or []
            t_rows = []
            for rank_i, t in enumerate(s_trts, 1):
                nv_t = (res.get("ns") or {}).get(t, "")
                try:
                    n_txt = f"{int(nv_t)} ⚠" if int(nv_t) < 3 else str(int(nv_t))
                except Exception:
                    n_txt = str(nv_t)
                t_rows.append([
                    str(rank_i),
                    str(t),
                    n_txt,
                    _fmt_num((res.get("means") or {}).get(t), 4),
                    _fmt_num((res.get("sds") or {}).get(t), 4),
                    f"{_fmt_num((res.get('means') or {}).get(t), 4)} {(res.get('letters') or {}).get(t, '')}".strip(),
                ])
            pag.add_table(["Rank", "Tratamento", "N", "Média", "DP", f"Média + Tukey ({alpha_pct}%)"], t_rows)

        if include_charts:
            for ci in chart_items:
                c_path = ci.get("path") if isinstance(ci, dict) else str(ci)
                c_var = ci.get("variable", "") if isinstance(ci, dict) else ""
                c_mode = str(ci.get("mode") or ci.get("kind") or "").upper() if isinstance(ci, dict) else ""
                if not c_path or c_path in rendered_paths:
                    continue
                if (c_var == tv) or (not c_var and tv.lower() in os.path.basename(c_path).lower()):
                    is_reg_chart = ("REGRESS" in c_mode) or ("regress" in os.path.basename(c_path).lower())
                    cap = (
                        f"Curva de Regressão Polinomial — {tv} ({design})"
                        if is_reg_chart
                        else f"Gráfico — {tv} ({design})"
                    )
                    pag.add_chart_image(c_path, caption=cap, height_mm=84.0 if is_reg_chart else 78.0)
                    rendered_paths.add(c_path)


def _append_ml_zones_and_hotspots_block(pag, ml_summary=None, hotspot_summary=None, chart_items=None, tv="", flbl="", include_charts=True, rendered_paths=None):
    """Renderiza tabelas compactas de Zonas de Manejo (K-Means++) e Manchas Espaciais (Gi* / Moran's I)."""
    if isinstance(hotspot_summary, dict) and hotspot_summary.get("n_valid"):
        mi = hotspot_summary.get("moran_i")
        mp = hotspot_summary.get("moran_p")
        pat = hotspot_summary.get("spatial_pattern") or ""
        hs_hdr = ["Coldspot 99%", "Coldspot 95%", "Neutro", "Hotspot 95%", "Hotspot 99%", "Moran's I (p)"]
        hs_rows = [[
            _fmt_pct_pt(hotspot_summary.get("pct_coldspot_99")),
            _fmt_pct_pt(hotspot_summary.get("pct_coldspot_95")),
            _fmt_pct_pt(hotspot_summary.get("pct_neutral")),
            _fmt_pct_pt(hotspot_summary.get("pct_hotspot_95")),
            _fmt_pct_pt(hotspot_summary.get("pct_hotspot_99")),
            f"{_fmt_num(mi, 3)} ({_fmt_p_eq(mp)})" if mi is not None else "-",
        ]]
        lbl_h = f"Manchas Espaciais (Getis-Ord Gi* / Moran's I) — {flbl or tv}"
        pag.add_paragraph(f"{lbl_h}{f' — Padrão: {pat}' if pat else ''}", size_pt=8.1, bold=True, color="#B0284B")
        pag.add_table(hs_hdr, hs_rows)
        lisa = hotspot_summary.get("lisa_summary")
        if isinstance(lisa, dict):
            pag.add_paragraph(
                f"LISA (Local Moran's I): HH (Mancha Alta) = {_fmt_pct_pt(lisa.get('pct_hh'))} | "
                f"LL (Mancha Baixa) = {_fmt_pct_pt(lisa.get('pct_ll'))} | "
                f"HL (Outlier Alto) = {_fmt_pct_pt(lisa.get('pct_hl'))} | "
                f"LH (Falha Pontual) = {_fmt_pct_pt(lisa.get('pct_lh'))}",
                size_pt=7.6, color="#455A64",
            )

    if isinstance(ml_summary, dict) and ml_summary.get("clusters"):
        k_sel = ml_summary.get("k_selected", len(ml_summary["clusters"]))
        sil = ml_summary.get("silhouette")
        r2 = ml_summary.get("r2_explained")
        ch = ml_summary.get("calinski_harabasz")
        pag.add_paragraph(
            f"Zonas de Manejo (ML — {ml_summary.get('method', 'K-Means++')}): k = {k_sel} zonas | "
            f"Silhouette = {_fmt_num(sil, 3)} | R² Explicado = {_fmt_pct_pt(float(r2) * 100.0 if r2 is not None else None)} | "
            f"Calinski-Harabasz = {_fmt_num(ch, 1)}",
            size_pt=8.1, bold=True, color="#157006",
        )
        c_rows = []
        for cl in ml_summary["clusters"]:
            c_rows.append([
                str(cl.get("label") or f"Zona {cl.get('cluster_id', '')}"),
                _fmt_pct_pt(cl.get("pct_area")),
                _fmt_num(cl.get("mean"), 4),
                _fmt_num(cl.get("median"), 4),
                _fmt_num(cl.get("sd"), 4),
                f"{_fmt_num(cl.get('min'), 3)} – {_fmt_num(cl.get('max'), 3)}",
            ])
        pag.add_table(["Zona ML", "Área (%)", "Média", "Mediana", "DP", "Faixa (Min–Max)"], c_rows)

    if include_charts and chart_items:
        for ci in chart_items:
            if not isinstance(ci, dict):
                continue
            if str(ci.get("mode") or "").upper() != "ML_ZONAS":
                continue
            c_path = ci.get("path") or ""
            c_var = str(ci.get("variable") or "")
            c_fl = str(ci.get("field_label") or "")
            if rendered_paths is not None and c_path in rendered_paths:
                continue
            if (not c_var or c_var == tv) and (not flbl or not c_fl or c_fl == flbl):
                pag.add_chart_image(c_path, caption=f"Zonas de Manejo (K-Means++ / Silhouette) — {flbl or tv}", height_mm=78.0)
                if rendered_paths is not None:
                    rendered_paths.add(c_path)


def _append_spatiotemporal_persistence_block(pag, pers_summary, chart_items=None, tv="", include_charts=True, rendered_paths=None):
    """Renderiza seção de Manchas Persistentes e Dinâmica Espaço-Temporal (3B / 03D)."""
    if not isinstance(pers_summary, dict):
        return
    gs = pers_summary.get("global_summary") or {}
    by_u = pers_summary.get("by_unit") or {}
    if not gs and not by_u:
        return

    pag.add_section_heading(f"Manchas Persistentes e Padrões Espaço-Temporais — {tv}", color="#5B2C6F")
    if gs:
        pag.add_paragraph(
            f"Balanço Espaço-Temporal Global ({pers_summary.get('n_dates', '-')} datas, "
            f"{_fmt_num(gs.get('total_area_ha'), 2)} ha avaliados): "
            f"Baixo Persistente / Mancha Crônica = {_fmt_pct_pt(gs.get('pct_cronica'))} ({_fmt_num(gs.get('area_cronica_ha'), 2)} ha) | "
            f"Queda / Degradação = {_fmt_pct_pt(gs.get('pct_queda'))} | "
            f"Alta Instabilidade = {_fmt_pct_pt(gs.get('pct_instavel'))} | "
            f"Estável = {_fmt_pct_pt(gs.get('pct_estavel'))} | "
            f"Ganho Progressivo = {_fmt_pct_pt(gs.get('pct_ganho'))} | "
            f"Alto Persistente = {_fmt_pct_pt(gs.get('pct_alto_persistente'))}",
            size_pt=7.9, bold=True, color="#373A68",
        )

    if by_u:
        p_rows = []
        for uid, u_st in by_u.items():
            p_rows.append([
                str(uid),
                _fmt_pct_pt(u_st.get("pct_cronica")),
                _fmt_pct_pt(u_st.get("pct_queda")),
                _fmt_pct_pt(u_st.get("pct_instavel")),
                _fmt_pct_pt(u_st.get("pct_ganho")),
                _fmt_pct_pt(u_st.get("pct_alto_persistente")),
                _fmt_num(u_st.get("area_cronica_ha"), 2),
            ])
        pag.add_table(
            ["Talhão", "Crônica %", "Queda %", "Instável %", "Ganho %", "Alto Pers. %", "Área Crôn. (ha)"],
            p_rows,
        )

    traj = pers_summary.get("trajectory_clusters") or {}
    if isinstance(traj, dict) and traj.get("clusters"):
        pag.add_paragraph(
            f"Agrupamento de Trajetórias Temporais (K-Means++, k = {traj.get('k_selected', len(traj['clusters']))}, "
            f"Silhouette = {_fmt_num(traj.get('silhouette'), 3)}): "
            + " | ".join(
                f"{c.get('label', 'Perfil')}: {_fmt_pct_pt(c.get('pct_area'))}"
                for c in traj["clusters"][:5]
            ),
            size_pt=7.6, color="#455A64",
        )

    if include_charts and chart_items:
        for ci in chart_items:
            if not isinstance(ci, dict):
                continue
            if str(ci.get("mode") or "").upper() != "PADROES_ESPACOTEMPORAIS":
                continue
            c_path = ci.get("path") or ""
            c_var = str(ci.get("variable") or "")
            if rendered_paths is not None and c_path in rendered_paths:
                continue
            if not c_var or c_var == tv:
                pag.add_chart_image(c_path, caption=f"Manchas Persistentes e Padrões Espaço-Temporais — {tv}", height_mm=80.0)
                if rendered_paths is not None:
                    rendered_paths.add(c_path)


def _append_field_or_timeseries_pages(pag, bundle, selected_vars=None, selected_fields=None, include_charts=True):
    results = (bundle or {}).get("results") or []
    chart_items = (bundle or {}).get("chart_items") or []
    sel_v = set(selected_vars) if selected_vars else None
    sel_f = set(selected_fields) if selected_fields else None
    rendered_paths = set()

    for res in results:
        mode = str(res.get("mode", ""))
        tv = str(res.get("variable", ""))
        flbl = str(res.get("field_label", ""))
        if sel_v is not None and tv not in sel_v:
            continue
        if mode == "DENTRO_TALHAO" and sel_f is not None and flbl not in sel_f:
            continue

        if mode == "DENTRO_TALHAO":
            pag.add_section_heading(f"Talhão: {flbl} — Variável: {tv}", color="#157006")
            sp_basis = str(res.get("sampling_basis") or "")
            n_sc = int(res.get("n_spatial_cells") or 0)
            mi = res.get("moran_i")
            mp = res.get("moran_p")
            spat = str(res.get("spatial_pattern") or "")
            info_parts = []
            if sp_basis == "SUBBLOCOS_ESPACIAIS_INTRATALHAO" and n_sc > 0:
                info_parts.append(f"Base: {n_sc} sub-blocos espaciais intra-talhão")
            if mi is not None:
                info_parts.append(f"Moran's I = {_fmt_num(mi, 3)} ({_fmt_p_eq(mp)}{f', {spat}' if spat else ''})")
            if info_parts:
                pag.add_paragraph(" | ".join(info_parts), size_pt=7.8, color="#37474F")

            dt_alerts = _collect_assumption_alerts(res, kind="DENTRO_TALHAO")
            if dt_alerts:
                pag.add_alert_box(dt_alerts, title=f"Alertas Estatísticos — {flbl or tv}")

            rows = [[
                str(res.get("N", "")),
                _fmt_num(res.get("mean"), 4),
                _fmt_num(res.get("median"), 4),
                _fmt_num(res.get("sd"), 4),
                _fmt_num(res.get("cv_pct"), 2),
                _fmt_num(res.get("p10"), 4),
                _fmt_num(res.get("p90"), 4),
                _fmt_num(res.get("iqr"), 4),
            ]]
            pag.add_table(["N", "Média", "Mediana", "DP", "CV%", "P10", "P90", "IQR"], rows)
            z_rows = [[
                f"{_fmt_num(res.get('pct_baixo', res.get('pct_low')), 1)}%",
                f"{_fmt_num(res.get('pct_medio', res.get('pct_mid')), 1)}%",
                f"{_fmt_num(res.get('pct_alto', res.get('pct_high')), 1)}%",
                _fmt_num(res.get("iud_pct"), 2),
                _fmt_num(res.get("r_x", res.get("grad_x")), 4),
                _fmt_num(res.get("r_y", res.get("grad_y")), 4),
            ]]
            pag.add_table(["Zona Baixo", "Zona Médio", "Zona Alto", "IUD%", "Grad. X", "Grad. Y"], z_rows)

            _append_ml_zones_and_hotspots_block(
                pag,
                ml_summary=res.get("ml_summary"),
                hotspot_summary=res.get("hotspot_summary"),
                chart_items=chart_items,
                tv=tv,
                flbl=flbl,
                include_charts=include_charts,
                rendered_paths=rendered_paths,
            )

            if include_charts:
                for ci in chart_items:
                    if not isinstance(ci, dict):
                        continue
                    c_mode = str(ci.get("mode") or "").upper()
                    c_path = ci.get("path") or ""
                    if c_mode in ("", "DENTRO_TALHAO") and ci.get("variable") == tv and ci.get("field_label") == flbl and c_path not in rendered_paths:
                        pag.add_chart_image(c_path, caption=f"Distribuição e Zonas — {flbl} ({tv})")
                        rendered_paths.add(c_path)

        elif mode == "ENTRE_TALHOES":
            pag.add_section_heading(f"Comparação Entre Talhões — {tv}", color="#0277BD")
            basis_lbl_map = {
                "FEICOES": "Feições (polígonos/talhão)",
                "SUBBLOCOS_ESPACIAIS_INTRATALHAO": "Sub-blocos Espaciais Intra-Talhão",
                "ZONAS_CHI2_VETOR": "Transição de Zonas χ² (Apenas Vetor)",
                "COMPARACAO_DIRETA_N1": "Polígono Único (N=1)",
            }
            basis_txt = basis_lbl_map.get(str(res.get("sampling_basis") or ""), str(res.get("sampling_basis") or "Feições"))
            eps_sq = res.get("epsilon_sq")
            lev_p = res.get("levene_p")
            z_chi2 = res.get("zone_chi2")
            z_p = res.get("zone_chi2_p")
            cram_v = res.get("cramers_v")

            hdr_parts = [
                f"Base: {basis_txt}",
                f"Teste: {res.get('test_name', '')}",
                f"Estatística = {_fmt_num(res.get('global_stat'), 4)} ({_fmt_p_eq(res.get('global_p'))})",
            ]
            if eps_sq is not None and float(eps_sq) > 0:
                hdr_parts.append(f"ε² = {_fmt_num(eps_sq, 3)}")
            if lev_p is not None and str(res.get("sampling_basis") or "") in ("FEICOES", "SUBBLOCOS_ESPACIAIS_INTRATALHAO"):
                lev_flag = " ⚠" if _is_p_below(lev_p, 0.05) else ""
                hdr_parts.append(f"Levene {_fmt_p_eq(lev_p)}{lev_flag}")
            if res.get("has_zones") and z_chi2 is not None:
                hdr_parts.append(f"Zonas χ² = {_fmt_num(z_chi2, 2)} ({_fmt_p_eq(z_p)}, V = {_fmt_num(cram_v, 3)})")
            pag.add_paragraph(" | ".join(hdr_parts))

            if res.get("method_note"):
                pag.add_paragraph(f"Nota metodológica: {res['method_note']}", size_pt=7.5, color="#455A64")

            et_alerts = _collect_assumption_alerts(res, kind="ENTRE_TALHOES")
            if et_alerts:
                pag.add_alert_box(et_alerts, title=f"Alertas de Pressupostos e Parâmetros — Entre Talhões ({tv})")

            spg = res.get("group_stats") or res.get("stats_per_group") or {}
            g_rows = []
            sb_mode = str(res.get("sampling_basis") or "")
            for g in (res.get("sorted_groups") or []):
                gs = spg.get(g) or {}
                pb, pm, pa = gs.get("pct_baixo"), gs.get("pct_medio"), gs.get("pct_alto")
                z_col = (
                    f"{_fmt_num(pb, 0)}/{_fmt_num(pm, 0)}/{_fmt_num(pa, 0)}%"
                    if (pb is not None and pm is not None and pa is not None)
                    else "-"
                )
                gap_s = _fmt_signed(gs.get("gap_to_best_pct"), dec=1, suffix="%")
                n_raw = gs.get("n", "")
                n_disp = (
                    f"{n_raw} ({gs['n_subblocks']}c)"
                    if gs.get("n_subblocks") and int(n_raw or 0) == 1
                    else str(n_raw)
                )
                try:
                    if sb_mode == "FEICOES" and int(n_raw or 0) < 3:
                        n_disp = f"{n_disp} ⚠"
                except Exception:
                    pass
                g_rows.append([
                    str(g),
                    n_disp,
                    _fmt_num(gs.get("mean"), 4),
                    _fmt_num(gs.get("sd"), 4),
                    f"{_fmt_num(gs.get('iud_pct'), 1)}%" if gs.get("iud_pct") is not None else "-",
                    z_col,
                    gap_s,
                    str((res.get("letters") or {}).get(g, "-")),
                ])
            pag.add_table(["Talhão", "N", "Média", "DP", "IUD%", "Zonas B/M/A", "Δ vs Líder", "Grupo"], g_rows)

            pw = res.get("pairwise") or []
            if pw:
                pw_rows = []
                for p in pw:
                    cd = p.get("cliffs_delta")
                    hg = p.get("hedges_g")
                    if cd is not None and math.isfinite(float(cd)):
                        eff_num = f"δ={_fmt_signed(cd, dec=2)}"
                    elif hg is not None and math.isfinite(float(hg)):
                        eff_num = f"g={_fmt_signed(hg, dec=2)}"
                    else:
                        eff_num = "-"
                    pw_rows.append([
                        p.get("pair", ""),
                        _fmt_num(p.get("diff_mean"), 4),
                        p.get("stat_label", ""),
                        _fmt_p(p.get("p_adj")),
                        eff_num,
                        str(p.get("effect_label") or "-"),
                    ])
                pag.add_table(["Comparação", "Dif. Média", "Estatística", "p (Holm/Adj)", "Tam. Efeito", "Magnitude"], pw_rows)

            if include_charts:
                for ci in chart_items:
                    c_path = ci.get("path") if isinstance(ci, dict) else str(ci)
                    c_var = ci.get("variable", "") if isinstance(ci, dict) else ""
                    c_mode = str(ci.get("mode", "") if isinstance(ci, dict) else "").upper()
                    if c_var == tv and c_mode in ("", "ENTRE_TALHOES") and c_path not in rendered_paths:
                        pag.add_chart_image(c_path, caption=f"Comparação Entre Talhões — {tv}", height_mm=102.0)
                        rendered_paths.add(c_path)

            _append_ml_zones_and_hotspots_block(
                pag,
                ml_summary=res.get("ml_summary"),
                hotspot_summary=res.get("hotspot_summary"),
                chart_items=chart_items,
                tv=tv,
                flbl="",
                include_charts=include_charts,
                rendered_paths=rendered_paths,
            )

        elif mode == "SERIE_TEMPORAL":
            pag.add_section_heading(f"Série Temporal — {tv} ({res.get('n_dates', 0)} datas)", color="#B0284B")
            t_nm = str(res.get("test_name") or "Teste Longitudinal")
            basis = str(res.get("sampling_basis") or "")
            n_ps = int(res.get("n_paired_samples") or 0)
            if basis == "SUBBLOCOS_ESPACIAIS_PAREADOS" and n_ps > 0:
                u_desc = f"{res.get('n_units', 1)} talhão ({n_ps} sub-blocos espaciais pareados)"
            elif basis == "TRANSICAO_ZONAS_CHI2":
                u_desc = f"{res.get('n_units', 1)} talhão (transição de zonas χ²)"
            else:
                u_desc = f"{res.get('n_units', 0)} unidade(s) monitorada(s)"
            r_sp = res.get("spatial_r")
            r_part = f" | Estabilidade Espacial r = {_fmt_num(r_sp, 3)}" if (r_sp is not None and math.isfinite(float(r_sp))) else ""
            zt = res.get("zone_transition") or {}
            z_part = (
                f" | Transição Zonas χ² = {_fmt_num(zt.get('chi2_stat'), 2)} ({_fmt_p_eq(zt.get('p_val'))})"
                if zt.get("has_zones")
                else ""
            )
            pag.add_paragraph(
                f"Base: {u_desc} | {t_nm}: Estatística = {_fmt_num(res.get('global_stat'), 4)} | {_fmt_p_eq(res.get('global_p'))}{r_part}{z_part}"
            )
            ts_alerts = _collect_assumption_alerts(res, kind="SERIE_TEMPORAL")
            if ts_alerts:
                pag.add_alert_box(ts_alerts, title=f"Alertas de Pressupostos e Parâmetros — Série Temporal ({tv})")
            df_s = res.get("diff_raster_summary")
            if isinstance(df_s, dict):
                pag.add_paragraph(
                    f"Mapa de Diferença Temporal (Δ = Final − Inicial): "
                    f"Ganho = {_fmt_num(df_s.get('pct_gain'), 1)}% | "
                    f"Estável = {_fmt_num(df_s.get('pct_stable'), 1)}% | "
                    f"Queda = {_fmt_num(df_s.get('pct_loss'), 1)}% "
                    f"(Δ médio = {_fmt_num(df_s.get('mean_delta'), 4)})",
                    bold=True, color="#157006",
                )

            d_lets = res.get("date_letters") or {}
            evo_rows = []
            for d in (res.get("date_summary") or []):
                raw_dl = str(d.get("date_label", ""))
                disp_dl = format_date_display_pt(raw_dl or d.get("date_code", ""))
                p10v, p90v = d.get("p10"), d.get("p90")
                p_rng = (
                    f"{_fmt_num(p10v, 3)}–{_fmt_num(p90v, 3)}"
                    if (p10v is not None and p90v is not None and math.isfinite(float(p10v)) and math.isfinite(float(p90v)))
                    else "-"
                )
                if d.get("pct_baixo") is not None and d.get("pct_medio") is not None and d.get("pct_alto") is not None:
                    z_col = f"{_fmt_num(d.get('pct_baixo'), 0)}/{_fmt_num(d.get('pct_medio'), 0)}/{_fmt_num(d.get('pct_alto'), 0)}%"
                else:
                    z_col = "-"
                let_v = d_lets.get(raw_dl, d_lets.get(disp_dl, "-"))
                evo_rows.append([
                    disp_dl,
                    f"+{int(round(d.get('days_elapsed', 0.0)))}d",
                    _fmt_num(d.get("mean"), 4),
                    _fmt_num(d.get("median"), 4),
                    _fmt_num(d.get("sd"), 4),
                    p_rng,
                    z_col,
                    str(let_v),
                ])
            pag.add_table(["Data", "Dias", "Média", "Mediana", "DP", "P10–P90", "Zonas B/M/A", "Grupo"], evo_rows)

            steps = res.get("step_comparisons") or []
            if steps:
                st_rows = [
                    [
                        format_date_display_pt(s.get("pair", "")),
                        str(int(round(s.get("days_gap", 0.0)))),
                        str(s.get("n_pairs", "")),
                        _fmt_num(s.get("diff_mean"), 4),
                        _fmt_num(s.get("daily_rate"), 5),
                        _fmt_num(s.get("r_pearson"), 2) if s.get("r_pearson") is not None else "-",
                        _fmt_p(s.get("p_t")),
                        _fmt_p(s.get("p_w")),
                    ]
                    for s in steps
                ]
                pag.add_table(["Intervalo", "Δ Dias", "N pares", "Delta", "Taxa/dia", "r Esp.", "p (t par.)", "p (Wilcoxon)"], st_rows)

            aac_an = res.get("aacvv_anova")
            is_exp_ts = isinstance(aac_an, dict) or bool(res.get("treat_summary"))
            if isinstance(aac_an, dict):
                pag.add_paragraph(
                    f"ANOVA da AACVV ({aac_an.get('design', 'DIC')}): F = {_fmt_num(aac_an.get('f_treat'), 3)} | "
                    f"{_fmt_p_eq(aac_an.get('p_treat'))} | CV = {_fmt_num(aac_an.get('cv_pct'), 2)}%",
                    bold=True, color="#157006",
                )
                t_sum = res.get("treat_summary") or []
                if t_sum:
                    ts_rows = [
                        [it.get("treat", ""), str(it.get("n_units", "")), _fmt_num(it.get("mean_aacvv"), 3), _fmt_num(it.get("sd_aacvv"), 3), str(it.get("letter_aacvv", ""))]
                        for it in t_sum
                    ]
                    pag.add_table(["Tratamento", "N", "AACVV Média", "DP", "Tukey"], ts_rows)

            um_list = res.get("unit_metrics") or []
            if um_list:
                if is_exp_ts:
                    u_rows = [
                        [
                            str(u.get("unit_id", u.get("uid", ""))),
                            str(u.get("treat") or "-"),
                            _fmt_num(u.get("first_val", u.get("start_val")), 4),
                            _fmt_num(u.get("last_val", u.get("end_val")), 4),
                            _fmt_num(u.get("peak_val"), 4),
                            _fmt_num(u.get("aacvv"), 3),
                        ]
                        for u in um_list[:40]
                    ]
                    pag.add_table(["Parcela", "Tratamento", "Inicial", "Final", "Pico", "AACVV"], u_rows)
                else:
                    u_rows = [
                        [
                            str(u.get("unit_id", u.get("uid", ""))),
                            _fmt_num(u.get("first_val", u.get("start_val")), 4),
                            _fmt_num(u.get("last_val", u.get("end_val")), 4),
                            f"{_fmt_num(u.get('peak_val'), 3)} ({format_date_display_pt(u.get('peak_date', ''))})",
                            f"{_fmt_num(u.get('delta_pct'), 1)}%",
                            _fmt_num(u.get("aacvv"), 3),
                            _fmt_p(u.get("p_intra")) if u.get("p_intra") is not None else "-",
                        ]
                        for u in um_list[:40]
                    ]
                    pag.add_table(["Talhão", "Inicial", "Final", "Pico (Data)", "Δ (%)", "AACVV", "p Intra"], u_rows)

            if include_charts:
                for ci in chart_items:
                    c_path = ci.get("path") if isinstance(ci, dict) else str(ci)
                    c_var = ci.get("variable", "") if isinstance(ci, dict) else ""
                    c_mode = str(ci.get("mode", "") if isinstance(ci, dict) else "").upper()
                    if c_var == tv and c_mode in ("", "SERIE_TEMPORAL") and c_path not in rendered_paths:
                        pag.add_chart_image(c_path, caption=f"Série Temporal — {tv}")
                        rendered_paths.add(c_path)

            if res.get("persistence_summary"):
                _append_spatiotemporal_persistence_block(
                    pag,
                    res["persistence_summary"],
                    chart_items=chart_items,
                    tv=tv,
                    include_charts=include_charts,
                    rendered_paths=rendered_paths,
                )

    # Garante renderização de gráficos ML/Padrões mesmo quando anexados globalmente ao bundle sem variável específica
    if include_charts and chart_items:
        for ci in chart_items:
            if not isinstance(ci, dict):
                continue
            c_path = ci.get("path") or ""
            c_mode = str(ci.get("mode") or "").upper()
            if not c_path or c_path in rendered_paths:
                continue
            if c_mode == "ML_ZONAS":
                pag.add_chart_image(c_path, caption=f"Zonas de Manejo (K-Means++) — {ci.get('variable') or 'Índice'}", height_mm=78.0)
                rendered_paths.add(c_path)
            elif c_mode == "PADROES_ESPACOTEMPORAIS":
                pag.add_chart_image(c_path, caption=f"Manchas Persistentes Espaço-Temporais — {ci.get('variable') or 'Índice'}", height_mm=80.0)
                rendered_paths.add(c_path)


def _append_study_description_header(pag, bundle, vector_layer=None, raster_layer=None, raster_source=None):
    """Renderiza a descrição do estudo (Responsável Técnico, Instituição, Data DD/MM/AAAA, Fonte do Raster e Índice) no topo da Página 2."""
    meta = (bundle or {}).get("study_metadata") or {}
    scope = str((bundle or {}).get("scope", "EXPERIMENTAL")).upper()
    idx_nm = str((bundle or {}).get("index_name", "INDICE"))
    dt_tag = str((bundle or {}).get("date_tag", ""))
    dt_disp = format_date_display_pt(dt_tag) or str((bundle or {}).get("date_display") or "")
    crs_txt = (
        vector_layer.crs().authid() if (vector_layer is not None and hasattr(vector_layer, "crs") and vector_layer.crs().isValid())
        else (raster_layer.crs().authid() if (raster_layer is not None and hasattr(raster_layer, "crs") and raster_layer.crs().isValid())
              else ((bundle or {}).get("spatial_context") or {}).get("crs_authid", "N/D"))
    )
    resp_tecnico = str(meta.get("responsavel") or "").strip() or "Não informado"
    inst_pesquisa = str(meta.get("instituicao") or "").strip() or INSTITUTION_SHORT
    tech = resolve_index_technical_info(idx_nm, bundle=bundle, raster_layer=raster_layer)
    src_line = _format_raster_source_compact(raster_source or {}, max_len=110)
    plat_hint = str((raster_source or {}).get("platform_hint") or "").strip()
    plat_part = f"  |  Plataforma: {plat_hint}" if (plat_hint and plat_hint != "Indefinido") else ""
    lines = [
        f"Responsável Técnico: {resp_tecnico}  |  Instituição de Pesquisa: {inst_pesquisa}",
        f"Projeto: {meta.get('projeto') or 'Não informado'}  |  Local: {meta.get('local') or '-'}",
        f"Cultivo: {meta.get('cultivo') or '-'}  |  Terreno / Solo: {meta.get('terreno') or '-'}",
        f"Escopo / Data / SRC: {scope} • {dt_disp or '-'} • {crs_txt}",
        f"Fonte do Raster: {src_line}{plat_part}",
        f"Índice Analisado: {tech['code']} ({tech['title']}) — Fórmula: {tech['formula']}",
    ]
    if meta.get("pesquisa"):
        lines.append(f"Observações: {str(meta['pesquisa']).strip()}")

    pag.add_section_heading("Descrição do Estudo e Identificação Técnica", color="#373A68")
    pag.add_paragraph("\n".join(lines), size_pt=7.9, bold=False, color="#263238")


def _append_raster_quality_section(pag, bundle, raster_source, qa_summary):
    """Renderiza a seção Fonte do Raster e Análise de Qualidade da Imagem (Pré-Voo / QA) na Página 2."""
    scope = str((bundle or {}).get("scope", "EXPERIMENTAL")).upper()
    rs = raster_source if isinstance(raster_source, dict) else {}
    qa = qa_summary if isinstance(qa_summary, dict) else {}
    if not rs and not qa:
        return

    pag.add_section_heading("Fonte do Raster e Análise de Qualidade da Imagem (Pré-Voo / QA)", color="#157006")

    unit_lbl = "pixels/talhão" if ("TALH" in scope or "SERIE" in scope) else "pixels/parcela"
    n_sc = qa.get("n_scenes")
    gsd_min, gsd_max, gsd_x = qa.get("gsd_min_m"), qa.get("gsd_max_m"), qa.get("gsd_x_m")
    if n_sc and gsd_min is not None and gsd_max is not None and float(gsd_min) > 0 and abs(float(gsd_max) - float(gsd_min)) / float(gsd_min) > 0.05:
        gsd_str = f"{_fmt_gsd_pt(gsd_min)} a {_fmt_gsd_pt(gsd_max)} ({int(n_sc)} cenas)"
    elif n_sc:
        gsd_str = f"{_fmt_gsd_pt(gsd_x)} ({int(n_sc)} cenas)"
    else:
        gsd_str = _fmt_gsd_pt(gsd_x)

    b_cnt = qa.get("band_count") or rs.get("band_count") or 0
    b_list = qa.get("discovered_bands") or rs.get("bands_used") or []
    b_desc = f"{b_cnt or len(b_list)} banda(s) ({', '.join(str(x) for x in b_list)})" if b_list else (f"{b_cnt} banda(s)" if b_cnt else "N/D")
    dtype_s = str(qa.get("dtype_name") or "N/D")

    src_nm = str(rs.get("source_name") or "").strip()
    der_nm = str(rs.get("derived_raster_name") or "").strip()
    if src_nm and der_nm and der_nm != src_nm:
        arq_str = f"{src_nm}  (Derivado: {der_nm})"
    else:
        arq_str = src_nm or der_nm or "Não informado"

    qa_rows = [
        ["Fonte / Sensor", str(rs.get("sensor_label") or "Não informado")],
        ["Arquivo / Origem", arq_str],
        ["Sistema de Referência (SRC)", str(qa.get("crs_authid") or rs.get("crs_authid") or "N/D")],
        ["Resolução Espacial (GSD)", gsd_str],
    ]
    w_px, h_px = int(qa.get("width_px") or 0), int(qa.get("height_px") or 0)
    if w_px > 0 and h_px > 0:
        qa_rows.append(["Dimensões do Raster", f"{w_px} × {h_px} pixels"])
    qa_rows.append(["Bandas / Tipo de Dado", f"{b_desc} — {dtype_s}"])
    if qa.get("est_px_per_plot") is not None:
        qa_rows.append(["Densidade Amostral Estimada", f"~{fmt_br(qa['est_px_per_plot'], decimals=1)} {unit_lbl}"])
    qa_rows.append(["Pixels NoData na ROI", _fmt_pct_pt(qa.get("nodata_pct"))])
    qa_rows.append(["Saturação Radiométrica", _fmt_pct_pt(qa.get("saturation_pct"))])
    if qa.get("cloud_pct") is not None:
        scl_tag = " (máscara SCL aplicada)" if qa.get("scl_applied") else ""
        qa_rows.append(["Nuvens / Sombras (SCL)", f"{_fmt_pct_pt(qa.get('cloud_pct'))}{scl_tag}"])
    if qa.get("boa_offset") is not None and float(qa.get("boa_offset")) < 0:
        qa_rows.append(["Offset Radiométrico Sentinel-2", f"BOA_ADD_OFFSET = {int(float(qa['boa_offset']))} DN (compensado)"])
    qa_rows.append(["Status Pré-Voo (QA)", str(qa.get("status_label") or "Inspeção Parcial")])

    pag.add_table(["Parâmetro de Qualidade / Fonte", "Diagnóstico Registrado"], qa_rows)

    per_date = rs.get("per_date_sources") or []
    if per_date:
        pd_rows = []
        for pd_it in per_date:
            pd_rows.append([
                format_date_display_pt(pd_it.get("date_display") or pd_it.get("date_code") or ""),
                _truncate_txt(pd_it.get("sensor_label") or "N/D", 32),
                _truncate_txt(pd_it.get("source_name") or "N/D", 28),
                _fmt_gsd_pt(pd_it.get("gsd_x_m")),
                _fmt_pct_pt(pd_it.get("nodata_pct")),
                _fmt_pct_pt(pd_it.get("cloud_pct")) if pd_it.get("cloud_pct") is not None else "-",
                str(pd_it.get("status_label") or "-"),
            ])
        pag.add_table(["Data", "Sensor / Fonte", "Arquivo", "GSD", "NoData", "SCL", "Status QA"], pd_rows)

    warns = qa.get("warnings") or []
    if warns:
        pag.add_paragraph(
            "Alertas e Observações de Qualidade (QA): " + " | ".join(str(w) for w in warns[:5]),
            size_pt=7.7, bold=False, color="#E65100",
        )
    elif str(qa.get("status") or "").lower() == "ok":
        pag.add_paragraph(
            "Verificação Pré-Voo (QA): Nenhum alerta crítico de SRC, densidade amostral, cobertura ou radiometria detectado.",
            size_pt=7.7, bold=False, color="#1B5E20",
        )


def _append_executive_alerts_summary(pag, bundle, selected_vars=None, selected_fields=None):
    """Renderiza resumo executivo de alertas críticos/atenção no topo do laudo (Página 2) quando houver violações."""
    scope = str((bundle or {}).get("scope", "EXPERIMENTAL")).upper()
    results = (bundle or {}).get("results")
    if not isinstance(results, list) or not results:
        return
    sel_v = set(selected_vars) if selected_vars else None
    sel_f = set(selected_fields) if selected_fields else None

    filtered_results = []
    for res in results:
        if not isinstance(res, dict):
            continue
        tv = str(res.get("variable") or "")
        flbl = str(res.get("field_label") or "")
        mode = str(res.get("mode") or "")
        if sel_v is not None and tv and tv not in sel_v:
            continue
        if mode == "DENTRO_TALHAO" and sel_f is not None and flbl and flbl not in sel_f:
            continue
        filtered_results.append(res)

    # Evita duplicar o quadro quando há apenas 1 resultado já exibido logo abaixo na mesma Página 2
    if len(filtered_results) <= 1:
        return

    collected = []
    seen_texts = set()
    multi = len(filtered_results) > 1
    for res in filtered_results:
        tv = str(res.get("variable") or "")
        flbl = str(res.get("field_label") or "")
        mode = str(res.get("mode") or "")
        kind = mode if mode in ("DENTRO_TALHAO", "ENTRE_TALHOES", "SERIE_TEMPORAL") else (
            "EXPERIMENTAL" if scope == "EXPERIMENTAL" else ""
        )
        alerts = _collect_assumption_alerts(res, kind=kind)
        ctx = f"{tv}{f' / {flbl}' if flbl else ''}".strip()
        for a in alerts:
            lvl = str(a.get("level") or "warning").lower()
            if lvl not in ("critical", "warning"):
                continue
            txt = str(a.get("text") or "").strip()
            if not txt:
                continue
            disp = f"[{ctx}] {txt}" if (multi and ctx and ctx not in txt) else txt
            key = (lvl, disp)
            if key in seen_texts:
                continue
            seen_texts.add(key)
            collected.append({"level": lvl, "code": a.get("code", ""), "text": disp})

    if not collected:
        return

    # Ordena críticos primeiro e limita o quadro executivo para manter a Página 2 legível
    collected.sort(key=lambda x: 0 if x["level"] == "critical" else 1)
    max_exec = 6
    shown = collected[:max_exec]
    extra = len(collected) - len(shown)
    if extra > 0:
        shown.append({
            "level": "info",
            "code": "MORE_ALERTS",
            "text": f"⚠ Atenção: +{extra} alerta(s) adicional(is) detalhado(s) nas seções estatísticas abaixo.",
        })
    pag.add_alert_box(shown, title="RESUMO DE ALERTAS DE PRESSUPOSTOS E PARÂMETROS")


def _append_extraction_pages(pag, bundle):
    res = (bundle or {}).get("results") or {}
    if isinstance(res, dict):
        info_p = []
        if res.get("indices_calculated"):
            info_p.append("Índices calculados: " + ", ".join(str(x) for x in res["indices_calculated"]))
        if res.get("otsu_threshold") is not None:
            info_p.append(f"Limiar de Otsu: {_fmt_num(res.get('otsu_threshold'), 4)}")
        if res.get("n_plots"):
            info_p.append(f"Unidades extraídas: {res.get('n_plots')}")
        if info_p:
            pag.add_paragraph(" | ".join(info_p), size_pt=8.0, color="#263238")
    if isinstance(res, dict) and res.get("summary_headers") and res.get("summary_rows"):
        pag.add_section_heading("Estatísticas Gerais por Índice / Métrica")
        hdrs = res["summary_headers"][:8]
        rows = [r[:8] for r in res["summary_rows"]]
        pag.add_table(hdrs, rows)


def _add_page_footers(layout):
    total_pages = layout.pageCollection().pageCount()
    for p_idx in range(total_pages):
        pg = layout.pageCollection().page(p_idx)
        sz = pg.pageSize()
        pw = float(sz.width())
        ph = float(sz.height())
        if p_idx == 0:
            # Rodapé discreto na Prancha Paisagem
            _add_label(
                layout,
                f"Página 1 de {total_pages}",
                pw - 36.0, ph - 5.5, 30.0, 4.5, 0, size_pt=6.8, color="#373A68", halign=_ALIGN_RIGHT,
            )
        else:
            _add_label(
                layout,
                f"{PLUGIN_TITLE} — {INSTITUTION_SHORT} | DOI: {ZENODO_DOI}",
                12.0, ph - 11.5, 130.0, 5.0, p_idx, size_pt=7.0, color="#546E7A", halign=_ALIGN_LEFT,
            )
            _add_label(
                layout,
                f"Página {p_idx + 1} de {total_pages}",
                pw - 42.0, ph - 11.5, 30.0, 5.0, p_idx, size_pt=7.2, bold=True, color="#373A68", halign=_ALIGN_RIGHT,
            )


def build_cartographic_print_layout(
    bundle,
    project=None,
    vector_layer=None,
    raster_layer=None,
    selected_vars=None,
    selected_fields=None,
    include_charts=True,
    plugin_dir=None,
    layout_name=None,
):
    """Constrói QgsPrintLayout multipáginas (Pág. 1 A4 Paisagem + Págs. 2..N A4 Retrato) a partir do JSON ReportBundle."""
    proj = project if project is not None else QgsProject.instance()
    layout = QgsPrintLayout(proj)
    layout.initializeDefaults()

    scope = str((bundle or {}).get("scope", "EXPERIMENTAL")).upper()
    idx_nm = str((bundle or {}).get("index_name", "INDICE"))
    dt_tag = str((bundle or {}).get("date_tag", ""))
    dt_disp = format_date_display_pt(dt_tag) or str((bundle or {}).get("date_display") or dt_tag)
    layout.setName(layout_name or f"GEMAP_SR1_{scope}_{idx_nm}_{dt_tag}")

    _build_page1_cartographic_plate(
        layout, proj, bundle, vector_layer=vector_layer, raster_layer=raster_layer, plugin_dir=plugin_dir
    )

    vl_res, rl_res, _ = _resolve_layers(proj, bundle, vector_layer, raster_layer)
    raster_source, qa_summary = _resolve_bundle_source_and_qa(bundle, vector_layer=vl_res, raster_layer=rl_res)

    banner = f"{PLUGIN_TITLE} — Laudo Técnico-Estatístico ({scope} | {idx_nm} | {dt_disp})"
    pag = _PortraitPaginator(layout, banner)
    _append_study_description_header(
        pag, bundle, vector_layer=vl_res, raster_layer=rl_res, raster_source=raster_source
    )
    _append_raster_quality_section(pag, bundle, raster_source, qa_summary)
    _append_executive_alerts_summary(
        pag, bundle, selected_vars=selected_vars, selected_fields=selected_fields
    )

    if scope == "EXPERIMENTAL":
        _append_experimental_pages(pag, bundle, selected_vars=selected_vars, include_charts=include_charts)
    elif scope in ("TALHOES", "SERIE_TEMPORAL"):
        _append_field_or_timeseries_pages(
            pag, bundle, selected_vars=selected_vars, selected_fields=selected_fields, include_charts=include_charts
        )
    else:
        _append_extraction_pages(pag, bundle)

    _add_page_footers(layout)
    return layout


def export_bundle_to_cartographic_pdf(
    bundle,
    pdf_path,
    project=None,
    vector_layer=None,
    raster_layer=None,
    selected_vars=None,
    selected_fields=None,
    include_charts=True,
    plugin_dir=None,
    dpi=300,
):
    """Exporta o ReportBundle para PDF Cartográfico Multipáginas em 300 DPI via QgsLayoutExporter."""
    if os.path.dirname(pdf_path):
        os.makedirs(os.path.dirname(pdf_path), exist_ok=True)
    layout = build_cartographic_print_layout(
        bundle,
        project=project,
        vector_layer=vector_layer,
        raster_layer=raster_layer,
        selected_vars=selected_vars,
        selected_fields=selected_fields,
        include_charts=include_charts,
        plugin_dir=plugin_dir,
    )
    exporter = QgsLayoutExporter(layout)
    pdf_settings = QgsLayoutExporter.PdfExportSettings()
    pdf_settings.dpi = int(dpi)
    pdf_settings.rasterizeWholeImage = False
    res = exporter.exportToPdf(str(pdf_path), pdf_settings)
    ok_code = getattr(QgsLayoutExporter, "Success", 0)
    if res != ok_code or not os.path.isfile(pdf_path):
        raise RuntimeError(f"QgsLayoutExporter.exportToPdf falhou (código={res}) para {pdf_path}.")
    return layout, pdf_path


def open_bundle_in_qgis_composer(
    bundle,
    iface,
    project=None,
    vector_layer=None,
    raster_layer=None,
    selected_vars=None,
    selected_fields=None,
    include_charts=True,
    plugin_dir=None,
):
    """Registra a prancha no Gerenciador de Layouts do projeto e abre no Compositor de Impressão do QGIS."""
    proj = project if project is not None else QgsProject.instance()
    layout = build_cartographic_print_layout(
        bundle,
        project=proj,
        vector_layer=vector_layer,
        raster_layer=raster_layer,
        selected_vars=selected_vars,
        selected_fields=selected_fields,
        include_charts=include_charts,
        plugin_dir=plugin_dir,
    )
    mgr = proj.layoutManager()
    existing = mgr.layoutByName(layout.name())
    if existing is not None:
        mgr.removeLayout(existing)
    mgr.addLayout(layout)
    if iface is not None and hasattr(iface, "openLayoutDesigner"):
        iface.openLayoutDesigner(layout)
    return layout
