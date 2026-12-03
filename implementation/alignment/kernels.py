"""The compiled kernels of E0: `implementation/alignment/kernel/src/lib.rs`,
built by `make rust` into `build/libgt_kernels.so` and loaded here with
ctypes.

The kernels repeat numpy code of this repository bit for bit; the tests
compare them with it. A run that needs a kernel and does not find the
library stops: it never falls back to the numpy code without saying so.
"""
import ctypes
import os
from typing import NamedTuple

import numpy as np

from implementation.common import runfiles

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LIBRARY = os.path.join("build", "libgt_kernels.so")
TOOLCHAIN = os.path.join("build", "TOOLCHAIN")
SOURCES = runfiles.list_crate_sources("implementation/alignment/kernel")

_lib = None
_pointer = ctypes.c_void_p
BEST_LENGTH = 4        # the best transform (rotation, tx, ty), then its RMS
N_SEARCH_COUNTS = 3    # n, n2 and the number of candidates found
TRANSFORM_LENGTH = 3   # rotation, tx, ty


class SearchBuffers(NamedTuple):
    """The arrays that `gt_search` fills."""
    best: np.ndarray
    counts: np.ndarray
    best_matched_j: np.ndarray
    candidate_transforms: np.ndarray
    candidate_counts: np.ndarray
    candidate_matched_j: np.ndarray


def _load():
    global _lib
    if _lib is None:
        path = os.path.join(REPO_ROOT, LIBRARY)
        if not os.path.isfile(path):
            raise RuntimeError("%s is missing: run `make rust` first" % LIBRARY)
        library = ctypes.CDLL(path)
        library.gt_count.argtypes = ([ctypes.c_size_t] * 3 + [_pointer] * 7
                                     + [ctypes.c_double] * 2 + [_pointer] * 2)
        library.gt_count.restype = ctypes.c_int
        library.gt_search.argtypes = ([ctypes.c_size_t] * 2 + [_pointer] * 4
                                      + [ctypes.c_double] * 2 + [ctypes.c_size_t]
                                      + [_pointer] * 6)
        library.gt_search.restype = ctypes.c_int
        _lib = library
    return _lib


def find_match_sets(rotations_deg, rotation_matrices, translations_px, minutiae_a, minutiae_b,
                    tolerance_px, tolerance_deg):
    """The match sets of the hypotheses (rotation, translation), given their
    `rotation_matrices` (n_hypotheses, 2, 2): `matched_j` (n_hypotheses,
    n_minutiae_a), -1 for no match, and the distances."""
    library = _load()
    rotations_deg = np.ascontiguousarray(rotations_deg, np.float64)
    rotation_matrices = np.ascontiguousarray(rotation_matrices, np.float64)
    translations_px = np.ascontiguousarray(translations_px, np.float64)
    positions_a, directions_a = make_contiguous(minutiae_a)
    positions_b, directions_b = make_contiguous(minutiae_b)
    n_hypotheses, n_minutiae_a = len(rotations_deg), len(directions_a)
    _check_count_shapes((rotation_matrices, translations_px, positions_a), n_hypotheses,
                        n_minutiae_a)
    matched_j = np.empty((n_hypotheses, n_minutiae_a), np.int64)
    match_distance_px = np.empty((n_hypotheses, n_minutiae_a), np.float64)
    return_code = library.gt_count(
        n_hypotheses, n_minutiae_a, len(directions_b), rotations_deg.ctypes.data,
        rotation_matrices.ctypes.data, translations_px.ctypes.data, positions_a.ctypes.data,
        directions_a.ctypes.data, positions_b.ctypes.data, directions_b.ctypes.data,
        float(tolerance_px), float(tolerance_deg), matched_j.ctypes.data,
        match_distance_px.ctypes.data)
    if return_code:
        raise RuntimeError("gt_count returned %d" % return_code)
    return matched_j, match_distance_px


def _check_count_shapes(arrays, n_hypotheses, n_minutiae_a):
    """Refuse rotation matrices, translations and positions of a that do not
    fit the numbers of hypotheses and of minutiae of a."""
    rotation_matrices, translations_px, positions_a = arrays
    if (rotation_matrices.shape != (n_hypotheses, 2, 2)
        or translations_px.shape != (n_hypotheses, 2) or positions_a.shape != (n_minutiae_a, 2)):
        raise ValueError("shapes %s %s %s do not fit H %d, n1 %d"
                         % (rotation_matrices.shape, translations_px.shape, positions_a.shape,
                            n_hypotheses, n_minutiae_a))


def search(minutiae_a, minutiae_b, tolerance_px, tolerance_deg, n_candidates):
    """`alignment.search` of `minutiae_a` onto `minutiae_b`, both not empty, in the kernel.
    Returns the best transform and RMS (`best`), its match count `n`, the
    largest exclusive support `n2`, its match row `ja`, and up to `n_candidates`
    candidates as (transform, (match count, exclusive support), match row)."""
    library = _load()
    positions_a, directions_a = make_contiguous(minutiae_a)
    positions_b, directions_b = make_contiguous(minutiae_b)
    n_minutiae_a, n_minutiae_b = len(directions_a), len(directions_b)
    if not (_is_searchable(positions_a, directions_a)
            and _is_searchable(positions_b, directions_b)):
        raise ValueError("search needs two sets that are not empty")
    buffers = _allocate_search_buffers(n_minutiae_a, n_candidates)
    (best, counts, best_matched_j, candidate_transforms, candidate_counts,
     candidate_matched_j) = buffers
    return_code = library.gt_search(
        n_minutiae_a, n_minutiae_b, positions_a.ctypes.data, directions_a.ctypes.data,
        positions_b.ctypes.data, directions_b.ctypes.data, float(tolerance_px),
        float(tolerance_deg), n_candidates, best.ctypes.data, counts.ctypes.data,
        best_matched_j.ctypes.data, candidate_transforms.ctypes.data, candidate_counts.ctypes.data,
        candidate_matched_j.ctypes.data)
    if return_code:
        raise RuntimeError("gt_search returned %d" % return_code)
    return _read_search_buffers(buffers)


def _is_searchable(positions, directions):
    """True for a set that is not empty and has one position per direction."""
    return bool(len(directions)) and positions.shape == (len(directions), 2)


def _allocate_search_buffers(n_minutiae_a, n_candidates):
    room = max(n_candidates, 1)
    return SearchBuffers(np.empty(BEST_LENGTH, np.float64), np.empty(N_SEARCH_COUNTS, np.int64),
                         np.empty(n_minutiae_a, np.int64),
                         np.empty((room, TRANSFORM_LENGTH), np.float64),
                         np.empty((room, 2), np.int64), np.empty((room, n_minutiae_a), np.int64))


def _read_search_buffers(buffers):
    n_found = int(buffers.counts[2])
    return {"best": buffers.best, "n": int(buffers.counts[0]), "n2": int(buffers.counts[1]),
            "ja": buffers.best_matched_j,
            "candidates": [(buffers.candidate_transforms[index], buffers.candidate_counts[index],
                            buffers.candidate_matched_j[index]) for index in range(n_found)]}


def make_contiguous(minutiae):
    """The positions and the directions of `minutiae`, as contiguous float64 arrays."""
    return (np.ascontiguousarray(minutiae.positions, np.float64),
            np.ascontiguousarray(minutiae.directions, np.float64))


def collect_kernel_provenance():
    """What a run record keeps about the kernels."""
    _load()
    return runfiles.describe_kernel_build(LIBRARY, TOOLCHAIN, SOURCES)
