#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Validador de metadados QGIS (com checagem cruzada de versões) e empacotador oficial do GEMAP SR1 (.zip).

Uso:
    python3 scripts/build_zip.py
    python3 scripts/build_zip.py --output ../gemap_sr1_v0.30.0.zip
    python3 scripts/build_zip.py --set-repo afcorreia/gemap
"""
import argparse
import configparser
import glob
import json
import os
import py_compile
import re
import sys
import zipfile


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN_DIR = os.path.join(REPO_ROOT, "gemap_sr1")
METADATA_PATH = os.path.join(PLUGIN_DIR, "metadata.txt")

REQUIRED_METADATA_KEYS = (
    "name",
    "qgisMinimumVersion",
    "description",
    "version",
    "author",
    "email",
    "about",
    "tracker",
    "repository",
    "icon",
)


def read_metadata():
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(METADATA_PATH, encoding="utf-8")
    if "general" not in cfg:
        raise ValueError("Seção [general] ausente em gemap_sr1/metadata.txt")
    return cfg["general"]


def _validate_cross_file_versions(expected_version):
    # 1. gemap_sr1/core/version.py
    ver_py = os.path.join(PLUGIN_DIR, "core", "version.py")
    if os.path.isfile(ver_py):
        txt = open(ver_py, "r", encoding="utf-8").read()
        m = re.search(r'PLUGIN_VERSION\s*=\s*"([^"]+)"', txt)
        if not m or m.group(1).strip() != expected_version:
            found = m.group(1) if m else "ausente"
            raise ValueError(
                f"Divergência de versão em gemap_sr1/core/version.py ({found} != {expected_version})."
            )

    # 2. CITATION.cff
    cff_path = os.path.join(REPO_ROOT, "CITATION.cff")
    if os.path.isfile(cff_path):
        txt = open(cff_path, "r", encoding="utf-8").read()
        m = re.search(r'^version:\s*"?([^"\n]+)"?', txt, flags=re.MULTILINE)
        if not m or m.group(1).strip() != expected_version:
            found = m.group(1) if m else "ausente"
            raise ValueError(f"Divergência de versão em CITATION.cff ({found} != {expected_version}).")

    # 3. .zenodo.json
    zen_path = os.path.join(REPO_ROOT, ".zenodo.json")
    if os.path.isfile(zen_path):
        with open(zen_path, "r", encoding="utf-8") as fh:
            zdata = json.load(fh)
        if str(zdata.get("version", "")).strip() != expected_version:
            raise ValueError(
                f"Divergência de versão em .zenodo.json ({zdata.get('version')} != {expected_version})."
            )


def validate_plugin():
    meta = read_metadata()
    missing = [k for k in REQUIRED_METADATA_KEYS if not meta.get(k, "").strip()]
    if missing:
        raise ValueError(f"Campos obrigatórios ausentes em metadata.txt: {', '.join(missing)}")

    version = meta["version"].strip()
    _validate_cross_file_versions(version)

    lic_path = os.path.join(PLUGIN_DIR, "LICENSE")
    if not os.path.isfile(lic_path):
        raise ValueError("Arquivo gemap_sr1/LICENSE não encontrado (obrigatório para plugins.qgis.org).")

    icon_rel = meta["icon"].strip()
    icon_path = os.path.join(PLUGIN_DIR, icon_rel)
    if not os.path.isfile(icon_path):
        raise ValueError(f"Ícone declarado em metadata.txt não encontrado: {icon_path}")

    py_files = sorted(glob.glob(os.path.join(PLUGIN_DIR, "**", "*.py"), recursive=True))
    for pyf in py_files:
        py_compile.compile(pyf, doraise=True)

    return meta, len(py_files)


def update_repo_slug(new_slug):
    slug = str(new_slug).strip().strip("/")
    if not re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", slug):
        raise ValueError(f"Formato inválido de repositório '{slug}'. Use 'usuario/repositorio'.")

    meta = read_metadata()
    cur_repo = meta.get("repository", "").strip()
    m = re.search(r"https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)", cur_repo)
    if not m:
        raise ValueError(f"Não foi possível identificar o slug GitHub atual em metadata.txt ({cur_repo}).")
    old_slug = m.group(1)
    if old_slug == slug:
        print(f"Repositório já está configurado como '{slug}'.")
        return

    targets = [
        METADATA_PATH,
        os.path.join(REPO_ROOT, "CITATION.cff"),
        os.path.join(REPO_ROOT, "README.md"),
        os.path.join(REPO_ROOT, ".zenodo.json"),
    ]
    for path in targets:
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as fh:
                txt = fh.read()
            new_txt = txt.replace(f"https://github.com/{old_slug}", f"https://github.com/{slug}")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(new_txt)
            print(f"Atualizado: {os.path.relpath(path, REPO_ROOT)} ({old_slug} -> {slug})")


def build_zip(out_zip_path=None):
    meta, n_py = validate_plugin()
    version = meta["version"].strip()
    if not out_zip_path:
        dist_dir = os.path.join(REPO_ROOT, "dist")
        os.makedirs(dist_dir, exist_ok=True)
        out_zip_path = os.path.join(dist_dir, f"gemap_sr1_v{version}.zip")
    else:
        os.makedirs(os.path.dirname(os.path.abspath(out_zip_path)), exist_ok=True)

    count_files = 0
    with zipfile.ZipFile(out_zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for root, dirs, files in os.walk(PLUGIN_DIR):
            dirs[:] = sorted(d for d in dirs if d != "__pycache__" and not d.startswith("."))
            for fn in sorted(files):
                if fn.endswith((".pyc", ".pyo")) or fn.startswith("."):
                    continue
                full_path = os.path.join(root, fn)
                arc_name = os.path.relpath(full_path, REPO_ROOT)
                zf.write(full_path, arc_name)
                count_files += 1

    size_b = os.path.getsize(out_zip_path)
    print(f"Validação OK (v{version} consistente em metadata/version/CITATION/zenodo; {n_py} arquivos .py compilados).")
    print(f"Pacote gerado: {out_zip_path} ({count_files} arquivos, {size_b} bytes)")
    return out_zip_path


def main():
    parser = argparse.ArgumentParser(description="Valida e empacota o complemento QGIS GEMAP SR1.")
    parser.add_argument("--output", "-o", default=None, help="Caminho de saída do arquivo .zip.")
    parser.add_argument("--set-repo", default=None, help="Altera o slug GitHub (ex.: afcorreia/gemap) em metadata.txt, CITATION.cff, .zenodo.json e README.md.")
    args = parser.parse_args()

    if args.set_repo:
        update_repo_slug(args.set_repo)
    build_zip(args.output)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        sys.exit(1)
