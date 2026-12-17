# -*- coding: utf-8 -*-
import csv
import math
import os
import re
import zipfile
from xml.sax.saxutils import escape as xml_escape
import numpy as np

from .version import PLUGIN_VERSION

_XML_INVALID_CHARS = re.compile(r"[\x00-\x08\x0B\x0C\x0E-\x1F]")
_CTRL_CHARS = re.compile(r"[\x00-\x1F\x7F]")
_SIMPLE_DOSE_RE = re.compile(r"^\s*(?:dose\s*[:=]?\s*)?([-+\u2212]?\d+(?:[.,]\d+)?(?:[eE][+-]?\d+)?)")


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


def _extract_numeric_dose_safe(val):
    """Extrai float de dose sem exigir importacao de qgis.core (mantem ponto decimal em CSV/XLSX/R)."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float, np.number)):
        fv = float(val)
        return fv if math.isfinite(fv) else None
    s = str(val).strip()
    if not s or s.upper() == "NULL":
        return None
    m = _SIMPLE_DOSE_RE.match(s)
    if not m:
        return None
    try:
        fv = float(m.group(1).replace("\u2212", "-").replace(",", "."))
        return fv if math.isfinite(fv) else None
    except (TypeError, ValueError):
        return None


def _is_quant_flag(val):
    return str(val or "").strip().lower().startswith("quant")


def _resolve_r_nature_flags(
    treatment_nature="Qualitativo",
    factor_a_nature="Qualitativo",
    factor_b_nature="Qualitativo",
    results=None,
):
    is_t = _is_quant_flag(treatment_nature)
    is_a = _is_quant_flag(factor_a_nature)
    is_b = _is_quant_flag(factor_b_nature)
    for res in (results or []):
        if not isinstance(res, dict):
            continue
        if _is_quant_flag(res.get("treatment_nature")):
            is_t = True
        if _is_quant_flag(res.get("factor_a_nature")):
            is_a = True
        if _is_quant_flag(res.get("factor_b_nature")):
            is_b = True
    return is_t, is_a, is_b


def prepare_quantitative_r_rows(
    headers,
    rows,
    f_treat="Tratamento",
    f_a="Fator_A",
    f_b="Fator_B",
    treatment_nature="Qualitativo",
    factor_a_nature="Qualitativo",
    factor_b_nature="Qualitativo",
    dose_map=None,
    factor_a_doses=None,
    factor_b_doses=None,
    results=None,
):
    """Garante colunas numericas de dose (ponto decimal) no CSV/data.frame lido pelo script R/ExpDes.pt."""
    out_headers = list(headers)
    out_rows = [list(r) for r in rows]
    is_t_quant, is_a_quant, is_b_quant = _resolve_r_nature_flags(
        treatment_nature=treatment_nature,
        factor_a_nature=factor_a_nature,
        factor_b_nature=factor_b_nature,
        results=results,
    )

    col_map = {
        "treat_col": f_treat,
        "factor_a_col": f_a,
        "factor_b_col": f_b,
        "is_treat_quant": is_t_quant,
        "is_factor_a_quant": is_a_quant,
        "is_factor_b_quant": is_b_quant,
    }

    def _ensure_numeric_col(target_col, src_label_col, src_val_col, dmap):
        h_idx = {str(h): i for i, h in enumerate(out_headers)}
        lbl_i = h_idx.get(src_label_col)
        val_i = h_idx.get(src_val_col) if src_val_col else None
        map_lookup = {str(k).strip(): float(v) for k, v in (dmap or {}).items() if v is not None}

        if target_col in h_idx:
            t_i = h_idx[target_col]
            for r in out_rows:
                cur = _extract_numeric_dose_safe(r[t_i]) if t_i < len(r) else None
                if cur is None and val_i is not None and val_i < len(r):
                    cur = _extract_numeric_dose_safe(r[val_i])
                if cur is None and lbl_i is not None and lbl_i < len(r):
                    lbl_s = str(r[lbl_i] or "").strip()
                    cur = map_lookup.get(lbl_s) if lbl_s in map_lookup else _extract_numeric_dose_safe(lbl_s)
                if cur is not None and t_i < len(r):
                    r[t_i] = float(cur)
            return target_col

        out_headers.append(target_col)
        for r in out_rows:
            val_num = None
            if val_i is not None and val_i < len(r):
                val_num = _extract_numeric_dose_safe(r[val_i])
            if val_num is None and lbl_i is not None and lbl_i < len(r):
                lbl_s = str(r[lbl_i] or "").strip()
                if lbl_s in map_lookup:
                    val_num = map_lookup[lbl_s]
                else:
                    val_num = _extract_numeric_dose_safe(lbl_s)
            r.append(float(val_num) if val_num is not None else "")
        return target_col

    if is_t_quant:
        col_map["treat_col"] = _ensure_numeric_col("Dose", f_treat, "Dose_Val", dose_map)
    if is_a_quant:
        col_map["factor_a_col"] = _ensure_numeric_col("Dose_A", f_a, "FatorA_Val", factor_a_doses)
    if is_b_quant:
        col_map["factor_b_col"] = _ensure_numeric_col("Dose_B", f_b, "FatorB_Val", factor_b_doses)

    return out_headers, out_rows, col_map


def build_expdes_r_script_lines(
    design_code,
    target_vars,
    csv_cols,
    csv_name,
    rel_dir="",
    f_treat="Tratamento",
    f_block="Bloco",
    f_row="Linha",
    f_col="Coluna",
    f_a="Fator_A",
    f_b="Fator_B",
    alpha=0.05,
    treatment_nature="Qualitativo",
    factor_a_nature="Qualitativo",
    factor_b_nature="Qualitativo",
    dose_col="Dose",
    dose_a_col="Dose_A",
    dose_b_col="Dose_B",
    results=None,
):
    """Gera script R completo (ExpDes.pt) com suporte nativo a tratamentos/fatores quantitativos (quali=FALSE).

    Preserva ponto decimal (dec=".") e cabecalho dinamico via PLUGIN_VERSION.
    """
    is_t_quant, is_a_quant, is_b_quant = _resolve_r_nature_flags(
        treatment_nature=treatment_nature,
        factor_a_nature=factor_a_nature,
        factor_b_nature=factor_b_nature,
        results=results,
    )
    d = int(design_code)
    sig_str = f"sigT={float(alpha):.2f}, sigF={float(alpha):.2f}"

    eff_t = dose_col if (is_t_quant and dose_col in csv_cols) else (
        "Dose_Val" if (is_t_quant and "Dose_Val" in csv_cols) else f_treat
    )
    eff_a = dose_a_col if (is_a_quant and dose_a_col in csv_cols) else (
        "FatorA_Val" if (is_a_quant and "FatorA_Val" in csv_cols) else (f_a if (f_a and f_a in csv_cols) else f_treat)
    )
    eff_b = dose_b_col if (is_b_quant and dose_b_col in csv_cols) else (
        "FatorB_Val" if (is_b_quant and "FatorB_Val" in csv_cols) else (f_b if (f_b and f_b in csv_cols) else f_treat)
    )
    eff_blk = f_block if (f_block and f_block in csv_cols) else ("Linha" if "Linha" in csv_cols else f_block)
    eff_row = f_row if (f_row and f_row in csv_cols) else "Linha"
    eff_col = f_col if (f_col and f_col in csv_cols) else "Coluna"

    qt = r_quote_col(eff_t)
    qb = r_quote_col(eff_blk)
    qr = r_quote_col(eff_row)
    qc = r_quote_col(eff_col)
    qa = r_quote_col(eff_a)
    qfb = r_quote_col(eff_b)

    lines = [
        f"# GEMAP SR1 v{PLUGIN_VERSION} - Script R / ExpDes.pt",
        f'setwd("{r_escape_string(rel_dir)}")' if rel_dir else "# Defina o diretorio de trabalho com setwd(...) se necessario",
        f'dados <- read.csv("{r_escape_string(csv_name)}", sep=";", dec=".", stringsAsFactors=TRUE, check.names=FALSE)',
        'if (!require("ExpDes.pt")) install.packages("ExpDes.pt")',
        "library(ExpDes.pt)",
    ]

    if d in (0, 1, 2) and is_t_quant:
        lines.append(f"dados${qt} <- as.numeric(as.character(dados${qt}))")
    if d in (3, 4, 5, 6):
        if is_a_quant:
            lines.append(f"dados${qa} <- as.numeric(as.character(dados${qa}))")
        if is_b_quant:
            lines.append(f"dados${qfb} <- as.numeric(as.character(dados${qfb}))")

    quali_uni = "FALSE" if is_t_quant else "TRUE"
    quali_a = "FALSE" if is_a_quant else "TRUE"
    quali_b = "FALSE" if is_b_quant else "TRUE"
    quali_fat = f"c({quali_a}, {quali_b})"

    for tv in target_vars:
        if tv not in csv_cols:
            continue
        qv = r_quote_col(tv)
        if d == 0:
            lines.append(f'dic(dados${qt}, dados${qv}, quali={quali_uni}, mcomp="tukey", {sig_str})')
        elif d == 1:
            lines.append(f'dbc(dados${qt}, dados${qb}, dados${qv}, quali={quali_uni}, mcomp="tukey", {sig_str})')
        elif d == 2:
            lines.append(f'dql(dados${qt}, dados${qr}, dados${qc}, dados${qv}, quali={quali_uni}, mcomp="tukey", {sig_str})')
        elif d == 3:
            lines.append(f'fat2.dic(dados${qa}, dados${qfb}, dados${qv}, quali={quali_fat}, mcomp="tukey", {sig_str})')
        elif d == 4:
            lines.append(f'fat2.dbc(dados${qa}, dados${qfb}, dados${qb}, dados${qv}, quali={quali_fat}, mcomp="tukey", {sig_str})')
        elif d == 5:
            lines.append(f'psub2.dic(dados${qa}, dados${qfb}, dados${qb}, dados${qv}, quali={quali_fat}, mcomp="tukey", {sig_str})')
        elif d == 6:
            lines.append(f'psub2.dbc(dados${qa}, dados${qfb}, dados${qb}, dados${qv}, quali={quali_fat}, mcomp="tukey", {sig_str})')
        else:
            lines.append(f"# Ajuste o delineamento desejado no ExpDes.pt para a variavel {tv}:")
            lines.append(f'# dbc(dados${qt}, dados${qb}, dados${qv}, quali={quali_uni}, mcomp="tukey", {sig_str})')

    return lines


def write_expdes_r_script(
    r_script_path,
    csv_path,
    headers,
    rows,
    design_code,
    target_vars,
    rel_dir="",
    f_treat="Tratamento",
    f_block="Bloco",
    f_row="Linha",
    f_col="Coluna",
    f_a="Fator_A",
    f_b="Fator_B",
    alpha=0.05,
    treatment_nature="Qualitativo",
    factor_a_nature="Qualitativo",
    factor_b_nature="Qualitativo",
    dose_map=None,
    factor_a_doses=None,
    factor_b_doses=None,
    results=None,
):
    """Exporta CSV seguro (ponto decimal + coluna numerica Dose/Dose_A/Dose_B quando quantitativo) e script .R."""
    out_headers, out_rows, col_map = prepare_quantitative_r_rows(
        headers,
        rows,
        f_treat=f_treat,
        f_a=f_a,
        f_b=f_b,
        treatment_nature=treatment_nature,
        factor_a_nature=factor_a_nature,
        factor_b_nature=factor_b_nature,
        dose_map=dose_map,
        factor_a_doses=factor_a_doses,
        factor_b_doses=factor_b_doses,
        results=results,
    )
    csv_cols = write_safe_r_csv(csv_path, out_headers, out_rows, exclude_cols=("Rotulo",))
    r_lines = build_expdes_r_script_lines(
        design_code=design_code,
        target_vars=target_vars,
        csv_cols=csv_cols,
        csv_name=os.path.basename(csv_path),
        rel_dir=rel_dir or os.path.dirname(csv_path),
        f_treat=f_treat,
        f_block=f_block,
        f_row=f_row,
        f_col=f_col,
        f_a=f_a,
        f_b=f_b,
        alpha=alpha,
        treatment_nature="Quantitativo" if col_map["is_treat_quant"] else "Qualitativo",
        factor_a_nature="Quantitativo" if col_map["is_factor_a_quant"] else "Qualitativo",
        factor_b_nature="Quantitativo" if col_map["is_factor_b_quant"] else "Qualitativo",
        dose_col=col_map["treat_col"],
        dose_a_col=col_map["factor_a_col"],
        dose_b_col=col_map["factor_b_col"],
        results=results,
    )
    if os.path.dirname(r_script_path):
        os.makedirs(os.path.dirname(r_script_path), exist_ok=True)
    with open(r_script_path, "w", encoding="utf-8") as fr:
        fr.write("\n".join(r_lines) + "\n")
    return r_script_path


def _iter_result_regressions(res):
    """Itera tuplas (escopo, nivel, reg_dict) a partir de res['regression'] e res['regression_effects']."""
    if not isinstance(res, dict):
        return
    reg = res.get("regression")
    if isinstance(reg, dict) and reg.get("applicable"):
        yield "Unifatorial", "", reg

    reg_eff = res.get("regression_effects")
    if isinstance(reg_eff, dict):
        ma = reg_eff.get("main_A")
        if isinstance(ma, dict) and ma.get("applicable"):
            yield "Fator A (Principal)", "", ma
        mb = reg_eff.get("main_B")
        if isinstance(mb, dict) and mb.get("applicable"):
            yield "Fator B (Principal)", "", mb
        a_in_b = reg_eff.get("A_within_B")
        if isinstance(a_in_b, dict):
            for lvl_b, rdict in a_in_b.items():
                if isinstance(rdict, dict) and rdict.get("applicable"):
                    yield "Fator A dentro de B", str(lvl_b), rdict
        b_in_a = reg_eff.get("B_within_A")
        if isinstance(b_in_a, dict):
            for lvl_a, rdict in b_in_a.items():
                if isinstance(rdict, dict) and rdict.get("applicable"):
                    yield "Fator B dentro de A", str(lvl_a), rdict


def build_regression_xlsx_sheets(results_list):
    """Monta abas opcionais de Regressao Polinomial (ponto decimal intacto em todos os floats) para .xlsx.

    Retorna lista de tuplas (nome_aba, headers, rows):
      - 'Regressao_Polinomial': desdobramento por grau (1o, 2o, 3o) + Desvio da Regressao (Lack of Fit).
      - 'Desdobr_Quantitativo': resumo dos modelos selecionados e medias/preditos por dose (quando houver).
    """
    reg_headers = [
        "Variavel",
        "Escopo",
        "Nivel",
        "Fonte",
        "Grau",
        "GL",
        "SQ",
        "QM",
        "F",
        "p_Valor",
        "R2",
        "R2_Aj",
        "R2_Total",
        "RMSE",
        "Significativo",
        "Adequado",
        "Selecionado",
        "Equacao",
        "Tipo_Otimo",
        "Dose_Otima_x",
        "Resposta_Otima_y",
        "Otimo_Na_Faixa",
        "Unidade",
    ]
    reg_rows = []

    unfold_headers = [
        "Variavel",
        "Escopo",
        "Nivel",
        "Dose",
        "Rotulo_Dose",
        "Unidade",
        "N",
        "Media",
        "DP",
        "Predito",
        "Grau_Selecionado",
        "Equacao_Selecionada",
    ]
    unfold_rows = []
    has_unfolding = False

    for res in (results_list or []):
        if not isinstance(res, dict):
            continue
        var_name = str(res.get("variable") or res.get("var_name") or res.get("metric") or "")
        for scope_lbl, level_lbl, reg in _iter_result_regressions(res):
            if scope_lbl != "Unifatorial":
                has_unfolding = True
            unit = str(reg.get("unit") or res.get("dose_unit") or "")
            sel_deg = reg.get("selected_degree", 0)
            sel_mod = reg.get("selected_model") if isinstance(reg.get("selected_model"), dict) else None
            sel_eq = str((sel_mod or {}).get("equation_en") or "")

            for mod in (reg.get("models") or []):
                if not isinstance(mod, dict):
                    continue
                deg = mod.get("degree")
                opt = mod.get("optimum") if isinstance(mod.get("optimum"), dict) else {}
                reg_rows.append([
                    var_name,
                    scope_lbl,
                    level_lbl,
                    str(mod.get("name") or f"Grau {deg}"),
                    int(deg) if deg is not None else "",
                    mod.get("df"),
                    mod.get("sq"),
                    mod.get("qm"),
                    mod.get("f_val"),
                    mod.get("p_val"),
                    mod.get("r2"),
                    mod.get("r2_adj"),
                    mod.get("r2_total"),
                    mod.get("rmse"),
                    "Sim" if mod.get("significant") else "Nao",
                    "Sim" if mod.get("adequate") else "Nao",
                    "Sim" if (deg is not None and deg == sel_deg) else "Nao",
                    str(mod.get("equation_en") or ""),
                    str(opt.get("type") or ""),
                    opt.get("x_opt"),
                    opt.get("y_opt"),
                    ("Sim" if opt.get("in_range") else "Nao") if opt else "",
                    str(opt.get("unit") or unit),
                ])

                lof = mod.get("lack_of_fit")
                if isinstance(lof, dict):
                    reg_rows.append([
                        var_name,
                        scope_lbl,
                        level_lbl,
                        f"Desvio da Regressao (Grau {deg})",
                        int(deg) if deg is not None else "",
                        lof.get("df"),
                        lof.get("sq"),
                        lof.get("qm"),
                        lof.get("f_val"),
                        lof.get("p_val"),
                        None,
                        None,
                        None,
                        None,
                        "Sim" if (lof.get("p_val") is not None and float(lof.get("p_val")) < 0.05) else "Nao",
                        "",
                        "",
                        "",
                        "",
                        None,
                        None,
                        "",
                        unit,
                    ])

            for dm in (reg.get("dose_means") or []):
                if not isinstance(dm, dict):
                    continue
                unfold_rows.append([
                    var_name,
                    scope_lbl,
                    level_lbl,
                    dm.get("dose"),
                    str(dm.get("label") or ""),
                    unit,
                    dm.get("n"),
                    dm.get("mean"),
                    dm.get("sd"),
                    dm.get("pred"),
                    int(sel_deg) if sel_deg is not None else 0,
                    sel_eq,
                ])

    sheets = []
    if reg_rows:
        sheets.append(("Regressao_Polinomial", reg_headers, reg_rows))
    if unfold_rows and (has_unfolding or reg_rows):
        sheets.append(("Desdobr_Quantitativo", unfold_headers, unfold_rows))
    return sheets


def write_native_xlsx(
    xlsx_path,
    headers,
    rows,
    summary_headers=None,
    summary_rows=None,
    extra_sheets=None,
    results_list=None,
):
    sheets = [("Dados_Parcelas", headers, rows)]
    if summary_headers and summary_rows:
        sheets.append(("Resumo_CV", summary_headers, summary_rows))
    if extra_sheets:
        sheets.extend(extra_sheets)
    if results_list:
        sheets.extend(build_regression_xlsx_sheets(results_list))
    write_multi_sheet_xlsx(xlsx_path, sheets)
