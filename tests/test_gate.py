"""Offline unit tests for the pre-registered gate (GATE.md / reports/gate.json)."""

from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path

import pytest

from gridabsent.classify import rescore_results
from gridabsent.gate import (
    CRITERIA_IDS,
    KILL_IDS,
    classification_rows,
    criterion_s1,
    criterion_s2,
    criterion_s3,
    criterion_s4,
    evaluate_gate,
    kill_k1,
    kill_k2,
    kill_k3,
    scan_tooling,
    signature_sha256,
    tooling_verdict,
)
from gridabsent.grids import GRID_CATALOG
from gridabsent.scenarios import REGIONS

ROOT = Path(__file__).resolve().parents[1]
REGION_CYCLE = ("great-britain", "us-west", "us-central", "us-east")


def _scaled_run(synthetic_factory, copies: int = 11, failed: bool = False) -> dict:
    """Replicate the two-pair synthetic result to meet the >=20 pair / >=4 region thresholds."""
    base = synthetic_factory(tolerance_m=1.0, failed=failed)
    pairs = []
    for index in range(copies):
        for offset, pair in enumerate(base["pairs"]):
            clone = copy.deepcopy(pair)
            clone["id"] = f"{pair['id']}-{index}"
            region_id = REGION_CYCLE[(index * 2 + offset) % len(REGION_CYCLE)]
            clone["region_id"] = region_id
            clone["region_name"] = REGIONS[region_id].name
            pairs.append(clone)
    run = copy.deepcopy(base)
    run["pairs"] = pairs
    return rescore_results(run, 1.0)


def _healthy_context() -> dict:
    return {
        "docker_info": {
            "dockerfile": "docker/Dockerfile",
            "base_image_digest": "python:3.13-slim@sha256:test",
            "n_fresh_builds": 2,
            "network_mode": "none",
        },
        "tooling": tooling_verdict(["projinfo", "cs2cs", "gie"], [], {}, ["CRS", "Geod", "Transformer"]),
        "grid_files_verified": 2,
        "expected_grids": len(GRID_CATALOG),
    }


def test_s1_counts_pairs_regions_and_grid_usage(synthetic_results, synthetic_factory):
    small = criterion_s1(synthetic_results)
    assert small["id"] == CRITERIA_IDS[0]
    assert small["passed"] is False
    assert small["observed"]["n_pairs"] == 2
    assert small["observed"]["n_regions"] == 2
    assert small["observed"]["n_pairs_using_expected_grid_all_points"] == 2

    large = criterion_s1(_scaled_run(synthetic_factory))
    assert large["passed"] is True
    assert large["observed"]["n_pairs"] == 22
    assert large["observed"]["n_regions"] == 4
    assert large["observed"]["n_pairs_using_expected_grid_all_points"] == 22
    assert large["observed"]["n_baseline_points_ok"] == 44
    assert large["observed"]["pairs_by_grid"] == {"uk_ostn15": 11, "us_nadcon_us": 11}

    broken = _scaled_run(synthetic_factory)
    broken["pairs"][0]["baseline"]["uses_expected_grid"] = False
    assert criterion_s1(broken)["passed"] is False
    broken2 = _scaled_run(synthetic_factory)
    broken2["pairs"][1]["baseline"]["n_failed"] = 1
    broken2["pairs"][1]["baseline"]["n_ok"] = 1
    assert criterion_s1(broken2)["passed"] is False


def test_s2_counts_only_finite_material_grid_dependent_rows(synthetic_results, synthetic_factory):
    small = criterion_s2(synthetic_results)
    assert small["id"] == CRITERIA_IDS[1]
    assert small["passed"] is False
    assert small["observed"]["n_grid_dependent_rows"] == 2
    assert small["observed"]["n_finite_material_configurations"] == 2
    assert small["observed"]["n_control_rows_unused"] == 2
    assert small["observed"]["min_configuration_max_displacement_m"] == 2.0
    assert small["observed"]["max_configuration_max_displacement_m"] == 2.5

    large = criterion_s2(_scaled_run(synthetic_factory))
    assert large["passed"] is True
    assert large["observed"]["n_finite_material_configurations"] == 22
    assert large["observed"]["min_configuration_max_displacement_m"] == 2.0
    assert large["observed"]["max_configuration_max_displacement_m"] == 2.5
    assert len(large["observed"]["finite_material_pairs"]) == 22

    failed = criterion_s2(_scaled_run(synthetic_factory, failed=True))
    assert failed["passed"] is False
    assert failed["observed"]["n_finite_material_configurations"] == 0
    assert failed["observed"]["n_failed_rows"] == 22
    assert failed["observed"]["finite_material_pairs"] == []

    below_tolerance = synthetic_factory(displacement_m=0.5)
    assert criterion_s2(below_tolerance)["passed"] is False
    assert criterion_s2(below_tolerance)["observed"]["n_finite_material_configurations"] == 0


def test_s3_requires_explanations_for_every_material_row(synthetic_results, synthetic_factory):
    good = criterion_s3(synthetic_results)
    assert good["id"] == CRITERIA_IDS[2]
    assert good["passed"] is True
    assert good["observed"] == {
        "n_material_rows": 2,
        "n_material_rows_explained": 2,
        "n_unexplained_material_rows": 0,
        "n_material_rows_with_named_unavailable_operation": 2,
        "summary_unexplained_material_rows": 0,
    }

    missing = copy.deepcopy(synthetic_results)
    missing["pairs"][0]["removals"][0]["explanation"] = ""
    result = criterion_s3(missing)
    assert result["passed"] is False
    assert result["observed"]["n_unexplained_material_rows"] == 1
    # recompute summary unexplained too so both checks are exercised
    rescored = rescore_results(synthetic_results, 1.0)
    rescored["pairs"][0]["removals"][0]["explanation"] = "Baseline used a grid."
    assert criterion_s3(rescored)["passed"] is False

    no_pipeline_change = copy.deepcopy(synthetic_results)
    no_pipeline_change["pairs"][0]["removals"][0]["pipeline_changed"] = False
    row = no_pipeline_change["pairs"][0]["removals"][0]
    row["outcome"] = "shifted_fallback"
    assert criterion_s3(no_pipeline_change)["passed"] is False

    failed = criterion_s3(synthetic_factory(failed=True))
    assert failed["passed"] is True
    assert failed["observed"]["n_material_rows"] == 2
    assert failed["observed"]["n_material_rows_with_named_unavailable_operation"] == 0


def test_s4_requires_two_matching_fresh_builds_and_checked_in_match(synthetic_factory):
    run = _scaled_run(synthetic_factory)
    docker_info = _healthy_context()["docker_info"]
    good = criterion_s4(run, copy.deepcopy(run), copy.deepcopy(run), docker_info)
    assert good["id"] == CRITERIA_IDS[3]
    assert good["passed"] is True
    observed = good["observed"]
    assert observed["n_rows_compared"] == 44
    assert observed["n_rows_matching_between_fresh_builds"] == 44
    assert observed["fresh_build_classifications_identical"] is True
    assert observed["checked_in_matches_fresh_build"] is True
    assert observed["run_a_signature_sha256"] == observed["run_b_signature_sha256"]
    assert observed["run_a_signature_sha256"] == observed["checked_in_signature_sha256"]
    assert observed["n_fresh_container_builds"] == 2
    assert observed["container_network_mode"] == "none"

    mutated_b = copy.deepcopy(run)
    mutated_b["pairs"][0]["removals"][0]["outcome"] = "failed"
    mismatch = criterion_s4(run, mutated_b, copy.deepcopy(run), docker_info)
    assert mismatch["passed"] is False
    assert mismatch["observed"]["fresh_build_classifications_identical"] is False
    assert mismatch["observed"]["n_rows_matching_between_fresh_builds"] == 43

    mutated_checked = copy.deepcopy(run)
    mutated_checked["pairs"][0]["removals"][0]["material"] = False
    stale = criterion_s4(run, copy.deepcopy(run), mutated_checked, docker_info)
    assert stale["passed"] is False
    assert stale["observed"]["checked_in_matches_fresh_build"] is False

    one_build = criterion_s4(run, copy.deepcopy(run), copy.deepcopy(run), {**docker_info, "n_fresh_builds": 1})
    assert one_build["passed"] is False

    small = criterion_s4(
        synthetic_factory(),
        synthetic_factory(),
        synthetic_factory(),
        docker_info,
    )
    assert small["passed"] is False  # only 4 rows < 40

    errored = criterion_s4(None, None, run, {**docker_info, "n_fresh_builds": 0, "error": "docker missing"})
    assert errored["passed"] is False
    assert errored["observed"]["error"] == "docker missing"


def test_kill_k1_threshold_and_failure_fraction(synthetic_factory):
    healthy = kill_k1(_scaled_run(synthetic_factory))
    assert healthy["id"] == KILL_IDS[0]
    assert healthy["triggered"] is False
    assert healthy["observed"]["fraction_failed"] == 0.0

    failed = kill_k1(_scaled_run(synthetic_factory, failed=True))
    assert failed["triggered"] is True
    assert failed["observed"]["fraction_failed"] == 1.0

    partial = _scaled_run(synthetic_factory)
    dependent_rows = [
        removal for pair in partial["pairs"] for removal in pair["removals"] if removal["grid_dependent"]
    ]
    for removal in dependent_rows[:17]:  # 17 / 22 = 0.7727 < 0.8
        removal["outcome"] = "failed"
    below = kill_k1(partial)
    assert below["observed"]["fraction_failed"] == pytest.approx(0.7727)
    assert below["triggered"] is False
    dependent_rows[17]["outcome"] = "failed"  # 18 / 22 = 0.818 >= 0.8
    above = kill_k1(partial)
    assert above["triggered"] is True

    assert kill_k1(None)["triggered"] is False


def test_tooling_verdict_and_kill_k2():
    clean = tooling_verdict(
        ["projinfo", "cs2cs", "gie"],
        [],
        {},
        ["CRS", "Geod", "Transformer", "TransformerGroup"],
    )
    assert clean["equivalent_tooling_detected"] is False
    assert clean["proj_cli_equivalent_feature"] is False
    assert clean["pyproj_equivalent_api"] is False

    ordinary_help = tooling_verdict(
        ["projinfo", "cs2cs", "gie"],
        ["projinfo"],
        {"projinfo": "usage: projinfo [-o formats] [--grid-check] object"},
        ["CRS"],
    )
    assert ordinary_help["equivalent_tooling_detected"] is False
    assert ordinary_help["proj_cli_found"] == ["projinfo"]

    cli_equiv = tooling_verdict(
        ["projinfo", "cs2cs", "gie"],
        ["projinfo"],
        {"projinfo": "usage: projinfo --grid-removal-report EPSG:4277 EPSG:4258"},
        ["CRS"],
    )
    assert cli_equiv["equivalent_tooling_detected"] is True
    assert "projinfo" in cli_equiv["proj_cli_help_pattern_matches"]
    assert kill_k2(cli_equiv)["triggered"] is True

    api_equiv = tooling_verdict(
        ["projinfo", "cs2cs", "gie"],
        [],
        {},
        ["CRS", "grid_sensitivity_scan"],
    )
    assert api_equiv["pyproj_equivalent_api"] is True
    assert api_equiv["pyproj_equivalent_api_names"] == ["grid_sensitivity_scan"]
    assert kill_k2(api_equiv)["triggered"] is True

    assert kill_k2(clean)["triggered"] is False
    assert kill_k2(None)["triggered"] is False

    scan = scan_tooling()
    assert scan["proj_cli_tools_checked"] == ["projinfo", "cs2cs", "gie"]
    assert set(scan) == set(clean)


def test_kill_k3_detects_licensing_isolation_or_grid_usage_failures(synthetic_results):
    healthy = kill_k3(synthetic_results, grid_files_verified=2, expected_grids=2)
    assert healthy["id"] == KILL_IDS[2]
    assert healthy["triggered"] is False
    assert healthy["observed"]["licences_documented"] is True
    assert healthy["observed"]["isolation_probes_ok"] is True
    assert healthy["observed"]["all_baseline_points_use_expected_grid"] is True

    assert kill_k3(synthetic_results, grid_files_verified=1, expected_grids=2)["triggered"] is True

    no_licence = copy.deepcopy(synthetic_results)
    no_licence["grids"][0]["licence"] = ""
    assert kill_k3(no_licence, 2, 2)["triggered"] is True

    probe_bad = copy.deepcopy(synthetic_results)
    probe_bad["isolation"]["baseline"]["ok"] = False
    assert kill_k3(probe_bad, 2, 2)["triggered"] is True

    network_on = copy.deepcopy(synthetic_results)
    network_on["isolation"]["baseline"]["network_enabled"] = True
    assert kill_k3(network_on, 2, 2)["triggered"] is True

    baseline_bad = copy.deepcopy(synthetic_results)
    baseline_bad["pairs"][0]["baseline"]["all_points_use_expected_grid"] = False
    assert kill_k3(baseline_bad, 2, 2)["triggered"] is True

    assert kill_k3(None, 2, 2)["triggered"] is False


def test_evaluate_gate_pass_and_fail_paths(synthetic_factory, synthetic_results):
    run = _scaled_run(synthetic_factory)
    context = _healthy_context()
    gate = evaluate_gate(
        run_a=run,
        run_b=copy.deepcopy(run),
        checked_in=copy.deepcopy(run),
        docker_info=context["docker_info"],
        tooling=context["tooling"],
        grid_files_verified=context["grid_files_verified"],
        expected_grids=context["expected_grids"],
    )
    assert gate["schema_version"] == 1
    assert gate["kind"] == "gate"
    assert gate["project"] == "gridabsent"
    assert gate["criteria_source"] == "GATE.md"
    assert [item["id"] for item in gate["criteria"]] == list(CRITERIA_IDS)
    assert [item["id"] for item in gate["kill_criteria"]] == list(KILL_IDS)
    for criterion in gate["criteria"]:
        assert set(criterion) == {"id", "description", "threshold", "observed", "passed"}
    for kill in gate["kill_criteria"]:
        assert {"id", "description", "observed", "triggered"} <= set(kill)
    assert gate["all_success_passed"] is True
    assert gate["kill_triggered"] is False
    assert gate["gate_passed"] is True
    assert gate["docker"]["n_fresh_builds"] == 2
    assert gate["docker"]["network_mode"] == "none"

    failed_run = _scaled_run(synthetic_factory, failed=True)
    failed_gate = evaluate_gate(
        run_a=failed_run,
        run_b=copy.deepcopy(failed_run),
        checked_in=copy.deepcopy(failed_run),
        docker_info=context["docker_info"],
        tooling=context["tooling"],
        grid_files_verified=2,
        expected_grids=2,
    )
    assert failed_gate["all_success_passed"] is False
    assert failed_gate["kill_triggered"] is True
    assert failed_gate["gate_passed"] is False
    assert any(kill["id"] == KILL_IDS[0] and kill["triggered"] for kill in failed_gate["kill_criteria"])

    error_gate = evaluate_gate(
        run_a=None,
        run_b=None,
        checked_in=synthetic_results,
        docker_info={**context["docker_info"], "n_fresh_builds": 0, "error": "docker unavailable"},
        tooling=None,
        grid_files_verified=2,
        expected_grids=2,
    )
    assert error_gate["all_success_passed"] is False
    assert error_gate["gate_passed"] is False
    assert all(not item["passed"] for item in error_gate["criteria"])
    assert error_gate["criteria"][0]["observed"] == {"error": "docker unavailable"}


def test_signature_changes_when_classification_changes(synthetic_results):
    rows = classification_rows(synthetic_results)
    assert len(rows) == 4
    first = signature_sha256(synthetic_results)
    assert len(first) == 64
    modified = copy.deepcopy(synthetic_results)
    modified["pairs"][0]["removals"][0]["outcome"] = "failed"
    assert signature_sha256(modified) != first
    # Tiny float noise below the 1 mm rounding grid does not change the signature.
    noisy = copy.deepcopy(synthetic_results)
    noisy["pairs"][0]["removals"][0]["max_displacement_m"] += 1e-10
    noisy["pairs"][0]["baseline"]["points"][0]["target_lon"] += 1e-12
    assert signature_sha256(noisy) == first


def test_checked_in_gate_json_is_internally_consistent_with_summary():
    gate = json.loads((ROOT / "reports" / "gate.json").read_text(encoding="utf-8"))
    summary = json.loads((ROOT / "reports" / "summary.json").read_text(encoding="utf-8"))
    assert gate["schema_version"] == 1
    assert gate["kind"] == "gate"
    assert gate["project"] == "gridabsent"
    assert gate["criteria_source"] == "GATE.md"
    assert gate["check_command"] == "uv run python experiments/check_gate.py"
    assert [item["id"] for item in gate["criteria"]] == list(CRITERIA_IDS)
    assert [item["id"] for item in gate["kill_criteria"]] == list(KILL_IDS)
    assert gate["all_success_passed"] == all(item["passed"] for item in gate["criteria"])
    assert gate["kill_triggered"] == any(item["triggered"] for item in gate["kill_criteria"])
    assert gate["gate_passed"] == (gate["all_success_passed"] and not gate["kill_triggered"])

    # S1-S3 observed values must equal recomputation from the checked-in evidence.
    by_id = {item["id"]: item for item in gate["criteria"]}
    for recomputed in (criterion_s1(summary), criterion_s2(summary), criterion_s3(summary)):
        saved = by_id[recomputed["id"]]
        assert saved["observed"] == recomputed["observed"], recomputed["id"]
        assert saved["passed"] == recomputed["passed"], recomputed["id"]
        assert saved["threshold"] == recomputed["threshold"]
        assert saved["description"] == recomputed["description"]

    s4 = by_id[CRITERIA_IDS[3]]
    obs = s4["observed"]
    checked_sig = signature_sha256(summary)
    assert obs["checked_in_signature_sha256"] == checked_sig
    assert obs["run_a_signature_sha256"] == obs["run_b_signature_sha256"] == checked_sig
    assert obs["n_rows_compared"] == summary["summary"]["n_rows"] == len(classification_rows(summary))
    assert obs["n_rows_matching_between_fresh_builds"] == obs["n_rows_compared"]
    assert obs["fresh_build_classifications_identical"] is True
    assert obs["checked_in_matches_fresh_build"] is True
    assert obs["n_fresh_container_builds"] == 2
    assert obs["container_network_mode"] == "none"
    assert obs["dockerfile"] == "docker/Dockerfile"
    assert obs["base_image_digest"].startswith("python:3.13-slim@sha256:")
    assert gate["docker"]["n_fresh_builds"] == 2

    kill_by_id = {item["id"]: item for item in gate["kill_criteria"]}
    for recomputed in (
        kill_k1(summary),
        kill_k3(summary, len(GRID_CATALOG), len(GRID_CATALOG)),
    ):
        saved = kill_by_id[recomputed["id"]]
        assert saved["observed"] == recomputed["observed"], recomputed["id"]
        assert saved["triggered"] == recomputed["triggered"], recomputed["id"]
    k2 = kill_by_id[KILL_IDS[1]]
    assert k2["observed"]["proj_cli_tools_checked"] == ["projinfo", "cs2cs", "gie"]
    assert k2["observed"]["equivalent_tooling_detected"] == k2["triggered"]


def test_gate_docs_list_every_criterion_and_command():
    gate_md = (ROOT / "GATE.md").read_text(encoding="utf-8")
    for identifier in (*CRITERIA_IDS, *KILL_IDS):
        assert identifier in gate_md, identifier
    assert "uv run python experiments/check_gate.py" in gate_md
    assert "reports/gate.json" in gate_md
    assert (ROOT / "docker" / "Dockerfile").is_file()
    dockerfile = (ROOT / "docker" / "Dockerfile").read_text(encoding="utf-8")
    assert "pyproj==3.8.0" in dockerfile
    assert "@sha256:" in dockerfile
    assert ".runtime" in (ROOT / ".dockerignore").read_text(encoding="utf-8")


def test_check_gate_cli_fails_cleanly_without_verified_cache(tmp_path, capsys):
    spec = importlib.util.spec_from_file_location("gridabsent_check_gate", ROOT / "experiments" / "check_gate.py")
    check_gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(check_gate)

    reports = tmp_path / "reports"
    reports.mkdir()
    (reports / "summary.json").write_text((ROOT / "reports" / "summary.json").read_text(encoding="utf-8"))
    code = check_gate.main(
        [
            "--cache-dir",
            str(tmp_path / "empty-cache"),
            "--runtime-dir",
            str(tmp_path / "runtime"),
            "--reports-dir",
            str(reports),
        ]
    )
    assert code == 2
    captured = capsys.readouterr()
    assert "pinned grid cache not ready" in captured.err
    assert not (reports / "gate.json").exists()

    # Missing checked-in summary also fails cleanly.
    from gridabsent.grids import resolve_grids

    cache = tmp_path / "cache"
    cache.mkdir()
    for spec in resolve_grids():
        (cache / spec.filename).write_bytes(b"\x00" * spec.size_bytes)
    code_integrity = check_gate.main(
        [
            "--cache-dir",
            str(cache),
            "--runtime-dir",
            str(tmp_path / "runtime"),
            "--reports-dir",
            str(tmp_path / "missing-reports"),
        ]
    )
    assert code_integrity == 2
    assert "pinned grid cache not ready" in capsys.readouterr().err
