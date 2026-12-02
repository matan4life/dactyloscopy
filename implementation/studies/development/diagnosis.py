"""The diagnoses of Brief RECS-4, steps A5 and A6. Report only.

- The place error of an anchor pair (i, j) is
  e = ||(p_j - c_b) - (p_i - c_a)||, with the centres of the kernel.
- A5, mechanism 1 (the place in the region): `rotation_trial` gives a, b
  and c on one E1 rotation copy; `development.py` gives e and f on the real
  pairs.
- A5, mechanism 2 (the reciprocal pair): `rotation_trial` with
  `reciprocal=True` gives d. For a wrong anchor pair (i, j) of a copy, s is
  the source of j in a and c(i) the copy of i in b; the neighbour pair is
  (s, c(i)).
- A6: hit@1 with and without the oracle centre, from the E1 trials.
"""
import math

import numpy as np

from implementation.descriptor import descriptor
from implementation.studies.e1 import e1

EPS = e1.EPS
SHIFT_BINS_PX = (0.0, 5.0, 10.0, 20.0, 40.0, 80.0, math.inf)   # A6: convention


# ------------------------------------------------------------ helpers
def place_error(a, b, anchor_a, anchor_b, centre_a, centre_b):
    """e of each anchor pair."""
    pa = np.asarray(a.p, float).reshape(-1, 2)[np.asarray(anchor_a, int)] - np.asarray(centre_a)
    pb = np.asarray(b.p, float).reshape(-1, 2)[np.asarray(anchor_b, int)] - np.asarray(centre_b)
    d = pb - pa
    return np.hypot(d[:, 0], d[:, 1])


def place_order(anchor_a, anchor_b, e):
    """The anchor pairs ranked by e alone: e ascending, then anchor_a, then
    anchor_b."""
    return np.lexsort((np.asarray(anchor_b), np.asarray(anchor_a), np.asarray(e)))


def random_overlap(N, K):
    """The expected overlap of two top-K lists drawn at random from N anchor
    pairs: min(K, N)^2 / N."""
    if N <= 0:
        return 0.0
    m = min(K, N)
    return m * m / float(N)


def average_ranks(x):
    """Ranks from 1; tied values share the mean of their ranks."""
    x = np.asarray(x, float)
    n = len(x)
    if not n:
        return np.zeros(0)
    q = np.argsort(x, kind="mergesort")
    xs = x[q]
    starts = np.r_[0, np.flatnonzero(xs[1:] != xs[:-1]) + 1]
    ends = np.r_[starts[1:], n]
    r = np.empty(n)
    r[q] = np.repeat((starts + ends + 1) / 2.0, ends - starts)
    return r


def spearman(x, y):
    """The Spearman correlation with average ranks for ties; None when one
    side is constant or has fewer than 2 values."""
    if len(x) < 2:
        return None
    rx, ry = average_ranks(x), average_ranks(y)
    rx, ry = rx - rx.mean(), ry - ry.mean()
    den = math.sqrt(float((rx * rx).sum()) * float((ry * ry).sum()))
    if den == 0.0:
        return None
    return float((rx * ry).sum()) / den


def _first(positions):
    return int(positions.min()) + 1 if len(positions) else None


def median_or_none(v):
    return float(np.median(v)) if len(v) else None


# ------------------------------------------------------------ A5 a to d
def rotation_trial(a, b, source, region, prm, K=20, reciprocal=False):
    """A5 a, b, c and, with `reciprocal`, d on one rotation copy of the
    model's angle (from_x_axis)."""
    side, tol_d, tol_a = prm
    angle = "from_x_axis"
    out = descriptor.compare(a, b, region, angle, side, tol_d, tol_a)
    aa, ab = out["anchor_a"], out["anchor_b"]
    source = np.asarray(source, int)
    is_true = source[ab] == aa if len(aa) else np.zeros(0, bool)
    N = len(aa)
    pos = np.flatnonzero(is_true)
    e = place_error(a, b, aa, ab, out["centre_a"], out["centre_b"])
    row = {"n_a": out["region_minutiae"][0], "n_b": out["region_minutiae"][1],
           "anchor_pairs_defined": bool(out["anchor_pairs_defined"]), "N": N,
           "G": int(len(pos)), "rank": _first(pos),
           "e_top_median": median_or_none(e[:K]), "e_all_median": median_or_none(e)}
    # b: the halves by the distance of the true minutia of a from the centre
    r = np.hypot(*(np.asarray(a.p, float)[aa[pos]] - out["centre_a"]).T) if len(pos) else []
    if len(pos):
        inner = r <= np.median(r)
        row.update(G_inner=int(inner.sum()), rank_inner=_first(pos[inner]),
                   G_outer=int((~inner).sum()), rank_outer=_first(pos[~inner]),
                   radius_median_px=float(np.median(r)))
    else:
        row.update(G_inner=0, rank_inner=None, G_outer=0, rank_outer=None, radius_median_px=None)
    # c: the place alone
    q = place_order(aa, ab, e)[:K]
    top = set(zip(aa[:K].tolist(), ab[:K].tolist()))
    row["overlap"] = len(top & set(zip(aa[q].tolist(), ab[q].tolist())))
    row["overlap_random"] = random_overlap(N, K)
    # d: the reciprocal neighbour pair
    if reciprocal:
        da = descriptor.describe(a, region, angle, side)
        db = descriptor.describe(b, region, angle, side)
        in_a = set(int(i) for i in da["region_minutiae"])
        in_b = set(int(j) for j in db["region_minutiae"])
        copy = {int(s): q2 for q2, s in enumerate(source) if s >= 0}
        d = {"wrong_top": 0, "applicable": 0, "contains": 0, "contains_score_zero": 0,
             "contains_score_max": None}
        scores = []
        for q2 in range(min(K, N)):
            if is_true[q2]:
                continue
            d["wrong_top"] += 1
            i, j = int(aa[q2]), int(ab[q2])
            s, ci = int(source[j]), copy.get(i)
            if s < 0 or s not in in_a or ci is None or ci not in in_b:
                continue
            d["applicable"] += 1
            taken = descriptor.match(a, b, i, j, region, angle, side, tol_d, tol_a)
            got = [sc for k, l, sc in taken if k == s and l == ci]
            if got:
                d["contains"] += 1
                d["contains_score_zero"] += got[0] <= EPS
                scores.append(got[0])
        d["contains_score_max"] = max(scores) if scores else None
        row["reciprocal"] = d
    return row, e[:K], e


# ------------------------------------------------------------ statistics
def boot_means(values, finger_ids, n_fingers, idx):
    """The bootstrap means of a cluster bootstrap by finger."""
    v = np.asarray(values, float)
    f = np.asarray(finger_ids, int)
    s = np.bincount(f, weights=v, minlength=n_fingers)
    n = np.bincount(f, minlength=n_fingers).astype(float)
    return s[idx].sum(1) / np.maximum(n[idx].sum(1), 1)


def slope(x, y, finger_ids, n_fingers, idx):
    """The least-squares slope of y on x, with its cluster bootstrap
    interval by finger."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    f = np.asarray(finger_ids, int)

    def sums(w):
        return np.bincount(f, weights=w, minlength=n_fingers)
    n, sx, sy = sums(np.ones(len(x))), sums(x), sums(y)
    sxx, sxy = sums(x * x), sums(x * y)

    def fit(N, X, Y, XX, XY):
        den = N * XX - X * X
        return np.where(den > 0, (N * XY - X * Y) / np.where(den > 0, den, 1.0), np.nan)
    point = float(fit(n.sum(), sx.sum(), sy.sum(), sxx.sum(), sxy.sum()))
    # a draw whose shifts are all equal has no slope: NaN, left out of the
    # percentiles and counted
    boot = fit(n[idx].sum(1), sx[idx].sum(1), sy[idx].sum(1), sxx[idx].sum(1), sxy[idx].sum(1))
    lo, hi = _percentiles(boot)
    return {"slope": None if math.isnan(point) else point, "lo": lo, "hi": hi,
            "draws_without_slope": int(np.isnan(boot).sum()), "boot": boot}


def _percentiles(boot):
    """The 2.5 and 97.5 percentiles of the finite draws; None when none is."""
    ok = boot[np.isfinite(boot)]
    if not len(ok):
        return None, None
    return float(np.percentile(ok, 2.5)), float(np.percentile(ok, 97.5))


# ------------------------------------------------------------ A6
def oracle_pairs(trials, conditions):
    """The E1 trials of `conditions` as (base, oracle) rows of one copy,
    variant and centre."""
    key = lambda r: (r["impression"], r["extractor"], r["condition"], r["level"], r["repeat"],
                     r["region"], r["angle"])
    base = {key(r): r for r in trials if r["condition"] in conditions and not r["oracle"]}
    orc = {key(r): r for r in trials if r["condition"] in conditions and r["oracle"]}
    if base.keys() != orc.keys():
        raise ValueError("a copy lacks its oracle twin")
    return [(base[k], orc[k]) for k in sorted(base)]


def hit1(r):
    return 1.0 if r["rank"] == 1 else 0.0


def a6(trials, variants, extractors, fingers, idx):
    """hit@1 with and without the oracle centre under crop and joint, and
    hit@1 against the shift of the centre under every oracle condition."""
    fid = {f: k for k, f in enumerate(fingers)}
    nf = len(fingers)
    out = {"hit1_crop_joint": [], "shift_bins_px": [b if math.isfinite(b) else None
                                                    for b in SHIFT_BINS_PX],
           "by_shift": [], "loss_per_px": [], "a2_minus": []}
    pairs = oracle_pairs(trials, ("crop", "joint"))
    for cond, level in sorted({(b["condition"], b["level"]) for b, _ in pairs}):
        for region, angle in variants:
            for e in extractors:
                sel = [(b, o) for b, o in pairs if b["condition"] == cond and b["level"] == level
                       and b["region"] == region and b["angle"] == angle and b["extractor"] == e]
                f = [fid[b["finger"]] for b, _ in sel]
                hb = np.array([hit1(b) for b, _ in sel])
                ho = np.array([hit1(o) for _, o in sel])
                out["hit1_crop_joint"].append({
                    "condition": cond, "level": int(level), "region": region, "angle": angle,
                    "extractor": e, "copies": len(sel),
                    "hit1": e1.mean_interval(hb, f, nf, idx),
                    "hit1_oracle": e1.mean_interval(ho, f, nf, idx),
                    "gain": e1.mean_interval(ho - hb, f, nf, idx)})
    pairs = oracle_pairs(trials, ("missing", "spurious", "crop", "joint"))
    slopes = {}
    for region, angle in variants:
        for e in extractors:
            sel = [(b, o) for b, o in pairs
                   if b["region"] == region and b["angle"] == angle and b["extractor"] == e]
            x = np.array([float(b["centre_shift_px"]) for b, _ in sel])
            hb = np.array([hit1(b) for b, _ in sel])
            ho = np.array([hit1(o) for _, o in sel])
            f = [fid[b["finger"]] for b, _ in sel]
            for lo, hi in zip(SHIFT_BINS_PX[:-1], SHIFT_BINS_PX[1:]):
                m = (x >= lo) & (x < hi)
                fm = [fv for fv, keep in zip(f, m) if keep]
                cell = {"region": region, "angle": angle, "extractor": e, "from_px": lo,
                        "below_px": hi if math.isfinite(hi) else None, "copies": int(m.sum())}
                if m.any():
                    cell.update(hit1=float(hb[m].mean()), hit1_oracle=float(ho[m].mean()),
                                loss=e1.mean_interval(ho[m] - hb[m], fm, nf, idx))
                out["by_shift"].append(cell)
            s = slope(x, ho - hb, f, nf, idx)
            slopes[(region, angle, e)] = s
            out["loss_per_px"].append({"region": region, "angle": angle, "extractor": e,
                                       "copies": len(sel), "slope": s["slope"],
                                       "lo": s["lo"], "hi": s["hi"],
                                       "draws_without_slope": s["draws_without_slope"]})
    for region in sorted({v[0] for v in variants}):
        for e in extractors:
            two = slopes.get((region, "around_centre", e))
            for other in ("from_x_axis", "from_minutia_direction"):
                one = slopes.get((region, other, e))
                if two is None or one is None:
                    continue
                if two["slope"] is None or one["slope"] is None:
                    continue
                lo, hi = _percentiles(two["boot"] - one["boot"])
                out["a2_minus"].append({
                    "region": region, "extractor": e, "around_centre_minus": other,
                    "difference": two["slope"] - one["slope"], "lo": lo, "hi": hi,
                    "around_centre_loses_more": two["slope"] > one["slope"]})
    return out
