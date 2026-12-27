# GATE.md — pre-registered evaluation criteria for gridabsent

Project: **gridabsent** (batch-03-codex #4). Protocol: `proposals/GATE_PROTOCOL.md`
(gate-first v2; retroactively applied to this earlier-batch project). Source of
criteria: proposal success/kill criteria, restricted to locally checkable
artifacts and real tool runs. No criterion below depends on external humans,
maintainers, upstream PRs/issues, stars, downloads or third-party adoption;
distribution/adoption items are post-release only.

**Automated check command:** `uv run python experiments/check_gate.py`
(requires Docker, the verified pinned grid cache in `.runtime/real-grids/cache`,
and checked-in `reports/summary.json`). It writes `reports/gate.json` from two
fresh container builds plus checked-in evidence; no observed value is hardcoded.

**Decision rule:** `gate_passed = all_success_passed AND NOT kill_triggered`.
If `gate_passed` is false or any kill criterion triggers, this project must not
be released/counted (existing public artifacts are reported for archive/fix).

## Success criteria

### S1 — `S1_grid_dependent_pairs`

- **Description:** Evaluate at least 20 distinct grid-dependent CRS pairs across
  at least four geographic regions, with every baseline point succeeding via the
  expected grid.
- **Proposal source:** "Evaluate at least 20 CRS pairs across four geographic
  regions."
- **Threshold:** `n_pairs >= 20 AND n_regions >= 4 AND
  n_pairs_using_expected_grid_all_points == n_pairs` (all baseline points `ok`
  and their recorded PROJ pipeline references the scenario's pinned grid).
- **Evidence:** fresh sensitivity run inside container build A
  (`pairs`, `baseline.pipelines`, `baseline.points`); checked-in
  `reports/summary.json` must have the same classification signature (S4).

### S2 — `S2_finite_material_shifts`

- **Description:** Demonstrate at least five grid-removal configurations
  (CRS pair × removed grid) returning finite coordinates materially displaced.
- **Proposal source:** "Demonstrate five configurations returning materially
  different finite coordinates after grid removal."
- **Threshold:** `n_finite_material_configurations >= 5`, where a configuration
  counts only if `grid_dependent == true`, `outcome` is `shifted_fallback` or
  `shifted_same_operation`, `n_ok == n_points`, `n_failed == 0`, and
  `max_displacement_m > tolerance_m` (stored tolerance 1.0 m). Negative-control
  rows (unrelated grid removed) are reported for context but do not count.
- **Evidence:** fresh sensitivity run inside container build A (`pairs[].removals`).

### S3 — `S3_all_differences_explained`

- **Description:** Explain every confirmed (material) difference through
  recorded selected-operation metadata or explicit failure, with zero
  unexplained material rows.
- **Proposal source:** "Explain every confirmed difference through
  selected-operation metadata or explicit failure."
- **Threshold:** `n_material_rows > 0 AND
  n_material_rows_explained == n_material_rows AND
  n_unexplained_material_rows == 0 AND summary.unexplained_material_rows == []`.
  A material row is explained when its generated `explanation` is non-empty and
  names the removed grid filename, baseline pipelines are recorded, and either
  (a) it is an explicit failure (`outcome == failed`, `n_failed > 0`), or
  (b) post-removal pipeline(s) are recorded (`shifted_fallback` with
  `pipeline_changed == true`, or `shifted_same_operation`). The number of rows
  that additionally name an unavailable operation is reported as observed
  context, not required by the proposal wording.
- **Evidence:** fresh sensitivity run inside container build A
  (`explanation`, `pipelines`, `baseline.pipelines`, `unavailable_operations`).

### S4 — `S4_two_fresh_container_builds`

- **Description:** Reproduce identical classifications across two fresh
  container builds and against the checked-in `reports/summary.json`.
- **Proposal source:** "Reproduce identical classifications across two fresh
  container builds."
- **Threshold:** two independent fresh images built with
  `docker build --no-cache -f docker/Dockerfile` from the digest-pinned base
  image, each running the complete sensitivity experiment with
  `docker run --network none` and the verified cache mounted read-only, produce
  identical canonical classification rows for every pair × removal row
  (`n_rows_matching_between_fresh_builds == n_rows_compared >= 40`), and the
  checked-in `reports/summary.json` has the same classification signature
  (`checked_in_matches_fresh_build == true`). A canonical row includes pair/CRS
  identifiers, baseline and post-removal pipelines, outcome, materiality,
  grid-dependence, pipeline-change flag, point counts, unavailable operations,
  explanation text, per-point status/pipeline, and displacement values rounded
  to 1 mm (coords to 1e-6 deg) so cross-host last-digit float noise (~1e-10 m)
  cannot flip a classification or rounded value.
- **Evidence:** fresh container runs A and B plus checked-in
  `reports/summary.json`; SHA-256 signatures recorded in `reports/gate.json`.

## Kill criteria

### K1 — `K1_explicit_errors_dominate`

- **Description:** Almost every meaningful missing-grid case simply raises an
  explicit error under common configurations.
- **Locally detectable rule:** triggered if `n_grid_dependent_rows > 0` and the
  fraction of grid-dependent rows with `outcome == "failed"` (exception or
  non-finite result in the default `pyproj.Transformer.from_crs` path) is
  **>= 0.8** ("almost every" operationalized as at least 80%).
- **Observed source:** fresh container run A.

### K2 — `K2_prior_art_equivalent_tooling`

- **Description:** Existing PROJ tooling provides equivalent automated removal
  experiments and spatial impact reporting.
- **Locally detectable rule:** triggered if, in the pinned gate container,
  installed PROJ CLI tools (`projinfo`, `cs2cs`, `gie`) advertise per-grid
  removal / sensitivity / impact reporting in `--help` (regex
  `remove[\s_-]*grid|grid[\s_-]*remov|sensitivity|impact[\s_-]*report|grid[\s_-]*dependen`),
  or the installed pyproj public API exposes such a function (regex
  `remove_grid|grid_sensitiv|impact_report|grid_dependen`). The project's own
  implementation is not counted as prior art; prior-art discussion remains in
  README/findings for honest context.
- **Observed source:** tooling scan executed inside the pinned container
  (python:3.13-slim + pyproj 3.8.0); recorded under `kill_criteria[K2].observed`.

### K3 — `K3_licensing_or_isolation_blocks`

- **Description:** Grid licensing or environment isolation prevents
  reproducible public examples.
- **Locally detectable rule:** triggered if any of: pinned grid files fail
  size/SHA-256 verification (`grid_files_verified != expected_grids`), any grid
  metadata lacks licence/attribution/URL/SHA-256, any isolated `PROJ_DATA` probe
  in container run A is not `ok` or reports network enabled, any baseline point
  fails, or any pair's baseline points do not all use its expected grid.
- **Observed source:** host cache verification + fresh container run A
  (`grids`, `configs`/`isolation`, `pairs[].baseline`).

## Explicitly excluded from gate (post-release / honesty only)

- Publication on PyPI, a published Docker image, upstream pyproj/PROJ issues or
  PRs, maintainer acceptance, stars, downloads, or third-party adoption.
- Absolute surveying accuracy claims: the measured displacement is disagreement
  with the pinned deployment baseline, not ground truth. This is a limitation,
  not a gate criterion.

## Gate result

Generated by `uv run python experiments/check_gate.py` into
[`reports/gate.json`](reports/gate.json); CI live job reruns it and checks
`git diff --exit-code -- reports/gate.json` for freshness.

**Outcome: `gate_passed: true` (`all_success_passed: true`, `kill_triggered: false`).**

| ID | Threshold | Observed (from `reports/gate.json`) | Result |
|---|---|---|---|
| S1 | >=20 pairs, >=4 regions, all baseline points use expected grid | 26 pairs, 4 regions, 26/26 pairs (208/208 baseline points) use expected grid; 7 UK / 19 US pairs | **PASS** |
| S2 | >=5 finite material configurations (> 1.0 m tolerance) | 26/26 grid-dependent rows finite material (`shifted_fallback`), 0 failed, 26 controls `unused`; configuration max displacement 1.835–18.639 m | **PASS** |
| S3 | 100% material rows explained, 0 unexplained | 26/26 material rows explained, 0 unexplained, 25/26 with named unavailable operation | **PASS** |
| S4 | two fresh container builds identical + matches checked-in evidence | 2 fresh builds (`docker build --no-cache`, `--network none`), 52/52 rows matching, identical signature `2aa0023eaec5f74354928eed17c6640b6cbdf274c86799eab9a33cee02d60f1e` across builds A, B and checked-in `summary.json` | **PASS** |
| K1 | fraction failed >= 0.8 | 0/26 grid-dependent rows failed (`fraction_failed = 0.0`) | not triggered |
| K2 | equivalent prior tooling detected | `projinfo`/`cs2cs`/`gie` absent in pinned container; no matching pyproj API; `equivalent_tooling_detected = false` | not triggered |
| K3 | licensing/isolation failure | 2/2 grid files verified, licences documented, isolation probes ok, network disabled in all configs, baseline grid use complete | not triggered |
