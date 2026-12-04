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
    assert "v0.24.0" in plugin.dock.windowTitle()

    zenodo_json = os.path.join(WORKSPACE, ".zenodo.json")
    if os.path.isfile(zenodo_json):
        import json
        with open(zenodo_json, "r", encoding="utf-8") as fh:
            zdata = json.load(fh)
        assert zdata["version"] == "0.24.0"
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


