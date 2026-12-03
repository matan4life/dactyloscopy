"""Tests for `implementation/studies/e2e3/e2e3_run.py`.
Made-up minutiae and made-up numbers only."""
import json
import math
from typing import NamedTuple

import numpy as np
import pytest

from implementation.common import matching, rigid, stats
from implementation.descriptor import filters
from implementation.studies.e2e3 import e2e3, e2e3_run

PUBLISHED = (160.0, 9.0, 48.0)
VARIANTS = [("square", "from_x_axis"), ("square", "around_centre"),
            ("square", "from_minutia_direction"), ("disk", "from_x_axis"),
            ("disk", "around_centre"), ("disk", "from_minutia_direction")]
N_GENUINE_SCORES = 40
N_IMPOSTOR_SCORES = 70
N_PREDICTIONS = 14    # P1 to P11 and E4-1 to E4-3
TRANSFORM = (4.0, 13.0, -7.0)
TOLERANCES = {"mindtct": (7.5, 18.0), "iso-extract": (7.5, 12.8)}


class TaskOutputs(NamedTuple):
    records: list
    genuine: list
    impostor_rows: list
    e4_rows: list
    time_rows: list


# ------------------------------------------------------------ statistics
def test_the_weighted_auc_with_unit_weights_is_auc_at_1():
    random_generator = np.random.default_rng(1)
    genuine = np.round(random_generator.normal(1.0, 1.0, N_GENUINE_SCORES), 1)
    impostor = np.round(random_generator.normal(0.0, 1.0, N_IMPOSTOR_SCORES), 1)
    weighted_auc = stats.compute_weighted_auc(
        (genuine, impostor), (np.ones(N_GENUINE_SCORES), np.ones(N_IMPOSTOR_SCORES)))
    assert (weighted_auc
            == pytest.approx(matching.compute_auc_at_1(list(genuine), list(impostor)), abs=1e-12))
    # a weight of 2 is the score counted twice
    doubled_auc = stats.compute_weighted_auc(
        (genuine, impostor),
        (np.r_[2.0, np.ones(N_GENUINE_SCORES - 1)], np.ones(N_IMPOSTOR_SCORES)))
    assert doubled_auc == pytest.approx(
        matching.compute_auc_at_1(list(np.r_[genuine[0], genuine]), list(impostor)), abs=1e-12)


def test_an_impostor_pair_weighs_the_product_of_its_fingers():
    draws = np.array([[0, 0, 1], [2, 2, 2]])
    multiplicities = stats.count_multiplicities(draws, 3)
    assert multiplicities.tolist() == [[2, 1, 0], [0, 0, 3]]
    bootstrap_aucs = stats.compute_bootstrap_aucs(
        ([1.0, 2.0], [0.5, 3.0]),
        stats.ScoreFingers([0, 1], [(0, 1), (1, 2)],
                           stats.FingerBootstrap(["1", "2", "3"], draws)))
    # draw 0: genuine weights 2, 1; impostors weigh 2 and 0
    assert bootstrap_aucs[0] == pytest.approx(1.0)
    # draw 1: no genuine finger is drawn
    assert bootstrap_aucs[1] is None or math.isnan(bootstrap_aucs[1])


# ------------------------------------------------------------ the run
def test_the_tasks_and_the_tables_of_step_1():
    outputs = _run_the_tasks()
    rows = [row for output in outputs.genuine for row in output["rows"]]
    # 6 variants x 2 centres + baseline x 2 + place x 2 + tuned, x 3 tau, x 2 extractors
    assert len(rows) == 2 * 2 * 3 * (12 + 2 + 2 + 1)
    model = [row for row in rows
             if row["method"] == "square, from_x_axis" and row["tau"] == "delta"]
    assert all(row["rank"] == 1 for row in model)
    assert all(row["rank"] == 1 for row in rows if row["method"] == "place")
    assert len(outputs.impostor_rows) == 2 * 7
    result, times = _build_the_tables(outputs, rows)
    assert json.dumps({"result": result, "times": times}, allow_nan=False)
    exhaustive_rows = [row for row in outputs.e4_rows if row["filter"] == "exhaustive"]
    assert len(exhaustive_rows) == 4 and all(row["success"] for row in exhaustive_rows)
    assert all(row["success"] for row in outputs.e4_rows if row["filter"] == "published")
    assert {payoff["K"] for payoff in times["payoff"]} <= {"1", "5", "20", "all", "none"}
    assert result["predictions"]["P10"]["raises"] is False
    assert len(result["predictions"]) == N_PREDICTIONS


def _run_the_tasks():
    images, records, true_pair_lists = _make_world()
    _fill_job(images, records, true_pair_lists)
    try:
        genuine_outputs = [e2e3_run._measure_genuine_pair(pair_index) for pair_index in (0, 1)]
        impostor_rows = e2e3_run._measure_impostor_pair(0)
        e4_rows = e2e3_run._measure_e4_pair(0) + e2e3_run._measure_e4_pair(1)
        time_rows = []
        for pair_index in (0, 1):
            e2e3_run._time_pair(pair_index, time_rows)
    finally:
        e2e3_run._JOB.clear()
    return TaskOutputs(records, genuine_outputs, impostor_rows, e4_rows, time_rows)


def _make_world():
    """Two fingers, one genuine pair each, and one impostor pair."""
    images, records, true_pair_lists = {}, [], {}
    for finger in ("1", "2"):
        minutiae_a, minutiae_b, true_pairs = _make_moved_copy(finger)
        images["%s_1.tif" % finger], images["%s_2.tif" % finger] = (
            _make_image(minutiae_a), _make_image(minutiae_b))
        records.append(
            {"a": "%s_1.tif" % finger, "b": "%s_2.tif" % finger, "main_set": True,
             "provenance": "direct", "tercile": int(finger), "transform": list(TRANSFORM)})
        true_pair_lists[str(len(records) - 1)] = {
            extractor: {"delta": true_pairs, "5": true_pairs, "12": true_pairs}
            for extractor in ("mindtct", "iso-extract")}
    return images, records, true_pair_lists


def _make_moved_copy(finger):
    """The minutiae of one finger, a permuted copy moved by TRANSFORM, and the
    true pairs."""
    random_generator = np.random.default_rng(int(finger) + 10)
    n_minutiae = 40
    minutiae_a = rigid.Minutiae(np.round(random_generator.uniform(100, 300, (n_minutiae, 2))),
                                np.round(random_generator.uniform(0, 360, n_minutiae)))
    permutation = np.random.default_rng(int(finger)).permutation(n_minutiae)
    minutiae_b = rigid.Minutiae(
        rigid.apply_transform(TRANSFORM, minutiae_a.positions)[permutation],
        (minutiae_a.directions + 4.0)[permutation])
    index_in_b = {int(i): j for j, i in enumerate(permutation)}
    return minutiae_a, minutiae_b, [[i, index_in_b[i]] for i in range(n_minutiae)]


def _make_image(minutiae):
    kinds = ["ending"] * (len(minutiae.directions) - 2) + ["other"] * 2
    is_typed = np.array([kind != "other" for kind in kinds])
    return {
        "height": 400, "fg": np.ones((50, 50), bool),
        "mindtct": {"all": minutiae, "align": minutiae, "kind": kinds},
        "iso-extract": {"all": minutiae, "align": rigid.select(minutiae, is_typed), "kind": kinds}}


def _fill_job(images, records, true_pair_lists):
    e2e3_run._JOB.update(records=records, lists=true_pair_lists, images=images, variants=VARIANTS,
                         published=PUBLISHED, tuned=(220.0, 3.5, 48.0), threshold=0.3,
                         baseline_k=6, impostors=[("1_1.tif", "2_1.tif")], tol=TOLERANCES,
                         k_list=[1, 5, 20, None], seed=1, e4_stream=2)


def _build_the_tables(outputs, rows):
    fingers = ["1", "2"]
    bootstrap = stats.FingerBootstrap(
        fingers, stats.draw_fingers(stats.RandomStream(1, 1), fingers, n_draws=60))
    sample = e2e3_run.GenuineSample(rows, VARIANTS, bootstrap)
    result = e2e3_run.build_arm_tables(sample, outputs.impostor_rows, ["baseline", "place"])
    result["versus"]["tuned_minus_published"] = e2e3_run.compare_methods(
        sample, ("tuned", False), ("square, from_x_axis", False))
    result.update(mcnemar_p2={},
                  mechanism_1=e2e3_run.build_mechanism_tables(_collect_main_set(outputs),
                                                              bootstrap),
                  synthetic=e2e3_run.build_synthetic_tables(_make_trials(), VARIANTS, bootstrap))
    cells, rows_by_cell = e2e3_run.build_e4_tables(outputs.e4_rows, bootstrap)
    result["e4"] = {"cells": cells, "versus": {
        name: e2e3_run.compare_e4_filters(rows_by_cell, comparison, bootstrap)
        for name, comparison in e2e3_run.E4_COMPARISONS}}
    result["predictions"] = e2e3_run.check_predictions(result, VARIANTS)
    return result, e2e3_run.build_time_tables(outputs.time_rows, cells, [1, 5, 20, None])


def _collect_main_set(outputs):
    genuine = e2e3_run.GenuineMeasurements([], [], [], {}, {}, {})
    for pair_index, output in enumerate(outputs.genuine):
        genuine.add_main_set_pair(pair_index, outputs.records[pair_index], output)
    return genuine


def _make_trials():
    return [_make_trial(finger, (condition, level, region, angle, extractor), has_oracle)
            for finger in ("1", "2")
            for condition, level in (("crop", 0), ("crop", 1), ("joint", 0))
            for region, angle in VARIANTS for extractor in ("mindtct", "iso-extract")
            for has_oracle in (False, True)]


def _make_trial(finger, cell, has_oracle):
    """A trial whose true anchor pair ranks first with the oracle centre, or
    for finger 1 away from around_centre."""
    condition, level, region, angle, extractor = cell
    is_ranked_first = has_oracle or (angle != "around_centre" and finger == "1")
    return {"impression": finger + "_1.tif", "finger": finger, "extractor": extractor,
            "condition": condition, "level": level, "repeat": 0, "oracle": has_oracle,
            "region": region, "angle": angle, "rank": 1 if is_ranked_first else 4,
            "centre_shift_px": 0.0}


def test_step_1_needs_the_committed_records_of_steps_0_and_0b(tmp_path):
    runs = tmp_path / "runs"
    run_directory = runs / "20261202-fvc2002_DB1_B-tuning-abcdefg"
    run_directory.mkdir(parents=True)
    declaration_file = {"path": "x", "sha256": "s"}
    record = {"declaration": declaration_file, "provisional": False,
              "result": {"stops": [], "chosen": {}}}
    (run_directory / "results.json").write_text(json.dumps(record))
    _, got = e2e3_run.find_step_record(str(tmp_path), declaration_file, "tuning")
    e2e3.check_tree_is_clean({"dirty": False}, "tuning")
    e2e3_run.check_not_stopped(got, "tuning")
    assert got["result"]["chosen"] == {}
    with pytest.raises(ValueError, match="not clean"):
        e2e3.check_tree_is_clean({"dirty": True}, "tuning")
    with pytest.raises(ValueError, match="one record"):
        e2e3_run.find_step_record(str(tmp_path), {"sha256": "other"}, "tuning")
    assert filters.FILTERS[0] == "published"
