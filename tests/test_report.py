"""Offline tests for JSON/CSV/GeoJSON/HTML report generation."""

from __future__ import annotations

import csv
import json
import re

import pytest

from gridabsent.report import CSV_COLUMNS, build_geojson, render_html, write_reports


def _read_csv(path):
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def test_write_reports_creates_all_artifacts_and_returns_paths(synthetic_results, tmp_path):
    paths = write_reports(synthetic_results, tmp_path)
    assert set(paths) == {"summary", "csv", "manifest", "geojson", "html"}
    for name in ("summary.json", "displacement.csv", "dependency-manifest.json", "displacement.geojson", "displacement-map.html"):
        assert (tmp_path / name).is_file(), name
        assert (tmp_path / name).stat().st_size > 0
    assert json.loads((tmp_path / "summary.json").read_text()) == synthetic_results


def test_csv_contents_and_formatting(synthetic_results, tmp_path):
    write_reports(synthetic_results, tmp_path)
    rows = _read_csv(tmp_path / "displacement.csv")
    with open(tmp_path / "displacement.csv", newline="", encoding="utf-8") as handle:
        header = next(csv.reader(handle))
    assert header == CSV_COLUMNS
    assert len(rows) == 4
    grain = [(row["pair_id"], row["grid_removed"]) for row in rows]
    assert grain == [
        ("gb-osgb36-to-etrs89", "uk_ostn15"),
        ("gb-osgb36-to-etrs89", "us_nadcon_us"),
        ("us-nad27-to-nad83", "uk_ostn15"),
        ("us-nad27-to-nad83", "us_nadcon_us"),
    ]
    uk_gb = rows[0]
    assert uk_gb["region_id"] == "great-britain"
    assert uk_gb["outcome"] == "shifted_fallback"
    assert uk_gb["material"] == "true"
    assert uk_gb["grid_dependent"] == "true"
    assert uk_gb["pipeline_changed"] == "true"
    assert uk_gb["max_displacement_m"] == "2.500000"
    assert uk_gb["mean_displacement_m"] == "1.875000"
    assert uk_gb["tolerance_m"] == "1.000000"
    assert uk_gb["baseline_operation"] == "hgridshift(uk_os_OSTN15_NTv2_OSGBtoETRS.tif)"
    assert uk_gb["selected_operation_after_removal"].startswith("helmert(")
    assert "hgridshift grids=uk_os_OSTN15_NTv2_OSGBtoETRS.tif" in uk_gb["baseline_pipeline"]
    assert "OSGB36 to ETRS89 (2)" in uk_gb["explanation"]
    control = rows[1]
    assert control["outcome"] == "unused"
    assert control["material"] == "false"
    assert control["grid_dependent"] == "false"
    assert control["max_displacement_m"] == "0.000000"
    assert control["explanation"].endswith("(negative control).")
    assert rows[3]["outcome"] == "shifted_fallback"
    assert rows[3]["max_displacement_m"] == "2.000000"


def test_csv_uses_lf_line_endings(synthetic_results, tmp_path):
    write_reports(synthetic_results, tmp_path)
    raw = (tmp_path / "displacement.csv").read_bytes()
    assert b"\r\n" not in raw
    assert raw.endswith(b"\n")


def test_geojson_features_for_baseline_and_perturbed_points(synthetic_results, tmp_path):
    write_reports(synthetic_results, tmp_path)
    geojson = json.loads((tmp_path / "displacement.geojson").read_text())
    assert geojson["type"] == "FeatureCollection"
    assert geojson["metadata"]["tolerance_m"] == 1.0
    assert "not absolute surveying accuracy" in geojson["metadata"]["note"]
    features = geojson["features"]
    assert len(features) == 8
    roles = [feature["properties"]["role"] for feature in features]
    assert roles.count("baseline") == 4
    assert roles.count("perturbed") == 4
    for feature in features:
        assert feature["type"] == "Feature"
        assert feature["geometry"]["type"] == "Point"
        lon, lat = feature["geometry"]["coordinates"]
        assert isinstance(lon, float) and isinstance(lat, float)
    baseline = [f for f in features if f["properties"]["role"] == "baseline"]
    perturbed = [f for f in features if f["properties"]["role"] == "perturbed"]
    assert all(f["properties"]["displacement_m"] == 0.0 for f in baseline)
    assert all(f["properties"]["grid_removed"] is None for f in baseline)
    assert {f["properties"]["grid_removed"] for f in perturbed} == {"uk_ostn15", "us_nadcon_us"}
    assert all(f["properties"]["displacement_m"] > 0 for f in perturbed)
    assert all(f["properties"]["material"] is True for f in perturbed)
    assert all(f["properties"]["outcome"] == "shifted_fallback" for f in perturbed)
    gb_perturbed = [
        f for f in perturbed if f["properties"]["pair_id"] == "gb-osgb36-to-etrs89" and f["properties"]["point_index"] == 0
    ][0]
    assert gb_perturbed["geometry"]["coordinates"] == pytest.approx([-2.0004, 52.0014], abs=1e-9)
    assert gb_perturbed["properties"]["displacement_m"] == pytest.approx(2.5)
    assert gb_perturbed["properties"]["kind"] == "interior"


def test_geojson_omits_failed_points_without_coordinates(synthetic_factory, tmp_path):
    failed = synthetic_factory(failed=True)
    geojson = build_geojson(failed)
    assert len(geojson["features"]) == 4
    assert all(feature["properties"]["role"] == "baseline" for feature in geojson["features"])


def test_offline_html_is_self_contained_and_embeds_data(synthetic_results, tmp_path):
    write_reports(synthetic_results, tmp_path)
    html_text = (tmp_path / "displacement-map.html").read_text(encoding="utf-8")
    assert html_text.startswith("<!doctype html>")
    assert "http://" not in html_text
    assert "https://" not in html_text
    assert not re.search(r"\b(?:src|href)\s*=", html_text)
    assert "<link" not in html_text.lower()
    match = re.search(r'<script id="gridabsent-data" type="application/json">(.*?)</script>', html_text, re.S)
    assert match is not None
    assert "</" not in match.group(1)
    payload = json.loads(match.group(1))
    assert payload["meta"]["tool_version"] == "0.1.0"
    assert payload["meta"]["pyproj"] == "3.8.0"
    assert payload["meta"]["proj"] == "9.8.1"
    assert payload["meta"]["tolerance_m"] == 1.0
    assert payload["meta"]["summary"]["n_pairs"] == 2
    assert [grid["id"] for grid in payload["grids"]] == ["uk_ostn15", "us_nadcon_us"]
    assert [region["id"] for region in payload["regions"]] == [
        "great-britain",
        "us-west",
        "us-central",
        "us-east",
    ]
    assert [removal["grid_id"] for removal in payload["removals"]] == ["uk_ostn15", "us_nadcon_us"]
    uk_gb = payload["removals"][0]["pairs"][0]
    assert uk_gb["pair_id"] == "gb-osgb36-to-etrs89"
    assert uk_gb["outcome"] == "shifted_fallback"
    assert uk_gb["material"] is True
    assert uk_gb["baseline_operation"] == "hgridshift(uk_os_OSTN15_NTv2_OSGBtoETRS.tif)"
    assert uk_gb["selected_operation_after_removal"].startswith("helmert(")
    assert len(uk_gb["points"]) == 2
    point = uk_gb["points"][0]
    assert point["displacement_m"] == pytest.approx(2.5)
    assert point["lon"] == pytest.approx(-2.0004)
    assert point["baseline_lon"] == pytest.approx(-2.0014)
    us_control = payload["removals"][0]["pairs"][1]
    assert us_control["grid_dependent"] is False
    assert us_control["outcome"] == "unused"
    # The inline script uses only the embedded data and DOM APIs we ship.
    assert "JSON.parse(raw)" in html_text
    assert "renderPanels" in html_text and "renderTable" in html_text


def test_reports_are_byte_deterministic(synthetic_results, tmp_path):
    first = write_reports(synthetic_results, tmp_path / "a")
    second = write_reports(synthetic_results, tmp_path / "b")
    for key in first:
        assert first[key].split("/")[-1] == second[key].split("/")[-1]
        assert (tmp_path / "a" / (first[key].split("/")[-1])).read_bytes() == (
            tmp_path / "b" / (second[key].split("/")[-1])
        ).read_bytes()


def test_write_reports_rescores_with_tolerance_override(synthetic_results, tmp_path):
    paths = write_reports(synthetic_results, tmp_path, tolerance_m=5.0)
    summary = json.loads(open(paths["summary"]).read())
    assert summary["scoring"]["tolerance_m"] == 5.0
    assert summary["summary"]["n_material_rows"] == 0
    manifest = json.loads(open(paths["manifest"]).read())
    assert manifest["tolerance_gate"]["within_tolerance"] is True
    assert manifest["dependencies"]["uk_ostn15"]["severity"] == "minor"
    rows = _read_csv(paths["csv"])
    assert all(row["material"] == "false" for row in rows)
    assert all(row["tolerance_m"] == "5.000000" for row in rows)
    assert all(row["outcome"] in ("shifted_fallback", "unused") for row in rows)


def test_render_html_failed_variant_marks_material(synthetic_factory):
    failed = synthetic_factory(failed=True)
    html_text = render_html(failed)
    match = re.search(r'<script id="gridabsent-data" type="application/json">(.*?)</script>', html_text, re.S)
    payload = json.loads(match.group(1))
    assert payload["meta"]["summary"]["n_failed_rows"] == 2
    assert payload["removals"][0]["pairs"][0]["outcome"] == "failed"
    assert payload["removals"][0]["pairs"][0]["points"][0]["status"] == "failed"


def test_write_reports_rejects_scan_results(synthetic_results, tmp_path):
    scan = {"kind": "scan", "pairs": synthetic_results["pairs"]}
    with pytest.raises(ValueError):
        write_reports(scan, tmp_path)
