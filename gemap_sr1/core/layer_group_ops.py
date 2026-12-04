# -*- coding: utf-8 -*-
"""Organização de saídas em subpastas (Rasters / Vetores / Relatorios),
GeoPackage vetorial único por execução (Opção B) com prevenção de bloqueio SQLite
e criação segura de grupos na árvore de camadas do QGIS (exclusivamente na Main Thread)."""
import os
from osgeo import ogr

try:
    from qgis.core import (
        QgsFillSymbol,
        QgsLayerTreeGroup,
        QgsProject,
        QgsRasterLayer,
        QgsSingleSymbolRenderer,
        QgsVectorLayer,
    )
    HAS_QGIS_GROUP = True
except ImportError:
    QgsLayerTreeGroup = None
    QgsProject = None
    QgsRasterLayer = None
    QgsVectorLayer = None
    HAS_QGIS_GROUP = False


def prepare_execution_subdirs(base_out_dir):
    """Cria subpastas padronizadas Rasters/, Vetores/ e Relatorios/ dentro da pasta de saída."""
    base = os.path.abspath(str(base_out_dir))
    os.makedirs(base, exist_ok=True)
    rasters_dir = os.path.join(base, "Rasters")
    vetores_dir = os.path.join(base, "Vetores")
    relatorios_dir = os.path.join(base, "Relatorios")
    os.makedirs(rasters_dir, exist_ok=True)
    os.makedirs(vetores_dir, exist_ok=True)
    os.makedirs(relatorios_dir, exist_ok=True)
    return rasters_dir, vetores_dir, relatorios_dir


def prepare_reports_dir(base_out_dir):
    """Retorna subpasta Relatorios/ evitando aninhamento duplicado Relatorios/Relatorios."""
    base = os.path.abspath(str(base_out_dir))
    if os.path.basename(os.path.normpath(base)).lower() == "relatorios":
        os.makedirs(base, exist_ok=True)
        return base
    rel_dir = os.path.join(base, "Relatorios")
    os.makedirs(rel_dir, exist_ok=True)
    return rel_dir


def _collect_open_layer_paths(project):
    open_paths = set()
    if project is None:
        return open_paths
    try:
        for lyr in project.mapLayers().values():
            try:
                dp = lyr.dataProvider()
                if dp is None:
                    continue
                raw_uri = dp.dataSourceUri()
                if raw_uri:
                    fpath = str(raw_uri).split("|")[0].strip()
                    if fpath:
                        open_paths.add(os.path.normcase(os.path.abspath(fpath)))
            except Exception:
                continue
    except Exception:
        pass
    return open_paths


def resolve_unlocked_gpkg_path(vetores_dir, base_filename, project=None, extra_locked_paths=None):
    """Resolve caminho de GeoPackage na subpasta Vetores/ evitando sobrescrever arquivo
    atualmente aberto em camadas do QGIS (evita SQLite WAL lock / PermissionError)."""
    os.makedirs(vetores_dir, exist_ok=True)
    locked = _collect_open_layer_paths(project)
    for lp in (extra_locked_paths or ()):
        if lp:
            locked.add(os.path.normcase(os.path.abspath(str(lp))))

    stem, ext = os.path.splitext(base_filename)
    if not ext:
        ext = ".gpkg"

    cand = os.path.join(vetores_dir, f"{stem}{ext}")
    rev = 2
    while True:
        norm_c = os.path.normcase(os.path.abspath(cand))
        is_locked = norm_c in locked
        if not is_locked and os.path.exists(cand):
            # Verifica também se há arquivo .gpkg-wal ativo ou bloqueio de escrita pelo SO
            wal_p = cand + "-wal"
            if os.path.exists(wal_p):
                is_locked = True
            else:
                try:
                    with open(cand, "a+b"):
                        pass
                except OSError:
                    is_locked = True
        if not is_locked:
            return cand
        cand = os.path.join(vetores_dir, f"{stem}_r{rev}{ext}")
        rev += 1


def iter_vector_sublayers_from_path(file_path):
    """Lista todas as subcamadas vetoriais de um GeoPackage (Opção B) ou retorna camada única (.shp/.geojson)."""
    if not file_path or not os.path.exists(file_path):
        return []
    low = file_path.lower()
    if low.endswith(".gpkg"):
        try:
            ods = ogr.Open(file_path)
        except Exception:
            ods = None
        if ods is None:
            return []
        out = []
        try:
            cnt = ods.GetLayerCount()
            for i in range(cnt):
                lyr = ods.GetLayerByIndex(i)
                if lyr is None:
                    continue
                nm = lyr.GetName()
                if nm:
                    out.append((f"{file_path}|layername={nm}", nm))
        finally:
            ods = None
        return out
    if low.endswith((".shp", ".geojson")):
        return [(file_path, os.path.splitext(os.path.basename(file_path))[0])]
    return []


def _unique_top_group_name(root, base_title):
    existing = set()
    for child in root.children():
        if QgsLayerTreeGroup is not None and isinstance(child, QgsLayerTreeGroup):
            existing.add(child.name())
        elif hasattr(child, "name"):
            existing.add(child.name())
    if base_title not in existing:
        return base_title
    idx = 2
    while f"{base_title} #{idx}" in existing:
        idx += 1
    return f"{base_title} #{idx}"


def load_outputs_into_qgis_group(project, group_base_title, vector_specs, raster_specs, feedback=None):
    """Carrega vetores e rasters em um grupo dedicado no topo da árvore do QGIS.
    DEVE ser chamado exclusivamente na thread principal (postProcessAlgorithm)."""
    if not HAS_QGIS_GROUP:
        return None, [], []

    proj = project if project is not None else QgsProject.instance()
    if proj is None:
        return None, [], []

    from .raster_ops import apply_raster_qml_style
    from .vector_ops import apply_plot_summary_style, configure_fast_layer_rendering

    root = proj.layerTreeRoot()
    unique_title = _unique_top_group_name(root, str(group_base_title or "GEMAP SR1"))
    main_grp = root.insertGroup(0, unique_title)

    loaded_vectors = []
    loaded_rasters = []

    if vector_specs:
        vec_grp = main_grp.addGroup("Vetores e Parcelas")
        for spec in vector_specs:
            uri = spec.get("uri")
            name = spec.get("name") or "Camada_Vetorial"
            if not uri:
                continue
            vlyr = QgsVectorLayer(uri, name, "ogr")
            if not vlyr.isValid():
                if feedback:
                    feedback.pushWarning(f"Não foi possível carregar camada vetorial '{name}' no grupo.")
                continue
            kind = spec.get("kind", "plot")
            if kind == "weed_foci":
                configure_fast_layer_rendering(vlyr)
                sym = QgsFillSymbol.createSimple({
                    "color": "176,40,75,110",
                    "outline_color": "#B0284B",
                    "outline_width": "0.5",
                    "outline_width_unit": "MM",
                })
                vlyr.setRenderer(QgsSingleSymbolRenderer(sym))
            else:
                apply_plot_summary_style(vlyr, spec.get("metric"), enable_labels=True)

            # Registra sem auto-inserir na raiz/seleção atual, adicionando apenas no subgrupo
            proj.addMapLayer(vlyr, False)
            node = vec_grp.addLayer(vlyr)
            if node is not None:
                node.setItemVisibilityChecked(bool(spec.get("visible", True)))
                try:
                    node.setExpanded(False)
                except Exception:
                    pass
            loaded_vectors.append(vlyr)

    if raster_specs:
        ras_grp = main_grp.addGroup("Mapas Raster")
        for spec in raster_specs:
            rpath = spec.get("path")
            name = spec.get("name") or "Mapa_Raster"
            if not rpath or not os.path.exists(rpath):
                continue
            rlyr = QgsRasterLayer(rpath, name)
            if not rlyr.isValid():
                if feedback:
                    feedback.pushWarning(f"Não foi possível carregar raster '{name}' no grupo.")
                continue
            apply_raster_qml_style(
                rlyr,
                spec.get("vmin", 0.0),
                spec.get("vmax", 1.0),
                invert=bool(spec.get("invert", False)),
                trigger_repaint=False,
            )
            qml_p = spec.get("qml_path")
            if qml_p:
                try:
                    rlyr.saveNamedStyle(qml_p)
                except Exception:
                    pass

            proj.addMapLayer(rlyr, False)
            node = ras_grp.addLayer(rlyr)
            if node is not None:
                node.setItemVisibilityChecked(bool(spec.get("visible", True)))
                try:
                    node.setExpanded(False)
                except Exception:
                    pass
            loaded_rasters.append(rlyr)

    return main_grp, loaded_vectors, loaded_rasters
