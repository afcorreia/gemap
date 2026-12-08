# -*- coding: utf-8 -*-
import csv
import math
import os
import re
import zipfile
from xml.sax.saxutils import escape as xml_escape
import numpy as np

_XML_INVALID_CHARS = re.compile(r"[\x00-\x08\x0B\x0C\x0E-\x1F]")
_CTRL_CHARS = re.compile(r"[\x00-\x1F\x7F]")


def sanitize_xml_str(val):
    if val is None:
        return ""
    cleaned = _XML_INVALID_CHARS.sub("", str(val))
    return xml_escape(cleaned)


def sanitize_filename_token(val, default="item"):
    """Normaliza identificadores de variáveis, índices ou talhões para nomes de arquivo seguros."""
    if val is None:
        return default
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(val).strip())
    cleaned = re.sub(r"\.{2,}", "_", cleaned).strip("._")
    return cleaned or default


def r_escape_string(val):
    """Escapa strings para inclusão segura dentro de literais entre aspas duplas em scripts R."""
    if val is None:
        return ""
    s = str(val).replace("\\", "/").replace('"', '\\"')
    s = s.replace("\r", "").replace("\n", "\\n")
    return _XML_INVALID_CHARS.sub("", s)


def r_quote_col(col_name):
    """Envolve nome de coluna em crases R removendo caracteres de controle e escapando '\\' e '`'."""
    raw = _CTRL_CHARS.sub("", str(col_name or "").strip())
    safe = raw.replace("\\", "\\\\").replace("`", "\\`")
    return f"`{safe or 'Coluna'}`"


def _guard_formula_injection(s_val):
    """Previne Excel/CSV Formula Injection em strings textuais preservando números negativos válidos."""
    if not s_val:
        return s_val
    if s_val[0] in ("=", "+", "@", "\t", "\r"):
        return "'" + s_val
    if s_val[0] == "-":
        try:
            float(s_val.replace(",", "."))
        except ValueError:
            return "'" + s_val
    return s_val


def _sanitize_csv_cell(val):
    if val is None:
        return ""
    if isinstance(val, (int, float, np.number)) and not isinstance(val, bool):
        fval = float(val)
        if math.isnan(fval) or math.isinf(fval):
            return ""
        return fval
    s_val = _XML_INVALID_CHARS.sub("", str(val))
    s_val = s_val.replace("\r\n", " | ").replace("\n", " | ").replace("\r", " | ").strip()
    if s_val == "" or s_val.upper() == "NULL":
        return ""
    return _guard_formula_injection(s_val)


def write_safe_r_csv(csv_path, headers, rows, exclude_cols=("Rotulo",)):
    """Grava arquivo CSV estruturado e seguro (sem quebras multilinhas de rótulo e com escape RFC-4180)."""
    excluded = {str(c) for c in (exclude_cols or ())}
    keep_indices = [i for i, h in enumerate(headers) if str(h) not in excluded]
    clean_headers = [_CTRL_CHARS.sub("", str(headers[i])).strip() for i in keep_indices]

    if os.path.dirname(csv_path):
        os.makedirs(os.path.dirname(csv_path), exist_ok=True)

    with open(csv_path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh, delimiter=";", quotechar='"', quoting=csv.QUOTE_MINIMAL, lineterminator="\n")
        writer.writerow(clean_headers)
        for row_vals in rows:
            out_row = [
                _sanitize_csv_cell(row_vals[i]) if i < len(row_vals) else ""
                for i in keep_indices
            ]
            writer.writerow(out_row)

    return clean_headers


def _col_letter(idx):
    res = ""
    n = idx + 1
    while n > 0:
        n, rem = divmod(n - 1, 26)
        res = chr(65 + rem) + res
    return res


def _build_styles_xml():
    """Estilos OpenXML nativos (s=1: cabeçalho #373A68 negrito branco; s=2: texto bordado; s=3: número 4 casas)."""
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<numFmts count="1"><numFmt numFmtId="164" formatCode="0.0000"/></numFmts>'
        '<fonts count="2">'
        '<font><sz val="10"/><color rgb="FF1F2937"/><name val="Calibri"/></font>'
        '<font><b/><sz val="10"/><color rgb="FFFFFFFF"/><name val="Calibri"/></font>'
        '</fonts>'
        '<fills count="3">'
        '<fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FF373A68"/><bgColor indexed="64"/></patternFill></fill>'
        '</fills>'
        '<borders count="2">'
        '<border><left/><right/><top/><bottom/><diagonal/></border>'
        '<border>'
        '<left style="thin"><color rgb="FFD5DEE4"/></left>'
        '<right style="thin"><color rgb="FFD5DEE4"/></right>'
        '<top style="thin"><color rgb="FFD5DEE4"/></top>'
        '<bottom style="thin"><color rgb="FFD5DEE4"/></bottom>'
        '<diagonal/></border>'
        '</borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="4">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1"/>'
        '<xf numFmtId="164" fontId="0" fillId="0" borderId="1" xfId="0" applyNumberFormat="1" applyBorder="1"/>'
        '</cellXfs>'
        '</styleSheet>'
    )


def build_sheet_xml(headers, rows):
    n_cols = len(headers)
    col_widths = [max(10, min(42, len(str(h)) + 4)) for h in headers]

    data_rows_xml = []
    h_cells = []
    for c_idx, h_text in enumerate(headers):
        ref = f"{_col_letter(c_idx)}1"
        safe_txt = sanitize_xml_str(_guard_formula_injection(str(h_text)))
        h_cells.append(f'<c r="{ref}" s="1" t="inlineStr"><is><t>{safe_txt}</t></is></c>')
    data_rows_xml.append(f'<row r="1" ht="20" customHeight="1">{"".join(h_cells)}</row>')

    for r_idx, row_vals in enumerate(rows, start=2):
        r_cells = []
        for c_idx, val in enumerate(row_vals):
            if c_idx >= n_cols:
                continue
            ref = f"{_col_letter(c_idx)}{r_idx}"
            if val is None:
                continue
            if isinstance(val, (int, float, np.number)) and not isinstance(val, bool):
                fval = float(val)
                if math.isnan(fval) or math.isinf(fval):
                    continue
                is_int_like = isinstance(val, (int, np.integer))
                style_id = "2" if is_int_like else "3"
                val_str = str(int(val)) if is_int_like else str(fval)
                col_widths[c_idx] = max(col_widths[c_idx], min(24, len(val_str) + 3))
                r_cells.append(f'<c r="{ref}" s="{style_id}"><v>{val_str}</v></c>')
            else:
                s_val = _XML_INVALID_CHARS.sub("", str(val)).strip()
                if s_val == "" or s_val.upper() == "NULL":
                    continue
                safe_v = xml_escape(_guard_formula_injection(s_val))
                col_widths[c_idx] = max(col_widths[c_idx], min(44, len(s_val) + 3))
                r_cells.append(f'<c r="{ref}" s="2" t="inlineStr"><is><t>{safe_v}</t></is></c>')
        data_rows_xml.append(f'<row r="{r_idx}">{"".join(r_cells)}</row>')

    cols_xml = ""
    if col_widths:
        c_defs = [
            f'<col min="{i + 1}" max="{i + 1}" width="{w}" customWidth="1"/>'
            for i, w in enumerate(col_widths)
        ]
        cols_xml = f'<cols>{"".join(c_defs)}</cols>'

    auto_filter = ""
    if n_cols > 0:
        last_col = _col_letter(n_cols - 1)
        last_row = max(1, len(rows) + 1)
        auto_filter = f'<autoFilter ref="A1:{last_col}{last_row}"/>'

    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"{cols_xml}"
        f'<sheetData>{"".join(data_rows_xml)}</sheetData>'
        f"{auto_filter}"
        "</worksheet>"
    )


def write_multi_sheet_xlsx(xlsx_path, sheets_list):
    if not sheets_list:
        return
    overrides = []
    wb_sheets = []
    wb_rels = []
    sheet_xmls = []
    used_names = set()

    for idx, (sh_name, headers, rows) in enumerate(sheets_list, start=1):
        base_name = re.sub(r"[\\/*?:\[\]]", "_", str(sh_name)).strip() or f"Planilha_{idx}"
        clean_name = base_name[:31]
        sfx = 2
        while clean_name.lower() in used_names:
            tag = f"_{sfx}"
            clean_name = f"{base_name[:31 - len(tag)]}{tag}"
            sfx += 1
        used_names.add(clean_name.lower())

        s_xml = build_sheet_xml(headers, rows)
        sheet_xmls.append((f"xl/worksheets/sheet{idx}.xml", s_xml))
        overrides.append(
            f'<Override PartName="/xl/worksheets/sheet{idx}.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        )
        wb_sheets.append(
            f'<sheet name="{sanitize_xml_str(clean_name)}" sheetId="{idx}" r:id="rId{idx}"/>'
        )
        wb_rels.append(
            f'<Relationship Id="rId{idx}" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
            f'Target="worksheets/sheet{idx}.xml"/>'
        )

    style_rid = f"rId{len(sheets_list) + 1}"
    wb_rels.append(
        f'<Relationship Id="{style_rid}" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
        'Target="styles.xml"/>'
    )
    overrides.append(
        '<Override PartName="/xl/styles.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
    )

    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        f'{"".join(overrides)}'
        "</Types>"
    )
    rels_root = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="xl/workbook.xml"/>'
        "</Relationships>"
    )
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f'<sheets>{"".join(wb_sheets)}</sheets>'
        "</workbook>"
    )
    workbook_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f'{"".join(wb_rels)}'
        "</Relationships>"
    )

    if os.path.dirname(xlsx_path):
        os.makedirs(os.path.dirname(xlsx_path), exist_ok=True)
    with zipfile.ZipFile(xlsx_path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels_root)
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", workbook_rels)
        zf.writestr("xl/styles.xml", _build_styles_xml())
        for path_in_zip, xml_txt in sheet_xmls:
            zf.writestr(path_in_zip, xml_txt)


def write_native_xlsx(xlsx_path, headers, rows, summary_headers=None, summary_rows=None):
    sheets = [("Dados_Parcelas", headers, rows)]
    if summary_headers and summary_rows:
        sheets.append(("Resumo_CV", summary_headers, summary_rows))
    write_multi_sheet_xlsx(xlsx_path, sheets)
