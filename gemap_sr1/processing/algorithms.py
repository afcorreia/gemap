# -*- coding: utf-8 -*-
import math
import os
import shutil
import numpy as np
from osgeo import gdal
import processing
from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsFeature,
    QgsFillSymbol,
    QgsGeometry,
    QgsPointXY,
    QgsProcessingAlgorithm,
    QgsProcessingContext,
    QgsProcessingException,
    QgsProcessingLayerPostProcessorInterface,
    QgsProcessingParameterBoolean,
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
from ..core.exporters import (
    r_escape_string,
    r_quote_col,
    sanitize_filename_token,
    write_multi_sheet_xlsx,
    write_safe_r_csv,
)
from ..core.input_inspector import inspect_inputs
from ..core.layer_group_ops import (
    iter_vector_sublayers_from_path,
    load_outputs_into_qgis_group,
    prepare_execution_subdirs,
    prepare_reports_dir,
    resolve_unlocked_gpkg_path,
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
from ..core.stats_ops import (
    run_anova_and_tukey,
    run_between_fields_analysis,
    run_time_series_analysis,
    run_within_field_analysis,
)
from ..core.vector_ops import (
    apply_edge_buffer_to_layer,
    apply_plot_summary_style,
    assign_block_treat,
    build_design_fields,
    configure_fast_layer_rendering,
    ensure_matching_crs,
    generate_bilinear_grid,
    prepare_metric_buffered_plots,
    warn_if_geographic_crs,
)
from ..core.raster_ops import (
    ALL_INDICES_LIST,
    apply_raster_qml_style,
    calc_idx,
    classify_std_sieve,
    clip_raster_by_mask_safe,
    detect_and_count_weeds,
    export_plot_stats,
    export_single_metric_plot_stats,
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

try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    HAS_MPL = True
except ImportError:
    HAS_MPL = False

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


def _fmt_ddmmaa_slash(d6):
    s = "".join(ch for ch in str(d6 or "") if ch.isdigit())
    if len(s) == 6:
        return f"{s[:2]}/{s[2:4]}/{s[4:6]}"
    return str(d6 or "")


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
    alg.addParameter(QgsProcessingParameterNumber("N_ROWS", "Numero de Linhas (Blocos B01..Bn)", PARAM_NUM_INT, 4, False, 1))
    alg.addParameter(QgsProcessingParameterNumber("N_COLS", "Numero de Colunas", PARAM_NUM_INT, 5, False, 1))
    alg.addParameter(QgsProcessingParameterNumber("N_TREATS", "Numero de Tratamentos (T01..Tn)", PARAM_NUM_INT, 5, False, 1))
    alg.addParameter(QgsProcessingParameterEnum("TREAT_MODE", "Distribuicao dos Tratamentos", ["Sequencial Ciclico", "Sorteio Casualizado por Linha/Bloco"], defaultValue=0))
    alg.addParameter(QgsProcessingParameterNumber("BUFFER_X", "Espacamento / Corredor X (m)", PARAM_NUM_DOUBLE, 0.5, False, 0.0))
    alg.addParameter(QgsProcessingParameterNumber("BUFFER_Y", "Espacamento / Corredor Y (m)", PARAM_NUM_DOUBLE, 0.5, False, 0.0))
    alg.addParameter(QgsProcessingParameterBoolean("CLOCKWISE_ORDER", "Numeracao em Sentido Horario / Serpentina", True))
    alg.addParameter(QgsProcessingParameterFeatureSink("OUTPUT", "Saida: Malha de Parcelas Experimentais"))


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
        flds = build_design_fields()
        sink, did = self.parameterAsSink(parameters, "OUTPUT", context, flds, WKB_POLYGON, crs)
        generate_bilinear_grid(
            p1, p2, p3, p4,
            self.parameterAsInt(parameters, "N_ROWS", context),
            self.parameterAsInt(parameters, "N_COLS", context),
            self.parameterAsDouble(parameters, "BUFFER_X", context),
            self.parameterAsDouble(parameters, "BUFFER_Y", context),
            self.parameterAsBool(parameters, "CLOCKWISE_ORDER", context),
            self.parameterAsInt(parameters, "N_TREATS", context),
            self.parameterAsEnum(parameters, "TREAT_MODE", context),
            flds, sink,
        )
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

        flds = build_design_fields()
        sink, did = self.parameterAsSink(parameters, "OUTPUT", context, flds, WKB_POLYGON, crs)
        generate_bilinear_grid(
            rot_pt(0.0, 0.0), rot_pt(len_x, 0.0), rot_pt(len_x, -wid_y), rot_pt(0.0, -wid_y),
            self.parameterAsInt(parameters, "N_ROWS", context),
            self.parameterAsInt(parameters, "N_COLS", context),
            self.parameterAsDouble(parameters, "BUFFER_X", context),
            self.parameterAsDouble(parameters, "BUFFER_Y", context),
            self.parameterAsBool(parameters, "CLOCKWISE_ORDER", context),
            self.parameterAsInt(parameters, "N_TREATS", context),
            self.parameterAsEnum(parameters, "TREAT_MODE", context),
            flds, sink,
        )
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
        self.addParameter(QgsProcessingParameterBoolean("POLY_SUBDIVIDE", "2. Subdividir poligono externo em Linhas x Colunas", True))
        add_common_grid_params(self)

    def processAlgorithm(self, parameters, context, feedback):
        poly_lyr = self.parameterAsVectorLayer(parameters, "INPUT_POLY", context)
        if not poly_lyr or not poly_lyr.isValid():
            raise QgsProcessingException("Selecione uma camada poligonal valida.")
        crs = poly_lyr.crs()
        warn_if_geographic_crs(crs, feedback, "subdivisao de poligono com corredores em metros")
        subdiv = self.parameterAsBool(parameters, "POLY_SUBDIVIDE", context)
        nr = self.parameterAsInt(parameters, "N_ROWS", context)
        nc = self.parameterAsInt(parameters, "N_COLS", context)
        nt = self.parameterAsInt(parameters, "N_TREATS", context)
        tm = self.parameterAsEnum(parameters, "TREAT_MODE", context)
        bx = self.parameterAsDouble(parameters, "BUFFER_X", context)
        by = self.parameterAsDouble(parameters, "BUFFER_Y", context)
        serp = self.parameterAsBool(parameters, "CLOCKWISE_ORDER", context)

        feats = [f for f in poly_lyr.getFeatures() if f.hasGeometry() and not f.geometry().isEmpty()]
        if not feats:
            raise QgsProcessingException("Camada poligonal sem feicoes validas.")

        flds = build_design_fields()
        sink, did = self.parameterAsSink(parameters, "OUTPUT", context, flds, WKB_POLYGON, crs)

        if subdiv or len(feats) == 1:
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
            generate_bilinear_grid(p1, p2, p3, p4, nr, nc, bx, by, serp, nt, tm, flds, sink)
        else:
            items = [(f, f.geometry().centroid().asPoint().x(), f.geometry().centroid().asPoint().y()) for f in feats]
            items.sort(key=lambda it: (-round(it[2], 2), round(it[1], 2)))
            pid = 1
            rng_cache = {}
            for idx, (orig_f, _, _) in enumerate(items):
                blk, trt, cod = assign_block_treat(pid, (idx // nc) + 1, (idx % nc) + 1, nr, nc, nt, tm, rng_cache)
                ft = QgsFeature(flds)
                ft.setGeometry(orig_f.geometry())
                ft.setAttributes([pid, (idx // nc) + 1, (idx % nc) + 1, blk, trt, cod])
                sink.addFeature(ft)
                pid += 1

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
    OUTPUT_FOLDER = "OUTPUT_FOLDER"
    OUTPUT_SHAPE = "OUTPUT_SHAPE"
    OUTPUT_XLSX = "OUTPUT_XLSX"

    def __init__(self):
        super().__init__()
        self._pending_qmls = []
        self._grouped_payload = None

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterEnum(self.CROP_PROFILE, "0. Perfil de Cultura", CROP_PROFILES_LIST, defaultValue=0))
        self.addParameter(QgsProcessingParameterString(self.IMG_DATE, "Data da Imagem (DDMMAA)", "", optional=True))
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
        self.addParameter(QgsProcessingParameterFolderDestination(self.OUTPUT_FOLDER, "Saida: Pasta de Resultados"))
        self.addParameter(QgsProcessingParameterVectorDestination(self.OUTPUT_SHAPE, "Saida: Vetor de Parcelas (.gpkg/.shp)", optional=True))
        self.addParameter(QgsProcessingParameterFileDestination(self.OUTPUT_XLSX, "Saida: Planilha (.xlsx)", fileFilter="Planilha Excel (*.xlsx)", optional=True))

    def processAlgorithm(self, parameters, context, feedback):
        self._pending_qmls = []
        self._grouped_payload = None
        crop_prof = self.parameterAsEnum(parameters, self.CROP_PROFILE, context)
        rl = self.parameterAsRasterLayer(parameters, self.INPUT_RASTER, context)
        bands_source = self.parameterAsString(parameters, self.INPUT_BANDS_SOURCE, context).strip()
        boa_mode = self.parameterAsEnum(parameters, self.BOA_OFFSET_MODE, context)
        apply_scl = self.parameterAsBool(parameters, self.APPLY_SCL_MASK, context)
        group_outputs = self.parameterAsBool(parameters, self.GROUP_OUTPUTS, context)

        using_bands_dir = bool(bands_source)
        if not using_bands_dir and (not rl or not rl.isValid()):
            raise QgsProcessingException("Selecione uma camada raster valida (1A) ou informe uma pasta/.zip de bandas (1B).")

        sl_orig = self.parameterAsVectorLayer(parameters, self.INPUT_SHAPE, context)
        use_ebuf = self.parameterAsBool(parameters, self.USE_EDGE_BUFFER, context)
        ebuf_dist = self.parameterAsDouble(parameters, self.EDGE_BUFFER_DIST, context)
        pr = self.parameterAsEnum(parameters, self.SENSOR_PRESET, context)

        # Inspeção Pré-Voo (SRC, densidade de pixels, radiometria, nuvens SCL e offset BOA)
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

        # Isolamento Drone vs Sentinel-2: sensores não-Sentinel-2 nunca aplicam offset BOA ou máscara SCL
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

        # Respeita estritamente apenas os índices efetivamente marcados (+ índices extras explícitos)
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
        out_xlsx = user_out_xlsx if user_out_xlsx else (
            os.path.join(relatorios_dir, f"Planilha_Indices_Parcelas_{img_date}.xlsx") if sl_orig else ""
        )

        target_crs = _crs_from_bands_source(bands_source) if using_bands_dir else rl.crs()
        sl = prepare_metric_buffered_plots(sl_orig, target_crs, use_ebuf, ebuf_dist, context, feedback) if sl_orig else None

        tmp_workspaces = []
        ds = None
        vector_specs = []
        raster_specs = []
        bundle_gpkg = None

        try:
            ds, R, G, B, NIR, RE, vm, tmp_workspaces = prepare_clipped_raster_and_bands(
                rl, sl, pr, in_r, in_g, in_b, in_nir, in_re, out_dir, context, feedback,
                bands_source_path=(bands_source if using_bands_dir else None),
                boa_offset_mode=boa_mode,
                apply_scl_mask=apply_scl,
            )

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
                feedback.pushInfo(f"Limiar de Otsu ({m_idx}) calculado: {thr_otsu:.4f}")
                vg = mm >= thr_otsu
                fcv = np.where(vm, np.where(vg, 100.0, 0.0), np.nan)
                vm = vm & vg

            metrics = {}
            for r_i, name in enumerate(idxs):
                safe_name = sanitize_filename_token(name, "INDICE")
                try:
                    idx_raw = calc_idx(name, R, G, B, NIR, RE)
                except QgsProcessingException as e_idx:
                    feedback.pushWarning(f"Pulando indice {name}: {str(e_idx)}")
                    continue

                arr = np.where(vm, idx_raw, np.nan)
                tif = os.path.join(rasters_dir, f"{safe_name}_{img_date}.tif")
                qml_file = os.path.splitext(tif)[0] + ".qml"
                save_geotiff(tif, arr, ds, -9999.0)
                cls_a, gm, gs, p2, p98 = classify_std_sieve(
                    arr, k_std, fmode, mk, spx, ds, out_tif=None, manual_bounds=manual_bounds
                )
                metrics[safe_name] = (arr, cls_a)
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
                grid_cache = rasterize_plots_grid(sl, ds, all_touched=bool(qa_adj.get("use_all_touched")))
                if out_xlsx:
                    export_plot_stats(
                        sl, None, out_xlsx, ds, metrics, fcv,
                        adv_metrics=adv_m, weed_mask=None, precomputed_grid=grid_cache
                    )
                if metrics:
                    # Opção B: consolida todas as tabelas vetoriais da execução em um único GeoPackage anti-lock
                    bundle_gpkg = resolve_unlocked_gpkg_path(
                        vetores_dir, f"GEMAP_{img_date}.gpkg", context.project()
                    )
                    for idx_i, (m_key, m_tup) in enumerate(metrics.items()):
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
                        if user_out_shp.lower().endswith(".gpkg"):
                            safe_remove_file(user_out_shp)
                            shutil.copy2(bundle_gpkg, user_out_shp)
                        else:
                            first_key = next(iter(metrics.keys()))
                            export_single_metric_plot_stats(
                                sl, user_out_shp, ds, first_key, metrics[first_key],
                                fcv_arr=fcv, adv_metrics=adv_m, precomputed_grid=grid_cache
                            )

            ds = None
        finally:
            ds = None
            for ws_clean in tmp_workspaces:
                cleanup_temp_workspace(ws_clean)

        if group_outputs and (vector_specs or raster_specs):
            prof_short = CROP_PROFILES_LIST[crop_prof].split("-", 1)[-1].split(":")[0].strip() if 0 <= crop_prof < len(CROP_PROFILES_LIST) else "Indices"
            self._grouped_payload = {
                "title": f"GEMAP SR1 — {_fmt_ddmmaa_slash(img_date)} ({prof_short})",
                "vectors": vector_specs,
                "rasters": raster_specs,
            }

        res = {self.OUTPUT_FOLDER: out_dir}
        if sl and user_out_shp:
            res[self.OUTPUT_SHAPE] = user_out_shp
        elif sl and bundle_gpkg and not group_outputs:
            res[self.OUTPUT_SHAPE] = bundle_gpkg
        if sl and out_xlsx:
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
    OUTPUT_FOLDER = "OUTPUT_FOLDER"
    OUTPUT_SHAPE = "OUTPUT_SHAPE"
    OUTPUT_XLSX = "OUTPUT_XLSX"

    def __init__(self):
        super().__init__()
        self._grouped_payload = None

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterRasterLayer(self.INPUT_RASTER, "1A. Ortofoto ou Imagem (Opcional se usar 1B)", optional=True))
        self.addParameter(QgsProcessingParameterString(self.INPUT_BANDS_SOURCE, "1B. Pasta de Bandas Individuais (Opcional)", "", optional=True))
        self.addParameter(QgsProcessingParameterString(self.IMG_DATE, "Data da Imagem (DDMMAA)", "", optional=True))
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
        self.addParameter(QgsProcessingParameterFolderDestination(self.OUTPUT_FOLDER, "Saida: Pasta de Focos de Daninhas"))
        self.addParameter(QgsProcessingParameterVectorDestination(self.OUTPUT_SHAPE, "Saida: Vetor de Parcelas com Dan_Cont/Dan_Pct", optional=True))
        self.addParameter(QgsProcessingParameterFileDestination(self.OUTPUT_XLSX, "Saida: Planilha (.xlsx)", fileFilter="Planilha Excel (*.xlsx)", optional=True))

    def processAlgorithm(self, parameters, context, feedback):
        self._grouped_payload = None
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
        out_xlsx = user_out_xlsx if user_out_xlsx else (
            os.path.join(relatorios_dir, f"Planilha_Plantas_Daninhas_{img_date}.xlsx") if sl_orig else ""
        )

        target_crs = _crs_from_bands_source(bands_source) if using_bands_dir else rl.crs()
        sl = prepare_metric_buffered_plots(sl_orig, target_crs, use_ebuf, ebuf_dist, context, feedback) if sl_orig else None

        bundle_gpkg = resolve_unlocked_gpkg_path(vetores_dir, f"GEMAP_{img_date}.gpkg", context.project())
        foci_tbl = f"Focos_Daninhas_{img_date}"
        plots_tbl = f"Daninhas_{img_date}"
        vector_specs = []
        tmp_workspaces = []
        ds = None

        try:
            ds, R, G, B, NIR, RE, vm, tmp_workspaces = prepare_clipped_raster_and_bands(
                rl, sl, pr, in_r, in_g, in_b, in_nir, in_re, out_dir, context, feedback,
                bands_source_path=(bands_source if using_bands_dir else None),
                boa_offset_mode=2,
                apply_scl_mask=False,
            )
            mm = np.where(vm, calc_idx(m_idx, R, G, B, NIR, RE), np.nan)
            vg = mm >= otsu_thr(mm)
            fcv = np.where(vm, np.where(vg, 100.0, 0.0), np.nan) if calc_fcv else None

            weed_mask_arr, wgpkg_out = detect_and_count_weeds(
                mm, vm & vg, ds, bundle_gpkg, w_min_cm2, w_max_m2, context, feedback,
                layer_name=foci_tbl, append_to_gpkg=False,
            )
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
                export_plot_stats(
                    sl, bundle_gpkg, out_xlsx, ds, {}, fcv,
                    adv_metrics=False, weed_mask=weed_mask_arr,
                    layer_name=plots_tbl, overwrite_file=False,
                )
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
            ds = None
        finally:
            ds = None
            for ws_clean in tmp_workspaces:
                cleanup_temp_workspace(ws_clean)

        if group_outputs and vector_specs:
            self._grouped_payload = {
                "title": f"GEMAP SR1 — {_fmt_ddmmaa_slash(img_date)} (Plantas Daninhas)",
                "vectors": vector_specs,
                "rasters": [],
            }

        res = {self.OUTPUT_FOLDER: out_dir}
        if sl and user_out_shp:
            res[self.OUTPUT_SHAPE] = user_out_shp
        elif sl and not group_outputs:
            res[self.OUTPUT_SHAPE] = bundle_gpkg
        if sl and out_xlsx:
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
    OUTPUT_FOLDER = "OUTPUT_FOLDER"
    OUTPUT_SHAPE = "OUTPUT_SHAPE"
    OUTPUT_XLSX = "OUTPUT_XLSX"

    def __init__(self):
        super().__init__()
        self._pending_qmls = []
        self._grouped_payload = None

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterRasterLayer(self.INPUT_THERMAL, "1. Ortomosaico Termal DJI"))
        self.addParameter(QgsProcessingParameterString(self.IMG_DATE, "Data da Imagem (DDMMAA)", "", optional=True))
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
        self.addParameter(QgsProcessingParameterFolderDestination(self.OUTPUT_FOLDER, "Saida: Pasta Termal"))
        self.addParameter(QgsProcessingParameterVectorDestination(self.OUTPUT_SHAPE, "Saida: Vetor Termal por Parcela (.gpkg/.shp)", optional=True))
        self.addParameter(QgsProcessingParameterFileDestination(self.OUTPUT_XLSX, "Saida: Planilha Eletronica Termal (.xlsx)", fileFilter="Planilha Excel (*.xlsx)", optional=True))

    def processAlgorithm(self, parameters, context, feedback):
        self._pending_qmls = []
        self._grouped_payload = None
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
        out_xlsx = user_out_xlsx if user_out_xlsx else (
            os.path.join(relatorios_dir, f"Planilha_Termal_Parcelas_{img_date}.xlsx") if sl_orig else ""
        )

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

        try:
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
            b = ds.GetRasterBand(tb)
            nd = b.GetNoDataValue()
            dn = b.ReadAsArray().astype(np.float32)
            if nd is not None:
                dn = np.where(dn == nd, np.nan, dn)
            if clipped_with_alpha and total_bands > orig_bcount:
                ab = ds.GetRasterBand(total_bands).ReadAsArray()
                dn = np.where(ab > 0, dn, np.nan)
            dn = np.where(dn <= -9000, np.nan, dn)

            if cm == 0:
                tc = dn
            elif cm == 1:
                tc = (dn / 100.0) - 273.15
            elif cm == 2:
                tc = (dn / 10.0) - 273.15
            else:
                tc = (dn * gn) + of

            tc = np.where((tc < -40.0) | (tc > 120.0), np.nan, tc)
            metrics = {}

            if calc_tc:
                ttif = os.path.join(rasters_dir, f"Temp_C_{img_date}.tif")
                tqml = os.path.splitext(ttif)[0] + ".qml"
                save_geotiff(ttif, tc, ds, -9999.0)
                tcls, tm, ts, p2, p98 = classify_std_sieve(
                    tc, ks, fm, mk, spx, ds, out_tif=None, manual_bounds=manual_bounds
                )
                metrics["TempC"] = (tc, tcls)
                self._pending_qmls.append((ttif, tqml, p2, p98, True))
                raster_specs.append({
                    "path": ttif,
                    "name": f"Temp_Celsius_{img_date}",
                    "vmin": p2,
                    "vmax": p98,
                    "invert": True,
                    "qml_path": tqml,
                    "visible": True,
                })
                if not group_outputs:
                    rt_details = QgsProcessingContext.LayerDetails(f"Temp_Celsius_{img_date}", context.project(), "")
                    rt_pp = RasterStylePostProcessor(p2, p98, invert=True, qml_path=tqml)
                    _POST_PROCESSORS_KEEPALIVE.append(rt_pp)
                    rt_details.setPostProcessor(rt_pp)
                    context.addLayerToLoadOnCompletion(ttif, rt_details)

            if ccw:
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
                        "name": f"CWSI_Estresse_{img_date}",
                        "vmin": 0.0,
                        "vmax": 1.0,
                        "invert": True,
                        "qml_path": cwqml,
                        "visible": (len(raster_specs) == 0),
                    })
                    if not group_outputs:
                        rc_details = QgsProcessingContext.LayerDetails(f"CWSI_Estresse_{img_date}", context.project(), "")
                        rc_pp = RasterStylePostProcessor(0.0, 1.0, invert=True, qml_path=cwqml)
                        _POST_PROCESSORS_KEEPALIVE.append(rc_pp)
                        rc_details.setPostProcessor(rc_pp)
                        context.addLayerToLoadOnCompletion(cwtif, rc_details)

            if sl and metrics:
                grid_cache = rasterize_plots_grid(sl, ds, all_touched=bool(qa_adj.get("use_all_touched")))
                if out_xlsx:
                    export_plot_stats(sl, None, out_xlsx, ds, metrics, adv_metrics=adv_m, precomputed_grid=grid_cache)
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
                    if user_out_shp.lower().endswith(".gpkg"):
                        safe_remove_file(user_out_shp)
                        shutil.copy2(bundle_gpkg, user_out_shp)
                    else:
                        first_key = next(iter(metrics.keys()))
                        export_single_metric_plot_stats(
                            sl, user_out_shp, ds, first_key, metrics[first_key],
                            fcv_arr=None, adv_metrics=adv_m, precomputed_grid=grid_cache
                        )

            ds = None
        finally:
            ds = None
            cleanup_temp_workspace(tmp_ws)

        if group_outputs and (vector_specs or raster_specs):
            self._grouped_payload = {
                "title": f"GEMAP SR1 — {_fmt_ddmmaa_slash(img_date)} (Termal / CWSI)",
                "vectors": vector_specs,
                "rasters": raster_specs,
            }

        res = {self.OUTPUT_FOLDER: out_dir}
        if sl and user_out_shp:
            res[self.OUTPUT_SHAPE] = user_out_shp
        elif sl and bundle_gpkg and not group_outputs:
            res[self.OUTPUT_SHAPE] = bundle_gpkg
        if sl and out_xlsx:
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
    OUTPUT_FOLDER = "OUTPUT_FOLDER"
    OUTPUT_SHAPE = "OUTPUT_SHAPE"
    OUTPUT_XLSX = "OUTPUT_XLSX"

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
        self.addParameter(QgsProcessingParameterString(self.IMG_DATE, "Data da Imagem (DDMMAA)", "", optional=True))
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
        self.addParameter(QgsProcessingParameterFolderDestination(self.OUTPUT_FOLDER, "Saida: Pasta de Resultados"))
        self.addParameter(QgsProcessingParameterVectorDestination(self.OUTPUT_SHAPE, "Saida: Vetor de Parcelas (.gpkg/.shp)", optional=True))
        self.addParameter(QgsProcessingParameterFileDestination(self.OUTPUT_XLSX, "Saida: Planilha (.xlsx)", fileFilter="Planilha Excel (*.xlsx)", optional=True))

    def processAlgorithm(self, parameters, context, feedback):
        self._pending_qmls = []
        self._grouped_payload = None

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
        out_xlsx = user_out_xlsx if user_out_xlsx else (
            os.path.join(relatorios_dir, f"Planilha_Indices_Prontos_{img_date}.xlsx") if sl_orig else ""
        )

        bundle_gpkg = resolve_unlocked_gpkg_path(vetores_dir, f"GEMAP_{img_date}.gpkg", context.project()) if sl_orig else None
        vector_specs = []
        raster_specs = []
        used_metric_names = set()
        first_written = False

        for r_idx, rl in enumerate(input_rasters):
            qa_rep = inspect_inputs(
                raster_source=rl,
                input_mode="precomputed_index",
                vector_source=sl_orig,
                edge_buffer_m=(ebuf_dist if use_ebuf else 0.0),
                band_number=b_num,
            )
            _check_preflight_or_raise(qa_rep, feedback)
            qa_adj = qa_rep.get("auto_adjustments", {})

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
                bnd = ds.GetRasterBand(b_num)
                nd = bnd.GetNoDataValue()
                arr = bnd.ReadAsArray().astype(np.float32)
                if nd is not None:
                    arr = np.where(arr == nd, np.nan, arr)
                if clipped_with_alpha and total_bands > orig_bcount:
                    ab = ds.GetRasterBand(total_bands).ReadAsArray()
                    arr = np.where(ab > 0, arr, np.nan)
                arr = np.where(arr <= -9000.0, np.nan, arr)

                fcv = None
                if apply_otsu:
                    vm = np.isfinite(arr)
                    thr_o = otsu_thr(arr)
                    feedback.pushInfo(f"Limiar de Otsu sobre '{m_key}': {thr_o:.4f}")
                    vg = arr >= thr_o
                    fcv = np.where(vm, np.where(vg, 100.0, 0.0), np.nan)
                    arr = np.where(vm & vg, arr, np.nan)

                tif = os.path.join(rasters_dir, f"{m_key}_{img_date}.tif")
                qml_file = os.path.splitext(tif)[0] + ".qml"
                save_geotiff(tif, arr, ds, -9999.0)
                cls_a, gm, gs, p2, p98 = classify_std_sieve(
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
                    per_xlsx = out_xlsx if len(input_rasters) == 1 else os.path.join(relatorios_dir, f"Planilha_{m_key}_{img_date}.xlsx")
                    export_plot_stats(
                        sl,
                        bundle_gpkg,
                        per_xlsx,
                        ds,
                        {m_key: (arr, cls_a)},
                        fcv_arr=fcv,
                        adv_metrics=adv_m,
                        precomputed_grid=grid_cache,
                        layer_name=tbl_name,
                        overwrite_file=(not first_written),
                    )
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
                ds = None
            finally:
                ds = None
                cleanup_temp_workspace(tmp_ws)

        if group_outputs and (vector_specs or raster_specs):
            lbl_grp = next(iter(used_metric_names)) if len(used_metric_names) == 1 else "Indices Prontos"
            self._grouped_payload = {
                "title": f"GEMAP SR1 — {_fmt_ddmmaa_slash(img_date)} ({lbl_grp})",
                "vectors": vector_specs,
                "rasters": raster_specs,
            }

        res = {self.OUTPUT_FOLDER: out_dir}
        if sl_orig and user_out_shp:
            res[self.OUTPUT_SHAPE] = user_out_shp
        elif sl_orig and bundle_gpkg and not group_outputs:
            res[self.OUTPUT_SHAPE] = bundle_gpkg
        if sl_orig and out_xlsx and os.path.exists(out_xlsx):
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
    RESPONSE_FIELDS = "RESPONSE_FIELDS"
    SHOW_INTERACTIVE_REPORT = "SHOW_INTERACTIVE_REPORT"
    GENERATE_CHARTS = "GENERATE_CHARTS"
    EXPORT_R_SCRIPT = "EXPORT_R_SCRIPT"
    OUTPUT_FOLDER = "OUTPUT_FOLDER"
    OUTPUT_XLSX = "OUTPUT_XLSX"

    def __init__(self):
        super().__init__()
        self._last_results = []
        self._last_charts = []
        self._last_out_dir = ""
        self._last_out_xlsx = ""
        self._show_report = True

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterVectorLayer(self.INPUT_LAYER, "1. Camada de Parcelas com Estatisticas", [PROC_SOURCE_ANY_VECTOR]))
        self.addParameter(QgsProcessingParameterString(self.IMG_DATE, "Data da Imagem (DDMMAA)", "", optional=True))
        self.addParameter(QgsProcessingParameterEnum(self.DESIGN_TYPE, "2. Delineamento Experimental", ["DIC (Python Nativo)", "DBC (Python Nativo)", "Outros Delineamentos (Exportar para R)"], defaultValue=1))
        self.addParameter(QgsProcessingParameterField(self.TREAT_FIELD, "3. Coluna de Tratamento", defaultValue="Tratamento", parentLayerParameterName=self.INPUT_LAYER))
        self.addParameter(QgsProcessingParameterField(self.BLOCK_FIELD, "4. Coluna de Bloco", defaultValue="Bloco", parentLayerParameterName=self.INPUT_LAYER, optional=True))
        self.addParameter(QgsProcessingParameterField(self.ROW_FIELD, "Coluna de Linha", defaultValue="Linha", parentLayerParameterName=self.INPUT_LAYER, optional=True))
        self.addParameter(QgsProcessingParameterField(self.COL_FIELD, "Coluna de Coluna", defaultValue="Coluna", parentLayerParameterName=self.INPUT_LAYER, optional=True))
        self.addParameter(QgsProcessingParameterString(self.RESPONSE_FIELDS, "5. Variaveis Resposta (Vazio = Automatico)", "", optional=True))
        self.addParameter(QgsProcessingParameterBoolean(self.SHOW_INTERACTIVE_REPORT, "6. Abrir Painel de Relatorio Interativo na Tela", True))
        self.addParameter(QgsProcessingParameterBoolean(self.GENERATE_CHARTS, "7. Gerar Graficos 300 DPI", True))
        self.addParameter(QgsProcessingParameterBoolean(self.EXPORT_R_SCRIPT, "8. Gerar .CSV e Script .R (ExpDes.pt)", True))
        self.addParameter(QgsProcessingParameterFolderDestination(self.OUTPUT_FOLDER, "Saida: Pasta de Graficos e Script R"))
        self.addParameter(QgsProcessingParameterFileDestination(self.OUTPUT_XLSX, "Saida: Planilha Estatistica (.xlsx)", fileFilter="Planilha Excel (*.xlsx)", optional=True))

    def processAlgorithm(self, parameters, context, feedback):
        vl = self.parameterAsVectorLayer(parameters, self.INPUT_LAYER, context)
        if not vl or not vl.isValid():
            raise QgsProcessingException("Selecione uma camada valida.")

        d_type = self.parameterAsEnum(parameters, self.DESIGN_TYPE, context)
        f_treat = self.parameterAsString(parameters, self.TREAT_FIELD, context)
        f_block = self.parameterAsString(parameters, self.BLOCK_FIELD, context)
        resp_str = self.parameterAsString(parameters, self.RESPONSE_FIELDS, context)
        self._show_report = self.parameterAsBool(parameters, self.SHOW_INTERACTIVE_REPORT, context)
        gen_charts = self.parameterAsBool(parameters, self.GENERATE_CHARTS, context)
        exp_r = self.parameterAsBool(parameters, self.EXPORT_R_SCRIPT, context)
        raw_dt_param = self.parameterAsString(parameters, self.IMG_DATE, context).strip()
        parsed_idx, parsed_dt = parse_layer_index_and_date(vl.name(), raw_dt_param)
        img_date = normalize_img_date_ddmmaa(raw_dt_param) if raw_dt_param else parsed_dt
        out_dir = self.parameterAsString(parameters, self.OUTPUT_FOLDER, context)
        rel_dir = prepare_reports_dir(out_dir)
        out_xlsx = self.parameterAsFileOutput(parameters, self.OUTPUT_XLSX, context)
        if not out_xlsx:
            out_xlsx = os.path.join(rel_dir, f"Relatorio_Estatistico_{parsed_idx}_{img_date}.xlsx")

        all_fields = [fld.name() for fld in vl.fields()]
        num_fields = [
            fld.name()
            for fld in vl.fields()
            if fld.isNumeric()
            and fld.name() not in ("Plot_ID", "Linha", "Coluna", "Class_ID", "fid", "Label_X", "Label_Y")
        ]

        if resp_str.strip():
            target_vars = [s.strip() for s in resp_str.split(",") if s.strip() in num_fields]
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

        csv_name = f"Dados_R_ExpDes_{img_date}.csv"
        csv_path = os.path.join(rel_dir, csv_name)
        r_script_path = os.path.join(rel_dir, f"Analise_R_ExpDes_{img_date}.R")
        if exp_r or d_type == 2:
            csv_cols = write_safe_r_csv(csv_path, all_fields, raw_rows, exclude_cols=("Rotulo",))
            r_cmd_lines = [
                "# GEMAP SR1 v0.23.0 - Script R / ExpDes.pt",
                f'setwd("{r_escape_string(rel_dir)}")',
                f'dados <- read.csv("{r_escape_string(csv_name)}", sep=";", dec=".", stringsAsFactors=TRUE, check.names=FALSE)',
                'if (!require("ExpDes.pt")) install.packages("ExpDes.pt")',
                "library(ExpDes.pt)",
            ]
            qt_col = r_quote_col(f_treat)
            for tv in target_vars:
                if tv not in csv_cols:
                    continue
                qv_col = r_quote_col(tv)
                if d_type == 0:
                    r_cmd_lines.append(f'dic(dados${qt_col}, dados${qv_col}, quali=TRUE, mcomp="tukey")')
                else:
                    blk_raw = f_block if (f_block and f_block in csv_cols) else "Linha"
                    qb_col = r_quote_col(blk_raw)
                    r_cmd_lines.append(f'dbc(dados${qt_col}, dados${qb_col}, dados${qv_col}, quali=TRUE, mcomp="tukey")')
            with open(r_script_path, "w", encoding="utf-8") as fr:
                fr.write("\n".join(r_cmd_lines) + "\n")

        anova_headers = [
            "Variavel", "Delineamento", "Fonte_Variacao", "GL", "SQ", "QM",
            "F_Calc", "p_valor", "Significancia_5pct", "Media_Geral",
            "CV_Experimental_Pct", "DMS_Tukey_5pct", "Shapiro_W", "Shapiro_p",
        ]
        anova_rows = []
        tukey_headers = [
            "Variavel", "Ordem_Rank", "Tratamento", "N_Rep",
            "Media", "Desvio_Padrao", "Grupo_Tukey_5pct", "Media_Com_Letra",
        ]
        tukey_rows = []
        results_obj = []

        if d_type in (0, 1):
            for tv in target_vars:
                res_st = run_anova_and_tukey(records, tv, f_treat, f_block, d_type)
                if not res_st:
                    continue
                results_obj.append(res_st)
                p_v = res_st["p_treat"]
                sig_t = "** (p < 0.01)" if p_v < 0.01 else ("* (p < 0.05)" if p_v < 0.05 else "ns")
                anova_rows.append([
                    tv, res_st["design"], "Tratamentos", res_st["df_treat"],
                    round(res_st["ss_treat"], 5), round(res_st["ms_treat"], 5),
                    round(res_st["f_treat"], 4), round(p_v, 5), sig_t,
                    round(res_st["grand_mean"], 4), round(res_st["cv_pct"], 2),
                    round(res_st["hsd_5pct"], 4), round(res_st["shapiro_w"], 4),
                    round(res_st["shapiro_p"], 4),
                ])
                if res_st["df_block"] > 0:
                    sig_b = "*" if res_st["p_block"] < 0.05 else "ns"
                    anova_rows.append([
                        tv, res_st["design"], "Blocos", res_st["df_block"],
                        round(res_st["ss_block"], 5), round(res_st["ms_block"], 5),
                        round(res_st["f_block"], 4), round(res_st["p_block"], 5),
                        sig_b, None, None, None, None, None,
                    ])
                anova_rows.append([
                    tv, res_st["design"], "Residuo (Erro)", res_st["df_err"],
                    round(res_st["ss_err"], 5), round(res_st["ms_err"], 5),
                    None, None, None, None, None, None, None, None,
                ])
                anova_rows.append([
                    tv, res_st["design"], "Total", res_st["df_total"],
                    round(res_st["ss_total"], 5), None, None, None, None,
                    None, None, None, None, None,
                ])

                for r_idx, t_name in enumerate(res_st["sorted_treats"], 1):
                    m_val = res_st["means"][t_name]
                    sd_val = res_st["sds"][t_name]
                    n_val = res_st["ns"][t_name]
                    let = res_st["letters"][t_name]
                    tukey_rows.append([
                        tv, r_idx, t_name, n_val, round(m_val, 4),
                        round(sd_val, 4), let, f"{m_val:.4f} {let}",
                    ])

        chart_paths = []
        if gen_charts and HAS_MPL and results_obj:
            for res_st in results_obj:
                tv = res_st["variable"]
                safe_tv = sanitize_filename_token(tv, "var")
                t_ord = res_st["sorted_treats"]
                m_ord = [res_st["means"][t] for t in t_ord]
                sd_ord = [res_st["sds"][t] for t in t_ord]
                let_ord = [res_st["letters"][t] for t in t_ord]

                fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.5, 4.8))
                fig.suptitle(
                    f"GEMAP / Agronomia Unioeste — ({res_st['design']}): {tv}\n"
                    f"F = {res_st['f_treat']:.2f} (p = {res_st['p_treat']:.4f}) | "
                    f"CV = {res_st['cv_pct']:.2f}% | DMS Tukey = {res_st['hsd_5pct']:.4f}",
                    fontsize=10.5, fontweight="bold", color="#373A68",
                )
                x_pos = np.arange(len(t_ord))
                bars = ax1.bar(x_pos, m_ord, yerr=sd_ord, capsize=4, color="#373A68", alpha=0.9)
                ax1.set_xticks(x_pos)
                ax1.set_xticklabels(t_ord, rotation=25, fontweight="bold")
                ax1.set_ylabel(tv, fontweight="bold")
                ax1.set_title("Medias + Tukey (5%)", fontsize=9.5, fontweight="bold")
                ax1.grid(axis="y", linestyle="--", alpha=0.4)

                y_max = max([m + s for m, s in zip(m_ord, sd_ord)] + [1e-4])
                y_min = min([m - s for m, s in zip(m_ord, sd_ord)] + [0.0])
                span = max(abs(y_max - y_min), abs(y_max) * 0.2, 1e-3)
                ax1.set_ylim(min(0.0, y_min - 0.08 * span), y_max + 0.24 * span)

                for bar_item, m_v, s_v, l_txt in zip(bars, m_ord, sd_ord, let_ord):
                    ax1.text(
                        bar_item.get_x() + bar_item.get_width() / 2.0,
                        m_v + s_v + 0.03 * span,
                        f"{m_v:.3f}\n({l_txt})",
                        ha="center", va="bottom", fontsize=8.2, fontweight="bold",
                    )

                box_data = [res_st["groups"][t] for t in t_ord]
                try:
                    bp = ax2.boxplot(box_data, tick_labels=t_ord, patch_artist=True)
                except TypeError:
                    bp = ax2.boxplot(box_data, labels=t_ord, patch_artist=True)
                for patch in bp["boxes"]:
                    patch.set_facecolor("#A6D96A")
                    patch.set_edgecolor("#157006")
                ax2.set_xticklabels(t_ord, rotation=25, fontweight="bold")
                ax2.set_title("Boxplot por Tratamento", fontsize=9.5, fontweight="bold")
                ax2.grid(axis="y", linestyle="--", alpha=0.4)

                plt.tight_layout()
                c_path = os.path.join(rel_dir, f"Grafico_Tukey_Boxplot_{safe_tv}_{img_date}.png")
                fig.savefig(c_path, dpi=300)
                plt.close(fig)
                chart_paths.append(c_path)

        sheets_out = [("Dados_Parcelas", all_fields, raw_rows)]
        if anova_rows:
            sheets_out.append(("ANOVA_Quadros", anova_headers, anova_rows))
        if tukey_rows:
            sheets_out.append(("Tukey_Medias", tukey_headers, tukey_rows))

        write_multi_sheet_xlsx(out_xlsx, sheets_out)
        self._last_results = results_obj
        self._last_charts = chart_paths
        self._last_out_dir = rel_dir
        self._last_out_xlsx = out_xlsx

        return {self.OUTPUT_FOLDER: rel_dir, self.OUTPUT_XLSX: out_xlsx}

    def postProcessAlgorithm(self, context, feedback):
        if self._show_report and self._last_results:
            try:
                from ..gui.report_dialog import RelatorioEstatisticoDialog
                dlg = RelatorioEstatisticoDialog(
                    self._last_results,
                    self._last_charts,
                    self._last_out_dir,
                    self._last_out_xlsx,
                    os.path.dirname(os.path.dirname(__file__)),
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
        return super().postProcessAlgorithm(context, feedback)

    def name(self):
        return "stats_graphics_pipeline"

    def displayName(self):
        return "03B. Estatistica Experimental (DIC / DBC) e Relatorio"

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
    SHOW_INTERACTIVE_REPORT = "SHOW_INTERACTIVE_REPORT"
    GENERATE_CHARTS = "GENERATE_CHARTS"
    EXPORT_R_SCRIPT = "EXPORT_R_SCRIPT"
    OUTPUT_FOLDER = "OUTPUT_FOLDER"
    OUTPUT_XLSX = "OUTPUT_XLSX"

    def __init__(self):
        super().__init__()
        self._last_mode = 0
        self._last_results = []
        self._last_charts = []
        self._last_out_dir = ""
        self._last_out_xlsx = ""
        self._show_report = True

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
                "Data da Imagem (DDMMAA)",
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
                "3. Coluna Identificadora do Talhão (ID / Nome / Plot_ID)",
                defaultValue="Plot_ID",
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
                self.EXPORT_R_SCRIPT,
                "7. Gerar .CSV e Script .R",
                True,
            )
        )
        self.addParameter(
            QgsProcessingParameterFolderDestination(
                self.OUTPUT_FOLDER,
                "Saída: Pasta de Resultados de Talhões",
            )
        )
        self.addParameter(
            QgsProcessingParameterFileDestination(
                self.OUTPUT_XLSX,
                "Saída: Planilha de Talhões (.xlsx)",
                fileFilter="Planilha Excel (*.xlsx)",
                optional=True,
            )
        )

    def _resolve_id_column(self, requested_col, all_fields):
        if requested_col and requested_col in all_fields:
            return requested_col
        for cand in ("Plot_ID", "Talhao", "TALHAO", "Codigo", "ID", "id", "fid"):
            if cand in all_fields:
                return cand
        return None

    def processAlgorithm(self, parameters, context, feedback):
        vl = self.parameterAsVectorLayer(parameters, self.INPUT_LAYER, context)
        if not vl or not vl.isValid():
            raise QgsProcessingException("Selecione uma camada vetorial válida.")

        mode_code = self.parameterAsEnum(parameters, self.ANALYSIS_MODE, context)
        req_col = self.parameterAsString(parameters, self.FIELD_ID_COL, context)
        resp_str = self.parameterAsString(parameters, self.RESPONSE_FIELDS, context)
        k_std = self.parameterAsDouble(parameters, self.STD_MULTIPLIER, context)
        self._show_report = self.parameterAsBool(parameters, self.SHOW_INTERACTIVE_REPORT, context)
        gen_charts = self.parameterAsBool(parameters, self.GENERATE_CHARTS, context)
        exp_r = self.parameterAsBool(parameters, self.EXPORT_R_SCRIPT, context)
        raw_dt_param = self.parameterAsString(parameters, self.IMG_DATE, context).strip()
        parsed_idx, parsed_dt = parse_layer_index_and_date(vl.name(), raw_dt_param)
        img_date = normalize_img_date_ddmmaa(raw_dt_param) if raw_dt_param else parsed_dt
        out_dir = self.parameterAsString(parameters, self.OUTPUT_FOLDER, context)
        rel_dir = prepare_reports_dir(out_dir)
        out_xlsx = self.parameterAsFileOutput(parameters, self.OUTPUT_XLSX, context)
        if not out_xlsx:
            tag_m = "Dentro_Talhoes" if mode_code == 0 else "Entre_Talhoes"
            out_xlsx = os.path.join(rel_dir, f"Relatorio_Talhoes_{parsed_idx}_{tag_m}_{img_date}.xlsx")

        all_fields = [fld.name() for fld in vl.fields()]
        f_col = self._resolve_id_column(req_col, all_fields)

        num_fields = [
            fld.name()
            for fld in vl.fields()
            if fld.isNumeric()
            and fld.name() not in ("Plot_ID", "Linha", "Coluna", "Class_ID", "fid", "Label_X", "Label_Y")
        ]

        if resp_str.strip():
            target_vars = [s.strip() for s in resp_str.split(",") if s.strip() in num_fields]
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

        csv_name = f"Dados_R_Talhoes_{img_date}.csv"
        csv_path = os.path.join(rel_dir, csv_name)
        r_script_path = os.path.join(rel_dir, f"Analise_R_Talhoes_{img_date}.R")
        if exp_r:
            csv_cols = write_safe_r_csv(csv_path, all_fields, raw_rows, exclude_cols=("Rotulo",))
            r_lines = [
                "# GEMAP SR1 v0.23.0 - Análise Estatística de Talhões (Sem ANOVA)",
                f'setwd("{r_escape_string(rel_dir)}")',
                f'dados <- read.csv("{r_escape_string(csv_name)}", sep=";", dec=".", stringsAsFactors=TRUE, check.names=FALSE)',
            ]
            for tv in target_vars:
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
            with open(r_script_path, "w", encoding="utf-8") as fr:
                fr.write("\n".join(r_lines) + "\n")

        results_obj = []
        sheets_out = [("Dados_Talhoes", all_fields, raw_rows)]
        chart_paths = []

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
                "Talhao", "Variavel", "N_Amostras", "Media", "Mediana", "Desvio_Padrao", "CV_Pct",
                "Minimo", "P10", "P25", "P75", "P90", "Maximo", "IQR", "IUD_Pct",
                "Shapiro_W", "Shapiro_p", "Pct_Zona_Baixo", "Pct_Zona_Medio", "Pct_Zona_Alto",
                "Corr_Seq", "Corr_X", "Corr_Y",
            ]
            within_rows = []
            for fid_str in ordered_field_ids:
                idxs_sub = grouped_indices[fid_str]
                sub_recs = [records[i] for i in idxs_sub]
                sub_xs = [xs[i] for i in idxs_sub]
                sub_ys = [ys[i] for i in idxs_sub]
                clean_fid = sanitize_filename_token(fid_str, "Talhao")

                for tv in target_vars:
                    safe_tv = sanitize_filename_token(tv, "var")
                    res_w = run_within_field_analysis(sub_recs, tv, sub_xs, sub_ys, k_std=k_std, field_label=fid_str)
                    if not res_w:
                        continue
                    results_obj.append(res_w)
                    within_rows.append([
                        fid_str, tv, res_w["N"], round(res_w["mean"], 4), round(res_w["median"], 4),
                        round(res_w["sd"], 4), round(res_w["cv_pct"], 2), round(res_w["min"], 4),
                        round(res_w["p10"], 4), round(res_w["p25"], 4), round(res_w["p75"], 4),
                        round(res_w["p90"], 4), round(res_w["max"], 4), round(res_w["iqr"], 4),
                        round(res_w["iud_pct"], 2), round(res_w["shapiro_w"], 4), round(res_w["shapiro_p"], 4),
                        round(res_w["pct_baixo"], 2), round(res_w["pct_medio"], 2), round(res_w["pct_alto"], 2),
                        round(res_w["r_seq"], 3), round(res_w["r_x"], 3), round(res_w["r_y"], 3),
                    ])

                    if gen_charts and HAS_MPL:
                        vals_arr = np.asarray(res_w["values"], dtype=np.float64)
                        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.5, 4.6))
                        fig.suptitle(
                            f"GEMAP / Agronomia Unioeste — Talhão [{fid_str}] | Variável: {tv}\n"
                            f"Média = {res_w['mean']:.4f} | Mediana = {res_w['median']:.4f} | "
                            f"CV = {res_w['cv_pct']:.2f}% | IUD = {res_w['iud_pct']:.1f}%",
                            fontsize=10.2, fontweight="bold", color="#2E4053",
                        )
                        if len(vals_arr) >= 2:
                            ax1.hist(vals_arr, bins=min(20, max(5, len(vals_arr) // 2)), color="#373A68", edgecolor="#FFFFFF", alpha=0.88)
                            ax1.axvline(res_w["mean"], color="#157006", linestyle="-", linewidth=1.8, label=f"Média ({res_w['mean']:.3f})")
                            ax1.axvline(res_w["lo_thr"], color="#C62828", linestyle="--", linewidth=1.3, label=f"Corte Baixo ({res_w['lo_thr']:.3f})")
                            ax1.axvline(res_w["hi_thr"], color="#2E7D32", linestyle="--", linewidth=1.3, label=f"Corte Alto ({res_w['hi_thr']:.3f})")
                            ax1.set_title("Distribuição e Zonas Internas", fontsize=9.5, fontweight="bold")
                            ax1.set_xlabel(tv, fontweight="bold")
                            ax1.set_ylabel("Frequência", fontweight="bold")
                            ax1.legend(fontsize=7.8)
                            ax1.grid(axis="y", linestyle="--", alpha=0.4)

                            seq_x = np.arange(1, len(vals_arr) + 1)
                            ax2.plot(seq_x, vals_arr, marker="o", markersize=4, linestyle="-", color="#00695C", alpha=0.85)
                            ax2.axhline(res_w["mean"], color="#373A68", linestyle="--", linewidth=1.2)
                            ax2.fill_between(seq_x, res_w["lo_thr"], res_w["hi_thr"], color="#A6D96A", alpha=0.25, label="Faixa Média (±k·DP)")
                            ax2.set_title(f"Perfil Espacial / Sequencial (rX={res_w['r_x']:.2f}, rY={res_w['r_y']:.2f})", fontsize=9.5, fontweight="bold")
                            ax2.set_xlabel("Subunidade / Amostra", fontweight="bold")
                            ax2.set_ylabel(tv, fontweight="bold")
                            ax2.legend(fontsize=7.8)
                            ax2.grid(True, linestyle="--", alpha=0.4)
                        else:
                            z_labels = ["Baixo", "Médio", "Alto"]
                            z_vals = [res_w["pct_baixo"], res_w["pct_medio"], res_w["pct_alto"]]
                            z_cols = ["#D92230", "#F6D433", "#157006"]
                            bars_z = ax1.bar(z_labels, z_vals, color=z_cols, alpha=0.9)
                            ax1.set_ylim(0, max(105.0, max(z_vals) * 1.18))
                            ax1.set_title(f"Composição de Zonas no Talhão [{fid_str}] (%)", fontsize=9.5, fontweight="bold")
                            ax1.set_ylabel("Área (%)", fontweight="bold")
                            ax1.grid(axis="y", linestyle="--", alpha=0.4)
                            for b_it, zv in zip(bars_z, z_vals):
                                ax1.text(b_it.get_x() + b_it.get_width() / 2.0, zv + 1.5, f"{zv:.1f}%", ha="center", fontweight="bold", fontsize=9)

                            m_labels = ["Mín", "P10", "Média", "Mediana", "P90", "Máx"]
                            m_vals = [res_w["min"], res_w["p10"], res_w["mean"], res_w["median"], res_w["p90"], res_w["max"]]
                            bars_m = ax2.bar(m_labels, m_vals, color="#373A68", alpha=0.9)
                            ax2.set_title(f"Resumo Intra-Talhão [{fid_str}]", fontsize=9.5, fontweight="bold")
                            ax2.set_ylabel(tv, fontweight="bold")
                            ax2.grid(axis="y", linestyle="--", alpha=0.4)
                            span_m = max(abs(max(m_vals) - min(m_vals)), abs(max(m_vals)) * 0.15, 1e-3)
                            ax2.set_ylim(min(0.0, min(m_vals) - 0.08 * span_m), max(m_vals) + 0.18 * span_m)
                            for b_it, mv in zip(bars_m, m_vals):
                                ax2.text(b_it.get_x() + b_it.get_width() / 2.0, mv + 0.02 * span_m, f"{mv:.3f}", ha="center", fontweight="bold", fontsize=8)

                        plt.tight_layout()
                        c_path = os.path.join(rel_dir, f"Grafico_Dentro_Talhao_{clean_fid}_{safe_tv}_{img_date}.png")
                        fig.savefig(c_path, dpi=300)
                        plt.close(fig)
                        chart_paths.append(c_path)

            if within_rows:
                sheets_out.append(("Resumo_Dentro_Talhoes", within_headers, within_rows))
        else:
            global_headers = [
                "Variavel", "Coluna_Talhao", "N_Talhoes", "Teste_Aplicado", "Estatistica", "p_valor", "Significancia_5pct"
            ]
            global_rows = []
            group_headers = [
                "Variavel", "Talhao", "N", "Media", "Desvio_Padrao", "CV_Pct", "Mediana", "IQR", "Minimo", "Maximo", "Grupo"
            ]
            group_rows = []
            pair_headers = [
                "Variavel", "Comparacao", "Dif_Medias", "Dif_Medianas", "Estatistica", "p_bruto", "p_ajustado_Holm", "IC_95_Welch"
            ]
            pair_rows = []

            for tv in target_vars:
                safe_tv = sanitize_filename_token(tv, "var")
                res_b = run_between_fields_analysis(records, tv, effective_id_col)
                if not res_b:
                    continue
                res_b["field_col"] = f_col if f_col else "ID_Feicao"
                results_obj.append(res_b)
                pv = res_b["global_p"]
                sig_txt = "** (p < 0.01)" if pv < 0.01 else ("* (p < 0.05)" if pv < 0.05 else "ns")
                global_rows.append([
                    tv, res_b["field_col"], res_b["k"], res_b["test_name"],
                    round(res_b["global_stat"], 4), round(pv, 5), sig_txt,
                ])
                for g_nm in res_b["sorted_groups"]:
                    gs = res_b["group_stats"][g_nm]
                    group_rows.append([
                        tv, g_nm, gs["n"], round(gs["mean"], 4), round(gs["sd"], 4),
                        round(gs["cv_pct"], 2), round(gs["median"], 4), round(gs["iqr"], 4),
                        round(gs["min"], 4), round(gs["max"], 4), res_b["letters"][g_nm],
                    ])
                for prw in res_b["pairwise"]:
                    pair_rows.append([
                        tv, prw["pair"], round(prw["diff_mean"], 4), round(prw["diff_median"], 4),
                        prw["stat_label"], round(prw["p_raw"], 5), round(prw["p_adj"], 5), prw["ci_95"],
                    ])

                if gen_charts and HAS_MPL:
                    g_ord = res_b["sorted_groups"]
                    m_ord = [res_b["group_stats"][g]["mean"] for g in g_ord]
                    sd_ord = [res_b["group_stats"][g]["sd"] for g in g_ord]
                    let_ord = [res_b["letters"][g] for g in g_ord]

                    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.5, 4.8))
                    fig.suptitle(
                        f"GEMAP / Agronomia Unioeste — Comparação Entre Talhões ({res_b['test_name']}): {tv}\n"
                        f"Estatística = {res_b['global_stat']:.3f} | p = {res_b['global_p']:.4f}",
                        fontsize=10.2, fontweight="bold", color="#2E4053",
                    )
                    x_pos = np.arange(len(g_ord))
                    bars = ax1.bar(x_pos, m_ord, yerr=sd_ord, capsize=4, color="#2E4053", alpha=0.9)
                    ax1.set_xticks(x_pos)
                    ax1.set_xticklabels(g_ord, rotation=25, fontweight="bold")
                    ax1.set_ylabel(tv, fontweight="bold")
                    ax1.set_title("Médias + Agrupamento (5%)", fontsize=9.5, fontweight="bold")
                    ax1.grid(axis="y", linestyle="--", alpha=0.4)

                    y_max = max([m + s for m, s in zip(m_ord, sd_ord)] + [1e-4])
                    y_min = min([m - s for m, s in zip(m_ord, sd_ord)] + [0.0])
                    span = max(abs(y_max - y_min), abs(y_max) * 0.2, 1e-3)
                    ax1.set_ylim(min(0.0, y_min - 0.08 * span), y_max + 0.24 * span)

                    for bar_item, m_v, s_v, l_txt in zip(bars, m_ord, sd_ord, let_ord):
                        lbl_s = f"{m_v:.3f}\n({l_txt})" if l_txt != "-" else f"{m_v:.3f}"
                        ax1.text(
                            bar_item.get_x() + bar_item.get_width() / 2.0,
                            m_v + s_v + 0.03 * span,
                            lbl_s,
                            ha="center", va="bottom", fontsize=8.2, fontweight="bold",
                        )

                    box_data = [res_b["groups"][g] for g in g_ord]
                    try:
                        bp = ax2.boxplot(box_data, tick_labels=g_ord, patch_artist=True)
                    except TypeError:
                        bp = ax2.boxplot(box_data, labels=g_ord, patch_artist=True)
                    for patch in bp["boxes"]:
                        patch.set_facecolor("#F9E79F")
                        patch.set_edgecolor("#B7950B")
                    ax2.set_xticklabels(g_ord, rotation=25, fontweight="bold")
                    ax2.set_title("Distribuição (Mediana e IQR) por Talhão", fontsize=9.5, fontweight="bold")
                    ax2.grid(axis="y", linestyle="--", alpha=0.4)

                    plt.tight_layout()
                    c_path = os.path.join(rel_dir, f"Grafico_Entre_Talhoes_{safe_tv}_{img_date}.png")
                    fig.savefig(c_path, dpi=300)
                    plt.close(fig)
                    chart_paths.append(c_path)

            if global_rows:
                sheets_out.append(("Teste_Global_Talhoes", global_headers, global_rows))
            if group_rows:
                sheets_out.append(("Resumo_Por_Talhao", group_headers, group_rows))
            if pair_rows:
                sheets_out.append(("Comparacoes_Pareadas", pair_headers, pair_rows))

        write_multi_sheet_xlsx(out_xlsx, sheets_out)
        self._last_mode = mode_code
        self._last_results = results_obj
        self._last_charts = chart_paths
        self._last_out_dir = rel_dir
        self._last_out_xlsx = out_xlsx

        return {self.OUTPUT_FOLDER: rel_dir, self.OUTPUT_XLSX: out_xlsx}

    def postProcessAlgorithm(self, context, feedback):
        if self._show_report and self._last_results:
            try:
                from ..gui.field_report_dialog import RelatorioTalhoesDialog
                dlg = RelatorioTalhoesDialog(
                    self._last_mode,
                    self._last_results,
                    self._last_charts,
                    self._last_out_dir,
                    self._last_out_xlsx,
                    os.path.dirname(os.path.dirname(__file__)),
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
    """Análise de séries temporais (mesmo local em 2 ou mais datas) para 1 talhão, vários talhões ou parcelas experimentais."""

    LAYERS_OR_DIR = "LAYERS_OR_DIR"
    ID_COL = "ID_COL"
    TREAT_COL = "TREAT_COL"
    BLOCK_COL = "BLOCK_COL"
    RESPONSE_FIELDS = "RESPONSE_FIELDS"
    SHOW_INTERACTIVE_REPORT = "SHOW_INTERACTIVE_REPORT"
    GENERATE_CHARTS = "GENERATE_CHARTS"
    EXPORT_R_SCRIPT = "EXPORT_R_SCRIPT"
    OUTPUT_FOLDER = "OUTPUT_FOLDER"
    OUTPUT_XLSX = "OUTPUT_XLSX"

    def __init__(self):
        super().__init__()
        self._last_results = []
        self._last_charts = []
        self._last_out_dir = ""
        self._last_out_xlsx = ""
        self._show_report = True

    def initAlgorithm(self, config=None):
        self.addParameter(
            QgsProcessingParameterString(
                self.LAYERS_OR_DIR,
                "1. Camadas no Projeto (separadas por ; ou |) ou Pasta com <INDICE>_<DDMMAA>.gpkg",
                "",
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterString(
                self.ID_COL,
                "2. Coluna Identificadora do Talhão / Parcela (ex.: Plot_ID, Talhao, Codigo)",
                "Plot_ID",
            )
        )
        self.addParameter(
            QgsProcessingParameterString(
                self.TREAT_COL,
                "3. Coluna de Tratamento (Opcional — para Parcelas Experimentais)",
                "Tratamento",
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterString(
                self.BLOCK_COL,
                "4. Coluna de Bloco (Opcional — para Parcelas Experimentais)",
                "Bloco",
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterString(
                self.RESPONSE_FIELDS,
                "5. Variáveis Resposta (Vazio = Automático)",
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
                self.EXPORT_R_SCRIPT,
                "8. Gerar .CSV e Script .R Longitudinal",
                True,
            )
        )
        self.addParameter(
            QgsProcessingParameterFolderDestination(
                self.OUTPUT_FOLDER,
                "Saída: Pasta de Série Temporal",
            )
        )
        self.addParameter(
            QgsProcessingParameterFileDestination(
                self.OUTPUT_XLSX,
                "Saída: Planilha de Série Temporal (.xlsx)",
                fileFilter="Planilha Excel (*.xlsx)",
                optional=True,
            )
        )

    def _collect_series_layers(self, raw_spec, id_col, context):
        """Coleta e consolida camadas vetoriais por data DDMMAA, expandindo subcamadas
        de GeoPackages consolidados (Opção B) na pasta de resultados ou na subpasta Vetores/."""
        proj = context.project() if (context is not None and context.project() is not None) else QgsProject.instance()
        proj_layers = list(proj.mapLayers().values()) if proj else []
        vec_layers = [l for l in proj_layers if isinstance(l, QgsVectorLayer) and l.isValid()]

        candidates = []
        spec_clean = (raw_spec or "").strip()

        def _append_from_file(fpath):
            parent_base = os.path.basename(fpath)
            _, parent_dt = parse_layer_index_and_date(parent_base, "")
            for sub_uri, sub_nm in iter_vector_sublayers_from_path(fpath):
                if sub_nm.lower().startswith("focos_daninhas"):
                    continue
                vl_sub = QgsVectorLayer(sub_uri, sub_nm, "ogr")
                if vl_sub.isValid():
                    candidates.append((vl_sub, parent_dt))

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
            tokens = [t.strip() for t in spec_clean.replace("|", ";").split(";") if t.strip()]
            by_id = {l.id(): l for l in vec_layers}
            by_nm = {l.name().lower(): l for l in vec_layers}
            for tok in tokens:
                if tok in by_id:
                    candidates.append((by_id[tok], ""))
                elif tok.lower() in by_nm:
                    candidates.append((by_nm[tok.lower()], ""))
                elif os.path.exists(tok):
                    _append_from_file(tok)
        else:
            seen_lids = set()
            for l in vec_layers:
                if l.id() in seen_lids or l.name().lower().startswith("focos_daninhas"):
                    continue
                _, dt_c = parse_layer_index_and_date(l.name(), "")
                if len(dt_c) == 6 and f"_{dt_c}" in l.name():
                    seen_lids.add(l.id())
                    candidates.append((l, ""))

        by_date = {}
        numeric_fields_union = []
        seen_num = set()
        index_names_seen = []

        for lyr, fallback_dt in candidates:
            idx_nm, dt_c = parse_layer_index_and_date(lyr.name(), fallback_dt)
            if idx_nm and idx_nm not in index_names_seen:
                index_names_seen.append(idx_nm)

            flds_all = [f.name() for f in lyr.fields()]
            for f_obj in lyr.fields():
                fn = f_obj.name()
                if f_obj.isNumeric() and fn not in seen_num:
                    seen_num.add(fn)
                    numeric_fields_union.append(fn)

            entry = by_date.setdefault(dt_c, {
                "date": dt_c,
                "date_label": f"{dt_c[0:2]}/{dt_c[2:4]}/{dt_c[4:6]}" if len(dt_c) == 6 else dt_c,
                "sort_key": (dt_c[4:6] + dt_c[2:4] + dt_c[0:2]) if len(dt_c) == 6 else dt_c,
                "records_by_uid": {},
                "ordered_uids": [],
            })

            for r_i, ft in enumerate(lyr.getFeatures()):
                rec = {fn: ft[fn] for fn in flds_all}
                raw_uid = rec.get(id_col) if (id_col and id_col in rec) else None
                uid = (
                    str(raw_uid).strip()
                    if (raw_uid is not None and str(raw_uid).strip() != "")
                    else f"__row_{r_i + 1:04d}"
                )
                if uid not in entry["records_by_uid"]:
                    entry["records_by_uid"][uid] = dict(rec)
                    entry["ordered_uids"].append(uid)
                else:
                    existing = entry["records_by_uid"][uid]
                    for k_rec, v_rec in rec.items():
                        if k_rec not in existing or existing[k_rec] is None:
                            existing[k_rec] = v_rec

        parsed_items = []
        for dt_c, entry in by_date.items():
            recs = [entry["records_by_uid"][u] for u in entry["ordered_uids"]]
            parsed_items.append({
                "index_name": index_names_seen[0] if len(index_names_seen) == 1 else "MULTI",
                "date": dt_c,
                "date_label": entry["date_label"],
                "sort_key": entry["sort_key"],
                "records": recs,
                "numeric_fields": list(numeric_fields_union),
            })

        parsed_items.sort(key=lambda it: it["sort_key"])
        return parsed_items

    def processAlgorithm(self, parameters, context, feedback):
        raw_spec = self.parameterAsString(parameters, self.LAYERS_OR_DIR, context)
        id_col = self.parameterAsString(parameters, self.ID_COL, context).strip() or "Plot_ID"
        treat_col = self.parameterAsString(parameters, self.TREAT_COL, context).strip() or None
        block_col = self.parameterAsString(parameters, self.BLOCK_COL, context).strip() or None
        resp_str = self.parameterAsString(parameters, self.RESPONSE_FIELDS, context)
        self._show_report = self.parameterAsBool(parameters, self.SHOW_INTERACTIVE_REPORT, context)
        gen_charts = self.parameterAsBool(parameters, self.GENERATE_CHARTS, context)
        exp_r = self.parameterAsBool(parameters, self.EXPORT_R_SCRIPT, context)

        out_dir = self.parameterAsString(parameters, self.OUTPUT_FOLDER, context)
        rel_dir = prepare_reports_dir(out_dir)
        out_xlsx = self.parameterAsFileOutput(parameters, self.OUTPUT_XLSX, context)

        series_items = self._collect_series_layers(raw_spec, id_col, context)
        if len(series_items) < 2:
            raise QgsProcessingException(
                "Selecione ao menos 2 camadas/arquivos de datas distintas (ex.: OSAVI_151026 e OSAVI_301026) "
                "no projeto ou em uma pasta para executar a análise de série temporal."
            )

        idx_label = sanitize_filename_token(series_items[0]["index_name"], "INDICE")
        dt_ini = sanitize_filename_token(series_items[0]["date"], "D1")
        dt_fim = sanitize_filename_token(series_items[-1]["date"], "D2")
        span_tag = f"{dt_ini}_a_{dt_fim}"

        if not out_xlsx:
            out_xlsx = os.path.join(rel_dir, f"Relatorio_Serie_Temporal_{idx_label}_{span_tag}.xlsx")

        common_num_flds = list(series_items[0]["numeric_fields"])
        num_cands = [
            fn for fn in common_num_flds
            if fn not in ("Plot_ID", "Linha", "Coluna", "Class_ID", "fid", "Label_X", "Label_Y", id_col, treat_col or "", block_col or "")
        ]
        if resp_str.strip():
            target_vars = [s.strip() for s in resp_str.split(",") if s.strip() in common_num_flds]
        else:
            target_vars = [
                fn for fn in num_cands
                if fn.endswith("_Med") or fn.endswith("_P90") or fn.endswith("_IUD")
                or fn in ("FCV_Pct", "Solo_Sup_Pct", "Dan_Cont", "Dan_Pct")
            ]
            if not target_vars:
                target_vars = num_cands

        if not target_vars:
            raise QgsProcessingException("Nenhuma variável numérica encontrada nas camadas da série temporal.")

        results_obj = []
        sheets_out = []
        chart_paths = []

        evo_headers = ["Variavel", "Data_DDMMAA", "Data", "N", "Media", "Mediana", "DP", "EP", "CV_Pct", "Grupo_Temporal"]
        evo_rows = []
        step_headers = ["Variavel", "Intervalo_Datas", "N_Pares", "Dif_Media", "Taxa_Diaria", "t_Pareado", "p_t", "Wilcoxon_W", "p_Wilcoxon"]
        step_rows = []
        unit_headers = ["Variavel", "Unidade_ID", "Tratamento", "Bloco", "Valor_Inicial", "Valor_Final", "Pico", "Data_Pico", "Delta_Abs", "Delta_Pct", "Taxa_Diaria", "AACVV"]
        unit_rows = []

        for tv in target_vars:
            safe_tv = sanitize_filename_token(tv, "var")
            res_ts = run_time_series_analysis(
                series_items, tv, id_col=id_col, treat_col=treat_col, block_col=block_col
            )
            if not res_ts:
                continue
            results_obj.append(res_ts)
            d_letters = res_ts.get("date_letters", {})

            for ds_it in res_ts["date_summary"]:
                evo_rows.append([
                    tv, ds_it["date_code"], ds_it["date_label"], ds_it["n"],
                    round(ds_it["mean"], 4) if math.isfinite(ds_it["mean"]) else None,
                    round(ds_it["median"], 4) if math.isfinite(ds_it["median"]) else None,
                    round(ds_it["sd"], 4), round(ds_it["se"], 4), round(ds_it["cv_pct"], 2),
                    d_letters.get(ds_it["date_label"], "-"),
                ])

            for sc_it in res_ts["step_comparisons"]:
                step_rows.append([
                    tv, sc_it["pair"], sc_it["n_pairs"],
                    round(sc_it["diff_mean"], 4), round(sc_it["daily_rate"], 5),
                    round(sc_it["t_stat"], 4), round(sc_it["p_t"], 5),
                    round(sc_it["w_stat"], 2), round(sc_it["p_w"], 5),
                ])

            for um_it in res_ts["unit_metrics"]:
                unit_rows.append([
                    tv, um_it["unit_id"], um_it.get("treat"), um_it.get("block"),
                    round(um_it["first_val"], 4), round(um_it["last_val"], 4),
                    round(um_it["peak_val"], 4), um_it["peak_date"],
                    round(um_it["delta_abs"], 4), round(um_it["delta_pct"], 2),
                    round(um_it["daily_rate"], 5), round(um_it["aacvv"], 4),
                ])

            if gen_charts and HAS_MPL:
                d_lbls = res_ts["date_labels"]
                x_idx = np.arange(len(d_lbls))
                fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.5, 4.8))
                fig.suptitle(
                    f"GEMAP / Agronomia Unioeste — Série Temporal ({idx_label}): {tv}\n"
                    f"Período: {d_lbls[0]} a {d_lbls[-1]} | Unidades: {res_ts['n_units']} | p = {res_ts['global_p']:.4f}",
                    fontsize=10.2, fontweight="bold", color="#373A68",
                )
                if res_ts.get("treat_summary"):
                    for t_grp in res_ts["treat_summary"]:
                        c_means = [c["mean"] for c in t_grp["curve"]]
                        c_ses = [c["se"] for c in t_grp["curve"]]
                        ax1.errorbar(x_idx, c_means, yerr=c_ses, marker="o", capsize=3, linewidth=1.8, label=t_grp["treat"])
                    ax1.legend(fontsize=7.8)
                else:
                    g_means = [d["mean"] for d in res_ts["date_summary"]]
                    g_ses = [d["se"] for d in res_ts["date_summary"]]
                    ax1.errorbar(x_idx, g_means, yerr=g_ses, marker="o", capsize=4, linewidth=2.0, color="#157006")
                    for xi, dl_i, mv, sv in zip(x_idx, d_lbls, g_means, g_ses):
                        if math.isfinite(mv):
                            lt_d = d_letters.get(dl_i, "")
                            tag_d = f"{mv:.3f}\n({lt_d})".replace(".", ",") if lt_d else f"{mv:.3f}".replace(".", ",")
                            ax1.text(xi, mv + sv, tag_d, ha="center", va="bottom", fontsize=8, fontweight="bold")

                ax1.set_xticks(x_idx)
                ax1.set_xticklabels(d_lbls, rotation=20, fontweight="bold")
                ax1.set_ylabel(tv, fontweight="bold")
                ax1.set_title("Curva Temporal (Média ± EP)", fontsize=9.5, fontweight="bold")
                ax1.grid(True, linestyle="--", alpha=0.4)

                if res_ts.get("treat_summary"):
                    t_nms = [t_g["treat"] for t_g in res_ts["treat_summary"]]
                    t_aacs = [t_g["mean_aacvv"] for t_g in res_ts["treat_summary"]]
                    t_sds = [t_g["sd_aacvv"] for t_g in res_ts["treat_summary"]]
                    t_lets = [t_g.get("letter_aacvv", "") for t_g in res_ts["treat_summary"]]
                    xp2 = np.arange(len(t_nms))
                    bars_t = ax2.bar(xp2, t_aacs, yerr=t_sds, capsize=4, color="#373A68", alpha=0.9)
                    ax2.set_xticks(xp2)
                    ax2.set_xticklabels(t_nms, rotation=25, fontweight="bold")
                    ax2.set_ylabel("AACVV", fontweight="bold")
                    ax2.set_title("Área Abaixo da Curva (AACVV) por Tratamento", fontsize=9.5, fontweight="bold")
                    ax2.grid(axis="y", linestyle="--", alpha=0.4)
                    ymax_a = max([m + s for m, s in zip(t_aacs, t_sds)] + [1e-4])
                    ax2.set_ylim(0, ymax_a * 1.22)
                    for b_it, mv_a, sv_a, lt_a in zip(bars_t, t_aacs, t_sds, t_lets):
                        txt_a = f"{mv_a:.2f}\n({lt_a})" if lt_a else f"{mv_a:.2f}"
                        ax2.text(b_it.get_x() + b_it.get_width() / 2.0, mv_a + sv_a + 0.02 * ymax_a, txt_a, ha="center", va="bottom", fontsize=8, fontweight="bold")
                else:
                    u_nms = [u["unit_id"] for u in res_ts["unit_metrics"][:15]]
                    u_aacs = [u["aacvv"] for u in res_ts["unit_metrics"][:15]]
                    xp2 = np.arange(len(u_nms))
                    ax2.bar(xp2, u_aacs, color="#2E4053", alpha=0.9)
                    ax2.set_xticks(xp2)
                    ax2.set_xticklabels(u_nms, rotation=30, fontweight="bold")
                    ax2.set_ylabel("AACVV", fontweight="bold")
                    ax2.set_title("Área Abaixo da Curva (AACVV) por Unidade/Talhão", fontsize=9.5, fontweight="bold")
                    ax2.grid(axis="y", linestyle="--", alpha=0.4)

                plt.tight_layout()
                c_path = os.path.join(rel_dir, f"Grafico_Serie_Temporal_{safe_tv}_{span_tag}.png")
                fig.savefig(c_path, dpi=300)
                plt.close(fig)
                chart_paths.append(c_path)

        if evo_rows:
            sheets_out.append(("Evolucao_Por_Data", evo_headers, evo_rows))
        if step_rows:
            sheets_out.append(("Comparacoes_Entre_Datas", step_headers, step_rows))
        if unit_rows:
            sheets_out.append(("Metricas_Longitudinais_AACVV", unit_headers, unit_rows))

        if exp_r:
            r_csv_name = f"Dados_R_Serie_Temporal_{idx_label}_{span_tag}.csv"
            r_csv = os.path.join(rel_dir, r_csv_name)
            r_scr = os.path.join(rel_dir, f"Analise_R_Serie_Temporal_{idx_label}_{span_tag}.R")
            write_safe_r_csv(r_csv, unit_headers, unit_rows, exclude_cols=())
            r_lines = [
                "# GEMAP SR1 v0.23.0 - Série Temporal",
                f'setwd("{r_escape_string(rel_dir)}")',
                f'ts_df <- read.csv("{r_escape_string(r_csv_name)}", sep=";", dec=".", stringsAsFactors=TRUE, check.names=FALSE)',
                "summary(ts_df)",
            ]
            with open(r_scr, "w", encoding="utf-8") as fr:
                fr.write("\n".join(r_lines) + "\n")

        write_multi_sheet_xlsx(out_xlsx, sheets_out)
        self._last_results = results_obj
        self._last_charts = chart_paths
        self._last_out_dir = rel_dir
        self._last_out_xlsx = out_xlsx

        return {self.OUTPUT_FOLDER: rel_dir, self.OUTPUT_XLSX: out_xlsx}

    def postProcessAlgorithm(self, context, feedback):
        if self._show_report and self._last_results:
            try:
                from ..gui.field_report_dialog import RelatorioTalhoesDialog
                dlg = RelatorioTalhoesDialog(
                    2,
                    self._last_results,
                    self._last_charts,
                    self._last_out_dir,
                    self._last_out_xlsx,
                    os.path.dirname(os.path.dirname(__file__)),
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
