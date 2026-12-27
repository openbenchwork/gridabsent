#!/usr/bin/env python3
"""Regenerate the checked-in gridabsent reports deterministically.

Usage:
    uv run python experiments/run_gridabsent.py --download
    uv run python experiments/run_gridabsent.py --cache-dir .runtime/real-grids/cache

Without ``--download`` the script never touches the network: it only uses the
pinned grids already present in the cache (size + SHA-256 verified).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from gridabsent.engine import (  # noqa: E402
    DEFAULT_RUNTIME_DIR,
    download_grids,
    resolve_dirs,
    run_scan,
    run_sensitivity,
)
from gridabsent.report import write_reports  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--download", action="store_true", help="Download and verify pinned grids if missing")
    parser.add_argument("--runtime-dir", default=str(DEFAULT_RUNTIME_DIR), help="Runtime/cache parent directory")
    parser.add_argument("--cache-dir", default=None, help="Grid cache directory (default: <runtime-dir>/cache)")
    parser.add_argument("--reports-dir", default=str(ROOT / "reports"), help="Directory for generated reports")
    parser.add_argument("--tolerance-m", type=float, default=1.0, help="Displacement tolerance in metres")
    parser.add_argument("--n-interior", type=int, default=4)
    parser.add_argument("--n-boundary", type=int, default=4)
    parser.add_argument("--inset-deg", type=float, default=0.02)
    args = parser.parse_args(argv)

    runtime, cache = resolve_dirs(args.runtime_dir, args.cache_dir)
    started = time.monotonic()
    if args.download:
        records = download_grids(cache)
        for record in records:
            print(f"verified {record['filename']} {record['size_bytes']} bytes sha256={record['sha256']}")
    else:
        print(f"using verified grid cache only (no network): {cache}")

    scan = run_scan(
        runtime_dir=runtime,
        cache_dir=cache,
        n_interior=args.n_interior,
        n_boundary=args.n_boundary,
        inset_deg=args.inset_deg,
    )
    scan_path = runtime / "scan.json"
    scan_path.parent.mkdir(parents=True, exist_ok=True)
    scan_path.write_text(json.dumps(scan, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(
        f"scan: {scan['summary']['n_pairs_using_expected_grid']}/{scan['summary']['n_pairs']} pairs use the expected grid "
        f"({scan['summary']['n_baseline_ok_points']}/{scan['summary']['n_point_samples']} points ok)"
    )

    results = run_sensitivity(
        runtime_dir=runtime,
        cache_dir=cache,
        n_interior=args.n_interior,
        n_boundary=args.n_boundary,
        inset_deg=args.inset_deg,
        tolerance_m=args.tolerance_m,
    )
    results_path = runtime / "results.json"
    results_path.write_text(json.dumps(results, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    paths = write_reports(results, args.reports_dir)
    summary = results["summary"]
    print(
        f"sensitivity: {summary['n_pairs']} pairs, {summary['n_point_samples']} samples, "
        f"{summary['n_grid_dependent_rows']} grid-dependent rows, {summary['n_material_rows']} material rows, "
        f"max displacement {summary['max_displacement_m']:.3f} m"
    )
    print(
        "outcomes: " + ", ".join(f"{k}={v}" for k, v in summary["outcome_counts"].items() if v)
    )
    print(f"all material differences explained: {summary['all_material_differences_explained']}")
    for name, path in paths.items():
        print(f"wrote {name}: {path}")
    print(f"done in {time.monotonic() - started:.1f}s (results: {results_path})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
