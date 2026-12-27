"""Offline tests for grid catalogue, integrity, TIFF extents and PROJ_DATA isolation helpers."""

from __future__ import annotations

import hashlib
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from gridabsent import grids as grids_module
from gridabsent.grids import (
    GRID_CATALOG,
    GridIntegrityError,
    GridSpec,
    activate_data_dir,
    cached_grid_path,
    catalog_metadata,
    download_grid,
    extent_contains,
    find_bundled_data_dir,
    isolated_env,
    isolation_report,
    prepare_proj_data,
    resolve_grids,
    resolve_user_data_dir,
    sha256_file,
    tiff_grid_extent,
    verify_grid_file,
)


def make_tiff(
    *,
    width: int = 10,
    height: int = 5,
    scale: tuple[float, float, float] = (0.5, 0.25, 0.0),
    tiepoint: tuple[float, ...] = (0.0, 0.0, 0.0, -10.0, 60.0, 0.0),
    byte_order: str = "<",
    magic: int = 42,
    omit: tuple[int, ...] = (),
) -> bytes:
    """Build a minimal classic TIFF with the four tags PROJ grids use."""
    marker = b"II" if byte_order == "<" else b"MM"
    entries: list[tuple[int, int, int, bytes]] = []
    if 256 not in omit:
        entries.append((256, 3, 1, struct.pack(byte_order + "H", width) + b"\x00\x00"))
    if 257 not in omit:
        entries.append((257, 3, 1, struct.pack(byte_order + "H", height) + b"\x00\x00"))
    extra = b""
    extra_offsets: dict[int, int] = {}
    ifd_start = 8
    n_entries = len(entries) + (0 if 33550 in omit else 1) + (0 if 33922 in omit else 1)
    extra_start = ifd_start + 2 + 12 * n_entries + 4
    inline_entries: list[tuple[int, int, int, bytes]] = []
    for tag, typ, count, raw in entries:
        inline_entries.append((tag, typ, count, raw))
    for tag, typ, values in ((33550, 12, scale), (33922, 12, tiepoint)):
        if tag in omit:
            continue
        raw = struct.pack(byte_order + "d" * len(values), *values)
        extra_offsets[tag] = extra_start + len(extra)
        extra += raw
        inline_entries.append((tag, typ, len(values), struct.pack(byte_order + "I", extra_offsets[tag])))
    inline_entries.sort(key=lambda item: item[0])
    out = bytearray(marker + struct.pack(byte_order + "HI", magic, ifd_start))
    out += struct.pack(byte_order + "H", n_entries)
    for tag, typ, count, value_field in inline_entries:
        out += struct.pack(byte_order + "HHI", tag, typ, count) + value_field
    out += struct.pack(byte_order + "I", 0)
    assert len(out) == extra_start
    out += extra
    return bytes(out)


def test_catalog_metadata_is_pinned_and_licensed():
    metadata = catalog_metadata()
    assert [item["id"] for item in metadata] == ["uk_ostn15", "us_nadcon_us"]
    for item in metadata:
        assert item["url"].startswith("https://cdn.proj.org/")
        assert item["url"].endswith(item["filename"])
        assert len(item["sha256"]) == 64
        int(item["sha256"], 16)
        assert item["size_bytes"] > 0
        assert item["licence"]
        assert item["attribution"]
        assert item["epsg_operations"]
    uk, us = metadata
    assert uk["filename"] == "uk_os_OSTN15_NTv2_OSGBtoETRS.tif"
    assert uk["size_bytes"] == 3035814
    assert "OSGB36" in uk["transformation"] and "ETRS89" in uk["transformation"]
    assert "2-Clause BSD" in uk["licence"] and "Open Government Licence" in uk["licence"]
    assert us["filename"] == "us_noaa_conus.tif"
    assert us["size_bytes"] == 173029
    assert "NAD27" in us["transformation"] and "NAD83" in us["transformation"]
    assert "Public Domain" in us["licence"]


def test_resolve_grids_orders_and_rejects_bad_ids():
    assert [spec.id for spec in resolve_grids()] == ["uk_ostn15", "us_nadcon_us"]
    assert [spec.id for spec in resolve_grids(["us_nadcon_us"])] == ["us_nadcon_us"]
    assert [spec.id for spec in resolve_grids(["us_nadcon_us", "uk_ostn15", "uk_ostn15"])] == ["uk_ostn15", "us_nadcon_us"]
    with pytest.raises(KeyError):
        resolve_grids(["nope"])
    with pytest.raises(ValueError):
        resolve_grids([])


def test_verify_grid_file_reports_missing_size_and_digest(tmp_path):
    spec = GRID_CATALOG["us_nadcon_us"]
    with pytest.raises(GridIntegrityError, match="Missing grid file"):
        verify_grid_file(tmp_path / spec.filename, spec)
    small = tmp_path / spec.filename
    small.write_bytes(b"tiny")
    with pytest.raises(GridIntegrityError, match="size"):
        verify_grid_file(small, spec)
    small.write_bytes(b"\x00" * spec.size_bytes)
    with pytest.raises(GridIntegrityError, match="sha256"):
        verify_grid_file(small, spec)


def test_sha256_file_and_cached_grid_path(tmp_path):
    payload = b"gridabsent"
    path = tmp_path / "x.bin"
    path.write_bytes(payload)
    assert sha256_file(path) == hashlib.sha256(payload).hexdigest()
    spec = GridSpec(
        id="x",
        filename="x.bin",
        url="https://example.invalid/x.bin",
        sha256=hashlib.sha256(payload).hexdigest(),
        size_bytes=len(payload),
        transformation="test",
        licence="test",
        attribution="test",
        epsg_operations=(),
    )
    assert cached_grid_path(spec, tmp_path) == path


def test_download_grid_uses_verified_cache_without_network(tmp_path, monkeypatch):
    payload = b"cached-grid-bytes"
    spec = GridSpec(
        id="tiny",
        filename="tiny.tif",
        url="https://example.invalid/tiny.tif",
        sha256=hashlib.sha256(payload).hexdigest(),
        size_bytes=len(payload),
        transformation="test",
        licence="test",
        attribution="test",
        epsg_operations=(),
    )
    (tmp_path / spec.filename).write_bytes(payload)

    def boom(*args, **kwargs):
        raise AssertionError("network must not be used for a valid cached grid")

    monkeypatch.setattr("urllib.request.urlopen", boom)
    assert download_grid(spec, tmp_path) == tmp_path / spec.filename


def test_download_grid_fetches_verifies_and_cleans_part_file(tmp_path, monkeypatch):
    payload = b"downloaded-grid-bytes"
    spec = GridSpec(
        id="tiny",
        filename="tiny.tif",
        url="https://example.invalid/tiny.tif",
        sha256=hashlib.sha256(payload).hexdigest(),
        size_bytes=len(payload),
        transformation="test",
        licence="test",
        attribution="test",
        epsg_operations=(),
    )

    class FakeResponse:
        def __init__(self, data: bytes):
            self._data = data
            self._pos = 0

        def read(self, size: int = -1) -> bytes:
            if size is None or size < 0:
                chunk = self._data[self._pos :]
                self._pos = len(self._data)
                return chunk
            chunk = self._data[self._pos : self._pos + size]
            self._pos += len(chunk)
            return chunk

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    calls = []

    def fake_urlopen(url, timeout=60):
        calls.append((url, timeout))
        return FakeResponse(payload)

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    result = download_grid(spec, tmp_path, timeout=5.0)
    assert result == tmp_path / spec.filename
    assert result.read_bytes() == payload
    assert calls == [(spec.url, 5.0)]
    assert not (tmp_path / f"{spec.filename}.part").exists()


def test_download_grid_rejects_bad_payload_and_keeps_no_partial(tmp_path, monkeypatch):
    spec = GridSpec(
        id="tiny",
        filename="tiny.tif",
        url="https://example.invalid/tiny.tif",
        sha256="0" * 64,
        size_bytes=4,
        transformation="test",
        licence="test",
        attribution="test",
        epsg_operations=(),
    )

    class FakeResponse:
        def __init__(self):
            self._sent = False

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self, size=-1):
            if self._sent:
                return b""
            self._sent = True
            return b"nope"

    monkeypatch.setattr("urllib.request.urlopen", lambda url, timeout=60: FakeResponse())
    with pytest.raises(GridIntegrityError):
        download_grid(spec, tmp_path)
    assert not (tmp_path / spec.filename).exists()
    assert not (tmp_path / f"{spec.filename}.part").exists()


def test_download_grid_rejects_corrupt_cache(tmp_path, monkeypatch):
    spec = GRID_CATALOG["us_nadcon_us"]
    (tmp_path / spec.filename).write_bytes(b"\x00" * spec.size_bytes)

    def boom(*args, **kwargs):
        raise AssertionError("corrupt cache should fail verification rather than download")

    monkeypatch.setattr("urllib.request.urlopen", boom)
    with pytest.raises(GridIntegrityError, match="sha256"):
        download_grid(spec, tmp_path)


@pytest.mark.parametrize("byte_order", ["<", ">"])
def test_tiff_grid_extent_parses_pixel_scale_and_tiepoint(tmp_path, byte_order):
    path = tmp_path / "grid.tif"
    path.write_bytes(make_tiff(byte_order=byte_order))
    extent = tiff_grid_extent(path)
    assert extent["width"] == 10 and extent["height"] == 5
    assert extent["pixel_size_lon"] == 0.5 and extent["pixel_size_lat"] == 0.25
    assert extent["lon_min"] == -10.0 and extent["lon_max"] == -5.0
    assert extent["lat_min"] == 58.75 and extent["lat_max"] == 60.0
    assert extent_contains(extent, -7.5, 59.0)
    assert extent_contains(extent, -10.0, 60.0)
    assert not extent_contains(extent, -4.9, 59.0)
    assert not extent_contains(extent, -7.5, 58.7)


def test_tiff_grid_extent_rejects_invalid_files(tmp_path):
    with pytest.raises(ValueError, match="too short"):
        tiff_grid_extent(_write(tmp_path / "short.tif", b"II"))
    with pytest.raises(ValueError, match="bad byte order"):
        tiff_grid_extent(_write(tmp_path / "order.tif", b"XX" + b"\x00" * 20))
    with pytest.raises(ValueError, match="magic"):
        tiff_grid_extent(_write(tmp_path / "big.tif", make_tiff(magic=43)))
    with pytest.raises(ValueError, match="missing required TIFF tags"):
        tiff_grid_extent(_write(tmp_path / "missing.tif", make_tiff(omit=(33922,))))
    with pytest.raises(ValueError, match="non-positive pixel scale"):
        tiff_grid_extent(_write(tmp_path / "scale.tif", make_tiff(scale=(0.0, 1.0, 0.0))))


def _write(path, data):
    path.write_bytes(data)
    return path


def test_isolated_env_sets_proj_variables_and_disables_network(tmp_path):
    base = {"PATH": "/usr/bin", "PROJ_DEBUG": "3", "HOME": "/home/test"}
    env = isolated_env(tmp_path / "data", base=base)
    resolved = str((tmp_path / "data").resolve())
    assert env["PROJ_DATA"] == resolved
    assert env["PROJ_LIB"] == resolved
    assert env["PROJ_NETWORK"] == "OFF"
    assert "PROJ_DEBUG" not in env
    assert env["PATH"] == "/usr/bin" and env["HOME"] == "/home/test"
    assert "PROJ_DATA" not in base and "PROJ_DEBUG" in base  # base mapping untouched


def test_prepare_proj_data_copies_installs_and_removes(tmp_path, monkeypatch):
    base = tmp_path / "base"
    base.mkdir()
    (base / "proj.db").write_bytes(b"fake-db")
    (base / "CH").write_bytes(b"ch")
    (base / "world").write_bytes(b"world")
    cache = tmp_path / "cache"
    cache.mkdir()
    for spec in resolve_grids():
        (cache / spec.filename).write_bytes(spec.filename.encode())
    monkeypatch.setattr(grids_module, "verify_grid_file", lambda path, spec: path)

    dest = tmp_path / "out" / "baseline"
    dest.mkdir(parents=True)
    (dest / "stale.txt").write_text("stale")
    result = prepare_proj_data(base, dest, cache, ["uk_ostn15", "us_nadcon_us"])
    assert result == dest
    assert (dest / "proj.db").read_bytes() == b"fake-db"
    assert (dest / "CH").exists() and (dest / "world").exists()
    assert (dest / GRID_CATALOG["uk_ostn15"].filename).exists()
    assert (dest / GRID_CATALOG["us_nadcon_us"].filename).exists()
    assert not (dest / "stale.txt").exists()
    assert sorted(p.name for p in base.iterdir()) == ["CH", "proj.db", "world"]

    removed_dir = tmp_path / "out" / "minus_uk"
    prepare_proj_data(
        base,
        removed_dir,
        cache,
        ["uk_ostn15", "us_nadcon_us"],
        removed_grid_ids=["uk_ostn15"],
    )
    assert not (removed_dir / GRID_CATALOG["uk_ostn15"].filename).exists()
    assert (removed_dir / GRID_CATALOG["us_nadcon_us"].filename).exists()
    assert (removed_dir / "proj.db").exists()
    # Base directory was never mutated.
    assert not (base / GRID_CATALOG["uk_ostn15"].filename).exists()

    with pytest.raises(ValueError, match="subset"):
        prepare_proj_data(base, tmp_path / "bad", cache, ["uk_ostn15"], removed_grid_ids=["us_nadcon_us"])
    with pytest.raises(FileNotFoundError):
        prepare_proj_data(tmp_path / "empty-base", tmp_path / "x", cache, ["uk_ostn15"])


def test_find_bundled_data_dir_and_user_dir_resolution(monkeypatch):
    bundled = find_bundled_data_dir()
    assert (bundled / "proj.db").is_file()
    monkeypatch.delenv("PROJ_DATA", raising=False)
    monkeypatch.delenv("PROJ_LIB", raising=False)
    assert resolve_user_data_dir() is None
    monkeypatch.setenv("PROJ_DATA", "/tmp/one:/tmp/two")
    assert resolve_user_data_dir() == Path("/tmp/one")


def test_activate_data_dir_and_isolation_report(tmp_path):
    bundled = find_bundled_data_dir()
    isolated = tmp_path / "isolated"
    isolated.mkdir()
    shutil.copy2(bundled / "proj.db", isolated / "proj.db")
    (isolated / "present.tif").write_bytes(b"x")
    env = isolated_env(isolated)
    original_env = dict(os.environ)
    try:
        os.environ.update(env)
        activate_data_dir(isolated)
        report = isolation_report(
            isolated,
            expected_present=["present.tif"],
            expected_absent=["absent.tif"],
            env=env,
        )
        assert report["ok"] is True
        assert report["pyproj_data_dir_matches"] is True
        assert report["proj_data_env_matches"] is True
        assert report["proj_lib_env_matches"] is True
        assert report["network_enabled"] is False
        assert report["present"] == ["present.tif"]
        assert report["absent"] == ["absent.tif"]
        assert report["data_dir_label"] == "isolated"

        wrong_absent = isolation_report(isolated, expected_present=["present.tif"], expected_absent=["present.tif"], env=env)
        assert wrong_absent["ok"] is False
        wrong_present = isolation_report(isolated, expected_present=["missing.tif"], expected_absent=[], env=env)
        assert wrong_present["ok"] is False
        wrong_env = isolation_report(isolated, expected_present=[], expected_absent=[], env={"PROJ_DATA": "/elsewhere"})
        assert wrong_env["ok"] is False
    finally:
        os.environ.clear()
        os.environ.update(original_env)
        activate_data_dir(bundled)


def test_pyproj_prefers_bundled_dir_over_proj_data_env_until_set_data_dir(tmp_path):
    bundled = find_bundled_data_dir()
    isolated = tmp_path / "isolated"
    isolated.mkdir()
    shutil.copy2(bundled / "proj.db", isolated / "proj.db")
    script = (
        "import os, pyproj, pyproj.datadir\n"
        "before = pyproj.datadir.get_data_dir()\n"
        "pyproj.datadir.set_data_dir(os.environ['PROJ_DATA'])\n"
        "after = pyproj.datadir.get_data_dir()\n"
        "print(before)\nprint(after)\n"
    )
    env = isolated_env(isolated)
    proc = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, check=True)
    before, after = proc.stdout.strip().splitlines()
    assert Path(before).resolve() == bundled.resolve()
    assert after == str(isolated.resolve())
