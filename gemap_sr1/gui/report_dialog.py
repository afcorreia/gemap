# -*- coding: utf-8 -*-
import datetime
import os
from xml.sax.saxutils import escape as _esc
from qgis.PyQt.QtCore import Qt, QUrl
from qgis.PyQt.QtWidgets import (
    QCheckBox, QMessageBox,
    QDialog, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QFrame, QTableWidget, QTableWidgetItem,
    QScrollArea, QTabWidget, QWidget
)
from qgis.PyQt.QtGui import QColor, QPixmap, QDesktopServices
from ..core.pdf_exporter import PdfReportMetadataDialog, export_html_to_pdf, build_metadata_html_block
from ..core.qt_compat import exec_dialog
from ..core.raster_ops import parse_layer_index_and_date
from ..core.exporters import sanitize_filename_token


class RelatorioEstatisticoDialog(QDialog):
    def __init__(self, results_list, chart_paths, out_dir, out_xlsx, plugin_dir, parent=None):
        super().__init__(parent)
        self.results_list = results_list or []
        self.chart_paths = chart_paths or []
        self.out_dir = out_dir
        self.out_xlsx = out_xlsx
        self.plugin_dir = plugin_dir
        self.setWindowTitle("GEMAP SR1 v0.24.0 — Relatório Estatístico Experimental")
        self.resize(960, 720)
        self._build_ui()

    def _find_logo(self):
        for rel in (
            os.path.join("resources", "agro_m1.png"),
            os.path.join("resources", "icon.png"),
            "agro_m1.png",
            "icon.png",
        ):
            p = os.path.join(self.plugin_dir, rel)
            if os.path.exists(p):
                return p
        return None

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
                135, 58, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
            )
            lbl_logo.setPixmap(pm)
            lbl_logo.setStyleSheet("background-color: #FFFFFF; border-radius: 4px; padding: 3px;")
            hlay.addWidget(lbl_logo)

        tbox = QVBoxLayout()
        t1 = QLabel("Relatório Estatístico Experimental — GEMAP SR1 v0.24.0")
        t1.setStyleSheet("color: #FFFFFF; font-weight: bold; font-size: 12pt;")
        t2 = QLabel(f"Planilha (.xlsx): {self.out_xlsx}")
        t2.setStyleSheet("color: #E8EAF6; font-size: 9pt;")
        tbox.addWidget(t1)
        tbox.addWidget(t2)
        hlay.addLayout(tbox, 1)
        lay.addWidget(hdr)

        tabs = QTabWidget()
        tab1 = QWidget()
        t1_lay = QVBoxLayout(tab1)
        lbl_a = QLabel("Resumo da ANOVA (Variáveis significativas p < 0,05 em destaque):")
        lbl_a.setStyleSheet("font-weight: bold;")
        t1_lay.addWidget(lbl_a)

        self._var_checks = []
        tbl_a = QTableWidget(len(self.results_list), 9)
        tbl_a.setHorizontalHeaderLabels([
            "PDF", "Variável", "Delineamento", "F_Calc", "p_valor", "Significância", "CV (%)", "DMS Tukey", "Shapiro p"
        ])
        sig_items = []
        for row_i, r in enumerate(self.results_list):
            p_v = r.get("p_treat", 1.0)
            is_sig = p_v < 0.05
            if is_sig:
                sig_items.append(r)
            chk = QCheckBox()
            chk.setChecked(True)
            self._var_checks.append(chk)
            tbl_a.setCellWidget(row_i, 0, chk)
            sig_txt = "** p<0.01" if p_v < 0.01 else ("* p<0.05" if is_sig else "ns")
            vals = [
                str(r.get("variable", "")),
                str(r.get("design", "")),
                f"{r.get('f_treat', 0.0):.3f}",
                f"{p_v:.4f}",
                sig_txt,
                f"{r.get('cv_pct', 0.0):.2f}%",
                f"{r.get('hsd_5pct', 0.0):.4f}",
                f"{r.get('shapiro_p', 1.0):.4f}",
            ]
            for col_i, s_val in enumerate(vals, start=1):
                it = QTableWidgetItem(s_val)
                if is_sig:
                    it.setBackground(QColor("#E8F5E9"))
                    it.setForeground(QColor("#1B5E20"))
                    f_b = it.font()
                    f_b.setBold(True)
                    it.setFont(f_b)
                tbl_a.setItem(row_i, col_i, it)
        tbl_a.resizeColumnsToContents()
        t1_lay.addWidget(tbl_a)

        lbl_tk = QLabel("Teste de Tukey (5%) — Médias e Letras:")
        lbl_tk.setStyleSheet("font-weight: bold; margin-top: 6px;")
        t1_lay.addWidget(lbl_tk)

        target_tk = sig_items if sig_items else self.results_list
        tk_rows = []
        for r in target_tk:
            for rk, t_nm in enumerate(r.get("sorted_treats", []), 1):
                tk_rows.append((
                    r.get("variable", ""), rk, t_nm,
                    r["means"][t_nm], r["sds"][t_nm], r["letters"][t_nm],
                ))

        tbl_t = QTableWidget(len(tk_rows), 6)
        tbl_t.setHorizontalHeaderLabels(["Variável", "Rank", "Tratamento", "Média", "DP", "Grupo Tukey"])
        for ri, (vn, rk, tnm, mv, sv, lt) in enumerate(tk_rows):
            for ci, v_str in enumerate([str(vn), str(rk), str(tnm), f"{mv:.4f}", f"{sv:.4f}", str(lt)]):
                it = QTableWidgetItem(v_str)
                if ci == 5:
                    f_b = it.font()
                    f_b.setBold(True)
                    it.setFont(f_b)
                tbl_t.setItem(ri, ci, it)
        tbl_t.resizeColumnsToContents()
        t1_lay.addWidget(tbl_t)
        tabs.addTab(tab1, "ANOVA e Teste de Tukey")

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
                    lbl_img.setPixmap(pix.scaledToWidth(840, Qt.TransformationMode.SmoothTransformation))
                    sc_l.addWidget(lbl_img)
        if not self.chart_paths:
            sc_l.addWidget(QLabel("Nenhum gráfico gerado na pasta de saída."))
        scroll.setWidget(sc_w)
        t2_lay.addWidget(scroll)
        tabs.addTab(tab2, f"Gráficos ({len(self.chart_paths)})")

        lay.addWidget(tabs, 1)

        btn_row = QHBoxLayout()
        btn_open_dir = QPushButton("Abrir Pasta de Resultados")
        btn_open_dir.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(self.out_dir))
        )
        btn_pdf = QPushButton("Exportar Relatório em PDF")
        btn_pdf.setStyleSheet(
            "QPushButton { background-color: #B0284B; color: #FFFFFF; font-weight: bold; "
            "border-radius: 4px; padding: 5px 12px; }"
        )
        btn_pdf.clicked.connect(self._export_pdf)
        btn_ok = QPushButton("Fechar Relatório")
        btn_ok.clicked.connect(self.close)
        btn_row.addWidget(btn_open_dir)
        btn_row.addWidget(btn_pdf)
        btn_row.addStretch()
        btn_row.addWidget(btn_ok)
        lay.addLayout(btn_row)

    def _export_pdf(self):
        selected = [
            r for chk, r in zip(self._var_checks, self.results_list)
            if chk.isChecked()
        ]
        if not selected:
            QMessageBox.warning(self, "GEMAP SR1", "Marque ao menos uma variável/análise para exportar o PDF.")
            return
        idx_nm, dt_code = parse_layer_index_and_date(os.path.basename(self.out_xlsx or ""))
        default_pdf_name = f"Relatorio_Estatistico_{idx_nm}_{dt_code}.pdf"
        meta_dlg = PdfReportMetadataDialog(
            default_title=f"Relatório estatístico do índice {idx_nm} da data {dt_code}",
            default_dir=self.out_dir,
            default_filename=default_pdf_name,
            parent=self,
        )
        if not exec_dialog(meta_dlg):
            return

        selected_tokens = {sanitize_filename_token(r.get("variable"), "var") for r in selected}
        rows_html = []
        tukey_html = []
        for r in selected:
            pv = r.get("p_treat", 1.0)
            sig_s = "** (p<0,01)" if pv < 0.01 else ("* (p<0,05)" if pv < 0.05 else "ns")
            var_esc = _esc(str(r.get("variable", "")))
            des_esc = _esc(str(r.get("design", "")))
            rows_html.append(
                f"<tr><td>{var_esc}</td><td>{des_esc}</td>"
                f"<td>{r.get('f_treat', 0.0):.3f}</td><td>{pv:.4f}</td><td>{_esc(sig_s)}</td>"
                f"<td>{r.get('cv_pct', 0.0):.2f}%</td><td>{r.get('hsd_5pct', 0.0):.4f}</td>"
                f"<td>{r.get('shapiro_p', 1.0):.4f}</td></tr>"
            )
            for rk, t_nm in enumerate(r.get("sorted_treats", []), 1):
                tukey_html.append(
                    f"<tr><td>{var_esc}</td><td>{rk}</td><td>{_esc(str(t_nm))}</td>"
                    f"<td>{r['means'][t_nm]:.4f}</td><td>{r['sds'][t_nm]:.4f}</td>"
                    f"<td><b>{_esc(str(r['letters'][t_nm]))}</b></td></tr>"
                )

        imgs_html = []
        for cp in self.chart_paths:
            base_c = os.path.basename(cp)
            if os.path.exists(cp) and any(f"_{tok}_" in base_c for tok in selected_tokens):
                img_url = _esc(QUrl.fromLocalFile(cp).toString())
                imgs_html.append(f'<p style="text-align:center;"><img src="{img_url}" width="640"/></p>')
        if not imgs_html:
            for cp in self.chart_paths:
                if os.path.exists(cp):
                    img_url = _esc(QUrl.fromLocalFile(cp).toString())
                    imgs_html.append(f'<p style="text-align:center;"><img src="{img_url}" width="640"/></p>')

        html_doc = f"""
        <html><head><style>
          body {{ font-family: Arial, sans-serif; color: #222; font-size: 9pt; }}
          h1 {{ color: #373A68; font-size: 14pt; margin-bottom: 2px; }}
          h2 {{ color: #157006; font-size: 11pt; margin-top: 12px; margin-bottom: 4px; }}
          table.data {{ width: 100%; border-collapse: collapse; margin-bottom: 10px; font-size: 8.5pt; }}
          table.data th {{ background-color: #373A68; color: #FFF; padding: 4px; border: 1px solid #CCC; }}
          table.data td {{ padding: 4px; border: 1px solid #CCC; }}
        </style></head><body>
          <h1>Relatório estatístico do índice {_esc(idx_nm)} da data {_esc(dt_code)}</h1>
          <p style="color:#555; font-size:8.5pt;">GEMAP SR1 v0.24.0 • Unioeste / CCA-MCR • Gerado em {datetime.datetime.now().strftime("%d/%m/%Y %H:%M")}</p>
          {build_metadata_html_block(meta_dlg.metadata)}
          <h2>Resumo da ANOVA</h2>
          <table class="data">
            <tr><th>Variável</th><th>Delineamento</th><th>F_Calc</th><th>p_valor</th><th>Signif.</th><th>CV (%)</th><th>DMS Tukey</th><th>Shapiro p</th></tr>
            {"".join(rows_html)}
          </table>
          <h2>Teste de Tukey (5%) — Médias e Letras</h2>
          <table class="data">
            <tr><th>Variável</th><th>Rank</th><th>Tratamento</th><th>Média</th><th>DP</th><th>Grupo</th></tr>
            {"".join(tukey_html)}
          </table>
          <h2>Gráficos (300 DPI)</h2>
          {"".join(imgs_html)}
        </body></html>
        """
        ok_pdf = export_html_to_pdf(html_doc, meta_dlg.out_pdf_path)
        if ok_pdf:
            QMessageBox.information(self, "GEMAP SR1", f"PDF exportado com sucesso em:\n{meta_dlg.out_pdf_path}")
        else:
            QMessageBox.warning(self, "GEMAP SR1", "Não foi possível gerar o arquivo PDF.")
