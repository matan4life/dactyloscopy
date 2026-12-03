"""Tests for `implementation/studies/e1/e1_levels.py`. Made-up numbers and
made-up minutiae only."""
import json

import numpy as np
import pytest

from implementation.common import rigid
from implementation.studies.e1 import e1_levels

IMAGE_SIDE_PX = 64
N_BLOCKS = 8                  # blocks of 8 px on a side
N_FOREGROUND_BLOCKS = 4       # the left half of each row of blocks


def _make_image(height, is_foreground, positions):
    minutiae = rigid.Minutiae(np.array(positions, float).reshape(-1, 2), np.zeros(len(positions)))
    return {"height": height, "fg": np.array(is_foreground, bool),
            "mindtct": {"all": minutiae}, "iso-extract": {"all": minutiae}}


def _make_images():
    """64 x 64 px, blocks of 8 px. Each impression has its left half in the
    foreground: x below 32 px."""
    is_foreground = [[block_column < N_FOREGROUND_BLOCKS for block_column in range(N_BLOCKS)]
                     for _ in range(N_BLOCKS)]
    positions = [(4, 10), (12, 10), (40, 10), (50, 10)]
    return {name: _make_image(IMAGE_SIDE_PX, is_foreground, positions)
            for name in ("1_1", "1_2", "1_3")}


def _make_records():
    return [{"a": "1_1", "b": "1_2", "main_set": True, "transform": [0.0, 0.0, 0.0],
             "provenance": "direct", "overlap_share": 0.5},
            {"a": "1_1", "b": "1_3", "main_set": False, "transform": [0.0, 0.0, 0.0],
             "provenance": "direct", "overlap_share": 0.5},
            {"a": "1_2", "b": "1_3", "main_set": True, "transform": [190.0, 0.0, 0.0],
             "provenance": "map-only", "overlap_share": 0.25}]


def _make_e0():
    """The pairs and the true pairs of a made-up E0 run."""
    by_tau = {"delta": [[0, 0], [2, 1]], "5": [], "12": []}
    return {"pairs": _make_records(),
            "true_pairs": {"0": {"mindtct": by_tau, "iso-extract": by_tau},
                           "2": {"mindtct": by_tau, "iso-extract": by_tau}}}


PAIRS = [("1_1", "1_2"), ("1_1", "1_3"), ("1_2", "1_3")]


def test_the_unmatched_share():
    assert e1_levels.compute_unmatched_share([0, 1, 2, 3], [1, 3, 7]) == 0.5
    assert e1_levels.compute_unmatched_share(np.array([4]), []) == 1.0
    assert e1_levels.compute_unmatched_share([], [1]) is None


def test_the_rows_of_the_main_set():
    rows = e1_levels.build_pair_rows(_make_images(), _make_e0(), PAIRS)
    assert [(row["a"], row["b"]) for row in rows] == [("1_1", "1_2"), ("1_2", "1_3")]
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
        e1_levels.build_pair_rows(_make_images(), _make_e0(), [PAIRS[0], ("1_3", "1_1"), PAIRS[2]])
    with pytest.raises(ValueError, match="3 rows"):
        e1_levels.build_pair_rows(_make_images(), _make_e0(), PAIRS[:2])


def _make_level_rows():
    return [{"rotation_deg": -10.0, "overlap_share": 0.2,
             "unmatched_share": {"mindtct": 0.1, "iso-extract": 0.4},
             "true_pairs_outside_the_zone": {"mindtct": 1, "iso-extract": 0}},
            {"rotation_deg": 2.0, "overlap_share": 0.9,
             "unmatched_share": {"mindtct": 0.3, "iso-extract": None},
             "true_pairs_outside_the_zone": {"mindtct": 0, "iso-extract": 2}},
            {"rotation_deg": 30.0, "overlap_share": 0.5,
             "unmatched_share": {"mindtct": None, "iso-extract": 0.2},
             "true_pairs_outside_the_zone": {"mindtct": 0, "iso-extract": 0}}]


def test_the_levels():
    measured_levels = e1_levels.compute_levels(_make_level_rows(), 2.0,
                                               {"mindtct": 6.0, "iso-extract": 4.0})
    assert measured_levels["sigma_pos_px"] == 2.0
    assert measured_levels["sigma_dir_deg"] == {"mindtct": 6.0, "iso-extract": 4.0}
    assert measured_levels["u"]["mindtct"] == {"median": pytest.approx(0.2), "pairs": 2,
                                               "pairs_with_an_empty_zone": 1,
                                               "true_pairs_outside_the_zone": 1}
    assert measured_levels["u"]["iso-extract"]["median"] == pytest.approx(0.3)
    # linear percentiles of (0.2, 0.5, 0.9) and of (2, 10, 30)
    assert measured_levels["overlap_share"]["q50"] == 0.5
    assert measured_levels["overlap_share"]["q10"] == pytest.approx(0.2 + 0.2 * 0.3)
    assert measured_levels["rotation_abs_deg"]["median"] == 10.0
    assert measured_levels["rotation_abs_deg"]["p95"] == pytest.approx(10.0 + 0.9 * 20.0)
    assert measured_levels["rotation_abs_deg"]["max"] == 30.0
    with pytest.raises(ValueError, match="no main-set pair"):
        e1_levels.compute_levels([], 2.0, {"mindtct": 6.0, "iso-extract": 4.0})


def test_a_second_run_replaces_nothing(tmp_path):
    output_dir = str(tmp_path / "x")
    record = {"record": {"created": "one day"}, "levels": {"q": 1.0}, "pairs": [{"a": "1_1"}]}
    assert e1_levels.settle(output_dir, record) == "published"
    second_record = dict(record, record={"created": "another day"})
    assert e1_levels.settle(output_dir, second_record) == "reproduced"
    with open(tmp_path / "x" / "record.json", encoding="utf-8") as file:
        assert json.load(file)["record"]["created"] == "one day"
    assert e1_levels.settle(output_dir, dict(record, levels={"q": 2.0})) == "differs"
    assert (tmp_path / "x.differs" / "record.json").exists()


def test_step_1_reads_db1_b_only(tmp_path):
    with pytest.raises(ValueError, match="DB1_B only"):
        e1_levels.run(str(tmp_path), "fvc2002/DB1_A", str(tmp_path))
