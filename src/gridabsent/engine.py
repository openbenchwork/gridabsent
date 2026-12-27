"""Experiment orchestration: isolated PROJ_DATA copies, worker runs, displacement scoring."""

from __future__ import annotations

import json
import math
import platform
import subprocess
import sys
from pathlib import Path
from typing import Sequence

import pyproj
from pyproj import Geod, Transformer

from gridabsent import __version__
from gridabsent.classify import (
    DEFAULT_TOLERANCE_M,
    EPSILON_M,
    classify_removal,
    explain_removal,
    grids_in_pipeline,
    percentile,
    pipelines_use_grid,
    summarize_results,
)
from gridabsent.grids import (
    GRID_CATALOG,
    cached_grid_path,
    catalog_metadata,
    download_grid,
    extent_contains,
    find_bundled_data_dir,
    isolated_env,
    prepare_proj_data,
    resolve_grids,
    tiff_grid_extent,
)
from gridabsent.sampling import SamplePoint, generate_points
from gridabsent.scenarios import REGIONS, SCENARIOS, Scenario, region_dicts

DEFAULT_RUNTIME_DIR = Path(".runtime/real-grids")


def resolve_dirs(
    runtime_dir: Path | str | None = None,
    cache_dir: Path | str | None = None,
) -> tuple[Path, Path]:
    runtime = Path(runtime_dir) if runtime_dir else DEFAULT_RUNTIME_DIR
    cache = Path(cache_dir) if cache_dir else runtime / "cache"
    return runtime, cache


def environment_info() -> dict:
    return {
        "pyproj": pyproj.__version__,
        "proj": pyproj.proj_version_str,
        "python": platform.python_version(),
        "platform": f"{platform.system()} {platform.machine()}",
        "proj_network_enabled_in_experiments": False,
        "network_isolation": (
            "each configuration runs in a fresh worker subprocess with PROJ_DATA/PROJ_LIB pointing at an "
            "isolated copy, PROJ_NETWORK=OFF, and pyproj.datadir.set_data_dir(copy) verified before use"
        ),
    }


def download_grids(
    cache_dir: Path | str,
    grid_ids: Sequence[str] | None = None,
    *,
    force: bool = False,
) -> list[dict]:
    """Download and verify pinned grids into ``cache_dir`` (the only network path)."""
    records = []
    for spec in resolve_grids(grid_ids):
        path = download_grid(spec, cache_dir, force=force)
        record = next(item for item in catalog_metadata([spec.id]))
        record["cache_filename"] = path.name
        record["verified"] = True
        record["coverage"] = tiff_grid_extent(path)
        records.append(record)
    return records


def grid_metadata(cache_dir: Path | str, grid_ids: Sequence[str] | None = None) -> list[dict]:
    """Return catalog metadata plus coverage for cached, verified grids (no network)."""
    records = []
    for spec in resolve_grids(grid_ids):
        path = cached_grid_path(spec, cache_dir)
        record = catalog_metadata([spec.id])[0]
        record["cache_filename"] = path.name
        record["verified"] = True
        record["coverage"] = tiff_grid_extent(path)
        records.append(record)
    return records


def plan_points(
    scenarios: Sequence[Scenario] = SCENARIOS,
    *,
    n_interior: int = 4,
    n_boundary: int = 4,
    inset_deg: float = 0.02,
) -> dict[str, list[SamplePoint]]:
    return {
        scenario.id: generate_points(
            scenario.bbox,
            scenario.id,
            n_interior=n_interior,
            n_boundary=n_boundary,
            inset_deg=inset_deg,
        )
        for scenario in scenarios
    }


def _scenario_payload(
    scenarios: Sequence[Scenario],
    plans: dict[str, list[SamplePoint]],
) -> list[dict]:
    return [
        {
            "id": scenario.id,
            "source_crs": scenario.source_crs,
            "target_crs": scenario.target_crs,
            "sample_crs": scenario.sample_crs,
            "points": [point.to_dict() for point in plans[scenario.id]],
        }
        for scenario in scenarios
    ]


def _prepare_configs(
    runtime_dir: Path,
    cache_dir: Path,
    grid_ids: Sequence[str] | None,
    *,
    with_removals: bool = True,
) -> list[dict]:
    specs = resolve_grids(grid_ids)
    ids = [spec.id for spec in specs]
    filenames = [spec.filename for spec in specs]
    base = find_bundled_data_dir()
    projdata_root = runtime_dir / "projdata"
    configs: list[dict] = []
    baseline_dir = prepare_proj_data(base, projdata_root / "baseline", cache_dir, ids)
    configs.append(
        {
            "label": "baseline",
            "removed_grid": None,
            "removed_filename": None,
            "installed_grids": ids,
            "expected_present": list(filenames),
            "expected_absent": [],
            "data_dir": baseline_dir,
        }
    )
    if not with_removals:
        return configs
    for spec in specs:
        others = [other.filename for other in specs if other.id != spec.id]
        label = f"minus_{spec.id}"
        data_dir = prepare_proj_data(
            base,
            projdata_root / label,
            cache_dir,
            ids,
            removed_grid_ids=[spec.id],
        )
        configs.append(
            {
                "label": label,
                "removed_grid": spec.id,
                "removed_filename": spec.filename,
                "installed_grids": ids,
                "expected_present": others,
                "expected_absent": [spec.filename],
                "data_dir": data_dir,
            }
        )
    return configs


def _run_worker(
    runtime_dir: Path,
    config: dict,
    tracked_grids: list[str],
    scenarios_payload: list[dict],
    *,
    timeout: float = 240.0,
) -> dict:
    work_dir = runtime_dir / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    request_path = work_dir / f"request_{config['label']}.json"
    response_path = work_dir / f"response_{config['label']}.json"
    request = {
        "config_label": config["label"],
        "data_dir": str(config["data_dir"].resolve()),
        "expected_present": config["expected_present"],
        "expected_absent": config["expected_absent"],
        "tracked_grids": tracked_grids,
        "scenarios": scenarios_payload,
    }
    request_path.write_text(json.dumps(request, sort_keys=True), encoding="utf-8")
    if response_path.exists():
        response_path.unlink()
    env = isolated_env(config["data_dir"])
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "gridabsent.worker",
            "--request",
            str(request_path.resolve()),
            "--response",
            str(response_path.resolve()),
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"Worker failed for config {config['label']} (exit {proc.returncode}):\n"
            f"stderr tail:\n{proc.stderr[-2000:]}\nstdout tail:\n{proc.stdout[-1000:]}"
        )
    response = json.loads(response_path.read_text(encoding="utf-8"))
    if not response.get("ok") or not response.get("isolation", {}).get("ok"):
        raise RuntimeError(f"Worker isolation probe failed for {config['label']}: {response.get('isolation')}")
    if response.get("environment", {}).get("network_enabled"):
        raise RuntimeError(f"PROJ network unexpectedly enabled in worker {config['label']}")
    return response


def _config_summary(config: dict, probe: dict) -> dict:
    return {
        "removed_grid": config["removed_grid"],
        "removed_filename": config["removed_filename"],
        "installed_grids": list(config["installed_grids"]),
        "expected_present": list(config["expected_present"]),
        "expected_absent": list(config["expected_absent"]),
        "probe": probe,
    }


class _FrameCache:
    """Pure-projection frame: target CRS -> target geodetic CRS, plus geodesic distances."""

    def __init__(self) -> None:
        self._frames: dict[str, tuple[Transformer, Geod]] = {}
        self.geodetic_crss: dict[str, str] = {}

    def get(self, target_crs: str) -> tuple[Transformer, Geod]:
        if target_crs not in self._frames:
            crs = pyproj.CRS(target_crs)
            geodetic = crs.geodetic_crs
            transformer = Transformer.from_crs(crs, geodetic, always_xy=True)
            ellipsoid = crs.ellipsoid
            geod = Geod(a=ellipsoid.semi_major_metre, rf=ellipsoid.inverse_flattening)
            self._frames[target_crs] = (transformer, geod)
            self.geodetic_crss[target_crs] = geodetic.to_string()
        return self._frames[target_crs]

    def to_lonlat(self, target_crs: str, x: float, y: float) -> tuple[float, float]:
        transformer, _ = self.get(target_crs)
        lon, lat = transformer.transform(x, y, errcheck=True)
        self._verify_grid_free(target_crs, transformer)
        return lon, lat

    def displacement(self, target_crs: str, lon1: float, lat1: float, lon2: float, lat2: float) -> float:
        _, geod = self.get(target_crs)
        _, _, distance = geod.inv(lon1, lat1, lon2, lat2)
        return float(distance)

    def _verify_grid_free(self, target_crs: str, transformer: Transformer) -> None:
        try:
            operation = transformer.get_last_used_operation()
            pipeline = operation.definition if operation is not None else None
        except Exception:
            pipeline = None
        if pipeline and "grids=" in pipeline:
            raise RuntimeError(f"Target-CRS inverse projection {target_crs} unexpectedly uses a grid: {pipeline}")


def run_scan(
    *,
    runtime_dir: Path | str | None = None,
    cache_dir: Path | str | None = None,
    grid_ids: Sequence[str] | None = None,
    scenarios: Sequence[Scenario] = SCENARIOS,
    n_interior: int = 4,
    n_boundary: int = 4,
    inset_deg: float = 0.02,
) -> dict:
    """Baseline-only pass: selected operations, grid availability, and diagnostics."""
    runtime, cache = resolve_dirs(runtime_dir, cache_dir)
    runtime.mkdir(parents=True, exist_ok=True)
    specs = resolve_grids(grid_ids)
    metadata = grid_metadata(cache, [spec.id for spec in specs])
    coverage = {item["id"]: item["coverage"] for item in metadata}
    filenames = [spec.filename for spec in specs]
    configs = _prepare_configs(runtime, cache, [spec.id for spec in specs], with_removals=False)
    baseline_config = configs[0]
    plans = plan_points(scenarios, n_interior=n_interior, n_boundary=n_boundary, inset_deg=inset_deg)
    payload = _scenario_payload(scenarios, plans)
    response = _run_worker(runtime, baseline_config, filenames, payload)
    worker_by_id = {item["id"]: item for item in response["scenarios"]}

    pairs = []
    for scenario in scenarios:
        worker_scenario = worker_by_id[scenario.id]
        points = plans[scenario.id]
        extent = coverage[scenario.grid_id]
        grid_filename = GRID_CATALOG[scenario.grid_id].filename
        points_record = []
        for point, result in zip(points, worker_scenario["points"]):
            record = dict(result)
            record["sampling_inside_grid_extent"] = extent_contains(extent, point.lon, point.lat)
            points_record.append(record)
        pipelines = worker_scenario["pipelines"]
        ok_points = [p for p in points_record if p["status"] == "ok"]
        uses_expected = pipelines_use_grid(pipelines, grid_filename)
        all_points_use_expected = bool(ok_points) and all(
            pipelines_use_grid([p["pipeline"]], grid_filename) for p in ok_points
        )
        used_grids = sorted({name for pipeline in pipelines for name in grids_in_pipeline(pipeline)})
        pairs.append(
            {
                **scenario.to_dict(),
                "region_name": REGIONS[scenario.region_id].name,
                "grid_filename": grid_filename,
                "baseline": {
                    "n_points": len(points_record),
                    "n_ok": len(ok_points),
                    "n_failed": len(points_record) - len(ok_points),
                    "pipelines": pipelines,
                    "pipeline": pipelines[0] if len(pipelines) == 1 else None,
                    "warnings": worker_scenario["warnings"],
                    "group": worker_scenario["group"],
                    "sampling_pipeline": worker_scenario["sampling_pipeline"],
                    "sampling_inside_grid_extent": all(p["sampling_inside_grid_extent"] for p in points_record),
                    "grids_used": used_grids,
                    "uses_expected_grid": uses_expected,
                    "all_points_use_expected_grid": all_points_use_expected,
                    "points": points_record,
                },
            }
        )

    summary = {
        "n_pairs": len(pairs),
        "n_regions": len({pair["region_id"] for pair in pairs}),
        "n_points_per_pair": sorted({pair["baseline"]["n_points"] for pair in pairs}),
        "n_point_samples": sum(pair["baseline"]["n_points"] for pair in pairs),
        "n_baseline_ok_points": sum(pair["baseline"]["n_ok"] for pair in pairs),
        "n_pairs_using_expected_grid": sum(1 for pair in pairs if pair["baseline"]["uses_expected_grid"]),
        "n_pairs_all_points_use_expected_grid": sum(
            1 for pair in pairs if pair["baseline"]["all_points_use_expected_grid"]
        ),
        "pairs_using_expected_grid_by_grid": {
            spec.id: sum(
                1 for pair in pairs if pair["grid_id"] == spec.id and pair["baseline"]["uses_expected_grid"]
            )
            for spec in specs
        },
    }
    return {
        "schema_version": 1,
        "kind": "scan",
        "tool": {"name": "gridabsent", "version": __version__},
        "environment": environment_info(),
        "grids": metadata,
        "regions": region_dicts(),
        "scoring": {"tolerance_m": DEFAULT_TOLERANCE_M, "epsilon_m": EPSILON_M},
        "isolation": {"baseline": response["isolation"]},
        "configs": {"baseline": _config_summary(baseline_config, response["isolation"])},
        "pairs": pairs,
        "summary": summary,
    }


def run_sensitivity(
    *,
    runtime_dir: Path | str | None = None,
    cache_dir: Path | str | None = None,
    grid_ids: Sequence[str] | None = None,
    scenarios: Sequence[Scenario] = SCENARIOS,
    n_interior: int = 4,
    n_boundary: int = 4,
    inset_deg: float = 0.02,
    tolerance_m: float = DEFAULT_TOLERANCE_M,
) -> dict:
    """Run baseline plus one-grid-removed configurations and score displacement."""
    if tolerance_m < 0:
        raise ValueError("tolerance_m must be non-negative")
    runtime, cache = resolve_dirs(runtime_dir, cache_dir)
    runtime.mkdir(parents=True, exist_ok=True)
    specs = resolve_grids(grid_ids)
    metadata = grid_metadata(cache, [spec.id for spec in specs])
    coverage = {item["id"]: item["coverage"] for item in metadata}
    filenames = [spec.filename for spec in specs]
    configs = _prepare_configs(runtime, cache, [spec.id for spec in specs])
    plans = plan_points(scenarios, n_interior=n_interior, n_boundary=n_boundary, inset_deg=inset_deg)
    payload = _scenario_payload(scenarios, plans)

    responses: dict[str, dict] = {}
    for config in configs:
        responses[config["label"]] = _run_worker(runtime, config, filenames, payload)
    baseline_response = responses["baseline"]
    versions = {
        label: (resp["environment"]["pyproj"], resp["environment"]["proj"])
        for label, resp in responses.items()
    }
    if len(set(versions.values())) != 1:
        raise RuntimeError(f"Worker versions differ across configurations: {versions}")

    frames = _FrameCache()
    pairs = []
    for scenario in scenarios:
        extent = coverage[scenario.grid_id]
        expected_filename = GRID_CATALOG[scenario.grid_id].filename
        scenario_index = scenarios.index(scenario)
        baseline_worker = baseline_response["scenarios"][scenario_index]
        if baseline_worker["id"] != scenario.id:
            raise RuntimeError("Worker scenario order mismatch")
        frames.get(scenario.target_crs)
        points = plans[scenario.id]

        baseline_points = []
        for point, result in zip(points, baseline_worker["points"]):
            record = dict(result)
            record["sampling_inside_grid_extent"] = extent_contains(extent, point.lon, point.lat)
            record["target_lon"] = None
            record["target_lat"] = None
            record["geodetic_crs"] = frames.geodetic_crss[scenario.target_crs]
            if record["status"] == "ok":
                try:
                    target_lon, target_lat = frames.to_lonlat(
                        scenario.target_crs, record["target_x"], record["target_y"]
                    )
                    record["target_lon"] = target_lon
                    record["target_lat"] = target_lat
                    record["geodetic_crs"] = frames.geodetic_crss[scenario.target_crs]
                except Exception as exc:
                    record["status"] = "error"
                    record["error"] = f"target inverse projection failed: {type(exc).__name__}: {exc}"
                    record["target_x"] = None
                    record["target_y"] = None
            baseline_points.append(record)
        baseline_pipelines = list(baseline_worker["pipelines"])
        baseline_ok = [p for p in baseline_points if p["status"] == "ok"]
        uses_expected = pipelines_use_grid(baseline_pipelines, expected_filename)
        all_use_expected = bool(baseline_ok) and all(
            pipelines_use_grid([p["pipeline"]], expected_filename) for p in baseline_ok
        )
        baseline_record = {
            "n_points": len(baseline_points),
            "n_ok": len(baseline_ok),
            "n_failed": len(baseline_points) - len(baseline_ok),
            "pipelines": baseline_pipelines,
            "pipeline": baseline_pipelines[0] if len(baseline_pipelines) == 1 else None,
            "warnings": baseline_worker["warnings"],
            "group": baseline_worker["group"],
            "sampling_pipeline": baseline_worker["sampling_pipeline"],
            "sampling_inside_grid_extent": all(p["sampling_inside_grid_extent"] for p in baseline_points),
            "grids_used": sorted({name for pipeline in baseline_pipelines for name in grids_in_pipeline(pipeline)}),
            "uses_expected_grid": uses_expected,
            "all_points_use_expected_grid": all_use_expected,
            "points": baseline_points,
        }

        removals = []
        for config in configs[1:]:
            worker_scenario = responses[config["label"]]["scenarios"][scenario_index]
            if worker_scenario["id"] != scenario.id:
                raise RuntimeError("Worker scenario order mismatch")
            removed_filename = config["removed_filename"]
            perturbed_points = []
            displacements: list[float] = []
            n_shifted = n_unchanged = n_failed = n_baseline_error = 0
            for base_point, perturbed in zip(baseline_points, worker_scenario["points"]):
                record = {
                    "index": base_point["index"],
                    "kind": base_point["kind"],
                    "lon": base_point["lon"],
                    "lat": base_point["lat"],
                    "source_x": base_point["source_x"],
                    "source_y": base_point["source_y"],
                    "target_x": perturbed["target_x"],
                    "target_y": perturbed["target_y"],
                    "target_lon": None,
                    "target_lat": None,
                    "displacement_m": None,
                    "status": "failed",
                    "error": None,
                    "pipeline": perturbed.get("pipeline"),
                }
                if base_point.get("edge") is not None:
                    record["edge"] = base_point["edge"]
                if base_point["status"] != "ok":
                    record["status"] = "baseline_error"
                    record["error"] = base_point.get("error")
                    n_baseline_error += 1
                elif perturbed["status"] != "ok":
                    record["status"] = "failed"
                    record["error"] = perturbed.get("error")
                    n_failed += 1
                else:
                    try:
                        plon, plat = frames.to_lonlat(scenario.target_crs, perturbed["target_x"], perturbed["target_y"])
                        distance = frames.displacement(
                            scenario.target_crs,
                            base_point["target_lon"],
                            base_point["target_lat"],
                            plon,
                            plat,
                        )
                    except Exception as exc:
                        record["status"] = "failed"
                        record["error"] = f"metric conversion failed: {type(exc).__name__}: {exc}"
                        n_failed += 1
                    else:
                        if math.isfinite(distance) and math.isfinite(plon) and math.isfinite(plat):
                            record["target_lon"] = plon
                            record["target_lat"] = plat
                            record["displacement_m"] = distance
                            if distance <= EPSILON_M:
                                record["status"] = "unchanged"
                                n_unchanged += 1
                            else:
                                record["status"] = "shifted"
                                n_shifted += 1
                                displacements.append(distance)
                        else:
                            record["status"] = "failed"
                            record["error"] = "non-finite displacement"
                            n_failed += 1
                perturbed_points.append(record)

            pipelines = list(worker_scenario["pipelines"])
            pipeline_changed = sorted(baseline_pipelines) != sorted(pipelines)
            grid_dependent = pipelines_use_grid(baseline_pipelines, removed_filename)
            group = worker_scenario["group"]
            unavailable_operations = sorted(
                {
                    operation["name"]
                    for operation in group.get("unavailable_tracked", [])
                    if any(
                        grid["short_name"] == removed_filename and not grid["available"]
                        for grid in operation.get("grids", [])
                    )
                }
            )
            n_ok = len(displacements) + n_unchanged
            stats_values = displacements if displacements else []
            max_disp = max(stats_values) if stats_values else (0.0 if n_unchanged and n_failed == 0 else None)
            mean_disp = (sum(stats_values) / len(stats_values)) if stats_values else (0.0 if n_unchanged and n_failed == 0 else None)
            row = {
                "grid_id": config["removed_grid"],
                "grid_filename": removed_filename,
                "config": config["label"],
                "grid_dependent": bool(grid_dependent),
                "pipeline_changed": bool(pipeline_changed),
                "n_points": len(perturbed_points),
                "n_ok": n_ok,
                "n_failed": n_failed,
                "n_baseline_error": n_baseline_error,
                "n_shifted": n_shifted,
                "n_unchanged": n_unchanged,
                "max_displacement_m": max_disp,
                "mean_displacement_m": mean_disp,
                "min_displacement_m": min(stats_values) if stats_values else (0.0 if n_unchanged and n_failed == 0 else None),
                "p95_displacement_m": percentile(stats_values, 0.95),
                "pipelines": pipelines,
                "pipeline": pipelines[0] if len(pipelines) == 1 else None,
                "warnings": worker_scenario["warnings"],
                "group": group,
                "unavailable_operations": unavailable_operations,
                "points": perturbed_points,
            }
            score = classify_removal(
                grid_dependent=row["grid_dependent"],
                pipeline_changed=row["pipeline_changed"],
                n_points=row["n_points"],
                n_ok=row["n_ok"],
                n_failed=row["n_failed"],
                max_displacement_m=row["max_displacement_m"],
                tolerance_m=tolerance_m,
                epsilon_m=EPSILON_M,
            )
            row["outcome"] = score["outcome"]
            row["material"] = score["material"]
            row["explanation"] = explain_removal(
                row,
                baseline_pipelines=baseline_pipelines,
                perturbed_pipelines=pipelines,
                removed_filename=removed_filename,
                tolerance_m=tolerance_m,
                epsilon_m=EPSILON_M,
            )
            removals.append(row)

        pairs.append(
            {
                **scenario.to_dict(),
                "region_name": REGIONS[scenario.region_id].name,
                "grid_filename": expected_filename,
                "baseline": baseline_record,
                "removals": removals,
            }
        )

    isolation = {config["label"]: responses[config["label"]]["isolation"] for config in configs}
    config_summaries = {
        config["label"]: _config_summary(config, responses[config["label"]]["isolation"]) for config in configs
    }
    summary = summarize_results(pairs, tolerance_m, EPSILON_M)
    return {
        "schema_version": 1,
        "kind": "sensitivity",
        "tool": {"name": "gridabsent", "version": __version__},
        "environment": environment_info(),
        "grids": metadata,
        "regions": region_dicts(),
        "scoring": {"tolerance_m": float(tolerance_m), "epsilon_m": EPSILON_M},
        "isolation": isolation,
        "configs": config_summaries,
        "pairs": pairs,
        "summary": summary,
    }
