"""Tests for `implementation/descriptor/descriptor.py` and
`implementation/descriptor/kernel/src/lib.rs` against `docs/descriptor.md`. Made-up minutiae
only. Each worked example computes its expected values by hand, in the test,
from the geometry it builds."""
import math

import numpy as np
import pytest

from implementation.common import rigid
from implementation.descriptor import descriptor

SIDE = 160.0
SIGMA_1 = 9.0
SIGMA_2 = 48.0
RAD = math.pi / 180.0
VARIANTS = [(r, a) for r in descriptor.REGIONS for a in descriptor.ANGLES]


def _m(points, directions=None):
    p = np.array(points, float).reshape(-1, 2)
    t = np.zeros(len(p)) if directions is None else np.array(directions, float)
    return rigid.Minutiae(p, t)


def _compare(a, b, region="square", angle="from_x_axis", sigma_1=SIGMA_1, sigma_2=SIGMA_2,
             **kw):
    return descriptor.compare(a, b, region, angle, SIDE, sigma_1, sigma_2, **kw)


def _match(a, b, i, j, region="square", angle="from_x_axis", sigma_1=SIGMA_1,
           sigma_2=SIGMA_2, **kw):
    return descriptor.match(a, b, i, j, region, angle, SIDE, sigma_1, sigma_2, **kw)


def _row(out, i, j):
    q = np.flatnonzero((out["anchor_a"] == i) & (out["anchor_b"] == j))
    assert len(q) == 1
    q = int(q[0])
    return (int(out["matched_neighbours"][q]), float(out["match_ratio"][q]),
            float(out["score_sum"][q]))


def _rows(out):
    return {(int(a), int(b)): (int(n), float(s)) for a, b, n, s in
            zip(out["anchor_a"], out["anchor_b"], out["matched_neighbours"], out["score_sum"])}


def _in_order(out):
    keys = list(zip(-out["match_ratio"], out["score_sum"], out["anchor_a"], out["anchor_b"]))
    return keys == sorted(keys)


def _turn(x):
    return x % (2 * math.pi)


def _integer_set(rng, n, half=40):
    """n distinct integer positions in [-half, half]^2, integer directions."""
    seen = set()
    while len(seen) < n:
        seen.add(tuple(int(v) for v in rng.integers(-half, half + 1, 2)))
    p = np.array(sorted(seen), float)
    rng.shuffle(p)
    return rigid.Minutiae(p, rng.integers(0, 360, n).astype(float))


# --- worked examples, one for each step, fix and convention ---------------

def test_worked_example():
    """Four points per set; b moves the fourth point 3 px along x. Anchor
    pair (0, 0): neighbours 1 and 2 match exactly, neighbour 3 within the
    tolerances, every other neighbour pair is more than 9 px apart."""
    a = _m([(0, 0), (30, 0), (0, 40), (30, 40)])
    b = _m([(0, 0), (30, 0), (0, 40), (33, 40)])
    dd = abs(50.0 - math.hypot(33.0, 40.0))
    da = abs(math.atan2(40.0, 30.0) - math.atan2(40.0, 33.0))
    s = 0.5 * (dd / SIGMA_1 + da / (SIGMA_2 * RAD))
    out = _compare(a, b)
    assert out["region_minutiae"] == (4, 4) and out["anchor_pairs_defined"]
    n, ratio, total = _row(out, 0, 0)
    assert (n, ratio) == (3, 1.0)            # 3 / (min(4, 4) - 1)
    assert total == pytest.approx(s, abs=1e-12)
    taken = _match(a, b, 0, 0)
    assert [(k, l) for k, l, _ in taken] == [(1, 1), (2, 2), (3, 3)]
    assert taken[0][2] == 0.0 and taken[1][2] == 0.0
    assert taken[2][2] == pytest.approx(s, abs=1e-12)
    assert len(out["anchor_a"]) == 16 and _in_order(out)


def test_the_angle_difference_turns():
    """Fix 1: the neighbour lines at +1 and -1 degree are 2 degrees apart,
    and so are those at 179 and -179 degrees."""
    for deg in (1.0, 179.0):
        x, y = 100 * math.cos(deg * RAD), 100 * math.sin(deg * RAD)
        a, b = _m([(0, 0), (x, y)]), _m([(0, 0), (x, -y)])
        n, _, total = _row(_compare(a, b, sigma_2=3.0), 0, 0)
        assert n == 1 and total == pytest.approx(0.5 * 2.0 / 3.0, abs=1e-9)
        assert _row(_compare(a, b, sigma_2=1.9), 0, 0)[0] == 0


def test_the_score_is_halved():
    """Fix 2: a distance difference of half the tolerance and no angle
    difference score 0.25, not 0.5."""
    a, b = _m([(0, 0), (10, 0)]), _m([(0, 0), (14.5, 0)])
    assert _match(a, b, 0, 0) == [(1, 1, 0.25)]
    assert _row(_compare(a, b), 0, 0) == (1, 1.0, 0.25)


def test_the_ratio_divides_by_the_number_of_neighbours():
    """Fix 3: 5 region minutiae against 3; anchor pair (0, 0) matches both
    neighbours of b, so R = 2 / (min(5, 3) - 1) = 1."""
    a = _m([(0, 0), (20, 0), (0, 25), (30, 30), (-20, 10)])
    b = _m([(0, 0), (20, 0), (0, 25)])
    out = _compare(a, b)
    assert out["region_minutiae"] == (5, 3)
    assert _row(out, 0, 0) == (2, 1.0, 0.0)


def test_the_matching_is_greedy():
    """Fix 4: distance differences (k1, l1) 2, (k1, l2) 6, (k2, l1) 8,
    (k2, l2) 16. Greedy takes (k1, l1) and stops: 1 pair. The maximum
    matching, (k1, l2) and (k2, l1), has 2."""
    a = _m([(0, 0), (10, 0), (20, 0)])
    b = _m([(0, 0), (12, 0), (4, 0)])
    assert _match(a, b, 0, 0) == [(1, 1, 0.5 * (2.0 / SIGMA_1 + 0.0 / (SIGMA_2 * RAD)))]
    assert _row(_compare(a, b), 0, 0)[:2] == (1, 0.5)


def test_the_angle_covers_every_direction():
    """Fix 5: a neighbour straight to the left, dx < 0 and dy = 0, has the
    angle pi."""
    d = descriptor.describe(_m([(0, 0), (-10, 0)]), "square", "from_x_axis", SIDE)
    assert d["angles"][0, 1] == pytest.approx(math.pi, abs=1e-15)
    assert d["angles"][1, 0] == 0.0


def test_ties_take_the_smaller_indices():
    """Convention 2: two neighbours of a at one point tie for l = 1, and
    two neighbours of b tie for k = 1; the smaller index wins."""
    a, b = _m([(0, 0), (10, 0), (10, 0)]), _m([(0, 0), (10, 0)])
    assert _match(a, b, 0, 0) == [(1, 1, 0.0)]
    assert _match(b, a, 0, 0) == [(1, 1, 0.0)]


def test_a_neighbour_without_an_angle_is_not_compared():
    """Convention 1: a neighbour at the point of its anchor has no angle,
    so no neighbour pair is compatible; for around_centre, a minutia at the
    centre has none."""
    a = _m([(0, 0), (0, 0)])
    for angle in descriptor.ANGLES:
        out = _compare(a, a, angle=angle)
        assert out["undefined_angles"] == (2, 2)
        assert set(out["matched_neighbours"].tolist()) == {0}
    c = _m([(-10, 0), (10, 0), (0, 0)])       # the centre is (0, 0)
    d = descriptor.describe(c, "square", "around_centre", SIDE)
    assert d["undefined_angles"] == 4
    assert np.isnan(d["angles"][0, 2]) and np.isnan(d["angles"][2, 1])
    assert d["angles"][0, 1] == pytest.approx(math.pi, abs=1e-15)
    out = _compare(c, c, angle="around_centre")
    assert _row(out, 0, 0)[0] == 1           # neighbour 1 only, not 2


def test_the_regions():
    """Step 2: with the centre at (0, 0), the square keeps |x|, |y| <= 80;
    the disk keeps a distance <= 160 / sqrt(pi) = 90.27."""
    m = _m([(90, 0), (91, 0), (80, 80), (81, 0), (0, 0)])
    sq = descriptor.describe(m, "square", "from_x_axis", SIDE, centre=(0.0, 0.0))
    dk = descriptor.describe(m, "disk", "from_x_axis", SIDE, centre=(0.0, 0.0))
    assert sq["region_minutiae"].tolist() == [2, 4]
    assert dk["region_minutiae"].tolist() == [0, 3, 4]
    assert sq["centre"].tolist() == [0.0, 0.0]


def test_the_centre_is_the_mean():
    """Step 1: the mean of all minutiae, before the region. The far point
    moves the centre to (52.5, 5) and itself falls outside the square; the
    mean of the three points left would be (3.33, 6.67)."""
    m = _m([(0, 0), (10, 0), (0, 20), (200, 0)])
    d = descriptor.describe(m, "square", "from_x_axis", SIDE)
    assert d["centre"].tolist() == [210 / 4, 20 / 4]
    assert d["region_minutiae"].tolist() == [0, 1, 2]


def test_the_three_angles():
    """Step 4, entry by entry, for minutiae (0, 0) at 90 degrees, (10, 0)
    at 0 and (0, 10) at 0."""
    m = _m([(0, 0), (10, 0), (0, 10)], [90.0, 0.0, 0.0])
    pi = math.pi
    x = descriptor.describe(m, "square", "from_x_axis", SIDE)["angles"]
    want = {(0, 1): 0.0, (0, 2): pi / 2, (1, 0): pi, (1, 2): 3 * pi / 4,
            (2, 0): 3 * pi / 2, (2, 1): 7 * pi / 4}
    for (i, j), v in want.items():
        assert x[i, j] == pytest.approx(v, abs=1e-12)
    d = descriptor.describe(m, "square", "from_minutia_direction", SIDE)["angles"]
    want = {(0, 1): 3 * pi / 2, (0, 2): 0.0, (1, 0): pi, (1, 2): 3 * pi / 4}
    for (i, j), v in want.items():
        assert d[i, j] == pytest.approx(v, abs=1e-12)
    c = descriptor.describe(m, "square", "around_centre", SIDE)
    cx, cy = c["centre"]
    phi = [math.atan2(y - cy, x_ - cx) for x_, y in [(0, 0), (10, 0), (0, 10)]]
    for i in range(3):
        for j in range(3):
            if i != j:
                assert c["angles"][i, j] == pytest.approx(_turn(phi[i] - phi[j]), abs=1e-12)


def test_fewer_than_two_region_minutiae_give_no_anchor_pairs():
    out = _compare(_m([(0, 0)]), _m([(0, 0), (5, 5)]))
    assert not out["anchor_pairs_defined"] and len(out["anchor_a"]) == 0
    out = _compare(_m(np.zeros((0, 2))), _m([(0, 0), (5, 5)]))
    assert out["region_minutiae"] == (0, 2) and not out["anchor_pairs_defined"]


def test_bad_input_is_refused():
    a = _m([(0, 0), (10, 0)])
    with pytest.raises(ValueError):
        _compare(a, a, region="ring")
    with pytest.raises(ValueError):
        _compare(a, a, sigma_1=0.0)
    with pytest.raises(ValueError):
        _match(a, a, 0, 0, centre_a=(500.0, 500.0))   # the anchor is outside


def test_a_missing_library_stops_the_run(monkeypatch):
    monkeypatch.setattr(descriptor, "_lib", None)
    monkeypatch.setattr(descriptor, "LIBRARY", "build/no-such-library.so")
    with pytest.raises(RuntimeError):
        descriptor.compare(_m([(0, 0)]), _m([(0, 0)]), "square", "from_x_axis", 1, 1, 1)


# --- properties --------------------------------------------------------------

def test_identity():
    """One set against itself: each (i, i) has R = 1 and a score sum of 0;
    its matching is (k, k) for every neighbour k, in index order."""
    rng = np.random.default_rng(1)
    m = _integer_set(rng, 30)
    for region, angle in VARIANTS:
        out = _compare(m, m, region, angle)
        assert out["undefined_angles"] == (0, 0) and _in_order(out)
        rows = _rows(out)
        for i in range(30):
            assert rows[(i, i)] == (29, 0.0)
        assert _match(m, m, 7, 7, region, angle) == [(k, k, 0.0) for k in range(30) if k != 7]


def test_translation():
    """An integer translation: the same output for the angles from the
    x-axis and from the minutia direction; around the centre, whose position
    rounds differently, the same matches and score sums within 1e-9."""
    rng = np.random.default_rng(2)
    a = _integer_set(rng, 25)
    b = rigid.Minutiae(a.p + rng.normal(0, 2.0, a.p.shape), a.t + rng.normal(0, 5.0, 25))
    moved = rigid.Minutiae(a.p + np.array([17.0, -11.0]), a.t)
    for region, angle in VARIANTS:
        one, two = _compare(a, b, region, angle), _compare(moved, b, region, angle)
        if angle == "around_centre":
            r1, r2 = _rows(one), _rows(two)
            assert r1.keys() == r2.keys()
            for k in r1:
                assert r1[k][0] == r2[k][0]
                assert r1[k][1] == pytest.approx(r2[k][1], abs=1e-9)
        else:
            for key in ("anchor_a", "anchor_b", "matched_neighbours", "score_sum",
                        "match_ratio"):
                assert np.array_equal(one[key], two[key])


def _rotate(m, deg, about=(3.0, -2.0)):
    c, s = math.cos(deg * RAD), math.sin(deg * RAD)
    q = m.p - np.array(about)
    p = np.stack([c * q[:, 0] - s * q[:, 1], s * q[:, 0] + c * q[:, 1]], 1) + np.array(about)
    return rigid.Minutiae(p, m.t + deg)


def test_rotation():
    """The disk with an angle around the centre or from the minutia
    direction: rotating a changes no match and no score sum beyond 1e-9."""
    rng = np.random.default_rng(3)
    a = _integer_set(rng, 25)
    b = rigid.Minutiae(a.p + rng.normal(0, 2.0, a.p.shape), a.t + rng.normal(0, 5.0, 25))
    for deg in (17.0, 90.0, 133.0, 250.0):
        for angle in ("around_centre", "from_minutia_direction"):
            r1 = _rows(_compare(a, b, "disk", angle))
            r2 = _rows(_compare(_rotate(a, deg), b, "disk", angle))
            assert r1.keys() == r2.keys()
            for k in r1:
                assert r1[k][0] == r2[k][0]
                assert r1[k][1] == pytest.approx(r2[k][1], abs=1e-9)


def test_the_angle_from_the_x_axis_turns_with_the_print():
    """Every angle from the x-axis moves by the rotation, modulo 2 pi."""
    rng = np.random.default_rng(4)
    a = _integer_set(rng, 20)
    one = descriptor.describe(a, "disk", "from_x_axis", SIDE)
    for deg in (17.0, 133.0):
        two = descriptor.describe(_rotate(a, deg), "disk", "from_x_axis", SIDE)
        assert np.array_equal(one["region_minutiae"], two["region_minutiae"])
        off = ~np.eye(len(one["region_minutiae"]), dtype=bool)
        diff = np.abs((two["angles"] - one["angles"] - deg * RAD)[off])
        diff = np.minimum(diff % (2 * math.pi), 2 * math.pi - diff % (2 * math.pi))
        assert diff.max() < 1e-9


def test_the_order_of_the_minutiae_does_not_matter():
    """Permuting the minutia list of a gives the same output, mapped."""
    rng = np.random.default_rng(5)
    a = _integer_set(rng, 25)
    b = rigid.Minutiae(a.p + rng.normal(0, 2.0, a.p.shape), a.t + rng.normal(0, 5.0, 25))
    perm = rng.permutation(25)
    shuffled = rigid.Minutiae(a.p[perm], a.t[perm])
    for region, angle in VARIANTS:
        r1 = _rows(_compare(a, b, region, angle))
        r2 = {(int(perm[i]), j): v for (i, j), v in _rows(_compare(shuffled, b, region, angle)).items()}
        assert r1 == r2


def test_the_kernel_record():
    rec = descriptor.info()
    assert rec["library"] == descriptor.LIBRARY and len(rec["library_sha256"]) == 64
    assert set(rec["sources"]) == set(descriptor.SOURCES)
