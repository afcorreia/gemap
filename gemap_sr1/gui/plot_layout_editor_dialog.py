# -*- coding: utf-8 -*-
"""Ferramenta 1D — Editor Interativo de Croqui Experimental 2D, Tratamentos e Talhões (GEMAP SR1 v0.30.0)."""
import csv
import io
import random
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor, QBrush
from qgis.PyQt.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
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
    apply_categorized_plot_style,
    apply_plot_summary_style,
    compute_feature_area_ha,
    generate_latin_square_matrix,
    infer_vector_area_mode,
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
            "Renomeie tratamentos (T01 → nome real), configure Fator A/B ou cadastre Talhões Comerciais com atualização automática da tabela de atributos (preservando índices já extraídos)."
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
        self.cmb_mode.addItem("Talhões Comerciais / Zonas de Manejo", AREA_MODE_TALHAO)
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
        self.tabs.addTab(tab1, "1. Tratamentos / Talhões")

        # Aba 2: Croqui Matricial 2D (Linha x Coluna) & Sorteio
        tab2 = QWidget()
        t2_lay = QVBoxLayout(tab2)

        rand_row = QHBoxLayout()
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
        t2_lay.addLayout(rand_row)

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
        return int(self.cmb_mode.currentData() if self.cmb_mode.currentData() is not None else AREA_MODE_EXPERIMENTO)

    def _on_layer_changed(self, lyr):
        self.vlayer = lyr if (isinstance(lyr, QgsVectorLayer) and lyr.isValid()) else None
        self._features_meta = []
        self._grid_map = {}
        if self.vlayer is None:
            self.tbl_dict.setRowCount(0)
            self.tbl_croqui.setRowCount(0)
            self.tbl_croqui.setColumnCount(0)
            self.lbl_status.setText("Selecione uma camada poligonal válida.")
            return

        self._loading = True
        try:
            inferred = infer_vector_area_mode(self.vlayer)
            idx_m = 1 if inferred == "TALHAO" else 0
            self.cmb_mode.setCurrentIndex(idx_m)

            fnames = self.vlayer.fields().names()
            has_fac = ("Fator_A" in fnames) or ("Fator_B" in fnames)
            self.chk_factors.setChecked(has_fac)

            feats = list(self.vlayer.getFeatures())
            for i, ft in enumerate(feats, 1):
                g = ft.geometry()
                area_ha = compute_feature_area_ha(g, crs=self.vlayer.crs())
                pid = int(ft["Plot_ID"]) if ("Plot_ID" in fnames and ft["Plot_ID"] is not None) else i
                lin = int(ft["Linha"]) if ("Linha" in fnames and ft["Linha"] is not None) else 1
                col = int(ft["Coluna"]) if ("Coluna" in fnames and ft["Coluna"] is not None) else i
                blk = str(ft["Bloco"]).strip() if ("Bloco" in fnames and ft["Bloco"] is not None) else f"B{lin:02d}"
                trt = str(ft["Tratamento"]).strip() if ("Tratamento" in fnames and ft["Tratamento"] is not None) else f"T{((i - 1) % 4) + 1:02d}"
                tcod = str(ft["Trat_Cod"]).strip() if ("Trat_Cod" in fnames and ft["Trat_Cod"] is not None) else trt
                tal = str(ft["Talhao"]).strip() if ("Talhao" in fnames and ft["Talhao"] is not None) else (
                    str(ft["Nome"]).strip() if ("Nome" in fnames and ft["Nome"] is not None) else f"Talhao_{pid:02d}"
                )
                cult = str(ft["Cultivar"]).strip() if ("Cultivar" in fnames and ft["Cultivar"] is not None) else ""
                safra = str(ft["Safra"]).strip() if ("Safra" in fnames and ft["Safra"] is not None) else ""
                zm = str(ft["Zona_Manejo"]).strip() if ("Zona_Manejo" in fnames and ft["Zona_Manejo"] is not None) else ""
                fa = str(ft["Fator_A"]).strip() if ("Fator_A" in fnames and ft["Fator_A"] is not None) else ""
                fb = str(ft["Fator_B"]).strip() if ("Fator_B" in fnames and ft["Fator_B"] is not None) else ""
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
                    "Area_ha": area_ha,
                })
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
        self.chk_factors.setVisible(not is_talhao)
        self.btn_add_treat.setVisible(not is_talhao)
        if not self._loading:
            self._populate_dict_table()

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
                self.lbl_tab1_hint.setText(
                    "Modo Experimento Agronômico: renomeie cada código (ex.: T01 → Testemunha) para atualizar automaticamente "
                    "todas as parcelas correspondentes no croqui e na tabela de atributos."
                )
                use_fac = self.chk_factors.isChecked()
                cols = ["Trat_Cod", "Nome do Tratamento"] + (["Fator_A", "Fator_B"] if use_fac else []) + ["N_Parcelas"]
                self.tbl_dict.setColumnCount(len(cols))
                self.tbl_dict.setHorizontalHeaderLabels(cols)

                seen = {}
                for fm in self._features_meta:
                    tc = fm["Trat_Cod"] or fm["Tratamento"] or "T01"
                    if tc not in seen:
                        seen[tc] = {"nome": fm["Tratamento"] or tc, "fa": fm["Fator_A"], "fb": fm["Fator_B"], "n": 0}
                    seen[tc]["n"] += 1

                codes = sorted(seen.keys())
                self.tbl_dict.setRowCount(len(codes))
                for r_i, tc in enumerate(codes):
                    info = seen[tc]
                    row_vals = [tc, info["nome"]] + ([info["fa"], info["fb"]] if use_fac else []) + [str(info["n"])]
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
            for fm in self._features_meta:
                if fm["Trat_Cod"] == tc or fm["Tratamento"] == tc:
                    if c == 1 and new_val:
                        fm["Tratamento"] = new_val
                    elif self.chk_factors.isChecked() and c == 2:
                        fm["Fator_A"] = new_val
                    elif self.chk_factors.isChecked() and c == 3:
                        fm["Fator_B"] = new_val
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

        self._populate_tables()
        self.lbl_status.setText(f"Sorteio '{self.cmb_rand_design.currentText()}' aplicado ao croqui (clique em Aplicar para gravar na camada).")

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
                    ("Codigo", "string"),
                    ("Area_ha", "double"),
                ]
                if use_fac:
                    needed.extend([("Fator_A", "string"), ("Fator_B", "string")])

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
                    for cn in ("Tratamento", "Trat_Cod", "Bloco", "Fator_A", "Fator_B")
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
                    vals = {
                        "Plot_ID": int(fm["Plot_ID"]),
                        "Linha": int(fm["Linha"]),
                        "Coluna": int(fm["Coluna"]),
                        "Bloco": str(fm["Bloco"]),
                        "Tratamento": str(fm["Tratamento"]),
                        "Trat_Cod": str(fm["Trat_Cod"] or fm["Tratamento"]),
                        "Codigo": cod,
                        "Area_ha": float(fm["Area_ha"]),
                    }
                    if use_fac:
                        vals["Fator_A"] = str(fm["Fator_A"])
                        vals["Fator_B"] = str(fm["Fator_B"])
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
