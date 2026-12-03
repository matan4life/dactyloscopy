"""Tests for `implementation/studies/cascade/cascade.py`. Made-up rows and made-up
numbers only."""
import itertools
import json

import pytest

from implementation.alignment import cascades
from implementation.common import declarations, stats
from implementation.studies.cascade import cascade

EXTRACTORS = ("mindtct", "iso-extract")
PAIR_RECORDS = [{"a": "1_1.tif", "b": "1_2.tif"}, {"a": "2_1.tif", "b": "2_2.tif"}]
MAIN_PAIRS = dict(enumerate(PAIR_RECORDS))
LABELS = ("20",)
DEFAULT_MATCH_COUNT = 20      # stage 1 keeps 20 matches unless a test says otherwise
K_MIN = 15
N_DRAWS = 50
MAIN_LEVEL = "alpha 0.001"
LEVELS = {MAIN_LEVEL: {extractor: K_MIN for extractor in EXTRACTORS}}
FINGERS = ["1", "2"]


def _make_runs(match_counts, successes, times):
    """Two runs on two pairs. match_counts and successes: {(filter, pair):
    value} for stage 1; times: (filter_ns, verify_ns, exhaustive_ns)."""
    out = {}
    for run_name in ("run1", "run2"):
        e4_rows, times_rows = [], []
        for (pair_index, pair_record), extractor in itertools.product(
            enumerate(PAIR_RECORDS), EXTRACTORS):
            head = {"pair": str(pair_index), "a": pair_record["a"], "b": pair_record["b"],
                    "finger": pair_record["a"][0], "extractor": extractor}
            pair_e4_rows, pair_times_rows = _make_pair_rows(run_name, head,
                                                            (match_counts, successes, times))
            e4_rows += pair_e4_rows
            times_rows += pair_times_rows
        out[run_name] = {"e4": e4_rows, "times": times_rows, "provisional": False}
    return out


def _make_pair_rows(run_name, head, recorded):
    """The E4 rows and times of one pair and extractor in one run: the
    exhaustive search, and stage 1 of each filter of the run."""
    match_counts, successes, times = recorded
    pair_index = int(head["pair"])
    e4_rows = [dict(head, filter="exhaustive", list="all", n="20", success="True",
                    apart_px="0.5")]
    times_rows = [dict(head, filter="exhaustive", list="all", filter_ns="0",
                       verify_ns=str(times[2]), total_ns=str(times[2]))]
    for (filter_name, filter_run, e4_filter), label in itertools.product(cascade.FILTERS, LABELS):
        if filter_run != run_name:
            continue
        e4_rows.append(dict(head, filter=e4_filter, list=label,
                            n=str(match_counts.get((filter_name, pair_index),
                                                   DEFAULT_MATCH_COUNT)),
                            success=str(successes.get((filter_name, pair_index), True)),
                            apart_px="9.0"))
        times_rows.append(dict(head, filter=e4_filter, list=label, filter_ns=str(times[0]),
                               verify_ns=str(times[1]), total_ns=str(times[0] + times[1])))
    return e4_rows, times_rows


def test_the_declaration_parses():
    declaration, declaration_file = declarations.read_without_approval(
        ".", cascade.DECLARATION)
    assert declaration_file["path"] == cascade.DECLARATION
    assert cascade.make_k_labels(declaration) == ["1", "5", "10", "20", "50", "100", "all"]
    assert set(declaration["cascade"]["k_min_DB1_A"]) == set(EXTRACTORS)


def test_k_min_comes_from_the_e0_record_and_must_agree():
    declaration = {
        "cascade": {"k_min_DB1_A": {"mindtct": 15, "iso-extract": 11},
                    "sensitivity_DB1_A": {"alpha 0.01": {"mindtct": 12, "iso-extract": 9}}}}
    e0_record = {"result": {"k": 3.0, "alpha": 0.001, "grid": {
        "k=3 alpha=0.001": {"k_min": {"mindtct": 15, "iso-extract": 11}},
        "k=3 alpha=0.01": {"k_min": {"mindtct": 12, "iso-extract": 9}}}}}
    levels, main_level = cascade.read_k_min_levels(declaration, e0_record, "fvc2002/DB1_A")
    assert main_level == "alpha 0.001" and levels["alpha 0.01"]["mindtct"] == 12
    e0_record["result"]["grid"]["k=3 alpha=0.01"]["k_min"]["mindtct"] = 13
    with pytest.raises(ValueError, match="k_min"):
        cascade.read_k_min_levels(declaration, e0_record, "fvc2002/DB1_A")


def test_the_digests_of_the_files_come_from_the_record():
    assert cascade.read_file_digests({"result": {"files_sha256": {"e4.csv.gz": "e"}},
                                      "times": {"file_sha256": "t"}}) == ("e", "t")


def test_step_1_lists_what_is_missing_and_checks_the_exhaustive_search():
    runs = _make_runs({}, {}, (1, 2, 30))
    rows = cascade.assemble(runs, MAIN_PAIRS, ["20"])
    assert len(rows) == 2 * 2 * len(cascade.FILTERS)
    with pytest.raises(ValueError, match="run1 published K=5 mindtct: 2 pairs"):
        cascade.assemble(runs, MAIN_PAIRS, ["20", "5"])
    runs["run2"]["e4"][0]["success"] = "False"
    with pytest.raises(ValueError, match="exhaustive success of the two runs differs"):
        cascade.assemble(runs, MAIN_PAIRS, ["20"])


def _assemble_one_false_accept():
    """The rows of two runs and the cells at the main level: with the
    manuscript filter, pair 0 is a false accept about one ridge period away
    and pair 1 falls back."""
    match_counts = {("manuscript", 0): 20, ("manuscript", 1): 3, ("random", 0): 1,
                    ("random", 1): 1}
    runs = _make_runs(match_counts, {("manuscript", 0): False}, (1, 2, 30))
    rows = cascade.assemble(runs, MAIN_PAIRS, ["20"])
    cells = cascades.build_cells(rows, LEVELS,
                                 cascades.CascadeSetting({0: 9.0}, _draw_bootstrap()))
    return rows, cells


def _draw_bootstrap():
    return stats.FingerBootstrap(
        FINGERS, stats.draw_fingers(stats.RandomStream(1, 1), FINGERS, n_draws=N_DRAWS))


def test_cells_the_pay_off_and_the_predictions():
    rows, cells = _assemble_one_false_accept()
    assert cascade.find_false_accept_pairs(rows, LEVELS) == [0]
    cell_by_key = {(cell["filter"], cell["extractor"]): cell for cell in cells}
    manuscript_cell = cell_by_key[("manuscript", "mindtct")]
    assert manuscript_cell["accepted"] == 0.5 and manuscript_cell["fallback"] == 0.5
    assert manuscript_cell["false_accepts"] == {"count": 1, "share": 0.5}
    assert manuscript_cell["one_ridge"]["count"] == 1 and manuscript_cell["success"]["mean"] == 0.5
    assert manuscript_cell["time_ns"]["mean"] == (3 + 33) / 2.0
    # extra = 3, saving = 30 - 18 = 12: p* = 3 / 15
    assert manuscript_cell["break_even"]["p_star"] == pytest.approx(0.2)
    random_cell = cell_by_key[("random", "mindtct")]
    assert (random_cell["accepted"] == 0.0 and random_cell["break_even"]["p_star"] is None
            and not random_cell["pays_off"])
    assert cell_by_key[("baseline", "mindtct")]["pays_off"]
    assert ["baseline", "20"] in cascades.list_payoffs(cells, MAIN_LEVEL)
    _assert_every_prediction_holds(cascade.check_predictions(cells, MAIN_LEVEL))


def _assert_every_prediction_holds(checked_predictions):
    assert (checked_predictions["C1"]["holds"] is True
            and checked_predictions["C2"]["holds"] is True
            and checked_predictions["C3"]["holds"] is True)
    # the baseline accepts both pairs at 3 ns: the manuscript cascade is not faster
    assert checked_predictions["C4"]["holds"] is True


def test_the_exhaustive_search_and_the_figure():
    rows, cells = _assemble_one_false_accept()
    exhaustive = cascade.build_exhaustive_cells(rows, _draw_bootstrap())
    assert [(exhaustive_cell["run"], exhaustive_cell["extractor"])
            for exhaustive_cell in exhaustive] == [("run1", "iso-extract"), ("run1", "mindtct"), (
                "run2", "iso-extract"), ("run2", "mindtct")]
    # every cell is at the main level, the one level of LEVELS
    svg = cascade.draw_figure_svg(cells, exhaustive, "test")
    assert svg.startswith("<svg") and "manuscript" in svg and "exhaustive" in svg
    json.dumps({"cells": cells, "p": cascade.check_predictions(cells, MAIN_LEVEL)},
               allow_nan=False)


def test_c3_is_not_tested_without_a_false_accept():
    runs = _make_runs({}, {}, (1, 2, 30))
    rows = cascade.assemble(runs, MAIN_PAIRS, ["20"])
    cells = cascades.build_cells(rows, LEVELS, cascades.CascadeSetting({}, _draw_bootstrap()))
    checked_predictions = cascade.check_predictions(cells, MAIN_LEVEL)
    assert (checked_predictions["C3"]["holds"] is None
            and checked_predictions["C2"]["holds"] is False)
