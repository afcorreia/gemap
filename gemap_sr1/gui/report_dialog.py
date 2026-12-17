# -*- coding: utf-8 -*-
"""Painel interativo de Relatório Estatístico Experimental (Qualitativo + Regressão Polinomial) — GEMAP SR1 v0.50.0."""
import html as _html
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
from ..core.assumption_alerts import alerts_to_html, build_assumption_alerts
from ..core.cartographic_layout import (
    export_bundle_to_cartographic_pdf,
    open_bundle_in_qgis_composer,
)
from ..core.locale_br import fmt_br, fmt_p_br, localize_decimal_text
from ..core.pdf_exporter import PdfReportMetadataDialog
from ..core.qt_compat import exec_dialog
from ..core.raster_ops import format_date_display_pt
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

    def _build_bundle_meta_header_line(self):
        bundle = self.report_bundle if isinstance(self.report_bundle, dict) else {}
        prov = bundle.get("provenance") if isinstance(bundle.get("provenance"), dict) else {}
        rs = prov.get("raster_source") if isinstance(prov.get("raster_source"), dict) else {}
        qa = prov.get("qa_summary") if isinstance(prov.get("qa_summary"), dict) else {}
        parts = []
        dt_disp = str(bundle.get("date_display") or format_date_display_pt(bundle.get("date_tag", "")) or "").strip()
        if dt_disp:
            parts.append(f"Data: {dt_disp}")
        sensor_lbl = str(rs.get("sensor_label") or "").strip()
        src_nm = str(rs.get("source_name") or rs.get("derived_raster_name") or "").strip()
        if sensor_lbl and src_nm:
            parts.append(f"Fonte Raster: {sensor_lbl} ({src_nm})")
        elif sensor_lbl or src_nm:
            parts.append(f"Fonte Raster: {sensor_lbl or src_nm}")
        qa_lbl = str(qa.get("status_label") or "").strip()
        gsd = qa.get("gsd_x_m")
        if qa_lbl or gsd is not None:
            gsd_txt = ""
            if gsd is not None:
                try:
                    gv = float(gsd)
                    gsd_txt = f" ({fmt_br(gv * 100.0, 1)} cm/px)" if gv < 1.0 else f" ({fmt_br(gv, 1)} m/px)"
                except Exception:
                    gsd_txt = ""
            parts.append(f"QA: {qa_lbl or 'OK'}{gsd_txt}")
        return "  |  ".join(parts)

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
        sub_parts = [f"JSON Canônico: {self.json_path}" if self.json_path else f"Pasta de Saída: {self.out_dir}"]
        if self.out_xlsx and os.path.exists(self.out_xlsx):
            sub_parts.append(f"XLSX: {os.path.basename(self.out_xlsx)}")
        t2 = QLabel("  |  ".join(sub_parts))
        t2.setStyleSheet("color: #E8EAF6; font-size: 8.6pt; border: none;")
        tbox.addWidget(t1)
        tbox.addWidget(t2)

        meta_info_line = self._build_bundle_meta_header_line()
        if meta_info_line:
            t3 = QLabel(meta_info_line)
            t3.setWordWrap(True)
            t3.setStyleSheet("color: #FFF9C4; font-size: 8.3pt; font-weight: bold; border: none;")
            tbox.addWidget(t3)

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
            12,
            ["PDF", "Variável", "Delineamento", "F (Princ./Int.)", "p-valor", "Sig.", "CV (%)", "DMS / Regressão", "Shapiro p", "Bartlett p", "Levene p", "Alertas"],
        )
        all_alerts = []
        for row_i, r in enumerate(self.results_list):
            p_v = float(r.get("p_treat", 1.0))
            alpha_v = float(r.get("alpha", 0.05))
            is_sig = p_v < alpha_v
            chk = QCheckBox()
            chk.setChecked(True)
            self._var_checks.append(chk)
            tbl_a.setCellWidget(row_i, 0, chk)
            sig_txt = "** p < 0,01" if p_v < 0.01 else ("* p < 0,05" if p_v < 0.05 else "ns")
            des = str(r.get("design", ""))
            cv_str = (
                f"a={fmt_br(r.get('cv_a_pct', 0.0), 1)}% / b={fmt_br(r.get('cv_b_pct', 0.0), 1)}%"
                if "SPLITPLOT" in des
                else f"{fmt_br(r.get('cv_pct', 0.0), 2)}%"
            )
            r_alerts = r.get("assumption_alerts")
            if not isinstance(r_alerts, list):
                r_alerts = build_assumption_alerts(r, kind="EXPERIMENTAL")
            for a_it in r_alerts:
                v_tag = str(r.get("variable", ""))
                a_copy = dict(a_it)
                if v_tag and v_tag not in a_copy.get("text", ""):
                    a_copy["text"] = f"[{v_tag}] {a_copy['text']}"
                all_alerts.append(a_copy)
            n_warn = sum(1 for a in r_alerts if a.get("level") in ("critical", "warning"))
            alert_cell = f"⚠ {n_warn}" if n_warn > 0 else ("ℹ" if r_alerts else "OK")

            sh_p = r.get("shapiro_p", 1.0)
            bt_p = r.get("bartlett_p", 1.0)
            lv_p = r.get("levene_p", 1.0)
            reg_u = r.get("regression") if isinstance(r.get("regression"), dict) and r["regression"].get("applicable") else None
            reg_ef = r.get("regression_effects") if isinstance(r.get("regression_effects"), dict) else {}
            has_reg_ef = bool(
                (isinstance(reg_ef.get("main_A"), dict) and reg_ef["main_A"].get("applicable"))
                or (isinstance(reg_ef.get("main_B"), dict) and reg_ef["main_B"].get("applicable"))
                or (reg_ef.get("A_within_B"))
                or (reg_ef.get("B_within_A"))
            )
            if reg_u is not None:
                sm = reg_u.get("selected_model")
                if isinstance(sm, dict):
                    dms_or_reg = f"Reg. {sm.get('degree')}º (R²={fmt_br(sm.get('r2', 0.0), 3)})"
                else:
                    dms_or_reg = "Reg. NS (Média)"
            elif has_reg_ef:
                dms_or_reg = "Reg. Fatorial"
            else:
                dms_or_reg = fmt_br(r.get("hsd_alpha", r.get("hsd_5pct", 0.0)), 4)

            vals = [
                str(r.get("variable", "")),
                des,
                fmt_br(r.get("f_treat", 0.0), 3),
                fmt_p_br(p_v),
                sig_txt,
                cv_str,
                dms_or_reg,
                fmt_p_br(sh_p),
                fmt_p_br(bt_p),
                fmt_p_br(lv_p),
                alert_cell,
            ]
            for col_i, s_val in enumerate(vals, start=1):
                it = QTableWidgetItem(s_val)
                if is_sig and col_i <= 7:
                    it.setBackground(QColor("#E8F5E9"))
                    it.setForeground(QColor("#1B5E20"))
                    fb = it.font(); fb.setBold(True); it.setFont(fb)
                if (col_i == 8 and float(sh_p) < 0.05) or (col_i == 9 and float(bt_p) < 0.05) or (col_i == 10 and float(lv_p) < 0.05):
                    it.setBackground(QColor("#FFF8E1"))
                    it.setForeground(QColor("#92400E"))
                    fb = it.font(); fb.setBold(True); it.setFont(fb)
                if col_i == 11 and n_warn > 0:
                    has_crit = any(a.get("level") == "critical" for a in r_alerts)
                    it.setBackground(QColor("#FFEBEE" if has_crit else "#FFF8E1"))
                    it.setForeground(QColor("#B71C1C" if has_crit else "#92400E"))
                    fb = it.font(); fb.setBold(True); it.setFont(fb)
                tbl_a.setItem(row_i, col_i, it)
        tbl_a.resizeColumnsToContents()
        t1_lay.addWidget(tbl_a)

        if all_alerts:
            lbl_al = QLabel()
            lbl_al.setTextFormat(Qt.TextFormat.RichText)
            lbl_al.setWordWrap(True)
            lbl_al.setText(alerts_to_html(all_alerts[:8]))
            t1_lay.addWidget(lbl_al)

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
            for ci, v_str in enumerate([str(vn), str(rk), str(tnm), fmt_br(mv, 4), fmt_br(sv, 4), str(lt)]):
                it = QTableWidgetItem(v_str)
                if ci == 5:
                    fb = it.font(); fb.setBold(True); it.setFont(fb)
                tbl_t.setItem(ri, ci, it)
        tbl_t.resizeColumnsToContents()
        t1_lay.addWidget(tbl_t)
        tabs.addTab(tab1, "ANOVA, Pressupostos e Médias")

        # Aba dedicada de Regressão Polinomial (v0.50.0 — ativa quando houver fator quantitativo)
        tab_reg = self._build_regression_tab()
        if tab_reg is not None:
            tabs.addTab(tab_reg, "Regressão Polinomial")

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
                    fmt_br(row_a["ss"], 5) if row_a.get("ss") is not None else "-",
                    fmt_br(row_a["ms"], 5) if row_a.get("ms") is not None else "-",
                    fmt_br(row_a["f"], 4) if row_a.get("f") is not None else "-",
                    fmt_p_br(row_a["p"]) if row_a.get("p") is not None else "-",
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

    @staticmethod
    def _has_regression_data(r):
        if not isinstance(r, dict):
            return False
        reg_u = r.get("regression")
        if isinstance(reg_u, dict) and reg_u.get("applicable"):
            return True
        re_eff = r.get("regression_effects")
        if isinstance(re_eff, dict):
            if isinstance(re_eff.get("main_A"), dict) and re_eff["main_A"].get("applicable"):
                return True
            if isinstance(re_eff.get("main_B"), dict) and re_eff["main_B"].get("applicable"):
                return True
            if any(isinstance(v, dict) and v.get("applicable") for v in (re_eff.get("A_within_B") or {}).values()):
                return True
            if any(isinstance(v, dict) and v.get("applicable") for v in (re_eff.get("B_within_A") or {}).values()):
                return True
        return False

    @staticmethod
    def _fmt_p_clause_br(p_val):
        s = fmt_p_br(p_val)
        return f"p {s}" if s.startswith("<") else f"p = {s}"

    def _make_reg_highlight_label(self, title_txt, reg):
        sel_mod = reg.get("selected_model") if isinstance(reg.get("selected_model"), dict) else None
        unit = str(reg.get("unit") or "").strip()
        u_suf = f" {unit}" if unit else ""

        if sel_mod is None:
            bg, bd, fg = "#ECEFF1", "#607D8B", "#263238"
            body = (
                f"<b>{_html.escape(title_txt)}</b> — <i>Nenhum grau polinomial significativo</i><br>"
                f"Adotar média geral: <b>ŷ = {fmt_br(reg.get('overall_mean', 0.0), 4)}</b>"
            )
        else:
            lof = sel_mod.get("lack_of_fit") if isinstance(sel_mod.get("lack_of_fit"), dict) else None
            lof_sig = bool(lof and float(lof.get("p_val", 1.0)) < 0.05)
            opt = sel_mod.get("optimum") if isinstance(sel_mod.get("optimum"), dict) else None
            extrap = bool(opt and opt.get("in_range") is False)
            if lof_sig or extrap:
                bg, bd, fg = "#FFF8E1", "#D97706", "#78350F"
            else:
                bg, bd, fg = "#ECFDF5", "#157006", "#14532D"

            eq_pt = localize_decimal_text(str(sel_mod.get("equation_pt") or ""))
            p_cl = self._fmt_p_clause_br(sel_mod.get("p_val", 1.0))
            metrics = (
                f"R² = <b>{fmt_br(sel_mod.get('r2', 0.0), 4)}</b> | "
                f"R² aj. = <b>{fmt_br(sel_mod.get('r2_adj', 0.0), 4)}</b> | "
                f"R² total = {fmt_br(sel_mod.get('r2_total', 0.0), 4)} | "
                f"RMSE = {fmt_br(sel_mod.get('rmse', 0.0), 4)} | "
                f"F = {fmt_br(sel_mod.get('f_val', 0.0), 2)} ({p_cl})"
            )
            lof_line = ""
            if lof is not None:
                lof_warn = " ⚠ (falta de ajuste significativa)" if lof_sig else " (ajuste adequado)"
                lof_line = (
                    f"<br>Desvio da Regressão (LOF): GL = {lof.get('df', 0)} | "
                    f"F = {fmt_br(lof.get('f_val', 0.0), 2)} ({self._fmt_p_clause_br(lof.get('p_val', 1.0))}){lof_warn}"
                )
            opt_line = ""
            if opt is not None:
                ext_tag = " <b>⚠ fora da faixa testada — evitar extrapolação</b>" if extrap else " (dentro da faixa testada)"
                opt_line = (
                    f"<br>Dose Ótima ({_html.escape(str(opt.get('type', 'Ótimo')))}): "
                    f"<b>x* = {fmt_br(opt.get('x_opt'), 2)}{_html.escape(u_suf)}</b> → "
                    f"<b>ŷ* = {fmt_br(opt.get('y_opt'), 4)}</b>{ext_tag}"
                )
            body = (
                f"<b>{_html.escape(title_txt)} — {_html.escape(str(sel_mod.get('name', '')))}</b><br>"
                f"<span style='font-size:10pt;'><b>{_html.escape(eq_pt)}</b></span><br>"
                f"{metrics}{lof_line}{opt_line}"
            )

        lbl = QLabel()
        lbl.setTextFormat(Qt.TextFormat.RichText)
        lbl.setWordWrap(True)
        lbl.setText(
            f"<div style='background-color:{bg}; border-left:4px solid {bd}; color:{fg}; "
            f"padding:7px 10px; border-radius:4px; font-size:8.6pt;'>{body}</div>"
        )
        return lbl

    def _append_single_reg_widgets(self, parent_lay, title_txt, reg):
        parent_lay.addWidget(self._make_reg_highlight_label(title_txt, reg))

        # Tabela 1: Desdobramento Polinomial (ANOVA da Regressão + Desvio)
        sel_deg = int(reg.get("selected_degree") or 0)
        rows_m = []
        for m in (reg.get("models") or []):
            deg = int(m.get("degree", 0))
            star = " ★" if deg == sel_deg else ""
            sig_m = "**" if float(m.get("p_val", 1.0)) < 0.01 else ("*" if float(m.get("p_val", 1.0)) < 0.05 else "ns")
            rows_m.append((
                f"Reg. {m.get('name', f'{deg}º grau')}{star}",
                str(m.get("df", 1)),
                fmt_br(m.get("sq", 0.0), 5),
                fmt_br(m.get("qm", 0.0), 5),
                fmt_br(m.get("f_val", 0.0), 3),
                fmt_p_br(m.get("p_val", 1.0)),
                fmt_br(m.get("r2", 0.0), 4),
                sig_m,
                False,
                deg == sel_deg,
            ))
            lof = m.get("lack_of_fit")
            if isinstance(lof, dict):
                lof_p = float(lof.get("p_val", 1.0))
                lof_sig = lof_p < 0.05
                rows_m.append((
                    f"  ↳ Desvio da Regressão ({deg}º grau)" + (" ⚠" if lof_sig else ""),
                    str(lof.get("df", 0)),
                    fmt_br(lof.get("sq", 0.0), 5),
                    fmt_br(lof.get("qm", 0.0), 5),
                    fmt_br(lof.get("f_val", 0.0), 3),
                    fmt_p_br(lof_p),
                    "-",
                    "⚠ Sig." if lof_sig else "ns",
                    lof_sig,
                    False,
                ))

        if rows_m:
            lbl_m = QLabel("Quadro de Desdobramento Polinomial (testado contra QM Erro da ANOVA):")
            lbl_m.setStyleSheet("font-weight: bold; font-size: 8.5pt; margin-top: 4px;")
            parent_lay.addWidget(lbl_m)
            tbl_m = self._make_readonly_table(
                len(rows_m), 8, ["Fonte / Grau", "GL", "SQ", "QM", "F", "p-valor", "R²", "Status"]
            )
            for ri, row_t in enumerate(rows_m):
                is_warn, is_sel = row_t[8], row_t[9]
                for ci, sv in enumerate(row_t[:8]):
                    it = QTableWidgetItem(str(sv))
                    if is_warn:
                        it.setBackground(QColor("#FFF8E1"))
                        it.setForeground(QColor("#92400E"))
                        fb = it.font(); fb.setBold(True); it.setFont(fb)
                    elif is_sel:
                        it.setBackground(QColor("#E8F5E9"))
                        it.setForeground(QColor("#1B5E20"))
                        fb = it.font(); fb.setBold(True); it.setFont(fb)
                    tbl_m.setItem(ri, ci, it)
            tbl_m.resizeColumnsToContents()
            tbl_m.setMaximumHeight(min(220, 34 + 26 * len(rows_m)))
            parent_lay.addWidget(tbl_m)

        # Tabela 2: Médias Observadas vs. Preditas por Dose
        dmeans = reg.get("dose_means") or []
        if dmeans:
            lbl_d = QLabel("Médias Observadas vs. Valores Preditos por Dose:")
            lbl_d.setStyleSheet("font-weight: bold; font-size: 8.5pt; margin-top: 4px;")
            parent_lay.addWidget(lbl_d)
            tbl_d = self._make_readonly_table(
                len(dmeans), 6, ["Dose", "N", "Média Obs.", "DP", "Predito (ŷ)", "Resíduo (Obs − Pred)"]
            )
            for ri, dm in enumerate(dmeans):
                mv = float(dm.get("mean", 0.0))
                pv = float(dm.get("pred", 0.0))
                rv = mv - pv
                vals_d = [
                    localize_decimal_text(str(dm.get("label") or fmt_br(dm.get("dose", 0.0), 2))),
                    str(dm.get("n", 0)),
                    fmt_br(mv, 4),
                    fmt_br(dm.get("sd", 0.0), 4),
                    fmt_br(pv, 4),
                    fmt_br(rv, 4),
                ]
                for ci, sv in enumerate(vals_d):
                    tbl_d.setItem(ri, ci, QTableWidgetItem(sv))
            tbl_d.resizeColumnsToContents()
            tbl_d.setMaximumHeight(min(220, 34 + 26 * len(dmeans)))
            parent_lay.addWidget(tbl_d)

    def _append_factorial_slice_widgets(self, parent_lay, slice_title, slice_map):
        lbl_h = QLabel(slice_title)
        lbl_h.setStyleSheet("font-weight: bold; font-size: 9.2pt; color: #373A68; margin-top: 6px;")
        parent_lay.addWidget(lbl_h)

        # Resumo multi-curvas por nível
        valid_items = [(k, v) for k, v in (slice_map or {}).items() if isinstance(v, dict) and v.get("applicable")]
        if not valid_items:
            return
        tbl_s = self._make_readonly_table(
            len(valid_items), 7,
            ["Nível", "Grau Sel.", "Equação Ajustada", "R²", "p (Reg.)", "Desvio (p)", "Dose Ótima (x*)"],
        )
        detail_rows = []
        for ri, (lvl_k, reg) in enumerate(valid_items):
            sel_mod = reg.get("selected_model") if isinstance(reg.get("selected_model"), dict) else None
            unit = str(reg.get("unit") or "").strip()
            u_suf = f" {unit}" if unit else ""
            if sel_mod is None:
                row_v = [
                    str(lvl_k), "NS (Média)",
                    f"ŷ = {fmt_br(reg.get('overall_mean', 0.0), 4)}",
                    "-", "-", "-", "-",
                ]
                warn_lof, warn_opt = False, False
            else:
                lof = sel_mod.get("lack_of_fit") if isinstance(sel_mod.get("lack_of_fit"), dict) else None
                warn_lof = bool(lof and float(lof.get("p_val", 1.0)) < 0.05)
                lof_txt = (fmt_p_br(lof["p_val"]) + (" ⚠" if warn_lof else "")) if lof else "Saturado"
                opt = sel_mod.get("optimum") if isinstance(sel_mod.get("optimum"), dict) else None
                warn_opt = bool(opt and opt.get("in_range") is False)
                if opt:
                    opt_txt = f"{fmt_br(opt.get('x_opt'), 2)}{u_suf} ({opt.get('type', '')})" + (" ⚠ fora" if warn_opt else "")
                else:
                    opt_txt = "-"
                row_v = [
                    str(lvl_k),
                    str(sel_mod.get("name", "")),
                    localize_decimal_text(str(sel_mod.get("equation_pt", ""))),
                    fmt_br(sel_mod.get("r2", 0.0), 4),
                    fmt_p_br(sel_mod.get("p_val", 1.0)),
                    lof_txt,
                    opt_txt,
                ]
            for ci, sv in enumerate(row_v):
                it = QTableWidgetItem(str(sv))
                if (ci == 5 and warn_lof) or (ci == 6 and warn_opt):
                    it.setBackground(QColor("#FFF8E1"))
                    it.setForeground(QColor("#92400E"))
                    fb = it.font(); fb.setBold(True); it.setFont(fb)
                tbl_s.setItem(ri, ci, it)

            sel_deg = int(reg.get("selected_degree") or 0)
            for m in (reg.get("models") or []):
                deg = int(m.get("degree", 0))
                star = " ★" if deg == sel_deg else ""
                lof_m = m.get("lack_of_fit") if isinstance(m.get("lack_of_fit"), dict) else None
                lof_m_s = fmt_p_br(lof_m["p_val"]) + (" ⚠" if float(lof_m["p_val"]) < 0.05 else "") if lof_m else "-"
                detail_rows.append((
                    str(lvl_k),
                    f"{m.get('name', '')}{star}",
                    fmt_br(m.get("sq", 0.0), 5),
                    fmt_br(m.get("f_val", 0.0), 3),
                    fmt_p_br(m.get("p_val", 1.0)),
                    fmt_br(m.get("r2", 0.0), 4),
                    lof_m_s,
                ))

        tbl_s.resizeColumnsToContents()
        tbl_s.setMaximumHeight(min(220, 34 + 26 * len(valid_items)))
        parent_lay.addWidget(tbl_s)

        if detail_rows:
            tbl_det = self._make_readonly_table(
                len(detail_rows), 7,
                ["Nível", "Grau", "SQ", "F", "p-valor", "R²", "Desvio (p)"],
            )
            for ri, rvals in enumerate(detail_rows):
                for ci, sv in enumerate(rvals):
                    tbl_det.setItem(ri, ci, QTableWidgetItem(str(sv)))
            tbl_det.resizeColumnsToContents()
            tbl_det.setMaximumHeight(min(240, 34 + 24 * len(detail_rows)))
            parent_lay.addWidget(tbl_det)

    def _build_regression_tab(self):
        reg_results = [r for r in self.results_list if self._has_regression_data(r)]
        if not reg_results:
            return None
        tab = QWidget()
        t_lay = QVBoxLayout(tab)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        in_lay = QVBoxLayout(inner)
        in_lay.setSpacing(8)

        for r in reg_results:
            vn = str(r.get("variable", "Variável"))
            des = str(r.get("design", ""))
            reg_u = r.get("regression")
            if isinstance(reg_u, dict) and reg_u.get("applicable"):
                self._append_single_reg_widgets(in_lay, f"{vn} ({des}) — Regressão Polinomial", reg_u)
            re_eff = r.get("regression_effects") if isinstance(r.get("regression_effects"), dict) else {}
            fa_nm = str(r.get("factor_a_name") or "Fator A")
            fb_nm = str(r.get("factor_b_name") or "Fator B")
            m_a = re_eff.get("main_A")
            if isinstance(m_a, dict) and m_a.get("applicable"):
                self._append_single_reg_widgets(in_lay, f"{vn} ({des}) — Efeito Principal {fa_nm}", m_a)
            m_b = re_eff.get("main_B")
            if isinstance(m_b, dict) and m_b.get("applicable"):
                self._append_single_reg_widgets(in_lay, f"{vn} ({des}) — Efeito Principal {fb_nm}", m_b)
            a_in_b = re_eff.get("A_within_B")
            if isinstance(a_in_b, dict) and a_in_b:
                self._append_factorial_slice_widgets(in_lay, f"{vn} ({des}) — Desdobramento: {fa_nm} dentro de {fb_nm}", a_in_b)
            b_in_a = re_eff.get("B_within_A")
            if isinstance(b_in_a, dict) and b_in_a:
                self._append_factorial_slice_widgets(in_lay, f"{vn} ({des}) — Desdobramento: {fb_nm} dentro de {fa_nm}", b_in_a)

        in_lay.addStretch()
        scroll.setWidget(inner)
        t_lay.addWidget(scroll)
        return tab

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
