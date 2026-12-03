"""Tests for `implementation/descriptor/baseline.py`. Made-up minutiae only."""
import numpy as np

from implementation.common import rigid
from implementation.descriptor import baseline, descriptor, truth
from implementation.studies.e1 import e1_real

SQUARE_SIDE_PX = 160.0
N_NEIGHBOURS = 3
N_NEIGHBOURS_OVER_CAP = 8   # more neighbours than the small regions of the tests hold


def test_a_profile_leaves_out_its_own_minutia():
    distances = np.array([[0.0, 0.0, 5.0], [0.0, 0.0, 3.0], [5.0, 3.0, 0.0]])
    profiles = baseline.compute_profiles(distances, N_NEIGHBOURS_OVER_CAP)
    assert profiles.shape == (3, 2)
    assert profiles[0].tolist() == [0.0, 5.0] and profiles[1].tolist() == [0.0, 3.0]
    assert profiles[2].tolist() == [3.0, 5.0]
    assert baseline.compute_profiles(distances, 1)[2].tolist() == [3.0]


def test_the_identity_copy_scores_0_and_comes_first():
    minutiae_a = _make_random_minutiae()
    permutation = np.random.default_rng(1).permutation(len(minutiae_a.directions))
    minutiae_b = rigid.Minutiae(minutiae_a.positions[permutation],
                                minutiae_a.directions[permutation])
    description_a = descriptor.describe(minutiae_a, "square", "from_x_axis", SQUARE_SIDE_PX)
    description_b = descriptor.describe(minutiae_b, "square", "from_x_axis", SQUARE_SIDE_PX)
    copy_of = {int(i): j for j, i in enumerate(permutation)}
    true_anchor_pairs = truth.find_true_anchor_pairs(
        [(i, copy_of[i]) for i in range(len(minutiae_a.directions))],
        description_a["region_minutiae"], description_b["region_minutiae"])
    for n_neighbours in baseline.K_VALUES:
        order = baseline.order_anchor_pairs(description_a, description_b, n_neighbours)
        assert order["anchor_pairs_defined"] and order["k_used"] == n_neighbours
        assert e1_real.find_true_anchor_rank(order, true_anchor_pairs) == 1
        score_of = {(int(i), int(j)): score
                    for i, j, score in zip(order["anchor_a"], order["anchor_b"], order["score"])}
        assert all(score_of[anchor_pair] == 0.0 for anchor_pair in true_anchor_pairs)


def _make_random_minutiae(n_minutiae=40, seed=7):
    random_generator = np.random.default_rng(seed)
    return rigid.Minutiae(np.round(random_generator.uniform(0, 200, (n_minutiae, 2))),
                          np.round(random_generator.uniform(0, 360, n_minutiae)))


def test_the_order_is_score_then_anchor_a_then_anchor_b():
    minutiae_a, minutiae_b = _make_random_minutiae(seed=2), _make_random_minutiae(seed=3)
    order = baseline.compare((minutiae_a, minutiae_b),
                             baseline.Setting(N_NEIGHBOURS, SQUARE_SIDE_PX))
    keys = list(
        zip(order["score"].tolist(), order["anchor_a"].tolist(), order["anchor_b"].tolist()))
    assert keys == sorted(keys)
    assert len(keys) == len(set((i, j) for _, i, j in keys))


def test_k_is_capped_by_the_regions_and_a_region_of_one_gives_nothing():
    minutiae = rigid.Minutiae(np.array([[0.0, 0.0], [10.0, 0.0], [0.0, 20.0]]), np.zeros(3))
    setting = baseline.Setting(N_NEIGHBOURS_OVER_CAP, SQUARE_SIDE_PX)
    order = baseline.compare((minutiae, minutiae), setting)
    assert order["k_used"] == 2 and len(order["anchor_a"]) == 9
    single_minutia = rigid.Minutiae(np.array([[0.0, 0.0]]), np.zeros(1))
    order = baseline.compare((minutiae, single_minutia), setting)
    assert not order["anchor_pairs_defined"] and len(order["anchor_a"]) == 0
