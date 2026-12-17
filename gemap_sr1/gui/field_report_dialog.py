# -*- coding: utf-8 -*-
"""Painel interativo de Relatórios de Talhões Comerciais e Séries Temporais — GEMAP SR1 v0.50.0."""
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

    @staticmethod
    def _collect_mode_alerts(results_list, default_kind=""):
        all_al = []
        seen = set()
        for r in (results_list or []):
            if not isinstance(r, dict):
                continue
            r_al = r.get("assumption_alerts")
            if not isinstance(r_al, list):
                r_al = build_assumption_alerts(r, kind=default_kind)
            prefix = str(r.get("field_label") or r.get("variable") or "").strip()
            for a_it in r_al:
                key = (str(a_it.get("code", "")), str(a_it.get("scope", "")), prefix)
                if key in seen:
                    continue
                seen.add(key)
                ac = dict(a_it)
                if prefix and prefix not in ac.get("text", ""):
                    ac["text"] = f"[{prefix}] {ac['text']}"
                all_al.append(ac)
        return all_al

    @staticmethod
    def _format_ml_hotspot_banner(results_list):
        parts = []
        for r in (results_list or []):
            ml = r.get("ml_summary") if isinstance(r.get("ml_summary"), dict) else None
            hs = r.get("hotspot_summary") if isinstance(r.get("hotspot_summary"), dict) else None
            if ml and ml.get("k_selected"):
                parts.append(
                    f"Zonas ML (K-Means++): k = {ml.get('k_selected')} | "
                    f"Silhouette = {fmt_br(ml.get('silhouette', 0.0), 3)} | "
                    f"R² = {fmt_br(float(ml.get('r2_explained', 0.0)) * 100.0, 1)}%"
                )
            if hs and hs.get("n_valid"):
                parts.append(
                    f"Manchas Espaciais (Gi*): Crítica = {fmt_br(hs.get('pct_coldspot_total', 0.0), 1)}% | "
                    f"Núcleo Alto = {fmt_br(hs.get('pct_hotspot_total', 0.0), 1)}% | "
                    f"Moran's I = {fmt_br(hs.get('moran_i', 0.0), 2)}"
                )
            if parts:
                break
        return "   •   ".join(parts)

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

        self._item_checks = []
        if self.mode_code == 0:
            lbl_a = QLabel("Resultado Individual por Talhão (Descritiva, Normalidade, Zonas Internas, Gradiente e Moran's I):")
            lbl_a.setStyleSheet("font-weight: bold;")
            t1_lay.addWidget(lbl_a)

            tbl = self._make_readonly_table(
                len(self.results_list),
                14,
                [
                    "PDF", "Talhão", "Variável", "N", "Média", "Mediana", "DP", "CV (%)", "IQR",
                    "IUD (%)", "Shapiro p", "Zonas (B / M / A %)", "Corr. Espacial (X / Y)", "Moran's I",
                ],
            )
            for ri, r in enumerate(self.results_list):
                chk = QCheckBox()
                chk.setChecked(True)
                self._item_checks.append((chk, r))
                tbl.setCellWidget(ri, 0, chk)
                zones_s = f"{fmt_br(r.get('pct_baixo', 0.0), 1)}% / {fmt_br(r.get('pct_medio', 0.0), 1)}% / {fmt_br(r.get('pct_alto', 0.0), 1)}%"
                corr_s = f"rX={fmt_br(r.get('r_x', 0.0), 2)} | rY={fmt_br(r.get('r_y', 0.0), 2)}"
                mi = r.get("moran_i")
                mp = r.get("moran_p")
                mp_txt = fmt_p_br(mp) if mp is not None else ""
                mp_clause = (f"p {mp_txt}" if mp_txt.startswith("<") else f"p = {mp_txt}") if mp_txt else ""
                moran_s = (
                    f"{fmt_br(mi, 2)} ({mp_clause})"
                    if (mi is not None and mp_clause)
                    else (fmt_br(mi, 2) if mi is not None else "-")
                )
                n_sp = int(r.get("n_spatial_cells") or 0)
                n_disp = f"{r['N']} ({n_sp} sub.)" if (r.get("N") == 1 and n_sp >= 4) else str(r["N"])
                sh_p = r.get("shapiro_p", 1.0)
                vals = [
                    str(r.get("field_label", "Talhão")),
                    str(r["variable"]),
                    n_disp,
                    fmt_br(r["mean"], 4),
                    fmt_br(r["median"], 4),
                    fmt_br(r["sd"], 4),
                    f"{fmt_br(r['cv_pct'], 2)}%",
                    fmt_br(r["iqr"], 4),
                    f"{fmt_br(r['iud_pct'], 1)}%",
                    fmt_p_br(sh_p),
                    zones_s,
                    corr_s,
                    moran_s,
                ]
                for ci, sv in enumerate(vals, start=1):
                    it = QTableWidgetItem(sv)
                    if ci == 1:
                        fb = it.font(); fb.setBold(True); it.setFont(fb)
                    if ci == 10 and (r.get("N", 0) >= 3 or n_sp >= 3) and float(sh_p) < 0.05:
                        it.setBackground(QColor("#FFF8E1"))
                        it.setForeground(QColor("#92400E"))
                        fb = it.font(); fb.setBold(True); it.setFont(fb)
                    tbl.setItem(ri, ci, it)
            tbl.resizeColumnsToContents()
            t1_lay.addWidget(tbl)

            w_alerts = self._collect_mode_alerts(self.results_list, default_kind="DENTRO_TALHAO")
            if w_alerts:
                lbl_wal = QLabel()
                lbl_wal.setTextFormat(Qt.TextFormat.RichText)
                lbl_wal.setWordWrap(True)
                lbl_wal.setText(alerts_to_html(w_alerts[:6]))
                t1_lay.addWidget(lbl_wal)

            ml_banner = self._format_ml_hotspot_banner(self.results_list)
            if ml_banner:
                lbl_ml = QLabel(ml_banner)
                lbl_ml.setWordWrap(True)
                lbl_ml.setStyleSheet("font-weight: bold; color: #1A237E; background-color: #E8EAF6; padding: 5px; border-radius: 4px;")
                t1_lay.addWidget(lbl_ml)
        elif self.mode_code == 2:
            lbl_ts = QLabel("Resumo Temporal por Variável (Evolução Entre Datas, Estabilidade Espacial, AACVV e Teste Longitudinal):")
            lbl_ts.setStyleSheet("font-weight: bold;")
            t1_lay.addWidget(lbl_ts)

            tbl_ts = self._make_readonly_table(
                len(self.results_list),
                10,
                ["PDF", "Variável", "Datas", "Base Amostral", "Teste Longitudinal", "Estatística", "p_valor", "r Espacial", "AACVV Média", "Variação (%)"],
            )
            diff_notes = []
            pers_found = None
            for ri, r in enumerate(self.results_list):
                chk = QCheckBox()
                chk.setChecked(True)
                self._item_checks.append((chk, r))
                tbl_ts.setCellWidget(ri, 0, chk)
                um_list = r.get("unit_metrics", [])
                mean_aac = sum(u.get("aacvv", 0.0) for u in um_list) / max(1, len(um_list))
                mean_dpct = sum(u.get("delta_pct", 0.0) for u in um_list) / max(1, len(um_list))
                pv = r.get("global_p", 1.0)
                basis = str(r.get("sampling_basis") or "")
                n_ps = int(r.get("n_paired_samples") or 0)
                if basis == "SUBBLOCOS_ESPACIAIS_PAREADOS":
                    base_s = f"{r.get('n_units', 1)} talhão ({n_ps} sub-blocos)"
                elif basis == "TRANSICAO_ZONAS_CHI2":
                    base_s = f"{r.get('n_units', 1)} talhão (Zonas χ²)"
                else:
                    base_s = f"{r.get('n_units', 0)} unidade(s)"
                r_sp = r.get("spatial_r")
                r_str = fmt_br(r_sp, 2) if r_sp is not None else "-"
                d_fmt_list = [format_date_display_pt(dl) or str(dl) for dl in (r.get("date_labels") or [])]
                dpct_sign = "+" if mean_dpct > 0 else ("-" if mean_dpct < 0 else "")
                vals = [
                    str(r["variable"]),
                    " -> ".join(d_fmt_list),
                    base_s,
                    str(r.get("test_name") or "Longitudinal"),
                    fmt_br(r.get("global_stat", 0.0), 3),
                    fmt_p_br(pv),
                    r_str,
                    fmt_br(mean_aac, 3),
                    f"{dpct_sign}{fmt_br(abs(mean_dpct), 2)}%",
                ]
                for ci, sv in enumerate(vals, start=1):
                    it = QTableWidgetItem(sv)
                    if pv < 0.05 and ci in (5, 6):
                        it.setBackground(QColor("#E8F5E9"))
                        it.setForeground(QColor("#1B5E20"))
                    tbl_ts.setItem(ri, ci, it)
                ds_info = r.get("diff_raster_summary")
                if isinstance(ds_info, dict) and not diff_notes:
                    diff_notes.append(
                        f"Mapa Δ Temporal ({r.get('index_name', r['variable'])}): "
                        f"Ganho = {fmt_br(ds_info.get('pct_gain', 0.0), 1)}%  |  "
                        f"Estável = {fmt_br(ds_info.get('pct_stable', 0.0), 1)}%  |  "
                        f"Queda = {fmt_br(ds_info.get('pct_loss', 0.0), 1)}%"
                    )
                if pers_found is None and isinstance(r.get("persistence_summary"), dict):
                    pers_found = r["persistence_summary"]
            tbl_ts.resizeColumnsToContents()
            t1_lay.addWidget(tbl_ts)

            ts_alerts = self._collect_mode_alerts(self.results_list, default_kind="SERIE_TEMPORAL")
            if ts_alerts:
                lbl_tsal = QLabel()
                lbl_tsal.setTextFormat(Qt.TextFormat.RichText)
                lbl_tsal.setWordWrap(True)
                lbl_tsal.setText(alerts_to_html(ts_alerts[:6]))
                t1_lay.addWidget(lbl_tsal)

            if diff_notes:
                lbl_df = QLabel(diff_notes[0])
                lbl_df.setStyleSheet("font-weight: bold; color: #1B5E20; background-color: #E8F5E9; padding: 5px; border-radius: 4px;")
                t1_lay.addWidget(lbl_df)

            if isinstance(pers_found, dict) and pers_found.get("global_summary"):
                pg = pers_found["global_summary"]
                lbl_pers_card = QLabel(
                    f"Manchas Persistentes ({pers_found.get('n_dates', 2)} datas): "
                    f"Crônica = {fmt_br(pg.get('pct_cronica', 0.0), 1)}% ({fmt_br(pg.get('area_cronica_ha', 0.0), 2)} ha)  |  "
                    f"Queda = {fmt_br(pg.get('pct_queda', 0.0), 1)}%  |  "
                    f"Instável = {fmt_br(pg.get('pct_instavel', 0.0), 1)}%  |  "
                    f"Ganho = {fmt_br(pg.get('pct_ganho', 0.0), 1)}%  |  "
                    f"Alto Persistente = {fmt_br(pg.get('pct_alto_persistente', 0.0), 1)}%"
                )
                lbl_pers_card.setWordWrap(True)
                lbl_pers_card.setStyleSheet("font-weight: bold; color: #B71C1C; background-color: #FFEBEE; padding: 5px; border-radius: 4px;")
                t1_lay.addWidget(lbl_pers_card)

                p_units = pers_found.get("by_unit") or {}
                p_rows = []
                if p_units:
                    for uid_p, u_st in sorted(p_units.items(), key=lambda it: float(it[1].get("pct_cronica", 0.0)), reverse=True):
                        p_rows.append([
                            str(uid_p),
                            f"{fmt_br(u_st.get('pct_cronica', 0.0), 1)}%",
                            f"{fmt_br(u_st.get('pct_queda', 0.0), 1)}%",
                            f"{fmt_br(u_st.get('pct_instavel', 0.0), 1)}%",
                            f"{fmt_br(u_st.get('pct_ganho', 0.0), 1)}%",
                            f"{fmt_br(u_st.get('pct_alto_persistente', 0.0), 1)}%",
                            fmt_br(u_st.get("area_cronica_ha", 0.0), 3),
                        ])
                else:
                    p_rows.append([
                        "Área Geral",
                        f"{fmt_br(pg.get('pct_cronica', 0.0), 1)}%",
                        f"{fmt_br(pg.get('pct_queda', 0.0), 1)}%",
                        f"{fmt_br(pg.get('pct_instavel', 0.0), 1)}%",
                        f"{fmt_br(pg.get('pct_ganho', 0.0), 1)}%",
                        f"{fmt_br(pg.get('pct_alto_persistente', 0.0), 1)}%",
                        fmt_br(pg.get("area_cronica_ha", 0.0), 3),
                    ])
                lbl_ptbl = QLabel("Manchas Persistentes por Talhão (% da Área e Área Crônica em ha):")
                lbl_ptbl.setStyleSheet("font-weight: bold; margin-top: 4px;")
                t1_lay.addWidget(lbl_ptbl)
                tbl_p = self._make_readonly_table(
                    len(p_rows),
                    7,
                    ["Talhão", "Crônica (%)", "Queda (%)", "Instável (%)", "Ganho (%)", "Alto Persist. (%)", "Área Crônica (ha)"],
                )
                for ri, rvals in enumerate(p_rows):
                    for ci, sv in enumerate(rvals):
                        it = QTableWidgetItem(sv)
                        if ci == 1:
                            it.setForeground(QColor("#B71C1C"))
                            fb = it.font(); fb.setBold(True); it.setFont(fb)
                        tbl_p.setItem(ri, ci, it)
                tbl_p.resizeColumnsToContents()
                t1_lay.addWidget(tbl_p)

            lbl_evo = QLabel("Evolução Detalhada por Data (Faixa Interna P10–P90, Zonas B/M/A e Agrupamento Temporal):")
            lbl_evo.setStyleSheet("font-weight: bold; margin-top: 6px;")
            t1_lay.addWidget(lbl_evo)
            evo_det_rows = []
            for r in self.results_list:
                dl_map = r.get("date_letters") or {}
                for d_it in (r.get("date_summary") or []):
                    p10v, p90v = d_it.get("p10"), d_it.get("p90")
                    p_str = (
                        f"{fmt_br(p10v, 3)} – {fmt_br(p90v, 3)}"
                        if (p10v is not None and p90v is not None)
                        else "-"
                    )
                    if d_it.get("pct_baixo") is not None and d_it.get("pct_medio") is not None and d_it.get("pct_alto") is not None:
                        z_str = f"{fmt_br(d_it['pct_baixo'], 1)}% / {fmt_br(d_it['pct_medio'], 1)}% / {fmt_br(d_it['pct_alto'], 1)}%"
                    else:
                        z_str = "-"
                    raw_dl = str(d_it.get("date_label", ""))
                    evo_det_rows.append([
                        str(r["variable"]),
                        format_date_display_pt(raw_dl) or raw_dl,
                        f"+{int(round(d_it.get('days_elapsed', 0.0)))} d",
                        fmt_br(d_it.get("mean", 0.0), 4),
                        fmt_br(d_it.get("median", 0.0), 4),
                        fmt_br(d_it.get("sd", 0.0), 4),
                        p_str,
                        z_str,
                        str(dl_map.get(raw_dl, "-")),
                    ])
            tbl_evo = self._make_readonly_table(
                len(evo_det_rows),
                9,
                ["Variável", "Data", "Dias", "Média", "Mediana", "DP", "Faixa P10–P90", "Zonas (B / M / A)", "Grupo"],
            )
            for ri, rvals in enumerate(evo_det_rows):
                for ci, sv in enumerate(rvals):
                    it = QTableWidgetItem(sv)
                    if ci == 8:
                        fb = it.font(); fb.setBold(True); it.setFont(fb)
                    tbl_evo.setItem(ri, ci, it)
            tbl_evo.resizeColumnsToContents()
            t1_lay.addWidget(tbl_evo)
        else:
            lbl_g = QLabel("Teste Global Entre Talhões (Sem ANOVA — Kruskal-Wallis / Mann-Whitney / Welch / Zonas χ²):")
            lbl_g.setStyleSheet("font-weight: bold;")
            t1_lay.addWidget(lbl_g)

            tbl_g = self._make_readonly_table(
                len(self.results_list),
                9,
                ["PDF", "Variável", "Coluna Talhão", "Nº Talhões", "Base", "Teste Aplicado", "Estatística", "p_valor", "ε² / V"],
            )
            method_notes = []
            for ri, r in enumerate(self.results_list):
                chk = QCheckBox()
                chk.setChecked(True)
                self._item_checks.append((chk, r))
                tbl_g.setCellWidget(ri, 0, chk)
                pv = r.get("global_p", 1.0)
                is_sig = pv < 0.05
                basis = str(r.get("sampling_basis") or "")
                if basis == "SUBBLOCOS_ESPACIAIS_INTRATALHAO":
                    base_s = "Sub-blocos"
                elif basis == "ZONAS_CHI2_VETOR":
                    base_s = "Zonas χ²"
                elif basis == "FEICOES":
                    base_s = "Feições"
                else:
                    base_s = "N=1"
                eps_v = r.get("epsilon_sq")
                cv_v = r.get("cramers_v")
                if eps_v is not None and float(eps_v) > 0.0:
                    eff_s = f"ε² = {fmt_br(eps_v, 3)}"
                elif cv_v is not None and float(cv_v) > 0.0:
                    eff_s = f"V = {fmt_br(cv_v, 3)}"
                else:
                    eff_s = "-"
                vals = [
                    str(r["variable"]),
                    str(r["field_col"]),
                    str(r["k"]),
                    base_s,
                    str(r["test_name"]),
                    fmt_br(r["global_stat"], 3),
                    fmt_p_br(pv),
                    eff_s,
                ]
                for ci, sv in enumerate(vals, start=1):
                    it = QTableWidgetItem(sv)
                    if is_sig:
                        it.setBackground(QColor("#E8F5E9"))
                        it.setForeground(QColor("#1B5E20"))
                        fb = it.font(); fb.setBold(True); it.setFont(fb)
                    tbl_g.setItem(ri, ci, it)
                if r.get("method_note") and r["method_note"] not in method_notes:
                    method_notes.append(localize_decimal_text(str(r["method_note"])))
            tbl_g.resizeColumnsToContents()
            t1_lay.addWidget(tbl_g)

            bf_alerts = self._collect_mode_alerts(self.results_list, default_kind="ENTRE_TALHOES")
            if bf_alerts:
                lbl_bfal = QLabel()
                lbl_bfal.setTextFormat(Qt.TextFormat.RichText)
                lbl_bfal.setWordWrap(True)
                lbl_bfal.setText(alerts_to_html(bf_alerts[:6]))
                t1_lay.addWidget(lbl_bfal)
            elif method_notes:
                lbl_mn = QLabel(method_notes[0])
                lbl_mn.setWordWrap(True)
                lbl_mn.setStyleSheet("font-size: 8.2pt; color: #37474F; background-color: #ECEFF1; padding: 4px 6px; border-radius: 4px;")
                t1_lay.addWidget(lbl_mn)

            ml_banner = self._format_ml_hotspot_banner(self.results_list)
            if ml_banner:
                lbl_ml = QLabel(ml_banner)
                lbl_ml.setWordWrap(True)
                lbl_ml.setStyleSheet("font-weight: bold; color: #1A237E; background-color: #E8EAF6; padding: 5px; border-radius: 4px;")
                t1_lay.addWidget(lbl_ml)

            lbl_d = QLabel("Resumo Agronômico por Talhão (IUD%, Zonas B/M/A, Déficit vs Líder e Agrupamento):")
            lbl_d.setStyleSheet("font-weight: bold; margin-top: 6px;")
            t1_lay.addWidget(lbl_d)

            det_rows = []
            for r in self.results_list:
                gstats = r.get("group_stats") or {}
                for g_nm in r.get("sorted_groups", []):
                    gs = gstats.get(g_nm, {})
                    pb, pm, pa = gs.get("pct_baixo"), gs.get("pct_medio"), gs.get("pct_alto")
                    z_s = (
                        f"{fmt_br(pb, 0)}/{fmt_br(pm, 0)}/{fmt_br(pa, 0)}%"
                        if (pb is not None and pm is not None and pa is not None)
                        else "-"
                    )
                    iud_v = gs.get("iud_pct")
                    iud_s = f"{fmt_br(iud_v, 1)}%" if iud_v is not None else "-"
                    gap_v = gs.get("gap_to_best_pct")
                    if gap_v is not None and abs(float(gap_v)) < 0.05:
                        gap_s = "Líder"
                    elif gap_v is not None:
                        g_sign = "+" if float(gap_v) > 0 else "-"
                        gap_s = f"{g_sign}{fmt_br(abs(float(gap_v)), 1)}%"
                    else:
                        gap_s = "-"
                    det_rows.append((
                        r["variable"], g_nm, gs.get("n", 0), gs.get("mean", 0.0), gs.get("sd", 0.0),
                        gs.get("median", 0.0), gs.get("iqr", 0.0), iud_s, z_s, gap_s, r["letters"].get(g_nm, "-")
                    ))
            tbl_d = self._make_readonly_table(
                len(det_rows),
                11,
                ["Variável", "Talhão", "N", "Média", "DP", "Mediana", "IQR", "IUD (%)", "Zonas (B/M/A)", "Déficit vs Líder", "Grupo"],
            )
            for ri, (vn, gn, ng, mv, sdv, mdv, iqv, iuds, zs, gaps, let) in enumerate(det_rows):
                row_s = [
                    str(vn), str(gn), str(ng),
                    fmt_br(mv, 4),
                    fmt_br(sdv, 4),
                    fmt_br(mdv, 4),
                    fmt_br(iqv, 4),
                    iuds, zs, gaps, str(let),
                ]
                for ci, sv in enumerate(row_s):
                    it = QTableWidgetItem(sv)
                    if ci == 10:
                        fb = it.font(); fb.setBold(True); it.setFont(fb)
                    tbl_d.setItem(ri, ci, it)
            tbl_d.resizeColumnsToContents()
            t1_lay.addWidget(tbl_d)

            pw_rows = []
            for r in self.results_list:
                for prw in (r.get("pairwise") or []):
                    cd = prw.get("cliffs_delta")
                    el = str(prw.get("effect_label") or "")
                    hg = prw.get("hedges_g")
                    if cd is not None:
                        cd_sign = "+" if float(cd) > 0 else ("-" if float(cd) < 0 else "")
                        ef_s = f"δ = {cd_sign}{fmt_br(abs(float(cd)), 3)} ({el})"
                    elif hg is not None:
                        hg_sign = "+" if float(hg) > 0 else ("-" if float(hg) < 0 else "")
                        ef_s = f"d = {hg_sign}{fmt_br(abs(float(hg)), 2)} ({el})"
                    else:
                        ef_s = el or "-"
                    dm_v = float(prw.get("diff_mean", 0.0))
                    dm_sign = "+" if dm_v > 0 else ("-" if dm_v < 0 else "")
                    pw_rows.append([
                        str(r["variable"]),
                        str(prw.get("pair", "")),
                        f"{dm_sign}{fmt_br(abs(dm_v), 4)}",
                        localize_decimal_text(str(prw.get("stat_label", ""))),
                        fmt_p_br(prw.get("p_adj", 1.0)),
                        ef_s,
                    ])
            if pw_rows:
                lbl_pw = QLabel("Comparações Par-a-Par e Tamanho de Efeito (Cliff's δ / d):")
                lbl_pw.setStyleSheet("font-weight: bold; margin-top: 6px;")
                t1_lay.addWidget(lbl_pw)
                tbl_pw = self._make_readonly_table(
                    len(pw_rows),
                    6,
                    ["Variável", "Comparação", "Dif. Média", "Estatística", "p (Adj.)", "Cliff's δ / Efeito"],
                )
                for ri, rvals in enumerate(pw_rows):
                    for ci, sv in enumerate(rvals):
                        tbl_pw.setItem(ri, ci, QTableWidgetItem(sv))
                tbl_pw.resizeColumnsToContents()
                t1_lay.addWidget(tbl_pw)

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
