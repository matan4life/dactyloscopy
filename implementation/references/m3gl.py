"""M3gl of `docs/references-ibm-m3gl.md`: the m-triplets of one impression,
the local matching of two impressions into the one-to-one list M of anchor
pairs, and the global step that chooses a reference pair of M.

Two backends: "rust" runs `implementation/references/kernel/src/m3gl.rs`,
built by `make rust-references` into `build/libreferences.so`; "numpy" is the
reference. `make reference-backends` checks that both give the same results,
bit for bit.

The query is impression a, the template impression b. A triplet holds its
three minutiae p_1, p_2, p_3 (clockwise from the lowest index), the sides
d_i opposite p_i, the sorted sides (d_max, d_mid, d_min), the directions,
the six angles alpha (two at each p_i: to p_(i+1), to p_(i+2)) and the
three angles beta (beta_i from p_(i+1) onto p_i).
"""
import ctypes
import itertools
import math
from typing import NamedTuple

import numpy as np

from implementation.references import mcc, references


class M3glParameters(NamedTuple):
    """The parameters of [M3gl] Section 6, with their symbols: c, t_l, t_a,
    t_g, and the limit pi/4 of s_theta (eq. (7))."""
    n_nearest: int
    local_distance_px: float
    angle_rad: float
    global_distance_px: float
    direction_limit_rad: float


# [M3gl] Section 6: t_l = 12, t_g = 12, t_a = pi/6, c = 4; eq. (7): pi/4
PAPER = M3glParameters(n_nearest=4, local_distance_px=12.0, angle_rad=math.pi / 6.0,
                       global_distance_px=12.0, direction_limit_rad=math.pi / 4.0)
TWO_PI = 2.0 * math.pi
TRIPLET_KEYS = ("minutiae", "sides", "sorted_sides", "directions", "alpha", "beta")
TRIPLET_WIDTHS = {"minutiae": 3, "sides": 3, "sorted_sides": 3, "directions": 3, "alpha": 6,
                  "beta": 3}
N_SHIFTS = 3
_atan = np.arctan                 # numpy's arctan is the atan of the C library
_library = None
_pointer = ctypes.c_void_p
_size = ctypes.c_size_t


class _StoredTriplets(ctypes.Structure):
    """The triplets of one impression, as the kernel reads them."""
    _fields_ = [("n_triplets", ctypes.c_size_t)] + [(key, ctypes.c_void_p)
                                                     for key in TRIPLET_KEYS]


# ------------------------------------------------------------ the two backends
def compute_triplets(minutiae, parameters=PAPER, backend="rust"):
    """The m-triplets of one impression, sorted by d_max, then by the sorted
    index triple: {key: array (T, width)} for each of TRIPLET_KEYS."""
    references.check_backend(backend)
    if backend == "numpy":
        return compute_triplets_numpy(minutiae, parameters)
    return _compute_triplets_rust(minutiae, parameters)


def match_triplets(triplets_pair, parameters=PAPER, backend="rust"):
    """The local matching of the triplets (a, b): the list M, `anchor_a`,
    `anchor_b`, in its order of entry, and `similarity`, the s_inv of the
    triplet pair that brought each anchor pair."""
    references.check_backend(backend)
    if backend == "numpy":
        return match_triplets_numpy(triplets_pair, parameters)
    return _match_triplets_rust(triplets_pair, parameters)


def match_locally(minutiae_pair, parameters=PAPER, backend="rust"):
    """`match_triplets` from the full lists (a, b), the whole filter."""
    references.check_backend(backend)
    if backend == "numpy":
        return match_triplets([compute_triplets_numpy(minutiae, parameters)
                               for minutiae in minutiae_pair], parameters, "numpy")
    return _match_locally_rust(minutiae_pair, parameters)


def choose_reference(matched, parameters=PAPER, backend="rust"):
    """The global step of [M3gl] Section 5.2. `matched` is (the full lists
    (a, b), the list M of `match_locally`). `counts`: abs(E) of each
    reference pair of M; `best`: the position in M of the first largest
    one, or -1 when M is empty."""
    references.check_backend(backend)
    minutiae_pair, matches = matched
    if not len(matches["anchor_a"]):
        return {"counts": np.zeros(0, np.int64), "best": -1}
    if backend == "numpy":
        return choose_reference_numpy(minutiae_pair, matches, parameters)
    return _choose_reference_rust(minutiae_pair, matches, parameters)


# ------------------------------------------------------------ helpers, Section 2
def measure_distance(first, second):
    """ed of eq. (1) between the points `first` and `second`, (x, y) of
    floats or of arrays."""
    difference_x, difference_y = first[0] - second[0], first[1] - second[1]
    return np.sqrt(difference_x * difference_x + difference_y * difference_y)


def compute_ad_pi(first_rad, second_rad):
    """ad_pi of eq. (2)."""
    difference = np.abs(first_rad - second_rad)
    return np.minimum(difference, TWO_PI - difference)


def compute_ad_2pi(first_rad, second_rad):
    """ad_2pi of eq. (3): second - first, plus 2 pi unless second > first."""
    difference = second_rad - first_rad
    return np.where(second_rad > first_rad, difference, difference + TWO_PI)


def compute_ang(first, second):
    """ang of eq. (4), with dx = x_first - x_second and dy = y_first -
    y_second. The two points must differ."""
    difference_x = np.asarray(first[0] - second[0], np.float64)
    difference_y = np.asarray(first[1] - second[1], np.float64)
    with np.errstate(divide="ignore", invalid="ignore"):
        arc = _atan(difference_y / difference_x)
    return np.where(difference_x > 0.0,
                    np.where(difference_y >= 0.0, arc, arc + TWO_PI),
                    np.where(difference_x < 0.0, arc + math.pi,
                             np.where(difference_y > 0.0, math.pi / 2.0, 3.0 * math.pi / 2.0)))


# ------------------------------------------------------------ triplets, numpy
def compute_triplets_numpy(minutiae, parameters):
    """The numpy reference of `compute_triplets`."""
    positions = np.asarray(minutiae.positions, np.float64).reshape(-1, 2)
    directions_rad = mcc.convert_directions(minutiae.directions)
    triples = sorted({tuple(sorted(triple)) for triple in _list_triples(positions, parameters)
                      if not _has_same_place(positions, triple)})
    arranged = np.array([_arrange(positions, triple) for triple in triples],
                        np.int64).reshape(-1, 3)
    triplets = _describe_triplets(positions, directions_rad, arranged)
    order = np.lexsort((*np.sort(arranged, 1).T[::-1], triplets["sorted_sides"][:, 0]))
    return {key: value[order] for key, value in triplets.items()}


def _list_triples(positions, parameters):
    """Each minutia with every two of its c nearest minutiae."""
    for minutia in range(len(positions)):
        nearest = find_nearest(positions, minutia, parameters.n_nearest)
        for first, second in itertools.combinations(nearest, 2):
            yield minutia, first, second


def find_nearest(positions, minutia, n_nearest):
    """The `n_nearest` minutiae nearest to `minutia` by ed; a tie takes the
    lower index."""
    distances_px = measure_distance((positions[minutia, 0], positions[minutia, 1]),
                                    (positions[:, 0], positions[:, 1]))
    others = np.array([index for index in np.argsort(distances_px, kind="stable")
                       if index != minutia], np.int64)
    return [int(index) for index in others[:n_nearest]]


def _has_same_place(positions, triple):
    return any((positions[first] == positions[second]).all()
               for first, second in itertools.combinations(triple, 2))


def _arrange(positions, triple):
    """(p_1, p_2, p_3): p_1 of the lowest index, then clockwise in an image
    whose y axis points down; on one line, the index order."""
    first, second, third = triple
    (x_1, y_1), (x_2, y_2), (x_3, y_3) = positions[first], positions[second], positions[third]
    cross = (x_2 - x_1) * (y_3 - y_1) - (y_2 - y_1) * (x_3 - x_1)
    return (first, third, second) if cross < 0.0 else (first, second, third)


def _describe_triplets(positions, directions_rad, arranged):
    """The sides, the sorted sides, the directions and the angles of each
    arranged triplet."""
    points = [(positions[arranged[:, place], 0], positions[arranged[:, place], 1])
              for place in range(3)]
    sides = np.stack([measure_distance(points[(place + 1) % 3], points[(place + 2) % 3])
                      for place in range(3)], 1)
    directions = directions_rad[arranged]
    alpha = np.stack([compute_ad_2pi(compute_ang(points[place], points[(place + step) % 3]),
                                     directions[:, place])
                      for place in range(3) for step in (1, 2)], 1)
    beta = np.stack([compute_ad_2pi(directions[:, place], directions[:, (place + 1) % 3])
                     for place in range(3)], 1)
    return {"minutiae": arranged, "sides": sides, "sorted_sides": -np.sort(-sides, 1),
            "directions": directions, "alpha": alpha, "beta": beta}


# ------------------------------------------------------------ similarity, numpy
def compute_similarities_numpy(triplets_pair, parameters):
    """s_inv(t, r) of eq. (11) for every query triplet r of a and template
    triplet t of b, shape (R, T), and the shift that gives it."""
    triplets_a, triplets_b = triplets_pair
    similarity = np.zeros((len(triplets_a["minutiae"]), len(triplets_b["minutiae"])))
    best_shift = np.zeros(similarity.shape, np.int64)
    for shift in range(N_SHIFTS):
        part = _compute_part_similarity(triplets_pair, shift, parameters)
        is_better = part > similarity
        similarity = np.where(is_better, part, similarity)
        best_shift = np.where(is_better, shift, best_shift)
    is_far = (np.abs(triplets_a["sorted_sides"][:, None, :]
                     - triplets_b["sorted_sides"][None, :, :])
              > parameters.local_distance_px).any(-1)
    return np.where(is_far, 0.0, similarity), np.where(is_far, 0, best_shift)


def _compute_part_similarity(triplets_pair, shift, parameters):
    """s_part(t, shift^shift(r)) of eq. (6), shape (R, T)."""
    triplets_a, triplets_b = triplets_pair
    places = [(place + shift) % 3 for place in range(3)]
    alpha_places = [2 * places[place] + step for place in range(3) for step in (0, 1)]
    direction_gap = compute_ad_pi(triplets_b["directions"][None, :, :],
                                  triplets_a["directions"][:, None, places]).max(-1)
    side_gap = np.abs(triplets_b["sides"][None, :, :] - triplets_a["sides"][:, None, places]).max(-1)
    alpha_gap = compute_ad_pi(triplets_b["alpha"][None, :, :],
                              triplets_a["alpha"][:, None, alpha_places]).max(-1)
    beta_gap = compute_ad_pi(triplets_b["beta"][None, :, :],
                             triplets_a["beta"][:, None, places]).max(-1)
    side_similarity = _compute_component_similarity(side_gap, parameters.local_distance_px)
    alpha_similarity = _compute_component_similarity(alpha_gap, parameters.angle_rad)
    beta_similarity = _compute_component_similarity(beta_gap, parameters.angle_rad)
    is_zero = ((direction_gap > parameters.direction_limit_rad) | (side_similarity == 0.0)
               | (alpha_similarity == 0.0) | (beta_similarity == 0.0))
    return np.where(is_zero, 0.0, 1.0 - ((1.0 - side_similarity) * (1.0 - alpha_similarity))
                    * (1.0 - beta_similarity))


def _compute_component_similarity(gap, threshold):
    """1 - gap / threshold, or 0 when the gap exceeds the threshold: s_d,
    s_alpha and s_beta of eqs. (8)-(10)."""
    return np.where(gap > threshold, 0.0, 1.0 - gap / threshold)


# ------------------------------------------------------------ local matching, numpy
def match_triplets_numpy(triplets_pair, parameters):
    """The numpy reference of `match_triplets`."""
    similarity, best_shift = compute_similarities_numpy(triplets_pair, parameters)
    query, template = np.nonzero(similarity > 0.0)
    order = np.lexsort((template, query, -similarity[query, template]))
    entries = _enter_matches(triplets_pair, (query[order], template[order]), best_shift)
    return {"anchor_a": np.array([entry[0] for entry in entries], np.int64),
            "anchor_b": np.array([entry[1] for entry in entries], np.int64),
            "similarity": np.array([similarity[entry[2]] for entry in entries], np.float64)}


def _enter_matches(triplets_pair, sorted_pairs, best_shift):
    """M: (q, p, (r, t)) in the order of entry; a correspondence enters when
    neither of its minutiae is in M."""
    triplets_a, triplets_b = triplets_pair
    used, entries = (set(), set()), []
    for query, template in zip(*sorted_pairs):
        shift = int(best_shift[query, template])
        for place in range(3):
            _enter_match(entries, used, (int(triplets_a["minutiae"][query, place]),
                                         int(triplets_b["minutiae"][template, (place - shift) % 3]),
                                         (query, template)))
    return entries


def _enter_match(entries, used, entry):
    """(minutia_a, minutia_b, (r, t)) enters M when neither minutia is in M."""
    used_a, used_b = used
    if entry[0] in used_a or entry[1] in used_b:
        return
    used_a.add(entry[0])
    used_b.add(entry[1])
    entries.append(entry)


# ------------------------------------------------------------ global matching, numpy
def choose_reference_numpy(minutiae_pair, matches, parameters):
    """The numpy reference of `choose_reference`. M is one-to-one, so the
    test that a pair of E holds q_j or p_j never fails."""
    minutiae_a, minutiae_b = minutiae_pair
    matched_pair = (_read_matched(minutiae_a, matches["anchor_a"]),
                    _read_matched(minutiae_b, matches["anchor_b"]))
    counts = np.array([_count_global_matches(matched_pair, reference, parameters)
                       for reference in range(len(matches["anchor_a"]))], np.int64)
    return {"counts": counts, "best": int(np.argmax(counts))}


def _read_matched(minutiae, anchors):
    """x, y and theta in [0, 2 pi) of the matched minutiae, in the order of M."""
    positions = np.asarray(minutiae.positions, np.float64).reshape(-1, 2)[anchors]
    return positions[:, 0], positions[:, 1], mcc.convert_directions(minutiae.directions)[anchors]


def _count_global_matches(matched_pair, reference, parameters):
    """abs(E) of one reference pair of M; `matched_pair` is (x, y, theta)
    of the matched minutiae of a and of b."""
    query, template = matched_pair
    (x_1, y_1, theta_1), (x_2, y_2, theta_2) = ([values[reference] for values in query],
                                                [values[reference] for values in template])
    x_3, y_3, theta_3 = query
    x_4, y_4, theta_4 = template
    rotation_rad = theta_2 - theta_1
    cosine, sine = np.cos(rotation_rad), np.sin(rotation_rad)
    moved_x = cosine * (x_3 - x_1) - sine * (y_3 - y_1) + x_2
    moved_y = sine * (x_3 - x_1) + cosine * (y_3 - y_1) + y_2
    moved_theta = _wrap(theta_3 - theta_1 + theta_2)
    is_match = ((measure_distance((moved_x, moved_y), (x_4, y_4)) <= parameters.global_distance_px)
                & (compute_ad_pi(compute_ad_2pi(theta_2, theta_1), compute_ad_2pi(theta_4, theta_3))
                   <= parameters.angle_rad)
                & (compute_ad_pi(moved_theta, theta_4) <= parameters.angle_rad))
    return int(is_match.sum())


def _wrap(angle_rad):
    """fmod by 2 pi, plus 2 pi when negative: [0, 2 pi)."""
    remainders = np.fmod(angle_rad, TWO_PI)
    return np.where(remainders < 0.0, remainders + TWO_PI, remainders)


# ------------------------------------------------------------ the kernel
def _compute_triplets_rust(minutiae, parameters):
    positions, directions = references.make_contiguous_arrays(minutiae)
    room = len(directions) * math.comb(parameters.n_nearest, 2)
    triplets = {key: np.empty((room, TRIPLET_WIDTHS[key]),
                              np.int64 if key == "minutiae" else np.float64)
                for key in TRIPLET_KEYS}
    n_triplets = np.zeros(1, np.int64)
    return_code = _load_library().ref_m3gl_triplets(
        len(directions), positions.ctypes.data, directions.ctypes.data,
        _pack_parameters(parameters).ctypes.data, ctypes.byref(_store(triplets, room)),
        n_triplets.ctypes.data)
    references.check_return_code(return_code, "ref_m3gl_triplets")
    return {key: value[:int(n_triplets[0])].copy() for key, value in triplets.items()}


def _store(triplets, n_triplets):
    return _StoredTriplets(n_triplets, *(triplets[key].ctypes.data for key in TRIPLET_KEYS))


def _match_triplets_rust(triplets_pair, parameters):
    contiguous = [{key: np.ascontiguousarray(triplets[key]) for key in TRIPLET_KEYS}
                  for triplets in triplets_pair]
    stored = [_store(triplets, len(triplets["minutiae"])) for triplets in contiguous]
    room = _count_minutiae_room(contiguous)
    matches, n_matches = _allocate_matches(room)
    return_code = _load_library().ref_m3gl_match(
        ctypes.byref(stored[0]), ctypes.byref(stored[1]),
        _pack_parameters(parameters).ctypes.data, room,
        *(matches[key].ctypes.data for key in ("anchor_a", "anchor_b", "similarity")),
        n_matches.ctypes.data)
    references.check_return_code(return_code, "ref_m3gl_match")
    return {key: value[:int(n_matches[0])].copy() for key, value in matches.items()}


def _count_minutiae_room(triplets_pair):
    """The room of M: the number of different minutiae of the smaller set of
    triplets, at least 1."""
    return max(1, min(len(np.unique(triplets["minutiae"])) for triplets in triplets_pair))


def _allocate_matches(room):
    return ({"anchor_a": np.empty(room, np.int64), "anchor_b": np.empty(room, np.int64),
             "similarity": np.empty(room)}, np.zeros(1, np.int64))


def _match_locally_rust(minutiae_pair, parameters):
    (positions_a, directions_a), (positions_b, directions_b) = (
        references.make_contiguous_arrays(minutiae) for minutiae in minutiae_pair)
    room = max(1, min(len(directions_a), len(directions_b)))
    matches, n_matches = _allocate_matches(room)
    return_code = _load_library().ref_m3gl_rank(
        len(directions_a), len(directions_b), positions_a.ctypes.data, directions_a.ctypes.data,
        positions_b.ctypes.data, directions_b.ctypes.data,
        _pack_parameters(parameters).ctypes.data, room,
        *(matches[key].ctypes.data for key in ("anchor_a", "anchor_b", "similarity")),
        n_matches.ctypes.data)
    references.check_return_code(return_code, "ref_m3gl_rank")
    return {key: value[:int(n_matches[0])].copy() for key, value in matches.items()}


def _choose_reference_rust(minutiae_pair, matches, parameters):
    """`choose_reference` by the kernel."""
    (positions_a, directions_a), (positions_b, directions_b) = (
        references.make_contiguous_arrays(minutiae) for minutiae in minutiae_pair)
    anchor_a, anchor_b = (np.ascontiguousarray(matches[key], np.int64)
                          for key in ("anchor_a", "anchor_b"))
    counts, best = np.empty(len(anchor_a), np.int64), np.zeros(1, np.int64)
    return_code = _load_library().ref_m3gl_global(
        len(directions_a), len(directions_b), positions_a.ctypes.data, directions_a.ctypes.data,
        positions_b.ctypes.data, directions_b.ctypes.data, len(anchor_a), anchor_a.ctypes.data,
        anchor_b.ctypes.data, _pack_parameters(parameters).ctypes.data, counts.ctypes.data,
        best.ctypes.data)
    references.check_return_code(return_code, "ref_m3gl_global")
    return {"counts": counts, "best": int(best[0])}


def _pack_parameters(parameters):
    """The array of the kernel: c, t_l, t_a, t_g and the s_theta limit."""
    return np.array([float(parameters.n_nearest), parameters.local_distance_px,
                     parameters.angle_rad, parameters.global_distance_px,
                     parameters.direction_limit_rad], np.float64)


def _load_library():
    """The kernel library with the M3gl functions declared, loaded once."""
    global _library
    if _library is None:
        _library = _declare_functions(references.load_library())
    return _library


def _declare_functions(library):
    stored = ctypes.POINTER(_StoredTriplets)
    library.ref_m3gl_triplets.argtypes = [_size] + [_pointer] * 3 + [stored, _pointer]
    library.ref_m3gl_match.argtypes = [stored] * 2 + [_pointer, _size] + [_pointer] * 4
    library.ref_m3gl_rank.argtypes = [_size] * 2 + [_pointer] * 5 + [_size] + [_pointer] * 4
    library.ref_m3gl_global.argtypes = ([_size] * 2 + [_pointer] * 4 + [_size] + [_pointer] * 5)
    for function in (library.ref_m3gl_triplets, library.ref_m3gl_match, library.ref_m3gl_rank,
                     library.ref_m3gl_global):
        function.restype = ctypes.c_int
    return library
