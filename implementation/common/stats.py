"""The statistics that the studies share.

- Intervals: cluster bootstrap by finger. A genuine pair counts with the
  multiplicity of its finger in a draw; an impostor pair of the fingers f
  and g counts with the multiplicity of f times that of g.
- p-value: two-sided, from the bootstrap distribution of a difference:
  min(1, 2 x the share of draws on the far side of 0); 1 when the estimate
  is 0.
- Holm at 0.05 over one family; McNemar exact, two-sided.
"""
import math

import numpy as np

from implementation.common import matching

ALPHA = 0.05


# ------------------------------------------------------------ bootstrap
def fid(rows, fingers):
    pos = {f: q for q, f in enumerate(fingers)}
    return np.array([pos[r["finger"]] for r in rows], int)


def boot_mean(values, f, nf, idx):
    """The bootstrap means of `values` by finger."""
    v = np.asarray(values, float)
    s = np.bincount(f, weights=v, minlength=nf)
    n = np.bincount(f, minlength=nf).astype(float)
    return s[idx].sum(1) / np.maximum(n[idx].sum(1), 1)


def interval(mean, boot):
    """The mean and the 2.5 and 97.5 percentiles of the draws that have a
    value; a draw without one (an AUC with no impostor drawn) is counted."""
    boot = np.asarray(boot, float)
    ok = boot[np.isfinite(boot)]
    out = {"mean": None if mean is None else float(mean),
           "lo": float(np.percentile(ok, 2.5)) if len(ok) else None,
           "hi": float(np.percentile(ok, 97.5)) if len(ok) else None}
    if len(ok) < len(boot):
        out["draws_without_value"] = int(len(boot) - len(ok))
    return out


def p_value(mean, boot):
    """Two-sided: min(1, 2 x the share of draws on the far side of 0)."""
    if mean is None or mean == 0.0:
        return 1.0
    boot = np.asarray(boot, float)
    boot = boot[np.isfinite(boot)]
    far = np.mean(boot <= 0.0) if mean > 0.0 else np.mean(boot >= 0.0)
    return float(min(1.0, 2.0 * far))


def paired(x_rows, y_rows, value, fingers, idx):
    """value(x) - value(y) over rows paired by position: the mean, its
    interval and its p-value."""
    if [(r["pair"], r["extractor"]) for r in x_rows] != [(r["pair"], r["extractor"])
                                                         for r in y_rows]:
        raise ValueError("the rows are not paired")
    d = np.array([value(a) - value(b) for a, b in zip(x_rows, y_rows)], float)
    f = fid(x_rows, fingers)
    boot = boot_mean(d, f, len(fingers), idx)
    m = float(d.mean()) if len(d) else None
    return dict(interval(m, boot), p=p_value(m, boot), pairs=len(d))


def hit(K):
    return lambda r: 1.0 if r["rank"] is not None and r["rank"] <= K else 0.0


# ------------------------------------------------------------ AUC
def multiplicities(idx, nf):
    """For each draw, how often each finger was drawn: (B, nf)."""
    out = np.zeros((len(idx), nf))
    for b, row in enumerate(idx):
        out[b] = np.bincount(row, minlength=nf)
    return out


def weighted_auc(gen, imp, wg, wi):
    """The Mann-Whitney AUC with average ranks for ties, each score counted
    with its weight: P(g > i) + P(g = i) / 2."""
    gen, imp = np.asarray(gen, float), np.asarray(imp, float)
    vals, inv = np.unique(imp, return_inverse=True)
    w = np.bincount(inv, weights=wi, minlength=len(vals))
    below = np.concatenate([[0.0], np.cumsum(w)])
    lo = np.searchsorted(vals, gen, side="left")
    hi = np.searchsorted(vals, gen, side="right")
    num = (wg * (below[lo] + 0.5 * (below[hi] - below[lo]))).sum()
    den = wg.sum() * wi.sum()
    return float(num / den) if den else None


def auc_boot(gen, gen_f, imp, imp_f, idx, nf):
    """The AUC of each bootstrap draw; impostor pairs weigh m_f x m_g."""
    m = multiplicities(idx, nf)
    gen_f = np.asarray(gen_f, int)
    fa, fb = (np.asarray(x, int) for x in zip(*imp_f))
    return np.array([weighted_auc(gen, imp, m[b][gen_f], m[b][fa] * m[b][fb])
                     for b in range(len(idx))], float)


def auc_difference(x, y, gen_f, imp_f, idx, nf):
    """AUC(x) - AUC(y), x and y each (genuine scores, impostor scores) of the
    same pairs."""
    ax = matching.auc_at_1(list(x[0]), list(x[1]))
    ay = matching.auc_at_1(list(y[0]), list(y[1]))
    bx = auc_boot(x[0], gen_f, x[1], imp_f, idx, nf)
    by = auc_boot(y[0], gen_f, y[1], imp_f, idx, nf)
    return {"auc_x": ax, "auc_y": ay, "auc_x_interval": interval(ax, bx),
            "auc_y_interval": interval(ay, by),
            "difference": dict(interval(ax - ay, bx - by), p=p_value(ax - ay, bx - by))}


# ------------------------------------------------------------ tests
def holm(ps, alpha=ALPHA):
    """Holm's step-down: for each p, True when rejected."""
    order = sorted(range(len(ps)), key=lambda k: ps[k])
    out = [False] * len(ps)
    m = len(ps)
    for step, k in enumerate(order):
        if ps[k] <= alpha / (m - step):
            out[k] = True
        else:
            break
    return out


def mcnemar(x_hits, y_hits):
    """Exact two-sided McNemar on paired 0/1 outcomes: b = x only, c = y
    only, p = min(1, 2 P(X <= min(b, c))), X ~ Bin(b + c, 1/2)."""
    x, y = np.asarray(x_hits, bool), np.asarray(y_hits, bool)
    b, c = int((x & ~y).sum()), int((~x & y).sum())
    n = b + c
    if not n:
        return {"x_only": b, "y_only": c, "p": 1.0}
    tail = sum(math.comb(n, k) for k in range(min(b, c) + 1)) / 2.0 ** n
    return {"x_only": b, "y_only": c, "p": float(min(1.0, 2.0 * tail))}


# ------------------------------------------------------------ tables
def hit_cell(rows, fingers, idx, Ks):
    if not rows:
        return {"pairs": 0}
    f = fid(rows, fingers)
    cell = {"pairs": len(rows), "share_G0": float(np.mean([r["G"] == 0 for r in rows])),
            "hit": {}, "chance": {}, "hit_minus_chance": {}}
    for K in Ks:
        h = hits(rows, K)
        c = chances(rows, K)
        cell["hit"][str(K)] = interval(h.mean(), boot_mean(h, f, len(fingers), idx))
        cell["chance"][str(K)] = float(c.mean())
        cell["hit_minus_chance"][str(K)] = interval((h - c).mean(),
                                                    boot_mean(h - c, f, len(fingers), idx))
    return cell


def above(cell):
    return cell["lo"] is not None and cell["lo"] > 0.0


def below(cell):
    return cell["hi"] is not None and cell["hi"] < 0.0


# ------------------------------------------------------------ chance, intervals and ranks
def chance(N, G, K):
    """1 - C(N - G, K) / C(N, K): the chance that K anchor pairs drawn at
    random include a true one."""
    if G <= 0 or N <= 0:
        return 0.0
    if K >= N or N - G < K:
        return 1.0
    return 1.0 - math.prod((N - G - q) / (N - q) for q in range(K))


def draws(seed, stream, fingers, B=2000):
    rng = np.random.default_rng([int(seed), int(stream)])
    return rng.integers(0, len(fingers), (B, len(fingers)))


def mean_interval(values, finger_ids, n_fingers, idx):
    """The mean and the bootstrap interval of the mean, by finger."""
    v = np.asarray(values, float)
    f = np.asarray(finger_ids, int)
    s = np.bincount(f, weights=v, minlength=n_fingers)
    n = np.bincount(f, minlength=n_fingers).astype(float)
    boot = s[idx].sum(1) / np.maximum(n[idx].sum(1), 1)
    return {"mean": float(v.mean()) if len(v) else None,
            "lo": float(np.percentile(boot, 2.5)), "hi": float(np.percentile(boot, 97.5))}


def median_interval(values, finger_ids, n_fingers, idx):
    v = np.asarray(values, float)
    f = np.asarray(finger_ids, int)
    groups = [v[f == k] for k in range(n_fingers)]
    boot = [np.median(np.concatenate([groups[k] for k in row])) for row in idx]
    return {"median": float(np.median(v)), "lo": float(np.percentile(boot, 2.5)),
            "hi": float(np.percentile(boot, 97.5))}


def hits(rows, K):
    return np.array([r["rank"] is not None and r["rank"] <= K for r in rows], float)


def chances(rows, K):
    return np.array([chance(r["n_a"] * r["n_b"], r["G"], K) for r in rows], float)


def summary(values):
    v = np.asarray(values, float)
    if not len(v):
        return {"n": 0}
    return {"n": int(len(v)), "median": float(np.median(v)), "p10": float(np.percentile(v, 10)),
            "p90": float(np.percentile(v, 90)), "max": float(v.max())}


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


def median_or_none(v):
    return float(np.median(v)) if len(v) else None


def boot_means(values, finger_ids, n_fingers, idx):
    """The bootstrap means of a cluster bootstrap by finger."""
    v = np.asarray(values, float)
    f = np.asarray(finger_ids, int)
    s = np.bincount(f, weights=v, minlength=n_fingers)
    n = np.bincount(f, minlength=n_fingers).astype(float)
    return s[idx].sum(1) / np.maximum(n[idx].sum(1), 1)


# ------------------------------------------------------------ predictions
def direction(c):
    if c["lo"] is not None and c["lo"] > 0.0:
        return "above 0"
    if c["hi"] is not None and c["hi"] < 0.0:
        return "below 0"
    return "no prediction"


def predictions_from(comps_b):
    return {(c["name"], c["extractor"]): direction(c) for c in comps_b}


def check_predictions(preds, comps_a):
    """Each comparison: the predicted direction per extractor and whether it
    holds on DB1_A; a comparison holds when every predicted extractor holds."""
    out = {}
    for c in comps_a:
        want = preds[(c["name"], c["extractor"])]
        if want == "no prediction":
            ok = None
        elif c["holm"]:
            ok = bool(c["rejected"]) and ((c["mean"] > 0.0) == (want == "above 0"))
        else:
            ok = direction(c) == want
        cell = out.setdefault(c["name"], {"extractors": {}})
        cell["extractors"][c["extractor"]] = {"predicted": want, "holds": ok,
                                              "mean": c["mean"], "lo": c["lo"], "hi": c["hi"]}
    for cell in out.values():
        got = [v["holds"] for v in cell["extractors"].values() if v["holds"] is not None]
        cell["holds"] = None if not got else all(got)
    return out
