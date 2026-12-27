# Methodology

This document describes exactly how `gridabsent` v0.1.0 produces its measurements, what was run, and where the method can mislead. The checked-in evidence in `reports/` was generated with the pinned dependencies in `uv.lock`: **pyproj 3.8.0 bundling PROJ 9.8.1**, Python 3.13.14, Linux x86_64.

## 1. Deployment model and PROJ_DATA isolation

A deployment is modelled as a set of files in a PROJ data directory. The baseline is:

1. A fresh copy of the PROJ data directory bundled in the pyproj wheel (`pyproj/proj_dir/share/proj`, 10 MB: `proj.db`, `proj.ini`, datum text files; **no raster grids**).
2. The pinned catalogue grids copied into that copy after verifying their byte size and SHA-256.

For each grid `G`, the configuration `minus_G` is rebuilt from scratch: the same base directory plus all pinned grids, then `G` is deleted from the copy. The base directory and download cache are never modified.

Each configuration runs in a fresh worker subprocess (`python -m gridabsent.worker`) with:

- `PROJ_DATA=<copy>` and `PROJ_LIB=<copy>` set in the environment;
- `PROJ_NETWORK=OFF` so PROJ cannot fetch missing grids;
- an explicit `pyproj.datadir.set_data_dir(<copy>)` call before any transformation.

The explicit call is necessary because pyproj's `pyproj.datadir.get_data_dir()` prefers the wheel-bundled internal `proj_dir` over the `PROJ_DATA` environment variable whenever that directory exists. Relying on `PROJ_DATA` alone silently kept pyproj on the bundled directory in our tests (`tests/test_grids.py::test_pyproj_prefers_bundled_dir_over_proj_data_env_until_set_data_dir`). The worker verifies all of the following before transforming and fails hard if any check is false:

- `Path(pyproj.datadir.get_data_dir()).resolve()` equals the isolated copy;
- `PROJ_DATA` and `PROJ_LIB` in the process environment resolve to the copy;
- `pyproj.network.is_network_enabled()` is `False`;
- every expected-present grid file exists in the copy and every expected-absent file does not.

The isolation probe result is stored verbatim per configuration under `configs` and `isolation` in `reports/summary.json`. No code path in `scan`, `sensitivity`, the worker or `report` downloads anything; only `download` / `experiments/run_gridabsent.py --download` performs network I/O, into `.runtime/real-grids/cache` (git-ignored).

**Network statement.** "Offline during experiments" means PROJ network access is disabled (`PROJ_NETWORK=OFF`, verified `network_enabled=False`) and the experiment code reads only the verified local cache. We did not run experiments inside a separate network namespace or container; a live test monkeypatches `urllib.request.urlopen` to raise and confirms a full sensitivity run still succeeds.

## 2. Grid catalogue

Two official grids from the PROJ CDN (<https://cdn.proj.org/>) are pinned by URL, byte size and SHA-256 in `src/gridabsent/grids.py`:

| ID | File | Bytes | SHA-256 | Role |
|---|---|---:|---|---|
| `uk_ostn15` | `uk_os_OSTN15_NTv2_OSGBtoETRS.tif` | 3,035,814 | `5d6ed64d2119952c4c559fa1fccbc594b6520fc3ec3ef2fc10be13202c4384fa` | OSGB36 (EPSG:4277) ↔ ETRS89 (EPSG:4258), used by EPSG:7709 / 7710 |
| `us_nadcon_us` | `us_noaa_conus.tif` | 173,029 | `44611d823c48e5347500ee6afe40ff33d2b88cf817bf59f705ed4a4c3bd687d7` | NAD27 (EPSG:4267) → NAD83 (EPSG:4269), used by EPSG:1241 / 15851 |

Sizes were checked before download (3.0 MB and 0.17 MB), so both complete official grids are used; no subset was necessary. Licences are documented in the README and embedded in `reports/summary.json` / `dependency-manifest.json`: Public Domain for the NOAA NADCON grid; 2-Clause BSD per PROJ-data's `uk_os_README.txt` for the converted OS grid (upstream OS OSTN15 is published under the Open Government Licence v3.0), with OS Crown copyright attribution. The grids are never committed to git.

The grid raster envelope is parsed from the GeoTIFF tags (`ImageWidth` 256, `ImageLength` 257, `ModelPixelScaleTag` 33550, `ModelTiepointTag` 33922) by a small dependency-free reader in `grids.py`:

- `uk_os_OSTN15_NTv2_OSGBtoETRS.tif`: 661 × 1441 cells, 1′ lon × 0.5′ lat, envelope lon [-9.0, 2.016667], lat [48.991667, 61.0].
- `us_noaa_conus.tif`: 273 × 121 cells, 0.25° × 0.25°, envelope lon [-131.0, -62.75], lat [19.75, 50.0].

This envelope is the raster rectangle; valid sub-areas inside the raster are enforced by PROJ (points outside valid coverage or area of use can fall back to a no-op). All sampled points were verified to be inside the envelope and to succeed in the baseline using the expected grid.

## 3. Regions and CRS pairs

We define four regions and 26 distinct CRS pairs (source → target) that legitimately depend on one of the two grids. No pair was included unless the baseline chosen pipeline referenced the expected grid filename at every sampled point.

| Region | Grid | Pairs | Sampling CRS | Nominal bbox (lon_min, lat_min, lon_max, lat_max) |
|---|---|---:|---|---|
| Great Britain | `uk_ostn15` | 7 | EPSG:4277 / 4326 / 4258 (geographic sources) | (-7.2, 49.95, 1.4, 58.4) |
| US West | `us_nadcon_us` | 6 | EPSG:4267 / 4326 | (-124.0, 32.5, -114.0, 48.5) |
| US Central | `us_nadcon_us` | 7 | EPSG:4267 / 4269 | (-114.0, 29.0, -90.0, 48.0) |
| US East | `us_nadcon_us` | 6 | EPSG:4267 | (-89.5, 25.0, -67.5, 47.0) |

Selection rules:

- **Direct and inverse directions.** Geographic and projected pairs are included in both directions where meaningful (e.g. 4277→4258 and 4258→4277; 27700→4326 and 4326→27700; 4267→4326 and 4326→4267; 26915→4267).
- **Derived projected CRSs.** State Plane and UTM source/targets inherit the grid dependency through the datum change (e.g. EPSG:26743 NAD27 / California zone III → EPSG:2227 NAD83 / California zone 3 (ftUS); EPSG:26719 → EPSG:26919; EPSG:27700 → EPSG:25830). Pairs that looked related but do not change datum (e.g. EPSG:4277 → EPSG:27700) were checked and excluded because they do not invoke a grid shift.
- **Area-of-use-aware bounding boxes.** Each scenario has a bbox in lon/lat degrees of its `sample_crs`. For projected sources, `sample_crs` is the geographic CRS of the *same datum* as the source (e.g. EPSG:4277 for EPSG:27700, EPSG:4267 for NAD27 projected CRSs, EPSG:4269 for EPSG:26915), so sample points are projected into the source CRS by a pure map projection with no datum-shift grid. Scenario bboxes are subsets of their region bbox; for UTM 30N (EPSG:25830) the bbox is restricted to lon ≤ -0.15°, and state-plane scenarios use their zone extents (e.g. California zone 3, New York Long Island, Texas Central, Colorado North, Illinois East, Florida East). The worker records the sampling projection pipeline, and both tests and the worker assert that it contains no `grids=` parameter.

## 4. Sample point generation

For every scenario, 8 points are generated deterministically from the SHA-256 of the scenario ID (`src/gridabsent/sampling.py`):

- **4 interior points**: a 2 × 2 jittered grid over the bbox (one uniform draw per cell with a 12% cell margin, avoiding cell edges). 104 interior points in total.
- **4 near-boundary points**: one each on the west, east, south and north edges, placed `inset_deg = 0.02°` (~1.5–2.2 km) inside the bbox edge and uniformly positioned along the other axis. 104 near-boundary points in total.

This yields 26 × 8 = **208 sample points**. Points are not filtered by a land mask; some fall in coastal water (e.g. around Great Britain or the Gulf/Atlantic coast). The regional bboxes approach the grids' useful coverage (US west coast at -124°, US east at -67.6°, western/northern Great Britain), and every point was confirmed inside the grid raster envelope and transformed by the grid in the baseline.

## 5. Running transformations and capturing evidence

Inside the worker, for each scenario:

1. **Sampling projection.** If `sample_crs != source_crs`, transform the 8 sample lon/lat points with `Transformer.from_crs(sample_crs, source_crs, always_xy=True)` and `errcheck=True`. Record the pipeline once via `Transformer.get_last_used_operation().definition`; reject any pipeline containing `grids=`.
2. **Default application transform.** Create `Transformer.from_crs(source_crs, target_crs, always_xy=True)` — the standard call an application makes — and transform each point with `errcheck=True` inside `warnings.catch_warnings(record=True)`. For every point record status (`ok`/`error`), target x/y, error text if any, warnings, and the exact PROJ pipeline string returned by `Transformer.get_last_used_operation().definition` after the transform (note: in pyproj 3.8 the lazy transformer's `.description` stays `"unavailable until proj_trans is called"`, so the last-used pipeline is the reliable evidence).
3. **Availability diagnostics.** Separately create `TransformerGroup(source_crs, target_crs, always_xy=True)` with warnings captured; record `best_available`, counts of available transformers and unavailable operations, warning text, and for every unavailable operation that references either tracked grid: operation name, accuracy, method, area of use, and each grid's `short_name` and `available` flag. The group is diagnostic only; it does not alter the default transform above.

No `allow_ballpark`, `only_best` or operation-restriction flags are used: the experiment measures what default pyproj returns.

## 6. Displacement metric

Displacement is measured in metres between baseline and perturbed results for the same point:

1. For projected targets (EPSG:27700, 2227, 25830, 3857, 2691x, 32139, 2263, 26958, 26971), both baseline and perturbed target coordinates are inverse-projected to the target's geodetic CRS (`crs.geodetic_crs`, same datum) with `Transformer.from_crs(target, geodetic, always_xy=True)`. This projection is purely geometric and grid-free; the code raises if its last-used pipeline contains `grids=`. Geographic targets are already lon/lat.
2. Geodesic distance is computed with `pyproj.Geod` on the target's ellipsoid (`a`, `rf` from `pyproj.CRS(target).ellipsoid`; GRS80 for ETRS89/NAD83 targets, WGS84 for WGS84 targets) using `geod.inv(lon1, lat1, lon2, lat2)`.
3. Per point: `unchanged` if displacement ≤ `epsilon = 1e-6 m`, else `shifted`; perturbed failures are `failed`; baseline failures are `baseline_error`. Per removal row, displacement statistics (min, mean, p95 with linear interpolation, max) are over finite displaced points.

All 208 baseline points and all 416 perturbed point computations succeeded in v0.1.0; there were no failed rows.

## 7. Classification, materiality, explanations, tolerance gate

Each (CRS pair × removed grid) row is classified by these deterministic rules (`src/gridabsent/classify.py`):

| Outcome | Condition | Material? |
|---|---|---|
| `failed` | any point failed or did not produce a finite result after removal (or baseline error) | always `true` |
| `unused` | baseline pipeline did not reference the removed grid, pipeline unchanged, max displacement ≤ epsilon | `false` |
| `unexpected_change` | grid not used by baseline yet pipeline or coordinates changed | `max_disp > tolerance` |
| `identical` | grid used by baseline, pipeline unchanged, max displacement ≤ epsilon | `false` |
| `shifted_fallback` | grid used by baseline, pipeline changed, finite coordinates | `max_disp > tolerance` |
| `shifted_same_operation` | grid used by baseline, pipeline unchanged, finite displacement > epsilon | `max_disp > tolerance` |

`grid_dependent` is true when any baseline pipeline's `grids=` list contains the removed filename. Default tolerance is **1.0 m**; it is configurable in `sensitivity`, `report` and `rescore_results`. `report` rescores the stored raw point displacements at the requested tolerance without rerunning PROJ.

Every row receives a deterministic explanation string built from the evidence:

- baseline pipeline description (`hgridshift(<grid>)`, `helmert(...)`, `inv helmert(...)`, `noop`, etc.);
- the removed filename and, when `TransformerGroup` exposes them, the unavailable operation names referencing the removed grid;
- the selected fallback pipeline description and the max/mean displacement versus tolerance;
- or an explicit negative-control sentence for `unused` rows.

## 8. Reports, dependency manifest and CI gate

`write_reports` produces (all deterministically byte-for-byte on rerun):

- `summary.json` — scored results, environment, grid metadata/coverage, isolation probes, per-pair points/pipelines/diagnostics/explanations, summary aggregates.
- `displacement.csv` — one row per pair × removed grid with operations, pipelines, counts, stats, tolerance, explanation.
- `dependency-manifest.json` — per grid: severity (`material` if any row material/failed, `minor` if grid-dependent but within tolerance, `none`), required pairs with baseline/fallback operations and unavailable operations, peak displacement, recommended action, tolerance gate result, and notes.
- `displacement.geojson` — baseline features and grid-dependent perturbed features (Point, target-geodetic lon/lat degrees) with displacement/outcome/pipeline properties.
- `displacement-map.html` — self-contained offline HTML with embedded JSON, inline CSS/JS, four region panels, grid-removal switch, clickable point detail, and dependency table. A test asserts no `http://`, `https://`, `src=`, `href=` or `<link>`.

Exit codes: `report` exits `1` when any row is material at the chosen tolerance (or any failure occurred), `0` when within tolerance (or with `--no-gate`); `sensitivity --gate` applies the same gate; missing/invalid inputs return `2`. The checked-in 1.0 m gate intentionally fails (26 material rows), demonstrating the CI use case: a deployment missing either grid would violate the tolerance. With `--tolerance-m 100` the gate passes (rows remain grid-dependent `shifted_fallback`, material = false; manifest severity becomes `minor`).

## 9. Pre-registered gate and two fresh container builds

Under the workspace gate protocol, locally checkable success and kill criteria
from the proposal are pre-registered in `GATE.md` (no external adoption or
maintainer-acceptance clauses):

- **S1:** >=20 distinct grid-dependent CRS pairs across >=4 regions, all baseline
  points succeeding via the expected grid.
- **S2:** >=5 grid-removal configurations (pair × removed grid) with finite
  coordinates and max displacement > tolerance (1.0 m).
- **S3:** every material row explained via recorded baseline/post-removal
  pipelines or explicit failure, zero unexplained rows.
- **S4:** two independent fresh container builds produce identical classification
  rows and match checked-in `reports/summary.json`.
- **K1:** kill if >=80% of grid-dependent rows fail explicitly.
- **K2:** kill if installed PROJ CLI tools' `--help` or the pyproj API advertises
  equivalent automated removal/sensitivity/impact reporting.
- **K3:** kill if grid verification, licence metadata, isolation probes,
  network-off checks or baseline grid use fail.

`experiments/check_gate.py` (logic in `src/gridabsent/gate.py`) implements the
check. It verifies the pinned grid cache (size + SHA-256), loads the checked-in
`reports/summary.json`, then builds **two fresh container images** with
`docker build --no-cache -f docker/Dockerfile` from the digest-pinned
`python:3.13-slim` base image (installing `pyproj==3.8.0` and copying `src/`).
Each image runs the complete sensitivity experiment inside a container with
`docker run --rm --network none` and the verified cache mounted read-only at
`/grids`; containers therefore have kernel-level network isolation (no network
interface) in addition to `PROJ_NETWORK=OFF`. Each container also scans its own
environment for equivalent prior-art tooling (`projinfo`, `cs2cs`, `gie`,
pyproj API names). The two result trees are reduced to canonical classification
rows (pair/CRS identifiers, baseline and post-removal pipelines, outcome,
materiality, grid dependency, pipeline-change flag, counts, unavailable
operations, explanation text, point statuses/pipelines, displacements rounded to
1 mm and coordinates to 1e-6°) so that ~1e-10 m cross-CPU float noise cannot flip
a classification or rounded value. `reports/gate.json` records per-criterion
`{id, description, threshold, observed, passed}`, kill criteria
`{id, description, observed, triggered}`, `all_success_passed`, `kill_triggered`,
`gate_passed`, signatures and Docker/base-image identifiers; it contains no
timestamps or host paths and is byte-deterministic across reruns. CI's live job
runs `check_gate.py` and `git diff --exit-code -- reports/gate.json` to verify
freshness. Gate result for this snapshot: **passed** (S1–S4 pass, K1–K3 not
triggered); see `reports/gate.json`.

## 10. Determinism and validation

- Sampling uses SHA-256-seeded `random.Random` and fixed rounding, no time or machine state.
- Each configuration rebuilds its PROJ_DATA copy from scratch; results contain no absolute paths, timestamps or durations.
- Reports sort JSON keys and use LF line endings.
- Offline tests (107 test cases in `tests/` excluding live markers) cover sampling properties, catalogue invariants and grid-free sampling frames, classification/explanation/gate logic, manifest aggregation, report/GeoJSON/HTML generation and determinism, TIFF tag parsing, download cache/verification using fake responses, isolation helpers, CLI error paths, gate criteria/signature/kill-rule logic and consistency of checked-in `reports/gate.json` with `reports/summary.json`.
- Live tests (11 tests, `pytest -m live`) download/verify the pinned grids, assert TIFF extents, run baseline and full sensitivity experiments, check exact reference PROJ outputs for fixed points, verify isolation probes and grid-free metric conversion, compare two runs in fresh PROJ_DATA copies for byte-identical JSON, check every pair's explanation, verify checked-in reports and gate evidence against a fresh run (exact for classifications, pipelines, counts and strings; floats compared at 1e-7 because a GitHub Actions runner showed ~1e-10 m last-digit drift versus the generation host), confirm no network call happens during an experiment, and exercise the CLI end to end including gate exit codes.

## 11. Threats to validity and limitations

- **Baseline relativity.** Displacement measures disagreement with the baseline's chosen operation, not absolute error against survey truth. The baseline is itself a minimal deployment: the pyproj wheel contains no grids, and PROJ 9.8.1's `TransformerGroup` already reports `best_available=False` for 17 of 26 pairs because higher-priority grids (notably `us_noaa_nadcon5_nad27_nad83_1986_conus.tif` and state/regional grids) are absent. A production deployment with those grids would pick different baseline and fallback operations.
- **Finite fallback dominates; failures were not triggered.** Default pyproj never raised; only `TransformerGroup` warnings/unavailable operations reveal missing grids unless the caller opts into stricter checks. Cases where PROJ would raise an explicit error were not observed in this configuration.
- **Fallback can be point-dependent.** In four US pairs, PROJ's lazy transformer chose two different fallback Helmert definitions for different points in the same bbox. The CSV/model records all selected pipelines per row and the HTML displays them.
- **Missing unavailable-op metadata in one pair.** `us-nad27-to-nad83-2011` does not list a grid-referencing unavailable operation, so its explanation relies on the selected-pipeline change and the baseline's missing-grid warning.
- **Sampling and metric approximations.** Bbox sampling is not land-masked; boundary points are inset from scenario bbox edges rather than derived from grid raster valid-data masks; metric conversion uses the target ellipsoid with no height component (2D transformations only); GRS80/WGS84 ellipsoid mismatch is neglected at millimetre scale.
- **Pinned scope.** Only PROJ 9.8.1 / pyproj 3.8.0 and two grids were tested. Different PROJ databases choose different operations and fallback parameters. Gate checks build ephemeral containers from `docker/Dockerfile` (digest-pinned base image + `pyproj==3.8.0`) but no image is published to a registry; no PyPI package was published and no upstream issues/PRs were filed.
