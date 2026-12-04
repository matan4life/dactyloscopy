"""The descriptor of `docs/descriptor.md`, computed by the Rust kernel
`implementation/descriptor/kernel/src/lib.rs`. `make rust-descriptor` builds it into
`build/libdescriptor.so`; this module loads it with ctypes.

An impression is a `rigid.Minutiae`: positions in pixels and directions in
degrees, the full list that `templates.load_images` reads (`all`). Every
index in and out is an index into that list. A run that needs the descriptor
and does not find the library stops.
"""
import ctypes
import math
import os
from typing import NamedTuple

import numpy as np

from implementation.common import runfiles

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LIBRARY = os.path.join("build", "libdescriptor.so")
TOOLCHAIN = os.path.join("build", "descriptor-TOOLCHAIN")
SOURCES = runfiles.list_crate_sources("implementation/descriptor/kernel")

REGIONS = ("square", "disk")
ANGLES = ("from_x_axis", "around_centre", "from_minutia_direction")
MIN_REGION_MINUTIAE = 2        # step 8: a region with fewer gives no anchor pairs
NEIGHBOUR_SCORE_FACTOR = 0.5   # step 6: the mean of the two normalised differences
TWO_PI = 2.0 * math.pi
RADIANS_PER_DEGREE = math.pi / 180.0
# the counts that dsc_compare writes: region minutiae of a and of b, undefined
# angles of a and of b, anchor pairs
N_COMPARE_COUNTS = 5
N_CENTRE_COORDINATES = 4       # x and y of the centre of a, then of b

_ERRORS = {1: "an unknown region or angle",
           2: "a tolerance or a square side that is not positive",
           3: "an anchor outside its region"}

_lib = None
_pointer = ctypes.c_void_p
_size = ctypes.c_size_t
_int = ctypes.c_int
_float = ctypes.c_double


class Tolerances(NamedTuple):
    """The two tolerances of step 5, the angle one in radians."""
    distance_px: float
    angle_rad: float


class _Description(NamedTuple):
    """The arrays that dsc_describe fills, in the order of its arguments."""
    region_minutiae: np.ndarray
    distances: np.ndarray
    angles: np.ndarray
    centre: np.ndarray
    counts: np.ndarray          # region minutiae, undefined angles


class _Comparison(NamedTuple):
    """The arrays that dsc_compare fills, in the order of its arguments."""
    counts: np.ndarray          # N_COMPARE_COUNTS
    centres: np.ndarray         # N_CENTRE_COORDINATES
    anchor_a: np.ndarray
    anchor_b: np.ndarray
    matched_neighbours: np.ndarray
    score_sum: np.ndarray
    match_ratio: np.ndarray


class _StoredDescription(ctypes.Structure):
    """One description of `describe`, as dsc_compare_described reads it."""
    _fields_ = [("n_region", ctypes.c_size_t), ("index", ctypes.c_void_p),
                ("distances", ctypes.c_void_p), ("angles", ctypes.c_void_p),
                ("centre", ctypes.c_void_p), ("undefined_angles", ctypes.c_size_t)]


class _Matching(NamedTuple):
    """The arrays that dsc_match fills, in the order of its arguments."""
    count: np.ndarray
    neighbour_a: np.ndarray
    neighbour_b: np.ndarray
    neighbour_score: np.ndarray


def describe(minutiae, region, angle, square_side_px, centre=None):
    """Steps 1 to 4 for one impression: the region minutiae (full-list
    indices), the distance and angle matrices over them (NaN where an angle
    does not exist), the centre and `undefined_angles`."""
    library = _load_library()
    region_code, angle_code = _encode_region_and_angle(region, angle)
    positions, directions = _make_contiguous_arrays(minutiae)
    n_minutiae = len(directions)
    centre_array = _make_contiguous_centre(centre)
    outputs = _allocate_description(n_minutiae)
    region_minutiae, distances, angles, out_centre, counts = outputs
    _check(library.dsc_describe(n_minutiae, positions.ctypes.data, directions.ctypes.data,
                                region_code, angle_code, float(square_side_px),
                                _get_pointer(centre_array), region_minutiae.ctypes.data,
                                distances.ctypes.data, angles.ctypes.data, out_centre.ctypes.data,
                                counts.ctypes.data), "describe")
    return _read_description(outputs)


def compare(minutiae_a, minutiae_b, region, angle, square_side_px, distance_tolerance_px,
            angle_tolerance_deg, centre_a=None, centre_b=None):
    """Steps 1 to 9 for impressions `minutiae_a` and `minutiae_b`: every anchor pair with its
    `match_ratio`, `matched_neighbours` and `score_sum`, in the order of
    step 9. `anchor_pairs_defined` is False when a region holds fewer than 2
    minutiae; the anchor arrays are then empty."""
    library = _load_library()
    region_code, angle_code = _encode_region_and_angle(region, angle)
    positions_a, directions_a, positions_b, directions_b, centre_array_a, centre_array_b = (
        _make_pair_arrays(minutiae_a, minutiae_b, (centre_a, centre_b)))
    n_minutiae_a, n_minutiae_b = len(directions_a), len(directions_b)
    outputs = _allocate_comparison(max(n_minutiae_a * n_minutiae_b, 1))
    counts, centres, anchor_a, anchor_b, matched_neighbours, score_sum, match_ratio = outputs
    _check(library.dsc_compare(
        n_minutiae_a, positions_a.ctypes.data, directions_a.ctypes.data, n_minutiae_b,
        positions_b.ctypes.data, directions_b.ctypes.data, region_code, angle_code,
        float(square_side_px), float(distance_tolerance_px), float(angle_tolerance_deg),
        _get_pointer(centre_array_a), _get_pointer(centre_array_b), counts.ctypes.data,
        centres.ctypes.data, anchor_a.ctypes.data, anchor_b.ctypes.data,
        matched_neighbours.ctypes.data, score_sum.ctypes.data, match_ratio.ctypes.data), "compare")
    return _read_comparison(outputs)


def compare_described(descriptions, setting, tolerances):
    """Steps 5 to 9 for the descriptions (a, b) of `describe`: `compare`
    when the descriptions are stored. `setting` is (region, angle,
    square_side_px), the setting of the descriptions; `tolerances` is
    (distance_tolerance_px, angle_tolerance_deg)."""
    library = _load_library()
    region, angle, square_side_px = setting
    region_code, angle_code = _encode_region_and_angle(region, angle)
    arrays = [_make_description_arrays(description) for description in descriptions]
    stored = [_store_description(description_arrays) for description_arrays in arrays]
    outputs = _allocate_comparison(max(stored[0].n_region * stored[1].n_region, 1))
    _check(library.dsc_compare_described(
        ctypes.byref(stored[0]), ctypes.byref(stored[1]), region_code, angle_code,
        float(square_side_px), float(tolerances[0]), float(tolerances[1]),
        *(output.ctypes.data for output in outputs)), "compare_described")
    return _read_comparison(outputs)


def _make_description_arrays(description):
    """The contiguous region indices, distances, angles and centre of a
    description, and its number of undefined angles."""
    return (np.ascontiguousarray(description["region_minutiae"], np.int64),
            np.ascontiguousarray(description["distances"], np.float64).reshape(-1),
            np.ascontiguousarray(description["angles"], np.float64).reshape(-1),
            np.ascontiguousarray(description["centre"], np.float64).reshape(2),
            int(description["undefined_angles"]))


def _store_description(description_arrays):
    index, distances, angles, centre, undefined_angles = description_arrays
    return _StoredDescription(len(index), index.ctypes.data, distances.ctypes.data,
                              angles.ctypes.data, centre.ctypes.data, undefined_angles)


def match(minutiae_a, minutiae_b, anchor_a, anchor_b, region, angle, square_side_px,
          distance_tolerance_px, angle_tolerance_deg, centre_a=None, centre_b=None):
    """The matching of one anchor pair, given by full-list indices: the
    neighbour pairs (neighbour_a, neighbour_b, neighbour_score) in the order
    the matching takes them, as full-list indices."""
    library = _load_library()
    region_code, angle_code = _encode_region_and_angle(region, angle)
    positions_a, directions_a, positions_b, directions_b, centre_array_a, centre_array_b = (
        _make_pair_arrays(minutiae_a, minutiae_b, (centre_a, centre_b)))
    n_minutiae_a, n_minutiae_b = len(directions_a), len(directions_b)
    outputs = _allocate_matching(max(min(n_minutiae_a, n_minutiae_b), 1))
    count, neighbour_a, neighbour_b, neighbour_score = outputs
    _check(library.dsc_match(
        n_minutiae_a, positions_a.ctypes.data, directions_a.ctypes.data, n_minutiae_b,
        positions_b.ctypes.data, directions_b.ctypes.data, region_code, angle_code,
        float(square_side_px), float(distance_tolerance_px), float(angle_tolerance_deg),
        _get_pointer(centre_array_a), _get_pointer(centre_array_b), int(anchor_a), int(anchor_b),
        count.ctypes.data, neighbour_a.ctypes.data, neighbour_b.ctypes.data,
        neighbour_score.ctypes.data), "match")
    return _read_matching(outputs)


def collect_kernel_provenance():
    """What a run record keeps about the descriptor kernel."""
    _load_library()
    return runfiles.describe_kernel_build(LIBRARY, TOOLCHAIN, SOURCES)


def _load_library():
    """The kernel library, loaded once."""
    global _lib
    if _lib is None:
        _lib = _declare_functions(_open_library())
    return _lib


def _open_library():
    path = os.path.join(REPO_ROOT, LIBRARY)
    if not os.path.isfile(path):
        raise RuntimeError("%s is missing: run `make rust-descriptor` first" % LIBRARY)
    return ctypes.CDLL(path)


def _declare_functions(library):
    """The library with the argument and result types of its functions."""
    library.dsc_describe.argtypes = ([_size, _pointer, _pointer, _int, _int, _float, _pointer]
                                     + [_pointer] * 5)
    library.dsc_describe.restype = _int
    library.dsc_compare.argtypes = ([_size, _pointer, _pointer, _size, _pointer, _pointer,
                                     _int, _int] + [_float] * 3 + [_pointer] * 9)
    library.dsc_compare.restype = _int
    library.dsc_compare_described.argtypes = ([ctypes.POINTER(_StoredDescription)] * 2
                                              + [_int, _int] + [_float] * 3 + [_pointer] * 7)
    library.dsc_compare_described.restype = _int
    library.dsc_match.argtypes = (
        [_size, _pointer, _pointer, _size, _pointer, _pointer, _int, _int] + [_float] * 3
        + [_pointer] * 2 + [_size] * 2 + [_pointer] * 4)
    library.dsc_match.restype = _int
    return library


def _encode_region_and_angle(region, angle):
    if region not in REGIONS or angle not in ANGLES:
        raise ValueError("region %r or angle %r is not one of %s, %s"
                         % (region, angle, REGIONS, ANGLES))
    return REGIONS.index(region), ANGLES.index(angle)


def _make_pair_arrays(minutiae_a, minutiae_b, centres):
    """The contiguous positions and directions of a and of b, and the
    contiguous centres (a, b), each None when not given."""
    positions_a, directions_a = _make_contiguous_arrays(minutiae_a)
    positions_b, directions_b = _make_contiguous_arrays(minutiae_b)
    return (positions_a, directions_a, positions_b, directions_b,
            _make_contiguous_centre(centres[0]), _make_contiguous_centre(centres[1]))


def _make_contiguous_arrays(minutiae):
    positions = np.ascontiguousarray(minutiae.positions, np.float64).reshape(-1, 2)
    directions = np.ascontiguousarray(minutiae.directions, np.float64).reshape(-1)
    if len(positions) != len(directions):
        raise ValueError("%d positions and %d directions" % (len(positions), len(directions)))
    return positions, directions


def _make_contiguous_centre(centre):
    return None if centre is None else np.ascontiguousarray(centre, np.float64).reshape(2)


def _get_pointer(array):
    return None if array is None else array.ctypes.data


def _check(return_code, name):
    if return_code:
        raise ValueError("%s: %s" % (name, _ERRORS.get(return_code, "code %d" % return_code)))


def _allocate_description(n_minutiae):
    return _Description(np.empty(n_minutiae, np.int64),
                        np.empty(n_minutiae * n_minutiae, np.float64),
                        np.empty(n_minutiae * n_minutiae, np.float64),
                        np.empty(2, np.float64), np.empty(2, np.int64))


def _read_description(outputs):
    n_region_minutiae = int(outputs.counts[0])
    return {"region_minutiae": outputs.region_minutiae[:n_region_minutiae].copy(),
            "distances": _read_square_matrix(outputs.distances, n_region_minutiae),
            "angles": _read_square_matrix(outputs.angles, n_region_minutiae),
            "centre": outputs.centre.copy(),
            "undefined_angles": int(outputs.counts[1])}


def _read_square_matrix(values, n_rows):
    """The first n_rows x n_rows values, as a matrix of their own."""
    return values[:n_rows * n_rows].reshape(n_rows, n_rows).copy()


def _allocate_comparison(room):
    return _Comparison(np.empty(N_COMPARE_COUNTS, np.int64),
                       np.empty(N_CENTRE_COORDINATES, np.float64), np.empty(room, np.int64),
                       np.empty(room, np.int64), np.empty(room, np.int64),
                       np.empty(room, np.float64), np.empty(room, np.float64))


def _read_comparison(outputs):
    (n_region_minutiae_a, n_region_minutiae_b, n_undefined_angles_a, n_undefined_angles_b,
     n_anchor_pairs) = outputs.counts.tolist()
    return {"region_minutiae": (n_region_minutiae_a, n_region_minutiae_b),
            "undefined_angles": (n_undefined_angles_a, n_undefined_angles_b),
            "centre_a": outputs.centres[:2].copy(), "centre_b": outputs.centres[2:].copy(),
            "anchor_pairs_defined": bool(has_anchor_pairs(n_region_minutiae_a,
                                                          n_region_minutiae_b)),
            "anchor_a": outputs.anchor_a[:n_anchor_pairs].copy(),
            "anchor_b": outputs.anchor_b[:n_anchor_pairs].copy(),
            "matched_neighbours": outputs.matched_neighbours[:n_anchor_pairs].copy(),
            "score_sum": outputs.score_sum[:n_anchor_pairs].copy(),
            "match_ratio": outputs.match_ratio[:n_anchor_pairs].copy()}


def _allocate_matching(room):
    return _Matching(np.empty(1, np.int64), np.empty(room, np.int64), np.empty(room, np.int64),
                     np.empty(room, np.float64))


def _read_matching(outputs):
    return [(int(outputs.neighbour_a[index]), int(outputs.neighbour_b[index]),
             float(outputs.neighbour_score[index])) for index in range(int(outputs.count[0]))]


# ------------------------------------------------------------ steps 5, 6 and 8
# The arithmetic of the kernel that the numpy check and the analyses repeat
def compute_turned_difference(unturned_difference_rad):
    """Step 5: the difference of two angles in [0, 2 pi), turned:
    min(delta, 2 pi - delta)."""
    return np.minimum(unturned_difference_rad, TWO_PI - unturned_difference_rad)


def is_compatible(distance_difference_px, angle_difference_rad, tolerances):
    """Step 5: does each neighbour pair lie within both tolerances?"""
    return ((distance_difference_px <= tolerances.distance_px)
            & (angle_difference_rad <= tolerances.angle_rad))


def compute_neighbour_score(distance_difference_px, angle_difference_rad, tolerances):
    """Step 6: the mean of the two differences, each over its tolerance."""
    return NEIGHBOUR_SCORE_FACTOR * (distance_difference_px / tolerances.distance_px
                                     + angle_difference_rad / tolerances.angle_rad)


def has_anchor_pairs(n_region_minutiae_a, n_region_minutiae_b):
    """Step 8: two regions give anchor pairs when each holds at least
    MIN_REGION_MINUTIAE minutiae."""
    return (n_region_minutiae_a >= MIN_REGION_MINUTIAE
            and n_region_minutiae_b >= MIN_REGION_MINUTIAE)
