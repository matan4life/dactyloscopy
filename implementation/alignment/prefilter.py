"""The E0 search restricted to a list of candidate minutia pairs: the
verification stage of E4 in `experiments/E2E3-DB1A.toml`.

Each candidate (i, j) gives the E0 hypothesis phi = theta_j - theta_i,
t = p_j - R(phi) p_i. It is counted, refined once and counted again, as in
`alignment.search`. The best one in the E0 order (more matches, then the
smaller RMS, then the lower i, then the lower j) is refined until its match
set is stable, at most 3 passes. With every pair of the two sets as the list,
the result is that of `alignment.search`.

`align_map`, `candidates` and `lists_of` make the lists from a ranking of
anchor pairs, one list for each K.

Two backends: "rust" runs `implementation/alignment/kernel_prefilter/src/lib.rs`, built by
`make rust-prefilter` into `build/libprefilter.so`; "numpy" runs the numpy
code of `alignment.py` on the list and is the reference. Tests check that
both give the same results, bit for bit. A run that needs the kernel and
does not find the library stops.
"""
import ctypes
import hashlib
import os

import numpy as np

from implementation.alignment import alignment
from implementation.common import rigid
from implementation.extraction import templates

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LIBRARY = os.path.join("build", "libprefilter.so")
TOOLCHAIN = os.path.join("build", "prefilter-TOOLCHAIN")
SOURCES = (
    "implementation/alignment/kernel_prefilter/Cargo.toml",
    "implementation/alignment/kernel_prefilter/Cargo.lock",
    "implementation/alignment/kernel_prefilter/src/lib.rs",
)

_lib = None
_ptr = ctypes.c_void_p


def _load():
    global _lib
    if _lib is None:
        path = os.path.join(REPO, LIBRARY)
        if not os.path.isfile(path):
            raise RuntimeError("%s is missing: run `make rust-prefilter` first" % LIBRARY)
        lib = ctypes.CDLL(path)
        lib.pf_search.argtypes = ([ctypes.c_size_t] * 2 + [_ptr] * 4 + [ctypes.c_double] * 2
                                  + [ctypes.c_size_t] + [_ptr] * 5)
        lib.pf_search.restype = ctypes.c_int
        _lib = lib
    return _lib


def _empty(n):
    return {"T": None, "n": 0, "rms": None, "matches": [], "candidate": None, "hypotheses": n}


def search(A, B, tol_p, tol_d, ci, cj, backend="rust"):
    """The search of `A` onto `B` over the candidates (ci[k], cj[k]),
    indices into the two sets. Returns the best transform `T`, its match
    count `n`, residual RMS `rms` and `matches`, the position `candidate` of
    the candidate it came from, and the number of hypotheses."""
    ci = np.ascontiguousarray(ci, np.int64)
    cj = np.ascontiguousarray(cj, np.int64)
    m = len(ci)
    if len(cj) != m:
        raise ValueError("ci and cj differ in length")
    if not m or not len(A.p) or not len(B.p):
        return _empty(m)
    if backend == "numpy":
        return reference(A, B, tol_p, tol_d, ci, cj)
    if backend != "rust":
        raise ValueError("backend must be 'rust' or 'numpy', not %r" % backend)
    lib = _load()
    ap = np.ascontiguousarray(A.p, np.float64)
    at = np.ascontiguousarray(A.t, np.float64)
    bp = np.ascontiguousarray(B.p, np.float64)
    bt = np.ascontiguousarray(B.t, np.float64)
    n1, n2 = len(at), len(bt)
    best = np.empty(4, np.float64)
    counts = np.empty(2, np.int64)
    ja = np.empty(n1, np.int64)
    rc = lib.pf_search(n1, n2, ap.ctypes.data, at.ctypes.data, bp.ctypes.data, bt.ctypes.data,
                       float(tol_p), float(tol_d), m, ci.ctypes.data, cj.ctypes.data,
                       best.ctypes.data, counts.ctypes.data, ja.ctypes.data)
    if rc:
        raise RuntimeError("pf_search returned %d" % rc)
    n = int(counts[0])
    return {"T": (float(best[0]), float(best[1]), float(best[2])), "n": n,
            "rms": float(best[3]) if n else None, "matches": alignment._pairs(ja).tolist(),
            "candidate": int(counts[1]), "hypotheses": m}


def reference(A, B, tol_p, tol_d, ci, cj):
    """The numpy code of `alignment.search` on the list; its `_count` is the
    backend that GT_BACKEND selects."""
    ii, jj = np.asarray(ci, np.int64), np.asarray(cj, np.int64)
    n1 = len(A.p)
    phi0 = rigid.wrap(B.t[jj] - A.t[ii])
    t0 = B.p[jj] - np.einsum("hab,hb->ha", rigid.rots(phi0), A.p[ii])
    H = len(ii)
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
    order = np.lexsort((jj, ii, rmss, -ns))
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


def every_pair(n1, n2):
    """The exhaustive list: every pair of the two sets, in the E0 order of h."""
    ii, jj = np.meshgrid(np.arange(n1), np.arange(n2), indexing="ij")
    return ii.ravel(), jj.ravel()


def _sha(path):
    with open(path, "rb") as fp:
        return hashlib.sha256(fp.read()).hexdigest()


def info():
    """What a run record keeps about the kernel."""
    _load()
    with open(os.path.join(REPO, TOOLCHAIN), encoding="utf-8") as fp:
        toolchain = fp.read().splitlines()
    return {"library": LIBRARY, "library_sha256": _sha(os.path.join(REPO, LIBRARY)),
            "toolchain": toolchain,
            "sources": {s: _sha(os.path.join(REPO, s)) for s in SOURCES}}


# ------------------------------------------------------------ the candidate lists
def align_map(images, name, e):
    """For each minutia of the full list, its index in the alignment set,
    or -1."""
    kinds = images[name][e]["kind"]
    if e == "iso-extract":
        keep = np.array([k in templates.TYPED for k in kinds], bool)
    else:
        keep = np.ones(len(kinds), bool)
    out = np.full(len(kinds), -1, np.int64)
    out[keep] = np.arange(int(keep.sum()))
    if int(keep.sum()) != len(images[name][e]["align"].t):
        raise ValueError("%s %s: the alignment set is not the typed minutiae" % (name, e))
    return out


def candidates(anchor_a, anchor_b, K, map_a, map_b):
    """The first K anchor pairs as alignment indices: (ci, cj, skipped).
    K None takes every anchor pair."""
    aa = np.asarray(anchor_a, np.int64)
    ab = np.asarray(anchor_b, np.int64)
    if K is not None:
        aa, ab = aa[:K], ab[:K]
    ci, cj = map_a[aa], map_b[ab]
    ok = (ci >= 0) & (cj >= 0)
    return ci[ok], cj[ok], int((~ok).sum())


def k_label(K):
    return "all" if K is None else str(K)


def k_values(e4):
    return [None if k == "all" else int(k) for k in e4["K"]]


def lists_of(rk, K_list, thr, map_a, map_b):
    """The candidate lists of one ranking: one for each K and, when the
    filter has match_ratio, the threshold mode. [(label, ci, cj, skipped)]."""
    out = []
    for K in K_list:
        ci, cj, skipped = candidates(rk["anchor_a"], rk["anchor_b"], K, map_a, map_b)
        out.append((k_label(K), ci, cj, skipped))
    if rk["match_ratio"] is not None:
        keep = np.asarray(rk["match_ratio"]) >= thr
        ci, cj, skipped = candidates(np.asarray(rk["anchor_a"])[keep],
                                     np.asarray(rk["anchor_b"])[keep], None, map_a, map_b)
        out.append(("threshold", ci, cj, skipped))
    return out


def gate_tolerances(decl, e0_record, key):
    """The E0 tolerances of the record, checked against the declaration."""
    want = decl["e4"][key]
    got = e0_record["result"]["tolerance"]
    out = {}
    for e in templates.EXTRACTORS:
        t = (float(got[e]["position_px"]), float(got[e]["direction_deg"]))
        if list(t) != [float(v) for v in want[e]]:
            raise ValueError("%s: the E0 tolerances %s are not those of [e4] %s"
                             % (e, t, want[e]))
        out[e] = t
    return out
