# -*- coding: utf-8 -*-
"""Motor gráfico thread-safe (300 DPI) usando exclusivamente Figure + FigureCanvasAgg (sem pyplot).

Formatação numérica pt-BR (vírgula decimal) exclusiva para exibição nos gráficos de relatório (v0.42.1).
"""
import math
import os
import textwrap
import numpy as np

from .assumption_alerts import build_assumption_alerts
from .locale_br import fmt_br, fmt_p_br

try:
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.ticker import FuncFormatter
    HAS_MPL_ENGINE = True
except ImportError:
    Figure = None
    FigureCanvasAgg = None
    FuncFormatter = None
    HAS_MPL_ENGINE = False


_BAR_PALETTE = [
    "#373A68", "#157006", "#B0284B", "#0277BD", "#EF6C00",
    "#6A1B9A", "#00695C", "#C62828", "#558B2F", "#283593",
]


def _br_tick_fmt(val, _pos=None):
    """Formata ticks numéricos de eixos com vírgula decimal pt-BR (sem ruído de zeros)."""
    if val is None:
        return ""
    try:
        fv = float(val)
    except (TypeError, ValueError):
        return str(val)
    if not math.isfinite(fv):
        return ""
    if abs(fv) < 1e-12:
        fv = 0.0
    if abs(fv - round(fv)) < 1e-9 and abs(fv) < 1e9:
        return f"{int(round(fv))}"
    s = f"{fv:.6g}"
    if "e" in s.lower() and abs(fv) >= 1e-4:
        s = f"{fv:.4f}".rstrip("0").rstrip(".")
    return s.replace(".", ",")


def _apply_br_axis_format(ax, x_numeric=False, y_numeric=True):
    if ax is None or FuncFormatter is None:
        return
    if y_numeric:
        ax.yaxis.set_major_formatter(FuncFormatter(_br_tick_fmt))
    if x_numeric:
        ax.xaxis.set_major_formatter(FuncFormatter(_br_tick_fmt))


def _fmt_signed_br(val, decimals=1):
    try:
        fv = float(val)
    except (TypeError, ValueError):
        return "-"
    if not math.isfinite(fv):
        return "-"
    sign = "+" if fv > 0 else ("-" if fv < 0 else "")
    return f"{sign}{fmt_br(abs(fv), decimals)}"


def _fmt_p_eq(p, prefix="p"):
    s = fmt_p_br(p)
    return f"{prefix} {s}" if s.startswith("<") else f"{prefix} = {s}"


def _select_chart_alert_badge(res_dict):
    """Seleciona o alerta de pressuposto mais grave (critical/warning) para selo discreto no rodapé."""
    if not isinstance(res_dict, dict):
        return None
    alerts = res_dict.get("assumption_alerts")
    if not isinstance(alerts, list):
        alerts = build_assumption_alerts(res_dict)
    prio = [a for a in (alerts or []) if isinstance(a, dict) and a.get("level") in ("critical", "warning")]
    if not prio:
        return None
    top = prio[0]
    txt = str(top.get("text") or "").strip()
    if not txt:
        return None
    if len(prio) > 1:
        extra = f" (+{len(prio) - 1} alerta{'s' if len(prio) > 2 else ''})"
    else:
        extra = ""
    max_len = 122 - len(extra)
    if len(txt) > max_len:
        cut = txt[:max_len - 1]
        if " " in cut:
            cut = cut.rsplit(" ", 1)[0]
        txt = cut.rstrip(" ;,:") + "…"
    return {"level": top.get("level", "warning"), "text": txt + extra}


def _format_date_pt(raw_date):
    """Formata data ou intervalo de datas para exibição canônica DD/MM/AAAA (ou DD/MM/AAAA a DD/MM/AAAA)."""
    s = str(raw_date or "").strip()
    if not s:
        return ""
    try:
        from .raster_ops import format_date_display_pt
        return format_date_display_pt(s)
    except Exception:
        pass
    low = s.lower()
    if "_a_" in low:
        idx_a = low.index("_a_")
        p1 = _format_date_pt(s[:idx_a])
        p2 = _format_date_pt(s[idx_a + 3:])
        if p1 and p2:
            return f"{p1} a {p2}"
    digits = "".join(ch for ch in s if ch.isdigit())
    if len(digits) == 6:
        return f"{digits[0:2]}/{digits[2:4]}/20{digits[4:6]}"
    if len(digits) == 8:
        if 1900 <= int(digits[0:4]) <= 2199 and 1 <= int(digits[4:6]) <= 12 and 1 <= int(digits[6:8]) <= 31:
            return f"{digits[6:8]}/{digits[4:6]}/{digits[0:4]}"
        return f"{digits[0:2]}/{digits[2:4]}/{digits[4:8]}"
    return s


def _date_suffix(img_date):
    dt_pt = _format_date_pt(img_date)
    return f" | Data: {dt_pt}" if dt_pt else ""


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


def _save_fig_300dpi(fig, out_path, top_rect=0.91, alert_badge=None):
    if os.path.dirname(out_path):
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
    bottom_rect = 0.0
    if isinstance(alert_badge, dict) and alert_badge.get("text"):
        is_crit = (alert_badge.get("level") == "critical")
        fc = "#FFEBEE" if is_crit else "#FFF8E1"
        ec = "#C62828" if is_crit else "#D97706"
        fg = "#B71C1C" if is_crit else "#92400E"
        fig.text(
            0.5,
            0.012,
            alert_badge["text"],
            ha="center",
            va="bottom",
            fontsize=7.3,
            fontweight="bold",
            color=fg,
            bbox={"boxstyle": "round,pad=0.28", "facecolor": fc, "edgecolor": ec, "linewidth": 0.9},
        )
        bottom_rect = 0.055
    canvas = FigureCanvasAgg(fig)
    fig.tight_layout(rect=[0.0, bottom_rect, 1.0, float(top_rect)])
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

    fig = Figure(figsize=(11.5, 5.0), dpi=300)
    ax1, ax2 = fig.subplots(1, 2)
    hsd_v = res_st.get("hsd_alpha", res_st.get("hsd_5pct", 0.0))
    fig.suptitle(
        f"GEMAP / Agronomia Unioeste — ({res_st['design']}): {tv}{_date_suffix(img_date)}\n"
        f"F = {fmt_br(res_st['f_treat'], 2)} ({_fmt_p_eq(res_st['p_treat'])}) | "
        f"CV = {fmt_br(res_st['cv_pct'], 2)}% | DMS Tukey ({alpha_pct}%) = {fmt_br(hsd_v, 4)}",
        fontsize=10.0, fontweight="bold", color="#373A68",
    )

    x_pos = np.arange(len(t_ord))
    bars = ax1.bar(x_pos, m_ord, yerr=sd_ord, capsize=4, color="#373A68", alpha=0.92)
    ax1.set_xticks(x_pos)
    ax1.set_xticklabels(x_lbls, rotation=22, ha="right", fontsize=8.4, fontweight="bold")
    ax1.set_ylabel(tv, fontweight="bold")
    ax1.set_title(f"Médias ± DP + Tukey-Kramer ({alpha_pct}%)", fontsize=9.4, fontweight="bold")
    ax1.grid(axis="y", linestyle="--", alpha=0.38)
    _apply_br_axis_format(ax1, x_numeric=False, y_numeric=True)

    y_max = max([m + s for m, s in zip(m_ord, sd_ord)] + [1e-4])
    y_min = min([m - s for m, s in zip(m_ord, sd_ord)] + [0.0])
    span = max(abs(y_max - y_min), abs(y_max) * 0.2, 1e-3)
    ax1.set_ylim(min(0.0, y_min - 0.08 * span), y_max + 0.25 * span)

    for bar_item, m_v, s_v, l_txt in zip(bars, m_ord, sd_ord, let_ord):
        ax1.text(
            bar_item.get_x() + bar_item.get_width() / 2.0,
            m_v + s_v + 0.03 * span,
            f"{fmt_br(m_v, 3)}\n({l_txt})",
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
    _apply_br_axis_format(ax2, x_numeric=False, y_numeric=True)

    return _save_fig_300dpi(fig, out_path, alert_badge=_select_chart_alert_badge(res_st))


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
        cv_txt = f"CVa = {fmt_br(res_st.get('cv_a_pct', 0.0), 2)}% | CVb = {fmt_br(res_st.get('cv_b_pct', 0.0), 2)}%"
    else:
        cv_txt = f"CV = {fmt_br(res_st.get('cv_pct', 0.0), 2)}%"

    fig = Figure(figsize=(11.5, 5.2), dpi=300)
    fig.suptitle(
        f"GEMAP / Agronomia Unioeste — ({design}): {tv}{_date_suffix(img_date)}\n"
        f"{_fmt_p_eq(res_st.get('p_a', 1.0), f'p({fa_nm})')} | {_fmt_p_eq(res_st.get('p_b', 1.0), f'p({fb_nm})')} | "
        f"{_fmt_p_eq(res_st.get('p_ab', 1.0), 'p(A×B)')} | {cv_txt}",
        fontsize=9.8, fontweight="bold", color="#373A68",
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
                    f"{fmt_br(mv, 3)}\n{ltxt}",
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
        _apply_br_axis_format(ax, x_numeric=False, y_numeric=True)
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
                    f"{fmt_br(mv, 3)} ({lt})",
                    ha="center", va="bottom", fontsize=8.2, fontweight="bold",
                )
            ax.grid(axis="y", linestyle="--", alpha=0.38)
            _apply_br_axis_format(ax, x_numeric=False, y_numeric=True)

    return _save_fig_300dpi(fig, out_path, alert_badge=_select_chart_alert_badge(res_st))


def _eval_poly_arr(coeffs, x_arr):
    arr = np.asarray(x_arr, dtype=np.float64)
    out = np.zeros_like(arr, dtype=np.float64)
    for c in reversed(coeffs or []):
        out = out * arr + float(c)
    return out


def _draw_single_regression_axes(ax, reg, y_label, x_title="", curve_color="#157006", show_inline_box=True):
    """Desenha painel de regressão polinomial (pontos observados, médias ± DP, curva ajustada e ótimo)."""
    doses = [float(d) for d in (reg.get("doses") or [])]
    dmeans = reg.get("dose_means") or []
    obs_x = [float(x) for x in (reg.get("obs_x") or [])]
    obs_y = [float(y) for y in (reg.get("obs_y") or [])]
    unit = str(reg.get("unit") or "").strip()
    sel_mod = reg.get("selected_model") if isinstance(reg.get("selected_model"), dict) else None
    overall_mean = float(reg.get("overall_mean", 0.0))

    if obs_x and obs_y:
        ax.scatter(
            obs_x, obs_y, s=26, color="#607D8B", alpha=0.38,
            edgecolors="none", zorder=2, label="Observações",
        )

    dm_x = [float(dm["dose"]) for dm in dmeans]
    dm_m = [float(dm["mean"]) for dm in dmeans]
    dm_s = [float(dm.get("sd", 0.0)) for dm in dmeans]
    if dm_x:
        ax.errorbar(
            dm_x, dm_m, yerr=dm_s, fmt="o",
            color="#1F2937", ecolor="#4B5563", elinewidth=1.25,
            capsize=4.0, markersize=6.2, zorder=4, label="Média ± DP",
        )

    x_min = min(doses) if doses else 0.0
    x_max = max(doses) if doses else 1.0
    x_span = max(abs(x_max - x_min), 1.0)
    x_grid = np.linspace(x_min, x_max, 240)

    y_candidates = list(obs_y) + [m + s for m, s in zip(dm_m, dm_s)] + [m - s for m, s in zip(dm_m, dm_s)]
    if sel_mod is not None and sel_mod.get("coeffs"):
        y_grid = _eval_poly_arr(sel_mod["coeffs"], x_grid)
        ax.plot(
            x_grid, y_grid, color=curve_color, linewidth=2.4, zorder=3,
            label=f"Ajuste {sel_mod.get('name', '')}",
        )
        y_candidates.extend([float(np.min(y_grid)), float(np.max(y_grid))])

        opt = sel_mod.get("optimum")
        if isinstance(opt, dict) and opt.get("in_range"):
            xo = float(opt["x_opt"])
            yo = float(opt["y_opt"])
            y_candidates.append(yo)
            ax.axvline(xo, color="#D97706", linestyle=":", linewidth=1.25, alpha=0.85, zorder=2)
            ax.axhline(yo, color="#D97706", linestyle=":", linewidth=1.25, alpha=0.85, zorder=2)
            u_suf = f" {unit}" if unit else ""
            ax.scatter(
                [xo], [yo], marker="*", s=165, color="#F59E0B",
                edgecolors="#78350F", linewidths=0.9, zorder=6,
                label=f"{opt.get('type', 'Ótimo')}: x* = {fmt_br(xo, 2)}{u_suf}",
            )
            # Posiciona rótulo do ponto ótimo sem sair dos limites
            x_rel = (xo - x_min) / x_span
            ha_opt = "right" if x_rel > 0.68 else "left"
            dx_pts = -8 if x_rel > 0.68 else 8
            dy_pts = 8 if opt.get("type") == "Máximo" else -16
            ax.annotate(
                f"x* = {fmt_br(xo, 2)}{u_suf}\nŷ* = {fmt_br(yo, 3)}",
                xy=(xo, yo),
                xytext=(dx_pts, dy_pts),
                textcoords="offset points",
                ha=ha_opt,
                va="bottom" if dy_pts > 0 else "top",
                fontsize=7.6,
                fontweight="bold",
                color="#78350F",
                bbox={"boxstyle": "round,pad=0.24", "facecolor": "#FFFBEB", "edgecolor": "#D97706", "linewidth": 0.9},
                zorder=7,
            )
    else:
        ax.axhline(
            overall_mean, color="#B0284B", linestyle="--", linewidth=2.0, zorder=3,
            label=f"Média geral (ŷ = {fmt_br(overall_mean, 3)})",
        )
        y_candidates.append(overall_mean)

    y_lo = min(y_candidates) if y_candidates else 0.0
    y_hi = max(y_candidates) if y_candidates else 1.0
    y_span = max(abs(y_hi - y_lo), abs(y_hi) * 0.18, 1e-3)
    ax.set_xlim(x_min - 0.06 * x_span, x_max + 0.06 * x_span)
    ax.set_ylim(y_lo - 0.12 * y_span, y_hi + 0.28 * y_span)

    if len(doses) <= 8:
        ax.set_xticks(doses)

    x_lbl = x_title or "Dose"
    if unit and f"({unit})" not in x_lbl:
        x_lbl = f"{x_lbl} ({unit})"
    ax.set_xlabel(x_lbl, fontweight="bold", fontsize=8.8)
    ax.set_ylabel(y_label, fontweight="bold", fontsize=8.8)
    ax.grid(True, linestyle="--", alpha=0.35)
    _apply_br_axis_format(ax, x_numeric=True, y_numeric=True)

    if show_inline_box:
        lines = []
        if sel_mod is not None:
            lines.append(sel_mod.get("equation_pt", ""))
            lines.append(
                f"R² = {fmt_br(sel_mod.get('r2', 0.0), 4)} | R² aj. = {fmt_br(sel_mod.get('r2_adj', 0.0), 4)} | "
                f"{_fmt_p_eq(sel_mod.get('p_val', 1.0))}"
            )
            lof = sel_mod.get("lack_of_fit")
            if isinstance(lof, dict):
                lines.append(f"Desvio da Reg.: F = {fmt_br(lof.get('f_val', 0.0), 2)} ({_fmt_p_eq(lof.get('p_val', 1.0))})")
            opt = sel_mod.get("optimum")
            if isinstance(opt, dict) and not opt.get("in_range"):
                u_suf = f" {unit}" if unit else ""
                lines.append(f"{opt.get('type', 'Ótimo')} est.: {fmt_br(opt.get('x_opt'), 2)}{u_suf} (fora da faixa)")
        else:
            lines.append(f"Nenhum grau significativo (ŷ = {fmt_br(overall_mean, 4)})")
        ax.text(
            0.02, 0.97, "\n".join(lines),
            transform=ax.transAxes, ha="left", va="top",
            fontsize=7.6, fontweight="bold", color="#1F2937",
            bbox={"boxstyle": "round,pad=0.32", "facecolor": "#FFFFFF", "edgecolor": "#CBD5E1", "alpha": 0.93},
            zorder=8,
        )

    ax.legend(fontsize=7.6, loc="lower right" if show_inline_box else "best", framealpha=0.92)


def render_polynomial_regression_chart(res_st, out_path, img_date=""):
    """Gráfico 300 DPI para regressão polinomial unifatorial (DIC, DBC, DQL) com curva ajustada, ótimo e painel resumo."""
    if not HAS_MPL_ENGINE or not res_st:
        return None
    reg = res_st.get("regression") if isinstance(res_st.get("regression"), dict) else None
    if not reg or not reg.get("applicable"):
        return render_unifactor_chart(res_st, out_path, img_date=img_date)

    tv = str(res_st.get("variable", "Variável"))
    design = str(res_st.get("design", "DBC"))
    sel_mod = reg.get("selected_model") if isinstance(reg.get("selected_model"), dict) else None
    unit = str(reg.get("unit") or res_st.get("dose_unit") or "").strip()

    fig = Figure(figsize=(11.6, 5.4), dpi=300)
    ax, ax_info = fig.subplots(1, 2, gridspec_kw={"width_ratios": [2.55, 1.25]})
    ax_info.axis("off")

    fig.suptitle(
        f"GEMAP / Agronomia Unioeste — Regressão Polinomial ({design}): {tv}{_date_suffix(img_date)}\n"
        f"ANOVA Trat.: F = {fmt_br(res_st.get('f_treat', 0.0), 2)} ({_fmt_p_eq(res_st.get('p_treat', 1.0))}) | "
        f"CV = {fmt_br(res_st.get('cv_pct', 0.0), 2)}% | N = {res_st.get('N', 0)} | GL Erro = {reg.get('anova_df_err', res_st.get('df_err', 0))}",
        fontsize=9.8, fontweight="bold", color="#373A68",
    )

    _draw_single_regression_axes(
        ax, reg, y_label=tv, x_title="Dose", curve_color="#157006", show_inline_box=False,
    )
    ax.set_title("Curva de Resposta Ajustada (Médias ± DP e Observações)", fontsize=9.2, fontweight="bold", color="#1F2937")

    # Painel lateral estruturado (zero sobreposição com a curva)
    y_cur = 0.98
    ax_info.text(
        0.02, y_cur, "RESUMO DA REGRESSÃO",
        transform=ax_info.transAxes, ha="left", va="top",
        fontsize=8.8, fontweight="bold", color="#FFFFFF",
        bbox={"boxstyle": "round,pad=0.35", "facecolor": "#373A68", "edgecolor": "#373A68"},
    )
    y_cur -= 0.11

    if sel_mod is not None:
        eq_wrapped = "\n".join(textwrap.wrap(str(sel_mod.get("equation_pt", "")), width=33))
        ax_info.text(
            0.02, y_cur, f"Modelo Selecionado:\n{sel_mod.get('name', '')}",
            transform=ax_info.transAxes, ha="left", va="top",
            fontsize=8.3, fontweight="bold", color="#157006",
        )
        y_cur -= 0.11
        ax_info.text(
            0.02, y_cur, eq_wrapped,
            transform=ax_info.transAxes, ha="left", va="top",
            fontsize=8.1, fontweight="bold", color="#111827",
            bbox={"boxstyle": "round,pad=0.30", "facecolor": "#F1F5F9", "edgecolor": "#94A3B8", "linewidth": 0.8},
        )
        n_eq_lines = eq_wrapped.count("\n") + 1
        y_cur -= (0.065 * n_eq_lines + 0.055)

        metrics_lines = [
            f"R² (Trat.): {fmt_br(sel_mod.get('r2', 0.0), 4)}",
            f"R² ajustado: {fmt_br(sel_mod.get('r2_adj', 0.0), 4)}",
            f"RMSE: {fmt_br(sel_mod.get('rmse', 0.0), 4)}",
            f"Teste F ({sel_mod.get('degree')}º): F = {fmt_br(sel_mod.get('f_val', 0.0), 2)} ({_fmt_p_eq(sel_mod.get('p_val', 1.0))})",
        ]
        lof = sel_mod.get("lack_of_fit")
        if isinstance(lof, dict):
            metrics_lines.append(
                f"Desvio (LOF): F = {fmt_br(lof.get('f_val', 0.0), 2)} ({_fmt_p_eq(lof.get('p_val', 1.0))})"
            )
        else:
            metrics_lines.append("Desvio (LOF): saturado (GL = 0)")
        ax_info.text(
            0.02, y_cur, "\n".join(metrics_lines),
            transform=ax_info.transAxes, ha="left", va="top",
            fontsize=7.8, color="#1F2937", linespacing=1.35,
        )
        y_cur -= 0.28

        opt = sel_mod.get("optimum")
        if isinstance(opt, dict):
            u_suf = f" {unit}" if unit else ""
            in_rng = bool(opt.get("in_range"))
            bg_o = "#ECFDF5" if in_rng else "#FFF8E1"
            ec_o = "#157006" if in_rng else "#D97706"
            fg_o = "#14532D" if in_rng else "#92400E"
            opt_txt = (
                f"Ponto de {opt.get('type', 'Ótimo')}:\n"
                f"x* = {fmt_br(opt.get('x_opt'), 2)}{u_suf}\n"
                f"ŷ* = {fmt_br(opt.get('y_opt'), 4)}"
                + ("" if in_rng else "\n(fora da faixa testada)")
            )
            ax_info.text(
                0.02, y_cur, opt_txt,
                transform=ax_info.transAxes, ha="left", va="top",
                fontsize=7.9, fontweight="bold", color=fg_o,
                bbox={"boxstyle": "round,pad=0.30", "facecolor": bg_o, "edgecolor": ec_o, "linewidth": 0.9},
            )
            y_cur -= (0.20 if in_rng else 0.23)
    else:
        ax_info.text(
            0.02, y_cur,
            f"Nenhum modelo polinomial\nsignificativo (α = {fmt_br(float(res_st.get('alpha', 0.05)) * 100.0, 0)}%).\n\n"
            f"Adotar média geral:\nŷ = {fmt_br(reg.get('overall_mean', 0.0), 4)}",
            transform=ax_info.transAxes, ha="left", va="top",
            fontsize=8.2, fontweight="bold", color="#991B1B",
            bbox={"boxstyle": "round,pad=0.35", "facecolor": "#FEF2F2", "edgecolor": "#DC2626", "linewidth": 0.85},
        )
        y_cur -= 0.34

    # Mini tabela comparativa dos graus avaliados
    mods = reg.get("models") or []
    if mods and y_cur > 0.08:
        tbl_lines = ["Graus testados (ANOVA Reg.):"]
        for m in mods:
            mark = "★ " if (sel_mod and m.get("degree") == sel_mod.get("degree")) else "  "
            tbl_lines.append(
                f"{mark}{m.get('degree')}º: R²={fmt_br(m.get('r2', 0.0), 3)} | {_fmt_p_eq(m.get('p_val', 1.0))}"
            )
        ax_info.text(
            0.02, max(0.02, y_cur), "\n".join(tbl_lines),
            transform=ax_info.transAxes, ha="left", va="top",
            fontsize=7.4, color="#334155", linespacing=1.32,
            bbox={"boxstyle": "round,pad=0.28", "facecolor": "#F8FAFC", "edgecolor": "#CBD5E1", "linewidth": 0.7},
        )

    return _save_fig_300dpi(fig, out_path, top_rect=0.88, alert_badge=_select_chart_alert_badge(res_st))


def _draw_multicurve_axes(ax, slice_map, y_label, x_title, unit="", show_legend=True):
    """Desenha múltiplas curvas polinomiais (desdobramento de interação) em um único eixo."""
    all_x, all_y = [], []
    legend_entries = []
    for idx, (lvl_key, reg) in enumerate(slice_map.items()):
        col = _BAR_PALETTE[idx % len(_BAR_PALETTE)]
        doses = [float(d) for d in (reg.get("doses") or [])]
        dmeans = reg.get("dose_means") or []
        if not doses or not dmeans:
            continue
        all_x.extend(doses)
        dm_x = [float(dm["dose"]) for dm in dmeans]
        dm_m = [float(dm["mean"]) for dm in dmeans]
        dm_s = [float(dm.get("sd", 0.0)) for dm in dmeans]
        all_y.extend([m + s for m, s in zip(dm_m, dm_s)] + [m - s for m, s in zip(dm_m, dm_s)])

        ax.errorbar(
            dm_x, dm_m, yerr=dm_s, fmt="o", color=col, ecolor=col,
            elinewidth=1.0, alpha=0.82, capsize=3.0, markersize=5.2, zorder=4,
        )

        x_grid = np.linspace(min(doses), max(doses), 200)
        sel_mod = reg.get("selected_model") if isinstance(reg.get("selected_model"), dict) else None
        if sel_mod is not None and sel_mod.get("coeffs"):
            y_grid = _eval_poly_arr(sel_mod["coeffs"], x_grid)
            all_y.extend([float(np.min(y_grid)), float(np.max(y_grid))])
            short_lbl = f"{lvl_key}: {sel_mod.get('degree')}º (R²={fmt_br(sel_mod.get('r2', 0.0), 3)})"
            ax.plot(x_grid, y_grid, color=col, linewidth=2.1, zorder=3, label=short_lbl)
            opt = sel_mod.get("optimum")
            if isinstance(opt, dict) and opt.get("in_range"):
                ax.scatter(
                    [float(opt["x_opt"])], [float(opt["y_opt"])],
                    marker="*", s=125, color=col, edgecolors="#111827", linewidths=0.7, zorder=6,
                )
            legend_entries.append((col, str(lvl_key), sel_mod, reg))
        else:
            gm = float(reg.get("overall_mean", 0.0))
            all_y.append(gm)
            short_lbl = f"{lvl_key}: NS (ŷ={fmt_br(gm, 3)})"
            ax.plot([min(doses), max(doses)], [gm, gm], color=col, linestyle="--", linewidth=1.6, zorder=3, label=short_lbl)
            legend_entries.append((col, str(lvl_key), None, reg))

    if all_x and all_y:
        x_lo, x_hi = min(all_x), max(all_x)
        x_sp = max(abs(x_hi - x_lo), 1.0)
        y_lo, y_hi = min(all_y), max(all_y)
        y_sp = max(abs(y_hi - y_lo), abs(y_hi) * 0.18, 1e-3)
        ax.set_xlim(x_lo - 0.06 * x_sp, x_hi + 0.06 * x_sp)
        ax.set_ylim(y_lo - 0.12 * y_sp, y_hi + 0.24 * y_sp)
        uniq_x = sorted(set(all_x))
        if len(uniq_x) <= 8:
            ax.set_xticks(uniq_x)

    x_lbl = x_title or "Dose"
    if unit and f"({unit})" not in x_lbl:
        x_lbl = f"{x_lbl} ({unit})"
    ax.set_xlabel(x_lbl, fontweight="bold", fontsize=8.6)
    ax.set_ylabel(y_label, fontweight="bold", fontsize=8.6)
    ax.grid(True, linestyle="--", alpha=0.35)
    _apply_br_axis_format(ax, x_numeric=True, y_numeric=True)
    if show_legend and legend_entries:
        ax.legend(fontsize=7.3, loc="best", framealpha=0.92)
    return legend_entries


def render_factorial_regression_chart(res_st, out_path, img_date=""):
    """Gráfico 300 DPI para Fatorial Duplo e Parcelas Subdivididas com 1 ou 2 fatores quantitativos."""
    if not HAS_MPL_ENGINE or not res_st:
        return None
    reg_eff = res_st.get("regression_effects") if isinstance(res_st.get("regression_effects"), dict) else {}
    main_a = reg_eff.get("main_A") if isinstance(reg_eff.get("main_A"), dict) and reg_eff["main_A"].get("applicable") else None
    main_b = reg_eff.get("main_B") if isinstance(reg_eff.get("main_B"), dict) and reg_eff["main_B"].get("applicable") else None
    a_in_b = {
        k: v for k, v in (reg_eff.get("A_within_B") or {}).items()
        if isinstance(v, dict) and v.get("applicable")
    }
    b_in_a = {
        k: v for k, v in (reg_eff.get("B_within_A") or {}).items()
        if isinstance(v, dict) and v.get("applicable")
    }

    if not (main_a or main_b or a_in_b or b_in_a):
        return render_factorial_or_splitplot_chart(res_st, out_path, img_date=img_date)

    tv = str(res_st.get("variable", "Variável"))
    design = str(res_st.get("design", "FATORIAL"))
    fa_nm = str(res_st.get("factor_a_name", "Fator A"))
    fb_nm = str(res_st.get("factor_b_name", "Fator B"))
    fa_unit = str(res_st.get("factor_a_unit") or "").strip()
    fb_unit = str(res_st.get("factor_b_unit") or "").strip()
    alpha_pct = int(round(float(res_st.get("alpha", 0.05)) * 100))

    if "SPLITPLOT" in design:
        cv_txt = f"CVa = {fmt_br(res_st.get('cv_a_pct', 0.0), 2)}% | CVb = {fmt_br(res_st.get('cv_b_pct', 0.0), 2)}%"
    else:
        cv_txt = f"CV = {fmt_br(res_st.get('cv_pct', 0.0), 2)}%"

    suptitle_txt = (
        f"GEMAP / Agronomia Unioeste — Regressão ({design}): {tv}{_date_suffix(img_date)}\n"
        f"{_fmt_p_eq(res_st.get('p_a', 1.0), f'p({fa_nm})')} | {_fmt_p_eq(res_st.get('p_b', 1.0), f'p({fb_nm})')} | "
        f"{_fmt_p_eq(res_st.get('p_ab', 1.0), 'p(A×B)')} | {cv_txt}"
    )

    # Caso 1: Interação significativa com 1 fator quantitativo -> curva multi-nível + painel de equações sem colisão
    if bool(a_in_b) ^ bool(b_in_a):
        slice_map = a_in_b if a_in_b else b_in_a
        q_name = fa_nm if a_in_b else fb_nm
        o_name = fb_nm if a_in_b else fa_nm
        q_unit = fa_unit if a_in_b else fb_unit

        fig = Figure(figsize=(11.8, 5.5), dpi=300)
        fig.suptitle(suptitle_txt, fontsize=9.6, fontweight="bold", color="#373A68")
        ax, ax_eq = fig.subplots(1, 2, gridspec_kw={"width_ratios": [2.45, 1.45]})
        ax_eq.axis("off")

        entries = _draw_multicurve_axes(ax, slice_map, y_label=tv, x_title=q_name, unit=q_unit, show_legend=False)
        ax.set_title(
            f"Desdobramento da Interação — {q_name} dentro de cada nível de {o_name}",
            fontsize=9.1, fontweight="bold", color="#1F2937",
        )

        y_cur = 0.98
        ax_eq.text(
            0.02, y_cur, f"EQUAÇÕES ({q_name} EM {o_name})",
            transform=ax_eq.transAxes, ha="left", va="top",
            fontsize=8.2, fontweight="bold", color="#FFFFFF",
            bbox={"boxstyle": "round,pad=0.32", "facecolor": "#373A68", "edgecolor": "#373A68"},
        )
        y_cur -= 0.11
        n_ent = max(1, len(entries))
        step = min(0.22, 0.86 / float(n_ent))
        f_sz = 7.5 if n_ent <= 4 else 6.8
        u_suf = f" {q_unit}" if q_unit else ""

        for col, lvl_key, sel_mod, reg in entries:
            if y_cur < 0.04:
                break
            if sel_mod is not None:
                eq_s = textwrap.fill(str(sel_mod.get("equation_pt", "")), width=35)
                opt = sel_mod.get("optimum")
                opt_s = ""
                if isinstance(opt, dict):
                    rng_s = "" if opt.get("in_range") else " [extrap.]"
                    opt_s = f" | x*={fmt_br(opt.get('x_opt'), 1)}{u_suf}{rng_s}"
                txt_block = (
                    f"■ {o_name}: {lvl_key} — {sel_mod.get('name', '')}\n"
                    f"  {eq_s}\n"
                    f"  R² = {fmt_br(sel_mod.get('r2', 0.0), 3)} | {_fmt_p_eq(sel_mod.get('p_val', 1.0))}{opt_s}"
                )
            else:
                txt_block = (
                    f"■ {o_name}: {lvl_key} — NS\n"
                    f"  Média geral: ŷ = {fmt_br(reg.get('overall_mean', 0.0), 4)}"
                )
            ax_eq.text(
                0.02, y_cur, txt_block,
                transform=ax_eq.transAxes, ha="left", va="top",
                fontsize=f_sz, fontweight="bold", color=col, linespacing=1.25,
                bbox={"boxstyle": "round,pad=0.25", "facecolor": "#F8FAFC", "edgecolor": col, "linewidth": 0.85},
            )
            y_cur -= step

        return _save_fig_300dpi(fig, out_path, top_rect=0.88, alert_badge=_select_chart_alert_badge(res_st))

    # Caso 2: Interação significativa com AMBOS fatores quantitativos -> 1x2 multi-curvas
    if a_in_b and b_in_a:
        fig = Figure(figsize=(12.6, 5.4), dpi=300)
        fig.suptitle(suptitle_txt, fontsize=9.6, fontweight="bold", color="#373A68")
        ax1, ax2 = fig.subplots(1, 2)
        _draw_multicurve_axes(ax1, a_in_b, y_label=tv, x_title=fa_nm, unit=fa_unit, show_legend=True)
        ax1.set_title(f"{fa_nm} dentro de {fb_nm}", fontsize=9.1, fontweight="bold")
        _draw_multicurve_axes(ax2, b_in_a, y_label=tv, x_title=fb_nm, unit=fb_unit, show_legend=True)
        ax2.set_title(f"{fb_nm} dentro de {fa_nm}", fontsize=9.1, fontweight="bold")
        return _save_fig_300dpi(fig, out_path, top_rect=0.88, alert_badge=_select_chart_alert_badge(res_st))

    # Caso 3 e 4: Interação NS -> 1x2 (regressão para fator quantitativo, barras Tukey para qualitativo)
    fig = Figure(figsize=(12.0, 5.3), dpi=300)
    fig.suptitle(suptitle_txt, fontsize=9.6, fontweight="bold", color="#373A68")
    ax1, ax2 = fig.subplots(1, 2)

    panel_specs = [
        (ax1, main_a, "marginal_a", fa_nm, fa_unit, "#373A68"),
        (ax2, main_b, "marginal_b", fb_nm, fb_unit, "#157006"),
    ]
    for ax, reg_main, marg_key, fname, funit, col_hex in panel_specs:
        if reg_main is not None:
            _draw_single_regression_axes(
                ax, reg_main, y_label=tv, x_title=fname, curve_color=col_hex, show_inline_box=True,
            )
            ax.set_title(f"Efeito Principal — {fname} (Regressão Polinomial)", fontsize=9.1, fontweight="bold")
        else:
            marg = res_st.get(marg_key) or {}
            lvs = marg.get("sorted_levels") or []
            ms = [float(marg["means"][l]) for l in lvs]
            sds = [float(marg["sds"][l]) for l in lvs]
            lets = [str(marg["letters"].get(l, "")) for l in lvs]
            xp = np.arange(len(lvs))
            bars = ax.bar(xp, ms, yerr=sds, capsize=4, color=col_hex, alpha=0.90)
            ax.set_xticks(xp)
            ax.set_xticklabels([wrap_axis_label(l) for l in lvs], rotation=18, ha="right", fontsize=8.4, fontweight="bold")
            ax.set_ylabel(tv, fontweight="bold")
            ax.set_title(f"Efeito Principal — {fname} (Tukey {alpha_pct}%)", fontsize=9.1, fontweight="bold")
            y_max = max([m + s for m, s in zip(ms, sds)] + [1e-4])
            y_min = min([m - s for m, s in zip(ms, sds)] + [0.0])
            span = max(abs(y_max - y_min), abs(y_max) * 0.2, 1e-3)
            ax.set_ylim(min(0.0, y_min - 0.08 * span), y_max + 0.25 * span)
            for b_it, mv, sv, lt in zip(bars, ms, sds, lets):
                ax.text(
                    b_it.get_x() + b_it.get_width() / 2.0,
                    mv + sv + 0.03 * span,
                    f"{fmt_br(mv, 3)} ({lt})",
                    ha="center", va="bottom", fontsize=8.1, fontweight="bold",
                )
            ax.grid(axis="y", linestyle="--", alpha=0.38)
            _apply_br_axis_format(ax, x_numeric=False, y_numeric=True)

    return _save_fig_300dpi(fig, out_path, top_rect=0.88, alert_badge=_select_chart_alert_badge(res_st))


def render_within_field_chart(res_f, out_path, img_date=""):
    """Gráfico 300 DPI para 03C Modo 0 (dentro de cada talhão), com distribuição real de sub-blocos e painel Gi*/ML."""
    if not HAS_MPL_ENGINE or not res_f:
        return None
    tv = res_f["variable"]
    flbl = str(res_f.get("field_label", "Talhao"))
    vals = np.asarray(res_f.get("values") or [], dtype=np.float64)
    vals = vals[np.isfinite(vals)]
    if vals.size == 0:
        return None

    hs = res_f.get("hotspot_summary") if isinstance(res_f.get("hotspot_summary"), dict) else None
    ml = res_f.get("ml_summary") if isinstance(res_f.get("ml_summary"), dict) else None
    has_third = bool(hs or (ml and ml.get("clusters")))

    if has_third:
        fig = Figure(figsize=(13.2, 4.9), dpi=300)
        ax1, ax2, ax3 = fig.subplots(1, 3)
    else:
        fig = Figure(figsize=(11.2, 4.8), dpi=300)
        ax1, ax2 = fig.subplots(1, 2)
        ax3 = None

    n_sp = int(res_f.get("n_spatial_cells") or 0)
    n_txt = f"N = {res_f['N']} ({n_sp} sub-blocos)" if (res_f["N"] == 1 and n_sp >= 4) else f"N = {res_f['N']}"
    moran_i = res_f.get("moran_i")
    moran_txt = f" | Moran's I = {fmt_br(moran_i, 2)}" if (moran_i is not None and math.isfinite(float(moran_i))) else ""

    fig.suptitle(
        f"GEMAP — Análise de Talhão ({flbl}): {tv}{_date_suffix(img_date)}\n"
        f"{n_txt} | Média = {fmt_br(res_f['mean'], 4)} | Mediana = {fmt_br(res_f['median'], 4)} | "
        f"CV = {fmt_br(res_f['cv_pct'], 2)}% | IUD = {fmt_br(res_f.get('iud_pct', 0.0), 1)}%{moran_txt}",
        fontsize=9.6, fontweight="bold", color="#373A68",
    )

    if vals.size >= 3:
        ax1.hist(vals, bins=min(20, max(5, vals.size // 2)), color="#373A68", alpha=0.82, edgecolor="#FFFFFF")
        ax1.axvline(res_f["mean"], color="#B0284B", linestyle="--", linewidth=1.8, label=f"Média ({fmt_br(res_f['mean'], 3)})")
        ax1.axvline(res_f["median"], color="#157006", linestyle="-", linewidth=1.8, label=f"Mediana ({fmt_br(res_f['median'], 3)})")
        ax1.legend(fontsize=7.8)
        _apply_br_axis_format(ax1, x_numeric=True, y_numeric=True)
    else:
        ax1.bar([wrap_axis_label(flbl)], [res_f["mean"]], color="#373A68", width=0.4)
        _apply_br_axis_format(ax1, x_numeric=False, y_numeric=True)
    ax1.set_title(
        "Distribuição Interna (Sub-blocos)" if (res_f["N"] == 1 and vals.size >= 4) else "Distribuição Interna do Talhão",
        fontsize=9.1, fontweight="bold",
    )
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
    ax2.set_title("Zonas de Manejo / Vigor (%)", fontsize=9.1, fontweight="bold")
    for b_it, zv in zip(bars, z_vals):
        ax2.text(b_it.get_x() + b_it.get_width() / 2.0, zv + 2.0, f"{fmt_br(zv, 1)}%", ha="center", va="bottom", fontsize=8.4, fontweight="bold")
    ax2.grid(axis="y", linestyle="--", alpha=0.38)
    _apply_br_axis_format(ax2, x_numeric=False, y_numeric=True)

    if ax3 is not None:
        if hs:
            h_lbls = ["Mancha\nCrítica (Gi*)", "Sem Padrão\n/ Ruído", "Núcleo\nAlto (Gi*)"]
            h_vals = [
                float(hs.get("pct_coldspot_total", 0.0)),
                float(hs.get("pct_neutral", 0.0)),
                float(hs.get("pct_hotspot_total", 0.0)),
            ]
            hb = ax3.bar(h_lbls, h_vals, color=["#B71C1C", "#B0BEC5", "#1B5E20"], alpha=0.92)
            ax3.set_ylim(0, max(105.0, max(h_vals) + 16.0))
            ax3.set_ylabel("Área (%)", fontweight="bold")
            ax3.set_title("Manchas Espaciais (Getis-Ord Gi*)", fontsize=9.1, fontweight="bold")
            for b_it, hv in zip(hb, h_vals):
                ax3.text(b_it.get_x() + b_it.get_width() / 2.0, hv + 2.0, f"{fmt_br(hv, 1)}%", ha="center", va="bottom", fontsize=8.2, fontweight="bold")
            ax3.grid(axis="y", linestyle="--", alpha=0.38)
            _apply_br_axis_format(ax3, x_numeric=False, y_numeric=True)
        elif ml and ml.get("clusters"):
            cl_list = ml["clusters"]
            cl_lbls = [f"Z{c['cluster_id']}" for c in cl_list]
            cl_pcts = [float(c["pct_area"]) for c in cl_list]
            cl_cols = [str(c.get("color", "#373A68")) for c in cl_list]
            mb = ax3.bar(cl_lbls, cl_pcts, color=cl_cols, alpha=0.92)
            ax3.set_ylim(0, max(105.0, max(cl_pcts) + 16.0))
            ax3.set_ylabel("Área (%)", fontweight="bold")
            ax3.set_title(f"Zonas ML K-Means++ (k={ml.get('k_selected', len(cl_list))}, Sil={fmt_br(ml.get('silhouette', 0.0), 2)})", fontsize=8.8, fontweight="bold")
            for b_it, pv, c_it in zip(mb, cl_pcts, cl_list):
                ax3.text(b_it.get_x() + b_it.get_width() / 2.0, pv + 2.0, f"{fmt_br(pv, 1)}%\n({fmt_br(c_it['mean'], 2)})", ha="center", va="bottom", fontsize=7.6, fontweight="bold")
            ax3.grid(axis="y", linestyle="--", alpha=0.38)
            _apply_br_axis_format(ax3, x_numeric=False, y_numeric=True)

    saved = _save_fig_300dpi(fig, out_path, top_rect=0.88, alert_badge=_select_chart_alert_badge(res_f))
    return {"path": saved, "variable": tv, "field_label": flbl, "mode": "DENTRO_TALHAO"}


def render_between_fields_chart(res_c, out_path, img_date=""):
    """Gráfico 300 DPI em layout 2×2 para 03C Modo 1 (comparação profunda entre talhões):
    (a) Médias ± DP + letras + Δ% vs líder;
    (b) Distribuição real (Boxplot de feições/sub-blocos ou Faixa P10–P90 + Mediana);
    (c) Zonas 100% empilhadas (Baixo/Médio/Alto) + χ²/V (ou Prioridade);
    (d) Quadrante Agronômico Vigor Médio × Uniformidade (IUD%) com bolhas de Area_ha."""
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
    gaps = [spg[g].get("gap_to_best_pct") for g in g_ord]
    x_lbls = [wrap_axis_label(g, width=14) for g in g_ord]
    xp = np.arange(len(g_ord))

    fig = Figure(figsize=(12.2, 7.8), dpi=300)
    (ax1, ax2), (ax3, ax4) = fig.subplots(2, 2)

    eps_sq = res_c.get("epsilon_sq")
    eps_txt = f" | ε² = {fmt_br(eps_sq, 3)}" if (eps_sq is not None and float(eps_sq) > 0.0) else ""
    basis = str(res_c.get("sampling_basis") or "")
    basis_lbl = (
        "Sub-blocos Intra-Talhão"
        if basis == "SUBBLOCOS_ESPACIAIS_INTRATALHAO"
        else ("Zonas χ² (N=1)" if basis == "ZONAS_CHI2_VETOR" else "")
    )
    basis_txt = f" | Base: {basis_lbl}" if basis_lbl else ""

    fig.suptitle(
        f"GEMAP — Comparação Entre Talhões: {tv}{_date_suffix(img_date)}\n"
        f"{res_c.get('test_name', '')} | {_fmt_p_eq(res_c.get('global_p', 1.0))}{eps_txt}{basis_txt}",
        fontsize=9.8, fontweight="bold", color="#373A68",
    )

    # (a) Médias ± DP + Letras + Δ% vs líder
    bars = ax1.bar(xp, means, yerr=sds, capsize=4, color="#157006", alpha=0.90)
    ax1.set_xticks(xp)
    ax1.set_xticklabels(x_lbls, rotation=22, ha="right", fontsize=8.0, fontweight="bold")
    ax1.set_ylabel(tv, fontweight="bold")
    ax1.set_title("(a) Ranking de Vigor: Médias ± DP, Letras e Δ% vs Líder", fontsize=9.0, fontweight="bold")
    y_max = max([m + s for m, s in zip(means, sds)] + [0.0])
    y_min = min([m - s for m, s in zip(means, sds)] + [0.0])
    span = max(abs(y_max - y_min), max(abs(y_max), abs(y_min)) * 0.2, 1e-3)
    if y_min < 0.0:
        ax1.axhline(0.0, color="#607D8B", linewidth=0.9, alpha=0.75)
    y_lo_ax1 = (y_min - 0.34 * span) if y_min < 0.0 else min(0.0, y_min - 0.08 * span)
    y_hi_ax1 = (y_max + 0.32 * span) if y_max > 0.0 else max(0.0, y_max + 0.14 * span)
    ax1.set_ylim(y_lo_ax1, y_hi_ax1)
    for b_it, mv, sv, lt, gp in zip(bars, means, sds, lets, gaps):
        let_part = f" ({lt})" if (lt and lt != "-") else ""
        gap_part = f"\n{_fmt_signed_br(gp, 1)}%" if (gp is not None and abs(float(gp)) >= 0.05) else ("\nLíder" if gp is not None else "")
        cx_bar = b_it.get_x() + b_it.get_width() / 2.0
        if mv < 0.0:
            ax1.text(
                cx_bar,
                mv - sv - 0.03 * span,
                f"{fmt_br(mv, 3)}{let_part}{gap_part}",
                ha="center", va="top", fontsize=7.3, fontweight="bold",
            )
        else:
            ax1.text(
                cx_bar,
                mv + sv + 0.03 * span,
                f"{fmt_br(mv, 3)}{let_part}{gap_part}",
                ha="center", va="bottom", fontsize=7.3, fontweight="bold",
            )
    ax1.grid(axis="y", linestyle="--", alpha=0.38)
    _apply_br_axis_format(ax1, x_numeric=False, y_numeric=True)

    # (b) Distribuição real (Boxplot de feições/sub-blocos ou Faixa P10–P90 + Mediana)
    box_data = [res_c["groups"][g] for g in g_ord]
    has_real_box = all(len(d) >= 2 for d in box_data)
    if has_real_box:
        try:
            bp = ax2.boxplot(box_data, tick_labels=x_lbls, patch_artist=True)
        except TypeError:
            bp = ax2.boxplot(box_data, labels=x_lbls, patch_artist=True)
        for patch in bp["boxes"]:
            patch.set_facecolor("#B3E5FC")
            patch.set_edgecolor("#0277BD")
        for med_ln in bp["medians"]:
            med_ln.set_color("#B0284B")
            med_ln.set_linewidth(1.8)
        ax2.tick_params(axis="x", labelrotation=22, labelsize=8.0)
        b_ttl = (
            "(b) Distribuição Interna (Sub-blocos por Talhão)"
            if basis == "SUBBLOCOS_ESPACIAIS_INTRATALHAO"
            else "(b) Distribuição por Talhão (Boxplot)"
        )
        ax2.set_title(b_ttl, fontsize=9.0, fontweight="bold")
    else:
        p10s = [float(spg[g].get("p10", spg[g]["min"])) for g in g_ord]
        p25s = [float(spg[g].get("p25", spg[g]["median"])) for g in g_ord]
        mdns = [float(spg[g].get("median", spg[g]["mean"])) for g in g_ord]
        p75s = [float(spg[g].get("p75", spg[g]["median"])) for g in g_ord]
        p90s = [float(spg[g].get("p90", spg[g]["max"])) for g in g_ord]
        for idx_g in range(len(g_ord)):
            ax2.plot([xp[idx_g], xp[idx_g]], [p10s[idx_g], p90s[idx_g]], color="#0277BD", linewidth=1.8)
            ax2.plot([xp[idx_g], xp[idx_g]], [p25s[idx_g], p75s[idx_g]], color="#0277BD", linewidth=7.0, alpha=0.55)
            ax2.scatter([xp[idx_g]], [mdns[idx_g]], color="#B0284B", s=34, zorder=4)
        ax2.set_xticks(xp)
        ax2.set_xticklabels(x_lbls, rotation=22, ha="right", fontsize=8.0, fontweight="bold")
        ax2.set_title("(b) Amplitude Interna (P10–P90, IQR e Mediana)", fontsize=9.0, fontweight="bold")
    ax2.set_ylabel(tv, fontweight="bold")
    ax2.grid(axis="y", linestyle="--", alpha=0.38)
    _apply_br_axis_format(ax2, x_numeric=False, y_numeric=True)

    # (c) Composição 100% de Zonas B/M/A por Talhão (ou CV% + Prioridade se sem zonas)
    has_zones = bool(
        res_c.get("has_zones")
        and all(
            spg[g].get("pct_baixo") is not None
            and spg[g].get("pct_medio") is not None
            and spg[g].get("pct_alto") is not None
            for g in g_ord
        )
    )
    if has_zones:
        pb = np.asarray([float(spg[g]["pct_baixo"]) for g in g_ord], dtype=np.float64)
        pm = np.asarray([float(spg[g]["pct_medio"]) for g in g_ord], dtype=np.float64)
        pa = np.asarray([float(spg[g]["pct_alto"]) for g in g_ord], dtype=np.float64)
        tot_z = np.maximum(pb + pm + pa, 1e-6)
        pb, pm, pa = pb / tot_z * 100.0, pm / tot_z * 100.0, pa / tot_z * 100.0
        w_bar = 0.58
        ax3.bar(xp, pb, width=w_bar, color="#D32F2F", alpha=0.90, label="Baixo")
        ax3.bar(xp, pm, width=w_bar, bottom=pb, color="#FBC02D", alpha=0.92, label="Médio")
        ax3.bar(xp, pa, width=w_bar, bottom=pb + pm, color="#2E7D32", alpha=0.92, label="Alto")
        for i_z in range(len(g_ord)):
            if pb[i_z] >= 9.0:
                ax3.text(xp[i_z], pb[i_z] * 0.5, f"{fmt_br(pb[i_z], 0)}%", ha="center", va="center", fontsize=7.4, fontweight="bold", color="#FFFFFF")
            if pm[i_z] >= 9.0:
                ax3.text(xp[i_z], pb[i_z] + pm[i_z] * 0.5, f"{fmt_br(pm[i_z], 0)}%", ha="center", va="center", fontsize=7.4, fontweight="bold", color="#263238")
            if pa[i_z] >= 9.0:
                ax3.text(xp[i_z], pb[i_z] + pm[i_z] + pa[i_z] * 0.5, f"{fmt_br(pa[i_z], 0)}%", ha="center", va="center", fontsize=7.4, fontweight="bold", color="#FFFFFF")
        zp = res_c.get("zone_chi2_p")
        cv_v = res_c.get("cramers_v")
        z_sub = f" (χ² {_fmt_p_eq(zp)}, V = {fmt_br(cv_v, 2)})" if (zp is not None and cv_v is not None) else ""
        ax3.set_xticks(xp)
        ax3.set_xticklabels(x_lbls, rotation=22, ha="right", fontsize=8.0, fontweight="bold")
        ax3.set_ylim(0.0, 114.0)
        ax3.set_ylabel("Proporção (%)", fontweight="bold")
        ax3.set_title(f"(c) Composição de Zonas por Talhão{z_sub}", fontsize=8.8, fontweight="bold")
        ax3.legend(fontsize=7.5, loc="upper center", ncol=3, framealpha=0.9)
        ax3.grid(axis="y", linestyle="--", alpha=0.35)
    else:
        prios = [float(spg[g].get("priority_score", 0.0)) for g in g_ord]
        p_bars = ax3.bar(xp, prios, color="#EF6C00", alpha=0.88)
        ax3.set_xticks(xp)
        ax3.set_xticklabels(x_lbls, rotation=22, ha="right", fontsize=8.0, fontweight="bold")
        ax3.set_ylim(0.0, max(105.0, max(prios) + 15.0))
        ax3.set_ylabel("Índice de Prioridade (0–100)", fontweight="bold")
        ax3.set_title("(c) Índice de Prioridade de Manejo por Talhão", fontsize=9.0, fontweight="bold")
        for b_it, pv in zip(p_bars, prios):
            ax3.text(b_it.get_x() + b_it.get_width() / 2.0, pv + 2.0, fmt_br(pv, 0), ha="center", va="bottom", fontsize=7.8, fontweight="bold")
        ax3.grid(axis="y", linestyle="--", alpha=0.38)
    _apply_br_axis_format(ax3, x_numeric=False, y_numeric=True)

    # (d) Quadrante Agronômico: Vigor Médio x Uniformidade (IUD%) com bolhas proporcionais à Area_ha
    iuds = [float(spg[g].get("iud_pct", 0.0)) for g in g_ord]
    areas = [spg[g].get("area_ha") for g in g_ord]
    valid_a = [float(a) for a in areas if a is not None and float(a) > 0.0]
    if valid_a:
        max_a = max(valid_a)
        sizes = [90.0 + 260.0 * (float(a) / max_a) if (a is not None and float(a) > 0.0) else 140.0 for a in areas]
    else:
        sizes = [150.0 for _ in g_ord]

    med_m = float(np.median(means))
    med_i = float(np.median(iuds))
    colors_q = []
    for mv, iv in zip(means, iuds):
        if mv >= med_m and iv >= med_i:
            colors_q.append("#2E7D32")
        elif mv < med_m and iv < med_i:
            colors_q.append("#C62828")
        else:
            colors_q.append("#F57C00")

    ax4.scatter(means, iuds, s=sizes, c=colors_q, alpha=0.82, edgecolors="#263238", linewidth=1.0, zorder=4)
    ax4.axvline(med_m, color="#607D8B", linestyle="--", linewidth=1.1, alpha=0.75)
    ax4.axhline(med_i, color="#607D8B", linestyle="--", linewidth=1.1, alpha=0.75)

    x_sp = max(float(max(means) - min(means)), abs(med_m) * 0.15, 0.02)
    y_sp = max(float(max(iuds) - min(iuds)), 8.0)
    x_lo, x_hi = min(means) - 0.18 * x_sp, max(means) + 0.22 * x_sp
    y_lo, y_hi = max(-8.0, min(iuds) - 0.18 * y_sp), min(108.0, max(iuds) + 0.24 * y_sp)
    ax4.set_xlim(x_lo, x_hi)
    ax4.set_ylim(y_lo, y_hi)

    for g_nm, mv, iv in zip(g_ord, means, iuds):
        ax4.annotate(
            wrap_axis_label(g_nm, width=12, max_lines=1),
            (mv, iv),
            xytext=(5, 5),
            textcoords="offset points",
            fontsize=7.6,
            fontweight="bold",
            color="#1F2937",
        )
    ax4.text(x_hi - 0.02 * (x_hi - x_lo), y_hi - 0.04 * (y_hi - y_lo), "Alto & Uniforme", ha="right", va="top", fontsize=7.2, color="#1B5E20", fontweight="bold")
    ax4.text(x_lo + 0.02 * (x_hi - x_lo), y_lo + 0.04 * (y_hi - y_lo), "Crítico (Prioridade)", ha="left", va="bottom", fontsize=7.2, color="#B71C1C", fontweight="bold")
    ax4.set_xlabel(f"Vigor Médio ({tv})", fontweight="bold")
    ax4.set_ylabel("Uniformidade IUD (%)", fontweight="bold")
    ax4.set_title("(d) Quadrante Agronômico: Vigor × Uniformidade", fontsize=9.0, fontweight="bold")
    ax4.grid(True, linestyle="--", alpha=0.35)
    _apply_br_axis_format(ax4, x_numeric=True, y_numeric=True)

    saved = _save_fig_300dpi(fig, out_path, top_rect=0.91, alert_badge=_select_chart_alert_badge(res_c))
    return {"path": saved, "variable": tv, "field_label": "", "mode": "ENTRE_TALHOES"}


def render_ml_zones_chart(ml_res, out_path, img_date=""):
    """Gráfico 300 DPI de Zonas de Manejo K-Means++ (Seleção de k via Silhouette + Composição por Cluster)."""
    if not HAS_MPL_ENGINE or not isinstance(ml_res, dict):
        return None
    clusters = ml_res.get("clusters") or []
    if not clusters:
        return None
    var_nm = str(ml_res.get("variable") or ml_res.get("index_name") or "Índice")
    flbl = str(ml_res.get("field_label") or "")

    fig = Figure(figsize=(11.4, 4.7), dpi=300)
    ax1, ax2 = fig.subplots(1, 2)

    k_sel = int(ml_res.get("k_selected", len(clusters)))
    sil = float(ml_res.get("silhouette", 0.0))
    r2 = float(ml_res.get("r2_explained", 0.0))
    ch = float(ml_res.get("calinski_harabasz", 0.0))
    title_scope = f" ({flbl})" if flbl else ""

    fig.suptitle(
        f"GEMAP — Zonas de Manejo por Machine Learning (K-Means++): {var_nm}{title_scope}{_date_suffix(img_date)}\n"
        f"k selecionado = {k_sel} | Silhouette = {fmt_br(sil, 3)} | R² Explicado = {fmt_br(r2 * 100.0, 1)}% | Calinski-Harabasz = {fmt_br(ch, 1)}",
        fontsize=9.6, fontweight="bold", color="#373A68",
    )

    sil_map = ml_res.get("silhouette_by_k") or {}
    if len(sil_map) >= 2:
        ks = sorted(int(k) for k in sil_map.keys())
        svals = [float(sil_map[k] if k in sil_map else sil_map[str(k)]) for k in ks]
        cols_k = ["#157006" if k == k_sel else "#90A4AE" for k in ks]
        b1 = ax1.bar([f"k={k}" for k in ks], svals, color=cols_k, alpha=0.92)
        ax1.set_ylim(min(0.0, min(svals) - 0.08), max(1.0, max(svals) + 0.16))
        ax1.set_ylabel("Silhouette Score", fontweight="bold")
        ax1.set_title("Escolha Automática do Nº de Zonas (Silhouette)", fontsize=9.1, fontweight="bold")
        for b_it, sv, k_v in zip(b1, svals, ks):
            tag = " ★" if k_v == k_sel else ""
            ax1.text(b_it.get_x() + b_it.get_width() / 2.0, sv + 0.025, f"{fmt_br(sv, 3)}{tag}", ha="center", va="bottom", fontsize=8.2, fontweight="bold")
        ax1.grid(axis="y", linestyle="--", alpha=0.38)
    else:
        cl_lbls = [wrap_axis_label(c["label"], width=14) for c in clusters]
        cl_means = [float(c["mean"]) for c in clusters]
        cl_sds = [float(c["sd"]) for c in clusters]
        cl_cols = [str(c.get("color", "#373A68")) for c in clusters]
        xp = np.arange(len(clusters))
        ax1.bar(xp, cl_means, yerr=cl_sds, capsize=4, color=cl_cols, alpha=0.92)
        ax1.set_xticks(xp)
        ax1.set_xticklabels(cl_lbls, rotation=16, ha="right", fontsize=8.0, fontweight="bold")
        ax1.set_ylabel(var_nm, fontweight="bold")
        ax1.set_title("Perfil Espectral por Zona ML (Média ± DP)", fontsize=9.1, fontweight="bold")
        ax1.grid(axis="y", linestyle="--", alpha=0.38)
    _apply_br_axis_format(ax1, x_numeric=False, y_numeric=True)

    # Painel direito: participação (%) e média de cada zona ML
    cl_lbls = [wrap_axis_label(c["label"], width=15) for c in clusters]
    cl_pcts = [float(c["pct_area"]) for c in clusters]
    cl_cols = [str(c.get("color", "#373A68")) for c in clusters]
    xp2 = np.arange(len(clusters))
    b2 = ax2.bar(xp2, cl_pcts, color=cl_cols, alpha=0.92)
    ax2.set_xticks(xp2)
    ax2.set_xticklabels(cl_lbls, rotation=16, ha="right", fontsize=8.0, fontweight="bold")
    ax2.set_ylim(0.0, max(105.0, max(cl_pcts) + 18.0))
    ax2.set_ylabel("Área (%)", fontweight="bold")
    ax2.set_title("Distribuição de Área por Zona de Manejo ML", fontsize=9.1, fontweight="bold")
    for b_it, pv, c_it in zip(b2, cl_pcts, clusters):
        ax2.text(
            b_it.get_x() + b_it.get_width() / 2.0,
            pv + 2.0,
            f"{fmt_br(pv, 1)}%\n(μ={fmt_br(c_it['mean'], 3)})",
            ha="center", va="bottom", fontsize=7.8, fontweight="bold",
        )
    ax2.grid(axis="y", linestyle="--", alpha=0.38)
    _apply_br_axis_format(ax2, x_numeric=False, y_numeric=True)

    saved = _save_fig_300dpi(fig, out_path, top_rect=0.88)
    return {"path": saved, "variable": var_nm, "field_label": flbl, "mode": "ML_ZONAS"}


def _compute_proportional_x_positions(d_sum):
    """Calcula posições horizontais proporcionais aos dias decorridos com proteção contra colisão de rótulos."""
    n = len(d_sum)
    if n <= 1:
        return np.zeros(n, dtype=np.float64), [0.0] * n
    raw_days = [float(d.get("days_elapsed", i)) for i, d in enumerate(d_sum)]
    span = raw_days[-1] - raw_days[0]
    if span <= 1e-6 or any(raw_days[i + 1] < raw_days[i] for i in range(n - 1)):
        uni = np.arange(n, dtype=np.float64)
        return uni, [float(i) for i in range(n)]
    norm_prop = np.asarray([(x - raw_days[0]) / span for x in raw_days], dtype=np.float64)
    norm_uni = np.linspace(0.0, 1.0, n)
    min_gap = float(np.min(np.diff(norm_prop))) if n > 1 else 1.0
    if min_gap < 0.09:
        blended = 0.72 * norm_prop + 0.28 * norm_uni
        xp = blended * span
    else:
        xp = np.asarray([x - raw_days[0] for x in raw_days], dtype=np.float64)
    return xp, [x - raw_days[0] for x in raw_days]


def render_time_series_chart(res_ts, out_path):
    """Gráfico 300 DPI para 03D:
    - Modo Talhões (padrão): Painel duplo com (a) Linha Temporal proporcional aos dias + faixa P10–P90
      e (b) Barras Empilhadas 100% da evolução de zonas (% Baixo / % Médio / % Alto) ou Ranking AACVV.
    - Modo Experimental: Curvas temporais por Tratamento (eixo proporcional aos dias) + Ranking AACVV (Tukey)."""
    if not HAS_MPL_ENGINE or not res_ts:
        return None
    tv = res_ts["variable"]
    d_sum = res_ts.get("date_summary") or []
    if not d_sum:
        return None

    d_lbls = [d["date_label"] for d in d_sum]
    d_lbls_pt = [_format_date_pt(dl) for dl in d_lbls]
    means = np.asarray([float(d["mean"]) if math.isfinite(float(d["mean"])) else np.nan for d in d_sum], dtype=np.float64)
    medians = np.asarray([float(d["median"]) if (d.get("median") is not None and math.isfinite(float(d["median"]))) else np.nan for d in d_sum], dtype=np.float64)
    sds = np.asarray([float(d.get("sd", 0.0)) for d in d_sum], dtype=np.float64)
    p10s = np.asarray([float(d["p10"]) if (d.get("p10") is not None and math.isfinite(float(d["p10"]))) else np.nan for d in d_sum], dtype=np.float64)
    p90s = np.asarray([float(d["p90"]) if (d.get("p90") is not None and math.isfinite(float(d["p90"]))) else np.nan for d in d_sum], dtype=np.float64)

    d_lets = res_ts.get("date_letters") or {}
    t_sum = res_ts.get("treat_summary") or []
    u_mets = res_ts.get("unit_metrics") or []
    zt = res_ts.get("zone_transition") or {}
    has_zones = bool(
        zt.get("has_zones")
        and sum(1 for d in d_sum if d.get("pct_baixo") is not None and d.get("pct_medio") is not None and d.get("pct_alto") is not None) >= 2
    )

    xp, days_rel = _compute_proportional_x_positions(d_sum)
    tick_lbls = [
        f"{dl_pt}\n({int(round(dr))} d)" if (i == 0 or dr <= 0) else f"{dl_pt}\n(+{int(round(dr))} d)"
        for i, (dl_pt, dr) in enumerate(zip(d_lbls_pt, days_rel))
    ]

    show_right_panel = bool(t_sum) or has_zones or (len(u_mets) >= 2)
    if show_right_panel:
        fig = Figure(figsize=(12.2, 5.2), dpi=300)
        gs = fig.add_gridspec(1, 2, width_ratios=[1.28, 1.0])
        ax1 = fig.add_subplot(gs[0, 0])
        ax2 = fig.add_subplot(gs[0, 1])
    else:
        fig = Figure(figsize=(9.2, 5.0), dpi=300)
        ax1 = fig.subplots(1, 1)
        ax2 = None

    basis = str(res_ts.get("sampling_basis") or "")
    n_pairs_s = int(res_ts.get("n_paired_samples") or 0)
    if basis == "SUBBLOCOS_ESPACIAIS_PAREADOS" and n_pairs_s > 0:
        unit_desc = f"{res_ts['n_units']} talhão ({n_pairs_s} sub-blocos pareados)"
    elif basis == "TRANSICAO_ZONAS_CHI2":
        unit_desc = f"{res_ts['n_units']} talhão (transição de zonas χ²)"
    else:
        unit_desc = f"{res_ts['n_units']} unidade(s)"
    r_sp = res_ts.get("spatial_r")
    r_txt = f" | r espacial = {fmt_br(r_sp, 2)}" if (r_sp is not None and math.isfinite(float(r_sp))) else ""
    t_lbl_hdr = str(res_ts.get("test_name") or "Teste Longitudinal")

    fig.suptitle(
        f"GEMAP — Série Temporal ({res_ts['n_dates']} datas): {tv}\n"
        f"{unit_desc} | {t_lbl_hdr}: {_fmt_p_eq(res_ts.get('global_p', 1.0))}{r_txt}",
        fontsize=9.8, fontweight="bold", color="#373A68",
    )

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
        ax1.set_title("Curvas Temporais por Tratamento (Média ± EP)", fontsize=9.2, fontweight="bold")
    else:
        has_band_p = bool(np.all(np.isfinite(p10s)) and np.all(np.isfinite(p90s)) and np.any((p90s - p10s) > 1e-6))
        if has_band_p:
            ax1.fill_between(xp, p10s, p90s, color="#157006", alpha=0.16, label="Faixa Interna P10–P90")
            band_top = np.maximum(means, p90s)
            band_bot = np.minimum(means, p10s)
        elif np.any(sds > 1e-6):
            ax1.fill_between(xp, means - sds, means + sds, color="#157006", alpha=0.15, label="Faixa Média ± 1 DP")
            band_top = means + sds
            band_bot = means - sds
        else:
            band_top = means
            band_bot = means

        all_plotted_y = []
        if np.any(np.isfinite(band_top)):
            all_plotted_y.extend(band_top[np.isfinite(band_top)].tolist())
        if np.any(np.isfinite(band_bot)):
            all_plotted_y.extend(band_bot[np.isfinite(band_bot)].tolist())

        if 2 <= len(u_mets) <= 8:
            for iu, um in enumerate(u_mets):
                u_ys = [float(v) if v is not None else np.nan for v in (um.get("series_vals") or [])]
                if len(u_ys) == len(xp):
                    u_lbl = str(um.get("unit_id", f"T{iu + 1}"))
                    if u_lbl.isdigit():
                        u_lbl = f"Talhão {u_lbl}"
                    ax1.plot(
                        xp, u_ys, linestyle="--", marker=".", linewidth=1.25, alpha=0.75,
                        color=_BAR_PALETTE[(iu + 1) % len(_BAR_PALETTE)],
                        label=u_lbl,
                    )
                    all_plotted_y.extend([v for v in u_ys if math.isfinite(v)])
        elif len(u_mets) == 1 and np.all(np.isfinite(medians)):
            ax1.plot(xp, medians, linestyle="--", marker="s", markersize=4.5, linewidth=1.35, color="#157006", label="Mediana")
            all_plotted_y.extend(medians[np.isfinite(medians)].tolist())

        ax1.plot(xp, means, marker="o", markersize=6.2, linewidth=2.5, color="#373A68", label="Média Geral" if len(u_mets) > 1 else "Média")
        all_plotted_y.extend(means[np.isfinite(means)].tolist())

        y_all = np.asarray(all_plotted_y, dtype=np.float64)
        y_all = y_all[np.isfinite(y_all)]
        y_span = max(float(np.max(y_all) - np.min(y_all)), 0.05) if y_all.size >= 2 else 0.2
        if y_all.size >= 1:
            ax1.set_ylim(float(np.min(y_all)) - y_span * 0.14, float(np.max(y_all)) + y_span * 0.22)
        ax1.margins(x=0.10)

        for x_i, mv, dl in zip(xp, means, d_lbls):
            if not math.isfinite(float(mv)):
                continue
            lt = d_lets.get(dl, "")
            lbl_pt = f"{fmt_br(mv, 3)} ({lt})" if lt else fmt_br(mv, 3)
            ax1.text(x_i, mv + y_span * 0.038, lbl_pt, ha="center", va="bottom", fontsize=7.9, fontweight="bold", color="#1A237E")

        n_leg_cols = 2 if len(u_mets) >= 4 else 1
        ax1.legend(fontsize=7.0, loc="best", ncol=n_leg_cols, framealpha=0.88)
        ax1.set_title("Evolução Temporal (Dias Reais) e Faixa Interna", fontsize=9.2, fontweight="bold")

    ax1.set_xticks(xp)
    tick_fs = 7.4 if len(d_lbls) >= 4 else 7.9
    tick_rot = 15 if len(d_lbls) >= 4 else 0
    ax1.set_xticklabels(tick_lbls, fontsize=tick_fs, fontweight="bold", rotation=tick_rot, ha=("right" if tick_rot else "center"))
    ax1.set_xlabel("Datas de Avaliação (Dias Decorridos)", fontsize=8.3, fontweight="bold")
    ax1.set_ylabel(tv, fontweight="bold")
    ax1.grid(True, linestyle="--", alpha=0.38)
    _apply_br_axis_format(ax1, x_numeric=False, y_numeric=True)

    if ax2 is not None:
        if t_sum:
            trts = [str(it["treat"]) for it in t_sum]
            aacs = [float(it["mean_aacvv"]) for it in t_sum]
            sds_t = [float(it["sd_aacvv"]) for it in t_sum]
            lets = [str(it.get("letter_aacvv", "")) for it in t_sum]
            xt = np.arange(len(trts))
            bars = ax2.bar(xt, aacs, yerr=sds_t, capsize=4, color="#157006", alpha=0.9)
            ax2.set_xticks(xt)
            ax2.set_xticklabels([wrap_axis_label(t) for t in trts], rotation=22, ha="right", fontsize=8.2, fontweight="bold")
            ax2.set_ylabel("AACVV (Área Integrada)", fontweight="bold")
            ax2.set_title("Ranking AACVV por Tratamento", fontsize=9.2, fontweight="bold")
            y_max = max([a + s for a, s in zip(aacs, sds_t)] + [1e-4])
            ax2.set_ylim(0, y_max * 1.24)
            for b_it, av, sv, lt in zip(bars, aacs, sds_t, lets):
                lbl = f"{fmt_br(av, 2)}\n({lt})" if lt else fmt_br(av, 2)
                ax2.text(b_it.get_x() + b_it.get_width() / 2.0, av + sv + y_max * 0.03, lbl, ha="center", va="bottom", fontsize=7.9, fontweight="bold")
            ax2.grid(axis="y", linestyle="--", alpha=0.38)
        elif has_zones:
            xz = np.arange(len(d_lbls_pt))
            pb = np.asarray([float(d.get("pct_baixo") or 0.0) for d in d_sum], dtype=np.float64)
            pm = np.asarray([float(d.get("pct_medio") or 0.0) for d in d_sum], dtype=np.float64)
            pa = np.asarray([float(d.get("pct_alto") or 0.0) for d in d_sum], dtype=np.float64)
            tot_z = np.maximum(pb + pm + pa, 1e-6)
            pb = pb / tot_z * 100.0
            pm = pm / tot_z * 100.0
            pa = pa / tot_z * 100.0

            w_bar = 0.58
            ax2.bar(xz, pb, width=w_bar, color="#D32F2F", alpha=0.90, label="Baixo")
            ax2.bar(xz, pm, width=w_bar, bottom=pb, color="#FBC02D", alpha=0.92, label="Médio")
            ax2.bar(xz, pa, width=w_bar, bottom=pb + pm, color="#2E7D32", alpha=0.92, label="Alto")

            for i_z in range(len(d_lbls_pt)):
                if pb[i_z] >= 8.0:
                    ax2.text(xz[i_z], pb[i_z] * 0.5, f"{fmt_br(pb[i_z], 0)}%", ha="center", va="center", fontsize=7.8, fontweight="bold", color="#FFFFFF")
                if pm[i_z] >= 8.0:
                    ax2.text(xz[i_z], pb[i_z] + pm[i_z] * 0.5, f"{fmt_br(pm[i_z], 0)}%", ha="center", va="center", fontsize=7.8, fontweight="bold", color="#263238")
                if pa[i_z] >= 8.0:
                    ax2.text(xz[i_z], pb[i_z] + pm[i_z] + pa[i_z] * 0.5, f"{fmt_br(pa[i_z], 0)}%", ha="center", va="center", fontsize=7.8, fontweight="bold", color="#FFFFFF")

            d_alta = float(pa[-1] - pa[0]) if len(pa) >= 2 else 0.0
            zp_val = zt.get("p_val")
            zp_s = f" | χ² {_fmt_p_eq(zp_val)}" if (zp_val is not None and math.isfinite(float(zp_val))) else ""
            ax2.set_xticks(xz)
            ax2.set_xticklabels(d_lbls_pt, rotation=20, ha="right", fontsize=7.6, fontweight="bold")
            ax2.set_ylim(0.0, 114.0)
            ax2.set_ylabel("Proporção da Área (%)", fontweight="bold")
            ax2.set_title(f"Evolução das Zonas (Δ Alto: {_fmt_signed_br(d_alta, 1)} pp{zp_s})", fontsize=9.0, fontweight="bold")
            ax2.legend(fontsize=7.5, loc="upper center", ncol=3, framealpha=0.9)
            ax2.grid(axis="y", linestyle="--", alpha=0.35)
        elif len(u_mets) >= 2:
            u_sorted = sorted(u_mets, key=lambda u: float(u.get("aacvv", 0.0)), reverse=True)[:12]
            ulbls = [str(u.get("unit_id", "")) for u in u_sorted]
            uaacs = [float(u.get("aacvv", 0.0)) for u in u_sorted]
            xu = np.arange(len(ulbls))
            bars = ax2.bar(xu, uaacs, color="#2E7D32", alpha=0.9)
            ax2.set_xticks(xu)
            ax2.set_xticklabels([wrap_axis_label(t) for t in ulbls], rotation=22, ha="right", fontsize=8.0, fontweight="bold")
            ax2.set_ylabel("AACVV (Área Integrada)", fontweight="bold")
            ax2.set_title("AACVV Integrada por Talhão", fontsize=9.2, fontweight="bold")
            y_max = max(uaacs + [1e-4])
            ax2.set_ylim(0, y_max * 1.22)
            for b_it, av in zip(bars, uaacs):
                ax2.text(b_it.get_x() + b_it.get_width() / 2.0, av + y_max * 0.03, fmt_br(av, 2), ha="center", va="bottom", fontsize=7.8, fontweight="bold")
            ax2.grid(axis="y", linestyle="--", alpha=0.38)
        _apply_br_axis_format(ax2, x_numeric=False, y_numeric=True)

    saved = _save_fig_300dpi(fig, out_path, alert_badge=_select_chart_alert_badge(res_ts))
    return {"path": saved, "variable": tv, "field_label": "", "mode": "SERIE_TEMPORAL"}


def render_spatiotemporal_patterns_chart(res_ts, out_path):
    """Gráfico 300 DPI de Manchas Persistentes e Dinâmica Espaço-Temporal (3B / 03D)."""
    if not HAS_MPL_ENGINE or not isinstance(res_ts, dict):
        return None
    pers = res_ts.get("persistence_summary") if "persistence_summary" in res_ts else res_ts
    if not isinstance(pers, dict):
        return None
    g_sum = pers.get("global_summary") or {}
    if not g_sum:
        return None

    tv = str(res_ts.get("variable") or pers.get("index_name") or "Índice")
    d_lbls_pt = [_format_date_pt(dl) for dl in (res_ts.get("date_labels") or [])]
    by_unit = pers.get("by_unit") or {}
    trajs = pers.get("trajectories") if isinstance(pers.get("trajectories"), dict) else None
    traj_profiles = (trajs.get("profiles") or []) if trajs else []

    fig = Figure(figsize=(12.2, 5.1), dpi=300)
    ax1, ax2 = fig.subplots(1, 2)

    n_dates = int(pers.get("n_dates") or len(d_lbls_pt) or 2)
    pct_cron = float(g_sum.get("pct_cronica", 0.0))
    area_cron = float(g_sum.get("area_cronica_ha", 0.0))
    pct_alto = float(g_sum.get("pct_alto_persistente", 0.0))

    fig.suptitle(
        f"GEMAP — Manchas Persistentes e Padrões Espaço-Temporais ({n_dates} datas): {tv}\n"
        f"Mancha Crônica = {fmt_br(pct_cron, 1)}% ({fmt_br(area_cron, 2)} ha) | Queda = {fmt_br(g_sum.get('pct_queda', 0.0), 1)}% | "
        f"Ganho = {fmt_br(g_sum.get('pct_ganho', 0.0), 1)}% | Alto Persistente = {fmt_br(pct_alto, 1)}%",
        fontsize=9.6, fontweight="bold", color="#373A68",
    )

    cls_specs = [
        ("pct_cronica", "#B71C1C", "Crônica"),
        ("pct_queda", "#F57C00", "Queda"),
        ("pct_instavel", "#FBC02D", "Instável"),
        ("pct_estavel", "#B0BEC5", "Estável"),
        ("pct_ganho", "#29B6F6", "Ganho"),
        ("pct_alto_persistente", "#1B5E20", "Alto Persist."),
    ]

    if len(by_unit) >= 2:
        u_ids = sorted(by_unit.keys(), key=lambda u: float(by_unit[u].get("pct_cronica", 0.0)), reverse=True)[:12]
        xu = np.arange(len(u_ids))
        bottoms = np.zeros(len(u_ids), dtype=np.float64)
        for key_c, col_c, lbl_c in cls_specs:
            vals_c = np.asarray([float(by_unit[u].get(key_c, 0.0)) for u in u_ids], dtype=np.float64)
            ax1.bar(xu, vals_c, width=0.60, bottom=bottoms, color=col_c, alpha=0.92, label=lbl_c)
            bottoms += vals_c
        ax1.set_xticks(xu)
        ax1.set_xticklabels([wrap_axis_label(u, width=12) for u in u_ids], rotation=22, ha="right", fontsize=7.9, fontweight="bold")
        ax1.set_ylim(0.0, 118.0)
        ax1.set_ylabel("Proporção da Área (%)", fontweight="bold")
        ax1.set_title("(a) Composição Espaço-Temporal por Talhão", fontsize=9.1, fontweight="bold")
        ax1.legend(fontsize=7.0, loc="upper center", ncol=3, framealpha=0.92)
        ax1.grid(axis="y", linestyle="--", alpha=0.35)
    else:
        lbls_g = [lbl_c for _, _, lbl_c in cls_specs]
        vals_g = [float(g_sum.get(key_c, 0.0)) for key_c, _, _ in cls_specs]
        cols_g = [col_c for _, col_c, _ in cls_specs]
        xg = np.arange(len(cls_specs))
        bg = ax1.bar(xg, vals_g, color=cols_g, alpha=0.92)
        ax1.set_xticks(xg)
        ax1.set_xticklabels(lbls_g, rotation=20, ha="right", fontsize=8.0, fontweight="bold")
        ax1.set_ylim(0.0, max(105.0, max(vals_g) + 16.0))
        ax1.set_ylabel("Área (%)", fontweight="bold")
        ax1.set_title("(a) Distribuição Global das Classes Espaço-Temporais", fontsize=9.1, fontweight="bold")
        for b_it, vg in zip(bg, vals_g):
            ax1.text(b_it.get_x() + b_it.get_width() / 2.0, vg + 1.8, f"{fmt_br(vg, 1)}%", ha="center", va="bottom", fontsize=7.8, fontweight="bold")
        ax1.grid(axis="y", linestyle="--", alpha=0.38)
    _apply_br_axis_format(ax1, x_numeric=False, y_numeric=True)

    if traj_profiles and len(traj_profiles[0].get("mean_curve") or []) >= 3:
        t_len = len(traj_profiles[0]["mean_curve"])
        xt = np.arange(t_len)
        t_lbls = d_lbls_pt[:t_len] if len(d_lbls_pt) >= t_len else [f"T{i + 1}" for i in range(t_len)]
        for i_p, prof in enumerate(traj_profiles):
            mc = np.asarray(prof["mean_curve"], dtype=np.float64)
            ax2.plot(
                xt, mc, marker="o", linewidth=2.2,
                color=_BAR_PALETTE[i_p % len(_BAR_PALETTE)],
                label=f"{prof['label']} ({fmt_br(prof['pct_area'], 1)}%)",
            )
        ax2.axhline(0.0, color="#607D8B", linestyle="--", linewidth=1.0, alpha=0.7)
        ax2.set_xticks(xt)
        ax2.set_xticklabels(t_lbls, rotation=18, ha="right", fontsize=7.8, fontweight="bold")
        ax2.set_ylabel("Z-Score Relativo (Posição na Área)", fontweight="bold")
        ax2.set_title(
            f"(b) Perfis de Trajetórias Temporais (K-Means++, Sil={fmt_br(trajs.get('silhouette', 0.0), 2)})",
            fontsize=8.9, fontweight="bold",
        )
        ax2.legend(fontsize=7.2, loc="best", framealpha=0.9)
        ax2.grid(True, linestyle="--", alpha=0.38)
    else:
        if len(by_unit) >= 2:
            u_ids = sorted(by_unit.keys(), key=lambda u: float(by_unit[u].get("area_cronica_ha", 0.0)), reverse=True)[:12]
            xu = np.arange(len(u_ids))
            a_cr = [float(by_unit[u].get("area_cronica_ha", 0.0)) for u in u_ids]
            a_qd = [float(by_unit[u].get("area_queda_ha", 0.0)) for u in u_ids]
            w = 0.38
            ax2.bar(xu - w / 2.0, a_cr, width=w, color="#B71C1C", alpha=0.92, label="Mancha Crônica (ha)")
            ax2.bar(xu + w / 2.0, a_qd, width=w, color="#F57C00", alpha=0.92, label="Queda / Degradação (ha)")
            ax2.set_xticks(xu)
            ax2.set_xticklabels([wrap_axis_label(u, width=12) for u in u_ids], rotation=22, ha="right", fontsize=7.9, fontweight="bold")
            ax2.set_ylabel("Área (ha)", fontweight="bold")
            ax2.set_title("(b) Área Crônica e em Queda por Talhão (ha)", fontsize=9.1, fontweight="bold")
            ax2.legend(fontsize=7.6)
            ax2.grid(axis="y", linestyle="--", alpha=0.38)
        else:
            area_map = g_sum.get("area_ha_by_class") or {}
            a_vals = [float(area_map.get(cid, area_map.get(str(cid), 0.0))) for cid in range(1, 7)]
            xg = np.arange(6)
            bg2 = ax2.bar(xg, a_vals, color=[c for _, c, _ in cls_specs], alpha=0.92)
            ax2.set_xticks(xg)
            ax2.set_xticklabels([l for _, _, l in cls_specs], rotation=20, ha="right", fontsize=8.0, fontweight="bold")
            ax2.set_ylabel("Área (ha)", fontweight="bold")
            ax2.set_title("(b) Área por Classe Espaço-Temporal (ha)", fontsize=9.1, fontweight="bold")
            y_top = max(a_vals + [0.05])
            ax2.set_ylim(0.0, y_top * 1.24)
            for b_it, av in zip(bg2, a_vals):
                ax2.text(b_it.get_x() + b_it.get_width() / 2.0, av + y_top * 0.03, fmt_br(av, 2), ha="center", va="bottom", fontsize=7.8, fontweight="bold")
            ax2.grid(axis="y", linestyle="--", alpha=0.38)
    _apply_br_axis_format(ax2, x_numeric=False, y_numeric=True)

    saved = _save_fig_300dpi(fig, out_path, top_rect=0.88)
    return {"path": saved, "variable": tv, "field_label": "", "mode": "PADROES_ESPACOTEMPORAIS"}
