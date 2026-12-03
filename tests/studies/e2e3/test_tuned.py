"""Tests for `implementation/studies/e2e3/tuned.py`. Made-up minutiae and made-up
numbers only."""
import json
from typing import NamedTuple

import numpy as np
import pytest

from implementation.alignment import cascades, prefilter
from implementation.common import declarations, stats
from implementation.studies.e2e3 import e2e3, e2e3_run, tuned
from tests.studies.e2e3.test_e2e3 import TOLERANCES, VARIANTS, _make_world

STEP0 = {"square_side_px": [160.0, "all"], "sigma1_factors": [0.5, 1.0],
         "sigma2_deg": [24.0, 180.0], "baseline_k": [2, 6]}
LIST_LENGTHS = [1, 20, None]
# (filter, K, success, median total time) of each side and K
SIDE_OPTIONS = (("side 160.0", "20", 0.8, 10.0), ("side 160.0", "all", 0.9, 50.0),
                ("side all", "20", 0.95, 200.0), ("side all", "all", 0.99, 300.0))


class ArmOutputs(NamedTuple):
    genuine: list
    impostor_rows: list
    e4_rows: list
    time_rows: list


def test_the_declaration_parses():
    declaration, declaration_file = declarations.read_without_approval(
        ".", tuned.DECLARATION)
    assert declaration_file["path"] == tuned.DECLARATION
    assert declaration["step0"]["square_side_px"][-1] == "all"
    assert set(declaration["e4"]["tolerance_DB1_A"]) == {"mindtct", "iso-extract"}


def test_the_grid_the_choice_and_the_edges():
    variant_setting_list = tuned.list_variant_settings(STEP0, 2.0)
    baseline_setting_list = tuned.list_baseline_settings(STEP0)
    assert len(variant_setting_list) == 8 and variant_setting_list[-1] == ("all", 1.0, 2.0, 180.0)
    assert baseline_setting_list == [(160.0, 2), (160.0, 6), ("all", 2), ("all", 6)]
    rows = _measure_the_grid(variant_setting_list, baseline_setting_list)
    assert len(rows) == 2 * 2 * (6 * 8 + 4)
    bootstrap = stats.FingerBootstrap(
        ["1", "2"], stats.draw_fingers(stats.RandomStream(1, 1), ["1", "2"], n_draws=50))
    order = [(side_px, sigma1_factor, sigma2_deg)
             for side_px, sigma1_factor, _, sigma2_deg in variant_setting_list]
    cells = tuned.compute_grid_cells(tuned._select_method_rows(rows, e2e3_run.MODEL_METHOD),
                                     order, bootstrap)
    best = e2e3.find_first_best(cells)
    assert best["setting"] == [160.0, 0.5, 24.0]
    edges = tuned.find_edges(STEP0, e2e3_run.MODEL_METHOD, tuple(best["setting"]))
    assert [edge["edge"] for edge in edges] == ["lowest", "lowest", "lowest"]
    cells = tuned.compute_grid_cells(tuned._select_method_rows(rows, "baseline"),
                                     baseline_setting_list, bootstrap)
    assert e2e3.find_first_best(cells)["setting"][0] in (160.0, "all")


def _measure_the_grid(variant_setting_list, baseline_setting_list):
    images, records, true_pair_lists = _make_world()
    tuned._JOB.update(records=records, lists=true_pair_lists, images=images, variants=VARIANTS,
                      step0=STEP0, variant_settings=variant_setting_list,
                      baseline_settings=baseline_setting_list)
    try:
        return tuned._measure_grid_pair(0) + tuned._measure_grid_pair(1)
    finally:
        tuned._JOB.clear()


def test_the_arms_at_chosen_settings_and_the_predictions():
    settings = _make_settings()
    prefilter_setting = {"side_px": 160.0, "K": 20, "sigma1_factor": 1.0, "sigma2_deg": 48.0}
    filter_definitions = tuned.define_e4_filters(settings, prefilter_setting)
    assert set(filter_definitions) == set(tuned.E4_FILTERS)
    outputs = _run_the_arms(settings, filter_definitions)
    rows = [row for output in outputs.genuine for row in output["rows"]]
    assert len(rows) == 2 * 2 * 3 * (12 + 2)
    assert all(row["rank"] == 1 for row in rows if row["method"] == e2e3_run.MODEL_METHOD
               and not row["oracle"] and row["tau"] == "delta")
    assert len(outputs.impostor_rows) == 2 * 7
    cells, _ = cascades.build_success_cells(outputs.e4_rows, stats.FingerBootstrap(
        ["1", "2"], stats.draw_fingers(stats.RandomStream(1, 1), ["1", "2"], n_draws=50)))
    assert cells[("exhaustive", "all", "mindtct")]["success"]["mean"] == 1.0
    median_times = tuned.compute_median_times(outputs.time_rows)
    payoff = tuned.pays_off(tuned.E4Trial(cells, median_times), ("prefilter", "20"))
    assert set(payoff["by_extractor"]) == {"mindtct", "iso-extract"}
    json.dumps({"p": payoff, "cells": {str(key): cell for key, cell in cells.items()}},
               allow_nan=False)


def _make_settings():
    settings = {"s_d": 2.0, "baseline": ("all", 6)}
    for region, angle in VARIANTS:
        settings[e2e3_run.format_method(region, angle)] = (160.0, 1.0, 48.0)
    return settings


def _run_the_arms(settings, filter_definitions):
    images, records, true_pair_lists = _make_world()
    tuned._JOB.update(records=records, lists=true_pair_lists, images=images, variants=VARIANTS,
                      settings=settings, impostors=[("1_1.tif", "2_1.tif")], tol=TOLERANCES,
                      k_list=LIST_LENGTHS, seed=1, e4_stream=2, specs=filter_definitions)
    try:
        return ArmOutputs(
            [tuned._measure_genuine_pair(pair_index) for pair_index in (0, 1)],
            tuned._measure_impostor_pair(0),
            tuned._measure_e4_pair(0) + tuned._measure_e4_pair(1),
            tuned.run_timing_pass([0, 1], tuned.E4Plan(filter_definitions, LIST_LENGTHS)))
    finally:
        tuned._JOB.clear()


def test_the_direction_rule_and_the_check():
    comparisons_b = [{"name": "x", "extractor": "mindtct", "holm": False, "mean": 0.1, "lo": 0.05,
                      "hi": 0.2},
                     {"name": "x", "extractor": "iso-extract", "holm": False, "mean": 0.0,
                      "lo": -0.1, "hi": 0.1},
                     {"name": "y", "extractor": "mindtct", "holm": True, "rejected": True,
                      "mean": -0.1, "lo": -0.2, "hi": -0.05},
                     {"name": "y", "extractor": "iso-extract", "holm": True, "rejected": False,
                      "mean": -0.1, "lo": -0.2, "hi": -0.05}]
    predictions = stats.make_predictions(comparisons_b)
    assert predictions[("x", "mindtct")] == "above 0"
    assert predictions[("x", "iso-extract")] == "no prediction"
    assert predictions[("y", "mindtct")] == "below 0"
    comparisons_a = [dict(comparison) for comparison in comparisons_b]
    comparisons_a[0].update(lo=-0.01)
    out = stats.check_predictions(predictions, comparisons_a)
    assert out["x"]["holds"] is False and out["x"]["extractors"]["iso-extract"]["holds"] is None
    # under Holm: holds only when Holm rejects with the predicted sign
    assert out["y"]["extractors"]["mindtct"]["holds"] is True
    assert out["y"]["extractors"]["iso-extract"]["holds"] is False
    assert out["y"]["holds"] is False


def test_step_1_needs_the_committed_record_of_step_0(tmp_path):
    run_directory = tmp_path / "runs" / "20261202-fvc2002_DB1_B-tuned-abcdefg"
    run_directory.mkdir(parents=True)
    declaration_file = {"path": "x", "sha256": "s"}
    (run_directory / "results.json").write_text(
        json.dumps({"declaration": declaration_file, "provisional": False}))
    _, record = tuned.find_committed_step0(str(tmp_path), declaration_file, {"dirty": False})
    assert record["declaration"] == declaration_file
    with pytest.raises(ValueError, match="not clean"):
        tuned.find_committed_step0(str(tmp_path), declaration_file, {"dirty": True})
    assert prefilter.make_k_label(None) == "all" and np.isfinite(1.0)


def test_the_prefilter_choice_takes_the_best_of_the_faster():
    per_side = {160.0: {"setting": [160.0, 0.5, 48.0]}, "all": {"setting": ["all", 0.5, 48.0]}}
    prefilter_setting, options = tuned.choose_prefilter(
        _make_side_trial(), tuned.PrefilterGrid([160.0, "all"], [20, None]), per_side)
    # side all is slower than the exhaustive search; at 160 px, K = all is the best faster one
    assert (prefilter_setting["side_px"] == 160.0 and prefilter_setting["K"] is None
            and prefilter_setting["sigma1_factor"] == 0.5)
    assert [option["faster"] for option in options] == [True, True, False, False]


def _make_side_trial():
    """Success means and median times: side 160 px is faster than the
    exhaustive search, side all is slower."""
    side_cells, side_median_times = {}, {}
    for extractor in ("mindtct", "iso-extract"):
        side_median_times[("exhaustive", "all", extractor)] = {"total_ns": {"median": 100.0}}
        for name, label, success, median_ns in SIDE_OPTIONS:
            side_cells[(name, label, extractor)] = {"success": {"mean": success}}
            side_median_times[(name, label, extractor)] = {"total_ns": {"median": median_ns}}
    return tuned.E4Trial(side_cells, side_median_times)
