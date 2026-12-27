"""Deployment-oriented dependency manifest built from sensitivity results."""

from __future__ import annotations

from gridabsent import __version__
from gridabsent.classify import describe_pipeline, gate_exit_code, gate_violations

MANIFEST_NOTES = [
    "Displacement is disagreement against the baseline selected operation in this pinned pyproj/PROJ "
    "deployment; it is not an absolute surveying-accuracy measurement.",
    "Baseline means the pyproj-bundled PROJ data directory plus the pinned grids in this catalogue. "
    "If a deployment also installs other higher-priority grids (for example NADCON5 rasters), PROJ may "
    "select different operations than the baseline used here.",
    "Removal experiments run offline in fresh PROJ_DATA copies with PROJ_NETWORK=OFF; pyproj's default "
    "Transformer.from_crs silently selects a lower-accuracy fallback unless the application checks "
    "TransformerGroup.best_available or restricts operations.",
]


def _severity(pairs_requiring_grid: int, material_pairs: int, failed_pairs: int) -> str:
    if material_pairs > 0 or failed_pairs > 0:
        return "material"
    if pairs_requiring_grid > 0:
        return "minor"
    return "none"


def build_dependency_manifest(results: dict) -> dict:
    """Build a deployment-facing dependency manifest from scored sensitivity results."""
    if results.get("kind") != "sensitivity" or not results.get("pairs"):
        raise ValueError("build_dependency_manifest requires scored sensitivity results with pairs")
    pairs = results["pairs"]
    tolerance_m = float(results.get("scoring", {}).get("tolerance_m", 1.0))
    summary = results.get("summary") or {}

    grid_records = {record["id"]: record for record in results.get("grids", [])}
    dependencies: dict[str, dict] = {}
    unused_scenarios: list[dict] = []

    for pair in pairs:
        for removal in pair.get("removals", []):
            grid_id = removal["grid_id"]
            entry = dependencies.setdefault(
                grid_id,
                {
                    "grid_id": grid_id,
                    "filename": removal["grid_filename"],
                    "url": grid_records.get(grid_id, {}).get("url"),
                    "sha256": grid_records.get(grid_id, {}).get("sha256"),
                    "required_by": [],
                    "control_rows_unaffected": 0,
                    "control_rows_changed": 0,
                },
            )
            if not removal["grid_dependent"]:
                if removal["outcome"] == "unused":
                    entry["control_rows_unaffected"] += 1
                else:
                    entry["control_rows_changed"] += 1
                continue
            item = {
                "pair_id": pair["id"],
                "region_id": pair["region_id"],
                "region_name": pair.get("region_name", pair["region_id"]),
                "source_crs": pair["source_crs"],
                "target_crs": pair["target_crs"],
                "outcome": removal["outcome"],
                "material": bool(removal["material"]),
                "n_points": removal["n_points"],
                "n_ok": removal["n_ok"],
                "n_failed": removal["n_failed"],
                "max_displacement_m": removal.get("max_displacement_m"),
                "mean_displacement_m": removal.get("mean_displacement_m"),
                "p95_displacement_m": removal.get("p95_displacement_m"),
                "pipeline_changed": bool(removal["pipeline_changed"]),
                "baseline_operation": "; ".join(
                    describe_pipeline(pipeline) for pipeline in (pair["baseline"].get("pipelines") or [])
                ) or describe_pipeline(None),
                "baseline_pipelines": list(pair["baseline"].get("pipelines") or []),
                "baseline_pipeline": (pair["baseline"].get("pipelines") or [None])[0],
                "selected_operation_after_removal": "; ".join(
                    describe_pipeline(pipeline) for pipeline in (removal.get("pipelines") or [])
                ) or describe_pipeline(None),
                "selected_pipelines_after_removal": list(removal.get("pipelines") or []),
                "selected_pipeline_after_removal": (removal.get("pipelines") or [None])[0],
                "unavailable_operations_when_removed": list(removal.get("unavailable_operations") or []),
                "explanation": removal.get("explanation", ""),
            }
            entry["required_by"].append(item)

    for pair in pairs:
        if not pair["baseline"].get("uses_expected_grid", True):
            unused_scenarios.append(
                {
                    "pair_id": pair["id"],
                    "grid_id": pair["grid_id"],
                    "reason": "baseline pipeline does not reference the region's pinned grid",
                }
            )

    for grid_id, entry in dependencies.items():
        required = entry["required_by"]
        entry["pairs_tested"] = len(required) + entry["control_rows_unaffected"] + entry["control_rows_changed"]
        entry["pairs_requiring_grid"] = len(required)
        entry["material_pairs"] = sum(1 for item in required if item["material"])
        entry["failed_pairs"] = sum(1 for item in required if item["outcome"] == "failed")
        disp_values = [item["max_displacement_m"] for item in required if item.get("max_displacement_m") is not None]
        entry["max_displacement_m"] = max(disp_values) if disp_values else None
        entry["severity"] = _severity(entry["pairs_requiring_grid"], entry["material_pairs"], entry["failed_pairs"])
        peak = entry["max_displacement_m"]
        peak_text = f"{peak:.3f} m" if peak is not None else "no finite displacement"
        if entry["severity"] == "material":
            entry["recommended_action"] = (
                f"Install {entry['filename']} in PROJ_DATA (verify sha256 {entry['sha256']}). Without it, "
                f"{entry['material_pairs']} of {entry['pairs_requiring_grid']} grid-dependent CRS pair(s) silently "
                f"fall back or fail, moving coordinates up to {peak_text} against a {tolerance_m:g} m tolerance."
            )
        elif entry["severity"] == "minor":
            entry["recommended_action"] = (
                f"Install {entry['filename']} in PROJ_DATA to keep the intended operations; the observed maximum "
                f"displacement ({peak_text}) is within the {tolerance_m:g} m tolerance."
            )
        else:
            entry["recommended_action"] = f"{entry['filename']} is not required by the sampled CRS pairs."

    grid_entries = []
    for record in results.get("grids", []):
        grid_entries.append(
            {
                "id": record["id"],
                "filename": record["filename"],
                "url": record["url"],
                "sha256": record["sha256"],
                "size_bytes": record["size_bytes"],
                "transformation": record["transformation"],
                "licence": record["licence"],
                "attribution": record["attribution"],
                "epsg_operations": record.get("epsg_operations", []),
                "coverage": record.get("coverage"),
            }
        )

    violations = gate_violations(results)
    return {
        "schema_version": 1,
        "kind": "dependency-manifest",
        "tool": {"name": "gridabsent", "version": __version__},
        "environment": results.get("environment", {}),
        "scoring": {"tolerance_m": tolerance_m, "epsilon_m": results.get("scoring", {}).get("epsilon_m")},
        "grids": grid_entries,
        "summary": {
            "n_pairs": summary.get("n_pairs"),
            "n_regions": summary.get("n_regions"),
            "n_point_samples": summary.get("n_point_samples"),
            "n_grid_dependent_rows": summary.get("n_grid_dependent_rows"),
            "n_control_rows": summary.get("n_control_rows"),
            "n_material_rows": summary.get("n_material_rows"),
            "n_failed_rows": summary.get("n_failed_rows"),
            "max_displacement_m": summary.get("max_displacement_m"),
            "max_grid_dependent_displacement_m": summary.get("max_grid_dependent_displacement_m"),
            "all_material_differences_explained": summary.get("all_material_differences_explained"),
            "per_region": summary.get("per_region"),
        },
        "tolerance_gate": {
            "tolerance_m": tolerance_m,
            "within_tolerance": len(violations) == 0,
            "exit_code": gate_exit_code(results),
            "n_violations": len(violations),
            "violations": violations,
        },
        "dependencies": {key: dependencies[key] for key in sorted(dependencies)},
        "unused_scenarios": unused_scenarios,
        "notes": MANIFEST_NOTES,
    }
