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
import math
import os
from typing import NamedTuple

import numpy as np

from implementation.alignment import alignment, prefilter
from implementation.common import rigid, runfiles

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LIBRARY = os.path.join("build", "libreferences.so")
TOOLCHAIN = os.path.join("build", "references-TOOLCHAIN")
SOURCES = runfiles.list_crate_sources("implementation/references/kernel")
# Brief RECS-6, Step 0; the lowest value of each grid was added once by its
# decisions after Step 0, because the first choice lay on the lower edge
C_GRID = (0.125, 0.25, 0.5, 1.0, 2.0, 4.0)
M_GRID = (0.25, 0.5, 1.0, 2.0)

MIN_JIANG_YAU_MINUTIAE = 3    # a minutia and its two nearest neighbours
N_NEAREST_NEIGHBOURS = 2
# the columns of a Jiang-Yau feature vector: the distance, the radial angle
# and the relative direction of the first and the second nearest neighbour
FIRST_DISTANCE_COLUMN = 0
SECOND_DISTANCE_COLUMN = 1
FIRST_RADIAL_ANGLE_COLUMN = 2
SECOND_RADIAL_ANGLE_COLUMN = 3
FIRST_RELATIVE_DIRECTION_COLUMN = 4
SECOND_RELATIVE_DIRECTION_COLUMN = 5
N_FEATURES = 6
N_BIN_AXES = 3                # rotation, x, y
N_BEST_VALUES = 4             # the rotation, tx, ty and rms of the kept transform

_lib = None
_pointer = ctypes.c_void_p
_size = ctypes.c_size_t
_float = ctypes.c_double


class Reading(NamedTuple):
    """An order to read sequentially: its candidates (candidate_i,
    candidate_j), indices into the alignment sets, -1 for a candidate
    outside them, and the match count k_min that stops the reading."""
    candidate_i: np.ndarray
    candidate_j: np.ndarray
    k_min: int


class HoughSetting(NamedTuple):
    """The bin sizes of the votes, deg and px, and the number of peaks."""
    b_theta: float
    b_t: float
    n_peaks: int


def compute_weights(levels, extractor, angle_weight_factor):
    """(w_d, w_a): 1 / s_d and c / (sqrt(2) sigma_dir) of the extractor."""
    s_d = math.sqrt(2.0) * float(levels["sigma_pos_px"])
    return 1.0 / s_d, float(angle_weight_factor) / (math.sqrt(2.0)
                                                    * float(levels["sigma_dir_deg"][extractor]))


def collect_kernel_provenance():
    """What a run record keeps about the kernel."""
    load_library()
    return runfiles.describe_kernel_build(LIBRARY, TOOLCHAIN, SOURCES)


# ------------------------------------------------------------ Jiang-Yau
def rank_by_jiang_yau(minutiae_pair, weights, backend="rust"):
    """Every pair (k, l) of the full lists `minutiae_pair` (a, b), ranked by
    the Jiang-Yau dissimilarity with the `weights` (w_d, w_a): `anchor_a`,
    `anchor_b` and `delta` in rank order. Empty when a list has fewer than
    three minutiae."""
    check_backend(backend)
    minutiae_a, minutiae_b = minutiae_pair
    if (len(minutiae_a.positions) < MIN_JIANG_YAU_MINUTIAE
            or len(minutiae_b.positions) < MIN_JIANG_YAU_MINUTIAE):
        return _make_empty_ranking()
    if backend == "numpy":
        return rank_by_jiang_yau_numpy(minutiae_a, minutiae_b, tuple(weights))
    return _rank_by_jiang_yau_rust(minutiae_a, minutiae_b, tuple(weights))


def _make_empty_ranking():
    return {"anchor_a": np.zeros(0, np.int64), "anchor_b": np.zeros(0, np.int64),
            "delta": np.zeros(0)}


def compute_jiang_yau_features(minutiae, backend="rust"):
    """F_k = (d1, d2, theta1, theta2, phi1, phi2) of each minutia, (n, 6):
    the features of one impression. (0, 6) when the list has fewer than
    three minutiae."""
    check_backend(backend)
    if len(minutiae.directions) < MIN_JIANG_YAU_MINUTIAE:
        return np.zeros((0, N_FEATURES))
    if backend == "numpy":
        return compute_jiang_yau_features_numpy(minutiae)
    return _compute_jiang_yau_features_rust(minutiae)


def rank_jiang_yau_features(features_pair, weights, backend="rust"):
    """`rank_by_jiang_yau` from the features (a, b) of
    `compute_jiang_yau_features`: the comparison of a pair when the features
    are stored."""
    check_backend(backend)
    features_a, features_b = features_pair
    if not len(features_a) or not len(features_b):
        return _make_empty_ranking()
    if backend == "numpy":
        return rank_jiang_yau_features_numpy(features_a, features_b, tuple(weights))
    return _rank_jiang_yau_features_rust(features_pair, tuple(weights))


def _compute_jiang_yau_features_rust(minutiae):
    positions, directions = make_contiguous_arrays(minutiae)
    features = np.empty((len(directions), N_FEATURES))
    return_code = load_library().ref_jy_features(
        len(directions), positions.ctypes.data, directions.ctypes.data, features.ctypes.data)
    check_return_code(return_code, "ref_jy_features")
    return features


def _rank_jiang_yau_features_rust(features_pair, weights):
    features_a, features_b = (np.ascontiguousarray(features, np.float64)
                              for features in features_pair)
    n_pairs = len(features_a) * len(features_b)
    ranking = {"anchor_a": np.empty(n_pairs, np.int64), "anchor_b": np.empty(n_pairs, np.int64),
               "delta": np.empty(n_pairs)}
    return_code = load_library().ref_jy_rank_features(
        len(features_a), len(features_b), features_a.ctypes.data, features_b.ctypes.data,
        float(weights[0]), float(weights[1]),
        *(ranking[key].ctypes.data for key in ("anchor_a", "anchor_b", "delta")))
    check_return_code(return_code, "ref_jy_rank_features")
    return ranking


def _rank_by_jiang_yau_rust(minutiae_a, minutiae_b, weights):
    w_d, w_a = weights
    positions_a, directions_a = make_contiguous_arrays(minutiae_a)
    positions_b, directions_b = make_contiguous_arrays(minutiae_b)
    n_minutiae_a, n_minutiae_b = len(directions_a), len(directions_b)
    anchor_a, anchor_b, dissimilarity = np.empty(n_minutiae_a * n_minutiae_b, np.int64), np.empty(
        n_minutiae_a * n_minutiae_b, np.int64), np.empty(n_minutiae_a * n_minutiae_b)
    return_code = load_library().ref_jy_rank(
        n_minutiae_a, n_minutiae_b, positions_a.ctypes.data, directions_a.ctypes.data,
        positions_b.ctypes.data, directions_b.ctypes.data, float(w_d), float(w_a),
        anchor_a.ctypes.data, anchor_b.ctypes.data, dissimilarity.ctypes.data)
    check_return_code(return_code, "ref_jy_rank")
    return {"anchor_a": anchor_a, "anchor_b": anchor_b, "delta": dissimilarity}


def rank_by_jiang_yau_numpy(minutiae_a, minutiae_b, weights):
    """The numpy reference of `rank_by_jiang_yau`; `weights` is (w_d, w_a)."""
    return rank_jiang_yau_features_numpy(compute_jiang_yau_features_numpy(minutiae_a),
                                         compute_jiang_yau_features_numpy(minutiae_b), weights)


def rank_jiang_yau_features_numpy(features_a, features_b, weights):
    """The numpy reference of `rank_jiang_yau_features`."""
    w_d, w_a = weights
    features = (features_a[:, None, :], features_b[None, :, :])
    distance_term_px = _compute_distance_term(features)
    angle_term_deg = _compute_angle_term(features)
    dissimilarity = (w_d * distance_term_px + w_a * angle_term_deg).reshape(-1)
    order = np.argsort(dissimilarity, kind="stable")
    n_minutiae_b = len(features_b)
    return {"anchor_a": (order // n_minutiae_b).astype(np.int64),
            "anchor_b": (order % n_minutiae_b).astype(np.int64), "delta": dissimilarity[order]}


def _compute_distance_term(features):
    """|d_k1 - d_l1| + |d_k2 - d_l2|, px; `features` are (rows k, columns l)."""
    return (_compute_distance_difference(features, FIRST_DISTANCE_COLUMN)
            + _compute_distance_difference(features, SECOND_DISTANCE_COLUMN))


def _compute_distance_difference(features, column):
    row_features, column_features = features
    return np.abs(row_features[..., column] - column_features[..., column])


def _compute_angle_term(features):
    """(c(theta_k1, theta_l1) + c(phi_k1, phi_l1)) + (c(theta_k2, theta_l2)
    + c(phi_k2, phi_l2)), deg, in this order."""
    return ((_compute_angle_difference(features, FIRST_RADIAL_ANGLE_COLUMN)
             + _compute_angle_difference(features, FIRST_RELATIVE_DIRECTION_COLUMN))
            + (_compute_angle_difference(features, SECOND_RADIAL_ANGLE_COLUMN)
               + _compute_angle_difference(features, SECOND_RELATIVE_DIRECTION_COLUMN)))


def _compute_angle_difference(features, column):
    """c: the absolute wrapped difference of one angle column, deg."""
    row_features, column_features = features
    return np.abs(rigid.wrap_angle(row_features[..., column] - column_features[..., column]))


def compute_jiang_yau_features_numpy(minutiae):
    """The numpy reference of `compute_jiang_yau_features`."""
    positions, directions = make_contiguous_arrays(minutiae)
    n_minutiae = len(directions)
    difference_x_px = positions[None, :, 0] - positions[:, None, 0]
    difference_y_px = positions[None, :, 1] - positions[:, None, 1]
    distances_px = np.hypot(difference_x_px, difference_y_px)
    distances_px[np.arange(n_minutiae), np.arange(n_minutiae)] = np.inf
    nearest = np.argsort(distances_px, axis=1, kind="stable")[:, :N_NEAREST_NEIGHBOURS]
    all_minutiae = np.arange(n_minutiae)
    features = np.empty((n_minutiae, N_FEATURES))
    for neighbour_rank in range(N_NEAREST_NEIGHBOURS):
        neighbours = nearest[:, neighbour_rank]
        features[:, FIRST_DISTANCE_COLUMN + neighbour_rank] = (
            distances_px[all_minutiae, neighbours])
        features[:, FIRST_RADIAL_ANGLE_COLUMN + neighbour_rank] = rigid.wrap_angle(np.degrees(
            np.arctan2(difference_y_px[all_minutiae, neighbours],
                       difference_x_px[all_minutiae, neighbours])) - directions)
        features[:, FIRST_RELATIVE_DIRECTION_COLUMN + neighbour_rank] = rigid.wrap_angle(
            directions[neighbours] - directions)
    return features


# ------------------------------------------------------------ Hough
def find_hough_peaks(minutiae_pair, setting, backend="rust"):
    """The top `n_peaks` peaks, HoughSetting `setting`, of the votes of the
    alignment sets `minutiae_pair` (a, b): their hypotheses `phi`, `tx`,
    `ty`, their neighbourhood `votes` and their `bins` (rotation, x, y)."""
    check_backend(backend)
    minutiae_a, minutiae_b = minutiae_pair
    if not len(minutiae_a.positions) or not len(minutiae_b.positions):
        return _make_empty_peaks()
    if not (setting.b_theta > 0 and setting.b_t > 0):
        raise ValueError("a bin size is not positive")
    if backend == "numpy":
        return find_hough_peaks_numpy(minutiae_a, minutiae_b, setting)
    return _find_hough_peaks_rust(minutiae_a, minutiae_b, setting)


def _make_empty_peaks():
    return {"phi": np.zeros(0), "tx": np.zeros(0), "ty": np.zeros(0),
            "votes": np.zeros(0, np.int64), "bins": np.zeros((0, N_BIN_AXES), np.int64)}


def _find_hough_peaks_rust(minutiae_a, minutiae_b, setting):
    b_theta, b_t, n_peaks = setting
    positions_a, directions_a = make_contiguous_arrays(minutiae_a)
    positions_b, directions_b = make_contiguous_arrays(minutiae_b)
    rotations_deg, tx_px, ty_px = np.empty(n_peaks), np.empty(n_peaks), np.empty(n_peaks)
    votes, bins, n_peaks_out = (np.empty(n_peaks, np.int64),
                                np.empty((n_peaks, N_BIN_AXES), np.int64), np.zeros(1, np.int64))
    return_code = load_library().ref_hough(
        len(directions_a), len(directions_b), positions_a.ctypes.data, directions_a.ctypes.data,
        positions_b.ctypes.data, directions_b.ctypes.data, float(b_theta), float(b_t),
        int(n_peaks), rotations_deg.ctypes.data, tx_px.ctypes.data, ty_px.ctypes.data,
        votes.ctypes.data, bins.ctypes.data, n_peaks_out.ctypes.data)
    check_return_code(return_code, "ref_hough")
    n_peaks_found = int(n_peaks_out[0])
    return {"phi": rotations_deg[:n_peaks_found], "tx": tx_px[:n_peaks_found],
            "ty": ty_px[:n_peaks_found], "votes": votes[:n_peaks_found],
            "bins": bins[:n_peaks_found]}


def find_hough_peaks_numpy(minutiae_a, minutiae_b, setting):
    """The numpy reference of `find_hough_peaks`."""
    rotations_deg, translations_px = cast_votes(minutiae_a, minutiae_b)
    cells, n_rotation_bins = _bin_votes(rotations_deg, translations_px, setting)
    peaks = _choose_peaks(cells, n_rotation_bins, setting.n_peaks)
    if not peaks:
        return _make_empty_peaks()
    peak_rotations_deg, peak_tx_px, peak_ty_px = zip(*(
        _compute_peak_hypothesis((rotations_deg, translations_px),
                                 _list_neighbourhood_votes(cells, bin_key, n_rotation_bins))
        for _, bin_key in peaks))
    return {"phi": np.array(peak_rotations_deg, float), "tx": np.array(peak_tx_px, float),
            "ty": np.array(peak_ty_px, float),
            "votes": np.array([-negative_votes for negative_votes, _ in peaks], np.int64),
            "bins": np.array([bin_key for _, bin_key in peaks], np.int64).reshape(-1, N_BIN_AXES)}


def cast_votes(minutiae_a, minutiae_b):
    """The vote of every pair, in the order h = i n_b + j: the E4 hypothesis
    of the pair, as `prefilter.search_with_numpy` makes it."""
    n_minutiae_a, n_minutiae_b = len(minutiae_a.directions), len(minutiae_b.directions)
    i, j = (np.repeat(np.arange(n_minutiae_a), n_minutiae_b),
            np.tile(np.arange(n_minutiae_b), n_minutiae_a))
    rotations_deg = rigid.wrap_angle(minutiae_b.directions[j] - minutiae_a.directions[i])
    translations_px = minutiae_b.positions[j] - np.einsum(
        "hab,hb->ha", rigid.build_rotation_matrices(rotations_deg), minutiae_a.positions[i])
    return rotations_deg, translations_px


def _bin_votes(rotations_deg, translations_px, setting):
    """The votes of each bin (rotation, x, y), in vote order, and the number
    of rotation bins."""
    n_rotation_bins = int(math.ceil(360.0 / setting.b_theta))
    rotation_bins = np.mod(np.floor((rotations_deg + 180.0) / setting.b_theta).astype(np.int64),
                           n_rotation_bins)
    x_bins = np.floor(translations_px[:, 0] / setting.b_t).astype(np.int64)
    y_bins = np.floor(translations_px[:, 1] / setting.b_t).astype(np.int64)
    cells = {}
    for vote_index, bin_key in enumerate(
        zip(rotation_bins.tolist(), x_bins.tolist(), y_bins.tolist())):
        cells.setdefault(bin_key, []).append(vote_index)
    return cells, n_rotation_bins


def _choose_peaks(cells, n_rotation_bins, n_peaks):
    """The bins with the most votes in their neighbourhood, as (-votes,
    bin), in order; a tie takes the lower bin."""
    return sorted(
        ((-sum(len(cells.get(cell, ())) for cell in _list_neighbourhood(bin_key, n_rotation_bins)),
          bin_key) for bin_key in cells))[:n_peaks]


def _list_neighbourhood_votes(cells, bin_key, n_rotation_bins):
    return np.array(sorted(vote_index for cell in _list_neighbourhood(bin_key, n_rotation_bins)
                           for vote_index in cells.get(cell, ())), np.int64)


def _list_neighbourhood(bin_key, n_rotation_bins):
    rotation_bins = sorted(
        {(bin_key[0] - 1) % n_rotation_bins, bin_key[0], (bin_key[0] + 1) % n_rotation_bins})
    return [(rotation_bin, bin_key[1] + step_x, bin_key[2] + step_y)
            for rotation_bin in rotation_bins for step_x in (-1, 0, 1) for step_y in (-1, 0, 1)]


def _compute_peak_hypothesis(vote_transforms, vote_indices):
    """The circular mean of the rotations and the mean of the translations
    of the votes `vote_indices`; `vote_transforms` is (rotations_deg,
    translations_px) of every vote."""
    rotations_deg, translations_px = vote_transforms
    vote_rotations_rad = np.radians(rotations_deg[vote_indices])
    sine_sum, cosine_sum = (np.sin(vote_rotations_rad)[None].sum(1)[0],
                            np.cos(vote_rotations_rad)[None].sum(1)[0])
    return (np.degrees(np.arctan2(sine_sum, cosine_sum)),
            translations_px[vote_indices, 0][None].sum(1)[0] / len(vote_indices),
            translations_px[vote_indices, 1][None].sum(1)[0] / len(vote_indices))


# ------------------------------------------------------------ verification
def verify_hypotheses(search, hypotheses, backend="rust"):
    """The E4 verification of the `hypotheses` (phi, tx, ty), phi[k] the
    rotation of hypothesis k, of the alignment sets of the alignment.Problem
    `search`: the kept transform `T`, its match count `n`, `rms`,
    `matches`, the position `candidate` of its hypothesis, and the number of
    hypotheses."""
    check_backend(backend)
    rotations_deg = np.ascontiguousarray(hypotheses[0], np.float64)
    tx_px = np.ascontiguousarray(hypotheses[1], np.float64)
    ty_px = np.ascontiguousarray(hypotheses[2], np.float64)
    n_hypotheses = len(rotations_deg)
    if (not n_hypotheses or not len(search.minutiae_a.positions)
            or not len(search.minutiae_b.positions)):
        return prefilter.build_empty_result(n_hypotheses)
    if backend == "numpy":
        return verify_hypotheses_numpy(search, rotations_deg, np.stack([tx_px, ty_px], 1))
    return _verify_hypotheses_rust(search, rotations_deg, (tx_px, ty_px))


def _verify_hypotheses_rust(search, rotations_deg, translations_px):
    minutiae_a, minutiae_b, tolerance_px, tolerance_deg = search
    tx_px, ty_px = translations_px
    n_hypotheses = len(rotations_deg)
    positions_a, directions_a = make_contiguous_arrays(minutiae_a)
    positions_b, directions_b = make_contiguous_arrays(minutiae_b)
    n_minutiae_a = len(directions_a)
    best, counts, matched_j = (np.empty(N_BEST_VALUES), np.empty(2, np.int64),
                               np.empty(n_minutiae_a, np.int64))
    return_code = load_library().ref_hyp_search(
        n_minutiae_a, len(directions_b), positions_a.ctypes.data, directions_a.ctypes.data,
        positions_b.ctypes.data, directions_b.ctypes.data, float(tolerance_px),
        float(tolerance_deg), n_hypotheses, rotations_deg.ctypes.data, tx_px.ctypes.data,
        ty_px.ctypes.data, best.ctypes.data, counts.ctypes.data, matched_j.ctypes.data)
    check_return_code(return_code, "ref_hyp_search")
    return _read_verification((best, counts, matched_j), n_hypotheses)


def _read_verification(outputs, n_hypotheses):
    """The verification from the arrays that ref_hyp_search fills."""
    return dict(prefilter.describe_kernel_best(*outputs), hypotheses=n_hypotheses)


def verify_hypotheses_numpy(search, rotations_deg, translations_px):
    """The numpy search of `alignment` from given hypotheses, an
    `alignment.Problem` `search`: each is counted, refined once and counted
    again; the best one, a tie to the earlier one, is refined until stable."""
    n_hypotheses = len(rotations_deg)
    hypotheses, n_matches, rms_px = alignment.count_and_refine(
        search, alignment.make_hypotheses(alignment.Transforms(rotations_deg, translations_px),
                                          search))
    best = int(np.lexsort((np.arange(n_hypotheses), rms_px, -n_matches))[0])
    return dict(alignment.describe_best(alignment.refine_best(search, hypotheses, best)),
                candidate=best, hypotheses=n_hypotheses)


def search_sequentially(problem, reading, backend="rust"):
    """The candidates of the Reading `reading`, verified one by one on the
    alignment.Problem `problem` as a list of one (`prefilter.search`), until
    one reaches k_min matches: its verification and its `position` from 1,
    or `position` None when none does. A candidate outside the alignment
    sets keeps its place and is not verified."""
    check_backend(backend)
    if backend == "numpy":
        return search_sequentially_numpy(problem, reading)
    return _search_sequentially_rust(problem, reading)


def search_sequentially_numpy(problem, reading):
    """The numpy reference of `search_sequentially`."""
    for position, (i, j) in enumerate(zip(reading.candidate_i, reading.candidate_j), 1):
        if i < 0 or j < 0:
            continue
        verification = prefilter.search(problem, (np.array([i]), np.array([j])), backend="numpy")
        if verification["n"] >= reading.k_min:
            return dict(verification, position=position)
    return dict(prefilter.build_empty_result(0), position=None)


def _search_sequentially_rust(problem, reading):
    minutiae_a, minutiae_b, tolerance_px, tolerance_deg = problem
    (positions_a, directions_a), (positions_b, directions_b) = (
        make_contiguous_arrays(minutiae) for minutiae in (minutiae_a, minutiae_b))
    if not len(directions_a) or not len(directions_b):
        return dict(prefilter.build_empty_result(0), position=None)
    candidate_i, candidate_j = (np.ascontiguousarray(candidates, np.int64)
                                for candidates in (reading.candidate_i, reading.candidate_j))
    position, best = np.zeros(1, np.int64), np.empty(N_BEST_VALUES)
    counts, matched_j = np.empty(2, np.int64), np.empty(len(directions_a), np.int64)
    check_return_code(load_library().ref_sequential_search(
        len(directions_a), len(directions_b), positions_a.ctypes.data, directions_a.ctypes.data,
        positions_b.ctypes.data, directions_b.ctypes.data, float(tolerance_px),
        float(tolerance_deg), len(candidate_i), candidate_i.ctypes.data, candidate_j.ctypes.data,
        int(reading.k_min), position.ctypes.data, best.ctypes.data, counts.ctypes.data,
        matched_j.ctypes.data), "ref_sequential_search")
    if not position[0]:
        return dict(prefilter.build_empty_result(0), position=None)
    return dict(_read_verification((best, counts, matched_j), 1), position=int(position[0]))


# ------------------------------------------------------------ the kernel
def load_library():
    """The kernel library, loaded once."""
    global _lib
    if _lib is None:
        _lib = _declare_functions(_open_library())
    return _lib


def _open_library():
    path = os.path.join(REPO_ROOT, LIBRARY)
    if not os.path.isfile(path):
        raise RuntimeError("%s is missing: run `make rust-references` first" % LIBRARY)
    return ctypes.CDLL(path)


def _declare_functions(library):
    """The library with the argument and result types of its functions."""
    library.ref_jy_rank.argtypes = [_size] * 2 + [_pointer] * 4 + [_float] * 2 + [_pointer] * 3
    library.ref_jy_rank.restype = ctypes.c_int
    library.ref_jy_features.argtypes = [_size] + [_pointer] * 3
    library.ref_jy_features.restype = ctypes.c_int
    library.ref_jy_rank_features.argtypes = [_size] * 2 + [_pointer] * 2 + [_float] * 2 + [
        _pointer] * 3
    library.ref_jy_rank_features.restype = ctypes.c_int
    library.ref_hough.argtypes = ([_size] * 2 + [_pointer] * 4 + [_float] * 2 + [_size]
                                  + [_pointer] * 6)
    library.ref_hough.restype = ctypes.c_int
    library.ref_hyp_search.argtypes = ([_size] * 2 + [_pointer] * 4 + [_float] * 2 + [_size]
                                       + [_pointer] * 6)
    library.ref_hyp_search.restype = ctypes.c_int
    library.ref_sequential_search.argtypes = ([_size] * 2 + [_pointer] * 4 + [_float] * 2
                                              + [_size] + [_pointer] * 2 + [ctypes.c_int64]
                                              + [_pointer] * 4)
    library.ref_sequential_search.restype = ctypes.c_int
    return library


def check_return_code(return_code, name):
    if return_code:
        raise RuntimeError("%s returned %d" % (name, return_code))


def check_backend(backend):
    if backend not in ("rust", "numpy"):
        raise ValueError("backend must be 'rust' or 'numpy', not %r" % backend)


def make_contiguous_arrays(minutiae):
    return (np.ascontiguousarray(minutiae.positions, np.float64).reshape(-1, 2),
            np.ascontiguousarray(minutiae.directions, np.float64).reshape(-1))
