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
    # Previne CSV Formula Injection (preservando números negativos válidos)
    if s_val[0] in ("=", "+", "@"):
        return "'" + s_val
    if s_val[0] == "-":
        try:
            float(s_val.replace(",", "."))
        except ValueError:
            return "'" + s_val
    return s_val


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


def build_sheet_xml(headers, rows):
    def col_letter(idx):
        res = ""
        n = idx + 1
        while n > 0:
            n, rem = divmod(n - 1, 26)
            res = chr(65 + rem) + res
        return res

    sheet_lines = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">',
        "<sheetData>",
    ]
    h_cells = []
    for c_idx, h_text in enumerate(headers):
        ref = f"{col_letter(c_idx)}1"
        safe_txt = sanitize_xml_str(h_text)
        h_cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{safe_txt}</t></is></c>')
    sheet_lines.append(f'<row r="1">{"".join(h_cells)}</row>')

    for r_idx, row_vals in enumerate(rows, start=2):
        r_cells = []
        for c_idx, val in enumerate(row_vals):
            ref = f"{col_letter(c_idx)}{r_idx}"
            if val is None:
                continue
            if isinstance(val, (int, float, np.number)) and not isinstance(val, bool):
                fval = float(val)
                if math.isnan(fval) or math.isinf(fval):
                    continue
                r_cells.append(f'<c r="{ref}"><v>{fval}</v></c>')
            else:
                s_val = _XML_INVALID_CHARS.sub("", str(val)).strip()
                if s_val == "" or s_val.upper() == "NULL":
                    continue
                safe_v = xml_escape(s_val)
                r_cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{safe_v}</t></is></c>')
        sheet_lines.append(f'<row r="{r_idx}">{"".join(r_cells)}</row>')

    sheet_lines.append("</sheetData></worksheet>")
    return "".join(sheet_lines)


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
        for path_in_zip, xml_txt in sheet_xmls:
            zf.writestr(path_in_zip, xml_txt)


def write_native_xlsx(xlsx_path, headers, rows, summary_headers=None, summary_rows=None):
    sheets = [("Dados_Parcelas", headers, rows)]
    if summary_headers and summary_rows:
        sheets.append(("Resumo_CV", summary_headers, summary_rows))
    write_multi_sheet_xlsx(xlsx_path, sheets)
