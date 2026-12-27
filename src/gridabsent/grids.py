"""Pinned PROJ grid catalogue, integrity checks, download cache, and PROJ_DATA isolation."""

from __future__ import annotations

import hashlib
import os
import shutil
import struct
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping, Sequence

import pyproj
import pyproj.datadir
import pyproj.network


class GridIntegrityError(RuntimeError):
    """Raised when a cached or downloaded grid does not match its pinned digest/size."""


@dataclass(frozen=True)
class GridSpec:
    """A single pinned PROJ transformation grid from the official PROJ CDN."""

    id: str
    filename: str
    url: str
    sha256: str
    size_bytes: int
    transformation: str
    licence: str
    attribution: str
    epsg_operations: tuple[str, ...]


# Pinned from https://cdn.proj.org/ on 2026-12-27. Both files are small
# (3.0 MB and 0.17 MB), so the complete official grids are used.
GRID_CATALOG: dict[str, GridSpec] = {
    "uk_ostn15": GridSpec(
        id="uk_ostn15",
        filename="uk_os_OSTN15_NTv2_OSGBtoETRS.tif",
        url="https://cdn.proj.org/uk_os_OSTN15_NTv2_OSGBtoETRS.tif",
        sha256="5d6ed64d2119952c4c559fa1fccbc594b6520fc3ec3ef2fc10be13202c4384fa",
        size_bytes=3035814,
        transformation="OSGB36 (EPSG:4277) <-> ETRS89 (EPSG:4258) horizontal grid shift (OSTN15)",
        licence=(
            "PROJ-data uk_os_README.txt lists the 2-Clause BSD License for this converted grid; "
            "Ordnance Survey OSTN15 data is published under the Open Government Licence v3.0 "
            "(see https://cdn.proj.org/uk_os_README.txt)."
        ),
        attribution="Contains OS data (c) Crown copyright and database right 2016.",
        epsg_operations=(
            "EPSG:7709 OSGB36 to ETRS89 (2)",
            "EPSG:7710 OSGB36 to WGS 84 (9)",
        ),
    ),
    "us_nadcon_us": GridSpec(
        id="us_nadcon_us",
        filename="us_noaa_conus.tif",
        url="https://cdn.proj.org/us_noaa_conus.tif",
        sha256="44611d823c48e5347500ee6afe40ff33d2b88cf817bf59f705ed4a4c3bd687d7",
        size_bytes=173029,
        transformation="NAD27 (EPSG:4267) -> NAD83 (EPSG:4269) conterminous US grid shift (legacy NADCON)",
        licence=(
            "Public Domain. PROJ-data us_noaa_README.txt lists Public Domain for NOAA NADCON grids "
            "(see https://cdn.proj.org/us_noaa_README.txt)."
        ),
        attribution="Source: US NOAA National Geodetic Survey (NADCON .los/.las converted to GeoTIFF).",
        epsg_operations=(
            "EPSG:1241 NAD27 to NAD83 (1)",
            "EPSG:15851 NAD27 to WGS 84 (79)",
        ),
    ),
}


def catalog_metadata(grid_ids: Sequence[str] | None = None) -> list[dict]:
    """Return JSON-serialisable metadata for the selected grids (catalog order)."""
    return [_grid_spec_dict(spec) for spec in resolve_grids(grid_ids)]


def _grid_spec_dict(spec: GridSpec) -> dict:
    return {
        "id": spec.id,
        "filename": spec.filename,
        "url": spec.url,
        "sha256": spec.sha256,
        "size_bytes": spec.size_bytes,
        "transformation": spec.transformation,
        "licence": spec.licence,
        "attribution": spec.attribution,
        "epsg_operations": list(spec.epsg_operations),
    }


def resolve_grids(grid_ids: Sequence[str] | None = None) -> list[GridSpec]:
    """Resolve grid ids (or None for all) to GridSpec objects in catalog order."""
    if grid_ids is None:
        return list(GRID_CATALOG.values())
    wanted = list(dict.fromkeys(grid_ids))
    unknown = [gid for gid in wanted if gid not in GRID_CATALOG]
    if unknown:
        raise KeyError(f"Unknown grid id(s): {', '.join(unknown)}. Known: {', '.join(GRID_CATALOG)}")
    if not wanted:
        raise ValueError("At least one grid id is required")
    return [GRID_CATALOG[gid] for gid in GRID_CATALOG if gid in wanted]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_grid_file(path: Path, spec: GridSpec) -> Path:
    """Verify size and SHA-256 of a grid file or raise GridIntegrityError."""
    path = Path(path)
    if not path.is_file():
        raise GridIntegrityError(f"Missing grid file for {spec.id}: {path}")
    size = path.stat().st_size
    if size != spec.size_bytes:
        raise GridIntegrityError(f"{path.name}: size {size} != pinned {spec.size_bytes}")
    digest = sha256_file(path)
    if digest != spec.sha256:
        raise GridIntegrityError(f"{path.name}: sha256 {digest} != pinned {spec.sha256}")
    return path


def download_grid(
    spec: GridSpec,
    cache_dir: Path | str,
    *,
    timeout: float = 60.0,
    force: bool = False,
) -> Path:
    """Ensure a pinned grid is present in the cache and verified.

    No network access happens when a valid cached file already exists. Downloads
    go to a temporary ``.part`` file and are only moved into place after the
    pinned size and SHA-256 match.
    """
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    dest = cache_dir / spec.filename
    if dest.exists() and not force:
        return verify_grid_file(dest, spec)
    tmp = cache_dir / f"{spec.filename}.part"
    if tmp.exists():
        tmp.unlink()
    try:
        with urllib.request.urlopen(spec.url, timeout=timeout) as response, open(tmp, "wb") as handle:  # noqa: S310
            shutil.copyfileobj(response, handle)
        verify_grid_file(tmp, spec)
        tmp.replace(dest)
    finally:
        if tmp.exists():
            tmp.unlink()
    return verify_grid_file(dest, spec)


def cached_grid_path(spec: GridSpec, cache_dir: Path | str) -> Path:
    """Return the verified cached path for a grid; never downloads."""
    return verify_grid_file(Path(cache_dir) / spec.filename, spec)


def tiff_grid_extent(path: Path | str) -> dict:
    """Read the nominal lon/lat envelope of a PROJ GeoTIFF grid from TIFF tags.

    PROJ grids are stored as classic TIFF with ModelPixelScaleTag (33550) and
    ModelTiepointTag (33922). The envelope is the rectangle covered by the
    raster; nodata/valid sub-areas inside the raster are not modelled here.
    """
    data = Path(path).read_bytes()
    if len(data) < 8:
        raise ValueError(f"{path}: too short to be a TIFF")
    byte_order = {b"II": "<", b"MM": ">"}.get(data[:2])
    if byte_order is None:
        raise ValueError(f"{path}: not a TIFF (bad byte order marker)")
    magic = struct.unpack(byte_order + "H", data[2:4])[0]
    if magic != 42:
        raise ValueError(f"{path}: unsupported TIFF magic {magic} (expected classic TIFF 42)")
    ifd_offset = struct.unpack(byte_order + "I", data[4:8])[0]
    count = struct.unpack(byte_order + "H", data[ifd_offset : ifd_offset + 2])[0]
    type_info = {
        1: ("B", 1),
        2: ("s", 1),
        3: ("H", 2),
        4: ("I", 4),
        5: ("II", 8),
        11: ("f", 4),
        12: ("d", 8),
    }
    wanted = {256, 257, 33550, 33922}
    tags: dict[int, object] = {}
    for index in range(count):
        entry = ifd_offset + 2 + index * 12
        tag, typ, n_values = struct.unpack(byte_order + "HHI", data[entry : entry + 8])
        if tag not in wanted:
            continue
        fmt, size = type_info.get(typ, ("B", 1))
        total = size * n_values
        value_offset = entry + 8
        if total > 4:
            value_offset = struct.unpack(byte_order + "I", data[entry + 8 : entry + 12])[0]
        values = struct.unpack(byte_order + fmt * n_values, data[value_offset : value_offset + total])
        tags[tag] = values if n_values > 1 else values[0]
    missing = sorted(wanted - set(tags))
    if missing:
        raise ValueError(f"{path}: missing required TIFF tags {missing}")
    width = int(tags[256])
    height = int(tags[257])
    scale = tags[33550]
    tiepoint = tags[33922]
    if not isinstance(scale, tuple) or not isinstance(tiepoint, tuple):
        raise ValueError(f"{path}: invalid pixel scale or tiepoint tag")
    sx, sy = float(scale[0]), float(scale[1])
    if sx <= 0 or sy <= 0:
        raise ValueError(f"{path}: non-positive pixel scale ({sx}, {sy})")
    lon_origin, lat_origin = float(tiepoint[3]), float(tiepoint[4])
    lon_min = lon_origin
    lon_max = lon_origin + width * sx
    lat_max = lat_origin
    lat_min = lat_origin - height * sy
    return {
        "width": width,
        "height": height,
        "pixel_size_lon": round(sx, 10),
        "pixel_size_lat": round(sy, 10),
        "lon_min": round(lon_min, 6),
        "lat_min": round(lat_min, 6),
        "lon_max": round(lon_max, 6),
        "lat_max": round(lat_max, 6),
        "source": "GeoTIFF tags 256/257/33550/33922",
    }


def extent_contains(extent: Mapping[str, float], lon: float, lat: float) -> bool:
    """Return True when lon/lat lies inside the rectangular grid envelope."""
    return (
        float(extent["lon_min"]) <= lon <= float(extent["lon_max"])
        and float(extent["lat_min"]) <= lat <= float(extent["lat_max"])
    )


def find_bundled_data_dir() -> Path:
    """Locate the PROJ data directory shipped inside the pyproj wheel."""
    candidate = Path(pyproj.__file__).resolve().parent / "proj_dir" / "share" / "proj"
    if (candidate / "proj.db").is_file():
        return candidate
    data_dir = Path(pyproj.datadir.get_data_dir())
    if (data_dir / "proj.db").is_file():
        return data_dir
    raise FileNotFoundError("Could not locate a pyproj-bundled PROJ data directory with proj.db")


def isolated_env(data_dir: Path | str, base: Mapping[str, str] | None = None) -> dict[str, str]:
    """Build a child-process environment with PROJ pointed only at ``data_dir``.

    Both ``PROJ_DATA`` (PROJ >= 9.1) and ``PROJ_LIB`` (older PROJ) are set.
    ``PROJ_NETWORK=OFF`` forbids PROJ from fetching missing grids from the CDN.
    """
    env = dict(os.environ if base is None else base)
    resolved = str(Path(data_dir).resolve())
    env["PROJ_DATA"] = resolved
    env["PROJ_LIB"] = resolved
    env["PROJ_NETWORK"] = "OFF"
    for key in ("PROJ_DEBUG", "PROJ_NETWORK_ENDPOINT"):
        env.pop(key, None)
    return env


def resolve_user_data_dir() -> Path | None:
    """Return a user PROJ data dir from the environment, if one is configured."""
    raw = os.environ.get("PROJ_DATA") or os.environ.get("PROJ_LIB")
    if not raw:
        return None
    return Path(raw.split(os.pathsep)[0])


def prepare_proj_data(
    base_data_dir: Path | str,
    dest_dir: Path | str,
    cache_dir: Path | str,
    grid_ids: Sequence[str],
    *,
    removed_grid_ids: Sequence[str] = (),
) -> Path:
    """Create an isolated PROJ_DATA copy with selected grids installed and others removed.

    The base directory (pyproj's bundled PROJ data) is copied fresh, every grid
    in ``grid_ids`` is installed from the verified cache, and then every grid in
    ``removed_grid_ids`` is deleted from the copy. The base directory and cache
    are never modified.
    """
    base = Path(base_data_dir)
    dest = Path(dest_dir)
    if not (base / "proj.db").is_file():
        raise FileNotFoundError(f"Base PROJ data directory has no proj.db: {base}")
    specs = resolve_grids(grid_ids)
    removed = resolve_grids(removed_grid_ids) if removed_grid_ids else []
    if removed and not {spec.id for spec in removed}.issubset({spec.id for spec in specs}):
        raise ValueError("removed_grid_ids must be a subset of grid_ids")
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    for item in sorted(base.iterdir()):
        if item.is_file():
            shutil.copy2(item, dest / item.name)
        elif item.is_dir():
            shutil.copytree(item, dest / item.name)
    for spec in specs:
        verify_grid_file(Path(cache_dir) / spec.filename, spec)
        shutil.copy2(Path(cache_dir) / spec.filename, dest / spec.filename)
    for spec in removed:
        target = dest / spec.filename
        if target.exists():
            target.unlink()
    return dest


def activate_data_dir(data_dir: Path | str) -> None:
    """Point this process's PROJ context at ``data_dir``.

    pyproj prefers its wheel-bundled ``proj_dir`` over the ``PROJ_DATA``
    environment variable when that directory exists, so isolated experiments
    must call ``pyproj.datadir.set_data_dir`` explicitly in addition to setting
    the environment variables for PROJ and child processes.
    """
    pyproj.datadir.set_data_dir(str(Path(data_dir).resolve()))


def isolation_report(
    data_dir: Path | str,
    expected_present: Iterable[str],
    expected_absent: Iterable[str],
    env: Mapping[str, str] | None = None,
) -> dict:
    """Check that pyproj/PROJ sees exactly the isolated data directory we built."""
    expected = Path(data_dir).resolve()
    environ = os.environ if env is None else env
    actual = Path(pyproj.datadir.get_data_dir()).resolve()
    present = sorted(name for name in expected_present if (expected / name).is_file())
    absent = sorted(name for name in expected_absent if not (expected / name).exists())
    proj_data_env = environ.get("PROJ_DATA")
    proj_lib_env = environ.get("PROJ_LIB")
    network_enabled = bool(pyproj.network.is_network_enabled())
    report = {
        "data_dir_label": expected.name,
        "pyproj_data_dir_matches": actual == expected,
        "proj_data_env_matches": bool(proj_data_env) and Path(proj_data_env).resolve() == expected,
        "proj_lib_env_matches": bool(proj_lib_env) and Path(proj_lib_env).resolve() == expected,
        "network_enabled": network_enabled,
        "expected_present": sorted(expected_present),
        "present": present,
        "expected_absent": sorted(expected_absent),
        "absent": absent,
        "ok": (
            actual == expected
            and bool(proj_data_env)
            and Path(proj_data_env).resolve() == expected
            and bool(proj_lib_env)
            and Path(proj_lib_env).resolve() == expected
            and not network_enabled
            and len(present) == len(set(expected_present))
            and len(absent) == len(set(expected_absent))
        ),
    }
    return report
