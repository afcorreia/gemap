# -*- coding: utf-8 -*-
import os
from xml.sax.saxutils import escape as _esc
from qgis.PyQt.QtCore import QMarginsF
from qgis.PyQt.QtGui import QTextDocument, QPageSize, QPageLayout
from qgis.PyQt.QtPrintSupport import QPrinter
from qgis.PyQt.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QLabel,
    QLineEdit, QTextEdit, QPushButton, QFrame, QFileDialog, QMessageBox
)
from .qt_compat import (
    PAGE_PORTRAIT,
    PAGE_SIZE_A4,
    PAGE_UNIT_MM,
    PRINTER_HIGH_RES,
    PRINTER_PDF_FORMAT,
    print_document,
)
from .locale_br import localize_decimal_text
from .report_bundle import load_persisted_study_metadata, save_persisted_study_metadata
from .version import INSTITUTION_SHORT, PLUGIN_TITLE


class PdfReportMetadataDialog(QDialog):
    """Diálogo de metadados do estudo (persistidos no projeto QGIS) antes de gerar o PDF Cartográfico."""

    def __init__(self, default_title="", default_dir="", default_filename="Relatorio_Cartografico.pdf", parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Exportar PDF Cartográfico (300 DPI) — {PLUGIN_TITLE}")
        self.resize(570, 480)
        self.out_pdf_path = os.path.join(default_dir or os.getcwd(), default_filename)
        self.metadata = load_persisted_study_metadata()
        self._build_ui(default_title)

    def _build_ui(self, default_title):
        lay = QVBoxLayout(self)

        hdr = QFrame()
        hdr.setStyleSheet(
            "QFrame { background-color: #373A68; border-bottom: 3px solid #B0284B; "
            "border-radius: 6px; padding: 8px; }"
        )
        hlay = QVBoxLayout(hdr)
        t1 = QLabel(f"Relatório Cartográfico em PDF — {PLUGIN_TITLE}")
        t1.setStyleSheet("color: #FFFFFF; font-weight: bold; font-size: 11pt; border: none;")
        t2 = QLabel("Os metadados abaixo compõem o carimbo da Prancha Cartográfica (Pág. 1) e ficam salvos no projeto.")
        t2.setWordWrap(True)
        t2.setStyleSheet("color: #DCE1F9; font-size: 8.4pt; border: none;")
        hlay.addWidget(t1)
        hlay.addWidget(t2)
        lay.addWidget(hdr)

        form = QFormLayout()
        form.setSpacing(6)

        self.txt_projeto = QLineEdit()
        self.txt_projeto.setPlaceholderText("Ex.: Fenotipagem por VANT e Sensoriamento Remoto em Culturas Agrícolas")
        self.txt_projeto.setText(self.metadata.get("projeto") or default_title)
        form.addRow("Projeto:", self.txt_projeto)

        self.txt_local = QLineEdit()
        self.txt_local.setPlaceholderText("Ex.: Marechal Cândido Rondon — PR (Área Experimental / Fazenda)")
        self.txt_local.setText(self.metadata.get("local") or "")
        form.addRow("Local:", self.txt_local)

        self.txt_terreno = QLineEdit()
        self.txt_terreno.setPlaceholderText("Ex.: Latossolo Vermelho eutroférrico, sistema plantio direto")
        self.txt_terreno.setText(self.metadata.get("terreno") or "")
        form.addRow("Terreno / Solo:", self.txt_terreno)

        self.txt_cultivo = QLineEdit()
        self.txt_cultivo.setPlaceholderText("Ex.: Soja (Glycine max) — Cultivar / Estádio fenológico")
        self.txt_cultivo.setText(self.metadata.get("cultivo") or "")
        form.addRow("Cultivo:", self.txt_cultivo)

        self.txt_resp = QLineEdit()
        self.txt_resp.setPlaceholderText("Ex.: Prof. Dr. Arlindo Fabrício Corrêia / Nome do responsável técnico")
        self.txt_resp.setText(self.metadata.get("responsavel") or "")
        form.addRow("Responsável Técnico:", self.txt_resp)

        self.txt_inst = QLineEdit()
        self.txt_inst.setPlaceholderText("Ex.: GEMAP / CCA / Unioeste — ou instituição parceira")
        self.txt_inst.setText(self.metadata.get("instituicao") or INSTITUTION_SHORT)
        form.addRow("Instituição de Pesquisa:", self.txt_inst)

        self.txt_pesquisa = QTextEdit()
        self.txt_pesquisa.setMaximumHeight(85)
        self.txt_pesquisa.setPlaceholderText(
            "Descreva objetivos, delineamento/amostragem, sensor/voo e observações técnicas..."
        )
        self.txt_pesquisa.setPlainText(self.metadata.get("pesquisa") or "")
        form.addRow("Pesquisa / Observações:", self.txt_pesquisa)

        lay.addLayout(form)

        row_file = QHBoxLayout()
        row_file.addWidget(QLabel("Arquivo PDF:"))
        self.txt_out_path = QLineEdit(self.out_pdf_path)
        btn_browse = QPushButton("Escolher...")
        btn_browse.clicked.connect(self._choose_file)
        row_file.addWidget(self.txt_out_path, 1)
        row_file.addWidget(btn_browse)
        lay.addLayout(row_file)

        btn_row = QHBoxLayout()
        btn_cancel = QPushButton("Cancelar")
        btn_cancel.clicked.connect(self.reject)
        btn_export = QPushButton("Gerar PDF Cartográfico (300 DPI)")
        btn_export.setStyleSheet(
            "QPushButton { background-color: #157006; color: #FFFFFF; font-weight: bold; "
            "border-radius: 4px; padding: 6px 14px; }"
        )
        btn_export.clicked.connect(self._on_accept)
        btn_row.addStretch()
        btn_row.addWidget(btn_cancel)
        btn_row.addWidget(btn_export)
        lay.addLayout(btn_row)

    def _choose_file(self):
        chosen, _ = QFileDialog.getSaveFileName(
            self,
            "Salvar Relatório Cartográfico em PDF",
            self.txt_out_path.text().strip() or self.out_pdf_path,
            "Arquivo PDF (*.pdf)",
        )
        if chosen:
            if not chosen.lower().endswith(".pdf"):
                chosen += ".pdf"
            self.txt_out_path.setText(chosen)

    def _on_accept(self):
        p_out = self.txt_out_path.text().strip()
        if not p_out:
            QMessageBox.warning(self, "GEMAP SR1", "Informe um caminho válido para salvar o PDF.")
            return
        if not p_out.lower().endswith(".pdf"):
            p_out += ".pdf"
        self.out_pdf_path = p_out
        self.metadata = save_persisted_study_metadata({
            "projeto": self.txt_projeto.text().strip(),
            "local": self.txt_local.text().strip(),
            "terreno": self.txt_terreno.text().strip(),
            "cultivo": self.txt_cultivo.text().strip(),
            "responsavel": self.txt_resp.text().strip(),
            "instituicao": self.txt_inst.text().strip(),
            "pesquisa": self.txt_pesquisa.toPlainText().strip(),
        })
        self.accept()


def export_html_to_pdf(html_body, pdf_path):
    """Fallback de renderização HTML simples em PDF via QTextDocument + QPrinter (compatível PyQt5/PyQt6)."""
    out_dir = os.path.dirname(pdf_path)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)

    printer = QPrinter(PRINTER_HIGH_RES) if PRINTER_HIGH_RES is not None else QPrinter()
    if PRINTER_PDF_FORMAT is not None:
        printer.setOutputFormat(PRINTER_PDF_FORMAT)
    printer.setOutputFileName(pdf_path)
    try:
        if PAGE_SIZE_A4 is not None:
            printer.setPageSize(QPageSize(PAGE_SIZE_A4))
        if PAGE_PORTRAIT is not None:
            printer.setPageOrientation(PAGE_PORTRAIT)
        if PAGE_UNIT_MM is not None:
            printer.setPageMargins(QMarginsF(14, 14, 14, 14), PAGE_UNIT_MM)
    except Exception:
        pass

    doc = QTextDocument()
    doc.setHtml(localize_decimal_text(html_body or ""))
    print_document(doc, printer)
    return os.path.exists(pdf_path)


def build_metadata_html_block(meta):
    meta = meta or {}
    pesq_raw = str(meta.get("pesquisa", "") or "")
    pesq_html = "<br>".join(localize_decimal_text(_esc(ln)) for ln in pesq_raw.splitlines())
    rows_cfg = [
        ("Projeto", localize_decimal_text(_esc(str(meta.get("projeto", "") or "")))),
        ("Local", localize_decimal_text(_esc(str(meta.get("local", "") or "")))),
        ("Terreno / Solo", localize_decimal_text(_esc(str(meta.get("terreno", "") or "")))),
        ("Cultivo", localize_decimal_text(_esc(str(meta.get("cultivo", "") or "")))),
        ("Responsável Técnico", localize_decimal_text(_esc(str(meta.get("responsavel", "") or "")))),
        ("Instituição de Pesquisa", localize_decimal_text(_esc(str(meta.get("instituicao", "") or "")))),
        ("Pesquisa / Observações", pesq_html),
    ]
    rows_html = []
    for lbl, val in rows_cfg:
        if val:
            rows_html.append(
                f'<tr><td style="padding:4px 8px; font-weight:bold; color:#373A68; width:28%; border:1px solid #CFD8DC;">{_esc(lbl)}</td>'
                f'<td style="padding:4px 8px; border:1px solid #CFD8DC;">{val}</td></tr>'
            )
    if not rows_html:
        rows_html.append(
            '<tr><td style="padding:4px 8px; color:#666; border:1px solid #CFD8DC;"><i>Sem metadados adicionais informados.</i></td></tr>'
        )
    return (
        '<table cellspacing="0" cellpadding="4" style="width:100%; border-collapse:collapse; margin-bottom:12px; font-size:9pt;">'
        + "".join(rows_html)
        + "</table>"
    )
