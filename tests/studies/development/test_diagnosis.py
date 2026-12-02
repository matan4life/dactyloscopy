"""Tests for `implementation/studies/development/diagnosis.py`. Made-up minutiae and
made-up numbers only."""
import numpy as np
import pytest

from implementation.common import rigid
from implementation.descriptor import descriptor
from implementation.studies.development import diagnosis
from implementation.studies.e1 import e1, e1_copies

PRM = (160.0, 9.0, 48.0)


def _set(n=45, seed=11):
    rng = np.random.default_rng(seed)
    return rigid.Minutiae(np.round(rng.uniform(0, 220, (n, 2))), np.round(rng.uniform(0, 360, n)))


def _rotated(a, phi, seed=4):
    c = descriptor.describe(a, "square", "from_x_axis", PRM[0])["centre"]
    perm = np.random.default_rng(seed).permutation(len(a.t))
    b = rigid.Minutiae(e1_copies.rotate(a.p, c, phi)[perm], ((a.t + phi) % 360.0)[perm])
    return b, perm


def test_average_ranks_and_spearman():
    assert diagnosis.average_ranks([3, 1, 3, 2]).tolist() == [3.5, 1.0, 3.5, 2.0]
    assert diagnosis.spearman([1, 2, 3, 4], [10, 20, 30, 40]) == pytest.approx(1.0)
    assert diagnosis.spearman([1, 2, 3, 4], [4, 3, 2, 1]) == pytest.approx(-1.0)
    assert diagnosis.spearman([1, 1, 1], [1, 2, 3]) is None
    assert diagnosis.spearman([1], [1]) is None


def test_the_overlap_of_two_random_lists():
    assert diagnosis.random_overlap(100, 20) == pytest.approx(4.0)
    assert diagnosis.random_overlap(10, 20) == pytest.approx(10.0)
    assert diagnosis.random_overlap(0, 20) == 0.0


def test_the_place_error_of_a_copy_is_0():
    a = _set()
    e = diagnosis.place_error(a, a, np.arange(5), np.arange(5), [10.0, 5.0], [10.0, 5.0])
    assert e.tolist() == [0.0] * 5
    q = diagnosis.place_order([2, 1, 0], [0, 0, 0], [1.0, 1.0, 0.5])
    assert q.tolist() == [2, 1, 0]


def test_a_rotation_trial_gives_the_counts_of_e1():
    a = _set()
    da = descriptor.describe(a, "square", "from_x_axis", PRM[0])
    for phi in (60.0, 180.0):
        b, perm = _rotated(a, phi)
        row, top, every = diagnosis.rotation_trial(a, b, perm, "square", PRM, K=20,
                                                   reciprocal=phi == 180.0)
        want, _, _ = e1.measure(a, b, perm, ("square", "from_x_axis"), PRM, 0.3, da)
        assert (row["n_a"], row["n_b"], row["G"], row["rank"]) == (
            want["n_a"], want["n_b"], want["G"], want["rank"])
        assert row["N"] == row["n_a"] * row["n_b"] == len(every) and len(top) == 20
        assert row["G_inner"] + row["G_outer"] == row["G"]
        assert 0 <= row["overlap"] <= 20


def test_the_reciprocal_pair_at_180_degrees_scores_0():
    a = _set()
    b, perm = _rotated(a, 180.0)
    row, _, _ = diagnosis.rotation_trial(a, b, perm, "square", PRM, reciprocal=True)
    d = row["reciprocal"]
    assert d["wrong_top"] >= d["applicable"] >= d["contains"] > 0
    assert d["contains_score_zero"] == d["contains"]
    assert d["contains_score_max"] <= diagnosis.EPS


def test_the_slope_and_its_interval():
    idx = e1.draws(1, 1, ["1", "2"], B=200)
    x = np.array([0.0, 1.0, 2.0, 3.0, 0.0, 2.0])
    s = diagnosis.slope(x, 2.0 * x + 1.0, [0, 0, 0, 0, 1, 1], 2, idx)
    assert s["slope"] == pytest.approx(2.0)
    assert s["lo"] == pytest.approx(2.0) and s["hi"] == pytest.approx(2.0)


def test_a6_pairs_each_copy_with_its_oracle_twin():
    variants = [("square", "from_x_axis"), ("square", "around_centre"),
                ("square", "from_minutia_direction")]
    trials = []
    for f in ("1", "2"):
        for cond, level in (("crop", "1"), ("joint", "0"), ("missing", "0")):
            for region, angle in variants:
                for oracle in (False, True):
                    trials.append({"impression": f + "_1", "finger": f, "extractor": "mindtct",
                                   "condition": cond, "level": level, "repeat": "0",
                                   "region": region, "angle": angle, "oracle": oracle,
                                   "rank": 1 if oracle or f == "1" else 3,
                                   "centre_shift_px": "0" if oracle else "12.5"})
    idx = e1.draws(1, 1, ["1", "2"], B=200)
    out = diagnosis.a6(trials, variants, ("mindtct",), ["1", "2"], idx)
    cell = out["hit1_crop_joint"][0]
    assert cell["hit1"]["mean"] == 0.5 and cell["hit1_oracle"]["mean"] == 1.0
    assert cell["gain"]["mean"] == 0.5
    bins = [c for c in out["by_shift"] if c["copies"]]
    assert all(c["from_px"] == 10.0 and c["copies"] == 6 for c in bins)
    with pytest.raises(ValueError, match="twin"):
        diagnosis.oracle_pairs(trials[:-1], ("missing",))
