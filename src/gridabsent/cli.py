"""Command-line interface: download, scan, sensitivity, report."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from gridabsent import __version__
from gridabsent.classify import DEFAULT_TOLERANCE_M, gate_violations, rescore_results
from gridabsent.engine import (
    DEFAULT_RUNTIME_DIR,
    download_grids,
    resolve_dirs,
    run_scan,
    run_sensitivity,
)
from gridabsent.grids import GridIntegrityError
from gridabsent.report import write_reports


def _parse_grids(value: str | None) -> list[str] | None:
    if value is None:
        return None
    items = [item.strip() for item in value.split(",") if item.strip()]
    if not items:
        raise ValueError("--grids must name at least one grid id")
    return items


def _non_negative_int(value: str) -> int:
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError("must be >= 0")
    return number


def _positive_float(value: str) -> float:
    number = float(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("must be > 0")
    return number


def _add_experiment_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--runtime-dir",
        default=str(DEFAULT_RUNTIME_DIR),
        help="Runtime directory for PROJ_DATA copies and work files (default: .runtime/real-grids)",
    )
    parser.add_argument(
        "--cache-dir",
        default=None,
        help="Grid cache directory (default: <runtime-dir>/cache). Must already contain verified pinned grids.",
    )
    parser.add_argument(
        "--grids",
        default=None,
        help="Comma-separated grid ids to install (default: all catalog grids)",
    )
    parser.add_argument("--n-interior", type=_non_negative_int, default=4, help="Interior points per CRS pair")
    parser.add_argument("--n-boundary", type=_non_negative_int, default=4, help="Near-boundary points per CRS pair")
    parser.add_argument("--inset-deg", type=_positive_float, default=0.02, help="Inset from bbox edges for boundary points")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gridabsent",
        description="Measure coordinate displacement when individual PROJ transformation grids are missing.",
    )
    parser.add_argument("--version", action="version", version=f"gridabsent {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    download = subparsers.add_parser(
        "download",
        help="Download pinned PROJ grids into the cache and verify size and SHA-256",
    )
    download.add_argument("--runtime-dir", default=str(DEFAULT_RUNTIME_DIR))
    download.add_argument("--cache-dir", default=None, help="Cache directory (default: <runtime-dir>/cache)")
    download.add_argument("--grids", default=None, help="Comma-separated grid ids (default: all)")
    download.add_argument("--force", action="store_true", help="Re-download even when a verified file exists")

    scan = subparsers.add_parser(
        "scan",
        help="Baseline-only scan: selected operations, grid usage and TransformerGroup diagnostics",
    )
    _add_experiment_args(scan)
    scan.add_argument(
        "--out",
        default=None,
        help="Output JSON path (default: <runtime-dir>/scan.json)",
    )

    sensitivity = subparsers.add_parser(
        "sensitivity",
        help="Run baseline and one-grid-removed experiments in isolated PROJ_DATA copies",
    )
    _add_experiment_args(sensitivity)
    sensitivity.add_argument(
        "--out",
        default=None,
        help="Output results JSON path (default: <runtime-dir>/results.json)",
    )
    sensitivity.add_argument(
        "--tolerance-m",
        type=_positive_float,
        default=DEFAULT_TOLERANCE_M,
        help=f"Displacement tolerance in metres used for materiality (default: {DEFAULT_TOLERANCE_M})",
    )
    sensitivity.add_argument(
        "--gate",
        action="store_true",
        help="Exit 1 when any removed grid causes a failure or displacement above --tolerance-m",
    )

    report = subparsers.add_parser(
        "report",
        help="Write JSON/CSV/Markdown-independent dependency manifest, GeoJSON and offline HTML from results JSON",
    )
    report.add_argument("--runtime-dir", default=str(DEFAULT_RUNTIME_DIR))
    report.add_argument(
        "--results",
        default=None,
        help="Sensitivity results JSON (default: <runtime-dir>/results.json)",
    )
    report.add_argument("--out-dir", default="reports", help="Directory for generated reports (default: reports)")
    report.add_argument(
        "--tolerance-m",
        type=_positive_float,
        default=DEFAULT_TOLERANCE_M,
        help=f"Displacement tolerance in metres used for materiality (default: {DEFAULT_TOLERANCE_M})",
    )
    report.add_argument(
        "--no-gate",
        action="store_true",
        help="Always exit 0 after writing reports, even when material differences exceed tolerance",
    )
    return parser


def _cmd_download(args: argparse.Namespace) -> int:
    runtime, cache = resolve_dirs(args.runtime_dir, args.cache_dir)
    records = download_grids(cache, _parse_grids(args.grids), force=args.force)
    for record in records:
        coverage = record["coverage"]
        print(
            f"verified {record['filename']} {record['size_bytes']} bytes sha256={record['sha256']} "
            f"coverage=[{coverage['lon_min']}, {coverage['lat_min']}, {coverage['lon_max']}, {coverage['lat_max']}]"
        )
        print(f"  transformation: {record['transformation']}")
        print(f"  licence: {record['licence']}")
    print(f"cache: {cache}")
    return 0


def _cmd_scan(args: argparse.Namespace) -> int:
    runtime, cache = resolve_dirs(args.runtime_dir, args.cache_dir)
    out = Path(args.out) if args.out else runtime / "scan.json"
    result = run_scan(
        runtime_dir=runtime,
        cache_dir=cache,
        grid_ids=_parse_grids(args.grids),
        n_interior=args.n_interior,
        n_boundary=args.n_boundary,
        inset_deg=args.inset_deg,
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    summary = result["summary"]
    print(
        f"scan: {summary['n_pairs']} CRS pairs, {summary['n_regions']} regions, "
        f"{summary['n_baseline_ok_points']}/{summary['n_point_samples']} baseline points ok"
    )
    print(
        f"baseline uses expected grid: {summary['n_pairs_using_expected_grid']}/{summary['n_pairs']} pairs "
        f"({', '.join(f'{k}={v}' for k, v in summary['pairs_using_expected_grid_by_grid'].items())})"
    )
    print(f"isolation ok: {result['isolation']['baseline']['ok']} | network enabled: {result['isolation']['baseline']['network_enabled']}")
    print(f"wrote {out}")
    return 0


def _print_violations(violations: list[dict]) -> None:
    for item in violations:
        displacement = item["max_displacement_m"]
        disp_text = f"{displacement:.3f} m" if displacement is not None else "n/a"
        print(
            f"  VIOLATION {item['pair_id']} [{item['grid_id']}] outcome={item['outcome']} "
            f"max_displacement={disp_text} tolerance={item['tolerance_m']:g} m",
            file=sys.stderr,
        )


def _cmd_sensitivity(args: argparse.Namespace) -> int:
    runtime, cache = resolve_dirs(args.runtime_dir, args.cache_dir)
    out = Path(args.out) if args.out else runtime / "results.json"
    result = run_sensitivity(
        runtime_dir=runtime,
        cache_dir=cache,
        grid_ids=_parse_grids(args.grids),
        n_interior=args.n_interior,
        n_boundary=args.n_boundary,
        inset_deg=args.inset_deg,
        tolerance_m=args.tolerance_m,
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    summary = result["summary"]
    print(
        f"sensitivity: {summary['n_pairs']} pairs, {summary['n_point_samples']} samples, "
        f"{summary['n_grid_dependent_rows']} grid-dependent rows, {summary['n_material_rows']} material rows "
        f"at {summary['tolerance_m']:g} m tolerance, max displacement {summary['max_displacement_m']:.3f} m"
    )
    print(
        "outcomes: "
        + ", ".join(f"{key}={value}" for key, value in summary["outcome_counts"].items() if value)
    )
    print(f"all material differences explained: {summary['all_material_differences_explained']}")
    print(f"wrote {out}")
    if args.gate:
        violations = gate_violations(result)
        if violations:
            print(f"tolerance gate failed: {len(violations)} material row(s) at {args.tolerance_m:g} m", file=sys.stderr)
            _print_violations(violations[:10])
            return 1
        print(f"tolerance gate passed at {args.tolerance_m:g} m")
    return 0


def _cmd_report(args: argparse.Namespace) -> int:
    runtime = Path(args.runtime_dir)
    results_path = Path(args.results) if args.results else runtime / "results.json"
    if not results_path.is_file():
        print(f"error: results file not found: {results_path} (run 'gridabsent sensitivity' first)", file=sys.stderr)
        return 2
    results = json.loads(results_path.read_text(encoding="utf-8"))
    if results.get("kind") != "sensitivity":
        print(f"error: {results_path} is not sensitivity results (kind={results.get('kind')!r})", file=sys.stderr)
        return 2
    scored = rescore_results(results, args.tolerance_m)
    paths = write_reports(scored, args.out_dir)
    summary = scored["summary"]
    print(
        f"report: {summary['n_pairs']} pairs, {summary['n_material_rows']} material row(s) at "
        f"{summary['tolerance_m']:g} m tolerance, max displacement {summary['max_displacement_m']:.3f} m"
    )
    for name, path in paths.items():
        print(f"  {name}: {path}")
    violations = gate_violations(scored)
    if violations:
        print(f"tolerance gate: FAIL ({len(violations)} material row(s) exceed {args.tolerance_m:g} m or failed)", file=sys.stderr)
        _print_violations(violations[:10])
        return 0 if args.no_gate else 1
    print(f"tolerance gate: PASS at {args.tolerance_m:g} m")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "download":
            return _cmd_download(args)
        if args.command == "scan":
            return _cmd_scan(args)
        if args.command == "sensitivity":
            return _cmd_sensitivity(args)
        if args.command == "report":
            return _cmd_report(args)
    except (GridIntegrityError, FileNotFoundError, KeyError, ValueError, RuntimeError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    parser.error(f"unknown command {args.command}")
    return 2
