"""Tests for `implementation/descriptor/filters.py`. Made-up minutiae only."""
import numpy as np

from implementation.common import rigid
from implementation.descriptor import filters

PUBLISHED = (160.0, 9.0, 48.0)
BASELINE_K = 6


def test_each_filter_ranks_every_anchor_pair_and_finds_a_translation():
    minutiae_a, minutiae_b, permutation, transform = _make_minutiae_and_copy()
    copy_of = {int(i): j for j, i in enumerate(permutation)}
    context = {"published": PUBLISHED, "tuned": (220.0, 3.5, 48.0), "transform": transform,
               "baseline_k": BASELINE_K, "random_key": [1, 2, 0, 0]}
    first = {}
    for name in filters.FILTERS:
        ranking = filters.rank_anchor_pairs(name, (minutiae_a, minutiae_b), context)
        n_ranked = len(ranking["anchor_a"])
        assert n_ranked > 0 and len(
            set(zip(ranking["anchor_a"].tolist(), ranking["anchor_b"].tolist()))) == n_ranked
        first[name] = copy_of[int(ranking["anchor_a"][0])] == int(ranking["anchor_b"][0])
    assert all(first[filter_name]
               for filter_name in ("published", "tuned", "oracle", "baseline", "place"))
    first_random = filters.rank_anchor_pairs("random", (minutiae_a, minutiae_b), context)
    second_random = filters.rank_anchor_pairs("random", (minutiae_a, minutiae_b), context)
    assert np.array_equal(first_random["anchor_a"], second_random["anchor_a"])


def _make_minutiae_and_copy(seed=6, n_minutiae=40):
    random_generator = np.random.default_rng(seed)
    minutiae_a = rigid.Minutiae(np.round(random_generator.uniform(100, 300, (n_minutiae, 2))),
                                np.round(random_generator.uniform(0, 360, n_minutiae)))
    permutation = np.random.default_rng(2).permutation(n_minutiae)
    transform = (0.0, 17.0, -11.0)
    minutiae_b = rigid.Minutiae(rigid.apply_transform(
        transform, minutiae_a.positions)[permutation], minutiae_a.directions[permutation])
    return minutiae_a, minutiae_b, permutation, transform
