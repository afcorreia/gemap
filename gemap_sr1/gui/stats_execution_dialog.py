# -*- coding: utf-8 -*-
"""Assistente Contextual de Estatística e Relatórios (Talhões, Séries Temporais e Experimento Quali/Quant) — GEMAP SR1 v0.50.0."""
import os
import processing
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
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
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from qgis.core import (
    QgsApplication,
    QgsProcessingAlgRunnerTask,
    QgsProcessingContext,
    QgsProcessingFeedback,
    QgsProject,
)
from qgis.gui import QgsMapLayerComboBox

from ..core.layer_group_ops import list_project_time_series_candidates
from ..core.qt_compat import (
    FRAME_NO_FRAME,
    LAYER_FILTER_VECTOR,
    load_project_setting,
    save_project_setting,
)
from ..core.raster_ops import normalize_img_date_ddmmaa
from ..core.report_bundle import (
    load_persisted_study_metadata,
    save_persisted_study_metadata,
)
from ..core.stats_ops import STRUCTURAL_NON_RESPONSE_FIELDS
from ..core.vector_ops import (
    DOSE_UNIT_PRESETS,
    infer_treatment_nature_from_layer,
    infer_vector_area_mode,
)
from ..core.version import INSTITUTION_SHORT, PLUGIN_TITLE
from ..core.workflow_specs import INDEX_LABELS_PT, resolve_index_technical_info
from ..processing.algorithms import EXPERIMENTAL_DESIGNS_LIST
from .styles import action_btn_stylesheet, is_dark_theme, step_box_stylesheet


_MODE_META = {
    "talhoes": {
        "title": "3A. Análise de Talhões Comerciais (Padrão — Sem ANOVA)",
        "alg_id": "gemap_sr1:field_plot_stats_pipeline",
        "accent": "#2E4053",
    },
    "series": {
        "title": "3B. Séries Temporais Multi-Datas (Talhões / Experimentos)",
        "alg_id": "gemap_sr1:time_series_pipeline",
        "accent": "#5B2C6F",
    },
    "experimental": {
        "title": "3C. Estatística Experimental (DIC / DBC / DQL / Fatorial / Split-Plot + Regressão)",
        "alg_id": "gemap_sr1:stats_graphics_pipeline",
        "accent": "#00695C",
    },
}


class GemapStatsExecutionDialog(QDialog):
    """Diálogo contextual para configurar e executar análises de Talhões, Séries Temporais e Experimentos."""

    def __init__(
        self,
        mode_key="talhoes",
        iface=None,
        initial_layer=None,
        img_date_ddmmaa="",
        k_std=0.5,
        on_open_classic_processing=None,
        parent=None,
    ):
        super().__init__(parent or (iface.mainWindow() if iface else None))
        self.mode_key = mode_key if mode_key in _MODE_META else "talhoes"
        self.meta = _MODE_META[self.mode_key]
        self.iface = iface
        self.initial_layer = initial_layer
        self._current_layer = initial_layer if (initial_layer is not None and initial_layer.isValid()) else None
        self.img_date_ddmmaa = str(img_date_ddmmaa or "").strip()
        self.k_std = float(k_std)
        self.on_open_classic_processing = on_open_classic_processing
        self._dark = is_dark_theme(self)
        self.last_results = None
        self._active_task = None
        self._active_feedback = None
        self._active_context = None
        self.var_checks = {}

        # Estado específico de Séries Temporais
        self._ts_extra_uris = []
        self._ts_candidates = []
        self._ts_row_entries = []
        self._ts_loading = False

        self.setWindowTitle(f"{PLUGIN_TITLE} — {self.meta['title']}")
        self.resize(780, 720 if self.mode_key == "series" else 680)
        self._build_ui()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setSpacing(8)

        hdr = QFrame()
        hdr.setStyleSheet(
            f"QFrame {{ background-color: {self.meta['accent']}; border-bottom: 3px solid #B0284B; "
            f"border-radius: 6px; padding: 8px; }}"
        )
        hlay = QVBoxLayout(hdr)
        hlay.setSpacing(2)
        lbl_t = QLabel(self.meta["title"])
        lbl_t.setStyleSheet("color: #FFFFFF; font-weight: bold; font-size: 11pt; border: none;")
        lbl_s = QLabel(
            "Produto canônico: JSON estruturado + PDF Cartográfico 300 DPI (Compositor QGIS). "
            "Exportações .xlsx e .R são opcionais (desativadas por padrão)."
        )
        lbl_s.setWordWrap(True)
        lbl_s.setStyleSheet("color: #E8EAF6; font-size: 8.5pt; border: none;")
        hlay.addWidget(lbl_t)
        hlay.addWidget(lbl_s)
        root.addWidget(hdr)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        if FRAME_NO_FRAME is not None:
            scroll.setFrameShape(FRAME_NO_FRAME)
        body = QWidget()
        blay = QVBoxLayout(body)
        blay.setSpacing(8)

        # 1. Fonte de dados e Delineamento / Modalidade
        grp_cfg = QGroupBox("1. Dados de Entrada e Configuração Estatística")
        grp_cfg.setStyleSheet(step_box_stylesheet(self.meta["accent"], self._dark))
        cfg_lay = QVBoxLayout(grp_cfg)

        self.cmb_layer = None
        self.lbl_mode_hint = None
        self.cmb_design = None
        self.cmb_alpha = None
        self.cmb_treat = None
        self.cmb_block = None
        self.cmb_row = None
        self.cmb_col = None
        self.cmb_fa = None
        self.cmb_fb = None
        self.row_treat = None
        self.row_block = None
        self.row_row = None
        self.row_col = None
        self.row_fa = None
        self.row_fb = None
        self.lbl_fa = None
        self.lbl_fb = None
        self.lbl_quant_badge = None
        self.cmb_trat_nature = None
        self.cmb_max_poly = None
        self.cmb_dose_unit = None
        self.cmb_fa_nature = None
        self.cmb_fb_nature = None
        self.row_trat_nature = None
        self.row_max_poly = None
        self.row_dose_unit = None
        self.row_fa_nature = None
        self.row_fb_nature = None
        self.cmb_talhao_mode = None
        self.cmb_field_id = None
        self.spn_k_std = None
        self.row_k_std = None
        self.chk_talhao_spatial_sub = None
        self.chk_talhao_ml_patterns = None
        self.cmb_talhao_ml_k = None
        self.row_ml_k = None

        # Controles de Séries Temporais (3B)
        self.cmb_ts_mode = None
        self.cmb_ts_index = None
        self.tbl_ts_layers = None
        self.lbl_ts_hint = None
        self.cmb_ts_id = None
        self.w_ts_exp_box = None
        self.cmb_ts_treat = None
        self.cmb_ts_exp_design = None
        self.row_ts_block = None
        self.cmb_ts_block = None
        self.chk_ts_spatial_grid = None
        self.chk_ts_diff_raster = None
        self.chk_ts_persistent_patches = None

        self.grp_vars = None
        self.vars_grid = None

        if self.mode_key in ("experimental", "talhoes"):
            form_top = QFormLayout()
            self.cmb_layer = QgsMapLayerComboBox()
            self.cmb_layer.setFilters(LAYER_FILTER_VECTOR)
            if self.initial_layer is not None and self.initial_layer.isValid():
                self.cmb_layer.setLayer(self.initial_layer)
            form_top.addRow("Camada Vetorial:", self.cmb_layer)

            self.lbl_mode_hint = QLabel("")
            self.lbl_mode_hint.setWordWrap(True)
            self.lbl_mode_hint.setStyleSheet("font-size: 8.3pt; color: #E65100; font-weight: bold;")
            self.lbl_mode_hint.setVisible(False)
            cfg_lay.addLayout(form_top)
            cfg_lay.addWidget(self.lbl_mode_hint)

        if self.mode_key == "experimental":
            f_exp = QFormLayout()
            self.cmb_design = QComboBox()
            for lbl in EXPERIMENTAL_DESIGNS_LIST:
                self.cmb_design.addItem(lbl)
            self.cmb_design.setCurrentIndex(1)
            f_exp.addRow("Delineamento:", self.cmb_design)

            self.cmb_alpha = QComboBox()
            self.cmb_alpha.addItems(["5% (α = 0,05)", "1% (α = 0,01)"])
            f_exp.addRow("Significância (α):", self.cmb_alpha)
            cfg_lay.addLayout(f_exp)

            self.cmb_treat = QComboBox()
            self.cmb_block = QComboBox()
            self.cmb_row = QComboBox()
            self.cmb_col = QComboBox()
            self.cmb_fa = QComboBox()
            self.cmb_fb = QComboBox()

            self.row_treat, _ = self._make_labeled_row("Coluna de Tratamento:", self.cmb_treat)
            self.row_block, _ = self._make_labeled_row("Coluna de Bloco / Repetição:", self.cmb_block)
            self.row_row, _ = self._make_labeled_row("Coluna de Linha (DQL):", self.cmb_row)
            self.row_col, _ = self._make_labeled_row("Coluna de Coluna (DQL):", self.cmb_col)
            self.row_fa, self.lbl_fa = self._make_labeled_row("Coluna Fator A:", self.cmb_fa)
            self.row_fb, self.lbl_fb = self._make_labeled_row("Coluna Fator B:", self.cmb_fb)
            for rw in (self.row_treat, self.row_block, self.row_row, self.row_col, self.row_fa, self.row_fb):
                cfg_lay.addWidget(rw)

            # Controles v0.50.0: Natureza dos Tratamentos & Regressão Polinomial
            self.lbl_quant_badge = QLabel("")
            self.lbl_quant_badge.setWordWrap(True)
            self.lbl_quant_badge.setStyleSheet(
                "QLabel { background-color: #E8F5E9; color: #1B5E20; border: 1px solid #A5D6A7; "
                "border-radius: 4px; padding: 4px 8px; font-size: 8.2pt; font-weight: bold; }"
            )
            self.lbl_quant_badge.setVisible(False)
            cfg_lay.addWidget(self.lbl_quant_badge)

            self.cmb_trat_nature = QComboBox()
            self.cmb_trat_nature.addItems([
                "Automático (detectar camada)",
                "Qualitativo (Tukey-Kramer)",
                "Quantitativo (Regressão Polinomial)",
            ])
            self.cmb_trat_nature.currentIndexChanged.connect(self._update_design_visibility)

            self.cmb_fa_nature = QComboBox()
            self.cmb_fa_nature.addItems(["Automático", "Qualitativo", "Quantitativo"])
            self.cmb_fa_nature.currentIndexChanged.connect(self._update_design_visibility)

            self.cmb_fb_nature = QComboBox()
            self.cmb_fb_nature.addItems(["Automático", "Qualitativo", "Quantitativo"])
            self.cmb_fb_nature.currentIndexChanged.connect(self._update_design_visibility)

            self.cmb_max_poly = QComboBox()
            self.cmb_max_poly.addItems([
                "Automático (até 3º grau)",
                "Linear (1º grau)",
                "Quadrático (2º grau)",
                "Cúbico (3º grau)",
            ])

            self.cmb_dose_unit = QComboBox()
            self.cmb_dose_unit.setEditable(True)
            self.cmb_dose_unit.addItems(DOSE_UNIT_PRESETS)
            self.cmb_dose_unit.setToolTip("Opcional: sobrescreve a unidade detectada na camada (ex.: kg/ha, L/ha, mL/L)")

            self.row_trat_nature, _ = self._make_labeled_row("Natureza da Análise:", self.cmb_trat_nature)
            self.row_fa_nature, _ = self._make_labeled_row("Natureza do Fator A:", self.cmb_fa_nature)
            self.row_fb_nature, _ = self._make_labeled_row("Natureza do Fator B:", self.cmb_fb_nature)
            self.row_max_poly, _ = self._make_labeled_row("Grau Máximo (Regressão):", self.cmb_max_poly)
            self.row_dose_unit, _ = self._make_labeled_row("Unidade da Dose (opcional):", self.cmb_dose_unit)
            for rw in (self.row_trat_nature, self.row_fa_nature, self.row_fb_nature, self.row_max_poly, self.row_dose_unit):
                cfg_lay.addWidget(rw)

            self.cmb_design.currentIndexChanged.connect(self._update_design_visibility)
            self.cmb_layer.layerChanged.connect(self._on_vector_layer_changed)
            self.cmb_treat.currentIndexChanged.connect(self._refresh_quant_badge)
            self.cmb_fa.currentIndexChanged.connect(self._refresh_quant_badge)
            self.cmb_fb.currentIndexChanged.connect(self._refresh_quant_badge)

        elif self.mode_key == "talhoes":
            f_tal = QFormLayout()
            self.cmb_talhao_mode = QComboBox()
            self.cmb_talhao_mode.addItems([
                "Dentro de Cada Talhão (Zonas, IUD% e Gradiente)",
                "Comparação Entre Talhões (Welch / Mann-Whitney / Kruskal-Wallis)",
            ])
            f_tal.addRow("Modalidade:", self.cmb_talhao_mode)

            self.cmb_field_id = QComboBox()
            f_tal.addRow("Identificador do Talhão:", self.cmb_field_id)
            cfg_lay.addLayout(f_tal)

            self.spn_k_std = QDoubleSpinBox()
            self.spn_k_std.setRange(0.1, 3.0)
            self.spn_k_std.setSingleStep(0.1)
            self.spn_k_std.setValue(self.k_std)
            self.row_k_std, _ = self._make_labeled_row("Multiplicador DP (k) das Zonas:", self.spn_k_std)
            cfg_lay.addWidget(self.row_k_std)

            self.chk_talhao_spatial_sub = QCheckBox(
                "Subamostragem espacial intra-talhão (habilita inferência e boxplots em N=1 com raster)"
            )
            self.chk_talhao_spatial_sub.setChecked(True)
            cfg_lay.addWidget(self.chk_talhao_spatial_sub)

            self.chk_talhao_ml_patterns = QCheckBox(
                "Zonas de Manejo (K-Means++) e Detecção de Manchas (Gi*)"
            )
            self.chk_talhao_ml_patterns.setChecked(True)
            cfg_lay.addWidget(self.chk_talhao_ml_patterns)

            self.cmb_talhao_ml_k = QComboBox()
            self.cmb_talhao_ml_k.addItems([
                "Auto (Silhouette)",
                "2 Zonas",
                "3 Zonas",
                "4 Zonas",
                "5 Zonas",
            ])
            self.row_ml_k, _ = self._make_labeled_row("Nº de Zonas ML (K-Means++):", self.cmb_talhao_ml_k)
            cfg_lay.addWidget(self.row_ml_k)
            self.chk_talhao_ml_patterns.toggled.connect(self.row_ml_k.setVisible)

            self.cmb_talhao_mode.currentIndexChanged.connect(
                lambda idx: self.row_k_std.setVisible(idx == 0)
            )
            self.cmb_layer.layerChanged.connect(self._on_vector_layer_changed)

        else:
            # Séries Temporais (3B) — Seleção guiada por Índice + Camadas do Complemento + Modo Talhões como padrão
            f_ts_top = QFormLayout()
            self.cmb_ts_mode = QComboBox()
            self.cmb_ts_mode.addItems([
                "Talhões Comerciais / Áreas de Manejo (Padrão — Sem Delineamento)",
                "Experimento Multi-Datas (Curvas por Tratamento + ANOVA da AACVV)",
            ])
            self.cmb_ts_mode.setCurrentIndex(0)
            self.cmb_ts_mode.currentIndexChanged.connect(self._on_ts_mode_changed)
            f_ts_top.addRow("Modo da Análise:", self.cmb_ts_mode)

            self.cmb_ts_index = QComboBox()
            self.cmb_ts_index.currentIndexChanged.connect(self._on_ts_index_changed)
            f_ts_top.addRow("Índice Analisado:", self.cmb_ts_index)
            cfg_lay.addLayout(f_ts_top)

            lbl_tbl = QLabel(
                "Camadas geradas pelo complemento (marque 2 ou mais datas; clique na coluna Data para editar se necessário):"
            )
            lbl_tbl.setWordWrap(True)
            lbl_tbl.setStyleSheet("font-weight: bold; font-size: 8.4pt; margin-top: 4px;")
            cfg_lay.addWidget(lbl_tbl)

            self.tbl_ts_layers = QTableWidget(0, 5)
            self.tbl_ts_layers.setHorizontalHeaderLabels(
                ["Usar", "Camada do Complemento", "Data (DD/MM/AAAA)", "Feições", "Raster"]
            )
            self.tbl_ts_layers.setMinimumHeight(145)
            self.tbl_ts_layers.setMaximumHeight(210)
            hdr_h = self.tbl_ts_layers.horizontalHeader()
            hdr_h.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
            hdr_h.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
            hdr_h.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
            hdr_h.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
            hdr_h.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
            cfg_lay.addWidget(self.tbl_ts_layers)

            ts_btns = QHBoxLayout()
            btn_add_ts = QPushButton("+ Adicionar Camada (.gpkg / .shp)...")
            btn_add_ts.setToolTip("Selecionar camadas vetoriais geradas pelo GEMAP em outras pastas de voo")
            btn_add_ts.clicked.connect(self._browse_add_series_files)
            btn_ref_ts = QPushButton("Atualizar do Projeto")
            btn_ref_ts.clicked.connect(self._reload_ts_candidates)
            btn_ts_all = QPushButton("Marcar Todas")
            btn_ts_all.clicked.connect(lambda: self._set_all_ts_layers(True))
            btn_ts_none = QPushButton("Desmarcar Todas")
            btn_ts_none.clicked.connect(lambda: self._set_all_ts_layers(False))
            ts_btns.addWidget(btn_add_ts)
            ts_btns.addWidget(btn_ref_ts)
            ts_btns.addStretch()
            ts_btns.addWidget(btn_ts_all)
            ts_btns.addWidget(btn_ts_none)
            cfg_lay.addLayout(ts_btns)

            self.lbl_ts_hint = QLabel("")
            self.lbl_ts_hint.setWordWrap(True)
            self.lbl_ts_hint.setStyleSheet("font-size: 8.2pt; color: #37474F;")
            cfg_lay.addWidget(self.lbl_ts_hint)

            f_ts_id = QFormLayout()
            self.cmb_ts_id = QComboBox()
            f_ts_id.addRow("Identificador do Talhão / Unidade:", self.cmb_ts_id)
            cfg_lay.addLayout(f_ts_id)

            # Caixa exclusiva do Modo Experimental (oculta por padrão!)
            self.w_ts_exp_box = QWidget()
            exp_ts_lay = QVBoxLayout(self.w_ts_exp_box)
            exp_ts_lay.setContentsMargins(0, 4, 0, 0)
            exp_ts_lay.setSpacing(4)
            self.cmb_ts_treat = QComboBox()
            self.cmb_ts_exp_design = QComboBox()
            self.cmb_ts_exp_design.addItems([
                "DIC (Inteiramente Casualizado — AACVV)",
                "DBC (Blocos Casualizados — AACVV)",
            ])
            self.cmb_ts_exp_design.setCurrentIndex(1)
            self.cmb_ts_exp_design.currentIndexChanged.connect(self._sync_ts_exp_visibility)
            self.cmb_ts_block = QComboBox()

            r_tr, _ = self._make_labeled_row("Coluna de Tratamento:", self.cmb_ts_treat)
            r_ds, _ = self._make_labeled_row("Delineamento da AACVV:", self.cmb_ts_exp_design)
            self.row_ts_block, _ = self._make_labeled_row("Coluna de Bloco:", self.cmb_ts_block)
            exp_ts_lay.addWidget(r_tr)
            exp_ts_lay.addWidget(r_ds)
            exp_ts_lay.addWidget(self.row_ts_block)
            self.w_ts_exp_box.setVisible(False)
            cfg_lay.addWidget(self.w_ts_exp_box)

            self.chk_ts_spatial_grid = QCheckBox(
                "Subamostragem espacial pareada nos rasters (compara 2+ datas dentro do mesmo talhão com t/Wilcoxon/Friedman e r espacial)"
            )
            self.chk_ts_spatial_grid.setChecked(True)
            cfg_lay.addWidget(self.chk_ts_spatial_grid)

            self.chk_ts_diff_raster = QCheckBox(
                "Gerar mapa raster de Diferença Temporal (Δ = Data Final − Data Inicial) na Prancha Cartográfica"
            )
            self.chk_ts_diff_raster.setChecked(True)
            cfg_lay.addWidget(self.chk_ts_diff_raster)

            self.chk_ts_persistent_patches = QCheckBox(
                "Mapear Manchas Persistentes e Padrões Espaço-Temporais (GeoTIFF + Polígonos)"
            )
            self.chk_ts_persistent_patches.setChecked(True)
            cfg_lay.addWidget(self.chk_ts_persistent_patches)

        blay.addWidget(grp_cfg)

        # 2. Variáveis Resposta (para Talhões, Séries Temporais e Experimental)
        self.grp_vars = QGroupBox(
            "2. Métricas do Índice a Analisar (Multi-Seleção)"
            if self.mode_key == "series"
            else "2. Variáveis Resposta (Multi-Seleção)"
        )
        self.grp_vars.setStyleSheet(step_box_stylesheet("#373A68", self._dark))
        v_lay = QVBoxLayout(self.grp_vars)
        row_sel = QHBoxLayout()
        btn_all = QPushButton("Marcar Todas")
        btn_none = QPushButton("Desmarcar Todas")
        btn_all.clicked.connect(lambda: self._set_all_vars(True))
        btn_none.clicked.connect(lambda: self._set_all_vars(False))
        row_sel.addWidget(btn_all)
        row_sel.addWidget(btn_none)
        row_sel.addStretch()
        v_lay.addLayout(row_sel)

        self.vars_grid = QGridLayout()
        v_lay.addLayout(self.vars_grid)
        blay.addWidget(self.grp_vars)

        # 3. Produto Único (JSON + PDF Cartográfico) e Exportações Opcionais
        grp_out = QGroupBox("3. Relatório (JSON + PDF Cartográfico) e Exportações Opcionais")
        grp_out.setStyleSheet(step_box_stylesheet("#157006", self._dark))
        o_lay = QVBoxLayout(grp_out)

        row_resp = QHBoxLayout()
        row_resp.addWidget(QLabel("Responsável técnico:"))
        self.txt_responsavel = QLineEdit()
        saved_meta = load_persisted_study_metadata()
        self.txt_responsavel.setText(saved_meta.get("responsavel", ""))
        self.txt_responsavel.setPlaceholderText(
            "Ex.: Prof. Dr. Arlindo Fabrício Corrêia / Nome do responsável técnico"
        )
        row_resp.addWidget(self.txt_responsavel, 1)
        o_lay.addLayout(row_resp)

        row_inst = QHBoxLayout()
        row_inst.addWidget(QLabel("Instituição de pesquisa:"))
        self.txt_instituicao = QLineEdit()
        self.txt_instituicao.setText(saved_meta.get("instituicao", INSTITUTION_SHORT))
        self.txt_instituicao.setPlaceholderText("Ex.: GEMAP / CCA / Unioeste — ou instituição parceira")
        row_inst.addWidget(self.txt_instituicao, 1)
        o_lay.addLayout(row_inst)

        self.chk_show_report = QCheckBox("Abrir painel interativo de relatório (com botões PDF Cartográfico e Compositor QGIS)")
        self.chk_show_report.setChecked(True)
        self.chk_gen_charts = QCheckBox("Gerar gráficos 300 DPI")
        self.chk_gen_charts.setChecked(True)
        self.chk_auto_pdf = QCheckBox("Gerar PDF Cartográfico (300 DPI) automaticamente ao concluir")
        self.chk_auto_pdf.setChecked(False)

        self.chk_export_xlsx = QCheckBox("Exportar planilha Excel (.xlsx) [opcional]")
        self.chk_export_xlsx.setChecked(False)
        self.chk_export_r = QCheckBox("Exportar .CSV e script .R (ExpDes.pt) [opcional]")
        self.chk_export_r.setChecked(False)

        for ck in (self.chk_show_report, self.chk_gen_charts, self.chk_auto_pdf, self.chk_export_xlsx, self.chk_export_r):
            o_lay.addWidget(ck)

        row_dir = QHBoxLayout()
        row_dir.addWidget(QLabel("Pasta de saída:"))
        self.txt_out_dir = QLineEdit()
        saved_dir = load_project_setting("last_stats_output_dir", default="", scope="gemap_sr1")
        if saved_dir:
            self.txt_out_dir.setText(str(saved_dir))
        self.txt_out_dir.setPlaceholderText("Escolha a pasta onde será criada Relatorios/ (.json, .pdf, gráficos)...")
        btn_dir = QPushButton("Escolher...")
        btn_dir.clicked.connect(self._browse_out_dir)
        row_dir.addWidget(self.txt_out_dir, 1)
        row_dir.addWidget(btn_dir)
        o_lay.addLayout(row_dir)
        blay.addWidget(grp_out)

        blay.addStretch()
        scroll.setWidget(body)
        root.addWidget(scroll, 1)

        # Barra de progresso e botões
        self.prog_bar = QProgressBar()
        self.prog_bar.setRange(0, 100)
        self.prog_bar.setVisible(False)
        root.addWidget(self.prog_bar)

        btn_row = QHBoxLayout()
        btn_classic = QPushButton("Modo Clássico Processing")
        btn_classic.clicked.connect(self._open_classic)
        btn_row.addWidget(btn_classic)
        btn_row.addStretch()

        self.btn_cancel = QPushButton("Cancelar")
        self.btn_cancel.clicked.connect(self._on_cancel_clicked)
        btn_row.addWidget(self.btn_cancel)

        self.btn_run = QPushButton("Executar Análise")
        self.btn_run.setStyleSheet(action_btn_stylesheet(self.meta["accent"]))
        self.btn_run.clicked.connect(self._on_run_clicked)
        btn_row.addWidget(self.btn_run)
        root.addLayout(btn_row)

        if self.mode_key in ("experimental", "talhoes"):
            eff_lyr = self.initial_layer if (self.initial_layer is not None and self.initial_layer.isValid()) else self.cmb_layer.currentLayer()
            self._on_vector_layer_changed(eff_lyr)
        if self.mode_key == "experimental":
            self._update_design_visibility()
        if self.mode_key == "series":
            self._reload_ts_candidates()
            self._sync_ts_exp_visibility()

    @staticmethod
    def _make_labeled_row(label_text, widget):
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lbl = QLabel(label_text)
        lbl.setMinimumWidth(210)
        lay.addWidget(lbl)
        lay.addWidget(widget, 1)
        return w, lbl

    def _populate_combo_fields(self, combo, fields, preferred_names, include_order_fallback=False):
        prev_txt = combo.currentText()
        combo.clear()
        for fn in fields:
            combo.addItem(fn, fn)
        if include_order_fallback:
            combo.addItem("<Ordem das Feições (1..N)>", "__feature_order__")
        if prev_txt and prev_txt in fields:
            idx_p = combo.findData(prev_txt)
            if idx_p >= 0:
                combo.setCurrentIndex(idx_p)
                return
        for pref in preferred_names:
            idx = combo.findData(pref)
            if idx >= 0:
                combo.setCurrentIndex(idx)
                return

    # ------------------------------------------------------------------
    # Lógica de Séries Temporais (Seleção por Índice + Camadas + Datas)
    # ------------------------------------------------------------------

    def add_series_files(self, paths):
        """Adiciona arquivos externos (.gpkg/.shp/.geojson) como candidatos de Série Temporal."""
        added = 0
        for p in (paths or []):
            ps = str(p or "").strip()
            if ps and ps not in self._ts_extra_uris:
                self._ts_extra_uris.append(ps)
                added += 1
        if added > 0:
            self._reload_ts_candidates()
        return added

    def _browse_add_series_files(self):
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Adicionar Camadas Vetoriais de Outros Voos (.gpkg / .shp)",
            "",
            "Camadas Vetoriais (*.gpkg *.shp *.geojson);;Todos (*.*)",
        )
        if files:
            self.add_series_files(files)

    def _reload_ts_candidates(self):
        if self.mode_key != "series" or self.cmb_ts_index is None:
            return
        self._ts_loading = True
        try:
            self._ts_candidates = list_project_time_series_candidates(
                project=QgsProject.instance(),
                extra_uris=self._ts_extra_uris,
            )
            prev_idx = self.cmb_ts_index.currentData()
            self.cmb_ts_index.clear()

            idx_order = []
            idx_counts = {}
            for cand in self._ts_candidates:
                for ix in cand["indices"]:
                    if ix not in idx_counts:
                        idx_order.append(ix)
                        idx_counts[ix] = 0
                    idx_counts[ix] += 1

            # Ordena priorizando índices com >= 2 camadas disponíveis
            idx_order.sort(key=lambda ix: (-idx_counts.get(ix, 0), ix))
            for ix in idx_order:
                t_info = resolve_index_technical_info(ix)
                short_lbl = INDEX_LABELS_PT.get(ix, f"{t_info['code']} — {t_info['title']}")
                self.cmb_ts_index.addItem(f"{short_lbl}  ({idx_counts[ix]} camada(s))", ix)

            # Restaura seleção anterior ou tenta o índice da camada inicial
            sel_pos = -1
            if prev_idx:
                sel_pos = self.cmb_ts_index.findData(prev_idx)
            if sel_pos < 0 and self.initial_layer is not None and self.initial_layer.isValid():
                init_id = self.initial_layer.id()
                for c in self._ts_candidates:
                    if c["source_token"] == init_id and c["indices"]:
                        sel_pos = self.cmb_ts_index.findData(c["indices"][0])
                        break
            if sel_pos >= 0:
                self.cmb_ts_index.setCurrentIndex(sel_pos)
            elif self.cmb_ts_index.count() > 0:
                self.cmb_ts_index.setCurrentIndex(0)
        finally:
            self._ts_loading = False
        self._on_ts_index_changed()

    def _on_ts_index_changed(self):
        if self._ts_loading or self.mode_key != "series" or self.tbl_ts_layers is None:
            return
        cur_idx = str(self.cmb_ts_index.currentData() or "").strip()
        matching = [c for c in self._ts_candidates if cur_idx in c["indices"]] if cur_idx else []

        # Agrupa por quantidade de feições para pré-marcar o grupo coerente (evita misturar áreas distintas!)
        preferred_fc = None
        if matching:
            fc_dates = {}
            for c in matching:
                fc_dates.setdefault(c["feature_count"], set()).add(c["date_code"])
            if self.initial_layer is not None and self.initial_layer.isValid():
                init_fc = int(self.initial_layer.featureCount())
                if init_fc in fc_dates and len(fc_dates[init_fc]) >= 2:
                    preferred_fc = init_fc
            if preferred_fc is None:
                preferred_fc = max(fc_dates.keys(), key=lambda k: (len(fc_dates[k]), -abs(k - 6)))

        self._ts_row_entries = []
        self.tbl_ts_layers.setRowCount(len(matching))
        seen_dates_checked = set()
        for r_i, cand in enumerate(matching):
            chk = QCheckBox()
            should_check = (
                cand["feature_count"] == preferred_fc
                and (cand["date_code"] not in seen_dates_checked)
            )
            if should_check:
                seen_dates_checked.add(cand["date_code"])
            chk.setChecked(should_check)
            chk.toggled.connect(self._on_ts_selection_changed)

            chk_wrap = QWidget()
            cl = QHBoxLayout(chk_wrap)
            cl.setContentsMargins(6, 0, 6, 0)
            cl.addWidget(chk)
            self.tbl_ts_layers.setCellWidget(r_i, 0, chk_wrap)

            it_nm = QTableWidgetItem(cand["name"])
            it_nm.setFlags(it_nm.flags() & ~Qt.ItemFlag.ItemIsEditable)
            it_nm.setToolTip(f"Origem: {cand['source_token']} | Campos: {', '.join(cand['fields'][:10])}")
            self.tbl_ts_layers.setItem(r_i, 1, it_nm)

            it_dt = QTableWidgetItem(cand["date_label"])
            it_dt.setToolTip("Clique duas vezes para ajustar a data desta camada (DD/MM/AAAA)")
            self.tbl_ts_layers.setItem(r_i, 2, it_dt)

            it_fc = QTableWidgetItem(str(cand["feature_count"]))
            it_fc.setFlags(it_fc.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.tbl_ts_layers.setItem(r_i, 3, it_fc)

            has_ras = bool(cand["raster_by_index"].get(cur_idx))
            it_rs = QTableWidgetItem("✓ Pareado" if has_ras else "Só Vetor")
            it_rs.setFlags(it_rs.flags() & ~Qt.ItemFlag.ItemIsEditable)
            if has_ras:
                it_rs.setForeground(QColor("#1B5E20"))
            else:
                it_rs.setForeground(QColor("#607D8B"))
            self.tbl_ts_layers.setItem(r_i, 4, it_rs)

            self._ts_row_entries.append({"row": r_i, "chk": chk, "cand": cand})

        self._on_ts_selection_changed()

    def _set_all_ts_layers(self, checked):
        for ent in self._ts_row_entries:
            ent["chk"].setChecked(bool(checked))

    def _on_ts_mode_changed(self):
        self._sync_ts_exp_visibility()
        self._on_ts_selection_changed()

    def _sync_ts_exp_visibility(self):
        if self.w_ts_exp_box is None or self.cmb_ts_mode is None:
            return
        is_exp = (self.cmb_ts_mode.currentIndex() == 1)
        self.w_ts_exp_box.setVisible(is_exp)
        if self.row_ts_block is not None and self.cmb_ts_exp_design is not None:
            self.row_ts_block.setVisible(is_exp and self.cmb_ts_exp_design.currentIndex() == 1)

    def _on_ts_selection_changed(self):
        if self.mode_key != "series":
            return
        cur_idx = str(self.cmb_ts_index.currentData() or "").strip().upper()
        checked_entries = [e for e in self._ts_row_entries if e["chk"].isChecked()]
        n_chk = len(checked_entries)
        n_ras = sum(1 for e in checked_entries if e["cand"]["raster_by_index"].get(cur_idx))

        if not self._ts_candidates:
            self.lbl_ts_hint.setText(
                "Nenhuma camada de índice encontrada no projeto QGIS. Use '+ Adicionar Camada (.gpkg / .shp)...' "
                "para carregar os resultados gerados pelo complemento."
            )
            self.lbl_ts_hint.setStyleSheet("font-size: 8.2pt; color: #C62828; font-weight: bold;")
        elif n_chk < 2:
            self.lbl_ts_hint.setText(
                f"Marque ao menos 2 camadas de datas distintas para o índice {cur_idx or 'selecionado'} ({n_chk} marcada)."
            )
            self.lbl_ts_hint.setStyleSheet("font-size: 8.2pt; color: #E65100; font-weight: bold;")
        else:
            ras_txt = (
                f"{n_ras}/{n_chk} rasters pareados (malha intra-talhão e mapa Δ ativos)"
                if n_ras >= 2
                else "somente vetores (usará transição de zonas χ² + AACVV)"
            )
            self.lbl_ts_hint.setText(f"✓ {n_chk} camada(s) selecionada(s) para {cur_idx} — {ras_txt}.")
            self.lbl_ts_hint.setStyleSheet("font-size: 8.2pt; color: #1B5E20; font-weight: bold;")

        # Popula combos de colunas a partir das camadas marcadas (ou todas do índice)
        ref_entries = checked_entries or self._ts_row_entries
        common_fields = []
        num_fields = []
        if ref_entries:
            common_set = set(ref_entries[0]["cand"]["fields"])
            for e in ref_entries[1:]:
                common_set &= set(e["cand"]["fields"])
            common_fields = [fn for fn in ref_entries[0]["cand"]["fields"] if fn in common_set]
            num_common = set(ref_entries[0]["cand"]["numeric_fields"])
            for e in ref_entries[1:]:
                num_common &= set(e["cand"]["numeric_fields"])
            num_fields = [fn for fn in ref_entries[0]["cand"]["numeric_fields"] if fn in num_common]

        is_exp = (self.cmb_ts_mode is not None and self.cmb_ts_mode.currentIndex() == 1)
        pref_ids = (
            ["Plot_ID", "Codigo", "id", "ID", "Talhao"]
            if is_exp
            else ["Talhao", "TALHAO", "Nome", "Codigo", "Plot_ID", "id", "ID", "fid"]
        )
        if self.cmb_ts_id is not None:
            self._populate_combo_fields(self.cmb_ts_id, common_fields, pref_ids, include_order_fallback=True)
        if self.cmb_ts_treat is not None:
            self._populate_combo_fields(self.cmb_ts_treat, common_fields, ["Tratamento", "Trat_Cod", "Codigo"])
        if self.cmb_ts_block is not None:
            self._populate_combo_fields(self.cmb_ts_block, common_fields, ["Bloco", "Repeticao", "Linha"])

        # Popula checkboxes de variáveis restritas ao Índice escolhido
        if self.vars_grid is not None:
            while self.vars_grid.count():
                it = self.vars_grid.takeAt(0)
                if it.widget():
                    it.widget().deleteLater()
            self.var_checks = {}

            excl = set(STRUCTURAL_NON_RESPONSE_FIELDS) | {"id", "ID", "fid"}
            filtered_vars = []
            for fn in num_fields:
                if fn in excl:
                    continue
                fn_u = fn.upper()
                if not cur_idx:
                    filtered_vars.append(fn)
                elif cur_idx == "DANINHAS":
                    if fn in ("Dan_Pct", "Dan_Cont", "Dan_Area_m2", "FCV_Pct", "Solo_Sup_Pct"):
                        filtered_vars.append(fn)
                elif cur_idx == "TEMPC":
                    if fn_u.startswith(("TEMP_C_", "TEMPC_")) or fn in ("FCV_Pct", "Solo_Sup_Pct"):
                        filtered_vars.append(fn)
                else:
                    if fn_u.startswith(f"{cur_idx}_") or fn in ("FCV_Pct", "Solo_Sup_Pct"):
                        filtered_vars.append(fn)
            if not filtered_vars:
                filtered_vars = [fn for fn in num_fields if fn not in excl]

            default_sel = set()
            for fn in filtered_vars:
                fn_u = fn.upper()
                if (cur_idx and fn_u == f"{cur_idx}_MED") or (cur_idx == "TEMPC" and fn_u in ("TEMP_C_MED", "TEMPC_MED")) or (cur_idx == "DANINHAS" and fn == "Dan_Pct"):
                    default_sel.add(fn)
            if not default_sel and filtered_vars:
                meds = [fn for fn in filtered_vars if fn.endswith("_Med")]
                default_sel = {meds[0]} if meds else {filtered_vars[0]}

            for idx_v, fn in enumerate(filtered_vars):
                chk = QCheckBox(fn)
                chk.setChecked(fn in default_sel)
                self.var_checks[fn] = chk
                self.vars_grid.addWidget(chk, idx_v // 3, idx_v % 3)

    # ------------------------------------------------------------------
    # Lógica de Talhões (3A) e Experimental (3C)
    # ------------------------------------------------------------------

    def _on_vector_layer_changed(self, layer=None):
        vl = layer if layer is not None else ((self.cmb_layer.currentLayer() if self.cmb_layer else None) or self._current_layer)
        self._current_layer = vl if (vl is not None and vl.isValid()) else None
        all_fields = [f.name() for f in vl.fields()] if (vl is not None and vl.isValid()) else []
        num_fields = [
            f.name()
            for f in (vl.fields() if (vl is not None and vl.isValid()) else [])
            if f.isNumeric() and f.name() not in STRUCTURAL_NON_RESPONSE_FIELDS
        ]

        if self.lbl_mode_hint is not None and vl is not None and vl.isValid():
            mode_inf = infer_vector_area_mode(vl)
            if self.mode_key == "experimental" and mode_inf == "TALHAO":
                self.lbl_mode_hint.setText(
                    "Aviso: esta camada está no modo 'Talhões Comerciais' (sem coluna Tratamento). "
                    "Use a Etapa 3A (Talhões) ou converta via '1D: Talhões / Croqui'."
                )
                self.lbl_mode_hint.setVisible(True)
            elif self.mode_key == "talhoes" and mode_inf == "EXPERIMENTO":
                self.lbl_mode_hint.setText(
                    "Nota: camada com coluna experimental detectada — analisando feições como talhões individuais "
                    "(para ANOVA experimental, use '3C. Parcelas Experimentais')."
                )
                self.lbl_mode_hint.setVisible(True)
            else:
                self.lbl_mode_hint.setVisible(False)

        if self.mode_key == "experimental":
            self._populate_combo_fields(self.cmb_treat, all_fields, ["Tratamento", "Trat_Cod", "Codigo"])
            self._populate_combo_fields(self.cmb_block, all_fields, ["Bloco", "Repeticao", "Linha"])
            self._populate_combo_fields(self.cmb_row, all_fields, ["Linha", "Bloco"])
            self._populate_combo_fields(self.cmb_col, all_fields, ["Coluna"])
            self._populate_combo_fields(self.cmb_fa, all_fields, ["Fator_A", "Tratamento"])
            self._populate_combo_fields(self.cmb_fb, all_fields, ["Fator_B", "Subparcela", "Trat_Cod"])
            self._refresh_quant_badge()
        elif self.mode_key == "talhoes":
            self._populate_combo_fields(self.cmb_field_id, all_fields, ["Talhao", "TALHAO", "Nome", "Codigo", "Plot_ID", "id", "ID"])

        if self.vars_grid is not None:
            while self.vars_grid.count():
                it = self.vars_grid.takeAt(0)
                if it.widget():
                    it.widget().deleteLater()
            self.var_checks = {}
            default_sel = {
                fn for fn in num_fields
                if fn.endswith("_Med") or fn.endswith("_P90") or fn.endswith("_IUD")
                or fn in ("FCV_Pct", "Solo_Sup_Pct", "Dan_Cont", "Dan_Pct")
            }
            if not default_sel:
                default_sel = set(num_fields)
            for idx_v, fn in enumerate(num_fields):
                chk = QCheckBox(fn)
                chk.setChecked(fn in default_sel)
                self.var_checks[fn] = chk
                self.vars_grid.addWidget(chk, idx_v // 3, idx_v % 3)

    def _refresh_quant_badge(self):
        if self.mode_key != "experimental" or self.lbl_quant_badge is None:
            return
        vl = (self.cmb_layer.currentLayer() if self.cmb_layer is not None else None) or self._current_layer
        if vl is None or not vl.isValid():
            self.lbl_quant_badge.setVisible(False)
            return
        col_t = self.cmb_treat.currentText() if self.cmb_treat is not None else "Tratamento"
        col_a = self.cmb_fa.currentText() if self.cmb_fa is not None else "Fator_A"
        col_b = self.cmb_fb.currentText() if self.cmb_fb is not None else "Fator_B"
        info = infer_treatment_nature_from_layer(vl, col_trat=col_t, col_fa=col_a, col_fb=col_b)
        d = self.cmb_design.currentIndex() if self.cmb_design is not None else 1
        is_fact = d in (3, 4, 5, 6)

        if is_fact:
            fa_n = info.get("factor_a_nature", "Qualitativo")
            fb_n = info.get("factor_b_nature", "Qualitativo")
            fa_d = info.get("factor_a_dose_list") or []
            fb_d = info.get("factor_b_dose_list") or []
            fa_u = info.get("factor_a_unit") or ""
            fb_u = info.get("factor_b_unit") or ""
            pa = f"Quantitativo — {len(fa_d)} doses ({fa_u})" if (fa_n == "Quantitativo" and fa_u) else (f"Quantitativo — {len(fa_d)} doses" if fa_n == "Quantitativo" else "Qualitativo")
            pb = f"Quantitativo — {len(fb_d)} doses ({fb_u})" if (fb_n == "Quantitativo" and fb_u) else (f"Quantitativo — {len(fb_d)} doses" if fb_n == "Quantitativo" else "Qualitativo")
            is_any_q = (fa_n == "Quantitativo" or fb_n == "Quantitativo")
            txt = f"Detectado na camada: Fator A = {pa}  |  Fator B = {pb}"
        else:
            tn = info.get("treatment_nature", "Qualitativo")
            ds = info.get("doses") or []
            un = info.get("dose_unit") or ""
            is_any_q = (tn == "Quantitativo")
            if is_any_q:
                u_txt = f" ({un})" if un else ""
                txt = f"Detectado: Quantitativo — {len(ds)} dose(s){u_txt} → Regressão Polinomial (1º a 3º grau)"
            else:
                txt = "Detectado: Qualitativo → Comparação de Médias (Tukey-Kramer)"

        if is_any_q:
            self.lbl_quant_badge.setStyleSheet(
                "QLabel { background-color: #E8F5E9; color: #1B5E20; border: 1px solid #81C784; "
                "border-radius: 4px; padding: 4px 8px; font-size: 8.2pt; font-weight: bold; }"
            )
            self.lbl_quant_badge.setText(f"✓ {txt}")
        else:
            self.lbl_quant_badge.setStyleSheet(
                "QLabel { background-color: #ECEFF1; color: #37474F; border: 1px solid #CFD8DC; "
                "border-radius: 4px; padding: 4px 8px; font-size: 8.2pt; font-weight: bold; }"
            )
            self.lbl_quant_badge.setText(txt)
        self.lbl_quant_badge.setVisible(True)

    def _update_design_visibility(self):
        if self.cmb_design is None:
            return
        d = self.cmb_design.currentIndex()
        is_unif = d in (0, 1, 2, 7)
        is_fact = d in (3, 4, 5, 6)
        self.row_treat.setVisible(is_unif)
        self.row_block.setVisible(d in (1, 4, 5, 6, 7))
        self.row_row.setVisible(d == 2)
        self.row_col.setVisible(d == 2)
        self.row_fa.setVisible(is_fact)
        self.row_fb.setVisible(is_fact)
        if d in (5, 6):
            self.lbl_fa.setText("Parcela Principal (Fator A):")
            self.lbl_fb.setText("Subparcela (Fator B):")
        else:
            self.lbl_fa.setText("Coluna Fator A:")
            self.lbl_fb.setText("Coluna Fator B:")

        if self.row_trat_nature is not None:
            self.row_trat_nature.setVisible(is_unif)
            self.row_fa_nature.setVisible(is_fact)
            self.row_fb_nature.setVisible(is_fact)
            if is_unif:
                allow_reg = (self.cmb_trat_nature.currentIndex() != 1)
            else:
                allow_reg = not (self.cmb_fa_nature.currentIndex() == 1 and self.cmb_fb_nature.currentIndex() == 1)
            self.row_max_poly.setEnabled(allow_reg)
            self.row_dose_unit.setEnabled(allow_reg)
        self._refresh_quant_badge()

    def _set_all_vars(self, checked):
        for chk in self.var_checks.values():
            chk.setChecked(bool(checked))

    def _browse_out_dir(self):
        d = QFileDialog.getExistingDirectory(self, "Selecionar Pasta de Saída dos Relatórios", self.txt_out_dir.text().strip() or "")
        if d:
            self.txt_out_dir.setText(d)

    def _collect_checked_series_specs(self):
        """Retorna lista de (source_token, date_ddmmaa, layer_name) para as camadas marcadas na tabela 3B."""
        out = []
        for ent in self._ts_row_entries:
            if not ent["chk"].isChecked():
                continue
            r_i = ent["row"]
            dt_item = self.tbl_ts_layers.item(r_i, 2) if self.tbl_ts_layers is not None else None
            raw_dt = dt_item.text().strip() if dt_item is not None else ent["cand"]["date_code"]
            dt6 = normalize_img_date_ddmmaa(raw_dt)
            out.append((ent["cand"]["source_token"], dt6, ent["cand"]["name"]))
        return out

    def build_parameters(self, out_dir=None):
        eff_out = str(out_dir if out_dir is not None else self.txt_out_dir.text()).strip()
        alg_id = self.meta["alg_id"]
        common = {
            "STUDY_RESPONSIBLE": self.txt_responsavel.text().strip(),
            "STUDY_INSTITUTION": self.txt_instituicao.text().strip(),
            "SHOW_INTERACTIVE_REPORT": self.chk_show_report.isChecked(),
            "GENERATE_CHARTS": self.chk_gen_charts.isChecked(),
            "AUTO_EXPORT_PDF": self.chk_auto_pdf.isChecked(),
            "EXPORT_XLSX": self.chk_export_xlsx.isChecked(),
            "EXPORT_R_SCRIPT": self.chk_export_r.isChecked(),
            "OUTPUT_FOLDER": eff_out,
        }

        if self.mode_key == "experimental":
            vl = self.cmb_layer.currentLayer() or self._current_layer
            sel_vars = [fn for fn, ck in self.var_checks.items() if ck.isChecked()]
            params = dict(common)
            params.update({
                "INPUT_LAYER": vl.id() if (vl is not None and vl.isValid()) else None,
                "IMG_DATE": self.img_date_ddmmaa,
                "DESIGN_TYPE": self.cmb_design.currentIndex(),
                "TREAT_FIELD": self.cmb_treat.currentText(),
                "BLOCK_FIELD": self.cmb_block.currentText(),
                "ROW_FIELD": self.cmb_row.currentText(),
                "COL_FIELD": self.cmb_col.currentText(),
                "FACTOR_A_FIELD": self.cmb_fa.currentText(),
                "FACTOR_B_FIELD": self.cmb_fb.currentText(),
                "ALPHA_LEVEL": self.cmb_alpha.currentIndex(),
                "TREATMENT_NATURE": self.cmb_trat_nature.currentIndex() if self.cmb_trat_nature is not None else 0,
                "MAX_POLY_DEGREE": self.cmb_max_poly.currentIndex() if self.cmb_max_poly is not None else 0,
                "DOSE_UNIT": self.cmb_dose_unit.currentText().strip() if self.cmb_dose_unit is not None else "",
                "FACTOR_A_NATURE": self.cmb_fa_nature.currentIndex() if self.cmb_fa_nature is not None else 0,
                "FACTOR_B_NATURE": self.cmb_fb_nature.currentIndex() if self.cmb_fb_nature is not None else 0,
                "RESPONSE_FIELDS": ", ".join(sel_vars),
            })
            return alg_id, params

        if self.mode_key == "talhoes":
            vl = self.cmb_layer.currentLayer() or self._current_layer
            sel_vars = [fn for fn, ck in self.var_checks.items() if ck.isChecked()]
            params = dict(common)
            params.update({
                "INPUT_LAYER": vl.id() if (vl is not None and vl.isValid()) else None,
                "IMG_DATE": self.img_date_ddmmaa,
                "ANALYSIS_MODE": self.cmb_talhao_mode.currentIndex(),
                "FIELD_ID_COL": self.cmb_field_id.currentText(),
                "RESPONSE_FIELDS": ", ".join(sel_vars),
                "STD_MULTIPLIER": float(self.spn_k_std.value()),
                "SPATIAL_SUBSAMPLING": bool(self.chk_talhao_spatial_sub.isChecked()) if self.chk_talhao_spatial_sub is not None else True,
                "RUN_ML_PATTERNS": bool(self.chk_talhao_ml_patterns.isChecked()) if self.chk_talhao_ml_patterns is not None else True,
                "ML_K_CLUSTERS": int(self.cmb_talhao_ml_k.currentIndex()) if self.cmb_talhao_ml_k is not None else 0,
            })
            return alg_id, params

        # Séries Temporais (3B)
        is_exp = (self.cmb_ts_mode is not None and self.cmb_ts_mode.currentIndex() == 1)
        is_dbc = (self.cmb_ts_exp_design is not None and self.cmb_ts_exp_design.currentIndex() == 1)
        cur_idx = str(self.cmb_ts_index.currentData() or "").strip() if self.cmb_ts_index is not None else ""
        specs = self._collect_checked_series_specs()
        layers_str = "; ".join(f"{src}@{dt6}" for src, dt6, _nm in specs)
        sel_vars = [fn for fn, ck in self.var_checks.items() if ck.isChecked()]
        id_val = (
            str(self.cmb_ts_id.currentData() or self.cmb_ts_id.currentText() or "Talhao").strip()
            if self.cmb_ts_id is not None
            else "Talhao"
        )

        params = dict(common)
        params.update({
            "ANALYSIS_MODE": 1 if is_exp else 0,
            "TARGET_INDEX": cur_idx,
            "LAYERS_OR_DIR": layers_str,
            "ID_COL": id_val,
            "TREAT_COL": (self.cmb_ts_treat.currentText().strip() if (is_exp and self.cmb_ts_treat is not None) else ""),
            "BLOCK_COL": (self.cmb_ts_block.currentText().strip() if (is_exp and is_dbc and self.cmb_ts_block is not None) else ""),
            "RESPONSE_FIELDS": ", ".join(sel_vars),
            "SPATIAL_SUBSAMPLING": bool(self.chk_ts_spatial_grid.isChecked()) if self.chk_ts_spatial_grid is not None else True,
            "GENERATE_DIFF_RASTER": bool(self.chk_ts_diff_raster.isChecked()) if self.chk_ts_diff_raster is not None else True,
            "DETECT_PERSISTENT_PATCHES": bool(self.chk_ts_persistent_patches.isChecked()) if self.chk_ts_persistent_patches is not None else True,
        })
        return alg_id, params

    def _open_classic(self):
        alg_id, params = self.build_parameters()
        if not params.get("OUTPUT_FOLDER"):
            params.pop("OUTPUT_FOLDER", None)
        self.reject()
        if callable(self.on_open_classic_processing):
            self.on_open_classic_processing(alg_id, params)

    def run_synchronously(self, out_dir=None):
        alg_id, params = self.build_parameters(out_dir=out_dir)
        res = processing.run(alg_id, params)
        self.last_results = res
        return res

    def _on_cancel_clicked(self):
        if self._active_feedback is not None:
            try:
                self._active_feedback.cancel()
            except Exception:
                pass
        else:
            self.reject()

    def _on_run_clicked(self):
        if self.mode_key == "series":
            specs = self._collect_checked_series_specs()
            if len(specs) < 2:
                QMessageBox.warning(
                    self,
                    "GEMAP SR1",
                    "Marque ao menos 2 camadas de datas distintas na tabela para executar a série temporal.",
                )
                return
            distinct_dates = {dt6 for _src, dt6, _nm in specs}
            if len(distinct_dates) < 2:
                QMessageBox.warning(
                    self,
                    "GEMAP SR1",
                    "As camadas marcadas estão com a mesma data.\n"
                    "Clique duas vezes na coluna 'Data (DD/MM/AAAA)' da tabela para informar datas distintas antes de executar.",
                )
                return
            if self.var_checks and not any(ck.isChecked() for ck in self.var_checks.values()):
                QMessageBox.warning(self, "GEMAP SR1", "Marque ao menos uma métrica resposta do índice selecionado.")
                return

        out_dir = self.txt_out_dir.text().strip()
        if not out_dir:
            out_dir = QFileDialog.getExistingDirectory(self, "Selecionar Pasta de Saída dos Relatórios", "")
            if not out_dir:
                return
            self.txt_out_dir.setText(out_dir)

        save_project_setting("last_stats_output_dir", out_dir, scope="gemap_sr1")
        resp_txt = self.txt_responsavel.text().strip()
        inst_txt = self.txt_instituicao.text().strip()
        meta_now = load_persisted_study_metadata()
        if meta_now.get("responsavel", "") != resp_txt or meta_now.get("instituicao", "") != inst_txt:
            meta_now["responsavel"] = resp_txt
            meta_now["instituicao"] = inst_txt
            save_persisted_study_metadata(meta_now)

        alg_id, params = self.build_parameters(out_dir=out_dir)
        if self.mode_key in ("experimental", "talhoes") and not params.get("INPUT_LAYER"):
            QMessageBox.warning(self, "GEMAP SR1", "Selecione uma camada vetorial válida.")
            return
        if self.mode_key in ("experimental", "talhoes") and self.var_checks and not params.get("RESPONSE_FIELDS"):
            QMessageBox.warning(self, "GEMAP SR1", "Marque ao menos uma variável resposta.")
            return

        alg = QgsApplication.processingRegistry().algorithmById(alg_id)
        if alg is None:
            QMessageBox.critical(self, "GEMAP SR1", f"Algoritmo '{alg_id}' não encontrado.")
            return

        self.btn_run.setEnabled(False)
        self.prog_bar.setVisible(True)
        self.prog_bar.setValue(0)

        fb = QgsProcessingFeedback()
        ctx = QgsProcessingContext()
        ctx.setProject(QgsProject.instance())
        ctx.setFeedback(fb)
        fb.progressChanged.connect(lambda p: self.prog_bar.setValue(int(p)))

        self._active_feedback = fb
        self._active_context = ctx

        try:
            task = QgsProcessingAlgRunnerTask(alg, params, ctx, fb)
            task.executed.connect(self._on_task_executed)
            self._active_task = task
            QgsApplication.taskManager().addTask(task)
        except Exception:
            try:
                res = processing.run(alg_id, params, context=ctx, feedback=fb)
                self._on_task_executed(True, res)
            except Exception as exc:
                self._on_task_executed(False, {"error": str(exc)})

    def _on_task_executed(self, successful, results):
        self.btn_run.setEnabled(True)
        self.prog_bar.setVisible(False)
        self._active_task = None
        self._active_feedback = None
        self._active_context = None
        if successful:
            self.last_results = results
            self.accept()
        else:
            err_msg = results.get("error") if isinstance(results, dict) else "Execução interrompida ou cancelada."
            QMessageBox.warning(self, "GEMAP SR1", f"A análise não foi concluída:\n{err_msg}")
