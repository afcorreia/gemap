# -*- coding: utf-8 -*-
import math
import random
import processing
from qgis.core import (
    QgsCategorizedSymbolRenderer,
    QgsCoordinateReferenceSystem,
    QgsDistanceArea,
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
    QgsVectorLayerSimpleLabeling,
)
from qgis.PyQt.QtCore import QSizeF
from qgis.PyQt.QtGui import QColor, QFont
from .qt_compat import (
    LABEL_MULTILINE_LEFT,
    WKB_POLYGON,
    create_memory_layer_preserve_crs,
    make_qgs_field,
)

AREA_MODE_EXPERIMENTO = 0
AREA_MODE_TALHAO = 1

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
    """Infere o modo da camada ('TALHAO' vs 'EXPERIMENTO') a partir do esquema real de campos."""
    if not vlayer or not hasattr(vlayer, "fields"):
        return "EXPERIMENTO"
    fnames = set(vlayer.fields().names())
    if "Talhao" in fnames and "Tratamento" not in fnames:
        return "TALHAO"
    try:
        prop = str(vlayer.customProperty("gemap_area_mode", "") or "").upper()
        if prop in ("TALHAO", "EXPERIMENTO"):
            if prop == "TALHAO" and "Tratamento" not in fnames:
                return "TALHAO"
    except Exception:
        pass
    return "EXPERIMENTO"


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


def _safe_label_expression(fnames, metric_name=None):
    """Monta expressão QGIS segura usando attribute(...) sem falhar se colunas opcionais não existirem."""
    if "Rotulo" in fnames:
        return "Rotulo", False
    if metric_name and f"{metric_name}_Med" in fnames:
        safe_m = str(metric_name).replace("'", "''")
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
        lbl_field, is_expr = _safe_label_expression(fnames, metric_name=metric_name)

        if lbl_field:
            ls = QgsPalLayerSettings()
            ls.fieldName = lbl_field
            ls.isExpression = is_expr
            ls.enabled = True

            if LABEL_MULTILINE_LEFT is not None:
                try:
                    ls.multilineAlign = LABEL_MULTILINE_LEFT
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


def build_design_fields(area_mode=AREA_MODE_EXPERIMENTO, include_factors=False):
    """Constrói QgsFields para Modo EXPERIMENTO (0) ou Modo TALHAO (1 — sem Bloco/Tratamento)."""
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
            ("Codigo", "string"),
            ("Area_ha", "double"),
        ]
        if include_factors:
            spec.extend([("Fator_A", "string"), ("Fator_B", "string")])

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
    area_mode=AREA_MODE_EXPERIMENTO, seed=None, crs=None, include_factors=False,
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
                blk, trt, cod = assign_block_treat(
                    pid, r + 1, c + 1, nr, nc, n_treats, rand_mode, rng_cache, rng=rng
                )
                vals_map = {
                    "Plot_ID": pid,
                    "Linha": r + 1,
                    "Coluna": c + 1,
                    "Bloco": blk,
                    "Tratamento": trt,
                    "Trat_Cod": trt,
                    "Codigo": cod,
                    "Area_ha": area_ha,
                    "Fator_A": "",
                    "Fator_B": "",
                }
            ft.setAttributes([vals_map.get(fn) for fn in fnames])
            sink.addFeature(ft)
            pid += 1
