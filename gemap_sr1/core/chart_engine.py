# -*- coding: utf-8 -*-
"""Motor gráfico thread-safe (300 DPI) usando exclusivamente Figure + FigureCanvasAgg (sem pyplot)."""
import math
import os
import textwrap
import numpy as np

try:
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    HAS_MPL_ENGINE = True
except ImportError:
    Figure = None
    FigureCanvasAgg = None
    HAS_MPL_ENGINE = False


_BAR_PALETTE = [
    "#373A68", "#157006", "#B0284B", "#0277BD", "#EF6C00",
    "#6A1B9A", "#00695C", "#C62828", "#558B2F", "#283593",
]


def wrap_axis_label(txt, width=16, max_lines=2):
    """Quebra rótulos longos de tratamentos/talhões para manter legibilidade no eixo X."""
    s = str(txt or "").strip()
    if len(s) <= width:
        return s
    parts = textwrap.wrap(s, width=width, break_long_words=True)
    if len(parts) > max_lines:
        parts = parts[:max_lines]
        if len(parts[-1]) > 2:
            parts[-1] = parts[-1][:-1] + "…"
    return "\n".join(parts)


def _save_fig_300dpi(fig, out_path):
    if os.path.dirname(out_path):
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
    canvas = FigureCanvasAgg(fig)
    fig.tight_layout(rect=[0.0, 0.0, 1.0, 0.91])
    canvas.print_png(out_path)
    fig.clear()
    return out_path


def render_unifactor_chart(res_st, out_path, img_date=""):
    """Gráfico 300 DPI para DIC, DBC e DQL (barras + DP + letras Tukey-Kramer e Boxplot)."""
    if not HAS_MPL_ENGINE or not res_st:
        return None
    tv = res_st["variable"]
    t_ord = list(res_st["sorted_treats"])
    if not t_ord:
        return None
    m_ord = [float(res_st["means"][t]) for t in t_ord]
    sd_ord = [float(res_st["sds"][t]) for t in t_ord]
    let_ord = [str(res_st["letters"].get(t, "")) for t in t_ord]
    x_lbls = [wrap_axis_label(t) for t in t_ord]
    alpha_pct = int(round(float(res_st.get("alpha", 0.05)) * 100))

    fig = Figure(figsize=(11.5, 4.9), dpi=300)
    ax1, ax2 = fig.subplots(1, 2)
    fig.suptitle(
        f"GEMAP / Agronomia Unioeste — ({res_st['design']}): {tv}\n"
        f"F = {res_st['f_treat']:.2f} (p = {res_st['p_treat']:.4f}) | "
        f"CV = {res_st['cv_pct']:.2f}% | DMS Tukey ({alpha_pct}%) = {res_st.get('hsd_alpha', res_st.get('hsd_5pct', 0.0)):.4f}",
        fontsize=10.2, fontweight="bold", color="#373A68",
    )

    x_pos = np.arange(len(t_ord))
    bars = ax1.bar(x_pos, m_ord, yerr=sd_ord, capsize=4, color="#373A68", alpha=0.92)
    ax1.set_xticks(x_pos)
    ax1.set_xticklabels(x_lbls, rotation=22, ha="right", fontsize=8.4, fontweight="bold")
    ax1.set_ylabel(tv, fontweight="bold")
    ax1.set_title(f"Médias ± DP + Tukey-Kramer ({alpha_pct}%)", fontsize=9.4, fontweight="bold")
    ax1.grid(axis="y", linestyle="--", alpha=0.38)

    y_max = max([m + s for m, s in zip(m_ord, sd_ord)] + [1e-4])
    y_min = min([m - s for m, s in zip(m_ord, sd_ord)] + [0.0])
    span = max(abs(y_max - y_min), abs(y_max) * 0.2, 1e-3)
    ax1.set_ylim(min(0.0, y_min - 0.08 * span), y_max + 0.25 * span)

    for bar_item, m_v, s_v, l_txt in zip(bars, m_ord, sd_ord, let_ord):
        ax1.text(
            bar_item.get_x() + bar_item.get_width() / 2.0,
            m_v + s_v + 0.03 * span,
            f"{m_v:.3f}\n({l_txt})",
            ha="center", va="bottom", fontsize=8.0, fontweight="bold",
        )

    box_data = [res_st["groups"][t] for t in t_ord]
    try:
        bp = ax2.boxplot(box_data, tick_labels=x_lbls, patch_artist=True)
    except TypeError:
        bp = ax2.boxplot(box_data, labels=x_lbls, patch_artist=True)
    for patch in bp["boxes"]:
        patch.set_facecolor("#A6D96A")
        patch.set_edgecolor("#157006")
    ax2.tick_params(axis="x", labelrotation=22, labelsize=8.4)
    ax2.set_title("Distribuição (Boxplot por Tratamento)", fontsize=9.4, fontweight="bold")
    ax2.grid(axis="y", linestyle="--", alpha=0.38)

    return _save_fig_300dpi(fig, out_path)


def render_factorial_or_splitplot_chart(res_st, out_path, img_date=""):
    """Gráfico 300 DPI para Fatorial Duplo (A x B) e Parcelas Subdivididas (Split-Plot)."""
    if not HAS_MPL_ENGINE or not res_st:
        return None
    tv = res_st["variable"]
    levels_a = list(res_st.get("levels_a") or [])
    levels_b = list(res_st.get("levels_b") or [])
    if not levels_a or not levels_b:
        return render_unifactor_chart(res_st, out_path, img_date=img_date)

    design = res_st.get("design", "FATORIAL")
    fa_nm = res_st.get("factor_a_name", "Fator A")
    fb_nm = res_st.get("factor_b_name", "Fator B")
    inter_sig = bool(res_st.get("interaction_significant", False))
    alpha_pct = int(round(float(res_st.get("alpha", 0.05)) * 100))

    if "SPLITPLOT" in design:
        cv_txt = f"CVa = {res_st.get('cv_a_pct', 0.0):.2f}% | CVb = {res_st.get('cv_b_pct', 0.0):.2f}%"
    else:
        cv_txt = f"CV = {res_st.get('cv_pct', 0.0):.2f}%"

    fig = Figure(figsize=(11.5, 5.1), dpi=300)
    fig.suptitle(
        f"GEMAP / Agronomia Unioeste — ({design}): {tv}\n"
        f"p({fa_nm}) = {res_st.get('p_a', 1.0):.4f} | p({fb_nm}) = {res_st.get('p_b', 1.0):.4f} | "
        f"p(A×B) = {res_st.get('p_ab', 1.0):.4f} | {cv_txt}",
        fontsize=10.0, fontweight="bold", color="#373A68",
    )

    if inter_sig:
        ax = fig.subplots(1, 1)
        cells = res_st.get("cell_means") or {}
        n_a, n_b = len(levels_a), len(levels_b)
        x = np.arange(n_a)
        bar_w = min(0.8 / max(1, n_b), 0.34)
        all_tops = []
        all_bots = [0.0]

        for j, bj in enumerate(levels_b):
            offset = (j - (n_b - 1) / 2.0) * bar_w
            means_j = []
            sds_j = []
            lets_j = []
            for ai in levels_a:
                c_obj = cells.get(f"{ai} | {bj}", {})
                mv = float(c_obj.get("mean", 0.0))
                sv = float(c_obj.get("sd", 0.0))
                lc = str(c_obj.get("letter_col", ""))
                lr = str(c_obj.get("letter_row", ""))
                means_j.append(mv)
                sds_j.append(sv)
                lets_j.append(f"{lc}{lr}")
                all_tops.append(mv + sv)
                all_bots.append(mv - sv)

            bars = ax.bar(
                x + offset, means_j, width=bar_w * 0.92, yerr=sds_j, capsize=3.5,
                color=_BAR_PALETTE[j % len(_BAR_PALETTE)], alpha=0.90, label=f"{fb_nm}: {bj}",
            )
            span_est = max(abs(max(all_tops + [1e-3]) - min(all_bots)), 1e-3)
            for b_it, mv, sv, ltxt in zip(bars, means_j, sds_j, lets_j):
                ax.text(
                    b_it.get_x() + b_it.get_width() / 2.0,
                    mv + sv + 0.025 * span_est,
                    f"{mv:.3f}\n{ltxt}",
                    ha="center", va="bottom", fontsize=7.6, fontweight="bold",
                )

        y_max = max(all_tops + [1e-4])
        y_min = min(all_bots)
        span = max(abs(y_max - y_min), abs(y_max) * 0.2, 1e-3)
        ax.set_ylim(min(0.0, y_min - 0.08 * span), y_max + 0.28 * span)
        ax.set_xticks(x)
        ax.set_xticklabels([wrap_axis_label(a) for a in levels_a], fontsize=8.8, fontweight="bold")
        ax.set_xlabel(fa_nm, fontweight="bold")
        ax.set_ylabel(tv, fontweight="bold")
        ax.set_title(
            f"Desdobramento da Interação ({alpha_pct}%) — minúsculas: {fa_nm} em {fb_nm} | MAIÚSCULAS: {fb_nm} em {fa_nm}",
            fontsize=9.0, fontweight="bold",
        )
        ax.legend(frameon=True, fontsize=8.4)
        ax.grid(axis="y", linestyle="--", alpha=0.38)
    else:
        ax1, ax2 = fig.subplots(1, 2)
        for ax, marg_key, fname, col_hex in [
            (ax1, "marginal_a", fa_nm, "#373A68"),
            (ax2, "marginal_b", fb_nm, "#157006"),
        ]:
            marg = res_st.get(marg_key) or {}
            lvs = marg.get("sorted_levels") or []
            ms = [float(marg["means"][l]) for l in lvs]
            sds = [float(marg["sds"][l]) for l in lvs]
            lets = [str(marg["letters"].get(l, "")) for l in lvs]
            xp = np.arange(len(lvs))
            bars = ax.bar(xp, ms, yerr=sds, capsize=4, color=col_hex, alpha=0.9)
            ax.set_xticks(xp)
            ax.set_xticklabels([wrap_axis_label(l) for l in lvs], rotation=18, ha="right", fontsize=8.4, fontweight="bold")
            ax.set_ylabel(tv, fontweight="bold")
            ax.set_title(f"Efeito Principal — {fname} (Tukey {alpha_pct}%)", fontsize=9.2, fontweight="bold")
            y_max = max([m + s for m, s in zip(ms, sds)] + [1e-4])
            y_min = min([m - s for m, s in zip(ms, sds)] + [0.0])
            span = max(abs(y_max - y_min), abs(y_max) * 0.2, 1e-3)
            ax.set_ylim(min(0.0, y_min - 0.08 * span), y_max + 0.25 * span)
            for b_it, mv, sv, lt in zip(bars, ms, sds, lets):
                ax.text(
                    b_it.get_x() + b_it.get_width() / 2.0,
                    mv + sv + 0.03 * span,
                    f"{mv:.3f} ({lt})",
                    ha="center", va="bottom", fontsize=8.2, fontweight="bold",
                )
            ax.grid(axis="y", linestyle="--", alpha=0.38)

    return _save_fig_300dpi(fig, out_path)


def render_within_field_chart(res_f, out_path, img_date=""):
    """Gráfico 300 DPI para 03C Modo 0 (dentro de cada talhão), retornando metadados (variable, field_label)."""
    if not HAS_MPL_ENGINE or not res_f:
        return None
    tv = res_f["variable"]
    flbl = str(res_f.get("field_label", "Talhao"))
    vals = np.asarray(res_f.get("values") or [], dtype=np.float64)
    if vals.size == 0:
        return None

    fig = Figure(figsize=(11.0, 4.6), dpi=300)
    ax1, ax2 = fig.subplots(1, 2)
    fig.suptitle(
        f"GEMAP — Análise de Talhão ({flbl}): {tv}\n"
        f"N = {res_f['N']} | Média = {res_f['mean']:.4f} | Mediana = {res_f['median']:.4f} | CV = {res_f['cv_pct']:.2f}%",
        fontsize=10.0, fontweight="bold", color="#373A68",
    )

    if vals.size >= 3:
        ax1.hist(vals, bins=min(20, max(5, vals.size // 2)), color="#373A68", alpha=0.82, edgecolor="#FFFFFF")
        ax1.axvline(res_f["mean"], color="#B0284B", linestyle="--", linewidth=1.8, label=f"Média ({res_f['mean']:.3f})")
        ax1.axvline(res_f["median"], color="#157006", linestyle="-", linewidth=1.8, label=f"Mediana ({res_f['median']:.3f})")
        ax1.legend(fontsize=8.0)
    else:
        ax1.bar([wrap_axis_label(flbl)], [res_f["mean"]], color="#373A68", width=0.4)
    ax1.set_title("Distribuição Interna do Talhão", fontsize=9.3, fontweight="bold")
    ax1.set_xlabel(tv, fontweight="bold")
    ax1.grid(axis="y", linestyle="--", alpha=0.38)

    z_lbls = ["Baixo", "Médio", "Alto"]
    z_vals = [
        float(res_f.get("pct_baixo", res_f.get("pct_low", 0.0))),
        float(res_f.get("pct_medio", res_f.get("pct_mid", 0.0))),
        float(res_f.get("pct_alto", res_f.get("pct_high", 0.0))),
    ]
    bars = ax2.bar(z_lbls, z_vals, color=["#D32F2F", "#FBC02D", "#2E7D32"], alpha=0.9)
    ax2.set_ylim(0, max(105.0, max(z_vals) + 15.0))
    ax2.set_ylabel("Participação (%)", fontweight="bold")
    ax2.set_title("Zonas de Manejo / Vigor (%)", fontsize=9.3, fontweight="bold")
    for b_it, zv in zip(bars, z_vals):
        ax2.text(b_it.get_x() + b_it.get_width() / 2.0, zv + 2.0, f"{zv:.1f}%", ha="center", va="bottom", fontsize=8.5, fontweight="bold")
    ax2.grid(axis="y", linestyle="--", alpha=0.38)

    saved = _save_fig_300dpi(fig, out_path)
    return {"path": saved, "variable": tv, "field_label": flbl, "mode": "DENTRO_TALHAO"}


def render_between_fields_chart(res_c, out_path, img_date=""):
    """Gráfico 300 DPI para 03C Modo 1 (comparação entre talhões)."""
    if not HAS_MPL_ENGINE or not res_c:
        return None
    tv = res_c["variable"]
    g_ord = list(res_c.get("sorted_groups") or [])
    if not g_ord:
        return None
    spg = res_c.get("group_stats") or res_c.get("stats_per_group") or {}
    means = [float(spg[g]["mean"]) for g in g_ord]
    sds = [float(spg[g]["sd"]) for g in g_ord]
    lets = [str(res_c["letters"].get(g, "")) for g in g_ord]
    x_lbls = [wrap_axis_label(g) for g in g_ord]

    fig = Figure(figsize=(11.4, 4.8), dpi=300)
    ax1, ax2 = fig.subplots(1, 2)
    fig.suptitle(
        f"GEMAP — Comparação Entre Talhões: {tv}\n"
        f"{res_c.get('test_name', '')} | p = {res_c.get('global_p', 1.0):.4f}",
        fontsize=10.0, fontweight="bold", color="#373A68",
    )

    xp = np.arange(len(g_ord))
    bars = ax1.bar(xp, means, yerr=sds, capsize=4, color="#157006", alpha=0.9)
    ax1.set_xticks(xp)
    ax1.set_xticklabels(x_lbls, rotation=22, ha="right", fontsize=8.4, fontweight="bold")
    ax1.set_ylabel(tv, fontweight="bold")
    ax1.set_title("Médias ± DP e Agrupamento", fontsize=9.3, fontweight="bold")
    y_max = max([m + s for m, s in zip(means, sds)] + [1e-4])
    y_min = min([m - s for m, s in zip(means, sds)] + [0.0])
    span = max(abs(y_max - y_min), abs(y_max) * 0.2, 1e-3)
    ax1.set_ylim(min(0.0, y_min - 0.08 * span), y_max + 0.25 * span)
    for b_it, mv, sv, lt in zip(bars, means, sds, lets):
        lbl = f"{mv:.3f}\n({lt})" if lt and lt != "-" else f"{mv:.3f}"
        ax1.text(b_it.get_x() + b_it.get_width() / 2.0, mv + sv + 0.03 * span, lbl, ha="center", va="bottom", fontsize=8.0, fontweight="bold")
    ax1.grid(axis="y", linestyle="--", alpha=0.38)

    box_data = [res_c["groups"][g] for g in g_ord]
    try:
        bp = ax2.boxplot(box_data, tick_labels=x_lbls, patch_artist=True)
    except TypeError:
        bp = ax2.boxplot(box_data, labels=x_lbls, patch_artist=True)
    for patch in bp["boxes"]:
        patch.set_facecolor("#B3E5FC")
        patch.set_edgecolor("#0277BD")
    ax2.tick_params(axis="x", labelrotation=22, labelsize=8.4)
    ax2.set_title("Distribuição (Boxplot por Talhão)", fontsize=9.3, fontweight="bold")
    ax2.grid(axis="y", linestyle="--", alpha=0.38)

    saved = _save_fig_300dpi(fig, out_path)
    return {"path": saved, "variable": tv, "field_label": "", "mode": "ENTRE_TALHOES"}


def render_time_series_chart(res_ts, out_path):
    """Gráfico 300 DPI para 03D (evolução temporal multi-datas + AACVV)."""
    if not HAS_MPL_ENGINE or not res_ts:
        return None
    tv = res_ts["variable"]
    d_sum = res_ts.get("date_summary") or []
    if not d_sum:
        return None

    d_lbls = [d["date_label"] for d in d_sum]
    means = [float(d["mean"]) if math.isfinite(float(d["mean"])) else 0.0 for d in d_sum]
    ses = [float(d.get("se", 0.0)) for d in d_sum]
    d_lets = res_ts.get("date_letters") or {}
    t_sum = res_ts.get("treat_summary") or []

    fig = Figure(figsize=(11.5, 4.9), dpi=300)
    if t_sum:
        ax1, ax2 = fig.subplots(1, 2)
    else:
        ax1 = fig.subplots(1, 1)
        ax2 = None

    fig.suptitle(
        f"GEMAP — Evolução Temporal ({res_ts['n_dates']} datas): {tv}\n"
        f"N unidades = {res_ts['n_units']} | p global = {res_ts.get('global_p', 1.0):.4f}",
        fontsize=10.0, fontweight="bold", color="#373A68",
    )

    xp = np.arange(len(d_lbls))
    if t_sum:
        for i_t, ts_item in enumerate(t_sum):
            curve = ts_item.get("curve") or []
            cy = [float(c["mean"]) if math.isfinite(float(c["mean"])) else np.nan for c in curve]
            cse = [float(c.get("se", 0.0)) for c in curve]
            ax1.errorbar(
                xp[:len(cy)], cy, yerr=cse, marker="o", linewidth=2.0, capsize=3,
                color=_BAR_PALETTE[i_t % len(_BAR_PALETTE)], label=str(ts_item["treat"]),
            )
        ax1.legend(fontsize=7.8, loc="best")
        ax1.set_title("Curvas Temporais por Tratamento", fontsize=9.3, fontweight="bold")
    else:
        ax1.errorbar(xp, means, yerr=ses, marker="o", linewidth=2.2, capsize=4, color="#373A68")
        for x_i, mv, se_v, dl in zip(xp, means, ses, d_lbls):
            lt = d_lets.get(dl, "")
            ax1.text(x_i, mv + se_v + max(0.01, abs(mv) * 0.04), f"{mv:.3f} ({lt})", ha="center", va="bottom", fontsize=8.0, fontweight="bold")
        ax1.set_title("Evolução Média ao Longo das Datas", fontsize=9.3, fontweight="bold")

    ax1.set_xticks(xp)
    ax1.set_xticklabels(d_lbls, rotation=20, ha="right", fontsize=8.4, fontweight="bold")
    ax1.set_ylabel(tv, fontweight="bold")
    ax1.grid(True, linestyle="--", alpha=0.38)

    if ax2 is not None and t_sum:
        trts = [str(it["treat"]) for it in t_sum]
        aacs = [float(it["mean_aacvv"]) for it in t_sum]
        sds = [float(it["sd_aacvv"]) for it in t_sum]
        lets = [str(it.get("letter_aacvv", "")) for it in t_sum]
        xt = np.arange(len(trts))
        bars = ax2.bar(xt, aacs, yerr=sds, capsize=4, color="#157006", alpha=0.9)
        ax2.set_xticks(xt)
        ax2.set_xticklabels([wrap_axis_label(t) for t in trts], rotation=22, ha="right", fontsize=8.2, fontweight="bold")
        ax2.set_ylabel("AACVV (Área Integrada)", fontweight="bold")
        ax2.set_title("Ranking AACVV por Tratamento", fontsize=9.3, fontweight="bold")
        y_max = max([a + s for a, s in zip(aacs, sds)] + [1e-4])
        ax2.set_ylim(0, y_max * 1.24)
        for b_it, av, sv, lt in zip(bars, aacs, sds, lets):
            lbl = f"{av:.2f}\n({lt})" if lt else f"{av:.2f}"
            ax2.text(b_it.get_x() + b_it.get_width() / 2.0, av + sv + y_max * 0.03, lbl, ha="center", va="bottom", fontsize=7.9, fontweight="bold")
        ax2.grid(axis="y", linestyle="--", alpha=0.38)

    saved = _save_fig_300dpi(fig, out_path)
    return {"path": saved, "variable": tv, "field_label": "", "mode": "SERIE_TEMPORAL"}
