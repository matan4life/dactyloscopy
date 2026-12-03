"""Tests for `implementation/alignment/prefilter.py` and
`implementation/alignment/kernel_prefilter/src/lib.rs`: the search over a
candidate list in Rust must equal the numpy reference bit for bit, and the
exhaustive list must give the E0 search. Made-up minutiae only."""
import numpy as np

from implementation.alignment import alignment, prefilter
from implementation.common import rigid
from tests.synthetic import (Capture, MasterShape, is_bitwise_equal, make_impression_minutiae,
                             make_master_minutiae, round_minutiae)

IDENTITY = (0.0, 0.0, 0.0)
MIN_MINUTIAE = 10
MAX_MINUTIAE = 60
MAX_ROTATION_DEG = 60
MAX_TRANSLATION_PX = 40
LIST_SEED = 31
N_LIST_TRIALS = 40
LIST_TOLERANCES = ((8.0, 24.0), (7.5, 12.8), (5.0, 10.0))
EXHAUSTIVE_SEED = 32
N_EXHAUSTIVE_TRIALS = 12
E0_TOLERANCE = (7.5, 18.0)
EMPTY_SEED = 33
N_MINUTIAE = 30
TOLERANCE_PX = 8.0
TOLERANCE_DEG = 24.0
COPY_TRANSFORM = (25.0, 14.0, -9.0)
COPY_CANDIDATE = 3           # in a copy, a minutia and its image are a true pair
TRANSFORM_ERROR_LIMIT = 1e-9


def test_the_rust_list_search_equals_the_numpy_reference(monkeypatch):
    monkeypatch.setattr(alignment, "BACKEND", "numpy")
    random_generator = np.random.default_rng(LIST_SEED)
    for trial in range(N_LIST_TRIALS):
        minutiae_a, minutiae_b = _make_minutiae_pair(random_generator, trial)
        every_i, every_j = prefilter.list_every_minutia_pair(
            len(minutiae_a.directions), len(minutiae_b.directions))
        n_picked = int(random_generator.integers(1, len(every_i) + 1))
        picked = random_generator.permutation(len(every_i))[:n_picked]
        tolerance = LIST_TOLERANCES[trial % len(LIST_TOLERANCES)]
        problem = alignment.Problem(minutiae_a, minutiae_b, *tolerance)
        rust = prefilter.search(problem, (every_i[picked], every_j[picked]))
        reference = prefilter.search(problem, (every_i[picked], every_j[picked]),
                                     backend="numpy")
        _assert_same_result(rust, reference)
        assert (every_i[picked][rust["candidate"]] * len(minutiae_b.directions)
                + every_j[picked][rust["candidate"]] == every_i[picked][reference["candidate"]]
                * len(minutiae_b.directions) + every_j[picked][reference["candidate"]])


def test_the_exhaustive_list_gives_the_e0_search(monkeypatch):
    random_generator = np.random.default_rng(EXHAUSTIVE_SEED)
    for backend in ("rust", "numpy"):
        monkeypatch.setattr(alignment, "BACKEND", backend)
        for trial in range(N_EXHAUSTIVE_TRIALS):
            _assert_exhaustive_list_gives_e0(*_make_minutiae_pair(random_generator, trial))


def test_an_empty_list_gives_no_transform_and_a_copy_is_found():
    random_generator = np.random.default_rng(EMPTY_SEED)
    master = make_master_minutiae(random_generator, MasterShape(n_minutiae=N_MINUTIAE))
    minutiae_a, _ = make_impression_minutiae(random_generator, master, Capture(IDENTITY))
    out = prefilter.search(alignment.Problem(minutiae_a, minutiae_a, TOLERANCE_PX, TOLERANCE_DEG),
                           ([], []))
    assert out["T"] is None and out["n"] == 0 and out["hypotheses"] == 0
    minutiae_b = rigid.Minutiae(rigid.apply_transform(COPY_TRANSFORM, minutiae_a.positions),
                                minutiae_a.directions + COPY_TRANSFORM[0])
    out = prefilter.search(alignment.Problem(minutiae_a, minutiae_b, TOLERANCE_PX, TOLERANCE_DEG),
                           ([COPY_CANDIDATE], [COPY_CANDIDATE]))
    assert out["n"] == len(minutiae_a.directions)
    assert np.allclose(out["T"], COPY_TRANSFORM, atol=TRANSFORM_ERROR_LIMIT)


def _make_minutiae_pair(random_generator, trial):
    master = make_master_minutiae(random_generator, MasterShape(
        n_minutiae=int(random_generator.integers(MIN_MINUTIAE, MAX_MINUTIAE))))
    minutiae_a, _ = make_impression_minutiae(random_generator, master, Capture(IDENTITY))
    minutiae_b, _ = make_impression_minutiae(random_generator, master, Capture((float(
        random_generator.uniform(-MAX_ROTATION_DEG, MAX_ROTATION_DEG)), *map(
            float, random_generator.uniform(-MAX_TRANSLATION_PX, MAX_TRANSLATION_PX, 2)))))
    if trial % 2:
        return round_minutiae(minutiae_a), round_minutiae(minutiae_b)
    return minutiae_a, minutiae_b


def _assert_same_result(first, second):
    assert (first["n"], first["matches"],
            first["hypotheses"]) == (second["n"], second["matches"], second["hypotheses"])
    assert is_bitwise_equal(first["T"], second["T"])
    assert (first["rms"] is None) == (second["rms"] is None)
    if first["rms"] is not None:
        assert is_bitwise_equal([first["rms"]], [second["rms"]])


def _assert_exhaustive_list_gives_e0(minutiae_a, minutiae_b):
    """The search over every minutia pair, under both backends, equals the E0 search."""
    problem = alignment.Problem(minutiae_a, minutiae_b, *E0_TOLERANCE)
    want = alignment.search(problem)
    every_i, every_j = prefilter.list_every_minutia_pair(
        len(minutiae_a.directions), len(minutiae_b.directions))
    for prefilter_backend in ("rust", "numpy"):
        got = prefilter.search(problem, (every_i, every_j), backend=prefilter_backend)
        assert got["n"] == want["n"] and got["matches"] == want["matches"]
        assert (is_bitwise_equal(got["T"], want["T"])
                and is_bitwise_equal([got["rms"]], [want["rms"]]))
        assert got["hypotheses"] == want["hypotheses"]
