"""Tests for `implementation/references/mcc.py`, the tests of Brief RECS-8,
Step 0. Generated minutiae only."""
import numpy as np
import pytest

from implementation.common import rigid
from implementation.descriptor.descriptor_backends import format_canonical_text
from implementation.references import mcc

INVARIANCE_TOLERANCE = 1e-9      # a value after a rotation and a translation
BACKENDS = ("rust", "numpy")
TRANSFORMS = ((33.0, 12.5, -40.0), (-128.0, 70.0, 25.0), (175.0, -15.0, 90.0))
APART_DEG = 100.0                # beyond delta_theta = 90 deg
NEAR_DEG = 80.0                  # within delta_theta


def _draw_minutiae(seed, n_minutiae=40):
    random_generator = np.random.default_rng(seed)
    return rigid.Minutiae(random_generator.uniform(0, 300, (n_minutiae, 2)),
                          random_generator.uniform(-180, 180, n_minutiae))


def _move_minutiae(minutiae, transform):
    """`minutiae` under the transform T."""
    return rigid.Minutiae(rigid.apply_transform(transform, minutiae.positions),
                          rigid.wrap_angle(minutiae.directions + transform[0]))


def _map_similarities(ranking):
    """{(k, l): lambda} of a ranking."""
    return {(int(anchor_a), int(anchor_b)): similarity for anchor_a, anchor_b, similarity
            in zip(ranking["anchor_a"], ranking["anchor_b"], ranking["similarity"])}


@pytest.mark.parametrize("backend", BACKENDS)
def test_identity_gives_one_for_every_valid_cylinder(backend):
    minutiae = _draw_minutiae(1)
    valid = mcc.compute_cylinders(minutiae, backend=backend)["valid"]
    similarity_of = _map_similarities(mcc.rank_by_mcc((minutiae, minutiae), backend=backend))
    assert valid.sum() > len(valid) // 2
    assert all(similarity_of[(k, k)] == 1.0 for k in np.nonzero(valid)[0])
    assert all(similarity_of[(k, k)] == 0.0 for k in np.nonzero(~valid)[0])


@pytest.mark.parametrize("transform", TRANSFORMS)
def test_cylinders_and_similarities_do_not_change_under_a_rotation_and_a_translation(transform):
    minutiae_a, minutiae_c = _draw_minutiae(2), _draw_minutiae(3)
    moved_a, moved_c = _move_minutiae(minutiae_a, transform), _move_minutiae(minutiae_c, transform)
    cylinders, moved_cylinders = mcc.compute_cylinders(minutiae_a), mcc.compute_cylinders(moved_a)
    assert np.array_equal(cylinders["valid_cells"], moved_cylinders["valid_cells"])
    assert np.array_equal(cylinders["valid"], moved_cylinders["valid"])
    assert np.allclose(cylinders["values"], moved_cylinders["values"], rtol=0.0,
                       atol=INVARIANCE_TOLERANCE)
    similarity_of = _map_similarities(mcc.rank_by_mcc((minutiae_a, minutiae_c)))
    moved_similarity_of = _map_similarities(mcc.rank_by_mcc((moved_a, moved_c)))
    assert max(abs(similarity_of[key] - moved_similarity_of[key])
               for key in similarity_of) <= INVARIANCE_TOLERANCE


def test_the_printed_sign_of_eq_2_does_not_turn_with_the_minutia(monkeypatch):
    """The deviation of `docs/references-mcc.md`: with eq. (2) as printed,
    the cylinders of a turned impression differ from those of the
    impression."""
    monkeypatch.setattr(mcc, "place_cell_centres", _place_cell_centres_as_printed)
    minutiae = _draw_minutiae(2)
    cylinders, moved_cylinders = (mcc.compute_cylinders(minutiae_set, backend="numpy")
                                  for minutiae_set in (minutiae,
                                                       _move_minutiae(minutiae, TRANSFORMS[0])))
    assert not np.allclose(cylinders["values"], moved_cylinders["values"], rtol=0.0,
                           atol=INVARIANCE_TOLERANCE)


def _place_cell_centres_as_printed(impression, offsets, cell_side_px):
    """Eq. (2) of [MCC] as printed: the offset (u, v) turned by -theta."""
    positions, directions_rad = impression
    cosines, sines = np.cos(directions_rad)[:, None], np.sin(directions_rad)[:, None]
    u, v = offsets[None, :, 0], offsets[None, :, 1]
    x = positions[:, 0, None] + cell_side_px * (cosines * u + sines * v)
    y = positions[:, 1, None] + cell_side_px * (cosines * v - sines * u)
    return np.stack([x, y], -1)


def test_valid_cells_lie_within_the_radius_and_near_the_hull():
    minutiae = _draw_minutiae(4)
    valid_cells = mcc.compute_cylinders(minutiae)["valid_cells"]
    within_radius = mcc.make_grid(mcc.MCC16).is_within_radius
    assert not valid_cells[:, ~within_radius].any()
    assert (valid_cells.sum(1) < within_radius.sum()).any()


@pytest.mark.parametrize("backend", BACKENDS)
def test_directions_100_degrees_apart_give_zero(backend):
    minutiae = _draw_minutiae(5)
    valid = mcc.compute_cylinders(minutiae, backend=backend)["valid"]
    for apart_deg, is_zero in ((APART_DEG, True), (NEAR_DEG, False)):
        turned = _move_minutiae(minutiae, (apart_deg, 0.0, 0.0))
        similarity_of = _map_similarities(mcc.rank_by_mcc((minutiae, turned), backend=backend))
        diagonal = [similarity_of[(k, k)] for k in np.nonzero(valid)[0]]
        assert all((similarity == 0.0) == is_zero for similarity in diagonal)


@pytest.mark.parametrize("seed", [6, 7, 8])
def test_the_rust_kernel_equals_the_numpy_reference(seed):
    for minutiae_pair in ((_draw_minutiae(seed), _draw_minutiae(seed + 10, 25)),
                          (_round_minutiae(_draw_minutiae(seed)),
                           _round_minutiae(_draw_minutiae(seed + 20, 33)))):   # rounded: ties
        _assert_same_outputs(minutiae_pair)


def _round_minutiae(minutiae):
    return rigid.Minutiae(np.round(minutiae.positions), np.round(minutiae.directions))


def _assert_same_outputs(minutiae_pair):
    for minutiae in minutiae_pair:
        rust_output, numpy_output = (mcc.compute_cylinders(minutiae, backend=backend)
                                     for backend in BACKENDS)
        assert format_canonical_text(rust_output) == format_canonical_text(numpy_output)
    rust_output, numpy_output = (mcc.rank_by_mcc(minutiae_pair, backend=backend)
                                 for backend in BACKENDS)
    assert format_canonical_text(rust_output) == format_canonical_text(numpy_output)


def test_small_sets_agree_and_give_no_valid_cylinder():
    points = {"one": [[10.0, 10.0]], "two": [[10.0, 10.0], [40.0, 10.0]],
              "line": [[0.0, 0.0], [10.0, 10.0], [20.0, 20.0], [30.0, 30.0]],
              "repeated": [[5.0, 5.0], [5.0, 5.0], [50.0, 5.0], [20.0, 60.0]]}
    for rows in points.values():
        minutiae = rigid.Minutiae(np.array(rows), np.linspace(-30.0, 30.0, len(rows)))
        _assert_same_outputs((minutiae, minutiae))
    single = rigid.Minutiae(np.array(points["one"]), np.zeros(1))
    assert not mcc.compute_cylinders(single)["valid"].any()
    empty = rigid.Minutiae(np.zeros((0, 2)), np.zeros(0))
    assert len(mcc.rank_by_mcc((empty, _draw_minutiae(9)))["anchor_a"]) == 0


def test_the_hull_of_points_on_a_line_and_of_a_square():
    assert mcc.build_hull(np.array([[0.0, 0.0], [1.0, 1.0], [2.0, 2.0]])) == [(0.0, 0.0),
                                                                              (2.0, 2.0)]
    square = mcc.build_hull(np.array([[0.0, 0.0], [4.0, 0.0], [4.0, 4.0], [0.0, 4.0],
                                      [2.0, 2.0]]))
    assert square == [(0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0)]
    points = np.array([[2.0, 2.0], [7.0, 2.0], [7.1, 2.0], [-3.0, -3.0]])
    assert mcc.is_near_hull(points, square, 9.0).tolist() == [True, True, False, False]


def test_n_max_counts_the_cells_within_the_radius():
    parameters = mcc.MCC16
    side_px = 2.0 * parameters.radius_px / parameters.n_spatial_cells
    steps = np.arange(1, parameters.n_spatial_cells + 1) - (parameters.n_spatial_cells + 1) / 2.0
    distances_px = side_px * np.hypot(steps[:, None], steps[None, :])
    assert mcc.count_max_cells() == (int((distances_px <= parameters.radius_px).sum())
                                     * parameters.n_directional_cells)


@pytest.mark.parametrize("backend", BACKENDS)
def test_stored_cylinders_give_the_mcc_ranking(backend):
    minutiae_pair = (_draw_minutiae(14), _draw_minutiae(15, 31))
    cylinders_pair = [mcc.compute_cylinders(minutiae, backend=backend)
                      for minutiae in minutiae_pair]
    assert format_canonical_text(cylinders_pair[1]) == format_canonical_text(
        mcc.compute_cylinders(minutiae_pair[1], backend="numpy"))
    assert format_canonical_text(mcc.rank_cylinders(cylinders_pair, backend=backend)) == (
        format_canonical_text(mcc.rank_by_mcc(minutiae_pair, backend=backend)))
