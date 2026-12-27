#!/usr/bin/env python3
"""Automated pre-registered gate check for gridabsent (GATE.md -> reports/gate.json).

What it does, using real execution and checked-in evidence (no hardcoded outcomes):

1. Verifies the pinned grid files in the local cache (size + SHA-256).
2. Loads the checked-in ``reports/summary.json``.
3. Performs TWO independent fresh container builds of ``docker/Dockerfile``
   (``docker build --no-cache``, distinct tags) and runs the full sensitivity
   experiment inside each container with ``--network none`` and the verified
   grid cache mounted read-only. Each container also scans its environment for
   equivalent prior-art PROJ tooling.
4. Evaluates the success and kill criteria from GATE.md with
   ``gridabsent.gate.evaluate_gate`` and writes ``reports/gate.json``.

Exit code 0 only when gate_passed is true; 1 when the gate fails; 2 when
prerequisites (cache, Docker, checked-in summary) are missing.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from gridabsent.gate import evaluate_gate  # noqa: E402
from gridabsent.grids import (  # noqa: E402
    GRID_CATALOG,
    GridIntegrityError,
    cached_grid_path,
    resolve_grids,
    verify_grid_file,
)

DOCKERFILE = ROOT / "docker" / "Dockerfile"

CONTAINER_SCRIPT = r"""
import json
from gridabsent.engine import run_sensitivity
from gridabsent.gate import scan_tooling

res = run_sensitivity(runtime_dir="/tmp/gridabsent-runtime", cache_dir="/grids", tolerance_m=1.0)
payload = {"results": res, "tooling": scan_tooling()}
with open("/out/run.json", "w", encoding="utf-8") as handle:
    json.dump(payload, handle, sort_keys=True)
print(json.dumps({
    "n_pairs": res["summary"]["n_pairs"],
    "n_material_rows": res["summary"]["n_material_rows"],
    "outcome_counts": res["summary"]["outcome_counts"],
}))
"""


def parse_base_image(dockerfile: Path) -> str:
    for line in dockerfile.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.upper().startswith("FROM "):
            return stripped.split()[1]
    raise ValueError(f"No FROM line in {dockerfile}")


def _run_command(command: list[str], *, timeout: float, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        command,
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def build_and_run_container(
    *,
    tag: str,
    label: str,
    cache_dir: Path,
    work_dir: Path,
    dockerfile: Path,
    build_timeout: float,
    run_timeout: float,
) -> dict:
    """Build a fresh image with --no-cache and run the sensitivity experiment offline."""
    docker = shutil.which("docker")
    if docker is None:
        raise RuntimeError("docker executable not found on PATH")
    build = _run_command(
        [docker, "build", "--no-cache", "-f", str(dockerfile), "-t", tag, str(ROOT)],
        timeout=build_timeout,
    )
    if build.returncode != 0:
        raise RuntimeError(f"docker build failed for {label}: {build.stderr[-1500:] or build.stdout[-1500:]}")
    out_dir = work_dir / f"out-{label}"
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    out_dir.chmod(0o777)
    try:
        run = _run_command(
            [
                docker,
                "run",
                "--rm",
                "--network",
                "none",
                "-v",
                f"{cache_dir.resolve()}:/grids:ro",
                "-v",
                f"{out_dir.resolve()}:/out",
                tag,
                "python",
                "-c",
                CONTAINER_SCRIPT,
            ],
            timeout=run_timeout,
        )
        if run.returncode != 0:
            raise RuntimeError(f"docker run failed for {label}: {run.stderr[-1500:] or run.stdout[-1500:]}")
        payload = json.loads((out_dir / "run.json").read_text(encoding="utf-8"))
        if "results" not in payload or "tooling" not in payload:
            raise RuntimeError(f"container {label} produced unexpected output keys: {sorted(payload)}")
        return payload
    finally:
        _run_command([docker, "image", "rm", "-f", tag], timeout=60)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cache-dir", default=str(ROOT / ".runtime" / "real-grids" / "cache"))
    parser.add_argument("--runtime-dir", default=str(ROOT / ".runtime" / "gate"))
    parser.add_argument("--reports-dir", default=str(ROOT / "reports"))
    parser.add_argument("--out", default=None, help="Output gate JSON (default: <reports-dir>/gate.json)")
    parser.add_argument("--build-timeout", type=float, default=300.0)
    parser.add_argument("--run-timeout", type=float, default=180.0)
    args = parser.parse_args(argv)

    cache_dir = Path(args.cache_dir)
    runtime_dir = Path(args.runtime_dir)
    reports_dir = Path(args.reports_dir)
    out_path = Path(args.out) if args.out else reports_dir / "gate.json"

    # 1. Verify pinned grid cache (real files, size + SHA-256).
    try:
        specs = resolve_grids()
        for spec in specs:
            verify_grid_file(cached_grid_path(spec, cache_dir), spec)
    except (GridIntegrityError, OSError) as exc:
        print(f"error: pinned grid cache not ready ({exc}); run 'gridabsent download' first", file=sys.stderr)
        return 2
    grid_files_verified = len(specs)

    # 2. Checked-in evidence under evaluation.
    summary_path = reports_dir / "summary.json"
    if not summary_path.is_file():
        print(f"error: checked-in evidence not found: {summary_path}", file=sys.stderr)
        return 2
    checked_in = json.loads(summary_path.read_text(encoding="utf-8"))
    if checked_in.get("kind") != "sensitivity":
        print(f"error: {summary_path} is not sensitivity evidence", file=sys.stderr)
        return 2

    if not DOCKERFILE.is_file():
        print(f"error: missing {DOCKERFILE}", file=sys.stderr)
        return 2
    base_image = parse_base_image(DOCKERFILE)
    docker_info = {
        "dockerfile": "docker/Dockerfile",
        "base_image_digest": base_image,
        "n_fresh_builds": 0,
        "network_mode": "none",
    }

    work_dir = runtime_dir / "work"
    if work_dir.exists():
        shutil.rmtree(work_dir)
    work_dir.mkdir(parents=True)

    run_a = run_b = tooling_a = None
    try:
        payload_a = build_and_run_container(
            tag="gridabsent-gate:build-a",
            label="a",
            cache_dir=cache_dir,
            work_dir=work_dir,
            dockerfile=DOCKERFILE,
            build_timeout=args.build_timeout,
            run_timeout=args.run_timeout,
        )
        docker_info["n_fresh_builds"] = 1
        payload_b = build_and_run_container(
            tag="gridabsent-gate:build-b",
            label="b",
            cache_dir=cache_dir,
            work_dir=work_dir,
            dockerfile=DOCKERFILE,
            build_timeout=args.build_timeout,
            run_timeout=args.run_timeout,
        )
        docker_info["n_fresh_builds"] = 2
        run_a = payload_a["results"]
        run_b = payload_b["results"]
        tooling_a = payload_a["tooling"]
    except Exception as exc:  # container build/run failure is recorded as gate evidence, never hidden
        docker_info["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)

    gate = evaluate_gate(
        run_a=run_a,
        run_b=run_b,
        checked_in=checked_in,
        docker_info=docker_info,
        tooling=tooling_a,
        grid_files_verified=grid_files_verified,
        expected_grids=len(GRID_CATALOG),
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(gate, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    print(f"gate_passed: {gate['gate_passed']} (all_success_passed={gate['all_success_passed']}, kill_triggered={gate['kill_triggered']})")
    for criterion in gate["criteria"]:
        status = "PASS" if criterion["passed"] else "FAIL"
        print(f"  [{status}] {criterion['id']}: observed={json.dumps(criterion['observed'], sort_keys=True)}")
    for kill in gate["kill_criteria"]:
        status = "TRIGGERED" if kill["triggered"] else "not triggered"
        print(f"  [KILL {status}] {kill['id']}: observed={json.dumps(kill['observed'], sort_keys=True)}")
    print(f"wrote {out_path}")
    return 0 if gate["gate_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
