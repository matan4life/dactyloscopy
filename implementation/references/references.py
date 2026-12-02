"""The two reference methods of `docs/references.md`: Jiang-Yau local
structures and Hough registration, and the E4 verification of given
hypotheses.

Two backends: "rust" runs `implementation/references/kernel/src/lib.rs`, built by
`make rust-references` into `build/libreferences.so`; "numpy" is the
reference. `make reference-backends` checks that both give the same results,
bit for bit. A run that needs the kernel and does not find the library
stops.

An impression is a `rigid.Minutiae`, positions in pixels and directions in
degrees. Jiang-Yau takes the full lists; Hough and the verification take the
E0 alignment sets.
"""
import ctypes
import hashlib
import math
import os

import numpy as np

from implementation.alignment import alignment
from implementation.common import rigid

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LIBRARY = os.path.join("build", "libreferences.so")
TOOLCHAIN = os.path.join("build", "references-TOOLCHAIN")
SOURCES = (
    "implementation/references/kernel/Cargo.toml",
    "implementation/references/kernel/Cargo.lock",
    "implementation/references/kernel/src/lib.rs",
)
# Brief RECS-6, Step 0; the lowest value of each grid was added once by its
# decisions after Step 0, because the first choice lay on the lower edge
C_GRID = (0.125, 0.25, 0.5, 1.0, 2.0, 4.0)
M_GRID = (0.25, 0.5, 1.0, 2.0)

_lib = None
_ptr = ctypes.c_void_p
_size = ctypes.c_size_t
_float = ctypes.c_double


def _load():
    global _lib
    if _lib is None:
        path = os.path.join(REPO, LIBRARY)
        if not os.path.isfile(path):
            raise RuntimeError("%s is missing: run `make rust-references` first" % LIBRARY)
        lib = ctypes.CDLL(path)
        lib.ref_jy_rank.argtypes = [_size] * 2 + [_ptr] * 4 + [_float] * 2 + [_ptr] * 3
        lib.ref_jy_rank.restype = ctypes.c_int
        lib.ref_hough.argtypes = [_size] * 2 + [_ptr] * 4 + [_float] * 2 + [_size] + [_ptr] * 6
        lib.ref_hough.restype = ctypes.c_int
        lib.ref_hyp_search.argtypes = ([_size] * 2 + [_ptr] * 4 + [_float] * 2 + [_size]
                                       + [_ptr] * 6)
        lib.ref_hyp_search.restype = ctypes.c_int
        _lib = lib
    return _lib


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as fp:
        for block in iter(lambda: fp.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def info():
    """What a run record keeps about the kernel."""
    _load()
    with open(os.path.join(REPO, TOOLCHAIN), encoding="utf-8") as fp:
        toolchain = fp.read().splitlines()
    return {"library": LIBRARY, "library_sha256": _sha(os.path.join(REPO, LIBRARY)),
            "toolchain": toolchain,
            "sources": {s: _sha(os.path.join(REPO, s)) for s in SOURCES}}


def _arrays(m):
    return (np.ascontiguousarray(m.p, np.float64).reshape(-1, 2),
            np.ascontiguousarray(m.t, np.float64).reshape(-1))


def _backend(backend):
    if backend not in ("rust", "numpy"):
        raise ValueError("backend must be 'rust' or 'numpy', not %r" % backend)


def weights(levels, extractor, c):
    """(w_d, w_a): 1 / s_d and c / (sqrt(2) sigma_dir) of the extractor."""
    s_d = math.sqrt(2.0) * float(levels["sigma_pos_px"])
    return 1.0 / s_d, float(c) / (math.sqrt(2.0) * float(levels["sigma_dir_deg"][extractor]))


# ------------------------------------------------------------ Jiang-Yau
def _empty_order():
    return {"anchor_a": np.zeros(0, np.int64), "anchor_b": np.zeros(0, np.int64),
            "delta": np.zeros(0)}


def jy_rank(A, B, w_d, w_a, backend="rust"):
    """Every pair (k, l) of the full lists, ranked by the Jiang-Yau
    dissimilarity: `anchor_a`, `anchor_b` and `delta` in rank order. Empty
    when a list has fewer than three minutiae."""
    _backend(backend)
    if len(A.p) < 3 or len(B.p) < 3:
        return _empty_order()
    if backend == "numpy":
        return jy_rank_numpy(A, B, w_d, w_a)
    ap, at = _arrays(A)
    bp, bt = _arrays(B)
    n1, n2 = len(at), len(bt)
    oa, ob, dl = np.empty(n1 * n2, np.int64), np.empty(n1 * n2, np.int64), np.empty(n1 * n2)
    rc = _load().ref_jy_rank(n1, n2, ap.ctypes.data, at.ctypes.data, bp.ctypes.data,
                             bt.ctypes.data, float(w_d), float(w_a), oa.ctypes.data,
                             ob.ctypes.data, dl.ctypes.data)
    if rc:
        raise RuntimeError("ref_jy_rank returned %d" % rc)
    return {"anchor_a": oa, "anchor_b": ob, "delta": dl}


def jy_features(m):
    """F_k = (d1, d2, theta1, theta2, phi1, phi2) of each minutia, (n, 6)."""
    p, t = _arrays(m)
    n = len(t)
    dx = p[None, :, 0] - p[:, None, 0]
    dy = p[None, :, 1] - p[:, None, 1]
    D = np.hypot(dx, dy)
    D[np.arange(n), np.arange(n)] = np.inf
    nb = np.argsort(D, axis=1, kind="stable")[:, :2]
    k = np.arange(n)
    out = np.empty((n, 6))
    for q in range(2):
        i = nb[:, q]
        out[:, q] = D[k, i]
        out[:, 2 + q] = rigid.wrap(np.degrees(np.arctan2(dy[k, i], dx[k, i])) - t)
        out[:, 4 + q] = rigid.wrap(t[i] - t)
    return out


def _circ(x, y):
    return np.abs(rigid.wrap(x - y))


def jy_rank_numpy(A, B, w_d, w_a):
    fa, fb = jy_features(A), jy_features(B)
    x, y = fa[:, None, :], fb[None, :, :]
    dd = np.abs(x[..., 0] - y[..., 0]) + np.abs(x[..., 1] - y[..., 1])
    aa = ((_circ(x[..., 2], y[..., 2]) + _circ(x[..., 4], y[..., 4]))
          + (_circ(x[..., 3], y[..., 3]) + _circ(x[..., 5], y[..., 5])))
    dl = (w_d * dd + w_a * aa).reshape(-1)
    order = np.argsort(dl, kind="stable")
    n2 = len(B.t)
    return {"anchor_a": (order // n2).astype(np.int64), "anchor_b": (order % n2).astype(np.int64),
            "delta": dl[order]}


# ------------------------------------------------------------ Hough
def _no_peaks():
    return {"phi": np.zeros(0), "tx": np.zeros(0), "ty": np.zeros(0),
            "votes": np.zeros(0, np.int64), "bins": np.zeros((0, 3), np.int64)}


def hough(A, B, b_theta, b_t, kmax, backend="rust"):
    """The top `kmax` peaks of the votes of the alignment sets `A` and `B`:
    their hypotheses `phi`, `tx`, `ty`, their neighbourhood `votes` and their
    `bins` (rotation, x, y)."""
    _backend(backend)
    if not len(A.p) or not len(B.p):
        return _no_peaks()
    if not (b_theta > 0 and b_t > 0):
        raise ValueError("a bin size is not positive")
    if backend == "numpy":
        return hough_numpy(A, B, b_theta, b_t, kmax)
    ap, at = _arrays(A)
    bp, bt = _arrays(B)
    phi, tx, ty = np.empty(kmax), np.empty(kmax), np.empty(kmax)
    votes, bins, n_out = np.empty(kmax, np.int64), np.empty((kmax, 3), np.int64), np.zeros(1,
                                                                                           np.int64)
    rc = _load().ref_hough(len(at), len(bt), ap.ctypes.data, at.ctypes.data, bp.ctypes.data,
                           bt.ctypes.data, float(b_theta), float(b_t), int(kmax),
                           phi.ctypes.data, tx.ctypes.data, ty.ctypes.data, votes.ctypes.data,
                           bins.ctypes.data, n_out.ctypes.data)
    if rc:
        raise RuntimeError("ref_hough returned %d" % rc)
    m = int(n_out[0])
    return {"phi": phi[:m], "tx": tx[:m], "ty": ty[:m], "votes": votes[:m], "bins": bins[:m]}


def votes(A, B):
    """The vote of every pair, in the order h = i n_b + j: the E4 hypothesis
    of the pair, as `prefilter.reference` makes it."""
    n1, n2 = len(A.t), len(B.t)
    ii, jj = np.repeat(np.arange(n1), n2), np.tile(np.arange(n2), n1)
    phi0 = rigid.wrap(B.t[jj] - A.t[ii])
    t0 = B.p[jj] - np.einsum("hab,hb->ha", rigid.rots(phi0), A.p[ii])
    return phi0, t0


def _around(key, n_theta):
    ts = sorted({(key[0] - 1) % n_theta, key[0], (key[0] + 1) % n_theta})
    return [(a, key[1] + dx, key[2] + dy) for a in ts for dx in (-1, 0, 1) for dy in (-1, 0, 1)]


def hough_numpy(A, B, b_theta, b_t, kmax):
    phi0, t0 = votes(A, B)
    n_theta = int(math.ceil(360.0 / b_theta))
    kt = np.mod(np.floor((phi0 + 180.0) / b_theta).astype(np.int64), n_theta)
    kx = np.floor(t0[:, 0] / b_t).astype(np.int64)
    ky = np.floor(t0[:, 1] / b_t).astype(np.int64)
    cells = {}
    for h, key in enumerate(zip(kt.tolist(), kx.tolist(), ky.tolist())):
        cells.setdefault(key, []).append(h)
    peaks = sorted(((-sum(len(cells.get(c, ())) for c in _around(key, n_theta)), key)
                    for key in cells))[:kmax]
    out = _no_peaks()
    if not peaks:
        return out
    phis, txs, tys = [], [], []
    for _, key in peaks:
        hs = np.array(sorted(h for c in _around(key, n_theta) for h in cells.get(c, ())),
                      np.int64)
        r = np.radians(phi0[hs])
        s, c = np.sin(r)[None].sum(1)[0], np.cos(r)[None].sum(1)[0]
        phis.append(np.degrees(np.arctan2(s, c)))
        txs.append(t0[hs, 0][None].sum(1)[0] / len(hs))
        tys.append(t0[hs, 1][None].sum(1)[0] / len(hs))
    return {"phi": np.array(phis, float), "tx": np.array(txs, float),
            "ty": np.array(tys, float), "votes": np.array([-v for v, _ in peaks], np.int64),
            "bins": np.array([k for _, k in peaks], np.int64).reshape(-1, 3)}


# ------------------------------------------------------------ verification
def _empty(m):
    return {"T": None, "n": 0, "rms": None, "matches": [], "candidate": None, "hypotheses": m}


def hyp_search(A, B, tol_p, tol_d, phi, tx, ty, backend="rust"):
    """The E4 verification of the hypotheses (phi[k], tx[k], ty[k]) of the
    alignment sets: the kept transform `T`, its match count `n`, `rms`,
    `matches`, the position `candidate` of its hypothesis, and the number of
    hypotheses."""
    _backend(backend)
    phi = np.ascontiguousarray(phi, np.float64)
    tx = np.ascontiguousarray(tx, np.float64)
    ty = np.ascontiguousarray(ty, np.float64)
    m = len(phi)
    if not m or not len(A.p) or not len(B.p):
        return _empty(m)
    if backend == "numpy":
        return hyp_search_numpy(A, B, tol_p, tol_d, phi, np.stack([tx, ty], 1))
    ap, at = _arrays(A)
    bp, bt = _arrays(B)
    n1 = len(at)
    best, counts, ja = np.empty(4), np.empty(2, np.int64), np.empty(n1, np.int64)
    rc = _load().ref_hyp_search(n1, len(bt), ap.ctypes.data, at.ctypes.data, bp.ctypes.data,
                                bt.ctypes.data, float(tol_p), float(tol_d), m, phi.ctypes.data,
                                tx.ctypes.data, ty.ctypes.data, best.ctypes.data,
                                counts.ctypes.data, ja.ctypes.data)
    if rc:
        raise RuntimeError("ref_hyp_search returned %d" % rc)
    n = int(counts[0])
    return {"T": (float(best[0]), float(best[1]), float(best[2])), "n": n,
            "rms": float(best[3]) if n else None, "matches": alignment._pairs(ja).tolist(),
            "candidate": int(counts[1]), "hypotheses": m}


def hyp_search_numpy(A, B, tol_p, tol_d, phi0, t0):
    """`prefilter.reference` from given hypotheses; a tie takes the earlier
    one."""
    n1 = len(A.p)
    H = len(phi0)
    jas = np.zeros((H, n1), np.int32)
    ds = np.zeros((H, n1))
    for idx in alignment._chunks(phi0):
        jas[idx], ds[idx] = alignment._count(phi0[idx], t0[idx], A, B, tol_p, tol_d)
    phis, ts = phi0.copy(), t0.copy()
    redo = np.nonzero((jas >= 0).sum(1) >= 2)[0]
    for s in range(0, len(redo), 512):
        r = redo[s:s + 512]
        phis[r], ts[r] = alignment._refine(jas[r], A, B, phi0[r], t0[r])
    for idx in alignment._chunks(phis[redo]):
        r = redo[idx]
        jas[r], ds[r] = alignment._count(phis[r], ts[r], A, B, tol_p, tol_d)
    ns, rmss = alignment._stats(jas, ds)
    order = np.lexsort((np.arange(H), rmss, -ns))
    b = int(order[0])
    phi, t, ja = phis[b:b + 1], ts[b:b + 1], jas[b:b + 1]
    _, d = alignment._count(phi, t, A, B, tol_p, tol_d)
    for _ in range(3):
        phi2, t2 = alignment._refine(ja, A, B, phi, t)
        ja2, d2 = alignment._count(phi2, t2, A, B, tol_p, tol_d)
        stable = np.array_equal(ja2, ja)
        phi, t, ja, d = phi2, t2, ja2, d2
        if stable:
            break
    n, rms = alignment._stats(ja, d)
    return {"T": (float(rigid.wrap(phi[0])), float(t[0, 0]), float(t[0, 1])), "n": int(n[0]),
            "rms": float(rms[0]) if n[0] else None, "matches": alignment._pairs(ja[0]).tolist(),
            "candidate": b, "hypotheses": H}
