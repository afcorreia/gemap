# -*- coding: utf-8 -*-
import ast
import builtins
import csv
import glob
import math
import os
import sys
import xml.etree.ElementTree as ET
import zipfile
import numpy as np
import pytest
from osgeo import gdal, ogr, osr

WORKSPACE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN_DIR = os.path.join(WORKSPACE, "gemap_sr1")
if WORKSPACE not in sys.path:
    sys.path.insert(0, WORKSPACE)

from gemap_sr1.core.band_stacker import (
    build_aligned_multiband_vrt,
    discover_bands_in_source,
    extract_date_ddmmaa_from_text,
    read_scl_valid_mask,
    transform_bbox_traditional,
)
from gemap_sr1.core.exporters import (
    r_escape_string,
    r_quote_col,
    sanitize_filename_token,
    write_multi_sheet_xlsx,
    write_safe_r_csv,
)
from gemap_sr1.core.input_inspector import (
    format_inspection_html,
    inspect_inputs,
)
from gemap_sr1.core.layer_group_ops import (
    iter_vector_sublayers_from_path,
    prepare_execution_subdirs,
    prepare_reports_dir,
    resolve_unlocked_gpkg_path,
)
from gemap_sr1.core.raster_ops import (
    calc_idx,
    classify_std_sieve,
    detect_and_count_weeds,
    infer_metric_name_from_layer,
    normalize_img_date_ddmmaa,
    normalize_raw_bands,
    parse_layer_index_and_date,
    resolve_agronomic_profile_defaults,
    resolve_sensor_band_mapping,
    save_geotiff,
)
from gemap_sr1.core.stats_ops import (
    _assign_pairwise_letters,
    run_anova_and_tukey,
    run_between_fields_analysis,
    run_time_series_analysis,
    run_within_field_analysis,
)
from gemap_sr1.core.workflow_specs import (
    get_compatible_indices,
    resolve_allowed_dock_options,
    resolve_workflow_context,
)


@pytest.fixture(scope="session")
def qgis_app():
    try:
        from qgis.core import QgsApplication
    except ImportError:
        pytest.skip("QGIS Python environment not on PYTHONPATH")
    qgs = QgsApplication.instance()
    created = False
    if qgs is None:
        qgs = QgsApplication([], False)
        qgs.initQgis()
        created = True
    try:
        from processing.core.Processing import Processing
        Processing.initialize()
    except Exception:
        pass
    yield qgs
    if created:
        qgs.exitQgis()


def _collect_defined_names_with_lambdas(tree):
    defined = set(dir(builtins)) | {"__file__", "__name__"}
    lambda_params = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                defined.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defined.add(node.name)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for arg in node.args.posonlyargs + node.args.args + node.args.kwonlyargs:
                    defined.add(arg.arg)
                if node.args.vararg:
                    defined.add(node.args.vararg.arg)
                if node.args.kwarg:
                    defined.add(node.args.kwarg.arg)
        elif isinstance(node, ast.Lambda):
            for arg in node.args.posonlyargs + node.args.args + node.args.kwonlyargs:
                lambda_params.add(arg.arg)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            defined.add(node.id)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            defined.add(node.name)
    return defined | lambda_params


def _write_test_tif(path, arr_or_bands, gt, epsg=32721, dtype=gdal.GDT_Float32, nodata=None):
    bands = arr_or_bands if isinstance(arr_or_bands, list) else [arr_or_bands]
    rows, cols = bands[0].shape
    ds = gdal.GetDriverByName("GTiff").Create(str(path), cols, rows, len(bands), dtype)
    if gt is not None:
        ds.SetGeoTransform(gt)
    if epsg is not None:
        srs = osr.SpatialReference()
        srs.ImportFromEPSG(int(epsg))
        if hasattr(osr, "OAMS_TRADITIONAL_GIS_ORDER"):
            srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        ds.SetProjection(srs.ExportToWkt())
    for i, b_arr in enumerate(bands, start=1):
        b = ds.GetRasterBand(i)
        if nodata is not None:
            b.SetNoDataValue(nodata)
        b.WriteArray(b_arr)
    ds.FlushCache()
    ds = None


def _write_test_polygon_gpkg(path, rects, epsg=32721, layer_name="parcelas", append=False):
    drv = ogr.GetDriverByName("GPKG")
    path_s = str(path)
    if append and os.path.exists(path_s):
        ds = drv.Open(path_s, 1)
    else:
        if os.path.exists(path_s):
            drv.DeleteDataSource(path_s)
        ds = drv.CreateDataSource(path_s)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(int(epsg))
    if hasattr(osr, "OAMS_TRADITIONAL_GIS_ORDER"):
        srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    lyr = ds.CreateLayer(layer_name, srs, ogr.wkbPolygon)
    lyr.CreateField(ogr.FieldDefn("Plot_ID", ogr.OFTInteger))
    for idx, (x0, y0, x1, y1) in enumerate(rects, start=1):
        ring = ogr.Geometry(ogr.wkbLinearRing)
        ring.AddPoint(x0, y0)
        ring.AddPoint(x1, y0)
        ring.AddPoint(x1, y1)
        ring.AddPoint(x0, y1)
        ring.AddPoint(x0, y0)
        poly = ogr.Geometry(ogr.wkbPolygon)
        poly.AddGeometry(ring)
        ft = ogr.Feature(lyr.GetLayerDefn())
        ft.SetField("Plot_ID", idx)
        ft.SetGeometry(poly)
        lyr.CreateFeature(ft)
    ds = None


# ---------------------------------------------------------------------------
# Testes herdados da v0.21.0 + integridade estática QGIS 3.34+/4.x
# ---------------------------------------------------------------------------

def test_static_ast_no_undefined_names_and_qgis4_clean():
    py_files = sorted(glob.glob(os.path.join(PLUGIN_DIR, "**", "*.py"), recursive=True))
    assert len(py_files) >= 24
    for path in py_files:
        with open(path, "r", encoding="utf-8") as f:
            src = f.read()
        tree = ast.parse(src, filename=path)
        allowed = _collect_defined_names_with_lambdas(tree)
        pkg_parts = os.path.relpath(os.path.dirname(path), WORKSPACE).split(os.sep)
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                assert node.id in allowed, f"Undefined symbol '{node.id}' in {path}:{node.lineno}"
            elif isinstance(node, ast.ImportFrom) and node.level > 0:
                up = node.level - 1
                anchor = pkg_parts[:-up] if up > 0 else pkg_parts
                target_parts = anchor + (node.module.split(".") if node.module else [])
                t_file = os.path.join(WORKSPACE, *target_parts) + ".py"
                t_pkg = os.path.join(WORKSPACE, *target_parts, "__init__.py")
                assert os.path.exists(t_file) or os.path.exists(t_pkg), (
                    f"Broken relative import in {path}:{node.lineno} -> {'.'.join(target_parts)}"
                )

        rel = os.path.relpath(path, PLUGIN_DIR)
        if rel != os.path.join("core", "qt_compat.py"):
            assert "QVariant." not in src, f"Legacy QVariant enum found in {rel}"
            assert "QgsWkbTypes." not in src, f"Legacy QgsWkbTypes enum found in {rel}"
            assert "QgsVectorFileWriter(" not in src, f"Removed QGIS 4 constructor QgsVectorFileWriter(...) found in {rel}"
            assert "doc.print(" not in src, f"Direct doc.print(...) without PyQt5/6 shim found in {rel}"

    assert os.path.exists(os.path.join(PLUGIN_DIR, "resources", "icon.png"))


def test_sentinel2_and_16bit_uniform_radiometric_normalization():
    R_raw = np.array([[400.0, 650.0], [500.0, 600.0]], dtype=np.float32)
    NIR_raw = np.array([[3800.0, 4800.0], [4200.0, 4500.0]], dtype=np.float32)
    raw = {"R": R_raw, "G": R_raw, "B": None, "NIR": NIR_raw, "RE": None}
    dtypes = {"R": gdal.GDT_UInt16, "G": gdal.GDT_UInt16, "NIR": gdal.GDT_UInt16}

    norm_s2, scale_s2 = normalize_raw_bands(raw, dtypes, sensor_preset=2, has_alpha_mask=False)
    assert scale_s2 == 10000.0
    ndvi = calc_idx("NDVI", norm_s2["R"], norm_s2["G"], norm_s2["B"], norm_s2["NIR"], norm_s2["RE"])
    expected_00 = (0.38 - 0.04) / (0.38 + 0.04 + 1e-7)
    assert math.isclose(float(ndvi[0, 0]), expected_00, rel_tol=1e-4)

    norm_ms, scale_ms = normalize_raw_bands(raw, dtypes, sensor_preset=1, has_alpha_mask=False)
    assert scale_ms == 10000.0
    osavi = calc_idx("OSAVI", norm_ms["R"], norm_ms["G"], None, norm_ms["NIR"], None)
    exp_osavi_00 = 1.16 * (0.38 - 0.04) / (0.38 + 0.04 + 0.16 + 1e-7)
    assert math.isclose(float(osavi[0, 0]), exp_osavi_00, rel_tol=1e-4)


def test_dark_single_band_zero_preserved_while_all_zero_border_masked():
    R = np.array([[0.0, 20.0]], dtype=np.float32)
    G = np.array([[0.0, 80.0]], dtype=np.float32)
    B = np.array([[0.0, 0.0]], dtype=np.float32)
    norm, sc = normalize_raw_bands(
        {"R": R, "G": G, "B": B},
        {"R": gdal.GDT_Byte, "G": gdal.GDT_Byte, "B": gdal.GDT_Byte},
        sensor_preset=0,
        has_alpha_mask=False,
    )
    assert sc == 255.0
    assert np.isnan(norm["R"][0, 0]) and np.isnan(norm["G"][0, 0]) and np.isnan(norm["B"][0, 0])
    assert np.isfinite(norm["R"][0, 1]) and np.isfinite(norm["G"][0, 1]) and norm["B"][0, 1] == 0.0


def test_agronomic_profiles_and_metashape_band_order():
    p1_rgb = resolve_agronomic_profile_defaults(1, 0)
    p2_ms = resolve_agronomic_profile_defaults(2, 1)
    p3_ms = resolve_agronomic_profile_defaults(3, 1)
    p5_s2 = resolve_agronomic_profile_defaults(5, 0)
    p6_cas = resolve_agronomic_profile_defaults(6, 0)

    assert p1_rgb["indices"] == ["EXGR", "GLI"] and p1_rgb["remove_soil"] is True
    assert p2_ms["indices"] == ["NDVI", "GNDVI", "NDRE"] and p2_ms["remove_soil"] is False
    assert "NDRE" in p3_ms["indices"] and "CIRE" in p3_ms["indices"]
    assert p5_s2["sensor_preset"] == 2 and p5_s2["filter_mode"] == 3
    assert p6_cas["sieve_pixels"] == 15 and p6_cas["remove_soil"] is True
    assert resolve_sensor_band_mapping(3) == (3, 2, 1, 7, 5)


def test_classify_std_sieve_and_weeds_gdal(tmp_path):
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(31981)
    ref_tif = str(tmp_path / "ref.tif")
    ds = gdal.GetDriverByName("GTiff").Create(ref_tif, 20, 20, 1, gdal.GDT_Float32)
    ds.SetGeoTransform((300000.0, 0.05, 0.0, 7200000.0, 0.0, -0.05))
    ds.SetProjection(srs.ExportToWkt())
    arr = np.linspace(0.1, 0.9, 400, dtype=np.float32).reshape(20, 20)
    save_geotiff(ref_tif, arr, ds)

    cls_man, _, _, _, _ = classify_std_sieve(
        arr, k_std=0.5, fmode=3, m_sz=3, s_px=2, ref_ds=ds, out_tif=None, manual_bounds=(0.25, 0.75)
    )
    assert np.all(cls_man[arr < 0.25] == 1)
    assert np.all(cls_man[(arr >= 0.25) & (arr <= 0.75)] == 2)
    assert np.all(cls_man[arr > 0.75] == 3)

    veg_mask = np.ones((20, 20), dtype=bool)
    arr_w = np.full((20, 20), 0.20, dtype=np.float32)
    arr_w[5:9, 5:9] = 0.85
    out_gpkg = str(tmp_path / "Focos_Daninhas_021226.gpkg")
    w_mask, gpkg_p = detect_and_count_weeds(arr_w, veg_mask, ds, out_gpkg, min_cm2=50.0, max_m2=2.0, ctx=None, fb=None)
    ds = None
    assert os.path.exists(gpkg_p)
    assert int(np.sum(w_mask)) == 16
    leftovers = [fn for fn in os.listdir(tmp_path) if "_tmp_" in fn]
    assert leftovers == []


def test_time_series_distinct_per_date_summary_and_aacvv():
    series_items = [
        {
            "date": "011026",
            "date_label": "01/10/26",
            "records": [
                {"Plot_ID": 1, "Tratamento": "T1", "Bloco": "B1", "OSAVI_Med": 0.20},
                {"Plot_ID": 2, "Tratamento": "T1", "Bloco": "B2", "OSAVI_Med": 0.22},
                {"Plot_ID": 3, "Tratamento": "T2", "Bloco": "B1", "OSAVI_Med": 0.30},
                {"Plot_ID": 4, "Tratamento": "T2", "Bloco": "B2", "OSAVI_Med": 0.32},
            ],
        },
        {
            "date": "111026",
            "date_label": "11/10/26",
            "records": [
                {"Plot_ID": 1, "Tratamento": "T1", "Bloco": "B1", "OSAVI_Med": 0.40},
                {"Plot_ID": 2, "Tratamento": "T1", "Bloco": "B2", "OSAVI_Med": 0.42},
                {"Plot_ID": 3, "Tratamento": "T2", "Bloco": "B1", "OSAVI_Med": 0.60},
                {"Plot_ID": 4, "Tratamento": "T2", "Bloco": "B2", "OSAVI_Med": 0.62},
            ],
        },
        {
            "date": "211026",
            "date_label": "21/10/26",
            "records": [
                {"Plot_ID": 1, "Tratamento": "T1", "Bloco": "B1", "OSAVI_Med": 0.55},
                {"Plot_ID": 2, "Tratamento": "T1", "Bloco": "B2", "OSAVI_Med": 0.57},
                {"Plot_ID": 3, "Tratamento": "T2", "Bloco": "B1", "OSAVI_Med": 0.85},
                {"Plot_ID": 4, "Tratamento": "T2", "Bloco": "B2", "OSAVI_Med": 0.87},
            ],
        },
    ]
    res = run_time_series_analysis(series_items, "OSAVI_Med", id_col="Plot_ID", treat_col="Tratamento", block_col="Bloco", design_mode=1)
    assert res is not None
    means = [d["mean"] for d in res["date_summary"]]
    assert math.isclose(means[0], 0.26, rel_tol=1e-5)
    assert math.isclose(means[1], 0.51, rel_tol=1e-5)
    assert math.isclose(means[2], 0.71, rel_tol=1e-5)
    assert res["n_units"] == 4
    assert res["global_p"] < 0.05
    u1 = [u for u in res["unit_metrics"] if u["unit_id"] == "1"][0]
    assert math.isclose(u1["aacvv"], 7.75, rel_tol=1e-5)
    assert res["aacvv_anova"] is not None
    assert res["aacvv_anova"]["letters"]["T2"] == "a"
    assert res["aacvv_anova"]["letters"]["T1"] == "b"


def test_dbc_balanced_and_unbalanced_anova_plus_piepho_letters():
    records = [
        {"Tratamento": "T1", "Bloco": "B1", "Y": 10.2},
        {"Tratamento": "T1", "Bloco": "B2", "Y": 11.8},
        {"Tratamento": "T1", "Bloco": "B3", "Y": 11.0},
        {"Tratamento": "T2", "Bloco": "B1", "Y": 19.8},
        {"Tratamento": "T2", "Bloco": "B2", "Y": 22.3},
        {"Tratamento": "T2", "Bloco": "B3", "Y": 20.9},
        {"Tratamento": "T3", "Bloco": "B1", "Y": 10.4},
        {"Tratamento": "T3", "Bloco": "B2", "Y": 12.6},
        {"Tratamento": "T3", "Bloco": "B3", "Y": 11.5},
    ]
    res_bal = run_anova_and_tukey(records, "Y", "Tratamento", "Bloco", design_mode=1)
    assert res_bal["design"] == "DBC"
    assert res_bal["p_treat"] < 0.001
    assert res_bal["letters"]["T2"] == "a"
    assert res_bal["letters"]["T3"] == "b"
    assert res_bal["letters"]["T1"] == "b"

    zero_err = [
        {"Tratamento": "T1", "Bloco": "B1", "Y": 10.0},
        {"Tratamento": "T1", "Bloco": "B2", "Y": 12.0},
        {"Tratamento": "T2", "Bloco": "B1", "Y": 20.0},
        {"Tratamento": "T2", "Bloco": "B2", "Y": 22.0},
    ]
    res_z = run_anova_and_tukey(zero_err, "Y", "Tratamento", "Bloco", design_mode=1)
    assert res_z["letters"]["T2"] == "a" and res_z["letters"]["T1"] == "b"

    unbal = records[:-1]
    res_unbal = run_anova_and_tukey(unbal, "Y", "Tratamento", "Bloco", design_mode=1)
    assert res_unbal is not None
    assert res_unbal["df_err"] == 3
    assert res_unbal["ss_err"] >= 0.0
    assert res_unbal["letters"]["T2"] == "a"

    groups = ["G1", "G2", "G3", "G4"]
    sig = {("G1", "G2"), ("G1", "G3"), ("G1", "G4"), ("G2", "G3")}
    lets = _assign_pairwise_letters(groups, sig)
    assert lets["G1"] == "a" and lets["G2"] == "b" and lets["G3"] == "c" and lets["G4"] == "bc"


def test_safe_csv_and_r_injection_and_xlsx_export(tmp_path):
    csv_file = str(tmp_path / "dados.csv")
    headers = ["Plot_ID", "Tratamento", "OSAVI_Med", "Delta", "Rotulo"]
    rows = [
        [1, "=CMD|' /C calc'!A0", 0.5432, -0.125, "[OSAVI]\nAlto: 40,0%\nMedio: 60,0%"],
        [2, "Dose < 50; kg", 0.6123, -0.050, "[OSAVI]\nAlto: 70,0%\nMedio: 30,0%"],
    ]
    out_cols = write_safe_r_csv(csv_file, headers, rows, exclude_cols=("Rotulo",))
    assert "Rotulo" not in out_cols

    with open(csv_file, "r", encoding="utf-8") as fh:
        parsed = list(csv.reader(fh, delimiter=";"))
    assert len(parsed) == 3
    assert parsed[1][1].startswith("'=CMD")
    assert parsed[1][3] == "-0.125"
    assert parsed[2][1] == "Dose < 50; kg"

    idx_mal, dt_mal = parse_layer_index_and_date('OSAVI", system("id")); #_021226.gpkg')
    assert '"' not in idx_mal and ";" not in idx_mal and dt_mal == "021226"
    assert '"' not in r_escape_string('C:\\pasta\\teste"malicioso').replace('\\"', "")
    assert "\n" not in r_quote_col("Col\nInjected`x")
    assert "/" not in sanitize_filename_token("../../etc/passwd")

    xlsx_file = str(tmp_path / "relatorio.xlsx")
    write_multi_sheet_xlsx(
        xlsx_file,
        [
            ("Aba_Muito_Longa_Com_Mais_De_31_Caracteres_1", headers, rows),
            ("Aba_Muito_Longa_Com_Mais_De_31_Caracteres_2", headers, rows),
        ],
    )
    with zipfile.ZipFile(xlsx_file, "r") as zf:
        for member in zf.namelist():
            if member.endswith(".xml") or member.endswith(".rels"):
                ET.fromstring(zf.read(member))


def test_within_and_between_fields_stats():
    recs = [
        {"Talhao": "T_Norte", "OSAVI_Med": 0.72},
        {"Talhao": "T_Norte", "OSAVI_Med": 0.75},
        {"Talhao": "T_Norte", "OSAVI_Med": 0.74},
        {"Talhao": "T_Sul", "OSAVI_Med": 0.41},
        {"Talhao": "T_Sul", "OSAVI_Med": 0.43},
        {"Talhao": "T_Sul", "OSAVI_Med": 0.40},
    ]
    w_res = run_within_field_analysis(recs[:3], "OSAVI_Med", [100, 110, 120], [200, 200, 200], field_label="T_Norte")
    assert w_res["N"] == 3 and w_res["iud_pct"] > 90.0
    b_res = run_between_fields_analysis(recs, "OSAVI_Med", "Talhao")
    assert b_res["k"] == 2 and b_res["global_p"] < 0.05
    assert b_res["letters"]["T_Norte"] == "a" and b_res["letters"]["T_Sul"] == "b"
    assert normalize_img_date_ddmmaa("02/12/2026") == "021226"
    assert normalize_img_date_ddmmaa("2026-12-02") == "021226"


# ---------------------------------------------------------------------------
# Novos testes v0.22.0: band_stacker, input_inspector, layer_group_ops e BOA/SCL
# ---------------------------------------------------------------------------

def _create_synthetic_sentinel2_safe(base_dir):
    safe_dir = base_dir / "S2A_MSIL2A_20261125T134211_N0509_R124_T21JYM_20261125T170000.SAFE"
    r10_dir = safe_dir / "GRANULE" / "L2A_T21JYM" / "IMG_DATA" / "R10m"
    r20_dir = safe_dir / "GRANULE" / "L2A_T21JYM" / "IMG_DATA" / "R20m"
    r10_dir.mkdir(parents=True)
    r20_dir.mkdir(parents=True)

    mtd_xml = """<?xml version="1.0" encoding="UTF-8"?>
<n1:Level-2A_User_Product xmlns:n1="https://psd-14.sentinel2.eo.esa.int/PSD/User_Product_Level-2A.xsd">
  <n1:General_Info>
    <Product_Image_Characteristics>
      <QUANTIFICATION_VALUES_LIST>
        <BOA_QUANTIFICATION_VALUE unit="none">10000</BOA_QUANTIFICATION_VALUE>
      </QUANTIFICATION_VALUES_LIST>
      <BOA_ADD_OFFSET_VALUES_LIST>
        <BOA_ADD_OFFSET band_id="3">-1000</BOA_ADD_OFFSET>
      </BOA_ADD_OFFSET_VALUES_LIST>
    </Product_Image_Characteristics>
  </n1:General_Info>
</n1:Level-2A_User_Product>
"""
    (safe_dir / "MTD_MSIL2A.xml").write_text(mtd_xml, encoding="utf-8")

    gt10 = (780000.0, 10.0, 0.0, 7280000.0, 0.0, -10.0)
    gt20 = (780000.0, 20.0, 0.0, 7280000.0, 0.0, -20.0)

    b02 = np.full((20, 20), 1300, dtype=np.uint16)
    b03 = np.full((20, 20), 1600, dtype=np.uint16)
    b04 = np.full((20, 20), 1400, dtype=np.uint16)
    b08 = np.full((20, 20), 5000, dtype=np.uint16)
    # Canto (0,0) = NoData (DN=0 em todas as bandas); pixel (1,1) escuro (950 -> 950-1000=-50 -> clamp 1.0)
    b02[0, 0] = b03[0, 0] = b04[0, 0] = b08[0, 0] = 0
    b04[1, 1] = 950

    b05 = np.full((10, 10), 2800, dtype=np.uint16)
    scl = np.full((10, 10), 4, dtype=np.uint8)  # 4 = vegetação válida
    scl[0:3, 7:10] = 9  # 9% nuvem alta (3x3 em 10x10)
    scl[3:5, 7:10] = 3  # +6% sombra de nuvem => 15% inválido

    _write_test_tif(r10_dir / "T21JYM_20261125T134211_B02_10m.tif", b02, gt10, epsg=32721, dtype=gdal.GDT_UInt16, nodata=0)
    _write_test_tif(r10_dir / "T21JYM_20261125T134211_B03_10m.tif", b03, gt10, epsg=32721, dtype=gdal.GDT_UInt16, nodata=0)
    _write_test_tif(r10_dir / "T21JYM_20261125T134211_B04_10m.tif", b04, gt10, epsg=32721, dtype=gdal.GDT_UInt16, nodata=0)
    _write_test_tif(r10_dir / "T21JYM_20261125T134211_B08_10m.tif", b08, gt10, epsg=32721, dtype=gdal.GDT_UInt16, nodata=0)
    _write_test_tif(r20_dir / "T21JYM_20261125T134211_B05_20m.tif", b05, gt20, epsg=32721, dtype=gdal.GDT_UInt16, nodata=0)
    _write_test_tif(r20_dir / "T21JYM_20261125T134211_SCL_20m.tif", scl, gt20, epsg=32721, dtype=gdal.GDT_Byte, nodata=0)
    return safe_dir


def test_band_stacker_sentinel2_safe_zip_vrt_boa_and_scl(tmp_path):
    safe_dir = _create_synthetic_sentinel2_safe(tmp_path)
    disc = discover_bands_in_source(str(safe_dir))
    assert disc["is_sentinel2"] is True
    assert disc["detected_date"] == "251126"
    assert disc["boa_offset_xml"] == -1000.0
    assert set(k for k, v in disc["bands"].items() if v) == {"R", "G", "B", "NIR", "RE", "SCL"}

    # Empilhamento VRT em resolução mais alta (10m) com NearestNeighbour
    vrt_ws = tmp_path / "vrt_safe"
    vrt_ws.mkdir()
    vrt_path, slot_map, scl_vrt = build_aligned_multiband_vrt(disc, str(vrt_ws))
    assert os.path.exists(vrt_path) and os.path.exists(scl_vrt)
    vds = gdal.Open(vrt_path)
    assert vds.RasterXSize == 20 and vds.RasterYSize == 20 and vds.RasterCount == 5
    assert math.isclose(abs(vds.GetGeoTransform()[1]), 10.0, rel_tol=1e-6)

    raw_b = {}
    dt_b = {}
    for k in ("R", "G", "B", "NIR", "RE"):
        b = vds.GetRasterBand(slot_map[k])
        arr = b.ReadAsArray().astype(np.float32)
        nd = b.GetNoDataValue()
        if nd is not None:
            arr = np.where(arr == nd, np.nan, arr)
        raw_b[k] = arr
        dt_b[k] = b.DataType
    vds = None

    # Normalização com compensação BOA -1000: DN=0 vira NaN, DN=950 faz clamp para 0.0001 (sem pico espúrio)
    norm_b, sc = normalize_raw_bands(raw_b, dt_b, sensor_preset=2, has_alpha_mask=False, boa_offset=-1000.0, boa_offset_mode=0)
    assert sc == 10000.0
    assert np.isnan(norm_b["R"][0, 0])
    assert math.isclose(float(norm_b["R"][1, 1]), 0.0001, rel_tol=1e-4)
    assert math.isclose(float(norm_b["R"][5, 5]), 0.04, rel_tol=1e-4)
    assert math.isclose(float(norm_b["NIR"][5, 5]), 0.40, rel_tol=1e-4)
    ndvi = calc_idx("NDVI", norm_b["R"], norm_b["G"], norm_b["B"], norm_b["NIR"], norm_b["RE"])
    assert math.isclose(float(ndvi[5, 5]), (0.40 - 0.04) / (0.40 + 0.04), rel_tol=1e-4)
    assert float(ndvi[1, 1]) <= 1.0

    # Máscara de nuvens SCL alinhada a 20x20
    scl_valid, cloud_pct = read_scl_valid_mask(scl_vrt, target_shape=(20, 20))
    assert scl_valid.shape == (20, 20)
    assert math.isclose(cloud_pct, 15.0, rel_tol=1e-3)
    assert bool(scl_valid[0, 18]) is False  # nuvem (classe 9)
    assert bool(scl_valid[7, 18]) is False  # sombra (classe 3)
    assert bool(scl_valid[10, 5]) is True   # vegetação (classe 4)

    # Recorte por ROI diretamente no BuildVRT
    roi_ws = tmp_path / "vrt_roi"
    roi_ws.mkdir()
    vrt_roi, _, _ = build_aligned_multiband_vrt(disc, str(roi_ws), roi_bounds_ref=(780020.0, 7279880.0, 780120.0, 7279980.0))
    rds = gdal.Open(vrt_roi)
    assert rds.RasterXSize == 10 and rds.RasterYSize == 10
    rds = None

    # Testa leitura direta de arquivo .zip Copernicus via /vsizip/ sem descompactar
    zip_path = tmp_path / "copernicus_s2_20261125.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as zf:
        for root, _, files in os.walk(safe_dir):
            for fn in files:
                fp = os.path.join(root, fn)
                arc = os.path.relpath(fp, tmp_path)
                zf.write(fp, arc)

    disc_zip = discover_bands_in_source(str(zip_path))
    assert disc_zip["is_sentinel2"] is True
    assert disc_zip["detected_date"] == "251126"
    assert disc_zip["boa_offset_xml"] == -1000.0
    assert disc_zip["bands"]["R"].startswith("/vsizip/")
    zip_ws = tmp_path / "vrt_zip"
    zip_ws.mkdir()
    zvrt, zslots, zscl = build_aligned_multiband_vrt(disc_zip, str(zip_ws))
    zds = gdal.Open(zvrt)
    assert zds is not None and zds.RasterXSize == 20 and zds.RasterYSize == 20
    assert math.isclose(float(zds.GetRasterBand(zslots["NIR"]).ReadAsArray()[5, 5]), 5000.0)
    zds = None
    assert extract_date_ddmmaa_from_text("S2B_20260415T133219_B04.jp2") == "150426"


def test_input_inspector_preflight_blocks_and_auto_adjustments(tmp_path):
    # 1. Raster sem georreferenciamento (sem SRC e GeoTransform padrão) -> BLOQUEIO
    raw_jpg = tmp_path / "foto_sem_georef.tif"
    _write_test_tif(raw_jpg, np.full((32, 32), 120, dtype=np.uint8), gt=None, epsg=None, dtype=gdal.GDT_Byte)
    rep_nogeo = inspect_inputs(str(raw_jpg), input_mode="multiband")
    assert rep_nogeo["status"] == "error"
    assert any(it["category"] == "SRC" and it["level"] == "error" for it in rep_nogeo["issues"])

    # 2. Falso índice visual RGB 8-bit 3 bandas no modo precomputed_index -> BLOQUEIO
    gt_uav = (780000.0, 0.05, 0.0, 7280000.0, 0.0, -0.05)
    fake_rgb = tmp_path / "NDVI_colorido_rgb.tif"
    r_ch = np.full((40, 40), 180, dtype=np.uint8)
    g_ch = np.full((40, 40), 210, dtype=np.uint8)
    b_ch = np.full((40, 40), 40, dtype=np.uint8)
    _write_test_tif(fake_rgb, [r_ch, g_ch, b_ch], gt=gt_uav, epsg=32721, dtype=gdal.GDT_Byte)
    rep_fake = inspect_inputs(str(fake_rgb), input_mode="precomputed_index")
    assert rep_fake["status"] == "error"
    assert any(it["category"] == "Radiometria" and it["level"] == "error" for it in rep_fake["issues"])

    # 3. Índice analítico válido Float32 1 banda -> OK + inferência de nome
    real_ndvi = tmp_path / "Mapa_NDVI_251126.tif"
    _write_test_tif(real_ndvi, np.linspace(0.2, 0.85, 1600, dtype=np.float32).reshape(40, 40), gt=gt_uav, epsg=32721, dtype=gdal.GDT_Float32)
    rep_ok = inspect_inputs(str(real_ndvi), input_mode="precomputed_index")
    assert rep_ok["status"] == "ok"
    assert infer_metric_name_from_layer(str(real_ndvi)) == "NDVI"

    # 4. Termal 8-bit -> BLOQUEIO; Termal Centikelvin UInt16 -> auto-detecta modo 1; Termal °C Float32 -> modo 0
    th_8bit = tmp_path / "termal_paleta_8bit.tif"
    _write_test_tif(th_8bit, np.full((32, 32), 140, dtype=np.uint8), gt=gt_uav, epsg=32721, dtype=gdal.GDT_Byte)
    assert inspect_inputs(str(th_8bit), input_mode="thermal")["status"] == "error"

    th_ck = tmp_path / "termal_ck.tif"
    _write_test_tif(th_ck, np.full((32, 32), 29815, dtype=np.uint16), gt=gt_uav, epsg=32721, dtype=gdal.GDT_UInt16)
    rep_ck = inspect_inputs(str(th_ck), input_mode="thermal")
    assert rep_ck["status"] != "error"
    assert rep_ck["auto_adjustments"]["thermal_conversion_mode"] == 1

    th_c = tmp_path / "termal_celsius.tif"
    _write_test_tif(th_c, np.full((32, 32), 29.4, dtype=np.float32), gt=gt_uav, epsg=32721, dtype=gdal.GDT_Float32)
    rep_c = inspect_inputs(str(th_c), input_mode="thermal")
    assert rep_c["status"] != "error"
    assert rep_c["auto_adjustments"]["thermal_conversion_mode"] == 0

    # 5. Sobreposição CRS (EPSG:4326 vs UTM 32721 com OAMS_TRADITIONAL_GIS_ORDER), densidade e nuvens SCL
    safe_dir = _create_synthetic_sentinel2_safe(tmp_path)
    # Converte o centro do raster UTM (780050..780150, 7279850..7279950) para EPSG:4326
    s_utm = osr.SpatialReference()
    s_utm.ImportFromEPSG(32721)
    s_geo = osr.SpatialReference()
    s_geo.ImportFromEPSG(4326)
    bb_geo = transform_bbox_traditional((780040.0, 7279860.0, 780120.0, 7279940.0), s_utm.ExportToWkt(), s_geo.ExportToWkt())

    gpkg_far = tmp_path / "parcelas_longe.gpkg"
    _write_test_polygon_gpkg(gpkg_far, [(-45.0, -20.0, -44.99, -19.99)], epsg=4326)
    rep_disjoint = inspect_inputs(str(safe_dir), input_mode="bands_folder", vector_source=str(gpkg_far), sensor_preset=2)
    assert rep_disjoint["status"] == "error"
    assert any(it["category"] == "SRC" and it["level"] == "error" for it in rep_disjoint["issues"])

    # Parcela em EPSG:4326 dentro do raster UTM (80m x 80m = 6400m² -> 64 px/parcela)
    gpkg_ok = tmp_path / "parcelas_geo_dentro.gpkg"
    _write_test_polygon_gpkg(gpkg_ok, [bb_geo], epsg=4326)
    rep_s2 = inspect_inputs(str(safe_dir), input_mode="bands_folder", vector_source=str(gpkg_ok), sensor_preset=2)
    assert rep_s2["status"] in ("ok", "warn")
    assert rep_s2["metrics"]["cloud_pct"] is not None
    assert rep_s2["auto_adjustments"]["boa_offset"] == -1000.0
    assert rep_s2["auto_adjustments"]["detected_date_ddmmaa"] == "251126"

    # Parcela minúscula (5m x 5m = 25 m² < 1 pixel de 100 m²) -> BLOQUEIO de densidade
    gpkg_tiny = tmp_path / "parcelas_pequenas.gpkg"
    _write_test_polygon_gpkg(gpkg_tiny, [(780050.0, 7279900.0, 780055.0, 7279905.0)], epsg=32721)
    rep_tiny = inspect_inputs(str(safe_dir), input_mode="bands_folder", vector_source=str(gpkg_tiny), sensor_preset=2)
    assert rep_tiny["status"] == "error"
    assert any(it["category"] == "Densidade" and it["level"] == "error" for it in rep_tiny["issues"])

    # Parcela intermediária (25m x 25m = 625 m² -> ~6.2 px/parcela) -> alerta + desativa filtros + all_touched
    gpkg_med = tmp_path / "parcelas_medias.gpkg"
    _write_test_polygon_gpkg(gpkg_med, [(780050.0, 7279900.0, 780075.0, 7279925.0)], epsg=32721)
    rep_med = inspect_inputs(str(safe_dir), input_mode="bands_folder", vector_source=str(gpkg_med), sensor_preset=2)
    assert rep_med["status"] == "warn"
    assert rep_med["auto_adjustments"]["disable_spatial_filters"] is True
    assert rep_med["auto_adjustments"]["use_all_touched"] is True

    # Plantas daninhas (02C) em imagem de 10m -> BLOQUEIO
    rep_weed_sat = inspect_inputs(str(safe_dir), input_mode="bands_folder", profile_code=7, sensor_preset=2)
    assert rep_weed_sat["status"] == "error"

    html = format_inspection_html(rep_med)
    assert "Diagnóstico Pré-Voo" in html and "BOA" in html


def test_layer_group_ops_subdirs_multilayer_gpkg_and_lock_fallback(tmp_path):
    r_dir, v_dir, rep_dir = prepare_execution_subdirs(str(tmp_path))
    assert os.path.isdir(r_dir) and os.path.basename(r_dir) == "Rasters"
    assert os.path.isdir(v_dir) and os.path.basename(v_dir) == "Vetores"
    assert os.path.isdir(rep_dir) and os.path.basename(rep_dir) == "Relatorios"

    # Evita aninhamento Relatorios/Relatorios
    assert prepare_reports_dir(str(tmp_path)) == rep_dir
    assert prepare_reports_dir(rep_dir) == rep_dir

    # Grava 2 tabelas poligonais + 1 camada de focos de daninhas (append_to_gpkg=True) no mesmo GeoPackage consolidado
    gpkg_bundle = os.path.join(v_dir, "GEMAP_251126.gpkg")
    _write_test_polygon_gpkg(gpkg_bundle, [(780000, 7280000, 780010, 7280010)], epsg=32721, layer_name="NDVI_251126", append=False)
    _write_test_polygon_gpkg(gpkg_bundle, [(780000, 7280000, 780010, 7280010)], epsg=32721, layer_name="OSAVI_251126", append=True)

    ref_tif = str(tmp_path / "ref_weeds.tif")
    _write_test_tif(ref_tif, np.full((20, 20), 0.2, dtype=np.float32), gt=(780000.0, 0.05, 0.0, 7280000.0, 0.0, -0.05), epsg=32721)
    rds = gdal.Open(ref_tif)
    arr_w = np.full((20, 20), 0.2, dtype=np.float32)
    arr_w[4:8, 4:8] = 0.85
    detect_and_count_weeds(
        arr_w, np.ones((20, 20), dtype=bool), rds, gpkg_bundle,
        min_cm2=50.0, max_m2=2.0, ctx=None, fb=None,
        layer_name="Focos_Daninhas_251126", append_to_gpkg=True,
    )
    rds = None

    sublayers = iter_vector_sublayers_from_path(gpkg_bundle)
    sub_names = [nm for _uri, nm in sublayers]
    assert set(sub_names) == {"NDVI_251126", "OSAVI_251126", "Focos_Daninhas_251126"}
    assert all("|layername=" in uri for uri, _nm in sublayers)

    # Sem lock -> retorna o mesmo caminho; com .gpkg-wal ou extra_locked_paths -> retorna sufixo _r2.gpkg
    assert resolve_unlocked_gpkg_path(v_dir, "GEMAP_251126.gpkg", project=None) == gpkg_bundle
    assert resolve_unlocked_gpkg_path(v_dir, "GEMAP_251126.gpkg", project=None, extra_locked_paths=[gpkg_bundle]).endswith("GEMAP_251126_r2.gpkg")
    wal_file = gpkg_bundle + "-wal"
    with open(wal_file, "wb") as fh:
        fh.write(b"wal")
    fallback_path = resolve_unlocked_gpkg_path(v_dir, "GEMAP_251126.gpkg", project=None)
    assert fallback_path.endswith("GEMAP_251126_r2.gpkg")
    os.remove(wal_file)


def test_qgis4_classfactory_initgui_and_provider_lifecycle(qgis_app):
    from qgis.core import QgsApplication
    from gemap_sr1 import classFactory

    class _DummyCanvas:
        def mapTool(self):
            return None

        def setMapTool(self, _t):
            pass

        def unsetMapTool(self, _t):
            pass

    class _DummyMsgBar:
        def pushInfo(self, *_a):
            pass

        def pushSuccess(self, *_a):
            pass

        def pushWarning(self, *_a):
            pass

        def pushCritical(self, *_a):
            pass

    class _DummyIface:
        def __init__(self):
            self.menus = []
            self.toolbars = []
            self.docks = []

        def mainWindow(self):
            return None

        def mapCanvas(self):
            return _DummyCanvas()

        def messageBar(self):
            return _DummyMsgBar()

        def addPluginToMenu(self, menu, action):
            self.menus.append((menu, action))

        def removePluginMenu(self, menu, action):
            if (menu, action) in self.menus:
                self.menus.remove((menu, action))

        def addToolBarIcon(self, action):
            self.toolbars.append(action)

        def removeToolBarIcon(self, action):
            if action in self.toolbars:
                self.toolbars.remove(action)

        def addDockWidget(self, _area, dock):
            self.docks.append(dock)

        def removeDockWidget(self, dock):
            if dock in self.docks:
                self.docks.remove(dock)

    iface = _DummyIface()
    plugin = classFactory(iface)
    plugin.initGui()
    prov = QgsApplication.processingRegistry().providerById("gemap_sr1")
    assert prov is not None
    alg_ids = {a.id() for a in prov.algorithms()}
    assert len(alg_ids) == 10
    assert "gemap_sr1:precomputed_index_pipeline" in alg_ids
    assert "gemap_sr1:unified_pipeline" in alg_ids

    plugin.toggle_dock(True)
    assert plugin.dock is not None
    assert "v0.50.0" in plugin.dock.windowTitle()

    zenodo_json = os.path.join(WORKSPACE, ".zenodo.json")
    if os.path.isfile(zenodo_json):
        import json
        with open(zenodo_json, "r", encoding="utf-8") as fh:
            zdata = json.load(fh)
        assert zdata["version"] == "0.50.0"
        assert len(zdata["creators"]) == 11
        assert "Geoprocessamento, Meio Ambiente e Agricultura de Precisão" in zdata["creators"][0]["affiliation"]

    plugin.unload()
    assert QgsApplication.processingRegistry().providerById("gemap_sr1") is None
    assert plugin.dock is None


# ---------------------------------------------------------------------------
# Novos testes v0.23.0: Fluxo Contextual (Opção A) e Cálculo Estrito
# ---------------------------------------------------------------------------

def test_workflow_specs_contextual_filtering():
    # 1. Drone RGB WebODM (3 bandas Byte, 3 cm/px)
    rep_rgb = {
        "metrics": {"band_count": 3, "dtype_name": "Byte (8-bit)", "gsd_x_m": 0.03, "px_area_m2": 0.0009, "is_sentinel2": False, "has_scl": False},
        "auto_adjustments": {"boa_offset": 0.0, "sensor_preset_hint": None},
    }
    dock_rgb = resolve_allowed_dock_options("multiband", rep_rgb)
    assert 0 in dock_rgb["enabled_sensors"] and 4 in dock_rgb["enabled_sensors"]
    assert 2 not in dock_rgb["enabled_sensors"]  # Sentinel-2 bloqueado para RGB 3 bandas
    assert 3 not in dock_rgb["enabled_sensors"]  # Metashape 8 bandas bloqueado para RGB 3 bandas
    assert 8 not in dock_rgb["enabled_profiles"]  # Termal bloqueado para RGB 8-bit

    ctx_rgb = resolve_workflow_context("multiband", sensor_preset=0, profile_code=1, inspection_report=rep_rgb, has_plot_layer=True)
    assert ctx_rgb["show_boa_offset"] is False
    assert ctx_rgb["show_scl_mask"] is False
    assert ctx_rgb["show_custom_band_mapping"] is False
    assert ctx_rgb["show_spatial_filters"] is True
    assert ctx_rgb["default_remove_soil"] is True
    assert set(ctx_rgb["visible_indices"]) == {"NGRDI", "VARI", "GLI", "EXG", "EXGR"}
    assert ctx_rgb["recommended_indices"] == ["EXGR", "GLI"]
    assert all(i not in ctx_rgb["visible_indices"] for i in ("NDVI", "OSAVI", "NDRE", "CIRE"))

    # 2. Pasta de bandas de drone Mavic 3M (G, R, RE, NIR — SEM banda Azul B)
    rep_m3m = {
        "metrics": {"band_count": 4, "dtype_name": "UInt16 (16-bit)", "gsd_x_m": 0.04, "discovered_bands": ["R", "G", "NIR", "RE"], "is_sentinel2": False, "has_scl": False},
        "auto_adjustments": {"boa_offset": 0.0, "sensor_preset_hint": 1},
    }
    ctx_m3m = resolve_workflow_context("bands_folder", sensor_preset=1, profile_code=3, inspection_report=rep_m3m, has_plot_layer=False)
    assert ctx_m3m["show_boa_offset"] is False
    assert ctx_m3m["show_scl_mask"] is False
    assert ctx_m3m["show_plot_metrics"] is False
    assert all(i not in ctx_m3m["visible_indices"] for i in ("EXGR", "GLI", "EXG", "VARI", "BI"))
    assert {"NDVI", "OSAVI", "GNDVI", "NDRE", "CIRE", "NGRDI"}.issubset(set(ctx_m3m["visible_indices"]))
    assert ctx_m3m["recommended_indices"] == ["NDRE", "CIRE", "GNDVI", "OSAVI"]

    # 3. RGN WebODM 3 bandas (R, G, NIR — SEM B e SEM RE) + Perfil 3 (Milho)
    rep_rgn3 = {
        "metrics": {"band_count": 3, "dtype_name": "UInt16 (16-bit)", "gsd_x_m": 0.05, "is_sentinel2": False, "has_scl": False},
        "auto_adjustments": {},
    }
    ctx_rgn3 = resolve_workflow_context("multiband", sensor_preset=1, profile_code=3, inspection_report=rep_rgn3, has_plot_layer=True)
    assert "NDRE" not in ctx_rgn3["visible_indices"] and "CIRE" not in ctx_rgn3["visible_indices"]
    assert "EXGR" not in ctx_rgn3["visible_indices"]
    assert ctx_rgn3["recommended_indices"] == ["GNDVI", "OSAVI"]

    # 4. Sentinel-2 .SAFE com SCL (10m)
    rep_s2 = {
        "metrics": {"band_count": 5, "dtype_name": "UInt16 (16-bit)", "gsd_x_m": 10.0, "discovered_bands": ["R", "G", "B", "NIR", "RE"], "is_sentinel2": True, "has_scl": True, "cloud_pct": 12.5},
        "auto_adjustments": {"boa_offset": -1000.0, "sensor_preset_hint": 2},
    }
    dock_s2 = resolve_allowed_dock_options("bands_folder", rep_s2)
    assert dock_s2["forced_sensor"] == 2 and dock_s2["sensor_combo_enabled"] is False
    assert 7 not in dock_s2["enabled_profiles"] and 8 not in dock_s2["enabled_profiles"]

    ctx_s2 = resolve_workflow_context("bands_folder", sensor_preset=2, profile_code=1, inspection_report=rep_s2, has_plot_layer=True)
    assert ctx_s2["show_boa_offset"] is True
    assert ctx_s2["show_scl_mask"] is True
    assert ctx_s2["show_spatial_filters"] is False
    assert ctx_s2["default_filter_mode"] == 3
    assert ctx_s2["default_remove_soil"] is False
    assert "EXGR" not in ctx_s2["visible_indices"]
    assert ctx_s2["recommended_indices"] == ["OSAVI", "GNDVI"]

    # 5. Sentinel-2 multibanda GeoTIFF SEM banda SCL
    rep_s2_noscl = {
        "metrics": {"band_count": 10, "dtype_name": "UInt16 (16-bit)", "gsd_x_m": 10.0, "is_sentinel2": False, "has_scl": False},
        "auto_adjustments": {},
    }
    ctx_s2_noscl = resolve_workflow_context("multiband", sensor_preset=2, profile_code=1, inspection_report=rep_s2_noscl, has_plot_layer=True)
    assert ctx_s2_noscl["show_boa_offset"] is True
    assert ctx_s2_noscl["show_scl_mask"] is False

    # 6. Ortomosaico termal de 1 banda Float32 -> força Termal no Dock e oculta seletor de banda
    rep_th1 = {
        "metrics": {"band_count": 1, "dtype_name": "Float32", "gsd_x_m": 0.08},
        "auto_adjustments": {"thermal_conversion_mode": 0},
    }
    dock_th1 = resolve_allowed_dock_options("multiband", rep_th1)
    assert dock_th1["forced_profile"] == 8 and dock_th1["enabled_profiles"] == {8}
    ctx_th1 = resolve_workflow_context("multiband", sensor_preset=4, profile_code=8, inspection_report=rep_th1, has_plot_layer=False)
    assert ctx_th1["pipeline_mode"] == "thermal"
    assert ctx_th1["show_band_selector"] is False
    assert ctx_th1["show_plot_metrics"] is False


def test_strict_only_checked_options_calculated_qgis4(qgis_app, tmp_path):
    from qgis.core import (
        QgsProcessingContext,
        QgsProcessingException,
        QgsProcessingFeedback,
        QgsProject,
        QgsRasterLayer,
        QgsVectorLayer,
    )
    from gemap_sr1.processing.algorithms import (
        GemapDJIThermalAlgorithm,
        GemapUnifiedPipelineAlgorithm,
        GemapWeedsAlgorithm,
    )

    gt = (780000.0, 0.05, 0.0, 7280000.0, 0.0, -0.05)
    # 1. Ortofoto RGB sintética + 2 parcelas
    rgb_tif = tmp_path / "webodm_rgb.tif"
    r_ch = np.full((40, 40), 70, dtype=np.uint8)
    g_ch = np.full((40, 40), 165, dtype=np.uint8)
    b_ch = np.full((40, 40), 55, dtype=np.uint8)
    r_ch[15:25, 15:25] = 45
    g_ch[15:25, 15:25] = 225
    b_ch[15:25, 15:25] = 35
    _write_test_tif(rgb_tif, [r_ch, g_ch, b_ch], gt=gt, epsg=32721, dtype=gdal.GDT_Byte)

    plots_gpkg = tmp_path / "parcelas_teste.gpkg"
    _write_test_polygon_gpkg(
        plots_gpkg,
        [(780000.1, 7279998.1, 780001.0, 7279999.9), (780001.0, 7279998.1, 780001.9, 7279999.9)],
        epsg=32721,
        layer_name="parcelas",
    )

    rl_rgb = QgsRasterLayer(str(rgb_tif), "webodm_rgb")
    vl_plots = QgsVectorLayer(str(plots_gpkg), "parcelas", "ogr")
    assert rl_rgb.isValid() and vl_plots.isValid()

    fb = QgsProcessingFeedback()
    ctx = QgsProcessingContext()
    ctx.setProject(QgsProject.instance())
    ctx.setFeedback(fb)

    # 1A: Perfil 1 (Soja V2-V5 tem padrão EXGR + GLI), mas usuário DESMARCA EXGR e deixa APENAS GLI marcado
    out_02a = str(tmp_path / "out_02a")
    alg_02a = GemapUnifiedPipelineAlgorithm()
    alg_02a.initAlgorithm({})
    params_02a = {
        "CROP_PROFILE": 1,
        "IMG_DATE": "041226",
        "INPUT_RASTER": rl_rgb,
        "INPUT_SHAPE": vl_plots,
        "SENSOR_PRESET": 0,
        "CALC_EXGR": False,
        "CALC_GLI": True,
        "CALC_NGRDI": False,
        "CALC_VARI": False,
        "CALC_EXG": False,
        "CALC_BI": False,
        "CALC_OSAVI": False,
        "CALC_NDVI": False,
        "CALC_GNDVI": False,
        "CALC_NDRE": False,
        "CALC_SAVI": False,
        "CALC_MSAVI": False,
        "CALC_CIRE": False,
        "REMOVE_SOIL": False,
        "FILTER_MODE": 3,
        "GROUP_OUTPUTS": False,
        "OUTPUT_FOLDER": out_02a,
    }
    alg_02a.processAlgorithm(params_02a, ctx, fb)

    rasters_02a = sorted(os.listdir(os.path.join(out_02a, "Rasters")))
    assert "GLI_041226.tif" in rasters_02a
    assert "EXGR_041226.tif" not in rasters_02a
    gpkg_02a = os.path.join(out_02a, "Vetores", "GEMAP_041226.gpkg")
    subs_02a = [nm for _u, nm in iter_vector_sublayers_from_path(gpkg_02a)]
    assert subs_02a == ["GLI_041226"]

    # 1B: Todos os índices desmarcados -> DEVE lançar QgsProcessingException (nunca calcular oculto)
    params_none = dict(params_02a, CALC_GLI=False, OUTPUT_FOLDER=str(tmp_path / "out_02a_none"))
    with pytest.raises(QgsProcessingException):
        alg_02a.processAlgorithm(params_none, ctx, fb)

    # 2. Termal 02B: CALC_TEMP_C=False, CALC_CWSI=True -> gera APENAS CWSI (não salva Temp_C!)
    th_tif = tmp_path / "dji_thermal.tif"
    th_arr = np.linspace(26.0, 36.0, 1600, dtype=np.float32).reshape(40, 40)
    _write_test_tif(th_tif, th_arr, gt=gt, epsg=32721, dtype=gdal.GDT_Float32)
    rl_th = QgsRasterLayer(str(th_tif), "dji_thermal")
    assert rl_th.isValid()

    out_02b = str(tmp_path / "out_02b")
    alg_02b = GemapDJIThermalAlgorithm()
    alg_02b.initAlgorithm({})
    params_02b = {
        "INPUT_THERMAL": rl_th,
        "IMG_DATE": "041226",
        "INPUT_SHAPE": vl_plots,
        "CONVERSION_MODE": 0,
        "CALC_TEMP_C": False,
        "CALC_CWSI": True,
        "FILTER_MODE": 3,
        "GROUP_OUTPUTS": False,
        "OUTPUT_FOLDER": out_02b,
    }
    alg_02b.processAlgorithm(params_02b, ctx, fb)
    rasters_02b = sorted(os.listdir(os.path.join(out_02b, "Rasters")))
    assert "CWSI_041226.tif" in rasters_02b
    assert "Temp_C_041226.tif" not in rasters_02b
    gpkg_02b = os.path.join(out_02b, "Vetores", "GEMAP_041226.gpkg")
    subs_02b = [nm for _u, nm in iter_vector_sublayers_from_path(gpkg_02b)]
    assert subs_02b == ["CWSI_041226"]

    # 3. Daninhas 02C: CALC_FCV=False -> não inclui FCV_Pct nem Solo_Sup_Pct na camada Daninhas
    out_02c = str(tmp_path / "out_02c")
    alg_02c = GemapWeedsAlgorithm()
    alg_02c.initAlgorithm({})
    params_02c = {
        "INPUT_RASTER": rl_rgb,
        "IMG_DATE": "041226",
        "INPUT_SHAPE": vl_plots,
        "SENSOR_PRESET": 0,
        "MASK_INDEX": 4,
        "WEED_MIN_CM2": 50.0,
        "WEED_MAX_M2": 2.5,
        "CALC_FCV": False,
        "GROUP_OUTPUTS": False,
        "OUTPUT_FOLDER": out_02c,
    }
    alg_02c.processAlgorithm(params_02c, ctx, fb)
    gpkg_02c = os.path.join(out_02c, "Vetores", "GEMAP_041226.gpkg")
    vl_dan = QgsVectorLayer(f"{gpkg_02c}|layername=Daninhas_041226", "Daninhas", "ogr")
    assert vl_dan.isValid()
    fnames = {f.name() for f in vl_dan.fields()}
    assert "Dan_Cont" in fnames and "Dan_Pct" in fnames
    assert "FCV_Pct" not in fnames and "Solo_Sup_Pct" not in fnames


def test_contextual_execution_dialog_visibility_qgis4(qgis_app, tmp_path):
    from qgis.core import QgsRasterLayer
    from gemap_sr1.gui.execution_dialog import GemapContextualExecutionDialog

    gt = (780000.0, 0.05, 0.0, 7280000.0, 0.0, -0.05)
    rgb_tif = tmp_path / "dlg_rgb.tif"
    _write_test_tif(
        rgb_tif,
        [np.full((20, 20), 80, dtype=np.uint8), np.full((20, 20), 170, dtype=np.uint8), np.full((20, 20), 60, dtype=np.uint8)],
        gt=gt, epsg=32721, dtype=gdal.GDT_Byte,
    )
    rl_rgb = QgsRasterLayer(str(rgb_tif), "dlg_rgb")
    rep_rgb = inspect_inputs(rl_rgb, input_mode="multiband", sensor_preset=0, profile_code=1)

    # 1. WebODM RGB + Soja Inicial (sem parcelas): sem Sentinel-2, sem NIR/RE, sem métricas de parcela
    dlg_rgb = GemapContextualExecutionDialog(
        iface=None,
        input_mode="multiband",
        raster_source=rl_rgb,
        shape_layer=None,
        img_date_ddmmaa="041226",
        sensor_preset=0,
        profile_code=1,
        inspection_report=rep_rgb,
    )
    assert dlg_rgb.grp_sentinel2 is None
    assert dlg_rgb.cmb_boa_mode is None
    assert dlg_rgb.chk_apply_scl is None
    assert dlg_rgb.grp_custom_bands is None
    assert dlg_rgb.chk_adv_metrics is None
    assert set(dlg_rgb.idx_checks.keys()) == {"NGRDI", "VARI", "GLI", "EXG", "EXGR"}
    assert dlg_rgb.idx_checks["EXGR"].isChecked() and dlg_rgb.idx_checks["GLI"].isChecked()

    # Desmarca GLI -> build_parameters deve ter APENAS CALC_EXGR=True e BOA_OFFSET_MODE=2
    dlg_rgb.idx_checks["GLI"].setChecked(False)
    alg_id, p_rgb = dlg_rgb.build_parameters(out_dir=str(tmp_path))
    assert alg_id == "gemap_sr1:unified_pipeline"
    assert p_rgb["CALC_EXGR"] is True and p_rgb["CALC_GLI"] is False
    assert p_rgb["CALC_NDVI"] is False and p_rgb["BOA_OFFSET_MODE"] == 2 and p_rgb["APPLY_SCL_MASK"] is False

    # 2. Sentinel-2 .SAFE com SCL -> exibe BOA e SCL, oculta filtros espaciais e desmarca Otsu por padrão
    safe_dir = _create_synthetic_sentinel2_safe(tmp_path)
    rep_s2 = inspect_inputs(str(safe_dir), input_mode="bands_folder", sensor_preset=2, profile_code=1)
    dlg_s2 = GemapContextualExecutionDialog(
        iface=None,
        input_mode="bands_folder",
        raster_source=str(safe_dir),
        shape_layer=None,
        img_date_ddmmaa="251126",
        sensor_preset=2,
        profile_code=1,
        inspection_report=rep_s2,
    )
    assert dlg_s2.grp_sentinel2 is not None
    assert dlg_s2.cmb_boa_mode is not None
    assert dlg_s2.chk_apply_scl is not None and dlg_s2.chk_apply_scl.isChecked()
    assert dlg_s2.grp_filter is None
    assert dlg_s2.chk_remove_soil.isChecked() is False
    assert dlg_s2.w_mask_index_row.isHidden() is True
    assert "EXGR" not in dlg_s2.idx_checks

    # 3. Termal 1 banda -> oculta seletor de banda; Ganho/Offset ocultos fora de Linear; T_wet/T_dry ocultos fora de Manual
    th_tif = tmp_path / "dlg_th.tif"
    _write_test_tif(th_tif, np.full((20, 20), 29815, dtype=np.uint16), gt=gt, epsg=32721, dtype=gdal.GDT_UInt16)
    rl_th = QgsRasterLayer(str(th_tif), "dlg_th")
    rep_th = inspect_inputs(rl_th, input_mode="thermal", profile_code=8)
    dlg_th = GemapContextualExecutionDialog(
        iface=None,
        input_mode="multiband",
        raster_source=rl_th,
        shape_layer=None,
        img_date_ddmmaa="041226",
        sensor_preset=4,
        profile_code=8,
        inspection_report=rep_th,
    )
    assert dlg_th.spn_thermal_band is None
    assert dlg_th.cmb_conv_mode.currentIndex() == 1  # Centikelvin auto-detectado
    assert dlg_th.w_linear_row.isHidden() is True
    assert dlg_th.w_cwsi_manual_row.isHidden() is True
    dlg_th.cmb_conv_mode.setCurrentIndex(3)
    assert dlg_th.w_linear_row.isHidden() is False
    dlg_th.cmb_cwsi_mode.setCurrentIndex(1)
    assert dlg_th.w_cwsi_manual_row.isHidden() is False
    dlg_th.chk_calc_cwsi.setChecked(False)
    assert dlg_th.w_cwsi_box.isHidden() is True

    # 4. Índice pronto 1 banda -> sem banda selector, rampa invertida automática para CWSI
    ready_tif = tmp_path / "Mapa_CWSI_041226.tif"
    _write_test_tif(ready_tif, np.full((20, 20), 0.45, dtype=np.float32), gt=gt, epsg=32721, dtype=gdal.GDT_Float32)
    rl_rd = QgsRasterLayer(str(ready_tif), "Mapa_CWSI_041226")
    rep_rd = inspect_inputs(rl_rd, input_mode="precomputed_index")
    dlg_rd = GemapContextualExecutionDialog(
        iface=None,
        input_mode="precomputed_index",
        raster_source=rl_rd,
        ready_metric_name="CWSI",
        shape_layer=None,
        img_date_ddmmaa="041226",
        inspection_report=rep_rd,
    )
    assert dlg_rd.spn_ready_band is None
    assert dlg_rd.chk_invert_ramp.isChecked() is True
    alg_rd_id, p_rd = dlg_rd.build_parameters(out_dir=str(tmp_path))
    assert alg_rd_id == "gemap_sr1:precomputed_index_pipeline"
    assert p_rd["METRIC_NAME"] == "CWSI" and p_rd["INVERT_COLOR_RAMP"] is True




# ---------------------------------------------------------------------------
# Novos testes v0.30.0: Fundação P0, Delineamentos, Editor 1D, JSON + PDF Cartográfico
# ---------------------------------------------------------------------------

def _write_rich_gpkg(path, rows_dicts, epsg=32721, layer_name="parcelas"):
    drv = ogr.GetDriverByName("GPKG")
    path_s = str(path)
    if os.path.exists(path_s):
        drv.DeleteDataSource(path_s)
    ds = drv.CreateDataSource(path_s)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(int(epsg))
    if hasattr(osr, "OAMS_TRADITIONAL_GIS_ORDER"):
        srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    lyr = ds.CreateLayer(layer_name, srs, ogr.wkbPolygon)

    sample = rows_dicts[0]
    field_keys = [k for k in sample.keys() if k != "_rect"]
    for k in field_keys:
        v = sample[k]
        if isinstance(v, bool) or isinstance(v, int):
            lyr.CreateField(ogr.FieldDefn(k, ogr.OFTInteger))
        elif isinstance(v, float):
            lyr.CreateField(ogr.FieldDefn(k, ogr.OFTReal))
        else:
            lyr.CreateField(ogr.FieldDefn(k, ogr.OFTString))

    for i, row in enumerate(rows_dicts):
        x0, y0, x1, y1 = row.get("_rect", (780000.0 + (i % 5) * 4.0, 7280000.0 - (i // 5) * 4.0, 780003.5 + (i % 5) * 4.0, 7280003.5 - (i // 5) * 4.0))
        ring = ogr.Geometry(ogr.wkbLinearRing)
        for px, py in [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]:
            ring.AddPoint(px, py)
        poly = ogr.Geometry(ogr.wkbPolygon)
        poly.AddGeometry(ring)
        ft = ogr.Feature(lyr.GetLayerDefn())
        for k in field_keys:
            ft.SetField(k, row[k])
        ft.SetGeometry(poly)
        lyr.CreateFeature(ft)
    ds = None


def test_v030_version_and_orcid_11_authors_parity():
    import configparser
    import json
    from gemap_sr1.core.version import PLUGIN_VERSION, ZENODO_DOI

    assert PLUGIN_VERSION == "0.50.0"
    assert ZENODO_DOI == "10.5281/zenodo.24841165"

    cfg = configparser.ConfigParser()
    cfg.read(os.path.join(PLUGIN_DIR, "metadata.txt"), encoding="utf-8")
    assert cfg["general"]["version"].strip() == "0.50.0"

    expected_members = [
        ("0000-0001-8020-5425", "Corrêia"),
        ("0000-0003-3287-5031", "Moriyama"),
        ("0009-0006-9870-9203", "Pansera Cardoso"),
        ("0009-0000-0160-6483", "Okano"),
        ("0000-0001-7172-2332", "Alves Ferreira"),
        ("0009-0001-3544-7449", "Gulela"),
        ("0009-0000-9228-7093", "Maquivatihe"),
        ("0009-0009-4896-4662", "Moreno"),
        ("0009-0004-9533-6507", "Dos Santos Bruch"),
        ("0009-0006-5308-0755", "Plantikow Frank"),
        ("0009-0005-8540-7946", "Wachholz"),
    ]

    with open(os.path.join(WORKSPACE, ".zenodo.json"), "r", encoding="utf-8") as fh:
        zdata = json.load(fh)
    assert zdata["version"] == "0.50.0"
    assert len(zdata["creators"]) == 11
    z_by_orcid = {c["orcid"]: c["name"] for c in zdata["creators"]}
    for oid, fam in expected_members:
        assert oid in z_by_orcid and fam in z_by_orcid[oid]

    cff_txt = open(os.path.join(WORKSPACE, "CITATION.cff"), "r", encoding="utf-8").read()
    assert 'version: "0.50.0"' in cff_txt
    readme_txt = open(os.path.join(WORKSPACE, "README.md"), "r", encoding="utf-8").read()
    assert "0.50.0" in readme_txt
    for oid, fam in expected_members:
        assert oid in cff_txt and fam in cff_txt
        assert oid in readme_txt and fam in readme_txt


def test_v030_icon_high_res_and_no_pyplot_imports():
    icon_p = os.path.join(PLUGIN_DIR, "resources", "icon.png")
    assert os.path.isfile(icon_p) and os.path.getsize(icon_p) > 4000

    for pyf in sorted(glob.glob(os.path.join(PLUGIN_DIR, "**", "*.py"), recursive=True)):
        src = open(pyf, "r", encoding="utf-8").read()
        tree = ast.parse(src, filename=pyf)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for al in node.names:
                    assert "pyplot" not in al.name, f"pyplot import found in {pyf}"
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                assert "pyplot" not in mod, f"pyplot import found in {pyf}"
                for al in node.names:
                    assert al.name != "pyplot", f"pyplot import found in {pyf}"


def test_v030_tile_engine_geotiff_tiled_lzw_and_sampling(tmp_path):
    from gemap_sr1.core.tile_engine import (
        create_optimized_geotiff,
        iter_raster_windows,
        sample_raster_values,
    )

    srs = osr.SpatialReference()
    srs.ImportFromEPSG(32721)
    ref_p = str(tmp_path / "ref_tile.tif")
    ref_ds = gdal.GetDriverByName("GTiff").Create(ref_p, 300, 280, 1, gdal.GDT_Float32)
    ref_ds.SetGeoTransform((780000.0, 0.05, 0.0, 7280000.0, 0.0, -0.05))
    ref_ds.SetProjection(srs.ExportToWkt())
    ref_ds.GetRasterBand(1).WriteArray(np.ones((280, 300), dtype=np.float32))
    ref_ds.FlushCache()

    out_tif = str(tmp_path / "tiled_out.tif")
    arr = np.linspace(0.1, 0.9, 280 * 300, dtype=np.float32).reshape(280, 300)
    ds_out = create_optimized_geotiff(out_tif, 300, 280, bands=1, gdal_dtype=gdal.GDT_Float32, ref_ds=ref_ds, nodata=-9999.0)
    ds_out.GetRasterBand(1).WriteArray(arr)
    ds_out.FlushCache()
    ds_out = None
    ref_ds = None

    ds = gdal.Open(out_tif)
    assert ds is not None
    struct_md = ds.GetMetadata("IMAGE_STRUCTURE") or {}
    assert struct_md.get("COMPRESSION", "").upper() == "LZW"
    bx, by = ds.GetRasterBand(1).GetBlockSize()
    assert bx == 256 and by == 256

    wins = list(iter_raster_windows(ds.RasterXSize, ds.RasterYSize, tile_size=128))
    assert sum(w[6] * w[7] for w in wins) == 300 * 280
    samp = sample_raster_values(arr, max_samples=5000)
    assert 1000 <= samp.size <= 6000
    ds = None


def test_v030_geodesic_pixel_area_epsg4326_and_rotated_gt(tmp_path):
    from gemap_sr1.core.raster_ops import compute_pixel_area_m2

    # 1. Raster geográfico EPSG:4326 em Marechal Cândido Rondon (-24.55 lat, -54.05 lon)
    geo_tif = str(tmp_path / "geo_4326.tif")
    _write_test_tif(
        geo_tif,
        np.ones((20, 20), dtype=np.float32),
        gt=(-54.05, 0.0001, 0.0, -24.55, 0.0, -0.0001),
        epsg=4326,
    )
    ds_g = gdal.Open(geo_tif)
    px_area = compute_pixel_area_m2(ds_g)
    ds_g = None
    # ~11.1m x 10.1m ≈ 112 m² (nunca 1e-8 deg²!)
    assert 95.0 < px_area < 130.0

    # 2. Raster UTM rotacionado 45 graus com escala 0.10 m -> área = 0.01 m²
    rot_tif = str(tmp_path / "rot_utm.tif")
    d = 0.10 / math.sqrt(2.0)
    _write_test_tif(
        rot_tif,
        np.ones((10, 10), dtype=np.float32),
        gt=(780000.0, d, d, 7280000.0, d, -d),
        epsg=32721,
    )
    ds_r = gdal.Open(rot_tif)
    assert math.isclose(compute_pixel_area_m2(ds_r), 0.01, rel_tol=1e-4)
    ds_r = None


def test_v030_weeds_epsg4326_geodesic_and_lut(tmp_path):
    # Pixels ~0.000001 deg (~0.10 m => ~0.01 m² = 100 cm²/px); bloco 4x4 = 1600 cm² (dentro de 50 cm²..2 m²)
    geo_tif = str(tmp_path / "weeds_4326.tif")
    _write_test_tif(
        geo_tif,
        np.full((24, 24), 0.2, dtype=np.float32),
        gt=(-54.05, 0.000001, 0.0, -24.55, 0.0, -0.000001),
        epsg=4326,
    )
    ds = gdal.Open(geo_tif)
    arr_w = np.full((24, 24), 0.2, dtype=np.float32)
    arr_w[6:10, 6:10] = 0.85
    out_gpkg = str(tmp_path / "weeds_geo.gpkg")
    w_mask, out_p = detect_and_count_weeds(arr_w, np.ones((24, 24), dtype=bool), ds, out_gpkg, min_cm2=50.0, max_m2=2.0, ctx=None, fb=None)
    ds = None
    assert os.path.exists(out_p)
    assert int(np.sum(w_mask)) == 16


def test_v030_export_plot_stats_find_objects_no_xlsx(qgis_app, tmp_path):
    from qgis.core import QgsVectorLayer
    from gemap_sr1.core.raster_ops import export_plot_stats

    gt = (780000.0, 0.1, 0.0, 7280000.0, 0.0, -0.1)
    tif = str(tmp_path / "idx_zonal.tif")
    arr = np.full((20, 20), 0.5, dtype=np.float32)
    arr[:, 10:] = 0.8
    _write_test_tif(tif, arr, gt=gt, epsg=32721)
    gpkg_in = tmp_path / "plots_in.gpkg"
    _write_test_polygon_gpkg(
        gpkg_in,
        [(780000.0, 7279998.0, 780001.0, 7280000.0), (780001.0, 7279998.0, 780002.0, 7280000.0)],
        epsg=32721,
    )
    vl = QgsVectorLayer(str(gpkg_in), "plots", "ogr")
    ds = gdal.Open(tif)
    cls_a = np.where(arr > 0.65, 3, 2).astype(np.uint8)
    out_gpkg = str(tmp_path / "plots_out.gpkg")
    summary = export_plot_stats(vl, out_gpkg, None, ds, {"NDVI": (arr, cls_a)}, adv_metrics=True)
    ds = None
    assert summary["n_plots"] == 2
    assert len(summary["summary_rows"]) >= 1
    assert os.path.exists(out_gpkg)
    assert not any(fn.endswith(".xlsx") for fn in os.listdir(tmp_path))


def test_v030_thermal_celsius_conversion_and_histogram_roi(qgis_app, tmp_path):
    from qgis.core import QgsRasterLayer, QgsVectorLayer
    from gemap_sr1.core.raster_ops import convert_thermal_array_to_celsius
    from gemap_sr1.gui.threshold_dialog import ClassThresholdDialog

    ck = np.array([29815.0, 30315.0, 500.0], dtype=np.float32)
    tc = convert_thermal_array_to_celsius(ck, conv_mode=1)
    assert math.isclose(float(tc[0]), 25.0, abs_tol=1e-3)
    assert math.isclose(float(tc[1]), 30.0, abs_tol=1e-3)
    assert np.isnan(tc[2])  # -268.15 C descartado

    dk = np.array([3000.0], dtype=np.float32)
    assert math.isclose(float(convert_thermal_array_to_celsius(dk, conv_mode=2)[0]), 26.85, abs_tol=1e-2)
    assert math.isclose(float(convert_thermal_array_to_celsius(np.array([10.0]), conv_mode=3, scale_factor=2.0, offset_value=5.0)[0]), 25.0, abs_tol=1e-3)

    gt = (780000.0, 0.1, 0.0, 7280000.0, 0.0, -0.1)
    th_tif = tmp_path / "th_ck_roi.tif"
    arr = np.full((30, 30), 31515, dtype=np.uint16)  # 42°C fora da ROI
    arr[5:15, 5:15] = 29915  # 26°C dentro da ROI
    _write_test_tif(th_tif, arr, gt=gt, epsg=32721, dtype=gdal.GDT_UInt16)
    roi_gpkg = tmp_path / "roi.gpkg"
    _write_test_polygon_gpkg(roi_gpkg, [(780000.5, 7279998.5, 780001.5, 7279999.5)], epsg=32721)

    rl = QgsRasterLayer(str(th_tif), "th_ck_roi")
    vl = QgsVectorLayer(str(roi_gpkg), "roi", "ogr")
    dlg = ClassThresholdDialog(
        raster_layer=rl, profile_code=8, thermal_conv_mode=1, shape_layer=vl
    )
    # Histograma deve estar em Celsius (~26°C na ROI), nunca em ~30000 DN!
    assert 20.0 <= dlg.mean_v <= 32.0


def test_v030_parse_layer_index_and_date_strips_report_prefixes():
    idx1, dt1 = parse_layer_index_and_date("Relatorio_Talhoes_OSAVI_Dentro_Talhoes_081226")
    assert idx1 == "OSAVI" and dt1 == "081226"
    idx2, dt2 = parse_layer_index_and_date("Planilha_NDVI_081226.xlsx")
    assert idx2 == "NDVI" and dt2 == "081226"
    idx3, dt3 = parse_layer_index_and_date("Parcelas_EXGR_081226")
    assert idx3 == "EXGR" and dt3 == "081226"


def test_v030_cooperative_cancellation_02a(qgis_app, tmp_path):
    from qgis.core import QgsProcessingContext, QgsProcessingException, QgsProcessingFeedback, QgsProject, QgsRasterLayer
    from gemap_sr1.processing.algorithms import GemapUnifiedPipelineAlgorithm

    rgb_tif = tmp_path / "cancel_rgb.tif"
    _write_test_tif(
        rgb_tif,
        [np.full((20, 20), 80, dtype=np.uint8), np.full((20, 20), 170, dtype=np.uint8), np.full((20, 20), 60, dtype=np.uint8)],
        gt=(780000.0, 0.05, 0.0, 7280000.0, 0.0, -0.05),
        epsg=32721,
        dtype=gdal.GDT_Byte,
    )
    rl = QgsRasterLayer(str(rgb_tif), "cancel_rgb")
    fb = QgsProcessingFeedback()
    fb.cancel()
    ctx = QgsProcessingContext()
    ctx.setProject(QgsProject.instance())
    alg = GemapUnifiedPipelineAlgorithm()
    alg.initAlgorithm({})
    with pytest.raises(QgsProcessingException):
        alg.processAlgorithm(
            {"INPUT_RASTER": rl, "CALC_EXGR": True, "OUTPUT_FOLDER": str(tmp_path / "out_cancel")},
            ctx,
            fb,
        )


def test_v030_dql_latin_square_balanced_and_unbalanced():
    from gemap_sr1.core.stats_ops import run_latin_square_anova

    # 4x4 Quadrado Latino clássico com efeito forte de tratamento + linha + coluna
    sq = [
        ["T1", "T2", "T3", "T4"],
        ["T2", "T3", "T4", "T1"],
        ["T3", "T4", "T1", "T2"],
        ["T4", "T1", "T2", "T3"],
    ]
    t_eff = {"T1": 10.0, "T2": 14.0, "T3": 20.0, "T4": 26.0}
    r_eff = [0.0, 1.5, -1.0, 0.5]
    c_eff = [-0.8, 0.4, 0.9, -0.5]
    noise = [
        [0.1, -0.2, 0.15, -0.05],
        [-0.1, 0.2, -0.1, 0.0],
        [0.05, -0.1, 0.1, -0.05],
        [-0.05, 0.1, -0.15, 0.1],
    ]
    recs = []
    for r in range(4):
        for c in range(4):
            t = sq[r][c]
            y = t_eff[t] + r_eff[r] + c_eff[c] + noise[r][c]
            recs.append({"Linha": r + 1, "Coluna": c + 1, "Tratamento": t, "Prod": y})

    res = run_latin_square_anova(recs, "Prod", "Tratamento", "Linha", "Coluna", alpha=0.05)
    assert res is not None and res["design"] == "DQL"
    assert res["df_treat"] == 3 and res["df_row"] == 3 and res["df_col"] == 3 and res["df_err"] == 6 and res["df_total"] == 15
    assert res["p_treat"] < 0.0001
    assert res["letters"]["T4"] == "a" and res["letters"]["T3"] == "b" and res["letters"]["T2"] == "c" and res["letters"]["T1"] == "d"
    assert 0.0 <= res["bartlett_p"] <= 1.0 and 0.0 <= res["levene_p"] <= 1.0

    # Desbalanceado (perda de 1 parcela) -> MQO Tipo II
    res_unb = run_latin_square_anova(recs[:-1], "Prod", "Tratamento", "Linha", "Coluna")
    assert res_unb is not None and res_unb["df_err"] == 5 and res_unb["p_treat"] < 0.001


def test_v030_factorial2_dic_and_dbc_additive_and_interaction():
    from gemap_sr1.core.stats_ops import run_factorial2_anova

    # 1. Sem interação (aditivo 2x3 em DBC, 3 blocos)
    recs_add = []
    a_eff = {"A1": 10.0, "A2": 18.0}
    b_eff = {"B1": 0.0, "B2": 4.0, "B3": 8.0}
    bl_eff = {"BL1": -1.0, "BL2": 0.0, "BL3": 1.0}
    rng = np.random.default_rng(123)
    for bl, bv in bl_eff.items():
        for a, av in a_eff.items():
            for b, bfv in b_eff.items():
                recs_add.append({"Bloco": bl, "Fator_A": a, "Fator_B": b, "Y": av + bfv + bv + float(rng.normal(0, 0.25))})

    res_dbc = run_factorial2_anova(recs_add, "Y", "Fator_A", "Fator_B", block_col="Bloco", design_mode=1)
    assert res_dbc["design"] == "FATORIAL_DBC"
    assert res_dbc["p_a"] < 0.001 and res_dbc["p_b"] < 0.001
    assert res_dbc["interaction_significant"] is False
    assert res_dbc["marginal_a"]["letters"]["A2"] == "a" and res_dbc["marginal_a"]["letters"]["A1"] == "b"

    res_dic = run_factorial2_anova(recs_add, "Y", "Fator_A", "Fator_B", block_col=None, design_mode=0)
    assert res_dic["design"] == "FATORIAL_DIC" and res_dic["df_block"] == 0

    # 2. Com interação forte (crossover A x B) -> desdobramento automático (minúsculas coluna, MAIÚSCULAS linha)
    recs_int = []
    cell_mu = {("A1", "B1"): 10.0, ("A1", "B2"): 25.0, ("A2", "B1"): 26.0, ("A2", "B2"): 11.0}
    for bl, bv in bl_eff.items():
        for (a, b), mu in cell_mu.items():
            recs_int.append({"Bloco": bl, "Fator_A": a, "Fator_B": b, "Y": mu + bv + float(rng.normal(0, 0.2))})

    res_i = run_factorial2_anova(recs_int, "Y", "Fator_A", "Fator_B", block_col="Bloco", design_mode=1)
    assert res_i["interaction_significant"] is True and res_i["p_ab"] < 0.0001
    assert res_i["unfolding"] is not None
    # Em B1: A2 > A1 ('a' vs 'b'); Em A1: B2 > B1 ('A' vs 'B')
    assert res_i["cell_means"]["A2 | B1"]["letter_col"] == "a"
    assert res_i["cell_means"]["A1 | B1"]["letter_col"] == "b"
    assert res_i["cell_means"]["A1 | B2"]["letter_row"] == "A"
    assert res_i["cell_means"]["A1 | B1"]["letter_row"] == "B"


def test_v030_splitplot_dic_and_dbc_satterthwaite():
    from gemap_sr1.core.stats_ops import run_splitplot_anova

    rng = np.random.default_rng(77)
    recs = []
    wp_mu = {("Irrig", "N0"): 20.0, ("Irrig", "N1"): 35.0, ("Irrig", "N2"): 45.0, ("Sequeiro", "N0"): 18.0, ("Sequeiro", "N1"): 21.0, ("Sequeiro", "N2"): 22.0}
    for bl_i, bl in enumerate(["B1", "B2", "B3", "B4"]):
        bl_shift = (bl_i - 1.5) * 1.2
        for a in ("Irrig", "Sequeiro"):
            wp_noise = float(rng.normal(0, 0.8))  # erro de parcela (Erro A)
            for b in ("N0", "N1", "N2"):
                sub_noise = float(rng.normal(0, 0.25))  # erro de subparcela (Erro B)
                recs.append({"Bloco": bl, "Fator_A": a, "Fator_B": b, "Y": wp_mu[(a, b)] + bl_shift + wp_noise + sub_noise})

    res_dbc = run_splitplot_anova(recs, "Y", "Fator_A", "Fator_B", "Bloco", design_mode=1, alpha=0.05)
    assert res_dbc["design"] == "SPLITPLOT_DBC"
    assert res_dbc["df_block"] == 3 and res_dbc["df_a"] == 1 and res_dbc["df_err_a"] == 3
    assert res_dbc["df_b"] == 2 and res_dbc["df_ab"] == 2 and res_dbc["df_err_b"] == 12
    assert res_dbc["interaction_significant"] is True
    assert res_dbc["cv_a_pct"] > 0 and res_dbc["cv_b_pct"] > 0

    # Validação exata da fórmula de Satterthwaite (1946) com b = 3
    b_lv = 3
    exp_ms = (res_dbc["ms_err_a"] + (b_lv - 1) * res_dbc["ms_err_b"]) / float(b_lv)
    exp_df = ((res_dbc["ms_err_a"] + (b_lv - 1) * res_dbc["ms_err_b"]) ** 2) / (
        (res_dbc["ms_err_a"] ** 2) / res_dbc["df_err_a"]
        + (((b_lv - 1) * res_dbc["ms_err_b"]) ** 2) / res_dbc["df_err_b"]
    )
    assert math.isclose(res_dbc["satterthwaite_ms"], exp_ms, rel_tol=1e-6)
    assert math.isclose(res_dbc["satterthwaite_df"], exp_df, rel_tol=1e-6)

    res_dic = run_splitplot_anova(recs, "Y", "Fator_A", "Fator_B", "Bloco", design_mode=0, alpha=0.05)
    assert res_dic["design"] == "SPLITPLOT_DIC" and res_dic["df_block"] == 0 and res_dic["df_err_a"] == 6


def test_v030_tukey_kramer_alpha_001_and_expdes_r_commands():
    from gemap_sr1.core.stats_ops import assign_tukey_kramer_letters, build_expdes_r_commands

    means = {"T1": 20.0, "T2": 15.0, "T3": 10.0}
    ns = {"T1": 5, "T2": 3, "T3": 4}
    lets_05, hsd_05 = assign_tukey_kramer_letters(["T1", "T2", "T3"], means, ns, ms_err=4.0, df_err=9, alpha=0.05)
    lets_01, hsd_01 = assign_tukey_kramer_letters(["T1", "T2", "T3"], means, ns, ms_err=4.0, df_err=9, alpha=0.01)
    assert hsd_01 > hsd_05
    assert lets_05["T1"] == "a" and lets_05["T3"] != lets_05["T1"]

    cols = ["Tratamento", "Bloco", "Linha", "Coluna", "Fator_A", "Fator_B", "NDVI_Med"]
    expected_fns = {0: "dic(", 1: "dbc(", 2: "dql(", 3: "fat2.dic(", 4: "fat2.dbc(", 5: "psub2.dic(", 6: "psub2.dbc("}
    for code, fn_tok in expected_fns.items():
        cmds = build_expdes_r_commands(code, ["NDVI_Med"], cols, alpha=0.01)
        assert len(cmds) == 1 and fn_tok in cmds[0] and "sigT=0.01" in cmds[0]


def test_v030_01c_single_polygon_no_subdivide_and_01a_seeded_talhao_qgis4(qgis_app, tmp_path):
    from qgis.core import QgsCoordinateReferenceSystem, QgsProcessingContext, QgsProcessingFeedback, QgsProject, QgsVectorLayer
    from gemap_sr1.processing.algorithms import GemapFieldShape4PtsAlgorithm, GemapFieldShapePolyAlgorithm

    proj = QgsProject.instance()
    proj.setCrs(QgsCoordinateReferenceSystem.fromEpsgId(32721))
    fb = QgsProcessingFeedback()
    ctx = QgsProcessingContext()
    ctx.setProject(proj)

    # 1. 01C com 1 único polígono comercial e POLY_SUBDIVIDE=False -> NÃO subdivide, preserva atributo do usuário!
    single_gpkg = tmp_path / "talhao_unico.gpkg"
    _write_rich_gpkg(
        single_gpkg,
        [{"Proprietario": "Fazenda_Esperanca", "_rect": (780000.0, 7280000.0, 780100.0, 7280100.0)}],
        epsg=32721,
    )
    vl_single = QgsVectorLayer(str(single_gpkg), "talhao_unico", "ogr")
    out_01c = str(tmp_path / "out_01c_single.gpkg")
    alg_01c = GemapFieldShapePolyAlgorithm()
    alg_01c.initAlgorithm({})
    alg_01c.processAlgorithm(
        {
            "INPUT_POLY": vl_single,
            "POLY_SUBDIVIDE": False,
            "AREA_MODE": 1,  # TALHAO
            "N_ROWS": 4,
            "N_COLS": 5,
            "N_TREATS": 5,
            "TREAT_MODE": 0,
            "RANDOM_SEED": 0,
            "BUFFER_X": 0.5,
            "BUFFER_Y": 0.5,
            "CLOCKWISE_ORDER": True,
            "OUTPUT": out_01c,
        },
        ctx,
        fb,
    )
    vl_out = QgsVectorLayer(out_01c, "out", "ogr")
    assert vl_out.isValid() and vl_out.featureCount() == 1
    fnames = set(vl_out.fields().names())
    assert "Proprietario" in fnames and "Talhao" in fnames and "Area_ha" in fnames
    assert "Tratamento" not in fnames and "Bloco" not in fnames
    ft0 = next(vl_out.getFeatures())
    assert ft0["Proprietario"] == "Fazenda_Esperanca"
    assert 0.9 < float(ft0["Area_ha"]) < 1.1  # 100m x 100m = 1.0 ha

    # 2. 01A com RANDOM_SEED=42 reproduzível e modo TALHAO
    alg_01a = GemapFieldShape4PtsAlgorithm()
    alg_01a.initAlgorithm({})
    p_base = {
        "PT_1": "780000,7280020", "PT_2": "780030,7280020", "PT_3": "780030,7280000", "PT_4": "780000,7280000",
        "AREA_MODE": 0, "N_ROWS": 3, "N_COLS": 4, "N_TREATS": 4, "TREAT_MODE": 1, "RANDOM_SEED": 42,
        "BUFFER_X": 0.5, "BUFFER_Y": 0.5, "CLOCKWISE_ORDER": False,
    }
    o1, o2 = str(tmp_path / "seed1.gpkg"), str(tmp_path / "seed2.gpkg")
    alg_01a.processAlgorithm(dict(p_base, OUTPUT=o1), ctx, fb)
    alg_01a.processAlgorithm(dict(p_base, OUTPUT=o2), ctx, fb)
    t1 = [f["Tratamento"] for f in QgsVectorLayer(o1, "s1", "ogr").getFeatures()]
    t2 = [f["Tratamento"] for f in QgsVectorLayer(o2, "s2", "ogr").getFeatures()]
    assert t1 == t2 and len(t1) == 12


def test_v030_1d_plot_layout_editor_experimento_and_talhao_qgis4(qgis_app, tmp_path):
    from qgis.core import QgsVectorLayer
    from gemap_sr1.core.vector_ops import infer_vector_area_mode
    from gemap_sr1.gui.plot_layout_editor_dialog import PlotLayoutEditorDialog

    # 1. Experimento com coluna espectral pré-existente OSAVI_Med -> 1D preserva OSAVI_Med, renomeia, cola TSV e grava Fator_A/B
    exp_gpkg = tmp_path / "exp_1d.gpkg"
    rows = [
        {"Plot_ID": 1, "Linha": 1, "Coluna": 1, "Bloco": "B01", "Tratamento": "T01", "Codigo": "P001", "OSAVI_Med": 0.51},
        {"Plot_ID": 2, "Linha": 1, "Coluna": 2, "Bloco": "B01", "Tratamento": "T02", "Codigo": "P002", "OSAVI_Med": 0.62},
        {"Plot_ID": 3, "Linha": 2, "Coluna": 1, "Bloco": "B02", "Tratamento": "T02", "Codigo": "P003", "OSAVI_Med": 0.64},
        {"Plot_ID": 4, "Linha": 2, "Coluna": 2, "Bloco": "B02", "Tratamento": "T01", "Codigo": "P004", "OSAVI_Med": 0.53},
    ]
    _write_rich_gpkg(exp_gpkg, rows, epsg=32721)
    vl = QgsVectorLayer(str(exp_gpkg), "exp_1d", "ogr")
    assert vl.isValid()

    dlg = PlotLayoutEditorDialog(iface=None, initial_layer=vl)
    dlg.chk_factors.setChecked(True)
    # Cola matriz 2x2 do Excel (TSV)
    pasted = dlg.apply_clipboard_text("Testemunha\tDose_100N\nDose_100N\tTestemunha")
    assert pasted == 4
    # Preenche Fator_A / Fator_B nos metadados
    for m in dlg._features_meta:
        m["Fator_A"] = "A1" if m["Linha"] == 1 else "A2"
        m["Fator_B"] = "B1" if m["Coluna"] == 1 else "B2"
    assert dlg.apply_changes_to_layer() is True

    vl_reload = QgsVectorLayer(str(exp_gpkg), "exp_1d_r", "ogr")
    fnames = set(vl_reload.fields().names())
    assert {"Tratamento", "Fator_A", "Fator_B", "Area_ha", "OSAVI_Med"}.issubset(fnames)
    by_pid = {int(f["Plot_ID"]): f for f in vl_reload.getFeatures()}
    assert by_pid[1]["Tratamento"] == "Testemunha" and by_pid[2]["Tratamento"] == "Dose_100N"
    assert math.isclose(float(by_pid[1]["OSAVI_Med"]), 0.51, abs_tol=1e-4)
    assert float(by_pid[1]["Area_ha"]) > 0.0

    # 2. Modo Talhões Comerciais no Editor 1D
    tal_gpkg = tmp_path / "tal_1d.gpkg"
    _write_rich_gpkg(
        tal_gpkg,
        [
            {"Plot_ID": 1, "Talhao": "T1", "NDVI_Med": 0.72},
            {"Plot_ID": 2, "Talhao": "T2", "NDVI_Med": 0.65},
        ],
        epsg=32721,
    )
    vl_t = QgsVectorLayer(str(tal_gpkg), "tal_1d", "ogr")
    assert infer_vector_area_mode(vl_t) == "TALHAO"
    dlg_t = PlotLayoutEditorDialog(iface=None, initial_layer=vl_t)
    assert dlg_t.cmb_area_mode.currentIndex() == 1
    dlg_t._features_meta[0]["Talhao"] = "Pivo_Norte"
    dlg_t._features_meta[0]["Cultivar"] = "TMG_7063"
    assert dlg_t.apply_changes_to_layer() is True
    vl_t_r = QgsVectorLayer(str(tal_gpkg), "tal_1d_r", "ogr")
    f0 = next(vl_t_r.getFeatures())
    assert f0["Talhao"] == "Pivo_Norte" and f0["Cultivar"] == "TMG_7063"
    assert "Tratamento" not in set(vl_t_r.fields().names())


def test_v030_defaults_json_only_no_xlsx_or_r_across_02a_03b_03c_03d_qgis4(qgis_app, tmp_path):
    import json
    from qgis.core import QgsProcessingContext, QgsProcessingFeedback, QgsProject, QgsRasterLayer, QgsVectorLayer
    from gemap_sr1.processing.algorithms import (
        GemapFieldPlotAnalysisAlgorithm,
        GemapStatisticalAnalysisAlgorithm,
        GemapTimeSeriesAnalysisAlgorithm,
        GemapUnifiedPipelineAlgorithm,
    )

    fb = QgsProcessingFeedback()
    ctx = QgsProcessingContext()
    ctx.setProject(QgsProject.instance())

    # 1. 02A padrão -> gera JSON, ZERO .xlsx
    gt = (780000.0, 0.05, 0.0, 7280000.0, 0.0, -0.05)
    rgb_tif = tmp_path / "def_rgb.tif"
    _write_test_tif(
        rgb_tif,
        [np.full((30, 30), 70, dtype=np.uint8), np.full((30, 30), 175, dtype=np.uint8), np.full((30, 30), 55, dtype=np.uint8)],
        gt=gt, epsg=32721, dtype=gdal.GDT_Byte,
    )
    plots_gpkg = tmp_path / "def_plots.gpkg"
    _write_test_polygon_gpkg(plots_gpkg, [(780000.1, 7279998.6, 780001.4, 7279999.9)], epsg=32721)
    out_02a = tmp_path / "out_02a_def"
    alg_02a = GemapUnifiedPipelineAlgorithm()
    alg_02a.initAlgorithm({})
    res_02a = alg_02a.processAlgorithm(
        {
            "IMG_DATE": "081226", "INPUT_RASTER": QgsRasterLayer(str(rgb_tif), "rgb"),
            "INPUT_SHAPE": QgsVectorLayer(str(plots_gpkg), "p", "ogr"),
            "SENSOR_PRESET": 0, "CALC_EXGR": True, "REMOVE_SOIL": False, "FILTER_MODE": 3,
            "GROUP_OUTPUTS": False, "OUTPUT_FOLDER": str(out_02a),
        },
        ctx, fb,
    )
    assert os.path.isfile(res_02a["OUTPUT_JSON"])
    assert not glob.glob(str(out_02a / "**" / "*.xlsx"), recursive=True)

    # 2. 03B padrão (DBC) -> gera JSON, ZERO .xlsx, ZERO .R
    exp_gpkg = tmp_path / "OSAVI_081226.gpkg"
    exp_rows = []
    pid = 1
    for bl, bsh in [("B01", -0.02), ("B02", 0.0), ("B03", 0.02)]:
        for trt, base in [("T01", 0.42), ("T02", 0.58), ("T03", 0.74)]:
            exp_rows.append({"Plot_ID": pid, "Bloco": bl, "Tratamento": trt, "OSAVI_Med": base + bsh + 0.005 * (pid % 2)})
            pid += 1
    _write_rich_gpkg(exp_gpkg, exp_rows, epsg=32721, layer_name="OSAVI_081226")
    vl_exp = QgsVectorLayer(str(exp_gpkg), "OSAVI_081226", "ogr")

    out_03b = tmp_path / "out_03b_def"
    alg_03b = GemapStatisticalAnalysisAlgorithm()
    alg_03b.initAlgorithm({})
    res_03b = alg_03b.processAlgorithm(
        {
            "INPUT_LAYER": vl_exp, "IMG_DATE": "081226", "DESIGN_TYPE": 1,
            "SHOW_INTERACTIVE_REPORT": False, "GENERATE_CHARTS": True, "OUTPUT_FOLDER": str(out_03b),
        },
        ctx, fb,
    )
    assert os.path.isfile(res_03b["OUTPUT_JSON"])
    b3b = json.load(open(res_03b["OUTPUT_JSON"], encoding="utf-8"))
    assert b3b["schema_version"] == "1.0" and len(b3b["provenance"]["sha256"]) == 64
    assert not glob.glob(str(out_03b / "**" / "*.xlsx"), recursive=True)
    assert not glob.glob(str(out_03b / "**" / "*.R"), recursive=True)

    # 3. 03C padrão (Talhões) -> prioriza coluna Talhao, gera JSON, ZERO .xlsx, ZERO .R
    tal_gpkg = tmp_path / "NDVI_081226.gpkg"
    tal_rows = [
        {"Plot_ID": 1, "Talhao": "Norte", "NDVI_Med": 0.74},
        {"Plot_ID": 2, "Talhao": "Norte", "NDVI_Med": 0.76},
        {"Plot_ID": 3, "Talhao": "Norte", "NDVI_Med": 0.75},
        {"Plot_ID": 4, "Talhao": "Sul", "NDVI_Med": 0.42},
        {"Plot_ID": 5, "Talhao": "Sul", "NDVI_Med": 0.44},
        {"Plot_ID": 6, "Talhao": "Sul", "NDVI_Med": 0.41},
    ]
    _write_rich_gpkg(tal_gpkg, tal_rows, epsg=32721, layer_name="NDVI_081226")
    vl_tal = QgsVectorLayer(str(tal_gpkg), "NDVI_081226", "ogr")

    out_03c = tmp_path / "out_03c_def"
    alg_03c = GemapFieldPlotAnalysisAlgorithm()
    alg_03c.initAlgorithm({})
    res_03c = alg_03c.processAlgorithm(
        {
            "INPUT_LAYER": vl_tal, "IMG_DATE": "081226", "ANALYSIS_MODE": 0,
            "SHOW_INTERACTIVE_REPORT": False, "GENERATE_CHARTS": True, "OUTPUT_FOLDER": str(out_03c),
        },
        ctx, fb,
    )
    assert os.path.isfile(res_03c["OUTPUT_JSON"])
    b3c = json.load(open(res_03c["OUTPUT_JSON"], encoding="utf-8"))
    assert b3c["provenance"]["processing_params"]["field_id_col"] == "Talhao"
    assert {r["field_label"] for r in b3c["results"]} == {"Norte", "Sul"}
    assert all(isinstance(ci, dict) and ci.get("field_label") in ("Norte", "Sul") for ci in b3c["chart_items"])
    assert not glob.glob(str(out_03c / "**" / "*.xlsx"), recursive=True)
    assert not glob.glob(str(out_03c / "**" / "*.R"), recursive=True)

    # 4. 03D padrão (Série Temporal DBC + Talhão sem Tratamento) -> gera JSON, ZERO .xlsx, ZERO .R
    ts_dir = tmp_path / "ts_exp_dir"
    ts_dir.mkdir()
    _write_rich_gpkg(ts_dir / "OSAVI_011026.gpkg", exp_rows, epsg=32721, layer_name="OSAVI_011026")
    exp_rows_d2 = [dict(r, OSAVI_Med=r["OSAVI_Med"] + 0.15) for r in exp_rows]
    _write_rich_gpkg(ts_dir / "OSAVI_151026.gpkg", exp_rows_d2, epsg=32721, layer_name="OSAVI_151026")

    out_03d = tmp_path / "out_03d_def"
    alg_03d = GemapTimeSeriesAnalysisAlgorithm()
    alg_03d.initAlgorithm({})
    res_03d = alg_03d.processAlgorithm(
        {
            "LAYERS_OR_DIR": str(ts_dir), "ID_COL": "Plot_ID", "TREAT_COL": "Tratamento", "BLOCK_COL": "Bloco",
            "SHOW_INTERACTIVE_REPORT": False, "GENERATE_CHARTS": True, "OUTPUT_FOLDER": str(out_03d),
        },
        ctx, fb,
    )
    assert os.path.isfile(res_03d["OUTPUT_JSON"])
    b3d = json.load(open(res_03d["OUTPUT_JSON"], encoding="utf-8"))
    assert b3d["results"][0]["aacvv_anova"]["design"] == "DBC"  # Correção design_mode propagado!
    assert not glob.glob(str(out_03d / "**" / "*.xlsx"), recursive=True)
    assert not glob.glob(str(out_03d / "**" / "*.R"), recursive=True)

    # Série temporal em modo TALHAO (sem coluna Tratamento) -> aacvv_anova deve ser None
    ts_tal = tmp_path / "ts_tal_dir"
    ts_tal.mkdir()
    _write_rich_gpkg(ts_tal / "NDVI_011026.gpkg", tal_rows, epsg=32721, layer_name="NDVI_011026")
    _write_rich_gpkg(ts_tal / "NDVI_151026.gpkg", [dict(r, NDVI_Med=r["NDVI_Med"] + 0.1) for r in tal_rows], epsg=32721, layer_name="NDVI_151026")
    res_03d_tal = alg_03d.processAlgorithm(
        {
            "LAYERS_OR_DIR": str(ts_tal), "ID_COL": "Plot_ID", "TREAT_COL": "Tratamento", "BLOCK_COL": "Bloco",
            "SHOW_INTERACTIVE_REPORT": False, "GENERATE_CHARTS": False, "OUTPUT_FOLDER": str(tmp_path / "out_03d_tal"),
        },
        ctx, fb,
    )
    b3d_t = json.load(open(res_03d_tal["OUTPUT_JSON"], encoding="utf-8"))
    assert b3d_t["results"][0]["aacvv_anova"] is None


def test_v030_optional_xlsx_styled_and_r_scripts_when_enabled_qgis4(qgis_app, tmp_path):
    from qgis.core import QgsProcessingContext, QgsProcessingFeedback, QgsProject, QgsVectorLayer
    from gemap_sr1.processing.algorithms import GemapStatisticalAnalysisAlgorithm

    # Dados Split-Plot DBC 2x2 com 3 blocos
    rows = []
    pid = 1
    for bl, bsh in [("B1", -0.5), ("B2", 0.0), ("B3", 0.5)]:
        for fa, av in [("A1", 10.0), ("A2", 18.0)]:
            for fb_lv, bv in [("S1", 0.0), ("S2", 6.0)]:
                inter = 4.0 if (fa == "A2" and fb_lv == "S2") else 0.0
                rows.append({"Plot_ID": pid, "Bloco": bl, "Fator_A": fa, "Fator_B": fb_lv, "Prod_Med": av + bv + inter + bsh + 0.1 * (pid % 3)})
                pid += 1
    sp_gpkg = tmp_path / "Split_081226.gpkg"
    _write_rich_gpkg(sp_gpkg, rows, epsg=32721, layer_name="Split_081226")
    vl = QgsVectorLayer(str(sp_gpkg), "Split_081226", "ogr")

    fb = QgsProcessingFeedback()
    ctx = QgsProcessingContext()
    ctx.setProject(QgsProject.instance())
    out_dir = tmp_path / "out_opt_on"
    alg = GemapStatisticalAnalysisAlgorithm()
    alg.initAlgorithm({})
    res = alg.processAlgorithm(
        {
            "INPUT_LAYER": vl, "IMG_DATE": "081226", "DESIGN_TYPE": 6,
            "FACTOR_A_FIELD": "Fator_A", "FACTOR_B_FIELD": "Fator_B", "BLOCK_FIELD": "Bloco",
            "SHOW_INTERACTIVE_REPORT": False, "GENERATE_CHARTS": True,
            "EXPORT_XLSX": True, "EXPORT_R_SCRIPT": True, "OUTPUT_FOLDER": str(out_dir),
        },
        ctx, fb,
    )
    assert os.path.isfile(res["OUTPUT_JSON"])
    assert os.path.isfile(res["OUTPUT_XLSX"])
    r_files = glob.glob(str(out_dir / "**" / "*.R"), recursive=True)
    assert len(r_files) == 1
    r_txt = open(r_files[0], encoding="utf-8").read()
    assert "psub2.dbc(" in r_txt and "v0.50.0" in r_txt

    # Valida OpenXML nativo estilizado (xl/styles.xml + autoFilter)
    with zipfile.ZipFile(res["OUTPUT_XLSX"], "r") as zf:
        names = set(zf.namelist())
        assert "xl/styles.xml" in names
        ET.fromstring(zf.read("xl/styles.xml"))
        sheet1 = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
        assert "<autoFilter" in sheet1 and "<cols>" in sheet1


def test_v030_xlsx_formula_injection_guard(tmp_path):
    xlsx_p = str(tmp_path / "guard.xlsx")
    write_multi_sheet_xlsx(
        xlsx_p,
        [("Dados", ["Nome", "Valor", "Negativo"], [["=SUM(A1:A2)", "+10+2", -0.45], ["@CMD", "-formula", 1.25]])],
    )
    with zipfile.ZipFile(xlsx_p, "r") as zf:
        s1 = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
        assert "'=SUM(A1:A2)" in s1
        assert "'+10+2" in s1
        assert "'@CMD" in s1
        assert "'-formula" in s1
        assert "<v>-0.45</v>" in s1


def test_v030_cartographic_pdf_300dpi_experimental_talhoes_and_timeseries_qgis4(qgis_app, tmp_path):
    from qgis.core import QgsRasterLayer, QgsVectorLayer
    from gemap_sr1.core.cartographic_layout import export_bundle_to_cartographic_pdf
    from gemap_sr1.core.chart_engine import (
        render_factorial_or_splitplot_chart,
        render_time_series_chart,
        render_within_field_chart,
    )
    from gemap_sr1.core.report_bundle import create_report_bundle
    from gemap_sr1.core.stats_ops import run_factorial2_anova

    # Cria raster + vetor reais para a Prancha Cartográfica (Página 1 A4 Paisagem)
    gt = (780000.0, 0.25, 0.0, 7280020.0, 0.0, -0.25)
    r_tif = tmp_path / "OSAVI_081226.tif"
    _write_test_tif(r_tif, np.linspace(0.2, 0.85, 6400, dtype=np.float32).reshape(80, 80), gt=gt, epsg=32721)
    rl = QgsRasterLayer(str(r_tif), "OSAVI_081226")

    rows = []
    for i, (bl, a, b, y) in enumerate([
        ("B1", "A1", "B1", 0.30), ("B1", "A1", "B2", 0.72), ("B1", "A2", "B1", 0.75), ("B1", "A2", "B2", 0.35),
        ("B2", "A1", "B1", 0.32), ("B2", "A1", "B2", 0.74), ("B2", "A2", "B1", 0.77), ("B2", "A2", "B2", 0.37),
        ("B3", "A1", "B1", 0.31), ("B3", "A1", "B2", 0.73), ("B3", "A2", "B1", 0.76), ("B3", "A2", "B2", 0.36),
    ], 1):
        rows.append({"Plot_ID": i, "Bloco": bl, "Fator_A": a, "Fator_B": b, "Tratamento": f"{a}_{b}", "OSAVI_Med": y})
    v_gpkg = tmp_path / "exp_map.gpkg"
    _write_rich_gpkg(v_gpkg, rows, epsg=32721)
    vl = QgsVectorLayer(str(v_gpkg), "exp_map", "ogr")

    # 1. PDF Cartográfico Experimental (Fatorial DBC com interação)
    res_f = run_factorial2_anova(rows, "OSAVI_Med", "Fator_A", "Fator_B", block_col="Bloco", design_mode=1)
    chart_f = str(tmp_path / "chart_fat.png")
    render_factorial_or_splitplot_chart(res_f, chart_f)
    assert os.path.isfile(chart_f)

    bundle_exp = create_report_bundle(
        scope="EXPERIMENTAL",
        index_name="OSAVI",
        date_tag="081226",
        results=[res_f],
        study_metadata={"projeto": "Ensaio Soja GEMAP", "local": "Marechal Cândido Rondon - PR", "cultivo": "Soja"},
        chart_items=[{"path": chart_f, "variable": "OSAVI_Med", "field_label": ""}],
    )
    pdf_exp = str(tmp_path / "Relatorio_Cartografico_Exp.pdf")
    layout_exp, out_p = export_bundle_to_cartographic_pdf(
        bundle_exp, pdf_exp, vector_layer=vl, raster_layer=rl, plugin_dir=PLUGIN_DIR, dpi=300
    )
    assert os.path.isfile(out_p) and os.path.getsize(out_p) > 15000
    assert open(out_p, "rb").read(5) == b"%PDF-"
    assert layout_exp.pageCollection().pageCount() >= 2
    p0_sz = layout_exp.pageCollection().page(0).pageSize()
    p1_sz = layout_exp.pageCollection().page(1).pageSize()
    assert p0_sz.width() > p0_sz.height()  # Pág 1 = A4 Paisagem
    assert p1_sz.height() > p1_sz.width()  # Pág 2 = A4 Retrato

    # 2. PDF Cartográfico Talhões + Série Temporal
    w_res = run_within_field_analysis(rows[:6], "OSAVI_Med", [1, 2, 3, 4, 5, 6], [1, 1, 2, 2, 3, 3], field_label="Pivo_01")
    chart_w = render_within_field_chart(w_res, str(tmp_path / "chart_w.png"))
    bundle_tal = create_report_bundle(scope="TALHOES", index_name="OSAVI", date_tag="081226", results=[w_res], chart_items=[chart_w])
    pdf_tal = str(tmp_path / "Relatorio_Cartografico_Talhoes.pdf")
    layout_tal, _ = export_bundle_to_cartographic_pdf(bundle_tal, pdf_tal, vector_layer=vl, plugin_dir=PLUGIN_DIR, dpi=300)
    assert open(pdf_tal, "rb").read(5) == b"%PDF-" and layout_tal.pageCollection().pageCount() >= 2

    ts_res = run_time_series_analysis(
        [
            {"date": "011026", "date_label": "01/10/26", "records": rows[:4]},
            {"date": "151026", "date_label": "15/10/26", "records": [dict(r, OSAVI_Med=r["OSAVI_Med"] + 0.12) for r in rows[:4]]},
        ],
        "OSAVI_Med", id_col="Plot_ID", treat_col="Tratamento", block_col="Bloco", design_mode=0,
    )
    chart_ts = render_time_series_chart(ts_res, str(tmp_path / "chart_ts.png"))
    bundle_ts = create_report_bundle(scope="SERIE_TEMPORAL", index_name="OSAVI", date_tag="011026_a_151026", results=[ts_res], chart_items=[chart_ts])
    pdf_ts = str(tmp_path / "Relatorio_Cartografico_TS.pdf")
    layout_ts, _ = export_bundle_to_cartographic_pdf(bundle_ts, pdf_ts, vector_layer=vl, plugin_dir=PLUGIN_DIR, dpi=300)
    assert open(pdf_ts, "rb").read(5) == b"%PDF-" and layout_ts.pageCollection().pageCount() >= 2


def test_v030_03b_auto_export_pdf_e2e_qgis4(qgis_app, tmp_path):
    from qgis.core import QgsProcessingContext, QgsProcessingFeedback, QgsProject, QgsVectorLayer
    from gemap_sr1.processing.algorithms import GemapStatisticalAnalysisAlgorithm

    rows = []
    pid = 1
    for bl, bsh in [("B1", -0.2), ("B2", 0.0), ("B3", 0.2)]:
        for trt, mu in [("Testemunha", 0.40), ("Manejo_A", 0.62), ("Manejo_B", 0.78)]:
            rows.append({"Plot_ID": pid, "Bloco": bl, "Tratamento": trt, "OSAVI_Med": mu + bsh * 0.1 + 0.01 * (pid % 2)})
            pid += 1
    gpkg = tmp_path / "OSAVI_081226.gpkg"
    _write_rich_gpkg(gpkg, rows, epsg=32721)
    vl = QgsVectorLayer(str(gpkg), "OSAVI_081226", "ogr")

    fb = QgsProcessingFeedback()
    ctx = QgsProcessingContext()
    ctx.setProject(QgsProject.instance())
    out_dir = tmp_path / "out_autopdf"
    alg = GemapStatisticalAnalysisAlgorithm()
    alg.initAlgorithm({})
    params = {
        "INPUT_LAYER": vl, "IMG_DATE": "081226", "DESIGN_TYPE": 1,
        "SHOW_INTERACTIVE_REPORT": False, "GENERATE_CHARTS": True, "AUTO_EXPORT_PDF": True,
        "OUTPUT_FOLDER": str(out_dir),
    }
    alg.prepareAlgorithm(params, ctx, fb)
    res_p = alg.processAlgorithm(params, ctx, fb)
    res_post = alg.postProcessAlgorithm(ctx, fb)
    assert os.path.isfile(res_p["OUTPUT_JSON"])
    assert os.path.isfile(res_post["OUTPUT_PDF"])
    assert open(res_post["OUTPUT_PDF"], "rb").read(5) == b"%PDF-"
    assert not glob.glob(str(out_dir / "**" / "*.xlsx"), recursive=True)
    assert not glob.glob(str(out_dir / "**" / "*.R"), recursive=True)


def test_v030_stats_and_execution_dialogs_optional_defaults_qgis4(qgis_app, tmp_path):
    from qgis.core import QgsRasterLayer, QgsVectorLayer
    from gemap_sr1.gui.execution_dialog import GemapContextualExecutionDialog
    from gemap_sr1.gui.stats_execution_dialog import GemapStatsExecutionDialog

    # 1. Execution dialog: chk_export_xlsx inicia DESMARCADO (False)
    rgb_tif = tmp_path / "ed_rgb.tif"
    _write_test_tif(
        rgb_tif,
        [np.full((20, 20), 80, dtype=np.uint8), np.full((20, 20), 170, dtype=np.uint8), np.full((20, 20), 60, dtype=np.uint8)],
        gt=(780000.0, 0.05, 0.0, 7280000.0, 0.0, -0.05), epsg=32721, dtype=gdal.GDT_Byte,
    )
    gpkg = tmp_path / "ed_plots.gpkg"
    _write_rich_gpkg(
        gpkg,
        [{"Plot_ID": 1, "Linha": 1, "Coluna": 1, "Bloco": "B1", "Tratamento": "T1", "Fator_A": "A1", "Fator_B": "B1", "Area_ha": 0.01, "OSAVI_Med": 0.65}],
        epsg=32721,
    )
    rl = QgsRasterLayer(str(rgb_tif), "ed_rgb")
    vl = QgsVectorLayer(str(gpkg), "ed_plots", "ogr")
    rep = inspect_inputs(rl, input_mode="multiband", vector_source=vl, sensor_preset=0, profile_code=1)
    dlg_exec = GemapContextualExecutionDialog(
        iface=None, input_mode="multiband", raster_source=rl, shape_layer=vl,
        img_date_ddmmaa="081226", sensor_preset=0, profile_code=1, inspection_report=rep,
    )
    assert dlg_exec.chk_export_xlsx is not None and dlg_exec.chk_export_xlsx.isChecked() is False
    _, p_exec = dlg_exec.build_parameters(out_dir=str(tmp_path))
    assert p_exec["EXPORT_XLSX"] is False
    dlg_exec.chk_export_xlsx.setChecked(True)
    _, p_exec2 = dlg_exec.build_parameters(out_dir=str(tmp_path))
    assert p_exec2["EXPORT_XLSX"] is True

    # 2. Stats Execution Dialog (3A / 3B / 3C): .xlsx e .R desmarcados por padrão + visibilidade contextual
    dlg_exp = GemapStatsExecutionDialog(mode_key="experimental", initial_layer=vl, img_date_ddmmaa="081226")
    assert dlg_exp.chk_export_xlsx.isChecked() is False
    assert dlg_exp.chk_export_r.isChecked() is False
    assert "Area_ha" not in dlg_exp.var_checks and "Plot_ID" not in dlg_exp.var_checks
    assert "OSAVI_Med" in dlg_exp.var_checks

    # DQL (index 2) -> Linha/Coluna visíveis, Fator A/B ocultos
    dlg_exp.cmb_design.setCurrentIndex(2)
    assert dlg_exp.row_row.isHidden() is False and dlg_exp.row_col.isHidden() is False
    assert dlg_exp.row_fa.isHidden() is True and dlg_exp.row_fb.isHidden() is True

    # Split-Plot DBC (index 6) -> Fator A/B e Bloco visíveis, Tratamento oculto
    dlg_exp.cmb_design.setCurrentIndex(6)
    assert dlg_exp.row_fa.isHidden() is False and dlg_exp.row_fb.isHidden() is False
    assert dlg_exp.row_block.isHidden() is False and dlg_exp.row_treat.isHidden() is True
    assert "Parcela Principal" in dlg_exp.lbl_fa.text()

    alg_id, p_st = dlg_exp.build_parameters(out_dir=str(tmp_path))
    assert alg_id == "gemap_sr1:stats_graphics_pipeline"
    assert p_st["EXPORT_XLSX"] is False and p_st["EXPORT_R_SCRIPT"] is False

    dlg_tal = GemapStatsExecutionDialog(mode_key="talhoes", initial_layer=vl, img_date_ddmmaa="081226")
    assert dlg_tal.chk_export_xlsx.isChecked() is False and dlg_tal.chk_export_r.isChecked() is False

    dlg_ser = GemapStatsExecutionDialog(mode_key="series", img_date_ddmmaa="081226")
    assert dlg_ser.chk_export_xlsx.isChecked() is False and dlg_ser.chk_export_r.isChecked() is False


def test_v030_qt_compat_custom_wkt_crs_and_project_settings(qgis_app):
    from qgis.core import QgsCoordinateReferenceSystem
    from gemap_sr1.core.qt_compat import (
        create_memory_layer_preserve_crs,
        load_project_setting,
        save_project_setting,
    )

    custom_wkt = (
        'PROJCS["Local_Agronomy_TM",GEOGCS["WGS 84",DATUM["WGS_1984",'
        'SPHEROID["WGS 84",6378137,298.257223563]],PRIMEM["Greenwich",0],'
        'UNIT["degree",0.0174532925199433]],PROJECTION["Transverse_Mercator"],'
        'PARAMETER["latitude_of_origin",-24.5],PARAMETER["central_meridian",-54.0],'
        'PARAMETER["scale_factor",1.0],PARAMETER["false_easting",500000],'
        'PARAMETER["false_northing",10000000],UNIT["metre",1]]'
    )
    crs = QgsCoordinateReferenceSystem()
    crs.createFromWkt(custom_wkt)
    assert crs.isValid()
    vl = create_memory_layer_preserve_crs("custom_crs_test", crs)
    assert vl.isValid() and vl.crs().isValid() and not vl.crs().isGeographic()

    save_project_setting("test_roundtrip_str", "Unioeste_GEMAP", scope="gemap_sr1_test")
    save_project_setting("test_roundtrip_dict", {"a": 1, "ok": True}, scope="gemap_sr1_test")
    assert load_project_setting("test_roundtrip_str", default="", scope="gemap_sr1_test") == "Unioeste_GEMAP"
    assert load_project_setting("test_roundtrip_dict", default={}, scope="gemap_sr1_test") == {"a": 1, "ok": True}


def test_v030_report_bundle_nan_inf_sanitization_and_sha256(tmp_path):
    import json
    from gemap_sr1.core.report_bundle import (
        compute_provenance_sha256,
        create_report_bundle,
        load_report_bundle_json,
        save_report_bundle_json,
    )

    src_f = tmp_path / "dummy.gpkg"
    src_f.write_bytes(b"gemap-audit-payload")
    h1 = compute_provenance_sha256([str(src_f)], {"alpha": 0.05})
    h2 = compute_provenance_sha256([str(src_f)], {"alpha": 0.05})
    assert len(h1) == 64 and h1 == h2

    bundle = create_report_bundle(
        scope="EXPERIMENTAL",
        index_name="OSAVI",
        date_tag="081226",
        results=[{"val_nan": float("nan"), "val_inf": float("inf"), "arr": np.array([1.0, np.nan, 3.0])}],
        source_paths=[str(src_f)],
    )
    jpath = str(tmp_path / "strict_bundle.json")
    save_report_bundle_json(bundle, jpath)
    loaded = load_report_bundle_json(jpath)
    assert loaded["results"][0]["val_nan"] is None
    assert loaded["results"][0]["val_inf"] is None
    assert loaded["results"][0]["arr"] == [1.0, None, 3.0]
    raw_txt = open(jpath, "r", encoding="utf-8").read()
    assert "NaN" not in raw_txt and "Infinity" not in raw_txt
    assert json.loads(raw_txt)["schema_version"] == "1.0"


def test_v030_02d_multi_raster_batch_respects_export_xlsx_flag_qgis4(qgis_app, tmp_path):
    from qgis.core import QgsProcessingContext, QgsProcessingFeedback, QgsProject, QgsRasterLayer, QgsVectorLayer
    from gemap_sr1.processing.algorithms import GemapPrecomputedIndexAlgorithm

    gt = (780000.0, 0.05, 0.0, 7280000.0, 0.0, -0.05)
    t1 = tmp_path / "Mapa_NDVI_081226.tif"
    t2 = tmp_path / "Mapa_NDRE_081226.tif"
    _write_test_tif(t1, np.linspace(0.3, 0.8, 900, dtype=np.float32).reshape(30, 30), gt=gt, epsg=32721)
    _write_test_tif(t2, np.linspace(0.1, 0.5, 900, dtype=np.float32).reshape(30, 30), gt=gt, epsg=32721)
    plots_gpkg = tmp_path / "p_02d.gpkg"
    _write_test_polygon_gpkg(plots_gpkg, [(780000.1, 7279998.6, 780001.4, 7279999.9)], epsg=32721)

    rl1 = QgsRasterLayer(str(t1), "Mapa_NDVI_081226")
    rl2 = QgsRasterLayer(str(t2), "Mapa_NDRE_081226")
    vl = QgsVectorLayer(str(plots_gpkg), "p_02d", "ogr")
    fb = QgsProcessingFeedback()
    ctx = QgsProcessingContext()
    ctx.setProject(QgsProject.instance())

    alg = GemapPrecomputedIndexAlgorithm()
    alg.initAlgorithm({})

    # 1. Padrão (EXPORT_XLSX=False) -> 0 arquivos .xlsx, 1 .json e 2 subcamadas no GPKG
    out_no = tmp_path / "out_02d_no_xlsx"
    res_no = alg.processAlgorithm(
        {
            "INPUT_RASTERS_MULTI": [rl1, rl2], "IMG_DATE": "081226", "INPUT_SHAPE": vl,
            "FILTER_MODE": 3, "GROUP_OUTPUTS": False, "OUTPUT_FOLDER": str(out_no),
        },
        ctx, fb,
    )
    assert os.path.isfile(res_no["OUTPUT_JSON"])
    assert not glob.glob(str(out_no / "**" / "*.xlsx"), recursive=True)
    subs = {nm for _u, nm in iter_vector_sublayers_from_path(str(out_no / "Vetores" / "GEMAP_081226.gpkg"))}
    assert subs == {"NDVI_081226", "NDRE_081226"}

    # 2. Com EXPORT_XLSX=True -> gera 2 planilhas .xlsx (uma por índice no lote)
    out_yes = tmp_path / "out_02d_with_xlsx"
    alg.processAlgorithm(
        {
            "INPUT_RASTERS_MULTI": [rl1, rl2], "IMG_DATE": "081226", "INPUT_SHAPE": vl,
            "FILTER_MODE": 3, "GROUP_OUTPUTS": False, "EXPORT_XLSX": True, "OUTPUT_FOLDER": str(out_yes),
        },
        ctx, fb,
    )
    xlsx_files = sorted(glob.glob(str(out_yes / "**" / "*.xlsx"), recursive=True))
    assert len(xlsx_files) == 2


def test_v030_report_dialogs_on_demand_callbacks_and_composer_qgis4(qgis_app, tmp_path):
    from qgis.core import QgsProject
    from gemap_sr1.core.cartographic_layout import open_bundle_in_qgis_composer
    from gemap_sr1.core.report_bundle import create_report_bundle
    from gemap_sr1.gui.field_report_dialog import RelatorioTalhoesDialog
    from gemap_sr1.gui.report_dialog import RelatorioEstatisticoDialog

    res_exp = run_anova_and_tukey(
        [
            {"Tratamento": "T1", "Bloco": "B1", "Y": 10.0}, {"Tratamento": "T1", "Bloco": "B2", "Y": 11.0},
            {"Tratamento": "T2", "Bloco": "B1", "Y": 20.0}, {"Tratamento": "T2", "Bloco": "B2", "Y": 21.0},
        ],
        "Y", "Tratamento", "Bloco", design_mode=1,
    )
    bundle = create_report_bundle(scope="EXPERIMENTAL", index_name="Y", date_tag="081226", results=[res_exp])

    called = {"xlsx": 0, "r": 0}
    dlg_e = RelatorioEstatisticoDialog(
        [res_exp], [], str(tmp_path), "", PLUGIN_DIR,
        report_bundle=bundle,
        on_export_xlsx=lambda: (called.__setitem__("xlsx", called["xlsx"] + 1) or str(tmp_path / "x.xlsx")),
        on_export_r=lambda: (called.__setitem__("r", called["r"] + 1) or str(tmp_path / "a.R")),
    )
    assert "v0.50.0" in dlg_e.windowTitle()

    w_res = run_within_field_analysis([{"Y": 0.4}, {"Y": 0.6}, {"Y": 0.8}], "Y", [1, 2, 3], [1, 2, 3], field_label="T01")
    dlg_f = RelatorioTalhoesDialog(0, [w_res], [], str(tmp_path), "", PLUGIN_DIR)
    assert "v0.50.0" in dlg_f.windowTitle()

    proj = QgsProject.instance()
    layout = open_bundle_in_qgis_composer(bundle, iface=None, project=proj, plugin_dir=PLUGIN_DIR)
    assert proj.layoutManager().layoutByName(layout.name()) is not None
    proj.layoutManager().removeLayout(layout)


def test_v030_build_zip_cross_version_validator():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "gemap_build_zip",
        os.path.join(WORKSPACE, "scripts", "build_zip.py"),
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    meta, n_py = mod.validate_plugin()
    assert meta["version"].strip() == "0.50.0"
    assert n_py >= 34


# ---------------------------------------------------------------------------
# Novos testes v0.40.0: Responsável Técnico x Instituição, Ficha Técnica de Índices,
# Limpeza de Legenda (Banda 1 Gray / 3 decimais), Grade Inferior/Direita e Rótulos Orientados
# ---------------------------------------------------------------------------

def test_v040_index_technical_catalog_covers_all_app_indices():
    from gemap_sr1.core.raster_ops import ALL_INDICES_LIST
    from gemap_sr1.core.workflow_specs import (
        INDEX_TECHNICAL_CATALOG,
        resolve_index_technical_info,
    )

    for idx_nm in ALL_INDICES_LIST:
        assert idx_nm in INDEX_TECHNICAL_CATALOG
        info = resolve_index_technical_info(idx_nm)
        assert info["code"] == idx_nm
        assert len(info["formula"]) >= 5
        assert len(info["rationale"]) >= 25
        assert len(info["reference"]) >= 4

    for extra_tok, expected_code in [
        ("EXGR_100126", "EXGR"),
        ("TempC_081226", "Temp °C"),
        ("Temp_Celsius_081226", "Temp °C"),
        ("CWSI_Estresse_081226", "CWSI"),
        ("Plantas_Daninhas_081226", "Daninhas"),
        ("FCV_Pct", "FCV%"),
        ("CHM_100126", "CHM"),
        ("LAI_100126", "LAI"),
    ]:
        info = resolve_index_technical_info(extra_tok)
        assert info["code"] == expected_code
        assert info["formula"] and info["rationale"]

    # Fallback elegante para variável externa 02D
    fb_info = resolve_index_technical_info("EVI_CUSTOM_100126")
    assert fb_info["code"] == "EVI_CUSTOM"
    assert "02D" in fb_info["formula"]


def test_v040_separate_technical_responsible_and_institution_pipeline(qgis_app, tmp_path):
    from qgis.PyQt.QtWidgets import QLabel
    from qgis.core import (
        QgsCoordinateReferenceSystem,
        QgsFeature,
        QgsField,
        QgsGeometry,
        QgsPointXY,
        QgsProcessingContext,
        QgsProcessingFeedback,
        QgsProject,
        QgsVectorLayer,
    )
    from qgis.PyQt.QtCore import QVariant
    from gemap_sr1.core.pdf_exporter import PdfReportMetadataDialog, build_metadata_html_block
    from gemap_sr1.core.report_bundle import (
        create_report_bundle,
        load_persisted_study_metadata,
        load_report_bundle_json,
        save_persisted_study_metadata,
        save_report_bundle_json,
    )
    from gemap_sr1.gui.field_report_dialog import RelatorioTalhoesDialog
    from gemap_sr1.gui.report_dialog import RelatorioEstatisticoDialog
    from gemap_sr1.gui.stats_execution_dialog import GemapStatsExecutionDialog
    from gemap_sr1.processing.algorithms import (
        GemapFieldPlotAnalysisAlgorithm,
        GemapStatisticalAnalysisAlgorithm,
        GemapTimeSeriesAnalysisAlgorithm,
    )

    # 1. Migração automática de registro legado multilinhas (nome + instituição no mesmo campo)
    save_persisted_study_metadata({
        "responsavel": "Arlindo Fabrício Corrêia\nGEMAP / Unioeste",
        "instituicao": "",
    })
    migrated = load_persisted_study_metadata()
    assert migrated["responsavel"] == "Arlindo Fabrício Corrêia"
    assert migrated["instituicao"] == "GEMAP / Unioeste"

    # 2. PdfReportMetadataDialog e HTML block com campos distintos
    save_persisted_study_metadata({
        "responsavel": "Prof. Dr. Arlindo Fabrício Corrêia",
        "instituicao": "Unioeste — CCA / GEMAP",
    })
    mdlg = PdfReportMetadataDialog(default_title="Milho EXGR")
    lbls = [w.text() for w in mdlg.findChildren(QLabel)]
    assert any("Responsável Técnico" in t for t in lbls)
    assert any("Instituição de Pesquisa" in t for t in lbls)
    assert mdlg.txt_resp.text() == "Prof. Dr. Arlindo Fabrício Corrêia"
    assert mdlg.txt_inst.text() == "Unioeste — CCA / GEMAP"
    mdlg.close()

    html = build_metadata_html_block(mdlg.metadata)
    assert "Responsável Técnico" in html and "Instituição de Pesquisa" in html
    assert "Unioeste — CCA / GEMAP" in html

    # 3. Assistente 3A/3B/3C e parâmetros STUDY_RESPONSIBLE / STUDY_INSTITUTION em 03B/03C/03D
    vl = QgsVectorLayer("Polygon?crs=EPSG:32721", "EXGR_100126", "memory")
    pr = vl.dataProvider()
    pr.addAttributes([
        QgsField("Plot_ID", QVariant.Int),
        QgsField("Tratamento", QVariant.String),
        QgsField("Bloco", QVariant.String),
        QgsField("EXGR_Med", QVariant.Double),
    ])
    vl.updateFields()
    feats = []
    pid = 0
    for b in range(1, 4):
        for t in range(1, 4):
            pid += 1
            x0, y0 = 700000.0 + t * 12.0, 7240000.0 + b * 12.0
            ft = QgsFeature(vl.fields())
            ft.setGeometry(QgsGeometry.fromPolygonXY([[
                QgsPointXY(x0, y0), QgsPointXY(x0 + 10, y0),
                QgsPointXY(x0 + 10, y0 + 10), QgsPointXY(x0, y0 + 10), QgsPointXY(x0, y0)
            ]]))
            ft.setAttributes([pid, f"T{t:02d}", f"B{b:02d}", round(0.10 + 0.05 * t + 0.01 * b, 4)])
            feats.append(ft)
    pr.addFeatures(feats)
    vl.updateExtents()

    for mode_k in ("experimental", "talhoes", "series"):
        dlg_exec = GemapStatsExecutionDialog(mode_key=mode_k, initial_layer=vl)
        dlg_exec.txt_responsavel.setText("Eng. Agr. Responsável")
        dlg_exec.txt_instituicao.setText("Instituto Agronômico Parceiro")
        _, params = dlg_exec.build_parameters(out_dir=str(tmp_path))
        assert params["STUDY_RESPONSIBLE"] == "Eng. Agr. Responsável"
        assert params["STUDY_INSTITUTION"] == "Instituto Agronômico Parceiro"
        dlg_exec.close()

    for alg_cls in (
        GemapStatisticalAnalysisAlgorithm,
        GemapFieldPlotAnalysisAlgorithm,
        GemapTimeSeriesAnalysisAlgorithm,
    ):
        alg = alg_cls()
        alg.initAlgorithm({})
        assert alg.parameterDefinition("STUDY_RESPONSIBLE") is not None
        assert alg.parameterDefinition("STUDY_INSTITUTION") is not None

    proj = QgsProject.instance()
    proj.clear()
    proj.addMapLayer(vl)
    proj.setCrs(QgsCoordinateReferenceSystem("EPSG:32721"))
    ctx = QgsProcessingContext(); ctx.setProject(proj)
    fb = QgsProcessingFeedback()
    alg_exp = GemapStatisticalAnalysisAlgorithm()
    alg_exp.initAlgorithm({})
    params_exp = {
        "INPUT_LAYER": vl, "IMG_DATE": "100126", "DESIGN_TYPE": 1,
        "TREAT_FIELD": "Tratamento", "BLOCK_FIELD": "Bloco", "RESPONSE_FIELDS": "EXGR_Med",
        "STUDY_RESPONSIBLE": "Dra. Ana Pesquisadora",
        "STUDY_INSTITUTION": "EMBRAPA / Parceria GEMAP",
        "SHOW_INTERACTIVE_REPORT": False, "GENERATE_CHARTS": False,
        "AUTO_EXPORT_PDF": False, "EXPORT_XLSX": False, "EXPORT_R_SCRIPT": False,
        "OUTPUT_FOLDER": str(tmp_path / "out_03b_v040"),
    }
    alg_exp.prepareAlgorithm(params_exp, ctx, fb)
    res_exp = alg_exp.processAlgorithm(params_exp, ctx, fb)
    b_disk = load_report_bundle_json(res_exp["OUTPUT_JSON"])
    assert b_disk["study_metadata"]["responsavel"] == "Dra. Ana Pesquisadora"
    assert b_disk["study_metadata"]["instituicao"] == "EMBRAPA / Parceria GEMAP"

    # 4. Sincronização inline nos diálogos interativos de relatório
    json_s = str(tmp_path / "sync_v040.json")
    b_sync = create_report_bundle("EXPERIMENTAL", "EXGR", "100126", [])
    save_report_bundle_json(b_sync, json_s)
    dlg_r = RelatorioEstatisticoDialog([], [], str(tmp_path), "", PLUGIN_DIR, report_bundle=b_sync, json_path=json_s)
    dlg_r.txt_responsavel.setText("Pesquisador Editado")
    dlg_r.txt_instituicao.setText("Universidade Parceira")
    dlg_r._sync_responsible_to_bundle()
    assert load_report_bundle_json(json_s)["study_metadata"]["responsavel"] == "Pesquisador Editado"
    assert load_report_bundle_json(json_s)["study_metadata"]["instituicao"] == "Universidade Parceira"
    dlg_r.close()

    dlg_t = RelatorioTalhoesDialog(0, [], [], str(tmp_path), "", PLUGIN_DIR, report_bundle=b_sync, json_path=json_s)
    dlg_t.txt_responsavel.setText("Consultor Campo")
    dlg_t.txt_instituicao.setText("Cooperativa Agrícola")
    dlg_t._sync_responsible_to_bundle()
    assert load_report_bundle_json(json_s)["study_metadata"]["responsavel"] == "Consultor Campo"
    assert load_report_bundle_json(json_s)["study_metadata"]["instituicao"] == "Cooperativa Agrícola"
    dlg_t.close()


def test_v040_cartographic_plate_legend_index_card_clean_band_and_oriented_halo_labels(qgis_app, tmp_path):
    from qgis.core import (
        QgsCoordinateReferenceSystem,
        QgsFeature,
        QgsField,
        QgsGeometry,
        QgsLayoutItemLabel,
        QgsLayoutItemLegend,
        QgsLayoutItemMap,
        QgsLayoutItemMapGrid,
        QgsLegendStyle,
        QgsPalLayerSettings,
        QgsPointXY,
        QgsProject,
        QgsRasterLayer,
        QgsVectorLayer,
    )
    from qgis.PyQt.QtCore import QVariant
    from gemap_sr1.core.cartographic_layout import (
        build_cartographic_print_layout,
        export_bundle_to_cartographic_pdf,
    )
    from gemap_sr1.core.raster_ops import apply_raster_qml_style
    from gemap_sr1.core.report_bundle import create_report_bundle
    from gemap_sr1.core.vector_ops import apply_plot_summary_style

    proj = QgsProject.instance()
    proj.clear()

    # Parcelas inclinadas (-57°) com atributos completos
    vl = QgsVectorLayer("Polygon?crs=EPSG:32721", "EXGR_100126", "memory")
    pr = vl.dataProvider()
    pr.addAttributes([
        QgsField("Tratamento", QVariant.String),
        QgsField("Bloco", QVariant.String),
        QgsField("EXGR_Med", QVariant.Double),
        QgsField("EXGR_P_Alto", QVariant.Double),
        QgsField("EXGR_P_Medio", QVariant.Double),
        QgsField("EXGR_P_Baixo", QVariant.Double),
    ])
    vl.updateFields()
    rad = math.radians(-57.0)
    ux, uy = math.cos(rad), math.sin(rad)
    vx, vy = -math.sin(rad), math.cos(rad)
    feats = []
    for b in range(3):
        for t in range(4):
            cx = 775280.0 + b * 48.0 * ux + t * 16.5 * vx
            cy = 7267730.0 + b * 48.0 * uy + t * 16.5 * vy
            p0 = QgsPointXY(cx, cy)
            p1 = QgsPointXY(cx + 42.0 * ux, cy + 42.0 * uy)
            p2 = QgsPointXY(p1.x() + 13.0 * vx, p1.y() + 13.0 * vy)
            p3 = QgsPointXY(cx + 13.0 * vx, cy + 13.0 * vy)
            ft = QgsFeature(vl.fields())
            ft.setGeometry(QgsGeometry.fromPolygonXY([[p0, p1, p2, p3, p0]]))
            ft.setAttributes([f"T{t + 1:02d}", f"B{b + 1:02d}", round(0.18 - 0.04 * b, 4), 35.0, 55.0, 10.0])
            feats.append(ft)
    pr.addFeatures(feats)
    vl.updateExtents()
    apply_plot_summary_style(vl, metric_name="EXGR", enable_labels=True)

    # Raster EXGR sintético
    tif_p = str(tmp_path / "EXGR_100126.tif")
    ext = vl.extent()
    ds = gdal.GetDriverByName("GTiff").Create(tif_p, 80, 80, 1, gdal.GDT_Float32)
    ds.SetGeoTransform((ext.xMinimum() - 5, (ext.width() + 10) / 80.0, 0, ext.yMaximum() + 5, 0, -(ext.height() + 10) / 80.0))
    srs = osr.SpatialReference(); srs.ImportFromEPSG(32721); ds.SetProjection(srs.ExportToWkt())
    ds.GetRasterBand(1).WriteArray(np.linspace(-0.3266, 0.2794, 6400, dtype=np.float32).reshape(80, 80))
    ds = None
    rl = QgsRasterLayer(tif_p, "EXGR_100126")
    assert rl.isValid()
    apply_raster_qml_style(rl, -0.326596, 0.279425)

    proj.addMapLayer(vl)
    proj.addMapLayer(rl)
    proj.setCrs(QgsCoordinateReferenceSystem("EPSG:32721"))

    bundle = create_report_bundle(
        scope="EXPERIMENTAL",
        index_name="EXGR",
        date_tag="100126",
        results=[],
        study_metadata={
            "responsavel": "Prof. Dr. Arlindo Fabrício Corrêia",
            "instituicao": "GEMAP / CCA / Unioeste",
            "projeto": "Validação v0.40.0",
        },
        spatial_context={"crs_authid": "EPSG:32721", "vector_layer_id": vl.id(), "raster_layer_id": rl.id()},
        processing_params={"design_code": 1, "treat_field": "Tratamento", "block_field": "Bloco"},
    )

    layout = build_cartographic_print_layout(
        bundle, project=proj, vector_layer=vl, raster_layer=rl, plugin_dir=PLUGIN_DIR, include_charts=False
    )

    # 1. Verifica textos na Página 0 (Prancha) e Página 1 (Laudo)
    p0_txts = [it.text() for it in layout.items() if isinstance(it, QgsLayoutItemLabel) and it.page() == 0]
    p1_txts = [it.text() for it in layout.items() if isinstance(it, QgsLayoutItemLabel) and it.page() == 1]
    assert any("Responsável Técnico: Prof. Dr. Arlindo Fabrício Corrêia" in t for t in p0_txts)
    assert any("Instituição de Pesquisa: GEMAP / CCA / Unioeste" in t for t in p0_txts)
    assert any("EXGR — Excesso Verde menos Excesso Vermelho" in t for t in p0_txts)
    assert any("Fórmula:" in t and "Base lógica:" in t and "Meyer & Neto (2008)" in t for t in p0_txts)
    assert any("Responsável Técnico: Prof. Dr. Arlindo Fabrício Corrêia" in t and "Instituição de Pesquisa: GEMAP / CCA / Unioeste" in t for t in p1_txts)

    # 2. Verifica legenda limpa (sem 'Band 1 (Gray)', títulos diferenciados, 3 decimais na rampa e DejaVu Sans)
    legends = [it for it in layout.items() if isinstance(it, QgsLayoutItemLegend)]
    assert len(legends) == 1
    leg = legends[0]
    assert leg.title() == "LEGENDA"
    assert leg.rstyle(QgsLegendStyle.Style.Title).textFormat().font().family() == "DejaVu Sans"
    r_node = leg.model().rootGroup().findLayer(rl.id())
    assert r_node is not None
    r_leg_nodes = leg.model().layerLegendNodes(r_node)
    assert not any("band " in str(n.data(0) or "").lower() or "banda " in str(n.data(0) or "").lower() for n in r_leg_nodes)
    assert rl.renderer().shader().rasterShaderFunction().legendSettings().numericFormat().numberDecimalPlaces() == 3

    # 3. Verifica grade (Inferior/Direita vertical, 0 decimais, 6.5 pt) e rótulos com halo + rotação
    maps = [it for it in layout.items() if isinstance(it, QgsLayoutItemMap)]
    grid = maps[0].grids().grid(0)
    assert grid.annotationPrecision() == 0
    assert grid.annotationDisplay(QgsLayoutItemMapGrid.BorderSide.Top) == QgsLayoutItemMapGrid.DisplayMode.HideAll
    assert grid.annotationDisplay(QgsLayoutItemMapGrid.BorderSide.Left) == QgsLayoutItemMapGrid.DisplayMode.HideAll
    assert grid.annotationDirection(QgsLayoutItemMapGrid.BorderSide.Right) == QgsLayoutItemMapGrid.AnnotationDirection.Vertical

    ls = vl.labeling().settings()
    assert ls.format().background().enabled() is False
    assert ls.format().buffer().enabled() is True
    assert ls.dataDefinedProperties().isActive(QgsPalLayerSettings.Property.LabelRotation) is True

    # 4. Exporta PDF 300 DPI válido
    pdf_out = str(tmp_path / "prancha_v040.pdf")
    export_bundle_to_cartographic_pdf(
        bundle, pdf_out, project=proj, vector_layer=vl, raster_layer=rl, include_charts=False, plugin_dir=PLUGIN_DIR, dpi=300
    )
    assert os.path.isfile(pdf_out) and os.path.getsize(pdf_out) > 15000
    with open(pdf_out, "rb") as fh:
        assert fh.read(5) == b"%PDF-"


# ---------------------------------------------------------------------------
# Novos testes v0.41.0: Modo Talhões como padrão em todo o complemento +
# Séries Temporais por Índice/Camadas + Malha Intra-Talhão + Mapa Δ Índice
# ---------------------------------------------------------------------------

def test_v041_talhao_default_mode_across_plugin_while_keeping_experimental_qgis4(qgis_app, tmp_path):
    from qgis.core import QgsVectorLayer
    from gemap_sr1.core.vector_ops import AREA_MODE_TALHAO, build_design_fields, infer_vector_area_mode
    from gemap_sr1.gui.plot_layout_editor_dialog import PlotLayoutEditorDialog
    from gemap_sr1.gui.stats_execution_dialog import GemapStatsExecutionDialog
    from gemap_sr1.processing.algorithms import (
        GemapFieldShape4PtsAlgorithm,
        GemapFieldShapeDimsAlgorithm,
        GemapFieldShapePolyAlgorithm,
        GemapTimeSeriesAnalysisAlgorithm,
    )

    # 1. infer_vector_area_mode: camadas sem Tratamento (inclusive apenas com 'id') -> TALHAO por padrão
    raw_gpkg = tmp_path / "raw_talhoes.gpkg"
    _write_rich_gpkg(raw_gpkg, [{"id": 1, "EXGR_Med": 0.42}, {"id": 2, "EXGR_Med": 0.55}], epsg=32721)
    vl_raw = QgsVectorLayer(str(raw_gpkg), "EXGR_261026", "ogr")
    assert infer_vector_area_mode(vl_raw) == "TALHAO"
    assert infer_vector_area_mode(None) == "TALHAO"

    # Camada com Tratamento continua sendo inferida como EXPERIMENTO
    exp_gpkg = tmp_path / "exp_check.gpkg"
    _write_rich_gpkg(exp_gpkg, [{"Plot_ID": 1, "Tratamento": "T01", "Bloco": "B01", "EXGR_Med": 0.40}], epsg=32721)
    vl_exp = QgsVectorLayer(str(exp_gpkg), "EXGR_100126", "ogr")
    assert infer_vector_area_mode(vl_exp) == "EXPERIMENTO"

    # build_design_fields() padrão gera esquema TALHAO (sem Tratamento/Bloco)
    f_def = set(build_design_fields().names())
    assert "Talhao" in f_def and "Tratamento" not in f_def and "Bloco" not in f_def

    # 2. 01A / 01B / 01C: AREA_MODE padrão = 1 (TALHAO); 01C POLY_SUBDIVIDE padrão = False
    for cls_g in (GemapFieldShape4PtsAlgorithm, GemapFieldShapeDimsAlgorithm, GemapFieldShapePolyAlgorithm):
        a = cls_g()
        a.initAlgorithm({})
        assert int(a.parameterDefinition("AREA_MODE").defaultValue()) == AREA_MODE_TALHAO
    a_poly = GemapFieldShapePolyAlgorithm()
    a_poly.initAlgorithm({})
    assert bool(a_poly.parameterDefinition("POLY_SUBDIVIDE").defaultValue()) is False

    # 3. Editor 1D abre em Modo Talhões por padrão em camada bruta e oculta barra de sorteio experimental
    dlg_1d = PlotLayoutEditorDialog(iface=None, initial_layer=vl_raw)
    assert dlg_1d.cmb_area_mode.currentIndex() == 1
    assert dlg_1d.w_rand_row.isHidden() is True
    assert "Talhões" in dlg_1d.tabs.tabText(0)
    # Alternar para Modo Experimental revela sorteio e Fator_A/B
    dlg_1d.cmb_area_mode.setCurrentIndex(0)
    assert dlg_1d.w_rand_row.isHidden() is False
    dlg_1d.close()

    # 4. GemapStatsExecutionDialog abre em "talhoes" por padrão e 03D abre em Modo Talhões (ANALYSIS_MODE=0)
    dlg_def = GemapStatsExecutionDialog(initial_layer=vl_raw)
    assert dlg_def.mode_key == "talhoes"
    dlg_def.close()

    dlg_ts = GemapStatsExecutionDialog(mode_key="series", initial_layer=vl_raw)
    assert dlg_ts.cmb_ts_mode.currentIndex() == 0
    assert dlg_ts.w_ts_exp_box.isHidden() is True
    dlg_ts.cmb_ts_mode.setCurrentIndex(1)
    assert dlg_ts.w_ts_exp_box.isHidden() is False
    dlg_ts.close()

    a_ts = GemapTimeSeriesAnalysisAlgorithm()
    a_ts.initAlgorithm({})
    assert int(a_ts.parameterDefinition("ANALYSIS_MODE").defaultValue()) == 0
    assert str(a_ts.parameterDefinition("TREAT_COL").defaultValue() or "") == ""


def test_v041_time_series_single_talhao_spatial_grid_and_zone_fallback(tmp_path):
    from gemap_sr1.core.raster_ops import extract_paired_spatial_grid_series

    # Cria 3 rasters sintéticos sobre 1 único talhão (N = 1 polígono) com evolução clara e padrão espacial estável
    gt = (780000.0, 1.0, 0.0, 7280060.0, 0.0, -1.0)
    yy, xx = np.mgrid[0:60, 0:60].astype(np.float32)
    grad = 0.002 * xx + 0.0015 * yy  # gradiente espacial consistente nas 3 datas
    r1 = tmp_path / "EXGR_011026.tif"
    r2 = tmp_path / "EXGR_161026.tif"
    r3 = tmp_path / "EXGR_311026.tif"
    _write_test_tif(r1, (0.20 + grad).astype(np.float32), gt=gt, epsg=32721)
    _write_test_tif(r2, (0.42 + grad).astype(np.float32), gt=gt, epsg=32721)
    _write_test_tif(r3, (0.68 + grad).astype(np.float32), gt=gt, epsg=32721)

    ring = ogr.Geometry(ogr.wkbLinearRing)
    for px, py in [(780005.0, 7280005.0), (780055.0, 7280005.0), (780055.0, 7280055.0), (780005.0, 7280055.0), (780005.0, 7280005.0)]:
        ring.AddPoint(px, py)
    poly = ogr.Geometry(ogr.wkbPolygon)
    poly.AddGeometry(ring)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(32721)
    wkb_bytes = bytes(poly.ExportToWkb())
    crs_wkt = srs.ExportToWkt()

    series_items = [
        {
            "index_name": "EXGR", "date": "011026", "date_label": "01/10/26", "raster_path": str(r1),
            "unit_geoms": {"Pivo_01": {"wkb": wkb_bytes, "crs_wkt": crs_wkt}},
            "records": [{"Talhao": "Pivo_01", "EXGR_Med": 0.30, "EXGR_DP": 0.045, "EXGR_P10": 0.24, "EXGR_P90": 0.36, "EXGR_P_Baixo": 60.0, "EXGR_P_Medio": 30.0, "EXGR_P_Alto": 10.0}],
        },
        {
            "index_name": "EXGR", "date": "161026", "date_label": "16/10/26", "raster_path": str(r2),
            "unit_geoms": {"Pivo_01": {"wkb": wkb_bytes, "crs_wkt": crs_wkt}},
            "records": [{"Talhao": "Pivo_01", "EXGR_Med": 0.52, "EXGR_DP": 0.046, "EXGR_P10": 0.46, "EXGR_P90": 0.58, "EXGR_P_Baixo": 25.0, "EXGR_P_Medio": 45.0, "EXGR_P_Alto": 30.0}],
        },
        {
            "index_name": "EXGR", "date": "311026", "date_label": "31/10/26", "raster_path": str(r3),
            "unit_geoms": {"Pivo_01": {"wkb": wkb_bytes, "crs_wkt": crs_wkt}},
            "records": [{"Talhao": "Pivo_01", "EXGR_Med": 0.78, "EXGR_DP": 0.048, "EXGR_P10": 0.72, "EXGR_P90": 0.84, "EXGR_P_Baixo": 5.0, "EXGR_P_Medio": 20.0, "EXGR_P_Alto": 75.0}],
        },
    ]

    # 1. Com malha espacial pareada intra-talhão (3 datas) -> Friedman + Holm + letras distintas + r espacial alto
    sp_info = extract_paired_spatial_grid_series(series_items, index_name="EXGR", id_col="Talhao", target_cells=36)
    assert sp_info["n_rasters_matched"] == 3
    assert len(sp_info["by_unit"]["Pivo_01"]) >= 25

    res_sp = run_time_series_analysis(series_items, "EXGR_Med", id_col="Talhao", spatial_grid_info=sp_info)
    assert res_sp is not None
    assert res_sp["n_units"] == 1
    assert res_sp["sampling_basis"] == "SUBBLOCOS_ESPACIAIS_PAREADOS"
    assert res_sp["n_paired_samples"] >= 25
    assert res_sp["global_p"] < 0.001
    assert res_sp["spatial_r"] is not None and res_sp["spatial_r"] > 0.90
    assert res_sp["date_summary"][0]["sd"] > 0.0
    assert len(set(res_sp["date_letters"].values())) == 3  # a, b, c distintas!
    assert res_sp["aacvv_anova"] is None

    # 2. Com 2 datas (Teste t / Wilcoxon pareado em sub-blocos intra-talhão)
    sp_info_2 = extract_paired_spatial_grid_series(series_items[:2], index_name="EXGR", id_col="Talhao", target_cells=36)
    res_2d = run_time_series_analysis(series_items[:2], "EXGR_Med", id_col="Talhao", spatial_grid_info=sp_info_2)
    assert res_2d["sampling_basis"] == "SUBBLOCOS_ESPACIAIS_PAREADOS"
    assert res_2d["global_p"] < 0.001
    assert res_2d["date_letters"]["16/10/26"] == "a" and res_2d["date_letters"]["01/10/26"] == "b"

    # 3. Fallback vetorial (sem rasters) -> Qui-Quadrado de Transição de Zonas (χ²)
    res_vec = run_time_series_analysis(series_items, "EXGR_Med", id_col="Talhao", spatial_grid_info=None)
    assert res_vec["sampling_basis"] == "TRANSICAO_ZONAS_CHI2"
    assert res_vec["zone_transition"]["has_zones"] is True
    assert res_vec["global_p"] < 0.001
    assert res_vec["date_letters"]["31/10/26"] != res_vec["date_letters"]["01/10/26"]


def test_v041_time_series_layer_and_index_selection_editable_dates_and_diff_raster_qgis4(qgis_app, tmp_path):
    from qgis.core import (
        QgsCoordinateReferenceSystem,
        QgsLayoutItemLabel,
        QgsProcessingContext,
        QgsProcessingFeedback,
        QgsProject,
        QgsRasterLayer,
        QgsVectorLayer,
    )
    from gemap_sr1.core.cartographic_layout import build_cartographic_print_layout, export_bundle_to_cartographic_pdf
    from gemap_sr1.core.workflow_specs import resolve_index_technical_info
    from gemap_sr1.gui.stats_execution_dialog import GemapStatsExecutionDialog
    from gemap_sr1.processing.algorithms import GemapTimeSeriesAnalysisAlgorithm

    # Estrutura padrão Rasters/ + Vetores/ com DOIS índices diferentes (NDVI e EXGR) para testar filtragem por Índice
    r_dir = tmp_path / "Rasters"
    v_dir = tmp_path / "Vetores"
    r_dir.mkdir()
    v_dir.mkdir()
    gt = (780000.0, 1.0, 0.0, 7280040.0, 0.0, -1.0)
    yy, xx = np.mgrid[0:40, 0:40].astype(np.float32)
    base_pat = 0.002 * xx + 0.001 * yy

    _write_test_tif(r_dir / "NDVI_011026.tif", (0.45 + base_pat).astype(np.float32), gt=gt, epsg=32721)
    _write_test_tif(r_dir / "NDVI_201026.tif", (0.72 + base_pat).astype(np.float32), gt=gt, epsg=32721)
    _write_test_tif(r_dir / "EXGR_011026.tif", (0.15 + base_pat).astype(np.float32), gt=gt, epsg=32721)

    rect1 = (780002.0, 7280002.0, 780018.0, 7280038.0)
    rect2 = (780022.0, 7280002.0, 780038.0, 7280038.0)
    g1 = v_dir / "NDVI_011026.gpkg"
    g2 = v_dir / "NDVI_201026.gpkg"
    g_ex = v_dir / "EXGR_011026.gpkg"
    _write_rich_gpkg(g1, [
        {"id": 1, "NDVI_Med": 0.48, "NDVI_DP": 0.03, "NDVI_P10": 0.44, "NDVI_P90": 0.52, "NDVI_P_Baixo": 45.0, "NDVI_P_Medio": 40.0, "NDVI_P_Alto": 15.0, "_rect": rect1},
        {"id": 2, "NDVI_Med": 0.51, "NDVI_DP": 0.03, "NDVI_P10": 0.47, "NDVI_P90": 0.55, "NDVI_P_Baixo": 35.0, "NDVI_P_Medio": 45.0, "NDVI_P_Alto": 20.0, "_rect": rect2},
    ], epsg=32721, layer_name="NDVI_011026")
    # Grava a segunda camada com nome SEM data no nome (simula usuário editando data manualmente na tabela!)
    _write_rich_gpkg(g2, [
        {"id": 1, "NDVI_Med": 0.75, "NDVI_DP": 0.03, "NDVI_P10": 0.71, "NDVI_P90": 0.79, "NDVI_P_Baixo": 8.0, "NDVI_P_Medio": 22.0, "NDVI_P_Alto": 70.0, "_rect": rect1},
        {"id": 2, "NDVI_Med": 0.79, "NDVI_DP": 0.03, "NDVI_P10": 0.75, "NDVI_P90": 0.83, "NDVI_P_Baixo": 5.0, "NDVI_P_Medio": 18.0, "NDVI_P_Alto": 77.0, "_rect": rect2},
    ], epsg=32721, layer_name="NDVI_201026")
    _write_rich_gpkg(g_ex, [
        {"id": 1, "EXGR_Med": 0.18, "EXGR_P_Baixo": 50.0, "EXGR_P_Medio": 30.0, "EXGR_P_Alto": 20.0, "_rect": rect1},
    ], epsg=32721, layer_name="EXGR_011026")

    proj = QgsProject.instance()
    proj.clear()
    proj.setCrs(QgsCoordinateReferenceSystem("EPSG:32721"))
    vl1 = QgsVectorLayer(f"{g1}|layername=NDVI_011026", "NDVI_011026", "ogr")
    vl2 = QgsVectorLayer(f"{g2}|layername=NDVI_201026", "NDVI_201026", "ogr")
    vl_ex = QgsVectorLayer(f"{g_ex}|layername=EXGR_011026", "EXGR_011026", "ogr")
    proj.addMapLayer(vl1)
    proj.addMapLayer(vl2)
    proj.addMapLayer(vl_ex)

    # 1. Diálogo 3B detecta NDVI (2 camadas, priorizado no topo), pareia rasters automaticamente e respeita data editada
    dlg = GemapStatsExecutionDialog(mode_key="series")
    idx_pos = dlg.cmb_ts_index.findData("NDVI")
    assert idx_pos >= 0
    dlg.cmb_ts_index.setCurrentIndex(idx_pos)
    assert dlg.tbl_ts_layers.rowCount() == 2
    assert dlg.tbl_ts_layers.item(0, 4).text().startswith("✓")
    assert dlg.tbl_ts_layers.item(1, 4).text().startswith("✓")
    # Edita data da segunda linha na tabela para 25/10/26 -> deve propagar como @251026
    dlg.tbl_ts_layers.item(1, 2).setText("25/10/26")
    alg_id, params = dlg.build_parameters(out_dir=str(tmp_path / "out_ts_v041"))
    assert alg_id == "gemap_sr1:time_series_pipeline"
    assert params["ANALYSIS_MODE"] == 0
    assert params["TARGET_INDEX"] == "NDVI"
    assert "@251026" in params["LAYERS_OR_DIR"]
    assert params["TREAT_COL"] == ""
    assert "NDVI_Med" in params["RESPONSE_FIELDS"] and "EXGR_Med" not in params["RESPONSE_FIELDS"]
    dlg.close()

    # 2. Execução end-to-end 03D (com raster pareado, gráfico duplo 300 DPI, mapa Δ NDVI e PDF Cartográfico)
    fb = QgsProcessingFeedback()
    ctx = QgsProcessingContext()
    ctx.setProject(proj)
    alg = GemapTimeSeriesAnalysisAlgorithm()
    alg.initAlgorithm({})
    params["SHOW_INTERACTIVE_REPORT"] = False
    params["AUTO_EXPORT_PDF"] = True
    # Restaura data real 20/10/26 para pareamento exato do raster NDVI_201026.tif
    params["LAYERS_OR_DIR"] = f"{vl1.id()}@011026; {vl2.id()}@201026"
    alg.prepareAlgorithm(params, ctx, fb)
    res_p = alg.processAlgorithm(params, ctx, fb)
    res_post = alg.postProcessAlgorithm(ctx, fb)

    assert os.path.isfile(res_p["OUTPUT_JSON"])
    assert "OUTPUT_DIFF_RASTER" in res_p and os.path.isfile(res_p["OUTPUT_DIFF_RASTER"])
    assert os.path.isfile(res_post["OUTPUT_PDF"])
    assert open(res_post["OUTPUT_PDF"], "rb").read(5) == b"%PDF-"

    # Verifica ficha técnica Δ NDVI na Prancha Cartográfica e resultados intra-talhão
    res0 = alg._last_results[0]
    assert res0["diff_raster_summary"] is not None
    assert res0["diff_raster_summary"]["pct_gain"] > 80.0
    assert res0["unit_metrics"][0]["p_intra"] is not None and res0["unit_metrics"][0]["p_intra"] < 0.001
    assert len(alg._last_charts) >= 1 and os.path.isfile(alg._last_charts[0]["path"])

    tech_delta = resolve_index_technical_info("NDVI", bundle=alg._last_bundle, raster_layer=alg._last_raster_layer)
    assert tech_delta["code"] == "Δ NDVI" and "Diferença Temporal" in tech_delta["title"]

    lay = build_cartographic_print_layout(
        alg._last_bundle, project=proj, vector_layer=alg._last_vector_layer,
        raster_layer=alg._last_raster_layer, plugin_dir=PLUGIN_DIR, include_charts=True,
    )
    p0_txts = [it.text() for it in lay.items() if isinstance(it, QgsLayoutItemLabel) and it.page() == 0]
    assert any("Δ NDVI" in t for t in p0_txts)


# ---------------------------------------------------------------------------
# Novos testes v0.42.0 / v0.42.1 / v0.50.0:
# Pareamento exato, ML nativo, Vírgula pt-BR exclusiva no PDF, Alertas de
# Pressupostos, Doses Quantitativas, Regressão Polinomial e Guia Metashape
# ---------------------------------------------------------------------------

def test_v042_score_raster_name_match_and_date_parsing_days_19_31():
    from gemap_sr1.core.layer_group_ops import score_raster_name_match
    from gemap_sr1.core.raster_ops import format_date_ddmmaaaa, normalize_img_date_ddmmaa

    # Anti-colisão de substrings e exclusão de derivados
    assert score_raster_name_match("NDVI_261026.tif", "NDVI", "261026") == 3
    assert score_raster_name_match("GNDVI_261026.tif", "NDVI", "261026") == 0
    assert score_raster_name_match("EXGR_261026.tif", "EXG", "261026") == 0
    assert score_raster_name_match("OSAVI_261026.tif", "SAVI", "261026") == 0
    assert score_raster_name_match("Delta_EXGR_261026_a_101126.tif", "EXGR", "261026") == 0
    assert score_raster_name_match("Manchas_GiStar_EXGR_261026.tif", "EXGR", "261026") == 0
    assert score_raster_name_match("Zonas_ML_EXGR_261026.tif", "EXGR", "261026") == 0

    # TempC + legado Temp_Celsius com datas DD/MM/AAAA dia 19..31 e ISO
    assert score_raster_name_match("TempC_261026.tif", "TempC", "26/10/2026") == 3
    assert score_raster_name_match("Temp_Celsius_261026.tif", "Temp_C", "26/10/2026") == 3
    assert score_raster_name_match("EXGR_190526.tif", "EXGR", "19/05/2026") == 3
    assert score_raster_name_match("EXGR_261026.tif", "EXGR", "2026-10-26") == 3

    # Normalização segura de 8 dígitos (DDMMYYYY com dia >= 19 e ISO YYYY-MM-DD)
    assert normalize_img_date_ddmmaa("26/10/2026") == "261026"
    assert normalize_img_date_ddmmaa("26102026") == "261026"
    assert normalize_img_date_ddmmaa("2012-10-26") == "261012"
    assert format_date_ddmmaaaa("261026") == "26/10/2026"


def test_v042_ml_ops_kmeans_pca_moran_gistar_and_spatiotemporal():
    from gemap_sr1.core import ml_ops

    rng = np.random.default_rng(42)
    h, w = 32, 32
    valid = np.ones((h, w), dtype=bool)

    def _frame(t_idx, n_dates):
        g = rng.normal(0.55, 0.03, size=(h, w))
        g[2:12, 2:12] = rng.normal(0.15, 0.02, size=(10, 10))   # crônica baixa
        g[20:30, 20:30] = rng.normal(0.88, 0.02, size=(10, 10))  # alto persistente
        frac = t_idx / max(1, n_dates - 1)
        g[2:10, 20:28] = rng.normal(0.78 - 0.55 * frac, 0.02, size=(8, 8))  # queda
        g[20:28, 2:10] = rng.normal(0.18 + 0.55 * frac, 0.02, size=(8, 8))  # ganho
        return g.astype(np.float32)

    g0 = _frame(0, 4)
    km = ml_ops.run_kmeans_management_zones(g0, valid_mask=valid, k=0, k_range=(2, 3, 4), seed=42)
    assert km["k_selected"] in (2, 3, 4) and km["silhouette"] > 0.40
    assert km["class_map"].shape == (h, w)

    pca = ml_ops.run_pca_svd(np.column_stack([g0.ravel(), (g0 * 1.4).ravel(), _frame(3, 4).ravel()]), n_components=2)
    assert len(pca["explained_variance_ratio"]) == 2 and sum(pca["explained_variance_ratio"]) > 0.70

    moran = ml_ops.compute_global_moran_i(g0, valid_mask=valid)
    assert moran["moran_i"] > 0.5 and moran["p_value"] < 0.01

    gi = ml_ops.compute_getis_ord_gi_star(g0, valid_mask=valid, kernel_size=3)
    assert np.mean((gi["class_map"][4:10, 4:10] == 1) | (gi["class_map"][4:10, 4:10] == 2)) > 0.85

    cube4 = np.stack([_frame(t, 4) for t in range(4)], axis=0)
    st4 = ml_ops.classify_spatiotemporal_patterns(cube4, dates_ordinal=[0, 15, 30, 45], pixel_area_m2=100.0)
    assert np.mean(st4["class_map"][4:10, 4:10] == 1) > 0.85
    assert np.mean(st4["class_map"][22:28, 22:28] == 6) > 0.85
    assert np.mean(st4["class_map"][4:8, 22:26] == 2) > 0.70
    assert np.mean(st4["class_map"][22:26, 4:8] == 5) > 0.70

    traj = ml_ops.cluster_temporal_trajectories(st4["z_cube"], valid, k=0, k_range=(2, 3, 4))
    assert traj["k_selected"] in (2, 3, 4)


def test_v0421_locale_br_and_assumption_alerts_all_codes(tmp_path):
    from gemap_sr1.core.assumption_alerts import alerts_to_html, build_assumption_alerts, summarize_alerts
    from gemap_sr1.core.locale_br import fmt_br, fmt_p_br, localize_decimal_text

    # locale_br: vírgula decimal exclusiva na apresentação, preservando versões, DOI, tags/CSS e arquivos
    assert fmt_br(12.345, 2) == "12,35"
    assert fmt_br(-0.0001, 2) == "0,00"
    assert fmt_p_br(0.0002) == "< 0,001"
    assert fmt_p_br(0.042) == "0,042"
    html_in = (
        '<style>body{line-height:1.35;opacity:0.9}</style>'
        '<p>GEMAP SR1 v0.50.0 | Média = 0.7712 | CV = 8.45% | 1.25e-04 | '
        'DOI: 10.5281/zenodo.24841165 | EXGR_261026.tif | QGIS 3.34</p>'
    )
    loc = localize_decimal_text(html_in)
    assert "0,7712" in loc and "8,45%" in loc and "1,25e-04" in loc
    assert "line-height:1.35" in loc and "opacity:0.9" in loc
    assert "v0.50.0" in loc and "10.5281/zenodo.24841165" in loc and "EXGR_261026.tif" in loc and "QGIS 3.34" in loc

    # Todos os 5 códigos de alerta de regressão + Shapiro + n < 3
    fake_res_all = {
        "design": "DBC",
        "N": 6,
        "shapiro_w": 0.72,
        "shapiro_p": 0.004,
        "ms_err": 0.05,
        "df_err": 12,
        "cv_pct": 35.2,
        "ns": {"0 kg/ha": 2, "50 kg/ha": 4},
        "regression": {
            "applicable": True,
            "doses": [0.0, 50.0],  # LOW_DOSE_LEVELS (< 3)
            "selected_degree": 2,
            "selected_model": {
                "degree": 2,
                "r2": 0.55,  # LOW_R2 (< 0.70)
                "lack_of_fit": {"df": 1, "f_val": 9.8, "p_val": 0.008},  # LACK_OF_FIT
                "optimum": {"type": "Máximo", "x_opt": 280.0, "y_opt": 0.91, "in_range": False, "unit": "kg/ha"},  # EXTRAPOLATED_OPTIMUM
            },
        },
    }
    codes1 = {a["code"] for a in build_assumption_alerts(fake_res_all, kind="EXPERIMENTAL")}
    for expected_code in ("NON_NORMAL_RESIDUALS", "LOW_GROUP_N", "LOW_DOSE_LEVELS", "LOW_R2", "LACK_OF_FIT", "EXTRAPOLATED_OPTIMUM"):
        assert expected_code in codes1, f"Missing {expected_code} in {codes1}"

    fake_res_ns = {
        "design": "DIC",
        "regression": {
            "applicable": True,
            "doses": [0.0, 50.0, 100.0, 150.0],
            "selected_degree": 0,
            "selected_model": None,
        },
    }
    al_ns = build_assumption_alerts(fake_res_ns, kind="EXPERIMENTAL")
    assert any(a["code"] == "NON_SIGNIFICANT_REG" for a in al_ns)
    assert "⚠ Atenção:" in summarize_alerts(al_ns)
    assert "⚠ Atenção:" in alerts_to_html(al_ns)


def test_v050_polynomial_regression_anova_dic_dbc_dql_and_unequal_doses():
    from gemap_sr1.core.stats_ops import (
        fit_polynomial_regression_anova,
        run_anova_and_tukey,
        run_latin_square_anova,
    )

    # 1. Partição exata SQ_1 + SQ_2 + SQ_LOF == SQ_Trat com doses desiguais (0, 30, 90, 180 kg/ha)
    rng = np.random.default_rng(101)
    doses = [0.0, 30.0, 90.0, 180.0]
    recs = []
    for bl in ("B1", "B2", "B3", "B4"):
        b_eff = {"B1": -0.01, "B2": 0.0, "B3": 0.01, "B4": 0.0}[bl]
        for d in doses:
            y = 0.40 + 0.006 * d - 0.000028 * (d ** 2) + b_eff + float(rng.normal(0.0, 0.008))
            recs.append({"Tratamento": f"{int(d)} kg/ha", "Bloco": bl, "NDVI_Med": y})

    dose_map = {f"{int(d)} kg/ha": d for d in doses}
    res_dbc = run_anova_and_tukey(
        recs, "NDVI_Med", "Tratamento", "Bloco", design_mode=1,
        treatment_nature="Quantitativo", dose_map=dose_map, dose_unit="kg/ha", max_poly_degree=3,
    )
    assert res_dbc["treatment_nature"] == "Quantitativo"
    assert res_dbc["dose_unit"] == "kg/ha"
    reg = res_dbc["regression"]
    assert reg["applicable"] is True
    assert reg["selected_degree"] == 2
    m1, m2 = reg["models"][0], reg["models"][1]
    assert m2["lack_of_fit"] is not None
    # Partição ortogonal sequencial exata: SQ_1 + SQ_2 + SQ_LOF(deg=2) == SQ_Trat
    assert math.isclose(m1["sq"] + m2["sq"] + m2["lack_of_fit"]["sq"], reg["anova_sq_trat"], rel_tol=1e-6)
    opt = m2["optimum"]
    assert opt is not None and opt["type"] == "Máximo" and opt["in_range"] is True
    assert 90.0 <= opt["x_opt"] <= 125.0  # teórico -0.006 / (2 * -0.000028) = 107.14 kg/ha
    assert "," in m2["equation_pt"] and "." in m2["equation_en"]

    # 2. Dose ótima extrapolada fora da faixa (curva crescente com pico acima de 100)
    x_ext = np.repeat([0.0, 25.0, 50.0, 75.0, 100.0], 4)
    y_ext = 0.20 + 0.008 * x_ext - 0.00002 * (x_ext ** 2) + rng.normal(0, 0.005, size=x_ext.size)
    reg_ext = fit_polynomial_regression_anova(
        x_ext.tolist(), y_ext.tolist(), df_err=15, qm_err=0.00003, max_degree=2, unit="kg/ha"
    )
    assert reg_ext["selected_degree"] == 2
    assert reg_ext["selected_model"]["optimum"]["in_range"] is False  # x* ≈ 200 > 100

    # 3. DQL quantitativo (4x4)
    dql_doses = [0.0, 50.0, 100.0, 150.0]
    dql_labels = [f"{int(d)} kg/ha" for d in dql_doses]
    dql_recs = []
    for r_i in range(4):
        for c_i in range(4):
            t_idx = (r_i + c_i) % 4
            d = dql_doses[t_idx]
            y = 0.30 + 0.003 * d + 0.005 * r_i - 0.003 * c_i + float(rng.normal(0, 0.005))
            dql_recs.append({"Tratamento": dql_labels[t_idx], "Linha": f"L{r_i+1}", "Coluna": f"C{c_i+1}", "Y": y})
    res_dql = run_latin_square_anova(
        dql_recs, "Y", "Tratamento", treatment_nature="Quantitativo",
        dose_map={lbl: dv for lbl, dv in zip(dql_labels, dql_doses)}, dose_unit="kg/ha",
    )
    assert res_dql["treatment_nature"] == "Quantitativo"
    assert res_dql["regression"]["applicable"] is True
    assert res_dql["regression"]["selected_degree"] == 1


def test_v050_factorial2_and_splitplot_quantitative_regression():
    from gemap_sr1.core.stats_ops import run_factorial2_anova, run_splitplot_anova

    rng = np.random.default_rng(202)
    doses_b = [0.0, 50.0, 100.0, 150.0]
    dmap_b = {f"{int(d)} kg/ha": d for d in doses_b}

    # 1. Fatorial DBC Quali (Cultivar C1/C2) x Quant (Dose N) com interação forte
    recs_f = []
    for bl in ("B1", "B2", "B3"):
        for fa in ("C1", "C2"):
            for d in doses_b:
                if fa == "C1":
                    y = 0.35 + 0.004 * d + float(rng.normal(0, 0.006))
                else:
                    y = 0.45 + 0.006 * d - 0.00004 * (d ** 2) + float(rng.normal(0, 0.006))
                recs_f.append({"Fator_A": fa, "Fator_B": f"{int(d)} kg/ha", "Bloco": bl, "Y": y})

    res_f = run_factorial2_anova(
        recs_f, "Y", "Fator_A", "Fator_B", block_col="Bloco", design_mode=1,
        factor_a_nature="Qualitativo", factor_b_nature="Quantitativo",
        factor_b_doses=dmap_b, factor_b_unit="kg/ha",
    )
    assert res_f["factor_b_nature"] == "Quantitativo"
    assert res_f["interaction_significant"] is True
    b_in_a = res_f["regression_effects"]["B_within_A"]
    assert "C1" in b_in_a and "C2" in b_in_a
    assert b_in_a["C1"]["selected_degree"] == 1
    assert b_in_a["C2"]["selected_degree"] == 2

    # 2. Split-Plot DBC (Parcela Quali x Subparcela Quant com erro Satterthwaite)
    res_sp = run_splitplot_anova(
        recs_f, "Y", "Fator_A", "Fator_B", block_col="Bloco", design_mode=1,
        factor_a_nature="Qualitativo", factor_b_nature="Quantitativo",
        factor_b_doses=dmap_b, factor_b_unit="kg/ha",
    )
    assert res_sp["factor_b_nature"] == "Quantitativo"
    assert res_sp["regression_effects"]["B_within_A"]["C2"]["selected_degree"] == 2


def test_v050_regression_charts_and_xlsx_r_exporters(tmp_path):
    from gemap_sr1.core.chart_engine import (
        render_factorial_regression_chart,
        render_polynomial_regression_chart,
    )
    from gemap_sr1.core.exporters import build_regression_xlsx_sheets, write_expdes_r_script
    from gemap_sr1.core.stats_ops import run_anova_and_tukey, run_factorial2_anova

    rng = np.random.default_rng(303)
    doses = [0.0, 50.0, 100.0, 150.0, 200.0]
    dmap = {f"{int(d)} kg/ha": d for d in doses}
    recs = []
    for bl in ("B1", "B2", "B3", "B4"):
        for d in doses:
            y = 0.42 + 0.0055 * d - 0.000019 * (d ** 2) + float(rng.normal(0, 0.012))
            recs.append({"Tratamento": f"{int(d)} kg/ha", "Bloco": bl, "NDVI_Med": round(y, 4)})

    res = run_anova_and_tukey(
        recs, "NDVI_Med", "Tratamento", "Bloco", design_mode=1,
        treatment_nature="Quantitativo", dose_map=dmap, dose_unit="kg/ha",
    )

    try:
        import matplotlib  # noqa: F401
        has_mpl = True
    except Exception:
        has_mpl = False

    # 1. Gráfico 300 DPI unifatorial
    p_reg = render_polynomial_regression_chart(res, str(tmp_path / "reg_unif.png"), img_date="261026")
    if has_mpl:
        p_reg_path = p_reg["path"] if isinstance(p_reg, dict) else p_reg
        assert p_reg_path and os.path.isfile(p_reg_path) and os.path.getsize(p_reg_path) > 5000

    # 2. Gráfico 300 DPI fatorial
    recs_f = []
    for bl in ("B1", "B2", "B3"):
        for fa in ("H1", "H2"):
            for d in doses[:4]:
                y = (0.35 + 0.004 * d) if fa == "H1" else (0.45 + 0.006 * d - 0.00004 * d * d)
                recs_f.append({"Fator_A": fa, "Fator_B": f"{int(d)} kg/ha", "Bloco": bl, "NDVI_Med": round(y + float(rng.normal(0, 0.006)), 4)})
    res_f = run_factorial2_anova(
        recs_f, "NDVI_Med", "Fator_A", "Fator_B", block_col="Bloco", design_mode=1,
        factor_a_nature="Qualitativo", factor_b_nature="Quantitativo",
        factor_b_doses={k: dmap[k] for k in list(dmap)[:4]}, factor_b_unit="kg/ha",
    )
    p_f = render_factorial_regression_chart(res_f, str(tmp_path / "reg_fat.png"), img_date="261026")
    if has_mpl:
        p_f_path = p_f["path"] if isinstance(p_f, dict) else p_f
        assert p_f_path and os.path.isfile(p_f_path) and os.path.getsize(p_f_path) > 5000

    # 3. XLSX com abas de regressão em ponto decimal
    sheets = build_regression_xlsx_sheets([res, res_f])
    assert any(s[0] == "Regressao_Polinomial" for s in sheets)
    xlsx_p = str(tmp_path / "reg.xlsx")
    write_multi_sheet_xlsx(xlsx_p, sheets)
    with zipfile.ZipFile(xlsx_p, "r") as zf:
        xml_all = "".join(zf.read(n).decode("utf-8") for n in zf.namelist() if n.startswith("xl/worksheets/sheet"))
        wb_xml = zf.read("xl/workbook.xml").decode("utf-8")
    assert "." in xml_all and "Regressao_Polinomial" in wb_xml

    # 4. Script R ExpDes.pt com quali=FALSE, versão 0.50.0 e CSV com ponto decimal
    r_p = str(tmp_path / "analise_quant.R")
    csv_p = str(tmp_path / "dados_quant.csv")
    headers = ["Tratamento", "Bloco", "NDVI_Med"]
    rows = [[r["Tratamento"], r["Bloco"], r["NDVI_Med"]] for r in recs]
    write_expdes_r_script(
        r_p, csv_p, headers, rows, design_code=1, target_vars=["NDVI_Med"],
        rel_dir=str(tmp_path), treatment_nature="Quantitativo", dose_map=dmap, results=[res],
    )
    r_txt = open(r_p, encoding="utf-8").read()
    csv_txt = open(csv_p, encoding="utf-8").read()
    assert "v0.50.0" in r_txt and "quali=FALSE" in r_txt and 'dec="."' in r_txt
    assert "Dose" in csv_txt.splitlines()[0] and "0.0" in csv_txt


def test_v050_docs_and_metashape_guide_figures_parity():
    import json

    readme = open(os.path.join(WORKSPACE, "README.md"), encoding="utf-8").read()
    changelog = open(os.path.join(WORKSPACE, "CHANGELOG.md"), encoding="utf-8").read()
    cff = open(os.path.join(WORKSPACE, "CITATION.cff"), encoding="utf-8").read()
    zen = json.load(open(os.path.join(WORKSPACE, ".zenodo.json"), encoding="utf-8"))
    caso1 = open(os.path.join(WORKSPACE, "docs", "exemplos", "caso_01_agisoft_metashape.md"), encoding="utf-8").read()

    assert "0.50.0" in readme and "caso_01_agisoft_metashape.md" in readme
    assert "## [0.50.0]" in changelog and "## [0.42.1]" in changelog and "## [0.42.0]" in changelog
    assert 'version: "0.50.0"' in cff
    assert zen["version"] == "0.50.0"
    assert "Agisoft Metashape" in caso1 and "Regressão Polinomial" in caso1

    # Scott-Knott NÃO foi implementado na v0.50.0
    for txt in (readme, changelog, caso1):
        assert "scott-knott" not in txt.lower()

    # Existência e integridade das 3 figuras oficiais do Caso 1 em docs/img/
    for img_name in ("caso01_prancha_metashape.png", "caso01_regressao_doses.png", "caso01_talhoes_ml.png"):
        img_p = os.path.join(WORKSPACE, "docs", "img", img_name)
        assert os.path.isfile(img_p), f"Missing guide figure: {img_p}"
        sz = os.path.getsize(img_p)
        assert 20_000 < sz < 900_000, f"Unexpected figure size for {img_name}: {sz} bytes"
        assert open(img_p, "rb").read(8) == b"\x89PNG\r\n\x1a\n"
        assert img_name in caso1


def test_v050_vector_ops_doses_and_01a_to_03b_quant_e2e_qgis4(qgis_app, tmp_path):
    from qgis.core import (
        QgsCoordinateReferenceSystem,
        QgsProcessingContext,
        QgsProcessingFeedback,
        QgsProject,
        QgsVectorLayer,
    )
    from gemap_sr1.core.vector_ops import (
        DOSE_UNIT_PRESETS,
        build_design_fields,
        extract_numeric_dose,
        format_dose_label,
        infer_treatment_nature_from_layer,
        parse_dose_values,
    )
    from gemap_sr1.processing.algorithms import (
        GemapFieldShape4PtsAlgorithm,
        GemapStatisticalAnalysisAlgorithm,
    )

    # 1. Utilitários de doses e metadados
    assert "kg/ha" in DOSE_UNIT_PRESETS and "L/ha" in DOSE_UNIT_PRESETS
    assert parse_dose_values("0; 2,5; 5; 7,5") == [0.0, 2.5, 5.0, 7.5]
    assert format_dose_label(50.0, "kg/ha") == "50 kg/ha"
    assert format_dose_label(2.5, "L/ha") == "2.5 L/ha"
    assert extract_numeric_dose("150 kg/ha") == (150.0, "kg/ha")

    flds_u = [f.name() for f in build_design_fields(area_mode=0, include_factors=False, trat_nature="Quantitativo")]
    for col in ("Tratamento", "Trat_Tipo", "Dose_Val", "Dose_Unid"):
        assert col in flds_u
    flds_f = [f.name() for f in build_design_fields(area_mode=0, include_factors=True, trat_nature="Quantitativo")]
    for col in ("FatorA_Tipo", "FatorA_Val", "FatorA_Unid", "FatorB_Tipo", "FatorB_Val", "FatorB_Unid"):
        assert col in flds_f

    # 2. 01A Quantitativo -> inferência automática -> 03B Quantitativo E2E (PDF + JSON + gráfico + R + XLSX)
    proj = QgsProject.instance()
    proj.clear()
    proj.setCrs(QgsCoordinateReferenceSystem("EPSG:31981"))
    fb = QgsProcessingFeedback()
    ctx = QgsProcessingContext()
    ctx.setProject(proj)

    grid_gpkg = str(tmp_path / "grid_quant_01a.gpkg")
    alg_01a = GemapFieldShape4PtsAlgorithm()
    alg_01a.initAlgorithm({})
    params_01a = {
        "PT_1": "775000.0,7268040.0 [EPSG:31981]",
        "PT_2": "775050.0,7268040.0 [EPSG:31981]",
        "PT_3": "775050.0,7268000.0 [EPSG:31981]",
        "PT_4": "775000.0,7268000.0 [EPSG:31981]",
        "AREA_MODE": 0,
        "N_ROWS": 4,
        "N_COLS": 5,
        "N_TREATS": 5,
        "TREAT_MODE": 1,
        "RANDOM_SEED": 42,
        "TRAT_NATURE": 1,
        "DOSE_VALUES": "0; 50; 100; 150; 200",
        "DOSE_UNIT": "kg/ha",
        "BUFFER_X": 0.5,
        "BUFFER_Y": 0.5,
        "CLOCKWISE_ORDER": True,
        "OUTPUT": grid_gpkg,
    }
    alg_01a.processAlgorithm(params_01a, ctx, fb)
    assert os.path.isfile(grid_gpkg)

    # Adiciona resposta quadrática NDVI_Med diretamente no GPKG
    ds = ogr.Open(grid_gpkg, 1)
    lyr = ds.GetLayer(0)
    lyr.CreateField(ogr.FieldDefn("NDVI_Med", ogr.OFTReal))
    rng = np.random.default_rng(77)
    for ft in lyr:
        d = float(ft.GetField("Dose_Val"))
        y = 0.40 + 0.0055 * d - 0.000019 * (d ** 2) + float(rng.normal(0, 0.01))
        ft.SetField("NDVI_Med", round(y, 4))
        lyr.SetFeature(ft)
    ds = None

    vl = QgsVectorLayer(grid_gpkg, "NDVI_261026", "ogr")
    assert vl.isValid() and vl.featureCount() == 20
    nat = infer_treatment_nature_from_layer(vl)
    assert nat["treatment_nature"] == "Quantitativo" and nat["dose_unit"] == "kg/ha"
    assert len(nat["dose_map"]) == 5

    proj.addMapLayer(vl)
    out_dir = str(tmp_path / "out_03b_quant")
    os.makedirs(out_dir, exist_ok=True)
    alg_03b = GemapStatisticalAnalysisAlgorithm()
    alg_03b.initAlgorithm({})
    params_03b = {
        "INPUT_LAYER": vl,
        "IMG_DATE": "26/10/2026",
        "DESIGN_TYPE": 1,  # DBC
        "TREAT_FIELD": "Tratamento",
        "BLOCK_FIELD": "Bloco",
        "TREATMENT_NATURE": 0,  # Auto
        "MAX_POLY_DEGREE": 0,   # Auto até 3º
        "RESPONSE_FIELDS": "NDVI_Med",
        "ALPHA_LEVEL": 0,
        "SHOW_INTERACTIVE_REPORT": False,
        "GENERATE_CHARTS": True,
        "AUTO_EXPORT_PDF": True,
        "EXPORT_XLSX": True,
        "EXPORT_R_SCRIPT": True,
        "OUTPUT_FOLDER": out_dir,
    }
    alg_03b.prepareAlgorithm(params_03b, ctx, fb)
    res_p = alg_03b.processAlgorithm(params_03b, ctx, fb)
    res_post = alg_03b.postProcessAlgorithm(ctx, fb)

    assert os.path.isfile(res_p["OUTPUT_JSON"])
    assert os.path.isfile(res_post["OUTPUT_PDF"])
    assert open(res_post["OUTPUT_PDF"], "rb").read(5) == b"%PDF-"
    assert alg_03b._last_results[0]["regression"]["selected_degree"] == 2
    rel_files = os.listdir(os.path.join(out_dir, "Relatorios"))
    assert any(f.startswith("Grafico_Regressao_") and f.endswith(".png") for f in rel_files)
    r_files = [f for f in rel_files if f.endswith(".R")]
    assert r_files and "quali=FALSE" in open(os.path.join(out_dir, "Relatorios", r_files[0]), encoding="utf-8").read()
    assert any(f.endswith(".xlsx") for f in rel_files)

