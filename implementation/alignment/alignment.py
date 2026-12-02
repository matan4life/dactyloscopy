"""Step 1 and step 3 of E0: the direct alignment of one pair of templates.

Every minutia pair (i, j) gives one hypothesis: phi = theta_j - theta_i and
t = p_j - R(phi) p_i. Each hypothesis is counted, refined once by least
squares on its matches, and counted again. The hypotheses are ordered by
more matches, then the smaller residual RMS, then the lower i, then the lower
j. The best one is refined until its match set is stable, at most 3 passes.
Nothing is drawn at random.

A match set is kept as one row of `ja`: for each minutia i of the first set,
the index j it matches, or -1. The match rule is `rigid.match`, applied to
many transforms at once; a test checks the two against each other.

Three things make the numpy search fast without changing a result; a test
checks it against a frozen copy of the plain search,
`tests/reference_alignment.py`:
- the hypotheses run in chunks sorted by rotation, and a chunk computes
  distances only for the minutia pairs whose own rotation is within the
  direction tolerance of the rotations of the chunk; no other pair can pass;
- a hypothesis with fewer than two matches is not refined, so it is not
  counted again;
- the chunks are small, so that their arrays stay in the cache when many
  processes run at once.

The search has two backends. "rust" runs all of it in `implementation/alignment/kernel/src/lib.rs`
(`kernels.search`); "numpy" runs it here, and is the reference: the kernel
repeats its arithmetic in the same order. Tests check that both give the
same results, bit for bit. The environment variable GT_BACKEND selects one;
"rust" is the default, and a missing library stops the run.
"""
import os

import numpy as np

from implementation.alignment import kernels
from implementation.common import rigid

BACKEND = os.environ.get("GT_BACKEND", "rust")
CHUNK = 64
EPS = 1e-6       # deg: the margin of the direction prefilter over rounding
KEEP = 30        # hypotheses kept per genuine search for the distinct ones


def _segments(keys):
    """The start of each run of equal values in the sorted array `keys`."""
    vals, starts = np.unique(keys, return_index=True)
    sizes = np.diff(np.append(starts, len(keys)))
    return vals, starts, np.repeat(np.arange(len(vals)), sizes)


def _first_min(dm, starts, seg):
    """For each segment of the columns of `dm`: the minimum, and the first
    column position that holds it."""
    low = np.minimum.reduceat(dm, starts, axis=1)
    pos = np.where(dm == low[:, seg], np.arange(dm.shape[1])[None, :], dm.shape[1])
    return low, np.minimum.reduceat(pos, starts, axis=1)


def _count(phi, t, A, B, tol_p, tol_d):
    """The match sets of the hypotheses (phi, t), and the distance of each
    match. Equal to the dense rule of `rigid.match` for each hypothesis."""
    if BACKEND == "rust":
        return kernels.count(phi, rigid.rots(phi), t, A, B, tol_p, tol_d)
    if BACKEND != "numpy":
        raise ValueError("GT_BACKEND must be 'rust' or 'numpy', not %r" % BACKEND)
    n1 = len(A.p)
    H = len(phi)
    ja = np.full((H, n1), -1)
    best = np.zeros((H, n1))
    D = B.t[None, :] - A.t[:, None]
    c, w = (phi.max() + phi.min()) / 2.0, (phi.max() - phi.min()) / 2.0
    ci, cj = np.nonzero(np.abs(rigid.wrap(D - c)) <= w + tol_d + EPS)
    if not len(ci):
        return ja, best
    pa = np.einsum("hab,ib->hia", rigid.rots(phi), A.p) + t[:, None, :]
    d = np.hypot(pa[:, ci, 0] - B.p[None, cj, 0], pa[:, ci, 1] - B.p[None, cj, 1])
    ok = d <= tol_p
    ok &= np.abs(rigid.wrap(D[ci, cj][None, :] - phi[:, None])) <= tol_d
    dm = np.where(ok, d, np.inf)
    # rows: the candidates come sorted by i, then j
    rows, rstart, rseg = _segments(ci)
    rmin, rpos = _first_min(dm, rstart, rseg)
    jrow = cj[rpos]
    # columns: sorted by j, then i
    order = np.lexsort((ci, cj))
    cols, cstart, cseg = _segments(cj[order])
    _, cpos = _first_min(dm[:, order], cstart, cseg)
    icol = ci[order][cpos]
    mutual = np.take_along_axis(icol, np.searchsorted(cols, jrow), 1) == rows[None, :]
    keep = np.isfinite(rmin) & mutual
    ja[:, rows] = np.where(keep, jrow, -1)
    best[:, rows] = np.where(keep, rmin, 0.0)
    return ja, best


def _refine(ja, A, B, phi, t):
    """One least-squares refinement of each hypothesis on its matches. A
    hypothesis with fewer than two matches stays as it is."""
    ok = ja >= 0
    w = ok.astype(float)
    n = w.sum(1)
    q = B.p[np.where(ok, ja, 0)]
    nn = np.maximum(n, 1)[:, None]
    mp = (w[..., None] * A.p[None]).sum(1) / nn
    mq = (w[..., None] * q).sum(1) / nn
    a = A.p[None] - mp[:, None]
    b = q - mq[:, None]
    sin = (w * (a[..., 0] * b[..., 1] - a[..., 1] * b[..., 0])).sum(1)
    cos = (w * (a[..., 0] * b[..., 0] + a[..., 1] * b[..., 1])).sum(1)
    phi1 = np.degrees(np.arctan2(sin, cos))
    t1 = mq - np.einsum("hab,hb->ha", rigid.rots(phi1), mp)
    keep = n >= 2
    return np.where(keep, phi1, phi), np.where(keep[:, None], t1, t)


def _stats(ja, d):
    n = (ja >= 0).sum(1)
    rms = np.sqrt((d ** 2).sum(1) / np.maximum(n, 1))
    return n, np.where(n > 0, rms, np.inf)


def _chunks(phi):
    """Index arrays of `CHUNK` hypotheses each, in order of rotation."""
    order = np.argsort(phi, kind="stable")
    return [order[s:s + CHUNK] for s in range(0, len(order), CHUNK)]


def _pairs(ja_row):
    i = np.nonzero(ja_row >= 0)[0]
    return np.stack([i, ja_row[i]], 1)


def search(A, B, tol_p, tol_d, keep=0):
    """The direct alignment of `A` onto `B`.

    Returns the best transform `T`, its match count `n`, residual RMS `rms`
    and `matches`, and `n2`, the largest exclusive support of any other
    hypothesis against it (step 3). With `keep` above 0, also `candidates`:
    up to `keep` hypotheses with distinct match sets, the largest exclusive
    support first."""
    n1, n2 = len(A.p), len(B.p)
    out = {"T": None, "n": 0, "rms": None, "matches": [], "n2": 0,
           "hypotheses": n1 * n2}
    if keep:
        out["candidates"] = []
    if not n1 or not n2:
        return out
    if BACKEND == "rust":
        r = kernels.search(A, B, tol_p, tol_d, keep)
        out.update({"T": tuple(float(v) for v in r["best"][:3]), "n": r["n"],
                    "rms": float(r["best"][3]) if r["n"] else None,
                    "matches": _pairs(r["ja"]).tolist(), "n2": r["n2"]})
        if keep:
            out["candidates"] = [{"T": tuple(float(v) for v in f), "n": int(i[0]),
                                  "exclusive": int(i[1]), "matches": _pairs(ja).tolist()}
                                 for f, i, ja in r["candidates"]]
        return out
    ii, jj = (g.ravel() for g in np.meshgrid(np.arange(n1), np.arange(n2),
                                              indexing="ij"))
    phi0 = rigid.wrap(B.t[jj] - A.t[ii])
    t0 = B.p[jj] - np.einsum("hab,hb->ha", rigid.rots(phi0), A.p[ii])
    H = len(ii)
    jas = np.zeros((H, n1), np.int32)
    ds = np.zeros((H, n1))
    for idx in _chunks(phi0):
        jas[idx], ds[idx] = _count(phi0[idx], t0[idx], A, B, tol_p, tol_d)
    # a hypothesis with fewer than two matches is not refined: its
    # transform, match set and distances stay as counted
    phis, ts = phi0.copy(), t0.copy()
    redo = np.nonzero((jas >= 0).sum(1) >= 2)[0]
    for s in range(0, len(redo), 512):
        r = redo[s:s + 512]
        phis[r], ts[r] = _refine(jas[r], A, B, phi0[r], t0[r])
    for idx in _chunks(phis[redo]):
        r = redo[idx]
        jas[r], ds[r] = _count(phis[r], ts[r], A, B, tol_p, tol_d)
    ns, rmss = _stats(jas, ds)
    order = np.lexsort((jj, ii, rmss, -ns))
    b = order[0]
    phi, t, ja = phis[b:b + 1], ts[b:b + 1], jas[b:b + 1]
    _, d = _count(phi, t, A, B, tol_p, tol_d)
    for _ in range(3):
        phi2, t2 = _refine(ja, A, B, phi, t)
        ja2, d2 = _count(phi2, t2, A, B, tol_p, tol_d)
        stable = np.array_equal(ja2, ja)
        phi, t, ja, d = phi2, t2, ja2, d2
        if stable:
            break
    n, rms = _stats(ja, d)
    same = ((jas >= 0) & (jas == ja[0][None, :])).sum(1)
    excl = ns - same
    out.update({"T": (float(rigid.wrap(phi[0])), float(t[0, 0]), float(t[0, 1])),
                "n": int(n[0]), "rms": float(rms[0]) if n[0] else None,
                "matches": _pairs(ja[0]).tolist(), "n2": int(excl.max())})
    if keep:
        rank = np.empty(H, int)
        rank[order] = np.arange(H)
        seen, cands = set(), []
        for h in np.lexsort((rank, -excl)):
            key = jas[h].tobytes()
            if key in seen:
                continue
            seen.add(key)
            cands.append({"T": (float(rigid.wrap(phis[h])), float(ts[h, 0]),
                                float(ts[h, 1])),
                          "n": int(ns[h]), "exclusive": int(excl[h]),
                          "matches": _pairs(jas[h]).tolist()})
            if len(cands) == keep:
                break
        out["candidates"] = cands
    return out


def distinct(result, k, most=3):
    """The distinct hypotheses of a search for a chance level `k`: each has
    an exclusive support of at least `k` against the best transform and
    against every hypothesis chosen before it."""
    chosen = []
    for c in result.get("candidates", []):
        if c["exclusive"] < k:
            break
        if all(rigid.exclusive(c["matches"], o["matches"]) >= k for o in chosen):
            chosen.append(c)
            if len(chosen) == most:
                break
    return chosen


def k_min(counts, alpha):
    """The smallest c such that at most a fraction `alpha` of the counts
    reach c."""
    counts = np.asarray(counts, int)
    top = int(counts.max()) if len(counts) else 0
    for c in range(top + 2):
        if (counts >= c).sum() <= alpha * len(counts):
            return c
    return top + 1


def edge_class(n, n2, k):
    if n < k:
        return "weak"
    return "ambiguous" if n2 >= k else "reliable"
