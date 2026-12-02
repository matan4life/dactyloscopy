"""The check implementation of the descriptor of `docs/descriptor.md`, in
numpy. It has the interface of `descriptor` and exists only to check the
Rust kernel: `make descriptor-backends` and the tests compare the two bit
for bit. No experiment reads it.

It follows `docs/descriptor.md` step by step, independently of the kernel,
with the arithmetic that the kernel states in its docstring:
- the centre is the plain sum of the positions, from 0, in index order,
  divided by n;
- `hypot`, `arctan2` and `remainder` are numpy's: the C library functions,
  and `fmod` with the sign of the divisor;
- degrees become radians as `x * (pi / 180)`;
- an angle that does not exist is NaN; no comparison with NaN holds;
- the matching sorts the compatible neighbour pairs by (score, k, l) and
  takes each pair whose row and column are still free.
"""
import numpy as np

from implementation.descriptor.descriptor import ANGLES, REGIONS

TWO_PI = 2.0 * np.pi
RADIANS = np.pi / 180.0


def _check(region, angle, side, tol_d, tol_a_deg):
    if region not in REGIONS or angle not in ANGLES:
        raise ValueError("region %r or angle %r is not one of %s, %s"
                         % (region, angle, REGIONS, ANGLES))
    if not (side > 0 and tol_d > 0 and tol_a_deg > 0):
        raise ValueError("a tolerance or a square side that is not positive")


def describe(m, region, angle, square_side_px, centre=None):
    """Steps 1 to 4 for one impression, as `descriptor.describe`."""
    _check(region, angle, square_side_px, 1.0, 1.0)
    p = np.asarray(m.p, np.float64).reshape(-1, 2)
    t = np.asarray(m.t, np.float64).reshape(-1)
    n = len(t)
    side = float(square_side_px)
    if centre is not None:
        c = np.asarray(centre, np.float64).reshape(2)
        cx, cy = float(c[0]), float(c[1])
    elif n:
        sx = sy = 0.0
        for k in range(n):
            sx += float(p[k, 0])
            sy += float(p[k, 1])
        cx, cy = sx / n, sy / n
    else:
        cx = cy = float("nan")
    dx, dy = p[:, 0] - cx, p[:, 1] - cy
    if region == "square":
        inside = (np.abs(dx) <= side / 2.0) & (np.abs(dy) <= side / 2.0)
    else:
        inside = np.hypot(dx, dy) <= side / np.sqrt(np.pi)
    index = np.flatnonzero(inside)
    q, theta = p[index], t[index]
    k = len(index)
    ddx = q[None, :, 0] - q[:, None, 0]          # [i, j] = x_j - x_i
    ddy = q[None, :, 1] - q[:, None, 1]
    distances = np.hypot(ddx, ddy)
    off = ~np.eye(k, dtype=bool)
    distances[~off] = 0.0
    coincident = (ddx == 0.0) & (ddy == 0.0)
    if angle == "from_x_axis":
        angles = np.remainder(np.arctan2(ddy, ddx), TWO_PI)
        angles[coincident] = np.nan
    elif angle == "around_centre":
        rx, ry = q[:, 0] - cx, q[:, 1] - cy
        polar = np.arctan2(ry, rx)
        polar[(rx == 0.0) & (ry == 0.0)] = np.nan
        angles = np.remainder(polar[:, None] - polar[None, :], TWO_PI)
    else:
        angles = np.remainder(np.arctan2(ddy, ddx) - (theta * RADIANS)[:, None], TWO_PI)
        angles[coincident] = np.nan
    angles[~off] = np.nan
    return {"region_minutiae": index.astype(np.int64), "distances": distances,
            "angles": angles, "centre": np.array([cx, cy]),
            "undefined_angles": int(np.isnan(angles[off]).sum())}


def _taken(da, db, i, j, tol_d, tol_a):
    """Steps 5 to 7 for the anchor pair (i, j), region indices: the pairs
    (k, l, score) in the order the matching takes them."""
    ka = np.flatnonzero(np.arange(len(da["region_minutiae"])) != i)
    lb = np.flatnonzero(np.arange(len(db["region_minutiae"])) != j)
    dd = np.abs(da["distances"][i, ka][:, None] - db["distances"][j, lb][None, :])
    delta = np.abs(da["angles"][i, ka][:, None] - db["angles"][j, lb][None, :])
    dang = np.minimum(delta, TWO_PI - delta)
    ok = (dd <= tol_d) & (dang <= tol_a)
    rows, cols = np.nonzero(ok)
    score = 0.5 * (dd[rows, cols] / tol_d + dang[rows, cols] / tol_a)
    k, l = ka[rows], lb[cols]
    order = np.lexsort((l, k, score))
    free_a, free_b = set(), set()
    out = []
    for q in order:
        kk, ll = int(k[q]), int(l[q])
        if kk not in free_a and ll not in free_b:
            free_a.add(kk)
            free_b.add(ll)
            out.append((kk, ll, float(score[q])))
    return out


def compare(a, b, region, angle, square_side_px, distance_tolerance_px,
            angle_tolerance_deg, centre_a=None, centre_b=None):
    """Steps 1 to 9, as `descriptor.compare`."""
    _check(region, angle, square_side_px, distance_tolerance_px, angle_tolerance_deg)
    tol_d = float(distance_tolerance_px)
    tol_a = float(angle_tolerance_deg) * RADIANS
    da = describe(a, region, angle, square_side_px, centre_a)
    db = describe(b, region, angle, square_side_px, centre_b)
    ia, ib = da["region_minutiae"], db["region_minutiae"]
    ma, mb = len(ia), len(ib)
    rows = []
    if ma >= 2 and mb >= 2:
        denominator = min(ma, mb) - 1
        for i in range(ma):
            for j in range(mb):
                taken = _taken(da, db, i, j, tol_d, tol_a)
                total = 0.0
                for _, _, s in taken:
                    total += s
                n = len(taken)
                rows.append((n / denominator, total, int(ia[i]), int(ib[j]), n))
        rows.sort(key=lambda r: (-r[0], r[1], r[2], r[3]))
    col = list(zip(*rows)) if rows else [(), (), (), (), ()]
    return {"region_minutiae": (ma, mb),
            "undefined_angles": (da["undefined_angles"], db["undefined_angles"]),
            "centre_a": da["centre"], "centre_b": db["centre"],
            "anchor_pairs_defined": bool(ma >= 2 and mb >= 2),
            "anchor_a": np.array(col[2], np.int64), "anchor_b": np.array(col[3], np.int64),
            "matched_neighbours": np.array(col[4], np.int64),
            "score_sum": np.array(col[1], np.float64),
            "match_ratio": np.array(col[0], np.float64)}


def match(a, b, anchor_a, anchor_b, region, angle, square_side_px,
          distance_tolerance_px, angle_tolerance_deg, centre_a=None, centre_b=None):
    """The matching of one anchor pair, as `descriptor.match`."""
    _check(region, angle, square_side_px, distance_tolerance_px, angle_tolerance_deg)
    da = describe(a, region, angle, square_side_px, centre_a)
    db = describe(b, region, angle, square_side_px, centre_b)
    ia, ib = da["region_minutiae"].tolist(), db["region_minutiae"].tolist()
    if anchor_a not in ia or anchor_b not in ib:
        raise ValueError("match: an anchor outside its region")
    taken = _taken(da, db, ia.index(anchor_a), ib.index(anchor_b),
                   float(distance_tolerance_px), float(angle_tolerance_deg) * RADIANS)
    return [(ia[k], ib[l], s) for k, l, s in taken]
