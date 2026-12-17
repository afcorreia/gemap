# -*- coding: utf-8 -*-
"""Organização de saídas em subpastas (Rasters / Vetores / Relatorios),
GeoPackage vetorial único por execução (Opção B) com prevenção de bloqueio SQLite
e criação segura de grupos na árvore de camadas do QGIS (exclusivamente na Main Thread)."""
import os
import re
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
        vec_grp = main_grp.addGroup("Vetores (Talhões / Parcelas)")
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


def _find_or_create_group(parent_node, group_name, insert_at_top=False):
    target_name = str(group_name or "GEMAP SR1").strip() or "GEMAP SR1"
    for child in parent_node.children():
        is_grp = (
            (QgsLayerTreeGroup is not None and isinstance(child, QgsLayerTreeGroup))
            or (hasattr(child, "addGroup") and hasattr(child, "name"))
        )
        if is_grp and child.name() == target_name:
            return child
    if insert_at_top and hasattr(parent_node, "insertGroup"):
        return parent_node.insertGroup(0, target_name)
    return parent_node.addGroup(target_name)


def load_or_update_raster_in_group(
    raster_path,
    layer_name,
    group_name,
    subgroup_name="Mapas Raster",
    qml_path="",
    project=None,
    vmin=None,
    vmax=None,
    invert=False,
    visible=True,
):
    """Carrega ou atualiza uma camada raster analítica/ML (Delta_*, Zonas_ML_*, Manchas_*)
    em um grupo dedicado no QGIS sem duplicar camadas com o mesmo caminho em disco.
    DEVE ser chamado exclusivamente na thread principal (postProcessAlgorithm)."""
    if not HAS_QGIS_GROUP or not raster_path:
        return None
    rpath = str(raster_path).strip()
    if not rpath or not os.path.isfile(rpath):
        return None

    proj = project if project is not None else (QgsProject.instance() if QgsProject is not None else None)
    if proj is None:
        return None

    from .raster_ops import apply_raster_qml_style

    disp_name = str(layer_name or "").strip() or os.path.splitext(os.path.basename(rpath))[0]
    norm_target = os.path.normcase(os.path.abspath(rpath))

    def _apply_style(rlyr):
        q_eff = str(qml_path or "").strip()
        if q_eff and os.path.isfile(q_eff):
            try:
                rlyr.loadNamedStyle(q_eff)
                return
            except Exception:
                pass
        if vmin is not None and vmax is not None:
            apply_raster_qml_style(rlyr, vmin, vmax, invert=bool(invert), trigger_repaint=False)
            if q_eff:
                try:
                    rlyr.saveNamedStyle(q_eff)
                except Exception:
                    pass
            return
        sidecar = os.path.splitext(rpath)[0] + ".qml"
        if os.path.isfile(sidecar):
            try:
                rlyr.loadNamedStyle(sidecar)
            except Exception:
                pass

    # Reutiliza camada raster já aberta com o mesmo caminho em disco (evita duplicação)
    for lyr in proj.mapLayers().values():
        if QgsRasterLayer is not None and isinstance(lyr, QgsRasterLayer) and lyr.isValid():
            try:
                dp = lyr.dataProvider()
                src = str(dp.dataSourceUri() or "").split("|")[0].strip() if dp is not None else ""
                if src and os.path.normcase(os.path.abspath(src)) == norm_target:
                    lyr.setName(disp_name)
                    try:
                        if dp is not None and hasattr(dp, "reloadData"):
                            dp.reloadData()
                        lyr.reload()
                    except Exception:
                        pass
                    _apply_style(lyr)
                    lyr.triggerRepaint()
                    root = proj.layerTreeRoot()
                    node = root.findLayer(lyr.id()) if root is not None else None
                    if node is not None:
                        node.setItemVisibilityChecked(bool(visible))
                    return lyr
            except Exception:
                continue

    rlyr = QgsRasterLayer(rpath, disp_name)
    if not rlyr.isValid():
        return None
    _apply_style(rlyr)

    root = proj.layerTreeRoot()
    main_grp = _find_or_create_group(root, group_name or "GEMAP SR1", insert_at_top=True)
    target_grp = (
        _find_or_create_group(main_grp, subgroup_name, insert_at_top=False)
        if str(subgroup_name or "").strip()
        else main_grp
    )

    proj.addMapLayer(rlyr, False)
    node = target_grp.addLayer(rlyr)
    if node is not None:
        node.setItemVisibilityChecked(bool(visible))
        try:
            node.setExpanded(False)
        except Exception:
            pass
    return rlyr


def _is_yyyymmdd_8(digits):
    """Retorna True apenas se string de 8 dígitos for YYYYMMDD válido (evita confundir DDMMAAAA com dia 19-31)."""
    if len(digits) != 8 or not digits.isdigit():
        return False
    y, m, d = int(digits[:4]), int(digits[4:6]), int(digits[6:8])
    return 1900 <= y <= 2199 and 1 <= m <= 12 and 1 <= d <= 31


def _normalize_date_code_6(raw):
    """Normaliza data (DDMMAA, DD/MM/AAAA, DDMMAAAA ou YYYY-MM-DD) para código DDMMAA de 6 dígitos."""
    s = "".join(ch for ch in str(raw or "") if ch.isdigit())
    if len(s) == 6:
        return s
    if len(s) == 8:
        if _is_yyyymmdd_8(s):
            return s[6:8] + s[4:6] + s[2:4]
        return s[:4] + s[6:8]
    return ""


def _format_date_label_ddmmaaaa(dt_raw):
    """Formata data DDMMAA/DDMMAAAA para DD/MM/AAAA com fallback defensivo."""
    try:
        from .raster_ops import format_date_display_pt
        return format_date_display_pt(dt_raw)
    except Exception:
        s = "".join(ch for ch in str(dt_raw or "") if ch.isdigit())
        if len(s) == 6:
            return f"{s[0:2]}/{s[2:4]}/20{s[4:6]}"
        if len(s) == 8:
            if _is_yyyymmdd_8(s):
                return f"{s[6:8]}/{s[4:6]}/{s[0:4]}"
            return f"{s[0:2]}/{s[2:4]}/{s[4:8]}"
        return str(dt_raw or "")


def _strip_revision_suffix(stem_str):
    return re.sub(r"_r\d+$", "", str(stem_str or "").strip(), flags=re.IGNORECASE)


def detect_layer_indices_and_date(vlayer, fallback_date=""):
    """Detecta os índices presentes numa camada vetorial do complemento e sua data DDMMAA.
    Regra anti-contaminação: se o nome da camada identifica explicitamente um índice que existe
    nos campos (ex.: NDVI_200126 com NDVI_Med), retorna apenas esse índice primário mesmo se
    houver colunas de outros índices herdadas de uma camada anterior."""
    from .raster_ops import parse_layer_index_and_date

    if vlayer is None or not hasattr(vlayer, "isValid") or not vlayer.isValid():
        return [], "", False
    lname = str(vlayer.name() or "").strip()
    if lname.lower().startswith("focos_daninhas"):
        return [], "", False

    # Verifica se há data explícita DDMMAA no nome ou na URI do arquivo (tolerando sufixo _r2, _r3...)
    raw_uri = ""
    try:
        dp = vlayer.dataProvider()
        raw_uri = str(dp.dataSourceUri() or "") if dp is not None else ""
    except Exception:
        raw_uri = ""
    src_base = os.path.basename(raw_uri.split("|")[0]) if raw_uri else ""
    has_exp_dt = bool(
        re.search(r"_\d{6}(?:_r\d+)?(?:\.[A-Za-z0-9]+)?$", lname, flags=re.IGNORECASE)
        or re.search(r"_\d{6}(?:_r\d+)?(?:\.[A-Za-z0-9]+)?$", src_base, flags=re.IGNORECASE)
    )
    lname_clean = _strip_revision_suffix(os.path.splitext(lname)[0])
    src_stem_clean = _strip_revision_suffix(os.path.splitext(src_base)[0]) if src_base else ""

    fb_dt = fallback_date
    if not fb_dt and src_stem_clean:
        _, dt_from_uri = parse_layer_index_and_date(src_stem_clean, "")
        if re.search(r"_\d{6}$", src_stem_clean):
            fb_dt = dt_from_uri

    parsed_idx, parsed_dt = parse_layer_index_and_date(lname_clean, fb_dt)
    fnames = [f.name() for f in vlayer.fields()]
    fset = set(fnames)

    field_indices = []
    seen = set()
    for fn in fnames:
        if fn.endswith("_Med") and len(fn) > 4:
            base = fn[:-4].strip()
            canon = "TEMPC" if base.upper() in ("TEMP_C", "TEMP_CELSIUS", "TEMPC") else base.upper()
            if canon not in seen:
                seen.add(canon)
                field_indices.append(canon)
    if ("Dan_Pct" in fset or "Dan_Cont" in fset) and "DANINHAS" not in seen:
        seen.add("DANINHAS")
        field_indices.append("DANINHAS")

    if not field_indices:
        return [], parsed_dt, has_exp_dt

    p_canon = "TEMPC" if parsed_idx in ("TEMP_C", "TEMP_CELSIUS", "TEMPC") else parsed_idx
    if p_canon in seen:
        return [p_canon], parsed_dt, has_exp_dt
    return field_indices, parsed_dt, has_exp_dt


_EXCLUDED_DERIVED_RASTER_PREFIXES = (
    "DELTA_",
    "DIF_TEMPORAL_",
    "MANCHAS_",
    "ZONAS_ML_",
)


def _expand_index_aliases(idx_aliases):
    if isinstance(idx_aliases, str):
        raw_set = {idx_aliases.strip().upper()} if idx_aliases.strip() else set()
    else:
        raw_set = {str(a).strip().upper() for a in (idx_aliases or ()) if str(a).strip()}
    if raw_set & {"TEMPC", "TEMP_C", "TEMP_CELSIUS"}:
        raw_set.update({"TEMPC", "TEMP_C", "TEMP_CELSIUS"})
    return raw_set


def score_raster_name_match(nm_raw, idx_aliases, dt_s=""):
    """Pontua compatibilidade de nome de raster com um índice/data usando fronteiras exatas de token.
    Evita colisões de substring (NDVI vs GNDVI, EXG vs EXGR, SAVI vs OSAVI/MSAVI) e exclui
    camadas derivadas (Delta_*, Dif_Temporal_*, Manchas_*, Zonas_ML_*).

    Retorna:
      3 = correspondência exata `<INDICE>_<DATA>` (tolerando sufixo `_rN`);
      2 = índice como token exato + data presente no nome;
      1 = índice como token exato sem restrição de data (`dt_s` vazio);
      0 = incompatível ou raster derivado excluído.
    """
    stem = os.path.splitext(os.path.basename(str(nm_raw or "")))[0].strip()
    nm_u = _strip_revision_suffix(stem).upper()
    if not nm_u or nm_u.startswith(_EXCLUDED_DERIVED_RASTER_PREFIXES):
        return 0

    aliases = _expand_index_aliases(idx_aliases)
    if not aliases:
        return 0

    has_idx = any(
        nm_u == al or nm_u.startswith(f"{al}_") or f"_{al}_" in nm_u or nm_u.endswith(f"_{al}")
        for al in aliases
    )
    if not has_idx:
        return 0

    dt_clean = _normalize_date_code_6(dt_s)

    if dt_clean:
        if any(nm_u == f"{al}_{dt_clean}" for al in aliases):
            return 3
        dt_ddmmyyyy = f"{dt_clean[:4]}20{dt_clean[4:6]}"
        dt_yyyymmdd = f"20{dt_clean[4:6]}{dt_clean[2:4]}{dt_clean[:2]}"
        if any(tok in nm_u for tok in (dt_clean, dt_ddmmyyyy, dt_yyyymmdd)):
            return 2
        return 0
    return 1


def find_paired_index_raster_path(vlayer, index_name, date_code="", project=None, raster_layers_snapshot=None):
    """Localiza o caminho em disco do raster analítico (.tif) pareado a uma camada vetorial datada.
    Procura primeiro entre rasters abertos no projeto e depois em ../Rasters/ e na mesma pasta."""
    idx_aliases = _expand_index_aliases(index_name)
    dt_s = _normalize_date_code_6(date_code)

    best_score = 0
    best_path = ""

    # 1. Rasters abertos no projeto (ou snapshot seguro da Main Thread)
    ras_entries = []
    if raster_layers_snapshot is not None:
        ras_entries = list(raster_layers_snapshot)
    elif HAS_QGIS_GROUP:
        proj = project if project is not None else (QgsProject.instance() if QgsProject is not None else None)
        if proj is not None:
            for lyr in proj.mapLayers().values():
                if QgsRasterLayer is not None and isinstance(lyr, QgsRasterLayer) and lyr.isValid():
                    try:
                        rp = str(lyr.dataProvider().dataSourceUri() or "").split("|")[0].strip()
                        ras_entries.append((lyr.name(), rp))
                    except Exception:
                        pass

    for r_nm, r_path in ras_entries:
        if not r_path or not os.path.isfile(r_path):
            continue
        sc = max(
            score_raster_name_match(r_nm, idx_aliases, dt_s),
            score_raster_name_match(r_path, idx_aliases, dt_s),
        )
        if sc > best_score:
            best_score = sc
            best_path = r_path
            if sc >= 3:
                return best_path

    # 2. Busca na pasta irmã ../Rasters/ e na pasta do arquivo vetorial em disco
    vec_file = ""
    if vlayer is not None and hasattr(vlayer, "dataProvider") and vlayer.dataProvider() is not None:
        try:
            vec_file = str(vlayer.dataProvider().dataSourceUri() or "").split("|")[0].strip()
        except Exception:
            vec_file = ""

    if vec_file and os.path.isfile(vec_file):
        vdir = os.path.dirname(os.path.abspath(vec_file))
        scan_dirs = [os.path.join(os.path.dirname(vdir), "Rasters"), os.path.join(vdir, "Rasters"), vdir]
        seen_d = set()
        for sd in scan_dirs:
            nsd = os.path.normcase(os.path.abspath(sd))
            if nsd in seen_d or not os.path.isdir(sd):
                continue
            seen_d.add(nsd)
            for fn in sorted(os.listdir(sd)):
                if not fn.lower().endswith((".tif", ".tiff")):
                    continue
                fp = os.path.join(sd, fn)
                sc = score_raster_name_match(fn, idx_aliases, dt_s)
                if sc > best_score:
                    best_score = sc
                    best_path = fp
                    if sc >= 3:
                        return best_path

    return best_path


def list_project_time_series_candidates(project=None, extra_uris=None):
    """Lista camadas vetoriais candidatas a Séries Temporais (do projeto QGIS + caminhos externos)."""
    if not HAS_QGIS_GROUP:
        return []
    proj = project if project is not None else (QgsProject.instance() if QgsProject is not None else None)
    ras_snap = []
    vec_items = []
    seen_keys = set()

    if proj is not None:
        for lyr in proj.mapLayers().values():
            if QgsRasterLayer is not None and isinstance(lyr, QgsRasterLayer) and lyr.isValid():
                try:
                    rp = str(lyr.dataProvider().dataSourceUri() or "").split("|")[0].strip()
                    ras_snap.append((lyr.name(), rp))
                except Exception:
                    pass
        for lyr in proj.mapLayers().values():
            if QgsVectorLayer is not None and isinstance(lyr, QgsVectorLayer) and lyr.isValid():
                vec_items.append((lyr.id(), lyr, False))
                seen_keys.add(lyr.id())

    for raw_u in (extra_uris or []):
        tok = str(raw_u or "").strip()
        if not tok:
            continue
        if "|layername=" in tok:
            sub_nm = tok.split("|layername=", 1)[1].split("|")[0].strip() or os.path.splitext(os.path.basename(tok.split("|")[0]))[0]
            pairs = [(tok, sub_nm)]
        elif os.path.isfile(tok):
            pairs = iter_vector_sublayers_from_path(tok)
        else:
            pairs = []
        for sub_uri, sub_nm in pairs:
            if sub_uri in seen_keys or sub_nm.lower().startswith("focos_daninhas"):
                continue
            vl = QgsVectorLayer(sub_uri, sub_nm, "ogr")
            if vl.isValid():
                seen_keys.add(sub_uri)
                vec_items.append((sub_uri, vl, True))

    candidates = []
    for src_tok, vl, from_disk in vec_items:
        idxs, dt_c, has_exp_dt = detect_layer_indices_and_date(vl)
        if not idxs:
            continue
        flds = [f.name() for f in vl.fields()]
        num_flds = [f.name() for f in vl.fields() if f.isNumeric()]
        dt_lbl = _format_date_label_ddmmaaaa(dt_c)
        ras_map = {
            ix: find_paired_index_raster_path(vl, ix, dt_c, project=proj, raster_layers_snapshot=ras_snap)
            for ix in idxs
        }
        candidates.append({
            "source_token": src_tok,
            "layer": vl,
            "name": vl.name(),
            "indices": idxs,
            "primary_index": idxs[0],
            "date_code": dt_c,
            "date_label": dt_lbl,
            "has_explicit_date": has_exp_dt,
            "feature_count": int(vl.featureCount()),
            "fields": flds,
            "numeric_fields": num_flds,
            "raster_by_index": ras_map,
            "from_disk": from_disk,
        })

    candidates.sort(key=lambda c: ((c["date_code"][4:6] + c["date_code"][2:4] + c["date_code"][0:2]) if len(c["date_code"]) == 6 else c["date_code"], c["name"].lower()))
    return candidates
