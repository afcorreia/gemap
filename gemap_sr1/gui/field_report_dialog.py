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


class RelatorioTalhoesDialog(QDialog):
    """Painel interativo para Análise Estatística de Talhões e Séries Temporais
    com exportação nativa para PDF Cartográfico (QgsPrintLayout) + JSON canônico."""

    def __init__(
        self,
        mode_code,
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
        self.mode_code = mode_code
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
        if mode_code == 0:
            mode_lbl = "Dentro de Cada Talhão"
            scope = "TALHOES"
        elif mode_code == 1:
            mode_lbl = "Comparação Entre Talhões (Sem ANOVA)"
            scope = "TALHOES"
        else:
            mode_lbl = "Análise de Série Temporal (Multi-Datas)"
            scope = "SERIE_TEMPORAL"

        self.report_bundle = report_bundle or create_report_bundle(
            scope=scope,
            index_name=os.path.basename(self.json_path or self.out_xlsx or "INDICE"),
            date_tag="",
            results=self.results_list,
            chart_items=self.chart_items,
        )
        self.setWindowTitle(f"{PLUGIN_TITLE} — Análise de Talhões ({mode_lbl})")
        self.resize(1000, 740)
        self._build_ui(mode_lbl)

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
                54, 54, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
            )
            lbl_logo.setPixmap(pm)
            lbl_logo.setStyleSheet("background-color: #FFFFFF; border-radius: 4px; padding: 2px;")
            hlay.addWidget(lbl_logo)

        tbox = QVBoxLayout()
        t1 = QLabel(f"Análise de Talhões / Séries — {mode_lbl} ({PLUGIN_TITLE})")
        t1.setStyleSheet("color: #FFFFFF; font-weight: bold; font-size: 11.5pt; border: none;")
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

        self._item_checks = []
        if self.mode_code == 0:
            lbl_a = QLabel("Resultado Individual por Talhão (Descritiva, Normalidade, Zonas Internas e Tendência Espacial):")
            lbl_a.setStyleSheet("font-weight: bold;")
            t1_lay.addWidget(lbl_a)

            tbl = self._make_readonly_table(
                len(self.results_list),
                13,
                [
                    "PDF", "Talhão", "Variável", "N", "Média", "Mediana", "DP", "CV (%)", "IQR",
                    "IUD (%)", "Shapiro p", "Zonas (B / M / A %)", "Corr. Espacial (X / Y)",
                ],
            )
            for ri, r in enumerate(self.results_list):
                chk = QCheckBox()
                chk.setChecked(True)
                self._item_checks.append((chk, r))
                tbl.setCellWidget(ri, 0, chk)
                zones_s = f"{r.get('pct_baixo', 0.0):.1f}% / {r.get('pct_medio', 0.0):.1f}% / {r.get('pct_alto', 0.0):.1f}%".replace(".", ",")
                corr_s = f"rX={r.get('r_x', 0.0):.2f} | rY={r.get('r_y', 0.0):.2f}".replace(".", ",")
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
                        fb = it.font(); fb.setBold(True); it.setFont(fb)
                    tbl.setItem(ri, ci, it)
            tbl.resizeColumnsToContents()
            t1_lay.addWidget(tbl)
        elif self.mode_code == 2:
            lbl_ts = QLabel("Resumo Temporal por Variável (Evolução Entre Datas, AACVV e Teste Longitudinal):")
            lbl_ts.setStyleSheet("font-weight: bold;")
            t1_lay.addWidget(lbl_ts)

            tbl_ts = self._make_readonly_table(
                len(self.results_list),
                8,
                ["PDF", "Variável", "Datas", "Unidades", "Estatística", "p_valor", "AACVV Média", "Variação Total (%)"],
            )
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

            tbl_g = self._make_readonly_table(
                len(self.results_list),
                7,
                ["PDF", "Variável", "Coluna Talhão", "Nº Talhões", "Teste Aplicado", "Estatística", "p_valor"],
            )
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
                        fb = it.font(); fb.setBold(True); it.setFont(fb)
                    tbl_g.setItem(ri, ci, it)
            tbl_g.resizeColumnsToContents()
            t1_lay.addWidget(tbl_g)

            lbl_d = QLabel("Resumo por Talhão e Agrupamento Estatístico:")
            lbl_d.setStyleSheet("font-weight: bold; margin-top: 6px;")
            t1_lay.addWidget(lbl_d)

            det_rows = []
            for r in self.results_list:
                gstats = r.get("group_stats") or {}
                for g_nm in r.get("sorted_groups", []):
                    gs = gstats.get(g_nm, {})
                    det_rows.append((
                        r["variable"], g_nm, gs.get("n", 0), gs.get("mean", 0.0), gs.get("sd", 0.0),
                        gs.get("median", 0.0), gs.get("iqr", 0.0), r["letters"].get(g_nm, "-")
                    ))
            tbl_d = self._make_readonly_table(
                len(det_rows), 8, ["Variável", "Talhão", "N", "Média", "DP", "Mediana", "IQR", "Grupo"]
            )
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
                        fb = it.font(); fb.setBold(True); it.setFont(fb)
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

    def _selected_filters(self):
        sel_items = [r for chk, r in self._item_checks if chk.isChecked()]
        sel_vars = list({str(r.get("variable", "")) for r in sel_items})
        sel_fields = list({str(r.get("field_label", "")) for r in sel_items}) if self.mode_code == 0 else None
        return sel_items, sel_vars, sel_fields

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
        sel_items, sel_vars, sel_fields = self._selected_filters()
        if not sel_items:
            QMessageBox.warning(self, "GEMAP SR1", "Marque ao menos um item/variável para exportar o PDF.")
            return
        self._sync_responsible_to_bundle()
        scope_pref = "Relatorio_Serie_Temporal" if self.mode_code == 2 else "Relatorio_Talhoes"
        stem = build_clean_report_stem(
            scope_pref,
            self.report_bundle.get("index_name") or os.path.basename(self.json_path or self.out_xlsx or "INDICE"),
            self.report_bundle.get("date_tag", ""),
        )
        meta_dlg = PdfReportMetadataDialog(
            default_title=f"Relatório Técnico — {self.report_bundle.get('index_name', 'INDICE')}",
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
                selected_fields=sel_fields,
                include_charts=True,
                plugin_dir=self.plugin_dir,
                dpi=300,
            )
            QMessageBox.information(self, "GEMAP SR1", f"PDF Cartográfico exportado com sucesso (300 DPI):\n{out_pdf}")
        except Exception as exc:
            QMessageBox.critical(self, "GEMAP SR1", f"Falha ao gerar PDF Cartográfico:\n{exc}")

    def _open_in_composer(self):
        sel_items, sel_vars, sel_fields = self._selected_filters()
        if not sel_items:
            QMessageBox.warning(self, "GEMAP SR1", "Marque ao menos um item antes de abrir o Compositor.")
            return
        self._sync_responsible_to_bundle()
        try:
            open_bundle_in_qgis_composer(
                self.report_bundle,
                self.iface,
                vector_layer=self.vector_layer,
                raster_layer=self.raster_layer,
                selected_vars=sel_vars,
                selected_fields=sel_fields,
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
                QMessageBox.information(self, "GEMAP SR1", f"Script .R salvo em:\n{p}")
        except Exception as exc:
            QMessageBox.warning(self, "GEMAP SR1", f"Falha ao salvar .R: {exc}")
