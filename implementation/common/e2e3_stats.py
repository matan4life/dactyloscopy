"""The statistics of step 1 of `experiments/E2E3-DB1A.toml`: the tables, the
tests of [statistics] and the predictions.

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
from implementation.studies.e1 import e1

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
        h = e1.hits(rows, K)
        c = e1.chances(rows, K)
        cell["hit"][str(K)] = interval(h.mean(), boot_mean(h, f, len(fingers), idx))
        cell["chance"][str(K)] = float(c.mean())
        cell["hit_minus_chance"][str(K)] = interval((h - c).mean(),
                                                    boot_mean(h - c, f, len(fingers), idx))
    return cell


def above(cell):
    return cell["lo"] is not None and cell["lo"] > 0.0


def below(cell):
    return cell["hi"] is not None and cell["hi"] < 0.0
