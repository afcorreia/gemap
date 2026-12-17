# -*- coding: utf-8 -*-
"""Assistente de Execução Contextual (Opção A — GEMAP SR1 v0.50.0).
Exibe exclusivamente as opções pertinentes à fonte, bandas físicas reais,
sensor, perfil agronômico e camada de parcelas já definidos no painel lateral."""
import os
import time
from xml.sax.saxutils import escape as _esc

from qgis.PyQt.QtCore import Qt, QSettings, QUrl
from qgis.PyQt.QtGui import QDesktopServices
from qgis.PyQt.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)
from qgis.core import (
    QgsApplication,
    QgsProcessingAlgRunnerTask,
    QgsProcessingContext,
    QgsProcessingFeedback,
    QgsProject,
    QgsRasterLayer,
)

from .styles import action_btn_stylesheet, is_dark_theme, step_box_stylesheet
from ..core.qt_compat import FRAME_NO_FRAME, FRAME_STYLED_PANEL
from ..core.raster_ops import ALL_INDICES_LIST, format_date_display_pt, infer_metric_name_from_layer
from ..core.version import PLUGIN_TITLE, PLUGIN_VERSION
from ..core.workflow_specs import (
    INDEX_LABELS_PT,
    resolve_workflow_context,
)


_FILTER_MODE_LABELS = [
    "Híbrido (Mediana + Sieve)",
    "Apenas Mediana",
    "Apenas Sieve",
    "Sem Filtro",
]

_BOA_MODE_LABELS = [
    "Automático (Detecta MTD_MSIL2A / PB 04.00+)",
    "Aplicar -1000 DN (Sentinel-2 PB 04.00+)",
    "Sem Offset (0)",
]

_THERMAL_CONV_LABELS = [
    "Celsius Direto (já calibrado em °C)",
    "Centikelvin DJI (DN / 100 − 273,15)",
    "Decikelvin (DN / 10 − 273,15)",
    "Linear (DN × Ganho + Offset)",
]

_CWSI_MODE_LABELS = [
    "Automático pelo Histograma (P5 = T_wet / P95 = T_dry)",
    "Manual (T_wet e T_dry fixos)",
]


class _ContextualGuiFeedback(QgsProcessingFeedback):
    """Feedback leve conectado à barra de progresso e log da janela contextual."""

    def __init__(self, progress_bar, log_browser):
        super().__init__()
        self._pbar = progress_bar
        self._log = log_browser
        self._last_pump = 0.0
        self.progressChanged.connect(self._on_progress)

    def _pump(self, force=False):
        now = time.monotonic()
        if force or (now - self._last_pump) >= 0.05:
            self._last_pump = now
            QApplication.processEvents()

    def _on_progress(self, val):
        if self._pbar is not None:
            self._pbar.setValue(max(0, min(100, int(val))))
        self._pump(False)

    def _append_html(self, text, color="#37474F", bold=False):
        if self._log is None:
            return
        safe = _esc(str(text)).replace("\n", "<br>")
        if bold:
            self._log.append(f"<span style='color:{color}; font-weight:bold;'>{safe}</span>")
        else:
            self._log.append(f"<span style='color:{color};'>{safe}</span>")
        self._pump(True)

    def pushInfo(self, info):
        super().pushInfo(info)
        self._append_html(info, "#263238", bold=False)

    def pushCommandInfo(self, info):
        super().pushCommandInfo(info)
        self._append_html(info, "#546E7A", bold=False)

    def pushWarning(self, warning):
        super().pushWarning(warning)
        self._append_html(f"⚠ {warning}", "#E65100", bold=True)

    def reportError(self, error, fatalError=False):
        super().reportError(error, fatalError)
        self._append_html(f"✖ {error}", "#C62828", bold=True)


class GemapContextualExecutionDialog(QDialog):
    """Tela posterior personalizada conforme Fonte, Bandas Reais, Sensor e Perfil Agronômico."""

    def __init__(
        self,
        iface,
        input_mode="multiband",
        raster_source=None,
        ready_metric_name="",
        shape_layer=None,
        img_date_ddmmaa="",
        use_edge_buffer=False,
        edge_buffer_dist=0.20,
        sensor_preset=0,
        sensor_label="",
        profile_code=0,
        profile_label="",
        k_std=0.5,
        manual_bounds=None,
        group_outputs=True,
        inspection_report=None,
        on_open_classic_processing=None,
        parent=None,
    ):
        super().__init__(parent or (iface.mainWindow() if iface else None))
        self.iface = iface
        self.input_mode = str(input_mode or "multiband")
        self.raster_source = raster_source
        self.ready_metric_name = str(ready_metric_name or "").strip()
        self.shape_layer = shape_layer
        self.img_date_ddmmaa = str(img_date_ddmmaa or "")
        self.use_edge_buffer = bool(use_edge_buffer)
        self.edge_buffer_dist = float(edge_buffer_dist)
        self.sensor_preset = int(sensor_preset)
        self.sensor_label = str(sensor_label or "")
        self.profile_code = int(profile_code)
        self.profile_label = str(profile_label or "")
        self.k_std = float(k_std)
        self.manual_bounds = manual_bounds
        self.group_outputs = bool(group_outputs)
        self.inspection_report = inspection_report if isinstance(inspection_report, dict) else {}
        self.on_open_classic_processing = on_open_classic_processing
        self._dark = is_dark_theme(self)
        self._active_feedback = None
        self._active_task = None
        self._active_ctx = None
        self._active_alg = None
        self._active_params = None
        self._active_out_dir = ""
        self._running = False
        self.last_results = None
        self.last_output_dir = ""
        self.chk_export_xlsx = None

        self.has_plot_layer = bool(self.shape_layer is not None and self.shape_layer.isValid())
        self.ctx = resolve_workflow_context(
            input_mode=self.input_mode,
            sensor_preset=self.sensor_preset,
            profile_code=self.profile_code,
            inspection_report=self.inspection_report,
            has_plot_layer=self.has_plot_layer,
        )
        self.pipeline_mode = self.ctx["pipeline_mode"]

        # Referências explícitas de widgets opcionais (None quando fora de contexto)
        self.grp_custom_bands = None
        self.band_spins = {}
        self.grp_indices = None
        self.idx_checks = {}
        self.idx_grid_layout = None
        self.lbl_idx_count = None
        self.txt_extra_indices = None
        self.grp_sentinel2 = None
        self.cmb_boa_mode = None
        self.chk_apply_scl = None
        self.chk_remove_soil = None
        self.w_mask_index_row = None
        self.cmb_mask_index = None
        self.grp_filter = None
        self.cmb_filter_mode = None
        self.w_median_row = None
        self.spn_median_kernel = None
        self.w_sieve_row = None
        self.spn_sieve_pixels = None
        self.chk_adv_metrics = None

        # Daninhas (02C)
        self.cmb_weed_index = None
        self.spn_weed_min_cm2 = None
        self.spn_weed_max_m2 = None
        self.chk_weed_fcv = None

        # Termal (02B)
        self.chk_calc_temp_c = None
        self.chk_calc_cwsi = None
        self.spn_thermal_band = None
        self.cmb_conv_mode = None
        self.w_linear_row = None
        self.spn_gain = None
        self.spn_offset = None
        self.w_cwsi_box = None
        self.cmb_cwsi_mode = None
        self.w_cwsi_manual_row = None
        self.spn_twet = None
        self.spn_tdry = None

        # Índice Pronto (02D)
        self.txt_ready_metric_name = None
        self.extra_ready_checks = []
        self.spn_ready_band = None
        self.chk_invert_ramp = None
        self.chk_ready_otsu = None

        title_map = {
            "spectral": f"Execução Contextual — Índices Espectrais (v{PLUGIN_VERSION})",
            "weeds": f"Execução Contextual — Plantas Daninhas (v{PLUGIN_VERSION})",
            "thermal": f"Execução Contextual — Termal DJI / CWSI (v{PLUGIN_VERSION})",
            "precomputed_index": f"Execução Contextual — Índices Já Processados (v{PLUGIN_VERSION})",
        }
        self.setWindowTitle(f"GEMAP SR1 — {title_map.get(self.pipeline_mode, 'Execução Contextual')}")
        self.resize(650, 620)
        self.setMinimumWidth(560)
        self._build_ui()

    def _source_display_name(self):
        if self.input_mode == "bands_folder":
            p = str(self.raster_source or "").strip()
            return os.path.basename(os.path.normpath(p)) if p else "(Pasta/ZIP não informado)"
        if self.raster_source is not None and hasattr(self.raster_source, "name"):
            return self.raster_source.name()
        return "(Nenhum raster selecionado)"

    def _build_summary_html(self):
        m = self.inspection_report.get("metrics") or {}
        gsd = m.get("gsd_x_m")
        if gsd is not None:
            gsd_s = f"{gsd * 100.0:.2f} cm/px" if gsd < 1.0 else f"{gsd:.1f} m/px"
        else:
            gsd_s = "N/D"

        d6 = self.img_date_ddmmaa
        d_fmt = format_date_display_pt(d6) or d6

        if self.has_plot_layer:
            buf_s = f" (bordadura {self.edge_buffer_dist:.2f} m)" if self.use_edge_buffer else ""
            plot_s = f"{self.shape_layer.name()}{buf_s}"
        else:
            plot_s = "Sem camada poligonal (apenas mapas Raster .tif)"

        lines = [
            f"<b>Fonte:</b> {_esc(self._source_display_name())} &nbsp;|&nbsp; <b>GSD:</b> {_esc(gsd_s)} &nbsp;|&nbsp; <b>Data:</b> {_esc(d_fmt)}",
            f"<b>Talhões / Parcelas:</b> {_esc(plot_s)}",
        ]

        extras = []
        if self.pipeline_mode in ("spectral", "weeds"):
            bands_ord = [b for b in ("R", "G", "B", "NIR", "RE") if b in self.ctx["available_bands"]]
            if bands_ord:
                extras.append(f"<b>Bandas:</b> {', '.join(bands_ord)}")
            if self.sensor_label:
                extras.append(f"<b>Sensor:</b> {_esc(self.sensor_label.split('(')[0].strip())}")
        if self.pipeline_mode == "spectral" and self.profile_label:
            extras.append(f"<b>Perfil:</b> {_esc(self.profile_label)}")
        if self.pipeline_mode != "weeds":
            if self.manual_bounds is not None:
                extras.append(f"<b>Corte:</b> Manual [{self.manual_bounds[0]:.2f}; {self.manual_bounds[1]:.2f}]")
            else:
                extras.append(f"<b>Corte:</b> ±{self.k_std:.2f}·DP")
        if extras:
            lines.append(" &nbsp;|&nbsp; ".join(extras))
        return "<br>".join(lines)

    def _build_ui(self):
        main_lay = QVBoxLayout(self)
        main_lay.setSpacing(8)
        main_lay.setContentsMargins(10, 10, 10, 10)

        # Cabeçalho + Resumo Somente-Leitura
        hdr = QFrame()
        hdr.setStyleSheet(
            "QFrame { background-color: #373A68; border-bottom: 3px solid #B0284B; "
            "border-radius: 6px; padding: 8px; }"
        )
        h_lay = QVBoxLayout(hdr)
        h_lay.setSpacing(3)
        lbl_h1 = QLabel(self.windowTitle())
        lbl_h1.setStyleSheet("color: #FFFFFF; font-weight: bold; font-size: 10.8pt; border: none;")
        lbl_h2 = QLabel("Apenas as opções compatíveis com a fonte e o perfil selecionados são exibidas abaixo.")
        lbl_h2.setStyleSheet("color: #DCE1F9; font-size: 8.4pt; border: none;")
        h_lay.addWidget(lbl_h1)
        h_lay.addWidget(lbl_h2)
        main_lay.addWidget(hdr)

        summary_card = QFrame()
        if FRAME_STYLED_PANEL is not None:
            summary_card.setFrameShape(FRAME_STYLED_PANEL)
        sc_bg = "#252836" if self._dark else "#EEF2F7"
        sc_bd = "#3E445B" if self._dark else "#C5D0DC"
        sc_fg = "#ECEFF1" if self._dark else "#1F2937"
        summary_card.setStyleSheet(
            f"QFrame {{ background-color: {sc_bg}; border: 1px solid {sc_bd}; border-radius: 5px; padding: 6px; }}"
        )
        sc_lay = QVBoxLayout(summary_card)
        sc_lay.setContentsMargins(4, 2, 4, 2)
        self.lbl_summary = QLabel(self._build_summary_html())
        self.lbl_summary.setWordWrap(True)
        self.lbl_summary.setStyleSheet(f"color: {sc_fg}; font-size: 8.6pt; border: none; background: transparent;")
        sc_lay.addWidget(self.lbl_summary)
        main_lay.addWidget(summary_card)

        # Área rolável com opções estritamente contextuais
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        if FRAME_NO_FRAME is not None:
            scroll.setFrameShape(FRAME_NO_FRAME)
        body = QWidget()
        body_lay = QVBoxLayout(body)
        body_lay.setSpacing(8)
        body_lay.setContentsMargins(2, 2, 2, 2)

        if self.pipeline_mode == "spectral":
            self._build_spectral_section(body_lay)
        elif self.pipeline_mode == "weeds":
            self._build_weeds_section(body_lay)
        elif self.pipeline_mode == "thermal":
            self._build_thermal_section(body_lay)
        else:
            self._build_precomputed_section(body_lay)

        # Opção padronizada de exportação tabular .xlsx (DESATIVADA por padrão — JSON é sempre salvo)
        if self.ctx["show_plot_metrics"]:
            self.chk_export_xlsx = QCheckBox(
                "Exportar planilha tabular (.xlsx) adicional em Relatorios/ (opcional — JSON é sempre gerado)"
            )
            self.chk_export_xlsx.setChecked(False)
            body_lay.addWidget(self.chk_export_xlsx)

        body_lay.addStretch()
        scroll.setWidget(body)
        main_lay.addWidget(scroll, 1)

        # Pasta de Resultados
        grp_out = QGroupBox("Pasta de Resultados (Subpastas Rasters / Vetores / Relatorios)")
        grp_out.setStyleSheet(step_box_stylesheet("#373A68", self._dark))
        out_lay = QHBoxLayout(grp_out)
        out_lay.setSpacing(6)
        self.txt_out_dir = QLineEdit()
        saved_dir = str(QSettings("GEMAP_Unioeste", "GEMAP_SR1").value("last_output_folder", "") or "")
        if saved_dir and os.path.isdir(saved_dir):
            self.txt_out_dir.setText(saved_dir)
        self.txt_out_dir.setPlaceholderText("Selecione a pasta onde os resultados serão gravados...")
        btn_browse_out = QPushButton("Procurar...")
        btn_browse_out.clicked.connect(self._browse_output_dir)
        out_lay.addWidget(self.txt_out_dir, 1)
        out_lay.addWidget(btn_browse_out)
        main_lay.addWidget(grp_out)

        # Progresso e Log (ocultos até iniciar execução)
        self.pbar = QProgressBar()
        self.pbar.setRange(0, 100)
        self.pbar.setValue(0)
        self.pbar.setVisible(False)
        main_lay.addWidget(self.pbar)

        self.txt_log = QTextBrowser()
        self.txt_log.setMaximumHeight(130)
        self.txt_log.setVisible(False)
        main_lay.addWidget(self.txt_log)

        # Rodapé de ações
        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)

        self.btn_classic = QPushButton("Modo Avançado (Processing)")
        self.btn_classic.setToolTip("Abrir esta ferramenta na janela clássica completa do QGIS Processing")
        self.btn_classic.clicked.connect(self._open_classic_mode)
        btn_row.addWidget(self.btn_classic)

        self.btn_open_folder = QPushButton("Abrir Pasta")
        self.btn_open_folder.setVisible(False)
        self.btn_open_folder.clicked.connect(self._open_last_output_dir)
        btn_row.addWidget(self.btn_open_folder)

        btn_row.addStretch()

        self.btn_cancel = QPushButton("Voltar")
        self.btn_cancel.clicked.connect(self._on_cancel_clicked)
        btn_row.addWidget(self.btn_cancel)

        self.btn_run = QPushButton("Executar Processamento")
        self.btn_run.setStyleSheet(action_btn_stylesheet("#157006"))
        self.btn_run.clicked.connect(self._on_run_clicked)
        btn_row.addWidget(self.btn_run)

        main_lay.addLayout(btn_row)
        self._update_run_button_state()

    # ------------------------------------------------------------------
    # Seções Dinâmicas Contextuais
    # ------------------------------------------------------------------

    def _build_custom_bands_group(self, parent_lay, on_change_cb):
        self.grp_custom_bands = QGroupBox("Mapeamento Manual de Bandas (Sensor Customizado)")
        self.grp_custom_bands.setStyleSheet(step_box_stylesheet("#5C6BC0", self._dark))
        gl = QHBoxLayout(self.grp_custom_bands)
        gl.setSpacing(8)
        max_b = max(20, int(self.ctx["band_count"] or 20))
        def_map = self.ctx["default_custom_band_map"]
        self.band_spins = {}
        for ch, lbl in [("R", "Red (R)"), ("G", "Green (G)"), ("B", "Blue (B)"), ("NIR", "NIR"), ("RE", "RedEdge")]:
            col_w = QVBoxLayout()
            col_w.setSpacing(2)
            col_w.addWidget(QLabel(lbl))
            spn = QSpinBox()
            spn.setRange(0, max_b)
            spn.setSpecialValueText("Ausente")
            spn.setValue(int(def_map.get(ch, 0)))
            spn.valueChanged.connect(on_change_cb)
            self.band_spins[ch] = spn
            col_w.addWidget(spn)
            gl.addLayout(col_w)
        parent_lay.addWidget(self.grp_custom_bands)

    def _current_custom_band_map(self):
        return {ch: int(spn.value()) for ch, spn in self.band_spins.items()}

    def _build_spatial_filter_group(self, parent_lay):
        self.grp_filter = QGroupBox("Filtro Espacial na Classificação (Raster de Zonas)")
        self.grp_filter.setStyleSheet(step_box_stylesheet("#455A64", self._dark))
        fl = QFormLayout(self.grp_filter)
        fl.setSpacing(6)

        self.cmb_filter_mode = QComboBox()
        for lbl in _FILTER_MODE_LABELS:
            self.cmb_filter_mode.addItem(lbl)
        self.cmb_filter_mode.setCurrentIndex(int(self.ctx["default_filter_mode"]))
        fl.addRow("Modo de filtro:", self.cmb_filter_mode)

        self.w_median_row = QWidget()
        ml = QHBoxLayout(self.w_median_row)
        ml.setContentsMargins(0, 0, 0, 0)
        ml.addWidget(QLabel("Janela Mediana (px ímpares):"))
        ml.addStretch()
        self.spn_median_kernel = QSpinBox()
        self.spn_median_kernel.setRange(3, 15)
        self.spn_median_kernel.setSingleStep(2)
        self.spn_median_kernel.setValue(int(self.ctx["default_median_kernel"]))
        ml.addWidget(self.spn_median_kernel)
        fl.addRow(self.w_median_row)

        self.w_sieve_row = QWidget()
        sl = QHBoxLayout(self.w_sieve_row)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.addWidget(QLabel("Mínimo de pixels isolados (Sieve):"))
        sl.addStretch()
        self.spn_sieve_pixels = QSpinBox()
        self.spn_sieve_pixels.setRange(2, 5000)
        self.spn_sieve_pixels.setValue(int(self.ctx["default_sieve_pixels"]))
        sl.addWidget(self.spn_sieve_pixels)
        fl.addRow(self.w_sieve_row)

        self.cmb_filter_mode.currentIndexChanged.connect(self._sync_filter_subcontrols)
        self._sync_filter_subcontrols()
        parent_lay.addWidget(self.grp_filter)

    def _sync_filter_subcontrols(self):
        if self.cmb_filter_mode is None:
            return
        fm = self.cmb_filter_mode.currentIndex()
        if self.w_median_row is not None:
            self.w_median_row.setVisible(fm in (0, 1))
        if self.w_sieve_row is not None:
            self.w_sieve_row.setVisible(fm in (0, 2))

    def _build_spectral_section(self, body_lay):
        if self.ctx["show_custom_band_mapping"]:
            self._build_custom_bands_group(body_lay, self._on_custom_bands_changed)

        # 1. Seleção estrita de índices compatíveis
        self.grp_indices = QGroupBox("Índices Espectrais a Calcular (apenas os marcados serão gerados)")
        self.grp_indices.setStyleSheet(step_box_stylesheet("#157006", self._dark))
        iv_lay = QVBoxLayout(self.grp_indices)
        iv_lay.setSpacing(6)

        self.idx_grid_layout = QGridLayout()
        self.idx_grid_layout.setSpacing(5)
        iv_lay.addLayout(self.idx_grid_layout)

        ctrl_row = QHBoxLayout()
        self.lbl_idx_count = QLabel("")
        self.lbl_idx_count.setStyleSheet("font-size: 8.4pt; font-weight: bold;")
        btn_rec = QPushButton("Marcar Recomendados")
        btn_rec.clicked.connect(self._check_recommended_indices)
        btn_clr = QPushButton("Desmarcar Todos")
        btn_clr.clicked.connect(self._uncheck_all_indices)
        ctrl_row.addWidget(self.lbl_idx_count, 1)
        ctrl_row.addWidget(btn_rec)
        ctrl_row.addWidget(btn_clr)
        iv_lay.addLayout(ctrl_row)

        if self.ctx["show_extra_indices_input"]:
            ex_row = QHBoxLayout()
            ex_row.addWidget(QLabel("Índices extras (vírgula):"))
            self.txt_extra_indices = QLineEdit()
            self.txt_extra_indices.setPlaceholderText("Opcional — ex.: SAVI, MSAVI")
            self.txt_extra_indices.textChanged.connect(self._update_run_button_state)
            ex_row.addWidget(self.txt_extra_indices, 1)
            iv_lay.addLayout(ex_row)

        body_lay.addWidget(self.grp_indices)

        # 2. Ajustes orbitais Sentinel-2 (CRIADOS APENAS para Sentinel-2!)
        if self.ctx["show_boa_offset"] or self.ctx["show_scl_mask"]:
            self.grp_sentinel2 = QGroupBox("Ajustes Radiométricos e Atmosféricos — Sentinel-2")
            self.grp_sentinel2.setStyleSheet(step_box_stylesheet("#0277BD", self._dark))
            s2_lay = QVBoxLayout(self.grp_sentinel2)
            s2_lay.setSpacing(6)

            if self.ctx["show_boa_offset"]:
                boa_row = QHBoxLayout()
                boa_row.addWidget(QLabel("Offset Radiométrico BOA:"))
                self.cmb_boa_mode = QComboBox()
                for lbl in _BOA_MODE_LABELS:
                    self.cmb_boa_mode.addItem(lbl)
                self.cmb_boa_mode.setCurrentIndex(0)
                boa_row.addWidget(self.cmb_boa_mode, 1)
                s2_lay.addLayout(boa_row)
                if self.ctx["boa_offset_detected"] < 0:
                    lbl_boa = QLabel(
                        f"Detectado no metadado XML: BOA_ADD_OFFSET = {int(self.ctx['boa_offset_detected'])} DN (compensação automática ativa)."
                    )
                    lbl_boa.setStyleSheet("color: #0277BD; font-size: 8.2pt;")
                    s2_lay.addWidget(lbl_boa)

            if self.ctx["show_scl_mask"]:
                cld = self.ctx["cloud_pct"]
                cld_s = f" (nuvens/sombras detectadas: {cld:.1f}%)" if cld is not None else ""
                self.chk_apply_scl = QCheckBox(f"Mascarar nuvens e sombras via banda SCL{cld_s}")
                self.chk_apply_scl.setChecked(True)
                s2_lay.addWidget(self.chk_apply_scl)

            body_lay.addWidget(self.grp_sentinel2)

        # 3. Remoção de solo (Otsu)
        grp_soil = QGroupBox("Máscara de Solo Exposto (Otsu)")
        grp_soil.setStyleSheet(step_box_stylesheet("#2E7D32", self._dark))
        soil_lay = QVBoxLayout(grp_soil)
        soil_lay.setSpacing(6)
        self.chk_remove_soil = QCheckBox(
            "Remover solo exposto por limiar de Otsu (calcula FCV_Pct e Solo_Sup_Pct)"
        )
        self.chk_remove_soil.setChecked(bool(self.ctx["default_remove_soil"]))
        soil_lay.addWidget(self.chk_remove_soil)

        self.w_mask_index_row = QWidget()
        mr_lay = QHBoxLayout(self.w_mask_index_row)
        mr_lay.setContentsMargins(16, 0, 0, 0)
        mr_lay.addWidget(QLabel("Índice base da máscara de solo:"))
        self.cmb_mask_index = QComboBox()
        mr_lay.addWidget(self.cmb_mask_index, 1)
        soil_lay.addWidget(self.w_mask_index_row)

        self.chk_remove_soil.toggled.connect(self.w_mask_index_row.setVisible)
        self.w_mask_index_row.setVisible(self.chk_remove_soil.isChecked())
        body_lay.addWidget(grp_soil)

        # 4. Filtro espacial (CRIADO APENAS para alta resolução / Drone!)
        if self.ctx["show_spatial_filters"]:
            self._build_spatial_filter_group(body_lay)

        # 5. Métricas avançadas por parcela (CRIADAS APENAS se houver camada de parcelas!)
        if self.ctx["show_plot_metrics"]:
            self.chk_adv_metrics = QCheckBox("Calcular percentis P10, P90 e Índice de Uniformidade (IUD%) por talhão / parcela")
            self.chk_adv_metrics.setChecked(True)
            body_lay.addWidget(self.chk_adv_metrics)

        self._populate_spectral_index_widgets()

    def _populate_spectral_index_widgets(self):
        # Limpa checkboxes anteriores (usado na inicialização e ao alterar bandas customizadas)
        while self.idx_grid_layout.count():
            item = self.idx_grid_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self.idx_checks = {}

        rec_set = set(self.ctx["recommended_indices"])
        vis_list = self.ctx["visible_indices"]
        for i, idx_nm in enumerate(vis_list):
            chk = QCheckBox(INDEX_LABELS_PT.get(idx_nm, idx_nm))
            chk.setChecked(idx_nm in rec_set)
            chk.toggled.connect(self._update_run_button_state)
            self.idx_checks[idx_nm] = chk
            self.idx_grid_layout.addWidget(chk, i // 2, i % 2)

        if not vis_list:
            lbl_empty = QLabel("Nenhuma combinação de bandas válida para calcular índices espectrais.")
            lbl_empty.setStyleSheet("color: #C62828; font-weight: bold;")
            self.idx_grid_layout.addWidget(lbl_empty, 0, 0, 1, 2)

        # Atualiza combo de Otsu apenas com índices vegetativos compatíveis
        if self.cmb_mask_index is not None:
            self.cmb_mask_index.clear()
            for idx_nm in self.ctx["otsu_mask_indices"]:
                self.cmb_mask_index.addItem(INDEX_LABELS_PT.get(idx_nm, idx_nm), idx_nm)
            def_m = self.ctx["default_mask_index"]
            pos = self.cmb_mask_index.findData(def_m)
            if pos >= 0:
                self.cmb_mask_index.setCurrentIndex(pos)

        self._update_run_button_state()

    def _on_custom_bands_changed(self):
        self.ctx = resolve_workflow_context(
            input_mode=self.input_mode,
            sensor_preset=self.sensor_preset,
            profile_code=self.profile_code,
            inspection_report=self.inspection_report,
            has_plot_layer=self.has_plot_layer,
            custom_band_map=self._current_custom_band_map(),
        )
        self.lbl_summary.setText(self._build_summary_html())
        if self.pipeline_mode == "spectral":
            self._populate_spectral_index_widgets()
        elif self.pipeline_mode == "weeds":
            self._populate_weeds_index_combo()

    def _check_recommended_indices(self):
        rec_set = set(self.ctx["recommended_indices"])
        for idx_nm, chk in self.idx_checks.items():
            chk.setChecked(idx_nm in rec_set)

    def _uncheck_all_indices(self):
        for chk in self.idx_checks.values():
            chk.setChecked(False)

    def _build_weeds_section(self, body_lay):
        if self.ctx["show_custom_band_mapping"]:
            self._build_custom_bands_group(body_lay, self._on_custom_bands_changed)

        grp_w = QGroupBox("Parâmetros de Detecção e Contagem de Plantas Daninhas")
        grp_w.setStyleSheet(step_box_stylesheet("#B0284B", self._dark))
        fl = QFormLayout(grp_w)
        fl.setSpacing(6)

        self.cmb_weed_index = QComboBox()
        fl.addRow("Índice base para segmentação:", self.cmb_weed_index)

        self.spn_weed_min_cm2 = QDoubleSpinBox()
        self.spn_weed_min_cm2.setRange(1.0, 5000.0)
        self.spn_weed_min_cm2.setDecimals(1)
        self.spn_weed_min_cm2.setValue(25.0)
        fl.addRow("Área mínima de planta / foco (cm²):", self.spn_weed_min_cm2)

        if self.ctx["px_area_cm2"] is not None:
            lbl_px = QLabel(f"Referência da imagem: 1 pixel ≈ {self.ctx['px_area_cm2']:.2f} cm²")
            lbl_px.setStyleSheet("color: #546E7A; font-size: 8.2pt;")
            fl.addRow("", lbl_px)

        self.spn_weed_max_m2 = QDoubleSpinBox()
        self.spn_weed_max_m2.setRange(0.01, 100.0)
        self.spn_weed_max_m2.setDecimals(2)
        self.spn_weed_max_m2.setValue(2.50)
        fl.addRow("Área máxima de mancha individual (m²):", self.spn_weed_max_m2)

        body_lay.addWidget(grp_w)

        if self.ctx["show_plot_metrics"]:
            self.chk_weed_fcv = QCheckBox(
                "Incluir cobertura vegetal geral do talhão / parcela (FCV_Pct e Solo_Sup_Pct)"
            )
            self.chk_weed_fcv.setChecked(True)
            body_lay.addWidget(self.chk_weed_fcv)

        self._populate_weeds_index_combo()

    def _populate_weeds_index_combo(self):
        if self.cmb_weed_index is None:
            return
        self.cmb_weed_index.clear()
        for idx_nm in self.ctx["otsu_mask_indices"]:
            self.cmb_weed_index.addItem(INDEX_LABELS_PT.get(idx_nm, idx_nm), idx_nm)
        pos = self.cmb_weed_index.findData(self.ctx["default_mask_index"])
        if pos >= 0:
            self.cmb_weed_index.setCurrentIndex(pos)

    def _build_thermal_section(self, body_lay):
        # 1. Variáveis termais (apenas as marcadas serão calculadas)
        grp_tv = QGroupBox("Variáveis Termais a Calcular (apenas as marcadas serão geradas)")
        grp_tv.setStyleSheet(step_box_stylesheet("#D84315", self._dark))
        tv_lay = QVBoxLayout(grp_tv)
        tv_lay.setSpacing(5)
        self.chk_calc_temp_c = QCheckBox("Temperatura Foliar / Dossel (°C) — TempC")
        self.chk_calc_temp_c.setChecked(True)
        self.chk_calc_cwsi = QCheckBox("Índice de Estresse Hídrico — CWSI (0 a 1)")
        self.chk_calc_cwsi.setChecked(True)
        self.chk_calc_temp_c.toggled.connect(self._update_run_button_state)
        self.chk_calc_cwsi.toggled.connect(self._sync_thermal_subcontrols)
        tv_lay.addWidget(self.chk_calc_temp_c)
        tv_lay.addWidget(self.chk_calc_cwsi)
        body_lay.addWidget(grp_tv)

        # 2. Conversão Radiométrica
        grp_cal = QGroupBox("Conversão Radiométrica para Graus Celsius")
        grp_cal.setStyleSheet(step_box_stylesheet("#373A68", self._dark))
        fl = QFormLayout(grp_cal)
        fl.setSpacing(6)

        if self.ctx["show_band_selector"]:
            self.spn_thermal_band = QSpinBox()
            self.spn_thermal_band.setRange(1, max(1, int(self.ctx["band_count"])))
            self.spn_thermal_band.setValue(1)
            fl.addRow("Número da banda termal:", self.spn_thermal_band)

        self.cmb_conv_mode = QComboBox()
        for lbl in _THERMAL_CONV_LABELS:
            self.cmb_conv_mode.addItem(lbl)
        t_hint = self.ctx.get("thermal_conversion_mode")
        if t_hint is not None and 0 <= int(t_hint) < len(_THERMAL_CONV_LABELS):
            self.cmb_conv_mode.setCurrentIndex(int(t_hint))
        fl.addRow("Conversão radiométrica:", self.cmb_conv_mode)

        self.w_linear_row = QWidget()
        lin_l = QHBoxLayout(self.w_linear_row)
        lin_l.setContentsMargins(0, 0, 0, 0)
        lin_l.addWidget(QLabel("Ganho:"))
        self.spn_gain = QDoubleSpinBox()
        self.spn_gain.setRange(-1000.0, 1000.0)
        self.spn_gain.setDecimals(4)
        self.spn_gain.setValue(1.0)
        lin_l.addWidget(self.spn_gain)
        lin_l.addWidget(QLabel("Offset:"))
        self.spn_offset = QDoubleSpinBox()
        self.spn_offset.setRange(-10000.0, 10000.0)
        self.spn_offset.setDecimals(2)
        self.spn_offset.setValue(0.0)
        lin_l.addWidget(self.spn_offset)
        fl.addRow(self.w_linear_row)

        self.cmb_conv_mode.currentIndexChanged.connect(self._sync_thermal_subcontrols)
        body_lay.addWidget(grp_cal)

        # 3. Calibração CWSI (visível apenas se CWSI estiver marcado)
        self.w_cwsi_box = QGroupBox("Calibração das Linhas de Base (CWSI)")
        self.w_cwsi_box.setStyleSheet(step_box_stylesheet("#00695C", self._dark))
        cl = QFormLayout(self.w_cwsi_box)
        cl.setSpacing(6)
        self.cmb_cwsi_mode = QComboBox()
        for lbl in _CWSI_MODE_LABELS:
            self.cmb_cwsi_mode.addItem(lbl)
        cl.addRow("Método de referência:", self.cmb_cwsi_mode)

        self.w_cwsi_manual_row = QWidget()
        cm_l = QHBoxLayout(self.w_cwsi_manual_row)
        cm_l.setContentsMargins(0, 0, 0, 0)
        cm_l.addWidget(QLabel("T_wet (°C):"))
        self.spn_twet = QDoubleSpinBox()
        self.spn_twet.setRange(-20.0, 80.0)
        self.spn_twet.setDecimals(1)
        self.spn_twet.setValue(22.0)
        cm_l.addWidget(self.spn_twet)
        cm_l.addWidget(QLabel("T_dry (°C):"))
        self.spn_tdry = QDoubleSpinBox()
        self.spn_tdry.setRange(-20.0, 100.0)
        self.spn_tdry.setDecimals(1)
        self.spn_tdry.setValue(38.0)
        cm_l.addWidget(self.spn_tdry)
        cl.addRow(self.w_cwsi_manual_row)

        self.cmb_cwsi_mode.currentIndexChanged.connect(self._sync_thermal_subcontrols)
        body_lay.addWidget(self.w_cwsi_box)

        if self.ctx["show_spatial_filters"]:
            self._build_spatial_filter_group(body_lay)

        if self.ctx["show_plot_metrics"]:
            self.chk_adv_metrics = QCheckBox("Calcular percentis P10, P90 e Índice de Uniformidade (IUD%) por talhão / parcela")
            self.chk_adv_metrics.setChecked(True)
            body_lay.addWidget(self.chk_adv_metrics)

        self._sync_thermal_subcontrols()

    def _sync_thermal_subcontrols(self):
        if self.cmb_conv_mode is not None and self.w_linear_row is not None:
            self.w_linear_row.setVisible(self.cmb_conv_mode.currentIndex() == 3)
        if self.chk_calc_cwsi is not None and self.w_cwsi_box is not None:
            cwsi_on = self.chk_calc_cwsi.isChecked()
            self.w_cwsi_box.setVisible(cwsi_on)
            if self.w_cwsi_manual_row is not None and self.cmb_cwsi_mode is not None:
                self.w_cwsi_manual_row.setVisible(cwsi_on and self.cmb_cwsi_mode.currentIndex() == 1)
        self._update_run_button_state()

    def _build_precomputed_section(self, body_lay):
        grp_r = QGroupBox("Configuração do Índice / Raster Já Processado")
        grp_r.setStyleSheet(step_box_stylesheet("#157006", self._dark))
        fl = QFormLayout(grp_r)
        fl.setSpacing(6)

        self.txt_ready_metric_name = QLineEdit()
        init_nm = self.ready_metric_name
        if not init_nm and self.raster_source is not None and hasattr(self.raster_source, "name"):
            init_nm = infer_metric_name_from_layer(self.raster_source.name())
        self.txt_ready_metric_name.setText(init_nm)
        self.txt_ready_metric_name.setPlaceholderText("Automático pelo nome da camada (ex.: NDVI, CHM)")
        fl.addRow("Nome curto da variável:", self.txt_ready_metric_name)

        if self.ctx["show_band_selector"]:
            self.spn_ready_band = QSpinBox()
            self.spn_ready_band.setRange(1, max(1, int(self.ctx["band_count"])))
            self.spn_ready_band.setValue(1)
            fl.addRow("Número da banda analítica:", self.spn_ready_band)

        body_lay.addWidget(grp_r)

        # Outros rasters contínuos de 1 banda no projeto para lote opcional
        extra_candidates = self._find_other_continuous_rasters()
        if extra_candidates:
            grp_batch = QGroupBox("Incluir Outros Rasters Prontos no Mesmo Lote (Opcional)")
            grp_batch.setStyleSheet(step_box_stylesheet("#373A68", self._dark))
            bl = QVBoxLayout(grp_batch)
            bl.setSpacing(4)
            self.extra_ready_checks = []
            for rl in extra_candidates:
                inferred = infer_metric_name_from_layer(rl.name())
                chk = QCheckBox(f"{rl.name()}  ({inferred})")
                chk.setChecked(False)
                chk.toggled.connect(self._sync_ready_batch_state)
                self.extra_ready_checks.append((chk, rl))
                bl.addWidget(chk)
            body_lay.addWidget(grp_batch)

        grp_opt = QGroupBox("Classificação em Zonas e Paleta")
        grp_opt.setStyleSheet(step_box_stylesheet("#2E7D32", self._dark))
        ol = QVBoxLayout(grp_opt)
        ol.setSpacing(5)
        self.chk_invert_ramp = QCheckBox(
            "Inverter paleta de cores (menor valor = verde / melhor, ex.: CWSI, estresse)"
        )
        nm_up = (init_nm or "").upper()
        self.chk_invert_ramp.setChecked(("CWSI" in nm_up) or ("TEMP" in nm_up))
        ol.addWidget(self.chk_invert_ramp)

        self.chk_ready_otsu = QCheckBox(
            "Aplicar corte de fundo/solo por Otsu sobre o próprio índice"
        )
        self.chk_ready_otsu.setChecked(False)
        ol.addWidget(self.chk_ready_otsu)
        body_lay.addWidget(grp_opt)

        if self.ctx["show_spatial_filters"]:
            self._build_spatial_filter_group(body_lay)

        if self.ctx["show_plot_metrics"]:
            self.chk_adv_metrics = QCheckBox("Calcular percentis P10, P90 e Índice de Uniformidade (IUD%) por talhão / parcela")
            self.chk_adv_metrics.setChecked(True)
            body_lay.addWidget(self.chk_adv_metrics)

    def _find_other_continuous_rasters(self):
        out = []
        primary_id = self.raster_source.id() if (self.raster_source is not None and hasattr(self.raster_source, "id")) else None
        try:
            for lyr in QgsProject.instance().mapLayers().values():
                if not isinstance(lyr, QgsRasterLayer) or not lyr.isValid():
                    continue
                if primary_id and lyr.id() == primary_id:
                    continue
                if lyr.bandCount() == 1:
                    out.append(lyr)
        except Exception:
            pass
        return out

    def _sync_ready_batch_state(self):
        if self.txt_ready_metric_name is None:
            return
        any_extra = any(chk.isChecked() for chk, _rl in self.extra_ready_checks)
        self.txt_ready_metric_name.setEnabled(not any_extra)
        if any_extra:
            self.txt_ready_metric_name.setToolTip(
                "Em lote com múltiplos rasters prontos, cada camada usa automaticamente seu nome curto inferido."
            )
        else:
            self.txt_ready_metric_name.setToolTip("")

    # ------------------------------------------------------------------
    # Validação, Montagem de Parâmetros e Execução
    # ------------------------------------------------------------------

    def _update_run_button_state(self):
        if not hasattr(self, "btn_run") or self.btn_run is None:
            return
        if self._running:
            self.btn_run.setEnabled(False)
            return

        if self.pipeline_mode == "spectral":
            n_checked = sum(1 for chk in self.idx_checks.values() if chk.isChecked())
            has_extra = bool(self.txt_extra_indices and self.txt_extra_indices.text().strip())
            if self.lbl_idx_count is not None:
                if n_checked == 0 and not has_extra:
                    self.lbl_idx_count.setText("Nenhum índice marcado — marque ao menos 1 para executar.")
                    self.lbl_idx_count.setStyleSheet("color: #C62828; font-size: 8.4pt; font-weight: bold;")
                else:
                    self.lbl_idx_count.setText(f"Selecionados para cálculo: {n_checked} índice(s)")
                    self.lbl_idx_count.setStyleSheet("color: #1B5E20; font-size: 8.4pt; font-weight: bold;")
            self.btn_run.setEnabled(n_checked > 0 or has_extra)
        elif self.pipeline_mode == "thermal":
            ok_t = bool(
                (self.chk_calc_temp_c and self.chk_calc_temp_c.isChecked())
                or (self.chk_calc_cwsi and self.chk_calc_cwsi.isChecked())
            )
            self.btn_run.setEnabled(ok_t)
        else:
            self.btn_run.setEnabled(True)

    def _browse_output_dir(self):
        chosen = QFileDialog.getExistingDirectory(
            self,
            "Selecionar Pasta de Resultados — GEMAP SR1",
            self.txt_out_dir.text().strip() or "",
        )
        if chosen:
            self.txt_out_dir.setText(chosen)
            QSettings("GEMAP_Unioeste", "GEMAP_SR1").setValue("last_output_folder", chosen)

    def _open_last_output_dir(self):
        p = self.last_output_dir or self.txt_out_dir.text().strip()
        if p and os.path.isdir(p):
            QDesktopServices.openUrl(QUrl.fromLocalFile(p))

    def build_parameters(self, out_dir=None):
        """Constrói exatamente (alg_id, params) respeitando estritamente o que está marcado."""
        out_path = str(out_dir if out_dir is not None else self.txt_out_dir.text()).strip()
        common_base = {
            "IMG_DATE": self.img_date_ddmmaa,
            "USE_EDGE_BUFFER": self.use_edge_buffer,
            "EDGE_BUFFER_DIST": self.edge_buffer_dist,
            "GROUP_OUTPUTS": self.group_outputs,
            "EXPORT_XLSX": bool(self.chk_export_xlsx.isChecked()) if self.chk_export_xlsx is not None else False,
        }
        if out_path:
            common_base["OUTPUT_FOLDER"] = out_path
        if self.has_plot_layer:
            common_base["INPUT_SHAPE"] = self.shape_layer.id()

        if self.pipeline_mode == "spectral":
            params = dict(common_base)
            params["CROP_PROFILE"] = self.profile_code
            params["SENSOR_PRESET"] = 2 if self.ctx["is_orbital_s2"] else self.sensor_preset
            params["STD_MULTIPLIER"] = self.k_std
            params["CALC_ADVANCED_METRICS"] = bool(self.chk_adv_metrics.isChecked()) if self.chk_adv_metrics else False

            if self.input_mode == "bands_folder":
                params["INPUT_BANDS_SOURCE"] = str(self.raster_source or "").strip()
            elif self.raster_source is not None and hasattr(self.raster_source, "id"):
                params["INPUT_RASTER"] = self.raster_source.id()

            if self.ctx["show_custom_band_mapping"] and self.band_spins:
                params["BAND_R"] = int(self.band_spins["R"].value())
                params["BAND_G"] = int(self.band_spins["G"].value())
                params["BAND_B"] = int(self.band_spins["B"].value())
                params["BAND_NIR"] = int(self.band_spins["NIR"].value())
                params["BAND_RE"] = int(self.band_spins["RE"].value())

            # Apenas os índices efetivamente marcados recebem True
            for idx_nm in ALL_INDICES_LIST:
                chk = self.idx_checks.get(idx_nm)
                params[f"CALC_{idx_nm}"] = bool(chk.isChecked()) if chk is not None else False

            params["EXTRA_INDICES"] = self.txt_extra_indices.text().strip() if self.txt_extra_indices else ""

            # Isolamento estrito Drone vs Sentinel-2
            params["BOA_OFFSET_MODE"] = int(self.cmb_boa_mode.currentIndex()) if self.cmb_boa_mode is not None else 2
            params["APPLY_SCL_MASK"] = bool(self.chk_apply_scl.isChecked()) if self.chk_apply_scl is not None else False

            rem_soil = bool(self.chk_remove_soil.isChecked()) if self.chk_remove_soil else False
            params["REMOVE_SOIL"] = rem_soil
            mask_nm = self.cmb_mask_index.currentData() if (self.cmb_mask_index and self.cmb_mask_index.count() > 0) else "EXGR"
            params["MASK_INDEX"] = ALL_INDICES_LIST.index(mask_nm) if mask_nm in ALL_INDICES_LIST else 4

            if self.manual_bounds is not None:
                params["USE_MANUAL_BOUNDS"] = True
                params["MANUAL_LOW_THR"] = float(self.manual_bounds[0])
                params["MANUAL_HIGH_THR"] = float(self.manual_bounds[1])
            else:
                params["USE_MANUAL_BOUNDS"] = False

            if self.cmb_filter_mode is not None:
                params["FILTER_MODE"] = int(self.cmb_filter_mode.currentIndex())
                params["MEDIAN_KERNEL"] = int(self.spn_median_kernel.value())
                params["SIEVE_PIXELS"] = int(self.spn_sieve_pixels.value())
            else:
                params["FILTER_MODE"] = 3
                params["MEDIAN_KERNEL"] = 3
                params["SIEVE_PIXELS"] = 2

            return "gemap_sr1:unified_pipeline", params

        if self.pipeline_mode == "weeds":
            params = dict(common_base)
            params["SENSOR_PRESET"] = self.sensor_preset
            if self.input_mode == "bands_folder":
                params["INPUT_BANDS_SOURCE"] = str(self.raster_source or "").strip()
            elif self.raster_source is not None and hasattr(self.raster_source, "id"):
                params["INPUT_RASTER"] = self.raster_source.id()

            if self.ctx["show_custom_band_mapping"] and self.band_spins:
                params["BAND_R"] = int(self.band_spins["R"].value())
                params["BAND_G"] = int(self.band_spins["G"].value())
                params["BAND_B"] = int(self.band_spins["B"].value())
                params["BAND_NIR"] = int(self.band_spins["NIR"].value())
                params["BAND_RE"] = int(self.band_spins["RE"].value())

            w_nm = self.cmb_weed_index.currentData() if (self.cmb_weed_index and self.cmb_weed_index.count() > 0) else "EXGR"
            params["MASK_INDEX"] = ALL_INDICES_LIST.index(w_nm) if w_nm in ALL_INDICES_LIST else 4
            params["WEED_MIN_CM2"] = float(self.spn_weed_min_cm2.value())
            params["WEED_MAX_M2"] = float(self.spn_weed_max_m2.value())
            params["CALC_FCV"] = bool(self.chk_weed_fcv.isChecked()) if self.chk_weed_fcv else False
            return "gemap_sr1:weeds_pipeline", params

        if self.pipeline_mode == "thermal":
            params = dict(common_base)
            if self.raster_source is not None and hasattr(self.raster_source, "id"):
                params["INPUT_THERMAL"] = self.raster_source.id()
            params["THERMAL_BAND"] = int(self.spn_thermal_band.value()) if self.spn_thermal_band else 1
            params["CONVERSION_MODE"] = int(self.cmb_conv_mode.currentIndex())
            params["SCALE_FACTOR"] = float(self.spn_gain.value())
            params["OFFSET_VALUE"] = float(self.spn_offset.value())
            params["CALC_TEMP_C"] = bool(self.chk_calc_temp_c.isChecked())
            params["CALC_CWSI"] = bool(self.chk_calc_cwsi.isChecked())
            params["CWSI_MODE"] = int(self.cmb_cwsi_mode.currentIndex())
            params["T_WET_MANUAL"] = float(self.spn_twet.value())
            params["T_DRY_MANUAL"] = float(self.spn_tdry.value())
            params["CALC_ADVANCED_METRICS"] = bool(self.chk_adv_metrics.isChecked()) if self.chk_adv_metrics else False
            params["STD_MULTIPLIER"] = self.k_std

            if self.manual_bounds is not None:
                params["USE_MANUAL_BOUNDS"] = True
                params["MANUAL_LOW_THR"] = float(self.manual_bounds[0])
                params["MANUAL_HIGH_THR"] = float(self.manual_bounds[1])
            else:
                params["USE_MANUAL_BOUNDS"] = False

            if self.cmb_filter_mode is not None:
                params["FILTER_MODE"] = int(self.cmb_filter_mode.currentIndex())
                params["MEDIAN_KERNEL"] = int(self.spn_median_kernel.value())
                params["SIEVE_PIXELS"] = int(self.spn_sieve_pixels.value())
            else:
                params["FILTER_MODE"] = 3
                params["MEDIAN_KERNEL"] = 3
                params["SIEVE_PIXELS"] = 2

            return "gemap_sr1:dji_thermal_pipeline", params

        # precomputed_index (02D)
        params = dict(common_base)
        if self.raster_source is not None and hasattr(self.raster_source, "id"):
            params["INPUT_RASTER"] = self.raster_source.id()
        extra_ids = [rl.id() for chk, rl in self.extra_ready_checks if chk.isChecked()]
        if extra_ids:
            params["INPUT_RASTERS_MULTI"] = extra_ids
        params["METRIC_NAME"] = self.txt_ready_metric_name.text().strip() if (self.txt_ready_metric_name and not extra_ids) else ""
        params["BAND_NUMBER"] = int(self.spn_ready_band.value()) if self.spn_ready_band else 1
        params["INVERT_COLOR_RAMP"] = bool(self.chk_invert_ramp.isChecked()) if self.chk_invert_ramp else False
        params["APPLY_OTSU_MASK"] = bool(self.chk_ready_otsu.isChecked()) if self.chk_ready_otsu else False
        params["CALC_ADVANCED_METRICS"] = bool(self.chk_adv_metrics.isChecked()) if self.chk_adv_metrics else False
        params["STD_MULTIPLIER"] = self.k_std

        if self.manual_bounds is not None:
            params["USE_MANUAL_BOUNDS"] = True
            params["MANUAL_LOW_THR"] = float(self.manual_bounds[0])
            params["MANUAL_HIGH_THR"] = float(self.manual_bounds[1])
        else:
            params["USE_MANUAL_BOUNDS"] = False

        if self.cmb_filter_mode is not None:
            params["FILTER_MODE"] = int(self.cmb_filter_mode.currentIndex())
            params["MEDIAN_KERNEL"] = int(self.spn_median_kernel.value())
            params["SIEVE_PIXELS"] = int(self.spn_sieve_pixels.value())
        else:
            params["FILTER_MODE"] = 3
            params["MEDIAN_KERNEL"] = 3
            params["SIEVE_PIXELS"] = 2

        return "gemap_sr1:precomputed_index_pipeline", params

    def _open_classic_mode(self):
        alg_id, params = self.build_parameters()
        self.reject()
        if callable(self.on_open_classic_processing):
            self.on_open_classic_processing(alg_id, params)

    def _on_cancel_clicked(self):
        if self._running and self._active_feedback is not None:
            self._active_feedback.cancel()
            self.txt_log.append("<b style='color:#E65100;'>Cancelamento solicitado pelo usuário...</b>")
        else:
            self.reject()

    def _create_processing_context(self, fb):
        try:
            from processing.tools import dataobjects
            return dataobjects.createContext(fb)
        except Exception:
            ctx = QgsProcessingContext()
            ctx.setProject(QgsProject.instance())
            ctx.setFeedback(fb)
            return ctx

    def _finish_execution(self, ok, results, alg, ctx, fb, params, out_dir):
        try:
            if ok and not self.group_outputs:
                try:
                    from processing.gui.Postprocessing import handleAlgorithmResults
                    handleAlgorithmResults(alg, ctx, fb, params)
                except Exception:
                    pass
        finally:
            self._running = False
            self._active_feedback = None
            self._active_task = None
            self._active_ctx = None
            self._active_alg = None
            self._active_params = None
            self.btn_classic.setEnabled(True)
            self._update_run_button_state()

        if ok:
            self.last_results = results or {}
            self.last_output_dir = out_dir
            self.pbar.setValue(100)
            fb.pushInfo(f"Processamento concluído com sucesso! Saídas gravadas em: {out_dir}")
            self.btn_open_folder.setVisible(True)
            self.btn_cancel.setText("Fechar")
            if self.iface and self.iface.messageBar():
                mb = self.iface.messageBar()
                getattr(mb, "pushSuccess", mb.pushInfo)(
                    PLUGIN_TITLE,
                    f"Processamento concluído. Resultados salvos em {out_dir}.",
                )
        else:
            if fb.isCanceled():
                fb.pushWarning("Execução cancelada pelo usuário.")
            self.btn_cancel.setText("Voltar")

    def run_synchronously(self, out_dir):
        """Executa o algoritmo de forma síncrona (sem dupla execução) para testes e fallback."""
        os.makedirs(out_dir, exist_ok=True)
        alg_id, params = self.build_parameters(out_dir=out_dir)
        alg = QgsApplication.processingRegistry().createAlgorithmById(alg_id)
        if alg is None:
            raise RuntimeError(f"Algoritmo '{alg_id}' indisponível no Processing.")
        fb = _ContextualGuiFeedback(self.pbar, self.txt_log)
        ctx = self._create_processing_context(fb)
        try:
            from processing.gui.AlgorithmExecutor import execute as _exec_alg
        except ImportError:
            _exec_alg = None
        if _exec_alg is not None:
            ok, results = _exec_alg(alg, params, context=ctx, feedback=fb)
        else:
            results, ok = alg.run(params, ctx, fb)
        self._finish_execution(bool(ok), results, alg, ctx, fb, params, out_dir)
        return bool(ok), results

    def _on_run_clicked(self):
        out_dir = self.txt_out_dir.text().strip()
        if not out_dir:
            self._browse_output_dir()
            out_dir = self.txt_out_dir.text().strip()
            if not out_dir:
                return
        os.makedirs(out_dir, exist_ok=True)
        QSettings("GEMAP_Unioeste", "GEMAP_SR1").setValue("last_output_folder", out_dir)

        alg_id, params = self.build_parameters(out_dir=out_dir)
        alg = QgsApplication.processingRegistry().createAlgorithmById(alg_id)
        if alg is None:
            QMessageBox.critical(self, "GEMAP SR1", f"Algoritmo '{alg_id}' indisponível no Processing.")
            return

        self._running = True
        self.pbar.setValue(0)
        self.pbar.setVisible(True)
        self.txt_log.clear()
        self.txt_log.setVisible(True)
        self.btn_run.setEnabled(False)
        self.btn_classic.setEnabled(False)
        self.btn_cancel.setText("Cancelar")
        QApplication.processEvents()

        fb = _ContextualGuiFeedback(self.pbar, self.txt_log)
        ctx = self._create_processing_context(fb)
        self._active_feedback = fb
        self._active_ctx = ctx
        self._active_alg = alg
        self._active_params = params
        self._active_out_dir = out_dir
        fb.pushInfo(f"Iniciando {alg.displayName()}...")

        # Execução assíncrona via QgsProcessingAlgRunnerTask (não congela o QGIS)
        tm = QgsApplication.taskManager()
        if tm is not None and QgsProcessingAlgRunnerTask is not None:
            try:
                task = QgsProcessingAlgRunnerTask(alg, params, ctx, fb)
                self._active_task = task

                def _on_done(successful, results_dict):
                    self._finish_execution(
                        bool(successful),
                        results_dict,
                        alg,
                        ctx,
                        fb,
                        params,
                        out_dir,
                    )

                task.executed.connect(_on_done)
                tm.addTask(task)
                return
            except Exception as exc_async:
                fb.pushWarning(f"Fallback para execução síncrona ({exc_async}).")

        # Fallback síncrono limpo (sem dupla execução em caso de erro interno do algoritmo)
        ok = False
        results = {}
        try:
            try:
                from processing.gui.AlgorithmExecutor import execute as _exec_alg
            except ImportError:
                _exec_alg = None
            if _exec_alg is not None:
                ok, results = _exec_alg(alg, params, context=ctx, feedback=fb)
            else:
                results, ok = alg.run(params, ctx, fb)
        except Exception as exc:
            fb.reportError(str(exc))
            ok = False
        self._finish_execution(bool(ok), results, alg, ctx, fb, params, out_dir)
