"""Classification, materiality scoring, explanations, and tolerance gates."""

from __future__ import annotations

import copy
import math
import re
from typing import Iterable, Sequence

EPSILON_M = 1e-6
DEFAULT_TOLERANCE_M = 1.0

OUTCOMES = (
    "shifted_fallback",
    "shifted_same_operation",
    "identical",
    "failed",
    "unused",
    "unexpected_change",
)


def percentile(values: Sequence[float], fraction: float) -> float | None:
    """Linear-interpolated percentile (fraction in [0, 1]) of finite values."""
    clean = sorted(float(v) for v in values if v is not None and math.isfinite(v))
    if not clean:
        return None
    if len(clean) == 1:
        return clean[0]
    fraction = min(max(fraction, 0.0), 1.0)
    position = (len(clean) - 1) * fraction
    low = math.floor(position)
    high = math.ceil(position)
    if low == high:
        return clean[low]
    weight = position - low
    return clean[low] * (1 - weight) + clean[high] * weight


def grids_in_pipeline(pipeline: str | None) -> list[str]:
    """Return PROJ grid filenames referenced by ``grids=`` parameters in a pipeline."""
    if not pipeline:
        return []
    found: list[str] = []
    for match in re.finditer(r"(?:^|\s)grids=([^\s]+)", pipeline):
        for name in match.group(1).split(","):
            name = name.strip()
            if name and name not in found:
                found.append(name)
    return found


def pipeline_uses_grid(pipeline: str | None, grid_filename: str) -> bool:
    return grid_filename in grids_in_pipeline(pipeline)


def pipelines_use_grid(pipelines: Iterable[str | None], grid_filename: str) -> bool:
    return any(pipeline_uses_grid(pipeline, grid_filename) for pipeline in pipelines)


def _helmert_step(pipeline: str) -> str:
    inverse = "inv proj=helmert" in pipeline
    step = pipeline.split("proj=helmert", 1)[1] if "proj=helmert" in pipeline else ""
    step = step.split("step ", 1)[0]
    values = {}
    for key in ("x", "y", "z", "rx", "ry", "rz", "s"):
        match = re.search(rf"(?:^|\s){key}=([^\s]+)", step)
        if match:
            values[key] = match.group(1)
    if not values:
        return "inv helmert" if inverse else "helmert"
    inner = ", ".join(f"{key}={values[key]}" for key in ("x", "y", "z", "rx", "ry", "rz", "s") if key in values)
    return f"{'inv ' if inverse else ''}helmert({inner})"


def describe_pipeline(pipeline: str | None) -> str:
    """Human-readable summary of a PROJ operation pipeline string."""
    if pipeline is None:
        return "unknown (no operation recorded)"
    if pipeline == "identity":
        return "identity (sampling projection)"
    if "proj=helmert" in pipeline:
        return _helmert_step(pipeline)
    if "proj=hgridshift" in pipeline:
        grids = grids_in_pipeline(pipeline)
        prefix = "inv " if "inv proj=hgridshift" in pipeline else ""
        return f"{prefix}hgridshift({', '.join(grids) if grids else 'grid'})"
    if "proj=noop" in pipeline:
        return "noop (ballpark / no datum shift)"
    if "proj=pipeline" in pipeline:
        return "custom pipeline"
    return pipeline if len(pipeline) <= 80 else pipeline[:77] + "..."


def classify_point_displacement(
    displacement_m: float | None,
    *,
    baseline_ok: bool,
    perturbed_ok: bool,
    tolerance_m: float,
    epsilon_m: float = EPSILON_M,
) -> str:
    """Classify one sampled point after a grid removal."""
    if not baseline_ok:
        return "baseline_error"
    if not perturbed_ok or displacement_m is None or not math.isfinite(displacement_m):
        return "failed"
    if displacement_m <= epsilon_m:
        return "unchanged"
    if displacement_m <= tolerance_m:
        return "shifted_within_tolerance"
    return "shifted_over_tolerance"


def classify_removal(
    *,
    grid_dependent: bool,
    pipeline_changed: bool,
    n_points: int,
    n_ok: int,
    n_failed: int,
    max_displacement_m: float | None,
    tolerance_m: float,
    epsilon_m: float = EPSILON_M,
) -> dict:
    """Classify one (CRS pair, removed grid) experiment row.

    ``unused`` means the baseline pipeline never referenced the removed grid
    (negative control). ``failed`` means at least one point that succeeded in
    the baseline failed after removal. Finite changes are ``shifted_fallback``
    when the selected PROJ pipeline changed, otherwise ``shifted_same_operation``.
    """
    if n_failed > 0 or n_ok < n_points:
        outcome = "failed"
    elif not grid_dependent:
        unchanged = (
            (max_displacement_m is None or max_displacement_m <= epsilon_m) and not pipeline_changed
        )
        outcome = "unused" if unchanged else "unexpected_change"
    elif (max_displacement_m is None or max_displacement_m <= epsilon_m) and not pipeline_changed:
        outcome = "identical"
    elif pipeline_changed:
        outcome = "shifted_fallback"
    else:
        outcome = "shifted_same_operation"

    if outcome in ("unused", "identical"):
        material = False
    elif outcome == "failed":
        material = True
    else:
        material = max_displacement_m is None or max_displacement_m > tolerance_m
    return {"outcome": outcome, "material": bool(material)}


def explain_removal(
    row: dict,
    *,
    baseline_pipelines: Sequence[str],
    perturbed_pipelines: Sequence[str],
    removed_filename: str,
    tolerance_m: float,
    epsilon_m: float = EPSILON_M,
) -> str:
    """Build a deterministic, human-readable explanation for one removal row."""
    outcome = row["outcome"]
    n_points = row["n_points"]
    n_ok = row["n_ok"]
    n_failed = row["n_failed"]
    max_disp = row["max_displacement_m"]
    mean_disp = row["mean_displacement_m"]
    baseline_desc = "; ".join(describe_pipeline(p) for p in baseline_pipelines) or "unknown"
    perturbed_desc = "; ".join(describe_pipeline(p) for p in perturbed_pipelines) or "unknown"
    unavailable = row.get("unavailable_operations") or []
    if unavailable:
        shown = ", ".join(f"'{name}'" for name in unavailable[:3])
        if len(unavailable) > 3:
            shown += f" and {len(unavailable) - 3} more"
        ops_text = f"operation(s) {shown}"
    else:
        ops_text = "the grid-dependent operation"

    if outcome == "unused":
        return (
            f"Baseline pipeline does not load {removed_filename} (baseline: {baseline_desc}); "
            f"removing it left the selected operation and all {n_ok}/{n_points} finite coordinates unchanged "
            "(negative control)."
        )
    if outcome == "failed":
        return (
            f"Removing {removed_filename} caused {n_failed} of {n_points} points to fail "
            f"(baseline: {baseline_desc}; after removal: {perturbed_desc})."
        )
    if outcome == "identical":
        return (
            f"Removing {removed_filename} left all {n_ok}/{n_points} coordinates unchanged "
            f"(max displacement {float(max_disp or 0.0):.6f} m <= epsilon {epsilon_m:g} m)."
        )
    if outcome == "shifted_fallback":
        return (
            f"Baseline used {baseline_desc}; removing {removed_filename} made {ops_text} unavailable and "
            f"PROJ silently selected {perturbed_desc}; {n_ok}/{n_points} points stayed finite with max displacement "
            f"{float(max_disp or 0.0):.3f} m (mean {float(mean_disp or 0.0):.3f} m) against a {tolerance_m:g} m tolerance."
        )
    if outcome == "shifted_same_operation":
        return (
            f"Removing {removed_filename} kept the pipeline ({perturbed_desc}) but moved finite coordinates "
            f"up to {float(max_disp or 0.0):.3f} m."
        )
    return (
        f"Removing {removed_filename} did not appear in the baseline pipeline ({baseline_desc}) yet changed the "
        f"result to {perturbed_desc} (max displacement {float(max_disp or 0.0):.3f} m); unexpected control change."
    )


def summarize_results(pairs: list[dict], tolerance_m: float, epsilon_m: float = EPSILON_M) -> dict:
    """Aggregate counts and per-grid/per-region statistics over all pair records."""
    outcome_counts = {outcome: 0 for outcome in OUTCOMES}
    rows: list[tuple[dict, dict]] = []
    for pair in pairs:
        for removal in pair.get("removals", []):
            rows.append((pair, removal))
    for _, removal in rows:
        outcome_counts[removal["outcome"]] = outcome_counts.get(removal["outcome"], 0) + 1

    grid_dependent_rows = [r for _, r in rows if r["grid_dependent"]]
    material_rows = [r for _, r in rows if r["material"]]
    control_rows = [r for _, r in rows if not r["grid_dependent"]]
    finite_displacements = [r["max_displacement_m"] for _, r in rows if r.get("max_displacement_m") is not None]
    dependent_displacements = [
        r["max_displacement_m"] for r in grid_dependent_rows if r.get("max_displacement_m") is not None
    ]

    per_grid: dict[str, dict] = {}
    for pair in pairs:
        for removal in pair.get("removals", []):
            entry = per_grid.setdefault(
                removal["grid_id"],
                {
                    "grid_id": removal["grid_id"],
                    "filename": removal["grid_filename"],
                    "rows_tested": 0,
                    "pairs_requiring_grid": 0,
                    "material_pairs": 0,
                    "failed_pairs": 0,
                    "max_displacement_m": 0.0,
                    "required_by": [],
                },
            )
            entry["rows_tested"] += 1
            if removal["grid_dependent"]:
                entry["pairs_requiring_grid"] += 1
                entry["required_by"].append(pair["id"])
                if removal.get("max_displacement_m") is not None:
                    entry["max_displacement_m"] = max(entry["max_displacement_m"], removal["max_displacement_m"])
            if removal["material"]:
                entry["material_pairs"] += 1
            if removal["outcome"] == "failed":
                entry["failed_pairs"] += 1

    per_region: dict[str, dict] = {}
    for pair in pairs:
        entry = per_region.setdefault(
            pair["region_id"],
            {
                "region_id": pair["region_id"],
                "region_name": pair.get("region_name", pair["region_id"]),
                "pairs": 0,
                "points": 0,
                "grid_dependent_pairs": 0,
                "material_pairs": 0,
                "max_displacement_m": 0.0,
            },
        )
        entry["pairs"] += 1
        entry["points"] += pair["baseline"]["n_points"]
        dependent = [r for r in pair.get("removals", []) if r["grid_dependent"]]
        material = [r for r in dependent if r["material"]]
        if dependent:
            entry["grid_dependent_pairs"] += 1
            entry["max_displacement_m"] = max(
                entry["max_displacement_m"],
                max((r.get("max_displacement_m") or 0.0) for r in dependent),
            )
        if material:
            entry["material_pairs"] += 1

    unexplained = [
        {"pair_id": pair["id"], "grid_id": removal["grid_id"], "outcome": removal["outcome"]}
        for pair, removal in rows
        if removal["material"] and not removal.get("explanation")
    ]
    return {
        "n_pairs": len(pairs),
        "n_regions": len(per_region),
        "n_grids_removed": len(per_grid),
        "n_points_per_pair": sorted({pair["baseline"]["n_points"] for pair in pairs}),
        "n_point_samples": sum(pair["baseline"]["n_points"] for pair in pairs),
        "n_rows": len(rows),
        "n_grid_dependent_rows": len(grid_dependent_rows),
        "n_control_rows": len(control_rows),
        "n_material_rows": len(material_rows),
        "n_failed_rows": outcome_counts.get("failed", 0),
        "outcome_counts": outcome_counts,
        "max_displacement_m": max(finite_displacements) if finite_displacements else None,
        "max_grid_dependent_displacement_m": max(dependent_displacements) if dependent_displacements else None,
        "tolerance_m": tolerance_m,
        "epsilon_m": epsilon_m,
        "all_material_differences_explained": len(unexplained) == 0,
        "unexplained_material_rows": unexplained,
        "per_grid": {key: per_grid[key] for key in sorted(per_grid)},
        "per_region": {key: per_region[key] for key in sorted(per_region)},
    }


def rescore_results(results: dict, tolerance_m: float) -> dict:
    """Return a deep copy of results rescored at a new displacement tolerance."""
    rescored = copy.deepcopy(results)
    epsilon_m = float(rescored.get("scoring", {}).get("epsilon_m", EPSILON_M))
    if tolerance_m < 0:
        raise ValueError("tolerance_m must be non-negative")
    rescored.setdefault("scoring", {})["tolerance_m"] = float(tolerance_m)
    rescored["scoring"]["epsilon_m"] = epsilon_m
    for pair in rescored.get("pairs", []):
        baseline_pipelines = pair["baseline"].get("pipelines", [])
        for removal in pair.get("removals", []):
            score = classify_removal(
                grid_dependent=removal["grid_dependent"],
                pipeline_changed=removal["pipeline_changed"],
                n_points=removal["n_points"],
                n_ok=removal["n_ok"],
                n_failed=removal["n_failed"],
                max_displacement_m=removal.get("max_displacement_m"),
                tolerance_m=tolerance_m,
                epsilon_m=epsilon_m,
            )
            removal["outcome"] = score["outcome"]
            removal["material"] = score["material"]
            removal["explanation"] = explain_removal(
                removal,
                baseline_pipelines=baseline_pipelines,
                perturbed_pipelines=removal.get("pipelines", []),
                removed_filename=removal["grid_filename"],
                tolerance_m=tolerance_m,
                epsilon_m=epsilon_m,
            )
    if "pairs" in rescored:
        rescored["summary"] = summarize_results(rescored["pairs"], tolerance_m, epsilon_m)
    return rescored


def gate_violations(results: dict) -> list[dict]:
    """List material rows for tolerance-gated exit-code decisions."""
    tolerance_m = float(results.get("scoring", {}).get("tolerance_m", DEFAULT_TOLERANCE_M))
    violations = []
    for pair in results.get("pairs", []):
        for removal in pair.get("removals", []):
            if not removal.get("material"):
                continue
            violations.append(
                {
                    "pair_id": pair["id"],
                    "region_id": pair["region_id"],
                    "grid_id": removal["grid_id"],
                    "grid_filename": removal["grid_filename"],
                    "outcome": removal["outcome"],
                    "max_displacement_m": removal.get("max_displacement_m"),
                    "tolerance_m": tolerance_m,
                    "n_failed": removal.get("n_failed", 0),
                    "explanation": removal.get("explanation", ""),
                }
            )
    return violations


def gate_exit_code(results: dict) -> int:
    """Return 0 when no removal is material at the stored tolerance, else 1."""
    return 1 if gate_violations(results) else 0
