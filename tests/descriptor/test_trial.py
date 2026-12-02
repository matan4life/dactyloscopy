"""Tests for `implementation/descriptor/trial.py`. Made-up minutiae and
made-up numbers only."""
import math

import numpy as np
import pytest

from implementation.common import rigid
from implementation.descriptor import descriptor, trial

PRM = (160.0, 9.0, 48.0)
VARIANTS = [("square", "from_x_axis"), ("square", "around_centre"),
            ("square", "from_minutia_direction"), ("disk", "from_x_axis"),
            ("disk", "around_centre"), ("disk", "from_minutia_direction")]


def _set(n=45, seed=11):
    rng = np.random.default_rng(seed)
    return rigid.Minutiae(np.round(rng.uniform(0, 220, (n, 2))), np.round(rng.uniform(0, 360, n)))


def test_the_identity_copy_is_found_exactly():
    a = _set()
    perm = np.random.default_rng(3).permutation(len(a.t))
    b = rigid.Minutiae(a.p[perm], a.t[perm])
    for v in VARIANTS:
        da = descriptor.describe(a, v[0], v[1], PRM[0])
        row, trues, _ = trial.measure(a, b, perm, v, PRM, 0.3, da)
        assert row["G"] == row["n_a"] == row["n_b"] and row["rank"] == 1
        assert row["true_exact"] == row["G"] and row["over_bound"] == 0
        assert all(t["correct"] == t["bound"] == t["present"] == row["n_a"] - 1 for t in trues)

def test_a_region_of_one_minutia_gives_no_true_anchor_pair():
    a = _set()
    v = ("square", "from_x_axis")
    da = descriptor.describe(a, v[0], v[1], PRM[0])
    k = int(da["region_minutiae"][0])
    b = rigid.Minutiae(a.p[[k]], a.t[[k]])
    row, trues, _ = trial.measure(a, b, np.array([k]), v, PRM, 0.3, da)
    assert row["n_b"] == 1 and not row["anchor_pairs_defined"]
    assert row["G"] == 0 and row["rank"] is None and trues == []

def test_a_list_check_finds_a_real_difference():
    a = _set()
    perm = np.arange(len(a.t))
    v = ("square", "from_x_axis")
    da = descriptor.describe(a, v[0], v[1], PRM[0])
    _, _, ref = trial.measure(a, a, perm, v, PRM, 0.3, da)
    moved = rigid.Minutiae(a.p + np.random.default_rng(0).normal(0, 4.0, a.p.shape), a.t)
    _, _, got = trial.measure(a, moved, perm, v, PRM, 0.3, da)
    assert trial.check_list(ref, got, v[1], PRM, v[0], a, da) == "failed"
    assert trial.check_list(ref, ref, v[1], PRM, v[0], a, da) == "equal"

def test_the_boundary_gap():
    m = rigid.Minutiae(np.array([[80.0, 0.0], [10.0, 10.0]]), np.zeros(2))
    assert trial.boundary_gap(m, [0.0, 0.0], "square", 160.0) == 0.0
    r = 160.0 / math.sqrt(math.pi)
    m = rigid.Minutiae(np.array([[r + 0.5, 0.0]]), np.zeros(1))
    assert trial.boundary_gap(m, [0.0, 0.0], "disk", 160.0) == pytest.approx(0.5)
