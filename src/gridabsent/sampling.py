"""Deterministic sample-point generation inside bounding boxes, including near-boundary points."""

from __future__ import annotations

import hashlib
import math
import random
from dataclasses import dataclass

BBox = tuple[float, float, float, float]


@dataclass(frozen=True)
class SamplePoint:
    index: int
    lon: float
    lat: float
    kind: str  # "interior" or "near_boundary"
    edge: str | None = None  # west/east/south/north for near-boundary points

    def to_dict(self) -> dict:
        record = {"index": self.index, "lon": self.lon, "lat": self.lat, "kind": self.kind}
        if self.edge is not None:
            record["edge"] = self.edge
        return record


def _seed_int(seed_key: str) -> int:
    return int.from_bytes(hashlib.sha256(seed_key.encode("utf-8")).digest()[:8], "big")


def _validate_bbox(bbox: BBox) -> tuple[float, float, float, float]:
    if len(bbox) != 4:
        raise ValueError("bbox must be (lon_min, lat_min, lon_max, lat_max)")
    lon0, lat0, lon1, lat1 = (float(value) for value in bbox)
    if not (math.isfinite(lon0) and math.isfinite(lat0) and math.isfinite(lon1) and math.isfinite(lat1)):
        raise ValueError("bbox values must be finite")
    if lon0 >= lon1 or lat0 >= lat1:
        raise ValueError(f"invalid bbox with non-positive span: {bbox}")
    if lon0 < -180.0 or lon1 > 180.0 or lat0 < -90.0 or lat1 > 90.0:
        raise ValueError(f"bbox outside lon/lat range: {bbox}")
    return lon0, lat0, lon1, lat1


def generate_points(
    bbox: BBox,
    seed_key: str,
    *,
    n_interior: int = 4,
    n_boundary: int = 4,
    inset_deg: float = 0.02,
) -> list[SamplePoint]:
    """Generate deterministic interior and near-boundary points inside ``bbox``.

    Interior points use a jittered grid (one uniform draw per cell, inset from
    cell edges) seeded with SHA-256 of ``seed_key``. Near-boundary points sit
    ``inset_deg`` (default 0.02 deg, roughly 1.5-2.2 km) inside one of the four
    bbox edges and are spread over the west, east, south and north edges in turn.
    """
    lon0, lat0, lon1, lat1 = _validate_bbox(bbox)
    if n_interior < 0 or n_boundary < 0:
        raise ValueError("n_interior and n_boundary must be non-negative")
    if n_interior == 0 and n_boundary == 0:
        raise ValueError("at least one sample point is required")
    if inset_deg <= 0:
        raise ValueError("inset_deg must be positive")
    width, height = lon1 - lon0, lat1 - lat0
    if width <= 2 * inset_deg or height <= 2 * inset_deg:
        raise ValueError(f"bbox {bbox} is too small for inset {inset_deg} deg")

    rng = random.Random(_seed_int(seed_key))
    points: list[SamplePoint] = []

    if n_interior:
        cols = max(1, math.ceil(math.sqrt(n_interior)))
        rows = math.ceil(n_interior / cols)
        cell_w, cell_h = width / cols, height / rows
        margin = 0.12
        for i in range(n_interior):
            row, col = divmod(i, cols)
            lon = lon0 + (col + margin + (1 - 2 * margin) * rng.random()) * cell_w
            lat = lat0 + (row + margin + (1 - 2 * margin) * rng.random()) * cell_h
            points.append(SamplePoint(len(points), round(lon, 6), round(lat, 6), "interior"))

    edges = ("west", "east", "south", "north")
    for j in range(n_boundary):
        edge = edges[j % 4]
        if edge == "west":
            lon = lon0 + inset_deg
            lat = lat0 + inset_deg + rng.random() * (height - 2 * inset_deg)
        elif edge == "east":
            lon = lon1 - inset_deg
            lat = lat0 + inset_deg + rng.random() * (height - 2 * inset_deg)
        elif edge == "south":
            lat = lat0 + inset_deg
            lon = lon0 + inset_deg + rng.random() * (width - 2 * inset_deg)
        else:
            lat = lat1 - inset_deg
            lon = lon0 + inset_deg + rng.random() * (width - 2 * inset_deg)
        points.append(SamplePoint(len(points), round(lon, 6), round(lat, 6), "near_boundary", edge=edge))

    return points


def bbox_contains(bbox: BBox, lon: float, lat: float) -> bool:
    lon0, lat0, lon1, lat1 = bbox
    return lon0 <= lon <= lon1 and lat0 <= lat <= lat1


def distance_to_bbox_edge_deg(bbox: BBox, lon: float, lat: float) -> float:
    """Minimum absolute distance in degrees from a point inside bbox to an edge."""
    lon0, lat0, lon1, lat1 = bbox
    return min(lon - lon0, lon1 - lon, lat - lat0, lat1 - lat)
