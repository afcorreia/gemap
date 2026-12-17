# -*- coding: utf-8 -*-
"""Motor de Machine Learning e Reconhecimento de Padrões Espaço-Temporais (100% NumPy + SciPy + GDAL/OGR).

Sem dependência obrigatória de scikit-learn ou pandas (portável entre QGIS 3.34 LTR e 4.x em Windows/Linux/macOS).
"""
import math
import os
import xml.sax.saxutils as _xml_escape
import numpy as np
from osgeo import gdal, ogr, osr

from .tile_engine import build_overviews_if_large, create_optimized_geotiff

try:
    from scipy import ndimage as sp_ndimage
    HAS_SCIPY_NDIMAGE = True
except ImportError:
    sp_ndimage = None
    HAS_SCIPY_NDIMAGE = False

try:
    from scipy.spatial.distance import cdist as sp_cdist
    HAS_SCIPY_SPATIAL = True
except ImportError:
    sp_cdist = None
    HAS_SCIPY_SPATIAL = False


# Paletas semânticas categóricas (0 = NoData transparente)
GI_STAR_LABELS = {
    1: "Mancha Crítica Severa (Coldspot 99%)",
    2: "Mancha de Baixo Vigor (Coldspot 95%)",
    3: "Sem Padrão Espacial / Ruído",
    4: "Núcleo de Alto Vigor (Hotspot 95%)",
    5: "Núcleo de Alto Potencial (Hotspot 99%)",
}

GI_STAR_PALETTE = {
    1: ("#B71C1C", GI_STAR_LABELS[1]),
    2: ("#EF5350", GI_STAR_LABELS[2]),
    3: ("#ECEFF1", GI_STAR_LABELS[3]),
    4: ("#66BB6A", GI_STAR_LABELS[4]),
    5: ("#1B5E20", GI_STAR_LABELS[5]),
}

SPATIOTEMPORAL_LABELS = {
    1: "Mancha Crônica (Baixo Persistente)",
    2: "Queda / Degradação Progressiva",
    3: "Alta Instabilidade Temporal",
    4: "Estável / Médio",
    5: "Ganho / Recuperação Progressiva",
    6: "Alto Persistente (Núcleo Produtivo)",
}

SPATIOTEMPORAL_PALETTE = {
    1: ("#B71C1C", SPATIOTEMPORAL_LABELS[1]),
    2: ("#F57C00", SPATIOTEMPORAL_LABELS[2]),
    3: ("#FBC02D", SPATIOTEMPORAL_LABELS[3]),
    4: ("#CFD8DC", SPATIOTEMPORAL_LABELS[4]),
    5: ("#29B6F6", SPATIOTEMPORAL_LABELS[5]),
    6: ("#1B5E20", SPATIOTEMPORAL_LABELS[6]),
}

ML_ZONES_PALETTES = {
    2: {1: ("#D32F2F", "Zona 1 (Menor Vigor)"), 2: ("#2E7D32", "Zona 2 (Maior Vigor)")},
    3: {
        1: ("#D32F2F", "Zona 1 (Baixo)"),
        2: ("#FBC02D", "Zona 2 (Médio)"),
        3: ("#2E7D32", "Zona 3 (Alto)"),
    },
    4: {
        1: ("#C62828", "Zona 1 (Muito Baixo)"),
        2: ("#FB8C00", "Zona 2 (Baixo-Médio)"),
        3: ("#8BC34A", "Zona 3 (Médio-Alto)"),
        4: ("#1B5E20", "Zona 4 (Alto)"),
    },
    5: {
        1: ("#B71C1C", "Zona 1 (Muito Baixo)"),
        2: ("#F57C00", "Zona 2 (Baixo)"),
        3: ("#FBC02D", "Zona 3 (Médio)"),
        4: ("#66BB6A", "Zona 4 (Alto)"),
        5: ("#1B5E20", "Zona 5 (Muito Alto)"),
    },
}


def _normal_two_sided_p(z_val):
    z = abs(float(z_val))
    if not math.isfinite(z):
        return 1.0
    return max(0.0, min(1.0, math.erfc(z / math.sqrt(2.0))))


def _gdal_open_safe(path):
    try:
        return gdal.Open(str(path))
    except Exception:
        return None


def _ogr_srs_traditional(wkt_str):
    srs = osr.SpatialReference()
    if wkt_str:
        srs.ImportFromWkt(wkt_str)
    if hasattr(osr, "OAMS_TRADITIONAL_GIS_ORDER"):
        srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return srs


def _compute_gt_pixel_area_m2(geotransform, projection_wkt, width, height):
    if not geotransform or len(geotransform) < 6:
        return 1.0
    gt = geotransform
    px_x = math.hypot(float(gt[1]), float(gt[2]))
    px_y = math.hypot(float(gt[4]), float(gt[5]))
    if px_x <= 0.0 or px_y <= 0.0:
        return 1.0
    if projection_wkt and str(projection_wkt).strip():
        try:
            srs = osr.SpatialReference()
            srs.ImportFromWkt(str(projection_wkt))
            if srs.IsGeographic():
                cols = max(1, int(width))
                rows = max(1, int(height))
                lat_c = float(gt[3]) + 0.5 * rows * float(gt[5]) + 0.5 * cols * float(gt[4])
                lat_rad = math.radians(max(-89.5, min(89.5, lat_c)))
                m_lat = 111132.92 - 559.82 * math.cos(2.0 * lat_rad) + 1.175 * math.cos(4.0 * lat_rad)
                m_lon = 111412.84 * math.cos(lat_rad) - 93.5 * math.cos(3.0 * lat_rad)
                return max(1e-10, (px_x * max(1.0, m_lon)) * (px_y * max(1.0, m_lat)))
        except Exception:
            pass
    return max(1e-10, px_x * px_y)


def _rasterize_geom_mask(ogr_geom, win_gt, buf_w, buf_h, srs):
    mem_drv = gdal.GetDriverByName("MEM")
    mask_ds = mem_drv.Create("", int(buf_w), int(buf_h), 1, gdal.GDT_Byte)
    mask_ds.SetGeoTransform(win_gt)
    if srs is not None:
        mask_ds.SetProjection(srs.ExportToWkt())
    mask_ds.GetRasterBand(1).Fill(0)

    vec_drv = ogr.GetDriverByName("MEM") or ogr.GetDriverByName("Memory")
    vds = vec_drv.CreateDataSource("mem_ml_poly")
    vlyr = vds.CreateLayer("poly", srs, ogr.wkbPolygon)
    ft = ogr.Feature(vlyr.GetLayerDefn())
    ft.SetGeometry(ogr_geom)
    vlyr.CreateFeature(ft)
    gdal.RasterizeLayer(mask_ds, [1], vlyr, burn_values=[1], options=["ALL_TOUCHED=TRUE"])
    mask_arr = mask_ds.GetRasterBand(1).ReadAsArray()
    mask_ds = None
    vds = None
    return mask_arr


def _pairwise_sq_dists(X, C):
    if HAS_SCIPY_SPATIAL and sp_cdist is not None:
        return sp_cdist(X, C, metric="sqeuclidean")
    x_norm = np.sum(X * X, axis=1, keepdims=True)
    c_norm = np.sum(C * C, axis=1, keepdims=True).T
    d2 = x_norm + c_norm - 2.0 * (X @ C.T)
    return np.maximum(0.0, d2)


# ---------------------------------------------------------------------------
# 1. Padronização Robusta & PCA (SVD)
# ---------------------------------------------------------------------------

def robust_standardize(X):
    """Padronização robusta via Mediana e MAD (1.4826 * MAD) com fallback para z-score.

    Aceita vetor 1D (N,) ou matriz 2D (N, D). Retorna (X_std, centers, scales).
    """
    arr = np.asarray(X, dtype=np.float64)
    is_1d = (arr.ndim == 1)
    mat = arr.reshape(-1, 1) if is_1d else arr
    if mat.size == 0:
        empty = np.empty_like(arr, dtype=np.float64)
        return empty, np.zeros(mat.shape[1], dtype=np.float64), np.ones(mat.shape[1], dtype=np.float64)

    n_cols = mat.shape[1]
    centers = np.zeros(n_cols, dtype=np.float64)
    scales = np.ones(n_cols, dtype=np.float64)
    out = np.empty_like(mat, dtype=np.float64)

    for j in range(n_cols):
        col = mat[:, j]
        fin = np.isfinite(col)
        if not np.any(fin):
            out[:, j] = np.nan
            continue
        vals = col[fin]
        med = float(np.median(vals))
        mad = float(np.median(np.abs(vals - med))) * 1.4826
        if mad > 1e-12:
            c_j, s_j = med, mad
        else:
            sd = float(np.std(vals))
            if sd > 1e-12:
                c_j, s_j = float(np.mean(vals)), sd
            else:
                c_j, s_j = med, 1.0
        centers[j] = c_j
        scales[j] = s_j
        out[:, j] = (col - c_j) / s_j

    if is_1d:
        return out.ravel(), centers, scales
    return out, centers, scales


def run_pca_svd(X, n_components=None, standardize=True):
    """PCA exata via decomposição SVD (np.linalg.svd) em NumPy puro."""
    mat = np.asarray(X, dtype=np.float64)
    if mat.ndim == 1:
        mat = mat.reshape(-1, 1)
    n_samples, n_features = mat.shape
    if n_samples < 2 or n_features < 1:
        return None

    valid_rows = np.all(np.isfinite(mat), axis=1)
    clean = mat[valid_rows]
    if clean.shape[0] < 2:
        return None

    if standardize:
        Xw, centers, scales = robust_standardize(clean)
        col_means = np.mean(Xw, axis=0)
        Xc = Xw - col_means
    else:
        centers = np.mean(clean, axis=0)
        scales = np.ones(n_features, dtype=np.float64)
        Xc = clean - centers

    U, S, Vt = np.linalg.svd(Xc, full_matrices=False)
    max_comp = min(clean.shape[0], n_features)
    n_comp = max(1, min(int(n_components), max_comp)) if n_components is not None else max_comp

    # Convenção de sinal determinística (maior peso em módulo positivo por componente)
    for i in range(n_comp):
        idx_max = int(np.argmax(np.abs(Vt[i])))
        if Vt[i, idx_max] < 0.0:
            Vt[i] *= -1.0
            U[:, i] *= -1.0

    eig_vals = (S ** 2) / max(1.0, float(clean.shape[0] - 1))
    tot_var = float(np.sum(eig_vals))
    if tot_var > 1e-15:
        evr = eig_vals / tot_var
    else:
        evr = np.zeros_like(eig_vals)
        if evr.size > 0:
            evr[0] = 1.0

    scores = U[:, :n_comp] * S[:n_comp]
    return {
        "scores": scores,
        "loadings": Vt[:n_comp],
        "explained_variance": eig_vals[:n_comp].tolist(),
        "explained_variance_ratio": evr[:n_comp].tolist(),
        "cumulative_variance_ratio": np.cumsum(evr[:n_comp]).tolist(),
        "n_components": int(n_comp),
        "centers": centers.tolist(),
        "scales": scales.tolist(),
    }


# ---------------------------------------------------------------------------
# 2. K-Means++ e Zonas de Manejo Orientadas a Dados (Auto-k via Silhouette)
# ---------------------------------------------------------------------------

def _kmeans_pp_init(X, k, rng):
    n = X.shape[0]
    centroids = np.empty((k, X.shape[1]), dtype=np.float64)
    first_idx = int(rng.integers(0, n))
    centroids[0] = X[first_idx]
    closest_d2 = _pairwise_sq_dists(X, centroids[0:1]).ravel()

    for c_i in range(1, k):
        tot = float(np.sum(closest_d2))
        if not math.isfinite(tot) or tot <= 1e-18:
            next_idx = int(rng.integers(0, n))
        else:
            probs = closest_d2 / tot
            r = float(rng.random())
            next_idx = int(np.searchsorted(np.cumsum(probs), r))
            next_idx = min(next_idx, n - 1)
        centroids[c_i] = X[next_idx]
        d2_new = _pairwise_sq_dists(X, centroids[c_i:c_i + 1]).ravel()
        closest_d2 = np.minimum(closest_d2, d2_new)
    return centroids


def kmeans_pp_fit(X, k, n_init=10, max_iter=100, tol=1e-4, seed=42):
    """K-Means com inicialização K-Means++ determinística em NumPy/SciPy puro."""
    mat = np.asarray(X, dtype=np.float64)
    if mat.ndim == 1:
        mat = mat.reshape(-1, 1)
    n, d = mat.shape
    k_eff = int(max(1, min(int(k), n)))
    if k_eff == 1 or n == 0:
        c0 = np.mean(mat, axis=0, keepdims=True) if n > 0 else np.zeros((1, d), dtype=np.float64)
        lbl0 = np.zeros(n, dtype=np.int32)
        sse0 = float(np.sum((mat - c0) ** 2)) if n > 0 else 0.0
        return lbl0, c0, sse0

    rng = np.random.default_rng(int(seed))
    best_inertia = float("inf")
    best_labels = np.zeros(n, dtype=np.int32)
    best_centroids = np.zeros((k_eff, d), dtype=np.float64)

    for _ in range(max(1, int(n_init))):
        centroids = _kmeans_pp_init(mat, k_eff, rng)
        labels = np.zeros(n, dtype=np.int32)

        for _it in range(max(1, int(max_iter))):
            d2 = _pairwise_sq_dists(mat, centroids)
            new_labels = np.argmin(d2, axis=1).astype(np.int32)
            new_centroids = np.empty_like(centroids)
            min_d2 = d2[np.arange(n), new_labels]

            for ci in range(k_eff):
                members = (new_labels == ci)
                if np.any(members):
                    new_centroids[ci] = np.mean(mat[members], axis=0)
                else:
                    far_idx = int(np.argmax(min_d2))
                    new_centroids[ci] = mat[far_idx]
                    min_d2[far_idx] = -1.0

            shift = float(np.sqrt(np.max(np.sum((new_centroids - centroids) ** 2, axis=1))))
            centroids = new_centroids
            labels = new_labels
            if shift <= float(tol):
                break

        d2_fin = _pairwise_sq_dists(mat, centroids)
        labels = np.argmin(d2_fin, axis=1).astype(np.int32)
        inertia = float(np.sum(d2_fin[np.arange(n), labels]))
        if inertia < best_inertia:
            best_inertia = inertia
            best_labels = labels
            best_centroids = centroids

    return best_labels, best_centroids, best_inertia


def silhouette_score_sampled(X, labels, max_samples=2000, seed=42):
    """Calcula Silhouette Score médio com amostragem estratificada determinística (<= max_samples)."""
    mat = np.asarray(X, dtype=np.float64)
    if mat.ndim == 1:
        mat = mat.reshape(-1, 1)
    lbls = np.asarray(labels, dtype=np.int32).ravel()
    n = mat.shape[0]
    uniq = np.unique(lbls)
    if n < 3 or uniq.size < 2 or uniq.size >= n:
        return 0.0

    if n > int(max_samples):
        rng = np.random.default_rng(int(seed))
        keep_idx = []
        for u in uniq:
            u_idx = np.flatnonzero(lbls == u)
            take = max(2, int(round(float(max_samples) * (u_idx.size / float(n)))))
            take = min(take, u_idx.size)
            keep_idx.append(rng.choice(u_idx, size=take, replace=False))
        sel = np.concatenate(keep_idx)
        mat = mat[sel]
        lbls = lbls[sel]
        n = mat.shape[0]
        uniq = np.unique(lbls)
        if uniq.size < 2:
            return 0.0

    d2 = _pairwise_sq_dists(mat, mat)
    dist = np.sqrt(np.maximum(0.0, d2))

    sil = np.zeros(n, dtype=np.float64)
    masks = {int(u): (lbls == u) for u in uniq}
    counts = {int(u): int(np.sum(m)) for u, m in masks.items()}

    for u in uniq:
        u_int = int(u)
        m_u = masks[u_int]
        cnt_u = counts[u_int]
        if cnt_u <= 1:
            sil[m_u] = 0.0
            continue
        sub_d = dist[m_u]
        a_vals = np.sum(sub_d[:, m_u], axis=1) / float(cnt_u - 1)
        b_vals = np.full(cnt_u, np.inf, dtype=np.float64)
        for v in uniq:
            v_int = int(v)
            if v_int == u_int:
                continue
            m_v = masks[v_int]
            mean_v = np.mean(sub_d[:, m_v], axis=1)
            b_vals = np.minimum(b_vals, mean_v)
        denom = np.maximum(a_vals, b_vals)
        s_u = np.where(denom > 1e-12, (b_vals - a_vals) / denom, 0.0)
        sil[m_u] = s_u

    val = float(np.mean(sil))
    return val if math.isfinite(val) else 0.0


def _calinski_harabasz_score(X, labels):
    mat = np.asarray(X, dtype=np.float64)
    if mat.ndim == 1:
        mat = mat.reshape(-1, 1)
    lbls = np.asarray(labels, dtype=np.int32).ravel()
    uniq = np.unique(lbls)
    n = mat.shape[0]
    k = int(uniq.size)
    if k < 2 or n <= k:
        return 0.0
    grand = np.mean(mat, axis=0)
    ss_b = 0.0
    ss_w = 0.0
    for u in uniq:
        pts = mat[lbls == u]
        c_u = np.mean(pts, axis=0)
        ss_b += float(pts.shape[0]) * float(np.sum((c_u - grand) ** 2))
        ss_w += float(np.sum((pts - c_u) ** 2))
    if ss_w <= 1e-15:
        return 0.0
    return float((ss_b / (k - 1.0)) / (ss_w / (n - k)))


def _sieve_categorical_2d(class_map, valid_mask, sieve_pixels):
    if int(sieve_pixels) <= 1 or class_map.ndim != 2:
        return class_map
    H, W = class_map.shape
    ds_mem = gdal.GetDriverByName("MEM").Create("", W, H, 1, gdal.GDT_Byte)
    b = ds_mem.GetRasterBand(1)
    b.SetNoDataValue(0)
    b.WriteArray(class_map.astype(np.uint8))
    mds = gdal.GetDriverByName("MEM").Create("", W, H, 1, gdal.GDT_Byte)
    mb = mds.GetRasterBand(1)
    mb.WriteArray(valid_mask.astype(np.uint8))
    gdal.SieveFilter(srcBand=b, maskBand=mb, dstBand=b, threshold=int(sieve_pixels), connectedness=8)
    out = b.ReadAsArray().astype(np.uint8)
    out[~valid_mask] = 0
    mds = None
    ds_mem = None
    return out


def run_kmeans_management_zones(
    values_input,
    valid_mask=None,
    k=0,
    k_range=(2, 3, 4, 5),
    sieve_pixels=0,
    seed=42,
    feature_names=None,
    max_fit_samples=60000,
):
    """Clusterização não supervisionada de Zonas de Manejo (K-Means++ + Silhouette automático).

    Aceita:
      - array 2D (H, W): raster/grade univariado;
      - array 3D (D, H, W) ou lista de arrays 2D: pilha multi-índice (aplica PCA/SVD se D >= 2);
      - array 1D (N,) ou matriz tabular 2D (N, D) com `is_spatial` inferido automaticamente.
    """
    is_spatial = False
    spatial_shape = None

    if isinstance(values_input, (list, tuple)) and len(values_input) > 0 and isinstance(values_input[0], np.ndarray) and values_input[0].ndim == 2:
        stack = np.stack([np.asarray(a, dtype=np.float64) for a in values_input], axis=0)
        is_spatial = True
        spatial_shape = stack.shape[1:]
        d_feat = stack.shape[0]
        raw_mat = stack.reshape(d_feat, -1).T
    else:
        arr = np.asarray(values_input, dtype=np.float64)
        if arr.ndim == 3:
            is_spatial = True
            spatial_shape = arr.shape[1:]
            d_feat = arr.shape[0]
            raw_mat = arr.reshape(d_feat, -1).T
        elif arr.ndim == 2 and (valid_mask is None or np.asarray(valid_mask).shape == arr.shape):
            is_spatial = True
            spatial_shape = arr.shape
            d_feat = 1
            raw_mat = arr.reshape(-1, 1)
        elif arr.ndim == 2:
            is_spatial = False
            d_feat = arr.shape[1]
            raw_mat = arr
        else:
            is_spatial = False
            d_feat = 1
            raw_mat = arr.reshape(-1, 1)

    n_total = raw_mat.shape[0]
    fin_mask = np.all(np.isfinite(raw_mat), axis=1)
    if valid_mask is not None:
        vm_flat = np.asarray(valid_mask, dtype=bool).ravel()
        if vm_flat.size == n_total:
            fin_mask &= vm_flat

    n_valid = int(np.sum(fin_mask))
    if n_valid < 4:
        return None

    X_raw_valid = raw_mat[fin_mask]
    X_std, _, _ = robust_standardize(X_raw_valid)

    pca_info = None
    if d_feat >= 2:
        pca_res = run_pca_svd(X_raw_valid, n_components=min(d_feat, 3), standardize=True)
        if pca_res is not None:
            X_feat = pca_res["scores"]
            pca_info = {
                "feature_names": list(feature_names or [f"F{i + 1}" for i in range(d_feat)]),
                "n_components": pca_res["n_components"],
                "explained_variance_ratio": pca_res["explained_variance_ratio"],
                "cumulative_variance_ratio": pca_res["cumulative_variance_ratio"],
                "loadings": pca_res["loadings"].tolist(),
            }
        else:
            X_feat = X_std
    else:
        X_feat = X_std

    # Para rasters muito grandes, ajusta centróides em amostra determinística e projeta todos os pixels
    rng = np.random.default_rng(int(seed))
    if n_valid > int(max_fit_samples):
        fit_idx = rng.choice(n_valid, size=int(max_fit_samples), replace=False)
        X_fit = X_feat[fit_idx]
    else:
        X_fit = X_feat

    uniq_count = int(np.unique(np.round(X_fit, 6), axis=0).shape[0])
    if uniq_count < 2:
        return None

    silhouette_by_k = {}
    if int(k) >= 2:
        cand_ks = [min(int(k), uniq_count)]
    else:
        cand_ks = [int(kc) for kc in k_range if 2 <= int(kc) <= min(uniq_count, n_valid - 1)]
        if not cand_ks:
            cand_ks = [2]

    best_k = cand_ks[0]
    best_sil = -2.0
    best_centroids = None

    for kc in cand_ks:
        lbl_fit, cent_fit, _ = kmeans_pp_fit(X_fit, kc, n_init=10, max_iter=100, seed=int(seed) + kc)
        sil_c = silhouette_score_sampled(X_fit, lbl_fit, max_samples=2000, seed=int(seed))
        silhouette_by_k[int(kc)] = round(float(sil_c), 4)
        if (len(cand_ks) == 1) or (sil_c > best_sil + 1e-6):
            best_sil = sil_c
            best_k = int(kc)
            best_centroids = cent_fit

    # Projeta todos os pontos válidos nos melhores centróides (em blocos para RAM baixa)
    full_labels = np.empty(n_valid, dtype=np.int32)
    chunk_sz = 100000
    for st in range(0, n_valid, chunk_sz):
        ed = min(n_valid, st + chunk_sz)
        d2_ch = _pairwise_sq_dists(X_feat[st:ed], best_centroids)
        full_labels[st:ed] = np.argmin(d2_ch, axis=1).astype(np.int32)

    # Ordenação agronômica: 1 = menor vigor médio -> k = maior vigor médio
    primary_vals = X_raw_valid[:, 0]
    cluster_order_keys = []
    for ci in range(best_k):
        m_ci = (full_labels == ci)
        mean_ci = float(np.mean(primary_vals[m_ci])) if np.any(m_ci) else -1e18
        cluster_order_keys.append((mean_ci, ci))
    cluster_order_keys.sort(key=lambda it: it[0])
    remap = {old_ci: new_id for new_id, (_, old_ci) in enumerate(cluster_order_keys, start=1)}
    ordered_labels = np.array([remap[int(c)] for c in full_labels], dtype=np.uint8)

    class_map = None
    if is_spatial and spatial_shape is not None:
        cmap = np.zeros(n_total, dtype=np.uint8)
        cmap[fin_mask] = ordered_labels
        class_map = cmap.reshape(spatial_shape)
        if int(sieve_pixels) > 1:
            vm_2d = fin_mask.reshape(spatial_shape)
            class_map = _sieve_categorical_2d(class_map, vm_2d, int(sieve_pixels))
            ordered_labels = class_map.ravel()[fin_mask]

    # Métricas globais de separabilidade e variância explicada (R²)
    grand_m = float(np.mean(primary_vals))
    sst = float(np.sum((primary_vals - grand_m) ** 2))
    sse = 0.0
    palette = ML_ZONES_PALETTES.get(best_k, {
        i: ("#607D8B", f"Zona {i}") for i in range(1, best_k + 1)
    })

    clusters_summary = []
    for cid in range(1, best_k + 1):
        m_c = (ordered_labels == cid)
        vals_c = primary_vals[m_c]
        cnt_c = int(vals_c.size)
        if cnt_c > 0:
            mc = float(np.mean(vals_c))
            sse += float(np.sum((vals_c - mc) ** 2))
            sdc = float(np.std(vals_c, ddof=1)) if cnt_c > 1 else 0.0
            mdnc = float(np.median(vals_c))
            minc = float(np.min(vals_c))
            maxc = float(np.max(vals_c))
        else:
            mc = sdc = mdnc = minc = maxc = 0.0
        col_hex, z_lbl = palette.get(cid, ("#607D8B", f"Zona {cid}"))
        clusters_summary.append({
            "cluster_id": int(cid),
            "label": z_lbl,
            "color": col_hex,
            "n_samples": cnt_c,
            "pct_area": round(cnt_c * 100.0 / float(n_valid), 2),
            "mean": round(mc, 4),
            "median": round(mdnc, 4),
            "sd": round(sdc, 4),
            "min": round(minc, 4),
            "max": round(maxc, 4),
        })

    r2_exp = max(0.0, min(1.0, 1.0 - (sse / sst))) if sst > 1e-15 else 0.0
    ch_score = _calinski_harabasz_score(X_feat if n_valid <= 20000 else X_fit, ordered_labels if n_valid <= 20000 else kmeans_pp_fit(X_fit, best_k, n_init=3, seed=seed)[0])

    return {
        "method": "K-Means++ (Silhouette Auto)" if int(k) == 0 else f"K-Means++ (k={best_k})",
        "k_selected": int(best_k),
        "n_valid": n_valid,
        "n_features": int(d_feat),
        "silhouette": round(float(best_sil), 4),
        "silhouette_by_k": silhouette_by_k,
        "calinski_harabasz": round(float(ch_score), 2),
        "r2_explained": round(float(r2_exp), 4),
        "clusters": clusters_summary,
        "palette": palette,
        "pca": pca_info,
        "class_map": class_map,
        "labels_1d": ordered_labels if not is_spatial else None,
    }


# ---------------------------------------------------------------------------
# 3. Autocorrelação Espacial e Detecção de Manchas (Moran's I, Gi*, LISA)
# ---------------------------------------------------------------------------

def _convolve_2d_zero(arr, kernel):
    arr_f = np.asarray(arr, dtype=np.float64)
    k = np.asarray(kernel, dtype=np.float64)
    if HAS_SCIPY_NDIMAGE and sp_ndimage is not None:
        return sp_ndimage.convolve(arr_f, k, mode="constant", cval=0.0)
    kh, kw = k.shape
    ph, pw = kh // 2, kw // 2
    padded = np.pad(arr_f, ((ph, ph), (pw, pw)), mode="constant", constant_values=0.0)
    H, W = arr_f.shape
    out = np.zeros((H, W), dtype=np.float64)
    for r in range(kh):
        for c in range(kw):
            w_rc = float(k[r, c])
            if w_rc != 0.0:
                out += w_rc * padded[r:r + H, c:c + W]
    return out


def compute_global_moran_i(grid_2d, valid_mask=None):
    """Calcula Índice Global de Moran (I) com vizinhança Queen 8-conectada (padronizada por linha)."""
    arr = np.asarray(grid_2d, dtype=np.float64)
    if arr.ndim != 2 or arr.size < 4:
        return {
            "moran_i": 0.0,
            "expected_i": 0.0,
            "z_score": 0.0,
            "p_value": 1.0,
            "n_valid": 0,
            "pattern_label": "Insuficiente",
        }
    vm = np.isfinite(arr)
    if valid_mask is not None and np.asarray(valid_mask).shape == arr.shape:
        vm &= np.asarray(valid_mask, dtype=bool)
    n = int(np.sum(vm))
    if n < 4:
        return {
            "moran_i": 0.0,
            "expected_i": 0.0,
            "z_score": 0.0,
            "p_value": 1.0,
            "n_valid": n,
            "pattern_label": "Insuficiente",
        }

    vals = arr[vm]
    mean_x = float(np.mean(vals))
    z_arr = np.zeros_like(arr, dtype=np.float64)
    z_arr[vm] = arr[vm] - mean_x
    denom_z2 = float(np.sum(z_arr[vm] ** 2))
    if denom_z2 <= 1e-18:
        return {
            "moran_i": 0.0,
            "expected_i": -1.0 / float(n - 1),
            "z_score": 0.0,
            "p_value": 1.0,
            "n_valid": n,
            "pattern_label": "Uniforme (Variância Nula)",
        }

    k_queen = np.array([[1.0, 1.0, 1.0], [1.0, 0.0, 1.0], [1.0, 1.0, 1.0]], dtype=np.float64)
    vm_f = vm.astype(np.float64)
    n_neigh = _convolve_2d_zero(vm_f, k_queen)
    sum_z_neigh = _convolve_2d_zero(z_arr, k_queen)

    has_nb = vm & (n_neigh > 0.0)
    n_conn = int(np.sum(has_nb))
    if n_conn < 3:
        return {
            "moran_i": 0.0,
            "expected_i": -1.0 / float(n - 1),
            "z_score": 0.0,
            "p_value": 1.0,
            "n_valid": n,
            "pattern_label": "Sem Vizinhança Conectada",
        }

    # Pesos binários simétricos W_ij in {0,1} (permite variância analítica exata S0, S1, S2)
    s0 = float(np.sum(n_neigh[vm]))
    if s0 <= 1e-12:
        return {
            "moran_i": 0.0,
            "expected_i": -1.0 / float(n - 1),
            "z_score": 0.0,
            "p_value": 1.0,
            "n_valid": n,
            "pattern_label": "Sem Vizinhança Conectada",
        }

    num = float(np.sum(z_arr[vm] * sum_z_neigh[vm]))
    moran_i = (float(n) / s0) * (num / denom_z2)
    exp_i = -1.0 / float(n - 1)

    # Variância sob aleatorização (Cliff & Ord, 1981) para matriz simétrica binária:
    # S1 = 2 * S0, S2 = 4 * sum(d_i^2)
    s1 = 2.0 * s0
    s2 = 4.0 * float(np.sum(n_neigh[vm] ** 2))
    m2 = denom_z2 / float(n)
    m4 = float(np.sum(z_arr[vm] ** 4)) / float(n)
    b2 = (m4 / (m2 * m2)) if m2 > 1e-18 else 3.0

    nf = float(n)
    t1 = nf * ((nf * nf - 3.0 * nf + 3.0) * s1 - nf * s2 + 3.0 * s0 * s0)
    t2 = b2 * ((nf * nf - nf) * s1 - 2.0 * nf * s2 + 6.0 * s0 * s0)
    den_v = (nf - 1.0) * (nf - 2.0) * (nf - 3.0) * (s0 * s0)
    if den_v > 1e-18:
        var_i = ((t1 - t2) / den_v) - (exp_i * exp_i)
    else:
        var_i = 0.0
    var_i = max(0.0, var_i)

    z_sc = (moran_i - exp_i) / math.sqrt(var_i) if var_i > 1e-18 else 0.0
    p_val = _normal_two_sided_p(z_sc)

    if p_val < 0.05 and moran_i > 0.25:
        pat = "Agrupado (Manchas Espaciais Coerentes)"
    elif p_val < 0.05 and moran_i > 0.0:
        pat = "Levemente Agrupado"
    elif p_val < 0.05 and moran_i < 0.0:
        pat = "Disperso (Padrão Alternado)"
    else:
        pat = "Aleatório (Ruído Difuso)"

    return {
        "moran_i": round(float(moran_i), 4),
        "expected_i": round(float(exp_i), 4),
        "z_score": round(float(z_sc), 3),
        "p_value": round(float(p_val), 5),
        "n_valid": n,
        "pattern_label": pat,
    }


def compute_getis_ord_gi_star(grid_2d, valid_mask=None, kernel_size=3):
    """Getis-Ord Gi* vetorizado O(H*W) para detecção de manchas coerentes (Coldspots e Hotspots)."""
    arr = np.asarray(grid_2d, dtype=np.float64)
    if arr.ndim != 2 or arr.size < 4:
        return None
    vm = np.isfinite(arr)
    if valid_mask is not None and np.asarray(valid_mask).shape == arr.shape:
        vm &= np.asarray(valid_mask, dtype=bool)
    n = int(np.sum(vm))
    if n < 4:
        return None

    k_sz = max(3, int(kernel_size))
    if k_sz % 2 == 0:
        k_sz += 1
    kernel = np.ones((k_sz, k_sz), dtype=np.float64)

    vals = arr[vm]
    x_bar = float(np.mean(vals))
    s_std = float(np.std(vals, ddof=0))
    z_map = np.full(arr.shape, np.nan, dtype=np.float32)
    class_map = np.zeros(arr.shape, dtype=np.uint8)

    if s_std <= 1e-12:
        z_map[vm] = 0.0
        class_map[vm] = 3
    else:
        x_zero = np.where(vm, arr, 0.0)
        vm_f = vm.astype(np.float64)
        sum_wx = _convolve_2d_zero(x_zero, kernel)
        sum_w = _convolve_2d_zero(vm_f, kernel)
        # Pesos binários w_ij in {0,1} -> sum(w^2) == sum(w)
        inside_rad = (float(n) * sum_w - (sum_w ** 2)) / max(1.0, float(n - 1))
        denom = s_std * np.sqrt(np.maximum(0.0, inside_rad))
        z_full = np.where(vm & (denom > 1e-12), (sum_wx - x_bar * sum_w) / np.where(denom > 1e-12, denom, 1.0), 0.0)
        z_map[vm] = z_full[vm].astype(np.float32)

        class_map[vm] = 3
        class_map[vm & (z_full <= -1.96)] = 2
        class_map[vm & (z_full <= -2.576)] = 1
        class_map[vm & (z_full >= 1.96)] = 4
        class_map[vm & (z_full >= 2.576)] = 5

    nf = float(n)
    p_c99 = float(np.sum(class_map == 1)) * 100.0 / nf
    p_c95 = float(np.sum(class_map == 2)) * 100.0 / nf
    p_neu = float(np.sum(class_map == 3)) * 100.0 / nf
    p_h95 = float(np.sum(class_map == 4)) * 100.0 / nf
    p_h99 = float(np.sum(class_map == 5)) * 100.0 / nf

    return {
        "z_map": z_map,
        "class_map": class_map,
        "kernel_size": k_sz,
        "n_valid": n,
        "pct_coldspot_99": round(p_c99, 2),
        "pct_coldspot_95": round(p_c95, 2),
        "pct_coldspot_total": round(p_c99 + p_c95, 2),
        "pct_neutral": round(p_neu, 2),
        "pct_hotspot_95": round(p_h95, 2),
        "pct_hotspot_99": round(p_h99, 2),
        "pct_hotspot_total": round(p_h95 + p_h99, 2),
        "labels": dict(GI_STAR_LABELS),
        "palette": dict(GI_STAR_PALETTE),
    }


def compute_local_moran_i(grid_2d, valid_mask=None):
    """Local Moran's I (LISA) vetorizado separando manchas coerentes (HH/LL) de outliers pontuais (HL/LH)."""
    arr = np.asarray(grid_2d, dtype=np.float64)
    if arr.ndim != 2 or arr.size < 4:
        return None
    vm = np.isfinite(arr)
    if valid_mask is not None and np.asarray(valid_mask).shape == arr.shape:
        vm &= np.asarray(valid_mask, dtype=bool)
    n = int(np.sum(vm))
    if n < 4:
        return None

    vals = arr[vm]
    mu = float(np.mean(vals))
    sd = float(np.std(vals, ddof=0))
    lisa_map = np.full(arr.shape, np.nan, dtype=np.float32)
    quad_map = np.zeros(arr.shape, dtype=np.uint8)

    if sd <= 1e-12:
        lisa_map[vm] = 0.0
        quad_map[vm] = 5
    else:
        z_arr = np.where(vm, (arr - mu) / sd, 0.0)
        k_queen = np.array([[1.0, 1.0, 1.0], [1.0, 0.0, 1.0], [1.0, 1.0, 1.0]], dtype=np.float64)
        n_nb = _convolve_2d_zero(vm.astype(np.float64), k_queen)
        sum_zn = _convolve_2d_zero(z_arr, k_queen)
        lag_z = np.where(n_nb > 0.0, sum_zn / np.where(n_nb > 0.0, n_nb, 1.0), 0.0)
        lisa_i = z_arr * lag_z

        # Variância aproximada sob aleatorização condicional (Anselin, 1995) para pesos padronizados por linha (sum w_ij^2 = 1/n_nb)
        exp_local = -1.0 / max(1.0, float(n - 1))
        m4_norm = float(np.mean(z_arr[vm] ** 4))
        b2 = m4_norm
        wi2 = np.where(n_nb > 0.0, 1.0 / np.where(n_nb > 0.0, n_nb, 1.0), 0.0)
        nf = float(n)
        var_loc = (
            wi2 * (nf - b2) / max(1.0, nf - 1.0)
            + (1.0 - wi2) * (2.0 * b2 - nf) / max(1.0, (nf - 1.0) * (nf - 2.0))
            - (exp_local ** 2)
        )
        sd_loc = np.sqrt(np.maximum(1e-12, var_loc))
        z_loc = np.where(vm & (n_nb > 0.0), (lisa_i - exp_local) / sd_loc, 0.0)

        lisa_map[vm] = lisa_i[vm].astype(np.float32)
        sig = vm & (n_nb > 0.0) & (np.abs(z_loc) >= 1.96)
        quad_map[vm] = 5  # Não significativo
        quad_map[sig & (z_arr > 0.0) & (lag_z > 0.0)] = 1  # HH
        quad_map[sig & (z_arr < 0.0) & (lag_z < 0.0)] = 2  # LL
        quad_map[sig & (z_arr > 0.0) & (lag_z < 0.0)] = 3  # HL (outlier alto)
        quad_map[sig & (z_arr < 0.0) & (lag_z > 0.0)] = 4  # LH (falha pontual / ruído)

    nf = float(n)
    return {
        "lisa_i_map": lisa_map,
        "quadrant_map": quad_map,
        "n_valid": n,
        "pct_hh": round(float(np.sum(quad_map == 1)) * 100.0 / nf, 2),
        "pct_ll": round(float(np.sum(quad_map == 2)) * 100.0 / nf, 2),
        "pct_hl": round(float(np.sum(quad_map == 3)) * 100.0 / nf, 2),
        "pct_lh": round(float(np.sum(quad_map == 4)) * 100.0 / nf, 2),
        "pct_ns": round(float(np.sum(quad_map == 5)) * 100.0 / nf, 2),
    }


def run_spatial_hotspot_analysis(grid_2d, valid_mask=None, kernel_size=3, include_lisa=True):
    """Combina Global Moran's I, Getis-Ord Gi* e Local Moran's I (LISA) sobre grade 2D."""
    moran = compute_global_moran_i(grid_2d, valid_mask=valid_mask)
    gistar = compute_getis_ord_gi_star(grid_2d, valid_mask=valid_mask, kernel_size=kernel_size)
    lisa = compute_local_moran_i(grid_2d, valid_mask=valid_mask) if include_lisa else None
    if gistar is None:
        return None
    return {
        "moran_i": moran["moran_i"],
        "moran_z": moran["z_score"],
        "moran_p": moran["p_value"],
        "spatial_pattern": moran["pattern_label"],
        "n_valid": gistar["n_valid"],
        "pct_coldspot_99": gistar["pct_coldspot_99"],
        "pct_coldspot_95": gistar["pct_coldspot_95"],
        "pct_coldspot_total": gistar["pct_coldspot_total"],
        "pct_neutral": gistar["pct_neutral"],
        "pct_hotspot_95": gistar["pct_hotspot_95"],
        "pct_hotspot_99": gistar["pct_hotspot_99"],
        "pct_hotspot_total": gistar["pct_hotspot_total"],
        "lisa_summary": (
            {
                "pct_hh": lisa["pct_hh"],
                "pct_ll": lisa["pct_ll"],
                "pct_hl": lisa["pct_hl"],
                "pct_lh": lisa["pct_lh"],
                "pct_ns": lisa["pct_ns"],
            }
            if lisa is not None
            else None
        ),
        "z_map": gistar["z_map"],
        "class_map": gistar["class_map"],
        "lisa_quadrant_map": lisa["quadrant_map"] if lisa is not None else None,
        "palette": dict(GI_STAR_PALETTE),
        "labels": dict(GI_STAR_LABELS),
    }


def strip_ml_arrays_for_json(obj):
    """Remove arrays espaciais pesados (2D/3D) de resultados ML mantendo apenas métricas serializáveis."""
    heavy_keys = {
        "class_map", "z_map", "lisa_i_map", "quadrant_map", "lisa_quadrant_map",
        "z_cube", "z_mean_map", "slope_abs_map", "slope_z_map", "trajectory_map",
        "labels_1d", "cube", "valid_mask", "all_valid_mask", "talhao_masks", "grid_2d",
    }
    if isinstance(obj, dict):
        return {k: strip_ml_arrays_for_json(v) for k, v in obj.items() if k not in heavy_keys}
    if isinstance(obj, list):
        return [strip_ml_arrays_for_json(v) for v in obj]
    return obj


# ---------------------------------------------------------------------------
# 4. Extrator Espacial de 1 Data (para 3A / 03C) e Cubo Multi-Datas (para 3B / 03D)
# ---------------------------------------------------------------------------

def _collect_unit_geoms_from_vlayer(vlayer, id_col="Talhao"):
    """Extrai dicionário {uid: {'wkb': bytes, 'crs_wkt': str}} de QgsVectorLayer ou dict já pronto."""
    if vlayer is None:
        return {}
    if isinstance(vlayer, dict):
        return dict(vlayer)
    out = {}
    try:
        fnames = [f.name() for f in vlayer.fields()]
        crs_wkt = vlayer.crs().toWkt() if vlayer.crs().isValid() else ""
        eff_id = id_col if (id_col and id_col in fnames) else None
        if eff_id is None:
            for cand in ("Talhao", "TALHAO", "Nome", "Codigo", "Plot_ID", "id", "ID", "fid"):
                if cand in fnames:
                    eff_id = cand
                    break
        for r_i, ft in enumerate(vlayer.getFeatures(), 1):
            if not ft.hasGeometry() or ft.geometry().isEmpty():
                continue
            raw_uid = ft[eff_id] if eff_id else None
            uid = (
                str(raw_uid).strip()
                if (raw_uid is not None and str(raw_uid).strip() != "")
                else f"Talhao_{r_i:02d}"
            )
            if uid not in out:
                out[uid] = {"wkb": bytes(ft.geometry().asWkb()), "crs_wkt": crs_wkt}
            else:
                # Une múltiplos polígonos do mesmo talhão
                try:
                    g_old = ogr.CreateGeometryFromWkb(out[uid]["wkb"])
                    g_new = ogr.CreateGeometryFromWkb(bytes(ft.geometry().asWkb()))
                    if g_old is not None and g_new is not None:
                        u_g = g_old.Union(g_new)
                        if u_g is not None and not u_g.IsEmpty():
                            out[uid]["wkb"] = bytes(u_g.ExportToWkb())
                except Exception:
                    pass
    except Exception:
        pass
    return out


def extract_single_date_spatial_grid(vlayer, raster_path, id_col="Talhao", target_cells=36, index_name=""):
    """Extrai malha determinística Gx x Gy de sub-blocos espaciais em 1 data por talhão.

    Retorna valores, grade 2D (gy, gx), centróides (cx, cy) e estatísticas reais de pixels por talhão.
    Permite inferência espacial (Kruskal-Wallis, Mann-Whitney, boxplots reais, Moran's I, Gi*) mesmo com N=1 polígono.
    """
    rpath = str(raster_path or "").strip()
    if not rpath or not os.path.isfile(rpath):
        return {"by_unit": {}, "n_units_extracted": 0, "index_name": str(index_name or ""), "raster_path": rpath}

    unit_geoms = _collect_unit_geoms_from_vlayer(vlayer, id_col=id_col)
    if not unit_geoms:
        return {"by_unit": {}, "n_units_extracted": 0, "index_name": str(index_name or ""), "raster_path": rpath}

    ds = _gdal_open_safe(rpath)
    if ds is None:
        return {"by_unit": {}, "n_units_extracted": 0, "index_name": str(index_name or ""), "raster_path": rpath}

    by_unit = {}
    try:
        gt = ds.GetGeoTransform()
        if not gt:
            return {"by_unit": {}, "n_units_extracted": 0, "index_name": str(index_name or ""), "raster_path": rpath}
        inv_gt = gdal.InvGeoTransform(gt)
        if not inv_gt:
            return {"by_unit": {}, "n_units_extracted": 0, "index_name": str(index_name or ""), "raster_path": rpath}

        ras_w = int(ds.RasterXSize)
        ras_h = int(ds.RasterYSize)
        ras_srs = _ogr_srs_traditional(ds.GetProjection())
        band = ds.GetRasterBand(1)
        nd = band.GetNoDataValue()

        for uid, ginfo in unit_geoms.items():
            og_nat = ogr.CreateGeometryFromWkb(ginfo["wkb"])
            if og_nat is None or og_nat.IsEmpty():
                continue
            xmin, xmax, ymin, ymax = og_nat.GetEnvelope()
            w_env = max(float(xmax - xmin), 1e-9)
            h_env = max(float(ymax - ymin), 1e-9)
            aspect = min(4.0, max(0.25, w_env / h_env))
            gx = int(max(3, min(12, round(math.sqrt(float(target_cells) * aspect)))))
            gy = int(max(3, min(12, round(float(target_cells) / float(gx)))))

            poly_srs = _ogr_srs_traditional(ginfo.get("crs_wkt", "")) if ginfo.get("crs_wkt") else ras_srs
            need_xform = bool(ginfo.get("crs_wkt") and ds.GetProjection() and not poly_srs.IsSame(ras_srs))
            og_work = og_nat.Clone()
            inv_ct = None
            if need_xform:
                try:
                    ct = osr.CoordinateTransformation(poly_srs, ras_srs)
                    og_work.Transform(ct)
                    inv_ct = osr.CoordinateTransformation(ras_srs, poly_srs)
                except Exception:
                    continue

            r_xmin, r_xmax, r_ymin, r_ymax = og_work.GetEnvelope()
            corners_px = [
                gdal.ApplyGeoTransform(inv_gt, cx, cy)
                for cx, cy in ((r_xmin, r_ymin), (r_xmax, r_ymin), (r_xmax, r_ymax), (r_xmin, r_ymax))
            ]
            px_xs = [c[0] for c in corners_px]
            px_ys = [c[1] for c in corners_px]
            xoff = max(0, int(math.floor(min(px_xs))))
            yoff = max(0, int(math.floor(min(px_ys))))
            xend = min(ras_w, int(math.ceil(max(px_xs))))
            yend = min(ras_h, int(math.ceil(max(px_ys))))
            win_w = xend - xoff
            win_h = yend - yoff
            if win_w <= 0 or win_h <= 0:
                continue

            max_dim = 512
            scale_f = max(win_w / float(max_dim), win_h / float(max_dim), 1.0)
            buf_w = max(1, int(round(win_w / scale_f)))
            buf_h = max(1, int(round(win_h / scale_f)))
            raw_arr = band.ReadAsArray(xoff, yoff, win_w, win_h, buf_xsize=buf_w, buf_ysize=buf_h)
            if raw_arr is None:
                continue
            arr = raw_arr.astype(np.float64)
            sx = win_w / float(buf_w)
            sy = win_h / float(buf_h)
            win_gt = (
                gt[0] + xoff * gt[1] + yoff * gt[2],
                gt[1] * sx,
                gt[2] * sy,
                gt[3] + xoff * gt[4] + yoff * gt[5],
                gt[4] * sx,
                gt[5] * sy,
            )

            mask_arr = _rasterize_geom_mask(og_work, win_gt, buf_w, buf_h, ras_srs)
            valid = (mask_arr == 1) & np.isfinite(arr) & (arr > -9000.0)
            if nd is not None and math.isfinite(float(nd)):
                valid &= ~np.isclose(arr, float(nd), rtol=0.0, atol=1e-6)
            if not np.any(valid):
                continue

            rows_v, cols_v = np.nonzero(valid)
            vals_v = arr[rows_v, cols_v]
            rx = win_gt[0] + (cols_v + 0.5) * win_gt[1] + (rows_v + 0.5) * win_gt[2]
            ry = win_gt[3] + (cols_v + 0.5) * win_gt[4] + (rows_v + 0.5) * win_gt[5]

            if inv_ct is not None:
                try:
                    pts_t = inv_ct.TransformPoints(list(zip(rx.tolist(), ry.tolist())))
                    px_arr = np.asarray([p[0] for p in pts_t], dtype=np.float64)
                    py_arr = np.asarray([p[1] for p in pts_t], dtype=np.float64)
                except Exception:
                    continue
            else:
                px_arr, py_arr = rx, ry

            u_idx = np.clip(np.floor(gx * (px_arr - xmin) / w_env).astype(np.int32), 0, gx - 1)
            v_idx = np.clip(np.floor(gy * (py_arr - ymin) / h_env).astype(np.int32), 0, gy - 1)
            c_ids = v_idx * gx + u_idx

            n_cells = gx * gy
            counts = np.bincount(c_ids, minlength=n_cells)
            sums = np.bincount(c_ids, weights=vals_v, minlength=n_cells)

            grid_2d = np.full((gy, gx), np.nan, dtype=np.float64)
            cell_vals = []
            cell_xs = []
            cell_ys = []
            for cid in range(n_cells):
                if counts[cid] > 0:
                    val_c = float(sums[cid] / counts[cid])
                    vi, ui = divmod(cid, gx)
                    # Linha 0 no topo (norte) para orientação cartográfica natural
                    grid_2d[gy - 1 - vi, ui] = val_c
                    cell_vals.append(val_c)
                    cell_xs.append(float(xmin + (ui + 0.5) * (w_env / gx)))
                    cell_ys.append(float(ymin + (vi + 0.5) * (h_env / gy)))

            p10, p25, p50, p75, p90 = [float(x) for x in np.percentile(vals_v, [10, 25, 50, 75, 90])]
            by_unit[str(uid)] = {
                "values": cell_vals,
                "xs": cell_xs,
                "ys": cell_ys,
                "grid_2d": grid_2d,
                "gx": gx,
                "gy": gy,
                "n_cells_valid": len(cell_vals),
                "pixel_stats": {
                    "n_px": int(vals_v.size),
                    "mean": float(np.mean(vals_v)),
                    "median": p50,
                    "sd": float(np.std(vals_v, ddof=1)) if vals_v.size > 1 else 0.0,
                    "p10": p10,
                    "p25": p25,
                    "p75": p75,
                    "p90": p90,
                    "min": float(np.min(vals_v)),
                    "max": float(np.max(vals_v)),
                },
            }
    finally:
        ds = None

    return {
        "by_unit": by_unit,
        "n_units_extracted": len(by_unit),
        "index_name": str(index_name or ""),
        "raster_path": rpath,
    }


def build_multidate_raster_cube(raster_paths, ref_vlayer=None, max_side=1536, id_col="Talhao"):
    """Alinha T >= 2 rasters em cubo espaço-temporal (T, H, W) via gdal.Warp em /vsimem/."""
    valid_paths = [str(p).strip() for p in (raster_paths or []) if p and os.path.isfile(str(p).strip())]
    if len(valid_paths) < 2:
        return None

    ds_ref = _gdal_open_safe(valid_paths[-1])
    if ds_ref is None:
        return None

    vmem_paths = []
    try:
        proj_wkt = ds_ref.GetProjection() or ""
        gt_r = ds_ref.GetGeoTransform()
        if not gt_r:
            return None

        r_x0 = gt_r[0]
        r_y1 = gt_r[3]
        r_x1 = gt_r[0] + ds_ref.RasterXSize * gt_r[1]
        r_y0 = gt_r[3] + ds_ref.RasterYSize * gt_r[5]
        t_xmin, t_xmax = min(r_x0, r_x1), max(r_x0, r_x1)
        t_ymin, t_ymax = min(r_y0, r_y1), max(r_y0, r_y1)
        ras_srs = _ogr_srs_traditional(proj_wkt) if proj_wkt else None

        unit_geoms_raw = _collect_unit_geoms_from_vlayer(ref_vlayer, id_col=id_col) if ref_vlayer is not None else {}
        unit_geoms_ras = {}
        poly_union = None
        if unit_geoms_raw:
            for uid, ginfo in unit_geoms_raw.items():
                og = ogr.CreateGeometryFromWkb(ginfo["wkb"])
                if og is None or og.IsEmpty():
                    continue
                p_srs = _ogr_srs_traditional(ginfo.get("crs_wkt", "")) if ginfo.get("crs_wkt") else ras_srs
                if p_srs is not None and ras_srs is not None and not p_srs.IsSame(ras_srs):
                    try:
                        ct = osr.CoordinateTransformation(p_srs, ras_srs)
                        og.Transform(ct)
                    except Exception:
                        continue
                unit_geoms_ras[uid] = og
                poly_union = og.Clone() if poly_union is None else poly_union.Union(og)

            if poly_union is not None and not poly_union.IsEmpty():
                ex0, ex1, ey0, ey1 = poly_union.GetEnvelope()
                mx = max((ex1 - ex0) * 0.04, abs(gt_r[1]) * 2.0)
                my = max((ey1 - ey0) * 0.04, abs(gt_r[5]) * 2.0)
                cx0, cx1 = max(t_xmin, ex0 - mx), min(t_xmax, ex1 + mx)
                cy0, cy1 = max(t_ymin, ey0 - my), min(t_ymax, ey1 + my)
                if cx1 > cx0 and cy1 > cy0:
                    t_xmin, t_ymin, t_xmax, t_ymax = cx0, cy0, cx1, cy1

        px_x = abs(gt_r[1])
        px_y = abs(gt_r[5])
        est_w = max(1, int(round((t_xmax - t_xmin) / max(px_x, 1e-9))))
        est_h = max(1, int(round((t_ymax - t_ymin) / max(px_y, 1e-9))))
        lim_side = max(32, int(max_side))
        if max(est_w, est_h) > lim_side:
            sc = max(est_w, est_h) / float(lim_side)
            est_w = max(1, int(round(est_w / sc)))
            est_h = max(1, int(round(est_h / sc)))

        warp_opts = {
            "format": "GTiff",
            "outputBounds": (t_xmin, t_ymin, t_xmax, t_ymax),
            "width": est_w,
            "height": est_h,
            "outputType": gdal.GDT_Float32,
            "resampleAlg": gdal.GRA_Bilinear,
            "dstNodata": -9999.0,
        }
        if proj_wkt:
            warp_opts["dstSRS"] = proj_wkt

        slices = []
        out_gt = None
        for idx_p, rp in enumerate(valid_paths):
            vp = f"/vsimem/gemap_cube_{os.getpid()}_{id(valid_paths)}_{idx_p}.tif"
            vmem_paths.append(vp)
            ds_in = _gdal_open_safe(rp)
            if ds_in is None:
                continue
            w_ds = gdal.Warp(vp, ds_in, **warp_opts)
            ds_in = None
            if w_ds is None:
                continue
            if out_gt is None:
                out_gt = w_ds.GetGeoTransform()
            arr_t = w_ds.GetRasterBand(1).ReadAsArray().astype(np.float32)
            w_ds = None
            bad = (~np.isfinite(arr_t)) | (arr_t <= -9000.0)
            arr_t = np.where(bad, np.nan, arr_t).astype(np.float32)
            slices.append(arr_t)

        if len(slices) < 2 or out_gt is None:
            return None

        cube = np.stack(slices, axis=0)
        T, H, W = cube.shape
        finite_cnt = np.sum(np.isfinite(cube), axis=0)
        valid_mask = finite_cnt >= 2
        all_valid_mask = finite_cnt == T

        talhao_masks = {}
        if unit_geoms_ras:
            union_m = np.zeros((H, W), dtype=bool)
            for uid, og in unit_geoms_ras.items():
                pm = _rasterize_geom_mask(og, out_gt, W, H, ras_srs) == 1
                if np.any(pm):
                    talhao_masks[str(uid)] = pm
                    union_m |= pm
            if np.any(union_m):
                valid_mask &= union_m
                all_valid_mask &= union_m

        if not np.any(valid_mask):
            return None

        px_area_m2 = _compute_gt_pixel_area_m2(out_gt, proj_wkt, W, H)
        return {
            "cube": cube,
            "valid_mask": valid_mask,
            "all_valid_mask": all_valid_mask,
            "geotransform": out_gt,
            "projection": proj_wkt,
            "width": W,
            "height": H,
            "n_dates": T,
            "talhao_masks": talhao_masks,
            "pixel_area_m2": float(px_area_m2),
        }
    finally:
        ds_ref = None
        for vp in vmem_paths:
            try:
                gdal.Unlink(vp)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# 5. Classificação de Manchas Persistentes & Agrupamento de Trajetórias
# ---------------------------------------------------------------------------

def classify_spatiotemporal_patterns(
    cube,
    dates_ordinal=None,
    talhao_mask_dict=None,
    pixel_area_m2=1.0,
    z_thresh=0.75,
    instab_thresh=0.85,
    delta_thresh=0.75,
):
    """Classifica cada pixel/célula em 6 padrões espaço-temporais via padronização relativa por data.

    Classes (0 = NoData):
      1: Mancha Crônica (Baixo Persistente)
      2: Queda / Degradação Progressiva
      3: Alta Instabilidade Temporal (T >= 3)
      4: Estável / Médio
      5: Ganho / Recuperação Progressiva
      6: Alto Persistente (Núcleo Produtivo)
    """
    arr = np.asarray(cube, dtype=np.float64)
    if arr.ndim != 3 or arr.shape[0] < 2:
        return None
    T, H, W = arr.shape

    if dates_ordinal is not None and len(dates_ordinal) == T and all(d is not None and math.isfinite(float(d)) for d in dates_ordinal):
        t_vec = np.asarray([float(d) - float(dates_ordinal[0]) for d in dates_ordinal], dtype=np.float64)
        if float(t_vec[-1] - t_vec[0]) <= 1e-9:
            t_vec = np.arange(T, dtype=np.float64)
    else:
        t_vec = np.arange(T, dtype=np.float64)
    total_span = max(float(t_vec[-1] - t_vec[0]), 1.0)

    # Máscara de domínio espacial (união dos talhões quando informada)
    domain_mask = np.ones((H, W), dtype=bool)
    if isinstance(talhao_mask_dict, dict) and talhao_mask_dict:
        u_m = np.zeros((H, W), dtype=bool)
        for m in talhao_mask_dict.values():
            if m is not None and np.asarray(m).shape == (H, W):
                u_m |= np.asarray(m, dtype=bool)
        if np.any(u_m):
            domain_mask = u_m

    finite_t = np.isfinite(arr) & domain_mask[None, :, :]
    n_obs = np.sum(finite_t, axis=0)
    valid_mask = n_obs >= 2
    if not np.any(valid_mask):
        return None

    # 1. Padronização relativa por data (remove efeito fenológico global, preserva posição relativa no talhão)
    z_cube = np.full((T, H, W), np.nan, dtype=np.float32)
    for ti in range(T):
        sl = arr[ti]
        m_t = finite_t[ti] & valid_mask
        if not np.any(m_t):
            continue
        vals_t = sl[m_t]
        med_t = float(np.median(vals_t))
        mad_t = float(np.median(np.abs(vals_t - med_t))) * 1.4826
        if mad_t > 1e-12:
            c_t, s_t = med_t, mad_t
        else:
            sd_t = float(np.std(vals_t))
            c_t, s_t = (float(np.mean(vals_t)), sd_t) if sd_t > 1e-12 else (med_t, 1.0)
        z_t = (sl - c_t) / s_t
        z_cube[ti, m_t] = z_t[m_t].astype(np.float32)

    # 2. Métricas temporais vetorizadas por pixel
    z_f64 = z_cube.astype(np.float64)
    z_fin = np.isfinite(z_f64)
    z_cnt = np.maximum(1.0, np.sum(z_fin, axis=0).astype(np.float64))
    z_sum = np.sum(np.where(z_fin, z_f64, 0.0), axis=0)
    z_mean = np.where(valid_mask, z_sum / z_cnt, np.nan)
    z_diff_sq = np.sum(np.where(z_fin, (z_f64 - z_mean[None, :, :]) ** 2, 0.0), axis=0)
    z_std = np.where(valid_mask & (z_cnt > 1.0), np.sqrt(z_diff_sq / np.maximum(1.0, z_cnt - 1.0)), 0.0)

    f_low = np.where(valid_mask, np.sum(z_fin & (z_f64 <= -float(z_thresh)), axis=0) / z_cnt, 0.0)
    f_high = np.where(valid_mask, np.sum(z_fin & (z_f64 >= float(z_thresh)), axis=0) / z_cnt, 0.0)

    # Regressão linear OLS vetorizada (suporta datas faltantes pontuais por pixel)
    t_bcast = t_vec[:, None, None]
    t_valid_sum = np.sum(np.where(z_fin, t_bcast, 0.0), axis=0)
    t_mean_px = t_valid_sum / z_cnt
    dt_px = np.where(z_fin, t_bcast - t_mean_px[None, :, :], 0.0)
    ss_t = np.sum(dt_px ** 2, axis=0)

    # Slope do z-score relativo (por dia) e ΔZ projetado no período
    dz_px = np.where(z_fin, z_f64 - z_mean[None, :, :], 0.0)
    slope_z = np.where(valid_mask & (ss_t > 1e-12), np.sum(dt_px * dz_px, axis=0) / np.where(ss_t > 1e-12, ss_t, 1.0), 0.0)
    delta_z_trend = slope_z * total_span

    # Slope absoluto do índice (unidades/dia)
    raw_sum = np.sum(np.where(z_fin, arr, 0.0), axis=0)
    raw_mean = raw_sum / z_cnt
    dr_px = np.where(z_fin, arr - raw_mean[None, :, :], 0.0)
    slope_abs = np.where(valid_mask & (ss_t > 1e-12), np.sum(dt_px * dr_px, axis=0) / np.where(ss_t > 1e-12, ss_t, 1.0), np.nan)

    # 3. Classificação em 6 classes agronômicas
    class_map = np.zeros((H, W), dtype=np.uint8)
    class_map[valid_mask] = 4  # Estável / Médio

    # Tendências progressivas
    class_map[valid_mask & (delta_z_trend <= -float(delta_thresh))] = 2  # Queda / Degradação
    class_map[valid_mask & (delta_z_trend >= float(delta_thresh))] = 5   # Ganho / Recuperação

    # Alta instabilidade temporal (requer T >= 3 datas)
    if T >= 3:
        instab_m = valid_mask & (z_std >= float(instab_thresh)) & (np.abs(delta_z_trend) < float(delta_thresh))
        class_map[instab_m] = 3

    # Persistências crônicas (prioridade máxima quando realmente recorrente)
    chronic_low = valid_mask & (
        (f_low >= 0.75)
        | ((T >= 3) & (f_low >= 0.66) & (z_mean <= -float(z_thresh)) & (delta_z_trend < float(delta_thresh) * 0.5))
    )
    chronic_high = valid_mask & (
        (f_high >= 0.75)
        | ((T >= 3) & (f_high >= 0.66) & (z_mean >= float(z_thresh)) & (delta_z_trend > -float(delta_thresh) * 0.5))
    )
    class_map[chronic_low] = 1
    class_map[chronic_high] = 6

    ha_per_px = float(pixel_area_m2) / 10000.0
    n_valid = int(np.sum(valid_mask))
    nf = float(n_valid)

    def _summarize_mask(msk):
        nv = int(np.sum(msk))
        if nv == 0:
            return None
        nf_m = float(nv)
        c_pcts = {cid: round(float(np.sum(class_map[msk] == cid)) * 100.0 / nf_m, 2) for cid in range(1, 7)}
        c_ha = {cid: round(float(np.sum(class_map[msk] == cid)) * ha_per_px, 4) for cid in range(1, 7)}
        sl_vals = slope_abs[msk]
        sl_vals = sl_vals[np.isfinite(sl_vals)]
        zm_vals = z_mean[msk]
        zm_vals = zm_vals[np.isfinite(zm_vals)]
        return {
            "n_pixels": nv,
            "total_area_ha": round(nv * ha_per_px, 4),
            "pct_cronica": c_pcts[1],
            "pct_queda": c_pcts[2],
            "pct_instavel": c_pcts[3],
            "pct_estavel": c_pcts[4],
            "pct_ganho": c_pcts[5],
            "pct_alto_persistente": c_pcts[6],
            "area_cronica_ha": c_ha[1],
            "area_queda_ha": c_ha[2],
            "area_alto_persistente_ha": c_ha[6],
            "pct_by_class": c_pcts,
            "area_ha_by_class": c_ha,
            "mean_z": round(float(np.mean(zm_vals)), 4) if zm_vals.size > 0 else 0.0,
            "mean_slope_day": round(float(np.mean(sl_vals)), 6) if sl_vals.size > 0 else 0.0,
        }

    global_summary = _summarize_mask(valid_mask) or {}
    by_unit = {}
    if isinstance(talhao_mask_dict, dict):
        for uid, u_m in talhao_mask_dict.items():
            if u_m is None or np.asarray(u_m).shape != (H, W):
                continue
            comb = valid_mask & np.asarray(u_m, dtype=bool)
            s_u = _summarize_mask(comb)
            if s_u is not None:
                by_unit[str(uid)] = s_u

    return {
        "n_dates": int(T),
        "n_valid_pixels": n_valid,
        "total_span_days": float(total_span),
        "pixel_area_m2": float(pixel_area_m2),
        "class_labels": dict(SPATIOTEMPORAL_LABELS),
        "class_palette": dict(SPATIOTEMPORAL_PALETTE),
        "global_summary": global_summary,
        "by_unit": by_unit,
        "class_map": class_map,
        "z_cube": z_cube,
        "z_mean_map": z_mean.astype(np.float32),
        "slope_abs_map": slope_abs.astype(np.float32),
        "slope_z_map": slope_z.astype(np.float32),
    }


def cluster_temporal_trajectories(z_cube, valid_mask, k=0, k_range=(2, 3, 4), seed=42, max_fit_samples=40000):
    """Agrupa trajetórias temporais [Z_1, ..., Z_T] (requer T >= 3 datas) via K-Means++."""
    arr = np.asarray(z_cube, dtype=np.float64)
    if arr.ndim != 3 or arr.shape[0] < 3:
        return None
    T, H, W = arr.shape
    vm = np.all(np.isfinite(arr), axis=0)
    if valid_mask is not None and np.asarray(valid_mask).shape == (H, W):
        vm &= np.asarray(valid_mask, dtype=bool)
    n_valid = int(np.sum(vm))
    if n_valid < 8:
        return None

    X = arr[:, vm].T  # (n_valid, T)
    rng = np.random.default_rng(int(seed))
    X_fit = X[rng.choice(n_valid, size=int(max_fit_samples), replace=False)] if n_valid > int(max_fit_samples) else X

    uniq_cnt = int(np.unique(np.round(X_fit, 5), axis=0).shape[0])
    if uniq_cnt < 2:
        return None

    if int(k) >= 2:
        cand_ks = [min(int(k), uniq_cnt)]
    else:
        cand_ks = [int(kc) for kc in k_range if 2 <= int(kc) <= min(uniq_cnt, n_valid - 1)]
        if not cand_ks:
            cand_ks = [2]

    best_k = cand_ks[0]
    best_sil = -2.0
    best_cent = None
    sil_by_k = {}
    for kc in cand_ks:
        lf, cf, _ = kmeans_pp_fit(X_fit, kc, n_init=8, max_iter=80, seed=int(seed) + kc)
        sc = silhouette_score_sampled(X_fit, lf, max_samples=2000, seed=int(seed))
        sil_by_k[int(kc)] = round(float(sc), 4)
        if len(cand_ks) == 1 or sc > best_sil + 1e-6:
            best_sil = sc
            best_k = int(kc)
            best_cent = cf

    d2 = _pairwise_sq_dists(X, best_cent)
    raw_lbl = np.argmin(d2, axis=1).astype(np.int32)

    # Ordena trajetórias pelo nível médio temporal crescente
    order = sorted(range(best_k), key=lambda ci: float(np.mean(best_cent[ci])))
    remap = {old_i: new_id for new_id, old_i in enumerate(order, start=1)}
    ord_lbl = np.array([remap[int(c)] for c in raw_lbl], dtype=np.uint8)

    traj_map = np.zeros((H, W), dtype=np.uint8)
    traj_map[vm] = ord_lbl

    t_norm = np.linspace(0.0, 1.0, T)
    t_c = t_norm - np.mean(t_norm)
    t_ss = max(1e-12, float(np.sum(t_c ** 2)))

    profiles = []
    for cid in range(1, best_k + 1):
        sub = X[ord_lbl == cid]
        cnt = int(sub.shape[0])
        if cnt == 0:
            continue
        m_curve = np.mean(sub, axis=0)
        sd_curve = np.std(sub, axis=0, ddof=1) if cnt > 1 else np.zeros(T, dtype=np.float64)
        slp = float(np.sum(t_c * (m_curve - np.mean(m_curve))) / t_ss)
        lvl = float(np.mean(m_curve))
        if slp <= -0.6:
            tag = "Queda"
        elif slp >= 0.6:
            tag = "Recuperação"
        elif lvl <= -0.5:
            tag = "Baixo Persistente"
        elif lvl >= 0.5:
            tag = "Alto Persistente"
        else:
            tag = "Intermediário"
        profiles.append({
            "cluster_id": int(cid),
            "label": f"Trajetória {cid} ({tag})",
            "n_pixels": cnt,
            "pct_area": round(cnt * 100.0 / float(n_valid), 2),
            "mean_level_z": round(lvl, 3),
            "slope_z_norm": round(slp, 3),
            "mean_curve": [round(float(v), 4) for v in m_curve],
            "sd_curve": [round(float(v), 4) for v in sd_curve],
        })

    return {
        "k_selected": int(best_k),
        "n_dates": int(T),
        "n_valid_pixels": n_valid,
        "silhouette": round(float(best_sil), 4),
        "silhouette_by_k": sil_by_k,
        "profiles": profiles,
        "trajectory_map": traj_map,
    }


# ---------------------------------------------------------------------------
# 6. Exportação Geoespacial (GeoTIFF Categórico + .qml + Poligonização GPKG)
# ---------------------------------------------------------------------------

def _write_paletted_qml(qml_path, palette_spec):
    """Escreve estilo QGIS paletted (.qml) compatível com QGIS 3.34 LTR e 4.x sem precisar de GUI."""
    entries = []
    for cls_val in sorted(palette_spec.keys()):
        val_i = int(cls_val)
        spec_item = palette_spec[cls_val]
        if isinstance(spec_item, (list, tuple)) and len(spec_item) >= 2:
            hex_c, lbl = str(spec_item[0]), str(spec_item[1])
        else:
            hex_c, lbl = "#607D8B", f"Classe {val_i}"
        lbl_esc = _xml_escape.escape(lbl, {'"': "&quot;"})
        entries.append(f'        <paletteEntry value="{val_i}" color="{hex_c}" alpha="255" label="{lbl_esc}"/>')

    xml_txt = (
        '<!DOCTYPE qgis PUBLIC \'http://mrcc.com/qgis.dtd\' \'SYSTEM\'>\n'
        '<qgis version="3.34.0" styleCategories="Symbology">\n'
        '  <pipe>\n'
        '    <rasterrenderer type="paletted" band="1" opacity="1" alphaBand="-1" nodataColor="">\n'
        '      <rasterTransparency/>\n'
        '      <colorPalette>\n'
        + "\n".join(entries)
        + '\n      </colorPalette>\n'
        '    </rasterrenderer>\n'
        '  </pipe>\n'
        '</qgis>\n'
    )
    if os.path.dirname(qml_path):
        os.makedirs(os.path.dirname(qml_path), exist_ok=True)
    with open(qml_path, "w", encoding="utf-8") as fh:
        fh.write(xml_txt)
    return qml_path


def save_categorical_pattern_geotiff(path, class_arr, geotransform, projection, palette_spec):
    """Salva GeoTIFF categórico Byte (nodata=0) + estilo .qml paletted."""
    arr = np.asarray(class_arr, dtype=np.uint8)
    if arr.ndim != 2:
        raise ValueError("class_arr deve ser matriz 2D.")
    H, W = arr.shape
    ds = create_optimized_geotiff(
        path,
        W,
        H,
        bands=1,
        gdal_dtype=gdal.GDT_Byte,
        ref_ds=None,
        nodata=0,
    )
    if geotransform:
        ds.SetGeoTransform(tuple(geotransform))
    if projection:
        ds.SetProjection(str(projection))
    band = ds.GetRasterBand(1)
    band.WriteArray(arr)
    band.FlushCache()
    ds = None
    build_overviews_if_large(path, min_dim=2048, resampling="NEAREST")

    qml_path = os.path.splitext(str(path))[0] + ".qml"
    if palette_spec:
        _write_paletted_qml(qml_path, palette_spec)
    return str(path), (qml_path if os.path.isfile(qml_path) else "")


def polygonize_pattern_zones(
    class_arr,
    geotransform,
    projection,
    out_gpkg,
    layer_name,
    class_labels,
    min_area_m2=25.0,
    talhao_vlayer=None,
    keep_classes=None,
    append_to_gpkg=True,
    z_mean_map=None,
    slope_map=None,
    id_col="Talhao",
):
    """Poligoniza classes de manchas/zonas em camada GeoPackage filtrando por área mínima (m²)."""
    arr = np.asarray(class_arr, dtype=np.uint8)
    if arr.ndim != 2 or not np.any(arr > 0):
        return {"gpkg_path": "", "layer_name": str(layer_name), "n_polygons": 0, "total_area_ha": 0.0}

    H, W = arr.shape
    work_arr = arr.copy()
    if keep_classes is not None:
        keep_set = {int(c) for c in keep_classes}
        mask_keep = np.isin(work_arr, list(keep_set))
        work_arr[~mask_keep] = 0
    if not np.any(work_arr > 0):
        return {"gpkg_path": "", "layer_name": str(layer_name), "n_polygons": 0, "total_area_ha": 0.0}

    mem_ds = gdal.GetDriverByName("MEM").Create("", W, H, 1, gdal.GDT_Byte)
    if geotransform:
        mem_ds.SetGeoTransform(tuple(geotransform))
    if projection:
        mem_ds.SetProjection(str(projection))
    tb = mem_ds.GetRasterBand(1)
    tb.SetNoDataValue(0)
    tb.WriteArray(work_arr)

    srs = _ogr_srs_traditional(projection) if projection else None
    is_geo = bool(srs is not None and srs.IsGeographic())
    px_area_m2 = _compute_gt_pixel_area_m2(geotransform, projection, W, H)
    px_deg2 = abs(float(geotransform[1]) * float(geotransform[5])) if geotransform else 1.0
    area_scale_m2 = (px_area_m2 / max(px_deg2, 1e-18)) if is_geo else 1.0

    # Poligoniza em memória primeiro para filtrar por min_area_m2 e enriquecer atributos
    tmp_vds = (ogr.GetDriverByName("MEM") or ogr.GetDriverByName("Memory")).CreateDataSource("ml_poly_tmp")
    tmp_lyr = tmp_vds.CreateLayer("raw_poly", srs, ogr.wkbPolygon)
    tmp_lyr.CreateField(ogr.FieldDefn("Classe_ID", ogr.OFTInteger))
    gdal.Polygonize(tb, tb, tmp_lyr, 0, [], None)
    mem_ds = None

    # Prepara geometrias de talhões no CRS do raster para rotulagem espacial
    talhao_geoms = []
    if talhao_vlayer is not None:
        raw_t = _collect_unit_geoms_from_vlayer(talhao_vlayer, id_col=id_col)
        for uid, ginfo in raw_t.items():
            og = ogr.CreateGeometryFromWkb(ginfo["wkb"])
            if og is None or og.IsEmpty():
                continue
            p_srs = _ogr_srs_traditional(ginfo.get("crs_wkt", "")) if ginfo.get("crs_wkt") else srs
            if p_srs is not None and srs is not None and not p_srs.IsSame(srs):
                try:
                    ct = osr.CoordinateTransformation(p_srs, srs)
                    og.Transform(ct)
                except Exception:
                    continue
            talhao_geoms.append((str(uid), og))

    inv_gt = gdal.InvGeoTransform(tuple(geotransform)) if geotransform else None
    kept_feats = []
    for ft in tmp_lyr:
        cid = int(ft.GetField("Classe_ID") or 0)
        if cid <= 0:
            continue
        geom = ft.GetGeometryRef()
        if geom is None or geom.IsEmpty():
            continue
        area_m2 = float(geom.GetArea()) * area_scale_m2
        if area_m2 < float(min_area_m2):
            continue

        # Identifica talhão do centróide
        t_lbl = ""
        pt = geom.PointOnSurface()
        if pt is not None and talhao_geoms:
            for uid, tg in talhao_geoms:
                try:
                    if tg.Contains(pt) or tg.Intersects(pt):
                        t_lbl = uid
                        break
                except Exception:
                    continue

        # Amostra Z_Medio e Slope_Dia no ponto interior
        z_val = None
        s_val = None
        if pt is not None and inv_gt is not None:
            px_c, px_r = gdal.ApplyGeoTransform(inv_gt, float(pt.GetX()), float(pt.GetY()))
            ci_px = int(max(0, min(W - 1, math.floor(px_c))))
            ri_px = int(max(0, min(H - 1, math.floor(px_r))))
            if z_mean_map is not None and np.asarray(z_mean_map).shape == (H, W):
                zv = float(z_mean_map[ri_px, ci_px])
                if math.isfinite(zv):
                    z_val = round(zv, 4)
            if slope_map is not None and np.asarray(slope_map).shape == (H, W):
                sv = float(slope_map[ri_px, ci_px])
                if math.isfinite(sv):
                    s_val = round(sv, 6)

        kept_feats.append((geom.Clone(), cid, str((class_labels or {}).get(cid, f"Classe {cid}")), round(area_m2, 2), round(area_m2 / 10000.0, 4), t_lbl, z_val, s_val))

    tmp_vds = None
    if not kept_feats:
        return {"gpkg_path": "", "layer_name": str(layer_name), "n_polygons": 0, "total_area_ha": 0.0}

    if os.path.dirname(out_gpkg):
        os.makedirs(os.path.dirname(out_gpkg), exist_ok=True)
    drv = ogr.GetDriverByName("GPKG")
    if append_to_gpkg and os.path.exists(out_gpkg):
        ds_out = drv.Open(out_gpkg, 1)
        if ds_out is None:
            ds_out = drv.CreateDataSource(out_gpkg)
    else:
        if os.path.exists(out_gpkg):
            try:
                drv.DeleteDataSource(out_gpkg)
            except Exception:
                try:
                    os.remove(out_gpkg)
                except Exception:
                    pass
        ds_out = drv.CreateDataSource(out_gpkg)

    out_lyr = ds_out.CreateLayer(str(layer_name or "manchas_padroes"), srs, ogr.wkbPolygon, ["OVERWRITE=YES"])
    out_lyr.CreateField(ogr.FieldDefn("Mancha_ID", ogr.OFTInteger))
    out_lyr.CreateField(ogr.FieldDefn("Classe_ID", ogr.OFTInteger))
    out_lyr.CreateField(ogr.FieldDefn("Classe", ogr.OFTString))
    out_lyr.CreateField(ogr.FieldDefn("Talhao", ogr.OFTString))
    out_lyr.CreateField(ogr.FieldDefn("Area_m2", ogr.OFTReal))
    out_lyr.CreateField(ogr.FieldDefn("Area_ha", ogr.OFTReal))
    out_lyr.CreateField(ogr.FieldDefn("Z_Medio", ogr.OFTReal))
    out_lyr.CreateField(ogr.FieldDefn("Slope_Dia", ogr.OFTReal))

    defn = out_lyr.GetLayerDefn()
    tot_ha = 0.0
    for mid, (gm, cid, clbl, am2, aha, tlbl, zv, sv) in enumerate(kept_feats, 1):
        of = ogr.Feature(defn)
        of.SetGeometry(gm)
        of.SetField("Mancha_ID", mid)
        of.SetField("Classe_ID", cid)
        of.SetField("Classe", clbl)
        of.SetField("Talhao", tlbl)
        of.SetField("Area_m2", am2)
        of.SetField("Area_ha", aha)
        if zv is not None:
            of.SetField("Z_Medio", zv)
        if sv is not None:
            of.SetField("Slope_Dia", sv)
        out_lyr.CreateFeature(of)
        tot_ha += aha

    ds_out = None
    return {
        "gpkg_path": str(out_gpkg),
        "layer_name": str(layer_name),
        "n_polygons": len(kept_feats),
        "total_area_ha": round(tot_ha, 4),
    }
