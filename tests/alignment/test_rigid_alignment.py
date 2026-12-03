"""Tests for `rigid.py` and `alignment.py`, on made-up minutiae only."""
import numpy as np
import pytest

from implementation.alignment import alignment
from implementation.common import rigid
from tests.synthetic import (Capture, MasterShape, make_impression_minutiae, make_master_minutiae,
                             round_minutiae)

IDENTITY = (0.0, 0.0, 0.0)
FIT_SEED = 1
N_POINTS = 20
POINT_RANGE_PX = 300
FIT_TRANSFORM = (37.5, 12.0, -40.0)
OTHER_TRANSFORM = (-100.0, 3.0, 4.0)
IDENTITY_ERROR_LIMIT = 1e-9
BATCH_SEED = 2
BATCH_N_MINUTIAE = 40
BATCH_TRANSFORM = (20.0, 30.0, -10.0)
N_HYPOTHESES = 50
MAX_HYPOTHESIS_TRANSLATION_PX = 50
TOLERANCE_PX = 8.0
TOLERANCE_DEG = 20.0
POSE_SEED = 3
POSE_TRANSFORM = (25.0, 40.0, -30.0)
N_POSE_CANDIDATES = 5
CHECK_POINT_PX = 150
MAX_LOST_MATCHES = 3         # the noise may lose up to 3 shared minutiae
EXCLUSIVE_SUPPORT_LIMIT = 5
SECOND_SEED = 4
SECOND_N_MINUTIAE = 30
SECOND_SIZE_PX = 150
FIRST_SHIFT_PX = (10, 10)
SECOND_TRANSFORM = (90.0, 400.0, 10.0)
N_SECOND_COPY = 25
N_SECOND_CANDIDATES = 10
SECOND_K_MIN = 10
ROTATION_ERROR_LIMIT_DEG = 1e-6
FROZEN_SEED = 12
N_FROZEN_TRIALS = 24
MIN_MINUTIAE = 15
MAX_MINUTIAE = 70
MAX_ROTATION_DEG = 40
MAX_TRANSLATION_PX = 40
ROUNDING_PERIOD = 4          # the first two trials of each four round their minutiae
FROZEN_TOLERANCES = ((8.0, 24.0), (5.0, 10.0), (20.0, 45.0))
N_CANDIDATES = 30
NARROW_SEED = 13
NARROW_N_MINUTIAE = 50
NARROW_TRANSFORM = (15.0, 20.0, -10.0)
NARROW_SPREAD_DEG = 2
N_NARROW_HYPOTHESES = 32
NARROW_MAX_TRANSLATION_PX = 40
CHUNK_TOLERANCE_DEG = 24.0


def test_fit_recovers_a_transform_and_compose_inverts():
    random_generator = np.random.default_rng(FIT_SEED)
    points = random_generator.uniform(0, POINT_RANGE_PX, (N_POINTS, 2))
    got = rigid.fit_transform(points, rigid.apply_transform(FIT_TRANSFORM, points))
    assert got == pytest.approx(FIT_TRANSFORM)
    assert rigid.fit_transform(points[:1], points[:1]) is None
    identity = rigid.compose_transforms(rigid.invert_transform(FIT_TRANSFORM), FIT_TRANSFORM)
    assert identity == pytest.approx(IDENTITY, abs=IDENTITY_ERROR_LIMIT)
    assert (rigid.apply_transform(rigid.compose_transforms(OTHER_TRANSFORM, FIT_TRANSFORM), points)
            == pytest.approx(rigid.apply_transform(OTHER_TRANSFORM,
                                                   rigid.apply_transform(FIT_TRANSFORM, points))))


def test_match_takes_mutual_nearest_inside_both_tolerances():
    minutiae_a = rigid.Minutiae(np.array([[0.0, 0], [10, 0]]), np.array([0.0, 0]))
    minutiae_b = rigid.Minutiae(np.array([[1.0, 0], [2, 0], [10, 3]]), np.array([0.0, 90, 0]))
    assert (rigid.match_by_position(IDENTITY, (minutiae_a, minutiae_b), 5).tolist()
            == [[0, 0], [1, 2]])
    # b1 is nearer to a0, but its direction is 90 deg off
    near_a = rigid.Minutiae(np.array([[2.0, 0]]), np.array([0.0]))
    assert rigid.match(IDENTITY, (near_a, minutiae_b), (5, 20)).tolist() == [[0, 0]]
    assert rigid.match_by_position(IDENTITY, (near_a, minutiae_b), 5).tolist() == [[0, 1]]
    # a tie takes the lower index
    tied_b = rigid.Minutiae(np.array([[1.0, 0], [-1, 0]]), np.array([0.0, 0]))
    tied_a = rigid.Minutiae(np.array([[0.0, 0]]), np.array([0.0]))
    assert rigid.match_by_position(IDENTITY, (tied_a, tied_b), 5).tolist() == [[0, 0]]
    assert rigid.count_exclusive([[0, 0], [1, 2]], [[0, 0]]) == 1


def test_the_batched_count_equals_the_match_rule():
    random_generator = np.random.default_rng(BATCH_SEED)
    master = make_master_minutiae(random_generator, MasterShape(n_minutiae=BATCH_N_MINUTIAE))
    minutiae_a, _ = make_impression_minutiae(random_generator, master, Capture(IDENTITY))
    minutiae_b, _ = make_impression_minutiae(random_generator, master, Capture(BATCH_TRANSFORM))
    rotations_deg = random_generator.uniform(-180, 180, N_HYPOTHESES)
    translations_px = random_generator.uniform(-MAX_HYPOTHESIS_TRANSLATION_PX,
                                               MAX_HYPOTHESIS_TRANSLATION_PX, (N_HYPOTHESES, 2))
    _assert_count_equals_match_rule(
        rotations_deg, translations_px,
        alignment.Problem(minutiae_a, minutiae_b, TOLERANCE_PX, TOLERANCE_DEG))


def test_search_recovers_the_pose_of_a_noisy_impression():
    random_generator = np.random.default_rng(POSE_SEED)
    master = make_master_minutiae(random_generator)
    minutiae_a, master_index_a = make_impression_minutiae(
        random_generator, master, Capture(IDENTITY))
    minutiae_b, master_index_b = make_impression_minutiae(
        random_generator, master, Capture(POSE_TRANSFORM))
    problem = alignment.Problem(minutiae_a, minutiae_b, TOLERANCE_PX, TOLERANCE_DEG)
    found = alignment.search(problem, n_candidates=N_POSE_CANDIDATES)
    true_transform = rigid.compose_transforms(POSE_TRANSFORM, rigid.invert_transform(IDENTITY))
    assert found["T"][0] == pytest.approx(true_transform[0], abs=1.0)
    assert _measure_check_point_error(found["T"], true_transform) < 2.0
    shared = len(set(master_index_a[master_index_a >= 0])
                 & set(master_index_b[master_index_b >= 0]))
    assert shared - MAX_LOST_MATCHES <= found["n"] <= shared
    right = sum(master_index_a[i] == master_index_b[j] and master_index_a[i] >= 0
                for i, j in found["matches"])
    assert right == found["n"]
    assert found["n2"] < EXCLUSIVE_SUPPORT_LIMIT
    assert alignment.search(problem, n_candidates=N_POSE_CANDIDATES) == found


def test_a_second_alignment_gives_a_large_exclusive_support():
    random_generator = np.random.default_rng(SECOND_SEED)
    master = make_master_minutiae(
        random_generator, MasterShape(n_minutiae=SECOND_N_MINUTIAE, size_px=SECOND_SIZE_PX))
    minutiae_a, _ = make_impression_minutiae(random_generator, master, Capture(
        IDENTITY, crop_px=SECOND_SIZE_PX, drop_fraction=0, n_spurious=0))
    found = alignment.search(alignment.Problem(minutiae_a, _make_two_copies(minutiae_a),
                                               TOLERANCE_PX, TOLERANCE_DEG),
                             n_candidates=N_SECOND_CANDIDATES)
    assert found["n"] == SECOND_N_MINUTIAE and found["n2"] == N_SECOND_COPY
    assert alignment.classify_edge(found["n"], found["n2"], SECOND_K_MIN) == "ambiguous"
    alternatives = alignment.choose_distinct(found, SECOND_K_MIN)
    assert (len(alternatives) == 1 and alternatives[0]["T"][0]
            == pytest.approx(SECOND_TRANSFORM[0], abs=ROTATION_ERROR_LIMIT_DEG))
    assert alignment.choose_distinct(found, N_SECOND_COPY + 1) == []


def test_k_min_and_the_edge_classes():
    counts = [3] * 990 + [9] * 9 + [12]
    assert alignment.compute_k_min(counts, 0.001) == 10
    assert alignment.compute_k_min(counts, 0.01) == 4
    assert alignment.compute_k_min(counts, 0.0001) == 13
    assert alignment.classify_edge(9, 0, 10) == "weak"
    assert alignment.classify_edge(10, 9, 10) == "reliable"
    assert alignment.classify_edge(10, 10, 10) == "ambiguous"


def test_the_fast_search_equals_the_frozen_plain_search():
    from tests.alignment import reference_alignment as reference
    random_generator = np.random.default_rng(FROZEN_SEED)
    for trial in range(N_FROZEN_TRIALS):
        minutiae_a, minutiae_b = _draw_frozen_pair(random_generator, trial)
        for tolerance in FROZEN_TOLERANCES:
            assert (alignment.search(alignment.Problem(minutiae_a, minutiae_b, *tolerance),
                                     n_candidates=N_CANDIDATES)
                    == reference.search(minutiae_a, minutiae_b, *tolerance, keep=N_CANDIDATES))


def test_the_count_equals_the_match_rule_on_narrow_chunks():
    random_generator = np.random.default_rng(NARROW_SEED)
    master = make_master_minutiae(random_generator, MasterShape(n_minutiae=NARROW_N_MINUTIAE))
    minutiae_a = round_minutiae(
        make_impression_minutiae(random_generator, master, Capture(IDENTITY))[0])
    minutiae_b = round_minutiae(
        make_impression_minutiae(random_generator, master, Capture(NARROW_TRANSFORM))[0])
    base_deg = random_generator.uniform(-180, 180)
    rotations_deg = np.sort(rigid.wrap_angle(
        base_deg + random_generator.uniform(0, NARROW_SPREAD_DEG, N_NARROW_HYPOTHESES)))
    translations_px = random_generator.uniform(-NARROW_MAX_TRANSLATION_PX,
                                               NARROW_MAX_TRANSLATION_PX,
                                               (N_NARROW_HYPOTHESES, 2))
    _assert_count_equals_match_rule(
        rotations_deg, translations_px,
        alignment.Problem(minutiae_a, minutiae_b, TOLERANCE_PX, CHUNK_TOLERANCE_DEG))


def _assert_count_equals_match_rule(rotations_deg, translations_px, problem):
    """The batched count of the hypotheses equals `rigid.match` for each one."""
    matched_j, _ = alignment.find_match_sets(
        alignment.Transforms(rotations_deg, translations_px), problem)
    for hypothesis in range(len(rotations_deg)):
        want = rigid.match((rotations_deg[hypothesis], translations_px[hypothesis, 0],
                            translations_px[hypothesis, 1]),
                           (problem.minutiae_a, problem.minutiae_b),
                           (problem.tolerance_px, problem.tolerance_deg))
        assert alignment.build_matches(matched_j[hypothesis]).tolist() == want.tolist()


def _measure_check_point_error(transform, true_transform):
    """The distance between the images of the check point under the two transforms."""
    check_point = [[CHECK_POINT_PX, CHECK_POINT_PX]]
    return np.hypot(*(rigid.apply_transform(transform, check_point)
                      - rigid.apply_transform(true_transform, check_point))[0])


def _make_two_copies(minutiae_a):
    """b: a copy of a under a shift, and the first `N_SECOND_COPY` minutiae
    of a second copy under `SECOND_TRANSFORM`."""
    first = rigid.Minutiae(minutiae_a.positions + FIRST_SHIFT_PX, minutiae_a.directions)
    second = rigid.Minutiae(rigid.apply_transform(SECOND_TRANSFORM, minutiae_a.positions),
                            rigid.wrap_angle(minutiae_a.directions + SECOND_TRANSFORM[0]))
    return rigid.Minutiae(
        np.vstack([first.positions, second.positions[:N_SECOND_COPY]]),
        np.concatenate([first.directions, second.directions[:N_SECOND_COPY]]))


def _draw_frozen_pair(random_generator, trial):
    """Two impressions: of one finger in odd trials, of two fingers in even
    ones; the first two trials of each four are rounded."""
    master = make_master_minutiae(random_generator, MasterShape(
        n_minutiae=int(random_generator.integers(MIN_MINUTIAE, MAX_MINUTIAE))))
    minutiae_a, _ = make_impression_minutiae(random_generator, master, Capture(IDENTITY))
    if trial % 2:
        transform = (float(random_generator.uniform(-MAX_ROTATION_DEG, MAX_ROTATION_DEG)), *map(
            float, random_generator.uniform(-MAX_TRANSLATION_PX, MAX_TRANSLATION_PX, 2)))
        minutiae_b, _ = make_impression_minutiae(random_generator, master, Capture(transform))
    else:
        minutiae_b, _ = make_impression_minutiae(random_generator, make_master_minutiae(
            random_generator, MasterShape(n_minutiae=int(
                random_generator.integers(MIN_MINUTIAE, MAX_MINUTIAE)))), Capture(IDENTITY))
    if trial % ROUNDING_PERIOD < 2:
        return round_minutiae(minutiae_a), round_minutiae(minutiae_b)
    return minutiae_a, minutiae_b
