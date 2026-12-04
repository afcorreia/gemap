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


class RelatorioTalhoesDialog(QDialog):
    """Painel interativo para Análise Estatística de Talhões e Séries Temporais."""

    def __init__(self, mode_code, results_list, chart_paths, out_dir, out_xlsx, plugin_dir, parent=None):
        super().__init__(parent)
        self.mode_code = mode_code
        self.results_list = results_list or []
        self.chart_paths = chart_paths or []
        self.out_dir = out_dir
        self.out_xlsx = out_xlsx
        self.plugin_dir = plugin_dir
        if mode_code == 0:
            mode_lbl = "Dentro de Cada Talhão"
        elif mode_code == 1:
            mode_lbl = "Comparação Entre Talhões (Sem ANOVA)"
        else:
            mode_lbl = "Análise de Série Temporal (Multi-Datas)"
        self.setWindowTitle(f"GEMAP SR1 v0.24.0 — Análise de Talhões ({mode_lbl})")
        self.resize(980, 730)
        self._build_ui(mode_lbl)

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

    def _build_ui(self, mode_lbl):
        lay = QVBoxLayout(self)
        hdr = QFrame()
        hdr.setStyleSheet(
            "QFrame { background-color: #2E4053; "
            "border-bottom: 3px solid #D4AC0D; border-radius: 6px; padding: 8px; }"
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
        t1 = QLabel(f"Análise Estatística de Talhões — {mode_lbl} (v0.24.0)")
        t1.setStyleSheet("color: #FFFFFF; font-weight: bold; font-size: 11.5pt;")
        t2 = QLabel(f"Planilha (.xlsx): {self.out_xlsx}")
        t2.setStyleSheet("color: #E8EAF6; font-size: 9pt;")
        tbox.addWidget(t1)
        tbox.addWidget(t2)
        hlay.addLayout(tbox, 1)
        lay.addWidget(hdr)

        tabs = QTabWidget()
        tab1 = QWidget()
        t1_lay = QVBoxLayout(tab1)

        self._item_checks = []
        if self.mode_code == 0:
            lbl_a = QLabel("Resultado Individual por Talhão (Descritiva, Normalidade, Zonas Internas e Tendência Espacial):")
            lbl_a.setStyleSheet("font-weight: bold;")
            t1_lay.addWidget(lbl_a)

            tbl = QTableWidget(len(self.results_list), 13)
            tbl.setHorizontalHeaderLabels([
                "PDF", "Talhão", "Variável", "N", "Média", "Mediana", "DP", "CV (%)", "IQR",
                "IUD (%)", "Shapiro p", "Zonas (B / M / A %)", "Corr. Espacial (X / Y)"
            ])
            for ri, r in enumerate(self.results_list):
                chk = QCheckBox()
                chk.setChecked(True)
                self._item_checks.append((chk, r))
                tbl.setCellWidget(ri, 0, chk)
                zones_s = f"{r['pct_baixo']:.1f}% / {r['pct_medio']:.1f}% / {r['pct_alto']:.1f}%".replace(".", ",")
                corr_s = f"rX={r['r_x']:.2f} | rY={r['r_y']:.2f}".replace(".", ",")
                vals = [
                    str(r.get("field_label", "Talhão")),
                    str(r["variable"]),
                    str(r["N"]),
                    f"{r['mean']:.4f}".replace(".", ","),
                    f"{r['median']:.4f}".replace(".", ","),
                    f"{r['sd']:.4f}".replace(".", ","),
                    f"{r['cv_pct']:.2f}%".replace(".", ","),
                    f"{r['iqr']:.4f}".replace(".", ","),
                    f"{r['iud_pct']:.1f}%".replace(".", ","),
                    f"{r['shapiro_p']:.4f}".replace(".", ","),
                    zones_s,
                    corr_s,
                ]
                for ci, sv in enumerate(vals, start=1):
                    it = QTableWidgetItem(sv)
                    if ci == 1:
                        fb = it.font()
                        fb.setBold(True)
                        it.setFont(fb)
                    tbl.setItem(ri, ci, it)
            tbl.resizeColumnsToContents()
            t1_lay.addWidget(tbl)
        elif self.mode_code == 2:
            lbl_ts = QLabel("Resumo Temporal por Variável (Evolução Entre Datas, AACVV e Teste Longitudinal):")
            lbl_ts.setStyleSheet("font-weight: bold;")
            t1_lay.addWidget(lbl_ts)

            tbl_ts = QTableWidget(len(self.results_list), 8)
            tbl_ts.setHorizontalHeaderLabels([
                "PDF", "Variável", "Datas", "Unidades", "Estatística", "p_valor", "AACVV Média", "Variação Total (%)"
            ])
            for ri, r in enumerate(self.results_list):
                chk = QCheckBox()
                chk.setChecked(True)
                self._item_checks.append((chk, r))
                tbl_ts.setCellWidget(ri, 0, chk)
                um_list = r.get("unit_metrics", [])
                mean_aac = sum(u.get("aacvv", 0.0) for u in um_list) / max(1, len(um_list))
                mean_dpct = sum(u.get("delta_pct", 0.0) for u in um_list) / max(1, len(um_list))
                pv = r.get("global_p", 1.0)
                vals = [
                    str(r["variable"]),
                    " -> ".join(r.get("date_labels", [])),
                    str(r.get("n_units", 0)),
                    f"{r.get('global_stat', 0.0):.3f}".replace(".", ","),
                    f"{pv:.4f}".replace(".", ","),
                    f"{mean_aac:.3f}".replace(".", ","),
                    f"{mean_dpct:+.2f}%".replace(".", ","),
                ]
                for ci, sv in enumerate(vals, start=1):
                    it = QTableWidgetItem(sv)
                    if pv < 0.05 and ci in (4, 5):
                        it.setBackground(QColor("#E8F5E9"))
                        it.setForeground(QColor("#1B5E20"))
                    tbl_ts.setItem(ri, ci, it)
            tbl_ts.resizeColumnsToContents()
            t1_lay.addWidget(tbl_ts)
        else:
            lbl_g = QLabel("Teste Global Entre Talhões (Sem ANOVA — Kruskal-Wallis / Mann-Whitney / Welch):")
            lbl_g.setStyleSheet("font-weight: bold;")
            t1_lay.addWidget(lbl_g)

            tbl_g = QTableWidget(len(self.results_list), 7)
            tbl_g.setHorizontalHeaderLabels([
                "PDF", "Variável", "Coluna Talhão", "Nº Talhões", "Teste Aplicado", "Estatística", "p_valor"
            ])
            for ri, r in enumerate(self.results_list):
                chk = QCheckBox()
                chk.setChecked(True)
                self._item_checks.append((chk, r))
                tbl_g.setCellWidget(ri, 0, chk)
                pv = r.get("global_p", 1.0)
                is_sig = pv < 0.05
                vals = [
                    str(r["variable"]),
                    str(r["field_col"]),
                    str(r["k"]),
                    str(r["test_name"]),
                    f"{r['global_stat']:.3f}".replace(".", ","),
                    f"{pv:.4f}".replace(".", ","),
                ]
                for ci, sv in enumerate(vals, start=1):
                    it = QTableWidgetItem(sv)
                    if is_sig:
                        it.setBackground(QColor("#E8F5E9"))
                        it.setForeground(QColor("#1B5E20"))
                        fb = it.font()
                        fb.setBold(True)
                        it.setFont(fb)
                    tbl_g.setItem(ri, ci, it)
            tbl_g.resizeColumnsToContents()
            t1_lay.addWidget(tbl_g)

            lbl_d = QLabel("Resumo por Talhão e Agrupamento Estatístico:")
            lbl_d.setStyleSheet("font-weight: bold; margin-top: 6px;")
            t1_lay.addWidget(lbl_d)

            det_rows = []
            for r in self.results_list:
                for g_nm in r["sorted_groups"]:
                    gs = r["group_stats"][g_nm]
                    det_rows.append((
                        r["variable"], g_nm, gs["n"], gs["mean"], gs["sd"],
                        gs["median"], gs["iqr"], r["letters"][g_nm]
                    ))
            tbl_d = QTableWidget(len(det_rows), 8)
            tbl_d.setHorizontalHeaderLabels([
                "Variável", "Talhão", "N", "Média", "DP", "Mediana", "IQR", "Grupo"
            ])
            for ri, (vn, gn, ng, mv, sdv, mdv, iqv, let) in enumerate(det_rows):
                row_s = [
                    str(vn), str(gn), str(ng),
                    f"{mv:.4f}".replace(".", ","),
                    f"{sdv:.4f}".replace(".", ","),
                    f"{mdv:.4f}".replace(".", ","),
                    f"{iqv:.4f}".replace(".", ","),
                    str(let),
                ]
                for ci, sv in enumerate(row_s):
                    it = QTableWidgetItem(sv)
                    if ci == 7:
                        fb = it.font()
                        fb.setBold(True)
                        it.setFont(fb)
                    tbl_d.setItem(ri, ci, it)
            tbl_d.resizeColumnsToContents()
            t1_lay.addWidget(tbl_d)

        tabs.addTab(tab1, "Resultados Estatísticos")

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
                    lbl_img.setPixmap(pix.scaledToWidth(850, Qt.TransformationMode.SmoothTransformation))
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
        btn_ok = QPushButton("Fechar Análise")
        btn_ok.clicked.connect(self.close)
        btn_row.addWidget(btn_open_dir)
        btn_row.addWidget(btn_pdf)
        btn_row.addStretch()
        btn_row.addWidget(btn_ok)
        lay.addLayout(btn_row)

    def _export_pdf(self):
        selected = [r for chk, r in self._item_checks if chk.isChecked()]
        if not selected:
            QMessageBox.warning(self, "GEMAP SR1", "Marque ao menos um item/variável para exportar o PDF.")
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
        body_sections = []
        for r in selected:
            vn_esc = _esc(str(r.get("variable", "")))
            if self.mode_code == 0:
                flbl_esc = _esc(str(r.get("field_label", "Talhão")))
                body_sections.append(
                    f"<h3>Talhão [{flbl_esc}] — {vn_esc} (N={int(r['N'])})</h3>"
                    f"<p>Média: <b>{r['mean']:.4f}</b> | Mediana: <b>{r['median']:.4f}</b> | "
                    f"DP: {r['sd']:.4f} | CV: {r['cv_pct']:.2f}% | IQR: {r['iqr']:.4f} | IUD: {r['iud_pct']:.1f}%<br>"
                    f"Zonas: Baixo {r['pct_baixo']:.1f}% | Médio {r['pct_medio']:.1f}% | Alto {r['pct_alto']:.1f}% | "
                    f"Corr. Espacial: rX={r['r_x']:.2f}, rY={r['r_y']:.2f}</p>"
                )
            elif self.mode_code == 1:
                g_rows = "".join(
                    f"<tr><td>{_esc(str(g))}</td><td>{int(r['group_stats'][g]['n'])}</td>"
                    f"<td>{r['group_stats'][g]['mean']:.4f}</td>"
                    f"<td>{r['group_stats'][g]['sd']:.4f}</td><td>{r['group_stats'][g]['median']:.4f}</td>"
                    f"<td><b>{_esc(str(r['letters'][g]))}</b></td></tr>"
                    for g in r.get("sorted_groups", [])
                )
                t_nm_esc = _esc(str(r.get("test_name", "")))
                body_sections.append(
                    f"<h3>Variável: {vn_esc} ({t_nm_esc}) — p={r.get('global_p', 1.0):.4f}</h3>"
                    f"<table class='data'><tr><th>Talhão</th><th>N</th><th>Média</th><th>DP</th><th>Mediana</th><th>Grupo</th></tr>{g_rows}</table>"
                )
            else:
                d_lets = r.get("date_letters", {})
                d_rows = "".join(
                    f"<tr><td>{_esc(str(ds_it['date_label']))}</td><td>{int(ds_it['n'])}</td>"
                    f"<td>{ds_it['mean']:.4f}</td><td>{ds_it['sd']:.4f}</td>"
                    f"<td>{ds_it['cv_pct']:.2f}%</td><td><b>{_esc(str(d_lets.get(ds_it['date_label'], '-')))}</b></td></tr>"
                    for ds_it in r.get("date_summary", [])
                )
                body_sections.append(
                    f"<h3>Série Temporal: {vn_esc} (Unidades={int(r.get('n_units', 0))}, Estatística={r.get('global_stat', 0.0):.3f}, p={r.get('global_p', 1.0):.4f})</h3>"
                    f"<table class='data'><tr><th>Data</th><th>N</th><th>Média</th><th>DP</th><th>CV (%)</th><th>Grupo</th></tr>{d_rows}</table>"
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
          h3 {{ color: #157006; font-size: 10.5pt; margin-top: 10px; margin-bottom: 3px; }}
          table.data {{ width: 100%; border-collapse: collapse; margin-bottom: 8px; font-size: 8.5pt; }}
          table.data th {{ background-color: #2E4053; color: #FFF; padding: 4px; border: 1px solid #CCC; }}
          table.data td {{ padding: 4px; border: 1px solid #CCC; }}
        </style></head><body>
          <h1>Relatório estatístico do índice {_esc(idx_nm)} da data {_esc(dt_code)}</h1>
          <p style="color:#555; font-size:8.5pt;">GEMAP SR1 v0.24.0 • Unioeste / CCA-MCR • Gerado em {datetime.datetime.now().strftime("%d/%m/%Y %H:%M")}</p>
          {build_metadata_html_block(meta_dlg.metadata)}
          {"".join(body_sections)}
          <h3>Gráficos (300 DPI)</h3>
          {"".join(imgs_html)}
        </body></html>
        """
        ok_pdf = export_html_to_pdf(html_doc, meta_dlg.out_pdf_path)
        if ok_pdf:
            QMessageBox.information(self, "GEMAP SR1", f"PDF exportado com sucesso em:\n{meta_dlg.out_pdf_path}")
        else:
            QMessageBox.warning(self, "GEMAP SR1", "Não foi possível gerar o arquivo PDF.")
