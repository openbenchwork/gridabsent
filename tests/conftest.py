"""Shared fixtures and synthetic results factory for gridabsent tests."""

from __future__ import annotations

import copy
import os
from pathlib import Path

import pytest

from gridabsent import __version__
from gridabsent.classify import EPSILON_M, percentile, rescore_results
from gridabsent.engine import run_scan, run_sensitivity
from gridabsent.grids import catalog_metadata, download_grid, resolve_grids
from gridabsent.scenarios import REGIONS, SCENARIOS, region_dicts

ROOT = Path(__file__).resolve().parents[1]
LIVE_CACHE = Path(os.environ.get("GRIDABSENT_LIVE_CACHE", ROOT / ".runtime" / "real-grids" / "cache"))
LIVE_RUNTIME = Path(os.environ.get("GRIDABSENT_LIVE_RUNTIME", ROOT / ".runtime" / "real-grids" / "pytest"))

COVERAGE = {
    "uk_ostn15": {
        "width": 661,
        "height": 1441,
        "pixel_size_lon": 0.0166666667,
        "pixel_size_lat": 0.0083333333,
        "lon_min": -9.0,
        "lat_min": 48.991667,
        "lon_max": 2.016667,
        "lat_max": 61.0,
        "source": "GeoTIFF tags 256/257/33550/33922",
    },
    "us_nadcon_us": {
        "width": 273,
        "height": 121,
        "pixel_size_lon": 0.25,
        "pixel_size_lat": 0.25,
        "lon_min": -131.0,
        "lat_min": 19.75,
        "lon_max": -62.75,
        "lat_max": 50.0,
        "source": "GeoTIFF tags 256/257/33550/33922",
    },
}

UK_FILENAME = "uk_os_OSTN15_NTv2_OSGBtoETRS.tif"
US_FILENAME = "us_noaa_conus.tif"
UK_PIPELINE = (
    "proj=pipeline step proj=unitconvert xy_in=deg xy_out=rad "
    f"step proj=hgridshift grids={UK_FILENAME} step proj=unitconvert xy_in=rad xy_out=deg"
)
US_PIPELINE = (
    "proj=pipeline step proj=unitconvert xy_in=deg xy_out=rad "
    f"step proj=hgridshift grids={US_FILENAME} step proj=unitconvert xy_in=rad xy_out=deg"
)
UK_FALLBACK = (
    "proj=pipeline step proj=unitconvert xy_in=deg xy_out=rad step proj=push v_3 step proj=cart ellps=airy "
    "step proj=helmert x=446.448 y=-125.157 z=542.06 rx=0.15 ry=0.247 rz=0.842 s=-20.489 convention=position_vector "
    "step inv proj=cart ellps=GRS80 step proj=pop v_3 step proj=unitconvert xy_in=rad xy_out=deg"
)
US_FALLBACK = (
    "proj=pipeline step proj=unitconvert xy_in=deg xy_out=rad step proj=push v_3 step proj=cart ellps=clrk66 "
    "step proj=helmert x=-8 y=159 z=175 step inv proj=cart ellps=GRS80 step proj=pop v_3 "
    "step proj=unitconvert xy_in=rad xy_out=deg"
)


def _baseline_points(lon0: float, lat0: float, geodetic_crs: str, pipeline: str) -> list[dict]:
    points = []
    for index, (kind, edge, lon, lat, tx, ty) in enumerate(
        [
            ("interior", None, lon0, lat0, lon0 - 0.0014, lat0 + 0.0004),
            ("near_boundary", "west", lon0 + 0.15, lat0 + 0.2, lon0 + 0.1486, lat0 + 0.2002),
        ]
    ):
        record = {
            "index": index,
            "kind": kind,
            "lon": lon,
            "lat": lat,
            "source_x": lon,
            "source_y": lat,
            "status": "ok",
            "target_x": tx,
            "target_y": ty,
            "error": None,
            "pipeline": pipeline,
            "sampling_inside_grid_extent": True,
            "target_lon": tx,
            "target_lat": ty,
            "geodetic_crs": geodetic_crs,
        }
        if edge is not None:
            record["edge"] = edge
        points.append(record)
    return points


def _removal_row(
    *,
    grid_id: str,
    grid_filename: str,
    baseline_points: list[dict],
    baseline_pipeline: str,
    dependent: bool,
    displacement_m: float,
    failed: bool,
    fallback_pipeline: str | None,
    unavailable_operations: list[str],
) -> dict:
    points = []
    if dependent and failed:
        for base in baseline_points:
            record = {
                "index": base["index"],
                "kind": base["kind"],
                "lon": base["lon"],
                "lat": base["lat"],
                "source_x": base["source_x"],
                "source_y": base["source_y"],
                "target_x": None,
                "target_y": None,
                "target_lon": None,
                "target_lat": None,
                "displacement_m": None,
                "status": "failed",
                "error": "ProjError: transform failed",
                "pipeline": None,
            }
            if "edge" in base:
                record["edge"] = base["edge"]
            points.append(record)
        pipelines: list[str] = []
        pipeline_changed = True
        n_ok = 0
        n_failed = len(baseline_points)
        n_shifted = 0
        n_unchanged = 0
        max_disp = mean_disp = min_disp = p95 = None
    elif dependent:
        displaced_values = [displacement_m, displacement_m * 0.5]
        for base, moved in zip(baseline_points, displaced_values):
            status = "unchanged" if displacement_m <= EPSILON_M else "shifted"
            record = {
                "index": base["index"],
                "kind": base["kind"],
                "lon": base["lon"],
                "lat": base["lat"],
                "source_x": base["source_x"],
                "source_y": base["source_y"],
                "target_x": base["target_x"] + 0.001,
                "target_y": base["target_y"] + 0.001,
                "target_lon": base["target_lon"] + 0.001,
                "target_lat": base["target_lat"] + 0.001,
                "displacement_m": moved,
                "status": status,
                "error": None,
                "pipeline": fallback_pipeline,
            }
            if "edge" in base:
                record["edge"] = base["edge"]
            points.append(record)
        pipelines = [fallback_pipeline] if fallback_pipeline else []
        pipeline_changed = bool(fallback_pipeline) and fallback_pipeline != baseline_pipeline
        n_ok = len(baseline_points)
        n_failed = 0
        values = [moved for moved in displaced_values if moved > EPSILON_M]
        n_shifted = len(values)
        n_unchanged = n_ok - n_shifted
        max_disp = max(displaced_values)
        mean_disp = sum(displaced_values) / len(displaced_values)
        min_disp = min(displaced_values)
        p95 = percentile(displaced_values, 0.95)
    else:
        for base in baseline_points:
            record = {
                "index": base["index"],
                "kind": base["kind"],
                "lon": base["lon"],
                "lat": base["lat"],
                "source_x": base["source_x"],
                "source_y": base["source_y"],
                "target_x": base["target_x"],
                "target_y": base["target_y"],
                "target_lon": base["target_lon"],
                "target_lat": base["target_lat"],
                "displacement_m": 0.0,
                "status": "unchanged",
                "error": None,
                "pipeline": baseline_pipeline,
            }
            if "edge" in base:
                record["edge"] = base["edge"]
            points.append(record)
        pipelines = [baseline_pipeline]
        pipeline_changed = False
        n_ok = len(baseline_points)
        n_failed = 0
        n_shifted = 0
        n_unchanged = n_ok
        max_disp = mean_disp = min_disp = p95 = 0.0
    group = {
        "best_available": not (dependent and not failed),
        "n_transformers": 1,
        "n_unavailable_operations": len(unavailable_operations),
        "warnings": [],
        "unavailable_tracked": [],
        "error": None,
    }
    return {
        "grid_id": grid_id,
        "grid_filename": grid_filename,
        "config": f"minus_{grid_id}",
        "grid_dependent": dependent,
        "pipeline_changed": pipeline_changed,
        "n_points": len(baseline_points),
        "n_ok": n_ok,
        "n_failed": n_failed,
        "n_baseline_error": 0,
        "n_shifted": n_shifted,
        "n_unchanged": n_unchanged,
        "max_displacement_m": max_disp,
        "mean_displacement_m": mean_disp,
        "min_displacement_m": min_disp,
        "p95_displacement_m": p95,
        "pipelines": pipelines,
        "pipeline": pipelines[0] if len(pipelines) == 1 else None,
        "warnings": [],
        "group": group,
        "unavailable_operations": unavailable_operations if dependent else [],
        "points": points,
        "outcome": "",
        "material": False,
        "explanation": "",
    }


def make_synthetic_results(
    *,
    tolerance_m: float = 1.0,
    displacement_m: float = 2.5,
    failed: bool = False,
) -> dict:
    """Build a small two-pair sensitivity result and score it with real classify code."""
    gb = next(s for s in SCENARIOS if s.id == "gb-osgb36-to-etrs89")
    us = next(s for s in SCENARIOS if s.id == "us-nad27-to-nad83")
    gb_points = _baseline_points(-2.0, 52.0, "EPSG:4258", UK_PIPELINE)
    us_points = _baseline_points(-120.0, 37.0, "EPSG:4269", US_PIPELINE)

    def make_pair(scenario, points, baseline_pipeline, own_grid, own_filename, fallback, unavailable, disp):
        other_grid = "us_nadcon_us" if own_grid == "uk_ostn15" else "uk_ostn15"
        other_filename = US_FILENAME if own_filename == UK_FILENAME else UK_FILENAME
        own_row = _removal_row(
            grid_id=own_grid,
            grid_filename=own_filename,
            baseline_points=points,
            baseline_pipeline=baseline_pipeline,
            dependent=True,
            displacement_m=disp,
            failed=failed,
            fallback_pipeline=fallback,
            unavailable_operations=unavailable,
        )
        other_row = _removal_row(
            grid_id=other_grid,
            grid_filename=other_filename,
            baseline_points=points,
            baseline_pipeline=baseline_pipeline,
            dependent=False,
            displacement_m=0.0,
            failed=False,
            fallback_pipeline=baseline_pipeline,
            unavailable_operations=[],
        )
        # Keep the catalog order (uk_ostn15, then us_nadcon_us) as run_sensitivity does.
        removals = [own_row, other_row] if own_grid == "uk_ostn15" else [other_row, own_row]
        return {
            **scenario.to_dict(),
            "region_name": REGIONS[scenario.region_id].name,
            "grid_filename": own_filename,
            "baseline": {
                "n_points": len(points),
                "n_ok": len(points),
                "n_failed": 0,
                "pipelines": [baseline_pipeline],
                "pipeline": baseline_pipeline,
                "warnings": [],
                "group": {
                    "best_available": True,
                    "n_transformers": 1,
                    "n_unavailable_operations": 0,
                    "warnings": [],
                    "unavailable_tracked": [],
                    "error": None,
                },
                "sampling_pipeline": "identity",
                "sampling_inside_grid_extent": True,
                "grids_used": [own_filename],
                "uses_expected_grid": True,
                "all_points_use_expected_grid": True,
                "points": points,
            },
            "removals": removals,
        }

    pairs = [
        make_pair(
            gb,
            gb_points,
            UK_PIPELINE,
            "uk_ostn15",
            UK_FILENAME,
            UK_FALLBACK,
            ["OSGB36 to ETRS89 (2)"],
            displacement_m,
        ),
        make_pair(
            us,
            us_points,
            US_PIPELINE,
            "us_nadcon_us",
            US_FILENAME,
            US_FALLBACK,
            ["NAD27 to NAD83 (1)"],
            displacement_m * 0.8,
        ),
    ]
    grids = []
    for spec in resolve_grids():
        record = catalog_metadata([spec.id])[0]
        record["coverage"] = copy.deepcopy(COVERAGE[spec.id])
        grids.append(record)
    results = {
        "schema_version": 1,
        "kind": "sensitivity",
        "tool": {"name": "gridabsent", "version": __version__},
        "environment": {
            "pyproj": "3.8.0",
            "proj": "9.8.1",
            "python": "3.13.0",
            "platform": "Linux x86_64",
            "proj_network_enabled_in_experiments": False,
        },
        "grids": grids,
        "regions": region_dicts(),
        "scoring": {"tolerance_m": tolerance_m, "epsilon_m": EPSILON_M},
        "isolation": {
            "baseline": {
                "data_dir_label": "baseline",
                "pyproj_data_dir_matches": True,
                "proj_data_env_matches": True,
                "proj_lib_env_matches": True,
                "network_enabled": False,
                "expected_present": [UK_FILENAME, US_FILENAME],
                "present": [UK_FILENAME, US_FILENAME],
                "expected_absent": [],
                "absent": [],
                "ok": True,
            }
        },
        "configs": {},
        "pairs": pairs,
    }
    return rescore_results(results, tolerance_m)


@pytest.fixture
def synthetic_factory():
    return make_synthetic_results


@pytest.fixture
def synthetic_results():
    return make_synthetic_results()


@pytest.fixture(scope="session")
def live_cache_dir() -> Path:
    LIVE_CACHE.mkdir(parents=True, exist_ok=True)
    for spec in resolve_grids():
        download_grid(spec, LIVE_CACHE)
    return LIVE_CACHE


@pytest.fixture(scope="session")
def live_scan(live_cache_dir: Path) -> dict:
    return run_scan(runtime_dir=LIVE_RUNTIME / "scan", cache_dir=live_cache_dir)


@pytest.fixture(scope="session")
def live_results(live_cache_dir: Path) -> dict:
    return run_sensitivity(
        runtime_dir=LIVE_RUNTIME / "run1",
        cache_dir=live_cache_dir,
        tolerance_m=1.0,
    )
