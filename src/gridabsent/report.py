"""Report writers: JSON summary, CSV table, dependency manifest, GeoJSON, offline HTML map."""

from __future__ import annotations

import csv
import html
import json
from pathlib import Path

from gridabsent import __version__
from gridabsent.classify import describe_pipeline, rescore_results
from gridabsent.manifest import build_dependency_manifest

CSV_COLUMNS = [
    "region_id",
    "region_name",
    "pair_id",
    "source_crs",
    "target_crs",
    "grid_removed",
    "grid_filename",
    "outcome",
    "material",
    "grid_dependent",
    "pipeline_changed",
    "n_points",
    "n_ok",
    "n_failed",
    "n_shifted",
    "n_unchanged",
    "max_displacement_m",
    "mean_displacement_m",
    "p95_displacement_m",
    "tolerance_m",
    "baseline_operation",
    "selected_operation_after_removal",
    "baseline_pipeline",
    "perturbed_pipeline",
    "explanation",
]


def _dump_json(data: object) -> str:
    return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def _fmt_float(value: float | None, digits: int = 6) -> str:
    if value is None:
        return ""
    return f"{float(value):.{digits}f}"


def _bool_text(value: bool) -> str:
    return "true" if value else "false"


def _csv_rows(scored: dict) -> list[dict]:
    tolerance_m = float(scored["scoring"]["tolerance_m"])
    rows = []
    for pair in scored["pairs"]:
        baseline_pipelines = pair["baseline"].get("pipelines") or []
        baseline_op = "; ".join(describe_pipeline(pipeline) for pipeline in baseline_pipelines) or describe_pipeline(None)
        for removal in pair["removals"]:
            perturbed_pipelines = removal.get("pipelines") or []
            selected_op = "; ".join(describe_pipeline(pipeline) for pipeline in perturbed_pipelines) or describe_pipeline(None)
            rows.append(
                {
                    "region_id": pair["region_id"],
                    "region_name": pair.get("region_name", pair["region_id"]),
                    "pair_id": pair["id"],
                    "source_crs": pair["source_crs"],
                    "target_crs": pair["target_crs"],
                    "grid_removed": removal["grid_id"],
                    "grid_filename": removal["grid_filename"],
                    "outcome": removal["outcome"],
                    "material": _bool_text(removal["material"]),
                    "grid_dependent": _bool_text(removal["grid_dependent"]),
                    "pipeline_changed": _bool_text(removal["pipeline_changed"]),
                    "n_points": removal["n_points"],
                    "n_ok": removal["n_ok"],
                    "n_failed": removal["n_failed"],
                    "n_shifted": removal["n_shifted"],
                    "n_unchanged": removal["n_unchanged"],
                    "max_displacement_m": _fmt_float(removal.get("max_displacement_m")),
                    "mean_displacement_m": _fmt_float(removal.get("mean_displacement_m")),
                    "p95_displacement_m": _fmt_float(removal.get("p95_displacement_m")),
                    "tolerance_m": _fmt_float(tolerance_m),
                    "baseline_operation": baseline_op,
                    "selected_operation_after_removal": selected_op,
                    "baseline_pipeline": " || ".join(baseline_pipelines),
                    "perturbed_pipeline": " || ".join(perturbed_pipelines),
                    "explanation": removal.get("explanation", ""),
                }
            )
    return rows


def write_csv(scored: dict, path: Path) -> Path:
    rows = _csv_rows(scored)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return path


def _round(value: float | None, digits: int) -> float | None:
    if value is None:
        return None
    return round(float(value), digits)


def build_geojson(scored: dict) -> dict:
    """One Point feature per baseline sample and per grid-dependent removal sample."""
    features: list[dict] = []
    for pair in scored["pairs"]:
        baseline_points = pair["baseline"]["points"]
        for point in baseline_points:
            if point.get("target_lon") is None or point.get("target_lat") is None:
                continue
            properties = {
                "role": "baseline",
                "pair_id": pair["id"],
                "region_id": pair["region_id"],
                "region_name": pair.get("region_name", pair["region_id"]),
                "grid_id": pair["grid_id"],
                "grid_removed": None,
                "source_crs": pair["source_crs"],
                "target_crs": pair["target_crs"],
                "geodetic_crs": point.get("geodetic_crs"),
                "point_index": point["index"],
                "kind": point["kind"],
                "edge": point.get("edge"),
                "sample_lon": _round(point["lon"], 6),
                "sample_lat": _round(point["lat"], 6),
                "source_x": _round(point.get("source_x"), 6),
                "source_y": _round(point.get("source_y"), 6),
                "target_x": _round(point.get("target_x"), 6),
                "target_y": _round(point.get("target_y"), 6),
                "displacement_m": 0.0,
                "outcome": "baseline",
                "material": False,
                "pipeline": point.get("pipeline"),
            }
            features.append(
                {
                    "type": "Feature",
                    "geometry": {
                        "type": "Point",
                        "coordinates": [_round(point["target_lon"], 8), _round(point["target_lat"], 8)],
                    },
                    "properties": properties,
                }
            )
        for removal in pair["removals"]:
            if not removal["grid_dependent"]:
                continue
            baseline_by_index = {point["index"]: point for point in pair["baseline"]["points"]}
            for point in removal["points"]:
                if point.get("target_lon") is None or point.get("target_lat") is None:
                    continue
                properties = {
                    "role": "perturbed",
                    "pair_id": pair["id"],
                    "region_id": pair["region_id"],
                    "region_name": pair.get("region_name", pair["region_id"]),
                    "grid_id": pair["grid_id"],
                    "grid_removed": removal["grid_id"],
                    "grid_filename": removal["grid_filename"],
                    "source_crs": pair["source_crs"],
                    "target_crs": pair["target_crs"],
                    "geodetic_crs": baseline_by_index.get(point["index"], {}).get("geodetic_crs"),
                    "point_index": point["index"],
                    "kind": point["kind"],
                    "edge": point.get("edge"),
                    "sample_lon": _round(point["lon"], 6),
                    "sample_lat": _round(point["lat"], 6),
                    "source_x": _round(point.get("source_x"), 6),
                    "source_y": _round(point.get("source_y"), 6),
                    "target_x": _round(point.get("target_x"), 6),
                    "target_y": _round(point.get("target_y"), 6),
                    "displacement_m": _round(point.get("displacement_m"), 6),
                    "outcome": removal["outcome"],
                    "material": bool(removal["material"]),
                    "point_status": point["status"],
                    "error": point.get("error"),
                    "pipeline": point.get("pipeline"),
                }
                features.append(
                    {
                        "type": "Feature",
                        "geometry": {
                            "type": "Point",
                            "coordinates": [_round(point["target_lon"], 8), _round(point["target_lat"], 8)],
                        },
                        "properties": properties,
                    }
                )
    return {
        "type": "FeatureCollection",
        "name": "gridabsent-displacement",
        "features": features,
        "metadata": {
            "tool": {"name": "gridabsent", "version": __version__},
            "tolerance_m": scored["scoring"]["tolerance_m"],
            "epsilon_m": scored["scoring"]["epsilon_m"],
            "crs": "EPSG:4326-like lon/lat degrees of each target CRS geodetic datum (plotted on lon/lat axes)",
            "note": "Displacement is disagreement with the baseline selected operation in this pinned deployment, not absolute surveying accuracy.",
        },
    }


def _map_payload(scored: dict) -> dict:
    tolerance_m = float(scored["scoring"]["tolerance_m"])
    grids = [
        {"id": grid["id"], "filename": grid["filename"], "transformation": grid["transformation"]}
        for grid in scored.get("grids", [])
    ]
    regions = [
        {
            "id": region["id"],
            "name": region["name"],
            "grid_id": region["grid_id"],
            "bbox": region["bbox"],
            "description": region["description"],
        }
        for region in scored.get("regions", [])
    ]
    removals = []
    grid_ids = [grid["id"] for grid in grids]
    for grid_id in grid_ids:
        grid_pairs = []
        for pair in scored["pairs"]:
            removal = next((item for item in pair["removals"] if item["grid_id"] == grid_id), None)
            if removal is None:
                continue
            baseline_by_index = {point["index"]: point for point in pair["baseline"]["points"]}
            points = []
            for point in removal["points"]:
                base = baseline_by_index.get(point["index"], {})
                points.append(
                    {
                        "index": point["index"],
                        "kind": point["kind"],
                        "edge": point.get("edge"),
                        "lon": _round(point.get("target_lon"), 7),
                        "lat": _round(point.get("target_lat"), 7),
                        "baseline_lon": _round(base.get("target_lon"), 7),
                        "baseline_lat": _round(base.get("target_lat"), 7),
                        "sample_lon": _round(point.get("lon"), 6),
                        "sample_lat": _round(point.get("lat"), 6),
                        "source_x": _round(point.get("source_x"), 6),
                        "source_y": _round(point.get("source_y"), 6),
                        "target_x": _round(point.get("target_x"), 6),
                        "target_y": _round(point.get("target_y"), 6),
                        "displacement_m": _round(point.get("displacement_m"), 6),
                        "status": point["status"],
                        "error": point.get("error"),
                    }
                )
            baseline_pipelines = pair["baseline"].get("pipelines") or []
            perturbed_pipelines = removal.get("pipelines") or []
            grid_pairs.append(
                {
                    "pair_id": pair["id"],
                    "region_id": pair["region_id"],
                    "region_name": pair.get("region_name", pair["region_id"]),
                    "source_crs": pair["source_crs"],
                    "target_crs": pair["target_crs"],
                    "description": pair.get("description", ""),
                    "grid_dependent": bool(removal["grid_dependent"]),
                    "outcome": removal["outcome"],
                    "material": bool(removal["material"]),
                    "max_displacement_m": _round(removal.get("max_displacement_m"), 6),
                    "mean_displacement_m": _round(removal.get("mean_displacement_m"), 6),
                    "n_points": removal["n_points"],
                    "n_ok": removal["n_ok"],
                    "n_failed": removal["n_failed"],
                    "baseline_operation": "; ".join(describe_pipeline(pipeline) for pipeline in baseline_pipelines)
                    or describe_pipeline(None),
                    "selected_operation_after_removal": "; ".join(
                        describe_pipeline(pipeline) for pipeline in perturbed_pipelines
                    )
                    or describe_pipeline(None),
                    "baseline_pipelines": baseline_pipelines,
                    "perturbed_pipelines": perturbed_pipelines,
                    "baseline_pipeline": baseline_pipelines[0] if baseline_pipelines else None,
                    "perturbed_pipeline": perturbed_pipelines[0] if perturbed_pipelines else None,
                    "unavailable_operations": list(removal.get("unavailable_operations") or []),
                    "explanation": removal.get("explanation", ""),
                    "points": points,
                }
            )
        removals.append({"grid_id": grid_id, "filename": next(g["filename"] for g in grids if g["id"] == grid_id), "pairs": grid_pairs})
    summary = scored.get("summary", {})
    return {
        "meta": {
            "tool_version": __version__,
            "pyproj": scored.get("environment", {}).get("pyproj"),
            "proj": scored.get("environment", {}).get("proj"),
            "tolerance_m": tolerance_m,
            "epsilon_m": scored["scoring"]["epsilon_m"],
            "summary": {
                "n_pairs": summary.get("n_pairs"),
                "n_regions": summary.get("n_regions"),
                "n_point_samples": summary.get("n_point_samples"),
                "n_grid_dependent_rows": summary.get("n_grid_dependent_rows"),
                "n_control_rows": summary.get("n_control_rows"),
                "n_material_rows": summary.get("n_material_rows"),
                "n_failed_rows": summary.get("n_failed_rows"),
                "max_displacement_m": _round(summary.get("max_displacement_m"), 6),
                "max_grid_dependent_displacement_m": _round(summary.get("max_grid_dependent_displacement_m"), 6),
                "all_material_differences_explained": summary.get("all_material_differences_explained"),
            },
            "per_region": summary.get("per_region", {}),
        },
        "grids": grids,
        "regions": regions,
        "removals": removals,
    }


HTML_STYLE = """
:root { color-scheme: light; --ink:#16212b; --muted:#5b6b7a; --line:#d7dee5; --bg:#f6f8fa; --card:#ffffff;
  --accent:#1f5f8b; --bad:#c0392b; --warn:#d98b1f; --ok:#2e7d32; --none:#8a97a3; }
* { box-sizing: border-box; }
body { margin:0; font-family: ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
  color:var(--ink); background:var(--bg); line-height:1.45; }
header { background:#102a3c; color:#f3f7fa; padding:22px 28px 18px; }
header h1 { margin:0 0 4px; font-size:24px; letter-spacing:0.2px; }
header p { margin:0; color:#c7d5e0; font-size:14px; max-width:1100px; }
main { padding:18px 28px 40px; max-width:1500px; margin:0 auto; }
.cards { display:flex; flex-wrap:wrap; gap:10px; margin:14px 0 18px; }
.card { background:var(--card); border:1px solid var(--line); border-radius:8px; padding:10px 14px; min-width:130px; }
.card .k { font-size:11px; text-transform:uppercase; letter-spacing:0.5px; color:var(--muted); }
.card .v { font-size:20px; font-weight:650; margin-top:2px; }
.controls { display:flex; flex-wrap:wrap; align-items:center; gap:8px; margin:10px 0 14px; }
.controls span.lbl { font-size:13px; color:var(--muted); margin-right:4px; }
button.gridbtn { border:1px solid var(--line); background:var(--card); color:var(--ink); border-radius:999px;
  padding:7px 13px; font-size:13px; cursor:pointer; }
button.gridbtn.active { background:var(--accent); border-color:var(--accent); color:white; }
.panels { display:grid; grid-template-columns:repeat(auto-fit, minmax(360px, 1fr)); gap:14px; }
.panel { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:12px 14px 8px; }
.panel h2 { margin:0 0 2px; font-size:16px; }
.panel .sub { margin:0 0 6px; font-size:12px; color:var(--muted); }
.panel svg { width:100%; height:auto; display:block; background:#fbfcfd; border:1px solid #e6ebf0; border-radius:6px; }
.legend { display:flex; flex-wrap:wrap; gap:12px; font-size:12px; color:var(--muted); margin:10px 0 4px; }
.legend i { display:inline-block; width:10px; height:10px; border-radius:50%; margin-right:5px; vertical-align:middle; }
.details { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:12px 16px; margin-top:16px; font-size:13px; }
.details h2 { margin:0 0 6px; font-size:16px; }
.details code { background:#eef2f5; padding:1px 4px; border-radius:4px; word-break:break-all; }
.table-wrap { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:8px 12px 12px; margin-top:16px; overflow-x:auto; }
.table-wrap h2 { margin:6px 0 8px; font-size:16px; }
table { border-collapse:collapse; width:100%; font-size:12.5px; }
th, td { text-align:left; padding:6px 8px; border-bottom:1px solid #e7ecf0; vertical-align:top; }
th { color:var(--muted); font-weight:600; white-space:nowrap; }
td.num { text-align:right; font-variant-numeric:tabular-nums; white-space:nowrap; }
.badge { display:inline-block; padding:1px 7px; border-radius:999px; font-size:11px; font-weight:600; color:#fff; background:var(--none); white-space:nowrap; }
.badge.material { background:var(--bad); }
.badge.minor { background:var(--warn); }
.badge.none { background:var(--none); }
.badge.ok { background:var(--ok); }
footer { color:var(--muted); font-size:12px; margin-top:18px; }
.pt { cursor:pointer; }
@media (max-width:640px) { main { padding:12px; } header { padding:16px; } }
"""


HTML_SCRIPT = """
(function () {
  const raw = document.getElementById("gridabsent-data").textContent;
  const DATA = JSON.parse(raw);
  const state = { gridIndex: 0 };
  const TOL = DATA.meta.tolerance_m;

  function esc(value) {
    if (value === null || value === undefined) return "";
    return String(value).replace(/[&<>"']/g, function (c) {
      return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c];
    });
  }
  function fmt(value, digits) {
    if (value === null || value === undefined) return "n/a";
    return Number(value).toFixed(digits === undefined ? 3 : digits);
  }
  function colorFor(point, material) {
    if (point.status === "failed" || point.status === "baseline_error") return "#8e1b1b";
    if (point.displacement_m === null || point.displacement_m === undefined) return "#8e1b1b";
    if (point.displacement_m <= 1e-6) return "#8a97a3";
    if (point.displacement_m > TOL || material) return "#c0392b";
    return "#d98b1f";
  }
  function radiusFor(point, maxDisp) {
    if (point.status === "failed") return 5;
    const d = Number(point.displacement_m || 0);
    const scale = Math.max(maxDisp || 0, 1e-9);
    return 3.2 + 6.5 * Math.sqrt(Math.min(d / scale, 1));
  }

  function renderSummary() {
    const s = DATA.meta.summary;
    const cards = [
      ["CRS pairs", s.n_pairs],
      ["Regions", s.n_regions],
      ["Sampled points", s.n_point_samples],
      ["Grid-dependent rows", s.n_grid_dependent_rows + " / " + (s.n_grid_dependent_rows + s.n_control_rows)],
      ["Material rows", s.n_material_rows],
      ["Max displacement", fmt(s.max_displacement_m, 3) + " m"],
      ["Tolerance", fmt(TOL, 1) + " m"],
      ["pyproj / PROJ", (DATA.meta.pyproj || "?") + " / " + (DATA.meta.proj || "?")]
    ];
    document.getElementById("summary-cards").innerHTML = cards.map(function (c) {
      return '<div class="card"><div class="k">' + esc(c[0]) + '</div><div class="v">' + esc(c[1]) + "</div></div>";
    }).join("");
    const removal = DATA.removals[state.gridIndex];
    document.getElementById("active-grid").textContent = removal.filename;
    const buttons = DATA.removals.map(function (r, i) {
      return '<button type="button" class="gridbtn' + (i === state.gridIndex ? " active" : "") + '" data-grid="' + i + '">Remove ' + esc(r.filename) + "</button>";
    }).join("");
    document.getElementById("grid-buttons").innerHTML = buttons;
    Array.prototype.forEach.call(document.querySelectorAll("button.gridbtn"), function (btn) {
      btn.addEventListener("click", function () {
        state.gridIndex = Number(btn.getAttribute("data-grid"));
        renderAll();
      });
    });
  }

  function renderPanels() {
    const removal = DATA.removals[state.gridIndex];
    const W = 460, H = 300, PAD = 34;
    const panelHtml = DATA.regions.map(function (region) {
      const pairs = removal.pairs.filter(function (p) { return p.region_id === region.id; });
      const bbox = region.bbox;
      const spanLon = bbox[2] - bbox[0], spanLat = bbox[3] - bbox[1];
      const lon0 = bbox[0] - spanLon * 0.04, lon1 = bbox[2] + spanLon * 0.04;
      const lat0 = bbox[1] - spanLat * 0.06, lat1 = bbox[3] + spanLat * 0.06;
      function px(lon) { return PAD + (lon - lon0) / (lon1 - lon0) * (W - 2 * PAD); }
      function py(lat) { return H - PAD - (lat - lat0) / (lat1 - lat0) * (H - 2 * PAD); }
      const allPoints = [];
      pairs.forEach(function (p) { p.points.forEach(function (pt) { allPoints.push(pt); }); });
      const maxDisp = Math.max.apply(null, [0].concat(allPoints.map(function (pt) { return Number(pt.displacement_m || 0); })));
      let svg = '<svg viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="' + esc(region.name) + ' displacement map">';
      // graticule
      for (let gx = 0; gx <= 4; gx++) {
        const lon = bbox[0] + (bbox[2] - bbox[0]) * gx / 4;
        const x = px(lon);
        svg += '<line x1="' + x + '" y1="' + PAD + '" x2="' + x + '" y2="' + (H - PAD) + '" stroke="#e3e9ee" stroke-width="1"/>';
        svg += '<text x="' + x + '" y="' + (H - PAD + 16) + '" font-size="10" fill="#6b7c8c" text-anchor="middle">' + fmt(lon, 1) + '&deg;</text>';
      }
      for (let gy = 0; gy <= 4; gy++) {
        const lat = bbox[1] + (bbox[3] - bbox[1]) * gy / 4;
        const y = py(lat);
        svg += '<line x1="' + PAD + '" y1="' + y + '" x2="' + (W - PAD) + '" y2="' + y + '" stroke="#e3e9ee" stroke-width="1"/>';
        svg += '<text x="' + (PAD - 6) + '" y="' + (y + 3) + '" font-size="10" fill="#6b7c8c" text-anchor="end">' + fmt(lat, 1) + '&deg;</text>';
      }
      svg += '<rect x="' + PAD + '" y="' + PAD + '" width="' + (W - 2 * PAD) + '" height="' + (H - 2 * PAD) + '" fill="none" stroke="#c9d4dd" stroke-width="1"/>';
      pairs.forEach(function (pair, pi) {
        pair.points.forEach(function (pt, pti) {
          if (pt.lon === null || pt.lat === null) return;
          const x = px(pt.lon), y = py(pt.lat);
          if (pt.baseline_lon !== null && pt.baseline_lat !== null) {
            svg += '<circle cx="' + px(pt.baseline_lon).toFixed(2) + '" cy="' + py(pt.baseline_lat).toFixed(2) + '" r="2.2" fill="none" stroke="#52606d" stroke-width="0.9" opacity="0.8"/>';
          }
          const fill = colorFor(pt, pair.material);
          const r = radiusFor(pt, maxDisp);
          const key = pi + ":" + pti;
          if (pt.status === "failed") {
            svg += '<g class="pt" data-key="' + key + '" data-region="' + esc(region.id) + '"><line x1="' + (x - 4) + '" y1="' + (y - 4) + '" x2="' + (x + 4) + '" y2="' + (y + 4) + '" stroke="' + fill + '" stroke-width="2"/><line x1="' + (x - 4) + '" y1="' + (y + 4) + '" x2="' + (x + 4) + '" y2="' + (y - 4) + '" stroke="' + fill + '" stroke-width="2"/></g>';
          } else {
            svg += '<circle class="pt" data-key="' + key + '" data-region="' + esc(region.id) + '" cx="' + x.toFixed(2) + '" cy="' + y.toFixed(2) + '" r="' + r.toFixed(2) + '" fill="' + fill + '" fill-opacity="0.72" stroke="#ffffff" stroke-width="0.8"/>';
          }
        });
      });
      svg += "</svg>";
      const materialCount = pairs.filter(function (p) { return p.material; }).length;
      const dependentCount = pairs.filter(function (p) { return p.grid_dependent; }).length;
      return '<section class="panel"><h2>' + esc(region.name) + '</h2><p class="sub">' + esc(region.description) +
        " &middot; " + pairs.length + " pair(s), " + dependentCount + " grid-dependent, " + materialCount +
        " material &middot; circle area scales with max displacement (" + fmt(maxDisp, 2) + " m)</p>" + svg + "</section>";
    }).join("");
    document.getElementById("region-panels").innerHTML = panelHtml;
    Array.prototype.forEach.call(document.querySelectorAll(".pt"), function (node) {
      node.addEventListener("click", function () {
        const parts = node.getAttribute("data-key").split(":");
        showPoint(removal, node.getAttribute("data-region"), Number(parts[0]), Number(parts[1]));
      });
    });
  }

  function showPoint(removal, regionId, pairIndex, pointIndex) {
    const region = DATA.regions.filter(function (r) { return r.id === regionId; })[0];
    const pairs = removal.pairs.filter(function (p) { return p.region_id === regionId; });
    const pair = pairs[pairIndex];
    const pt = pair.points[pointIndex];
    const detail = document.getElementById("point-details");
    detail.innerHTML = "<h2>" + esc(region.name) + " &middot; " + esc(pair.pair_id) + " &middot; sample " + esc(pt.index) +
      " (" + esc(pt.kind) + (pt.edge ? ", " + esc(pt.edge) + " edge" : "") + ")</h2>" +
      "<p><strong>Removed grid:</strong> <code>" + esc(removal.filename) + "</code> &middot; <strong>Outcome:</strong> " +
      '<span class="badge ' + (pair.material ? "material" : (pair.grid_dependent ? "minor" : "none")) + '">' + esc(pair.outcome) + "</span> &middot; <strong>Displacement:</strong> " +
      (pt.displacement_m === null ? "n/a" : fmt(pt.displacement_m, 3) + " m") + "</p>" +
      "<p><strong>CRS pair:</strong> " + esc(pair.source_crs) + " &rarr; " + esc(pair.target_crs) + " &middot; " +
      "<strong>Sample (sampling CRS):</strong> " + fmt(pt.sample_lon, 5) + ", " + fmt(pt.sample_lat, 5) + " &middot; " +
      "<strong>Source coords:</strong> " + fmt(pt.source_x, 3) + ", " + fmt(pt.source_y, 3) + "</p>" +
      "<p><strong>Baseline selected:</strong> <code>" + esc(pair.baseline_operation) + "</code><br>" +
      "<strong>After removal selected:</strong> <code>" + esc(pair.selected_operation_after_removal) + "</code></p>" +
      "<p><strong>Explanation:</strong> " + esc(pair.explanation) + "</p>" +
      (pair.unavailable_operations.length ? "<p><strong>Unavailable operation(s) when removed:</strong> " + esc(pair.unavailable_operations.join("; ")) + "</p>" : "") +
      "<p><strong>Result coordinates (target geodetic lon/lat):</strong> baseline " + fmt(pt.baseline_lon, 6) + ", " + fmt(pt.baseline_lat, 6) +
      " &rarr; perturbed " + fmt(pt.lon, 6) + ", " + fmt(pt.lat, 6) + (pt.error ? " &middot; <strong>Error:</strong> " + esc(pt.error) : "") + "</p>" +
      "<p><strong>Full pipeline(s):</strong> <code>" + esc((pair.perturbed_pipelines || []).join(" || ") || "n/a") + "</code></p>";
  }

  function renderTable() {
    const removal = DATA.removals[state.gridIndex];
    const rows = removal.pairs.map(function (pair) {
      const cls = pair.material ? "material" : (pair.grid_dependent ? "minor" : "none");
      const label = pair.material ? "material" : (pair.grid_dependent ? "minor" : "unaffected");
      return "<tr><td>" + esc(pair.region_name) + "</td><td><strong>" + esc(pair.pair_id) + "</strong><br>" + esc(pair.source_crs) +
        " &rarr; " + esc(pair.target_crs) + '</td><td><span class="badge ' + cls + '">' + esc(label) + " / " + esc(pair.outcome) +
        '</span></td><td class="num">' + (pair.max_displacement_m === null ? "n/a" : fmt(pair.max_displacement_m, 3)) +
        '</td><td class="num">' + pair.n_ok + " / " + pair.n_points + "</td><td>" + esc(pair.baseline_operation) +
        "</td><td>" + esc(pair.selected_operation_after_removal) + "</td></tr>";
    }).join("");
    document.getElementById("pair-table-body").innerHTML = rows;
    document.getElementById("table-caption").textContent = "Removed grid: " + removal.filename + " (" + removal.grid_id + ")";
  }

  function renderAll() {
    renderSummary();
    renderPanels();
    renderTable();
  }
  renderAll();
})();
"""


def render_html(scored: dict) -> str:
    """Render a self-contained offline HTML displacement map (no external resources)."""
    payload = _map_payload(scored)
    meta = payload["meta"]
    summary = meta["summary"]
    embedded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).replace("</", "<\\/")
    title = "gridabsent — PROJ grid removal displacement map"
    return (
        "<!doctype html>\n"
        '<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{html.escape(title)}</title>\n<style>{HTML_STYLE}</style>\n</head>\n<body>\n"
        "<header>\n<h1>gridabsent &mdash; what moves when a PROJ grid is missing</h1>\n"
        f"<p>Pinned deployment: pyproj {html.escape(str(meta['pyproj']))} with PROJ {html.escape(str(meta['proj']))}. "
        f"{html.escape(str(summary['n_pairs']))} CRS pairs across {html.escape(str(summary['n_regions']))} regions, "
        f"{html.escape(str(summary['n_point_samples']))} sampled points; materiality tolerance {html.escape(str(meta['tolerance_m']))} m. "
        "Each experiment removes one pinned grid from an isolated offline PROJ_DATA copy. Displacement is disagreement "
        "with the baseline selected operation, not absolute surveying accuracy.</p>\n</header>\n<main>\n"
        '<section class="cards" id="summary-cards"></section>\n'
        '<section class="controls"><span class="lbl">Grid removed from isolated PROJ_DATA:</span>'
        '<span id="grid-buttons"></span><span class="lbl">Active: <strong id="active-grid"></strong></span></section>\n'
        '<div class="legend"><span><i style="background:#c0392b"></i>shift over tolerance / material</span>'
        '<span><i style="background:#d98b1f"></i>shift within tolerance</span>'
        '<span><i style="background:#8a97a3"></i>unchanged / unaffected</span>'
        '<span><i style="background:#8e1b1b"></i>failed point (X)</span>'
        '<span>hollow dot = baseline coordinate; filled circle = coordinate after removal (area &prop; displacement)</span></div>\n'
        '<section class="panels" id="region-panels"></section>\n'
        '<section class="details" id="point-details"><h2>Point details</h2><p>Click any map circle to inspect the sample, '
        "selected operations, pipeline and explanation.</p></section>\n"
        '<section class="table-wrap"><h2>Dependency table</h2><p id="table-caption" class="sub"></p>'
        "<table><thead><tr><th>Region</th><th>CRS pair</th><th>Status / outcome</th><th>Max displacement (m)</th>"
        "<th>Points ok</th><th>Baseline selected operation</th><th>Operation after removal</th></tr></thead>"
        '<tbody id="pair-table-body"></tbody></table></section>\n'
        '<footer>Generated by gridabsent. No network requests, no external scripts, fonts or tiles: this file is fully '
        "self-contained and works offline.</footer>\n</main>\n"
        f'<script id="gridabsent-data" type="application/json">{embedded}</script>\n'
        f"<script>{HTML_SCRIPT}</script>\n</body>\n</html>\n"
    )


def write_reports(
    results: dict,
    out_dir: Path | str,
    *,
    tolerance_m: float | None = None,
) -> dict[str, str]:
    """Write summary.json, displacement.csv, dependency-manifest.json, GeoJSON and HTML.

    If ``tolerance_m`` is given, results are rescored at that tolerance first.
    Returns a mapping of report name to written path.
    """
    if results.get("kind") != "sensitivity":
        raise ValueError("write_reports requires sensitivity results (use scan + sensitivity first)")
    scored = rescore_results(results, tolerance_m) if tolerance_m is not None else results
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths: dict[str, str] = {}

    summary_path = out / "summary.json"
    summary_path.write_text(_dump_json(scored), encoding="utf-8")
    paths["summary"] = str(summary_path)

    csv_path = out / "displacement.csv"
    write_csv(scored, csv_path)
    paths["csv"] = str(csv_path)

    manifest_path = out / "dependency-manifest.json"
    manifest_path.write_text(_dump_json(build_dependency_manifest(scored)), encoding="utf-8")
    paths["manifest"] = str(manifest_path)

    geojson_path = out / "displacement.geojson"
    geojson_path.write_text(_dump_json(build_geojson(scored)), encoding="utf-8")
    paths["geojson"] = str(geojson_path)

    html_path = out / "displacement-map.html"
    html_path.write_text(render_html(scored), encoding="utf-8")
    paths["html"] = str(html_path)
    return paths
