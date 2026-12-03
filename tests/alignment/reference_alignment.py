"""A frozen copy of the alignment search before the speed-up of 2026-11-30.

The tests compare the current search with it. Do not change it.
"""
import numpy as np

from implementation.common import rigid

CHUNK = 128


def _count(phi, t, A, B, tol_p, tol_d):
    """The match sets of the hypotheses (phi, t), and the distance of each
    match."""
    pa = np.einsum("hab,ib->hia", rigid.build_rotation_matrices(phi), A.positions) + t[:, None, :]
    d = np.hypot(pa[:, :, None, 0] - B.positions[None, None, :, 0],
                 pa[:, :, None, 1] - B.positions[None, None, :, 1])
    ok = d <= tol_p
    ok &= np.abs(rigid.wrap_angle(B.directions[None, None, :] - A.directions[None, :, None]
                                  - phi[:, None, None])) <= tol_d
    dm = np.where(ok, d, np.inf)
    ja = dm.argmin(2)
    best = np.take_along_axis(dm, ja[..., None], 2)[..., 0]
    ib = dm.argmin(1)
    mutual = np.take_along_axis(ib, ja, 1) == np.arange(len(A.positions))[None, :]
    keep = np.isfinite(best) & mutual
    return np.where(keep, ja, -1), np.where(keep, best, 0.0)


def _refine(ja, A, B, phi, t):
    """One least-squares refinement of each hypothesis on its matches. A
    hypothesis with fewer than two matches stays as it is."""
    ok = ja >= 0
    w = ok.astype(float)
    n = w.sum(1)
    q = B.positions[np.where(ok, ja, 0)]
    nn = np.maximum(n, 1)[:, None]
    mp = (w[..., None] * A.positions[None]).sum(1) / nn
    mq = (w[..., None] * q).sum(1) / nn
    a = A.positions[None] - mp[:, None]
    b = q - mq[:, None]
    sin = (w * (a[..., 0] * b[..., 1] - a[..., 1] * b[..., 0])).sum(1)
    cos = (w * (a[..., 0] * b[..., 0] + a[..., 1] * b[..., 1])).sum(1)
    phi1 = np.degrees(np.arctan2(sin, cos))
    t1 = mq - np.einsum("hab,hb->ha", rigid.build_rotation_matrices(phi1), mp)
    keep = n >= 2
    return np.where(keep, phi1, phi), np.where(keep[:, None], t1, t)


def _stats(ja, d):
    n = (ja >= 0).sum(1)
    rms = np.sqrt((d ** 2).sum(1) / np.maximum(n, 1))
    return n, np.where(n > 0, rms, np.inf)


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
    n1, n2 = len(A.positions), len(B.positions)
    out = {"T": None, "n": 0, "rms": None, "matches": [], "n2": 0,
           "hypotheses": n1 * n2}
    if keep:
        out["candidates"] = []
    if not n1 or not n2:
        return out
    ii, jj = (g.ravel() for g in np.meshgrid(np.arange(n1), np.arange(n2),
                                              indexing="ij"))
    phi0 = rigid.wrap_angle(B.directions[jj] - A.directions[ii])
    t0 = B.positions[jj] - np.einsum("hab,hb->ha", rigid.build_rotation_matrices(phi0),
                                     A.positions[ii])
    H = len(ii)
    phis, ts = np.zeros(H), np.zeros((H, 2))
    ns, rmss = np.zeros(H, int), np.zeros(H)
    jas = np.zeros((H, n1), np.int32)
    for s in range(0, H, CHUNK):
        sl = slice(s, s + CHUNK)
        ja, _ = _count(phi0[sl], t0[sl], A, B, tol_p, tol_d)
        phi1, t1 = _refine(ja, A, B, phi0[sl], t0[sl])
        ja1, d1 = _count(phi1, t1, A, B, tol_p, tol_d)
        phis[sl], ts[sl], jas[sl] = phi1, t1, ja1
        ns[sl], rmss[sl] = _stats(ja1, d1)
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
    out.update({"T": (float(rigid.wrap_angle(phi[0])), float(t[0, 0]), float(t[0, 1])),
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
            cands.append({"T": (float(rigid.wrap_angle(phis[h])), float(ts[h, 0]),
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
        if all(rigid.count_exclusive(c["matches"], o["matches"]) >= k for o in chosen):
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
