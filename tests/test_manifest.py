"""Offline tests for the deployment dependency manifest."""

from __future__ import annotations

import copy
import json

import pytest

from gridabsent.classify import rescore_results
from gridabsent.manifest import MANIFEST_NOTES, build_dependency_manifest


def test_manifest_structure_and_material_dependencies(synthetic_results):
    manifest = build_dependency_manifest(synthetic_results)
    assert manifest["schema_version"] == 1
    assert manifest["kind"] == "dependency-manifest"
    assert manifest["tool"]["name"] == "gridabsent"
    assert manifest["scoring"] == {"tolerance_m": 1.0, "epsilon_m": 1e-06}
    assert [grid["id"] for grid in manifest["grids"]] == ["uk_ostn15", "us_nadcon_us"]
    for grid in manifest["grids"]:
        assert grid["url"].startswith("https://cdn.proj.org/")
        assert len(grid["sha256"]) == 64
        assert grid["size_bytes"] > 0
        assert grid["licence"]
        assert grid["coverage"]["lon_min"] < grid["coverage"]["lon_max"]
    assert manifest["notes"] == MANIFEST_NOTES
    assert any("not an absolute surveying-accuracy" in note for note in manifest["notes"])
    assert manifest["unused_scenarios"] == []

    summary = manifest["summary"]
    assert summary["n_pairs"] == 2
    assert summary["n_regions"] == 2
    assert summary["n_material_rows"] == 2
    assert summary["all_material_differences_explained"] is True
    assert set(summary["per_region"]) == {"great-britain", "us-west"}

    gate = manifest["tolerance_gate"]
    assert gate["tolerance_m"] == 1.0
    assert gate["within_tolerance"] is False
    assert gate["exit_code"] == 1
    assert gate["n_violations"] == 2
    assert {item["pair_id"] for item in gate["violations"]} == {"gb-osgb36-to-etrs89", "us-nad27-to-nad83"}


def test_manifest_dependency_details_and_recommendations(synthetic_results):
    manifest = build_dependency_manifest(synthetic_results)
    uk = manifest["dependencies"]["uk_ostn15"]
    us = manifest["dependencies"]["us_nadcon_us"]

    assert uk["filename"] == "uk_os_OSTN15_NTv2_OSGBtoETRS.tif"
    assert uk["severity"] == "material"
    assert uk["pairs_tested"] == 2
    assert uk["pairs_requiring_grid"] == 1
    assert uk["material_pairs"] == 1
    assert uk["failed_pairs"] == 0
    assert uk["control_rows_unaffected"] == 1
    assert uk["control_rows_changed"] == 0
    assert uk["max_displacement_m"] == pytest.approx(2.5)
    assert uk["sha256"] == "5d6ed64d2119952c4c559fa1fccbc594b6520fc3ec3ef2fc10be13202c4384fa"
    assert "Install uk_os_OSTN15_NTv2_OSGBtoETRS.tif in PROJ_DATA" in uk["recommended_action"]
    assert "verify sha256 5d6ed64d" in uk["recommended_action"]
    assert "2.500 m" in uk["recommended_action"]
    item = uk["required_by"][0]
    assert item["pair_id"] == "gb-osgb36-to-etrs89"
    assert item["region_id"] == "great-britain"
    assert item["outcome"] == "shifted_fallback"
    assert item["material"] is True
    assert item["baseline_operation"] == "hgridshift(uk_os_OSTN15_NTv2_OSGBtoETRS.tif)"
    assert item["selected_operation_after_removal"].startswith("helmert(")
    assert item["unavailable_operations_when_removed"] == ["OSGB36 to ETRS89 (2)"]
    assert "silently selected" in item["explanation"]
    assert item["n_points"] == 2 and item["n_ok"] == 2 and item["n_failed"] == 0
    assert item["p95_displacement_m"] == pytest.approx(2.4375)

    assert us["pairs_requiring_grid"] == 1
    assert us["max_displacement_m"] == pytest.approx(2.0)
    assert us["required_by"][0]["pair_id"] == "us-nad27-to-nad83"
    assert us["required_by"][0]["unavailable_operations_when_removed"] == ["NAD27 to NAD83 (1)"]
    assert us["control_rows_unaffected"] == 1


def test_manifest_relaxed_tolerance_downgrades_to_minor(synthetic_results):
    relaxed = rescore_results(synthetic_results, 5.0)
    manifest = build_dependency_manifest(relaxed)
    uk = manifest["dependencies"]["uk_ostn15"]
    assert uk["severity"] == "minor"
    assert uk["material_pairs"] == 0
    assert uk["pairs_requiring_grid"] == 1
    assert "within the 5 m tolerance" in uk["recommended_action"]
    assert manifest["tolerance_gate"]["within_tolerance"] is True
    assert manifest["tolerance_gate"]["exit_code"] == 0
    assert manifest["tolerance_gate"]["violations"] == []


def test_manifest_failed_removal_is_material(synthetic_factory):
    failed = synthetic_factory(failed=True)
    manifest = build_dependency_manifest(failed)
    for grid_id in ("uk_ostn15", "us_nadcon_us"):
        entry = manifest["dependencies"][grid_id]
        assert entry["severity"] == "material"
        assert entry["failed_pairs"] == 1
        assert entry["material_pairs"] == 1
        assert "fall back or fail" in entry["recommended_action"]
    assert manifest["tolerance_gate"]["n_violations"] == 2
    assert all(item["outcome"] == "failed" for item in manifest["tolerance_gate"]["violations"])


def test_manifest_reports_unused_scenarios(synthetic_results):
    modified = copy.deepcopy(synthetic_results)
    modified["pairs"][0]["baseline"]["uses_expected_grid"] = False
    manifest = build_dependency_manifest(modified)
    assert manifest["unused_scenarios"] == [
        {
            "pair_id": "gb-osgb36-to-etrs89",
            "grid_id": "uk_ostn15",
            "reason": "baseline pipeline does not reference the region's pinned grid",
        }
    ]


def test_manifest_rejects_scan_or_empty_results(synthetic_results):
    with pytest.raises(ValueError):
        build_dependency_manifest({"kind": "scan", "pairs": synthetic_results["pairs"]})
    with pytest.raises(ValueError):
        build_dependency_manifest({"kind": "sensitivity", "pairs": []})


def test_manifest_is_json_serialisable_and_deterministic(synthetic_results):
    first = json.dumps(build_dependency_manifest(synthetic_results), sort_keys=True)
    second = json.dumps(build_dependency_manifest(synthetic_results), sort_keys=True)
    assert first == second
    assert json.loads(first)["kind"] == "dependency-manifest"
