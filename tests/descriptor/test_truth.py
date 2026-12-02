"""Tests for `implementation/descriptor/truth.py`. Made-up minutiae and
made-up numbers only."""
import numpy as np

from implementation.common import rigid
from implementation.descriptor import descriptor, truth

PRM = (160.0, 9.0, 48.0)


def _set(n=45, seed=11):
    rng = np.random.default_rng(seed)
    return rigid.Minutiae(np.round(rng.uniform(0, 220, (n, 2))), np.round(rng.uniform(0, 360, n)))


def test_true_anchors_in_two_regions():
    true = truth.true_anchors([[0, 1], [2, 3], [4, 5]], [0, 2], [1, 5])
    assert true == [(0, 1)]
    out = {"anchor_a": np.array([2, 0, 0]), "anchor_b": np.array([1, 5, 1])}
    assert truth.rank_in(out, true) == 3
    assert truth.rank_in(out, []) is None


def test_the_rank_of_the_first_true_anchor_pair():
    assert truth.rank(np.array([2, 0, 0]), np.array([1, 5, 1]), [(0, 1)]) == 3
    assert truth.rank(np.array([2, 0]), np.array([1, 5]), []) is None
    assert truth.rank(np.array([2, 0]), np.array([1, 5]), [(7, 7)]) is None

def test_the_place_error_of_a_copy_is_0():
    a = _set()
    e = truth.place_error(a, a, np.arange(5), np.arange(5), [10.0, 5.0], [10.0, 5.0])
    assert e.tolist() == [0.0] * 5
    q = truth.place_order([2, 1, 0], [0, 0, 0], [1.0, 1.0, 0.5])
    assert q.tolist() == [2, 1, 0]

def test_the_a3_differences_of_one_impression_with_itself():
    a = _set()
    d = descriptor.describe(a, "disk", "from_minutia_direction", PRM[0])
    true = [(int(i), int(i)) for i in d["region_minutiae"][:5]]
    got = truth.a3_differences(d, d, true)
    assert len(got) == 20 and max(got) == 0.0

def test_a_copy_keeps_its_partner_and_tiny_windows_keep_nothing_else():
    rng = np.random.default_rng(4)
    a = rigid.Minutiae(np.round(rng.uniform(0, 300, (30, 2))), np.round(rng.uniform(0, 360, 30)))
    da = descriptor.describe(a, "square", "from_x_axis", float("inf"))
    C = truth.candidate_counts(da, da, 1e-6, 1e-6)
    # the identity: each neighbour k of i finds exactly its own copy
    assert np.allclose(np.diag(C), 1.0)
    wide = truth.candidate_counts(da, da, 1e6, 180.0)
    assert np.allclose(wide, 29.0)   # every other minutia of b
