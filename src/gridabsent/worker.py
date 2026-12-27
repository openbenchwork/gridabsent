"""Subprocess worker: run pyproj transformations inside one isolated PROJ_DATA."""

from __future__ import annotations

import argparse
import json
import math
import sys
import warnings
from pathlib import Path

import pyproj
from pyproj import Transformer
from pyproj.transformer import TransformerGroup

from gridabsent.grids import activate_data_dir, isolation_report


def _warning_list(caught: list[warnings.WarningMessage]) -> list[str]:
    seen: list[str] = []
    for item in caught:
        text = f"{item.category.__name__}: {item.message}"
        if text not in seen:
            seen.append(text)
    return seen


def _last_pipeline(transformer: Transformer) -> str | None:
    try:
        operation = transformer.get_last_used_operation()
    except Exception:  # pyproj raises ProjError when no operation was recorded
        return None
    if operation is None:
        return None
    return operation.definition or operation.description or None


def _group_diagnostics(source_crs: str, target_crs: str, tracked_grids: list[str]) -> dict:
    tracked = set(tracked_grids)
    try:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            group = TransformerGroup(source_crs, target_crs, always_xy=True)
    except Exception as exc:  # pragma: no cover - defensive for unusual CRS pairs
        return {
            "best_available": None,
            "n_transformers": 0,
            "n_unavailable_operations": 0,
            "warnings": [],
            "unavailable_tracked": [],
            "error": f"{type(exc).__name__}: {exc}",
        }
    unavailable_tracked = []
    for operation in group.unavailable_operations:
        grids = []
        if operation.grids:
            grids = [
                {"short_name": grid.short_name, "available": bool(grid.available)}
                for grid in operation.grids
            ]
        if any(grid["short_name"] in tracked for grid in grids):
            unavailable_tracked.append(
                {
                    "name": operation.name,
                    "accuracy": operation.accuracy,
                    "method_name": operation.method_name,
                    "grids": grids,
                    "area_of_use": operation.area_of_use.name if operation.area_of_use else None,
                }
            )
    return {
        "best_available": bool(group.best_available),
        "n_transformers": len(group.transformers),
        "n_unavailable_operations": len(group.unavailable_operations),
        "warnings": _warning_list(caught),
        "unavailable_tracked": unavailable_tracked,
        "error": None,
    }


def _run_scenario(scenario: dict, tracked_grids: list[str]) -> dict:
    source_crs = scenario["source_crs"]
    target_crs = scenario["target_crs"]
    sample_crs = scenario["sample_crs"]
    raw_points = scenario["points"]

    # 1. Project sampling-CRS lon/lat into the source CRS without any grid
    #    (same datum for projected sources; identity for geographic sources).
    sample_warnings: list[warnings.WarningMessage] = []
    if sample_crs == source_crs:
        sampling_pipeline = "identity"
        projected = [(pt["lon"], pt["lat"], None) for pt in raw_points]
    else:
        sampling_pipeline = None
        projected = []
        try:
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                sample_transformer = Transformer.from_crs(sample_crs, source_crs, always_xy=True)
                for pt in raw_points:
                    try:
                        sx, sy = sample_transformer.transform(pt["lon"], pt["lat"], errcheck=True)
                    except Exception as exc:
                        projected.append((None, None, f"{type(exc).__name__}: {exc}"))
                        continue
                    projected.append((sx, sy, None))
                sample_warnings = caught
            sampling_pipeline = _last_pipeline(sample_transformer)
        except Exception as exc:
            for _ in raw_points:
                projected.append((None, None, f"sampling transform failed: {exc}"))
            sample_warnings = []
        if sampling_pipeline and "grids=" in sampling_pipeline and sampling_pipeline != "identity":
            raise RuntimeError(
                f"{scenario['id']}: sampling projection {sample_crs}->{source_crs} unexpectedly uses a grid: "
                f"{sampling_pipeline}"
            )

    # 2. Default pyproj transformation (what an application would call).
    transform_warnings: list[warnings.WarningMessage] = []
    points_out: list[dict] = []
    try:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            transformer = Transformer.from_crs(source_crs, target_crs, always_xy=True)
            for raw, (sx, sy, sample_error) in zip(raw_points, projected):
                record = {
                    "index": raw["index"],
                    "kind": raw["kind"],
                    "lon": raw["lon"],
                    "lat": raw["lat"],
                    "source_x": sx,
                    "source_y": sy,
                    "status": "error",
                    "target_x": None,
                    "target_y": None,
                    "error": sample_error,
                    "pipeline": None,
                }
                if raw.get("edge") is not None:
                    record["edge"] = raw["edge"]
                if sample_error is None:
                    try:
                        tx, ty = transformer.transform(sx, sy, errcheck=True)
                        pipeline = _last_pipeline(transformer)
                        record["pipeline"] = pipeline
                        if math.isfinite(tx) and math.isfinite(ty):
                            record["status"] = "ok"
                            record["target_x"] = tx
                            record["target_y"] = ty
                        else:
                            record["error"] = "non-finite result"
                    except Exception as exc:
                        record["error"] = f"{type(exc).__name__}: {exc}"
                points_out.append(record)
            transform_warnings = caught
    except Exception as exc:
        for raw, (sx, sy, sample_error) in zip(raw_points, projected):
            record = {
                "index": raw["index"],
                "kind": raw["kind"],
                "lon": raw["lon"],
                "lat": raw["lat"],
                "source_x": sx,
                "source_y": sy,
                "status": "error",
                "target_x": None,
                "target_y": None,
                "error": f"transformer creation failed: {type(exc).__name__}: {exc}",
                "pipeline": None,
            }
            if raw.get("edge") is not None:
                record["edge"] = raw["edge"]
            points_out.append(record)
        transform_warnings = []

    pipelines: list[str] = []
    for point in points_out:
        pipeline = point["pipeline"]
        if pipeline is not None and pipeline not in pipelines:
            pipelines.append(pipeline)

    # 3. Diagnostic TransformerGroup (reports unavailable operations / best_available).
    group = _group_diagnostics(source_crs, target_crs, tracked_grids)

    return {
        "id": scenario["id"],
        "source_crs": source_crs,
        "target_crs": target_crs,
        "sample_crs": sample_crs,
        "sampling_pipeline": sampling_pipeline,
        "pipelines": pipelines,
        "warnings": _warning_list(transform_warnings) + _warning_list(sample_warnings),
        "group": group,
        "points": points_out,
    }


def execute_request(request: dict) -> dict:
    """Execute a worker request in the current process and return the response."""
    data_dir = Path(request["data_dir"])
    activate_data_dir(data_dir)
    isolation = isolation_report(
        data_dir,
        expected_present=request.get("expected_present", []),
        expected_absent=request.get("expected_absent", []),
    )
    if not isolation["ok"]:
        raise RuntimeError(f"Isolation probe failed for {data_dir}: {json.dumps(isolation, sort_keys=True)}")
    tracked = list(request.get("tracked_grids", []))
    scenarios = [_run_scenario(scenario, tracked) for scenario in request["scenarios"]]
    return {
        "ok": True,
        "config_label": request.get("config_label"),
        "isolation": isolation,
        "environment": {
            "pyproj": pyproj.__version__,
            "proj": pyproj.proj_version_str,
            "network_enabled": bool(pyproj.network.is_network_enabled()),
        },
        "scenarios": scenarios,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="gridabsent isolated PROJ worker")
    parser.add_argument("--request", required=True, help="Path to request JSON")
    parser.add_argument("--response", required=True, help="Path to write response JSON")
    args = parser.parse_args(argv)
    request = json.loads(Path(args.request).read_text(encoding="utf-8"))
    response = execute_request(request)
    Path(args.response).write_text(json.dumps(response, indent=2, sort_keys=True), encoding="utf-8")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
