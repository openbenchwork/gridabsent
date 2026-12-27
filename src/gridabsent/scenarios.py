"""Four geographic regions and 26 grid-dependent CRS pairs.

All sampling bounding boxes are expressed as ``(lon_min, lat_min, lon_max, lat_max)``
in the geographic degrees of ``sample_crs`` (lon east, lat north, always_xy).
For projected source CRSs, ``sample_crs`` is the geographic CRS of the same
datum so that sample points can be projected into the source CRS without any
datum-shift grid (verified at runtime by the worker).
"""

from __future__ import annotations

from dataclasses import dataclass

BBox = tuple[float, float, float, float]


@dataclass(frozen=True)
class Region:
    id: str
    name: str
    grid_id: str
    bbox: BBox
    description: str


@dataclass(frozen=True)
class Scenario:
    id: str
    region_id: str
    grid_id: str
    source_crs: str
    target_crs: str
    sample_crs: str
    bbox: BBox
    description: str

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "region_id": self.region_id,
            "grid_id": self.grid_id,
            "source_crs": self.source_crs,
            "target_crs": self.target_crs,
            "sample_crs": self.sample_crs,
            "bbox": list(self.bbox),
            "description": self.description,
        }


REGIONS: dict[str, Region] = {
    "great-britain": Region(
        id="great-britain",
        name="Great Britain",
        grid_id="uk_ostn15",
        bbox=(-7.2, 49.95, 1.4, 58.4),
        description="England, Scotland and Wales; OSGB36/ETRS89 and British National Grid.",
    ),
    "us-west": Region(
        id="us-west",
        name="US West",
        grid_id="us_nadcon_us",
        bbox=(-124.0, 32.5, -114.0, 48.5),
        description="California, Nevada, Arizona, Utah and the Pacific Northwest.",
    ),
    "us-central": Region(
        id="us-central",
        name="US Central",
        grid_id="us_nadcon_us",
        bbox=(-114.0, 29.0, -90.0, 48.0),
        description="Rocky Mountains to the Mississippi and the western Gulf Coast.",
    ),
    "us-east": Region(
        id="us-east",
        name="US East",
        grid_id="us_nadcon_us",
        bbox=(-89.5, 25.0, -67.5, 47.0),
        description="Eastern seaboard, Great Lakes and Florida.",
    ),
}


def _scenario(
    id: str,
    region_id: str,
    source_crs: str,
    target_crs: str,
    sample_crs: str,
    description: str,
    bbox: BBox | None = None,
) -> Scenario:
    region = REGIONS[region_id]
    return Scenario(
        id=id,
        region_id=region_id,
        grid_id=region.grid_id,
        source_crs=source_crs,
        target_crs=target_crs,
        sample_crs=sample_crs,
        bbox=region.bbox if bbox is None else bbox,
        description=description,
    )


SCENARIOS: tuple[Scenario, ...] = (
    # Great Britain -- uk_os_OSTN15_NTv2_OSGBtoETRS.tif (7 pairs)
    _scenario(
        "gb-osgb36-to-etrs89",
        "great-britain",
        "EPSG:4277",
        "EPSG:4258",
        "EPSG:4277",
        "OSGB36 geographic to ETRS89 geographic (direct OSTN15 shift).",
    ),
    _scenario(
        "gb-osgb36-to-wgs84",
        "great-britain",
        "EPSG:4277",
        "EPSG:4326",
        "EPSG:4277",
        "OSGB36 geographic to WGS 84 geographic.",
    ),
    _scenario(
        "gb-bng-to-wgs84",
        "great-britain",
        "EPSG:27700",
        "EPSG:4326",
        "EPSG:4277",
        "OSGB36 / British National Grid to WGS 84 geographic.",
    ),
    _scenario(
        "gb-bng-to-etrs89-utm30",
        "great-britain",
        "EPSG:27700",
        "EPSG:25830",
        "EPSG:4277",
        "OSGB36 / British National Grid to ETRS89 / UTM zone 30N.",
        bbox=(-5.8, 50.0, -0.15, 58.4),
    ),
    _scenario(
        "gb-bng-to-webmercator",
        "great-britain",
        "EPSG:27700",
        "EPSG:3857",
        "EPSG:4277",
        "OSGB36 / British National Grid to WGS 84 / Pseudo-Mercator.",
    ),
    _scenario(
        "gb-wgs84-to-bng",
        "great-britain",
        "EPSG:4326",
        "EPSG:27700",
        "EPSG:4326",
        "WGS 84 geographic to OSGB36 / British National Grid (inverse direction).",
    ),
    _scenario(
        "gb-etrs89-to-osgb36",
        "great-britain",
        "EPSG:4258",
        "EPSG:4277",
        "EPSG:4258",
        "ETRS89 geographic to OSGB36 geographic (inverse OSTN15 shift).",
    ),
    # US West -- us_noaa_conus.tif (6 pairs)
    _scenario(
        "us-nad27-to-nad83",
        "us-west",
        "EPSG:4267",
        "EPSG:4269",
        "EPSG:4267",
        "NAD27 geographic to NAD83 geographic.",
    ),
    _scenario(
        "us-nad27-to-wgs84",
        "us-west",
        "EPSG:4267",
        "EPSG:4326",
        "EPSG:4267",
        "NAD27 geographic to WGS 84 geographic.",
    ),
    _scenario(
        "us-nad27-utm10-to-wgs84",
        "us-west",
        "EPSG:26710",
        "EPSG:4326",
        "EPSG:4267",
        "NAD27 / UTM zone 10N to WGS 84 geographic.",
        bbox=(-124.0, 32.5, -120.15, 48.5),
    ),
    _scenario(
        "us-nad27-utm11-to-nad83-utm11",
        "us-west",
        "EPSG:26711",
        "EPSG:26911",
        "EPSG:4267",
        "NAD27 / UTM zone 11N to NAD83 / UTM zone 11N.",
        bbox=(-119.85, 32.5, -114.1, 48.5),
    ),
    _scenario(
        "us-nad27-ca3-to-nad83-ca3",
        "us-west",
        "EPSG:26743",
        "EPSG:2227",
        "EPSG:4267",
        "NAD27 / California zone III to NAD83 / California zone 3 (US survey feet).",
        bbox=(-122.9, 36.8, -118.0, 38.65),
    ),
    _scenario(
        "us-wgs84-to-nad27",
        "us-west",
        "EPSG:4326",
        "EPSG:4267",
        "EPSG:4326",
        "WGS 84 geographic to NAD27 geographic (inverse direction).",
    ),
    # US Central -- us_noaa_conus.tif (7 pairs)
    _scenario(
        "us-nad27-to-nad83-2011",
        "us-central",
        "EPSG:4267",
        "EPSG:6318",
        "EPSG:4267",
        "NAD27 geographic to NAD83(2011) geographic.",
        bbox=(-104.5, 29.0, -91.0, 48.0),
    ),
    _scenario(
        "us-nad27-utm12-to-nad83-utm12",
        "us-central",
        "EPSG:26712",
        "EPSG:26912",
        "EPSG:4267",
        "NAD27 / UTM zone 12N to NAD83 / UTM zone 12N.",
        bbox=(-113.85, 32.0, -108.15, 44.0),
    ),
    _scenario(
        "us-nad27-utm13-to-nad83-utm13",
        "us-central",
        "EPSG:26713",
        "EPSG:26913",
        "EPSG:4267",
        "NAD27 / UTM zone 13N to NAD83 / UTM zone 13N.",
        bbox=(-107.85, 29.0, -102.15, 48.0),
    ),
    _scenario(
        "us-nad27-utm14-to-wgs84",
        "us-central",
        "EPSG:26714",
        "EPSG:4326",
        "EPSG:4267",
        "NAD27 / UTM zone 14N to WGS 84 geographic.",
        bbox=(-101.85, 29.0, -96.15, 48.0),
    ),
    _scenario(
        "us-nad27-tx-central-to-nad83-tx-central",
        "us-central",
        "EPSG:32039",
        "EPSG:32139",
        "EPSG:4267",
        "NAD27 / Texas Central to NAD83 / Texas Central.",
        bbox=(-100.5, 29.85, -95.0, 32.2),
    ),
    _scenario(
        "us-nad27-co-north-to-nad83-co-north",
        "us-central",
        "EPSG:26753",
        "EPSG:26953",
        "EPSG:4267",
        "NAD27 / Colorado North to NAD83 / Colorado North.",
        bbox=(-108.5, 39.65, -102.15, 40.95),
    ),
    _scenario(
        "us-nad83-utm15-to-nad27",
        "us-central",
        "EPSG:26915",
        "EPSG:4267",
        "EPSG:4269",
        "NAD83 / UTM zone 15N to NAD27 geographic (inverse direction).",
        bbox=(-95.85, 29.0, -90.15, 44.0),
    ),
    # US East -- us_noaa_conus.tif (6 pairs)
    _scenario(
        "us-nad27-utm16-to-nad83-utm16",
        "us-east",
        "EPSG:26716",
        "EPSG:26916",
        "EPSG:4267",
        "NAD27 / UTM zone 16N to NAD83 / UTM zone 16N.",
        bbox=(-89.4, 30.0, -84.1, 46.0),
    ),
    _scenario(
        "us-nad27-utm17-to-wgs84",
        "us-east",
        "EPSG:26717",
        "EPSG:4326",
        "EPSG:4267",
        "NAD27 / UTM zone 17N to WGS 84 geographic.",
        bbox=(-83.85, 30.0, -78.15, 44.0),
    ),
    _scenario(
        "us-nad27-ny-li-to-nad83-ny-li",
        "us-east",
        "EPSG:32018",
        "EPSG:2263",
        "EPSG:4267",
        "NAD27 / New York Long Island to NAD83 / New York Long Island (US survey feet).",
        bbox=(-74.1, 40.6, -72.0, 41.25),
    ),
    _scenario(
        "us-nad27-fl-east-to-nad83-fl-east",
        "us-east",
        "EPSG:26758",
        "EPSG:26958",
        "EPSG:4267",
        "NAD27 / Florida East to NAD83 / Florida East.",
        bbox=(-82.2, 25.1, -80.1, 30.6),
    ),
    _scenario(
        "us-nad27-il-east-to-nad83-il-east",
        "us-east",
        "EPSG:26771",
        "EPSG:26971",
        "EPSG:4267",
        "NAD27 / Illinois East to NAD83 / Illinois East.",
        bbox=(-89.1, 37.2, -87.1, 42.4),
    ),
    _scenario(
        "us-nad27-utm19-to-nad83-utm19",
        "us-east",
        "EPSG:26719",
        "EPSG:26919",
        "EPSG:4267",
        "NAD27 / UTM zone 19N to NAD83 / UTM zone 19N (approaches the eastern grid envelope).",
        bbox=(-71.85, 40.0, -67.6, 46.5),
    ),
)


def validate_catalog(
    scenarios: tuple[Scenario, ...] = SCENARIOS,
    regions: dict[str, Region] = REGIONS,
) -> None:
    """Validate static catalogue invariants without touching PROJ."""
    if len(regions) < 4:
        raise ValueError("catalogue must define at least four regions")
    ids = [scenario.id for scenario in scenarios]
    if len(ids) != len(set(ids)):
        raise ValueError("scenario ids must be unique")
    for scenario in scenarios:
        if scenario.region_id not in regions:
            raise ValueError(f"{scenario.id}: unknown region {scenario.region_id}")
        region = regions[scenario.region_id]
        if scenario.grid_id != region.grid_id:
            raise ValueError(f"{scenario.id}: grid_id {scenario.grid_id} does not match region {region.grid_id}")
        lon0, lat0, lon1, lat1 = scenario.bbox
        if not (lon0 < lon1 and lat0 < lat1):
            raise ValueError(f"{scenario.id}: invalid bbox {scenario.bbox}")
        rlon0, rlat0, rlon1, rlat1 = region.bbox
        if not (rlon0 <= lon0 and rlat0 <= lat0 and lon1 <= rlon1 and lat1 <= rlat1):
            raise ValueError(f"{scenario.id}: bbox {scenario.bbox} is outside region {region.id} bbox {region.bbox}")


def scenario_dicts(scenarios: tuple[Scenario, ...] = SCENARIOS) -> list[dict]:
    return [scenario.to_dict() for scenario in scenarios]


def region_dicts(regions: dict[str, Region] = REGIONS) -> list[dict]:
    return [
        {
            "id": region.id,
            "name": region.name,
            "grid_id": region.grid_id,
            "bbox": list(region.bbox),
            "description": region.description,
        }
        for region in regions.values()
    ]


validate_catalog()
