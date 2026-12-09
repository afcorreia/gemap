# -*- coding: utf-8 -*-
"""Assistente Contextual de Estatística e Relatórios (Etapas 3A, 3B e 3C) — GEMAP SR1 v0.40.0."""
import os
import processing
from qgis.PyQt.QtCore import Qt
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
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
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

from ..core.qt_compat import (
    FRAME_NO_FRAME,
    LAYER_FILTER_VECTOR,
    load_project_setting,
    save_project_setting,
)
from ..core.report_bundle import (
    load_persisted_study_metadata,
    save_persisted_study_metadata,
)
from ..core.stats_ops import STRUCTURAL_NON_RESPONSE_FIELDS
from ..core.vector_ops import infer_vector_area_mode
from ..core.version import INSTITUTION_SHORT, PLUGIN_TITLE
from ..processing.algorithms import EXPERIMENTAL_DESIGNS_LIST
from .styles import action_btn_stylesheet, is_dark_theme, step_box_stylesheet


_MODE_META = {
    "experimental": {
        "title": "3A. Estatística Experimental (DIC / DBC / DQL / Fatorial / Split-Plot)",
        "alg_id": "gemap_sr1:stats_graphics_pipeline",
        "accent": "#00695C",
    },
    "talhoes": {
        "title": "3B. Análise de Talhões Comerciais (Sem ANOVA)",
        "alg_id": "gemap_sr1:field_plot_stats_pipeline",
        "accent": "#2E4053",
    },
    "series": {
        "title": "3C. Séries Temporais Multi-Datas (AACVV)",
        "alg_id": "gemap_sr1:time_series_pipeline",
        "accent": "#5B2C6F",
    },
}


class GemapStatsExecutionDialog(QDialog):
    """Diálogo contextual para configurar e executar análises das Etapas 3A, 3B e 3C."""

    def __init__(
        self,
        mode_key="experimental",
        iface=None,
        initial_layer=None,
        img_date_ddmmaa="",
        k_std=0.5,
        on_open_classic_processing=None,
        parent=None,
    ):
        super().__init__(parent or (iface.mainWindow() if iface else None))
        self.mode_key = mode_key if mode_key in _MODE_META else "experimental"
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

        self.setWindowTitle(f"{PLUGIN_TITLE} — {self.meta['title']}")
        self.resize(740, 680)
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
        self.cmb_talhao_mode = None
        self.cmb_field_id = None
        self.spn_k_std = None
        self.row_k_std = None
        self.txt_series_src = None
        self.txt_ts_id = None
        self.txt_ts_treat = None
        self.txt_ts_block = None
        self.txt_ts_vars = None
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

            # Linhas de colunas fatoriais controladas dinamicamente pelo delineamento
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

            self.cmb_design.currentIndexChanged.connect(self._update_design_visibility)
            self.cmb_layer.layerChanged.connect(self._on_vector_layer_changed)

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

            self.cmb_talhao_mode.currentIndexChanged.connect(
                lambda idx: self.row_k_std.setVisible(idx == 0)
            )
            self.cmb_layer.layerChanged.connect(self._on_vector_layer_changed)

        else:
            # Séries Temporais (3C)
            f_ts = QFormLayout()
            row_src = QHBoxLayout()
            self.txt_series_src = QLineEdit()
            self.txt_series_src.setPlaceholderText("Vazio = camadas datadas no projeto, ou escolha pasta Vetores/...")
            btn_src = QPushButton("Pasta...")
            btn_src.clicked.connect(self._browse_series_folder)
            row_src.addWidget(self.txt_series_src, 1)
            row_src.addWidget(btn_src)
            f_ts.addRow("Camadas / Pasta:", row_src)

            self.txt_ts_id = QLineEdit("Plot_ID")
            self.txt_ts_treat = QLineEdit("Tratamento")
            self.txt_ts_block = QLineEdit("Bloco")
            self.txt_ts_vars = QLineEdit("")
            self.txt_ts_vars.setPlaceholderText("Vazio = Automático (*_Med, *_P90, *_IUD, FCV_Pct...)")
            f_ts.addRow("Coluna ID (Unidade/Talhão):", self.txt_ts_id)
            f_ts.addRow("Coluna Tratamento (Opcional):", self.txt_ts_treat)
            f_ts.addRow("Coluna Bloco (Opcional):", self.txt_ts_block)
            f_ts.addRow("Variáveis Resposta:", self.txt_ts_vars)
            cfg_lay.addLayout(f_ts)

        blay.addWidget(grp_cfg)

        # 2. Variáveis Resposta (para 3A e 3B)
        if self.mode_key in ("experimental", "talhoes"):
            self.grp_vars = QGroupBox("2. Variáveis Resposta (Multi-Seleção)")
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

    def _populate_combo_fields(self, combo, fields, preferred_names):
        combo.clear()
        for fn in fields:
            combo.addItem(fn)
        for pref in preferred_names:
            idx = combo.findText(pref)
            if idx >= 0:
                combo.setCurrentIndex(idx)
                return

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
                    "Use a Etapa 3B (Talhões) ou converta via '1D: Croqui / Talhões'."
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
        elif self.mode_key == "talhoes":
            self._populate_combo_fields(self.cmb_field_id, all_fields, ["Talhao", "TALHAO", "Plot_ID", "Codigo", "ID"])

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

    def _set_all_vars(self, checked):
        for chk in self.var_checks.values():
            chk.setChecked(bool(checked))

    def _browse_series_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Selecionar Pasta com Camadas Multi-Datas", self.txt_series_src.text().strip() or "")
        if d:
            self.txt_series_src.setText(d)

    def _browse_out_dir(self):
        d = QFileDialog.getExistingDirectory(self, "Selecionar Pasta de Saída dos Relatórios", self.txt_out_dir.text().strip() or "")
        if d:
            self.txt_out_dir.setText(d)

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
            })
            return alg_id, params

        params = dict(common)
        params.update({
            "LAYERS_OR_DIR": self.txt_series_src.text().strip(),
            "ID_COL": self.txt_ts_id.text().strip() or "Plot_ID",
            "TREAT_COL": self.txt_ts_treat.text().strip(),
            "BLOCK_COL": self.txt_ts_block.text().strip(),
            "RESPONSE_FIELDS": self.txt_ts_vars.text().strip(),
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
