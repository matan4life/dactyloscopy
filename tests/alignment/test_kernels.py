"""Tests for `implementation/alignment/kernels.py` and
`implementation/alignment/kernel/src/lib.rs`: the Rust count must equal the
numpy count bit for bit. Made-up minutiae only."""
import numpy as np
import pytest

from implementation.alignment import alignment, kernels
from implementation.common import rigid
from tests.synthetic import finger, impression


def _rounded(m):
    return rigid.Minutiae(np.round(m.p), np.round(m.t))


def _numpy_count(monkeypatch, *args):
    monkeypatch.setattr(alignment, "BACKEND", "numpy")
    out = alignment._count(*args)
    monkeypatch.setattr(alignment, "BACKEND", "rust")
    return out


def _same_bits(a, b):
    return a.shape == b.shape and np.array_equal(
        np.ascontiguousarray(a, np.float64).view(np.uint64),
        np.ascontiguousarray(b, np.float64).view(np.uint64))


def test_the_rust_count_equals_the_numpy_count_bit_for_bit(monkeypatch):
    monkeypatch.setattr(alignment, "BACKEND", "rust")
    rng = np.random.default_rng(21)
    for trial in range(60):
        m = finger(rng, n=int(rng.integers(10, 80)))
        A, _ = impression(rng, m, (0.0, 0.0, 0.0))
        B, _ = impression(rng, m, (float(rng.uniform(-60, 60)),
                                   *map(float, rng.uniform(-40, 40, 2))))
        if trial % 2:
            A, B = _rounded(A), _rounded(B)
        width = [0.5, 5.0, 60.0, 360.0][trial % 4]
        H = int(rng.integers(1, 80))
        phi = np.sort(rigid.wrap(rng.uniform(-180, 180) + rng.uniform(0, width, H)))
        t = rng.uniform(-60, 60, (H, 2))
        tol = [(8.0, 24.0), (5.0, 10.0), (20.0, 45.0)][trial % 3]
        ja_r, d_r = alignment._count(phi, t, A, B, *tol)
        ja_n, d_n = _numpy_count(monkeypatch, phi, t, A, B, *tol)
        assert np.array_equal(ja_r, ja_n)
        assert _same_bits(d_r, d_n)


def _same_search(fast, plain):
    """Equal results, and every float equal bit for bit."""
    assert fast == plain
    floats = [(fast["T"], plain["T"]), ((fast["rms"],), (plain["rms"],))]
    floats += [(f["T"], p["T"]) for f, p in zip(fast.get("candidates", []),
                                                plain.get("candidates", []))]
    for f, p in floats:
        if f[0] is not None:
            assert _same_bits(np.array(f), np.array(p))


def test_the_rust_search_equals_the_numpy_search(monkeypatch):
    rng = np.random.default_rng(22)
    sizes = list(range(1, 10)) + [15, 31, 47, 70, 150, 170]
    seen = set()
    for trial in range(48):
        n = sizes[trial % len(sizes)]
        crop = 400 if n > 100 else 300
        m = finger(rng, n=n)
        A, _ = impression(rng, m, (0.0, 0.0, 0.0), crop=crop)
        if trial % 2:
            B, _ = impression(rng, m, (float(rng.uniform(-40, 40)),
                                       *map(float, rng.uniform(-40, 40, 2))))
        else:
            B, _ = impression(rng, finger(rng, n=int(rng.integers(1, 60))),
                              (0.0, 0.0, 0.0))
        if trial % 4 < 2:
            A, B = _rounded(A), _rounded(B)
        tol = [(8.0, 24.0), (5.0, 10.0), (7.51, 12.79), (20.0, 45.0)][trial % 4]
        keep = 30 if trial % 3 else 0
        monkeypatch.setattr(alignment, "BACKEND", "rust")
        fast = alignment.search(A, B, *tol, keep=keep)
        monkeypatch.setattr(alignment, "BACKEND", "numpy")
        plain = alignment.search(A, B, *tol, keep=keep)
        _same_search(fast, plain)
        seen.add(len(A.p))
    # every branch of the pairwise sum: below 8, up to 128, and above
    assert min(seen) < 8 and any(8 <= k <= 128 for k in seen) and max(seen) > 128


def test_an_empty_chunk_and_an_empty_set(monkeypatch):
    monkeypatch.setattr(alignment, "BACKEND", "rust")
    A = rigid.Minutiae(np.array([[0.0, 0.0]]), np.array([0.0]))
    far = rigid.Minutiae(np.array([[500.0, 500.0]]), np.array([0.0]))
    ja, d = alignment._count(np.array([0.0]), np.zeros((1, 2)), A, far, 8.0, 24.0)
    assert ja.tolist() == [[-1]] and d.tolist() == [[0.0]]
    none = rigid.Minutiae(np.zeros((0, 2)), np.zeros(0))
    ja, d = kernels.count(np.array([0.0]), rigid.rots(np.array([0.0])),
                          np.zeros((1, 2)), A, none, 8.0, 24.0)
    assert ja.tolist() == [[-1]]


def test_the_record_names_the_library_and_a_missing_one_stops(monkeypatch):
    got = kernels.info()
    assert len(got["library_sha256"]) == 64
    assert got["toolchain"][0].startswith("image rust:")
    assert set(got["sources"]) == set(kernels.SOURCES)
    monkeypatch.setattr(kernels, "_lib", None)
    monkeypatch.setattr(kernels, "LIBRARY", "build/no-such-library.so")
    with pytest.raises(RuntimeError, match="make rust"):
        one = rigid.Minutiae(np.zeros((1, 2)), np.zeros(1))
        kernels.count(np.zeros(1), np.zeros((1, 2, 2)), np.zeros((1, 2)),
                      one, one, 8.0, 24.0)


def test_the_comparison_of_the_two_searches_sees_a_difference(monkeypatch):
    from implementation.alignment import gt_backends
    rng = np.random.default_rng(23)
    m = finger(rng, n=30)
    A, _ = impression(rng, m, (0.0, 0.0, 0.0))
    B, _ = impression(rng, m, (10.0, 5.0, -5.0))
    before = alignment.BACKEND
    assert gt_backends.compare(A, B, 8.0, 24.0, 30) is None
    assert alignment.BACKEND == before
    real = kernels.search

    def off_by_one_ulp(*args):
        out = real(*args)
        out["best"][0] = np.nextafter(out["best"][0], np.inf)
        return out
    monkeypatch.setattr(kernels, "search", off_by_one_ulp)
    got = gt_backends.compare(A, B, 8.0, 24.0, 0)
    assert got is not None and set(got) == {"rust", "numpy"}
    assert alignment.BACKEND == before
