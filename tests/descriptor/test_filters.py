"""Tests for `implementation/descriptor/filters.py`. Made-up minutiae only."""
import numpy as np

from implementation.common import rigid
from implementation.descriptor import filters

PUBLISHED = (160.0, 9.0, 48.0)


def _pair(seed=6, n=40):
    rng = np.random.default_rng(seed)
    a = rigid.Minutiae(np.round(rng.uniform(100, 300, (n, 2))), np.round(rng.uniform(0, 360, n)))
    perm = np.random.default_rng(2).permutation(n)
    T = (0.0, 17.0, -11.0)
    b = rigid.Minutiae(rigid.apply(T, a.p)[perm], a.t[perm])
    return a, b, perm, T


def test_each_filter_ranks_every_anchor_pair_and_finds_a_translation():
    a, b, perm, T = _pair()
    copy = {int(s): q for q, s in enumerate(perm)}
    ctx = {"published": PUBLISHED, "tuned": (220.0, 3.5, 48.0), "transform": T,
           "baseline_k": 6, "random_key": [1, 2, 0, 0]}
    first = {}
    for name in filters.FILTERS:
        rk = filters.ranked(name, a, b, ctx)
        n = len(rk["anchor_a"])
        assert n > 0 and len(set(zip(rk["anchor_a"].tolist(), rk["anchor_b"].tolist()))) == n
        first[name] = copy[int(rk["anchor_a"][0])] == int(rk["anchor_b"][0])
    assert all(first[k] for k in ("published", "tuned", "oracle", "baseline", "place"))
    r1 = filters.ranked("random", a, b, ctx)
    r2 = filters.ranked("random", a, b, ctx)
    assert np.array_equal(r1["anchor_a"], r2["anchor_a"])
