"""Tests for `implementation/descriptor/baseline.py`. Made-up minutiae only."""
import numpy as np

from implementation.common import rigid
from implementation.descriptor import baseline, descriptor, truth
from implementation.studies.e1 import e1_real


def _set(n=40, seed=7):
    rng = np.random.default_rng(seed)
    return rigid.Minutiae(np.round(rng.uniform(0, 200, (n, 2))), np.round(rng.uniform(0, 360, n)))


def test_a_profile_leaves_out_its_own_minutia():
    D = np.array([[0.0, 0.0, 5.0], [0.0, 0.0, 3.0], [5.0, 3.0, 0.0]])
    v = baseline.profiles(D, 8)
    assert v.shape == (3, 2)
    assert v[0].tolist() == [0.0, 5.0] and v[1].tolist() == [0.0, 3.0]
    assert v[2].tolist() == [3.0, 5.0]
    assert baseline.profiles(D, 1)[2].tolist() == [3.0]


def test_the_identity_copy_scores_0_and_comes_first():
    a = _set()
    perm = np.random.default_rng(1).permutation(len(a.t))
    b = rigid.Minutiae(a.p[perm], a.t[perm])
    da = descriptor.describe(a, "square", "from_x_axis", 160.0)
    db = descriptor.describe(b, "square", "from_x_axis", 160.0)
    copy = {int(s): q for q, s in enumerate(perm)}
    true = truth.true_anchors([(i, copy[i]) for i in range(len(a.t))],
                              da["region_minutiae"], db["region_minutiae"])
    for k in baseline.K_VALUES:
        o = baseline.order(da, db, k)
        assert o["anchor_pairs_defined"] and o["k_used"] == k
        assert e1_real.rank_of(o, true) == 1
        score = {(int(i), int(j)): s for i, j, s in zip(o["anchor_a"], o["anchor_b"], o["score"])}
        assert all(score[t] == 0.0 for t in true)


def test_the_order_is_score_then_anchor_a_then_anchor_b():
    a, b = _set(seed=2), _set(seed=3)
    o = baseline.compare(a, b, 3, 160.0)
    keys = list(zip(o["score"].tolist(), o["anchor_a"].tolist(), o["anchor_b"].tolist()))
    assert keys == sorted(keys)
    assert len(keys) == len(set((x, y) for _, x, y in keys))


def test_k_is_capped_by_the_regions_and_a_region_of_one_gives_nothing():
    a = rigid.Minutiae(np.array([[0.0, 0.0], [10.0, 0.0], [0.0, 20.0]]), np.zeros(3))
    o = baseline.compare(a, a, 8, 160.0)
    assert o["k_used"] == 2 and len(o["anchor_a"]) == 9
    one = rigid.Minutiae(np.array([[0.0, 0.0]]), np.zeros(1))
    o = baseline.compare(a, one, 8, 160.0)
    assert not o["anchor_pairs_defined"] and len(o["anchor_a"]) == 0
