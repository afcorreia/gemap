# -*- coding: utf-8 -*-
import datetime as _dt
import math
import re
import numpy as np

from .assumption_alerts import build_assumption_alerts
from .locale_br import fmt_br, fmt_p_br

try:
    from scipy import stats as sp_stats
    HAS_SCIPY_STATS = True
except ImportError:
    HAS_SCIPY_STATS = False


STRUCTURAL_NON_RESPONSE_FIELDS = {
    "Plot_ID",
    "Linha",
    "Coluna",
    "Class_ID",
    "fid",
    "Label_X",
    "Label_Y",
    "Area_ha",
    "Area_m2",
    "Parcela_ID",
    "Repeticao",
    "Trat_Tipo",
    "Dose_Val",
    "Dose_Unid",
    "FatorA_Tipo",
    "FatorA_Val",
    "FatorA_Unid",
    "FatorB_Tipo",
    "FatorB_Val",
    "FatorB_Unid",
}


def _idx_to_letters(idx):
    """Converte índice 0, 1, ..., 25, 26... em 'a', 'b', ..., 'z', 'aa'..."""
    res = ""
    n = int(idx) + 1
    while n > 0:
        n, rem = divmod(n - 1, 26)
        res = chr(97 + rem) + res
    return res


def _sig_code(p_val):
    if p_val is None or not math.isfinite(float(p_val)):
        return ""
    pv = float(p_val)
    if pv < 0.01:
        return "**"
    if pv < 0.05:
        return "*"
    return "ns"


def _f_sf_safe(f_val, df1, df2):
    if not math.isfinite(float(f_val)) or float(f_val) <= 0.0:
        return 1.0
    if HAS_SCIPY_STATS:
        try:
            pv = float(sp_stats.f.sf(float(f_val), float(df1), float(df2)))
            if math.isfinite(pv):
                return max(0.0, min(1.0, pv))
        except Exception:
            pass
    return 0.0 if float(f_val) > 4.0 else 0.5


def _compute_assumptions(residuals, groups_list):
    """Calcula pressupostos de normalidade (Shapiro-Wilk) e homogeneidade (Bartlett e Levene mediano)."""
    shapiro_w, shapiro_p = 1.0, 1.0
    bartlett_stat, bartlett_p = 0.0, 1.0
    levene_stat, levene_p = 0.0, 1.0

    if not HAS_SCIPY_STATS:
        return shapiro_w, shapiro_p, bartlett_stat, bartlett_p, levene_stat, levene_p

    res_arr = np.asarray([float(x) for x in (residuals or []) if math.isfinite(float(x))], dtype=np.float64)
    if 3 <= res_arr.size <= 5000 and float(np.std(res_arr)) > 1e-12:
        try:
            sw = sp_stats.shapiro(res_arr)
            shapiro_w = float(sw[0])
            shapiro_p = float(sw[1])
        except Exception:
            pass

    valid_g = [
        np.asarray([float(v) for v in grp if math.isfinite(float(v))], dtype=np.float64)
        for grp in (groups_list or [])
    ]
    valid_g = [g for g in valid_g if g.size >= 2]
    if len(valid_g) >= 2:
        if all(float(np.var(g, ddof=1)) > 1e-14 for g in valid_g):
            try:
                bt = sp_stats.bartlett(*valid_g)
                if math.isfinite(float(bt[0])) and math.isfinite(float(bt[1])):
                    bartlett_stat = float(bt[0])
                    bartlett_p = float(bt[1])
            except Exception:
                pass
        try:
            lv = sp_stats.levene(*valid_g, center="median")
            if math.isfinite(float(lv[0])) and math.isfinite(float(lv[1])):
                levene_stat = float(lv[0])
                levene_p = float(lv[1])
        except Exception:
            pass

    return shapiro_w, shapiro_p, bartlett_stat, bartlett_p, levene_stat, levene_p


def get_tukey_q_crit(k, df_err, alpha=0.05):
    conf = max(0.5, min(0.9999, 1.0 - float(alpha)))
    df_eff = max(1.0, float(df_err))
    if HAS_SCIPY_STATS and hasattr(sp_stats, "studentized_range"):
        try:
            q_val = float(sp_stats.studentized_range.ppf(conf, int(max(2, k)), df_eff))
            if math.isfinite(q_val) and q_val > 0:
                return q_val
        except Exception:
            pass
    z_base = 2.576 if float(alpha) <= 0.015 else 1.96
    t_crit = z_base + (2.4 / df_eff)
    return t_crit * math.sqrt(2.0) * (1.0 + 0.16 * math.log(max(2, int(k))))


def _assign_pairwise_letters_greedy(sorted_groups, sig_pairs):
    """Fallback linear rápido para número muito elevado de grupos."""
    n = len(sorted_groups)
    letters = [""] * n
    curr_char = 0
    covered = []
    for i in range(n):
        j = i
        while j + 1 < n:
            g_b = sorted_groups[j + 1]
            has_diff = any(
                (sorted_groups[p_idx], g_b) in sig_pairs or (g_b, sorted_groups[p_idx]) in sig_pairs
                for p_idx in range(i, j + 1)
            )
            if has_diff:
                break
            j += 1
        if not any(i >= a0 and j <= b0 for a0, b0 in covered):
            covered.append((i, j))
            ch = _idx_to_letters(curr_char)
            curr_char += 1
            for k_idx in range(i, j + 1):
                letters[k_idx] += ch
    return {sorted_groups[idx]: (letters[idx] if letters[idx] else "a") for idx in range(n)}


def _assign_pairwise_letters(sorted_groups, sig_pairs):
    """Atribui letras de agrupamento pelo algoritmo exato insert-and-absorb (Piepho, 2004)."""
    n = len(sorted_groups)
    if n == 0:
        return {}
    if not sig_pairs:
        return {g: "a" for g in sorted_groups}

    idx_map = {g: i for i, g in enumerate(sorted_groups)}
    diff_idx_pairs = set()
    for ga, gb in sig_pairs:
        if ga in idx_map and gb in idx_map and idx_map[ga] != idx_map[gb]:
            ia, ib = idx_map[ga], idx_map[gb]
            diff_idx_pairs.add((min(ia, ib), max(ia, ib)))

    if not diff_idx_pairs:
        return {g: "a" for g in sorted_groups}

    blocks = [frozenset(range(n))]
    for ia, ib in sorted(diff_idx_pairs):
        next_blocks = []
        for blk in blocks:
            if ia in blk and ib in blk:
                b1 = blk - {ia}
                b2 = blk - {ib}
                if b1:
                    next_blocks.append(b1)
                if b2:
                    next_blocks.append(b2)
            else:
                next_blocks.append(blk)
        uniq = sorted(set(next_blocks), key=len, reverse=True)
        maximal = []
        for cand in uniq:
            if not any(cand < existing for existing in maximal):
                maximal.append(cand)
        blocks = maximal
        if len(blocks) > 512:
            return _assign_pairwise_letters_greedy(sorted_groups, sig_pairs)

    blocks.sort(key=lambda b: (min(b), -max(b), -len(b)))
    letters = [""] * n
    for c_idx, blk in enumerate(blocks):
        ch = _idx_to_letters(c_idx)
        for member in blk:
            letters[member] += ch

    return {sorted_groups[idx]: (letters[idx] if letters[idx] else "a") for idx in range(n)}


def assign_tukey_letters(sorted_treats, sorted_means, hsd_val, uppercase=False):
    n = len(sorted_treats)
    if n == 0:
        return {}
    if hsd_val < 0 or not math.isfinite(hsd_val):
        base = {t: "a" for t in sorted_treats}
        return {k: v.upper() for k, v in base.items()} if uppercase else base

    eff_hsd = max(1e-12, float(hsd_val))
    sig_pairs = set()
    for i in range(n):
        for j in range(i + 1, n):
            if abs(sorted_means[i] - sorted_means[j]) > eff_hsd:
                sig_pairs.add((sorted_treats[i], sorted_treats[j]))
    res = _assign_pairwise_letters(sorted_treats, sig_pairs)
    return {k: v.upper() for k, v in res.items()} if uppercase else res


def assign_tukey_kramer_letters(sorted_treats, means_dict, ns_dict, ms_err, df_err, alpha=0.05, uppercase=False):
    """Agrupamento exato de Tukey-Kramer (suporta n_i != n_j e df_err fracionário de Satterthwaite)."""
    n = len(sorted_treats)
    if n == 0:
        return {}, 0.0
    if n == 1:
        ch = "A" if uppercase else "a"
        return {sorted_treats[0]: ch}, 0.0

    q_crit = get_tukey_q_crit(n, df_err, alpha=alpha)
    ms_pos = max(0.0, float(ms_err))
    inv_r = sum(1.0 / max(1, int(ns_dict.get(t, 1))) for t in sorted_treats)
    r_harm = float(n) / inv_r if inv_r > 0 else 1.0
    hsd_summary = q_crit * math.sqrt(ms_pos / max(1e-9, r_harm))

    sig_pairs = set()
    for i in range(n):
        ti = sorted_treats[i]
        ni = max(1, int(ns_dict.get(ti, 1)))
        for j in range(i + 1, n):
            tj = sorted_treats[j]
            nj = max(1, int(ns_dict.get(tj, 1)))
            hsd_ij = max(1e-12, q_crit * math.sqrt(ms_pos * 0.5 * ((1.0 / ni) + (1.0 / nj))))
            if abs(float(means_dict[ti]) - float(means_dict[tj])) > hsd_ij:
                sig_pairs.add((ti, tj))
    res = _assign_pairwise_letters(sorted_treats, sig_pairs)
    if uppercase:
        res = {k: v.upper() for k, v in res.items()}
    return res, float(hsd_summary)


def _fit_two_way_type2_ols(clean, treats, blocks):
    """Ajuste por mínimos quadrados ordinários (Soma de Quadrados Tipo II) para DBC desbalanceado."""
    N = len(clean)
    k = len(treats)
    b_cnt = len(blocks)
    y = np.array([c[2] for c in clean], dtype=np.float64)
    t_idx = {t: i for i, t in enumerate(treats)}
    b_idx = {b: i for i, b in enumerate(blocks)}

    ones = np.ones((N, 1), dtype=np.float64)
    X_t = np.zeros((N, max(0, k - 1)), dtype=np.float64)
    X_b = np.zeros((N, max(0, b_cnt - 1)), dtype=np.float64)
    for r_i, (t, b, _) in enumerate(clean):
        ti = t_idx[t]
        bi = b_idx[b]
        if ti > 0:
            X_t[r_i, ti - 1] = 1.0
        if bi > 0:
            X_b[r_i, bi - 1] = 1.0

    X_full = np.hstack([ones, X_t, X_b])
    X_no_t = np.hstack([ones, X_b])
    X_no_b = np.hstack([ones, X_t])

    beta_f, _, rank_f, _ = np.linalg.lstsq(X_full, y, rcond=None)
    res_f = y - (X_full @ beta_f)
    ss_err = max(0.0, float(np.sum(res_f ** 2)))
    df_err = N - int(rank_f)

    beta_nt, _, rank_nt, _ = np.linalg.lstsq(X_no_t, y, rcond=None)
    ss_err_nt = max(0.0, float(np.sum((y - (X_no_t @ beta_nt)) ** 2)))
    ss_treat = max(0.0, ss_err_nt - ss_err)
    df_treat = max(1, int(rank_f) - int(rank_nt))

    beta_nb, _, rank_nb, _ = np.linalg.lstsq(X_no_b, y, rcond=None)
    ss_err_nb = max(0.0, float(np.sum((y - (X_no_b @ beta_nb)) ** 2)))
    ss_block = max(0.0, ss_err_nb - ss_err)
    df_block = max(1, int(rank_f) - int(rank_nb))

    return df_treat, ss_treat, df_block, ss_block, df_err, ss_err, res_f.tolist()


_LEADING_NUM_RE = re.compile(r"^\s*([+-]?\d+(?:[.,]\d+)?)\s*(.*)$")
_ANY_NUM_RE = re.compile(r"([+-]?\d+(?:[.,]\d+)?)")

_SUPERSCRIPT_DIGITS = str.maketrans("-0123456789", "⁻⁰¹²³⁴⁵⁶⁷⁸⁹")


def _parse_numeric_dose(val, allow_embedded=False):
    """Extrai valor numérico (float) e eventual unidade residual de um valor ou rótulo de dose."""
    if val is None or isinstance(val, bool):
        return None, ""
    if isinstance(val, (int, float)):
        fv = float(val)
        return (fv, "") if math.isfinite(fv) else (None, "")
    s = str(val).strip()
    if not s:
        return None, ""
    m = _LEADING_NUM_RE.match(s)
    if m:
        try:
            fv = float(m.group(1).replace(",", "."))
            if math.isfinite(fv):
                return fv, m.group(2).strip()
        except ValueError:
            pass
    if allow_embedded:
        m2 = _ANY_NUM_RE.search(s)
        if m2:
            try:
                fv = float(m2.group(1).replace(",", "."))
                if math.isfinite(fv):
                    return fv, ""
            except ValueError:
                pass
    return None, ""


def _record_field_ci(rec, names):
    """Busca primeiro campo existente no dicionário (correspondência exata ou case-insensitive)."""
    if not isinstance(rec, dict):
        return None
    for nm in names:
        if nm in rec and rec[nm] is not None:
            return rec[nm]
    lower_map = {str(k).lower(): v for k, v in rec.items()}
    for nm in names:
        lv = lower_map.get(str(nm).lower())
        if lv is not None:
            return lv
    return None


def _normalize_nature_flag(val):
    s = str(val or "").strip().lower()
    if s in ("quantitativo", "quant", "q", "numeric", "numerico", "numérico", "dose", "doses"):
        return "Quantitativo"
    if s in ("qualitativo", "quali", "categorico", "categórico", "cat"):
        return "Qualitativo"
    return "Auto"


def _resolve_factor_doses(
    records,
    level_col,
    levels,
    nature_arg="Auto",
    dose_map_arg=None,
    unit_arg="",
    type_cols=("Trat_Tipo",),
    val_cols=("Dose_Val",),
    unit_cols=("Dose_Unid",),
):
    """Resolve natureza do fator ('Qualitativo'|'Quantitativo'), mapa {nível: float} e unidade."""
    req_nat = _normalize_nature_flag(nature_arg)
    if req_nat == "Qualitativo":
        return "Qualitativo", {}, ""

    rec_types = set()
    rec_doses = {}
    rec_units = []
    for r in (records or []):
        lv_raw = r.get(level_col)
        if lv_raw is None:
            continue
        lv = str(lv_raw).strip()
        if not lv:
            continue
        t_v = _record_field_ci(r, type_cols)
        if t_v is not None and str(t_v).strip():
            nt = _normalize_nature_flag(t_v)
            if nt != "Auto":
                rec_types.add(nt)
        d_v = _record_field_ci(r, val_cols)
        if d_v is not None and str(d_v).strip() != "":
            dv, _ = _parse_numeric_dose(d_v, allow_embedded=False)
            if dv is not None and lv not in rec_doses:
                rec_doses[lv] = dv
        u_v = _record_field_ci(r, unit_cols)
        if u_v is not None and str(u_v).strip():
            rec_units.append(str(u_v).strip())

    # 1. Constrói mapa de doses com prioridade: dose_map_arg > coluna *_Val > texto do nível
    dmap = {}
    inferred_units = []
    if isinstance(dose_map_arg, dict):
        for k_raw, v_raw in dose_map_arg.items():
            dv, _ = _parse_numeric_dose(v_raw, allow_embedded=False)
            if dv is not None:
                dmap[str(k_raw).strip()] = dv

    for lv in levels:
        if lv in dmap:
            continue
        if lv in rec_doses:
            dmap[lv] = rec_doses[lv]

    # Decide se é quantitativo
    explicit_quant = (req_nat == "Quantitativo")
    rec_marked_quant = ("Quantitativo" in rec_types and "Qualitativo" not in rec_types)
    rec_marked_quali = ("Qualitativo" in rec_types and "Quantitativo" not in rec_types)
    has_explicit_map = isinstance(dose_map_arg, dict) and len(dmap) >= 2
    has_val_col_doses = (len(rec_doses) == len(levels) and len(set(rec_doses.values())) >= 2)

    is_quant = False
    if explicit_quant:
        is_quant = True
    elif req_nat == "Auto":
        if has_explicit_map:
            is_quant = True
        elif rec_marked_quant:
            is_quant = True
        elif has_val_col_doses and not rec_marked_quali:
            is_quant = True

    if not is_quant:
        return "Qualitativo", {}, ""

    # Se faltam níveis no mapa (ex.: usuário forçou Quantitativo em camada sem Dose_Val), extrai do rótulo
    for lv in levels:
        if lv not in dmap:
            dv, u_rem = _parse_numeric_dose(lv, allow_embedded=explicit_quant)
            if dv is not None:
                dmap[lv] = dv
                if u_rem:
                    inferred_units.append(u_rem)

    # Precisa cobrir ao menos 2 doses distintas válidas
    covered = [dmap[lv] for lv in levels if lv in dmap and math.isfinite(dmap[lv])]
    if len(set(covered)) < 2:
        return "Qualitativo", {}, ""

    eff_unit = str(unit_arg or "").strip()
    if not eff_unit and rec_units:
        eff_unit = rec_units[0]
    if not eff_unit and inferred_units:
        eff_unit = inferred_units[0]

    return "Quantitativo", dmap, eff_unit


def _fmt_poly_coeff(val, pt_br=False):
    """Formata coeficiente polinomial preservando precisão em escalas agronômicas (ex.: 1e-5)."""
    av = abs(float(val))
    if av == 0.0:
        return "0"
    if av >= 100.0:
        s = f"{av:.2f}"
    elif av >= 1.0:
        s = f"{av:.4f}"
    elif av >= 1e-3:
        s = f"{av:.4f}"
        if float(s) == 0.0:
            s = f"{av:.5f}"
    elif av >= 1e-5:
        s = f"{av:.6f}".rstrip("0").rstrip(".")
        if not s or float(s) == 0.0:
            s = f"{av:.7f}".rstrip("0").rstrip(".")
    else:
        exp_str = f"{av:.2e}"
        mant, exp = exp_str.split("e")
        exp_i = int(exp)
        if pt_br:
            mant_pt = mant.replace(".", ",")
            sup = str(exp_i).translate(_SUPERSCRIPT_DIGITS)
            return f"{mant_pt}×10{sup}"
        return f"{mant}e{exp_i}"
    return s.replace(".", ",") if pt_br else s


def _format_poly_equations(coeffs):
    """Gera equação em inglês (ponto decimal) e pt-BR (vírgula decimal e sobrescritos)."""
    if not coeffs:
        return "y = 0", "ŷ = 0"
    b0 = float(coeffs[0])
    # EN
    parts_en = [f"{'-' if b0 < 0 else ''}{_fmt_poly_coeff(b0, pt_br=False)}"]
    # PT
    parts_pt = [f"{'−' if b0 < 0 else ''}{_fmt_poly_coeff(b0, pt_br=True)}"]

    sup_map = {1: "x", 2: "x²", 3: "x³"}
    en_map = {1: "*x", 2: "*x^2", 3: "*x^3"}
    for deg in range(1, len(coeffs)):
        c = float(coeffs[deg])
        if abs(c) <= 1e-18:
            continue
        sgn_en = " + " if c >= 0 else " - "
        sgn_pt = " + " if c >= 0 else " − "
        parts_en.append(f"{sgn_en}{_fmt_poly_coeff(c, pt_br=False)}{en_map.get(deg, f'*x^{deg}')}")
        parts_pt.append(f"{sgn_pt}{_fmt_poly_coeff(c, pt_br=True)}{sup_map.get(deg, f'x^{deg}')}")

    return "y = " + "".join(parts_en), "ŷ = " + "".join(parts_pt)


def _eval_poly_scalar(coeffs, x_val):
    acc = 0.0
    for c in reversed(coeffs):
        acc = acc * float(x_val) + float(c)
    return acc


def _unscale_poly_coeffs(beta_u, x_center, x_scale):
    """Converte coeficientes em u = (x - x_c)/x_s para polinômio exato em x: [b0, b1, ..., bd]."""
    d = len(beta_u) - 1
    out = np.zeros(d + 1, dtype=np.float64)
    inv_s = 1.0 / float(x_scale)
    for p in range(d + 1):
        coef_p = float(beta_u[p]) * (inv_s ** p)
        for j in range(p + 1):
            binom = math.comb(p, j)
            out[j] += coef_p * binom * ((-float(x_center)) ** (p - j))
    return [float(v) for v in out]


def _compute_poly_optimum(degree, coeffs, x_min, x_max, unit=""):
    """Calcula ponto estacionário (máximo/mínimo) para modelos quadrático (2º) e cúbico (3º)."""
    eps_range = max(1e-9, abs(x_max - x_min) * 1e-9)
    if degree == 2 and len(coeffs) >= 3:
        b0, b1, b2 = float(coeffs[0]), float(coeffs[1]), float(coeffs[2])
        if abs(b2) <= 1e-15:
            return None
        x_opt = -b1 / (2.0 * b2)
        if not math.isfinite(x_opt):
            return None
        y_opt = _eval_poly_scalar(coeffs, x_opt)
        return {
            "type": "Máximo" if b2 < 0.0 else "Mínimo",
            "x_opt": float(x_opt),
            "y_opt": float(y_opt),
            "in_range": bool((x_min - eps_range) <= x_opt <= (x_max + eps_range)),
            "unit": str(unit or ""),
        }
    if degree == 3 and len(coeffs) >= 4:
        b0, b1, b2, b3 = [float(c) for c in coeffs[:4]]
        a_q = 3.0 * b3
        b_q = 2.0 * b2
        c_q = b1
        if abs(a_q) <= 1e-15:
            return _compute_poly_optimum(2, [b0, b1, b2], x_min, x_max, unit=unit)
        disc = b_q * b_q - 4.0 * a_q * c_q
        if disc < 0.0:
            return None
        sd = math.sqrt(max(0.0, disc))
        roots = [(-b_q - sd) / (2.0 * a_q), (-b_q + sd) / (2.0 * a_q)]
        candidates = []
        for xr in roots:
            if not math.isfinite(xr):
                continue
            d2 = 6.0 * b3 * xr + 2.0 * b2
            if abs(d2) <= 1e-14:
                continue
            yr = _eval_poly_scalar(coeffs, xr)
            inr = bool((x_min - eps_range) <= xr <= (x_max + eps_range))
            candidates.append({
                "type": "Máximo" if d2 < 0.0 else "Mínimo",
                "x_opt": float(xr),
                "y_opt": float(yr),
                "in_range": inr,
                "unit": str(unit or ""),
            })
        if not candidates:
            return None
        in_rng = [c for c in candidates if c["in_range"]]
        if in_rng:
            maxs = [c for c in in_rng if c["type"] == "Máximo"]
            if maxs:
                return max(maxs, key=lambda c: c["y_opt"])
            return in_rng[0]
        # Nenhum dentro da faixa: retorna o mais próximo do intervalo testado
        return min(candidates, key=lambda c: min(abs(c["x_opt"] - x_min), abs(c["x_opt"] - x_max)))
    return None


def fit_polynomial_regression_anova(
    x_obs,
    y_obs,
    df_err,
    qm_err,
    sq_trat=None,
    df_trat=None,
    alpha=0.05,
    max_degree=3,
    unit="",
    anova_sig=True,
    dose_labels=None,
):
    """Ajusta regressão polinomial (1º, 2º e 3º graus) acoplada ao QM Erro da ANOVA.

    Suporta doses igualmente ou desigualmente espaçadas e delineamentos balanceados ou
    desbalanceados (DIC, DBC, DQL, Fatorial e Split-Plot), calculando partição sequencial
    da SQ de tratamentos, Desvio da Regressão (Lack of Fit), R², R² ajustado, RMSE e ponto ótimo.
    """
    pairs = []
    for xv, yv in zip(x_obs or [], y_obs or []):
        try:
            xf = float(xv)
            yf = float(yv)
            if math.isfinite(xf) and math.isfinite(yf):
                pairs.append((xf, yf))
        except (TypeError, ValueError):
            continue

    if len(pairs) < 3:
        return {"applicable": False, "unit": str(unit or ""), "models": [], "selected_degree": 0, "selected_model": None}

    x_arr = np.array([p[0] for p in pairs], dtype=np.float64)
    y_arr = np.array([p[1] for p in pairs], dtype=np.float64)
    unique_doses = sorted({float(v) for v in x_arr.tolist()})
    n_doses = len(unique_doses)
    if n_doses < 2:
        return {"applicable": False, "unit": str(unit or ""), "models": [], "selected_degree": 0, "selected_model": None}

    N = int(x_arr.size)
    x_min, x_max = float(unique_doses[0]), float(unique_doses[-1])
    overall_mean = float(np.mean(y_arr))
    ss_total = float(np.sum((y_arr - overall_mean) ** 2))

    # Agrupamento por dose
    by_dose = {d: [] for d in unique_doses}
    for xf, yf in pairs:
        by_dose[xf].append(yf)

    ss_between = sum(len(vs) * ((float(np.mean(vs)) - overall_mean) ** 2) for vs in by_dose.values())
    df_trat_eff = int(df_trat) if (df_trat is not None and int(df_trat) >= 1) else (n_doses - 1)
    sq_trat_in = float(sq_trat) if (sq_trat is not None and math.isfinite(float(sq_trat)) and float(sq_trat) >= 0.0) else ss_between
    # Referência consistente com a partição polinomial sobre as médias de doses
    sq_trat_ref = sq_trat_in if abs(sq_trat_in - ss_between) <= 1e-6 * max(1.0, ss_between) else ss_between

    df_err_f = max(1.0, float(df_err))
    qm_err_f = max(0.0, float(qm_err))
    alpha_f = float(alpha)

    k_max = min(int(max_degree), n_doses - 1, 3)
    x_c = float(np.mean(x_arr))
    x_s = float(np.std(x_arr))
    if x_s < 1e-12:
        x_s = 1.0
    u_arr = (x_arr - x_c) / x_s

    deg_names = {1: "Linear (1º grau)", 2: "Quadrático (2º grau)", 3: "Cúbico (3º grau)"}
    models = []
    prev_ss_res = ss_total

    for d in range(1, k_max + 1):
        V_d = np.column_stack([u_arr ** p for p in range(d + 1)])
        beta_u, _, _, _ = np.linalg.lstsq(V_d, y_arr, rcond=None)
        y_hat = V_d @ beta_u
        ss_res_d = max(0.0, float(np.sum((y_arr - y_hat) ** 2)))

        sq_d = max(0.0, prev_ss_res - ss_res_d)
        prev_ss_res = ss_res_d
        ss_reg_cumul = max(0.0, ss_total - ss_res_d)

        qm_d = sq_d
        if qm_err_f > 1e-12:
            f_val = qm_d / qm_err_f
            p_val = _f_sf_safe(f_val, 1.0, df_err_f)
        else:
            f_val = 0.0 if qm_d <= 1e-12 else 9999.0
            p_val = 1.0 if f_val <= 0.0 else 0.0

        significant = bool(p_val < alpha_f)

        df_lof = df_trat_eff - d
        if df_lof >= 1:
            sq_lof = max(0.0, sq_trat_ref - ss_reg_cumul)
            qm_lof = sq_lof / float(df_lof)
            if qm_err_f > 1e-12:
                f_lof = qm_lof / qm_err_f
                p_lof = _f_sf_safe(f_lof, float(df_lof), df_err_f)
            else:
                f_lof = 0.0 if qm_lof <= 1e-12 else 9999.0
                p_lof = 1.0 if f_lof <= 0.0 else 0.0
            lack_of_fit = {
                "df": int(df_lof),
                "sq": float(sq_lof),
                "qm": float(qm_lof),
                "f_val": float(f_lof),
                "p_val": float(p_lof),
            }
            adequate = bool(significant and p_lof >= alpha_f)
        else:
            lack_of_fit = None
            adequate = bool(significant)

        denom_r2 = max(sq_trat_ref, ss_reg_cumul)
        r2 = min(1.0, max(0.0, ss_reg_cumul / denom_r2)) if denom_r2 > 1e-15 else 0.0
        r2_total = min(1.0, max(0.0, ss_reg_cumul / ss_total)) if ss_total > 1e-15 else 0.0
        r2_adj = (1.0 - (1.0 - r2_total) * (N - 1.0) / float(N - d - 1)) if N > (d + 1) else r2_total
        rmse = math.sqrt(ss_res_d / float(N))

        coeffs_x = _unscale_poly_coeffs(beta_u, x_c, x_s)
        eq_en, eq_pt = _format_poly_equations(coeffs_x)
        optimum = _compute_poly_optimum(d, coeffs_x, x_min, x_max, unit=unit) if d >= 2 else None

        models.append({
            "degree": int(d),
            "name": deg_names.get(d, f"Grau {d}"),
            "df": 1,
            "sq": float(sq_d),
            "qm": float(qm_d),
            "f_val": float(f_val),
            "p_val": float(p_val),
            "lack_of_fit": lack_of_fit,
            "coeffs": coeffs_x,
            "r2": float(r2),
            "r2_adj": float(r2_adj),
            "r2_total": float(r2_total),
            "rmse": float(rmse),
            "equation_en": eq_en,
            "equation_pt": eq_pt,
            "significant": significant,
            "adequate": adequate,
            "optimum": optimum,
        })

    # Regra agronômica de seleção: maior grau significativo com desvio NS (ou maior grau significativo)
    sig_models = [m for m in models if m["significant"]]
    if not sig_models:
        selected_degree = 0
        selected_model = None
    else:
        adequate_models = [m for m in sig_models if m["adequate"]]
        selected_model = adequate_models[-1] if adequate_models else sig_models[-1]
        selected_degree = int(selected_model["degree"])

    # Monta tabela de médias por dose com valor predito pelo modelo selecionado
    u_str = str(unit or "").strip()
    dose_means = []
    for d in unique_doses:
        vs = by_dose[d]
        mv = float(np.mean(vs))
        sv = float(np.std(vs, ddof=1)) if len(vs) > 1 else 0.0
        pred_v = _eval_poly_scalar(selected_model["coeffs"], d) if selected_model else overall_mean
        if isinstance(dose_labels, dict) and d in dose_labels and str(dose_labels[d]).strip():
            lbl = str(dose_labels[d]).strip()
        else:
            d_txt = fmt_br(d, 0) if abs(d - round(d)) < 1e-9 else fmt_br(d, 2)
            lbl = f"{d_txt} {u_str}".strip()
        dose_means.append({
            "dose": float(d),
            "label": lbl,
            "n": int(len(vs)),
            "mean": mv,
            "sd": sv,
            "pred": float(pred_v),
        })

    if selected_model is None:
        best_summary_pt = (
            f"Nenhum modelo polinomial significativo (α = {fmt_br(alpha_f * 100.0, 0)}%); "
            f"adotar média geral ŷ = {fmt_br(overall_mean, 4)}."
        )
    else:
        p_s = fmt_p_br(selected_model["p_val"])
        p_clause = f"p {p_s}" if p_s.startswith("<") else f"p = {p_s}"
        best_summary_pt = (
            f"Modelo {selected_model['name']}: {selected_model['equation_pt']} "
            f"(R² = {fmt_br(selected_model['r2'], 3)}; {p_clause})"
        )
        opt = selected_model.get("optimum")
        if isinstance(opt, dict):
            u_suf = f" {u_str}" if u_str else ""
            range_note = "" if opt.get("in_range") else " [fora da faixa testada]"
            best_summary_pt += (
                f" | {opt['type']}: x* = {fmt_br(opt['x_opt'], 2)}{u_suf} "
                f"→ ŷ* = {fmt_br(opt['y_opt'], 4)}{range_note}"
            )

    df_err_out = int(round(df_err_f)) if abs(df_err_f - round(df_err_f)) < 1e-6 else round(df_err_f, 2)
    return {
        "applicable": True,
        "unit": u_str,
        "doses": [float(d) for d in unique_doses],
        "dose_means": dose_means,
        "obs_x": [float(v) for v in x_arr.tolist()],
        "obs_y": [float(v) for v in y_arr.tolist()],
        "anova_df_err": df_err_out,
        "anova_qm_err": float(qm_err_f),
        "anova_sq_trat": float(sq_trat_in),
        "anova_df_trat": int(df_trat_eff),
        "anova_sig": bool(anova_sig),
        "models": models,
        "selected_degree": int(selected_degree),
        "selected_model": selected_model,
        "best_summary_pt": best_summary_pt,
        "overall_mean": float(overall_mean),
    }


def run_anova_and_tukey(
    records,
    resp_col,
    treat_col,
    block_col,
    design_mode,
    alpha=0.05,
    treatment_nature="Auto",
    dose_map=None,
    dose_unit="",
    max_poly_degree=3,
):
    clean = []
    for r in records:
        y = r.get(resp_col)
        t = r.get(treat_col)
        b = r.get(block_col) if block_col else "B01"
        if y is None or t is None or str(t).strip() == "":
            continue
        try:
            yv = float(y)
            if math.isfinite(yv):
                clean.append((str(t).strip(), str(b).strip() if b is not None else "B01", yv))
        except Exception:
            pass

    if len(clean) < 3:
        return None

    treats = sorted(list({c[0] for c in clean}))
    blocks = sorted(list({c[1] for c in clean}))
    k = len(treats)
    b_cnt = len(blocks)
    N = len(clean)
    if k < 2:
        return None

    all_y = np.array([c[2] for c in clean], dtype=np.float64)
    grand_mean = float(np.mean(all_y))
    ss_total = float(np.sum((all_y - grand_mean) ** 2))
    df_total = N - 1

    t_groups = {t: [] for t in treats}
    b_groups = {b: [] for b in blocks}
    cell_counts = {}
    for t, b, yv in clean:
        t_groups[t].append(yv)
        b_groups[b].append(yv)
        cell_counts[(t, b)] = cell_counts.get((t, b), 0) + 1

    t_means = {t: float(np.mean(vals)) for t, vals in t_groups.items()}
    t_sds = {t: (float(np.std(vals, ddof=1)) if len(vals) > 1 else 0.0) for t, vals in t_groups.items()}
    t_ns = {t: len(vals) for t, vals in t_groups.items()}
    b_means = {b: float(np.mean(vals)) for b, vals in b_groups.items()}

    use_dbc = (design_mode == 1 and b_cnt > 1)
    if use_dbc:
        is_balanced_dbc = (N == k * b_cnt) and len(cell_counts) == (k * b_cnt) and all(v == 1 for v in cell_counts.values())
        if is_balanced_dbc:
            df_treat = k - 1
            ss_treat = sum(len(vals) * ((t_means[t] - grand_mean) ** 2) for t, vals in t_groups.items())
            df_block = b_cnt - 1
            ss_block = sum(len(vals) * ((b_means[b] - grand_mean) ** 2) for b, vals in b_groups.items())
            ss_err = max(0.0, ss_total - ss_treat - ss_block)
            df_err = df_total - df_treat - df_block
            residuals = [yv - t_means[t] - b_means[b] + grand_mean for t, b, yv in clean]
        else:
            df_treat, ss_treat, df_block, ss_block, df_err, ss_err, residuals = _fit_two_way_type2_ols(clean, treats, blocks)
        if df_err < 1:
            use_dbc = False

    if not use_dbc:
        df_treat = k - 1
        ss_treat = sum(len(vals) * ((t_means[t] - grand_mean) ** 2) for t, vals in t_groups.items())
        ss_block = 0.0
        df_block = 0
        ss_err = max(0.0, ss_total - ss_treat)
        df_err = df_total - df_treat
        if df_err < 1:
            return None
        residuals = [yv - t_means[t] for t, _, yv in clean]

    ms_treat = ss_treat / float(df_treat)
    ms_block = (ss_block / float(df_block)) if df_block > 0 else 0.0
    ms_err = ss_err / float(df_err)

    if ms_err > 1e-12:
        f_treat = ms_treat / ms_err
        f_block = (ms_block / ms_err) if df_block > 0 else 0.0
    else:
        f_treat = 0.0 if ms_treat <= 1e-12 else 9999.0
        f_block = 0.0 if (df_block == 0 or ms_block <= 1e-12) else 9999.0

    p_treat = _f_sf_safe(f_treat, df_treat, df_err) if ms_err > 1e-12 else (1.0 if f_treat <= 0.0 else 0.0)
    p_block = (_f_sf_safe(f_block, df_block, df_err) if ms_err > 1e-12 else (1.0 if f_block <= 0.0 else 0.0)) if df_block > 0 else 1.0

    shapiro_w, shapiro_p, bart_s, bart_p, lev_s, lev_p = _compute_assumptions(
        residuals, [t_groups[t] for t in treats]
    )

    cv_exp = (math.sqrt(max(0.0, ms_err)) / abs(grand_mean)) * 100.0 if abs(grand_mean) > 1e-9 else 0.0
    sorted_t = sorted(treats, key=lambda t: t_means[t], reverse=True)
    t_letters, hsd_val = assign_tukey_kramer_letters(
        sorted_t, t_means, t_ns, ms_err, df_err, alpha=alpha, uppercase=False
    )

    anova_table = [
        {"source": "Tratamentos", "df": int(df_treat), "ss": float(ss_treat), "ms": float(ms_treat), "f": float(f_treat), "p": float(p_treat), "sig": _sig_code(p_treat)},
    ]
    if df_block > 0:
        anova_table.append(
            {"source": "Blocos", "df": int(df_block), "ss": float(ss_block), "ms": float(ms_block), "f": float(f_block), "p": float(p_block), "sig": _sig_code(p_block)}
        )
    anova_table.append({"source": "Resíduo (Erro)", "df": int(df_err), "ss": float(ss_err), "ms": float(ms_err), "f": None, "p": None, "sig": ""})
    anova_table.append({"source": "Total", "df": int(df_total), "ss": float(ss_total), "ms": None, "f": None, "p": None, "sig": ""})

    res_out = {
        "variable": resp_col,
        "design": "DBC" if use_dbc else "DIC",
        "alpha": float(alpha),
        "N": N,
        "k": k,
        "b_cnt": b_cnt,
        "grand_mean": grand_mean,
        "cv_pct": cv_exp,
        "df_treat": df_treat,
        "ss_treat": ss_treat,
        "ms_treat": ms_treat,
        "f_treat": f_treat,
        "p_treat": p_treat,
        "df_block": df_block,
        "ss_block": ss_block,
        "ms_block": ms_block,
        "f_block": f_block,
        "p_block": p_block,
        "df_err": df_err,
        "ss_err": ss_err,
        "ms_err": ms_err,
        "df_total": df_total,
        "ss_total": ss_total,
        "anova_table": anova_table,
        "shapiro_w": shapiro_w,
        "shapiro_p": shapiro_p,
        "bartlett_stat": bart_s,
        "bartlett_p": bart_p,
        "levene_stat": lev_s,
        "levene_p": lev_p,
        "hsd_5pct": hsd_val,
        "hsd_alpha": hsd_val,
        "sorted_treats": sorted_t,
        "means": t_means,
        "sds": t_sds,
        "ns": t_ns,
        "letters": t_letters,
        "groups": t_groups,
        "treatment_nature": "Qualitativo",
        "dose_unit": "",
        "regression": None,
    }

    eff_nat, resolved_dmap, eff_unit = _resolve_factor_doses(
        records,
        treat_col,
        treats,
        nature_arg=treatment_nature,
        dose_map_arg=dose_map,
        unit_arg=dose_unit,
        type_cols=("Trat_Tipo",),
        val_cols=("Dose_Val",),
        unit_cols=("Dose_Unid",),
    )
    if eff_nat == "Quantitativo" and resolved_dmap:
        x_obs, y_obs = [], []
        dose_lbls = {}
        for t_lv, _, yv in clean:
            if t_lv in resolved_dmap:
                dv = resolved_dmap[t_lv]
                x_obs.append(dv)
                y_obs.append(yv)
                dose_lbls.setdefault(dv, t_lv)
        reg = fit_polynomial_regression_anova(
            x_obs,
            y_obs,
            df_err=df_err,
            qm_err=ms_err,
            sq_trat=ss_treat,
            df_trat=df_treat,
            alpha=alpha,
            max_degree=max_poly_degree,
            unit=eff_unit,
            anova_sig=(p_treat < alpha),
            dose_labels=dose_lbls,
        )
        if reg.get("applicable"):
            res_out["treatment_nature"] = "Quantitativo"
            res_out["dose_unit"] = eff_unit
            res_out["dose_map"] = dict(resolved_dmap)
            res_out["regression"] = reg
            res_out["sorted_treats"] = sorted(treats, key=lambda t: resolved_dmap.get(t, float("inf")))

    res_out["assumption_alerts"] = build_assumption_alerts(res_out, kind="EXPERIMENTAL")
    return res_out


def _dummy_matrix(values, levels):
    lvl_idx = {lv: i for i, lv in enumerate(levels)}
    mat = np.zeros((len(values), max(0, len(levels) - 1)), dtype=np.float64)
    for r_i, v in enumerate(values):
        ci = lvl_idx.get(v, 0)
        if ci > 0:
            mat[r_i, ci - 1] = 1.0
    return mat


def _ols_ss_res(X, y):
    beta, _, rank, _ = np.linalg.lstsq(X, y, rcond=None)
    res = y - (X @ beta)
    return max(0.0, float(np.sum(res ** 2))), int(rank), res


def run_latin_square_anova(
    records,
    resp_col,
    treat_col,
    row_col="Linha",
    col_col="Coluna",
    alpha=0.05,
    treatment_nature="Auto",
    dose_map=None,
    dose_unit="",
    max_poly_degree=3,
):
    """ANOVA e Tukey-Kramer / Regressão Polinomial para Delineamento em Quadrado Latino (DQL: Tratamento + Linha + Coluna)."""
    clean = []
    for r in records:
        y = r.get(resp_col)
        t = r.get(treat_col)
        rw = r.get(row_col)
        cl = r.get(col_col)
        if y is None or t is None or rw is None or cl is None:
            continue
        ts, rws, cls = str(t).strip(), str(rw).strip(), str(cl).strip()
        if not ts or not rws or not cls:
            continue
        try:
            yv = float(y)
            if math.isfinite(yv):
                clean.append((ts, rws, cls, yv))
        except Exception:
            pass

    if len(clean) < 6:
        return None

    treats = sorted({c[0] for c in clean})
    rows_lv = sorted({c[1] for c in clean})
    cols_lv = sorted({c[2] for c in clean})
    k, nr, nc, N = len(treats), len(rows_lv), len(cols_lv), len(clean)
    if k < 2 or nr < 2 or nc < 2:
        return None

    y = np.array([c[3] for c in clean], dtype=np.float64)
    grand_mean = float(np.mean(y))
    ss_total = float(np.sum((y - grand_mean) ** 2))
    df_total = N - 1

    t_groups = {t: [] for t in treats}
    r_groups = {rv: [] for rv in rows_lv}
    c_groups = {cv: [] for cv in cols_lv}
    for ts, rws, cls, yv in clean:
        t_groups[ts].append(yv)
        r_groups[rws].append(yv)
        c_groups[cls].append(yv)

    t_means = {t: float(np.mean(v)) for t, v in t_groups.items()}
    t_sds = {t: (float(np.std(v, ddof=1)) if len(v) > 1 else 0.0) for t, v in t_groups.items()}
    t_ns = {t: len(v) for t, v in t_groups.items()}

    is_balanced_dql = (
        k == nr == nc
        and N == k * k
        and all(len(v) == k for v in t_groups.values())
        and all(len(v) == k for v in r_groups.values())
        and all(len(v) == k for v in c_groups.values())
    )

    if is_balanced_dql:
        df_treat = k - 1
        df_row = nr - 1
        df_col = nc - 1
        ss_treat = sum(len(v) * ((t_means[t] - grand_mean) ** 2) for t, v in t_groups.items())
        r_means = {rv: float(np.mean(v)) for rv, v in r_groups.items()}
        c_means = {cv: float(np.mean(v)) for cv, v in c_groups.items()}
        ss_row = sum(len(v) * ((r_means[rv] - grand_mean) ** 2) for rv, v in r_groups.items())
        ss_col = sum(len(v) * ((c_means[cv] - grand_mean) ** 2) for cv, v in c_groups.items())
        ss_err = max(0.0, ss_total - ss_treat - ss_row - ss_col)
        df_err = df_total - df_treat - df_row - df_col
        residuals = [yv - t_means[ts] - r_means[rws] - c_means[cls] + 2.0 * grand_mean for ts, rws, cls, yv in clean]
    else:
        ones = np.ones((N, 1), dtype=np.float64)
        Xt = _dummy_matrix([c[0] for c in clean], treats)
        Xr = _dummy_matrix([c[1] for c in clean], rows_lv)
        Xc = _dummy_matrix([c[2] for c in clean], cols_lv)
        X_full = np.hstack([ones, Xt, Xr, Xc])
        ss_err, rank_f, res_arr = _ols_ss_res(X_full, y)
        df_err = N - rank_f
        ss_nt, rank_nt, _ = _ols_ss_res(np.hstack([ones, Xr, Xc]), y)
        ss_nr, rank_nr, _ = _ols_ss_res(np.hstack([ones, Xt, Xc]), y)
        ss_nc, rank_nc, _ = _ols_ss_res(np.hstack([ones, Xt, Xr]), y)
        ss_treat = max(0.0, ss_nt - ss_err)
        ss_row = max(0.0, ss_nr - ss_err)
        ss_col = max(0.0, ss_nc - ss_err)
        df_treat = max(1, rank_f - rank_nt)
        df_row = max(1, rank_f - rank_nr)
        df_col = max(1, rank_f - rank_nc)
        residuals = res_arr.tolist()

    if df_err < 1:
        return None

    ms_treat = ss_treat / float(df_treat)
    ms_row = ss_row / float(df_row)
    ms_col = ss_col / float(df_col)
    ms_err = ss_err / float(df_err)

    if ms_err > 1e-12:
        f_treat, f_row, f_col = ms_treat / ms_err, ms_row / ms_err, ms_col / ms_err
        p_treat = _f_sf_safe(f_treat, df_treat, df_err)
        p_row = _f_sf_safe(f_row, df_row, df_err)
        p_col = _f_sf_safe(f_col, df_col, df_err)
    else:
        f_treat = 0.0 if ms_treat <= 1e-12 else 9999.0
        f_row = 0.0 if ms_row <= 1e-12 else 9999.0
        f_col = 0.0 if ms_col <= 1e-12 else 9999.0
        p_treat = 1.0 if f_treat <= 0.0 else 0.0
        p_row = 1.0 if f_row <= 0.0 else 0.0
        p_col = 1.0 if f_col <= 0.0 else 0.0

    shapiro_w, shapiro_p, bart_s, bart_p, lev_s, lev_p = _compute_assumptions(
        residuals, [t_groups[t] for t in treats]
    )
    cv_exp = (math.sqrt(max(0.0, ms_err)) / abs(grand_mean)) * 100.0 if abs(grand_mean) > 1e-9 else 0.0
    sorted_t = sorted(treats, key=lambda t: t_means[t], reverse=True)
    t_letters, hsd_val = assign_tukey_kramer_letters(
        sorted_t, t_means, t_ns, ms_err, df_err, alpha=alpha, uppercase=False
    )

    anova_table = [
        {"source": "Tratamentos", "df": int(df_treat), "ss": float(ss_treat), "ms": float(ms_treat), "f": float(f_treat), "p": float(p_treat), "sig": _sig_code(p_treat)},
        {"source": "Linhas", "df": int(df_row), "ss": float(ss_row), "ms": float(ms_row), "f": float(f_row), "p": float(p_row), "sig": _sig_code(p_row)},
        {"source": "Colunas", "df": int(df_col), "ss": float(ss_col), "ms": float(ms_col), "f": float(f_col), "p": float(p_col), "sig": _sig_code(p_col)},
        {"source": "Resíduo (Erro)", "df": int(df_err), "ss": float(ss_err), "ms": float(ms_err), "f": None, "p": None, "sig": ""},
        {"source": "Total", "df": int(df_total), "ss": float(ss_total), "ms": None, "f": None, "p": None, "sig": ""},
    ]

    res_out = {
        "variable": resp_col,
        "design": "DQL",
        "alpha": float(alpha),
        "N": N,
        "k": k,
        "b_cnt": nr,
        "grand_mean": grand_mean,
        "cv_pct": cv_exp,
        "df_treat": df_treat, "ss_treat": ss_treat, "ms_treat": ms_treat, "f_treat": f_treat, "p_treat": p_treat,
        "df_row": df_row, "ss_row": ss_row, "ms_row": ms_row, "f_row": f_row, "p_row": p_row,
        "df_col": df_col, "ss_col": ss_col, "ms_col": ms_col, "f_col": f_col, "p_col": p_col,
        "df_block": 0, "ss_block": 0.0, "ms_block": 0.0, "f_block": 0.0, "p_block": 1.0,
        "df_err": df_err, "ss_err": ss_err, "ms_err": ms_err,
        "df_total": df_total, "ss_total": ss_total,
        "anova_table": anova_table,
        "shapiro_w": shapiro_w, "shapiro_p": shapiro_p,
        "bartlett_stat": bart_s, "bartlett_p": bart_p,
        "levene_stat": lev_s, "levene_p": lev_p,
        "hsd_5pct": hsd_val, "hsd_alpha": hsd_val,
        "sorted_treats": sorted_t,
        "means": t_means, "sds": t_sds, "ns": t_ns,
        "letters": t_letters, "groups": t_groups,
        "treatment_nature": "Qualitativo",
        "dose_unit": "",
        "regression": None,
    }

    eff_nat, resolved_dmap, eff_unit = _resolve_factor_doses(
        records,
        treat_col,
        treats,
        nature_arg=treatment_nature,
        dose_map_arg=dose_map,
        unit_arg=dose_unit,
        type_cols=("Trat_Tipo",),
        val_cols=("Dose_Val",),
        unit_cols=("Dose_Unid",),
    )
    if eff_nat == "Quantitativo" and resolved_dmap:
        x_obs, y_obs = [], []
        dose_lbls = {}
        for t_lv, _, _, yv in clean:
            if t_lv in resolved_dmap:
                dv = resolved_dmap[t_lv]
                x_obs.append(dv)
                y_obs.append(yv)
                dose_lbls.setdefault(dv, t_lv)
        reg = fit_polynomial_regression_anova(
            x_obs,
            y_obs,
            df_err=df_err,
            qm_err=ms_err,
            sq_trat=ss_treat,
            df_trat=df_treat,
            alpha=alpha,
            max_degree=max_poly_degree,
            unit=eff_unit,
            anova_sig=(p_treat < alpha),
            dose_labels=dose_lbls,
        )
        if reg.get("applicable"):
            res_out["treatment_nature"] = "Quantitativo"
            res_out["dose_unit"] = eff_unit
            res_out["dose_map"] = dict(resolved_dmap)
            res_out["regression"] = reg
            res_out["sorted_treats"] = sorted(treats, key=lambda t: resolved_dmap.get(t, float("inf")))

    res_out["assumption_alerts"] = build_assumption_alerts(res_out, kind="EXPERIMENTAL")
    return res_out


def _build_two_factor_posthoc(
    levels_a,
    levels_b,
    cell_groups,
    a_groups,
    b_groups,
    p_ab,
    ms_err_a,
    df_err_a,
    ms_err_b,
    df_err_b,
    alpha=0.05,
    use_satterthwaite=False,
):
    """Calcula efeitos marginais e, quando interação A x B é significativa, desdobramento completo
    (minúsculas comparam A dentro de B_j; MAIÚSCULAS comparam B dentro de A_i)."""
    a_means = {lv: float(np.mean(v)) for lv, v in a_groups.items()}
    a_sds = {lv: (float(np.std(v, ddof=1)) if len(v) > 1 else 0.0) for lv, v in a_groups.items()}
    a_ns = {lv: len(v) for lv, v in a_groups.items()}
    a_sorted = sorted(levels_a, key=lambda x: a_means[x], reverse=True)
    a_letters, hsd_a = assign_tukey_kramer_letters(a_sorted, a_means, a_ns, ms_err_a, df_err_a, alpha=alpha, uppercase=False)

    b_means = {lv: float(np.mean(v)) for lv, v in b_groups.items()}
    b_sds = {lv: (float(np.std(v, ddof=1)) if len(v) > 1 else 0.0) for lv, v in b_groups.items()}
    b_ns = {lv: len(v) for lv, v in b_groups.items()}
    b_sorted = sorted(levels_b, key=lambda x: b_means[x], reverse=True)
    b_letters, hsd_b = assign_tukey_kramer_letters(b_sorted, b_means, b_ns, ms_err_b, df_err_b, alpha=alpha, uppercase=False)

    marginal_a = {"sorted_levels": a_sorted, "means": a_means, "sds": a_sds, "ns": a_ns, "letters": a_letters, "hsd": hsd_a}
    marginal_b = {"sorted_levels": b_sorted, "means": b_means, "sds": b_sds, "ns": b_ns, "letters": b_letters, "hsd": hsd_b}

    inter_sig = bool(float(p_ab) < float(alpha))
    satt_ms = None
    satt_df = None
    unfolding = None

    # Erro e GL usados para A dentro de B_j
    nb = len(levels_b)
    if use_satterthwaite and nb >= 2:
        ms_a_in_b = (float(ms_err_a) + (nb - 1) * float(ms_err_b)) / float(nb)
        num = (float(ms_err_a) + (nb - 1) * float(ms_err_b)) ** 2
        den = (
            ((float(ms_err_a) ** 2) / max(1.0, float(df_err_a)))
            + ((((nb - 1) * float(ms_err_b)) ** 2) / max(1.0, float(df_err_b)))
        )
        df_a_in_b = (num / den) if den > 1e-18 else max(1.0, float(df_err_b))
        satt_ms = float(ms_a_in_b)
        satt_df = float(df_a_in_b)
    else:
        ms_a_in_b = float(ms_err_b)
        df_a_in_b = float(df_err_b)

    col_letters_map = {}  # (a, b) -> minúscula (A dentro de B_j)
    row_letters_map = {}  # (a, b) -> MAIÚSCULA (B dentro de A_i)

    if inter_sig:
        a_within_b = {}
        for bj in levels_b:
            sub_m = {ai: float(np.mean(cell_groups[(ai, bj)])) for ai in levels_a if cell_groups.get((ai, bj))}
            sub_n = {ai: len(cell_groups[(ai, bj)]) for ai in levels_a if cell_groups.get((ai, bj))}
            sub_all = [y for ai in sub_m for y in cell_groups[(ai, bj)]]
            g_bj = float(np.mean(sub_all)) if sub_all else 0.0
            ss_simple = sum(sub_n[ai] * ((sub_m[ai] - g_bj) ** 2) for ai in sub_m)
            df_simple = max(1, len(sub_m) - 1)
            ms_simple = ss_simple / float(df_simple)
            f_simple = (ms_simple / ms_a_in_b) if ms_a_in_b > 1e-12 else 0.0
            p_simple = _f_sf_safe(f_simple, df_simple, df_a_in_b) if ms_a_in_b > 1e-12 else 1.0
            s_lv = sorted(sub_m.keys(), key=lambda x: sub_m[x], reverse=True)
            lets, hsd_s = assign_tukey_kramer_letters(s_lv, sub_m, sub_n, ms_a_in_b, df_a_in_b, alpha=alpha, uppercase=False)
            for ai, l_c in lets.items():
                col_letters_map[(ai, bj)] = l_c
            a_within_b[bj] = {
                "f": float(f_simple), "p": float(p_simple), "sig": _sig_code(p_simple),
                "ms_err": float(ms_a_in_b), "df_err": float(df_a_in_b), "hsd": float(hsd_s),
                "sorted_levels": s_lv, "means": sub_m, "letters": lets,
            }

        b_within_a = {}
        for ai in levels_a:
            sub_m = {bj: float(np.mean(cell_groups[(ai, bj)])) for bj in levels_b if cell_groups.get((ai, bj))}
            sub_n = {bj: len(cell_groups[(ai, bj)]) for bj in levels_b if cell_groups.get((ai, bj))}
            sub_all = [y for bj in sub_m for y in cell_groups[(ai, bj)]]
            g_ai = float(np.mean(sub_all)) if sub_all else 0.0
            ss_simple = sum(sub_n[bj] * ((sub_m[bj] - g_ai) ** 2) for bj in sub_m)
            df_simple = max(1, len(sub_m) - 1)
            ms_simple = ss_simple / float(df_simple)
            f_simple = (ms_simple / float(ms_err_b)) if float(ms_err_b) > 1e-12 else 0.0
            p_simple = _f_sf_safe(f_simple, df_simple, float(df_err_b)) if float(ms_err_b) > 1e-12 else 1.0
            s_lv = sorted(sub_m.keys(), key=lambda x: sub_m[x], reverse=True)
            lets, hsd_s = assign_tukey_kramer_letters(s_lv, sub_m, sub_n, ms_err_b, df_err_b, alpha=alpha, uppercase=True)
            for bj, l_r in lets.items():
                row_letters_map[(ai, bj)] = l_r
            b_within_a[ai] = {
                "f": float(f_simple), "p": float(p_simple), "sig": _sig_code(p_simple),
                "ms_err": float(ms_err_b), "df_err": float(df_err_b), "hsd": float(hsd_s),
                "sorted_levels": s_lv, "means": sub_m, "letters": lets,
            }

        unfolding = {"a_within_b": a_within_b, "b_within_a": b_within_a}

    cell_means = {}
    flat_means = {}
    flat_sds = {}
    flat_ns = {}
    flat_letters = {}
    flat_groups = {}
    for ai in levels_a:
        for bj in levels_b:
            vals = cell_groups.get((ai, bj), [])
            if not vals:
                continue
            key = f"{ai} | {bj}"
            mv = float(np.mean(vals))
            sv = float(np.std(vals, ddof=1)) if len(vals) > 1 else 0.0
            nv = len(vals)
            lc = col_letters_map.get((ai, bj), "")
            lr = row_letters_map.get((ai, bj), "")
            comb_let = f"{lc}{lr}".strip() or f"{a_letters.get(ai, '')}/{b_letters.get(bj, '')}"
            cell_means[key] = {
                "a": ai, "b": bj, "mean": mv, "sd": sv, "n": nv,
                "letter_col": lc, "letter_row": lr,
                "label": f"{mv:.4f} {lc}{lr}".strip() if inter_sig else f"{mv:.4f}",
            }
            flat_means[key] = mv
            flat_sds[key] = sv
            flat_ns[key] = nv
            flat_letters[key] = comb_let
            flat_groups[key] = vals

    sorted_cells = sorted(flat_means.keys(), key=lambda x: flat_means[x], reverse=True)
    return (
        marginal_a, marginal_b, cell_means, unfolding, inter_sig,
        satt_ms, satt_df, sorted_cells, flat_means, flat_sds, flat_ns, flat_letters, flat_groups,
    )


def _build_two_factor_regressions(
    clean,
    levels_a,
    levels_b,
    cell_groups,
    inter_sig,
    unfolding,
    fa_nature,
    fa_dmap,
    fa_unit,
    fb_nature,
    fb_dmap,
    fb_unit,
    ss_a,
    df_a,
    p_a,
    ms_err_a,
    df_err_a,
    ss_b,
    df_b,
    p_b,
    ms_err_b,
    df_err_b,
    ms_err_a_in_b,
    df_err_a_in_b,
    alpha=0.05,
    max_poly_degree=3,
):
    """Constrói regressões polinomiais marginais ou desdobradas (A em B_j / B em A_i) para Fatorial e Split-Plot."""
    reg_eff = {
        "main_A": None,
        "main_B": None,
        "A_within_B": {},
        "B_within_A": {},
    }
    if fa_nature != "Quantitativo" and fb_nature != "Quantitativo":
        return reg_eff

    if not inter_sig:
        if fa_nature == "Quantitativo" and fa_dmap:
            xa, ya, lbl_a = [], [], {}
            for fas, _, _, yv in clean:
                if fas in fa_dmap:
                    dv = fa_dmap[fas]
                    xa.append(dv)
                    ya.append(yv)
                    lbl_a.setdefault(dv, fas)
            r_a = fit_polynomial_regression_anova(
                xa, ya, df_err=df_err_a, qm_err=ms_err_a,
                sq_trat=ss_a, df_trat=df_a, alpha=alpha,
                max_degree=max_poly_degree, unit=fa_unit,
                anova_sig=(p_a < alpha), dose_labels=lbl_a,
            )
            if r_a.get("applicable"):
                reg_eff["main_A"] = r_a

        if fb_nature == "Quantitativo" and fb_dmap:
            xb, yb, lbl_b = [], [], {}
            for _, fbs, _, yv in clean:
                if fbs in fb_dmap:
                    dv = fb_dmap[fbs]
                    xb.append(dv)
                    yb.append(yv)
                    lbl_b.setdefault(dv, fbs)
            r_b = fit_polynomial_regression_anova(
                xb, yb, df_err=df_err_b, qm_err=ms_err_b,
                sq_trat=ss_b, df_trat=df_b, alpha=alpha,
                max_degree=max_poly_degree, unit=fb_unit,
                anova_sig=(p_b < alpha), dose_labels=lbl_b,
            )
            if r_b.get("applicable"):
                reg_eff["main_B"] = r_b
    else:
        unf_ab = (unfolding or {}).get("a_within_b") or {}
        unf_ba = (unfolding or {}).get("b_within_a") or {}
        if fa_nature == "Quantitativo" and fa_dmap:
            for bj in levels_b:
                xa, ya, lbl_a = [], [], {}
                for ai in levels_a:
                    vals = cell_groups.get((ai, bj), [])
                    if ai in fa_dmap and vals:
                        dv = fa_dmap[ai]
                        lbl_a.setdefault(dv, ai)
                        for yv in vals:
                            xa.append(dv)
                            ya.append(yv)
                if len(xa) >= 3:
                    p_sl = float((unf_ab.get(bj) or {}).get("p", 1.0))
                    r_sl = fit_polynomial_regression_anova(
                        xa, ya, df_err=df_err_a_in_b, qm_err=ms_err_a_in_b,
                        alpha=alpha, max_degree=max_poly_degree, unit=fa_unit,
                        anova_sig=(p_sl < alpha), dose_labels=lbl_a,
                    )
                    if r_sl.get("applicable"):
                        reg_eff["A_within_B"][bj] = r_sl

        if fb_nature == "Quantitativo" and fb_dmap:
            for ai in levels_a:
                xb, yb, lbl_b = [], [], {}
                for bj in levels_b:
                    vals = cell_groups.get((ai, bj), [])
                    if bj in fb_dmap and vals:
                        dv = fb_dmap[bj]
                        lbl_b.setdefault(dv, bj)
                        for yv in vals:
                            xb.append(dv)
                            yb.append(yv)
                if len(xb) >= 3:
                    p_sl = float((unf_ba.get(ai) or {}).get("p", 1.0))
                    r_sl = fit_polynomial_regression_anova(
                        xb, yb, df_err=df_err_b, qm_err=ms_err_b,
                        alpha=alpha, max_degree=max_poly_degree, unit=fb_unit,
                        anova_sig=(p_sl < alpha), dose_labels=lbl_b,
                    )
                    if r_sl.get("applicable"):
                        reg_eff["B_within_A"][ai] = r_sl

    return reg_eff


def run_factorial2_anova(
    records,
    resp_col,
    factor_a_col,
    factor_b_col,
    block_col=None,
    design_mode=1,
    alpha=0.05,
    factor_a_nature="Auto",
    factor_b_nature="Auto",
    factor_a_doses=None,
    factor_b_doses=None,
    factor_a_unit="",
    factor_b_unit="",
    max_poly_degree=3,
):
    """ANOVA e desdobramento automático (Tukey / Regressão Polinomial) para Esquema Fatorial Duplo (A x B) em DIC (0) ou DBC (1)."""
    clean = []
    for r in records:
        y = r.get(resp_col)
        fa = r.get(factor_a_col)
        fb = r.get(factor_b_col)
        bl = r.get(block_col) if block_col else "B01"
        if y is None or fa is None or fb is None:
            continue
        fas, fbs = str(fa).strip(), str(fb).strip()
        bls = str(bl).strip() if bl is not None and str(bl).strip() else "B01"
        if not fas or not fbs:
            continue
        try:
            yv = float(y)
            if math.isfinite(yv):
                clean.append((fas, fbs, bls, yv))
        except Exception:
            pass

    if len(clean) < 6:
        return None

    levels_a = sorted({c[0] for c in clean})
    levels_b = sorted({c[1] for c in clean})
    blocks = sorted({c[2] for c in clean})
    na, nb, nr, N = len(levels_a), len(levels_b), len(blocks), len(clean)
    if na < 2 or nb < 2:
        return None

    fa_nat, fa_dmap, fa_unit = _resolve_factor_doses(
        records, factor_a_col, levels_a,
        nature_arg=factor_a_nature, dose_map_arg=factor_a_doses, unit_arg=factor_a_unit,
        type_cols=("FatorA_Tipo",), val_cols=("FatorA_Val",), unit_cols=("FatorA_Unid",),
    )
    fb_nat, fb_dmap, fb_unit = _resolve_factor_doses(
        records, factor_b_col, levels_b,
        nature_arg=factor_b_nature, dose_map_arg=factor_b_doses, unit_arg=factor_b_unit,
        type_cols=("FatorB_Tipo",), val_cols=("FatorB_Val",), unit_cols=("FatorB_Unid",),
    )
    if fa_nat == "Quantitativo" and fa_dmap:
        levels_a = sorted(levels_a, key=lambda lv: fa_dmap.get(lv, float("inf")))
    if fb_nat == "Quantitativo" and fb_dmap:
        levels_b = sorted(levels_b, key=lambda lv: fb_dmap.get(lv, float("inf")))

    y = np.array([c[3] for c in clean], dtype=np.float64)
    grand_mean = float(np.mean(y))
    ss_total = float(np.sum((y - grand_mean) ** 2))
    df_total = N - 1

    a_groups = {lv: [] for lv in levels_a}
    b_groups = {lv: [] for lv in levels_b}
    bl_groups = {lv: [] for lv in blocks}
    cell_groups = {}
    for fas, fbs, bls, yv in clean:
        a_groups[fas].append(yv)
        b_groups[fbs].append(yv)
        bl_groups[bls].append(yv)
        cell_groups.setdefault((fas, fbs), []).append(yv)

    use_dbc = (int(design_mode) == 1 and nr > 1)
    cell_sizes = [len(cell_groups.get((ai, bj), [])) for ai in levels_a for bj in levels_b]
    is_balanced = (
        all(sz > 0 and sz == cell_sizes[0] for sz in cell_sizes)
        and (not use_dbc or (cell_sizes[0] == nr and N == na * nb * nr))
    )

    if is_balanced:
        r_rep = cell_sizes[0]
        a_m = {lv: float(np.mean(v)) for lv, v in a_groups.items()}
        b_m = {lv: float(np.mean(v)) for lv, v in b_groups.items()}
        bl_m = {lv: float(np.mean(v)) for lv, v in bl_groups.items()}
        c_m = {k_c: float(np.mean(v)) for k_c, v in cell_groups.items()}

        df_a = na - 1
        df_b = nb - 1
        df_ab = (na - 1) * (nb - 1)
        ss_a = sum(len(v) * ((a_m[lv] - grand_mean) ** 2) for lv, v in a_groups.items())
        ss_b = sum(len(v) * ((b_m[lv] - grand_mean) ** 2) for lv, v in b_groups.items())
        ss_cells = sum(len(v) * ((c_m[kc] - grand_mean) ** 2) for kc, v in cell_groups.items())
        ss_ab = max(0.0, ss_cells - ss_a - ss_b)

        if use_dbc:
            df_block = nr - 1
            ss_block = sum(len(v) * ((bl_m[lv] - grand_mean) ** 2) for lv, v in bl_groups.items())
            ss_err = max(0.0, ss_total - ss_block - ss_cells)
            df_err = df_total - df_block - (na * nb - 1)
            residuals = [yv - c_m[(fas, fbs)] - bl_m[bls] + grand_mean for fas, fbs, bls, yv in clean]
        else:
            df_block = 0
            ss_block = 0.0
            ss_err = max(0.0, ss_total - ss_cells)
            df_err = df_total - (na * nb - 1)
            residuals = [yv - c_m[(fas, fbs)] for fas, fbs, _, yv in clean]
    else:
        ones = np.ones((N, 1), dtype=np.float64)
        Xa = _dummy_matrix([c[0] for c in clean], levels_a)
        Xb = _dummy_matrix([c[1] for c in clean], levels_b)
        Xab_cols = [Xa[:, i:i + 1] * Xb[:, j:j + 1] for i in range(Xa.shape[1]) for j in range(Xb.shape[1])]
        Xab = np.hstack(Xab_cols) if Xab_cols else np.zeros((N, 0), dtype=np.float64)
        Xbl = _dummy_matrix([c[2] for c in clean], blocks) if use_dbc else np.zeros((N, 0), dtype=np.float64)

        X_full = np.hstack([ones, Xbl, Xa, Xb, Xab])
        ss_err, rank_f, res_arr = _ols_ss_res(X_full, y)
        df_err = N - rank_f
        # Tipo II: interação contra modelo completo; efeitos principais contra modelo aditivo
        X_add = np.hstack([ones, Xbl, Xa, Xb])
        ss_add, rank_add, _ = _ols_ss_res(X_add, y)
        ss_ab = max(0.0, ss_add - ss_err)
        df_ab = max(1, rank_f - rank_add)

        ss_no_a, rank_na, _ = _ols_ss_res(np.hstack([ones, Xbl, Xb]), y)
        ss_a = max(0.0, ss_no_a - ss_add)
        df_a = max(1, rank_add - rank_na)

        ss_no_b, rank_nb, _ = _ols_ss_res(np.hstack([ones, Xbl, Xa]), y)
        ss_b = max(0.0, ss_no_b - ss_add)
        df_b = max(1, rank_add - rank_nb)

        if use_dbc:
            ss_no_bl, rank_nbl, _ = _ols_ss_res(np.hstack([ones, Xa, Xb, Xab]), y)
            ss_block = max(0.0, ss_no_bl - ss_err)
            df_block = max(1, rank_f - rank_nbl)
        else:
            ss_block, df_block = 0.0, 0
        residuals = res_arr.tolist()

    if df_err < 1:
        return None

    ms_a = ss_a / float(df_a)
    ms_b = ss_b / float(df_b)
    ms_ab = ss_ab / float(df_ab)
    ms_block = (ss_block / float(df_block)) if df_block > 0 else 0.0
    ms_err = ss_err / float(df_err)

    if ms_err > 1e-12:
        f_a, f_b, f_ab = ms_a / ms_err, ms_b / ms_err, ms_ab / ms_err
        f_block = (ms_block / ms_err) if df_block > 0 else 0.0
        p_a = _f_sf_safe(f_a, df_a, df_err)
        p_b = _f_sf_safe(f_b, df_b, df_err)
        p_ab = _f_sf_safe(f_ab, df_ab, df_err)
        p_block = _f_sf_safe(f_block, df_block, df_err) if df_block > 0 else 1.0
    else:
        f_a = 0.0 if ms_a <= 1e-12 else 9999.0
        f_b = 0.0 if ms_b <= 1e-12 else 9999.0
        f_ab = 0.0 if ms_ab <= 1e-12 else 9999.0
        f_block = 0.0 if (df_block == 0 or ms_block <= 1e-12) else 9999.0
        p_a = 1.0 if f_a <= 0.0 else 0.0
        p_b = 1.0 if f_b <= 0.0 else 0.0
        p_ab = 1.0 if f_ab <= 0.0 else 0.0
        p_block = 1.0 if f_block <= 0.0 else 0.0

    shapiro_w, shapiro_p, bart_s, bart_p, lev_s, lev_p = _compute_assumptions(
        residuals, list(cell_groups.values())
    )
    cv_exp = (math.sqrt(max(0.0, ms_err)) / abs(grand_mean)) * 100.0 if abs(grand_mean) > 1e-9 else 0.0

    (
        marginal_a, marginal_b, cell_means, unfolding, inter_sig,
        _satt_ms, _satt_df, sorted_cells, flat_means, flat_sds, flat_ns, flat_letters, flat_groups,
    ) = _build_two_factor_posthoc(
        levels_a, levels_b, cell_groups, a_groups, b_groups,
        p_ab, ms_err, df_err, ms_err, df_err, alpha=alpha, use_satterthwaite=False,
    )

    anova_table = []
    if df_block > 0:
        anova_table.append({"source": "Blocos", "df": int(df_block), "ss": float(ss_block), "ms": float(ms_block), "f": float(f_block), "p": float(p_block), "sig": _sig_code(p_block)})
    anova_table.extend([
        {"source": f"Fator A ({factor_a_col})", "df": int(df_a), "ss": float(ss_a), "ms": float(ms_a), "f": float(f_a), "p": float(p_a), "sig": _sig_code(p_a)},
        {"source": f"Fator B ({factor_b_col})", "df": int(df_b), "ss": float(ss_b), "ms": float(ms_b), "f": float(f_b), "p": float(p_b), "sig": _sig_code(p_b)},
        {"source": "Interação A x B", "df": int(df_ab), "ss": float(ss_ab), "ms": float(ms_ab), "f": float(f_ab), "p": float(p_ab), "sig": _sig_code(p_ab)},
        {"source": "Resíduo (Erro)", "df": int(df_err), "ss": float(ss_err), "ms": float(ms_err), "f": None, "p": None, "sig": ""},
        {"source": "Total", "df": int(df_total), "ss": float(ss_total), "ms": None, "f": None, "p": None, "sig": ""},
    ])

    res_out = {
        "variable": resp_col,
        "design": "FATORIAL_DBC" if use_dbc else "FATORIAL_DIC",
        "alpha": float(alpha),
        "N": N,
        "k": len(sorted_cells),
        "b_cnt": nr,
        "grand_mean": grand_mean,
        "cv_pct": cv_exp,
        "factor_a_name": str(factor_a_col),
        "factor_b_name": str(factor_b_col),
        "levels_a": levels_a,
        "levels_b": levels_b,
        "df_a": df_a, "ss_a": ss_a, "ms_a": ms_a, "f_a": f_a, "p_a": p_a,
        "df_b": df_b, "ss_b": ss_b, "ms_b": ms_b, "f_b": f_b, "p_b": p_b,
        "df_ab": df_ab, "ss_ab": ss_ab, "ms_ab": ms_ab, "f_ab": f_ab, "p_ab": p_ab,
        "df_treat": df_ab, "ss_treat": ss_ab, "ms_treat": ms_ab, "f_treat": f_ab, "p_treat": p_ab,
        "df_block": df_block, "ss_block": ss_block, "ms_block": ms_block, "f_block": f_block, "p_block": p_block,
        "df_err": df_err, "ss_err": ss_err, "ms_err": ms_err,
        "df_total": df_total, "ss_total": ss_total,
        "interaction_significant": inter_sig,
        "anova_table": anova_table,
        "marginal_a": marginal_a,
        "marginal_b": marginal_b,
        "cell_means": cell_means,
        "unfolding": unfolding,
        "shapiro_w": shapiro_w, "shapiro_p": shapiro_p,
        "bartlett_stat": bart_s, "bartlett_p": bart_p,
        "levene_stat": lev_s, "levene_p": lev_p,
        "hsd_5pct": marginal_a["hsd"], "hsd_alpha": marginal_a["hsd"],
        "sorted_treats": sorted_cells,
        "means": flat_means, "sds": flat_sds, "ns": flat_ns,
        "letters": flat_letters, "groups": flat_groups,
        "factor_a_nature": fa_nat,
        "factor_b_nature": fb_nat,
        "factor_a_unit": fa_unit,
        "factor_b_unit": fb_unit,
        "regression_effects": _build_two_factor_regressions(
            clean, levels_a, levels_b, cell_groups, inter_sig, unfolding,
            fa_nat, fa_dmap, fa_unit, fb_nat, fb_dmap, fb_unit,
            ss_a, df_a, p_a, ms_err, df_err,
            ss_b, df_b, p_b, ms_err, df_err,
            ms_err, df_err,
            alpha=alpha, max_poly_degree=max_poly_degree,
        ),
    }
    res_out["assumption_alerts"] = build_assumption_alerts(res_out, kind="EXPERIMENTAL")
    return res_out


def run_splitplot_anova(
    records,
    resp_col,
    whole_plot_col,
    subplot_col,
    block_col,
    design_mode=1,
    alpha=0.05,
    factor_a_nature="Auto",
    factor_b_nature="Auto",
    factor_a_doses=None,
    factor_b_doses=None,
    factor_a_unit="",
    factor_b_unit="",
    max_poly_degree=3,
):
    """ANOVA de Parcelas Subdivididas (Split-Plot) em DIC (0) ou DBC (1) com Erro A, Erro B, Satterthwaite (1946) e Regressão Polinomial."""
    clean = []
    for r in records:
        y = r.get(resp_col)
        fa = r.get(whole_plot_col)
        fb = r.get(subplot_col)
        bl = r.get(block_col) if block_col else None
        if y is None or fa is None or fb is None or bl is None:
            continue
        fas, fbs, bls = str(fa).strip(), str(fb).strip(), str(bl).strip()
        if not fas or not fbs or not bls:
            continue
        try:
            yv = float(y)
            if math.isfinite(yv):
                clean.append((fas, fbs, bls, yv))
        except Exception:
            pass

    if len(clean) < 8:
        return None

    levels_a = sorted({c[0] for c in clean})
    levels_b = sorted({c[1] for c in clean})
    blocks = sorted({c[2] for c in clean})
    na, nb, nr, N = len(levels_a), len(levels_b), len(blocks), len(clean)
    if na < 2 or nb < 2 or nr < 2:
        return None

    fa_nat, fa_dmap, fa_unit = _resolve_factor_doses(
        records, whole_plot_col, levels_a,
        nature_arg=factor_a_nature, dose_map_arg=factor_a_doses, unit_arg=factor_a_unit,
        type_cols=("FatorA_Tipo",), val_cols=("FatorA_Val",), unit_cols=("FatorA_Unid",),
    )
    fb_nat, fb_dmap, fb_unit = _resolve_factor_doses(
        records, subplot_col, levels_b,
        nature_arg=factor_b_nature, dose_map_arg=factor_b_doses, unit_arg=factor_b_unit,
        type_cols=("FatorB_Tipo",), val_cols=("FatorB_Val",), unit_cols=("FatorB_Unid",),
    )
    if fa_nat == "Quantitativo" and fa_dmap:
        levels_a = sorted(levels_a, key=lambda lv: fa_dmap.get(lv, float("inf")))
    if fb_nat == "Quantitativo" and fb_dmap:
        levels_b = sorted(levels_b, key=lambda lv: fb_dmap.get(lv, float("inf")))

    y = np.array([c[3] for c in clean], dtype=np.float64)
    grand_mean = float(np.mean(y))
    ss_total = float(np.sum((y - grand_mean) ** 2))
    df_total = N - 1

    a_groups = {lv: [] for lv in levels_a}
    b_groups = {lv: [] for lv in levels_b}
    bl_groups = {lv: [] for lv in blocks}
    wp_groups = {}   # (a, block) -> parcela principal
    cell_groups = {} # (a, b) -> subparcelas
    for fas, fbs, bls, yv in clean:
        a_groups[fas].append(yv)
        b_groups[fbs].append(yv)
        bl_groups[bls].append(yv)
        wp_groups.setdefault((fas, bls), []).append(yv)
        cell_groups.setdefault((fas, fbs), []).append(yv)

    use_dbc = (int(design_mode) == 1)
    a_m = {lv: float(np.mean(v)) for lv, v in a_groups.items()}
    b_m = {lv: float(np.mean(v)) for lv, v in b_groups.items()}
    bl_m = {lv: float(np.mean(v)) for lv, v in bl_groups.items()}
    wp_m = {k_w: float(np.mean(v)) for k_w, v in wp_groups.items()}
    c_m = {k_c: float(np.mean(v)) for k_c, v in cell_groups.items()}

    ss_wp_total = sum(len(v) * ((wp_m[kw] - grand_mean) ** 2) for kw, v in wp_groups.items())
    df_wp_total = len(wp_groups) - 1

    df_a = na - 1
    ss_a = sum(len(v) * ((a_m[lv] - grand_mean) ** 2) for lv, v in a_groups.items())
    if use_dbc:
        df_block = nr - 1
        ss_block = sum(len(v) * ((bl_m[lv] - grand_mean) ** 2) for lv, v in bl_groups.items())
        ss_err_a = max(0.0, ss_wp_total - ss_a - ss_block)
        df_err_a = df_wp_total - df_a - df_block
    else:
        df_block = 0
        ss_block = 0.0
        ss_err_a = max(0.0, ss_wp_total - ss_a)
        df_err_a = df_wp_total - df_a

    df_b = nb - 1
    ss_b = sum(len(v) * ((b_m[lv] - grand_mean) ** 2) for lv, v in b_groups.items())
    ss_cells = sum(len(v) * ((c_m[kc] - grand_mean) ** 2) for kc, v in cell_groups.items())
    ss_ab = max(0.0, ss_cells - ss_a - ss_b)
    df_ab = (na - 1) * (nb - 1)

    ss_err_b = max(0.0, ss_total - ss_wp_total - ss_b - ss_ab)
    df_err_b = df_total - df_wp_total - df_b - df_ab

    if df_err_a < 1 or df_err_b < 1:
        return None

    ms_a = ss_a / float(df_a)
    ms_block = (ss_block / float(df_block)) if df_block > 0 else 0.0
    ms_err_a = ss_err_a / float(df_err_a)
    ms_b = ss_b / float(df_b)
    ms_ab = ss_ab / float(df_ab)
    ms_err_b = ss_err_b / float(df_err_b)

    if ms_err_a > 1e-12:
        f_a = ms_a / ms_err_a
        p_a = _f_sf_safe(f_a, df_a, df_err_a)
        f_block = (ms_block / ms_err_a) if df_block > 0 else 0.0
        p_block = _f_sf_safe(f_block, df_block, df_err_a) if df_block > 0 else 1.0
    else:
        f_a = 0.0 if ms_a <= 1e-12 else 9999.0
        p_a = 1.0 if f_a <= 0.0 else 0.0
        f_block = 0.0 if (df_block == 0 or ms_block <= 1e-12) else 9999.0
        p_block = 1.0 if f_block <= 0.0 else 0.0

    if ms_err_b > 1e-12:
        f_b = ms_b / ms_err_b
        f_ab = ms_ab / ms_err_b
        p_b = _f_sf_safe(f_b, df_b, df_err_b)
        p_ab = _f_sf_safe(f_ab, df_ab, df_err_b)
    else:
        f_b = 0.0 if ms_b <= 1e-12 else 9999.0
        f_ab = 0.0 if ms_ab <= 1e-12 else 9999.0
        p_b = 1.0 if f_b <= 0.0 else 0.0
        p_ab = 1.0 if f_ab <= 0.0 else 0.0

    residuals_b = [yv - wp_m[(fas, bls)] - c_m[(fas, fbs)] + a_m[fas] for fas, fbs, bls, yv in clean]
    shapiro_w, shapiro_p, bart_s, bart_p, lev_s, lev_p = _compute_assumptions(
        residuals_b, list(cell_groups.values())
    )

    cv_a = (math.sqrt(max(0.0, ms_err_a)) / abs(grand_mean)) * 100.0 if abs(grand_mean) > 1e-9 else 0.0
    cv_b = (math.sqrt(max(0.0, ms_err_b)) / abs(grand_mean)) * 100.0 if abs(grand_mean) > 1e-9 else 0.0

    (
        marginal_a, marginal_b, cell_means, unfolding, inter_sig,
        satt_ms, satt_df, sorted_cells, flat_means, flat_sds, flat_ns, flat_letters, flat_groups,
    ) = _build_two_factor_posthoc(
        levels_a, levels_b, cell_groups, a_groups, b_groups,
        p_ab, ms_err_a, df_err_a, ms_err_b, df_err_b, alpha=alpha, use_satterthwaite=True,
    )

    anova_table = []
    if df_block > 0:
        anova_table.append({"source": "Blocos", "df": int(df_block), "ss": float(ss_block), "ms": float(ms_block), "f": float(f_block), "p": float(p_block), "sig": _sig_code(p_block)})
    anova_table.extend([
        {"source": f"Parcela — Fator A ({whole_plot_col})", "df": int(df_a), "ss": float(ss_a), "ms": float(ms_a), "f": float(f_a), "p": float(p_a), "sig": _sig_code(p_a)},
        {"source": "Erro A (Parcela)", "df": int(df_err_a), "ss": float(ss_err_a), "ms": float(ms_err_a), "f": None, "p": None, "sig": ""},
        {"source": f"Subparcela — Fator B ({subplot_col})", "df": int(df_b), "ss": float(ss_b), "ms": float(ms_b), "f": float(f_b), "p": float(p_b), "sig": _sig_code(p_b)},
        {"source": "Interação A x B", "df": int(df_ab), "ss": float(ss_ab), "ms": float(ms_ab), "f": float(f_ab), "p": float(p_ab), "sig": _sig_code(p_ab)},
        {"source": "Erro B (Subparcela)", "df": int(df_err_b), "ss": float(ss_err_b), "ms": float(ms_err_b), "f": None, "p": None, "sig": ""},
        {"source": "Total", "df": int(df_total), "ss": float(ss_total), "ms": None, "f": None, "p": None, "sig": ""},
    ])

    res_out = {
        "variable": resp_col,
        "design": "SPLITPLOT_DBC" if use_dbc else "SPLITPLOT_DIC",
        "alpha": float(alpha),
        "N": N,
        "k": len(sorted_cells),
        "b_cnt": nr,
        "grand_mean": grand_mean,
        "cv_pct": cv_b,
        "cv_a_pct": cv_a,
        "cv_b_pct": cv_b,
        "factor_a_name": str(whole_plot_col),
        "factor_b_name": str(subplot_col),
        "levels_a": levels_a,
        "levels_b": levels_b,
        "df_a": df_a, "ss_a": ss_a, "ms_a": ms_a, "f_a": f_a, "p_a": p_a,
        "df_err_a": df_err_a, "ss_err_a": ss_err_a, "ms_err_a": ms_err_a,
        "df_b": df_b, "ss_b": ss_b, "ms_b": ms_b, "f_b": f_b, "p_b": p_b,
        "df_ab": df_ab, "ss_ab": ss_ab, "ms_ab": ms_ab, "f_ab": f_ab, "p_ab": p_ab,
        "df_err_b": df_err_b, "ss_err_b": ss_err_b, "ms_err_b": ms_err_b,
        "df_treat": df_ab, "ss_treat": ss_ab, "ms_treat": ms_ab, "f_treat": f_ab, "p_treat": p_ab,
        "df_block": df_block, "ss_block": ss_block, "ms_block": ms_block, "f_block": f_block, "p_block": p_block,
        "df_err": df_err_b, "ss_err": ss_err_b, "ms_err": ms_err_b,
        "df_total": df_total, "ss_total": ss_total,
        "satterthwaite_ms": satt_ms,
        "satterthwaite_df": satt_df,
        "interaction_significant": inter_sig,
        "anova_table": anova_table,
        "marginal_a": marginal_a,
        "marginal_b": marginal_b,
        "cell_means": cell_means,
        "unfolding": unfolding,
        "shapiro_w": shapiro_w, "shapiro_p": shapiro_p,
        "bartlett_stat": bart_s, "bartlett_p": bart_p,
        "levene_stat": lev_s, "levene_p": lev_p,
        "hsd_5pct": marginal_a["hsd"], "hsd_alpha": marginal_a["hsd"],
        "sorted_treats": sorted_cells,
        "means": flat_means, "sds": flat_sds, "ns": flat_ns,
        "letters": flat_letters, "groups": flat_groups,
        "factor_a_nature": fa_nat,
        "factor_b_nature": fb_nat,
        "factor_a_unit": fa_unit,
        "factor_b_unit": fb_unit,
        "regression_effects": _build_two_factor_regressions(
            clean, levels_a, levels_b, cell_groups, inter_sig, unfolding,
            fa_nat, fa_dmap, fa_unit, fb_nat, fb_dmap, fb_unit,
            ss_a, df_a, p_a, ms_err_a, df_err_a,
            ss_b, df_b, p_b, ms_err_b, df_err_b,
            satt_ms if satt_ms is not None else ms_err_b,
            satt_df if satt_df is not None else df_err_b,
            alpha=alpha, max_poly_degree=max_poly_degree,
        ),
    }
    res_out["assumption_alerts"] = build_assumption_alerts(res_out, kind="EXPERIMENTAL")
    return res_out


def build_expdes_r_commands(
    design_code,
    target_vars,
    csv_cols,
    f_treat="Tratamento",
    f_block="Bloco",
    f_row="Linha",
    f_col="Coluna",
    f_a="Fator_A",
    f_b="Fator_B",
    alpha=0.05,
    r_quote_fn=None,
    quali_treat=True,
    quali_a=True,
    quali_b=True,
):
    """Gera linhas de comando R (ExpDes.pt) para DIC, DBC, DQL, Fatorial Duplo e Parcelas Subdivididas."""
    q = r_quote_fn if callable(r_quote_fn) else (lambda s: f"`{str(s).replace('`', '')}`")
    sig_str = f"sigT={float(alpha):.2f}, sigF={float(alpha):.2f}"
    qt_flag = "TRUE" if bool(quali_treat) else "FALSE"
    qa_flag = "TRUE" if bool(quali_a) else "FALSE"
    qb_flag = "TRUE" if bool(quali_b) else "FALSE"
    lines = []
    qt = q(f_treat)
    qb = q(f_block if (f_block and f_block in csv_cols) else ("Linha" if "Linha" in csv_cols else f_block))
    qr = q(f_row if (f_row and f_row in csv_cols) else "Linha")
    qc = q(f_col if (f_col and f_col in csv_cols) else "Coluna")
    qa = q(f_a if (f_a and f_a in csv_cols) else f_treat)
    qfb = q(f_b if (f_b and f_b in csv_cols) else f_treat)

    d = int(design_code)
    for tv in target_vars:
        if tv not in csv_cols:
            continue
        qv = q(tv)
        if d == 0:
            lines.append(f'dic(dados${qt}, dados${qv}, quali={qt_flag}, mcomp="tukey", {sig_str})')
        elif d == 1:
            lines.append(f'dbc(dados${qt}, dados${qb}, dados${qv}, quali={qt_flag}, mcomp="tukey", {sig_str})')
        elif d == 2:
            lines.append(f'dql(dados${qt}, dados${qr}, dados${qc}, dados${qv}, quali={qt_flag}, mcomp="tukey", {sig_str})')
        elif d == 3:
            lines.append(f'fat2.dic(dados${qa}, dados${qfb}, dados${qv}, quali=c({qa_flag}, {qb_flag}), mcomp="tukey", {sig_str})')
        elif d == 4:
            lines.append(f'fat2.dbc(dados${qa}, dados${qfb}, dados${qb}, dados${qv}, quali=c({qa_flag}, {qb_flag}), mcomp="tukey", {sig_str})')
        elif d == 5:
            lines.append(f'psub2.dic(dados${qa}, dados${qfb}, dados${qb}, dados${qv}, quali=c({qa_flag}, {qb_flag}), mcomp="tukey", {sig_str})')
        elif d == 6:
            lines.append(f'psub2.dbc(dados${qa}, dados${qfb}, dados${qb}, dados${qv}, quali=c({qa_flag}, {qb_flag}), mcomp="tukey", {sig_str})')
        else:
            lines.append(f'# Ajuste o delineamento desejado no ExpDes.pt para a variavel {tv}:')
            lines.append(f'# dbc(dados${qt}, dados${qb}, dados${qv}, quali={qt_flag}, mcomp="tukey", {sig_str})')
    return lines


def _normal_cdf(z):
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def _rank_1d_with_ties(arr):
    """Retorna vetor de postos médios (average ranks) e soma de correção de empates sum(t^3 - t)."""
    vals = np.asarray(arr, dtype=np.float64)
    n = len(vals)
    order = np.argsort(vals)
    ranks = np.empty(n, dtype=np.float64)
    tie_sum = 0.0
    i = 0
    while i < n:
        j = i
        while j + 1 < n and vals[order[j + 1]] == vals[order[i]]:
            j += 1
        ranks[order[i:j + 1]] = 0.5 * (i + j) + 1.0
        t_cnt = j - i + 1
        if t_cnt > 1:
            tie_sum += (t_cnt ** 3 - t_cnt)
        i = j + 1
    return ranks, tie_sum


def _mann_whitney_u(x_arr, y_arr):
    """Calcula estatística U de Mann-Whitney e p-valor bilateral."""
    x = np.asarray(x_arr, dtype=np.float64)
    y = np.asarray(y_arr, dtype=np.float64)
    n1, n2 = len(x), len(y)
    if n1 == 0 or n2 == 0:
        return 0.0, 1.0
    if HAS_SCIPY_STATS and hasattr(sp_stats, "mannwhitneyu"):
        try:
            res = sp_stats.mannwhitneyu(x, y, alternative="two-sided")
            return float(res.statistic), float(res.pvalue)
        except Exception:
            pass
    combined = np.concatenate([x, y])
    N = len(combined)
    ranks, tie_sum = _rank_1d_with_ties(combined)
    r1 = float(np.sum(ranks[:n1]))
    u1 = r1 - (n1 * (n1 + 1.0)) / 2.0
    u2 = n1 * n2 - u1
    u_stat = min(u1, u2)
    mu = (n1 * n2) / 2.0
    denom_corr = (N * (N - 1.0)) if N > 1 else 1.0
    sigma_sq = (n1 * n2 / 12.0) * ((N + 1.0) - tie_sum / denom_corr)
    if sigma_sq <= 1e-12:
        return float(u_stat), 1.0
    z = (abs(u1 - mu) - 0.5) / math.sqrt(sigma_sq)
    p_val = max(0.0, min(1.0, 2.0 * (1.0 - _normal_cdf(max(0.0, z)))))
    return float(u_stat), float(p_val)


def _welch_t_test(x_arr, y_arr):
    """Calcula Teste t de Welch (variâncias desiguais) e IC 95% da diferença de médias."""
    x = np.asarray(x_arr, dtype=np.float64)
    y = np.asarray(y_arr, dtype=np.float64)
    n1, n2 = len(x), len(y)
    if n1 < 2 or n2 < 2:
        return 0.0, 1.0, 1.0, 0.0, 0.0
    m1, m2 = float(np.mean(x)), float(np.mean(y))
    v1, v2 = float(np.var(x, ddof=1)), float(np.var(y, ddof=1))
    se_sq = (v1 / n1) + (v2 / n2)
    if se_sq <= 1e-18:
        return 0.0, float(n1 + n2 - 2), 1.0, m1 - m2, m1 - m2
    se = math.sqrt(se_sq)
    t_stat = (m1 - m2) / se
    num = se_sq ** 2
    den = ((v1 / n1) ** 2) / (n1 - 1) + ((v2 / n2) ** 2) / (n2 - 1)
    df = num / den if den > 1e-18 else float(n1 + n2 - 2)
    p_val = 1.0
    t_crit = 1.96 + (2.4 / max(1.0, df))
    if HAS_SCIPY_STATS:
        try:
            p_val = float(2.0 * (1.0 - sp_stats.t.cdf(abs(t_stat), df)))
            t_crit = float(sp_stats.t.ppf(0.975, df))
        except Exception:
            pass
    else:
        p_val = max(0.0, min(1.0, 2.0 * (1.0 - _normal_cdf(abs(t_stat)))))
    diff = m1 - m2
    return float(t_stat), float(df), float(p_val), float(diff - t_crit * se), float(diff + t_crit * se)


def _kruskal_wallis(groups_dict):
    """Calcula estatística H de Kruskal-Wallis e p-valor aproximado por Qui-Quadrado."""
    labels = list(groups_dict.keys())
    arrays = [np.asarray(groups_dict[k], dtype=np.float64) for k in labels if len(groups_dict[k]) > 0]
    k = len(arrays)
    if k < 2:
        return 0.0, 0, 1.0
    if HAS_SCIPY_STATS and hasattr(sp_stats, "kruskal"):
        try:
            res = sp_stats.kruskal(*arrays)
            return float(res.statistic), k - 1, float(res.pvalue)
        except Exception:
            pass
    combined = np.concatenate(arrays)
    N = len(combined)
    if N < 3:
        return 0.0, k - 1, 1.0
    ranks, tie_sum = _rank_1d_with_ties(combined)
    idx0 = 0
    ss_r = 0.0
    for arr in arrays:
        ni = len(arr)
        ri = float(np.sum(ranks[idx0:idx0 + ni]))
        ss_r += (ri ** 2) / ni
        idx0 += ni
    H = (12.0 / (N * (N + 1.0))) * ss_r - 3.0 * (N + 1.0)
    denom = 1.0 - (tie_sum / (N ** 3 - N)) if N > 1 else 1.0
    if denom > 1e-12:
        H = H / denom
    df = k - 1
    p_val = 1.0
    if HAS_SCIPY_STATS and hasattr(sp_stats, "chi2"):
        try:
            p_val = float(1.0 - sp_stats.chi2.cdf(H, df))
        except Exception:
            pass
    return float(H), int(df), float(p_val)


def _cliffs_delta(x_arr, y_arr):
    """Calcula Cliff's delta (tamanho de efeito não-paramétrico em [-1, 1]) e magnitude qualitativa."""
    x = np.asarray(x_arr, dtype=np.float64)
    y = np.asarray(y_arr, dtype=np.float64)
    x = x[np.isfinite(x)]
    y = y[np.isfinite(y)]
    n1, n2 = int(x.size), int(y.size)
    if n1 == 0 or n2 == 0:
        return 0.0, "Desprezível"
    # Vetorizado quando n1*n2 <= 250000; caso contrário usa rank-biserial exato via postos
    if n1 * n2 <= 250000:
        diff = x[:, None] - y[None, :]
        delta = float(np.sum(diff > 0.0) - np.sum(diff < 0.0)) / float(n1 * n2)
    else:
        combined = np.concatenate([x, y])
        ranks, _ = _rank_1d_with_ties(combined)
        r1 = float(np.sum(ranks[:n1]))
        u1 = r1 - (n1 * (n1 + 1.0)) / 2.0
        delta = (2.0 * u1) / float(n1 * n2) - 1.0
    delta = max(-1.0, min(1.0, float(delta)))
    ad = abs(delta)
    if ad < 0.147:
        mag = "Desprezível"
    elif ad < 0.33:
        mag = "Pequeno"
    elif ad < 0.474:
        mag = "Médio"
    else:
        mag = "Grande"
    return float(delta), mag


def _hedges_g(x_arr, y_arr):
    """Calcula Hedges' g (tamanho de efeito paramétrico corrigido para amostras pequenas)."""
    x = np.asarray(x_arr, dtype=np.float64)
    y = np.asarray(y_arr, dtype=np.float64)
    x = x[np.isfinite(x)]
    y = y[np.isfinite(y)]
    n1, n2 = int(x.size), int(y.size)
    if n1 < 2 or n2 < 2:
        return 0.0, "Desprezível"
    v1 = float(np.var(x, ddof=1))
    v2 = float(np.var(y, ddof=1))
    df = n1 + n2 - 2
    sp_sq = ((n1 - 1) * v1 + (n2 - 1) * v2) / max(1.0, float(df))
    if sp_sq <= 1e-18:
        return 0.0, "Desprezível"
    d = (float(np.mean(x)) - float(np.mean(y))) / math.sqrt(sp_sq)
    j_corr = 1.0 - (3.0 / max(1.0, 4.0 * float(df) - 1.0))
    g = float(d * j_corr)
    ag = abs(g)
    if ag < 0.2:
        mag = "Desprezível"
    elif ag < 0.5:
        mag = "Pequeno"
    elif ag < 0.8:
        mag = "Médio"
    else:
        mag = "Grande"
    return g, mag


def _cohens_d_from_summary(m1, s1, m2, s2):
    """Diferença padronizada descritiva a partir de Média e DP intra-talhão (quando N=1 sem sub-blocos)."""
    sp = math.sqrt(0.5 * (max(0.0, float(s1)) ** 2 + max(0.0, float(s2)) ** 2))
    if sp <= 1e-12:
        return 0.0, "Desprezível"
    d = (float(m1) - float(m2)) / sp
    ad = abs(d)
    if ad < 0.2:
        mag = "Desprezível"
    elif ad < 0.5:
        mag = "Pequeno"
    elif ad < 0.8:
        mag = "Médio"
    else:
        mag = "Grande"
    return float(d), mag


def _kruskal_epsilon_sq(h_stat, n_total, k_groups=2):
    """Epsilon-quadrado (ε²) de Kruskal-Wallis em [0, 1] (Tomczak & Tomczak, 2014)."""
    n = int(n_total)
    if n <= 1 or not math.isfinite(float(h_stat)):
        return 0.0
    denom = float(n * n - 1) / float(n + 1)
    if denom <= 1e-12:
        return 0.0
    return max(0.0, min(1.0, float(h_stat) / denom))


def _cramers_v(chi2_stat, n_total, n_rows, n_cols):
    """V de Cramér em [0, 1] para tabelas de contingência (ex.: composição de zonas entre talhões)."""
    min_dim = min(int(n_rows) - 1, int(n_cols) - 1)
    if min_dim <= 0 or float(n_total) <= 1e-12 or not math.isfinite(float(chi2_stat)):
        return 0.0
    return max(0.0, min(1.0, math.sqrt(max(0.0, float(chi2_stat)) / (float(n_total) * float(min_dim)))))


def _levene_groups(groups_list):
    """Teste de Levene mediano (Brown-Forsythe) de homogeneidade de dispersão entre grupos."""
    valid_g = [
        np.asarray([float(v) for v in grp if math.isfinite(float(v))], dtype=np.float64)
        for grp in (groups_list or [])
    ]
    valid_g = [g for g in valid_g if g.size >= 2]
    if len(valid_g) < 2:
        return 0.0, 1.0
    if HAS_SCIPY_STATS and hasattr(sp_stats, "levene"):
        try:
            lv = sp_stats.levene(*valid_g, center="median")
            if math.isfinite(float(lv[0])) and math.isfinite(float(lv[1])):
                return float(lv[0]), float(lv[1])
        except Exception:
            pass
    return 0.0, 1.0


def run_within_field_analysis(
    records,
    resp_col,
    x_coords=None,
    y_coords=None,
    k_std=0.5,
    field_label="Talhão Geral",
    spatial_grid_2d=None,
    hotspot_summary=None,
    ml_summary=None,
):
    """Avaliação estatística dentro de um mesmo talhão (sem ANOVA), com suporte a malha espacial intra-talhão e ML."""
    vals = []
    xs = []
    ys = []
    valid_recs = []
    for idx, r in enumerate(records):
        y = r.get(resp_col)
        if y is None:
            continue
        try:
            yv = float(y)
            if math.isfinite(yv):
                vals.append(yv)
                valid_recs.append(r)
                if x_coords and idx < len(x_coords) and x_coords[idx] is not None:
                    xs.append(float(x_coords[idx]))
                if y_coords and idx < len(y_coords) and y_coords[idx] is not None:
                    ys.append(float(y_coords[idx]))
        except Exception:
            pass

    if len(vals) == 0:
        return None

    arr = np.asarray(vals, dtype=np.float64)
    n = int(arr.size)
    mean_v = float(np.mean(arr))

    base_prefix = resp_col[:-4] if resp_col.endswith("_Med") else resp_col
    r0 = valid_recs[0]

    def _get_opt_float(col_nm, fallback_v):
        v_raw = r0.get(col_nm)
        if v_raw is not None:
            try:
                fv = float(v_raw)
                if math.isfinite(fv):
                    return fv
            except Exception:
                pass
        return fallback_v

    # Extrai sub-blocos espaciais intra-talhão quando fornecidos (ex.: polígono único com raster pareado)
    sp_vals = []
    sp_xs = []
    sp_ys = []
    sp_mat_2d = None
    sp_px_stats = None
    if isinstance(spatial_grid_2d, dict):
        sp_vals = [float(v) for v in (spatial_grid_2d.get("values") or []) if v is not None and math.isfinite(float(v))]
        sp_xs = [float(v) for v in (spatial_grid_2d.get("xs") or []) if v is not None and math.isfinite(float(v))]
        sp_ys = [float(v) for v in (spatial_grid_2d.get("ys") or []) if v is not None and math.isfinite(float(v))]
        if spatial_grid_2d.get("grid_2d") is not None:
            sp_mat_2d = np.asarray(spatial_grid_2d["grid_2d"], dtype=np.float64)
        sp_px_stats = spatial_grid_2d.get("pixel_stats")
    elif isinstance(spatial_grid_2d, np.ndarray) and spatial_grid_2d.ndim == 2:
        sp_mat_2d = np.asarray(spatial_grid_2d, dtype=np.float64)
        rr_i, cc_i = np.nonzero(np.isfinite(sp_mat_2d))
        sp_vals = sp_mat_2d[rr_i, cc_i].tolist()
        sp_xs = cc_i.astype(np.float64).tolist()
        sp_ys = (sp_mat_2d.shape[0] - 1 - rr_i).astype(np.float64).tolist()

    sampling_basis = "FEICOES"
    n_spatial_cells = len(sp_vals)
    out_values = list(vals)

    if n == 1:
        mdn_v = _get_opt_float(f"{base_prefix}_Mdn", mean_v)
        sd_v = _get_opt_float(f"{base_prefix}_DP", 0.0)
        min_v = _get_opt_float(f"{base_prefix}_Min", mean_v)
        max_v = _get_opt_float(f"{base_prefix}_Max", mean_v)
        p10_v = _get_opt_float(f"{base_prefix}_P10", min_v)
        p90_v = _get_opt_float(f"{base_prefix}_P90", max_v)
        p25_v = 0.5 * (p10_v + mdn_v)
        p75_v = 0.5 * (mdn_v + p90_v)
        if isinstance(sp_px_stats, dict):
            if sp_px_stats.get("p25") is not None:
                p25_v = float(sp_px_stats["p25"])
            if sp_px_stats.get("p75") is not None:
                p75_v = float(sp_px_stats["p75"])
            if sd_v <= 0.0 and sp_px_stats.get("sd") is not None:
                sd_v = float(sp_px_stats["sd"])
        iqr_v = max(0.0, p75_v - p25_v)
        cv_v = (sd_v / abs(mean_v)) * 100.0 if abs(mean_v) > 1e-9 else 0.0
        cv_intra = abs(sd_v) / max(abs(mean_v), 0.05)
        default_iud = max(0.0, min(100.0, (1.0 - min(1.0, cv_intra)) * 100.0))
        iud_v = _get_opt_float(f"{base_prefix}_IUD", default_iud)
        lo_thr = mean_v - k_std * sd_v
        hi_thr = mean_v + k_std * sd_v
        pct_baixo = _get_opt_float(f"{base_prefix}_P_Baixo", 0.0)
        pct_medio = _get_opt_float(f"{base_prefix}_P_Medio", 100.0)
        pct_alto = _get_opt_float(f"{base_prefix}_P_Alto", 0.0)
        shapiro_w, shapiro_p = 1.0, 1.0
        r_seq, r_x, r_y = 0.0, 0.0, 0.0

        # Com sub-blocos espaciais disponíveis em N=1, calcula normalidade, gradientes X/Y e distribuição real
        if len(sp_vals) >= 4:
            sampling_basis = "SUBBLOCOS_ESPACIAIS"
            out_values = list(sp_vals)
            sp_arr = np.asarray(sp_vals, dtype=np.float64)
            if not isinstance(sp_px_stats, dict):
                p25_v, p75_v = [float(x) for x in np.percentile(sp_arr, [25, 75])]
                iqr_v = max(0.0, p75_v - p25_v)
            if HAS_SCIPY_STATS and 3 <= sp_arr.size <= 5000 and float(np.std(sp_arr)) > 1e-12:
                try:
                    sw = sp_stats.shapiro(sp_arr)
                    shapiro_w, shapiro_p = float(sw[0]), float(sw[1])
                except Exception:
                    pass
            seq_s = np.arange(1, sp_arr.size + 1, dtype=np.float64)
            if float(np.std(sp_arr)) > 1e-12:
                r_seq = float(np.corrcoef(seq_s, sp_arr)[0, 1])
                if len(sp_xs) == sp_arr.size and float(np.std(sp_xs)) > 1e-12:
                    r_x = float(np.corrcoef(np.asarray(sp_xs), sp_arr)[0, 1])
                if len(sp_ys) == sp_arr.size and float(np.std(sp_ys)) > 1e-12:
                    r_y = float(np.corrcoef(np.asarray(sp_ys), sp_arr)[0, 1])
    else:
        sd_v = float(np.std(arr, ddof=1))
        cv_v = (sd_v / abs(mean_v)) * 100.0 if abs(mean_v) > 1e-9 else 0.0
        min_v = float(np.min(arr))
        p10_v, p25_v, mdn_v, p75_v, p90_v = [float(x) for x in np.percentile(arr, [10, 25, 50, 75, 90])]
        max_v = float(np.max(arr))
        iqr_v = p75_v - p25_v
        cv_intra = abs(sd_v) / max(abs(mean_v), 0.05)
        iud_v = max(0.0, min(100.0, (1.0 - min(1.0, cv_intra)) * 100.0))

        shapiro_w, shapiro_p = 1.0, 1.0
        if HAS_SCIPY_STATS and 3 <= n <= 5000 and sd_v > 1e-12:
            try:
                sw = sp_stats.shapiro(arr)
                shapiro_w, shapiro_p = float(sw[0]), float(sw[1])
            except Exception:
                pass

        lo_thr = mean_v - k_std * sd_v
        hi_thr = mean_v + k_std * sd_v
        pct_baixo = float(np.sum(arr < lo_thr)) * 100.0 / n
        pct_medio = float(np.sum((arr >= lo_thr) & (arr <= hi_thr))) * 100.0 / n
        pct_alto = float(np.sum(arr > hi_thr)) * 100.0 / n

        seq = np.arange(1, n + 1, dtype=np.float64)
        r_seq = float(np.corrcoef(seq, arr)[0, 1]) if n >= 3 and np.std(arr) > 1e-12 else 0.0
        r_x = float(np.corrcoef(np.asarray(xs), arr)[0, 1]) if len(xs) == n and n >= 3 and np.std(xs) > 1e-12 and np.std(arr) > 1e-12 else 0.0
        r_y = float(np.corrcoef(np.asarray(ys), arr)[0, 1]) if len(ys) == n and n >= 3 and np.std(ys) > 1e-12 and np.std(arr) > 1e-12 else 0.0

    # Autocorrelação espacial Global Moran's I (automática se grade 2D disponível e hotspot_summary não informado)
    eff_hotspot = None
    moran_i = None
    moran_p = None
    spatial_pattern = ""
    if isinstance(hotspot_summary, dict):
        eff_hotspot = {k: v for k, v in hotspot_summary.items() if not isinstance(v, np.ndarray)}
        moran_i = eff_hotspot.get("moran_i")
        moran_p = eff_hotspot.get("moran_p")
        spatial_pattern = str(eff_hotspot.get("spatial_pattern") or "")
    elif sp_mat_2d is not None and int(np.sum(np.isfinite(sp_mat_2d))) >= 6:
        try:
            from .ml_ops import compute_global_moran_i
            m_res = compute_global_moran_i(sp_mat_2d)
            moran_i = m_res.get("moran_i")
            moran_p = m_res.get("p_value")
            spatial_pattern = str(m_res.get("pattern_label") or "")
        except Exception:
            pass

    eff_ml = {k: v for k, v in ml_summary.items() if not isinstance(v, np.ndarray)} if isinstance(ml_summary, dict) else None

    res_out = {
        "mode": "DENTRO_TALHAO",
        "field_label": str(field_label),
        "variable": resp_col,
        "N": n,
        "n_spatial_cells": int(n_spatial_cells),
        "sampling_basis": sampling_basis,
        "mean": mean_v,
        "median": mdn_v,
        "sd": sd_v,
        "cv_pct": cv_v,
        "min": min_v,
        "p10": p10_v,
        "p25": p25_v,
        "p75": p75_v,
        "p90": p90_v,
        "max": max_v,
        "iqr": iqr_v,
        "iud_pct": iud_v,
        "shapiro_w": shapiro_w,
        "shapiro_p": shapiro_p,
        "k_std": k_std,
        "lo_thr": lo_thr,
        "hi_thr": hi_thr,
        "pct_baixo": pct_baixo,
        "pct_medio": pct_medio,
        "pct_alto": pct_alto,
        "r_seq": r_seq if math.isfinite(r_seq) else 0.0,
        "r_x": r_x if math.isfinite(r_x) else 0.0,
        "r_y": r_y if math.isfinite(r_y) else 0.0,
        "moran_i": moran_i,
        "moran_p": moran_p,
        "spatial_pattern": spatial_pattern,
        "hotspot_summary": eff_hotspot,
        "ml_summary": eff_ml,
        "values": out_values,
    }
    res_out["assumption_alerts"] = build_assumption_alerts(res_out, kind="DENTRO_TALHAO")
    return res_out


def run_between_fields_analysis(records, resp_col, field_col, spatial_grid_info=None, ml_summary=None):
    """Comparação estatística profunda entre talhões (sem ANOVA), com hierarquia de 3 níveis:
    1) Múltiplas subunidades/polígonos por talhão (n >= 2);
    2) N=1 polígono/talhão com sub-blocos espaciais intra-talhão (raster pareado);
    3) N=1 polígono/talhão somente vetor (Qui-Quadrado de zonas B/M/A + magnitude padronizada)."""
    groups = {}
    rec_by_group = {}
    for r in records:
        y = r.get(resp_col)
        g = r.get(field_col)
        if y is None or g is None or str(g).strip() == "":
            continue
        try:
            yv = float(y)
            if math.isfinite(yv):
                gs = str(g).strip()
                groups.setdefault(gs, []).append(yv)
                rec_by_group.setdefault(gs, []).append(r)
        except Exception:
            pass

    valid_groups = {k: v for k, v in groups.items() if len(v) >= 1}
    if len(valid_groups) < 2:
        return None

    base_prefix = resp_col[:-4] if resp_col.endswith("_Med") else (resp_col[:-4] if resp_col.endswith("_Mdn") else resp_col)
    is_primary_index_var = bool(resp_col.endswith("_Med") or resp_col.endswith("_Mdn"))

    # Resolve sub-blocos espaciais por talhão (se fornecidos e compatíveis com a variável)
    spatial_by_group = {}
    if isinstance(spatial_grid_info, dict) and spatial_grid_info.get("by_unit"):
        g_idx = str(spatial_grid_info.get("index_name") or "").upper()
        if is_primary_index_var or (not g_idx) or (base_prefix.upper() == g_idx):
            for gk in valid_groups:
                u_info = spatial_grid_info["by_unit"].get(gk)
                if isinstance(u_info, dict):
                    s_vals = [float(v) for v in (u_info.get("values") or []) if v is not None and math.isfinite(float(v))]
                    if len(s_vals) >= 4:
                        spatial_by_group[gk] = u_info

    def _mean_col_for_group(recs_g, col_name):
        vs = []
        for rc in recs_g:
            rv = rc.get(col_name)
            if rv is None:
                continue
            try:
                fv = float(rv)
                if math.isfinite(fv):
                    vs.append(fv)
            except Exception:
                continue
        return float(np.mean(vs)) if vs else None

    def _sum_col_for_group(recs_g, col_name):
        vs = []
        for rc in recs_g:
            rv = rc.get(col_name)
            if rv is None:
                continue
            try:
                fv = float(rv)
                if math.isfinite(fv) and fv > 0.0:
                    vs.append(fv)
            except Exception:
                continue
        return float(np.sum(vs)) if vs else None

    sorted_g = sorted(valid_groups.keys(), key=lambda g: float(np.mean(valid_groups[g])), reverse=True)
    has_replicates = all(len(valid_groups[g]) >= 2 for g in sorted_g)
    can_use_spatial_sub = (not has_replicates) and all(g in spatial_by_group for g in sorted_g)

    # Monta estatísticas descritivas e agronômicas ricas por talhão
    stats_per_group = {}
    zone_rows = []
    has_all_zones = True
    for g in sorted_g:
        arr = np.asarray(valid_groups[g], dtype=np.float64)
        n_g = int(arr.size)
        m_g = float(np.mean(arr))
        recs_g = rec_by_group[g]
        sp_u = spatial_by_group.get(g)

        if n_g > 1:
            sd_g = float(np.std(arr, ddof=1))
            p10_g, p25_g, mdn, p75_g, p90_g = [float(x) for x in np.percentile(arr, [10, 25, 50, 75, 90])]
            min_g, max_g = float(np.min(arr)), float(np.max(arr))
        else:
            r0 = recs_g[0]
            sd_g = _mean_col_for_group(recs_g, f"{base_prefix}_DP")
            mdn = _mean_col_for_group(recs_g, f"{base_prefix}_Mdn")
            min_g = _mean_col_for_group(recs_g, f"{base_prefix}_Min")
            max_g = _mean_col_for_group(recs_g, f"{base_prefix}_Max")
            p10_g = _mean_col_for_group(recs_g, f"{base_prefix}_P10")
            p90_g = _mean_col_for_group(recs_g, f"{base_prefix}_P90")
            px_st = sp_u.get("pixel_stats") if isinstance(sp_u, dict) else None
            sub_arr = np.asarray(sp_u["values"], dtype=np.float64) if isinstance(sp_u, dict) else None

            if sd_g is None:
                sd_g = float(px_st["sd"]) if (isinstance(px_st, dict) and px_st.get("sd") is not None) else (float(np.std(sub_arr, ddof=1)) if (sub_arr is not None and sub_arr.size > 1) else 0.0)
            if mdn is None:
                mdn = float(px_st["median"]) if (isinstance(px_st, dict) and px_st.get("median") is not None) else (float(np.median(sub_arr)) if (sub_arr is not None and sub_arr.size > 0) else m_g)
            if min_g is None:
                min_g = float(px_st["min"]) if (isinstance(px_st, dict) and px_st.get("min") is not None) else (float(np.min(sub_arr)) if (sub_arr is not None and sub_arr.size > 0) else m_g)
            if max_g is None:
                max_g = float(px_st["max"]) if (isinstance(px_st, dict) and px_st.get("max") is not None) else (float(np.max(sub_arr)) if (sub_arr is not None and sub_arr.size > 0) else m_g)
            if p10_g is None:
                p10_g = float(px_st["p10"]) if (isinstance(px_st, dict) and px_st.get("p10") is not None) else (float(np.percentile(sub_arr, 10)) if (sub_arr is not None and sub_arr.size >= 3) else min_g)
            if p90_g is None:
                p90_g = float(px_st["p90"]) if (isinstance(px_st, dict) and px_st.get("p90") is not None) else (float(np.percentile(sub_arr, 90)) if (sub_arr is not None and sub_arr.size >= 3) else max_g)
            if isinstance(px_st, dict) and px_st.get("p25") is not None and px_st.get("p75") is not None:
                p25_g, p75_g = float(px_st["p25"]), float(px_st["p75"])
            elif sub_arr is not None and sub_arr.size >= 3:
                p25_g, p75_g = [float(x) for x in np.percentile(sub_arr, [25, 75])]
            else:
                p25_g = 0.5 * (p10_g + mdn)
                p75_g = 0.5 * (mdn + p90_g)

        iud_g = _mean_col_for_group(recs_g, f"{base_prefix}_IUD")
        if iud_g is None:
            cv_intra = abs(sd_g) / max(abs(m_g), 0.05)
            iud_g = max(0.0, min(100.0, (1.0 - min(1.0, cv_intra)) * 100.0))

        pb_g = _mean_col_for_group(recs_g, f"{base_prefix}_P_Baixo")
        pm_g = _mean_col_for_group(recs_g, f"{base_prefix}_P_Medio")
        pa_g = _mean_col_for_group(recs_g, f"{base_prefix}_P_Alto")
        fcv_g = _mean_col_for_group(recs_g, "FCV_Pct")
        solo_g = _mean_col_for_group(recs_g, "Solo_Sup_Pct")
        area_ha = _sum_col_for_group(recs_g, "Area_ha")
        if area_ha is None:
            area_m2 = _sum_col_for_group(recs_g, "Area_m2")
            area_ha = (area_m2 / 10000.0) if area_m2 is not None else None

        if pb_g is not None and pm_g is not None and pa_g is not None:
            zone_rows.append([pb_g, pm_g, pa_g])
        else:
            has_all_zones = False

        stats_per_group[g] = {
            "n": n_g,
            "n_subblocks": int(sp_u["n_cells_valid"]) if isinstance(sp_u, dict) else 0,
            "mean": m_g,
            "sd": float(sd_g),
            "median": float(mdn),
            "p10": float(p10_g),
            "p25": float(p25_g),
            "p75": float(p75_g),
            "p90": float(p90_g),
            "iqr": max(0.0, float(p75_g - p25_g)),
            "min": float(min_g),
            "max": float(max_g),
            "cv_pct": (float(sd_g) / abs(m_g)) * 100.0 if abs(m_g) > 1e-9 else 0.0,
            "iud_pct": float(iud_g),
            "pct_baixo": pb_g,
            "pct_medio": pm_g,
            "pct_alto": pa_g,
            "fcv_pct": fcv_g,
            "solo_pct": solo_g,
            "area_ha": area_ha,
        }

    # Déficit relativo ao talhão líder e Índice de Prioridade de Manejo (0..100)
    best_mean = max(stats_per_group[g]["mean"] for g in sorted_g)
    worst_mean = min(stats_per_group[g]["mean"] for g in sorted_g)
    mean_span = max(abs(best_mean - worst_mean), 1e-9)
    for g in sorted_g:
        gs = stats_per_group[g]
        gap_pct = ((gs["mean"] - best_mean) / abs(best_mean)) * 100.0 if abs(best_mean) > 1e-9 else 0.0
        vigor_def = max(0.0, min(1.0, (best_mean - gs["mean"]) / mean_span)) * 100.0 if abs(best_mean - worst_mean) > 1e-9 else 0.0
        unif_def = max(0.0, min(100.0, 100.0 - float(gs["iud_pct"])))
        low_z = float(gs["pct_baixo"]) if gs["pct_baixo"] is not None else unif_def
        prio = 0.50 * vigor_def + 0.25 * unif_def + 0.25 * max(0.0, min(100.0, low_z))
        gs["gap_to_best_pct"] = round(float(gap_pct), 2)
        gs["priority_score"] = round(float(prio), 1)

    # Teste Qui-Quadrado de composição de zonas (sempre calculado quando há colunas B/M/A)
    zone_chi2, zone_df, zone_p = _zone_chi2_homogeneity(zone_rows) if (has_all_zones and len(zone_rows) == len(sorted_g)) else (0.0, 0, 1.0)
    cramers_v = _cramers_v(zone_chi2, 100.0 * len(zone_rows), len(zone_rows), 3) if (has_all_zones and len(zone_rows) >= 2) else 0.0

    # Define amostra efetiva para testes inferenciais e boxplots
    if has_replicates:
        analysis_groups = {g: list(valid_groups[g]) for g in sorted_g}
        sampling_basis = "FEICOES"
        method_note = ""
    elif can_use_spatial_sub:
        analysis_groups = {g: list(spatial_by_group[g]["values"]) for g in sorted_g}
        sampling_basis = "SUBBLOCOS_ESPACIAIS_INTRATALHAO"
        avg_cells = int(round(float(np.mean([len(v) for v in analysis_groups.values()]))))
        method_note = (
            f"Inferência baseada em sub-blocos espaciais intra-talhão (~{avg_cells} células/talhão; "
            f"sujeita à autocorrelação espacial — interpretar em conjunto com o tamanho de efeito Cliff's δ e ε²)."
        )
    else:
        analysis_groups = {g: list(valid_groups[g]) for g in sorted_g}
        sampling_basis = "ZONAS_CHI2_VETOR" if has_all_zones else "COMPARACAO_DIRETA_N1"
        method_note = (
            "Talhões com polígono único (N=1) sem raster pareado: comparação via Qui-Quadrado (χ²) de zonas e magnitude padronizada."
            if has_all_zones
            else "Talhões com polígono único (N=1) sem raster pareado: comparação descritiva direta."
        )

    k = len(sorted_g)
    pairwise_rows = []
    sig_pairs = set()
    epsilon_sq = 0.0
    levene_stat, levene_p = _levene_groups([analysis_groups[g] for g in sorted_g])

    if sampling_basis in ("FEICOES", "SUBBLOCOS_ESPACIAIS_INTRATALHAO"):
        n_tot_eff = sum(len(analysis_groups[g]) for g in sorted_g)
        suffix_lbl = " [Sub-blocos Intra-Talhão]" if sampling_basis == "SUBBLOCOS_ESPACIAIS_INTRATALHAO" else ""
        if k == 2:
            g1, g2 = sorted_g[0], sorted_g[1]
            t_st, df_w, p_t, ci_lo, ci_hi = _welch_t_test(analysis_groups[g1], analysis_groups[g2])
            u_st, p_u = _mann_whitney_u(analysis_groups[g1], analysis_groups[g2])
            c_del, c_mag = _cliffs_delta(analysis_groups[g1], analysis_groups[g2])
            h_g, g_mag = _hedges_g(analysis_groups[g1], analysis_groups[g2])
            h_kw, _, _ = _kruskal_wallis(analysis_groups)
            epsilon_sq = _kruskal_epsilon_sq(h_kw, n_tot_eff, k)

            use_param = False
            if HAS_SCIPY_STATS and len(analysis_groups[g1]) >= 3 and len(analysis_groups[g2]) >= 3:
                try:
                    p_sw1 = float(sp_stats.shapiro(analysis_groups[g1])[1]) if np.std(analysis_groups[g1]) > 1e-12 else 1.0
                    p_sw2 = float(sp_stats.shapiro(analysis_groups[g2])[1]) if np.std(analysis_groups[g2]) > 1e-12 else 1.0
                    use_param = (p_sw1 >= 0.05) and (p_sw2 >= 0.05)
                except Exception:
                    use_param = False
            chosen_p = p_t if use_param else p_u
            if chosen_p < 0.05:
                sig_pairs.add((g1, g2))
            pairwise_rows.append({
                "pair": f"{g1} vs {g2}",
                "g1": g1,
                "g2": g2,
                "diff_mean": stats_per_group[g1]["mean"] - stats_per_group[g2]["mean"],
                "diff_median": stats_per_group[g1]["median"] - stats_per_group[g2]["median"],
                "stat_label": f"t={t_st:.3f} | U={u_st:.1f}",
                "p_raw": chosen_p,
                "p_adj": chosen_p,
                "p_welch": p_t,
                "p_mann_whitney": p_u,
                "ci_95": f"[{ci_lo:.4f}; {ci_hi:.4f}]",
                "cliffs_delta": round(c_del, 4),
                "effect_label": c_mag,
                "hedges_g": round(h_g, 4),
                "hedges_label": g_mag,
            })
            if use_param:
                test_name = f"Teste t (Welch) [Shapiro OK] & Mann-Whitney{suffix_lbl}"
                global_stat = abs(t_st)
                global_p = p_t
            else:
                test_name = f"Mann-Whitney U (Não-Paramétrico) & Welch{suffix_lbl}"
                global_stat = u_st
                global_p = p_u
            letters = _assign_pairwise_letters(sorted_g, sig_pairs)
        else:
            h_stat, df_kw, p_kw = _kruskal_wallis(analysis_groups)
            epsilon_sq = _kruskal_epsilon_sq(h_stat, n_tot_eff, k)
            raw_pairs = []
            for i in range(k):
                for j in range(i + 1, k):
                    ga, gb = sorted_g[i], sorted_g[j]
                    u_ij, p_ij = _mann_whitney_u(analysis_groups[ga], analysis_groups[gb])
                    c_del, c_mag = _cliffs_delta(analysis_groups[ga], analysis_groups[gb])
                    h_g, g_mag = _hedges_g(analysis_groups[ga], analysis_groups[gb])
                    _, _, p_w_ij, ci_l, ci_h = _welch_t_test(analysis_groups[ga], analysis_groups[gb])
                    raw_pairs.append((ga, gb, u_ij, p_ij, p_w_ij, f"[{ci_l:.4f}; {ci_h:.4f}]", c_del, c_mag, h_g, g_mag))
            raw_pairs.sort(key=lambda it: it[3])
            m_tests = len(raw_pairs)
            prev_adj = 0.0
            for rank_idx, (ga, gb, u_ij, p_ij, p_w_ij, ci_s, c_del, c_mag, h_g, g_mag) in enumerate(raw_pairs):
                adj_p = min(1.0, max(prev_adj, p_ij * (m_tests - rank_idx)))
                prev_adj = adj_p
                if adj_p < 0.05:
                    sig_pairs.add((ga, gb))
                pairwise_rows.append({
                    "pair": f"{ga} vs {gb}",
                    "g1": ga,
                    "g2": gb,
                    "diff_mean": stats_per_group[ga]["mean"] - stats_per_group[gb]["mean"],
                    "diff_median": stats_per_group[ga]["median"] - stats_per_group[gb]["median"],
                    "stat_label": f"U={u_ij:.1f}",
                    "p_raw": p_ij,
                    "p_adj": adj_p,
                    "p_welch": p_w_ij,
                    "ci_95": ci_s,
                    "cliffs_delta": round(c_del, 4),
                    "effect_label": c_mag,
                    "hedges_g": round(h_g, 4),
                    "hedges_label": g_mag,
                })
            test_name = f"Kruskal-Wallis + Mann-Whitney (Holm){suffix_lbl}"
            global_stat = h_stat
            global_p = p_kw
            letters = _assign_pairwise_letters(sorted_g, sig_pairs)
    elif sampling_basis == "ZONAS_CHI2_VETOR":
        raw_pairs = []
        g_idx_map = {g: idx_g for idx_g, g in enumerate(sorted_g)}
        for i in range(k):
            for j in range(i + 1, k):
                ga, gb = sorted_g[i], sorted_g[j]
                z_st, _, z_p_ij = _zone_chi2_homogeneity([zone_rows[g_idx_map[ga]], zone_rows[g_idx_map[gb]]])
                d_s, d_mag = _cohens_d_from_summary(
                    stats_per_group[ga]["mean"], stats_per_group[ga]["sd"],
                    stats_per_group[gb]["mean"], stats_per_group[gb]["sd"],
                )
                raw_pairs.append((ga, gb, z_st, z_p_ij, d_s, d_mag))
        raw_pairs.sort(key=lambda it: it[3])
        m_tests = len(raw_pairs)
        prev_adj = 0.0
        for rank_idx, (ga, gb, z_st, z_p_ij, d_s, d_mag) in enumerate(raw_pairs):
            adj_p = min(1.0, max(prev_adj, z_p_ij * (m_tests - rank_idx)))
            prev_adj = adj_p
            if adj_p < 0.05:
                sig_pairs.add((ga, gb))
            pairwise_rows.append({
                "pair": f"{ga} vs {gb}",
                "g1": ga,
                "g2": gb,
                "diff_mean": stats_per_group[ga]["mean"] - stats_per_group[gb]["mean"],
                "diff_median": stats_per_group[ga]["median"] - stats_per_group[gb]["median"],
                "stat_label": f"χ²={z_st:.2f}",
                "p_raw": z_p_ij,
                "p_adj": adj_p,
                "p_welch": None,
                "ci_95": "",
                "cliffs_delta": None,
                "effect_label": d_mag,
                "hedges_g": round(d_s, 4),
                "hedges_label": d_mag,
            })
        test_name = "Qui-Quadrado de Zonas (χ² + Holm) [N=1 Apenas Vetor]"
        global_stat = float(zone_chi2)
        global_p = float(zone_p)
        letters = _assign_pairwise_letters(sorted_g, sig_pairs)
    else:
        for i in range(k):
            for j in range(i + 1, k):
                ga, gb = sorted_g[i], sorted_g[j]
                diff_m = stats_per_group[ga]["mean"] - stats_per_group[gb]["mean"]
                d_s, d_mag = _cohens_d_from_summary(
                    stats_per_group[ga]["mean"], stats_per_group[ga]["sd"],
                    stats_per_group[gb]["mean"], stats_per_group[gb]["sd"],
                )
                pairwise_rows.append({
                    "pair": f"{ga} vs {gb}",
                    "g1": ga,
                    "g2": gb,
                    "diff_mean": diff_m,
                    "diff_median": stats_per_group[ga]["median"] - stats_per_group[gb]["median"],
                    "stat_label": f"d={d_s:.2f} (N=1)" if abs(d_s) > 1e-9 else "Polígono Único (N=1)",
                    "p_raw": 1.0,
                    "p_adj": 1.0,
                    "p_welch": None,
                    "ci_95": "",
                    "cliffs_delta": None,
                    "effect_label": d_mag,
                    "hedges_g": round(d_s, 4),
                    "hedges_label": d_mag,
                })
        test_name = "Comparação Direta Entre Talhões (N=1 por talhão)"
        global_stat = max(stats_per_group[g]["mean"] for g in sorted_g) - min(stats_per_group[g]["mean"] for g in sorted_g)
        global_p = 1.0
        letters = {g: "-" for g in sorted_g}

    eff_ml = {k_m: v_m for k_m, v_m in ml_summary.items() if not isinstance(v_m, np.ndarray)} if isinstance(ml_summary, dict) else None

    res_out = {
        "mode": "ENTRE_TALHOES",
        "variable": resp_col,
        "field_col": field_col,
        "k": k,
        "sampling_basis": sampling_basis,
        "method_note": method_note,
        "test_name": test_name,
        "global_stat": float(global_stat),
        "global_p": float(global_p),
        "epsilon_sq": round(float(epsilon_sq), 4),
        "levene_stat": round(float(levene_stat), 4),
        "levene_p": round(float(levene_p), 5),
        "zone_chi2": round(float(zone_chi2), 4),
        "zone_chi2_p": round(float(zone_p), 5),
        "cramers_v": round(float(cramers_v), 4),
        "has_zones": bool(has_all_zones),
        "sorted_groups": sorted_g,
        "group_stats": stats_per_group,
        "letters": letters,
        "pairwise": pairwise_rows,
        "groups": analysis_groups,
        "ml_summary": eff_ml,
    }
    res_out["assumption_alerts"] = build_assumption_alerts(res_out, kind="ENTRE_TALHOES")
    return res_out


def _ddmmaa_to_ordinal(ddmmaa):
    """Converte DDMMAA, DDMMAAAA, DD/MM/AA, DD/MM/AAAA ou AAAA-MM-DD para ordinal gregoriano."""
    raw = str(ddmmaa or "").strip()
    digits = "".join(ch for ch in raw if ch.isdigit())
    if len(digits) == 6:
        d, m, y = int(digits[0:2]), int(digits[2:4]), 2000 + int(digits[4:6])
        try:
            return float(_dt.date(y, m, d).toordinal())
        except Exception:
            return None
    if len(digits) == 8:
        # Suporta DDMMAAAA e AAAAMMDD
        if int(digits[0:4]) >= 1900 and int(digits[4:6]) <= 12 and int(digits[6:8]) <= 31:
            y, m, d = int(digits[0:4]), int(digits[4:6]), int(digits[6:8])
        else:
            d, m, y = int(digits[0:2]), int(digits[2:4]), int(digits[4:8])
        try:
            return float(_dt.date(y, m, d).toordinal())
        except Exception:
            return None
    return None


def _ddmmaa_display(ddmmaa):
    """Formata data canônica em DD/MM/AAAA (aceita DDMMAA, DDMMAAAA, DD/MM/AA, DD/MM/AAAA e AAAAMMDD)."""
    s = "".join(ch for ch in str(ddmmaa or "") if ch.isdigit())
    if len(s) == 6:
        return f"{s[0:2]}/{s[2:4]}/20{s[4:6]}"
    if len(s) == 8:
        if int(s[0:4]) >= 1900 and int(s[4:6]) <= 12 and int(s[6:8]) <= 31:
            return f"{s[6:8]}/{s[4:6]}/{s[0:4]}"
        return f"{s[0:2]}/{s[2:4]}/{s[4:8]}"
    return str(ddmmaa)


def _paired_tests(x_arr, y_arr):
    """Teste t pareado e teste de Wilcoxon pareado entre duas datas (mesmas unidades)."""
    x = np.asarray(x_arr, dtype=np.float64)
    y = np.asarray(y_arr, dtype=np.float64)
    mask = np.isfinite(x) & np.isfinite(y)
    x = x[mask]
    y = y[mask]
    n = len(x)
    if n < 2:
        return 0.0, 1.0, 0.0, 1.0, 0.0
    diff = y - x
    mean_d = float(np.mean(diff))
    t_stat, p_t = 0.0, 1.0
    if HAS_SCIPY_STATS and hasattr(sp_stats, "ttest_rel"):
        try:
            if float(np.std(diff, ddof=1)) > 1e-15:
                tr = sp_stats.ttest_rel(y, x)
                t_stat, p_t = float(tr.statistic), float(tr.pvalue)
        except Exception:
            pass
    w_stat, p_w = 0.0, 1.0
    if HAS_SCIPY_STATS and hasattr(sp_stats, "wilcoxon") and np.any(diff != 0):
        try:
            wr = sp_stats.wilcoxon(y, x, alternative="two-sided")
            w_stat, p_w = float(wr.statistic), float(wr.pvalue)
        except Exception:
            pass
    return float(t_stat), float(p_t), float(w_stat), float(p_w), float(mean_d)


def _friedman_test(matrix_dates_by_unit):
    """Teste de Friedman para >= 3 datas em unidades pareadas (linhas = unidades, colunas = datas)."""
    mat = np.asarray(matrix_dates_by_unit, dtype=np.float64)
    if mat.ndim != 2:
        return 0.0, 0, 1.0
    valid_rows = mat[np.all(np.isfinite(mat), axis=1)]
    n_units, k_dates = valid_rows.shape
    if n_units < 2 or k_dates < 3:
        return 0.0, max(0, k_dates - 1), 1.0
    if HAS_SCIPY_STATS and hasattr(sp_stats, "friedmanchisquare"):
        try:
            cols = [valid_rows[:, j] for j in range(k_dates)]
            fr = sp_stats.friedmanchisquare(*cols)
            if math.isfinite(fr.statistic) and math.isfinite(fr.pvalue):
                return float(fr.statistic), int(k_dates - 1), float(fr.pvalue)
        except Exception:
            pass
    ranks = np.zeros_like(valid_rows)
    total_tie_sum = 0.0
    for i in range(n_units):
        r_row, t_s = _rank_1d_with_ties(valid_rows[i])
        ranks[i] = r_row
        total_tie_sum += t_s
    r_bar = np.mean(ranks, axis=0)
    grand_r = 0.5 * (k_dates + 1.0)
    num = 12.0 * n_units * float(np.sum((r_bar - grand_r) ** 2))
    den = (k_dates * (k_dates + 1.0)) - (total_tie_sum / max(1.0, float((k_dates - 1) * n_units)))
    q_stat = (num / den) if den > 1e-12 else 0.0
    df = k_dates - 1
    p_val = 1.0
    if HAS_SCIPY_STATS and hasattr(sp_stats, "chi2"):
        try:
            p_val = float(1.0 - sp_stats.chi2.cdf(q_stat, df))
        except Exception:
            pass
    return float(q_stat), int(df), float(p_val)


def _paired_correlation(x_arr, y_arr):
    """Correlação de estabilidade espacial/temporal (Pearson r e Spearman rho) entre duas datas."""
    x = np.asarray(x_arr, dtype=np.float64)
    y = np.asarray(y_arr, dtype=np.float64)
    mask = np.isfinite(x) & np.isfinite(y)
    x = x[mask]
    y = y[mask]
    if x.size < 3 or float(np.std(x)) <= 1e-12 or float(np.std(y)) <= 1e-12:
        return None, 1.0, None, 1.0
    r_val, p_r = None, 1.0
    rho_val, p_rho = None, 1.0
    if HAS_SCIPY_STATS and hasattr(sp_stats, "pearsonr"):
        try:
            pr = sp_stats.pearsonr(x, y)
            if math.isfinite(float(pr[0])):
                r_val, p_r = float(pr[0]), float(pr[1])
        except Exception:
            pass
    if r_val is None:
        try:
            cc = float(np.corrcoef(x, y)[0, 1])
            if math.isfinite(cc):
                r_val = cc
        except Exception:
            pass
    if HAS_SCIPY_STATS and hasattr(sp_stats, "spearmanr"):
        try:
            sr = sp_stats.spearmanr(x, y)
            if math.isfinite(float(sr[0])):
                rho_val, p_rho = float(sr[0]), float(sr[1])
        except Exception:
            pass
    return r_val, p_r, rho_val, p_rho


def _zone_chi2_homogeneity(zone_rows):
    """Teste Qui-Quadrado (χ²) de homogeneidade das proporções de zonas (Baixo / Médio / Alto) entre datas."""
    if not zone_rows or len(zone_rows) < 2:
        return 0.0, 0, 1.0
    mat = np.asarray(zone_rows, dtype=np.float64)
    if mat.ndim != 2 or mat.shape[1] < 2:
        return 0.0, 0, 1.0
    mat = np.where(np.isfinite(mat) & (mat >= 0.0), mat, 0.0)
    row_sums = np.sum(mat, axis=1)
    valid_r = row_sums > 1e-6
    mat = mat[valid_r]
    if mat.shape[0] < 2:
        return 0.0, 0, 1.0
    # Normaliza cada data para base efetiva de 100 pontos percentuais
    mat = mat / np.sum(mat, axis=1, keepdims=True) * 100.0
    col_sums = np.sum(mat, axis=0)
    mat = mat[:, col_sums > 1e-6]
    if mat.shape[1] < 2:
        return 0.0, 0, 1.0

    if HAS_SCIPY_STATS and hasattr(sp_stats, "chi2_contingency"):
        try:
            chi2_st, p_val, dof, _ = sp_stats.chi2_contingency(mat, correction=False)
            if math.isfinite(float(chi2_st)) and math.isfinite(float(p_val)):
                return float(chi2_st), int(dof), float(p_val)
        except Exception:
            pass

    # Fallback NumPy puro
    tot = float(np.sum(mat))
    exp = np.outer(np.sum(mat, axis=1), np.sum(mat, axis=0)) / max(tot, 1e-12)
    nz = exp > 1e-12
    chi2_st = float(np.sum(((mat[nz] - exp[nz]) ** 2) / exp[nz]))
    dof = int((mat.shape[0] - 1) * (mat.shape[1] - 1))
    p_val = 1.0
    if HAS_SCIPY_STATS and hasattr(sp_stats, "chi2") and dof > 0:
        try:
            p_val = float(1.0 - sp_stats.chi2.cdf(chi2_st, dof))
        except Exception:
            pass
    return chi2_st, dof, p_val


def _run_paired_matrix_longitudinal(mat_rows, date_labels, ordinals, has_valid_dates, mean_by_dlbl):
    """Executa bateria longitudinal pareada (passos consecutivos, Holm pareado, Friedman/t/Wilcoxon e r espacial)."""
    n_dates = len(date_labels)
    mat = np.asarray(mat_rows, dtype=np.float64) if mat_rows else np.empty((0, n_dates), dtype=np.float64)
    if mat.ndim != 2 or mat.shape[1] != n_dates:
        mat = np.empty((0, n_dates), dtype=np.float64)

    step_comparisons = []
    for d_i in range(n_dates - 1):
        col_a = mat[:, d_i] if mat.shape[0] > 0 else np.array([], dtype=np.float64)
        col_b = mat[:, d_i + 1] if mat.shape[0] > 0 else np.array([], dtype=np.float64)
        mk = np.isfinite(col_a) & np.isfinite(col_b)
        ga = col_a[mk]
        gb = col_b[mk]
        t_st, p_t, w_st, p_w, mean_d = _paired_tests(ga, gb)
        r_p, p_rp, rho_s, _ = _paired_correlation(ga, gb)

        ci_lo, ci_hi = None, None
        if ga.size >= 2:
            diffs = gb - ga
            sd_d = float(np.std(diffs, ddof=1))
            se_d = sd_d / math.sqrt(float(ga.size))
            t_crit = 1.96
            if HAS_SCIPY_STATS and hasattr(sp_stats, "t"):
                try:
                    t_crit = float(sp_stats.t.ppf(0.975, df=int(ga.size - 1)))
                except Exception:
                    t_crit = 1.96
            ci_lo = float(mean_d - t_crit * se_d)
            ci_hi = float(mean_d + t_crit * se_d)

        days_gap = (
            float(ordinals[d_i + 1] - ordinals[d_i])
            if (has_valid_dates and ordinals[d_i + 1] is not None and ordinals[d_i] is not None)
            else 1.0
        )
        rate_step = (mean_d / days_gap) if days_gap > 0 else mean_d
        step_comparisons.append({
            "pair": f"{date_labels[d_i]} -> {date_labels[d_i + 1]}",
            "d1": date_labels[d_i],
            "d2": date_labels[d_i + 1],
            "days_gap": days_gap,
            "n_pairs": int(ga.size),
            "diff_mean": mean_d,
            "daily_rate": rate_step,
            "t_stat": t_st,
            "p_t": p_t,
            "w_stat": w_st,
            "p_w": p_w,
            "ci_95_low": ci_lo,
            "ci_95_high": ci_hi,
            "r_pearson": r_p,
            "p_pearson": p_rp,
            "r_spearman": rho_s,
        })

    # Comparações pareadas entre todos os pares de datas com ajuste de Holm
    all_date_raw_pairs = []
    used_param_two = True
    for i in range(n_dates):
        for j in range(i + 1, n_dates):
            col_a = mat[:, i] if mat.shape[0] > 0 else np.array([], dtype=np.float64)
            col_b = mat[:, j] if mat.shape[0] > 0 else np.array([], dtype=np.float64)
            mk = np.isfinite(col_a) & np.isfinite(col_b)
            ga = col_a[mk]
            gb = col_b[mk]
            _, pt_ij, _, pw_ij, _ = _paired_tests(ga, gb)
            use_param_d = False
            if HAS_SCIPY_STATS and ga.size >= 3:
                diffs_ij = gb - ga
                try:
                    p_swd = float(sp_stats.shapiro(diffs_ij)[1]) if float(np.std(diffs_ij)) > 1e-12 else 1.0
                    use_param_d = (p_swd >= 0.05)
                except Exception:
                    use_param_d = False
            if n_dates == 2:
                used_param_two = use_param_d
            all_date_raw_pairs.append((date_labels[i], date_labels[j], pt_ij if use_param_d else pw_ij))

    all_date_raw_pairs.sort(key=lambda it: it[2])
    m_dt_tests = len(all_date_raw_pairs)
    sig_pairs_dates = set()
    prev_adj_d = 0.0
    for r_idx, (dl_a, dl_b, p_raw_d) in enumerate(all_date_raw_pairs):
        adj_d = min(1.0, max(prev_adj_d, p_raw_d * (m_dt_tests - r_idx)))
        prev_adj_d = adj_d
        if adj_d < 0.05:
            sig_pairs_dates.add((dl_a, dl_b))

    dates_sorted_by_mean = sorted(date_labels, key=lambda dl: mean_by_dlbl.get(dl, -1e18), reverse=True)
    date_letters = _assign_pairwise_letters(dates_sorted_by_mean, sig_pairs_dates)

    if n_dates >= 3:
        f_stat, _, f_p = _friedman_test(mat)
        test_base = "Friedman + Holm"
    elif step_comparisons:
        if used_param_two:
            f_stat = abs(step_comparisons[0]["t_stat"])
            f_p = all_date_raw_pairs[0][2] if all_date_raw_pairs else step_comparisons[0]["p_t"]
            test_base = "Teste t Pareado"
        else:
            f_stat = float(step_comparisons[0]["w_stat"])
            f_p = all_date_raw_pairs[0][2] if all_date_raw_pairs else step_comparisons[0]["p_w"]
            test_base = "Wilcoxon Pareado"
    else:
        f_stat, f_p, test_base = 0.0, 1.0, "Pareado"

    r_glob, p_r_glob, rho_glob, _ = _paired_correlation(
        mat[:, 0] if mat.shape[0] > 0 else [],
        mat[:, -1] if mat.shape[0] > 0 else [],
    )
    n_complete = int(np.sum(np.all(np.isfinite(mat), axis=1))) if mat.shape[0] > 0 else 0
    return {
        "step_comparisons": step_comparisons,
        "date_letters": date_letters,
        "global_stat": float(f_stat),
        "global_p": float(f_p),
        "test_base": test_base,
        "spatial_r": r_glob,
        "spatial_p": float(p_r_glob),
        "spatial_rho": rho_glob,
        "n_paired_samples": n_complete if n_dates >= 3 else (step_comparisons[0]["n_pairs"] if step_comparisons else 0),
    }


def _extract_metric_prefix_for_ts(resp_col, fallback_idx=""):
    rc = str(resp_col or "").strip()
    for suf in ("_Med", "_Mdn", "_DP", "_Min", "_Max", "_P10", "_P90", "_IUD", "_P_Alto", "_P_Medio", "_P_Baixo"):
        if rc.endswith(suf) and len(rc) > len(suf):
            return rc[:-len(suf)]
    fb = str(fallback_idx or "").strip()
    return fb if fb and fb.upper() not in ("MULTI", "INDICE") else ""


def _safe_mean_field(records, col_name, weights=None):
    vals = []
    ws = []
    for idx_r, rec in enumerate(records):
        if col_name not in rec or rec[col_name] is None:
            continue
        try:
            v = float(rec[col_name])
            if math.isfinite(v):
                vals.append(v)
                w = float(weights[idx_r]) if (weights is not None and idx_r < len(weights) and weights[idx_r] > 0) else 1.0
                ws.append(w)
        except Exception:
            continue
    if not vals:
        return None
    arr = np.asarray(vals, dtype=np.float64)
    w_arr = np.asarray(ws, dtype=np.float64)
    w_sum = float(np.sum(w_arr))
    return float(np.sum(arr * w_arr) / w_sum) if w_sum > 1e-12 else float(np.mean(arr))


def run_time_series_analysis(
    series_items,
    resp_col,
    id_col="Plot_ID",
    treat_col=None,
    block_col=None,
    design_mode=0,
    spatial_grid_info=None,
    diff_raster_summary=None,
    persistence_summary=None,
):
    """Avalia série temporal em 2 ou mais datas para 1 talhão (com malha espacial pareada intra-talhão
    ou fallback Qui-Quadrado de transição de zonas), vários talhões ou parcelas experimentais."""
    if not series_items or len(series_items) < 2:
        return None

    date_codes = [it["date"] for it in series_items]
    date_labels = [it.get("date_label") or _ddmmaa_display(it["date"]) for it in series_items]
    ordinals = [_ddmmaa_to_ordinal(d) for d in date_codes]
    has_valid_dates = all(o is not None for o in ordinals)
    elapsed_days = [
        (float(ordinals[i] - ordinals[0]) if has_valid_dates else float(i))
        for i in range(len(date_codes))
    ]

    idx_pref = _extract_metric_prefix_for_ts(resp_col, series_items[0].get("index_name", ""))
    is_primary_index_var = bool(
        idx_pref and str(resp_col or "") in (f"{idx_pref}_Med", f"{idx_pref}_Mdn")
    )

    per_date_unit_vals = []
    per_date_unit_meta = []
    all_unit_ids = []
    seen_units = set()

    for it in series_items:
        u_map = {}
        m_map = {}
        for r_i, rec in enumerate(it.get("records", [])):
            y = rec.get(resp_col)
            if y is None:
                continue
            try:
                yv = float(y)
                if not math.isfinite(yv):
                    continue
            except Exception:
                continue
            raw_uid = rec.get(id_col) if (id_col and id_col in rec) else None
            uid = str(raw_uid).strip() if (raw_uid is not None and str(raw_uid).strip() != "") else f"Unidade_{r_i + 1:02d}"
            u_map.setdefault(uid, []).append(yv)
            if uid not in m_map:
                m_map[uid] = {
                    "treat": str(rec.get(treat_col)).strip() if (treat_col and treat_col in rec and rec.get(treat_col) is not None and str(rec.get(treat_col)).strip() != "") else None,
                    "block": str(rec.get(block_col)).strip() if (block_col and block_col in rec and rec.get(block_col) is not None and str(rec.get(block_col)).strip() != "") else "B01",
                }
            if uid not in seen_units:
                seen_units.add(uid)
                all_unit_ids.append(uid)
        per_date_unit_vals.append(u_map)
        per_date_unit_meta.append(m_map)

    if not all_unit_ids:
        return None

    dates_with_data = sum(1 for u_map in per_date_unit_vals if len(u_map) > 0)
    if dates_with_data < 2:
        return None

    unit_date_means = {}
    for uid in all_unit_ids:
        row_m = []
        for u_map in per_date_unit_vals:
            if uid in u_map and len(u_map[uid]) > 0:
                row_m.append(float(np.mean(u_map[uid])))
            else:
                row_m.append(float("nan"))
        unit_date_means[uid] = row_m

    # Coleta matriz espacial de sub-blocos por unidade (se disponível e aplicável à variável principal do índice)
    grid_by_unit = {}
    if isinstance(spatial_grid_info, dict) and spatial_grid_info.get("by_unit"):
        g_idx = str(spatial_grid_info.get("index_name") or "").upper()
        if is_primary_index_var or (not g_idx) or (idx_pref.upper() == g_idx):
            for uid, c_dict in spatial_grid_info["by_unit"].items():
                if not isinstance(c_dict, dict):
                    continue
                rows_u = []
                for cid in sorted(c_dict.keys()):
                    vec = c_dict[cid]
                    if isinstance(vec, (list, tuple)) and len(vec) == len(date_codes):
                        rows_u.append([float(v) if (v is not None and math.isfinite(float(v))) else float("nan") for v in vec])
                if rows_u:
                    grid_by_unit[str(uid)] = rows_u

    # Resumo individualizado de cada data d_i (incluindo P10-P90, DP interno, IUD e zonas B/M/A)
    date_summary = []
    zone_rows_for_chi2 = []
    has_any_zones = False
    for d_i, (d_code, d_lbl) in enumerate(zip(date_codes, date_labels)):
        u_map_d = per_date_unit_vals[d_i]
        all_d_vals = [yv for v_list in u_map_d.values() for yv in v_list]
        arr_d = np.asarray(all_d_vals, dtype=np.float64)
        arr_d = arr_d[np.isfinite(arr_d)]
        m_d = float(np.mean(arr_d)) if arr_d.size > 0 else float("nan")
        sd_d = float(np.std(arr_d, ddof=1)) if arr_d.size > 1 else 0.0
        se_d = sd_d / math.sqrt(arr_d.size) if arr_d.size > 1 else 0.0
        mdn_d = float(np.median(arr_d)) if arr_d.size > 0 else float("nan")
        cv_d = (sd_d / abs(m_d)) * 100.0 if (arr_d.size > 1 and abs(m_d) > 1e-9) else 0.0

        recs_d = series_items[d_i].get("records", [])
        weights_d = []
        for rec in recs_d:
            av = rec.get("Area_ha")
            try:
                weights_d.append(float(av) if (av is not None and float(av) > 0) else 1.0)
            except Exception:
                weights_d.append(1.0)

        intra_sd = _safe_mean_field(recs_d, f"{idx_pref}_DP", weights_d) if idx_pref else None
        intra_p10 = _safe_mean_field(recs_d, f"{idx_pref}_P10", weights_d) if idx_pref else None
        intra_p90 = _safe_mean_field(recs_d, f"{idx_pref}_P90", weights_d) if idx_pref else None
        intra_mdn = _safe_mean_field(recs_d, f"{idx_pref}_Mdn", weights_d) if idx_pref else None
        iud_d = _safe_mean_field(recs_d, f"{idx_pref}_IUD", weights_d) if idx_pref else None
        pb_d = _safe_mean_field(recs_d, f"{idx_pref}_P_Baixo", weights_d) if idx_pref else None
        pm_d = _safe_mean_field(recs_d, f"{idx_pref}_P_Medio", weights_d) if idx_pref else None
        pa_d = _safe_mean_field(recs_d, f"{idx_pref}_P_Alto", weights_d) if idx_pref else None
        psolo_d = _safe_mean_field(recs_d, "Solo_Sup_Pct", weights_d)

        # Para talhão único (N=1), utiliza dispersão interna real dos pixels/sub-blocos em vez de DP=0
        if arr_d.size == 1 and is_primary_index_var:
            u0 = all_unit_ids[0]
            sub_col = []
            if u0 in grid_by_unit:
                sub_col = [r[d_i] for r in grid_by_unit[u0] if math.isfinite(r[d_i])]
            sub_arr = np.asarray(sub_col, dtype=np.float64)
            if intra_sd is not None and intra_sd > 0.0:
                sd_d = float(intra_sd)
            elif sub_arr.size > 1:
                sd_d = float(np.std(sub_arr, ddof=1))
            if sub_arr.size > 1:
                se_d = float(np.std(sub_arr, ddof=1) / math.sqrt(sub_arr.size))
            if intra_mdn is not None and math.isfinite(intra_mdn):
                mdn_d = float(intra_mdn)
            elif sub_arr.size > 0:
                mdn_d = float(np.median(sub_arr))
            if abs(m_d) > 1e-9 and sd_d > 0.0:
                cv_d = (sd_d / abs(m_d)) * 100.0
            if intra_p10 is None and sub_arr.size >= 3:
                intra_p10 = float(np.percentile(sub_arr, 10))
            if intra_p90 is None and sub_arr.size >= 3:
                intra_p90 = float(np.percentile(sub_arr, 90))

        # Faixa P10-P90 para o gráfico temporal
        if is_primary_index_var and intra_p10 is not None and intra_p90 is not None:
            p10_out, p90_out = float(intra_p10), float(intra_p90)
        elif arr_d.size >= 3:
            p10_out = float(np.percentile(arr_d, 10))
            p90_out = float(np.percentile(arr_d, 90))
        elif math.isfinite(m_d):
            p10_out = float(m_d - sd_d)
            p90_out = float(m_d + sd_d)
        else:
            p10_out, p90_out = float("nan"), float("nan")

        if pb_d is not None and pm_d is not None and pa_d is not None:
            has_any_zones = True
            zone_rows_for_chi2.append([pb_d, pm_d, pa_d])
        else:
            zone_rows_for_chi2.append([0.0, 0.0, 0.0])

        date_summary.append({
            "date_code": d_code,
            "date_label": d_lbl,
            "days_elapsed": float(elapsed_days[d_i]),
            "n": int(arr_d.size),
            "mean": m_d,
            "median": mdn_d,
            "sd": sd_d,
            "se": se_d,
            "cv_pct": cv_d,
            "p10": p10_out,
            "p90": p90_out,
            "intra_sd": intra_sd,
            "iud_pct": iud_d,
            "pct_baixo": pb_d,
            "pct_medio": pm_d,
            "pct_alto": pa_d,
            "pct_solo": psolo_d,
        })

    # Teste Qui-Quadrado de Transição de Zonas (sempre calculado quando há colunas B/M/A)
    z_chi2, z_df, z_p = _zone_chi2_homogeneity(zone_rows_for_chi2) if has_any_zones else (0.0, 0, 1.0)
    zone_transition = {
        "has_zones": bool(has_any_zones),
        "chi2_stat": float(z_chi2),
        "df": int(z_df),
        "p_val": float(z_p),
    }

    unit_metrics = []
    for uid in all_unit_ids:
        ys = np.asarray(unit_date_means[uid], dtype=np.float64)
        finite_idx = np.where(np.isfinite(ys))[0]
        if finite_idx.size == 0:
            continue
        v_first = float(ys[finite_idx[0]])
        v_last = float(ys[finite_idx[-1]])
        v_peak = float(np.max(ys[finite_idx]))
        peak_date_lbl = date_labels[int(finite_idx[int(np.argmax(ys[finite_idx]))])]
        delta_abs = v_last - v_first
        delta_pct = ((v_last - v_first) / abs(v_first)) * 100.0 if abs(v_first) > 1e-9 else 0.0

        aacvv = 0.0
        total_days = 0.0
        if finite_idx.size >= 2:
            for k_idx in range(finite_idx.size - 1):
                i0 = int(finite_idx[k_idx])
                i1 = int(finite_idx[k_idx + 1])
                dt_step = max(0.0, float(ordinals[i1] - ordinals[i0])) if has_valid_dates else float(i1 - i0)
                total_days += dt_step
                aacvv += 0.5 * (float(ys[i0]) + float(ys[i1])) * dt_step

        daily_rate = (delta_abs / total_days) if total_days > 0 else 0.0
        meta_u = per_date_unit_meta[int(finite_idx[0])].get(uid, {})

        # Teste intra-talhão individual (quando sub-blocos espaciais disponíveis para este talhão)
        intra_p = None
        intra_r = None
        intra_test = ""
        intra_letters = {}
        if is_primary_index_var and uid in grid_by_unit and len(grid_by_unit[uid]) >= 4:
            u_mean_map = {date_labels[k]: (float(ys[k]) if math.isfinite(ys[k]) else -1e18) for k in range(len(date_labels))}
            u_res = _run_paired_matrix_longitudinal(grid_by_unit[uid], date_labels, ordinals, has_valid_dates, u_mean_map)
            if u_res["n_paired_samples"] >= 3:
                intra_p = float(u_res["global_p"])
                intra_r = u_res["spatial_r"]
                intra_test = u_res["test_base"]
                intra_letters = u_res["date_letters"]

        # Anexa resumo de manchas persistentes por talhão quando disponível
        p_u_info = (
            (persistence_summary.get("by_unit") or {}).get(str(uid))
            if (is_primary_index_var and isinstance(persistence_summary, dict))
            else None
        )

        unit_metrics.append({
            "unit_id": uid,
            "treat": meta_u.get("treat"),
            "block": meta_u.get("block", "B01"),
            "first_val": v_first,
            "last_val": v_last,
            "peak_val": v_peak,
            "peak_date": peak_date_lbl,
            "delta_abs": delta_abs,
            "delta_pct": delta_pct,
            "daily_rate": daily_rate,
            "aacvv": aacvv,
            "series_vals": [float(x) if math.isfinite(x) else None for x in ys],
            "p_intra": intra_p,
            "r_spatial": intra_r,
            "test_intra": intra_test,
            "letters_intra": intra_letters,
            "pct_cronica": p_u_info.get("pct_cronica") if isinstance(p_u_info, dict) else None,
            "area_cronica_ha": p_u_info.get("area_cronica_ha") if isinstance(p_u_info, dict) else None,
        })

    mean_by_dlbl = {
        ds_it["date_label"]: (ds_it["mean"] if math.isfinite(ds_it["mean"]) else -1e18)
        for ds_it in date_summary
    }

    # Decide base amostral para os testes longitudinais principais:
    # 1) Talhão único (N=1) com malha espacial pareada -> usa os K sub-blocos espaciais do talhão!
    # 2) Talhão único (N=1) SEM raster mas com zonas B/M/A -> fallback Qui-Quadrado de transição de zonas!
    # 3) Múltiplas unidades (N>=2) -> usa as N unidades/talhões pareados!
    single_uid = unit_metrics[0]["unit_id"] if len(unit_metrics) == 1 else None
    single_spatial_rows = grid_by_unit.get(single_uid, []) if (single_uid is not None and is_primary_index_var) else []

    if len(unit_metrics) == 1 and len(single_spatial_rows) >= 4:
        long_res = _run_paired_matrix_longitudinal(single_spatial_rows, date_labels, ordinals, has_valid_dates, mean_by_dlbl)
        sampling_basis = "SUBBLOCOS_ESPACIAIS_PAREADOS"
        test_name = f"{long_res['test_base']} (Sub-blocos Intra-Talhão)"
        step_comparisons = long_res["step_comparisons"]
        date_letters = long_res["date_letters"]
        f_stat = long_res["global_stat"]
        f_p = long_res["global_p"]
        spatial_r = long_res["spatial_r"]
        spatial_p = long_res["spatial_p"]
        n_paired_samples = long_res["n_paired_samples"]
    elif len(unit_metrics) == 1 and has_any_zones:
        sampling_basis = "TRANSICAO_ZONAS_CHI2"
        test_name = "Qui-Quadrado de Transição de Zonas (Apenas Vetor)"
        f_stat = float(z_chi2)
        f_p = float(z_p)
        spatial_r, spatial_p = None, 1.0
        n_paired_samples = len(date_codes)

        # Passos consecutivos (delta da média + p Qui-Quadrado da transição de zonas entre d_i e d_{i+1})
        step_comparisons = []
        ys0 = unit_metrics[0]["series_vals"]
        for d_i in range(len(date_codes) - 1):
            va, vb = ys0[d_i], ys0[d_i + 1]
            diff_m = (vb - va) if (va is not None and vb is not None) else 0.0
            days_gap = (
                float(ordinals[d_i + 1] - ordinals[d_i])
                if (has_valid_dates and ordinals[d_i + 1] is not None and ordinals[d_i] is not None)
                else 1.0
            )
            rate_s = (diff_m / days_gap) if days_gap > 0 else diff_m
            zc_st, _, zc_p = _zone_chi2_homogeneity([zone_rows_for_chi2[d_i], zone_rows_for_chi2[d_i + 1]])
            step_comparisons.append({
                "pair": f"{date_labels[d_i]} -> {date_labels[d_i + 1]}",
                "d1": date_labels[d_i],
                "d2": date_labels[d_i + 1],
                "days_gap": days_gap,
                "n_pairs": 1,
                "diff_mean": float(diff_m),
                "daily_rate": float(rate_s),
                "t_stat": float(zc_st),
                "p_t": float(zc_p),
                "w_stat": 0.0,
                "p_w": float(zc_p),
                "ci_95_low": None,
                "ci_95_high": None,
                "r_pearson": None,
                "p_pearson": 1.0,
                "r_spearman": None,
            })

        # Letras por Qui-Quadrado par-a-par com ajuste de Holm
        raw_zp = []
        for i in range(len(date_codes)):
            for j in range(i + 1, len(date_codes)):
                _, _, p_ij = _zone_chi2_homogeneity([zone_rows_for_chi2[i], zone_rows_for_chi2[j]])
                raw_zp.append((date_labels[i], date_labels[j], p_ij))
        raw_zp.sort(key=lambda it: it[2])
        m_z = len(raw_zp)
        sig_z = set()
        prev_az = 0.0
        for r_idx, (dla, dlb, pr_z) in enumerate(raw_zp):
            az = min(1.0, max(prev_az, pr_z * (m_z - r_idx)))
            prev_az = az
            if az < 0.05:
                sig_z.add((dla, dlb))
        dates_sorted_z = sorted(date_labels, key=lambda dl: mean_by_dlbl.get(dl, -1e18), reverse=True)
        date_letters = _assign_pairwise_letters(dates_sorted_z, sig_z)
    else:
        mat_rows = [[x if x is not None else float("nan") for x in um["series_vals"]] for um in unit_metrics]
        long_res = _run_paired_matrix_longitudinal(mat_rows, date_labels, ordinals, has_valid_dates, mean_by_dlbl)
        sampling_basis = "UNIDADES_PAREADAS"
        test_name = long_res["test_base"]
        step_comparisons = long_res["step_comparisons"]
        date_letters = long_res["date_letters"]
        f_stat = long_res["global_stat"]
        f_p = long_res["global_p"]
        spatial_r = long_res["spatial_r"]
        spatial_p = long_res["spatial_p"]
        n_paired_samples = long_res["n_paired_samples"]

    treats_present = [um["treat"] for um in unit_metrics if um.get("treat")]
    treat_ts_summary = []
    aacvv_anova = None
    if len(set(treats_present)) >= 2:
        aac_records = [
            {"AACVV": um["aacvv"], "Tratamento": um["treat"], "Bloco": um.get("block", "B01")}
            for um in unit_metrics
            if um.get("treat") and math.isfinite(um["aacvv"])
        ]
        aacvv_anova = run_anova_and_tukey(aac_records, "AACVV", "Tratamento", "Bloco", design_mode)
        aac_letters = aacvv_anova["letters"] if aacvv_anova else {}

        t_set = sorted(list(set(treats_present)))
        for t_nm in t_set:
            t_units = [um for um in unit_metrics if um.get("treat") == t_nm]
            aac_vals = [u["aacvv"] for u in t_units if math.isfinite(u["aacvv"])]
            d_curve = []
            for d_i, d_lbl in enumerate(date_labels):
                c_vals = [u["series_vals"][d_i] for u in t_units if u["series_vals"][d_i] is not None]
                arr_c = np.asarray(c_vals, dtype=np.float64)
                d_curve.append({
                    "date_label": d_lbl,
                    "days_elapsed": float(elapsed_days[d_i]),
                    "mean": float(np.mean(arr_c)) if arr_c.size > 0 else float("nan"),
                    "se": (float(np.std(arr_c, ddof=1)) / math.sqrt(arr_c.size)) if arr_c.size > 1 else 0.0,
                })
            treat_ts_summary.append({
                "treat": t_nm,
                "n_units": len(t_units),
                "mean_aacvv": float(np.mean(aac_vals)) if aac_vals else 0.0,
                "sd_aacvv": float(np.std(aac_vals, ddof=1)) if len(aac_vals) > 1 else 0.0,
                "letter_aacvv": aac_letters.get(t_nm, ""),
                "curve": d_curve,
            })
        treat_ts_summary.sort(key=lambda it: it["mean_aacvv"], reverse=True)

    res_out = {
        "mode": "SERIE_TEMPORAL",
        "variable": resp_col,
        "index_name": idx_pref or str(series_items[0].get("index_name", "")),
        "id_col": id_col,
        "n_dates": len(date_codes),
        "n_units": len(unit_metrics),
        "date_codes": date_codes,
        "date_labels": date_labels,
        "elapsed_days": elapsed_days,
        "date_summary": date_summary,
        "unit_metrics": unit_metrics,
        "step_comparisons": step_comparisons,
        "global_stat": f_stat,
        "global_p": f_p,
        "test_name": test_name,
        "sampling_basis": sampling_basis,
        "n_paired_samples": int(n_paired_samples),
        "spatial_r": spatial_r,
        "spatial_p": float(spatial_p),
        "zone_transition": zone_transition,
        "diff_raster_summary": diff_raster_summary if is_primary_index_var else None,
        "persistence_summary": (
            {k: v for k, v in persistence_summary.items() if not isinstance(v, np.ndarray)}
            if (is_primary_index_var and isinstance(persistence_summary, dict))
            else None
        ),
        "date_letters": date_letters,
        "treat_summary": treat_ts_summary,
        "aacvv_anova": aacvv_anova,
    }
    res_out["assumption_alerts"] = build_assumption_alerts(res_out, kind="SERIE_TEMPORAL")
    return res_out
