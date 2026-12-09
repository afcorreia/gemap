# -*- coding: utf-8 -*-
"""Gerador nativo de PDF Cartográfico Multipáginas (300 DPI) via QgsPrintLayout.

Página 1 (A4 Paisagem 297 x 210 mm): Prancha cartográfica completa (mapa, grade, seta norte SVG,
barra de escala, legenda manual e carimbo institucional GEMAP/CCA/Unioeste).
Páginas 2..N (A4 Retrato 210 x 297 mm): Laudo técnico-estatístico vetorial usando exclusivamente
QgsLayoutItemTextTable + QgsLayoutFrame + QgsLayoutItemPicture (nunca QgsLayoutItemHtml).
"""
import glob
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

from .qt_compat import _resolve_enum_chain
from .vector_ops import configure_plot_layer_labeling
from .version import INSTITUTION_SHORT, PLUGIN_TITLE, ZENODO_DOI
from .workflow_specs import resolve_index_technical_info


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
    if val is None:
        return "-"
    try:
        fv = float(val)
        if not math.isfinite(fv):
            return "-"
        return f"{fv:.{dec}f}"
    except Exception:
        return str(val)


def _add_label(layout, text, x, y, w, h, page_idx, size_pt=9.0, bold=False, color="#1F2937", halign=None, bg_hex=None):
    lbl = QgsLayoutItemLabel(layout)
    lbl.setText(str(text))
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
            if "TALH" in str(scope or "").upper():
                vec_title = "Limites dos Talhões"
            elif "Categorized" in rnd_nm:
                vec_title = "Tratamentos (Parcelas)"
            else:
                vec_title = "Parcelas Experimentais"
            nv.setCustomProperty("legend/title-label", vec_title)
            if hasattr(nv, "setName"):
                nv.setName(vec_title)
            if "Categorized" not in rnd_nm:
                QgsMapLayerLegendUtils.setLegendNodeUserLabel(nv, 0, vec_title)
                leg.model().refreshLayerLegend(nv)
        except Exception:
            pass

    if rl is not None and hasattr(rl, "isValid") and rl.isValid():
        # Garante precisão de 3 casas decimais na rampa de cores mesmo em rasters pré-carregados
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
                            lcfg.setNumericFormat(nf)
                            sf.setLegendSettings(lcfg)
        except Exception:
            pass

        nr = root.addLayer(rl)
        try:
            code = str((tech_info or {}).get("code") or "INDICE")
            r_title = code if code in ("Temp °C", "Daninhas", "FCV%") else f"Índice {code}"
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

    # Painel Lateral Direito (Carimbo Institucional + Descrição + Legenda/Ficha Técnica + DOI: X=212..287 mm)
    px, pw = 212.0, 75.0
    _add_rect(layout, px, 11.0, pw, 24.5, 0, fill_hex="#373A68", stroke_hex="#B0284B", stroke_w="0.6")

    icon_p = _find_plugin_icon(plugin_dir)
    if icon_p:
        pic_logo = QgsLayoutItemPicture(layout)
        pic_logo.setPicturePath(icon_p)
        layout.addLayoutItem(pic_logo)
        pic_logo.attemptMove(_mm_pt(px + 2.5, 13.0), page=0)
        pic_logo.attemptResize(_mm_sz(17.5, 17.5))
        tx_off = 21.5
    else:
        tx_off = 3.0

    _add_label(layout, PLUGIN_TITLE, px + tx_off, 12.6, pw - tx_off - 2.0, 7.0, 0, size_pt=10.2, bold=True, color="#FFFFFF")
    _add_label(layout, INSTITUTION_SHORT, px + tx_off, 19.6, pw - tx_off - 2.0, 5.5, 0, size_pt=7.4, bold=False, color="#DCE1F9")
    _add_label(layout, f"PRANCHA • {scope} • {idx_nm}", px + tx_off, 26.2, pw - tx_off - 2.0, 7.5, 0, size_pt=7.1, bold=True, color="#FFF59D")

    # Bloco de Metadados / Descrição do Estudo (Responsável Técnico e Instituição separados)
    _add_rect(layout, px, 37.5, pw, 66.5, 0, fill_hex="#F8FAFC", stroke_hex="#CFD8DC", stroke_w="0.3")
    _add_label(layout, "DESCRIÇÃO DO ESTUDO", px + 2.0, 38.8, pw - 4.0, 5.5, 0, size_pt=8.2, bold=True, color="#373A68")

    crs_txt = (
        vl.crs().authid() if (vl is not None and vl.crs().isValid())
        else (rl.crs().authid() if (rl is not None and rl.crs().isValid()) else ((bundle or {}).get("spatial_context") or {}).get("crs_authid", "N/D"))
    )
    resp_tecnico = str(meta.get("responsavel") or "").strip() or "Não informado"
    inst_pesquisa = str(meta.get("instituicao") or "").strip() or INSTITUTION_SHORT
    meta_lines = [
        f"Responsável Técnico: {resp_tecnico}",
        f"Instituição de Pesquisa: {inst_pesquisa}",
        f"Projeto: {meta.get('projeto') or 'Não informado'}",
        f"Local: {meta.get('local') or '-'}",
        f"Terreno/Solo: {meta.get('terreno') or '-'}",
        f"Cultivo: {meta.get('cultivo') or '-'}",
        f"Data / Ref.: {dt_tag or '-'}  |  SRC: {crs_txt}",
    ]
    if meta.get("pesquisa"):
        obs = str(meta["pesquisa"]).strip()
        meta_lines.append(f"Obs.: {obs[:95]}{'…' if len(obs) > 95 else ''}")
    _add_label(layout, "\n".join(meta_lines), px + 2.0, 44.8, pw - 4.0, 58.0, 0, size_pt=6.8, bold=False, color="#263238")

    # Bloco de Legenda + Ficha Técnica do Índice (Fórmula + Base Lógica)
    tech = resolve_index_technical_info(idx_nm, bundle=bundle, raster_layer=rl)
    _add_rect(layout, px, 106.0, pw, 73.0, 0, fill_hex="#FFFFFF", stroke_hex="#CFD8DC", stroke_w="0.3")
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
            layout.addLayoutItem(leg)
            leg.attemptMove(_mm_pt(px + 2.0, 107.2), page=0)
            leg.attemptResize(_mm_sz(pw - 4.0, 38.5))
        except Exception:
            _add_label(layout, "LEGENDA\n" + "\n".join(f"• {l.name()}" for l in layers), px + 2.5, 107.5, pw - 5.0, 37.0, 0, size_pt=7.2)
    else:
        _add_label(layout, "LEGENDA\n• Camadas vetoriais/rasters exibidas quando carregadas no projeto.", px + 2.5, 107.5, pw - 5.0, 37.0, 0, size_pt=7.2, color="#607D8B")

    # Subcartão explicativo do índice da prancha dentro do quadro de Legenda
    _add_rect(layout, px + 1.8, 146.5, pw - 3.6, 31.0, 0, fill_hex="#F8FAFC", stroke_hex="#CFD8DC", stroke_w="0.25")
    _add_label(
        layout,
        f"{tech['code']} — {tech['title']}",
        px + 3.0, 147.2, pw - 6.0, 7.2, 0, size_pt=6.7, bold=True, color="#373A68",
    )
    _add_label(
        layout,
        f"Fórmula: {tech['formula']}\nBase lógica: {tech['rationale']} Ref.: {tech['reference']}.",
        px + 3.0, 154.8, pw - 6.0, 22.2, 0, size_pt=6.1, bold=False, color="#263238",
    )

    # Carimbo de Auditoria / DOI Zenodo
    sha_short = str(((bundle or {}).get("provenance") or {}).get("sha256", ""))[:12]
    gen_iso = str((bundle or {}).get("generated_at_iso", ""))[:19].replace("T", " ")
    _add_rect(layout, px, 181.0, pw, 16.0, 0, fill_hex="#EEF2F7", stroke_hex="#373A68", stroke_w="0.35")
    _add_label(
        layout,
        f"DOI: {ZENODO_DOI}\nAuditoria SHA-256: {sha_short or 'N/D'}\nGerado em: {gen_iso}",
        px + 2.0, 182.0, pw - 4.0, 14.0, 0, size_pt=6.6, bold=False, color="#373A68",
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

    def add_table(self, headers, rows, max_rows_per_chunk=22):
        """Insere tabela vetorial nativa QgsLayoutItemTextTable + QgsLayoutFrame fatiada por página."""
        if not headers:
            return
        safe_rows = [[str(c if c is not None else "-") for c in r] for r in (rows or [])]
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
            cols = [QgsLayoutTableColumn(str(h)) for h in headers]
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


def _append_experimental_pages(pag, bundle, selected_vars=None, include_charts=True):
    results = (bundle or {}).get("results") or []
    chart_items = (bundle or {}).get("chart_items") or []
    sel_set = set(selected_vars) if selected_vars else None

    for res in results:
        tv = str(res.get("variable", ""))
        if sel_set is not None and tv not in sel_set:
            continue
        design = str(res.get("design", "DIC"))
        alpha_pct = int(round(float(res.get("alpha", 0.05)) * 100))
        pag.add_section_heading(f"Variável: {tv} — Delineamento: {design} (α = {alpha_pct}%)")

        # Resumo & Pressupostos completos (Shapiro-Wilk, Bartlett, Levene)
        cv_info = (
            f"CVa = {_fmt_num(res.get('cv_a_pct'), 2)}% | CVb = {_fmt_num(res.get('cv_b_pct'), 2)}%"
            if "SPLITPLOT" in design
            else f"CV = {_fmt_num(res.get('cv_pct'), 2)}%"
        )
        assump = (
            f"Média Geral = {_fmt_num(res.get('grand_mean'), 4)} | {cv_info} | N = {res.get('N', '-')}\n"
            f"Pressupostos — Shapiro-Wilk: W = {_fmt_num(res.get('shapiro_w'), 4)} (p = {_fmt_num(res.get('shapiro_p'), 4)}) | "
            f"Bartlett: p = {_fmt_num(res.get('bartlett_p'), 4)} | Levene (mediana): p = {_fmt_num(res.get('levene_p'), 4)}"
        )
        if res.get("satterthwaite_df"):
            assump += f"\nErro Composto Satterthwaite (A/B): QM = {_fmt_num(res.get('satterthwaite_ms'), 5)} | GL efetivo = {_fmt_num(res.get('satterthwaite_df'), 2)}"
        pag.add_paragraph(assump)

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
                    _fmt_num(r.get("p"), 5),
                    str(r.get("sig", "")),
                ]
                for r in atbl
            ]
            pag.add_table(["Fonte de Variação", "GL", "SQ", "QM", "F", "p-valor", "Sig."], a_rows)

        # Médias / Desdobramentos
        if "FATORIAL" in design or "SPLITPLOT" in design:
            fa_nm = res.get("factor_a_name", "Fator A")
            fb_nm = res.get("factor_b_name", "Fator B")
            if res.get("interaction_significant") and res.get("cell_means"):
                lvs_a = res.get("levels_a") or []
                lvs_b = res.get("levels_b") or []
                cells = res["cell_means"]
                pag.add_paragraph(
                    f"Interação significativa ({fa_nm} × {fb_nm}, p = {_fmt_num(res.get('p_ab'), 4)}): "
                    f"letras minúsculas comparam {fa_nm} na coluna; MAIÚSCULAS comparam {fb_nm} na linha (Tukey {alpha_pct}%).",
                    bold=True, color="#157006",
                )
                mat_hdr = [f"{fa_nm} \\ {fb_nm}"] + [str(b) for b in lvs_b]
                mat_rows = []
                for ai in lvs_a:
                    row_c = [str(ai)]
                    for bj in lvs_b:
                        c_obj = cells.get(f"{ai} | {bj}", {})
                        row_c.append(str(c_obj.get("label", "-")))
                    mat_rows.append(row_c)
                pag.add_table(mat_hdr, mat_rows)
            else:
                for m_key, lbl_f in [("marginal_a", fa_nm), ("marginal_b", fb_nm)]:
                    marg = res.get(m_key) or {}
                    s_lv = marg.get("sorted_levels") or []
                    if s_lv:
                        m_rows = [
                            [
                                str(lv),
                                str(marg["ns"].get(lv, "")),
                                _fmt_num(marg["means"].get(lv), 4),
                                _fmt_num(marg["sds"].get(lv), 4),
                                str(marg["letters"].get(lv, "")),
                            ]
                            for lv in s_lv
                        ]
                        pag.add_table([f"{lbl_f} (Efeito Principal)", "N", "Média", "DP", f"Tukey ({alpha_pct}%)"], m_rows)
        else:
            s_trts = res.get("sorted_treats") or []
            t_rows = [
                [
                    str(rank_i),
                    str(t),
                    str((res.get("ns") or {}).get(t, "")),
                    _fmt_num((res.get("means") or {}).get(t), 4),
                    _fmt_num((res.get("sds") or {}).get(t), 4),
                    f"{_fmt_num((res.get('means') or {}).get(t), 4)} {(res.get('letters') or {}).get(t, '')}".strip(),
                ]
                for rank_i, t in enumerate(s_trts, 1)
            ]
            pag.add_table(["Rank", "Tratamento", "N", "Média", "DP", f"Média + Tukey ({alpha_pct}%)"], t_rows)

        if include_charts:
            for ci in chart_items:
                c_path = ci.get("path") if isinstance(ci, dict) else str(ci)
                c_var = ci.get("variable", "") if isinstance(ci, dict) else ""
                if (c_var == tv) or (not c_var and tv.lower() in os.path.basename(c_path).lower()):
                    pag.add_chart_image(c_path, caption=f"Gráfico — {tv} ({design})")


def _append_field_or_timeseries_pages(pag, bundle, selected_vars=None, selected_fields=None, include_charts=True):
    results = (bundle or {}).get("results") or []
    chart_items = (bundle or {}).get("chart_items") or []
    sel_v = set(selected_vars) if selected_vars else None
    sel_f = set(selected_fields) if selected_fields else None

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
            if include_charts:
                for ci in chart_items:
                    if isinstance(ci, dict) and ci.get("variable") == tv and ci.get("field_label") == flbl:
                        pag.add_chart_image(ci.get("path"), caption=f"Distribuição e Zonas — {flbl} ({tv})")

        elif mode == "ENTRE_TALHOES":
            pag.add_section_heading(f"Comparação Entre Talhões — {tv}", color="#0277BD")
            pag.add_paragraph(f"Teste: {res.get('test_name', '')} | Estatística = {_fmt_num(res.get('global_stat'), 4)} | p = {_fmt_num(res.get('global_p'), 4)}")
            spg = res.get("group_stats") or res.get("stats_per_group") or {}
            g_rows = [
                [
                    str(g),
                    str(spg[g].get("n", "")),
                    _fmt_num(spg[g].get("mean"), 4),
                    _fmt_num(spg[g].get("median"), 4),
                    _fmt_num(spg[g].get("sd"), 4),
                    _fmt_num(spg[g].get("cv_pct"), 2),
                    str((res.get("letters") or {}).get(g, "-")),
                ]
                for g in (res.get("sorted_groups") or [])
            ]
            pag.add_table(["Talhão", "N", "Média", "Mediana", "DP", "CV%", "Grupo"], g_rows)
            pw = res.get("pairwise") or []
            if pw:
                pw_rows = [
                    [
                        p.get("pair", ""),
                        _fmt_num(p.get("diff_mean"), 4),
                        p.get("stat_label", ""),
                        _fmt_num(p.get("p_adj"), 4),
                        _fmt_num(p.get("p_welch"), 4),
                        str(p.get("ci_95", "")),
                    ]
                    for p in pw
                ]
                pag.add_table(["Comparação", "Dif. Média", "Estatística", "p (Holm/Adj)", "p (Welch)", "IC 95%"], pw_rows)
            if include_charts:
                for ci in chart_items:
                    c_path = ci.get("path") if isinstance(ci, dict) else str(ci)
                    c_var = ci.get("variable", "") if isinstance(ci, dict) else ""
                    if c_var == tv:
                        pag.add_chart_image(c_path, caption=f"Comparação Entre Talhões — {tv}")

        elif mode == "SERIE_TEMPORAL":
            pag.add_section_heading(f"Série Temporal — {tv} ({res.get('n_dates', 0)} datas)", color="#B0284B")
            pag.add_paragraph(f"Unidades monitoradas: {res.get('n_units', 0)} | Estatística Global = {_fmt_num(res.get('global_stat'), 4)} | p = {_fmt_num(res.get('global_p'), 4)}")
            d_lets = res.get("date_letters") or {}
            evo_rows = [
                [
                    d.get("date_label", ""),
                    str(d.get("n", "")),
                    _fmt_num(d.get("mean"), 4),
                    _fmt_num(d.get("median"), 4),
                    _fmt_num(d.get("sd"), 4),
                    _fmt_num(d.get("cv_pct"), 2),
                    str(d_lets.get(d.get("date_label", ""), "")),
                ]
                for d in (res.get("date_summary") or [])
            ]
            pag.add_table(["Data", "N", "Média", "Mediana", "DP", "CV%", "Grupo"], evo_rows)

            steps = res.get("step_comparisons") or []
            if steps:
                st_rows = [
                    [s.get("pair", ""), str(s.get("n_pairs", "")), _fmt_num(s.get("diff_mean"), 4), _fmt_num(s.get("daily_rate"), 5), _fmt_num(s.get("p_t"), 4), _fmt_num(s.get("p_w"), 4)]
                    for s in steps
                ]
                pag.add_table(["Intervalo", "N pares", "Delta", "Taxa/dia", "p (t par.)", "p (Wilcoxon)"], st_rows)

            aac_an = res.get("aacvv_anova")
            if isinstance(aac_an, dict):
                pag.add_paragraph(
                    f"ANOVA da AACVV ({aac_an.get('design', 'DIC')}): F = {_fmt_num(aac_an.get('f_treat'), 3)} | "
                    f"p = {_fmt_num(aac_an.get('p_treat'), 4)} | CV = {_fmt_num(aac_an.get('cv_pct'), 2)}%",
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
                pag.add_table(["Unidade", "Tratamento", "Inicial", "Final", "Pico", "AACVV"], u_rows)

            if include_charts:
                for ci in chart_items:
                    c_path = ci.get("path") if isinstance(ci, dict) else str(ci)
                    c_var = ci.get("variable", "") if isinstance(ci, dict) else ""
                    if c_var == tv:
                        pag.add_chart_image(c_path, caption=f"Série Temporal e AACVV — {tv}")


def _append_study_description_header(pag, bundle, vector_layer=None, raster_layer=None):
    """Renderiza a descrição do estudo (Responsável Técnico, Instituição e Índice) no topo da Página 2."""
    meta = (bundle or {}).get("study_metadata") or {}
    scope = str((bundle or {}).get("scope", "EXPERIMENTAL")).upper()
    idx_nm = str((bundle or {}).get("index_name", "INDICE"))
    dt_tag = str((bundle or {}).get("date_tag", ""))
    crs_txt = (
        vector_layer.crs().authid() if (vector_layer is not None and hasattr(vector_layer, "crs") and vector_layer.crs().isValid())
        else (raster_layer.crs().authid() if (raster_layer is not None and hasattr(raster_layer, "crs") and raster_layer.crs().isValid())
              else ((bundle or {}).get("spatial_context") or {}).get("crs_authid", "N/D"))
    )
    resp_tecnico = str(meta.get("responsavel") or "").strip() or "Não informado"
    inst_pesquisa = str(meta.get("instituicao") or "").strip() or INSTITUTION_SHORT
    tech = resolve_index_technical_info(idx_nm, bundle=bundle, raster_layer=raster_layer)
    lines = [
        f"Responsável Técnico: {resp_tecnico}  |  Instituição de Pesquisa: {inst_pesquisa}",
        f"Projeto: {meta.get('projeto') or 'Não informado'}  |  Local: {meta.get('local') or '-'}",
        f"Cultivo: {meta.get('cultivo') or '-'}  |  Terreno / Solo: {meta.get('terreno') or '-'}",
        f"Escopo / Data / SRC: {scope} • {dt_tag or '-'} • {crs_txt}",
        f"Índice Analisado: {tech['code']} ({tech['title']}) — Fórmula: {tech['formula']}",
    ]
    if meta.get("pesquisa"):
        lines.append(f"Observações: {str(meta['pesquisa']).strip()}")

    pag.add_section_heading("Descrição do Estudo e Identificação Técnica", color="#373A68")
    pag.add_paragraph("\n".join(lines), size_pt=7.9, bold=False, color="#263238")


def _append_extraction_pages(pag, bundle):
    res = (bundle or {}).get("results") or {}
    qa = ((bundle or {}).get("provenance") or {}).get("qa_summary") or {}
    pag.add_section_heading("Resumo Técnico de Extração e Pré-Voo (QA)")
    if qa:
        qa_rows = [[str(k), str(v)] for k, v in qa.items() if v not in (None, "", [], {})]
        if qa_rows:
            pag.add_table(["Parâmetro QA", "Valor Registrado"], qa_rows)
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
    layout.setName(layout_name or f"GEMAP_SR1_{scope}_{idx_nm}_{dt_tag}")

    _build_page1_cartographic_plate(
        layout, proj, bundle, vector_layer=vector_layer, raster_layer=raster_layer, plugin_dir=plugin_dir
    )

    banner = f"{PLUGIN_TITLE} — Laudo Técnico-Estatístico ({scope} | {idx_nm} | {dt_tag})"
    pag = _PortraitPaginator(layout, banner)
    _append_study_description_header(pag, bundle, vector_layer=vector_layer, raster_layer=raster_layer)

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
