"""The descriptor of `docs/descriptor.md`, computed by the Rust kernel
`implementation/descriptor/kernel/src/lib.rs`. `make rust-descriptor` builds it into
`build/libdescriptor.so`; this module loads it with ctypes.

An impression is a `rigid.Minutiae`: positions in pixels and directions in
degrees, the full list that `ground_truth.load_images` reads (`all`). Every
index in and out is an index into that list. A run that needs the descriptor
and does not find the library stops.
"""
import ctypes
import hashlib
import os

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LIBRARY = os.path.join("build", "libdescriptor.so")
TOOLCHAIN = os.path.join("build", "descriptor-TOOLCHAIN")
SOURCES = (
    "implementation/descriptor/kernel/Cargo.toml",
    "implementation/descriptor/kernel/Cargo.lock",
    "implementation/descriptor/kernel/src/lib.rs",
)

REGIONS = ("square", "disk")
ANGLES = ("from_x_axis", "around_centre", "from_minutia_direction")

_ERRORS = {1: "an unknown region or angle",
           2: "a tolerance or a square side that is not positive",
           3: "an anchor outside its region"}

_lib = None
_ptr = ctypes.c_void_p
_size = ctypes.c_size_t
_int = ctypes.c_int
_float = ctypes.c_double


def _load():
    global _lib
    if _lib is None:
        path = os.path.join(REPO, LIBRARY)
        if not os.path.isfile(path):
            raise RuntimeError("%s is missing: run `make rust-descriptor` first" % LIBRARY)
        lib = ctypes.CDLL(path)
        lib.dsc_describe.argtypes = ([_size, _ptr, _ptr, _int, _int, _float, _ptr]
                                     + [_ptr] * 5)
        lib.dsc_describe.restype = _int
        lib.dsc_compare.argtypes = ([_size, _ptr, _ptr, _size, _ptr, _ptr, _int, _int]
                                    + [_float] * 3 + [_ptr] * 9)
        lib.dsc_compare.restype = _int
        lib.dsc_match.argtypes = ([_size, _ptr, _ptr, _size, _ptr, _ptr, _int, _int]
                                  + [_float] * 3 + [_ptr] * 2 + [_size] * 2 + [_ptr] * 4)
        lib.dsc_match.restype = _int
        _lib = lib
    return _lib


def _codes(region, angle):
    if region not in REGIONS or angle not in ANGLES:
        raise ValueError("region %r or angle %r is not one of %s, %s"
                         % (region, angle, REGIONS, ANGLES))
    return REGIONS.index(region), ANGLES.index(angle)


def _arrays(m):
    p = np.ascontiguousarray(m.p, np.float64).reshape(-1, 2)
    t = np.ascontiguousarray(m.t, np.float64).reshape(-1)
    if len(p) != len(t):
        raise ValueError("%d positions and %d directions" % (len(p), len(t)))
    return p, t


def _centre(c):
    return None if c is None else np.ascontiguousarray(c, np.float64).reshape(2)


def _data(x):
    return None if x is None else x.ctypes.data


def _check(rc, name):
    if rc:
        raise ValueError("%s: %s" % (name, _ERRORS.get(rc, "code %d" % rc)))


def describe(m, region, angle, square_side_px, centre=None):
    """Steps 1 to 4 for one impression: the region minutiae (full-list
    indices), the distance and angle matrices over them (NaN where an angle
    does not exist), the centre and `undefined_angles`."""
    lib = _load()
    r, a = _codes(region, angle)
    p, t = _arrays(m)
    n = len(t)
    c = _centre(centre)
    index = np.empty(n, np.int64)
    distances = np.empty(n * n, np.float64)
    angles = np.empty(n * n, np.float64)
    out_centre = np.empty(2, np.float64)
    counts = np.empty(2, np.int64)
    _check(lib.dsc_describe(n, p.ctypes.data, t.ctypes.data, r, a, float(square_side_px),
                            _data(c), index.ctypes.data, distances.ctypes.data,
                            angles.ctypes.data, out_centre.ctypes.data, counts.ctypes.data),
           "describe")
    k = int(counts[0])
    return {"region_minutiae": index[:k].copy(),
            "distances": distances[:k * k].reshape(k, k).copy(),
            "angles": angles[:k * k].reshape(k, k).copy(),
            "centre": out_centre.copy(),
            "undefined_angles": int(counts[1])}


def compare(a, b, region, angle, square_side_px, distance_tolerance_px,
            angle_tolerance_deg, centre_a=None, centre_b=None):
    """Steps 1 to 9 for impressions `a` and `b`: every anchor pair with its
    `match_ratio`, `matched_neighbours` and `score_sum`, in the order of
    step 9. `anchor_pairs_defined` is False when a region holds fewer than 2
    minutiae; the anchor arrays are then empty."""
    lib = _load()
    r, g = _codes(region, angle)
    pa, ta = _arrays(a)
    pb, tb = _arrays(b)
    na, nb = len(ta), len(tb)
    ca, cb = _centre(centre_a), _centre(centre_b)
    room = max(na * nb, 1)
    counts = np.empty(5, np.int64)
    centres = np.empty(4, np.float64)
    anchor_a = np.empty(room, np.int64)
    anchor_b = np.empty(room, np.int64)
    matched = np.empty(room, np.int64)
    score_sum = np.empty(room, np.float64)
    match_ratio = np.empty(room, np.float64)
    _check(lib.dsc_compare(na, pa.ctypes.data, ta.ctypes.data, nb, pb.ctypes.data,
                           tb.ctypes.data, r, g, float(square_side_px),
                           float(distance_tolerance_px), float(angle_tolerance_deg),
                           _data(ca), _data(cb), counts.ctypes.data, centres.ctypes.data,
                           anchor_a.ctypes.data, anchor_b.ctypes.data, matched.ctypes.data,
                           score_sum.ctypes.data, match_ratio.ctypes.data),
           "compare")
    k = int(counts[4])
    return {"region_minutiae": (int(counts[0]), int(counts[1])),
            "undefined_angles": (int(counts[2]), int(counts[3])),
            "centre_a": centres[:2].copy(), "centre_b": centres[2:].copy(),
            "anchor_pairs_defined": bool(counts[0] >= 2 and counts[1] >= 2),
            "anchor_a": anchor_a[:k].copy(), "anchor_b": anchor_b[:k].copy(),
            "matched_neighbours": matched[:k].copy(),
            "score_sum": score_sum[:k].copy(), "match_ratio": match_ratio[:k].copy()}


def match(a, b, anchor_a, anchor_b, region, angle, square_side_px,
          distance_tolerance_px, angle_tolerance_deg, centre_a=None, centre_b=None):
    """The matching of one anchor pair, given by full-list indices: the
    neighbour pairs (neighbour_a, neighbour_b, neighbour_score) in the order
    the matching takes them, as full-list indices."""
    lib = _load()
    r, g = _codes(region, angle)
    pa, ta = _arrays(a)
    pb, tb = _arrays(b)
    na, nb = len(ta), len(tb)
    ca, cb = _centre(centre_a), _centre(centre_b)
    room = max(min(na, nb), 1)
    count = np.empty(1, np.int64)
    neighbour_a = np.empty(room, np.int64)
    neighbour_b = np.empty(room, np.int64)
    score = np.empty(room, np.float64)
    _check(lib.dsc_match(na, pa.ctypes.data, ta.ctypes.data, nb, pb.ctypes.data,
                         tb.ctypes.data, r, g, float(square_side_px),
                         float(distance_tolerance_px), float(angle_tolerance_deg),
                         _data(ca), _data(cb), int(anchor_a), int(anchor_b),
                         count.ctypes.data, neighbour_a.ctypes.data,
                         neighbour_b.ctypes.data, score.ctypes.data),
           "match")
    k = int(count[0])
    return [(int(neighbour_a[q]), int(neighbour_b[q]), float(score[q])) for q in range(k)]


def _sha(path):
    with open(path, "rb") as fp:
        return hashlib.sha256(fp.read()).hexdigest()


def info():
    """What a run record keeps about the descriptor kernel."""
    _load()
    with open(os.path.join(REPO, TOOLCHAIN), encoding="utf-8") as fp:
        toolchain = fp.read().splitlines()
    return {"library": LIBRARY, "library_sha256": _sha(os.path.join(REPO, LIBRARY)),
            "toolchain": toolchain,
            "sources": {s: _sha(os.path.join(REPO, s)) for s in SOURCES}}
