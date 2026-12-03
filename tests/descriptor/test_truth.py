"""Tests for `implementation/descriptor/truth.py`. Made-up minutiae and
made-up numbers only."""
import numpy as np

from implementation.common import rigid
from implementation.descriptor import descriptor, truth

PARAMETERS = (160.0, 9.0, 48.0)
TINY_DISTANCE_TOLERANCE_PX = 1e-6
TINY_ANGLE_TOLERANCE_DEG = 1e-6
WIDE_DISTANCE_TOLERANCE_PX = 1e6
WIDE_ANGLE_TOLERANCE_DEG = 180.0


def test_true_anchors_in_two_regions():
    true_anchor_pairs = truth.find_true_anchor_pairs([[0, 1], [2, 3], [4, 5]], [0, 2], [1, 5])
    assert true_anchor_pairs == [(0, 1)]
    out = {"anchor_a": np.array([2, 0, 0]), "anchor_b": np.array([1, 5, 1])}
    assert truth.find_rank_in_order(out, true_anchor_pairs) == 3
    assert truth.find_rank_in_order(out, []) is None


def test_the_rank_of_the_first_true_anchor_pair():
    assert truth.find_rank(np.array([2, 0, 0]), np.array([1, 5, 1]), [(0, 1)]) == 3
    assert truth.find_rank(np.array([2, 0]), np.array([1, 5]), []) is None
    assert truth.find_rank(np.array([2, 0]), np.array([1, 5]), [(7, 7)]) is None


def test_the_place_error_of_a_copy_is_0():
    minutiae = _make_random_minutiae()
    place_error_px = truth.compute_place_error((minutiae, minutiae), (np.arange(5), np.arange(5)),
                                               ([10.0, 5.0], [10.0, 5.0]))
    assert place_error_px.tolist() == [0.0] * 5
    ranking = truth.order_by_place_error([2, 1, 0], [0, 0, 0], [1.0, 1.0, 0.5])
    assert ranking.tolist() == [2, 1, 0]


def _make_random_minutiae(n_minutiae=45, seed=11):
    random_generator = np.random.default_rng(seed)
    return rigid.Minutiae(np.round(random_generator.uniform(0, 220, (n_minutiae, 2))),
                          np.round(random_generator.uniform(0, 360, n_minutiae)))


def test_the_a3_differences_of_one_impression_with_itself():
    minutiae = _make_random_minutiae()
    description = descriptor.describe(minutiae, "disk", "from_minutia_direction", PARAMETERS[0])
    true_anchor_pairs = [(int(i), int(i)) for i in description["region_minutiae"][:5]]
    got = truth.compute_a3_differences(description, description, true_anchor_pairs)
    assert len(got) == 20 and max(got) == 0.0


def test_a_copy_keeps_its_partner_and_tiny_windows_keep_nothing_else():
    random_generator = np.random.default_rng(4)
    minutiae = rigid.Minutiae(np.round(random_generator.uniform(0, 300, (30, 2))),
                              np.round(random_generator.uniform(0, 360, 30)))
    description = descriptor.describe(minutiae, "square", "from_x_axis", float("inf"))
    counts = truth.count_candidates((description, description),
                                    (TINY_DISTANCE_TOLERANCE_PX, TINY_ANGLE_TOLERANCE_DEG))
    # the identity: each neighbour k of i finds exactly its own copy
    assert np.allclose(np.diag(counts), 1.0)
    wide_counts = truth.count_candidates((description, description),
                                         (WIDE_DISTANCE_TOLERANCE_PX, WIDE_ANGLE_TOLERANCE_DEG))
    assert np.allclose(wide_counts, 29.0)   # every other minutia of b
