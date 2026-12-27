"""Offline CLI tests: argument handling, error paths and tolerance-based exit codes."""

from __future__ import annotations

import json

import pytest

from gridabsent import __version__
from gridabsent.cli import build_parser, main


def _write_results(tmp_path, results) -> str:
    path = tmp_path / "results.json"
    path.write_text(json.dumps(results), encoding="utf-8")
    return str(path)


def test_version_flag(capsys):
    with pytest.raises(SystemExit) as excinfo:
        main(["--version"])
    assert excinfo.value.code == 0
    assert f"gridabsent {__version__}" in capsys.readouterr().out


def test_parser_requires_subcommand(capsys):
    with pytest.raises(SystemExit) as excinfo:
        build_parser().parse_args([])
    assert excinfo.value.code == 2
    assert "usage:" in capsys.readouterr().err.lower()


def test_report_missing_results_file_returns_2(tmp_path, capsys):
    code = main(
        [
            "report",
            "--results",
            str(tmp_path / "missing.json"),
            "--out-dir",
            str(tmp_path / "reports"),
        ]
    )
    assert code == 2
    assert "results file not found" in capsys.readouterr().err
    assert not (tmp_path / "reports").exists()


def test_report_accepts_only_sensitivity_results(tmp_path, capsys):
    scan_path = _write_results(tmp_path, {"kind": "scan", "pairs": []})
    code = main(["report", "--results", scan_path, "--out-dir", str(tmp_path / "reports")])
    assert code == 2
    assert "not sensitivity results" in capsys.readouterr().err


def test_report_gate_exit_codes_at_default_tolerance(tmp_path, synthetic_results, capsys):
    results_path = _write_results(tmp_path, synthetic_results)
    out_dir = tmp_path / "reports"
    code = main(["report", "--results", results_path, "--out-dir", str(out_dir)])
    assert code == 1
    err = capsys.readouterr().err
    assert "tolerance gate: FAIL" in err
    assert "VIOLATION gb-osgb36-to-etrs89" in err
    assert "VIOLATION us-nad27-to-nad83" in err
    assert (out_dir / "summary.json").is_file()
    assert (out_dir / "displacement-map.html").is_file()

    code_no_gate = main(
        ["report", "--results", results_path, "--out-dir", str(tmp_path / "reports2"), "--no-gate"]
    )
    assert code_no_gate == 0
    assert "tolerance gate: FAIL" in capsys.readouterr().err


def test_report_gate_passes_when_tolerance_is_relaxed(tmp_path, synthetic_results, capsys):
    results_path = _write_results(tmp_path, synthetic_results)
    out_dir = tmp_path / "reports"
    code = main(
        ["report", "--results", results_path, "--out-dir", str(out_dir), "--tolerance-m", "5.0"]
    )
    assert code == 0
    out = capsys.readouterr().out
    assert "tolerance gate: PASS at 5 m" in out
    summary = json.loads((out_dir / "summary.json").read_text())
    assert summary["scoring"]["tolerance_m"] == 5.0
    assert summary["summary"]["n_material_rows"] == 0
    manifest = json.loads((out_dir / "dependency-manifest.json").read_text())
    assert manifest["tolerance_gate"]["exit_code"] == 0


def test_report_gate_still_fails_on_failures_at_huge_tolerance(tmp_path, synthetic_factory, capsys):
    results_path = _write_results(tmp_path, synthetic_factory(failed=True))
    code = main(
        [
            "report",
            "--results",
            results_path,
            "--out-dir",
            str(tmp_path / "reports"),
            "--tolerance-m",
            "1000",
        ]
    )
    assert code == 1
    err = capsys.readouterr().err
    assert "outcome=failed" in err


def test_scan_and_sensitivity_without_cache_fail_cleanly_without_network(tmp_path, capsys):
    empty_runtime = tmp_path / "runtime"
    code_scan = main(
        [
            "scan",
            "--runtime-dir",
            str(empty_runtime),
            "--cache-dir",
            str(tmp_path / "empty-cache"),
        ]
    )
    assert code_scan == 2
    assert "Missing grid file" in capsys.readouterr().err

    code_sensitivity = main(
        [
            "sensitivity",
            "--runtime-dir",
            str(empty_runtime),
            "--cache-dir",
            str(tmp_path / "empty-cache"),
        ]
    )
    assert code_sensitivity == 2
    assert "Missing grid file" in capsys.readouterr().err
    assert not (empty_runtime / "results.json").exists()


def test_download_rejects_unknown_grid_and_empty_grid_list(tmp_path, capsys):
    code = main(["download", "--cache-dir", str(tmp_path / "cache"), "--grids", "unknown_grid"])
    assert code == 2
    assert "Unknown grid id" in capsys.readouterr().err
    code_empty = main(["download", "--cache-dir", str(tmp_path / "cache"), "--grids", ","])
    assert code_empty == 2
    assert "--grids must name at least one grid id" in capsys.readouterr().err
