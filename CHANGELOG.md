# Changelog

All notable changes to `gridabsent` are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [0.1.0] - 2026-12-27

First public release: empirical missing-grid sensitivity scan, CLI, reports and
checked-in evidence.

### Added

- **Pinned grid catalogue** (`gridabsent.grids`): `uk_os_OSTN15_NTv2_OSGBtoETRS.tif`
  (3,035,814 bytes) and `us_noaa_conus.tif` (173,029 bytes) from
  `https://cdn.proj.org/`, with pinned URL, byte size, SHA-256, documented licences
  and attribution; cache download/verification into ignored `.runtime/`.
- **Isolated offline PROJ_DATA copies**: fresh copy of pyproj's bundled PROJ data
  directory + selected grids per configuration, one grid removed at a time, worker
  subprocess with `PROJ_DATA`/`PROJ_LIB`, `PROJ_NETWORK=OFF` and verified
  `pyproj.datadir.set_data_dir(copy)` probe.
- **Scenario catalogue**: 4 regions (Great Britain, US West, US Central, US East)
  and 26 grid-dependent CRS pairs covering OSGB36/ETRS89/WGS84/BNG/Web Mercator/UTM
  and NAD27/NAD83/NAD83(2011)/WGS84/UTM/State Plane pairs, with grid-free sampling
  frames and coverage-checked bounding boxes.
- **Deterministic sampling**: 4 jittered interior + 4 near-boundary (0.02° inset)
  points per pair, SHA-256 seeded (208 points total).
- **Experiment engine and worker**: baseline + each single-grid removal; records
  chosen PROJ pipelines, per-point status/errors, warnings, `TransformerGroup`
  availability diagnostics, and geodesic displacement in metres on the target
  ellipsoid after grid-free inverse projection.
- **Classification and dependency manifest**: `shifted_fallback`,
  `shifted_same_operation`, `identical`, `failed`, `unused`, `unexpected_change`;
  materiality at configurable tolerance (default 1.0 m); evidence-based
  explanations; per-grid/per-region summaries; deployment dependency manifest with
  severity, required pairs, recommended action and tolerance gate.
- **Reports**: `summary.json`, `displacement.csv`, `dependency-manifest.json`,
  `displacement.geojson` and self-contained offline `displacement-map.html`.
- **CLI** (`gridabsent`): `download`, `scan`, `sensitivity` (`--gate`), `report`
  (gate on by default, `--no-gate`, `--tolerance-m`), tolerance-based exit codes.
- **Checked-in evidence** (`reports/`) and narrative `reports/findings.md`:
  - 26 / 26 grid-dependent rows finite `shifted_fallback`, 26 / 26 > 1 m (1.835 m –
    18.639 m, mean of pair maxima 6.372 m), 0 failures; 26 / 26 negative controls
    unchanged; all material differences explained;
  - max 5.305 m for UK OSTN15 (7 pairs), max 18.639 m for US CONUS (19 pairs);
  - documented nuances: baseline `best_available=False` for 17/26 pairs (no NADCON5
    rasters in pyproj wheel), point-dependent fallback Helmert choice in 4 US pairs,
    and no named unavailable operation for `us-nad27-to-nad83-2011`.
- **Tests**: 107 offline cases (sampling, scenarios, classification, manifest,
  reports/HTML, grid integrity/TIFF/isolation, CLI, gate criteria/signature/
  kill-rule logic and checked-in `gate.json` consistency) and 11 live tests
  (pinned downloads/extents, scan, full sensitivity, isolation probes, exact
  reference values, no-network experiment, deterministic rerun, checked-in
  reports and gate evidence vs fresh run, CLI end-to-end with gate exit codes).
- **CI** (`.github/workflows/ci.yml`): `offline` (ruff, 107 offline tests,
  `uv build`) and `live` (download pinned grids, 11 live tests, gate check with
  two fresh Docker builds + `reports/gate.json` freshness diff, regenerate and
  compare key totals) jobs on `ubuntu-latest`.
- **Pre-registered gate** (GATE_PROTOCOL.md v2): `GATE.md` with local success
  criteria S1–S4 and kill criteria K1–K3 (no external adoption/maintainer
  clauses); `experiments/check_gate.py` + `src/gridabsent/gate.py` compute
  `reports/gate.json` from real execution (two independent `docker build --no-cache`
  builds of digest-pinned `docker/Dockerfile`, full experiment run twice under
  `docker run --network none` with cache mounted read-only, tooling scan inside
  the container, checked-in evidence comparison). Gate result: **`gate_passed:
  true`** (S1 26 pairs/4 regions/208 baseline points; S2 26 finite material
  configurations 1.835–18.639 m; S3 26/26 material rows explained, 0 unexplained;
  S4 52/52 rows identical across both fresh container builds and checked-in
  summary, signature `2aa0023e…d60f1e`; K1–K3 not triggered). CI live job reruns
  the gate check and verifies `git diff --exit-code -- reports/gate.json`.
- **Documentation**: `README.md` (with gate result table), `AGENTS.md`,
  `CHANGELOG.md`, `GATE.md`, `docs/methodology.md`, `reports/findings.md`,
  Apache-2.0 `LICENSE`, `docker/Dockerfile`, `.dockerignore`, `uv.lock`,
  `pyproject.toml`.

### Known limitations

- Displacement is disagreement against the pinned deployment baseline, not
  absolute surveying accuracy; baseline lacks higher-priority NADCON5 grids.
- Bounded scope: 2 grids, 26 CRS pairs, 4 regions, 8 points/pair, PROJ 9.8.1 /
  pyproj 3.8.0; sampling is not land-masked; 2D metric only.
- No PyPI publication, no registry-published Docker image (the repo only carries
  `docker/Dockerfile` for gate container builds) and no upstream issue/PR filing
  in this release.

[0.1.0]: https://github.com/openbenchwork/gridabsent/releases/tag/v0.1.0
