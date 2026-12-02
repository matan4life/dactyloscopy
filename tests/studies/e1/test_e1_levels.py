"""Tests for `implementation/studies/e1/e1_levels.py`. Made-up numbers and
made-up minutiae only."""
import json

import numpy as np
import pytest

from implementation.common import rigid
from implementation.studies.e1 import e1_levels


def _image(height, fg, points):
    m = rigid.Minutiae(np.array(points, float).reshape(-1, 2), np.zeros(len(points)))
    return {"height": height, "fg": np.array(fg, bool),
            "mindtct": {"all": m}, "iso-extract": {"all": m}}


def _images():
    """64 x 64 px, blocks of 8 px. Each impression has its left half in the
    foreground: x below 32 px."""
    fg = [[c < 4 for c in range(8)] for _ in range(8)]
    pts = [(4, 10), (12, 10), (40, 10), (50, 10)]
    return {name: _image(64, fg, pts) for name in ("1_1", "1_2", "1_3")}


def _records():
    return [{"a": "1_1", "b": "1_2", "main_set": True, "transform": [0.0, 0.0, 0.0],
             "provenance": "direct", "overlap_share": 0.5},
            {"a": "1_1", "b": "1_3", "main_set": False, "transform": [0.0, 0.0, 0.0],
             "provenance": "direct", "overlap_share": 0.5},
            {"a": "1_2", "b": "1_3", "main_set": True, "transform": [190.0, 0.0, 0.0],
             "provenance": "map-only", "overlap_share": 0.25}]


def _lists():
    one = {"delta": [[0, 0], [2, 1]], "5": [], "12": []}
    return {"0": {"mindtct": one, "iso-extract": one},
            "2": {"mindtct": one, "iso-extract": one}}


PAIRS = [("1_1", "1_2"), ("1_1", "1_3"), ("1_2", "1_3")]


def test_the_unmatched_share():
    assert e1_levels.unmatched_share([0, 1, 2, 3], [1, 3, 7]) == 0.5
    assert e1_levels.unmatched_share(np.array([4]), []) == 1.0
    assert e1_levels.unmatched_share([], [1]) is None


def test_the_rows_of_the_main_set():
    rows = e1_levels.pair_rows(_images(), _records(), _lists(), PAIRS)
    assert [(r["a"], r["b"]) for r in rows] == [("1_1", "1_2"), ("1_2", "1_3")]
    first, second = rows
    # zone: minutiae 0 and 1 (x below 32); true pairs: 0 and 2
    assert first["unmatched_share"] == {"mindtct": 0.5, "iso-extract": 0.5}
    assert first["true_pairs_outside_the_zone"] == {"mindtct": 1, "iso-extract": 1}
    assert first["rotation_deg"] == 0.0
    # a turn of 190 degrees about the origin puts every minutia off the image
    assert second["unmatched_share"] == {"mindtct": None, "iso-extract": None}
    assert second["rotation_deg"] == pytest.approx(-170.0)
    assert second["overlap_share"] == 0.25


def test_the_rows_need_the_order_of_e0():
    with pytest.raises(ValueError, match="row 1"):
        e1_levels.pair_rows(_images(), _records(), _lists(),
                            [PAIRS[0], ("1_3", "1_1"), PAIRS[2]])
    with pytest.raises(ValueError, match="3 rows"):
        e1_levels.pair_rows(_images(), _records(), _lists(), PAIRS[:2])


def test_the_levels():
    rows = [{"rotation_deg": -10.0, "overlap_share": 0.2,
             "unmatched_share": {"mindtct": 0.1, "iso-extract": 0.4},
             "true_pairs_outside_the_zone": {"mindtct": 1, "iso-extract": 0}},
            {"rotation_deg": 2.0, "overlap_share": 0.9,
             "unmatched_share": {"mindtct": 0.3, "iso-extract": None},
             "true_pairs_outside_the_zone": {"mindtct": 0, "iso-extract": 2}},
            {"rotation_deg": 30.0, "overlap_share": 0.5,
             "unmatched_share": {"mindtct": None, "iso-extract": 0.2},
             "true_pairs_outside_the_zone": {"mindtct": 0, "iso-extract": 0}}]
    lev = e1_levels.levels(rows, 2.0, {"mindtct": 6.0, "iso-extract": 4.0})
    assert lev["sigma_pos_px"] == 2.0
    assert lev["sigma_dir_deg"] == {"mindtct": 6.0, "iso-extract": 4.0}
    assert lev["u"]["mindtct"] == {"median": pytest.approx(0.2), "pairs": 2,
                                   "pairs_with_an_empty_zone": 1,
                                   "true_pairs_outside_the_zone": 1}
    assert lev["u"]["iso-extract"]["median"] == pytest.approx(0.3)
    # linear percentiles of (0.2, 0.5, 0.9) and of (2, 10, 30)
    assert lev["overlap_share"]["q50"] == 0.5
    assert lev["overlap_share"]["q10"] == pytest.approx(0.2 + 0.2 * 0.3)
    assert lev["rotation_abs_deg"]["median"] == 10.0
    assert lev["rotation_abs_deg"]["p95"] == pytest.approx(10.0 + 0.9 * 20.0)
    assert lev["rotation_abs_deg"]["max"] == 30.0
    with pytest.raises(ValueError, match="no main-set pair"):
        e1_levels.levels([], 2.0, {"mindtct": 6.0, "iso-extract": 4.0})


def test_a_second_run_replaces_nothing(tmp_path):
    out = str(tmp_path / "x")
    rec = {"record": {"created": "one day"}, "levels": {"q": 1.0}, "pairs": [{"a": "1_1"}]}
    assert e1_levels.settle(out, rec) == "published"
    rec2 = dict(rec, record={"created": "another day"})
    assert e1_levels.settle(out, rec2) == "reproduced"
    with open(tmp_path / "x" / "record.json", encoding="utf-8") as fp:
        assert json.load(fp)["record"]["created"] == "one day"
    assert e1_levels.settle(out, dict(rec, levels={"q": 2.0})) == "differs"
    assert (tmp_path / "x.differs" / "record.json").exists()


def test_step_1_reads_db1_b_only(tmp_path):
    with pytest.raises(ValueError, match="DB1_B only"):
        e1_levels.run(str(tmp_path), "fvc2002/DB1_A", str(tmp_path))
