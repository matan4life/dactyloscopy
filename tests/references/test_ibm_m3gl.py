"""Tests for `implementation/references/ibm.py` and `m3gl.py`, the generated
tests of Brief RECS-9. Generated minutiae only."""
import math

import numpy as np
import pytest

from implementation.common import rigid
from implementation.descriptor.descriptor_backends import format_canonical_text
from implementation.references import ibm, m3gl

INVARIANCE_TOLERANCE = 1e-9
BACKENDS = ("rust", "numpy")
# within the s_theta limit of 45 deg, so that M3gl can match the moved copy
TRANSFORMS = ((30.0, 12.5, -40.0), (-40.0, 70.0, 25.0), (5.0, -15.0, 90.0))


def _draw_minutiae(seed, n_minutiae=40):
    random_generator = np.random.default_rng(seed)
    return rigid.Minutiae(random_generator.uniform(0, 300, (n_minutiae, 2)),
                          random_generator.uniform(-180, 180, n_minutiae))


def _round_minutiae(minutiae):
    return rigid.Minutiae(np.round(minutiae.positions), np.round(minutiae.directions))


def _move_minutiae(minutiae, transform):
    return rigid.Minutiae(rigid.apply_transform(transform, minutiae.positions),
                          rigid.wrap_angle(minutiae.directions + transform[0]))


@pytest.mark.parametrize("transform", TRANSFORMS)
def test_the_ibm_features_and_orders_do_not_change_under_a_rotation_and_a_translation(transform):
    minutiae_a, minutiae_c = _draw_minutiae(1), _draw_minutiae(2)
    moved_a, moved_c = _move_minutiae(minutiae_a, transform), _move_minutiae(minutiae_c, transform)
    features, moved_features = ibm.compute_features(minutiae_a), ibm.compute_features(moved_a)
    assert np.allclose(rigid.apply_transform(transform, features["centre"][None])[0],
                       moved_features["centre"], rtol=0.0, atol=INVARIANCE_TOLERANCE)
    assert np.allclose(features["distances_px"], moved_features["distances_px"], rtol=0.0,
                       atol=INVARIANCE_TOLERANCE)
    assert np.array_equal(features["ranks"], moved_features["ranks"])
    for order in ibm.ORDERS:
        ranking = ibm.rank_by_order(order, (minutiae_a, minutiae_c))
        moved_ranking = ibm.rank_by_order(order, (moved_a, moved_c))
        assert np.array_equal(ranking["anchor_a"], moved_ranking["anchor_a"])
        assert np.allclose(ranking["key"], moved_ranking["key"], rtol=0.0,
                           atol=INVARIANCE_TOLERANCE)


def test_the_ibm_order_starts_with_the_minutiae_nearest_to_the_centres():
    minutiae_a, minutiae_b = _draw_minutiae(3), _draw_minutiae(4, 30)
    features_a, features_b = (ibm.compute_features(minutiae) for minutiae in (minutiae_a,
                                                                             minutiae_b))
    ranking = ibm.rank_by_order("ibm", (minutiae_a, minutiae_b))
    assert (ranking["anchor_a"][0], ranking["anchor_b"][0]) == (
        int(np.argmin(features_a["distances_px"])), int(np.argmin(features_b["distances_px"])))
    assert np.all(np.diff(ranking["key"]) >= 0)


@pytest.mark.parametrize("transform", TRANSFORMS)
def test_the_triplets_and_s_inv_do_not_change_under_a_rotation_and_a_translation(transform):
    minutiae_a, minutiae_c = _draw_minutiae(5), _draw_minutiae(6)
    moved_a, moved_c = _move_minutiae(minutiae_a, transform), _move_minutiae(minutiae_c, transform)
    triplets, moved_triplets = m3gl.compute_triplets(minutiae_a), m3gl.compute_triplets(moved_a)
    assert np.array_equal(triplets["minutiae"], moved_triplets["minutiae"])
    assert np.allclose(triplets["sides"], moved_triplets["sides"], rtol=0.0,
                       atol=INVARIANCE_TOLERANCE)
    for key in ("alpha", "beta"):
        assert m3gl.compute_ad_pi(triplets[key], moved_triplets[key]).max() <= INVARIANCE_TOLERANCE
    similarity, _ = m3gl.compute_similarities_numpy(
        [m3gl.compute_triplets(minutiae) for minutiae in (minutiae_a, minutiae_c)], m3gl.PAPER)
    moved_similarity, _ = m3gl.compute_similarities_numpy(
        [m3gl.compute_triplets(minutiae) for minutiae in (moved_a, moved_c)], m3gl.PAPER)
    assert np.abs(similarity - moved_similarity).max() <= INVARIANCE_TOLERANCE


def test_a_mirrored_triplet_does_not_match():
    triangle = rigid.Minutiae(np.array([[0.0, 0.0], [40.0, 5.0], [15.0, 30.0]]),
                              np.array([10.0, 100.0, 220.0]))
    mirrored = rigid.Minutiae(triangle.positions * np.array([-1.0, 1.0]),
                              rigid.wrap_angle(180.0 - triangle.directions))
    triplets = [m3gl.compute_triplets(minutiae) for minutiae in (triangle, triangle, mirrored)]
    same, _ = m3gl.compute_similarities_numpy(triplets[:2], m3gl.PAPER)
    reflected, _ = m3gl.compute_similarities_numpy([triplets[0], triplets[2]], m3gl.PAPER)
    assert same.shape == reflected.shape == (1, 1)
    assert same[0, 0] == 1.0 and reflected[0, 0] == 0.0


@pytest.mark.parametrize("seed", [7, 8, 9])
def test_m_holds_each_minutia_once_and_finds_a_moved_copy(seed):
    minutiae_a = _draw_minutiae(seed)
    matches = m3gl.match_locally((minutiae_a, _draw_minutiae(seed + 30, 35)))
    assert len(set(matches["anchor_a"])) == len(matches["anchor_a"])
    assert len(set(matches["anchor_b"])) == len(matches["anchor_b"])
    moved = m3gl.match_locally((minutiae_a, _move_minutiae(minutiae_a, TRANSFORMS[0])))
    assert np.array_equal(moved["anchor_a"], moved["anchor_b"])
    choice = m3gl.choose_reference(((minutiae_a, _move_minutiae(minutiae_a, TRANSFORMS[0])), moved))
    assert choice["counts"][choice["best"]] == len(moved["anchor_a"])


def test_the_helpers_follow_the_equations_of_the_paper():
    assert m3gl.compute_ad_2pi(1.0, 1.0) == 2.0 * math.pi          # eq. (3): b = a gives 2 pi
    assert m3gl.compute_ad_2pi(1.0, 1.5) == 0.5
    assert m3gl.compute_ad_pi(0.1, 2.0 * math.pi - 0.1) == pytest.approx(0.2)
    assert m3gl.compute_ang((0.0, 0.0), (-1.0, 0.0)) == 0.0          # eq. (4): dx = x_i - x_j
    assert m3gl.compute_ang((0.0, 0.0), (0.0, -1.0)) == math.pi / 2.0
    assert m3gl.compute_ang((0.0, 0.0), (1.0, 0.0)) == math.pi


@pytest.mark.parametrize("seed", [10, 11])
def test_the_rust_kernels_equal_the_numpy_references(seed):
    for minutiae_pair in ((_draw_minutiae(seed), _draw_minutiae(seed + 20, 27)),
                          (_round_minutiae(_draw_minutiae(seed)),
                           _round_minutiae(_draw_minutiae(seed + 40, 33)))):
        for order in ibm.ORDERS:
            _assert_same(*(ibm.rank_by_order(order, minutiae_pair, backend=backend)
                           for backend in BACKENDS))
        triplets_pair = [[m3gl.compute_triplets(minutiae, backend=backend)
                          for minutiae in minutiae_pair] for backend in BACKENDS]
        _assert_same(*triplets_pair)
        matches = [m3gl.match_triplets(triplets_pair[position], backend=backend)
                   for position, backend in enumerate(BACKENDS)]
        _assert_same(*matches)
        _assert_same(*(m3gl.choose_reference((minutiae_pair, matches[0]), backend=backend)
                       for backend in BACKENDS))


def _assert_same(first, second):
    assert format_canonical_text(first) == format_canonical_text(second)


def test_the_parts_give_the_whole_filters():
    minutiae_pair = (_draw_minutiae(12), _draw_minutiae(13, 31))
    for order in ibm.ORDERS:
        _assert_same(ibm.rank_features(order, [ibm.compute_features(minutiae)
                                               for minutiae in minutiae_pair]),
                     ibm.rank_by_order(order, minutiae_pair))
    _assert_same(m3gl.match_triplets([m3gl.compute_triplets(minutiae)
                                      for minutiae in minutiae_pair]),
                 m3gl.match_locally(minutiae_pair))


def test_small_sets():
    one = rigid.Minutiae(np.array([[5.0, 5.0]]), np.array([0.0]))
    empty = rigid.Minutiae(np.zeros((0, 2)), np.zeros(0))
    for backend in BACKENDS:
        assert len(m3gl.compute_triplets(one, backend=backend)["minutiae"]) == 0
        assert len(m3gl.match_locally((one, _draw_minutiae(14)), backend=backend)["anchor_a"]) == 0
        assert len(ibm.rank_by_order("ibm", (empty, _draw_minutiae(15)), backend=backend)[
            "anchor_a"]) == 0
    assert m3gl.choose_reference(((one, one), m3gl.match_locally((one, one))))["best"] == -1


def test_the_sequential_reading_stops_at_the_first_pair_that_reaches_k_min(monkeypatch):
    from implementation.alignment import alignment, prefilter
    from implementation.references import references
    monkeypatch.setattr(alignment, "BACKEND", "numpy")
    minutiae_a = _round_minutiae(_draw_minutiae(16, 30))
    minutiae_b = _move_minutiae(minutiae_a, (20.0, 5.0, -8.0))
    order = ibm.rank_by_order("ibm", (minutiae_a, minutiae_b))
    outside = np.arange(30) % 7 == 3                     # these minutiae leave the alignment set
    map_a = np.where(outside, -1, np.arange(30))
    problem = alignment.Problem(minutiae_a, minutiae_b, 7.5, 18.0)
    for k_min in (5, 31):                                 # 31: more than either set holds
        reading = references.Reading(map_a[order["anchor_a"]], order["anchor_b"], k_min)
        found = [references.search_sequentially(problem, reading, backend=backend)
                 for backend in BACKENDS]
        _assert_same(*found)
        expected = next((position for position, (i, j) in enumerate(
            zip(reading.candidate_i, reading.candidate_j), 1) if i >= 0 and prefilter.search(
                problem, (np.array([i]), np.array([j])))["n"] >= k_min), None)
        assert found[0]["position"] == expected
    assert found[0]["position"] is None
