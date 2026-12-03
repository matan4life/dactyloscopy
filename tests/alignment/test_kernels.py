"""Tests for `implementation/alignment/kernels.py` and
`implementation/alignment/kernel/src/lib.rs`: the Rust count must equal the
numpy count bit for bit. Made-up minutiae only."""
import numpy as np
import pytest

from implementation.alignment import alignment, kernels
from implementation.common import rigid
from tests.synthetic import (Capture, MasterShape, is_bitwise_equal, make_impression_minutiae,
                             make_master_minutiae, round_minutiae)

IDENTITY = (0.0, 0.0, 0.0)
COUNT_SEED = 21
N_COUNT_TRIALS = 60
MIN_MINUTIAE = 10
MAX_MINUTIAE = 80
MAX_ROTATION_DEG = 60
MAX_TRANSLATION_PX = 40
MAX_HYPOTHESES = 80
MAX_HYPOTHESIS_TRANSLATION_PX = 60
ROTATION_SPREADS_DEG = (0.5, 5.0, 60.0, 360.0)   # of the hypotheses of one trial
COUNT_TOLERANCES = ((8.0, 24.0), (5.0, 10.0), (20.0, 45.0))
SEARCH_SEED = 22
N_SEARCH_TRIALS = 48
SEARCH_SIZES = tuple(range(1, 10)) + (15, 31, 47, 70, 150, 170)
LARGE_N_MINUTIAE = 100       # a larger impression gets the larger crop
LARGE_CROP_PX = 400
SMALL_CROP_PX = 300
MAX_SEARCH_ROTATION_DEG = 40
MAX_OTHER_MINUTIAE = 60
SEARCH_TOLERANCES = ((8.0, 24.0), (5.0, 10.0), (7.51, 12.79), (20.0, 45.0))
N_CANDIDATES = 30
NO_CANDIDATE_PERIOD = 3      # every third trial keeps no candidate
ROUNDING_PERIOD = 4          # the first two trials of each four round their minutiae
PAIRWISE_UNROLL = 8          # the pairwise sum of the kernel: blocks of 8, up to 128 terms
PAIRWISE_BLOCK = 128
TOLERANCE_PX = 8.0
TOLERANCE_DEG = 24.0
SHA256_DIGITS = 64    # hexadecimal digits of a sha256
COMPARISON_SEED = 23
COMPARISON_N_MINUTIAE = 30
COMPARISON_TRANSFORM = (10.0, 5.0, -5.0)


def test_the_rust_count_equals_the_numpy_count_bit_for_bit(monkeypatch):
    monkeypatch.setattr(alignment, "BACKEND", "rust")
    random_generator = np.random.default_rng(COUNT_SEED)
    for trial in range(N_COUNT_TRIALS):
        minutiae_a, minutiae_b = _draw_count_pair(random_generator, trial)
        rotations_deg, translations_px = _draw_hypotheses(random_generator, trial)
        tolerance = COUNT_TOLERANCES[trial % len(COUNT_TOLERANCES)]
        transforms = alignment.Transforms(rotations_deg, translations_px)
        problem = alignment.Problem(minutiae_a, minutiae_b, *tolerance)
        rust_matched_j, rust_distance_px = alignment.find_match_sets(transforms, problem)
        numpy_matched_j, numpy_distance_px = _find_numpy_match_sets(
            monkeypatch, transforms, problem)
        assert np.array_equal(rust_matched_j, numpy_matched_j)
        assert is_bitwise_equal(rust_distance_px, numpy_distance_px)


def test_the_rust_search_equals_the_numpy_search(monkeypatch):
    random_generator = np.random.default_rng(SEARCH_SEED)
    seen = set()
    for trial in range(N_SEARCH_TRIALS):
        minutiae_a, minutiae_b = _draw_search_pair(random_generator, trial)
        tolerance = SEARCH_TOLERANCES[trial % len(SEARCH_TOLERANCES)]
        n_candidates = N_CANDIDATES if trial % NO_CANDIDATE_PERIOD else 0
        monkeypatch.setattr(alignment, "BACKEND", "rust")
        problem = alignment.Problem(minutiae_a, minutiae_b, *tolerance)
        fast = alignment.search(problem, n_candidates=n_candidates)
        monkeypatch.setattr(alignment, "BACKEND", "numpy")
        plain = alignment.search(problem, n_candidates=n_candidates)
        _assert_same_search(fast, plain)
        seen.add(len(minutiae_a.positions))
    # every branch of the pairwise sum: below 8, up to 128, and above
    assert (min(seen) < PAIRWISE_UNROLL
            and any(PAIRWISE_UNROLL <= size <= PAIRWISE_BLOCK for size in seen)
            and max(seen) > PAIRWISE_BLOCK)


def test_an_empty_chunk_and_an_empty_set(monkeypatch):
    monkeypatch.setattr(alignment, "BACKEND", "rust")
    minutiae_a = rigid.Minutiae(np.array([[0.0, 0.0]]), np.array([0.0]))
    far = rigid.Minutiae(np.array([[500.0, 500.0]]), np.array([0.0]))
    matched_j, distance_px = alignment.find_match_sets(
        alignment.Transforms(np.array([0.0]), np.zeros((1, 2))),
        alignment.Problem(minutiae_a, far, TOLERANCE_PX, TOLERANCE_DEG))
    assert matched_j.tolist() == [[-1]] and distance_px.tolist() == [[0.0]]
    empty = rigid.Minutiae(np.zeros((0, 2)), np.zeros(0))
    matched_j, distance_px = kernels.find_match_sets(
        np.array([0.0]), rigid.build_rotation_matrices(np.array([0.0])), np.zeros((1, 2)),
        minutiae_a, empty, TOLERANCE_PX, TOLERANCE_DEG)
    assert matched_j.tolist() == [[-1]]


def test_the_record_names_the_library_and_a_missing_one_stops(monkeypatch):
    got = kernels.collect_kernel_provenance()
    assert len(got["library_sha256"]) == SHA256_DIGITS
    assert got["toolchain"][0].startswith("image rust:")
    assert set(got["sources"]) == set(kernels.SOURCES)
    monkeypatch.setattr(kernels, "_lib", None)
    monkeypatch.setattr(kernels, "LIBRARY", "build/no-such-library.so")
    with pytest.raises(RuntimeError, match="make rust"):
        one = rigid.Minutiae(np.zeros((1, 2)), np.zeros(1))
        kernels.find_match_sets(np.zeros(1), np.zeros((1, 2, 2)), np.zeros((1, 2)),
                                one, one, TOLERANCE_PX, TOLERANCE_DEG)


def test_the_comparison_of_the_two_searches_sees_a_difference(monkeypatch):
    from implementation.alignment import gt_backends
    random_generator = np.random.default_rng(COMPARISON_SEED)
    master = make_master_minutiae(random_generator, MasterShape(n_minutiae=COMPARISON_N_MINUTIAE))
    minutiae_a, _ = make_impression_minutiae(random_generator, master, Capture(IDENTITY))
    minutiae_b, _ = make_impression_minutiae(random_generator, master,
                                             Capture(COMPARISON_TRANSFORM))
    before = alignment.BACKEND
    problem = alignment.Problem(minutiae_a, minutiae_b, TOLERANCE_PX, TOLERANCE_DEG)
    assert gt_backends.compare(problem, N_CANDIDATES) is None
    assert alignment.BACKEND == before
    real = kernels.search

    def search_off_by_one_ulp(*arguments):
        out = real(*arguments)
        out["best"][0] = np.nextafter(out["best"][0], np.inf)
        return out
    monkeypatch.setattr(kernels, "search", search_off_by_one_ulp)
    got = gt_backends.compare(problem, 0)
    assert got is not None and set(got) == {"rust", "numpy"}
    assert alignment.BACKEND == before


def _draw_count_pair(random_generator, trial):
    """Two impressions of one made-up finger; odd trials round them."""
    master = make_master_minutiae(random_generator, MasterShape(
        n_minutiae=int(random_generator.integers(MIN_MINUTIAE, MAX_MINUTIAE))))
    minutiae_a, _ = make_impression_minutiae(random_generator, master, Capture(IDENTITY))
    minutiae_b, _ = make_impression_minutiae(
        random_generator, master, Capture(_draw_transform(random_generator, MAX_ROTATION_DEG)))
    if trial % 2:
        return round_minutiae(minutiae_a), round_minutiae(minutiae_b)
    return minutiae_a, minutiae_b


def _draw_transform(random_generator, max_rotation_deg):
    return (float(random_generator.uniform(-max_rotation_deg, max_rotation_deg)), *map(
        float, random_generator.uniform(-MAX_TRANSLATION_PX, MAX_TRANSLATION_PX, 2)))


def _draw_hypotheses(random_generator, trial):
    """The rotations, sorted and spread over a range of the trial, and the
    translations of up to `MAX_HYPOTHESES` hypotheses."""
    spread_deg = ROTATION_SPREADS_DEG[trial % len(ROTATION_SPREADS_DEG)]
    n_hypotheses = int(random_generator.integers(1, MAX_HYPOTHESES))
    rotations_deg = np.sort(
        rigid.wrap_angle(random_generator.uniform(-180, 180)
                         + random_generator.uniform(0, spread_deg, n_hypotheses)))
    translations_px = random_generator.uniform(-MAX_HYPOTHESIS_TRANSLATION_PX,
                                               MAX_HYPOTHESIS_TRANSLATION_PX, (n_hypotheses, 2))
    return rotations_deg, translations_px


def _find_numpy_match_sets(monkeypatch, *arguments):
    monkeypatch.setattr(alignment, "BACKEND", "numpy")
    out = alignment.find_match_sets(*arguments)
    monkeypatch.setattr(alignment, "BACKEND", "rust")
    return out


def _draw_search_pair(random_generator, trial):
    """Two impressions of a size of `SEARCH_SIZES`: of one finger in odd
    trials, of two fingers in even ones."""
    n_minutiae = SEARCH_SIZES[trial % len(SEARCH_SIZES)]
    crop_px = LARGE_CROP_PX if n_minutiae > LARGE_N_MINUTIAE else SMALL_CROP_PX
    master = make_master_minutiae(random_generator, MasterShape(n_minutiae=n_minutiae))
    minutiae_a, _ = make_impression_minutiae(random_generator, master,
                                             Capture(IDENTITY, crop_px=crop_px))
    if trial % 2:
        minutiae_b, _ = make_impression_minutiae(random_generator, master, Capture(
            _draw_transform(random_generator, MAX_SEARCH_ROTATION_DEG)))
    else:
        minutiae_b, _ = make_impression_minutiae(random_generator, make_master_minutiae(
            random_generator, MasterShape(n_minutiae=int(
                random_generator.integers(1, MAX_OTHER_MINUTIAE)))), Capture(IDENTITY))
    if trial % ROUNDING_PERIOD < 2:
        return round_minutiae(minutiae_a), round_minutiae(minutiae_b)
    return minutiae_a, minutiae_b


def _assert_same_search(fast, plain):
    """Equal results, and every float equal bit for bit."""
    assert fast == plain
    floats = [(fast["T"], plain["T"]), ((fast["rms"],), (plain["rms"],))]
    floats += [(fast_floats["T"], plain_floats["T"]) for fast_floats, plain_floats in zip(
        fast.get("candidates", []), plain.get("candidates", []))]
    for fast_floats, plain_floats in floats:
        if fast_floats[0] is not None:
            assert is_bitwise_equal(np.array(fast_floats), np.array(plain_floats))
