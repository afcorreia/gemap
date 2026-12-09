# -*- coding: utf-8 -*-
import os
from qgis.PyQt.QtCore import Qt, QUrl
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)
from qgis.PyQt.QtGui import QColor, QDesktopServices, QPixmap
from ..core.cartographic_layout import (
    export_bundle_to_cartographic_pdf,
    open_bundle_in_qgis_composer,
)
from ..core.pdf_exporter import PdfReportMetadataDialog
from ..core.qt_compat import exec_dialog
from ..core.report_bundle import (
    build_clean_report_stem,
    create_report_bundle,
    load_persisted_study_metadata,
    save_persisted_study_metadata,
    save_report_bundle_json,
)
from ..core.version import INSTITUTION_SHORT, PLUGIN_TITLE


class RelatorioEstatisticoDialog(QDialog):
    """Painel interativo experimental (DIC, DBC, DQL, Fatorial Duplo e Parcelas Subdivididas)
    com exportação nativa para PDF Cartográfico (QgsPrintLayout) + JSON canônico."""

    def __init__(
        self,
        results_list,
        chart_paths,
        out_dir,
        out_xlsx,
        plugin_dir,
        parent=None,
        report_bundle=None,
        json_path="",
        vector_layer=None,
        raster_layer=None,
        iface=None,
        on_export_xlsx=None,
        on_export_r=None,
    ):
        super().__init__(parent)
        self.results_list = results_list or []
        self.chart_items = self._normalize_charts(chart_paths)
        self.chart_paths = [c["path"] for c in self.chart_items]
        self.out_dir = out_dir or os.getcwd()
        self.out_xlsx = out_xlsx or ""
        self.json_path = json_path or ""
        self.plugin_dir = plugin_dir
        self.vector_layer = vector_layer
        self.raster_layer = raster_layer
        self.iface = iface
        self.on_export_xlsx = on_export_xlsx
        self.on_export_r = on_export_r
        self.report_bundle = report_bundle or create_report_bundle(
            scope="EXPERIMENTAL",
            index_name=os.path.basename(self.json_path or self.out_xlsx or "INDICE"),
            date_tag="",
            results=self.results_list,
            chart_items=self.chart_items,
        )
        self.setWindowTitle(f"{PLUGIN_TITLE} — Relatório Estatístico Experimental")
        self.resize(1020, 740)
        self._build_ui()

    @staticmethod
    def _normalize_charts(chart_paths):
        out = []
        for it in (chart_paths or []):
            if isinstance(it, dict) and it.get("path"):
                out.append(dict(it))
            elif isinstance(it, str) and it:
                out.append({"path": it, "variable": "", "field_label": ""})
        return out

    def _find_logo(self):
        for rel in (os.path.join("resources", "icon.png"), "icon.png"):
            p = os.path.join(self.plugin_dir, rel)
            if os.path.exists(p):
                return p
        return None

    @staticmethod
    def _make_readonly_table(rows, cols, headers):
        tbl = QTableWidget(rows, cols)
        tbl.setHorizontalHeaderLabels(headers)
        tbl.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        return tbl

    def _build_ui(self):
        lay = QVBoxLayout(self)
        hdr = QFrame()
        hdr.setStyleSheet(
            "QFrame { background-color: #373A68; "
            "border-bottom: 3px solid #B0284B; border-radius: 6px; padding: 8px; }"
        )
        hlay = QHBoxLayout(hdr)

        logo_file = self._find_logo()
        if logo_file:
            lbl_logo = QLabel()
            pm = QPixmap(logo_file).scaled(
                54, 54, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
            )
            lbl_logo.setPixmap(pm)
            lbl_logo.setStyleSheet("background-color: #FFFFFF; border-radius: 4px; padding: 2px;")
            hlay.addWidget(lbl_logo)

        tbox = QVBoxLayout()
        t1 = QLabel(f"Relatório Estatístico Experimental — {PLUGIN_TITLE}")
        t1.setStyleSheet("color: #FFFFFF; font-weight: bold; font-size: 12pt; border: none;")
        sub_txt = f"JSON Canônico: {self.json_path}" if self.json_path else f"Pasta de Saída: {self.out_dir}"
        if self.out_xlsx and os.path.exists(self.out_xlsx):
            sub_txt += f"  |  XLSX: {os.path.basename(self.out_xlsx)}"
        t2 = QLabel(sub_txt)
        t2.setStyleSheet("color: #E8EAF6; font-size: 8.6pt; border: none;")
        tbox.addWidget(t1)
        tbox.addWidget(t2)
        hlay.addLayout(tbox, 1)
        lay.addWidget(hdr)

        tabs = QTabWidget()
        tab1 = QWidget()
        t1_lay = QVBoxLayout(tab1)
        lbl_a = QLabel("Resumo da ANOVA e Pressupostos (Shapiro-Wilk, Bartlett e Levene):")
        lbl_a.setStyleSheet("font-weight: bold;")
        t1_lay.addWidget(lbl_a)

        self._var_checks = []
        tbl_a = self._make_readonly_table(
            len(self.results_list),
            11,
            ["PDF", "Variável", "Delineamento", "F (Princ./Int.)", "p-valor", "Sig.", "CV (%)", "DMS Tukey", "Shapiro p", "Bartlett p", "Levene p"],
        )
        for row_i, r in enumerate(self.results_list):
            p_v = float(r.get("p_treat", 1.0))
            alpha_v = float(r.get("alpha", 0.05))
            is_sig = p_v < alpha_v
            chk = QCheckBox()
            chk.setChecked(True)
            self._var_checks.append(chk)
            tbl_a.setCellWidget(row_i, 0, chk)
            sig_txt = "** p<0.01" if p_v < 0.01 else ("* p<0.05" if p_v < 0.05 else "ns")
            des = str(r.get("design", ""))
            cv_str = (
                f"a={r.get('cv_a_pct', 0.0):.1f}% / b={r.get('cv_b_pct', 0.0):.1f}%"
                if "SPLITPLOT" in des
                else f"{r.get('cv_pct', 0.0):.2f}%"
            )
            vals = [
                str(r.get("variable", "")),
                des,
                f"{r.get('f_treat', 0.0):.3f}",
                f"{p_v:.4f}",
                sig_txt,
                cv_str,
                f"{r.get('hsd_alpha', r.get('hsd_5pct', 0.0)):.4f}",
                f"{r.get('shapiro_p', 1.0):.4f}",
                f"{r.get('bartlett_p', 1.0):.4f}",
                f"{r.get('levene_p', 1.0):.4f}",
            ]
            for col_i, s_val in enumerate(vals, start=1):
                it = QTableWidgetItem(s_val)
                if is_sig:
                    it.setBackground(QColor("#E8F5E9"))
                    it.setForeground(QColor("#1B5E20"))
                    fb = it.font(); fb.setBold(True); it.setFont(fb)
                tbl_a.setItem(row_i, col_i, it)
        tbl_a.resizeColumnsToContents()
        t1_lay.addWidget(tbl_a)

        lbl_tk = QLabel("Quadro de Médias e Agrupamento Tukey-Kramer (ou Desdobramento Fatorial / Split-Plot):")
        lbl_tk.setStyleSheet("font-weight: bold; margin-top: 6px;")
        t1_lay.addWidget(lbl_tk)

        tk_rows = []
        for r in self.results_list:
            vn = str(r.get("variable", ""))
            des = str(r.get("design", ""))
            if ("FATORIAL" in des or "SPLITPLOT" in des) and r.get("interaction_significant") and r.get("cell_means"):
                for cell_k, c_obj in r["cell_means"].items():
                    tk_rows.append((vn, des, cell_k, c_obj["mean"], c_obj["sd"], f"{c_obj['letter_col']}{c_obj['letter_row']}"))
            else:
                for rk, t_nm in enumerate(r.get("sorted_treats", []), 1):
                    tk_rows.append((vn, f"#{rk}", t_nm, r["means"][t_nm], r["sds"][t_nm], r["letters"][t_nm]))

        tbl_t = self._make_readonly_table(
            len(tk_rows), 6, ["Variável", "Ref.", "Tratamento / Combinação", "Média", "DP", "Grupo Tukey"]
        )
        for ri, (vn, rk, tnm, mv, sv, lt) in enumerate(tk_rows):
            for ci, v_str in enumerate([str(vn), str(rk), str(tnm), f"{mv:.4f}", f"{sv:.4f}", str(lt)]):
                it = QTableWidgetItem(v_str)
                if ci == 5:
                    fb = it.font(); fb.setBold(True); it.setFont(fb)
                tbl_t.setItem(ri, ci, it)
        tbl_t.resizeColumnsToContents()
        t1_lay.addWidget(tbl_t)
        tabs.addTab(tab1, "ANOVA, Pressupostos e Médias")

        # Aba 2: Quadro Completo da ANOVA (todas as fontes: Blocos, Linhas, Colunas, Erro A, Erro B, Total)
        tab_full = QWidget()
        tf_lay = QVBoxLayout(tab_full)
        full_rows = []
        for r in self.results_list:
            vn = str(r.get("variable", ""))
            for row_a in (r.get("anova_table") or []):
                full_rows.append((
                    vn,
                    row_a.get("source", ""),
                    row_a.get("df", ""),
                    f"{row_a['ss']:.5f}" if row_a.get("ss") is not None else "-",
                    f"{row_a['ms']:.5f}" if row_a.get("ms") is not None else "-",
                    f"{row_a['f']:.4f}" if row_a.get("f") is not None else "-",
                    f"{row_a['p']:.5f}" if row_a.get("p") is not None else "-",
                    row_a.get("sig", ""),
                ))
        tbl_f = self._make_readonly_table(
            len(full_rows), 8, ["Variável", "Fonte de Variação", "GL", "SQ", "QM", "F", "p-valor", "Sig."]
        )
        for ri, rvals in enumerate(full_rows):
            for ci, sv in enumerate(rvals):
                tbl_f.setItem(ri, ci, QTableWidgetItem(str(sv)))
        tbl_f.resizeColumnsToContents()
        tf_lay.addWidget(tbl_f)
        tabs.addTab(tab_full, "Quadro Completo da ANOVA")

        # Aba 3: Gráficos
        tab2 = QWidget()
        t2_lay = QVBoxLayout(tab2)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        sc_w = QWidget()
        sc_l = QVBoxLayout(sc_w)
        for cp in self.chart_paths:
            if os.path.exists(cp):
                lbl_img = QLabel()
                pix = QPixmap(cp)
                if not pix.isNull():
                    lbl_img.setPixmap(pix.scaledToWidth(860, Qt.TransformationMode.SmoothTransformation))
                    sc_l.addWidget(lbl_img)
        if not self.chart_paths:
            sc_l.addWidget(QLabel("Nenhum gráfico gerado na pasta de saída."))
        scroll.setWidget(sc_w)
        t2_lay.addWidget(scroll)
        tabs.addTab(tab2, f"Gráficos ({len(self.chart_paths)})")

        lay.addWidget(tabs, 1)

        opt_row = QHBoxLayout()
        lbl_resp = QLabel("Responsável técnico:")
        lbl_resp.setStyleSheet("font-weight: bold;")
        self.txt_responsavel = QLineEdit()
        self.txt_responsavel.setPlaceholderText("Ex.: Prof. Dr. Arlindo Fabrício Corrêia")
        saved_meta_ui = load_persisted_study_metadata()
        cur_resp = (
            ((self.report_bundle or {}).get("study_metadata") or {}).get("responsavel")
            or saved_meta_ui.get("responsavel", "")
        )
        self.txt_responsavel.setText(str(cur_resp or "").strip())

        lbl_inst = QLabel("Instituição:")
        lbl_inst.setStyleSheet("font-weight: bold;")
        self.txt_instituicao = QLineEdit()
        self.txt_instituicao.setPlaceholderText("Ex.: GEMAP / CCA / Unioeste")
        cur_inst = (
            ((self.report_bundle or {}).get("study_metadata") or {}).get("instituicao")
            or saved_meta_ui.get("instituicao", INSTITUTION_SHORT)
        )
        self.txt_instituicao.setText(str(cur_inst or "").strip())

        opt_row.addWidget(lbl_resp)
        opt_row.addWidget(self.txt_responsavel, 1)
        opt_row.addWidget(lbl_inst)
        opt_row.addWidget(self.txt_instituicao, 1)
        lay.addLayout(opt_row)

        btn_row = QHBoxLayout()
        btn_open_dir = QPushButton("Abrir Pasta")
        btn_open_dir.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(self.out_dir)))
        btn_row.addWidget(btn_open_dir)

        btn_pdf = QPushButton("Exportar PDF Cartográfico (300 DPI)")
        btn_pdf.setStyleSheet(
            "QPushButton { background-color: #B0284B; color: #FFFFFF; font-weight: bold; "
            "border-radius: 4px; padding: 6px 14px; }"
        )
        btn_pdf.clicked.connect(self._export_pdf)
        btn_row.addWidget(btn_pdf)

        btn_comp = QPushButton("Abrir no Compositor do QGIS")
        btn_comp.setToolTip("Abre a prancha cartográfica + laudo no Compositor de Impressão do QGIS para edição livre")
        btn_comp.clicked.connect(self._open_in_composer)
        btn_row.addWidget(btn_comp)

        if callable(self.on_export_xlsx):
            btn_x = QPushButton("Salvar .xlsx (Opcional)")
            btn_x.clicked.connect(self._trigger_optional_xlsx)
            btn_row.addWidget(btn_x)
        if callable(self.on_export_r):
            btn_r = QPushButton("Salvar Script .R (Opcional)")
            btn_r.clicked.connect(self._trigger_optional_r)
            btn_row.addWidget(btn_r)

        btn_row.addStretch()
        btn_ok = QPushButton("Fechar")
        btn_ok.clicked.connect(self.close)
        btn_row.addWidget(btn_ok)
        lay.addLayout(btn_row)

    def _selected_vars(self):
        return [r.get("variable") for chk, r in zip(self._var_checks, self.results_list) if chk.isChecked()]

    def _sync_responsible_to_bundle(self):
        resp_val = self.txt_responsavel.text().strip() if hasattr(self, "txt_responsavel") else ""
        inst_val = self.txt_instituicao.text().strip() if hasattr(self, "txt_instituicao") else ""
        meta = dict(load_persisted_study_metadata())
        existing_meta = (self.report_bundle or {}).get("study_metadata")
        if isinstance(existing_meta, dict):
            meta.update({k: v for k, v in existing_meta.items() if v is not None})
        meta["responsavel"] = resp_val
        if hasattr(self, "txt_instituicao"):
            meta["instituicao"] = inst_val
        saved_meta = save_persisted_study_metadata(meta)
        if isinstance(self.report_bundle, dict):
            self.report_bundle["study_metadata"] = dict(saved_meta)
        if self.json_path:
            try:
                save_report_bundle_json(self.report_bundle, self.json_path)
            except Exception:
                pass
        return saved_meta

    def _export_pdf(self):
        sel_vars = self._selected_vars()
        if not sel_vars:
            QMessageBox.warning(self, "GEMAP SR1", "Marque ao menos uma variável para exportar o PDF Cartográfico.")
            return
        self._sync_responsible_to_bundle()
        stem = build_clean_report_stem(
            "Relatorio_Experimental",
            self.report_bundle.get("index_name") or os.path.basename(self.json_path or self.out_xlsx or "INDICE"),
            self.report_bundle.get("date_tag", ""),
        )
        meta_dlg = PdfReportMetadataDialog(
            default_title=f"Relatório Experimental — {self.report_bundle.get('index_name', 'INDICE')}",
            default_dir=self.out_dir,
            default_filename=f"{stem}.pdf",
            parent=self,
        )
        if not exec_dialog(meta_dlg):
            return

        self.report_bundle["study_metadata"] = dict(meta_dlg.metadata)
        if hasattr(self, "txt_responsavel"):
            self.txt_responsavel.setText(str(meta_dlg.metadata.get("responsavel", "") or "").strip())
        if hasattr(self, "txt_instituicao"):
            self.txt_instituicao.setText(str(meta_dlg.metadata.get("instituicao", "") or "").strip())
        if self.json_path:
            try:
                save_report_bundle_json(self.report_bundle, self.json_path)
            except Exception:
                pass

        try:
            _layout, out_pdf = export_bundle_to_cartographic_pdf(
                self.report_bundle,
                meta_dlg.out_pdf_path,
                vector_layer=self.vector_layer,
                raster_layer=self.raster_layer,
                selected_vars=sel_vars,
                include_charts=True,
                plugin_dir=self.plugin_dir,
                dpi=300,
            )
            QMessageBox.information(self, "GEMAP SR1", f"PDF Cartográfico exportado com sucesso (300 DPI):\n{out_pdf}")
        except Exception as exc:
            QMessageBox.critical(self, "GEMAP SR1", f"Falha ao gerar PDF Cartográfico:\n{exc}")

    def _open_in_composer(self):
        sel_vars = self._selected_vars()
        if not sel_vars:
            QMessageBox.warning(self, "GEMAP SR1", "Marque ao menos uma variável antes de abrir o Compositor.")
            return
        self._sync_responsible_to_bundle()
        try:
            open_bundle_in_qgis_composer(
                self.report_bundle,
                self.iface,
                vector_layer=self.vector_layer,
                raster_layer=self.raster_layer,
                selected_vars=sel_vars,
                include_charts=True,
                plugin_dir=self.plugin_dir,
            )
        except Exception as exc:
            QMessageBox.critical(self, "GEMAP SR1", f"Falha ao abrir no Compositor do QGIS:\n{exc}")

    def _trigger_optional_xlsx(self):
        try:
            p = self.on_export_xlsx()
            if p:
                QMessageBox.information(self, "GEMAP SR1", f"Planilha .xlsx salva em:\n{p}")
        except Exception as exc:
            QMessageBox.warning(self, "GEMAP SR1", f"Falha ao salvar .xlsx: {exc}")

    def _trigger_optional_r(self):
        try:
            p = self.on_export_r()
            if p:
                QMessageBox.information(self, "GEMAP SR1", f"Script .R (ExpDes.pt) salvo em:\n{p}")
        except Exception as exc:
            QMessageBox.warning(self, "GEMAP SR1", f"Falha ao salvar .R: {exc}")
