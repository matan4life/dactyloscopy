"""Tests for `implementation/descriptor/perturb.py`. Made-up minutiae only."""
import math

import numpy as np
import pytest

from implementation.common import declarations, rigid
from implementation.descriptor import perturb
from implementation.studies.e1 import e1

N_IMPRESSIONS = 80          # fvc2002/DB1_B: 10 fingers, 8 impressions
N_EXTRACTORS = 2
N_ROTATION_FACTORS = 7
ANGLE_TOLERANCE_DEG = 48.0
JOINT_ROTATION_DEG = 10.0   # the one joint row of the tests
JOINT_OVERLAP_SHARE = 0.8
N_MINUTIAE = 40             # the made-up impression
CENTRE = (100.0, 90.0)      # its centre, px


def test_the_count_rounds_half_up():
    assert perturb.compute_count(0.5, 3) == 2
    assert perturb.compute_count(0.25, 2) == 1
    assert perturb.compute_count(0.2, 2) == 0


def test_the_conditions_give_the_load_of_the_declaration():
    declaration = _read_declaration()
    conditions = perturb.list_conditions(declaration)
    repeats = declaration["repeats"]["random"]
    trials_per_impression = sum(repeats if condition in perturb.RANDOM else 1
                                for condition, _, _ in conditions)
    trials_per_impression += sum(repeats for condition, _, _ in conditions
                                 if condition in perturb.ORACLE)
    assert trials_per_impression == declaration["repeats"]["per_impression_extractor_variant"]
    assert (N_IMPRESSIONS * N_EXTRACTORS * len(declaration["scope"]["variants"])
            * trials_per_impression == declaration["repeats"]["trials"])
    rotations_deg = [value for condition, _, value in conditions if condition == "rotation"]
    assert (rotations_deg[:N_ROTATION_FACTORS] == [
        factor * ANGLE_TOLERANCE_DEG for factor in declaration["conditions"]["rotation_factors"]])
    assert rotations_deg[N_ROTATION_FACTORS:] == [90.0, 180.0]


def _read_declaration():
    declaration, _ = declarations.read_without_approval(".", e1.DECLARATION)
    declaration["levels"] = dict(declaration["levels"],
                                 joint_rows=[{"rotation_deg": JOINT_ROTATION_DEG,
                                              "overlap_share": JOINT_OVERLAP_SHARE}])
    return declaration


def test_a_rotation_about_a_centre():
    rotated = perturb.rotate([[2.0, 1.0]], [1.0, 1.0], 90.0)
    assert rotated[0] == pytest.approx([1.0, 2.0])


def test_the_hull_and_the_points_inside():
    points = np.array([[0, 0], [4, 0], [4, 4], [0, 4], [2, 2], [2, 0]], float)
    hull = perturb.compute_convex_hull(points)
    assert sorted(map(tuple, hull.tolist())) == [(0, 0), (0, 4), (4, 0), (4, 4)]
    assert list(perturb.is_inside_polygon(hull, [[1, 1], [4, 2], [5, 1]])) == [True, True, False]
    random_generator = np.random.default_rng(1)
    draws = perturb.draw_uniform_in_hull(points, 50, random_generator)
    assert len(draws) == 50 and perturb.is_inside_polygon(hull, draws).all()
    again = perturb.draw_uniform_in_hull(points, 50, np.random.default_rng(1))
    assert np.array_equal(draws, again)
    with pytest.raises(ValueError):
        perturb.draw_uniform_in_hull([[0, 0], [1, 1], [2, 2]], 1, random_generator)


def test_a_translated_copy():
    minutiae_a, centre, permutation = (_make_random_minutiae(), np.array(CENTRE),
                                       _make_permutation())
    minutiae_b, source, oracle_centre = _make_deterministic_copy("translation", (17.0, -11.0))
    assert np.array_equal(source, permutation)
    assert (np.array_equal(minutiae_b.positions, minutiae_a.positions[permutation] + [17.0, -11.0])
            and np.array_equal(minutiae_b.directions, minutiae_a.directions[permutation]))
    assert np.array_equal(oracle_centre, centre + [17.0, -11.0])


def _make_random_minutiae(n_minutiae=N_MINUTIAE, seed=5):
    random_generator = np.random.default_rng(seed)
    return rigid.Minutiae(np.round(random_generator.uniform(0, 200, (n_minutiae, 2))),
                          np.round(random_generator.uniform(0, 360, n_minutiae)))


def _make_permutation():
    return np.random.default_rng(2).permutation(N_MINUTIAE)


def _make_deterministic_copy(condition, value):
    """The copy of the impression about CENTRE, with the permutation."""
    return perturb.make(_make_plan(), _make_impression(_make_permutation()),
                        perturb.CopyCondition(condition, 0, value, 0))


def _make_plan():
    return perturb.CopyPlan(3, 0, 1, [], _read_declaration())


def _make_impression(permutation=None):
    """The impression about CENTRE, with mindtct."""
    return perturb.Impression(0, 0, "mindtct", _make_random_minutiae(), np.array(CENTRE),
                              permutation)


def test_a_rotated_copy():
    minutiae_a, centre, permutation = (_make_random_minutiae(), np.array(CENTRE),
                                       _make_permutation())
    minutiae_b, _, oracle_centre = _make_deterministic_copy("rotation", 30.0)
    assert np.allclose(minutiae_b.positions,
                       perturb.rotate(minutiae_a.positions, centre, 30.0)[permutation])
    assert np.allclose(minutiae_b.directions, (minutiae_a.directions[permutation] + 30.0) % 360.0)
    assert np.array_equal(oracle_centre, centre)


def test_a_scaled_copy():
    minutiae_a, centre, permutation = (_make_random_minutiae(), np.array(CENTRE),
                                       _make_permutation())
    minutiae_b, _, _ = _make_deterministic_copy("scale", 1.1)
    assert np.allclose(minutiae_b.positions,
                       (1.1 * (minutiae_a.positions - centre) + centre)[permutation])


def test_a_deterministic_copy_needs_the_permutation():
    with pytest.raises(ValueError, match="permutation"):
        perturb.make(_make_plan(), _make_impression(),
                     perturb.CopyCondition("identity", 0, None, 0))


def test_a_copy_without_some_minutiae():
    unpaired_share = _read_declaration()["levels"]["u"]["mindtct"]
    _, source, _ = _make_random_copy("missing", 1.0)
    assert (len(source) == N_MINUTIAE - perturb.compute_count(unpaired_share, N_MINUTIAE)
            and len(set(source)) == len(source) and source.min() >= 0)


def _make_random_copy(condition, value):
    """The copy of the impression about CENTRE; the condition draws its own
    permutation."""
    return perturb.make(_make_plan(), _make_impression(),
                        perturb.CopyCondition(condition, 0, value, 0))


def test_a_copy_with_spurious_minutiae():
    minutiae_a, unpaired_share = (_make_random_minutiae(),
                                  _read_declaration()["levels"]["u"]["mindtct"])
    minutiae_b, source, _ = _make_random_copy("spurious", 0.5)
    assert len(source) == N_MINUTIAE + perturb.compute_count(0.5 * unpaired_share, N_MINUTIAE)
    assert (source == -1).sum() == perturb.compute_count(0.5 * unpaired_share, N_MINUTIAE)
    is_kept = source >= 0
    assert np.array_equal(minutiae_b.positions[is_kept], minutiae_a.positions[source[is_kept]])


def test_a_cropped_copy():
    _, source, _ = _make_random_copy("crop", 0.5)
    assert len(source) == perturb.compute_count(0.5, N_MINUTIAE)


def test_a_joint_copy():
    unpaired_share = _read_declaration()["levels"]["u"]["mindtct"]
    minutiae_b, source, _ = _make_random_copy("joint", None)
    n_left = perturb.compute_count(JOINT_OVERLAP_SHARE, N_MINUTIAE)
    assert len(source) == n_left
    assert (source == -1).sum() == perturb.compute_count(unpaired_share, n_left)
    minutiae_b_again, source_again, _ = _make_random_copy("joint", None)
    assert np.array_equal(minutiae_b.positions,
                          minutiae_b_again.positions) and np.array_equal(source, source_again)


def test_the_crop_keeps_one_side():
    minutiae = rigid.Minutiae(np.array([[float(x), 0.0] for x in range(10)]), np.zeros(10))
    random_generator = np.random.default_rng(0)
    cut_direction_rad = math.radians(np.random.default_rng(0).uniform(0.0, 360.0))
    _, source = perturb.crop(perturb.Copy(minutiae, np.arange(10)), 0.3, random_generator)
    projections = (minutiae.positions
                   @ np.array([math.cos(cut_direction_rad), math.sin(cut_direction_rad)]))
    assert sorted(source.tolist()) == sorted(np.argsort(projections, kind="stable")[:3].tolist())
