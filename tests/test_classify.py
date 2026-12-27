"""Offline tests for classification, explanations, rescoring and tolerance gates."""

from __future__ import annotations

import copy

import pytest

from gridabsent.classify import (
    EPSILON_M,
    classify_point_displacement,
    classify_removal,
    describe_pipeline,
    explain_removal,
    gate_exit_code,
    gate_violations,
    grids_in_pipeline,
    percentile,
    pipeline_uses_grid,
    rescore_results,
    summarize_results,
)

UK_GRID = "uk_os_OSTN15_NTv2_OSGBtoETRS.tif"
HK_PIPELINE = f"proj=pipeline step proj=hgridshift grids={UK_GRID} step proj=unitconvert xy_in=rad xy_out=deg"
INV_HK_PIPELINE = f"proj=pipeline step inv proj=hgridshift grids={UK_GRID} step proj=unitconvert xy_in=rad xy_out=deg"
HELMERT_PIPELINE = (
    "proj=pipeline step proj=cart ellps=airy step proj=helmert x=446.448 y=-125.157 z=542.06 "
    "rx=0.15 ry=0.247 rz=0.842 s=-20.489 convention=position_vector step inv proj=cart ellps=GRS80"
)
INV_HELMERT_PIPELINE = (
    "proj=pipeline step proj=cart ellps=WGS84 step inv proj=helmert x=8 y=-159 z=-175 step inv proj=cart ellps=clrk66"
)


def test_percentile_handles_empty_single_and_interpolation():
    assert percentile([], 0.95) is None
    assert percentile([None, float("nan")], 0.5) is None
    assert percentile([4.0], 0.95) == 4.0
    assert percentile([1.0, 2.0, 3.0, 4.0], 0.5) == pytest.approx(2.5)
    assert percentile([4.0, 1.0, 3.0, 2.0], 0.95) == pytest.approx(3.85)
    assert percentile([1.0, 2.0], 0.0) == 1.0
    assert percentile([1.0, 2.0], 1.0) == 2.0
    assert percentile([1.0, 5.0], 2.0) == 5.0


def test_grids_in_pipeline_parses_single_inverse_and_comma_lists():
    assert grids_in_pipeline(HK_PIPELINE) == [UK_GRID]
    assert grids_in_pipeline(INV_HK_PIPELINE) == [UK_GRID]
    assert grids_in_pipeline("step proj=hgridshift grids=a.tif,b.tif") == ["a.tif", "b.tif"]
    assert grids_in_pipeline("proj=pipeline step proj=cart ellps=airy") == []
    assert grids_in_pipeline(None) == []
    assert pipeline_uses_grid(HK_PIPELINE, UK_GRID)
    assert not pipeline_uses_grid(HELMERT_PIPELINE, UK_GRID)
    assert not pipeline_uses_grid(None, UK_GRID)


def test_describe_pipeline_summarises_proj_operations():
    assert describe_pipeline(HK_PIPELINE) == f"hgridshift({UK_GRID})"
    assert describe_pipeline(INV_HK_PIPELINE) == f"inv hgridshift({UK_GRID})"
    helmert = describe_pipeline(HELMERT_PIPELINE)
    assert helmert.startswith("helmert(")
    assert "x=446.448" in helmert and "s=-20.489" in helmert
    assert describe_pipeline(INV_HELMERT_PIPELINE).startswith("inv helmert(")
    assert describe_pipeline("proj=noop ellps=GRS80").startswith("noop")
    assert describe_pipeline("identity") == "identity (sampling projection)"
    assert describe_pipeline(None).startswith("unknown")
    assert describe_pipeline("proj=pipeline step proj=utm zone=30") == "custom pipeline"
    long_pipeline = "x" * 200
    assert len(describe_pipeline(long_pipeline)) == 80


@pytest.mark.parametrize(
    ("displacement", "baseline_ok", "perturbed_ok", "expected"),
    [
        (None, False, True, "baseline_error"),
        (None, True, False, "failed"),
        (1.0, True, False, "failed"),
        (float("nan"), True, True, "failed"),
        (0.0, True, True, "unchanged"),
        (EPSILON_M, True, True, "unchanged"),
        (0.5, True, True, "shifted_within_tolerance"),
        (1.0, True, True, "shifted_within_tolerance"),
        (1.000001, True, True, "shifted_over_tolerance"),
    ],
)
def test_classify_point_displacement(displacement, baseline_ok, perturbed_ok, expected):
    assert (
        classify_point_displacement(
            displacement,
            baseline_ok=baseline_ok,
            perturbed_ok=perturbed_ok,
            tolerance_m=1.0,
        )
        == expected
    )


@pytest.mark.parametrize(
    ("kwargs", "expected_outcome", "expected_material"),
    [
        (
            dict(grid_dependent=False, pipeline_changed=False, n_ok=8, n_failed=0, max_displacement_m=0.0),
            "unused",
            False,
        ),
        (
            dict(grid_dependent=False, pipeline_changed=True, n_ok=8, n_failed=0, max_displacement_m=0.2),
            "unexpected_change",
            False,
        ),
        (
            dict(grid_dependent=False, pipeline_changed=True, n_ok=8, n_failed=0, max_displacement_m=2.0),
            "unexpected_change",
            True,
        ),
        (
            dict(grid_dependent=True, pipeline_changed=True, n_ok=8, n_failed=0, max_displacement_m=2.5),
            "shifted_fallback",
            True,
        ),
        (
            dict(grid_dependent=True, pipeline_changed=True, n_ok=8, n_failed=0, max_displacement_m=1.0),
            "shifted_fallback",
            False,
        ),
        (
            dict(grid_dependent=True, pipeline_changed=False, n_ok=8, n_failed=0, max_displacement_m=2.5),
            "shifted_same_operation",
            True,
        ),
        (
            dict(grid_dependent=True, pipeline_changed=False, n_ok=8, n_failed=0, max_displacement_m=0.0),
            "identical",
            False,
        ),
        (
            dict(grid_dependent=True, pipeline_changed=True, n_ok=8, n_failed=0, max_displacement_m=EPSILON_M),
            "shifted_fallback",
            False,
        ),
        (
            dict(grid_dependent=True, pipeline_changed=False, n_ok=2, n_failed=6, max_displacement_m=0.1),
            "failed",
            True,
        ),
        (
            dict(grid_dependent=True, pipeline_changed=False, n_ok=6, n_failed=2, max_displacement_m=None),
            "failed",
            True,
        ),
        (
            dict(grid_dependent=False, pipeline_changed=False, n_ok=7, n_failed=1, max_displacement_m=0.0),
            "failed",
            True,
        ),
    ],
)
def test_classify_removal_matrix(kwargs, expected_outcome, expected_material):
    result = classify_removal(n_points=8, tolerance_m=1.0, **kwargs)
    assert result == {"outcome": expected_outcome, "material": expected_material}


def _row(**overrides):
    row = {
        "outcome": "shifted_fallback",
        "grid_dependent": True,
        "n_points": 8,
        "n_ok": 8,
        "n_failed": 0,
        "max_displacement_m": 2.5,
        "mean_displacement_m": 1.2,
        "unavailable_operations": ["OSGB36 to ETRS89 (2)"],
    }
    row.update(overrides)
    return row


def test_explain_removal_covers_every_outcome():
    common = dict(
        baseline_pipelines=[HK_PIPELINE],
        perturbed_pipelines=[HELMERT_PIPELINE],
        removed_filename=UK_GRID,
        tolerance_m=1.0,
    )
    shifted = explain_removal(_row(), **common)
    assert UK_GRID in shifted
    assert "OSGB36 to ETRS89 (2)" in shifted
    assert "helmert(x=446.448" in shifted
    assert "2.500 m" in shifted and "1 m tolerance" in shifted
    assert "silently selected" in shifted

    unused = explain_removal(
        _row(outcome="unused", grid_dependent=False, max_displacement_m=0.0),
        **{**common, "perturbed_pipelines": [HK_PIPELINE]},
    )
    assert "does not load" in unused and "negative control" in unused

    failed = explain_removal(
        _row(outcome="failed", n_ok=6, n_failed=2, max_displacement_m=None),
        **{**common, "perturbed_pipelines": []},
    )
    assert "2 of 8 points to fail" in failed

    identical = explain_removal(
        _row(outcome="identical", max_displacement_m=0.0), **{**common, "perturbed_pipelines": [HK_PIPELINE]}
    )
    assert "unchanged" in identical and "epsilon" in identical

    same = explain_removal(
        _row(outcome="shifted_same_operation"), **{**common, "perturbed_pipelines": [HK_PIPELINE]}
    )
    assert "kept the pipeline" in same

    unexpected = explain_removal(
        _row(outcome="unexpected_change", grid_dependent=False, unavailable_operations=[]), **common
    )
    assert "unexpected control change" in unexpected

    no_ops = explain_removal(_row(unavailable_operations=[]), **common)
    assert "the grid-dependent operation" in no_ops

    many_ops = explain_removal(
        _row(unavailable_operations=["A", "B", "C", "D", "E"]),
        **common,
    )
    assert "operation(s) 'A', 'B', 'C' and 2 more" in many_ops
    assert "'D'" not in many_ops


def test_synthetic_results_summary_and_gate(synthetic_results):
    summary = synthetic_results["summary"]
    assert summary["n_pairs"] == 2
    assert summary["n_regions"] == 2
    assert summary["n_point_samples"] == 4
    assert summary["n_rows"] == 4
    assert summary["n_grid_dependent_rows"] == 2
    assert summary["n_control_rows"] == 2
    assert summary["n_material_rows"] == 2
    assert summary["n_failed_rows"] == 0
    assert summary["outcome_counts"]["shifted_fallback"] == 2
    assert summary["outcome_counts"]["unused"] == 2
    assert summary["max_displacement_m"] == pytest.approx(2.5)
    assert summary["all_material_differences_explained"] is True
    assert summary["unexplained_material_rows"] == []
    assert summary["per_grid"]["uk_ostn15"]["pairs_requiring_grid"] == 1
    assert summary["per_grid"]["us_nadcon_us"]["pairs_requiring_grid"] == 1
    assert summary["per_region"]["great-britain"]["material_pairs"] == 1
    assert synthetic_results["scoring"]["tolerance_m"] == 1.0

    violations = gate_violations(synthetic_results)
    assert len(violations) == 2
    assert {item["pair_id"] for item in violations} == {"gb-osgb36-to-etrs89", "us-nad27-to-nad83"}
    assert all(item["tolerance_m"] == 1.0 for item in violations)
    assert gate_exit_code(synthetic_results) == 1


def test_rescore_changes_materiality_without_mutating_input(synthetic_results):
    original = copy.deepcopy(synthetic_results)
    relaxed = rescore_results(synthetic_results, 5.0)
    assert synthetic_results == original  # input untouched
    assert relaxed["scoring"]["tolerance_m"] == 5.0
    assert relaxed["summary"]["n_material_rows"] == 0
    assert relaxed["summary"]["n_grid_dependent_rows"] == 2
    assert relaxed["summary"]["outcome_counts"]["shifted_fallback"] == 2
    assert gate_violations(relaxed) == []
    assert gate_exit_code(relaxed) == 0
    for pair in relaxed["pairs"]:
        for removal in pair["removals"]:
            if removal["grid_dependent"]:
                assert removal["material"] is False
                assert "5 m tolerance" in removal["explanation"]
    assert rescore_results(synthetic_results, 1.0) == synthetic_results

    with pytest.raises(ValueError):
        rescore_results(synthetic_results, -1.0)


def test_failed_removal_is_material_even_at_large_tolerance(synthetic_factory):
    failed = synthetic_factory(tolerance_m=100.0, failed=True)
    assert failed["summary"]["outcome_counts"]["failed"] == 2
    assert failed["summary"]["n_failed_rows"] == 2
    assert failed["summary"]["n_material_rows"] == 2
    violations = gate_violations(failed)
    assert len(violations) == 2 and all(item["n_failed"] == 2 for item in violations)
    assert gate_exit_code(failed) == 1


def test_missing_explanation_is_flagged_by_summarize():
    pairs = copy.deepcopy(
        [
            {
                "id": "p",
                "region_id": "r",
                "baseline": {"n_points": 1},
                "removals": [
                    {
                        "grid_id": "g",
                        "grid_filename": "g.tif",
                        "grid_dependent": True,
                        "pipeline_changed": True,
                        "n_points": 1,
                        "n_ok": 1,
                        "n_failed": 0,
                        "max_displacement_m": 2.0,
                        "material": True,
                        "outcome": "shifted_fallback",
                        "explanation": "",
                    }
                ],
            }
        ]
    )
    summary = summarize_results(pairs, tolerance_m=1.0)
    assert summary["all_material_differences_explained"] is False
    assert summary["unexplained_material_rows"] == [{"pair_id": "p", "grid_id": "g", "outcome": "shifted_fallback"}]
