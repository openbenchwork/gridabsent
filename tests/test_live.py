"""Live tests: real pinned PROJ grids, real pyproj/PROJ 9.8.1, isolated PROJ_DATA copies."""

from __future__ import annotations

import csv
import json
import re
import sys

import pytest

from gridabsent import engine
from gridabsent.cli import main
from gridabsent.grids import (
    GRID_CATALOG,
    cached_grid_path,
    find_bundled_data_dir,
    prepare_proj_data,
    resolve_grids,
    verify_grid_file,
)
from gridabsent.report import CSV_COLUMNS

pytestmark = pytest.mark.live

ROOT = __import__("pathlib").Path(__file__).resolve().parents[1]
UK_GRID = GRID_CATALOG["uk_ostn15"].filename
US_GRID = GRID_CATALOG["us_nadcon_us"].filename
EXPECTED_FILENAMES = {UK_GRID, US_GRID}


def _assert_close_tree(a, b, path="root", abs_tol=1e-7, rel_tol=1e-9):
    """Compare decoded JSON trees exactly for non-floats and tolerantly for floats.

    Fresh workstations and CI runners can differ in the last floating-point digits
    of libm/geodesic results (~1e-10 m scale) while classifications and reported
    millimetre/metre values are identical.
    """
    if isinstance(a, dict):
        assert isinstance(b, dict) and set(a) == set(b), f"{path}: keys differ: {set(a) ^ set(b) if isinstance(b, dict) else b}"
        for key in sorted(a):
            _assert_close_tree(a[key], b[key], f"{path}.{key}", abs_tol, rel_tol)
    elif isinstance(a, list):
        assert isinstance(b, list) and len(a) == len(b), f"{path}: list length differs"
        for index, (left, right) in enumerate(zip(a, b)):
            _assert_close_tree(left, right, f"{path}[{index}]", abs_tol, rel_tol)
    elif isinstance(a, bool) or a is None or isinstance(a, str):
        assert a == b, f"{path}: {a!r} != {b!r}"
    elif isinstance(a, (int, float)):
        assert isinstance(b, (int, float)) and not isinstance(b, bool), f"{path}: type mismatch"
        assert abs(a - b) <= max(abs_tol, rel_tol * max(abs(a), abs(b))), f"{path}: {a} != {b}"
    else:
        assert a == b, f"{path}: {a!r} != {b!r}"


def test_live_pinned_grids_download_and_extents(live_cache_dir):
    records = engine.download_grids(live_cache_dir)
    assert [record["id"] for record in records] == ["uk_ostn15", "us_nadcon_us"]
    assert [record["filename"] for record in records] == [UK_GRID, US_GRID]
    assert [record["sha256"] for record in records] == [
        "5d6ed64d2119952c4c559fa1fccbc594b6520fc3ec3ef2fc10be13202c4384fa",
        "44611d823c48e5347500ee6afe40ff33d2b88cf817bf59f705ed4a4c3bd687d7",
    ]
    assert [record["size_bytes"] for record in records] == [3035814, 173029]
    for spec in resolve_grids():
        path = cached_grid_path(spec, live_cache_dir)
        assert verify_grid_file(path, spec) == path
        assert path.stat().st_size == spec.size_bytes

    uk, us = records[0]["coverage"], records[1]["coverage"]
    assert uk["width"] == 661 and uk["height"] == 1441
    assert uk["lon_min"] == pytest.approx(-9.0)
    assert uk["lat_max"] == pytest.approx(61.0)
    assert uk["lon_max"] == pytest.approx(-9.0 + 661 / 60.0, abs=1e-5)
    assert uk["lat_min"] == pytest.approx(61.0 - 1441 / 120.0, abs=1e-5)
    assert us["width"] == 273 and us["height"] == 121
    assert us["lon_min"] == pytest.approx(-131.0)
    assert us["lat_max"] == pytest.approx(50.0)
    assert us["lon_max"] == pytest.approx(-62.75)
    assert us["lat_min"] == pytest.approx(19.75)


def test_live_scan_baseline_operations_and_diagnostics(live_scan):
    assert live_scan["kind"] == "scan"
    env = live_scan["environment"]
    assert env["pyproj"] == "3.8.0"
    assert env["proj"] == "9.8.1"
    assert env["proj_network_enabled_in_experiments"] is False
    isolation = live_scan["isolation"]["baseline"]
    assert isolation["ok"] is True
    assert isolation["network_enabled"] is False
    assert isolation["present"] == sorted([UK_GRID, US_GRID])
    assert isolation["absent"] == []
    assert isolation["data_dir_label"] == "baseline"

    summary = live_scan["summary"]
    assert summary["n_pairs"] == 26
    assert summary["n_regions"] == 4
    assert summary["n_points_per_pair"] == [8]
    assert summary["n_point_samples"] == 208
    assert summary["n_baseline_ok_points"] == 208
    assert summary["n_pairs_using_expected_grid"] == 26
    assert summary["n_pairs_all_points_use_expected_grid"] == 26
    assert summary["pairs_using_expected_grid_by_grid"] == {"uk_ostn15": 7, "us_nadcon_us": 19}

    for pair in live_scan["pairs"]:
        baseline = pair["baseline"]
        assert baseline["n_points"] == 8 and baseline["n_ok"] == 8 and baseline["n_failed"] == 0
        assert baseline["uses_expected_grid"] is True
        assert baseline["all_points_use_expected_grid"] is True
        assert baseline["sampling_inside_grid_extent"] is True
        assert "grids=" not in baseline["sampling_pipeline"]
        assert baseline["grids_used"] == [pair["grid_filename"]]
        for pipeline in baseline["pipelines"]:
            assert f"grids={pair['grid_filename']}" in pipeline
        for point in baseline["points"]:
            assert point["status"] == "ok"
            assert point["sampling_inside_grid_extent"] is True
            assert f"grids={pair['grid_filename']}" in point["pipeline"]
            assert point["target_x"] is not None and point["target_y"] is not None
            assert point["source_x"] is not None and point["source_y"] is not None
        group = baseline["group"]
        assert group["error"] is None
        assert isinstance(group["best_available"], bool)
        if pair["grid_id"] == "uk_ostn15":
            assert group["best_available"] is True
            assert group["unavailable_tracked"] == []
        else:
            assert group["n_transformers"] >= 1
            assert group["n_unavailable_operations"] >= 1
    # Most US pairs already have best_available=False in the baseline because the
    # pyproj wheel does not bundle the higher-priority NADCON5/state grids.
    us_pairs = [pair for pair in live_scan["pairs"] if pair["grid_id"] == "us_nadcon_us"]
    assert sum(1 for pair in us_pairs if not pair["baseline"]["group"]["best_available"]) == 17
    assert any("us_noaa_nadcon5" in warning for pair in us_pairs for warning in pair["baseline"]["group"]["warnings"])


def test_live_isolation_probes_and_environment(live_results):
    env = live_results["environment"]
    assert env["pyproj"] == "3.8.0"
    assert env["proj"] == "9.8.1"
    assert env["proj_network_enabled_in_experiments"] is False
    isolation = live_results["isolation"]
    assert set(isolation) == {"baseline", "minus_uk_ostn15", "minus_us_nadcon_us"}
    expected = {
        "baseline": (sorted([UK_GRID, US_GRID]), []),
        "minus_uk_ostn15": ([US_GRID], [UK_GRID]),
        "minus_us_nadcon_us": ([UK_GRID], [US_GRID]),
    }
    for label, (present, absent) in expected.items():
        probe = isolation[label]
        assert probe["ok"] is True, label
        assert probe["pyproj_data_dir_matches"] is True
        assert probe["proj_data_env_matches"] is True
        assert probe["proj_lib_env_matches"] is True
        assert probe["network_enabled"] is False
        assert probe["present"] == present
        assert probe["absent"] == absent
        assert probe["data_dir_label"] == label
    configs = live_results["configs"]
    assert configs["baseline"]["removed_grid"] is None
    assert configs["minus_uk_ostn15"]["removed_grid"] == "uk_ostn15"
    assert configs["minus_uk_ostn15"]["removed_filename"] == UK_GRID
    assert configs["minus_uk_ostn15"]["expected_absent"] == [UK_GRID]
    assert configs["minus_us_nadcon_us"]["removed_grid"] == "us_nadcon_us"
    assert configs["minus_us_nadcon_us"]["removed_filename"] == US_GRID
    assert configs["minus_us_nadcon_us"]["expected_absent"] == [US_GRID]
    for record in live_results["grids"]:
        assert record["verified"] is True
        assert record["sha256"] == GRID_CATALOG[record["id"]].sha256
        assert record["coverage"]["width"] in (661, 273)


def test_live_sensitivity_counts_and_matrix(live_results):
    assert live_results["kind"] == "sensitivity"
    summary = live_results["summary"]
    assert live_results["scoring"] == {"tolerance_m": 1.0, "epsilon_m": 1e-06}
    assert summary["n_pairs"] == 26
    assert summary["n_regions"] == 4
    assert summary["n_grids_removed"] == 2
    assert summary["n_points_per_pair"] == [8]
    assert summary["n_point_samples"] == 208
    assert summary["n_rows"] == 52
    assert summary["n_grid_dependent_rows"] == 26
    assert summary["n_control_rows"] == 26
    assert summary["n_material_rows"] == 26
    assert summary["n_failed_rows"] == 0
    assert summary["outcome_counts"] == {
        "shifted_fallback": 26,
        "shifted_same_operation": 0,
        "identical": 0,
        "failed": 0,
        "unused": 26,
        "unexpected_change": 0,
    }
    assert summary["max_displacement_m"] == pytest.approx(18.638800280705585, rel=1e-9)
    assert summary["max_grid_dependent_displacement_m"] == pytest.approx(18.638800280705585, rel=1e-9)
    assert summary["all_material_differences_explained"] is True
    assert summary["unexplained_material_rows"] == []

    uk = summary["per_grid"]["uk_ostn15"]
    assert uk["rows_tested"] == 26
    assert uk["pairs_requiring_grid"] == 7
    assert uk["material_pairs"] == 7
    assert uk["failed_pairs"] == 0
    assert uk["max_displacement_m"] == pytest.approx(5.305489630523578, rel=1e-9)
    assert len(uk["required_by"]) == 7
    us = summary["per_grid"]["us_nadcon_us"]
    assert us["rows_tested"] == 26
    assert us["pairs_requiring_grid"] == 19
    assert us["material_pairs"] == 19
    assert us["failed_pairs"] == 0
    assert us["max_displacement_m"] == pytest.approx(18.638800280705585, rel=1e-9)
    assert len(us["required_by"]) == 19

    regions = summary["per_region"]
    assert {key: regions[key]["pairs"] for key in regions} == {
        "great-britain": 7,
        "us-west": 6,
        "us-central": 7,
        "us-east": 6,
    }
    assert {key: regions[key]["points"] for key in regions} == {
        "great-britain": 56,
        "us-west": 48,
        "us-central": 56,
        "us-east": 48,
    }
    for key, value in regions.items():
        assert value["grid_dependent_pairs"] == value["pairs"], key
        assert value["material_pairs"] == value["pairs"], key
    assert regions["great-britain"]["max_displacement_m"] == pytest.approx(5.305489630523578, rel=1e-9)
    assert regions["us-west"]["max_displacement_m"] == pytest.approx(8.754013406969626, rel=1e-9)
    assert regions["us-central"]["max_displacement_m"] == pytest.approx(11.989958141425001, rel=1e-9)
    assert regions["us-east"]["max_displacement_m"] == pytest.approx(18.638800280705585, rel=1e-9)


def test_live_every_pair_is_grid_dependent_and_explained(live_results):
    assert len(live_results["pairs"]) == 26
    for pair in live_results["pairs"]:
        expected_filename = GRID_CATALOG[pair["grid_id"]].filename
        baseline = pair["baseline"]
        assert baseline["uses_expected_grid"] is True
        assert baseline["all_points_use_expected_grid"] is True
        assert baseline["n_points"] == 8 and baseline["n_ok"] == 8 and baseline["n_failed"] == 0
        assert baseline["pipeline"] is not None and f"grids={expected_filename}" in baseline["pipeline"]
        assert "grids=" not in baseline["sampling_pipeline"]
        assert len(pair["removals"]) == 2
        for removal in pair["removals"]:
            assert removal["grid_dependent"] is (removal["grid_id"] == pair["grid_id"])
            if removal["grid_id"] == pair["grid_id"]:
                assert removal["outcome"] == "shifted_fallback"
                assert removal["material"] is True
                assert removal["pipeline_changed"] is True
                assert removal["n_points"] == 8 and removal["n_ok"] == 8 and removal["n_failed"] == 0
                assert removal["n_shifted"] == 8 and removal["n_unchanged"] == 0
                assert removal["max_displacement_m"] > 1.0
                assert removal["min_displacement_m"] > 0.0
                assert removal["max_displacement_m"] >= removal["mean_displacement_m"] >= removal["min_displacement_m"]
                assert removal["p95_displacement_m"] is not None
                assert removal["pipelines"], pair["id"]
                assert all("proj=helmert" in pipeline for pipeline in removal["pipelines"]), pair["id"]
                assert all("hgridshift" not in pipeline for pipeline in removal["pipelines"]), pair["id"]
                assert removal["pipeline"] == (removal["pipelines"][0] if len(removal["pipelines"]) == 1 else None)
                assert expected_filename in removal["explanation"]
                assert "helmert(" in removal["explanation"]
                assert "1 m tolerance" in removal["explanation"]
                assert removal["unavailable_operations"] or pair["id"] == "us-nad27-to-nad83-2011"
                if pair["id"] != "us-nad27-to-nad83-2011":
                    assert any("unavailable" in removal["explanation"] for _ in [0])
                unavailable_grids = [
                    grid
                    for operation in removal["group"]["unavailable_tracked"]
                    for grid in operation["grids"]
                ]
                if pair["id"] != "us-nad27-to-nad83-2011":
                    assert any(
                        grid["short_name"] == expected_filename and grid["available"] is False
                        for grid in unavailable_grids
                    )
                for point in removal["points"]:
                    assert point["status"] == "shifted"
                    assert point["displacement_m"] == pytest.approx(removal["max_displacement_m"]) or (
                        0 < point["displacement_m"] <= removal["max_displacement_m"]
                    )
                    assert point["target_lon"] is not None and point["target_lat"] is not None
                    assert point["pipeline"] in removal["pipelines"]
            else:
                assert removal["outcome"] == "unused"
                assert removal["material"] is False
                assert removal["pipeline_changed"] is False
                assert removal["n_points"] == 8 and removal["n_ok"] == 8 and removal["n_failed"] == 0
                assert removal["max_displacement_m"] == 0.0
                assert removal["pipelines"] == baseline["pipelines"]
                assert removal["unavailable_operations"] == []
                assert "does not load" in removal["explanation"]
                assert "negative control" in removal["explanation"]
                for point in removal["points"]:
                    assert point["status"] == "unchanged"
                    assert point["displacement_m"] == 0.0

    empty_unavailable = [
        pair["id"]
        for pair in live_results["pairs"]
        for removal in pair["removals"]
        if removal["grid_dependent"] and not removal["unavailable_operations"]
    ]
    assert empty_unavailable == ["us-nad27-to-nad83-2011"]
    # PROJ 9.8.1 picks more than one fallback Helmert operation inside four sampled
    # bounding boxes, depending on which point is transformed.
    multi_pipeline = {
        pair["id"]: len(removal["pipelines"])
        for pair in live_results["pairs"]
        for removal in pair["removals"]
        if removal["grid_dependent"] and len(removal["pipelines"]) > 1
    }
    assert multi_pipeline == {
        "us-nad27-utm16-to-nad83-utm16": 2,
        "us-nad27-utm17-to-wgs84": 2,
        "us-nad27-fl-east-to-nad83-fl-east": 2,
        "us-nad27-utm19-to-nad83-utm19": 2,
    }


def _run_reference_config(live_cache_dir, tmp_path, label: str, removed: str | None, scenarios: list[dict]) -> dict:
    base = find_bundled_data_dir()
    ids = [spec.id for spec in resolve_grids()]
    filenames = {spec.id: spec.filename for spec in resolve_grids()}
    data_dir = prepare_proj_data(
        base,
        tmp_path / "projdata" / label,
        live_cache_dir,
        ids,
        removed_grid_ids=[removed] if removed else [],
    )
    config = {
        "label": label,
        "data_dir": data_dir,
        "expected_present": [filenames[gid] for gid in ids if gid != removed],
        "expected_absent": [filenames[removed]] if removed else [],
    }
    return engine._run_worker(tmp_path, config, list(EXPECTED_FILENAMES), scenarios)


def test_live_reference_point_values_and_pipelines(live_cache_dir, tmp_path):
    scenarios = [
        {
            "id": "ref-gb",
            "source_crs": "EPSG:4277",
            "target_crs": "EPSG:4258",
            "sample_crs": "EPSG:4277",
            "points": [{"index": 0, "kind": "interior", "lon": -2.0, "lat": 52.0}],
        },
        {
            "id": "ref-us",
            "source_crs": "EPSG:4267",
            "target_crs": "EPSG:4269",
            "sample_crs": "EPSG:4267",
            "points": [{"index": 0, "kind": "interior", "lon": -120.0, "lat": 37.0}],
        },
    ]
    baseline = _run_reference_config(live_cache_dir, tmp_path, "ref_baseline", None, scenarios)
    minus_uk = _run_reference_config(live_cache_dir, tmp_path, "ref_minus_uk", "uk_ostn15", scenarios)
    minus_us = _run_reference_config(live_cache_dir, tmp_path, "ref_minus_us", "us_nadcon_us", scenarios)
    assert baseline["isolation"]["ok"] and minus_uk["isolation"]["ok"] and minus_us["isolation"]["ok"]

    base_gb, base_us = baseline["scenarios"]
    assert base_gb["points"][0]["target_x"] == pytest.approx(-2.001402375011515, rel=1e-12)
    assert base_gb["points"][0]["target_y"] == pytest.approx(52.00043448110428, rel=1e-12)
    assert "step proj=hgridshift grids=uk_os_OSTN15_NTv2_OSGBtoETRS.tif" in base_gb["pipelines"][0]
    assert base_gb["sampling_pipeline"] == "identity"
    assert base_us["points"][0]["target_x"] == pytest.approx(-120.00099350977423, rel=1e-12)
    assert base_us["points"][0]["target_y"] == pytest.approx(36.99994728972677, rel=1e-12)
    assert "step proj=hgridshift grids=us_noaa_conus.tif" in base_us["pipelines"][0]

    no_uk_gb, no_uk_us = minus_uk["scenarios"]
    assert no_uk_gb["points"][0]["target_x"] == pytest.approx(-2.001410429750304, rel=1e-12)
    assert no_uk_gb["points"][0]["target_y"] == pytest.approx(52.00042486220901, rel=1e-12)
    assert "step proj=helmert x=446.448 y=-125.157 z=542.06" in no_uk_gb["pipelines"][0]
    assert "hgridshift" not in no_uk_gb["pipelines"][0]
    assert no_uk_us["pipelines"] == base_us["pipelines"]
    assert no_uk_us["points"][0]["target_x"] == base_us["points"][0]["target_x"]

    no_us_gb, no_us_us = minus_us["scenarios"]
    assert no_us_gb["pipelines"] == base_gb["pipelines"]
    assert no_us_us["points"][0]["target_x"] == pytest.approx(-120.00097097786681, rel=1e-12)
    assert no_us_us["points"][0]["target_y"] == pytest.approx(36.99992555441106, rel=1e-12)
    assert "step proj=helmert x=-8 y=159 z=175" in no_us_us["pipelines"][0]
    assert "hgridshift" not in no_us_us["pipelines"][0]


def test_live_offline_experiment_never_calls_network(live_cache_dir, tmp_path, monkeypatch):
    from gridabsent.scenarios import SCENARIOS

    def boom(*args, **kwargs):
        raise AssertionError("experiment attempted network access")

    monkeypatch.setattr("urllib.request.urlopen", boom)
    results = engine.run_sensitivity(
        runtime_dir=tmp_path / "no-network",
        cache_dir=live_cache_dir,
        grid_ids=["uk_ostn15", "us_nadcon_us"],
        scenarios=(SCENARIOS[0],),
        n_interior=1,
        n_boundary=1,
        tolerance_m=1.0,
    )
    assert results["summary"]["n_pairs"] == 1
    assert results["summary"]["n_point_samples"] == 2
    assert results["summary"]["outcome_counts"]["shifted_fallback"] == 1
    assert results["summary"]["outcome_counts"]["unused"] == 1
    for probe in results["isolation"].values():
        assert probe["ok"] is True and probe["network_enabled"] is False


def test_live_deterministic_rerun_matches_fresh_copies(live_results, live_cache_dir, tmp_path):
    rerun = engine.run_sensitivity(
        runtime_dir=tmp_path / "fresh-runtime",
        cache_dir=live_cache_dir,
        tolerance_m=1.0,
    )
    assert json.dumps(rerun, sort_keys=True) == json.dumps(live_results, sort_keys=True)


def test_live_checked_in_reports_match_fresh_run(live_results):
    reports = ROOT / "reports"
    summary = json.loads((reports / "summary.json").read_text(encoding="utf-8"))
    assert summary["kind"] == "sensitivity"
    assert summary["environment"]["pyproj"] == live_results["environment"]["pyproj"]
    assert summary["environment"]["proj"] == live_results["environment"]["proj"]
    assert summary["scoring"] == live_results["scoring"]
    _assert_close_tree(summary["summary"], live_results["summary"], path="summary")
    for key in ("isolation", "configs", "grids", "regions"):
        assert summary[key] == live_results[key], key
    assert len(summary["pairs"]) == len(live_results["pairs"]) == 26
    for committed, fresh in zip(summary["pairs"], live_results["pairs"]):
        _assert_close_tree(committed, fresh, path=committed["id"])

    with open(reports / "displacement.csv", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        assert reader.fieldnames == CSV_COLUMNS
        rows = list(reader)
    assert len(rows) == 52
    assert sum(1 for row in rows if row["outcome"] == "shifted_fallback") == 26
    assert sum(1 for row in rows if row["outcome"] == "unused") == 26
    assert sum(1 for row in rows if row["material"] == "true") == 26
    assert max(float(row["max_displacement_m"]) for row in rows) == pytest.approx(18.638800, abs=1e-5)

    manifest = json.loads((reports / "dependency-manifest.json").read_text(encoding="utf-8"))
    assert manifest["kind"] == "dependency-manifest"
    assert manifest["tolerance_gate"]["exit_code"] == 1
    assert manifest["tolerance_gate"]["within_tolerance"] is False
    assert manifest["tolerance_gate"]["n_violations"] == 26
    assert manifest["dependencies"]["uk_ostn15"]["severity"] == "material"
    assert manifest["dependencies"]["uk_ostn15"]["pairs_requiring_grid"] == 7
    assert manifest["dependencies"]["uk_ostn15"]["required_by"][0]["unavailable_operations_when_removed"] == [
        "OSGB36 to ETRS89 (2)"
    ]
    assert manifest["dependencies"]["us_nadcon_us"]["severity"] == "material"
    assert manifest["dependencies"]["us_nadcon_us"]["pairs_requiring_grid"] == 19
    assert manifest["unused_scenarios"] == []

    geojson = json.loads((reports / "displacement.geojson").read_text(encoding="utf-8"))
    assert geojson["type"] == "FeatureCollection"
    assert len(geojson["features"]) == 416
    roles = [feature["properties"]["role"] for feature in geojson["features"]]
    assert roles.count("baseline") == 208
    assert roles.count("perturbed") == 208
    perturbed = [feature for feature in geojson["features"] if feature["properties"]["role"] == "perturbed"]
    assert {feature["properties"]["grid_removed"] for feature in perturbed} == {"uk_ostn15", "us_nadcon_us"}
    assert all(feature["properties"]["material"] is True for feature in perturbed)
    assert all(feature["properties"]["point_status"] == "shifted" for feature in perturbed)

    html_text = (reports / "displacement-map.html").read_text(encoding="utf-8")
    assert html_text.startswith("<!doctype html>")
    assert "http://" not in html_text and "https://" not in html_text
    assert not re.search(r"\b(?:src|href)\s*=", html_text)
    match = re.search(r'<script id="gridabsent-data" type="application/json">(.*?)</script>', html_text, re.S)
    assert match is not None
    payload = json.loads(match.group(1))
    assert payload["meta"]["summary"]["n_pairs"] == 26
    assert payload["meta"]["summary"]["n_material_rows"] == 26
    assert payload["meta"]["summary"]["max_displacement_m"] == pytest.approx(18.6388, abs=1e-5)
    assert [removal["grid_id"] for removal in payload["removals"]] == ["uk_ostn15", "us_nadcon_us"]
    assert [region["id"] for region in payload["regions"]] == ["great-britain", "us-west", "us-central", "us-east"]
    assert len(payload["removals"][0]["pairs"]) == 26


def test_live_gate_evidence_matches_fresh_run(live_results):
    from gridabsent.gate import (
        CRITERIA_IDS,
        criterion_s1,
        criterion_s2,
        criterion_s3,
        kill_k1,
        kill_k3,
        signature_sha256,
    )
    from gridabsent.grids import GRID_CATALOG as CATALOG

    gate = json.loads((ROOT / "reports" / "gate.json").read_text(encoding="utf-8"))
    by_id = {item["id"]: item for item in gate["criteria"]}
    for recomputed in (criterion_s1(live_results), criterion_s2(live_results), criterion_s3(live_results)):
        assert by_id[recomputed["id"]]["observed"] == recomputed["observed"], recomputed["id"]
        assert by_id[recomputed["id"]]["passed"] == recomputed["passed"], recomputed["id"]
        assert recomputed["passed"] is True
    s4 = by_id[CRITERIA_IDS[3]]["observed"]
    fresh_signature = signature_sha256(live_results)
    assert s4["checked_in_signature_sha256"] == fresh_signature
    assert s4["run_a_signature_sha256"] == fresh_signature
    assert s4["run_b_signature_sha256"] == fresh_signature
    assert s4["fresh_build_classifications_identical"] is True
    assert s4["checked_in_matches_fresh_build"] is True
    kills = {item["id"]: item for item in gate["kill_criteria"]}
    assert kills["K1_explicit_errors_dominate"]["observed"] == kill_k1(live_results)["observed"]
    assert kills["K3_licensing_or_isolation_blocks"]["observed"] == kill_k3(
        live_results, len(CATALOG), len(CATALOG)
    )["observed"]
    assert gate["all_success_passed"] is True
    assert gate["kill_triggered"] is False
    assert gate["gate_passed"] is True


def test_live_cli_end_to_end_with_gate(live_cache_dir, tmp_path, capsys):
    runtime = tmp_path / "cli-runtime"
    scan_out = tmp_path / "scan.json"
    code = main(
        [
            "scan",
            "--runtime-dir",
            str(runtime),
            "--cache-dir",
            str(live_cache_dir),
            "--out",
            str(scan_out),
        ]
    )
    assert code == 0
    scan_capture = capsys.readouterr().out
    assert "26/26 pairs" in scan_capture
    assert "isolation ok: True" in scan_capture
    scan = json.loads(scan_out.read_text())
    assert scan["kind"] == "scan" and scan["summary"]["n_pairs"] == 26

    results_out = tmp_path / "results.json"
    code = main(
        [
            "sensitivity",
            "--runtime-dir",
            str(runtime),
            "--cache-dir",
            str(live_cache_dir),
            "--out",
            str(results_out),
            "--gate",
        ]
    )
    assert code == 1  # 26 material rows exceed the 1 m tolerance
    sens_capture = capsys.readouterr()
    assert "sensitivity: 26 pairs" in sens_capture.out
    assert "tolerance gate failed: 26 material row(s)" in sens_capture.err
    results = json.loads(results_out.read_text())
    assert results["summary"]["n_material_rows"] == 26

    reports_dir = tmp_path / "reports"
    code = main(["report", "--results", str(results_out), "--out-dir", str(reports_dir)])
    assert code == 1
    report_capture = capsys.readouterr()
    assert "tolerance gate: FAIL" in report_capture.err
    for name in ("summary.json", "displacement.csv", "dependency-manifest.json", "displacement.geojson", "displacement-map.html"):
        assert (reports_dir / name).is_file(), name

    code = main(
        [
            "report",
            "--results",
            str(results_out),
            "--out-dir",
            str(tmp_path / "reports-relaxed"),
            "--tolerance-m",
            "100",
        ]
    )
    assert code == 0
    relaxed_capture = capsys.readouterr()
    assert "tolerance gate: PASS at 100 m" in relaxed_capture.out
    relaxed_summary = json.loads((tmp_path / "reports-relaxed" / "summary.json").read_text())
    assert relaxed_summary["summary"]["n_material_rows"] == 0
    assert relaxed_summary["summary"]["n_grid_dependent_rows"] == 26

    code = main(
        [
            "report",
            "--results",
            str(results_out),
            "--out-dir",
            str(tmp_path / "reports-nogate"),
            "--no-gate",
        ]
    )
    assert code == 0
    assert "tolerance gate: FAIL" in capsys.readouterr().err
    assert (tmp_path / "reports-nogate" / "displacement-map.html").is_file()
    assert sys.executable  # keep import used for debugging subprocesses
