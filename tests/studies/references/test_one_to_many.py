"""Tests for `implementation/studies/references/one_to_many.py` on made-up
rows. No corpus."""
from implementation.studies.references import one_to_many


def _make_rows():
    """The times and the split of one pair and extractor: MCC at K = 20,
    the exhaustive search, and the split parts of MCC."""
    head = {"pair": 3, "extractor": "mindtct"}
    times = [dict(head, filter="exhaustive", list="all", filter_ns=0, verify_ns=100,
                  total_ns=100),
             dict(head, filter="mcc", list="20", filter_ns=50, verify_ns=5, total_ns=55)]
    split = [dict(head, method="mcc", features_a_ns=20, features_b_ns=19, pairs_ns=12),
             dict(head, method="hough", features_a_ns=None, features_b_ns=None, pairs_ns=7)]
    return times, split


def test_each_mode_takes_its_filter_time():
    times, split = _make_rows()
    assert one_to_many.make_mode_times(times, split, "one_to_one") is times
    one_to_many_times = one_to_many.make_mode_times(times, split, "one_to_many")
    shared_times = one_to_many.make_mode_times(times, split, "one_to_many_shared_query")
    assert one_to_many_times[0] == times[0] and shared_times[0] == times[0]
    assert (one_to_many_times[1]["filter_ns"], one_to_many_times[1]["total_ns"]) == (32, 37)
    assert (shared_times[1]["filter_ns"], shared_times[1]["total_ns"]) == (12, 17)


def test_the_rows_of_the_files_take_the_types_of_the_run():
    row = one_to_many.read_split_row({"pair": "4", "extractor": "iso-extract",
                                      "method": "hough", "features_a_ns": "",
                                      "features_b_ns": "", "pairs_ns": "9"})
    assert row == {"pair": 4, "extractor": "iso-extract", "method": "hough",
                   "features_a_ns": None, "features_b_ns": None, "pairs_ns": 9}
    e4_row = one_to_many.read_e4_row({"pair": "1", "a": "1_1.tif", "b": "1_2.tif",
                                      "finger": "1", "extractor": "mindtct", "filter": "mcc",
                                      "list": "all", "candidates": "40", "skipped": "2",
                                      "n": "17", "success": "True", "apart_px": ""})
    assert e4_row["success"] is True and e4_row["apart_px"] is None and e4_row["n"] == 17


def test_the_break_even_table_pairs_the_modes():
    cell = {"filter": "mcc", "list": "20", "extractor": "mindtct", "speed_up": 1.0,
            "time_ns": {}, "exhaustive_ns": {}, "break_even": {"p_star": 0.5}}
    cells = {mode: [dict(cell, speed_up=float(position))]
             for position, mode in enumerate(one_to_many.MODES)}
    table = one_to_many.list_break_even(cells)
    assert len(table) == 1 and table[0]["one_to_many"]["speed_up"] == 1.0
    assert table[0]["one_to_one"]["break_even"] == {"p_star": 0.5}
