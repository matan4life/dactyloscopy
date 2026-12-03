"""The check implementation of the descriptor of `docs/descriptor.md`, in
numpy. It has the interface of `descriptor` and exists only to check the
Rust kernel: `make descriptor-backends` and the tests compare the two bit
for bit. No experiment reads it.

It follows `docs/descriptor.md` step by step, independently of the kernel,
with the arithmetic that the kernel states in its docstring:
- the centre is the plain sum of the positions, from 0, in index order,
  divided by n;
- `hypot`, `arctan2` and `remainder` are numpy's: the C library functions,
  and `fmod` with the sign of the divisor;
- degrees become radians as `x * (pi / 180)`;
- an angle that does not exist is NaN; no comparison with NaN holds;
- the matching sorts the compatible neighbour pairs by (score, k, l) and
  takes each pair whose row and column are still free.
"""
import itertools
from typing import NamedTuple

import numpy as np

from implementation.descriptor.descriptor import (ANGLES, RADIANS_PER_DEGREE, REGIONS, TWO_PI,
                                                  Tolerances, compute_neighbour_score,
                                                  compute_turned_difference, has_anchor_pairs,
                                                  is_compatible)


class _Geometry(NamedTuple):
    """The region minutiae of one impression and the differences of their
    positions: [i, j] = x_j - x_i."""
    positions: np.ndarray
    directions: np.ndarray
    difference_x_px: np.ndarray
    difference_y_px: np.ndarray


class _AnchorPairScore(NamedTuple):
    """One anchor pair of step 9; the field order is the sort order."""
    match_ratio: float
    score_sum: float
    anchor_a: int
    anchor_b: int
    matched_neighbours: int


def compare(minutiae_a, minutiae_b, region, angle, square_side_px, distance_tolerance_px,
            angle_tolerance_deg, centre_a=None, centre_b=None):
    """Steps 1 to 9, as `descriptor.compare`."""
    _check_variant(region, angle)
    _check_positive((square_side_px, distance_tolerance_px, angle_tolerance_deg))
    tolerances = _make_tolerances(distance_tolerance_px, angle_tolerance_deg)
    description_a = describe(minutiae_a, region, angle, square_side_px, centre_a)
    description_b = describe(minutiae_b, region, angle, square_side_px, centre_b)
    descriptions = (description_a, description_b)
    anchor_pairs = (_score_anchor_pairs(descriptions, tolerances)
                    if _has_anchor_pairs(descriptions) else [])
    return _build_comparison(descriptions, anchor_pairs)


def match(minutiae_a, minutiae_b, anchor_a, anchor_b, region, angle, square_side_px,
          distance_tolerance_px, angle_tolerance_deg, centre_a=None, centre_b=None):
    """The matching of one anchor pair, as `descriptor.match`."""
    _check_variant(region, angle)
    _check_positive((square_side_px, distance_tolerance_px, angle_tolerance_deg))
    description_a = describe(minutiae_a, region, angle, square_side_px, centre_a)
    description_b = describe(minutiae_b, region, angle, square_side_px, centre_b)
    region_minutiae_a, region_minutiae_b = (description_a["region_minutiae"].tolist(),
                                            description_b["region_minutiae"].tolist())
    if anchor_a not in region_minutiae_a or anchor_b not in region_minutiae_b:
        raise ValueError("match: an anchor outside its region")
    taken = _match_neighbours((description_a, description_b),
                              (region_minutiae_a.index(anchor_a),
                               region_minutiae_b.index(anchor_b)),
                              _make_tolerances(distance_tolerance_px, angle_tolerance_deg))
    return [(region_minutiae_a[neighbour_a], region_minutiae_b[neighbour_b], neighbour_score)
            for neighbour_a, neighbour_b, neighbour_score in taken]


def describe(minutiae, region, angle, square_side_px, centre=None):
    """Steps 1 to 4 for one impression, as `descriptor.describe`."""
    _check_variant(region, angle)
    _check_positive((square_side_px,))
    positions = np.asarray(minutiae.positions, np.float64).reshape(-1, 2)
    directions = np.asarray(minutiae.directions, np.float64).reshape(-1)
    centre_x_px, centre_y_px = _compute_centre(positions, len(directions), centre)
    is_inside = _is_inside((positions[:, 0] - centre_x_px, positions[:, 1] - centre_y_px), region,
                           float(square_side_px))
    region_minutiae = np.flatnonzero(is_inside)
    geometry = _measure_geometry(positions[region_minutiae], directions[region_minutiae])
    distances = np.hypot(geometry.difference_x_px, geometry.difference_y_px)
    is_off_diagonal = ~np.eye(len(region_minutiae), dtype=bool)
    distances[~is_off_diagonal] = 0.0
    angles = _compute_angles(geometry, (centre_x_px, centre_y_px), angle)
    angles[~is_off_diagonal] = np.nan
    return {"region_minutiae": region_minutiae.astype(np.int64), "distances": distances,
            "angles": angles, "centre": np.array([centre_x_px, centre_y_px]),
            "undefined_angles": int(np.isnan(angles[is_off_diagonal]).sum())}


def _check_variant(region, angle):
    if region not in REGIONS or angle not in ANGLES:
        raise ValueError("region %r or angle %r is not one of %s, %s"
                         % (region, angle, REGIONS, ANGLES))


def _check_positive(values):
    """Each tolerance and the square side must be positive."""
    if not all(value > 0 for value in values):
        raise ValueError("a tolerance or a square side that is not positive")


def _make_tolerances(distance_tolerance_px, angle_tolerance_deg):
    return Tolerances(float(distance_tolerance_px),
                      float(angle_tolerance_deg) * RADIANS_PER_DEGREE)


def _compute_centre(positions, n_minutiae, centre):
    """Step 1: the centre given, or the plain sum of the positions, from 0,
    in index order, divided by n; NaN without minutiae."""
    if centre is not None:
        given_centre = np.asarray(centre, np.float64).reshape(2)
        return float(given_centre[0]), float(given_centre[1])
    if not n_minutiae:
        return float("nan"), float("nan")
    sum_x_px = sum_y_px = 0.0
    for i in range(n_minutiae):
        sum_x_px += float(positions[i, 0])
        sum_y_px += float(positions[i, 1])
    return sum_x_px / n_minutiae, sum_y_px / n_minutiae


def _is_inside(offsets_px, region, square_side_px):
    """Step 2: is each minutia, at (offset x, offset y) from the centre,
    inside the region?"""
    offset_x_px, offset_y_px = offsets_px
    if region == "square":
        return ((np.abs(offset_x_px) <= square_side_px / 2.0)
                & (np.abs(offset_y_px) <= square_side_px / 2.0))
    return np.hypot(offset_x_px, offset_y_px) <= square_side_px / np.sqrt(np.pi)


def _measure_geometry(region_positions, region_directions):
    return _Geometry(region_positions, region_directions,
                     region_positions[None, :, 0] - region_positions[:, None, 0],
                     region_positions[None, :, 1] - region_positions[:, None, 1])


def _compute_angles(geometry, centre_px, angle):
    """Step 4 off the diagonal: NaN where an angle does not exist."""
    if angle == "around_centre":
        return _compute_angles_around_centre(geometry.positions, centre_px)
    is_coincident = (geometry.difference_x_px == 0.0) & (geometry.difference_y_px == 0.0)
    if angle == "from_x_axis":
        angles = np.remainder(np.arctan2(geometry.difference_y_px, geometry.difference_x_px),
                              TWO_PI)
    else:
        angles = np.remainder(np.arctan2(geometry.difference_y_px, geometry.difference_x_px) - (
            geometry.directions * RADIANS_PER_DEGREE)[:, None], TWO_PI)
    angles[is_coincident] = np.nan
    return angles


def _compute_angles_around_centre(region_positions, centre_px):
    centre_x_px, centre_y_px = centre_px
    radial_x_px, radial_y_px = (region_positions[:, 0] - centre_x_px,
                                region_positions[:, 1] - centre_y_px)
    polar_rad = np.arctan2(radial_y_px, radial_x_px)
    polar_rad[(radial_x_px == 0.0) & (radial_y_px == 0.0)] = np.nan
    return np.remainder(polar_rad[:, None] - polar_rad[None, :], TWO_PI)


def _has_anchor_pairs(descriptions):
    description_a, description_b = descriptions
    return has_anchor_pairs(len(description_a["region_minutiae"]),
                            len(description_b["region_minutiae"]))


def _score_anchor_pairs(descriptions, tolerances):
    """Steps 5 to 9 for every anchor pair (i, j), region indices, in the
    order of step 9."""
    region_minutiae_a, region_minutiae_b = (description["region_minutiae"]
                                            for description in descriptions)
    denominator = min(len(region_minutiae_a), len(region_minutiae_b)) - 1
    anchor_pairs = []
    for i, j in itertools.product(range(len(region_minutiae_a)), range(len(region_minutiae_b))):
        matched_neighbours, score_sum = _sum_scores(
            _match_neighbours(descriptions, (i, j), tolerances))
        anchor_pairs.append(_AnchorPairScore(matched_neighbours / denominator, score_sum,
                                             int(region_minutiae_a[i]), int(region_minutiae_b[j]),
                                             matched_neighbours))
    anchor_pairs.sort(key=lambda anchor_pair: (-anchor_pair.match_ratio, anchor_pair.score_sum,
                                               anchor_pair.anchor_a, anchor_pair.anchor_b))
    return anchor_pairs


def _build_comparison(descriptions, anchor_pairs):
    """The output of `compare` from the anchor pairs in the order of step 9."""
    description_a, description_b = descriptions
    columns = (_AnchorPairScore(*zip(*anchor_pairs)) if anchor_pairs
               else _AnchorPairScore((), (), (), (), ()))
    return {"region_minutiae": (len(description_a["region_minutiae"]),
                                len(description_b["region_minutiae"])),
            "undefined_angles": (description_a["undefined_angles"],
                                 description_b["undefined_angles"]),
            "centre_a": description_a["centre"], "centre_b": description_b["centre"],
            "anchor_pairs_defined": bool(_has_anchor_pairs(descriptions)),
            "anchor_a": np.array(columns.anchor_a, np.int64),
            "anchor_b": np.array(columns.anchor_b, np.int64),
            "matched_neighbours": np.array(columns.matched_neighbours, np.int64),
            "score_sum": np.array(columns.score_sum, np.float64),
            "match_ratio": np.array(columns.match_ratio, np.float64)}


def _sum_scores(taken):
    """The number of neighbour pairs taken, and the sum of their scores in
    the order of the matching, from 0."""
    score_sum = 0.0
    for _, _, neighbour_score in taken:
        score_sum += neighbour_score
    return len(taken), score_sum


def _match_neighbours(descriptions, anchor_pair, tolerances):
    """Steps 5 to 7 for the anchor pair (i, j), region indices: the pairs
    (k, l, score) in the order the matching takes them."""
    compatible_a, compatible_b, neighbour_score = _score_compatible_pairs(
        descriptions, anchor_pair, tolerances)
    order = np.lexsort((compatible_b, compatible_a, neighbour_score))
    taken_a, taken_b = set(), set()
    out = []
    for candidate in order:
        neighbour_a, neighbour_b = int(compatible_a[candidate]), int(compatible_b[candidate])
        if neighbour_a not in taken_a and neighbour_b not in taken_b:
            taken_a.add(neighbour_a)
            taken_b.add(neighbour_b)
            out.append((neighbour_a, neighbour_b, float(neighbour_score[candidate])))
    return out


def _score_compatible_pairs(descriptions, anchor_pair, tolerances):
    """Steps 5 and 6: the compatible neighbour pairs (k, l) of the anchor
    pair and their scores."""
    description_a, description_b = descriptions
    i, j = anchor_pair
    neighbours_a = np.flatnonzero(np.arange(len(description_a["region_minutiae"])) != i)
    neighbours_b = np.flatnonzero(np.arange(len(description_b["region_minutiae"])) != j)
    distance_difference_px = np.abs(description_a["distances"][i, neighbours_a][:, None]
                                    - description_b["distances"][j, neighbours_b][None, :])
    unturned_difference_rad = np.abs(description_a["angles"][i, neighbours_a][:, None]
                                     - description_b["angles"][j, neighbours_b][None, :])
    angle_difference_rad = compute_turned_difference(unturned_difference_rad)
    compatible_rows, compatible_columns = np.nonzero(
        is_compatible(distance_difference_px, angle_difference_rad, tolerances))
    neighbour_score = compute_neighbour_score(
        distance_difference_px[compatible_rows, compatible_columns],
        angle_difference_rad[compatible_rows, compatible_columns], tolerances)
    return neighbours_a[compatible_rows], neighbours_b[compatible_columns], neighbour_score
