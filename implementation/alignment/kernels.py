"""The compiled kernels of E0: `implementation/alignment/kernel/src/lib.rs`,
built by `make rust` into `build/libgt_kernels.so` and loaded here with
ctypes.

The kernels repeat numpy code of this repository bit for bit; the tests
compare them with it. A run that needs a kernel and does not find the
library stops: it never falls back to the numpy code without saying so.
"""
import ctypes
import hashlib
import os

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LIBRARY = os.path.join("build", "libgt_kernels.so")
TOOLCHAIN = os.path.join("build", "TOOLCHAIN")
SOURCES = (
    "implementation/alignment/kernel/Cargo.toml",
    "implementation/alignment/kernel/Cargo.lock",
    "implementation/alignment/kernel/src/lib.rs",
)

_lib = None
_ptr = ctypes.c_void_p


def _load():
    global _lib
    if _lib is None:
        path = os.path.join(REPO, LIBRARY)
        if not os.path.isfile(path):
            raise RuntimeError("%s is missing: run `make rust` first" % LIBRARY)
        lib = ctypes.CDLL(path)
        lib.gt_count.argtypes = ([ctypes.c_size_t] * 3 + [_ptr] * 7
                                 + [ctypes.c_double] * 2 + [_ptr] * 2)
        lib.gt_count.restype = ctypes.c_int
        lib.gt_search.argtypes = ([ctypes.c_size_t] * 2 + [_ptr] * 4
                                  + [ctypes.c_double] * 2 + [ctypes.c_size_t]
                                  + [_ptr] * 6)
        lib.gt_search.restype = ctypes.c_int
        _lib = lib
    return _lib


def count(phi, rot, t, A, B, tol_p, tol_d):
    """The match sets of the hypotheses (phi, t), given their rotation
    matrices `rot` (H, 2, 2): `ja` (H, n1), -1 for no match, and the
    distances."""
    lib = _load()
    phi = np.ascontiguousarray(phi, np.float64)
    rot = np.ascontiguousarray(rot, np.float64)
    t = np.ascontiguousarray(t, np.float64)
    ap = np.ascontiguousarray(A.p, np.float64)
    at = np.ascontiguousarray(A.t, np.float64)
    bp = np.ascontiguousarray(B.p, np.float64)
    bt = np.ascontiguousarray(B.t, np.float64)
    H, n1 = len(phi), len(at)
    if rot.shape != (H, 2, 2) or t.shape != (H, 2) or ap.shape != (n1, 2):
        raise ValueError("shapes %s %s %s do not fit H %d, n1 %d"
                         % (rot.shape, t.shape, ap.shape, H, n1))
    ja = np.empty((H, n1), np.int64)
    best = np.empty((H, n1), np.float64)
    rc = lib.gt_count(H, n1, len(bt), phi.ctypes.data, rot.ctypes.data,
                      t.ctypes.data, ap.ctypes.data, at.ctypes.data,
                      bp.ctypes.data, bt.ctypes.data,
                      float(tol_p), float(tol_d), ja.ctypes.data, best.ctypes.data)
    if rc:
        raise RuntimeError("gt_count returned %d" % rc)
    return ja, best


def search(A, B, tol_p, tol_d, keep):
    """`alignment.search` of `A` onto `B`, both not empty, in the kernel.
    Returns the best transform and RMS (`best`), its match count `n`, the
    largest exclusive support `n2`, its match row `ja`, and up to `keep`
    candidates as (transform, (match count, exclusive support), match row)."""
    lib = _load()
    ap = np.ascontiguousarray(A.p, np.float64)
    at = np.ascontiguousarray(A.t, np.float64)
    bp = np.ascontiguousarray(B.p, np.float64)
    bt = np.ascontiguousarray(B.t, np.float64)
    n1, n2 = len(at), len(bt)
    if not n1 or not n2 or ap.shape != (n1, 2) or bp.shape != (n2, 2):
        raise ValueError("search needs two sets that are not empty")
    best = np.empty(4, np.float64)
    counts = np.empty(3, np.int64)
    best_ja = np.empty(n1, np.int64)
    room = max(keep, 1)
    cand_f = np.empty((room, 3), np.float64)
    cand_i = np.empty((room, 2), np.int64)
    cand_ja = np.empty((room, n1), np.int64)
    rc = lib.gt_search(n1, n2, ap.ctypes.data, at.ctypes.data, bp.ctypes.data,
                       bt.ctypes.data, float(tol_p), float(tol_d), keep,
                       best.ctypes.data, counts.ctypes.data, best_ja.ctypes.data,
                       cand_f.ctypes.data, cand_i.ctypes.data, cand_ja.ctypes.data)
    if rc:
        raise RuntimeError("gt_search returned %d" % rc)
    m = int(counts[2])
    return {"best": best, "n": int(counts[0]), "n2": int(counts[1]), "ja": best_ja,
            "candidates": [(cand_f[c], cand_i[c], cand_ja[c]) for c in range(m)]}


def _sha(path):
    with open(path, "rb") as fp:
        return hashlib.sha256(fp.read()).hexdigest()


def info():
    """What a run record keeps about the kernels."""
    _load()
    with open(os.path.join(REPO, TOOLCHAIN), encoding="utf-8") as fp:
        toolchain = fp.read().splitlines()
    return {"library": LIBRARY, "library_sha256": _sha(os.path.join(REPO, LIBRARY)),
            "toolchain": toolchain,
            "sources": {s: _sha(os.path.join(REPO, s)) for s in SOURCES}}
