# -*- coding: utf-8 -*-
"""Formatacao numerica pt-BR (virgula decimal) EXCLUSIVA para exibicao em relatorios PDF/HTML.

Regra do projeto (v0.42.1): CSV, XLSX, GPKG, JSON e scripts .R mantem ponto decimal.
Use estas funcoes somente na camada de apresentacao (HTML/PDF/graficos do relatorio).
"""
import math
import re

_NUM_RE = re.compile(r"(?<![\w.,])([-+\u2212]?\d+)\.(\d+)([eE][+-]?\d+)?(?![\w])")
_HTML_PROTECT_RE = re.compile(
    r"(<style\b[^>]*>.*?</style>|<script\b[^>]*>.*?</script>|<[^>]*>|https?://[^\s<>\"']+)",
    re.IGNORECASE | re.DOTALL,
)
_VERSION_PREFIX_RE = re.compile(
    r"(?:^|[\s(\[/])(?:qgis|python|gdal|qt|pyqt|scipy|numpy|schema|vers[aã]o|version|v\.)\s*$",
    re.IGNORECASE,
)


def fmt_br(value, decimals=2, default="-", thousands=False):
    """Formata numero com virgula decimal. None/NaN/inf -> `default`."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return default if value in (None, "") else str(value)
    if math.isnan(v) or math.isinf(v):
        return default
    dec = int(decimals)
    s = f"{v:,.{dec}f}" if thousands else f"{v:.{dec}f}"
    if thousands:
        s = s.replace(",", "\u0001").replace(".", ",").replace("\u0001", ".")
    else:
        s = s.replace(".", ",")
    if s.startswith("-") and not any(ch in "123456789" for ch in s):
        s = s[1:]
    return s


def fmt_p_br(p, default="-"):
    """P-valor em pt-BR: '< 0,001' para p muito pequeno, senao 3-4 casas com virgula."""
    try:
        v = float(p)
    except (TypeError, ValueError):
        return default
    if math.isnan(v):
        return default
    if v < 0.001:
        return "< 0,001"
    return fmt_br(v, 4 if v < 0.01 else 3)


def localize_decimal_text(text):
    """Troca ponto decimal por virgula em texto livre/HTML (ignora tags HTML, CSS/JS, URLs, datas, versoes e DOI).

    Converte '12.34' -> '12,34' e '1.25e-04' -> '1,25e-04'. Nao altera 'v0.42.1', 'QGIS 3.34',
    '10.5281/zenodo.24841165' (DOI), URLs, nomes de arquivo ('EXGR_261026.tif'), blocos <style>/<script>
    nem atributos de tags HTML.
    """
    if text is None:
        return text
    s = str(text)
    if "." not in s:
        return s
    parts = _HTML_PROTECT_RE.split(s)
    out = []
    for part in parts:
        if not part:
            continue
        low = part.lower()
        if (part.startswith("<") and part.endswith(">")) or low.startswith(("http://", "https://")):
            out.append(part)
            continue
        out.append(_NUM_RE.sub(_repl, part))
    return "".join(out)


def _repl(m):
    start, end = m.start(), m.end()
    src = m.string
    # protege versoes (0.42.1), IPs e numeros encadeados 1.2.3 (mas permite ponto final de frase '12.50.')
    if end < len(src) and src[end] == "." and (end + 1 < len(src) and src[end + 1].isdigit()):
        return m.group(0)
    if start > 0 and src[start - 1] == ".":
        return m.group(0)
    # protege DOI (10.5281/...) e caminhos com barra
    if end < len(src) and src[end] == "/":
        return m.group(0)
    if start > 0 and src[start - 1] in "/_":
        return m.group(0)
    # protege versoes de software/schema (QGIS 3.34, Python 3.12, Schema 1.0, Versao 0.42)
    if _VERSION_PREFIX_RE.search(src[max(0, start - 24):start]):
        return m.group(0)
    exp = m.group(3) or ""
    return f"{m.group(1)},{m.group(2)}{exp}"
