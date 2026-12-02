"""Tests for `implementation/studies/e1/e1_copies.py`. Made-up minutiae only."""
import math

import numpy as np
import pytest

from implementation.common import declarations, rigid
from implementation.studies.e1 import e1, e1_copies


def _decl():
    decl, _ = declarations.read(".", e1.DECLARATION, approved=False)
    decl["levels"] = dict(decl["levels"], joint_rows=[{"rotation_deg": 10.0,
                                                       "overlap_share": 0.8}])
    return decl


def _set(n=40, seed=5):
    rng = np.random.default_rng(seed)
    return rigid.Minutiae(np.round(rng.uniform(0, 200, (n, 2))), np.round(rng.uniform(0, 360, n)))


def test_the_count_rounds_half_up():
    assert e1_copies.count(0.5, 3) == 2
    assert e1_copies.count(0.25, 2) == 1
    assert e1_copies.count(0.2, 2) == 0


def test_the_conditions_give_the_load_of_the_declaration():
    decl = _decl()
    conds = e1_copies.conditions(decl)
    reps = decl["repeats"]["random"]
    per = sum(reps if c in e1_copies.RANDOM else 1 for c, _, _ in conds)
    per += sum(reps for c, _, _ in conds if c in e1_copies.ORACLE)
    assert per == decl["repeats"]["per_impression_extractor_variant"]
    assert 80 * 2 * len(decl["scope"]["variants"]) * per == decl["repeats"]["trials"]
    rot = [v for c, _, v in conds if c == "rotation"]
    assert rot[:7] == [f * 48.0 for f in decl["conditions"]["rotation_factors"]]
    assert rot[7:] == [90.0, 180.0]


def test_a_rotation_about_a_centre():
    q = e1_copies.rotate([[2.0, 1.0]], [1.0, 1.0], 90.0)
    assert q[0] == pytest.approx([1.0, 2.0])


def test_the_hull_and_the_points_inside():
    p = np.array([[0, 0], [4, 0], [4, 4], [0, 4], [2, 2], [2, 0]], float)
    h = e1_copies.hull(p)
    assert sorted(map(tuple, h.tolist())) == [(0, 0), (0, 4), (4, 0), (4, 4)]
    assert list(e1_copies.inside(h, [[1, 1], [4, 2], [5, 1]])) == [True, True, False]
    rng = np.random.default_rng(1)
    q = e1_copies.uniform_in_hull(p, 50, rng)
    assert len(q) == 50 and e1_copies.inside(h, q).all()
    again = e1_copies.uniform_in_hull(p, 50, np.random.default_rng(1))
    assert np.array_equal(q, again)
    with pytest.raises(ValueError):
        e1_copies.uniform_in_hull([[0, 0], [1, 1], [2, 2]], 1, rng)


def test_the_deterministic_copies():
    decl, a = _decl(), _set()
    c = np.array([100.0, 90.0])
    perm = np.random.default_rng(2).permutation(len(a.t))
    rng = np.random.default_rng(3)
    b, src, oracle = e1_copies.make(a, c, "translation", (17.0, -11.0), decl, "mindtct", rng,
                                    permutation=perm)
    assert np.array_equal(src, perm)
    assert np.array_equal(b.p, a.p[perm] + [17.0, -11.0]) and np.array_equal(b.t, a.t[perm])
    assert np.array_equal(oracle, c + [17.0, -11.0])
    b, src, oracle = e1_copies.make(a, c, "rotation", 30.0, decl, "mindtct", rng, permutation=perm)
    assert np.allclose(b.p, e1_copies.rotate(a.p, c, 30.0)[perm])
    assert np.allclose(b.t, (a.t[perm] + 30.0) % 360.0)
    assert np.array_equal(oracle, c)
    b, src, _ = e1_copies.make(a, c, "scale", 1.1, decl, "mindtct", rng, permutation=perm)
    assert np.allclose(b.p, (1.1 * (a.p - c) + c)[perm])
    with pytest.raises(ValueError, match="permutation"):
        e1_copies.make(a, c, "identity", None, decl, "mindtct", rng)


def test_the_random_copies():
    decl, a = _decl(), _set()
    c = np.array([100.0, 90.0])
    n, u = len(a.t), decl["levels"]["u"]["mindtct"]
    b, src, _ = e1_copies.make(a, c, "missing", 1.0, decl, "mindtct", np.random.default_rng(4))
    assert len(src) == n - e1_copies.count(u, n) and len(set(src)) == len(src) and src.min() >= 0
    b, src, _ = e1_copies.make(a, c, "spurious", 0.5, decl, "mindtct", np.random.default_rng(4))
    assert len(src) == n + e1_copies.count(0.5 * u, n)
    assert (src == -1).sum() == e1_copies.count(0.5 * u, n)
    kept = src >= 0
    assert np.array_equal(b.p[kept], a.p[src[kept]])
    b, src, _ = e1_copies.make(a, c, "crop", 0.5, decl, "mindtct", np.random.default_rng(4))
    assert len(src) == e1_copies.count(0.5, n)
    b, src, _ = e1_copies.make(a, c, "joint", None, decl, "mindtct", np.random.default_rng(4))
    m = e1_copies.count(0.8, n)
    assert len(src) == m
    assert (src == -1).sum() == e1_copies.count(u, m)
    b2, src2, _ = e1_copies.make(a, c, "joint", None, decl, "mindtct", np.random.default_rng(4))
    assert np.array_equal(b.p, b2.p) and np.array_equal(src, src2)


def test_the_crop_keeps_one_side():
    a = rigid.Minutiae(np.array([[float(k), 0.0] for k in range(10)]), np.zeros(10))
    rng = np.random.default_rng(0)
    psi = math.radians(np.random.default_rng(0).uniform(0.0, 360.0))
    _, src = e1_copies.crop(a, np.arange(10), 0.3, rng)
    proj = a.p @ np.array([math.cos(psi), math.sin(psi)])
    assert sorted(src.tolist()) == sorted(np.argsort(proj, kind="stable")[:3].tolist())
