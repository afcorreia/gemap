# -*- coding: utf-8 -*-
"""Diagnóstico automático de pressupostos estatísticos, regressão polinomial e parâmetros inválidos (GEMAP SR1 v0.50.0).

Gera alertas estruturados em pt-BR (com vírgula decimal) para exibição visual em relatórios PDF/HTML,
tabelas interativas e gráficos, sem alterar os valores numéricos canônicos armazenados em JSON/CSV/XLSX/R.
"""
import html as _html
import math

from .locale_br import fmt_br, fmt_p_br


_LEVEL_ORDER = {"critical": 0, "warning": 1, "info": 2}


def _fmt_p_clause(p):
    s = fmt_p_br(p)
    return f"p {s}" if s.startswith("<") else f"p = {s} < 0,05"


def _is_finite_num(val):
    if val is None or isinstance(val, bool):
        return False
    try:
        return math.isfinite(float(val))
    except (TypeError, ValueError):
        return False


def _add_alert(bucket, seen, level, code, text, scope=""):
    key = (str(code), str(scope or ""))
    if key in seen:
        return
    seen.add(key)
    msg = str(text or "").strip()
    if msg and not msg.startswith("⚠"):
        msg = f"⚠ Atenção: {msg}"
    bucket.append({
        "level": level if level in _LEVEL_ORDER else "warning",
        "code": str(code),
        "text": msg,
        "scope": str(scope or ""),
    })


def _infer_kind(res, kind=""):
    k = str(kind or "").strip().upper()
    if k:
        return k
    if not isinstance(res, dict):
        return ""
    mode = str(res.get("mode") or "").strip().upper()
    if mode in ("DENTRO_TALHAO", "ENTRE_TALHOES", "SERIE_TEMPORAL"):
        return mode
    if res.get("design") or ("f_treat" in res and "p_treat" in res):
        return "EXPERIMENTAL"
    return ""


def _check_experimental_alerts(res, bucket, seen, scope_prefix=""):
    def _sc(s=""):
        if scope_prefix and s:
            return f"{scope_prefix}: {s}"
        return scope_prefix or s

    n_tot = int(res.get("N") or 0)
    df_err = res.get("df_err")
    ms_err = res.get("ms_err")
    grand_mean = res.get("grand_mean")
    cv_pct = res.get("cv_pct")
    shapiro_p = res.get("shapiro_p")
    levene_p = res.get("levene_p")
    levene_stat = res.get("levene_stat")
    bartlett_p = res.get("bartlett_p")
    bartlett_stat = res.get("bartlett_stat")
    ns_map = res.get("ns") if isinstance(res.get("ns"), dict) else {}

    # 1. Variância residual nula / parâmetros inválidos
    if not _is_finite_num(ms_err) or float(ms_err) <= 1e-12:
        _add_alert(
            bucket, seen, "critical", "ZERO_ERROR_VARIANCE",
            "⚠ Atenção: variância residual nula (QM Erro ≈ 0); razão F e p-valor podem estar degenerados (verifique valores constantes).",
            _sc(),
        )
    if not _is_finite_num(grand_mean) or not _is_finite_num(cv_pct) or float(cv_pct) < 0.0:
        _add_alert(
            bucket, seen, "critical", "INVALID_CV",
            "⚠ Atenção: coeficiente de variação (CV%) ou média geral inválidos; avalie a dispersão pela amplitude e DP.",
            _sc(),
        )
    elif abs(float(grand_mean)) <= 1e-9:
        _add_alert(
            bucket, seen, "warning", "NEAR_ZERO_MEAN_CV",
            "⚠ Atenção: média geral próxima de zero; o CV% não é informativo para esta variável.",
            _sc(),
        )
    elif float(cv_pct) > 30.0:
        _add_alert(
            bucket, seen, "warning", "HIGH_CV",
            f"⚠ Atenção: coeficiente de variação elevado (CV = {fmt_br(cv_pct, 1)}% > 30,0%); alta variabilidade experimental.",
            _sc(),
        )

    # Split-plot: checa também Erro A
    if "SPLITPLOT" in str(res.get("design") or "").upper():
        ms_a = res.get("ms_err_a")
        if ms_a is not None and (not _is_finite_num(ms_a) or float(ms_a) <= 1e-12):
            _add_alert(
                bucket, seen, "critical", "ZERO_ERROR_A_VARIANCE",
                "⚠ Atenção: variância residual da parcela principal nula (QM Erro A ≈ 0); teste F do Fator A comprometido.",
                _sc("Erro A"),
            )

    # 2. Normalidade dos resíduos (Shapiro-Wilk)
    if n_tot >= 3 and _is_finite_num(shapiro_p) and float(shapiro_p) < 0.05:
        _add_alert(
            bucket, seen, "warning", "NON_NORMAL_RESIDUALS",
            f"⚠ Atenção: dados não normais (Shapiro-Wilk {_fmt_p_clause(shapiro_p)}); considere transformação ou teste não-paramétrico.",
            _sc("Resíduos"),
        )

    # 3. Homogeneidade de variâncias (Levene / Bartlett)
    has_lev_issue = _is_finite_num(levene_p) and float(levene_p) < 0.05 and (_is_finite_num(levene_stat) and float(levene_stat) > 0.0)
    has_bart_issue = _is_finite_num(bartlett_p) and float(bartlett_p) < 0.05 and (_is_finite_num(bartlett_stat) and float(bartlett_stat) > 0.0)
    if has_lev_issue:
        _add_alert(
            bucket, seen, "warning", "HETEROSCEDASTIC_LEVENE",
            f"⚠ Atenção: variâncias heterogêneas entre grupos (Levene {_fmt_p_clause(levene_p)}); pressuposto de homocedasticidade violado.",
            _sc("Variâncias"),
        )
    elif has_bart_issue:
        _add_alert(
            bucket, seen, "warning", "HETEROSCEDASTIC_BARTLETT",
            f"⚠ Atenção: heterogeneidade de variâncias detectada (Bartlett {_fmt_p_clause(bartlett_p)}).",
            _sc("Variâncias"),
        )

    # 4. Tamanho amostral por grupo e graus de liberdade
    if ns_map:
        int_ns = {str(g): int(nv) for g, nv in ns_map.items() if _is_finite_num(nv)}
        if int_ns:
            min_n = min(int_ns.values())
            max_n = max(int_ns.values())
            low_groups = [g for g, nv in int_ns.items() if nv < 3]
            if low_groups:
                g_preview = ", ".join(low_groups[:4]) + ("…" if len(low_groups) > 4 else "")
                _add_alert(
                    bucket, seen, "warning", "LOW_GROUP_N",
                    f"⚠ Atenção: n amostral reduzido (n < 3 em {g_preview}; mín. n = {min_n}); baixo poder estatístico.",
                    _sc(g_preview),
                )
            if min_n != max_n:
                _add_alert(
                    bucket, seen, "info", "UNBALANCED_DESIGN",
                    f"⚠ Atenção: dados desbalanceados (n entre {min_n} e {max_n} por grupo); aplicada SQ Tipo II / Tukey-Kramer.",
                    _sc(),
                )
    if _is_finite_num(df_err) and float(df_err) < 6.0:
        _add_alert(
            bucket, seen, "warning", "LOW_DF_ERROR",
            f"⚠ Atenção: graus de liberdade do resíduo reduzidos (GL = {int(round(float(df_err)))} < 6); intervalos de confiança ampliados.",
            _sc("Resíduo"),
        )

    # 5. Alertas específicos de Regressão Polinomial (unifatorial e fatorial/split-plot)
    reg_uni = res.get("regression")
    if isinstance(reg_uni, dict) and reg_uni.get("applicable"):
        _check_regression_alerts(reg_uni, bucket, seen, scope_prefix=_sc("Regressão"), label_prefix="")

    reg_eff = res.get("regression_effects")
    if isinstance(reg_eff, dict):
        fa_nm = str(res.get("factor_a_name") or "Fator A")
        fb_nm = str(res.get("factor_b_name") or "Fator B")
        m_a = reg_eff.get("main_A")
        if isinstance(m_a, dict) and m_a.get("applicable"):
            _check_regression_alerts(m_a, bucket, seen, scope_prefix=_sc(f"Reg. {fa_nm}"), label_prefix=f"[{fa_nm}] ")
        m_b = reg_eff.get("main_B")
        if isinstance(m_b, dict) and m_b.get("applicable"):
            _check_regression_alerts(m_b, bucket, seen, scope_prefix=_sc(f"Reg. {fb_nm}"), label_prefix=f"[{fb_nm}] ")
        a_in_b = reg_eff.get("A_within_B")
        if isinstance(a_in_b, dict):
            for bj, r_sl in a_in_b.items():
                if isinstance(r_sl, dict) and r_sl.get("applicable"):
                    lbl = f"{fa_nm} em {bj}"
                    _check_regression_alerts(r_sl, bucket, seen, scope_prefix=_sc(lbl), label_prefix=f"[{lbl}] ")
        b_in_a = reg_eff.get("B_within_A")
        if isinstance(b_in_a, dict):
            for ai, r_sl in b_in_a.items():
                if isinstance(r_sl, dict) and r_sl.get("applicable"):
                    lbl = f"{fb_nm} em {ai}"
                    _check_regression_alerts(r_sl, bucket, seen, scope_prefix=_sc(lbl), label_prefix=f"[{lbl}] ")


def _check_regression_alerts(reg, bucket, seen, scope_prefix="Regressão", label_prefix=""):
    """Verifica diagnósticos específicos da regressão polinomial (falta de ajuste, doses, extrapolação, R²)."""
    if not isinstance(reg, dict) or not reg.get("applicable"):
        return
    doses = [float(d) for d in (reg.get("doses") or []) if _is_finite_num(d)]
    sel_deg = int(reg.get("selected_degree") or 0)
    sel_mod = reg.get("selected_model") if isinstance(reg.get("selected_model"), dict) else None
    pref = str(label_prefix or "")

    # 1. Menos de 3 níveis de dose distintos
    if len(doses) < 3:
        _add_alert(
            bucket, seen, "warning", "LOW_DOSE_LEVELS",
            f"⚠ Atenção: {pref}menos de 3 doses distintas (k = {len(doses)}); apenas ajuste linear (1º grau) é possível, sem teste de falta de ajuste.",
            scope_prefix,
        )

    # 2. Nenhum modelo polinomial significativo
    if sel_deg == 0 or sel_mod is None:
        gm_txt = fmt_br(reg.get("overall_mean"), 4) if _is_finite_num(reg.get("overall_mean")) else "-"
        _add_alert(
            bucket, seen, "info", "NON_SIGNIFICANT_REG",
            f"⚠ Atenção: {pref}nenhum grau polinomial significativo na regressão; adotar média geral (ŷ = {gm_txt}).",
            scope_prefix,
        )
        return

    # 3. Falta de ajuste (Desvio da Regressão significativo)
    lof = sel_mod.get("lack_of_fit")
    if isinstance(lof, dict) and _is_finite_num(lof.get("p_val")) and float(lof["p_val"]) < 0.05:
        _add_alert(
            bucket, seen, "warning", "LACK_OF_FIT",
            f"⚠ Atenção: {pref}desvio da regressão (falta de ajuste) significativo ({_fmt_p_clause(lof['p_val'])}) para o modelo {sel_mod.get('name', '')}; considere modelo não-polinomial ou mais doses.",
            scope_prefix,
        )

    # 4. Ponto ótimo fora da faixa testada (extrapolação)
    opt = sel_mod.get("optimum")
    if isinstance(opt, dict) and opt.get("in_range") is False and _is_finite_num(opt.get("x_opt")) and doses:
        u_str = str(opt.get("unit") or reg.get("unit") or "").strip()
        u_suf = f" {u_str}" if u_str else ""
        _add_alert(
            bucket, seen, "warning", "EXTRAPOLATED_OPTIMUM",
            f"⚠ Atenção: {pref}dose ótima estimada ({fmt_br(opt['x_opt'], 2)}{u_suf}) fora da faixa testada ({fmt_br(min(doses), 2)} a {fmt_br(max(doses), 2)}{u_suf}) — evitar extrapolação.",
            scope_prefix,
        )

    # 5. Baixo coeficiente de determinação (R² < 0,70)
    if _is_finite_num(sel_mod.get("r2")) and float(sel_mod["r2"]) < 0.70:
        _add_alert(
            bucket, seen, "warning", "LOW_R2",
            f"⚠ Atenção: {pref}coeficiente de determinação reduzido na regressão (R² = {fmt_br(sel_mod['r2'], 3)} < 0,70); baixa explicação da variação entre doses.",
            scope_prefix,
        )


def _check_within_field_alerts(res, bucket, seen):
    flbl = str(res.get("field_label") or "")
    n_obs = int(res.get("N") or 0)
    n_sp = int(res.get("n_spatial_cells") or 0)
    basis = str(res.get("sampling_basis") or "")
    mean_v = res.get("mean")
    sd_v = res.get("sd")
    cv_v = res.get("cv_pct")
    shapiro_p = res.get("shapiro_p")

    if not _is_finite_num(mean_v) or not _is_finite_num(sd_v) or not _is_finite_num(cv_v):
        _add_alert(
            bucket, seen, "critical", "INVALID_PARAMETER",
            "⚠ Atenção: parâmetros estatísticos inválidos (NaN/Inf) encontrados neste talhão.",
            flbl,
        )
    elif float(sd_v) <= 1e-12:
        _add_alert(
            bucket, seen, "critical", "ZERO_VARIANCE",
            "⚠ Atenção: ausência de variação nos dados do talhão (DP ≈ 0); métricas de dispersão e gradiente não informativas.",
            flbl,
        )

    if n_obs == 1 and basis != "SUBBLOCOS_ESPACIAIS" and n_sp < 4:
        _add_alert(
            bucket, seen, "warning", "SINGLE_POLYGON_NO_GRID",
            "⚠ Atenção: talhão com polígono único (N = 1) sem sub-blocos espaciais; normalidade (Shapiro) e gradientes X/Y indisponíveis.",
            flbl,
        )
    elif n_obs == 1 and (basis == "SUBBLOCOS_ESPACIAIS" or n_sp >= 4):
        _add_alert(
            bucket, seen, "info", "SPATIAL_SUBBLOCK_WITHIN",
            f"⚠ Atenção: distribuição interna estimada a partir de {n_sp} sub-blocos espaciais do raster (polígono único N = 1).",
            flbl,
        )
    elif 1 < n_obs < 5:
        _add_alert(
            bucket, seen, "warning", "LOW_SAMPLE_N",
            f"⚠ Atenção: n amostral reduzido no talhão (N = {n_obs} < 5); percentis e normalidade com baixa precisão.",
            flbl,
        )

    if (n_obs >= 3 or n_sp >= 3) and _is_finite_num(shapiro_p) and float(shapiro_p) < 0.05:
        _add_alert(
            bucket, seen, "warning", "NON_NORMAL_DATA",
            f"⚠ Atenção: dados não normais (Shapiro-Wilk {_fmt_p_clause(shapiro_p)}); prefira mediana e IQR como medidas de referência.",
            flbl,
        )


def _check_between_fields_alerts(res, bucket, seen):
    basis = str(res.get("sampling_basis") or "")
    global_p = res.get("global_p")
    levene_p = res.get("levene_p")
    levene_stat = res.get("levene_stat")
    gstats = res.get("group_stats") if isinstance(res.get("group_stats"), dict) else {}

    if not _is_finite_num(global_p):
        _add_alert(
            bucket, seen, "critical", "INVALID_PARAMETER",
            "⚠ Atenção: p-valor global inválido (NaN/Inf) na comparação entre talhões.",
            "",
        )

    if basis == "SUBBLOCOS_ESPACIAIS_INTRATALHAO":
        sub_ns = [int(gs.get("n_subblocks") or 0) for gs in gstats.values() if isinstance(gs, dict)]
        avg_c = int(round(sum(sub_ns) / max(1, len(sub_ns)))) if sub_ns else 0
        c_txt = f" (~{avg_c} células/talhão)" if avg_c > 0 else ""
        _add_alert(
            bucket, seen, "info", "SPATIAL_SUBBLOCK_AUTOCORR",
            f"⚠ Atenção: inferência por sub-blocos espaciais intra-talhão{c_txt} (N = 1 polígono/talhão); sujeita à autocorrelação espacial — interprete junto a Cliff's δ e ε².",
            "",
        )
    elif basis == "ZONAS_CHI2_VETOR":
        _add_alert(
            bucket, seen, "warning", "SINGLE_POLY_VECTOR_ONLY",
            "⚠ Atenção: N = 1 polígono por talhão sem raster pareado; comparação inferencial restrita ao Qui-Quadrado (χ²) de composição de zonas.",
            "",
        )
    elif basis == "COMPARACAO_DIRETA_N1":
        _add_alert(
            bucket, seen, "critical", "NO_REPLICATES_N1",
            "⚠ Atenção: N = 1 por talhão sem réplicas, sub-blocos nem zonas; comparação apenas descritiva (sem teste estatístico).",
            "",
        )
    elif gstats:
        ns_g = {str(g): int(gs.get("n") or 0) for g, gs in gstats.items() if isinstance(gs, dict)}
        low3 = [g for g, nv in ns_g.items() if nv < 3]
        low5 = [g for g, nv in ns_g.items() if 3 <= nv < 5]
        if low3:
            gp = ", ".join(low3[:4]) + ("…" if len(low3) > 4 else "")
            _add_alert(
                bucket, seen, "warning", "LOW_GROUP_N",
                f"⚠ Atenção: n amostral reduzido (n < 3 em {gp}); poder dos testes entre talhões limitado.",
                gp,
            )
        elif low5:
            gp = ", ".join(low5[:4]) + ("…" if len(low5) > 4 else "")
            _add_alert(
                bucket, seen, "info", "MODERATE_LOW_GROUP_N",
                f"⚠ Atenção: n amostral pequeno (n < 5 em {gp}); interprete significâncias limítrofes com cautela.",
                gp,
            )

    # Variância zero em algum grupo
    zero_var_groups = []
    for g, gs in gstats.items():
        if not isinstance(gs, dict):
            continue
        has_spread_n = (int(gs.get("n") or 0) > 1) or (int(gs.get("n_subblocks") or 0) >= 4)
        if has_spread_n and (_is_finite_num(gs.get("sd")) and float(gs.get("sd")) <= 1e-12):
            zero_var_groups.append(str(g))
    if zero_var_groups:
        zv_s = ", ".join(zero_var_groups[:4]) + ("…" if len(zero_var_groups) > 4 else "")
        _add_alert(
            bucket, seen, "warning", "ZERO_GROUP_VARIANCE",
            f"⚠ Atenção: ausência de variação interna (DP ≈ 0) em: {zv_s}.",
            zv_s,
        )

    # Heterocedasticidade entre talhões (Levene)
    if _is_finite_num(levene_p) and float(levene_p) < 0.05 and _is_finite_num(levene_stat) and float(levene_stat) > 0.0:
        _add_alert(
            bucket, seen, "warning", "HETEROSCEDASTIC_LEVENE",
            f"⚠ Atenção: dispersões heterogêneas entre talhões (Levene {_fmt_p_clause(levene_p)}); priorize mediana, IQR e testes não-paramétricos.",
            "Variâncias",
        )


def _check_time_series_alerts(res, bucket, seen):
    n_dates = int(res.get("n_dates") or 0)
    n_units = int(res.get("n_units") or 0)
    n_pairs = int(res.get("n_paired_samples") or 0)
    basis = str(res.get("sampling_basis") or "")
    global_p = res.get("global_p")
    date_sum = res.get("date_summary") if isinstance(res.get("date_summary"), list) else []

    if not _is_finite_num(global_p):
        _add_alert(
            bucket, seen, "critical", "INVALID_PARAMETER",
            "⚠ Atenção: p-valor longitudinal inválido (NaN/Inf) na série temporal.",
            "",
        )

    if n_dates < 3:
        _add_alert(
            bucket, seen, "info", "TWO_DATES_ONLY",
            f"⚠ Atenção: série com apenas {n_dates} datas (< 3); tendência progressiva e agrupamento de trajetórias requerem 3 ou mais datas.",
            "",
        )

    if basis == "SUBBLOCOS_ESPACIAIS_PAREADOS":
        _add_alert(
            bucket, seen, "info", "TS_SPATIAL_SUBBLOCKS",
            f"⚠ Atenção: série de talhão único avaliada via {n_pairs} sub-blocos espaciais pareados; considere autocorrelação espacial na leitura do p-valor.",
            "",
        )
    elif basis == "TRANSICAO_ZONAS_CHI2":
        _add_alert(
            bucket, seen, "warning", "TS_VECTOR_ONLY_CHI2",
            "⚠ Atenção: talhão único sem rasters pareados; teste longitudinal baseado apenas na transição de zonas (χ²).",
            "",
        )
    elif n_units < 3:
        _add_alert(
            bucket, seen, "warning", "TS_LOW_UNITS",
            f"⚠ Atenção: número reduzido de unidades pareadas (n = {n_units} < 3); baixo poder estatístico nos testes entre datas.",
            "",
        )

    # Checa datas com média inválida ou ausência total de variação
    bad_dates = [str(d.get("date_label") or "") for d in date_sum if not _is_finite_num(d.get("mean"))]
    if bad_dates:
        _add_alert(
            bucket, seen, "critical", "MISSING_DATE_VALUES",
            f"⚠ Atenção: valores inválidos/ausentes (NaN) na(s) data(s): {', '.join(bad_dates[:4])}.",
            ", ".join(bad_dates[:4]),
        )
    elif date_sum and all(_is_finite_num(d.get("sd")) and float(d.get("sd")) <= 1e-12 for d in date_sum):
        _add_alert(
            bucket, seen, "warning", "ZERO_VARIANCE_TS",
            "⚠ Atenção: variabilidade nula (DP ≈ 0) em todas as datas da série temporal.",
            "",
        )

    # Se houver ANOVA da AACVV (modo experimental), verifica pressupostos dela também
    aac_an = res.get("aacvv_anova")
    if isinstance(aac_an, dict):
        _check_experimental_alerts(aac_an, bucket, seen, scope_prefix="AACVV")


def build_assumption_alerts(res, kind=""):
    """Inspeciona um dicionário de resultado estatístico e retorna lista de alertas pt-BR.

    Cada item: {"level": "warning"|"critical"|"info", "code": str, "text": str, "scope": str}.
    """
    if not isinstance(res, dict):
        return []
    eff_kind = _infer_kind(res, kind=kind)
    alerts = []
    seen = set()

    if eff_kind in ("EXPERIMENTAL", "DIC", "DBC", "DQL", "FATORIAL", "FATORIAL_DIC", "FATORIAL_DBC", "SPLITPLOT", "SPLITPLOT_DIC", "SPLITPLOT_DBC"):
        _check_experimental_alerts(res, alerts, seen)
    elif eff_kind == "DENTRO_TALHAO":
        _check_within_field_alerts(res, alerts, seen)
    elif eff_kind == "ENTRE_TALHOES":
        _check_between_fields_alerts(res, alerts, seen)
    elif eff_kind == "SERIE_TEMPORAL":
        _check_time_series_alerts(res, alerts, seen)
    else:
        # Fallback genérico
        if "shapiro_p" in res and _is_finite_num(res.get("shapiro_p")) and float(res["shapiro_p"]) < 0.05:
            _add_alert(
                alerts, seen, "warning", "NON_NORMAL_DATA",
                f"⚠ Atenção: dados não normais (Shapiro-Wilk {_fmt_p_clause(res['shapiro_p'])}).",
                "",
            )

    alerts.sort(key=lambda a: _LEVEL_ORDER.get(a.get("level", "warning"), 1))
    return alerts


def summarize_alerts(alerts, sep=" | ", max_items=None):
    """Retorna string resumida dos alertas (vazio se não houver alertas)."""
    if not alerts:
        return ""
    items = [str(a.get("text") or "").strip() for a in alerts if isinstance(a, dict) and str(a.get("text") or "").strip()]
    if max_items is not None and len(items) > int(max_items):
        shown = items[:int(max_items)]
        shown.append(f"(+{len(items) - int(max_items)} alerta(s))")
        items = shown
    return str(sep).join(items)


def alerts_to_html(alerts):
    """Renderiza selos visuais HTML inline-CSS (âmbar/vermelho/azul) para PDF/QTextBrowser/Composer."""
    if not alerts:
        return ""
    pal = {
        "critical": ("#FFEBEE", "#C62828", "#B71C1C"),
        "warning": ("#FFF8E1", "#D97706", "#92400E"),
        "info": ("#E8EAF6", "#3949AB", "#1A237E"),
    }
    blocks = []
    for a in alerts:
        if not isinstance(a, dict):
            continue
        txt = str(a.get("text") or "").strip()
        if not txt:
            continue
        lvl = str(a.get("level") or "warning")
        bg, bd, fg = pal.get(lvl, pal["warning"])
        blocks.append(
            f'<div style="background-color:{bg}; border-left:3px solid {bd}; color:{fg}; '
            f'padding:4px 7px; margin:3px 0; font-size:8.2pt; font-weight:bold; border-radius:3px;">'
            f'{_html.escape(txt)}</div>'
        )
    return "\n".join(blocks)
