"""Tests for `implementation/alignment/prefilter.py` and
`implementation/alignment/kernel_prefilter/src/lib.rs`: the search over a
candidate list in Rust must equal the numpy reference bit for bit, and the
exhaustive list must give the E0 search. Made-up minutiae only."""
import numpy as np

from implementation.alignment import alignment, prefilter
from implementation.common import rigid
from tests.synthetic import finger, impression


def _same_bits(a, b):
    return np.array_equal(np.asarray(a, np.float64).view(np.uint64),
                          np.asarray(b, np.float64).view(np.uint64))


def _same(x, y):
    assert (x["n"], x["matches"], x["hypotheses"]) == (y["n"], y["matches"], y["hypotheses"])
    assert _same_bits(x["T"], y["T"])
    assert (x["rms"] is None) == (y["rms"] is None)
    if x["rms"] is not None:
        assert _same_bits([x["rms"]], [y["rms"]])


def _pair(rng, trial):
    m = finger(rng, n=int(rng.integers(10, 60)))
    A, _ = impression(rng, m, (0.0, 0.0, 0.0))
    B, _ = impression(rng, m, (float(rng.uniform(-60, 60)), *map(float, rng.uniform(-40, 40, 2))))
    if trial % 2:
        A = rigid.Minutiae(np.round(A.p), np.round(A.t))
        B = rigid.Minutiae(np.round(B.p), np.round(B.t))
    return A, B


def test_the_rust_list_search_equals_the_numpy_reference(monkeypatch):
    monkeypatch.setattr(alignment, "BACKEND", "numpy")
    rng = np.random.default_rng(31)
    for trial in range(40):
        A, B = _pair(rng, trial)
        ii, jj = prefilter.every_pair(len(A.t), len(B.t))
        k = int(rng.integers(1, len(ii) + 1))
        pick = rng.permutation(len(ii))[:k]
        tol = [(8.0, 24.0), (7.5, 12.8), (5.0, 10.0)][trial % 3]
        rust = prefilter.search(A, B, *tol, ii[pick], jj[pick])
        ref = prefilter.search(A, B, *tol, ii[pick], jj[pick], backend="numpy")
        _same(rust, ref)
        assert ii[pick][rust["candidate"]] * len(B.t) + jj[pick][rust["candidate"]] == \
            ii[pick][ref["candidate"]] * len(B.t) + jj[pick][ref["candidate"]]


def test_the_exhaustive_list_gives_the_e0_search(monkeypatch):
    rng = np.random.default_rng(32)
    for backend in ("rust", "numpy"):
        monkeypatch.setattr(alignment, "BACKEND", backend)
        for trial in range(12):
            A, B = _pair(rng, trial)
            want = alignment.search(A, B, 7.5, 18.0)
            ii, jj = prefilter.every_pair(len(A.t), len(B.t))
            for pf in ("rust", "numpy"):
                got = prefilter.search(A, B, 7.5, 18.0, ii, jj, backend=pf)
                assert got["n"] == want["n"] and got["matches"] == want["matches"]
                assert _same_bits(got["T"], want["T"]) and _same_bits([got["rms"]], [want["rms"]])
                assert got["hypotheses"] == want["hypotheses"]


def test_an_empty_list_gives_no_transform_and_a_copy_is_found():
    rng = np.random.default_rng(33)
    m = finger(rng, n=30)
    A, _ = impression(rng, m, (0.0, 0.0, 0.0))
    out = prefilter.search(A, A, 8.0, 24.0, [], [])
    assert out["T"] is None and out["n"] == 0 and out["hypotheses"] == 0
    T = (25.0, 14.0, -9.0)
    B = rigid.Minutiae(rigid.apply(T, A.p), A.t + 25.0)
    out = prefilter.search(A, B, 8.0, 24.0, [3], [3])
    assert out["n"] == len(A.t)
    assert np.allclose(out["T"], T, atol=1e-9)
