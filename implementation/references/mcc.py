"""The local similarity of the Minutia Cylinder-Code, MCC16, of
`docs/references-mcc.md`: the cylinder of each minutia, and every anchor pair
of two impressions ranked by the similarity of their cylinders.

Two backends: "rust" runs `implementation/references/kernel/src/mcc.rs`,
built by `make rust-references` into `build/libreferences.so`; "numpy" is the
reference. `make reference-backends` checks that both give the same results,
bit for bit.

An impression is a `rigid.Minutiae`: positions in pixels, directions in
degrees. Inside, a direction is in radians, in [0, 2 pi).

A cylinder has N_S x N_S spatial cells, index s = (i - 1) N_S + (j - 1), and
N_D directional cells in each, element e = s N_D + (k - 1). A sum over the
neighbours or over the elements runs in index order, from 0.
"""
import ctypes
import math
from typing import NamedTuple

import numpy as np

from implementation.references import references


class MccParameters(NamedTuple):
    """The parameters of the cylinders and of the similarity, with their
    symbols in [MCC]: R, N_S, N_D, sigma_S, sigma_D, mu_Psi, tau_Psi, Omega,
    min_VC and min_ME as fractions of N_max, min_M, delta_theta."""
    radius_px: float
    n_spatial_cells: int
    n_directional_cells: int
    sigma_s_px: float
    sigma_d_rad: float
    sigmoid_mu: float
    sigmoid_tau: float
    hull_offset_px: float
    min_valid_cells: float
    min_matchable_cells: float
    min_neighbours: int
    max_direction_difference_rad: float


class DerivedConstants(NamedTuple):
    """The constants that follow from MccParameters, computed in the order
    of `derive_constants`, which the kernel repeats."""
    cell_side_px: float                # Delta_S = 2 R / N_S
    cell_angle_rad: float              # Delta_D = 2 pi / N_D
    neighbourhood_square_px2: float    # (3 sigma_S)^2
    reach_square_px2: float            # (R + 3 sigma_S)^2
    two_variance_px2: float            # 2 sigma_S^2
    spatial_norm_px: float             # sigma_S sqrt(2 pi)
    erf_scale_rad: float               # sigma_D sqrt(2)
    hull_offset_square_px2: float      # Omega^2


class Impression(NamedTuple):
    """The positions (n, 2) of the minutiae of one impression, and their
    directions in radians, in [0, 2 pi)."""
    positions: np.ndarray
    directions_rad: np.ndarray


class Grid(NamedTuple):
    """The offsets (i - (N_S + 1) / 2, j - (N_S + 1) / 2) of the spatial
    cells, shape (N_S^2, 2), and whether each centre lies within R."""
    offsets: np.ndarray
    is_within_radius: np.ndarray


# Table 2 of [MCC], p. 2137, the column of MCC16
MCC16 = MccParameters(radius_px=70.0, n_spatial_cells=16, n_directional_cells=6,
                      sigma_s_px=28.0 / 3.0, sigma_d_rad=2.0 * math.pi / 9.0,
                      sigmoid_mu=1.0 / 100.0, sigmoid_tau=400.0, hull_offset_px=50.0,
                      min_valid_cells=0.75, min_matchable_cells=0.60, min_neighbours=2,
                      max_direction_difference_rad=math.pi / 2.0)
TWO_PI = 2.0 * math.pi
RADIANS_PER_DEGREE = math.pi / 180.0
_erf = np.frompyfunc(math.erf, 1, 1)     # math.erf is the erf of the C library
_library = None
_pointer = ctypes.c_void_p
_size = ctypes.c_size_t


# ------------------------------------------------------------ the two backends
def compute_cylinders(minutiae, parameters=MCC16, backend="rust"):
    """The cylinders of the minutiae of one impression: `values` (n, N_S^2
    N_D), 0 in an invalid cell; `valid_cells` (n, N_S^2); `valid` (n); and
    `directions_rad` (n), in [0, 2 pi)."""
    references.check_backend(backend)
    if not len(minutiae.directions):
        return _make_empty_cylinders(parameters)
    if backend == "numpy":
        return compute_cylinders_numpy(minutiae, parameters)
    return _compute_cylinders_rust(minutiae, parameters)


def rank_by_mcc(minutiae_pair, parameters=MCC16, backend="rust"):
    """Every anchor pair (k, l) of the full lists `minutiae_pair` (a, b),
    ranked by the local similarity lambda, descending; a tie takes the lower
    k, then the lower l: `anchor_a`, `anchor_b` and `similarity` in rank
    order. Empty when a list is empty."""
    references.check_backend(backend)
    minutiae_a, minutiae_b = minutiae_pair
    if not len(minutiae_a.directions) or not len(minutiae_b.directions):
        return _make_empty_ranking()
    if backend == "numpy":
        return rank_by_mcc_numpy(minutiae_a, minutiae_b, parameters)
    return _rank_by_mcc_rust(minutiae_a, minutiae_b, parameters)


def rank_cylinders(cylinders_pair, parameters=MCC16, backend="rust"):
    """`rank_by_mcc` from the cylinders (a, b) of `compute_cylinders`: the
    comparison of a pair when the cylinders are stored."""
    references.check_backend(backend)
    if not len(cylinders_pair[0]["valid"]) or not len(cylinders_pair[1]["valid"]):
        return _make_empty_ranking()
    if backend == "numpy":
        return rank_cylinders_numpy(cylinders_pair, parameters)
    return _rank_cylinders_rust(cylinders_pair, parameters)


def _make_empty_ranking():
    return {"anchor_a": np.zeros(0, np.int64), "anchor_b": np.zeros(0, np.int64),
            "similarity": np.zeros(0)}


def count_max_cells(parameters=MCC16):
    """N_max: N_D times the spatial cells whose centre lies within R of the
    minutia. The same for every cylinder."""
    return int(make_grid(parameters).is_within_radius.sum()) * parameters.n_directional_cells


def _make_empty_cylinders(parameters):
    n_spatial = parameters.n_spatial_cells ** 2
    return {"values": np.zeros((0, n_spatial * parameters.n_directional_cells)),
            "valid_cells": np.zeros((0, n_spatial), bool), "valid": np.zeros(0, bool),
            "directions_rad": np.zeros(0)}


# ------------------------------------------------------------ constants
def derive_constants(parameters):
    """The DerivedConstants of `parameters`."""
    neighbourhood_px = 3.0 * parameters.sigma_s_px
    reach_px = parameters.radius_px + neighbourhood_px
    return DerivedConstants(
        cell_side_px=2.0 * parameters.radius_px / parameters.n_spatial_cells,
        cell_angle_rad=TWO_PI / parameters.n_directional_cells,
        neighbourhood_square_px2=neighbourhood_px * neighbourhood_px,
        reach_square_px2=reach_px * reach_px,
        two_variance_px2=2.0 * parameters.sigma_s_px * parameters.sigma_s_px,
        spatial_norm_px=parameters.sigma_s_px * math.sqrt(TWO_PI),
        erf_scale_rad=parameters.sigma_d_rad * math.sqrt(2.0),
        hull_offset_square_px2=parameters.hull_offset_px * parameters.hull_offset_px)


def make_grid(parameters):
    """The Grid of the spatial cells. A centre lies within R when Delta_S^2
    (u^2 + v^2) <= R^2, from the indices, so the test is the same in every
    cylinder."""
    n_cells = parameters.n_spatial_cells
    steps = np.arange(1, n_cells + 1) - (n_cells + 1) / 2.0
    offsets = np.stack([np.repeat(steps, n_cells), np.tile(steps, n_cells)], 1)
    cell_side_px = derive_constants(parameters).cell_side_px
    square_steps = offsets[:, 0] * offsets[:, 0] + offsets[:, 1] * offsets[:, 1]
    return Grid(offsets, cell_side_px * cell_side_px * square_steps
                <= parameters.radius_px * parameters.radius_px)


def convert_directions(directions_deg):
    """Degrees to radians in [0, 2 pi): fmod, then 2 pi added to a negative
    remainder."""
    remainders = np.fmod(np.asarray(directions_deg, np.float64) * RADIANS_PER_DEGREE, TWO_PI)
    return np.where(remainders < 0.0, remainders + TWO_PI, remainders)


def subtract_angles(first_rad, second_rad):
    """d of eq. (9) of [MCC]: first - second, in [-pi, pi)."""
    difference = first_rad - second_rad
    return np.where(difference < -math.pi, difference + TWO_PI,
                    np.where(difference >= math.pi, difference - TWO_PI, difference))


# ------------------------------------------------------------ cylinders, numpy
def compute_cylinders_numpy(minutiae, parameters):
    """The numpy reference of `compute_cylinders`."""
    impression = Impression(np.asarray(minutiae.positions, np.float64).reshape(-1, 2),
                            convert_directions(minutiae.directions))
    constants, grid = derive_constants(parameters), make_grid(parameters)
    centres = place_cell_centres(impression, grid.offsets, constants.cell_side_px)
    valid_cells = grid.is_within_radius[None, :] & is_near_hull(
        centres, build_hull(impression.positions), constants.hull_offset_square_px2)
    sums = _sum_contributions(impression, centres, parameters)
    values = np.where(valid_cells[..., None], apply_sigmoid(sums, parameters), 0.0)
    return {"values": values.reshape(len(impression.positions), -1), "valid_cells": valid_cells,
            "valid": _is_valid_cylinder(impression.positions, valid_cells, parameters),
            "directions_rad": impression.directions_rad}


def place_cell_centres(impression, offsets, cell_side_px):
    """The centre of each cell of each cylinder of the Impression
    `impression`, shape (n, N_S^2, 2): (x, y) + Delta_S R(theta) (u, v), with
    R(theta) the rotation by theta, so that the cylinder turns with its
    minutia (`docs/references-mcc.md`)."""
    positions, directions_rad = impression
    cosines, sines = np.cos(directions_rad)[:, None], np.sin(directions_rad)[:, None]
    u, v = offsets[None, :, 0], offsets[None, :, 1]
    x = positions[:, 0, None] + cell_side_px * (cosines * u - sines * v)
    y = positions[:, 1, None] + cell_side_px * (sines * u + cosines * v)
    return np.stack([x, y], -1)


def _weigh_directions(directions_rad, parameters):
    """G_D of eq. (11) for each minutia m, neighbour t and directional cell
    k, shape (n, n, N_D): the Gaussian area over the cell around
    d(dphi_k, d(theta_m, theta_t))."""
    constants = derive_constants(parameters)
    cell_angles = (-math.pi + (np.arange(1, parameters.n_directional_cells + 1) - 0.5)
                   * constants.cell_angle_rad)
    relative_rad = subtract_angles(directions_rad[:, None], directions_rad[None, :])
    alpha = subtract_angles(cell_angles[None, None, :], relative_rad[..., None])
    half_rad = constants.cell_angle_rad / 2.0
    upper = _erf((alpha + half_rad) / constants.erf_scale_rad).astype(np.float64)
    lower = _erf((alpha - half_rad) / constants.erf_scale_rad).astype(np.float64)
    return 0.5 * (upper - lower)


def _sum_contributions(impression, centres, parameters):
    """sum over t of G_S(|m_t - p|) G_D, shape (n, N_S^2, N_D), for the cell
    `centres` of the Impression `impression`; a neighbour t != m counts when
    |m_t - p|^2 <= (3 sigma_S)^2."""
    positions, constants = impression.positions, derive_constants(parameters)
    directional_weights = _weigh_directions(impression.directions_rad, parameters)
    sums = np.zeros(centres.shape[:2] + directional_weights.shape[2:])
    for neighbour in range(len(positions)):
        difference_x = positions[neighbour, 0] - centres[..., 0]
        difference_y = positions[neighbour, 1] - centres[..., 1]
        square_px2 = difference_x * difference_x + difference_y * difference_y
        is_near = square_px2 <= constants.neighbourhood_square_px2
        is_near[neighbour, :] = False
        spatial = np.exp(-square_px2 / constants.two_variance_px2) / constants.spatial_norm_px
        sums = sums + np.where(is_near[..., None], spatial[..., None]
                               * directional_weights[:, neighbour, None, :], 0.0)
    return sums


def apply_sigmoid(sums, parameters):
    """Psi of eq. (5): 1 / (1 + exp(-tau_Psi (v - mu_Psi)))."""
    return 1.0 / (1.0 + np.exp(-(parameters.sigmoid_tau * (sums - parameters.sigmoid_mu))))


def _is_valid_cylinder(positions, valid_cells, parameters):
    """At least min_VC N_max valid cells, and at least min_M other minutiae
    within R + 3 sigma_S."""
    constants = derive_constants(parameters)
    n_valid = valid_cells.sum(1) * parameters.n_directional_cells
    difference_x = positions[None, :, 0] - positions[:, None, 0]
    difference_y = positions[None, :, 1] - positions[:, None, 1]
    is_close = (difference_x * difference_x + difference_y * difference_y
                <= constants.reach_square_px2)
    np.fill_diagonal(is_close, False)
    return ((n_valid >= parameters.min_valid_cells * count_max_cells(parameters))
            & (is_close.sum(1) >= parameters.min_neighbours))


# ------------------------------------------------------------ the hull, numpy
def build_hull(positions):
    """The vertices of the convex hull of `positions`, counter-clockwise,
    by the monotone chain; a repeated point counts once. One vertex for one
    point, two for points on a line."""
    points = _sort_unique([(float(x), float(y)) for x, y in positions])
    if len(points) < 3:
        return points
    lower, upper = _build_chain(points), _build_chain(points[::-1])
    return lower[:-1] + upper[:-1]


def _sort_unique(points):
    ordered = sorted(points)
    return [point for position, point in enumerate(ordered)
            if position == 0 or point != ordered[position - 1]]


def _build_chain(points):
    chain = []
    for point in points:
        while len(chain) >= 2 and compute_cross(chain[-2], chain[-1], point) <= 0.0:
            chain.pop()
        chain.append(point)
    return chain


def compute_cross(origin, first, second):
    """(first - origin) x (second - origin); positive for a left turn. Each
    argument is an (x, y) of floats or of arrays."""
    return ((first[0] - origin[0]) * (second[1] - origin[1])
            - (first[1] - origin[1]) * (second[0] - origin[0]))


def is_near_hull(points, hull, offset_square_px2):
    """Whether each point (..., 2) lies in the hull or within Omega of it:
    inside every edge, or within Omega of an edge or of the one vertex."""
    x, y = points[..., 0], points[..., 1]
    if len(hull) == 1:
        return _measure_square_distance(hull[0], (x, y)) <= offset_square_px2
    edges = list(zip(hull, hull[1:] + hull[:1])) if len(hull) >= 3 else [tuple(hull)]
    is_inside = np.full(x.shape, len(hull) >= 3)
    is_near = np.zeros(x.shape, bool)
    for start, end in edges:
        is_inside &= compute_cross(start, end, (x, y)) >= 0.0
        is_near |= measure_segment_square_distance((start, end), (x, y)) <= offset_square_px2
    return is_inside | is_near


def _measure_square_distance(vertex, point):
    difference_x, difference_y = point[0] - vertex[0], point[1] - vertex[1]
    return difference_x * difference_x + difference_y * difference_y


def measure_segment_square_distance(segment, point):
    """The square of the distance from `point` (x, y) to the segment (start,
    end): the projection, clamped to [0, 1], of the point on the segment."""
    (start_x, start_y), (end_x, end_y) = segment
    edge_x, edge_y = end_x - start_x, end_y - start_y
    from_x, from_y = point[0] - start_x, point[1] - start_y
    position = np.minimum(np.maximum(
        (from_x * edge_x + from_y * edge_y) / (edge_x * edge_x + edge_y * edge_y), 0.0), 1.0)
    difference_x, difference_y = from_x - position * edge_x, from_y - position * edge_y
    return difference_x * difference_x + difference_y * difference_y


# ------------------------------------------------------------ similarity, numpy
def rank_by_mcc_numpy(minutiae_a, minutiae_b, parameters):
    """The numpy reference of `rank_by_mcc`."""
    return rank_cylinders_numpy((compute_cylinders_numpy(minutiae_a, parameters),
                                 compute_cylinders_numpy(minutiae_b, parameters)), parameters)


def rank_cylinders_numpy(cylinders_pair, parameters):
    """The numpy reference of `rank_cylinders`."""
    similarity = compute_similarities_numpy(cylinders_pair, parameters).reshape(-1)
    order = np.argsort(-similarity, kind="stable")
    n_minutiae_b = len(cylinders_pair[1]["valid"])
    return {"anchor_a": (order // n_minutiae_b).astype(np.int64),
            "anchor_b": (order % n_minutiae_b).astype(np.int64), "similarity": similarity[order]}


def compute_similarities_numpy(cylinders_pair, parameters):
    """lambda of eq. (17) for every pair (k, l), shape (n_a, n_b); 0 when the
    pair is not matchable or a cylinder is not valid."""
    cylinders_a, cylinders_b = cylinders_pair
    common = cylinders_a["valid_cells"][:, None, :] & cylinders_b["valid_cells"][None, :, :]
    difference_sum, sum_a, sum_b = _sum_squares(cylinders_pair, common,
                                                parameters.n_directional_cells)
    denominator = np.sqrt(sum_a) + np.sqrt(sum_b)
    is_matchable = (cylinders_a["valid"][:, None] & cylinders_b["valid"][None, :]
                    & (np.abs(subtract_angles(cylinders_a["directions_rad"][:, None],
                                              cylinders_b["directions_rad"][None, :]))
                       <= parameters.max_direction_difference_rad)
                    & (common.sum(-1) * parameters.n_directional_cells
                       >= parameters.min_matchable_cells * count_max_cells(parameters))
                    & (denominator != 0.0))
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(is_matchable, 1.0 - np.sqrt(difference_sum) / denominator, 0.0)


def _sum_squares(cylinders_pair, common, n_directional_cells):
    """The sums over the elements valid in both cylinders, in element order:
    of (c_a - c_b)^2, of c_a^2 and of c_b^2, each (n_a, n_b)."""
    values_a, values_b = cylinders_pair[0]["values"], cylinders_pair[1]["values"]
    sums = [np.zeros(common.shape[:2]) for _ in range(3)]
    for element in range(values_a.shape[1]):
        is_common = common[:, :, element // n_directional_cells]
        value_a, value_b = values_a[:, element, None], values_b[None, :, element]
        difference = value_a - value_b
        for position, term in enumerate((difference * difference,
                                         np.broadcast_to(value_a * value_a, is_common.shape),
                                         np.broadcast_to(value_b * value_b, is_common.shape))):
            sums[position] = sums[position] + np.where(is_common, term, 0.0)
    return sums


# ------------------------------------------------------------ the kernel
def _compute_cylinders_rust(minutiae, parameters):
    positions, directions = references.make_contiguous_arrays(minutiae)
    n_minutiae, n_spatial = len(directions), parameters.n_spatial_cells ** 2
    cylinders = {"values": np.empty((n_minutiae, n_spatial * parameters.n_directional_cells)),
                 "valid_cells": np.empty((n_minutiae, n_spatial), np.bool_),
                 "valid": np.empty(n_minutiae, np.bool_), "directions_rad": np.empty(n_minutiae)}
    sizes, settings = _pack_parameters(parameters)
    return_code = _load_library().ref_mcc_cylinders(
        n_minutiae, positions.ctypes.data, directions.ctypes.data, sizes.ctypes.data,
        settings.ctypes.data, *_list_cylinder_pointers(cylinders))
    references.check_return_code(return_code, "ref_mcc_cylinders")
    return cylinders


def _list_cylinder_pointers(cylinders):
    """The pointers of `values`, `valid_cells`, `valid` and `directions_rad`,
    in the order of the kernel."""
    return [cylinders[key].ctypes.data
            for key in ("values", "valid_cells", "valid", "directions_rad")]


def _rank_cylinders_rust(cylinders_pair, parameters):
    contiguous_pair = [{key: np.ascontiguousarray(value) for key, value in cylinders.items()}
                       for cylinders in cylinders_pair]
    n_minutiae_a, n_minutiae_b = (len(cylinders["valid"]) for cylinders in contiguous_pair)
    ranking = {"anchor_a": np.empty(n_minutiae_a * n_minutiae_b, np.int64),
               "anchor_b": np.empty(n_minutiae_a * n_minutiae_b, np.int64),
               "similarity": np.empty(n_minutiae_a * n_minutiae_b)}
    sizes, settings = _pack_parameters(parameters)
    return_code = _load_library().ref_mcc_rank_cylinders(
        n_minutiae_a, n_minutiae_b, *_list_cylinder_pointers(contiguous_pair[0]),
        *_list_cylinder_pointers(contiguous_pair[1]), sizes.ctypes.data, settings.ctypes.data,
        *(ranking[key].ctypes.data for key in ("anchor_a", "anchor_b", "similarity")))
    references.check_return_code(return_code, "ref_mcc_rank_cylinders")
    return ranking


def _rank_by_mcc_rust(minutiae_a, minutiae_b, parameters):
    positions_a, directions_a = references.make_contiguous_arrays(minutiae_a)
    positions_b, directions_b = references.make_contiguous_arrays(minutiae_b)
    n_pairs = len(directions_a) * len(directions_b)
    anchor_a, anchor_b = np.empty(n_pairs, np.int64), np.empty(n_pairs, np.int64)
    similarity = np.empty(n_pairs)
    sizes, settings = _pack_parameters(parameters)
    return_code = _load_library().ref_mcc_rank(
        len(directions_a), len(directions_b), positions_a.ctypes.data, directions_a.ctypes.data,
        positions_b.ctypes.data, directions_b.ctypes.data, sizes.ctypes.data,
        settings.ctypes.data, anchor_a.ctypes.data, anchor_b.ctypes.data,
        similarity.ctypes.data)
    references.check_return_code(return_code, "ref_mcc_rank")
    return {"anchor_a": anchor_a, "anchor_b": anchor_b, "similarity": similarity}


def _pack_parameters(parameters):
    """The two arrays of the kernel: the sizes (N_S, N_D, min_M) and the
    other parameters in the order of MccParameters."""
    sizes = np.array([parameters.n_spatial_cells, parameters.n_directional_cells,
                      parameters.min_neighbours], np.int64)
    settings = np.array([parameters.radius_px, parameters.sigma_s_px, parameters.sigma_d_rad,
                         parameters.sigmoid_mu, parameters.sigmoid_tau,
                         parameters.hull_offset_px, parameters.min_valid_cells,
                         parameters.min_matchable_cells,
                         parameters.max_direction_difference_rad], np.float64)
    return sizes, settings


def _load_library():
    """The kernel library with the MCC functions declared, loaded once."""
    global _library
    if _library is None:
        _library = _declare_functions(references.load_library())
    return _library


def _declare_functions(library):
    library.ref_mcc_cylinders.argtypes = [_size] + [_pointer] * 8
    library.ref_mcc_cylinders.restype = ctypes.c_int
    library.ref_mcc_rank.argtypes = [_size] * 2 + [_pointer] * 9
    library.ref_mcc_rank.restype = ctypes.c_int
    library.ref_mcc_rank_cylinders.argtypes = [_size] * 2 + [_pointer] * 13
    library.ref_mcc_rank_cylinders.restype = ctypes.c_int
    return library
