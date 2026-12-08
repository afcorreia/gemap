# -*- coding: utf-8 -*-
import datetime as _dt
import math
import numpy as np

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


def run_anova_and_tukey(records, resp_col, treat_col, block_col, design_mode, alpha=0.05):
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

    return {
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
    }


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


def run_latin_square_anova(records, resp_col, treat_col, row_col="Linha", col_col="Coluna", alpha=0.05):
    """ANOVA e Tukey-Kramer para Delineamento em Quadrado Latino (DQL: Tratamento + Linha + Coluna)."""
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

    return {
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
    }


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


def run_factorial2_anova(records, resp_col, factor_a_col, factor_b_col, block_col=None, design_mode=1, alpha=0.05):
    """ANOVA e desdobramento automático para Esquema Fatorial Duplo (A x B) em DIC (0) ou DBC (1)."""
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

    return {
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
    }


def run_splitplot_anova(records, resp_col, whole_plot_col, subplot_col, block_col, design_mode=1, alpha=0.05):
    """ANOVA de Parcelas Subdivididas (Split-Plot) em DIC (0) ou DBC (1) com Erro A, Erro B e Satterthwaite (1946)."""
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

    return {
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
    }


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
):
    """Gera linhas de comando R (ExpDes.pt) para DIC, DBC, DQL, Fatorial Duplo e Parcelas Subdivididas."""
    q = r_quote_fn if callable(r_quote_fn) else (lambda s: f"`{str(s).replace('`', '')}`")
    sig_str = f"sigT={float(alpha):.2f}, sigF={float(alpha):.2f}"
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
            lines.append(f'dic(dados${qt}, dados${qv}, quali=TRUE, mcomp="tukey", {sig_str})')
        elif d == 1:
            lines.append(f'dbc(dados${qt}, dados${qb}, dados${qv}, quali=TRUE, mcomp="tukey", {sig_str})')
        elif d == 2:
            lines.append(f'dql(dados${qt}, dados${qr}, dados${qc}, dados${qv}, quali=TRUE, mcomp="tukey", {sig_str})')
        elif d == 3:
            lines.append(f'fat2.dic(dados${qa}, dados${qfb}, dados${qv}, quali=c(TRUE, TRUE), mcomp="tukey", {sig_str})')
        elif d == 4:
            lines.append(f'fat2.dbc(dados${qa}, dados${qfb}, dados${qb}, dados${qv}, quali=c(TRUE, TRUE), mcomp="tukey", {sig_str})')
        elif d == 5:
            lines.append(f'psub2.dic(dados${qa}, dados${qfb}, dados${qb}, dados${qv}, quali=c(TRUE, TRUE), mcomp="tukey", {sig_str})')
        elif d == 6:
            lines.append(f'psub2.dbc(dados${qa}, dados${qfb}, dados${qb}, dados${qv}, quali=c(TRUE, TRUE), mcomp="tukey", {sig_str})')
        else:
            lines.append(f'# Ajuste o delineamento desejado no ExpDes.pt para a variavel {tv}:')
            lines.append(f'# dbc(dados${qt}, dados${qb}, dados${qv}, quali=TRUE, mcomp="tukey", {sig_str})')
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


def run_within_field_analysis(records, resp_col, x_coords=None, y_coords=None, k_std=0.5, field_label="Talhão Geral"):
    """Avaliação estatística dentro de um mesmo talhão (sem ANOVA)."""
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

    if n == 1:
        mdn_v = _get_opt_float(f"{base_prefix}_Mdn", mean_v)
        sd_v = _get_opt_float(f"{base_prefix}_DP", 0.0)
        min_v = _get_opt_float(f"{base_prefix}_Min", mean_v)
        max_v = _get_opt_float(f"{base_prefix}_Max", mean_v)
        p10_v = _get_opt_float(f"{base_prefix}_P10", min_v)
        p90_v = _get_opt_float(f"{base_prefix}_P90", max_v)
        p25_v = 0.5 * (p10_v + mdn_v)
        p75_v = 0.5 * (mdn_v + p90_v)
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

    return {
        "mode": "DENTRO_TALHAO",
        "field_label": str(field_label),
        "variable": resp_col,
        "N": n,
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
        "values": vals,
    }


def run_between_fields_analysis(records, resp_col, field_col):
    """Comparação estatística entre talhões (sem ANOVA)."""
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

    sorted_g = sorted(valid_groups.keys(), key=lambda g: float(np.median(valid_groups[g])), reverse=True)
    base_prefix = resp_col[:-4] if resp_col.endswith("_Med") else resp_col

    stats_per_group = {}
    for g in sorted_g:
        arr = np.asarray(valid_groups[g], dtype=np.float64)
        n_g = int(arr.size)
        m_g = float(np.mean(arr))
        if n_g > 1:
            sd_g = float(np.std(arr, ddof=1))
            p25, mdn, p75 = [float(x) for x in np.percentile(arr, [25, 50, 75])]
            min_g, max_g = float(np.min(arr)), float(np.max(arr))
        else:
            r0 = rec_by_group[g][0]
            sd_g = float(r0[f"{base_prefix}_DP"]) if (f"{base_prefix}_DP" in r0 and r0[f"{base_prefix}_DP"] is not None) else 0.0
            mdn = float(r0[f"{base_prefix}_Mdn"]) if (f"{base_prefix}_Mdn" in r0 and r0[f"{base_prefix}_Mdn"] is not None) else m_g
            min_g = float(r0[f"{base_prefix}_Min"]) if (f"{base_prefix}_Min" in r0 and r0[f"{base_prefix}_Min"] is not None) else m_g
            max_g = float(r0[f"{base_prefix}_Max"]) if (f"{base_prefix}_Max" in r0 and r0[f"{base_prefix}_Max"] is not None) else m_g
            p25, p75 = mdn, mdn
        stats_per_group[g] = {
            "n": n_g,
            "mean": m_g,
            "sd": sd_g,
            "median": mdn,
            "iqr": max(0.0, p75 - p25),
            "min": min_g,
            "max": max_g,
            "cv_pct": (sd_g / abs(m_g)) * 100.0 if abs(m_g) > 1e-9 else 0.0,
        }

    k = len(sorted_g)
    has_replicates = all(len(valid_groups[g]) >= 2 for g in sorted_g)
    pairwise_rows = []
    sig_pairs = set()

    if not has_replicates:
        for i in range(k):
            for j in range(i + 1, k):
                ga, gb = sorted_g[i], sorted_g[j]
                diff_m = stats_per_group[ga]["mean"] - stats_per_group[gb]["mean"]
                pairwise_rows.append({
                    "pair": f"{ga} vs {gb}",
                    "g1": ga,
                    "g2": gb,
                    "diff_mean": diff_m,
                    "diff_median": stats_per_group[ga]["median"] - stats_per_group[gb]["median"],
                    "stat_label": "Polígono Único (N=1)",
                    "p_raw": 1.0,
                    "p_adj": 1.0,
                    "p_welch": None,
                    "ci_95": "",
                })
        test_name = "Comparação Direta Entre Talhões (N=1 por talhão)"
        global_stat = max(stats_per_group[g]["mean"] for g in sorted_g) - min(stats_per_group[g]["mean"] for g in sorted_g)
        global_p = 1.0
        letters = {g: "-" for g in sorted_g}
    elif k == 2:
        g1, g2 = sorted_g[0], sorted_g[1]
        t_st, df_w, p_t, ci_lo, ci_hi = _welch_t_test(valid_groups[g1], valid_groups[g2])
        u_st, p_u = _mann_whitney_u(valid_groups[g1], valid_groups[g2])
        # Escolha guiada por Shapiro-Wilk (sem inflar Erro Tipo I via min(p_t, p_u))
        use_param = False
        if HAS_SCIPY_STATS and len(valid_groups[g1]) >= 3 and len(valid_groups[g2]) >= 3:
            try:
                p_sw1 = float(sp_stats.shapiro(valid_groups[g1])[1]) if np.std(valid_groups[g1]) > 1e-12 else 1.0
                p_sw2 = float(sp_stats.shapiro(valid_groups[g2])[1]) if np.std(valid_groups[g2]) > 1e-12 else 1.0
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
        })
        if use_param:
            test_name = "Teste t (Welch) [Shapiro OK] & Mann-Whitney"
            global_stat = abs(t_st)
            global_p = p_t
        else:
            test_name = "Mann-Whitney U (Não-Paramétrico) & Welch"
            global_stat = u_st
            global_p = p_u
        letters = _assign_pairwise_letters(sorted_g, sig_pairs)
    else:
        h_stat, df_kw, p_kw = _kruskal_wallis(valid_groups)
        raw_pairs = []
        for i in range(k):
            for j in range(i + 1, k):
                ga, gb = sorted_g[i], sorted_g[j]
                u_ij, p_ij = _mann_whitney_u(valid_groups[ga], valid_groups[gb])
                raw_pairs.append((ga, gb, u_ij, p_ij))
        raw_pairs.sort(key=lambda it: it[3])
        m_tests = len(raw_pairs)
        prev_adj = 0.0
        for rank_idx, (ga, gb, u_ij, p_ij) in enumerate(raw_pairs):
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
                "p_welch": None,
                "ci_95": "",
            })
        test_name = "Kruskal-Wallis + Mann-Whitney (Holm)"
        global_stat = h_stat
        global_p = p_kw
        letters = _assign_pairwise_letters(sorted_g, sig_pairs)

    return {
        "mode": "ENTRE_TALHOES",
        "variable": resp_col,
        "field_col": field_col,
        "k": k,
        "test_name": test_name,
        "global_stat": global_stat,
        "global_p": global_p,
        "sorted_groups": sorted_g,
        "group_stats": stats_per_group,
        "letters": letters,
        "pairwise": pairwise_rows,
        "groups": valid_groups,
    }


def _ddmmaa_to_ordinal(ddmmaa):
    s = "".join(ch for ch in str(ddmmaa or "") if ch.isdigit())
    if len(s) == 6:
        d = int(s[0:2])
        m = int(s[2:4])
        y = 2000 + int(s[4:6])
        try:
            return float(_dt.date(y, m, d).toordinal())
        except Exception:
            pass
    return None


def _ddmmaa_display(ddmmaa):
    s = "".join(ch for ch in str(ddmmaa or "") if ch.isdigit())
    if len(s) == 6:
        return f"{s[0:2]}/{s[2:4]}/{s[4:6]}"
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


def run_time_series_analysis(
    series_items,
    resp_col,
    id_col="Plot_ID",
    treat_col=None,
    block_col=None,
    design_mode=0,
):
    """Avalia série temporal em 2 ou mais datas para 1 talhão, vários talhões ou parcelas experimentais."""
    if not series_items or len(series_items) < 2:
        return None

    date_codes = [it["date"] for it in series_items]
    date_labels = [it.get("date_label") or _ddmmaa_display(it["date"]) for it in series_items]
    ordinals = [_ddmmaa_to_ordinal(d) for d in date_codes]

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

    # Verifica se há valores válidos em pelo menos 2 datas distintas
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

    # Resumo individualizado de cada data d_i (corrigido: usa apenas per_date_unit_vals[d_i])
    date_summary = []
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
        date_summary.append({
            "date_code": d_code,
            "date_label": d_lbl,
            "n": int(arr_d.size),
            "mean": m_d,
            "median": mdn_d,
            "sd": sd_d,
            "se": se_d,
            "cv_pct": cv_d,
        })

    unit_metrics = []
    has_valid_dates = all(o is not None for o in ordinals)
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
                if has_valid_dates:
                    dt_step = max(0.0, float(ordinals[i1] - ordinals[i0]))
                else:
                    dt_step = float(i1 - i0)
                total_days += dt_step
                aacvv += 0.5 * (float(ys[i0]) + float(ys[i1])) * dt_step

        daily_rate = (delta_abs / total_days) if total_days > 0 else 0.0
        meta_u = per_date_unit_meta[int(finite_idx[0])].get(uid, {})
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
        })

    # Comparações entre datas consecutivas
    step_comparisons = []
    for d_i in range(len(date_codes) - 1):
        g_a = []
        g_b = []
        for um in unit_metrics:
            va = um["series_vals"][d_i]
            vb = um["series_vals"][d_i + 1]
            if va is not None and vb is not None:
                g_a.append(va)
                g_b.append(vb)
        t_st, p_t, w_st, p_w, mean_d = _paired_tests(g_a, g_b)
        days_gap = (ordinals[d_i + 1] - ordinals[d_i]) if (has_valid_dates and ordinals[d_i + 1] is not None and ordinals[d_i] is not None) else 1.0
        rate_step = (mean_d / days_gap) if days_gap > 0 else mean_d
        step_comparisons.append({
            "pair": f"{date_labels[d_i]} -> {date_labels[d_i + 1]}",
            "d1": date_labels[d_i],
            "d2": date_labels[d_i + 1],
            "n_pairs": len(g_a),
            "diff_mean": mean_d,
            "daily_rate": rate_step,
            "t_stat": t_st,
            "p_t": p_t,
            "w_stat": w_st,
            "p_w": p_w,
        })

    # Comparações pareadas entre todos os pares de datas (com ajuste de Holm) para letras longitudinais exatas
    all_date_raw_pairs = []
    for i in range(len(date_codes)):
        for j in range(i + 1, len(date_codes)):
            ga, gb = [], []
            for um in unit_metrics:
                va = um["series_vals"][i]
                vb = um["series_vals"][j]
                if va is not None and vb is not None:
                    ga.append(va)
                    gb.append(vb)
            _, pt_ij, _, pw_ij, _ = _paired_tests(ga, gb)
            use_param_d = False
            if HAS_SCIPY_STATS and len(ga) >= 3:
                diffs_ij = np.asarray(gb, dtype=np.float64) - np.asarray(ga, dtype=np.float64)
                try:
                    p_swd = float(sp_stats.shapiro(diffs_ij)[1]) if float(np.std(diffs_ij)) > 1e-12 else 1.0
                    use_param_d = (p_swd >= 0.05)
                except Exception:
                    use_param_d = False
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

    mean_by_dlbl = {
        ds_it["date_label"]: (ds_it["mean"] if math.isfinite(ds_it["mean"]) else -1e18)
        for ds_it in date_summary
    }
    dates_sorted_by_mean = sorted(date_labels, key=lambda dl: mean_by_dlbl.get(dl, -1e18), reverse=True)
    date_letters = _assign_pairwise_letters(dates_sorted_by_mean, sig_pairs_dates)

    mat_rows = [[x if x is not None else float("nan") for x in um["series_vals"]] for um in unit_metrics]
    f_stat, f_df, f_p = _friedman_test(mat_rows) if len(date_codes) >= 3 else (0.0, 1, 1.0)
    if len(date_codes) == 2 and step_comparisons:
        f_stat = abs(step_comparisons[0]["t_stat"])
        f_p = all_date_raw_pairs[0][2] if all_date_raw_pairs else step_comparisons[0]["p_t"]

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

    return {
        "mode": "SERIE_TEMPORAL",
        "variable": resp_col,
        "id_col": id_col,
        "n_dates": len(date_codes),
        "n_units": len(unit_metrics),
        "date_codes": date_codes,
        "date_labels": date_labels,
        "date_summary": date_summary,
        "unit_metrics": unit_metrics,
        "step_comparisons": step_comparisons,
        "global_stat": f_stat,
        "global_p": f_p,
        "date_letters": date_letters,
        "treat_summary": treat_ts_summary,
        "aacvv_anova": aacvv_anova,
    }
