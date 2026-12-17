# -*- coding: utf-8 -*-
"""Ferramenta 1D — Editor Interativo de Croqui Experimental 2D, Tratamentos (Quali/Quant), Doses e Talhões (GEMAP SR1 v0.50.0)."""
import csv
import io
import math
import random
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor, QBrush
from qgis.PyQt.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)
from qgis.core import QgsVectorLayer
from qgis.gui import QgsMapLayerComboBox

from .styles import action_btn_stylesheet, is_dark_theme, step_box_stylesheet
from ..core.qt_compat import LAYER_FILTER_POLYGON, make_qgs_field
from ..core.vector_ops import (
    AREA_MODE_EXPERIMENTO,
    AREA_MODE_TALHAO,
    DOSE_UNIT_PRESETS,
    apply_categorized_plot_style,
    apply_plot_summary_style,
    compute_feature_area_ha,
    extract_numeric_dose,
    format_dose_label,
    generate_latin_square_matrix,
    infer_treatment_nature_from_layer,
    infer_vector_area_mode,
    parse_dose_values,
)
from ..core.version import PLUGIN_TITLE


_CROQUI_COLORS = [
    "#D1C4E9", "#C8E6C9", "#FFCDD2", "#BBDEFB", "#FFE0B2",
    "#E1BEE7", "#B2DFDB", "#F8BBD0", "#DCEDC8", "#FFF9C4",
    "#CFD8DC", "#B3E5FC", "#F0F4C3", "#FFCCBC", "#D7CCC8",
]


class PlotLayoutEditorDialog(QDialog):
    """Editor interativo 1D para renomear tratamentos, definir Fator A/B, cadastrar talhões,
    sortear croqui 2D (DIC/DBC/DQL/Split-Plot), colar matriz do Excel e gravar transacionalmente na camada."""

    def __init__(self, iface=None, initial_layer=None, parent=None):
        super().__init__(parent or (iface.mainWindow() if iface else None))
        self.iface = iface
        self._dark = is_dark_theme(self)
        self.vlayer = None
        self._features_meta = []  # lista de dicts por feição carregada
        self._grid_map = {}       # (row_idx_0, col_idx_0) -> feat_meta dict
        self._treat_color_cache = {}
        self._loading = False

        self.setWindowTitle(f"1D. Editor de Croqui, Tratamentos e Talhões — {PLUGIN_TITLE}")
        self.resize(860, 650)
        self.setMinimumSize(700, 520)
        self._build_ui(initial_layer)
        eff_lyr = initial_layer if (initial_layer is not None and initial_layer.isValid()) else self.cmb_layer.currentLayer()
        self._on_layer_changed(eff_lyr)

    def _build_ui(self, initial_layer):
        lay = QVBoxLayout(self)
        lay.setSpacing(8)
        lay.setContentsMargins(10, 10, 10, 10)

        hdr = QFrame()
        hdr.setStyleSheet(
            "QFrame { background-color: #373A68; border-bottom: 3px solid #B0284B; "
            "border-radius: 6px; padding: 8px; }"
        )
        hl = QVBoxLayout(hdr)
        hl.setSpacing(2)
        t1 = QLabel("1D. Editor de Croqui Experimental, Tratamentos e Talhões")
        t1.setStyleSheet("color: #FFFFFF; font-weight: bold; font-size: 11pt; border: none;")
        t2 = QLabel(
            "Renomeie tratamentos (T01 → nome real ou doses com unidade), configure Fator A/B (Qualitativo/Quantitativo) ou cadastre Talhões Comerciais com atualização automática da tabela de atributos (preservando índices já extraídos)."
        )
        t2.setWordWrap(True)
        t2.setStyleSheet("color: #DCE1F9; font-size: 8.3pt; border: none;")
        hl.addWidget(t1)
        hl.addWidget(t2)
        lay.addWidget(hdr)

        # Barra de seleção de camada e modo
        top_row = QHBoxLayout()
        top_row.setSpacing(8)
        top_row.addWidget(QLabel("Camada Poligonal:"))
        self.cmb_layer = QgsMapLayerComboBox()
        if LAYER_FILTER_POLYGON is not None:
            self.cmb_layer.setFilters(LAYER_FILTER_POLYGON)
        if initial_layer is not None and isinstance(initial_layer, QgsVectorLayer) and initial_layer.isValid():
            self.cmb_layer.setLayer(initial_layer)
        self.cmb_layer.layerChanged.connect(self._on_layer_changed)
        top_row.addWidget(self.cmb_layer, 1)

        top_row.addWidget(QLabel("Modo da Camada:"))
        self.cmb_mode = QComboBox()
        self.cmb_mode.addItem("Experimento Agronômico (Parcelas / Tratamentos)", AREA_MODE_EXPERIMENTO)
        self.cmb_mode.addItem("Talhões Comerciais / Zonas de Manejo (Padrão)", AREA_MODE_TALHAO)
        self.cmb_mode.setCurrentIndex(1)
        self.cmb_mode.currentIndexChanged.connect(self._on_mode_changed)
        self.cmb_area_mode = self.cmb_mode
        top_row.addWidget(self.cmb_mode)
        lay.addLayout(top_row)

        opts_row = QHBoxLayout()
        self.chk_factors = QCheckBox("Incluir colunas Fator_A e Fator_B (Fatorial Duplo / Parcela Subdividida)")
        self.chk_factors.toggled.connect(self._sync_mode_visibility)
        self.chk_categorized = QCheckBox("Aplicar simbologia categorizada por Tratamento/Talhão ao salvar")
        self.chk_categorized.setChecked(False)
        opts_row.addWidget(self.chk_factors)
        opts_row.addStretch()
        opts_row.addWidget(self.chk_categorized)
        lay.addLayout(opts_row)

        # Abas principais
        self.tabs = QTabWidget()

        # Aba 1: Dicionário de Tratamentos (Experimento) ou Tabela de Talhões
        tab1 = QWidget()
        t1_lay = QVBoxLayout(tab1)
        self.lbl_tab1_hint = QLabel("")
        self.lbl_tab1_hint.setWordWrap(True)
        self.lbl_tab1_hint.setStyleSheet("font-size: 8.4pt; color: #455A64;")
        t1_lay.addWidget(self.lbl_tab1_hint)

        # Painel de Natureza dos Tratamentos / Doses Quantitativas (v0.50.0 — visível em Modo Experimento)
        self.grp_quant = QGroupBox("Natureza dos Tratamentos & Doses Quantitativas (Regressão Polinomial)")
        self.grp_quant.setStyleSheet(step_box_stylesheet("#00695C", self._dark))
        q_lay = QVBoxLayout(self.grp_quant)
        q_lay.setSpacing(6)

        # Bloco Unifatorial (DIC / DBC / DQL)
        self.w_quant_unif = QWidget()
        qu_lay = QHBoxLayout(self.w_quant_unif)
        qu_lay.setContentsMargins(0, 0, 0, 0)
        qu_lay.setSpacing(6)
        qu_lay.addWidget(QLabel("Natureza:"))
        self.cmb_trat_nature = QComboBox()
        self.cmb_trat_nature.addItems(["Qualitativo (T1, T2...)", "Quantitativo (Doses + Unidade)"])
        self.cmb_trat_nature.currentIndexChanged.connect(self._on_quant_controls_changed)
        qu_lay.addWidget(self.cmb_trat_nature)

        self.lbl_dose_unit = QLabel("Unidade:")
        self.cmb_dose_unit = QComboBox()
        self.cmb_dose_unit.setEditable(True)
        self.cmb_dose_unit.addItems(DOSE_UNIT_PRESETS)
        self.cmb_dose_unit.setMinimumWidth(92)
        self.cmb_dose_unit.setToolTip("Selecione uma unidade padrão ou digite livremente (ex.: kg/ha, L/ha, mL/L, DAS)")
        self.cmb_dose_unit.currentTextChanged.connect(self._on_unit_text_changed)
        qu_lay.addWidget(self.lbl_dose_unit)
        qu_lay.addWidget(self.cmb_dose_unit)

        self.lbl_doses = QLabel("Doses:")
        self.txt_doses = QLineEdit()
        self.txt_doses.setPlaceholderText("Ex.: 0; 50; 100; 150; 200")
        self.txt_doses.setToolTip("Informe as doses separadas por ';', ',' ou espaço (aceita vírgula pt-BR ex.: 0; 2,5; 5; 7,5)")
        self.btn_apply_doses = QPushButton("Aplicar Doses")
        self.btn_apply_doses.setToolTip("Substitui T01, T02... pelas doses formatadas com unidade e grava Dose_Val")
        self.btn_apply_doses.clicked.connect(self._apply_unifactor_doses)
        qu_lay.addWidget(self.lbl_doses)
        qu_lay.addWidget(self.txt_doses, 1)
        qu_lay.addWidget(self.btn_apply_doses)
        q_lay.addWidget(self.w_quant_unif)

        # Bloco Fatorial Duplo / Split-Plot (Fator A e Fator B independentes)
        self.w_quant_fact = QWidget()
        qf_grid = QGridLayout(self.w_quant_fact)
        qf_grid.setContentsMargins(0, 0, 0, 0)
        qf_grid.setHorizontalSpacing(6)
        qf_grid.setVerticalSpacing(4)

        qf_grid.addWidget(QLabel("Fator A:"), 0, 0)
        self.cmb_fa_nature = QComboBox()
        self.cmb_fa_nature.addItems(["Qualitativo", "Quantitativo (Doses + Unidade)"])
        self.cmb_fa_nature.currentIndexChanged.connect(self._on_quant_controls_changed)
        qf_grid.addWidget(self.cmb_fa_nature, 0, 1)
        self.cmb_fa_unit = QComboBox()
        self.cmb_fa_unit.setEditable(True)
        self.cmb_fa_unit.addItems(DOSE_UNIT_PRESETS)
        self.cmb_fa_unit.setMinimumWidth(84)
        self.cmb_fa_unit.setToolTip("Unidade do Fator A (editável)")
        qf_grid.addWidget(self.cmb_fa_unit, 0, 2)
        self.txt_fa_doses = QLineEdit()
        self.txt_fa_doses.setPlaceholderText("Doses Fator A (ex.: 0; 50; 100; 150)")
        qf_grid.addWidget(self.txt_fa_doses, 0, 3)
        self.btn_apply_fa_doses = QPushButton("Aplicar A")
        self.btn_apply_fa_doses.clicked.connect(lambda: self._apply_factor_doses("A"))
        qf_grid.addWidget(self.btn_apply_fa_doses, 0, 4)

        qf_grid.addWidget(QLabel("Fator B:"), 1, 0)
        self.cmb_fb_nature = QComboBox()
        self.cmb_fb_nature.addItems(["Qualitativo", "Quantitativo (Doses + Unidade)"])
        self.cmb_fb_nature.currentIndexChanged.connect(self._on_quant_controls_changed)
        qf_grid.addWidget(self.cmb_fb_nature, 1, 1)
        self.cmb_fb_unit = QComboBox()
        self.cmb_fb_unit.setEditable(True)
        self.cmb_fb_unit.addItems(DOSE_UNIT_PRESETS)
        self.cmb_fb_unit.setMinimumWidth(84)
        self.cmb_fb_unit.setToolTip("Unidade do Fator B (editável)")
        qf_grid.addWidget(self.cmb_fb_unit, 1, 2)
        self.txt_fb_doses = QLineEdit()
        self.txt_fb_doses.setPlaceholderText("Doses Fator B (ex.: 0; 2,5; 5; 7,5)")
        qf_grid.addWidget(self.txt_fb_doses, 1, 3)
        self.btn_apply_fb_doses = QPushButton("Aplicar B")
        self.btn_apply_fb_doses.clicked.connect(lambda: self._apply_factor_doses("B"))
        qf_grid.addWidget(self.btn_apply_fb_doses, 1, 4)
        qf_grid.setColumnStretch(3, 1)
        q_lay.addWidget(self.w_quant_fact)
        t1_lay.addWidget(self.grp_quant)

        self.tbl_dict = QTableWidget()
        self.tbl_dict.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.tbl_dict.itemChanged.connect(self._on_dict_item_changed)
        t1_lay.addWidget(self.tbl_dict, 1)

        t1_btns = QHBoxLayout()
        btn_paste_t1 = QPushButton("Colar Lista do Excel (Ctrl+V)")
        btn_paste_t1.clicked.connect(self._paste_from_clipboard)
        btn_add_treat = QPushButton("+ Adicionar Tratamento")
        btn_add_treat.clicked.connect(self._add_dictionary_row)
        self.btn_add_treat = btn_add_treat
        t1_btns.addWidget(btn_paste_t1)
        t1_btns.addWidget(btn_add_treat)
        t1_btns.addStretch()
        t1_lay.addLayout(t1_btns)
        self.tabs.addTab(tab1, "1. Cadastro de Talhões")

        # Aba 2: Croqui Matricial 2D (Linha x Coluna) & Sorteio
        tab2 = QWidget()
        t2_lay = QVBoxLayout(tab2)

        self.w_rand_row = QWidget()
        rand_row = QHBoxLayout(self.w_rand_row)
        rand_row.setContentsMargins(0, 0, 0, 0)
        rand_row.addWidget(QLabel("Sorteio do Croqui:"))
        self.cmb_rand_design = QComboBox()
        self.cmb_rand_design.addItems([
            "Sequencial Cíclico",
            "DIC (Inteiramente Casualizado)",
            "DBC (Sorteio por Linha / Bloco)",
            "DBC (Sorteio por Coluna / Bloco)",
            "DQL (Quadrado Latino k x k)",
            "Parcelas Subdivididas (Faixas A x Subparcelas B)",
        ])
        rand_row.addWidget(self.cmb_rand_design, 1)
        rand_row.addWidget(QLabel("Semente (Seed):"))
        self.spn_seed = QSpinBox()
        self.spn_seed.setRange(0, 999999)
        self.spn_seed.setSpecialValueText("Aleatório")
        self.spn_seed.setValue(42)
        rand_row.addWidget(self.spn_seed)
        btn_sortear = QPushButton("Sortear Croqui")
        btn_sortear.clicked.connect(self._randomize_croqui)
        rand_row.addWidget(btn_sortear)
        t2_lay.addWidget(self.w_rand_row)

        self.tbl_croqui = QTableWidget()
        self.tbl_croqui.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.tbl_croqui.itemSelectionChanged.connect(self._sync_croqui_selection_to_canvas)
        self.tbl_croqui.itemChanged.connect(self._on_croqui_cell_changed)
        t2_lay.addWidget(self.tbl_croqui, 1)

        c_btns = QHBoxLayout()
        btn_paste_c = QPushButton("Colar Matriz 2D do Excel/CSV (Ctrl+V)")
        btn_paste_c.clicked.connect(self._paste_from_clipboard)
        btn_read_sel = QPushButton("Ler Seleção do Mapa")
        btn_read_sel.clicked.connect(self._read_canvas_selection_into_croqui)
        c_btns.addWidget(btn_paste_c)
        c_btns.addWidget(btn_read_sel)
        c_btns.addStretch()
        t2_lay.addLayout(c_btns)
        self.tabs.addTab(tab2, "2. Croqui Matricial 2D & Sorteio")

        lay.addWidget(self.tabs, 1)

        self.lbl_status = QLabel("")
        self.lbl_status.setStyleSheet("font-size: 8.4pt; color: #37474F;")
        lay.addWidget(self.lbl_status)

        foot = QHBoxLayout()
        btn_close = QPushButton("Fechar")
        btn_close.clicked.connect(self.reject)
        self.btn_apply = QPushButton("Aplicar na Tabela de Atributos da Camada")
        self.btn_apply.setStyleSheet(action_btn_stylesheet("#157006"))
        self.btn_apply.clicked.connect(self._on_apply_clicked)
        foot.addStretch()
        foot.addWidget(btn_close)
        foot.addWidget(self.btn_apply)
        lay.addLayout(foot)

    def set_layer(self, vlayer):
        """Define explicitamente a camada alvo (útil também para testes automatizados)."""
        if vlayer is not None and isinstance(vlayer, QgsVectorLayer) and vlayer.isValid():
            self.cmb_layer.setLayer(vlayer)
            self._on_layer_changed(vlayer)

    def _current_mode(self):
        return int(self.cmb_mode.currentData() if self.cmb_mode.currentData() is not None else AREA_MODE_TALHAO)

    def _on_layer_changed(self, lyr):
        self.vlayer = lyr if (isinstance(lyr, QgsVectorLayer) and lyr.isValid()) else None
        self._features_meta = []
        self._grid_map = {}
        if self.vlayer is None:
            self.tbl_dict.setRowCount(0)
            self.tbl_croqui.setRowCount(0)
            self.tbl_croqui.setColumnCount(0)
            self._sync_mode_visibility()
            self.lbl_status.setText("Selecione uma camada poligonal válida (Modo padrão: Talhões Comerciais).")
            return

        self._loading = True
        try:
            inferred = infer_vector_area_mode(self.vlayer)
            idx_m = 1 if inferred == "TALHAO" else 0
            self.cmb_mode.setCurrentIndex(idx_m)

            fnames = self.vlayer.fields().names()
            has_fac = ("Fator_A" in fnames) or ("Fator_B" in fnames)
            self.chk_factors.setChecked(has_fac)

            def _opt_float(feat, col_name):
                if col_name not in fnames:
                    return None
                raw_v = feat[col_name]
                if raw_v is None or str(raw_v).strip().upper() in ("", "NULL"):
                    return None
                try:
                    fv = float(str(raw_v).replace(",", "."))
                    return fv if math.isfinite(fv) else None
                except (TypeError, ValueError):
                    return None

            def _opt_str(feat, col_name, default=""):
                if col_name not in fnames:
                    return default
                raw_v = feat[col_name]
                if raw_v is None:
                    return default
                s = str(raw_v).strip()
                return default if s.upper() == "NULL" else s

            feats = list(self.vlayer.getFeatures())
            for i, ft in enumerate(feats, 1):
                g = ft.geometry()
                area_ha = compute_feature_area_ha(g, crs=self.vlayer.crs())
                pid = int(ft["Plot_ID"]) if ("Plot_ID" in fnames and ft["Plot_ID"] is not None) else i
                lin = int(ft["Linha"]) if ("Linha" in fnames and ft["Linha"] is not None) else 1
                col = int(ft["Coluna"]) if ("Coluna" in fnames and ft["Coluna"] is not None) else i
                blk = _opt_str(ft, "Bloco", f"B{lin:02d}") or f"B{lin:02d}"
                trt = _opt_str(ft, "Tratamento", f"T{((i - 1) % 4) + 1:02d}") or f"T{((i - 1) % 4) + 1:02d}"
                tcod = _opt_str(ft, "Trat_Cod", trt) or trt
                tal = _opt_str(ft, "Talhao", "") or _opt_str(ft, "Nome", "") or f"Talhao_{pid:02d}"
                cult = _opt_str(ft, "Cultivar", "")
                safra = _opt_str(ft, "Safra", "")
                zm = _opt_str(ft, "Zona_Manejo", "")
                fa = _opt_str(ft, "Fator_A", "")
                fb = _opt_str(ft, "Fator_B", "")
                t_tipo = _opt_str(ft, "Trat_Tipo", "Qualitativo") or "Qualitativo"
                d_val = _opt_float(ft, "Dose_Val")
                d_unid = _opt_str(ft, "Dose_Unid", "")
                fa_tipo = _opt_str(ft, "FatorA_Tipo", "Qualitativo") or "Qualitativo"
                fa_val = _opt_float(ft, "FatorA_Val")
                fa_unid = _opt_str(ft, "FatorA_Unid", "")
                fb_tipo = _opt_str(ft, "FatorB_Tipo", "Qualitativo") or "Qualitativo"
                fb_val = _opt_float(ft, "FatorB_Val")
                fb_unid = _opt_str(ft, "FatorB_Unid", "")
                self._features_meta.append({
                    "fid": ft.id(),
                    "Plot_ID": pid,
                    "Linha": lin,
                    "Coluna": col,
                    "Bloco": blk,
                    "Tratamento": trt,
                    "Trat_Cod": tcod,
                    "Talhao": tal,
                    "Cultivar": cult,
                    "Safra": safra,
                    "Zona_Manejo": zm,
                    "Fator_A": fa,
                    "Fator_B": fb,
                    "Trat_Tipo": t_tipo,
                    "Dose_Val": d_val,
                    "Dose_Unid": d_unid,
                    "FatorA_Tipo": fa_tipo,
                    "FatorA_Val": fa_val,
                    "FatorA_Unid": fa_unid,
                    "FatorB_Tipo": fb_tipo,
                    "FatorB_Val": fb_val,
                    "FatorB_Unid": fb_unid,
                    "Area_ha": area_ha,
                })

            # Recarrega controles quantitativos a partir dos metadados da camada
            nat_info = infer_treatment_nature_from_layer(self.vlayer)
            is_q_uni = (nat_info.get("treatment_nature") == "Quantitativo")
            self.cmb_trat_nature.setCurrentIndex(1 if is_q_uni else 0)
            self.cmb_dose_unit.setCurrentText(str(nat_info.get("dose_unit") or ""))
            d_list = nat_info.get("doses") or []
            self.txt_doses.setText("; ".join(format_dose_label(v, "") for v in d_list) if is_q_uni and d_list else "")
            if is_q_uni:
                for fm in self._features_meta:
                    fm["Trat_Tipo"] = "Quantitativo"
                    if fm["Dose_Val"] is None and fm["Tratamento"] in (nat_info.get("dose_map") or {}):
                        fm["Dose_Val"] = nat_info["dose_map"][fm["Tratamento"]]
                    if not fm["Dose_Unid"]:
                        fm["Dose_Unid"] = str(nat_info.get("dose_unit") or "")

            is_q_fa = (nat_info.get("factor_a_nature") == "Quantitativo")
            self.cmb_fa_nature.setCurrentIndex(1 if is_q_fa else 0)
            self.cmb_fa_unit.setCurrentText(str(nat_info.get("factor_a_unit") or ""))
            fa_dlist = nat_info.get("factor_a_dose_list") or []
            self.txt_fa_doses.setText("; ".join(format_dose_label(v, "") for v in fa_dlist) if is_q_fa and fa_dlist else "")

            is_q_fb = (nat_info.get("factor_b_nature") == "Quantitativo")
            self.cmb_fb_nature.setCurrentIndex(1 if is_q_fb else 0)
            self.cmb_fb_unit.setCurrentText(str(nat_info.get("factor_b_unit") or ""))
            fb_dlist = nat_info.get("factor_b_dose_list") or []
            self.txt_fb_doses.setText("; ".join(format_dose_label(v, "") for v in fb_dlist) if is_q_fb and fb_dlist else "")
        finally:
            self._loading = False

        self._sync_mode_visibility()
        self._populate_tables()
        self.lbl_status.setText(
            f"Camada '{self.vlayer.name()}' carregada ({len(self._features_meta)} feição/feições | Modo: {'Talhões' if self._current_mode() == AREA_MODE_TALHAO else 'Experimento'})."
        )

    def _on_mode_changed(self):
        if self._loading:
            return
        self._sync_mode_visibility()
        self._populate_tables()

    def _sync_mode_visibility(self):
        is_talhao = (self._current_mode() == AREA_MODE_TALHAO)
        use_fac = (not is_talhao) and self.chk_factors.isChecked()
        self.chk_factors.setVisible(not is_talhao)
        self.btn_add_treat.setVisible(not is_talhao)
        if hasattr(self, "grp_quant") and self.grp_quant is not None:
            self.grp_quant.setVisible(not is_talhao)
            self.w_quant_unif.setVisible((not is_talhao) and (not use_fac))
            self.w_quant_fact.setVisible(use_fac)
            q_uni = (self.cmb_trat_nature.currentIndex() == 1)
            for w in (self.lbl_dose_unit, self.cmb_dose_unit, self.lbl_doses, self.txt_doses, self.btn_apply_doses):
                w.setEnabled(q_uni)
            q_fa = (self.cmb_fa_nature.currentIndex() == 1)
            for w in (self.cmb_fa_unit, self.txt_fa_doses, self.btn_apply_fa_doses):
                w.setEnabled(q_fa)
            q_fb = (self.cmb_fb_nature.currentIndex() == 1)
            for w in (self.cmb_fb_unit, self.txt_fb_doses, self.btn_apply_fb_doses):
                w.setEnabled(q_fb)
        if hasattr(self, "w_rand_row") and self.w_rand_row is not None:
            self.w_rand_row.setVisible(not is_talhao)
        if hasattr(self, "tabs") and self.tabs is not None:
            self.tabs.setTabText(0, "1. Cadastro de Talhões" if is_talhao else "1. Tratamentos Experimentais")
            self.tabs.setTabText(1, "2. Matriz 2D de Talhões" if is_talhao else "2. Croqui Matricial 2D & Sorteio")
        if not self._loading:
            self._populate_dict_table()

    def _on_quant_controls_changed(self):
        if self._loading:
            return
        if not self.chk_factors.isChecked():
            is_q = (self.cmb_trat_nature.currentIndex() == 1)
            u = self.cmb_dose_unit.currentText().strip()
            for fm in self._features_meta:
                fm["Trat_Tipo"] = "Quantitativo" if is_q else "Qualitativo"
                if is_q:
                    fm["Dose_Unid"] = u
                    if fm.get("Dose_Val") is None:
                        dv, _du = extract_numeric_dose(fm.get("Tratamento"))
                        if dv is not None:
                            fm["Dose_Val"] = dv
                else:
                    fm["Dose_Val"] = None
                    fm["Dose_Unid"] = ""
        else:
            q_fa = (self.cmb_fa_nature.currentIndex() == 1)
            q_fb = (self.cmb_fb_nature.currentIndex() == 1)
            ua = self.cmb_fa_unit.currentText().strip()
            ub = self.cmb_fb_unit.currentText().strip()
            for fm in self._features_meta:
                fm["FatorA_Tipo"] = "Quantitativo" if q_fa else "Qualitativo"
                fm["FatorA_Unid"] = ua if q_fa else ""
                if q_fa and fm.get("FatorA_Val") is None:
                    dv, _ = extract_numeric_dose(fm.get("Fator_A"))
                    if dv is not None:
                        fm["FatorA_Val"] = dv
                elif not q_fa:
                    fm["FatorA_Val"] = None
                fm["FatorB_Tipo"] = "Quantitativo" if q_fb else "Qualitativo"
                fm["FatorB_Unid"] = ub if q_fb else ""
                if q_fb and fm.get("FatorB_Val") is None:
                    dv, _ = extract_numeric_dose(fm.get("Fator_B"))
                    if dv is not None:
                        fm["FatorB_Val"] = dv
                elif not q_fb:
                    fm["FatorB_Val"] = None
        self._sync_mode_visibility()

    def _on_unit_text_changed(self, text):
        if self._loading or self.cmb_trat_nature.currentIndex() != 1:
            return
        u = str(text or "").strip()
        for fm in self._features_meta:
            fm["Dose_Unid"] = u

    def _apply_unifactor_doses(self):
        """Aplica lista de doses + unidade aos códigos de tratamento (T01, T02...) no croqui unifatorial."""
        doses = parse_dose_values(self.txt_doses.text())
        if len(doses) < 2:
            QMessageBox.warning(
                self,
                "Doses Quantitativas",
                "Informe ao menos 2 doses numéricas válidas separadas por ';', ',' ou espaço (ex.: 0; 50; 100; 150; 200).",
            )
            return
        unit = self.cmb_dose_unit.currentText().strip()
        self.cmb_trat_nature.setCurrentIndex(1)

        # Mapeia códigos existentes ordenados para as doses informadas
        codes = []
        seen_c = set()
        for fm in self._features_meta:
            tc = fm["Trat_Cod"] or fm["Tratamento"] or "T01"
            if tc not in seen_c:
                seen_c.add(tc)
                codes.append(tc)
        codes.sort()

        if codes:
            code_to_dose = {tc: doses[i % len(doses)] for i, tc in enumerate(codes)}
            for fm in self._features_meta:
                tc = fm["Trat_Cod"] or fm["Tratamento"] or "T01"
                dv = code_to_dose[tc]
                fm["Tratamento"] = format_dose_label(dv, unit)
                fm["Trat_Tipo"] = "Quantitativo"
                fm["Dose_Val"] = float(dv)
                fm["Dose_Unid"] = unit

        self._populate_tables()
        self.lbl_status.setText(
            f"{len(doses)} dose(s) aplicada(s) ({', '.join(format_dose_label(d, unit) for d in doses)}). "
            "Clique em 'Aplicar na Tabela de Atributos' para gravar na camada."
        )

    def _apply_factor_doses(self, axis="A"):
        """Aplica doses quantitativas + unidade ao Fator A ou Fator B (Fatorial / Split-Plot)."""
        is_a = (str(axis).upper() == "A")
        txt_w = self.txt_fa_doses if is_a else self.txt_fb_doses
        unit_w = self.cmb_fa_unit if is_a else self.cmb_fb_unit
        nat_w = self.cmb_fa_nature if is_a else self.cmb_fb_nature

        doses = parse_dose_values(txt_w.text())
        if len(doses) < 2:
            QMessageBox.warning(
                self,
                f"Doses Fator {axis}",
                f"Informe ao menos 2 doses numéricas válidas para o Fator {axis} (ex.: 0; 50; 100; 150).",
            )
            return

        unit = unit_w.currentText().strip()
        nat_w.setCurrentIndex(1)
        f_col = "Fator_A" if is_a else "Fator_B"
        t_col = "FatorA_Tipo" if is_a else "FatorB_Tipo"
        v_col = "FatorA_Val" if is_a else "FatorB_Val"
        u_col = "FatorA_Unid" if is_a else "FatorB_Unid"

        existing_lvls = sorted({fm[f_col] for fm in self._features_meta if str(fm.get(f_col) or "").strip()})
        if existing_lvls:
            lvl_map = {lv: doses[i % len(doses)] for i, lv in enumerate(existing_lvls)}
            for fm in self._features_meta:
                lv = str(fm.get(f_col) or "").strip()
                dv = lvl_map.get(lv, doses[0])
                fm[f_col] = format_dose_label(dv, unit)
                fm[t_col] = "Quantitativo"
                fm[v_col] = float(dv)
                fm[u_col] = unit
        else:
            # Se a coluna do fator ainda estava vazia, distribui ciclicamente pelos códigos de tratamento
            codes = sorted({(fm["Trat_Cod"] or fm["Tratamento"] or "T01") for fm in self._features_meta})
            code_map = {tc: doses[i % len(doses)] for i, tc in enumerate(codes)}
            for fm in self._features_meta:
                tc = fm["Trat_Cod"] or fm["Tratamento"] or "T01"
                dv = code_map[tc]
                fm[f_col] = format_dose_label(dv, unit)
                fm[t_col] = "Quantitativo"
                fm[v_col] = float(dv)
                fm[u_col] = unit

        self._populate_tables()
        self.lbl_status.setText(
            f"Doses do Fator {axis} aplicadas ({', '.join(format_dose_label(d, unit) for d in doses)}). "
            "Clique em 'Aplicar na Tabela de Atributos' para gravar na camada."
        )

    def _populate_tables(self):
        self._populate_dict_table()
        self._populate_croqui_table()

    def _populate_dict_table(self):
        self._loading = True
        try:
            is_talhao = (self._current_mode() == AREA_MODE_TALHAO)
            self.tbl_dict.clear()
            if is_talhao:
                self.lbl_tab1_hint.setText(
                    "Modo Talhões Comerciais: edite o nome de cada talhão, cultivar, safra e zona de manejo. "
                    "As colunas Bloco e Tratamento são omitidas para compatibilidade direta com 3B (Talhões) e 3C (Séries Temporais)."
                )
                cols = ["Plot_ID", "Talhao", "Cultivar", "Safra", "Zona_Manejo", "Area_ha"]
                self.tbl_dict.setColumnCount(len(cols))
                self.tbl_dict.setHorizontalHeaderLabels(cols)
                self.tbl_dict.setRowCount(len(self._features_meta))
                for r_i, fm in enumerate(self._features_meta):
                    for c_i, key in enumerate(cols):
                        val = f"{fm[key]:.4f}" if key == "Area_ha" else str(fm[key])
                        it = QTableWidgetItem(val)
                        if key in ("Plot_ID", "Area_ha"):
                            it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                        self.tbl_dict.setItem(r_i, c_i, it)
            else:
                use_fac = self.chk_factors.isChecked()
                is_q_uni = (not use_fac) and (self.cmb_trat_nature.currentIndex() == 1)
                self.lbl_tab1_hint.setText(
                    "Modo Experimento Agronômico: renomeie códigos (T01 → nome real) ou defina Doses + Unidade acima "
                    "para habilitar Regressão Polinomial automática na Etapa 3C."
                )
                if use_fac:
                    cols = ["Trat_Cod", "Nome do Tratamento", "Fator_A", "Fator_B", "N_Parcelas"]
                elif is_q_uni:
                    cols = ["Trat_Cod", "Nome do Tratamento", "Dose_Val", "N_Parcelas"]
                else:
                    cols = ["Trat_Cod", "Nome do Tratamento", "N_Parcelas"]
                self.tbl_dict.setColumnCount(len(cols))
                self.tbl_dict.setHorizontalHeaderLabels(cols)

                seen = {}
                for fm in self._features_meta:
                    tc = fm["Trat_Cod"] or fm["Tratamento"] or "T01"
                    if tc not in seen:
                        seen[tc] = {
                            "nome": fm["Tratamento"] or tc,
                            "fa": fm["Fator_A"],
                            "fb": fm["Fator_B"],
                            "dose": fm.get("Dose_Val"),
                            "n": 0,
                        }
                    seen[tc]["n"] += 1

                codes = sorted(seen.keys())
                self.tbl_dict.setRowCount(len(codes))
                for r_i, tc in enumerate(codes):
                    info = seen[tc]
                    if use_fac:
                        row_vals = [tc, info["nome"], info["fa"], info["fb"], str(info["n"])]
                    elif is_q_uni:
                        d_s = format_dose_label(info["dose"], "") if info["dose"] is not None else ""
                        row_vals = [tc, info["nome"], d_s, str(info["n"])]
                    else:
                        row_vals = [tc, info["nome"], str(info["n"])]
                    for c_i, v in enumerate(row_vals):
                        it = QTableWidgetItem(str(v))
                        if c_i in (0, len(row_vals) - 1):
                            it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                        self.tbl_dict.setItem(r_i, c_i, it)
        finally:
            self._loading = False

    def _color_for_label(self, label):
        key = str(label or "").strip()
        if key not in self._treat_color_cache:
            idx = len(self._treat_color_cache) % len(_CROQUI_COLORS)
            self._treat_color_cache[key] = QColor(_CROQUI_COLORS[idx])
        return self._treat_color_cache[key]

    def _populate_croqui_table(self):
        self._loading = True
        try:
            self.tbl_croqui.clear()
            self._grid_map = {}
            if not self._features_meta:
                self.tbl_croqui.setRowCount(0)
                self.tbl_croqui.setColumnCount(0)
                return

            rows_vals = sorted({fm["Linha"] for fm in self._features_meta})
            cols_vals = sorted({fm["Coluna"] for fm in self._features_meta})
            r_idx_map = {rv: i for i, rv in enumerate(rows_vals)}
            c_idx_map = {cv: i for i, cv in enumerate(cols_vals)}

            self.tbl_croqui.setRowCount(len(rows_vals))
            self.tbl_croqui.setColumnCount(len(cols_vals))
            self.tbl_croqui.setVerticalHeaderLabels([f"L{rv:02d}" for rv in rows_vals])
            self.tbl_croqui.setHorizontalHeaderLabels([f"C{cv:02d}" for cv in cols_vals])

            is_talhao = (self._current_mode() == AREA_MODE_TALHAO)
            for fm in self._features_meta:
                ri = r_idx_map[fm["Linha"]]
                ci = c_idx_map[fm["Coluna"]]
                self._grid_map[(ri, ci)] = fm
                txt = fm["Talhao"] if is_talhao else fm["Tratamento"]
                it = QTableWidgetItem(txt)
                it.setBackground(QBrush(self._color_for_label(txt)))
                it.setForeground(QBrush(QColor("#111111")))
                it.setToolTip(f"Plot_ID={fm['Plot_ID']} | {fm['Bloco']} | Área={fm['Area_ha']:.4f} ha")
                self.tbl_croqui.setItem(ri, ci, it)
        finally:
            self._loading = False

    def _add_dictionary_row(self):
        r = self.tbl_dict.rowCount()
        self._loading = True
        try:
            self.tbl_dict.insertRow(r)
            tc = f"T{r + 1:02d}"
            it0 = QTableWidgetItem(tc)
            it0.setFlags(it0.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.tbl_dict.setItem(r, 0, it0)
            self.tbl_dict.setItem(r, 1, QTableWidgetItem(tc))
            if self.chk_factors.isChecked():
                self.tbl_dict.setItem(r, 2, QTableWidgetItem(""))
                self.tbl_dict.setItem(r, 3, QTableWidgetItem(""))
                it_n = QTableWidgetItem("0")
                it_n.setFlags(it_n.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.tbl_dict.setItem(r, 4, it_n)
            elif self.cmb_trat_nature.currentIndex() == 1:
                self.tbl_dict.setItem(r, 2, QTableWidgetItem(""))
                it_n = QTableWidgetItem("0")
                it_n.setFlags(it_n.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.tbl_dict.setItem(r, 3, it_n)
            else:
                it_n = QTableWidgetItem("0")
                it_n.setFlags(it_n.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.tbl_dict.setItem(r, 2, it_n)
        finally:
            self._loading = False

    def _on_dict_item_changed(self, item):
        if self._loading or item is None:
            return
        r = item.row()
        c = item.column()
        if self._current_mode() == AREA_MODE_TALHAO:
            if 0 <= r < len(self._features_meta):
                keys = ["Plot_ID", "Talhao", "Cultivar", "Safra", "Zona_Manejo", "Area_ha"]
                if 1 <= c <= 4:
                    self._features_meta[r][keys[c]] = item.text().strip()
                    self._populate_croqui_table()
        else:
            tc_item = self.tbl_dict.item(r, 0)
            if tc_item is None:
                return
            tc = tc_item.text().strip()
            new_val = item.text().strip()
            use_fac = self.chk_factors.isChecked()
            is_q_uni = (not use_fac) and (self.cmb_trat_nature.currentIndex() == 1)
            unit_u = self.cmb_dose_unit.currentText().strip()
            for fm in self._features_meta:
                if fm["Trat_Cod"] == tc or fm["Tratamento"] == tc:
                    if c == 1 and new_val:
                        fm["Tratamento"] = new_val
                        if is_q_uni:
                            dv, du = extract_numeric_dose(new_val)
                            if dv is not None:
                                fm["Dose_Val"] = dv
                                fm["Dose_Unid"] = unit_u or du
                    elif is_q_uni and c == 2:
                        dv, _du = extract_numeric_dose(new_val)
                        fm["Dose_Val"] = dv
                        fm["Trat_Tipo"] = "Quantitativo"
                        fm["Dose_Unid"] = unit_u
                        if dv is not None:
                            fm["Tratamento"] = format_dose_label(dv, unit_u)
                    elif use_fac and c == 2:
                        fm["Fator_A"] = new_val
                        if self.cmb_fa_nature.currentIndex() == 1:
                            dv, du = extract_numeric_dose(new_val)
                            fm["FatorA_Val"] = dv
                            fm["FatorA_Tipo"] = "Quantitativo"
                            fm["FatorA_Unid"] = self.cmb_fa_unit.currentText().strip() or du
                    elif use_fac and c == 3:
                        fm["Fator_B"] = new_val
                        if self.cmb_fb_nature.currentIndex() == 1:
                            dv, du = extract_numeric_dose(new_val)
                            fm["FatorB_Val"] = dv
                            fm["FatorB_Tipo"] = "Quantitativo"
                            fm["FatorB_Unid"] = self.cmb_fb_unit.currentText().strip() or du
            self._populate_croqui_table()

    def _on_croqui_cell_changed(self, item):
        if self._loading or item is None:
            return
        fm = self._grid_map.get((item.row(), item.column()))
        if fm is None:
            return
        txt = item.text().strip()
        if self._current_mode() == AREA_MODE_TALHAO:
            fm["Talhao"] = txt or fm["Talhao"]
        else:
            fm["Tratamento"] = txt or fm["Tratamento"]
            if not fm["Trat_Cod"]:
                fm["Trat_Cod"] = fm["Tratamento"]
        self._loading = True
        try:
            item.setBackground(QBrush(self._color_for_label(txt)))
        finally:
            self._loading = False
        self._populate_dict_table()

    def _sync_croqui_selection_to_canvas(self):
        if self._loading or self.vlayer is None:
            return
        fids = []
        for idx in self.tbl_croqui.selectedIndexes():
            fm = self._grid_map.get((idx.row(), idx.column()))
            if fm is not None:
                fids.append(fm["fid"])
        try:
            self.vlayer.selectByIds(fids)
        except Exception:
            pass

    def _read_canvas_selection_into_croqui(self):
        if self.vlayer is None:
            return
        sel_ids = set(self.vlayer.selectedFeatureIds())
        self._loading = True
        try:
            self.tbl_croqui.clearSelection()
            for (ri, ci), fm in self._grid_map.items():
                if fm["fid"] in sel_ids:
                    it = self.tbl_croqui.item(ri, ci)
                    if it is not None:
                        it.setSelected(True)
        finally:
            self._loading = False

    def _get_dictionary_treatments(self):
        treats = []
        if self._current_mode() == AREA_MODE_EXPERIMENTO:
            for r in range(self.tbl_dict.rowCount()):
                tc = self.tbl_dict.item(r, 0).text().strip() if self.tbl_dict.item(r, 0) else f"T{r + 1:02d}"
                nm = self.tbl_dict.item(r, 1).text().strip() if self.tbl_dict.item(r, 1) else tc
                fa = self.tbl_dict.item(r, 2).text().strip() if (self.chk_factors.isChecked() and self.tbl_dict.item(r, 2)) else ""
                fb = self.tbl_dict.item(r, 3).text().strip() if (self.chk_factors.isChecked() and self.tbl_dict.item(r, 3)) else ""
                treats.append((tc, nm or tc, fa, fb))
        if not treats:
            treats = [(f"T{i:02d}", f"T{i:02d}", "", "") for i in range(1, 5)]
        return treats

    def _randomize_croqui(self):
        if not self._features_meta:
            return
        mode_idx = self.cmb_rand_design.currentIndex()
        seed_val = int(self.spn_seed.value())
        rng = random.Random(seed_val) if seed_val > 0 else random.Random()
        treats = self._get_dictionary_treatments()
        nt = len(treats)

        nr = self.tbl_croqui.rowCount()
        nc = self.tbl_croqui.columnCount()
        if nr <= 0 or nc <= 0:
            return

        if mode_idx == 0:  # Sequencial
            k = 0
            for ri in range(nr):
                for ci in range(nc):
                    fm = self._grid_map.get((ri, ci))
                    if fm:
                        tc, nm, fa, fb = treats[k % nt]
                        fm.update({"Trat_Cod": tc, "Tratamento": nm, "Fator_A": fa, "Fator_B": fb, "Bloco": f"B{ri + 1:02d}"})
                        k += 1
        elif mode_idx == 1:  # DIC
            all_fms = [self._grid_map[(ri, ci)] for ri in range(nr) for ci in range(nc) if (ri, ci) in self._grid_map]
            pool = [treats[i % nt] for i in range(len(all_fms))]
            rng.shuffle(pool)
            for fm, (tc, nm, fa, fb) in zip(all_fms, pool):
                fm.update({"Trat_Cod": tc, "Tratamento": nm, "Fator_A": fa, "Fator_B": fb})
        elif mode_idx == 2:  # DBC por Linha
            for ri in range(nr):
                row_fms = [self._grid_map[(ri, ci)] for ci in range(nc) if (ri, ci) in self._grid_map]
                pool = [treats[i % nt] for i in range(len(row_fms))]
                rng.shuffle(pool)
                for fm, (tc, nm, fa, fb) in zip(row_fms, pool):
                    fm.update({"Trat_Cod": tc, "Tratamento": nm, "Fator_A": fa, "Fator_B": fb, "Bloco": f"B{ri + 1:02d}"})
        elif mode_idx == 3:  # DBC por Coluna
            for ci in range(nc):
                col_fms = [self._grid_map[(ri, ci)] for ri in range(nr) if (ri, ci) in self._grid_map]
                pool = [treats[i % nt] for i in range(len(col_fms))]
                rng.shuffle(pool)
                for fm, (tc, nm, fa, fb) in zip(col_fms, pool):
                    fm.update({"Trat_Cod": tc, "Tratamento": nm, "Fator_A": fa, "Fator_B": fb, "Bloco": f"B{ci + 1:02d}"})
        elif mode_idx == 4:  # DQL Quadrado Latino
            k_dim = min(nr, nc)
            ls_mat = generate_latin_square_matrix(k_dim, seed=(seed_val if seed_val > 0 else None))
            code_map = {f"T{i + 1:02d}": treats[i % nt] for i in range(k_dim)}
            for ri in range(nr):
                for ci in range(nc):
                    fm = self._grid_map.get((ri, ci))
                    if fm:
                        sym = ls_mat[ri % k_dim][ci % k_dim]
                        tc, nm, fa, fb = code_map[sym]
                        fm.update({"Trat_Cod": tc, "Tratamento": nm, "Fator_A": fa, "Fator_B": fb, "Bloco": f"B{ri + 1:02d}"})
        else:  # Split-Plot: sorteia parcelas principais (Fator A) e dentro delas subparcelas (Fator B)
            fa_levels = sorted({t[2] for t in treats if t[2]}) or ["A1", "A2"]
            fb_levels = sorted({t[3] for t in treats if t[3]}) or ["B1", "B2"]
            for ri in range(nr):
                a_ord = list(fa_levels)
                rng.shuffle(a_ord)
                col_seq = []
                for ai in a_ord:
                    b_ord = list(fb_levels)
                    rng.shuffle(b_ord)
                    for bj in b_ord:
                        col_seq.append((ai, bj))
                for ci in range(nc):
                    fm = self._grid_map.get((ri, ci))
                    if fm:
                        ai, bj = col_seq[ci % len(col_seq)]
                        comb = f"{ai}_{bj}"
                        fm.update({"Trat_Cod": comb, "Tratamento": comb, "Fator_A": ai, "Fator_B": bj, "Bloco": f"B{ri + 1:02d}"})
            self.chk_factors.setChecked(True)

        self._sync_numeric_doses_from_labels()
        self._populate_tables()
        self.lbl_status.setText(f"Sorteio '{self.cmb_rand_design.currentText()}' aplicado ao croqui (clique em Aplicar para gravar na camada).")

    def _sync_numeric_doses_from_labels(self):
        """Sincroniza Dose_Val / FatorA_Val / FatorB_Val a partir dos rótulos ativos após sorteio ou colagem."""
        use_fac = self.chk_factors.isChecked()
        is_q_uni = (not use_fac) and (self.cmb_trat_nature.currentIndex() == 1)
        q_fa = use_fac and (self.cmb_fa_nature.currentIndex() == 1)
        q_fb = use_fac and (self.cmb_fb_nature.currentIndex() == 1)
        u_uni = self.cmb_dose_unit.currentText().strip()
        u_a = self.cmb_fa_unit.currentText().strip()
        u_b = self.cmb_fb_unit.currentText().strip()
        for fm in self._features_meta:
            if is_q_uni:
                dv, du = extract_numeric_dose(fm.get("Tratamento"))
                fm["Trat_Tipo"] = "Quantitativo"
                fm["Dose_Val"] = dv
                fm["Dose_Unid"] = u_uni or du
            if q_fa:
                dva, dua = extract_numeric_dose(fm.get("Fator_A"))
                fm["FatorA_Tipo"] = "Quantitativo"
                fm["FatorA_Val"] = dva
                fm["FatorA_Unid"] = u_a or dua
            if q_fb:
                dvb, dub = extract_numeric_dose(fm.get("Fator_B"))
                fm["FatorB_Tipo"] = "Quantitativo"
                fm["FatorB_Val"] = dvb
                fm["FatorB_Unid"] = u_b or dub

    def apply_clipboard_text(self, raw_text):
        """Aplica texto tabular TSV/CSV (colado do Excel/Calc) na matriz 2D do croqui ou lista de nomes."""
        txt = str(raw_text or "").strip()
        if not txt or not self._features_meta:
            return 0
        delim = "\t" if "\t" in txt else (";" if ";" in txt else ",")
        reader = csv.reader(io.StringIO(txt), delimiter=delim)
        rows = [[c.strip() for c in r] for r in reader if any(c.strip() for c in r)]
        if not rows:
            return 0

        updated = 0
        is_talhao = (self._current_mode() == AREA_MODE_TALHAO)
        if len(rows) > 1 or (len(rows) == 1 and len(rows[0]) > 1):
            # Matriz 2D colada no croqui (Linha x Coluna)
            for ri, r_vals in enumerate(rows):
                for ci, cell_val in enumerate(r_vals):
                    fm = self._grid_map.get((ri, ci))
                    if fm is not None and cell_val:
                        if is_talhao:
                            fm["Talhao"] = cell_val
                        else:
                            fm["Tratamento"] = cell_val
                            if not fm["Trat_Cod"]:
                                fm["Trat_Cod"] = cell_val
                        updated += 1
        elif len(rows) == 1 and len(rows[0]) == 1:
            # Valor único aplicado às células selecionadas
            val = rows[0][0]
            for idx in self.tbl_croqui.selectedIndexes():
                fm = self._grid_map.get((idx.row(), idx.column()))
                if fm is not None:
                    if is_talhao:
                        fm["Talhao"] = val
                    else:
                        fm["Tratamento"] = val
                    updated += 1

        if updated > 0:
            self._sync_numeric_doses_from_labels()
            self._populate_tables()
            self.lbl_status.setText(f"{updated} célula(s) atualizada(s) a partir da área de transferência.")
        return updated

    def _paste_from_clipboard(self):
        cb = QApplication.clipboard()
        txt = cb.text() if cb is not None else ""
        if not txt.strip():
            QMessageBox.information(self, "Colar do Excel", "A área de transferência está vazia.")
            return
        self.apply_clipboard_text(txt)

    def keyPressEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier and event.key() == Qt.Key.Key_V:
            self._paste_from_clipboard()
            return
        super().keyPressEvent(event)

    def apply_changes_to_layer(self):
        """Grava alterações transacionalmente na camada vetorial, preservando todas as colunas espectrais existentes."""
        if self.vlayer is None or not self.vlayer.isValid():
            return False

        is_talhao = (self._current_mode() == AREA_MODE_TALHAO)
        use_fac = (not is_talhao) and self.chk_factors.isChecked()

        was_editing = self.vlayer.isEditable()
        if not was_editing:
            if not self.vlayer.startEditing():
                raise RuntimeError("Não foi possível iniciar edição na camada (verifique se o arquivo não está bloqueado).")

        try:
            existing_names = set(self.vlayer.fields().names())
            if is_talhao:
                needed = [
                    ("Plot_ID", "int"),
                    ("Talhao", "string"),
                    ("Cultivar", "string"),
                    ("Safra", "string"),
                    ("Zona_Manejo", "string"),
                    ("Area_ha", "double"),
                    ("Codigo", "string"),
                ]
            else:
                needed = [
                    ("Plot_ID", "int"),
                    ("Linha", "int"),
                    ("Coluna", "int"),
                    ("Bloco", "string"),
                    ("Tratamento", "string"),
                    ("Trat_Cod", "string"),
                    ("Trat_Tipo", "string"),
                    ("Dose_Val", "double"),
                    ("Dose_Unid", "string"),
                    ("Codigo", "string"),
                    ("Area_ha", "double"),
                ]
                if use_fac:
                    needed.extend([
                        ("Fator_A", "string"),
                        ("Fator_B", "string"),
                        ("FatorA_Tipo", "string"),
                        ("FatorA_Val", "double"),
                        ("FatorA_Unid", "string"),
                        ("FatorB_Tipo", "string"),
                        ("FatorB_Val", "double"),
                        ("FatorB_Unid", "string"),
                    ])

            to_add = [make_qgs_field(nm, kind) for nm, kind in needed if nm not in existing_names]
            if to_add:
                for fld in to_add:
                    self.vlayer.addAttribute(fld)
                self.vlayer.updateFields()

            # Em modo TALHAO puro (sem métricas experimentais dependentes), remove Tratamento/Bloco se existirem
            # para garantir que a 03D jamais dispare ANOVA espúria em talhões comerciais
            if is_talhao:
                del_idxs = [
                    self.vlayer.fields().indexFromName(cn)
                    for cn in (
                        "Tratamento", "Trat_Cod", "Trat_Tipo", "Dose_Val", "Dose_Unid",
                        "Bloco", "Fator_A", "Fator_B",
                        "FatorA_Tipo", "FatorA_Val", "FatorA_Unid",
                        "FatorB_Tipo", "FatorB_Val", "FatorB_Unid",
                    )
                    if self.vlayer.fields().indexFromName(cn) >= 0
                ]
                if del_idxs:
                    self.vlayer.deleteAttributes(del_idxs)
                    self.vlayer.updateFields()

            flds = self.vlayer.fields()
            fidx = {flds.at(i).name(): i for i in range(flds.count())}
            has_rotulo = "Rotulo" in fidx

            existing_rot = {}
            if has_rotulo:
                for ft in self.vlayer.getFeatures():
                    existing_rot[ft.id()] = str(ft["Rotulo"] or "")

            for fm in self._features_meta:
                fid = fm["fid"]
                updates = {}
                if is_talhao:
                    cod = f"TAL_{int(fm['Plot_ID']):03d}"
                    vals = {
                        "Plot_ID": int(fm["Plot_ID"]),
                        "Talhao": str(fm["Talhao"]),
                        "Cultivar": str(fm["Cultivar"]),
                        "Safra": str(fm["Safra"]),
                        "Zona_Manejo": str(fm["Zona_Manejo"]),
                        "Area_ha": float(fm["Area_ha"]),
                        "Codigo": cod,
                    }
                    lbl_top = str(fm["Talhao"])
                else:
                    cod = f"P{int(fm['Plot_ID']):03d}_{fm['Bloco']}_{fm['Trat_Cod'] or fm['Tratamento']}"
                    is_q_uni = (not use_fac) and (self.cmb_trat_nature.currentIndex() == 1)
                    u_uni = self.cmb_dose_unit.currentText().strip() if is_q_uni else ""
                    dv_uni = fm.get("Dose_Val")
                    if is_q_uni and dv_uni is None:
                        dv_uni, _ = extract_numeric_dose(fm["Tratamento"])
                    vals = {
                        "Plot_ID": int(fm["Plot_ID"]),
                        "Linha": int(fm["Linha"]),
                        "Coluna": int(fm["Coluna"]),
                        "Bloco": str(fm["Bloco"]),
                        "Tratamento": str(fm["Tratamento"]),
                        "Trat_Cod": str(fm["Trat_Cod"] or fm["Tratamento"]),
                        "Trat_Tipo": "Quantitativo" if is_q_uni else "Qualitativo",
                        "Dose_Val": (float(dv_uni) if (is_q_uni and dv_uni is not None) else None),
                        "Dose_Unid": u_uni if is_q_uni else "",
                        "Codigo": cod,
                        "Area_ha": float(fm["Area_ha"]),
                    }
                    if use_fac:
                        q_fa = (self.cmb_fa_nature.currentIndex() == 1)
                        q_fb = (self.cmb_fb_nature.currentIndex() == 1)
                        ua = self.cmb_fa_unit.currentText().strip() if q_fa else ""
                        ub = self.cmb_fb_unit.currentText().strip() if q_fb else ""
                        dva = fm.get("FatorA_Val")
                        if q_fa and dva is None:
                            dva, _ = extract_numeric_dose(fm["Fator_A"])
                        dvb = fm.get("FatorB_Val")
                        if q_fb and dvb is None:
                            dvb, _ = extract_numeric_dose(fm["Fator_B"])
                        vals["Fator_A"] = str(fm["Fator_A"])
                        vals["Fator_B"] = str(fm["Fator_B"])
                        vals["FatorA_Tipo"] = "Quantitativo" if q_fa else "Qualitativo"
                        vals["FatorA_Val"] = float(dva) if (q_fa and dva is not None) else None
                        vals["FatorA_Unid"] = ua if q_fa else ""
                        vals["FatorB_Tipo"] = "Quantitativo" if q_fb else "Qualitativo"
                        vals["FatorB_Val"] = float(dvb) if (q_fb and dvb is not None) else None
                        vals["FatorB_Unid"] = ub if q_fb else ""
                    lbl_top = str(fm["Tratamento"])

                for k_name, v_val in vals.items():
                    if k_name in fidx:
                        updates[fidx[k_name]] = v_val

                if has_rotulo and existing_rot.get(fid):
                    old_lines = existing_rot[fid].splitlines()
                    if len(old_lines) >= 1 and not old_lines[0].startswith("["):
                        old_lines[0] = lbl_top
                        updates[fidx["Rotulo"]] = "\n".join(old_lines)

                if updates:
                    self.vlayer.changeAttributeValues(fid, updates)

            if not self.vlayer.commitChanges():
                errs = "; ".join(self.vlayer.commitErrors())
                self.vlayer.rollBack()
                raise RuntimeError(f"Falha ao salvar alterações na camada: {errs}")

            self.vlayer.setCustomProperty("gemap_area_mode", "TALHAO" if is_talhao else "EXPERIMENTO")
            if self.chk_categorized.isChecked():
                apply_categorized_plot_style(self.vlayer, field_name=("Talhao" if is_talhao else "Tratamento"))
            else:
                apply_plot_summary_style(self.vlayer, enable_labels=True)
            self.vlayer.triggerRepaint()
            return True
        except Exception:
            if self.vlayer.isEditable():
                self.vlayer.rollBack()
            raise

    def _on_apply_clicked(self):
        try:
            ok = self.apply_changes_to_layer()
            if ok:
                self.lbl_status.setText("Tabela de atributos atualizada com sucesso!")
                if self.iface and self.iface.messageBar():
                    mb = self.iface.messageBar()
                    getattr(mb, "pushSuccess", mb.pushInfo)(
                        PLUGIN_TITLE,
                        f"Croqui/atributos de '{self.vlayer.name()}' gravados com sucesso.",
                    )
        except Exception as exc:
            QMessageBox.critical(self, "Erro ao Salvar Croqui", str(exc))
