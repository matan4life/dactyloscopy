"""The copies of E1 (declaration `experiments/E1-known-transforms.toml`,
steps 2 and 3): impression a, one perturbation P, the copy b = P(a).

A copy is (b, source): `b` a `rigid.Minutiae`, `source[q]` the index in a
of the minutia that b[q] comes from, or -1 for a spurious one. Each function
takes its random generator from the caller, which draws in the parent
process. Positions stay real numbers.
"""
import math

import numpy as np

from implementation.library import rigid

# the integer codes of the generator key, [seed, stream, impression,
# extractor, condition, level, repeat]
CONDITIONS = ("identity", "translation", "rotation", "scale", "noise", "missing",
              "spurious", "crop", "joint")
RANDOM = ("noise", "missing", "spurious", "crop", "joint")
ORACLE = ("missing", "spurious", "crop", "joint")


def count(f, n):
    """The count f x n, rounded as the declaration says: floor(f x n + 0.5)."""
    return int(math.floor(f * n + 0.5))


def conditions(decl):
    """Each condition of the declaration: (condition, level index, value), in
    the order of [conditions]."""
    c, lev = decl["conditions"], decl["levels"]
    tol = float(decl["descriptor"]["angle_tolerance_deg"])
    rows = [("identity", 0, None), ("translation", 0, tuple(float(v) for v in c["translation_px"]))]
    angles = [f * tol for f in c["rotation_factors"]] + list(c["rotation_extra_deg"])
    rows += [("rotation", k, float(v)) for k, v in enumerate(angles)]
    rows += [("scale", k, float(v)) for k, v in enumerate(c["scale"])]
    rows += [("noise", k, float(v)) for k, v in enumerate(c["noise_factors"])]
    rows += [("missing", k, float(v)) for k, v in enumerate(c["missing_factors"])]
    rows += [("spurious", k, float(v)) for k, v in enumerate(c["spurious_factors"])]
    rows += [("crop", k, float(lev[name])) for k, name in enumerate(c["crop_shares"])]
    rows += [("joint", 0, None)]
    return rows


def generator(seed, stream, impression, extractor, condition, level, repeat):
    return np.random.default_rng([int(seed), int(stream), int(impression), int(extractor),
                                  CONDITIONS.index(condition), int(level), int(repeat)])


def rotate(p, centre, phi):
    """Positions turned by phi degrees about `centre`."""
    c = np.asarray(centre, float)
    return (np.asarray(p, float) - c) @ rigid.rot(phi).T + c


def hull(p):
    """The convex hull of the points, counter-clockwise, by the monotone
    chain; collinear points are left out."""
    pts = sorted(set(map(tuple, np.asarray(p, float).tolist())))
    if len(pts) < 3:
        return np.array(pts, float).reshape(-1, 2)

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower, upper = [], []
    for q in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], q) <= 0:
            lower.pop()
        lower.append(q)
    for q in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], q) <= 0:
            upper.pop()
        upper.append(q)
    return np.array(lower[:-1] + upper[:-1], float)


def inside(poly, q):
    """For each point of q: is it inside the counter-clockwise convex
    polygon, edges included?"""
    q = np.asarray(q, float).reshape(-1, 2)
    ok = np.ones(len(q), bool)
    for k in range(len(poly)):
        a, b = poly[k], poly[(k + 1) % len(poly)]
        ok &= (b[0] - a[0]) * (q[:, 1] - a[1]) - (b[1] - a[1]) * (q[:, 0] - a[0]) >= 0
    return ok


def uniform_in_hull(p, k, rng):
    """k points uniform in the convex hull of p, by rejection from its
    bounding box, in the order of the draws."""
    poly = hull(p)
    if len(poly) < 3:
        raise ValueError("the convex hull of %d points has no area" % len(p))
    lo, hi = poly.min(0), poly.max(0)
    out = []
    while len(out) < k:
        q = rng.uniform(lo, hi, (max(4 * (k - len(out)), 8), 2))
        out.extend(q[inside(poly, q)].tolist())
    return np.array(out[:k], float).reshape(-1, 2)


def _take(m, source, keep):
    return rigid.Minutiae(m.p[keep], m.t[keep]), source[keep]


def missing(m, source, k, rng):
    """Remove k minutiae, drawn uniformly without replacement."""
    drop = rng.choice(len(source), size=k, replace=False)
    keep = np.setdiff1d(np.arange(len(source)), drop)
    return _take(m, source, keep)


def spurious(m, source, k, rng, around):
    """Add k minutiae uniform in the convex hull of `around`, with a
    direction uniform in [0, 360)."""
    p = uniform_in_hull(around, k, rng)
    t = rng.uniform(0.0, 360.0, k)
    return (rigid.Minutiae(np.vstack([m.p, p]), np.concatenate([m.t, t])),
            np.concatenate([source, -np.ones(k, int)]))


def crop(m, source, share, rng):
    """Keep share x n minutiae on one side of a straight cut in a random
    direction: the smallest projections; a tie keeps the lower index."""
    psi = math.radians(rng.uniform(0.0, 360.0))
    proj = m.p @ np.array([math.cos(psi), math.sin(psi)])
    keep = np.sort(np.argsort(proj, kind="stable")[:count(share, len(source))])
    return _take(m, source, keep)


def noise(m, sigma_px, sigma_deg, rng):
    p = m.p + rng.normal(0.0, sigma_px, m.p.shape)
    t = (m.t + rng.normal(0.0, sigma_deg, m.t.shape)) % 360.0
    return rigid.Minutiae(p, t)


def make(a, centre, condition, value, decl, extractor, rng, permutation=None):
    """The copy of `a` under one condition. `centre` is the centre of a.
    Returns (b, source, oracle): `oracle` is P applied to the centre of a by
    its rigid part. A deterministic condition takes `permutation`; a random
    one draws its own after the copy."""
    lev = decl["levels"]
    u = float(lev["u"][extractor])
    n = len(a.t)
    src = np.arange(n)
    b = rigid.Minutiae(np.array(a.p, float), np.array(a.t, float))
    oracle = np.asarray(centre, float)
    if condition == "translation":
        b = rigid.Minutiae(b.p + np.array(value, float), b.t)
        oracle = oracle + np.array(value, float)
    elif condition == "rotation":
        b = rigid.Minutiae(rotate(b.p, centre, value), (b.t + value) % 360.0)
    elif condition == "scale":
        b = rigid.Minutiae(value * (b.p - centre) + centre, b.t)
    elif condition == "noise":
        b = noise(b, value * float(lev["sigma_pos_px"]),
                  value * float(lev["sigma_dir_deg"][extractor]), rng)
    elif condition == "missing":
        b, src = missing(b, src, count(value * u, n), rng)
    elif condition == "spurious":
        b, src = spurious(b, src, count(value * u, n), rng, a.p)
    elif condition == "crop":
        b, src = crop(b, src, value, rng)
    elif condition == "joint":
        rows = lev["joint_rows"]
        row = rows[int(rng.integers(len(rows)))]
        b, src = crop(b, src, float(row["overlap_share"]), rng)
        m = len(src)
        around = b.p.copy()
        b, src = missing(b, src, count(u, m), rng)
        b, src = spurious(b, src, count(u, m), rng, around)
        b = noise(b, float(lev["sigma_pos_px"]), float(lev["sigma_dir_deg"][extractor]), rng)
        phi = float(row["rotation_deg"])
        b = rigid.Minutiae(rotate(b.p, centre, phi), (b.t + phi) % 360.0)
    elif condition != "identity":
        raise ValueError("unknown condition %r" % condition)
    if condition in RANDOM:
        permutation = rng.permutation(len(src))
    elif permutation is None or len(permutation) != len(src):
        raise ValueError("%s needs the permutation of the impression" % condition)
    perm = np.asarray(permutation)
    return rigid.Minutiae(b.p[perm], b.t[perm]), src[perm], oracle
