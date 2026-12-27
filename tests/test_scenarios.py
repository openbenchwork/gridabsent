"""Offline tests for the scenario catalogue and grid-free sampling frames."""

from __future__ import annotations

import pytest
from pyproj import CRS, Transformer

from gridabsent.grids import GRID_CATALOG
from gridabsent.sampling import generate_points
from gridabsent.scenarios import REGIONS, SCENARIOS, region_dicts, scenario_dicts, validate_catalog

STATIC_COVERAGE = {
    "uk_ostn15": (-9.0, 48.991667, 2.016667, 61.0),
    "us_nadcon_us": (-131.0, 19.75, -62.75, 50.0),
}


def test_catalog_validates_and_has_at_least_20_pairs_across_four_regions():
    validate_catalog()
    assert len(SCENARIOS) >= 20
    assert len(REGIONS) == 4
    assert {scenario.region_id for scenario in SCENARIOS} == set(REGIONS)


def test_each_region_has_at_least_four_pairs():
    counts = {region_id: 0 for region_id in REGIONS}
    for scenario in SCENARIOS:
        counts[scenario.region_id] += 1
    assert counts == {"great-britain": 7, "us-west": 6, "us-central": 7, "us-east": 6}


def test_unique_ids_and_known_grids():
    ids = [scenario.id for scenario in SCENARIOS]
    assert len(ids) == len(set(ids))
    assert {scenario.grid_id for scenario in SCENARIOS} == set(GRID_CATALOG)
    for region in REGIONS.values():
        assert region.grid_id in GRID_CATALOG


def test_every_scenario_bbox_inside_region_and_grid_coverage():
    for scenario in SCENARIOS:
        lon0, lat0, lon1, lat1 = scenario.bbox
        rlon0, rlat0, rlon1, rlat1 = REGIONS[scenario.region_id].bbox
        assert rlon0 <= lon0 < lon1 <= rlon1
        assert rlat0 <= lat0 < lat1 <= rlat1
        glon0, glat0, glon1, glat1 = STATIC_COVERAGE[scenario.grid_id]
        assert glon0 <= lon0 < lon1 <= glon1
        assert glat0 <= lat0 < lat1 <= glat1


def test_scenario_sample_crs_matches_source_datum():
    for scenario in SCENARIOS:
        source = CRS(scenario.source_crs)
        sample = CRS(scenario.sample_crs)
        target = CRS(scenario.target_crs)
        assert target.geodetic_crs is not None
        if source.is_projected:
            assert source.geodetic_crs.to_epsg() == sample.to_epsg(), scenario.id
        else:
            assert source.to_epsg() == sample.to_epsg(), scenario.id


def test_sampling_projection_is_grid_free_for_projected_sources():
    for scenario in SCENARIOS:
        if scenario.sample_crs == scenario.source_crs:
            continue
        point = generate_points(scenario.bbox, scenario.id, n_interior=1, n_boundary=0)[0]
        transformer = Transformer.from_crs(scenario.sample_crs, scenario.source_crs, always_xy=True)
        x, y = transformer.transform(point.lon, point.lat, errcheck=True)
        assert x == x and y == y
        operation = transformer.get_last_used_operation()
        pipeline = operation.definition if operation is not None else "identity"
        assert "grids=" not in pipeline, (scenario.id, pipeline)
    projected_count = sum(1 for scenario in SCENARIOS if scenario.sample_crs != scenario.source_crs)
    assert projected_count >= 15


def test_pairs_are_distinct_and_cover_both_directions():
    pairs = [(scenario.source_crs, scenario.target_crs) for scenario in SCENARIOS]
    assert len(pairs) == len(set(pairs))
    assert ("EPSG:4277", "EPSG:4258") in pairs
    assert ("EPSG:4258", "EPSG:4277") in pairs
    assert ("EPSG:4267", "EPSG:4269") in pairs
    assert ("EPSG:4326", "EPSG:4267") in pairs


def test_static_catalog_helpers():
    assert len(scenario_dicts()) == len(SCENARIOS)
    regions = region_dicts()
    assert [region["id"] for region in regions] == list(REGIONS)
    assert all(len(region["bbox"]) == 4 for region in regions)


def test_validate_catalog_detects_bad_scenario():
    from dataclasses import replace

    bad_region = replace(SCENARIOS[0], region_id="nowhere")
    with pytest.raises(ValueError):
        validate_catalog((bad_region,), REGIONS)
    bad_bbox = replace(SCENARIOS[0], bbox=(-20.0, 49.95, 1.4, 58.4))
    with pytest.raises(ValueError):
        validate_catalog((bad_bbox,), REGIONS)
    duplicate = replace(SCENARIOS[1], id=SCENARIOS[0].id)
    with pytest.raises(ValueError):
        validate_catalog((SCENARIOS[0], duplicate), REGIONS)
