"""Pre-registered gate evaluation for gridabsent (see GATE.md).

Every observed value is computed from real fresh runs and checked-in evidence;
nothing here hardcodes expected outcomes. Thresholds mirror GATE.md.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess

GATE_SCHEMA_VERSION = 1
CRITERIA_IDS = (
    "S1_grid_dependent_pairs",
    "S2_finite_material_shifts",
    "S3_all_differences_explained",
    "S4_two_fresh_container_builds",
)
KILL_IDS = (
    "K1_explicit_errors_dominate",
    "K2_prior_art_equivalent_tooling",
    "K3_licensing_or_isolation_blocks",
)
EQUIVALENT_TOOL_PATTERN = re.compile(
    r"remove[\s_-]*grid|grid[\s_-]*remov|sensitivity|impact[\s_-]*report|grid[\s_-]*dependen",
    re.IGNORECASE,
)
EQUIVALENT_API_PATTERN = re.compile(r"remove_grid|grid_sensitiv|impact_report|grid_dependen", re.IGNORECASE)
PROJ_CLI_TOOLS = ("projinfo", "cs2cs", "gie")

S1_DESCRIPTION = (
    "Evaluate at least 20 distinct grid-dependent CRS pairs across at least four geographic regions, "
    "with every baseline point succeeding via the expected grid."
)
S1_THRESHOLD = (
    "n_pairs >= 20 AND n_regions >= 4 AND n_pairs_using_expected_grid == n_pairs AND "
    "n_pairs_all_points_use_expected_grid == n_pairs"
)
S2_DESCRIPTION = (
    "Demonstrate at least five grid-removal configurations (CRS pair x removed grid) returning finite "
    "coordinates materially displaced (max displacement > tolerance_m)."
)
S2_THRESHOLD = "n_finite_material_configurations >= 5 at stored tolerance_m (1.0 m); finite means n_ok == n_points and n_failed == 0"
S3_DESCRIPTION = (
    "Explain every confirmed (material) difference through selected-operation metadata or explicit failure, "
    "with zero unexplained material rows."
)
S3_THRESHOLD = (
    "n_material_rows > 0 AND n_material_rows_explained == n_material_rows AND n_unexplained_material_rows == 0 AND "
    "summary.unexplained_material_rows == []"
)
S4_DESCRIPTION = (
    "Reproduce identical classifications across two fresh container builds and against the checked-in "
    "reports/summary.json classification signature."
)
S4_THRESHOLD = (
    "two independent fresh container builds (docker build --no-cache of docker/Dockerfile, each run with "
    "--network none) produce identical classification rows for all pair x removal rows (>= 40 rows), and the "
    "checked-in reports/summary.json has the same classification signature"
)
K1_DESCRIPTION = (
    "Almost every meaningful missing-grid case simply raises an explicit error under common configurations."
)
K1_THRESHOLD = "triggered if fraction of grid-dependent rows with outcome == 'failed' is >= 0.8"
K2_DESCRIPTION = (
    "Existing PROJ tooling provides equivalent automated removal experiments and spatial impact reporting."
)
K2_THRESHOLD = (
    "triggered if an installed PROJ CLI tool (projinfo/cs2cs/gie) advertises per-grid removal / sensitivity / "
    "impact reporting in --help, or the installed pyproj API exposes such a function (scan in pinned container)"
)
K3_DESCRIPTION = (
    "Grid licensing or environment isolation prevents reproducible public examples."
)
K3_THRESHOLD = (
    "triggered if pinned grid files fail verification, grid licence/attribution metadata is missing, any isolated "
    "PROJ_DATA probe fails, network is enabled in any configuration, or baseline grid use/point transformation is incomplete"
)


def _round(value, digits: int = 3):
    if value is None:
        return None
    return round(float(value), digits)


def classification_rows(results: dict) -> list[str]:
    """Canonical JSON string per (CRS pair x removed grid) row, plus baseline context."""
    rows: list[str] = []
    for pair in results.get("pairs", []):
        baseline = pair["baseline"]
        baseline_context = {
            "pair_id": pair["id"],
            "region_id": pair["region_id"],
            "grid_id": pair["grid_id"],
            "source_crs": pair["source_crs"],
            "target_crs": pair["target_crs"],
            "baseline_pipelines": list(baseline.get("pipelines", [])),
            "baseline_points": [
                {
                    "index": point["index"],
                    "kind": point["kind"],
                    "status": point["status"],
                    "pipeline": point.get("pipeline"),
                    "target_lon": _round(point.get("target_lon"), 6),
                    "target_lat": _round(point.get("target_lat"), 6),
                }
                for point in baseline.get("points", [])
            ],
        }
        for removal in pair.get("removals", []):
            payload = {
                "pair": baseline_context,
                "removal": {
                    "grid_id": removal["grid_id"],
                    "grid_filename": removal["grid_filename"],
                    "outcome": removal["outcome"],
                    "material": bool(removal["material"]),
                    "grid_dependent": bool(removal["grid_dependent"]),
                    "pipeline_changed": bool(removal["pipeline_changed"]),
                    "n_points": removal["n_points"],
                    "n_ok": removal["n_ok"],
                    "n_failed": removal["n_failed"],
                    "n_shifted": removal["n_shifted"],
                    "n_unchanged": removal["n_unchanged"],
                    "max_displacement_m": _round(removal.get("max_displacement_m")),
                    "mean_displacement_m": _round(removal.get("mean_displacement_m")),
                    "min_displacement_m": _round(removal.get("min_displacement_m")),
                    "p95_displacement_m": _round(removal.get("p95_displacement_m")),
                    "pipelines": list(removal.get("pipelines", [])),
                    "unavailable_operations": sorted(removal.get("unavailable_operations", [])),
                    "explanation": removal.get("explanation", ""),
                    "points": [
                        {
                            "index": point["index"],
                            "status": point["status"],
                            "pipeline": point.get("pipeline"),
                            "displacement_m": _round(point.get("displacement_m")),
                        }
                        for point in removal.get("points", [])
                    ],
                },
            }
            rows.append(json.dumps(payload, sort_keys=True, separators=(",", ":")))
    return rows


def signature_sha256(results: dict) -> str:
    return hashlib.sha256("\n".join(classification_rows(results)).encode("utf-8")).hexdigest()


def tooling_verdict(
    tools_checked: list[str] | tuple[str, ...],
    cli_found: list[str],
    cli_help_texts: dict[str, str],
    api_names: list[str],
) -> dict:
    """Classify whether installed tooling advertises the wedge feature (pure, testable)."""
    matched_help = {}
    for tool in sorted(cli_help_texts):
        match = EQUIVALENT_TOOL_PATTERN.search(cli_help_texts[tool] or "")
        if match:
            matched_help[tool] = match.group(0)
    api_matches = sorted({name for name in api_names if EQUIVALENT_API_PATTERN.search(name)})
    cli_equivalent = bool(matched_help)
    return {
        "proj_cli_tools_checked": list(tools_checked),
        "proj_cli_found": sorted(cli_found),
        "proj_cli_help_pattern_matches": matched_help,
        "proj_cli_equivalent_feature": cli_equivalent,
        "pyproj_equivalent_api_names": api_matches,
        "pyproj_equivalent_api": bool(api_matches),
        "equivalent_tooling_detected": bool(cli_equivalent or api_matches),
        "scan_environment": "pinned docker/Dockerfile container (python:3.13-slim + pyproj==3.8.0)",
    }


def scan_tooling() -> dict:
    """Scan the current (container) environment for equivalent prior-art tooling."""
    cli_found: list[str] = []
    cli_help_texts: dict[str, str] = {}
    for tool in PROJ_CLI_TOOLS:
        path = shutil.which(tool)
        if path:
            cli_found.append(tool)
            try:
                proc = subprocess.run(
                    [path, "--help"], capture_output=True, text=True, timeout=10, check=False
                )
                cli_help_texts[tool] = (proc.stdout or "") + (proc.stderr or "")
            except Exception as exc:  # pragma: no cover - environment-dependent
                cli_help_texts[tool] = f"__help_failed__: {exc}"
    import pyproj
    import pyproj.transformer

    api_names = sorted(set(dir(pyproj)) | set(dir(pyproj.transformer)))
    return tooling_verdict(PROJ_CLI_TOOLS, cli_found, cli_help_texts, api_names)


def _summary_counts(run: dict) -> dict:
    summary = run.get("summary", {})
    return {
        "n_pairs": summary.get("n_pairs"),
        "n_rows": summary.get("n_rows"),
        "n_points_per_pair": summary.get("n_points_per_pair"),
        "n_point_samples": summary.get("n_point_samples"),
        "n_grid_dependent_rows": summary.get("n_grid_dependent_rows"),
        "n_control_rows": summary.get("n_control_rows"),
        "n_material_rows": summary.get("n_material_rows"),
        "n_failed_rows": summary.get("n_failed_rows"),
        "outcome_counts": summary.get("outcome_counts"),
        "max_displacement_m": _round(summary.get("max_displacement_m")),
        "all_material_differences_explained": summary.get("all_material_differences_explained"),
    }


def criterion_s1(run: dict) -> dict:
    pairs = run.get("pairs", [])
    n_pairs = len(pairs)
    regions = sorted({pair["region_id"] for pair in pairs})
    using = sum(
        1
        for pair in pairs
        if pair["baseline"].get("uses_expected_grid")
        and pair["baseline"].get("all_points_use_expected_grid")
        and pair["baseline"].get("n_ok") == pair["baseline"].get("n_points")
        and pair["baseline"].get("n_failed") == 0
    )
    n_points = sum(pair["baseline"].get("n_points", 0) for pair in pairs)
    n_ok = sum(pair["baseline"].get("n_ok", 0) for pair in pairs)
    passed = n_pairs >= 20 and len(regions) >= 4 and using == n_pairs and n_pairs > 0
    return {
        "id": CRITERIA_IDS[0],
        "description": S1_DESCRIPTION,
        "threshold": S1_THRESHOLD,
        "observed": {
            "n_pairs": n_pairs,
            "n_regions": len(regions),
            "regions": regions,
            "n_pairs_using_expected_grid_all_points": using,
            "n_baseline_points_total": n_points,
            "n_baseline_points_ok": n_ok,
            "pairs_by_grid": {
                grid_id: sum(1 for pair in pairs if pair["grid_id"] == grid_id)
                for grid_id in sorted({pair["grid_id"] for pair in pairs})
            },
        },
        "passed": bool(passed),
    }


def criterion_s2(run: dict) -> dict:
    tolerance_m = float(run["scoring"]["tolerance_m"])
    rows = [(pair, removal) for pair in run.get("pairs", []) for removal in pair.get("removals", [])]
    dependent = [removal for _, removal in rows if removal["grid_dependent"]]
    def _finite_material(removal: dict) -> bool:
        return (
            removal["outcome"] in ("shifted_fallback", "shifted_same_operation")
            and removal["n_ok"] == removal["n_points"]
            and removal["n_failed"] == 0
            and removal.get("max_displacement_m") is not None
            and removal["max_displacement_m"] > tolerance_m
        )

    finite_material = [removal for removal in dependent if _finite_material(removal)]
    finite_pairs = [
        pair["id"] for pair, removal in rows if removal["grid_dependent"] and _finite_material(removal)
    ]
    maxima = [removal["max_displacement_m"] for removal in finite_material]
    controls = [
        (pair["id"], removal["grid_id"])
        for pair, removal in rows
        if not removal["grid_dependent"] and removal["outcome"] == "unused"
    ]
    return {
        "id": CRITERIA_IDS[1],
        "description": S2_DESCRIPTION,
        "threshold": S2_THRESHOLD,
        "observed": {
            "n_grid_dependent_rows": len(dependent),
            "n_finite_material_configurations": len(finite_material),
            "min_configuration_max_displacement_m": _round(min(maxima)) if maxima else None,
            "max_configuration_max_displacement_m": _round(max(maxima)) if maxima else None,
            "tolerance_m": tolerance_m,
            "n_failed_rows": sum(1 for _, removal in rows if removal["outcome"] == "failed"),
            "n_control_rows_unused": len(controls),
            "finite_material_pairs": finite_pairs,
        },
        "passed": bool(len(finite_material) >= 5),
    }


def _explained(pair: dict, removal: dict) -> bool:
    baseline_pipelines = pair["baseline"].get("pipelines") or []
    pipelines = removal.get("pipelines") or []
    text = removal.get("explanation") or ""
    if not text or not baseline_pipelines or removal["grid_filename"] not in text:
        return False
    if removal["outcome"] == "failed":
        return removal.get("n_failed", 0) > 0
    if removal["outcome"] == "shifted_fallback":
        return bool(pipelines) and bool(removal.get("pipeline_changed"))
    if removal["outcome"] == "shifted_same_operation":
        return bool(pipelines)
    return False


def criterion_s3(run: dict) -> dict:
    rows = [(pair, removal) for pair in run.get("pairs", []) for removal in pair.get("removals", [])]
    material = [(pair, removal) for pair, removal in rows if removal.get("material")]
    explained = [(pair, removal) for pair, removal in material if _explained(pair, removal)]
    named_unavailable = [
        removal
        for _, removal in material
        if removal["outcome"] in ("shifted_fallback", "shifted_same_operation")
        and removal.get("unavailable_operations")
    ]
    summary_unexplained = run.get("summary", {}).get("unexplained_material_rows", [])
    unexplained_count = len(material) - len(explained)
    passed = (
        len(material) > 0
        and len(explained) == len(material)
        and unexplained_count == 0
        and summary_unexplained == []
    )
    return {
        "id": CRITERIA_IDS[2],
        "description": S3_DESCRIPTION,
        "threshold": S3_THRESHOLD,
        "observed": {
            "n_material_rows": len(material),
            "n_material_rows_explained": len(explained),
            "n_unexplained_material_rows": unexplained_count,
            "n_material_rows_with_named_unavailable_operation": len(named_unavailable),
            "summary_unexplained_material_rows": len(summary_unexplained),
        },
        "passed": bool(passed),
    }


def criterion_s4(
    run_a: dict | None,
    run_b: dict | None,
    checked_in: dict | None,
    docker_info: dict,
) -> dict:
    if run_a is None or run_b is None:
        observed = {
            "n_fresh_container_builds": int(docker_info.get("n_fresh_builds", 0)),
            "dockerfile": docker_info.get("dockerfile"),
            "base_image_digest": docker_info.get("base_image_digest"),
            "container_network_mode": docker_info.get("network_mode"),
            "error": docker_info.get("error", "fresh container runs unavailable"),
        }
        return {
            "id": CRITERIA_IDS[3],
            "description": S4_DESCRIPTION,
            "threshold": S4_THRESHOLD,
            "observed": observed,
            "passed": False,
        }
    rows_a = classification_rows(run_a)
    rows_b = classification_rows(run_b)
    rows_checked = classification_rows(checked_in) if checked_in else []
    matching = sum(1 for left, right in zip(rows_a, rows_b) if left == right) if len(rows_a) == len(rows_b) else 0
    identical = bool(rows_a) and rows_a == rows_b
    checked_match = bool(rows_a) and rows_a == rows_checked
    passed = (
        identical
        and checked_match
        and len(rows_a) >= 40
        and int(docker_info.get("n_fresh_builds", 0)) == 2
    )
    return {
        "id": CRITERIA_IDS[3],
        "description": S4_DESCRIPTION,
        "threshold": S4_THRESHOLD,
        "observed": {
            "n_fresh_container_builds": int(docker_info.get("n_fresh_builds", 0)),
            "dockerfile": docker_info.get("dockerfile"),
            "base_image_digest": docker_info.get("base_image_digest"),
            "container_network_mode": docker_info.get("network_mode"),
            "n_rows_compared": len(rows_a),
            "n_rows_matching_between_fresh_builds": matching,
            "fresh_build_classifications_identical": identical,
            "run_a_signature_sha256": signature_sha256(run_a),
            "run_b_signature_sha256": signature_sha256(run_b),
            "checked_in_signature_sha256": signature_sha256(checked_in) if checked_in else None,
            "checked_in_matches_fresh_build": checked_match,
            "run_a_summary": _summary_counts(run_a),
            "run_b_summary": _summary_counts(run_b),
        },
        "passed": bool(passed),
    }


def kill_k1(run: dict | None) -> dict:
    if run is None:
        return {
            "id": KILL_IDS[0],
            "description": K1_DESCRIPTION,
            "threshold": K1_THRESHOLD,
            "observed": {"error": "no fresh run available"},
            "triggered": False,
        }
    dependent = [
        removal
        for pair in run.get("pairs", [])
        for removal in pair.get("removals", [])
        if removal["grid_dependent"]
    ]
    failed = sum(1 for removal in dependent if removal["outcome"] == "failed")
    fraction = (failed / len(dependent)) if dependent else 0.0
    return {
        "id": KILL_IDS[0],
        "description": K1_DESCRIPTION,
        "threshold": K1_THRESHOLD,
        "observed": {
            "n_grid_dependent_rows": len(dependent),
            "n_failed_rows": failed,
            "fraction_failed": round(fraction, 4),
            "threshold_fraction": 0.8,
        },
        "triggered": bool(dependent and fraction >= 0.8),
    }


def kill_k2(tooling: dict | None) -> dict:
    if tooling is None:
        return {
            "id": KILL_IDS[1],
            "description": K2_DESCRIPTION,
            "threshold": K2_THRESHOLD,
            "observed": {"error": "tooling scan unavailable"},
            "triggered": False,
        }
    return {
        "id": KILL_IDS[1],
        "description": K2_DESCRIPTION,
        "threshold": K2_THRESHOLD,
        "observed": dict(tooling),
        "triggered": bool(tooling.get("equivalent_tooling_detected")),
    }


def kill_k3(run: dict | None, grid_files_verified: int, expected_grids: int) -> dict:
    if run is None:
        return {
            "id": KILL_IDS[2],
            "description": K3_DESCRIPTION,
            "threshold": K3_THRESHOLD,
            "observed": {
                "grid_files_verified": grid_files_verified,
                "expected_grids": expected_grids,
                "error": "no fresh run available",
            },
            "triggered": False,
        }
    probes = run.get("isolation", {})
    probes_ok = bool(probes) and all(
        bool(probe.get("ok")) and not probe.get("network_enabled") for probe in probes.values()
    )
    pairs = run.get("pairs", [])
    baseline_ok = bool(pairs) and all(
        pair["baseline"].get("all_points_use_expected_grid")
        and pair["baseline"].get("n_ok") == pair["baseline"].get("n_points")
        and pair["baseline"].get("n_failed") == 0
        for pair in pairs
    )
    grids = run.get("grids", [])
    licences = bool(grids) and all(
        bool(grid.get("licence")) and bool(grid.get("attribution")) and bool(grid.get("sha256")) and bool(grid.get("url"))
        for grid in grids
    )
    grids_ok = len(grids) == expected_grids and grid_files_verified == expected_grids and expected_grids > 0
    triggered = not (grids_ok and licences and probes_ok and baseline_ok)
    return {
        "id": KILL_IDS[2],
        "description": K3_DESCRIPTION,
        "threshold": K3_THRESHOLD,
        "observed": {
            "grid_files_verified": grid_files_verified,
            "expected_grids": expected_grids,
            "grids_registered_in_run": len(grids),
            "licences_documented": licences,
            "isolation_probes_ok": probes_ok,
            "all_configs_network_disabled": probes_ok,
            "all_baseline_points_use_expected_grid": baseline_ok,
        },
        "triggered": bool(triggered),
    }


def evaluate_gate(
    *,
    run_a: dict | None,
    run_b: dict | None,
    checked_in: dict | None,
    docker_info: dict,
    tooling: dict | None,
    grid_files_verified: int,
    expected_grids: int,
) -> dict:
    """Combine criteria and kill checks into the checked-in gate.json structure."""
    if run_a is None:
        error = docker_info.get("error", "fresh container runs unavailable")
        criteria = [
            {
                "id": cid,
                "description": desc,
                "threshold": threshold,
                "observed": {"error": error},
                "passed": False,
            }
            for cid, desc, threshold in (
                (CRITERIA_IDS[0], S1_DESCRIPTION, S1_THRESHOLD),
                (CRITERIA_IDS[1], S2_DESCRIPTION, S2_THRESHOLD),
                (CRITERIA_IDS[2], S3_DESCRIPTION, S3_THRESHOLD),
            )
        ]
        criteria.append(criterion_s4(None, None, checked_in, docker_info))
    else:
        criteria = [criterion_s1(run_a), criterion_s2(run_a), criterion_s3(run_a), criterion_s4(run_a, run_b, checked_in, docker_info)]
    kill_criteria = [
        kill_k1(run_a),
        kill_k2(tooling),
        kill_k3(run_a, grid_files_verified, expected_grids),
    ]
    all_success_passed = all(item["passed"] for item in criteria)
    kill_triggered = any(item["triggered"] for item in kill_criteria)
    return {
        "schema_version": GATE_SCHEMA_VERSION,
        "kind": "gate",
        "project": "gridabsent",
        "criteria_source": "GATE.md",
        "check_command": "uv run python experiments/check_gate.py",
        "criteria": criteria,
        "kill_criteria": kill_criteria,
        "all_success_passed": bool(all_success_passed),
        "kill_triggered": bool(kill_triggered),
        "gate_passed": bool(all_success_passed and not kill_triggered),
        "docker": {
            "dockerfile": docker_info.get("dockerfile"),
            "base_image_digest": docker_info.get("base_image_digest"),
            "n_fresh_builds": int(docker_info.get("n_fresh_builds", 0)),
            "network_mode": docker_info.get("network_mode"),
        },
        "evidence": {
            "checked_in_summary": "reports/summary.json",
            "checked_in_gate": "reports/gate.json",
            "fresh_container_runs": int(docker_info.get("n_fresh_builds", 0)),
            "grid_files_verified": grid_files_verified,
        },
    }
