# -*- coding: utf-8 -*-
import math
import numpy as np
from osgeo import gdal
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QDoubleSpinBox, QFrame
)
from qgis.PyQt.QtGui import QPainter, QColor, QPen, QBrush
from ..core.band_stacker import (
    build_aligned_multiband_vrt,
    compute_roi_bounds_in_raster_crs,
    discover_bands_in_source,
)
from ..core.qt_compat import (
    cleanup_temp_workspace,
    make_temp_workspace,
    mouse_event_pos,
)
from ..core.raster_ops import (
    calc_idx,
    convert_thermal_array_to_celsius,
    infer_metric_name_from_layer,
    normalize_raw_bands,
    otsu_thr,
    resolve_agronomic_profile_defaults,
    resolve_sensor_band_mapping,
)
from ..core.version import PLUGIN_TITLE


class HistogramThresholdWidget(QFrame):
    """Widget interativo para visualizar o histograma do índice/raster e os cortes Baixo / Médio / Alto."""

    def __init__(self, values, low_thr, high_thr, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(185)
        self.values = values if (values is not None and values.size > 0) else np.linspace(-0.2, 0.8, 200)
        self.vmin = float(np.nanmin(self.values))
        self.vmax = float(np.nanmax(self.values))
        if abs(self.vmax - self.vmin) < 1e-6:
            self.vmax = self.vmin + 1.0
        self.counts, self.edges = np.histogram(self.values, bins=64, range=(self.vmin, self.vmax))
        self.low_thr = float(low_thr)
        self.high_thr = float(high_thr)
        self._dragging = None
        self.on_thresholds_changed = None

    def set_thresholds(self, lo, hi):
        self.low_thr = max(self.vmin, min(float(lo), float(hi)))
        self.high_thr = min(self.vmax, max(float(lo), float(hi)))
        self.update()

    def _val_to_x(self, val, w):
        frac = (val - self.vmin) / max(1e-9, self.vmax - self.vmin)
        return int(12 + max(0.0, min(1.0, frac)) * (w - 24))

    def _x_to_val(self, x, w):
        frac = (x - 12) / max(1.0, float(w - 24))
        frac = max(0.0, min(1.0, frac))
        return self.vmin + frac * (self.vmax - self.vmin)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = self.width()
        h = self.height()

        painter.fillRect(0, 0, w, h, QColor("#1E212B"))
        x_lo = self._val_to_x(self.low_thr, w)
        x_hi = self._val_to_x(self.high_thr, w)

        painter.fillRect(12, 10, max(0, x_lo - 12), h - 28, QColor(219, 34, 48, 70))
        painter.fillRect(x_lo, 10, max(0, x_hi - x_lo), h - 28, QColor(246, 212, 51, 70))
        painter.fillRect(x_hi, 10, max(0, (w - 12) - x_hi), h - 28, QColor(26, 150, 65, 70))

        max_c = max(1, int(np.max(self.counts)))
        n_bins = len(self.counts)
        bar_w = max(1.0, (w - 24) / float(n_bins))
        for i, cnt in enumerate(self.counts):
            bh = int((cnt / float(max_c)) * (h - 36))
            bx = int(12 + i * bar_w)
            by = (h - 18) - bh
            mid_v = 0.5 * (self.edges[i] + self.edges[i + 1])
            if mid_v < self.low_thr:
                col = QColor("#EF5350")
            elif mid_v <= self.high_thr:
                col = QColor("#FFEE58")
            else:
                col = QColor("#66BB6A")
            painter.setBrush(QBrush(col))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRect(bx, by, max(1, int(bar_w) - 1), bh)

        for x_pos, line_col in [(x_lo, "#FF5252"), (x_hi, "#69F0AE")]:
            pen = QPen(QColor(line_col), 2)
            painter.setPen(pen)
            painter.drawLine(x_pos, 8, x_pos, h - 16)

        painter.setPen(QColor("#ECEFF1"))
        painter.drawText(14, h - 4, f"Min: {self.vmin:.3f}")
        painter.drawText(w - 92, h - 4, f"Max: {self.vmax:.3f}")

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            w = self.width()
            x_lo = self._val_to_x(self.low_thr, w)
            x_hi = self._val_to_x(self.high_thr, w)
            px = mouse_event_pos(event).x()
            self._dragging = "lo" if abs(px - x_lo) <= abs(px - x_hi) else "hi"
            self._update_from_x(px)

    def mouseMoveEvent(self, event):
        if self._dragging:
            self._update_from_x(mouse_event_pos(event).x())

    def mouseReleaseEvent(self, event):
        self._dragging = None

    def _update_from_x(self, px):
        val = self._x_to_val(px, self.width())
        if self._dragging == "lo":
            self.low_thr = min(val, self.high_thr - 1e-4)
        elif self._dragging == "hi":
            self.high_thr = max(val, self.low_thr + 1e-4)
        self.update()
        if self.on_thresholds_changed:
            self.on_thresholds_changed(self.low_thr, self.high_thr)


class ClassThresholdDialog(QDialog):
    """Janela interativa para definir os limiares Baixo / Médio / Alto sobre amostra decimada do índice."""

    def __init__(
        self,
        raster_layer=None,
        sensor_preset=0,
        profile_code=0,
        k_std=0.5,
        manual_bounds=None,
        bands_source_path=None,
        input_mode="multiband",
        thermal_conv_mode=None,
        thermal_gain=1.0,
        thermal_offset=0.0,
        shape_layer=None,
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle(f"Definir Limiares de Classe — {PLUGIN_TITLE}")
        self.resize(540, 350)
        self.k_std = float(k_std)
        self.thermal_conv_mode = thermal_conv_mode
        self.thermal_gain = float(thermal_gain)
        self.thermal_offset = float(thermal_offset)
        self.shape_layer = shape_layer
        self.is_simulated = False
        self.sample_label = "Índice"
        self.samples, self.mean_v, self.std_v = self._extract_samples(
            raster_layer,
            sensor_preset,
            profile_code,
            bands_source_path=bands_source_path,
            input_mode=input_mode,
        )

        if manual_bounds and len(manual_bounds) == 2 and manual_bounds[0] < manual_bounds[1]:
            lo_init, hi_init = float(manual_bounds[0]), float(manual_bounds[1])
            self.use_manual_bounds = True
        else:
            lo_init = self.mean_v - self.k_std * self.std_v
            hi_init = self.mean_v + self.k_std * self.std_v
            self.use_manual_bounds = False

        self.selected_k = self.k_std
        self.selected_bounds = (lo_init, hi_init)
        self._build_ui(lo_init, hi_init)

    def _compute_roi_window(self, ds):
        cols, rows = int(ds.RasterXSize), int(ds.RasterYSize)
        if self.shape_layer is None or not hasattr(self.shape_layer, "isValid") or not self.shape_layer.isValid():
            return 0, 0, cols, rows
        try:
            ext = self.shape_layer.extent()
            vb = (ext.xMinimum(), ext.yMinimum(), ext.xMaximum(), ext.yMaximum())
            v_wkt = self.shape_layer.crs().toWkt() if self.shape_layer.crs().isValid() else ""
            r_wkt = ds.GetProjection() or ""
            xmin, ymin, xmax, ymax = compute_roi_bounds_in_raster_crs(vb, v_wkt, r_wkt, margin_m=0.0)
            gt = ds.GetGeoTransform()
            if gt and gt[1] != 0 and gt[5] != 0:
                c0 = max(0, min(cols - 1, int(math.floor((xmin - gt[0]) / gt[1]))))
                c1 = max(c0 + 1, min(cols, int(math.ceil((xmax - gt[0]) / gt[1]))))
                r0 = max(0, min(rows - 1, int(math.floor((ymax - gt[3]) / gt[5]))))
                r1 = max(r0 + 1, min(rows, int(math.ceil((ymin - gt[3]) / gt[5]))))
                if (c1 - c0) >= 2 and (r1 - r0) >= 2:
                    return c0, r0, c1 - c0, r1 - r0
        except Exception:
            pass
        return 0, 0, cols, rows

    def _infer_thermal_mode(self, raw_vals):
        if self.thermal_conv_mode is not None:
            return int(self.thermal_conv_mode)
        if raw_vals.size == 0:
            return 0
        med_v = float(np.nanmedian(raw_vals))
        if med_v > 20000.0:
            return 1  # Centikelvin DJI
        if 2000.0 < med_v <= 5000.0:
            return 2  # Decikelvin
        return 0

    def _extract_samples(
        self,
        rlayer,
        sensor_preset,
        profile_code,
        bands_source_path=None,
        input_mode="multiband",
    ):
        if input_mode == "bands_folder" and bands_source_path and str(bands_source_path).strip():
            tmp_ws = make_temp_workspace("gemap_thr_")
            ds = None
            try:
                discovered = discover_bands_in_source(bands_source_path)
                vrt_path, slot_map, _scl = build_aligned_multiband_vrt(discovered, tmp_ws)
                ds = gdal.Open(vrt_path)
                if ds is not None:
                    bx = max(1, min(1024, ds.RasterXSize))
                    by = max(1, min(1024, ds.RasterYSize))
                    nbands = ds.RasterCount
                    eff_sensor_in = 2 if discovered.get("is_sentinel2") else sensor_preset
                    prof_cfg = resolve_agronomic_profile_defaults(profile_code, eff_sensor_in)
                    eff_s = 2 if discovered.get("is_sentinel2") else prof_cfg["sensor_preset"]
                    candidates = list(prof_cfg["indices"]) if prof_cfg["indices"] else ["NDVI", "EXGR"]
                    for fb_idx in ("NDVI", "OSAVI", "GNDVI", "EXGR"):
                        if fb_idx not in candidates:
                            candidates.append(fb_idx)

                    raw_b = {}
                    dt_b = {}
                    for lbl in ("R", "G", "B", "NIR", "RE"):
                        bnum = int(slot_map.get(lbl, 0) or 0)
                        if 1 <= bnum <= nbands:
                            band = ds.GetRasterBand(bnum)
                            arr = band.ReadAsArray(buf_xsize=bx, buf_ysize=by).astype(np.float32)
                            nd = band.GetNoDataValue()
                            if nd is not None:
                                arr = np.where(arr == nd, np.nan, arr)
                            raw_b[lbl] = arr
                            dt_b[lbl] = band.DataType
                        else:
                            raw_b[lbl] = None

                    boa_off = float(discovered.get("boa_offset_xml") or 0.0)
                    norm_b, _ = normalize_raw_bands(
                        raw_b,
                        dt_b,
                        sensor_preset=eff_s,
                        has_alpha_mask=False,
                        boa_offset=boa_off,
                        boa_offset_mode=0,
                    )
                    for cand_idx in candidates:
                        try:
                            idx_arr = calc_idx(
                                cand_idx,
                                norm_b["R"], norm_b["G"], norm_b["B"], norm_b["NIR"], norm_b["RE"],
                            )
                        except Exception:
                            continue
                        if prof_cfg.get("remove_soil"):
                            thr_o = otsu_thr(idx_arr)
                            idx_arr = np.where(idx_arr >= thr_o, idx_arr, np.nan)
                        v = idx_arr[np.isfinite(idx_arr)]
                        if v.size > 0:
                            self.sample_label = cand_idx
                            ds = None
                            return v, float(np.mean(v)), max(1e-4, float(np.std(v)))
            except Exception:
                ds = None
            finally:
                ds = None
                cleanup_temp_workspace(tmp_ws)

        if rlayer is not None and rlayer.isValid():
            ds = None
            try:
                src = rlayer.dataProvider().dataSourceUri().split("|")[0]
                ds = gdal.Open(src)
                if ds is not None:
                    rx, ry, rw, rh = self._compute_roi_window(ds)
                    bx = max(1, min(1024, rw))
                    by = max(1, min(1024, rh))
                    nbands = ds.RasterCount

                    if input_mode == "precomputed_index":
                        b1 = ds.GetRasterBand(1)
                        arr1 = b1.ReadAsArray(rx, ry, rw, rh, bx, by).astype(np.float32)
                        nd1 = b1.GetNoDataValue()
                        ds = None
                        if nd1 is not None:
                            arr1 = np.where(arr1 == nd1, np.nan, arr1)
                        arr1 = np.where(arr1 <= -9000, np.nan, arr1)
                        v1 = arr1[np.isfinite(arr1)]
                        if v1.size > 0:
                            self.sample_label = infer_metric_name_from_layer(rlayer.name())
                            return v1, float(np.mean(v1)), max(1e-4, float(np.std(v1)))

                    if nbands >= 3 and int(profile_code) != 8 and input_mode != "precomputed_index":
                        prof_cfg = resolve_agronomic_profile_defaults(profile_code, sensor_preset)
                        eff_s = prof_cfg["sensor_preset"]
                        primary_idx = prof_cfg["indices"][0] if prof_cfg["indices"] else "EXGR"
                        br, bg, bb, bnir, bre = resolve_sensor_band_mapping(eff_s)

                        raw_b = {}
                        dt_b = {}
                        for lbl, bnum in [("R", br), ("G", bg), ("B", bb), ("NIR", bnir), ("RE", bre)]:
                            if 1 <= bnum <= nbands:
                                band = ds.GetRasterBand(bnum)
                                arr = band.ReadAsArray(rx, ry, rw, rh, bx, by).astype(np.float32)
                                nd = band.GetNoDataValue()
                                if nd is not None:
                                    arr = np.where(arr == nd, np.nan, arr)
                                raw_b[lbl] = arr
                                dt_b[lbl] = band.DataType
                            else:
                                raw_b[lbl] = None

                        norm_b, _ = normalize_raw_bands(raw_b, dt_b, sensor_preset=eff_s, has_alpha_mask=False)
                        idx_arr = calc_idx(
                            primary_idx,
                            norm_b["R"], norm_b["G"], norm_b["B"], norm_b["NIR"], norm_b["RE"],
                        )
                        if prof_cfg.get("remove_soil"):
                            thr_o = otsu_thr(idx_arr)
                            idx_arr = np.where(idx_arr >= thr_o, idx_arr, np.nan)

                        v = idx_arr[np.isfinite(idx_arr)]
                        if v.size > 0:
                            self.sample_label = primary_idx
                            ds = None
                            return v, float(np.mean(v)), max(1e-4, float(np.std(v)))

                    # Raster de 1 banda (índice pronto ou ortomosaico termal — converte DN bruto para °C!)
                    b1 = ds.GetRasterBand(1)
                    arr1 = b1.ReadAsArray(rx, ry, rw, rh, bx, by).astype(np.float32)
                    nd1 = b1.GetNoDataValue()
                    ds = None
                    if nd1 is not None:
                        arr1 = np.where(arr1 == nd1, np.nan, arr1)
                    arr1 = np.where(arr1 <= -9000, np.nan, arr1)
                    if int(profile_code) == 8:
                        arr1 = np.where(arr1 == 0.0, np.nan, arr1)
                        fin_raw = arr1[np.isfinite(arr1)]
                        t_mode = self._infer_thermal_mode(fin_raw)
                        arr1 = convert_thermal_array_to_celsius(
                            arr1, t_mode, self.thermal_gain, self.thermal_offset
                        )
                    v1 = arr1[np.isfinite(arr1)]
                    if v1.size > 0:
                        self.sample_label = "Temperatura (°C)" if int(profile_code) == 8 else infer_metric_name_from_layer(rlayer.name())
                        return v1, float(np.mean(v1)), max(1e-4, float(np.std(v1)))
            except Exception:
                ds = None

        self.is_simulated = True
        self.sample_label = "Distribuição Ilustrativa"
        rng = np.random.default_rng(42)
        v = rng.normal(0.25, 0.12, 2000).astype(np.float32)
        return v, 0.25, 0.12

    def _build_ui(self, lo_init, hi_init):
        lay = QVBoxLayout(self)
        if self.is_simulated:
            warn = QLabel(
                "Aviso: nenhum raster ou pasta de bandas válidos selecionados na Etapa 1 — exibindo distribuição ilustrativa para ajuste do fator k."
            )
            warn.setWordWrap(True)
            warn.setStyleSheet(
                "background-color: #FFF3E0; color: #E65100; border: 1px solid #FFB74D; "
                "border-radius: 4px; padding: 4px 6px; font-size: 8.5pt; font-weight: bold;"
            )
            lay.addWidget(warn)

        info = QLabel(
            f"Amostra ({self.sample_label}) — Arraste as linhas (permite corte assimétrico) ou ajuste o fator simétrico k:\n"
            f"Média: {self.mean_v:.4f} | Desvio Padrão: {self.std_v:.4f}"
        )
        info.setWordWrap(True)
        lay.addWidget(info)

        self.hist_w = HistogramThresholdWidget(self.samples, lo_init, hi_init)
        lay.addWidget(self.hist_w, 1)

        ctrl = QHBoxLayout()
        ctrl.addWidget(QLabel("Baixo <"))
        self.spn_lo = QDoubleSpinBox()
        self.spn_lo.setDecimals(4)
        self.spn_lo.setRange(-9999.0, 9999.0)
        self.spn_lo.setSingleStep(0.01)
        self.spn_lo.setValue(lo_init)
        ctrl.addWidget(self.spn_lo)

        ctrl.addWidget(QLabel("Médio até"))
        self.spn_hi = QDoubleSpinBox()
        self.spn_hi.setDecimals(4)
        self.spn_hi.setRange(-9999.0, 9999.0)
        self.spn_hi.setSingleStep(0.01)
        self.spn_hi.setValue(hi_init)
        ctrl.addWidget(self.spn_hi)

        ctrl.addWidget(QLabel("Fator k (DP):"))
        self.spn_k = QDoubleSpinBox()
        self.spn_k.setDecimals(2)
        self.spn_k.setRange(0.10, 3.00)
        self.spn_k.setSingleStep(0.05)
        self.spn_k.setValue(self.k_std)
        ctrl.addWidget(self.spn_k)
        lay.addLayout(ctrl)

        self.hist_w.on_thresholds_changed = self._on_hist_drag
        self.spn_lo.valueChanged.connect(self._on_spin_bounds)
        self.spn_hi.valueChanged.connect(self._on_spin_bounds)
        self.spn_k.valueChanged.connect(self._on_k_changed)

        btns = QHBoxLayout()
        btn_reset_sym = QPushButton("Simétrico (±k·DP)")
        btn_reset_sym.setToolTip("Restaurar corte simétrico em torno da média usando o fator k atual")
        btn_reset_sym.clicked.connect(lambda: self._on_k_changed(self.spn_k.value()))
        btn_cancel = QPushButton("Cancelar")
        btn_cancel.clicked.connect(self.reject)
        btn_ok = QPushButton("Aplicar Limiares")
        btn_ok.setStyleSheet("background-color: #157006; color: #FFFFFF; font-weight: bold; padding: 6px 14px;")
        btn_ok.clicked.connect(self.accept)
        btns.addWidget(btn_reset_sym)
        btns.addStretch()
        btns.addWidget(btn_cancel)
        btns.addWidget(btn_ok)
        lay.addLayout(btns)

    def _check_if_asymmetric(self, lo, hi):
        sym_lo = self.mean_v - self.selected_k * self.std_v
        sym_hi = self.mean_v + self.selected_k * self.std_v
        tol = max(1e-3, 0.04 * self.std_v)
        return (abs(lo - sym_lo) > tol) or (abs(hi - sym_hi) > tol)

    def _on_hist_drag(self, lo, hi):
        self.spn_lo.blockSignals(True)
        self.spn_hi.blockSignals(True)
        self.spn_lo.setValue(lo)
        self.spn_hi.setValue(hi)
        self.spn_lo.blockSignals(False)
        self.spn_hi.blockSignals(False)
        half_span = max(1e-4, (hi - lo) / 2.0)
        est_k = max(0.1, min(3.0, half_span / max(1e-5, self.std_v)))
        self.selected_k = round(est_k, 2)
        self.selected_bounds = (float(lo), float(hi))
        self.use_manual_bounds = (not self.is_simulated) and self._check_if_asymmetric(lo, hi)
        self.spn_k.blockSignals(True)
        self.spn_k.setValue(self.selected_k)
        self.spn_k.blockSignals(False)

    def _on_spin_bounds(self):
        lo = float(self.spn_lo.value())
        hi = float(self.spn_hi.value())
        if lo >= hi:
            hi = lo + 1e-4
        self.hist_w.set_thresholds(lo, hi)
        half_span = max(1e-4, abs(hi - lo) / 2.0)
        self.selected_k = round(max(0.1, min(3.0, half_span / max(1e-5, self.std_v))), 2)
        self.selected_bounds = (lo, hi)
        self.use_manual_bounds = (not self.is_simulated) and self._check_if_asymmetric(lo, hi)

    def _on_k_changed(self, k_val):
        self.selected_k = float(k_val)
        lo = self.mean_v - self.selected_k * self.std_v
        hi = self.mean_v + self.selected_k * self.std_v
        self.selected_bounds = (lo, hi)
        self.use_manual_bounds = False
        self.spn_lo.blockSignals(True)
        self.spn_hi.blockSignals(True)
        self.spn_lo.setValue(lo)
        self.spn_hi.setValue(hi)
        self.spn_lo.blockSignals(False)
        self.spn_hi.blockSignals(False)
        self.hist_w.set_thresholds(lo, hi)
