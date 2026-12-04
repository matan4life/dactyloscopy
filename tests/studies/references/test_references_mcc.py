"""Tests for `implementation/studies/references/references_mcc.py` on
made-up rows. No corpus."""
import itertools

import pytest

from implementation.common import declarations, stats
from implementation.references import mcc
from implementation.studies.references import references_mcc, references_step1

N_DRAWS = 50
FINGERS = ["1", "2"]


def _make_bootstrap():
    return stats.FingerBootstrap(FINGERS, stats.draw_fingers(stats.RandomStream(1, 1), FINGERS,
                                                             n_draws=N_DRAWS))


def test_ranking_tables_and_m1_to_m4_on_made_up_rows():
    mcc_rows, comparator_rows = [], {}
    for pair_index, extractor in itertools.product(range(4), ("mindtct", "iso-extract")):
        head = {"pair": pair_index, "finger": FINGERS[pair_index % 2], "extractor": extractor,
                "n_a": 10, "n_b": 10, "G": 3}
        mcc_rows.append(dict(head, rank=1))
        for comparator in references_mcc.COMPARATORS:
            comparator_rows[(comparator, pair_index, extractor)] = dict(
                head, rank=30 if comparator == "manuscript" else 2)
    tables, comparisons = references_mcc.build_ranking_tables(mcc_rows, comparator_rows,
                                                              _make_bootstrap())
    mean_of = {(comparison["name"][:2], comparison["extractor"]): comparison["mean"]
               for comparison in comparisons}
    assert len(comparisons) == 8
    assert mean_of[("M2", "mindtct")] == 1.0 and mean_of[("M3", "mindtct")] == 0.0
    assert mean_of[("M4", "iso-extract")] == 1.0
    table_of = {(table["method"], table["extractor"]): table for table in tables}
    assert table_of[("manuscript", "mindtct")]["mcc_minus"]["hit@20"]["mean"] == 1.0
    assert "mcc_minus" not in table_of[("mcc", "mindtct")]


def test_m5_on_made_up_rows():
    rows, times = [], []
    for pair_index, extractor in itertools.product(range(2), ("mindtct", "iso-extract")):
        pair_head = {"pair": pair_index, "finger": FINGERS[pair_index], "extractor": extractor}
        rows.append(dict(pair_head, filter="exhaustive", list="all", n=20, success=True,
                         apart_px=0.1))
        times.append(dict(pair_head, filter="exhaustive", list="all", filter_ns=0,
                          verify_ns=100, total_ns=100))
        for filter_name, match_count in (("mcc", 20), ("jiang_yau", 2)):   # Jiang-Yau falls back
            rows.append(dict(pair_head, filter=filter_name, list="20", n=match_count,
                             success=True, apart_px=0.1))
            times.append(dict(pair_head, filter=filter_name, list="20", filter_ns=5,
                              verify_ns=5, total_ns=10))
    stage_rows = references_step1.build_cascade_rows(rows, times)
    comparisons = references_mcc.compare_times(stage_rows, {"mindtct": 15, "iso-extract": 11},
                                               _make_bootstrap())
    assert [comparison["mean"] for comparison in comparisons] == [10 - 110, 10 - 110]
    assert all(comparison["name"] == references_mcc.M5_NAME for comparison in comparisons)


def test_the_rotation_limit_counts_rotations_beyond_90_degrees():
    records = [{"transform": [rotation_deg, 0.0, 0.0]}
               for rotation_deg in (10.0, 95.0, -120.0, 89.9, 300.0)]
    limit = references_mcc.describe_rotation_limit({"e0": {"pairs": records},
                                                    "main": [0, 1, 2, 3, 4]}, mcc.MCC16)
    assert limit == {"limit_deg": 90.0, "pairs": 5, "above": 2, "share": 0.4}


def test_the_declaration_holds_mcc16_and_every_source():
    declaration, _ = declarations.read_without_approval(".", references_mcc.DECLARATION)
    assert references_mcc.read_mcc_parameters(declaration) == mcc.MCC16
    for subset_id in (references_mcc.CHECK, references_mcc.TRACKED):
        names = set(references_mcc.list_source_names(subset_id)) - {"check_DB1_B"}
        assert names <= set(declaration["sources"])
    assert declaration["step1"]["K"] == [1, 5, 10, 20, 50, 100, "all"]
    assert declaration["methods"]["hough"] == {"m": 0.5, "peaks": 20}
    changed = dict(declaration, methods=dict(declaration["methods"], mcc=dict(
        declaration["methods"]["mcc"], radius_px=71.0)))
    with pytest.raises(ValueError, match="MCC16"):
        references_mcc.read_mcc_parameters(changed)


def test_the_split_tables_summarise_each_part():
    rows = [{"pair": pair_index, "extractor": "mindtct", "method": method,
             "features_a_ns": None if method == "hough" else 10 * (pair_index + 1),
             "features_b_ns": None if method == "hough" else 20,
             "pairs_ns": 30 + pair_index}
            for pair_index in range(3) for method in ("mcc", "hough")]
    table_of = {table["method"]: table for table in references_mcc.build_split_tables(rows)}
    assert table_of["mcc"]["features_a_ns"] == {"mean": 20.0, "median": 20.0}
    assert table_of["hough"]["features_a_ns"] is None
    assert table_of["hough"]["pairs_ns"] == {"mean": 31.0, "median": 31.0}
