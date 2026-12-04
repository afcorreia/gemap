# -*- coding: utf-8 -*-
import math
import random
import processing
from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsVectorLayer,
    QgsFields,
    QgsFeature,
    QgsGeometry,
    QgsPointXY,
    QgsFillSymbol,
    QgsSingleSymbolRenderer,
    QgsPalLayerSettings,
    QgsTextFormat,
    QgsTextBufferSettings,
    QgsTextBackgroundSettings,
    QgsVectorLayerSimpleLabeling,
    QgsProperty,
    QgsPropertyCollection,
)
from qgis.PyQt.QtCore import QSizeF
from qgis.PyQt.QtGui import QColor, QFont
from .qt_compat import make_qgs_field


def warn_if_geographic_crs(crs, feedback, context_label="operacao metrica"):
    if crs and crs.isValid() and crs.isGeographic():
        feedback.pushWarning(
            f"Aviso de CRS: '{crs.authid()}' esta em graus (geografico) durante {context_label}. "
            "Para precisao metrica exata em corredores/bordaduras, utilize um projeto ou camada em CRS projetado (ex.: UTM / SIRGAS 2000)."
        )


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
    mem = QgsVectorLayer(
        f"Polygon?crs={shape_layer.crs().authid()}",
        "parcelas_util_bordadura",
        "memory",
    )
    dp = mem.dataProvider()
    dp.addAttributes(shape_layer.fields())
    mem.updateFields()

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


def _build_label_settings(field_or_expr, is_expression=False, x_field=None, y_field=None, font_pt=9.5):
    ls = QgsPalLayerSettings()
    ls.fieldName = field_or_expr
    ls.isExpression = is_expression
    ls.enabled = True

    _applied_placement = False
    try:
        from qgis.core import Qgis
        if hasattr(Qgis, "LabelPlacement") and hasattr(Qgis.LabelPlacement, "OverPoint"):
            ls.placement = Qgis.LabelPlacement.OverPoint
            _applied_placement = True
    except Exception:
        pass
    if not _applied_placement:
        for _cand in (
            getattr(getattr(QgsPalLayerSettings, "Placement", None), "OverPoint", None),
            getattr(QgsPalLayerSettings, "OverPoint", None),
        ):
            if _cand is not None and type(_cand).__name__ != "LabelPredefinedPointPosition":
                try:
                    ls.placement = _cand
                    _applied_placement = True
                    break
                except TypeError:
                    pass

    try:
        ls.multilineAlign = QgsPalLayerSettings.MultiLeft
    except AttributeError:
        try:
            ls.multilineAlign = QgsPalLayerSettings.MultiLineAlign.MultiLeft
        except Exception:
            pass

    if x_field and y_field:
        props = QgsPropertyCollection("lbl_props")
        for prop_key, fld_nm, is_field in [
            ("PositionX", x_field, True),
            ("PositionY", y_field, True),
            ("Hali", "Center", False),
            ("Vali", "Half", False),
        ]:
            try:
                attr = getattr(QgsPalLayerSettings, prop_key, None)
                if attr is None and hasattr(QgsPalLayerSettings, "Property"):
                    attr = getattr(QgsPalLayerSettings.Property, prop_key, None)
                if attr is not None:
                    qprop = QgsProperty.fromField(fld_nm) if is_field else QgsProperty.fromValue(fld_nm)
                    props.setProperty(attr, qprop)
            except Exception:
                pass
        ls.setDataDefinedProperties(props)

    tf = QgsTextFormat()
    fnt = QFont("Sans Serif", int(round(font_pt)))
    fnt.setBold(True)
    tf.setFont(fnt)
    tf.setSize(float(font_pt))
    tf.setColor(QColor("#111111"))

    bf = QgsTextBufferSettings()
    bf.setEnabled(True)
    bf.setSize(0.8)
    bf.setColor(QColor("#FFFFFF"))
    tf.setBuffer(bf)

    ls.setFormat(tf)
    return ls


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
        fnames = vlayer.fields().names()
        lbl_field = None
        is_expr = False
        if "Rotulo" in fnames:
            lbl_field = "Rotulo"
            is_expr = False
        elif metric_name and f"{metric_name}_Med" in fnames:
            safe_m = str(metric_name).replace('"', '""')
            lbl_field = (
                'coalesce(to_string("Tratamento"), \'\') || \'\\n\' || '
                'replace(format_number("' + safe_m + '_Med", 3), \'.\', \',\')'
            )
            is_expr = True
        elif "Tratamento" in fnames:
            lbl_field = '"Tratamento"'
            is_expr = True
        elif "Codigo" in fnames:
            lbl_field = '"Codigo"'
            is_expr = True

        if lbl_field:
            ls = QgsPalLayerSettings()
            ls.fieldName = lbl_field
            ls.isExpression = is_expr
            ls.enabled = True

            try:
                ls.multilineAlign = QgsPalLayerSettings.MultiLeft
            except AttributeError:
                try:
                    ls.multilineAlign = QgsPalLayerSettings.MultiLineAlign.MultiLeft
                except Exception:
                    pass

            if "Label_X" in fnames and "Label_Y" in fnames:
                props = QgsPropertyCollection("lbl_props")
                for prop_key, fld_nm, is_field in [
                    ("PositionX", "Label_X", True),
                    ("PositionY", "Label_Y", True),
                    ("Hali", "Center", False),
                    ("Vali", "Half", False),
                ]:
                    try:
                        attr = getattr(QgsPalLayerSettings, prop_key, None)
                        if attr is None and hasattr(QgsPalLayerSettings, "Property"):
                            attr = getattr(QgsPalLayerSettings.Property, prop_key, None)
                        if attr is not None:
                            qprop = (
                                QgsProperty.fromField(fld_nm)
                                if is_field
                                else QgsProperty.fromValue(fld_nm)
                            )
                            props.setProperty(attr, qprop)
                    except Exception:
                        pass
                ls.setDataDefinedProperties(props)

            tf = QgsTextFormat()
            fnt = QFont("Sans Serif", 8)
            fnt.setBold(True)
            tf.setFont(fnt)
            tf.setSize(8.5)
            tf.setColor(QColor("#111111"))

            bf = QgsTextBufferSettings()
            bf.setEnabled(True)
            bf.setSize(0.75)
            bf.setColor(QColor("#FFFFFF"))
            tf.setBuffer(bf)

            try:
                bg = QgsTextBackgroundSettings()
                bg.setEnabled(True)
                bg.setFillColor(QColor(255, 255, 255, 215))
                bg.setStrokeColor(QColor(55, 58, 104, 190))
                bg.setStrokeWidth(0.18)
                bg.setSizeBuffer(QSizeF(1.2, 0.8))
                tf.setBackground(bg)
            except Exception:
                pass

            ls.setFormat(tf)
            vlayer.setLabeling(QgsVectorLayerSimpleLabeling(ls))
            vlayer.setLabelsEnabled(True)
        else:
            vlayer.setLabelsEnabled(False)
    else:
        vlayer.setLabelsEnabled(False)

    vlayer.triggerRepaint()


def bilerp_pt(p1, p2, p3, p4, u, v):
    top_x = (1.0 - u) * p1.x() + u * p2.x()
    top_y = (1.0 - u) * p1.y() + u * p2.y()
    bot_x = (1.0 - u) * p4.x() + u * p3.x()
    bot_y = (1.0 - u) * p4.y() + u * p3.y()
    return QgsPointXY((1.0 - v) * top_x + v * bot_x, (1.0 - v) * top_y + v * bot_y)


def build_design_fields():
    flds = QgsFields()
    for n, k in [
        ("Plot_ID", "int"),
        ("Linha", "int"),
        ("Coluna", "int"),
        ("Bloco", "string"),
        ("Tratamento", "string"),
        ("Codigo", "string"),
    ]:
        flds.append(make_qgs_field(n, k))
    return flds


def assign_block_treat(pid, r_idx, c_idx, nr, nc, n_treats, rand_mode, rng_cache):
    nt = max(1, int(n_treats))
    blk = f"B{r_idx:02d}"
    if rand_mode == 1:
        if r_idx not in rng_cache:
            pool = [f"T{(i % nt) + 1:02d}" for i in range(nc)]
            random.shuffle(pool)
            rng_cache[r_idx] = pool
        pos = min(max(0, c_idx - 1), len(rng_cache[r_idx]) - 1)
        trt = rng_cache[r_idx][pos]
    else:
        trt = f"T{((pid - 1) % nt) + 1:02d}"
    return blk, trt, f"P{pid:03d}_{blk}_{trt}"


def generate_bilinear_grid(p1, p2, p3, p4, nr, nc, bx, by, serp, n_treats, rand_mode, flds, sink):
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
            blk, trt, cod = assign_block_treat(pid, r + 1, c + 1, nr, nc, n_treats, rand_mode, rng_cache)
            ft = QgsFeature(flds)
            ft.setGeometry(g)
            ft.setAttributes([pid, r + 1, c + 1, blk, trt, cod])
            sink.addFeature(ft)
            pid += 1
