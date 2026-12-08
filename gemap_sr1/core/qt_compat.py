# -*- coding: utf-8 -*-
"""Camada de compatibilidade para QGIS 3.34 LTR+ e QGIS 4.x (PyQt5 / PyQt6)."""
import json
import os
import shutil
import tempfile

try:
    from qgis.PyQt.QtCore import Qt, QMetaType, QSettings
    HAS_QGIS_QT = True
except ImportError:
    Qt = None
    QMetaType = None
    QSettings = None
    HAS_QGIS_QT = False

try:
    from qgis.PyQt.QtCore import QVariant
except ImportError:
    QVariant = None

try:
    from qgis.PyQt.QtGui import QPalette, QPageSize, QPageLayout
except ImportError:
    QPalette = None
    QPageSize = None
    QPageLayout = None

try:
    from qgis.PyQt.QtWidgets import QFrame
except ImportError:
    QFrame = None

try:
    from qgis.PyQt.QtPrintSupport import QPrinter
except ImportError:
    QPrinter = None

try:
    from qgis.core import (
        Qgis,
        QgsCoordinateTransformContext,
        QgsField,
        QgsFields,
        QgsMapLayerProxyModel,
        QgsMemoryProviderUtils,
        QgsPalLayerSettings,
        QgsProcessing,
        QgsProcessingParameterNumber,
        QgsColorRampShader,
        QgsProject,
        QgsVectorFileWriter,
    )
    HAS_QGIS_CORE = True
except ImportError:
    Qgis = None
    QgsMapLayerProxyModel = None
    QgsMemoryProviderUtils = None
    QgsPalLayerSettings = None
    QgsProject = None
    HAS_QGIS_CORE = False

try:
    from qgis.core import QgsWkbTypes
except ImportError:
    QgsWkbTypes = None


def exec_dialog(dlg):
    """Executa QDialog de forma compatível entre PyQt5 e PyQt6."""
    fn = getattr(dlg, "exec", None) or getattr(dlg, "exec_", None)
    return fn() if fn is not None else 0


def print_document(doc, printer):
    """Imprime QTextDocument em QPrinter (PyQt6 usa .print, PyQt5 usa .print_)."""
    fn = getattr(doc, "print", None) or getattr(doc, "print_", None)
    if fn is None:
        raise RuntimeError("Método print/print_ indisponível em QTextDocument.")
    fn(printer)


def mouse_event_pos(event):
    """Obtém QPoint de QMouseEvent sem usar APIs removidas no Qt6."""
    if hasattr(event, "position"):
        return event.position().toPoint()
    return event.pos()


def _resolve_enum_chain(*candidates):
    for obj, attr_path in candidates:
        if obj is None:
            continue
        cur = obj
        ok = True
        for part in attr_path.split("."):
            cur = getattr(cur, part, None)
            if cur is None:
                ok = False
                break
        if ok and cur is not None:
            return cur
    return None


DOCK_AREA_RIGHT = _resolve_enum_chain(
    (Qt, "DockWidgetArea.RightDockWidgetArea"),
    (Qt, "RightDockWidgetArea"),
)
DOCK_AREA_LEFT = _resolve_enum_chain(
    (Qt, "DockWidgetArea.LeftDockWidgetArea"),
    (Qt, "LeftDockWidgetArea"),
)
ALIGN_CENTER = _resolve_enum_chain(
    (Qt, "AlignmentFlag.AlignCenter"),
    (Qt, "AlignCenter"),
)
ALIGN_LEFT = _resolve_enum_chain(
    (Qt, "AlignmentFlag.AlignLeft"),
    (Qt, "AlignLeft"),
)
ALIGN_RIGHT = _resolve_enum_chain(
    (Qt, "AlignmentFlag.AlignRight"),
    (Qt, "AlignRight"),
)
ALIGN_VCENTER = _resolve_enum_chain(
    (Qt, "AlignmentFlag.AlignVCenter"),
    (Qt, "AlignVCenter"),
)
FRAME_STYLED_PANEL = _resolve_enum_chain(
    (QFrame, "Shape.StyledPanel"),
    (QFrame, "StyledPanel"),
)
FRAME_NO_FRAME = _resolve_enum_chain(
    (QFrame, "Shape.NoFrame"),
    (QFrame, "NoFrame"),
)
PALETTE_WINDOW = _resolve_enum_chain(
    (QPalette, "ColorRole.Window"),
    (QPalette, "Window"),
)
PALETTE_BASE = _resolve_enum_chain(
    (QPalette, "ColorRole.Base"),
    (QPalette, "Base"),
)
PRINTER_HIGH_RES = _resolve_enum_chain(
    (QPrinter, "PrinterMode.HighResolution"),
    (QPrinter, "HighResolution"),
)
PRINTER_PDF_FORMAT = _resolve_enum_chain(
    (QPrinter, "OutputFormat.PdfFormat"),
    (QPrinter, "PdfFormat"),
)
PAGE_SIZE_A4 = _resolve_enum_chain(
    (QPageSize, "PageSizeId.A4"),
    (QPageSize, "A4"),
)
PAGE_PORTRAIT = _resolve_enum_chain(
    (QPageLayout, "Orientation.Portrait"),
    (QPageLayout, "Portrait"),
)
PAGE_LANDSCAPE = _resolve_enum_chain(
    (QPageLayout, "Orientation.Landscape"),
    (QPageLayout, "Landscape"),
)
PAGE_UNIT_MM = _resolve_enum_chain(
    (QPageLayout, "Unit.Millimeter"),
    (QPageLayout, "Millimeter"),
)

if HAS_QGIS_CORE:
    WKB_POLYGON = _resolve_enum_chain(
        (Qgis, "WkbType.Polygon"),
        (QgsWkbTypes, "Polygon"),
    )
    GEOM_POLYGON = _resolve_enum_chain(
        (Qgis, "GeometryType.Polygon"),
        (QgsWkbTypes, "PolygonGeometry"),
    )
    LAYER_FILTER_RASTER = _resolve_enum_chain(
        (Qgis, "LayerFilter.RasterLayer"),
        (QgsMapLayerProxyModel, "Filter.RasterLayer"),
        (QgsMapLayerProxyModel, "RasterLayer"),
    )
    LAYER_FILTER_POLYGON = _resolve_enum_chain(
        (Qgis, "LayerFilter.PolygonLayer"),
        (QgsMapLayerProxyModel, "Filter.PolygonLayer"),
        (QgsMapLayerProxyModel, "PolygonLayer"),
    )
    LAYER_FILTER_VECTOR = _resolve_enum_chain(
        (Qgis, "LayerFilter.VectorLayer"),
        (QgsMapLayerProxyModel, "Filter.VectorLayer"),
        (QgsMapLayerProxyModel, "VectorLayer"),
    )
    PROC_SOURCE_POLYGON = _resolve_enum_chain(
        (Qgis, "ProcessingSourceType.VectorPolygon"),
        (QgsProcessing, "SourceType.TypeVectorPolygon"),
        (QgsProcessing, "TypeVectorPolygon"),
    )
    PROC_SOURCE_ANY_VECTOR = _resolve_enum_chain(
        (Qgis, "ProcessingSourceType.VectorAnyGeometry"),
        (QgsProcessing, "SourceType.TypeVectorAnyGeometry"),
        (QgsProcessing, "TypeVectorAnyGeometry"),
    )
    PROC_SOURCE_RASTER = _resolve_enum_chain(
        (Qgis, "ProcessingSourceType.Raster"),
        (QgsProcessing, "SourceType.TypeRaster"),
        (QgsProcessing, "TypeRaster"),
    )
    PARAM_NUM_INT = _resolve_enum_chain(
        (QgsProcessingParameterNumber, "Type.Integer"),
        (QgsProcessingParameterNumber, "Integer"),
    )
    PARAM_NUM_DOUBLE = _resolve_enum_chain(
        (QgsProcessingParameterNumber, "Type.Double"),
        (QgsProcessingParameterNumber, "Double"),
    )
    LABEL_MULTILINE_LEFT = _resolve_enum_chain(
        (Qgis, "LabelMultiLineAlignment.Left"),
        (QgsPalLayerSettings, "MultiLineAlign.MultiLeft"),
        (QgsPalLayerSettings, "MultiLeft"),
    )
else:
    WKB_POLYGON = None
    GEOM_POLYGON = None
    LAYER_FILTER_RASTER = None
    LAYER_FILTER_POLYGON = None
    LAYER_FILTER_VECTOR = None
    PROC_SOURCE_POLYGON = None
    PROC_SOURCE_ANY_VECTOR = None
    PROC_SOURCE_RASTER = None
    PARAM_NUM_INT = None
    PARAM_NUM_DOUBLE = None
    LABEL_MULTILINE_LEFT = None


def make_qgs_field(name, kind="double", length=0):
    """Cria QgsField priorizando QMetaType.Type (padrão QGIS 3.38+ e QGIS 4.x / Qt6)."""
    kind_norm = str(kind).lower()
    meta_map = {}
    if QMetaType is not None and hasattr(QMetaType, "Type"):
        meta_map = {
            "int": getattr(QMetaType.Type, "Int", None),
            "double": getattr(QMetaType.Type, "Double", None),
            "string": getattr(QMetaType.Type, "QString", None),
        }
    mtype = meta_map.get(kind_norm)
    if mtype is not None:
        try:
            if length > 0:
                return QgsField(name, mtype, len=length)
            return QgsField(name, mtype)
        except TypeError:
            pass

    var_map = {
        "int": getattr(QVariant, "Int", 2),
        "double": getattr(QVariant, "Double", 6),
        "string": getattr(QVariant, "String", 10),
    }
    vtype = var_map.get(kind_norm, getattr(QVariant, "String", 10))
    if length > 0:
        return QgsField(name, vtype, len=length)
    return QgsField(name, vtype)


def create_memory_layer_preserve_crs(name, crs, fields=None, wkb_type=None):
    """Cria camada em memória via QgsMemoryProviderUtils preservando até CRS WKT sem EPSG."""
    flds = fields if fields is not None else QgsFields()
    wkb = wkb_type if wkb_type is not None else WKB_POLYGON
    if QgsMemoryProviderUtils is not None:
        return QgsMemoryProviderUtils.createMemoryLayer(str(name), flds, wkb, crs)
    from qgis.core import QgsVectorLayer
    auth = crs.authid() if (crs and crs.isValid() and crs.authid()) else "EPSG:4326"
    vl = QgsVectorLayer(f"Polygon?crs={auth}", str(name), "memory")
    if crs and crs.isValid():
        vl.setCrs(crs)
    if flds.count() > 0:
        vl.dataProvider().addAttributes(list(flds))
        vl.updateFields()
    return vl


def save_project_setting(key, value, scope="gemap_sr1"):
    """Persiste configuração no projeto QGIS atual (.qgz) com fallback em QSettings."""
    is_complex = isinstance(value, (dict, list, tuple, bool))
    serialized = json.dumps(value, ensure_ascii=False) if is_complex else str(value if value is not None else "")
    tag_key = f"__json__{key}" if is_complex else str(key)
    try:
        if QgsProject is not None and QgsProject.instance() is not None:
            QgsProject.instance().writeEntry(str(scope), tag_key, serialized)
    except Exception:
        pass
    try:
        if QSettings is not None:
            QSettings("GEMAP_Unioeste", "GEMAP_SR1").setValue(f"{scope}/{tag_key}", serialized)
    except Exception:
        pass


def load_project_setting(key, default="", scope="gemap_sr1"):
    """Lê configuração persistida no projeto QGIS (.qgz), recorrendo a QSettings se vazia."""
    is_complex = isinstance(default, (dict, list, tuple, bool))
    tag_key = f"__json__{key}" if is_complex else str(key)
    raw = None
    try:
        if QgsProject is not None and QgsProject.instance() is not None:
            val, ok = QgsProject.instance().readEntry(str(scope), tag_key, "")
            if ok and val != "":
                raw = val
    except Exception:
        pass

    if raw is None:
        try:
            if QSettings is not None:
                sv = QSettings("GEMAP_Unioeste", "GEMAP_SR1").value(f"{scope}/{tag_key}", None)
                if sv not in (None, ""):
                    raw = str(sv)
        except Exception:
            pass

    if raw is None:
        return default
    if is_complex:
        try:
            return json.loads(raw)
        except Exception:
            return default
    if isinstance(default, int):
        try:
            return int(float(raw))
        except Exception:
            return default
    if isinstance(default, float):
        try:
            return float(raw)
        except Exception:
            return default
    return raw


def set_interpolated_color_ramp(rmp):
    """Configura interpolação linear em QgsColorRampShader para QGIS 3.34+ e 4.x."""
    for cand in (
        _resolve_enum_chain((Qgis, "ShaderInterpolationMethod.Linear")),
        _resolve_enum_chain((QgsColorRampShader, "Type.Interpolated")),
        _resolve_enum_chain((QgsColorRampShader, "Interpolated")),
    ):
        if cand is not None:
            try:
                rmp.setColorRampType(cand)
                return
            except TypeError:
                continue


def create_vector_writer(
    out_path,
    fields,
    wkb_type,
    crs,
    transform_context=None,
    layer_name=None,
    overwrite_file=True,
):
    """Cria QgsVectorFileWriter via API moderna .create() compatível com QGIS 3.34+ e 4.x.
    Suporta gravação de múltiplas camadas (tabelas) dentro do mesmo GeoPackage (Opção B)."""
    opts = QgsVectorFileWriter.SaveVectorOptions()
    is_shp = str(out_path).lower().endswith(".shp")
    opts.driverName = "ESRI Shapefile" if is_shp else "GPKG"
    opts.fileEncoding = "UTF-8"
    opts.layerOptions = ["SPATIAL_INDEX=YES"]

    if not is_shp and layer_name:
        opts.layerName = str(layer_name)
        if not overwrite_file and os.path.exists(out_path):
            act = _resolve_enum_chain(
                (QgsVectorFileWriter, "ActionOnExistingFile.CreateOrOverwriteLayer"),
                (QgsVectorFileWriter, "CreateOrOverwriteLayer"),
            )
            if act is not None:
                opts.actionOnExistingFile = act
        else:
            act = _resolve_enum_chain(
                (QgsVectorFileWriter, "ActionOnExistingFile.CreateOrOverwriteFile"),
                (QgsVectorFileWriter, "CreateOrOverwriteFile"),
            )
            if act is not None:
                opts.actionOnExistingFile = act

    tctx = transform_context if transform_context is not None else QgsCoordinateTransformContext()
    return QgsVectorFileWriter.create(out_path, fields, wkb_type, crs, tctx, opts)


def make_temp_workspace(prefix="gemap_sr1_"):
    """Cria pasta temporária isolada no diretório temporário do sistema operacional."""
    return tempfile.mkdtemp(prefix=prefix)


def cleanup_temp_workspace(temp_dir):
    """Remove pasta temporária de forma segura sem propagar exceções de bloqueio."""
    if temp_dir:
        shutil.rmtree(temp_dir, ignore_errors=True)
