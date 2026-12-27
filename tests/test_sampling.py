"""Offline tests for deterministic bounding-box sampling."""

from __future__ import annotations

import pytest

from gridabsent.sampling import (
    bbox_contains,
    distance_to_bbox_edge_deg,
    generate_points,
)

BBOX = (-7.2, 49.95, 1.4, 58.4)


def test_same_seed_is_deterministic():
    first = generate_points(BBOX, "pair-a")
    second = generate_points(BBOX, "pair-a")
    assert first == second


def test_different_seed_changes_points():
    first = generate_points(BBOX, "pair-a")
    second = generate_points(BBOX, "pair-b")
    assert [p for p in first] != [p for p in second]


def test_default_counts_kinds_and_indices():
    points = generate_points(BBOX, "pair-a")
    assert len(points) == 8
    assert [p.index for p in points] == list(range(8))
    assert [p.kind for p in points] == ["interior"] * 4 + ["near_boundary"] * 4
    assert all(p.edge is None for p in points[:4])
    assert [p.edge for p in points[4:]] == ["west", "east", "south", "north"]


def test_all_points_inside_bbox_and_boundary_points_near_edges():
    points = generate_points(BBOX, "pair-a", n_interior=4, n_boundary=4, inset_deg=0.02)
    for point in points:
        assert bbox_contains(BBOX, point.lon, point.lat), point
        distance = distance_to_bbox_edge_deg(BBOX, point.lon, point.lat)
        if point.kind == "near_boundary":
            assert distance == pytest.approx(0.02, abs=2e-6), point
        else:
            assert distance > 0.02, point


def test_boundary_points_sit_on_expected_edges():
    west, east, south, north = generate_points(BBOX, "seed")[4:]
    assert west.lon == pytest.approx(BBOX[0] + 0.02, abs=2e-6)
    assert east.lon == pytest.approx(BBOX[2] - 0.02, abs=2e-6)
    assert south.lat == pytest.approx(BBOX[1] + 0.02, abs=2e-6)
    assert north.lat == pytest.approx(BBOX[3] - 0.02, abs=2e-6)


def test_custom_point_counts():
    only_boundary = generate_points(BBOX, "seed", n_interior=0, n_boundary=3)
    assert len(only_boundary) == 3
    assert [p.kind for p in only_boundary] == ["near_boundary"] * 3
    assert [p.edge for p in only_boundary] == ["west", "east", "south"]
    many_interior = generate_points(BBOX, "seed", n_interior=5, n_boundary=1)
    assert len(many_interior) == 6
    assert sum(1 for p in many_interior if p.kind == "interior") == 5
    assert many_interior[-1].kind == "near_boundary"


def test_larger_inset_moves_boundary_points_inward():
    points = generate_points(BBOX, "seed", n_interior=0, n_boundary=4, inset_deg=0.5)
    for point in points:
        assert distance_to_bbox_edge_deg(BBOX, point.lon, point.lat) == pytest.approx(0.5, abs=2e-6)


def test_to_dict_includes_edge_only_when_present():
    points = generate_points(BBOX, "seed")
    assert "edge" not in points[0].to_dict()
    assert points[4].to_dict()["edge"] == "west"
    assert points[0].to_dict()["kind"] == "interior"


@pytest.mark.parametrize(
    "bbox",
    [
        (1.0, 0.0, 0.0, 1.0),  # lon inverted
        (0.0, 2.0, 1.0, 1.0),  # lat inverted
        (-181.0, 0.0, 0.0, 1.0),  # lon out of range
        (0.0, -91.0, 1.0, 0.0),  # lat out of range
        (0.0, 0.0, float("nan"), 1.0),  # non-finite
        (0.0, 0.0, 1.0, 1.0, 2.0),  # wrong arity
    ],
)
def test_invalid_bbox_raises(bbox):
    with pytest.raises(ValueError):
        generate_points(bbox, "seed")


def test_zero_points_and_tiny_bbox_raise():
    with pytest.raises(ValueError):
        generate_points(BBOX, "seed", n_interior=0, n_boundary=0)
    with pytest.raises(ValueError):
        generate_points(BBOX, "seed", n_interior=-1, n_boundary=1)
    with pytest.raises(ValueError):
        generate_points((0.0, 0.0, 0.01, 0.01), "seed", inset_deg=0.02)
    with pytest.raises(ValueError):
        generate_points(BBOX, "seed", inset_deg=0.0)


def test_bbox_helpers():
    assert bbox_contains(BBOX, -7.2, 49.95)
    assert not bbox_contains(BBOX, -7.3, 49.95)
    assert distance_to_bbox_edge_deg((0.0, 0.0, 10.0, 10.0), 5.0, 9.0) == pytest.approx(1.0)
    assert distance_to_bbox_edge_deg((0.0, 0.0, 10.0, 10.0), 0.5, 5.0) == pytest.approx(0.5)
