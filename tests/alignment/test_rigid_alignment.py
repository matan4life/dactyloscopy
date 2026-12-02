"""Tests for `rigid.py` and `alignment.py`, on made-up minutiae only."""
import numpy as np
import pytest

from implementation.alignment import alignment
from implementation.common import rigid
from tests.synthetic import finger, impression


def test_fit_recovers_a_transform_and_compose_inverts():
    rng = np.random.default_rng(1)
    P = rng.uniform(0, 300, (20, 2))
    T = (37.5, 12.0, -40.0)
    got = rigid.fit(P, rigid.apply(T, P))
    assert got == pytest.approx(T)
    assert rigid.fit(P[:1], P[:1]) is None
    ident = rigid.compose(rigid.inverse(T), T)
    assert ident == pytest.approx((0.0, 0.0, 0.0), abs=1e-9)
    U = (-100.0, 3.0, 4.0)
    assert rigid.apply(rigid.compose(U, T), P) == pytest.approx(
        rigid.apply(U, rigid.apply(T, P)))


def test_match_takes_mutual_nearest_inside_both_tolerances():
    A = rigid.Minutiae(np.array([[0.0, 0], [10, 0]]), np.array([0.0, 0]))
    B = rigid.Minutiae(np.array([[1.0, 0], [2, 0], [10, 3]]), np.array([0.0, 90, 0]))
    ident = (0.0, 0.0, 0.0)
    assert rigid.match(ident, A, B, 5).tolist() == [[0, 0], [1, 2]]
    # b1 is nearer to a0, but its direction is 90 deg off
    A2 = rigid.Minutiae(np.array([[2.0, 0]]), np.array([0.0]))
    assert rigid.match(ident, A2, B, 5, 20).tolist() == [[0, 0]]
    assert rigid.match(ident, A2, B, 5).tolist() == [[0, 1]]
    # a tie takes the lower index
    B3 = rigid.Minutiae(np.array([[1.0, 0], [-1, 0]]), np.array([0.0, 0]))
    A3 = rigid.Minutiae(np.array([[0.0, 0]]), np.array([0.0]))
    assert rigid.match(ident, A3, B3, 5).tolist() == [[0, 0]]
    assert rigid.exclusive([[0, 0], [1, 2]], [[0, 0]]) == 1


def test_the_batched_count_equals_the_match_rule():
    rng = np.random.default_rng(2)
    m = finger(rng, n=40)
    A, _ = impression(rng, m, (0.0, 0.0, 0.0))
    B, _ = impression(rng, m, (20.0, 30.0, -10.0))
    phi = rng.uniform(-180, 180, 50)
    t = rng.uniform(-50, 50, (50, 2))
    ja, _ = alignment._count(phi, t, A, B, 8.0, 20.0)
    for h in range(50):
        want = rigid.match((phi[h], t[h, 0], t[h, 1]), A, B, 8.0, 20.0)
        assert alignment._pairs(ja[h]).tolist() == want.tolist()


def test_search_recovers_the_pose_of_a_noisy_impression():
    rng = np.random.default_rng(3)
    m = finger(rng)
    pa, pb = (0.0, 0.0, 0.0), (25.0, 40.0, -30.0)
    A, ia = impression(rng, m, pa)
    B, ib = impression(rng, m, pb)
    r = alignment.search(A, B, 8.0, 20.0, keep=5)
    truth = rigid.compose(pb, rigid.inverse(pa))
    assert r["T"][0] == pytest.approx(truth[0], abs=1.0)
    assert np.hypot(*(rigid.apply(r["T"], [[150, 150]])
                      - rigid.apply(truth, [[150, 150]]))[0]) < 2.0
    shared = len(set(ia[ia >= 0]) & set(ib[ib >= 0]))
    assert shared - 3 <= r["n"] <= shared
    right = sum(ia[i] == ib[j] and ia[i] >= 0 for i, j in r["matches"])
    assert right == r["n"]
    assert r["n2"] < 5
    again = alignment.search(A, B, 8.0, 20.0, keep=5)
    assert again == r


def test_a_second_alignment_gives_a_large_exclusive_support():
    rng = np.random.default_rng(4)
    m = finger(rng, n=30, size=150)
    A, _ = impression(rng, m, (0.0, 0.0, 0.0), crop=150, drop=0, spurious=0)
    first = rigid.Minutiae(A.p + (10, 10), A.t)
    second = rigid.Minutiae(rigid.apply((90.0, 400.0, 10.0), A.p),
                            rigid.wrap(A.t + 90))
    B = rigid.Minutiae(np.vstack([first.p, second.p[:25]]),
                       np.concatenate([first.t, second.t[:25]]))
    r = alignment.search(A, B, 8.0, 20.0, keep=10)
    assert r["n"] == 30 and r["n2"] == 25
    assert alignment.edge_class(r["n"], r["n2"], 10) == "ambiguous"
    alt = alignment.distinct(r, 10)
    assert len(alt) == 1 and alt[0]["T"][0] == pytest.approx(90.0, abs=1e-6)
    assert alignment.distinct(r, 26) == []


def test_k_min_and_the_edge_classes():
    counts = [3] * 990 + [9] * 9 + [12]
    assert alignment.k_min(counts, 0.001) == 10
    assert alignment.k_min(counts, 0.01) == 4
    assert alignment.k_min(counts, 0.0001) == 13
    assert alignment.edge_class(9, 0, 10) == "weak"
    assert alignment.edge_class(10, 9, 10) == "reliable"
    assert alignment.edge_class(10, 10, 10) == "ambiguous"


def _rounded(m):
    return rigid.Minutiae(np.round(m.p), np.round(m.t))


def test_the_fast_search_equals_the_frozen_plain_search():
    from tests.alignment import reference_alignment as ref
    rng = np.random.default_rng(12)
    for trial in range(24):
        m = finger(rng, n=int(rng.integers(15, 70)))
        A, _ = impression(rng, m, (0.0, 0.0, 0.0))
        if trial % 2:
            pose = (float(rng.uniform(-40, 40)), *map(float, rng.uniform(-40, 40, 2)))
            B, _ = impression(rng, m, pose)
        else:
            B, _ = impression(rng, finger(rng, n=int(rng.integers(15, 70))),
                              (0.0, 0.0, 0.0))
        if trial % 4 < 2:
            A, B = _rounded(A), _rounded(B)
        for tol in ((8.0, 24.0), (5.0, 10.0), (20.0, 45.0)):
            assert alignment.search(A, B, *tol, keep=30) == ref.search(A, B, *tol, keep=30)


def test_the_count_equals_the_match_rule_on_narrow_chunks():
    rng = np.random.default_rng(13)
    m = finger(rng, n=50)
    A, _ = _rounded(impression(rng, m, (0.0, 0.0, 0.0))[0]), None
    B = _rounded(impression(rng, m, (15.0, 20.0, -10.0))[0])
    base = rng.uniform(-180, 180)
    phi = np.sort(rigid.wrap(base + rng.uniform(0, 2, 32)))
    t = rng.uniform(-40, 40, (32, 2))
    ja, _ = alignment._count(phi, t, A, B, 8.0, 24.0)
    for h in range(32):
        want = rigid.match((phi[h], t[h, 0], t[h, 1]), A, B, 8.0, 24.0)
        assert alignment._pairs(ja[h]).tolist() == want.tolist()
