"""The E0 search restricted to a list of candidate minutia pairs: the
verification stage of E4 in `experiments/E2E3-DB1A.toml`.

Each candidate (i, j) gives the E0 hypothesis phi = theta_j - theta_i,
t = p_j - R(phi) p_i. It is counted, refined once and counted again, as in
`alignment.search`. The best one in the E0 order (more matches, then the
smaller RMS, then the lower i, then the lower j) is refined until its match
set is stable, at most 3 passes. With every pair of the two sets as the list,
the result is that of `alignment.search`.

`map_alignment_indices`, `select_candidates` and `build_candidate_lists` make
the lists from a ranking of anchor pairs, one list for each K.

Two backends: "rust" runs `implementation/alignment/kernel_prefilter/src/lib.rs`, built by
`make rust-prefilter` into `build/libprefilter.so`; "numpy" runs the numpy
code of `alignment.py` on the list and is the reference. Tests check that
both give the same results, bit for bit. A run that needs the kernel and
does not find the library stops.
"""
import ctypes
import os
from typing import NamedTuple

import numpy as np

from implementation.alignment import alignment, kernels
from implementation.common import runfiles
from implementation.extraction import templates

REPO_ROOT = kernels.REPO_ROOT
LIBRARY = os.path.join("build", "libprefilter.so")
TOOLCHAIN = os.path.join("build", "prefilter-TOOLCHAIN")
SOURCES = runfiles.list_crate_sources("implementation/alignment/kernel_prefilter")

_lib = None
_pointer = ctypes.c_void_p
BEST_LENGTH = 4             # the best transform (rotation, tx, ty), then its RMS
RMS_INDEX = 3


class E4Lists(NamedTuple):
    """The candidate lists of E4: the values of K, and the match_ratio
    threshold of the threshold list, or None."""
    list_lengths: list
    match_ratio_threshold: object


def search(problem, candidates, backend="rust"):
    """The search of minutiae a onto minutiae b of the alignment.Problem
    `problem` over the candidates (candidate_i[k], candidate_j[k]),
    `candidates`, indices into the two sets. Returns the best transform `T`,
    its match count `n`, residual RMS `rms` and `matches`, the position
    `candidate` of the candidate it came from, and the number of
    hypotheses."""
    candidate_i = np.ascontiguousarray(candidates[0], np.int64)
    candidate_j = np.ascontiguousarray(candidates[1], np.int64)
    n_hypotheses = len(candidate_i)
    if len(candidate_j) != n_hypotheses:
        raise ValueError("ci and cj differ in length")
    if (not n_hypotheses or not len(problem.minutiae_a.positions)
            or not len(problem.minutiae_b.positions)):
        return build_empty_result(n_hypotheses)
    if backend == "numpy":
        return search_with_numpy(problem, candidate_i, candidate_j)
    if backend != "rust":
        raise ValueError("backend must be 'rust' or 'numpy', not %r" % backend)
    return _search_in_kernel(problem, candidate_i, candidate_j)


def build_empty_result(n_hypotheses):
    """The result of a search without a transform."""
    return {"T": None, "n": 0, "rms": None, "matches": [], "candidate": None,
            "hypotheses": n_hypotheses}


def search_with_numpy(problem, candidate_i, candidate_j):
    """The numpy code of `alignment.search` on the list, for an
    `alignment.Problem`; its `find_match_sets` is the backend that
    GT_BACKEND selects."""
    hypothesis_i, hypothesis_j = (np.asarray(candidate_i, np.int64),
                                  np.asarray(candidate_j, np.int64))
    searched = alignment.search_hypotheses(problem, hypothesis_i, hypothesis_j)
    return dict(alignment.describe_best(searched.best), candidate=int(searched.order[0]),
                hypotheses=len(hypothesis_i))


def _search_in_kernel(problem, candidate_i, candidate_j):
    minutiae_a, minutiae_b, tolerance_px, tolerance_deg = problem
    library = _load()
    positions_a, directions_a = kernels.make_contiguous(minutiae_a)
    positions_b, directions_b = kernels.make_contiguous(minutiae_b)
    n_minutiae_a, n_minutiae_b = len(directions_a), len(directions_b)
    n_hypotheses = len(candidate_i)
    best = np.empty(BEST_LENGTH, np.float64)
    counts = np.empty(2, np.int64)
    matched_j = np.empty(n_minutiae_a, np.int64)
    return_code = library.pf_search(
        n_minutiae_a, n_minutiae_b, positions_a.ctypes.data, directions_a.ctypes.data,
        positions_b.ctypes.data, directions_b.ctypes.data, float(tolerance_px),
        float(tolerance_deg), n_hypotheses, candidate_i.ctypes.data, candidate_j.ctypes.data,
        best.ctypes.data, counts.ctypes.data, matched_j.ctypes.data)
    if return_code:
        raise RuntimeError("pf_search returned %d" % return_code)
    return dict(describe_kernel_best(best, counts, matched_j), hypotheses=n_hypotheses)


def _load():
    global _lib
    if _lib is None:
        path = os.path.join(REPO_ROOT, LIBRARY)
        if not os.path.isfile(path):
            raise RuntimeError("%s is missing: run `make rust-prefilter` first" % LIBRARY)
        library = ctypes.CDLL(path)
        library.pf_search.argtypes = ([ctypes.c_size_t] * 2 + [_pointer] * 4
                                      + [ctypes.c_double] * 2 + [ctypes.c_size_t] + [_pointer] * 5)
        library.pf_search.restype = ctypes.c_int
        _lib = library
    return _lib


def describe_kernel_best(best, counts, matched_j):
    """The transform `T`, `n`, `rms`, `matches` and `candidate` from the
    arrays that the kernel fills."""
    n_matches = int(counts[0])
    return {"T": (float(best[0]), float(best[1]), float(best[2])), "n": n_matches,
            "rms": float(best[RMS_INDEX]) if n_matches else None,
            "matches": alignment.build_matches(matched_j).tolist(),
            "candidate": int(counts[1])}


def list_every_minutia_pair(n_minutiae_a, n_minutiae_b):
    """The exhaustive list: every pair of the two sets, in the E0 order of h."""
    return alignment.list_every_minutia_pair(n_minutiae_a, n_minutiae_b)


def collect_kernel_provenance():
    """What a run record keeps about the kernel."""
    _load()
    return runfiles.describe_kernel_build(LIBRARY, TOOLCHAIN, SOURCES)


# ------------------------------------------------------------ the candidate lists
def map_alignment_indices(images, name, extractor):
    """For each minutia of the full list, its index in the alignment set,
    or -1."""
    kinds = images[name][extractor]["kind"]
    if extractor == "iso-extract":
        is_in_alignment_set = np.array([kind in templates.TYPED for kind in kinds], bool)
    else:
        is_in_alignment_set = np.ones(len(kinds), bool)
    out = np.full(len(kinds), -1, np.int64)
    out[is_in_alignment_set] = np.arange(int(is_in_alignment_set.sum()))
    if int(is_in_alignment_set.sum()) != len(images[name][extractor]["align"].directions):
        raise ValueError("%s %s: the alignment set is not the typed minutiae" % (name, extractor))
    return out


def build_candidate_lists(ranking, e4_lists, alignment_maps):
    """The candidate lists of one ranking, E4Lists `e4_lists`: one for each
    K and, when the filter has match_ratio, the threshold mode.
    `alignment_maps` are the maps of a and b of `map_alignment_indices`.
    [(label, candidate_i, candidate_j, skipped)]."""
    out = []
    for list_length in e4_lists.list_lengths:
        candidate_i, candidate_j, skipped = select_candidates(
            (ranking["anchor_a"], ranking["anchor_b"]), list_length, alignment_maps)
        out.append((make_k_label(list_length), candidate_i, candidate_j, skipped))
    if ranking["match_ratio"] is not None:
        is_above_threshold = (np.asarray(ranking["match_ratio"])
                              >= e4_lists.match_ratio_threshold)
        candidate_i, candidate_j, skipped = select_candidates(
            (np.asarray(ranking["anchor_a"])[is_above_threshold],
             np.asarray(ranking["anchor_b"])[is_above_threshold]), None, alignment_maps)
        out.append(("threshold", candidate_i, candidate_j, skipped))
    return out


def select_candidates(anchor_pairs, list_length, alignment_maps):
    """The first K = `list_length` anchor pairs, (anchor_a, anchor_b), as
    alignment indices of the maps (a, b): (candidate_i, candidate_j,
    skipped). A `list_length` of None takes every anchor pair."""
    anchors_a = np.asarray(anchor_pairs[0], np.int64)
    anchors_b = np.asarray(anchor_pairs[1], np.int64)
    if list_length is not None:
        anchors_a, anchors_b = anchors_a[:list_length], anchors_b[:list_length]
    candidate_i, candidate_j = alignment_maps[0][anchors_a], alignment_maps[1][anchors_b]
    is_aligned = (candidate_i >= 0) & (candidate_j >= 0)
    return candidate_i[is_aligned], candidate_j[is_aligned], int((~is_aligned).sum())


def make_k_label(list_length):
    return "all" if list_length is None else str(list_length)


def parse_k_values(e4):
    return [None if value == "all" else int(value) for value in e4["K"]]


def check_gate_tolerances(declaration, e0_record, key):
    """The E0 tolerances of the record, checked against the declaration."""
    declared = declaration["e4"][key]
    recorded = e0_record["result"]["tolerance"]
    out = {}
    for extractor in templates.EXTRACTORS:
        tolerance = (float(recorded[extractor]["position_px"]),
                     float(recorded[extractor]["direction_deg"]))
        if list(tolerance) != [float(value) for value in declared[extractor]]:
            raise ValueError("%s: the E0 tolerances %s are not those of [e4] %s"
                             % (extractor, tolerance, declared[extractor]))
        out[extractor] = tolerance
    return out
