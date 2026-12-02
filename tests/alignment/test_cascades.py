"""Tests for `implementation/alignment/cascades.py`. Made-up rows only."""
from implementation.alignment import cascades


def test_accept_fall_back_and_the_time_of_a_pair():
    row = {"n": 15, "stage1_success": False, "exhaustive_success": True,
           "filter_ns": 1, "verify_ns": 2, "exhaustive_ns": 30}
    assert cascades.outcome(row, 15) == (True, False, True, 3)
    assert cascades.outcome(row, 16) == (False, True, False, 33)
    assert cascades.about_one_ridge(9.0, 9.0) and not cascades.about_one_ridge(9.0, None)
    assert cascades.about_one_ridge(7.5, 10.0) and not cascades.about_one_ridge(12.5, 10.0)
