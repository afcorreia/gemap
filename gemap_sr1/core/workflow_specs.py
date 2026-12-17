# -*- coding: utf-8 -*-
"""Motor de regras contextuais (v0.23.0): determina quais sensores, perfis, índices
e opções de processamento são fisicamente compatíveis com a fonte de entrada selecionada."""
import re as _re
from .raster_ops import (
    ALL_INDICES_LIST,
    resolve_agronomic_profile_defaults,
    resolve_sensor_band_mapping,
)


INDEX_BAND_REQUIREMENTS = {
    "NGRDI": ("R", "G"),
    "VARI": ("R", "G", "B"),
    "GLI": ("R", "G", "B"),
    "EXG": ("R", "G", "B"),
    "EXGR": ("R", "G", "B"),
    "BI": ("R", "G", "B"),
    "OSAVI": ("R", "NIR"),
    "NDVI": ("R", "NIR"),
    "GNDVI": ("G", "NIR"),
    "NDRE": ("RE", "NIR"),
    "SAVI": ("R", "NIR"),
    "MSAVI": ("R", "NIR"),
    "CIRE": ("RE", "NIR"),
}

INDEX_LABELS_PT = {
    "EXGR": "EXGR — Excesso Verde-Vermelho (RGB)",
    "GLI": "GLI — Índice de Folha Verde (RGB)",
    "VARI": "VARI — Resistente à Atmosfera (RGB)",
    "NGRDI": "NGRDI — Diferença Verde-Vermelho (R, G)",
    "EXG": "EXG — Excesso de Verde (RGB)",
    "BI": "BI — Brilho de Solo (RGB)",
    "OSAVI": "OSAVI — Ajustado ao Solo Otimizado (NIR)",
    "NDVI": "NDVI — Vigor Vegetativo Padrão (NIR)",
    "GNDVI": "GNDVI — Clorofila / Verde-NIR (NIR)",
    "NDRE": "NDRE — Borda Vermelha / Nitrogênio (NIR+RE)",
    "SAVI": "SAVI — Ajustado ao Solo L=0,5 (NIR)",
    "MSAVI": "MSAVI — Ajustado ao Solo Modificado (NIR)",
    "CIRE": "CIRE — Índice de Clorofila RedEdge (NIR+RE)",
}

INDEX_TECHNICAL_CATALOG = {
    "NGRDI": {
        "code": "NGRDI",
        "title": "Diferença Verde-Vermelho Normalizada",
        "formula": "(G − R) / (G + R)",
        "rationale": "Contraste normalizado entre a reflectância verde foliar e a absorção no vermelho visível, sensível ao vigor inicial em sensores RGB.",
        "reference": "Tucker (1979)",
    },
    "VARI": {
        "code": "VARI",
        "title": "Índice Resistente à Atmosfera no Visível",
        "formula": "(G − R) / (G + R − B)",
        "rationale": "Estima a fração vegetativa verde no visível usando o canal azul para compensar variações de iluminação e espalhamento atmosférico.",
        "reference": "Gitelson et al. (2002)",
    },
    "GLI": {
        "code": "GLI",
        "title": "Índice de Folha Verde",
        "formula": "(2G − R − B) / (2G + R + B)",
        "rationale": "Pondera duplamente a reflectância verde frente ao vermelho e azul, diferenciando folhas verdes sadias de solo e palhada.",
        "reference": "Louhaichi et al. (2001)",
    },
    "EXG": {
        "code": "EXG",
        "title": "Excesso de Verde",
        "formula": "(2G − R − B) / (R + G + B)",
        "rationale": "Realça a dominância cromática do canal verde normalizado pela intensidade total RGB, destacando cobertura vegetal ativa.",
        "reference": "Woebbecke et al. (1995)",
    },
    "EXGR": {
        "code": "EXGR",
        "title": "Excesso Verde menos Excesso Vermelho",
        "formula": "(2G − R − B)/(R+G+B) − (1,4R − G)/(R+G+B)",
        "rationale": "Subtrai o excesso vermelho (ExR) do excesso verde (ExG), isolando o dossel fotossinteticamente ativo e penalizando solo exposto e palhada.",
        "reference": "Meyer & Neto (2008)",
    },
    "BI": {
        "code": "BI",
        "title": "Índice de Brilho Superficial",
        "formula": "√((R² + G² + B²) / 3)",
        "rationale": "Quantifica o albedo médio no visível, evidenciando exposição de solo, umidade superficial, crostas e falhas de estande.",
        "reference": "Escadafal (1989)",
    },
    "NDVI": {
        "code": "NDVI",
        "title": "Índice de Vegetação por Diferença Normalizada",
        "formula": "(NIR − R) / (NIR + R)",
        "rationale": "Explora a absorção vermelha pela clorofila e o espalhamento celular no infravermelho próximo (NIR), expressando biomassa e vigor.",
        "reference": "Rouse et al. (1974)",
    },
    "GNDVI": {
        "code": "GNDVI",
        "title": "NDVI Verde",
        "formula": "(NIR − G) / (NIR + G)",
        "rationale": "Substitui o vermelho pelo verde na razão com o NIR, reduzindo saturação em dossel fechado e elevando sensibilidade à clorofila e N.",
        "reference": "Gitelson et al. (1996)",
    },
    "OSAVI": {
        "code": "OSAVI",
        "title": "Índice Ajustado ao Solo Otimizado",
        "formula": "1,16 · (NIR − R) / (NIR + R + 0,16)",
        "rationale": "Aplica fator ótimo de correção de fundo (L = 0,16), reduzindo a influência do brilho do solo sob cobertura parcial do dossel.",
        "reference": "Rondeaux et al. (1996)",
    },
    "SAVI": {
        "code": "SAVI",
        "title": "Índice de Vegetação Ajustado ao Solo",
        "formula": "1,5 · (NIR − R) / (NIR + R + 0,5)",
        "rationale": "Minimiza interferências espectrais de solos claros ou escuros em dosséis abertos usando fator de ajuste intermediário (L = 0,5).",
        "reference": "Huete (1988)",
    },
    "MSAVI": {
        "code": "MSAVI",
        "title": "Índice Ajustado ao Solo Modificado",
        "formula": "(2·NIR + 1 − √((2·NIR + 1)² − 8·(NIR − R))) / 2",
        "rationale": "Calcula dinamicamente o fator indutivo de ajuste do solo pixel a pixel, otimizando a sensibilidade da emergência ao fechamento.",
        "reference": "Qi et al. (1994)",
    },
    "NDRE": {
        "code": "NDRE",
        "title": "Diferença Normalizada Borda Vermelha",
        "formula": "(NIR − RE) / (NIR + RE)",
        "rationale": "Utiliza a borda vermelha (Red-Edge), de maior penetração foliar sem saturação precoce, diagnosticando vigor tardio e status de N.",
        "reference": "Barnes et al. (2000)",
    },
    "CIRE": {
        "code": "CIRE",
        "title": "Índice de Clorofila Red-Edge",
        "formula": "(NIR / RE) − 1",
        "rationale": "Apresenta relação linear direta com o teor total de clorofila foliar do dossel pela razão NIR/Red-Edge, ideal para manejo nitrogenado.",
        "reference": "Gitelson et al. (2003)",
    },
    "TEMPC": {
        "code": "Temp °C",
        "title": "Temperatura Radiométrica do Dossel",
        "formula": "Tc = (DN / 100) − 273,15 (Centikelvin → °C)",
        "rationale": "Mede a emissão termal foliar; o fechamento estomático sob déficit hídrico reduz a transpiração e eleva a temperatura do dossel.",
        "reference": "Termografia Infravermelha",
    },
    "CWSI": {
        "code": "CWSI",
        "title": "Índice de Estresse Hídrico da Cultura",
        "formula": "(Tc − Twet) / (Tdry − Twet) ∈ [0, 1]",
        "rationale": "Normaliza a temperatura foliar entre dossel bem hidratado (Twet, P5) e estresse máximo (Tdry, P95), quantificando déficit hídrico.",
        "reference": "Idso et al. (1981)",
    },
    "DANINHAS": {
        "code": "Daninhas",
        "title": "Infestação de Plantas Daninhas",
        "formula": "Limiar = Mediana + máx(0,03; 1,5·MADn)",
        "rationale": "Detecta reboleiras vegetativas acima da tendência central robusta sobre máscara Otsu, medindo número de focos e cobertura infestada.",
        "reference": "Otsu (1979); Estatística Robusta",
    },
    "FCV": {
        "code": "FCV%",
        "title": "Fração de Cobertura Vegetal",
        "formula": "FCV% = 100 · (N_veg / N_total)",
        "rationale": "Segmenta dossel verde e solo exposto maximizando a variância interclasses (Otsu), expressando a cobertura vegetal por parcela.",
        "reference": "Otsu (1979)",
    },
    "CHM": {
        "code": "CHM",
        "title": "Modelo Digital de Altura de Dossel",
        "formula": "CHM = MDS − MDT",
        "rationale": "Diferença altimétrica entre superfície do dossel e terreno, estimando altura de plantas e arquitetura estrutural.",
        "reference": "Fotogrametria / LiDAR",
    },
    "LAI": {
        "code": "LAI",
        "title": "Índice de Área Foliar (IAF)",
        "formula": "IAF = Área foliar (m²) / Área de solo (m²)",
        "rationale": "Quantifica a superfície fotossintetizante por unidade de terreno, associada à interceptação luminosa e produtividade.",
        "reference": "Watson (1947)",
    },
}

INDEX_TECHNICAL_ALIASES = {
    "TEMP_C": "TEMPC",
    "TEMP_CELSIUS": "TEMPC",
    "TEMPERATURA": "TEMPC",
    "THERMAL": "TEMPC",
    "TERMAL": "TEMPC",
    "CWSI_ESTRESSE": "CWSI",
    "DAN": "DANINHAS",
    "DAN_PCT": "DANINHAS",
    "DAN_CONT": "DANINHAS",
    "PLANTAS_DANINHAS": "DANINHAS",
    "FOCOS_DANINHAS": "DANINHAS",
    "FCV_PCT": "FCV",
    "COBERTURA": "FCV",
    "IAF": "LAI",
}

_CATALOG_MATCH_ORDER = sorted(
    list(INDEX_TECHNICAL_CATALOG.keys()) + list(INDEX_TECHNICAL_ALIASES.keys()),
    key=len,
    reverse=True,
)


def resolve_index_technical_info(index_name="", bundle=None, raster_layer=None):
    """Resolve a ficha técnica (fórmula, base lógica e referência) correspondente ao índice da prancha."""
    candidates = []
    if index_name:
        candidates.append(str(index_name))
    if isinstance(bundle, dict):
        if bundle.get("index_name"):
            candidates.append(str(bundle["index_name"]))
        if raster_layer is not None and hasattr(raster_layer, "name"):
            candidates.append(str(raster_layer.name() or ""))
        for r_it in (bundle.get("results") or []):
            if isinstance(r_it, dict) and r_it.get("variable"):
                candidates.append(str(r_it["variable"]))
                break
        proc_vars = ((bundle.get("provenance") or {}).get("processing_params") or {}).get("variables") or []
        for pv in proc_vars:
            candidates.append(str(pv))
    elif raster_layer is not None and hasattr(raster_layer, "name"):
        candidates.append(str(raster_layer.name() or ""))

    is_delta = any(
        _re.match(r"^(?:DELTA|DIF_TEMPORAL)_", str(raw or "").strip().upper())
        for raw in candidates
    )

    def _wrap_delta(info_dict):
        if not is_delta:
            return info_dict
        base_code = str(info_dict.get("code") or "INDICE")
        base_title = str(info_dict.get("title") or base_code)
        base_formula = str(info_dict.get("formula") or "")
        base_rat = str(info_dict.get("rationale") or "")
        return {
            "code": f"Δ {base_code}",
            "title": f"Diferença Temporal — {base_title}",
            "formula": f"Δ = {base_code}(Final) − {base_code}(Inicial) | {base_formula}",
            "rationale": f"Valores positivos (+) indicam ganho temporal e negativos (−) queda entre a 1ª e a última data. {base_rat}",
            "reference": str(info_dict.get("reference") or "GEMAP SR1"),
        }

    fallback_tok = ""
    for raw in candidates:
        tok = _re.sub(r"_(?:20\d{6}|\d{6})(?:_a_\d{6})?$", "", str(raw or "").strip()).upper()
        tok = _re.sub(r"^(?:DELTA|DIF_TEMPORAL)_", "", tok)
        tok = _re.sub(r"_(?:MED|MDN|DP|MIN|MAX|P10|P90|IUD|P_ALTO|P_MEDIO|P_BAIXO)$", "", tok)
        tok_clean = _re.sub(r"[^A-Z0-9_]+", "_", tok).strip("_")
        if not tok_clean:
            continue
        if not fallback_tok and tok_clean not in ("INDICE", "INDICES", "MULTI", "PLANILHA", "PARCELAS"):
            fallback_tok = tok_clean

        if tok_clean in INDEX_TECHNICAL_CATALOG:
            return _wrap_delta(dict(INDEX_TECHNICAL_CATALOG[tok_clean]))
        if tok_clean in INDEX_TECHNICAL_ALIASES:
            return _wrap_delta(dict(INDEX_TECHNICAL_CATALOG[INDEX_TECHNICAL_ALIASES[tok_clean]]))

        for key in _CATALOG_MATCH_ORDER:
            if _re.search(rf"(?:^|_){_re.escape(key)}(?:_|$)", tok_clean):
                canon = INDEX_TECHNICAL_ALIASES.get(key, key)
                return _wrap_delta(dict(INDEX_TECHNICAL_CATALOG[canon]))

    clean_label = fallback_tok or "INDICE"
    return _wrap_delta({
        "code": clean_label,
        "title": f"Variável Espacial ({clean_label})",
        "formula": "Raster analítico contínuo pré-processado (02D)",
        "rationale": "Estatística zonal e classificação espacial em zonas de desempenho agronômico.",
        "reference": "GEMAP SR1",
    })

_ORBITAL_MS_INDICES = ("OSAVI", "NDVI", "GNDVI", "NDRE", "SAVI", "MSAVI", "CIRE")


def get_compatible_indices(available_bands, include_soil_brightness=True):
    """Retorna os índices de ALL_INDICES_LIST fisicamente calculáveis com available_bands."""
    avail = {str(b).upper() for b in (available_bands or ())}
    out = []
    for idx_name in ALL_INDICES_LIST:
        if not include_soil_brightness and idx_name == "BI":
            continue
        req = INDEX_BAND_REQUIREMENTS.get(idx_name, ())
        if req and all(ch in avail for ch in req):
            out.append(idx_name)
    return out


def resolve_allowed_dock_options(input_mode, inspection_report=None):
    """Determina quais itens de Sensor e Perfil Agronômico fazem sentido no painel lateral
    para a fonte atualmente selecionada na Etapa 1."""
    mode = str(input_mode or "multiband")
    rep = inspection_report if isinstance(inspection_report, dict) else {}
    metrics = rep.get("metrics") or {}
    adj = rep.get("auto_adjustments") or {}

    band_count = int(metrics.get("band_count") or 0)
    dtype_name = str(metrics.get("dtype_name") or "")
    gsd = metrics.get("gsd_x_m")
    is_s2 = bool(metrics.get("is_sentinel2") or adj.get("sensor_preset_hint") == 2)

    if mode == "precomputed_index":
        return {
            "sensor_combo_enabled": False,
            "profile_combo_enabled": False,
            "enabled_sensors": set(),
            "enabled_profiles": set(),
            "forced_sensor": None,
            "forced_profile": None,
            "fallback_sensor": 0,
            "fallback_profile": 0,
        }

    if mode == "bands_folder":
        if is_s2:
            return {
                "sensor_combo_enabled": False,
                "profile_combo_enabled": True,
                "enabled_sensors": {2},
                "enabled_profiles": {0, 1, 2, 3, 4, 6},
                "forced_sensor": 2,
                "forced_profile": None,
                "fallback_sensor": 2,
                "fallback_profile": 0,
            }
        profs = {0, 1, 2, 3, 4, 6}
        if gsd is None or float(gsd) < 0.50:
            profs.add(7)
        return {
            "sensor_combo_enabled": False,
            "profile_combo_enabled": True,
            "enabled_sensors": {1},
            "enabled_profiles": profs,
            "forced_sensor": 1,
            "forced_profile": None,
            "fallback_sensor": 1,
            "fallback_profile": 0,
        }

    # mode == "multiband"
    if band_count <= 0:
        return {
            "sensor_combo_enabled": True,
            "profile_combo_enabled": True,
            "enabled_sensors": {0, 1, 2, 3, 4},
            "enabled_profiles": {0, 1, 2, 3, 4, 6, 7, 8},
            "forced_sensor": None,
            "forced_profile": None,
            "fallback_sensor": 0,
            "fallback_profile": 0,
        }

    is_byte = "Byte" in dtype_name
    if band_count == 1:
        if not is_byte:
            return {
                "sensor_combo_enabled": False,
                "profile_combo_enabled": True,
                "enabled_sensors": {4},
                "enabled_profiles": {8},
                "forced_sensor": None,
                "forced_profile": 8,
                "fallback_sensor": 4,
                "fallback_profile": 8,
            }
        return {
            "sensor_combo_enabled": True,
            "profile_combo_enabled": True,
            "enabled_sensors": {4},
            "enabled_profiles": {0},
            "forced_sensor": 4,
            "forced_profile": 0,
            "fallback_sensor": 4,
            "fallback_profile": 0,
        }

    enabled_sensors = {4}
    if band_count >= 3:
        enabled_sensors.add(0)
        enabled_sensors.add(1)
    if band_count >= 7:
        enabled_sensors.add(3)
    if band_count >= 8:
        enabled_sensors.add(2)

    enabled_profiles = {0, 1, 2, 3, 4, 6}
    if gsd is None or float(gsd) < 0.50:
        enabled_profiles.add(7)
    if (not is_byte) and band_count <= 2:
        enabled_profiles.add(8)

    fb_sensor = 0 if 0 in enabled_sensors else (2 if 2 in enabled_sensors else 4)
    return {
        "sensor_combo_enabled": True,
        "profile_combo_enabled": True,
        "enabled_sensors": enabled_sensors,
        "enabled_profiles": enabled_profiles,
        "forced_sensor": None,
        "forced_profile": None,
        "fallback_sensor": fb_sensor,
        "fallback_profile": 0,
    }


def _default_custom_band_map(band_count):
    bc = int(band_count or 0)
    if bc >= 5:
        return {"R": 1, "G": 2, "B": 3, "NIR": 4, "RE": 5}
    if bc == 4:
        return {"R": 1, "G": 2, "B": 3, "NIR": 4, "RE": 0}
    if bc == 3 or bc <= 0:
        return {"R": 1, "G": 2, "B": 3, "NIR": 0, "RE": 0}
    if bc == 2:
        return {"R": 1, "G": 2, "B": 0, "NIR": 0, "RE": 0}
    return {"R": 1, "G": 0, "B": 0, "NIR": 0, "RE": 0}


def resolve_workflow_context(
    input_mode,
    sensor_preset=0,
    profile_code=0,
    inspection_report=None,
    has_plot_layer=False,
    custom_band_map=None,
):
    """Resolve todas as opções contextuais da tela posterior de execução com base na
    fonte, bandas físicas reais, sensor, perfil agronômico e presença de parcelas."""
    mode = str(input_mode or "multiband")
    s_code = int(sensor_preset)
    p_code = int(profile_code)

    rep = inspection_report if isinstance(inspection_report, dict) else {}
    metrics = rep.get("metrics") or {}
    adj = rep.get("auto_adjustments") or {}

    band_count = int(metrics.get("band_count") or 0)
    gsd_m = metrics.get("gsd_x_m")
    px_area_m2 = metrics.get("px_area_m2")
    px_area_cm2 = round(float(px_area_m2) * 10000.0, 2) if px_area_m2 else None
    cloud_pct = metrics.get("cloud_pct")
    boa_detected = float(adj.get("boa_offset") or 0.0)
    is_s2_meta = bool(metrics.get("is_sentinel2") or adj.get("sensor_preset_hint") == 2)

    if mode == "precomputed_index":
        pipeline_mode = "precomputed_index"
    elif p_code == 7:
        pipeline_mode = "weeds"
    elif p_code == 8:
        pipeline_mode = "thermal"
    else:
        pipeline_mode = "spectral"

    is_orbital_s2 = bool(
        pipeline_mode != "precomputed_index"
        and pipeline_mode != "thermal"
        and (is_s2_meta or (mode == "multiband" and s_code == 2))
    )
    is_coarse_gsd = bool(is_orbital_s2 or (gsd_m is not None and float(gsd_m) >= 1.0))

    # Determina bandas físicas efetivamente disponíveis
    def_custom_map = _default_custom_band_map(band_count)
    if pipeline_mode in ("thermal", "precomputed_index"):
        available_bands = set()
    elif mode == "bands_folder":
        disc = metrics.get("discovered_bands") or []
        available_bands = {str(k).upper() for k in disc} if disc else {"R", "G", "B", "NIR", "RE"}
    else:
        if s_code == 4:
            bmap = dict(custom_band_map) if isinstance(custom_band_map, dict) else dict(def_custom_map)
        else:
            br, bg, bb, bnir, bre = resolve_sensor_band_mapping(s_code)
            bmap = {"R": br, "G": bg, "B": bb, "NIR": bnir, "RE": bre}
        available_bands = set()
        for ch, bnum in bmap.items():
            bn = int(bnum or 0)
            if bn >= 1 and (band_count <= 0 or bn <= band_count):
                available_bands.add(ch)

    eff_sensor_for_prof = 2 if is_orbital_s2 else (1 if ("NIR" in available_bands and s_code in (0, 4)) else s_code)
    prof_cfg = resolve_agronomic_profile_defaults(p_code if p_code in (0, 1, 2, 3, 4, 6) else 0, eff_sensor_for_prof)

    # Índices visíveis e recomendados
    if pipeline_mode == "spectral":
        if p_code == 0:
            visible_indices = get_compatible_indices(available_bands, include_soil_brightness=True)
            recommended_indices = []
            for pref in ("OSAVI", "NDVI", "EXGR", "NGRDI"):
                if pref in visible_indices:
                    recommended_indices = [pref]
                    break
            if not recommended_indices and visible_indices:
                recommended_indices = [visible_indices[0]]
        else:
            compat_crop = get_compatible_indices(available_bands, include_soil_brightness=False)
            if is_orbital_s2:
                visible_indices = [i for i in compat_crop if i in _ORBITAL_MS_INDICES]
            else:
                visible_indices = list(compat_crop)
            recommended_indices = [i for i in prof_cfg["indices"] if i in visible_indices]
            if not recommended_indices:
                for fb in ("OSAVI", "NDVI", "GNDVI", "EXGR", "GLI", "NGRDI"):
                    if fb in visible_indices:
                        recommended_indices = [fb]
                        break
                if not recommended_indices and visible_indices:
                    recommended_indices = [visible_indices[0]]
    else:
        visible_indices = []
        recommended_indices = []

    otsu_mask_indices = get_compatible_indices(available_bands, include_soil_brightness=False)
    if pipeline_mode == "weeds":
        default_mask_index = "OSAVI" if "OSAVI" in otsu_mask_indices else (
            "EXGR" if "EXGR" in otsu_mask_indices else (otsu_mask_indices[0] if otsu_mask_indices else "EXGR")
        )
    else:
        pref_mask = prof_cfg.get("mask_index_name", "EXGR")
        if pref_mask in otsu_mask_indices:
            default_mask_index = pref_mask
        elif "OSAVI" in otsu_mask_indices:
            default_mask_index = "OSAVI"
        elif "EXGR" in otsu_mask_indices:
            default_mask_index = "EXGR"
        elif otsu_mask_indices:
            default_mask_index = otsu_mask_indices[0]
        else:
            default_mask_index = "EXGR"

    has_scl = bool(metrics.get("has_scl") or cloud_pct is not None)
    show_custom_band_mapping = bool(
        pipeline_mode in ("spectral", "weeds") and mode == "multiband" and s_code == 4
    )
    show_boa_offset = bool(pipeline_mode == "spectral" and is_orbital_s2)
    show_scl_mask = bool(
        pipeline_mode == "spectral" and is_orbital_s2 and mode == "bands_folder" and has_scl
    )
    show_spatial_filters = bool(
        pipeline_mode in ("spectral", "thermal", "precomputed_index") and not is_coarse_gsd
    )

    if not show_spatial_filters or pipeline_mode == "precomputed_index":
        default_filter_mode = 3
    else:
        default_filter_mode = int(prof_cfg.get("filter_mode", 0))

    default_remove_soil = False if is_coarse_gsd else bool(prof_cfg.get("remove_soil", True))

    return {
        "pipeline_mode": pipeline_mode,
        "input_mode": mode,
        "sensor_preset": s_code,
        "profile_code": p_code,
        "band_count": band_count,
        "available_bands": available_bands,
        "default_custom_band_map": def_custom_map,
        "is_orbital_s2": is_orbital_s2,
        "is_coarse_gsd": is_coarse_gsd,
        "gsd_m": gsd_m,
        "px_area_cm2": px_area_cm2,
        "cloud_pct": cloud_pct,
        "boa_offset_detected": boa_detected,
        "thermal_conversion_mode": adj.get("thermal_conversion_mode"),
        "visible_indices": visible_indices,
        "recommended_indices": recommended_indices,
        "otsu_mask_indices": otsu_mask_indices,
        "default_mask_index": default_mask_index,
        "default_remove_soil": default_remove_soil,
        "show_custom_band_mapping": show_custom_band_mapping,
        "show_boa_offset": show_boa_offset,
        "show_scl_mask": show_scl_mask,
        "show_spatial_filters": show_spatial_filters,
        "default_filter_mode": default_filter_mode,
        "default_median_kernel": int(prof_cfg.get("median_kernel", 3)),
        "default_sieve_pixels": int(prof_cfg.get("sieve_pixels", 25)),
        "show_plot_metrics": bool(has_plot_layer),
        "show_band_selector": bool(
            pipeline_mode in ("thermal", "precomputed_index") and band_count > 1
        ),
        "show_extra_indices_input": bool(pipeline_mode == "spectral" and p_code == 0),
    }
