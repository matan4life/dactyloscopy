"""Tests for `implementation/studies/references/ibm_m3gl.py` and
`ibm_m3gl_tables.py` on made-up rows. No corpus."""
import itertools

import pytest

from implementation.common import declarations, stats
from implementation.references import m3gl
from implementation.studies.references import (ibm_m3gl, ibm_m3gl_tables, references_step1)

N_DRAWS = 50
FINGERS = ["1", "2"]


def _make_bootstrap():
    return stats.FingerBootstrap(FINGERS, stats.draw_fingers(stats.RandomStream(1, 1), FINGERS,
                                                             n_draws=N_DRAWS))


def test_the_chance_of_m3gl_takes_the_length_of_m():
    row = {"n_a": 10, "n_b": 10, "G": 3, "list_length": 2}
    assert ibm_m3gl_tables.compute_chances([row], 20)[0] == stats.compute_chance(100, 3, 2)
    assert ibm_m3gl_tables.compute_chances([{"n_a": 10, "n_b": 10, "G": 3}], 20)[0] == (
        stats.compute_chance(100, 3, 20))


def test_the_ranking_comparisons_on_made_up_rows():
    rank_rows, comparator_rows = [], {}
    for pair_index, extractor in itertools.product(range(4), ("mindtct", "iso-extract")):
        head = {"pair": pair_index, "finger": FINGERS[pair_index % 2], "extractor": extractor,
                "n_a": 10, "n_b": 10, "G": 3}
        for method, rank in (("ibm", 30), ("radial", 2), ("m3gl", 1)):
            rank_rows.append(dict(head, method=method, rank=rank, list_length=8))
        for comparator in ibm_m3gl_tables.COMPARATORS:
            comparator_rows[(comparator, pair_index, extractor)] = dict(head, rank=2)
    tables, comparisons = ibm_m3gl_tables.build_ranking_tables(rank_rows, comparator_rows,
                                                               _make_bootstrap())
    mean_of = {(comparison["name"][:2], comparison["extractor"]): comparison["mean"]
               for comparison in comparisons}
    assert len(comparisons) == 16
    assert mean_of[("I2", "mindtct")] == 1.0 and mean_of[("I3", "mindtct")] == 0.0
    assert mean_of[("I5", "mindtct")] == 1.0
    assert mean_of[("G2", "iso-extract")] == 1.0 and mean_of[("G3", "iso-extract")] == 1.0
    assert {table["method"] for table in tables} == set(ibm_m3gl_tables.COMPUTED) | set(
        ibm_m3gl_tables.COMPARATORS)


def test_the_cascade_times_on_made_up_rows():
    rows, times = [], []
    for pair_index, extractor in itertools.product(range(2), ("mindtct", "iso-extract")):
        pair_head = {"pair": pair_index, "finger": FINGERS[pair_index], "extractor": extractor}
        rows.append(dict(pair_head, filter="exhaustive", list="all", n=20, success=True,
                         apart_px=0.1))
        times.append(dict(pair_head, filter="exhaustive", list="all", filter_ns=0,
                          verify_ns=100, total_ns=100))
        for filter_name, match_count in (("A3", 20), ("ibm", 2), ("m3gl", 20), ("jiang_yau", 20),
                                         ("manuscript", 20)):
            rows.append(dict(pair_head, filter=filter_name, list="20", n=match_count,
                             success=True, apart_px=0.1))
            times.append(dict(pair_head, filter=filter_name, list="20", filter_ns=5,
                              verify_ns=5, total_ns=10))
    stage_rows = references_step1.build_cascade_rows(rows, times)
    comparisons = ibm_m3gl_tables.compare_times(stage_rows, {"mindtct": 15, "iso-extract": 11},
                                                _make_bootstrap())
    assert [comparison["mean"] for comparison in comparisons] == [
        10 - 110, 10 - 110, 10 - 110, 10 - 110, 0.0, 0.0]


def test_the_summaries_of_the_ibm_reading_and_the_own_choice():
    sequential = [{"pair": 0, "extractor": "mindtct", "position": 3, "success": True},
                  {"pair": 1, "extractor": "mindtct", "position": None, "success": None}]
    choices = [{"pair": 0, "extractor": "mindtct", "reference_count": 9, "success": True},
               {"pair": 1, "extractor": "mindtct", "reference_count": None, "success": False}]
    times = [{"pair": 0, "extractor": "mindtct", "filter": "ibm_sequential", "total_ns": 40},
             {"pair": 1, "extractor": "mindtct", "filter": "ibm_sequential", "total_ns": 90},
             {"pair": 0, "extractor": "mindtct", "filter": "m3gl_global", "total_ns": 7},
             {"pair": 1, "extractor": "mindtct", "filter": "m3gl_global", "total_ns": 1}]
    assert ibm_m3gl_tables.describe_sequential(sequential)["mindtct"] == {
        "pairs": 2, "reached": 1, "share_reached": 0.5, "median_position": 3.0,
        "success_of_first": 1.0}
    assert ibm_m3gl_tables.describe_own_choice(choices)["mindtct"]["success"] == 0.5
    assert ibm_m3gl_tables.describe_step_times((sequential, choices), times)["mindtct"] == {
        "ibm_first_ns": 40.0, "m3gl_global_ns": 7.0}


def test_the_declaration_holds_the_paper_and_every_source():
    declaration, _ = declarations.read_without_approval(".", ibm_m3gl.DECLARATION)
    assert ibm_m3gl.read_m3gl_parameters(declaration) == m3gl.PAPER
    for subset_id in (ibm_m3gl.CHECK, ibm_m3gl.TRACKED):
        names = set(ibm_m3gl.list_source_names(subset_id)) - {"check_DB1_B"}
        assert names <= set(declaration["sources"])
    changed = dict(declaration, methods=dict(declaration["methods"], m3gl=dict(
        declaration["methods"]["m3gl"], n_nearest=5)))
    with pytest.raises(ValueError, match="PAPER"):
        ibm_m3gl.read_m3gl_parameters(changed)
