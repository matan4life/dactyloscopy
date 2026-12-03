"""The descriptor against the ground truth: the true anchor pairs of two
regions, the rank of the first true pair in an order, the place error of an
anchor pair, the A3 differences of the true pairs, and the candidate counts
of an anchor pair.
"""
import math
from typing import NamedTuple

import numpy as np

from implementation.descriptor import descriptor

PAIR_CODE_SHIFT = 32     # a pair code holds anchor_a in its high bits, anchor_b in its low


class _Windows(NamedTuple):
    """The windows of `count_candidates`: the tolerances, and the
    neighbours l of b that are not the anchor j, by [j, l]."""
    tolerances: descriptor.Tolerances
    is_off_diagonal_b: np.ndarray


# ------------------------------------------------------------ true pairs
def find_true_anchor_pairs_in_regions(true_pairs, description_a, description_b):
    """`find_true_anchor_pairs` of two descriptions; none when a region has fewer than
    two minutiae."""
    if not descriptor.has_anchor_pairs(len(description_a["region_minutiae"]),
                                       len(description_b["region_minutiae"])):
        return []
    return find_true_anchor_pairs(true_pairs, description_a["region_minutiae"],
                                  description_b["region_minutiae"])


def find_true_anchor_pairs(true_pairs, region_a, region_b):
    """The pairs of a ground-truth list whose two minutiae lie in the
    regions."""
    region_set_a, region_set_b = set(int(i) for i in region_a), set(int(j) for j in region_b)
    return [(int(i), int(j)) for i, j in true_pairs
            if int(i) in region_set_a and int(j) in region_set_b]


def find_rank_in_order(order, true_anchor_pairs):
    """`find_rank` of an order, {anchor_a, anchor_b}; `e1_real.find_true_anchor_rank` with
    numpy."""
    return find_rank(order["anchor_a"], order["anchor_b"], true_anchor_pairs)


def find_rank(anchor_a, anchor_b, true_anchor_pairs):
    """The position, from 1, of the first true anchor pair, or None."""
    if not true_anchor_pairs or not len(anchor_a):
        return None
    code_factor = np.int64(1) << PAIR_CODE_SHIFT
    pair_codes = np.asarray(anchor_a, np.int64) * code_factor + np.asarray(anchor_b, np.int64)
    is_true = np.isin(pair_codes,
                      np.array([i * code_factor + j for i, j in true_anchor_pairs], np.int64))
    return int(np.argmax(is_true)) + 1 if is_true.any() else None


def compute_a3_differences(description_a, description_b, true_anchor_pairs):
    """The turned differences, in degrees, of the from_minutia_direction
    angle between each true anchor pair and each of its true neighbours;
    a neighbour whose angle does not exist is left out."""
    region_indices_a = {int(i): region_index
                        for region_index, i in enumerate(description_a["region_minutiae"])}
    region_indices_b = {int(j): region_index
                        for region_index, j in enumerate(description_b["region_minutiae"])}
    angle_pairs_rad = [
        (description_a["angles"][region_indices_a[i], region_indices_a[neighbour_a]],
         description_b["angles"][region_indices_b[j], region_indices_b[neighbour_b]])
        for i, j in true_anchor_pairs for neighbour_a, neighbour_b in true_anchor_pairs
        if neighbour_a != i]
    return [math.degrees(descriptor.compute_turned_difference(abs(angle_a_rad - angle_b_rad)))
            for angle_a_rad, angle_b_rad in angle_pairs_rad
            if not (math.isnan(angle_a_rad) or math.isnan(angle_b_rad))]


# ------------------------------------------------------------ place
def compute_place_error(minutiae_pair, anchor_pairs, centres):
    """e of each anchor pair (anchor_a, anchor_b) of the minutiae (a, b)
    about their centres (a, b)."""
    offset_a_px = _compute_offsets(minutiae_pair[0], anchor_pairs[0], centres[0])
    offset_b_px = _compute_offsets(minutiae_pair[1], anchor_pairs[1], centres[1])
    displacement_px = offset_b_px - offset_a_px
    return np.hypot(displacement_px[:, 0], displacement_px[:, 1])


def _compute_offsets(minutiae, anchors, centre):
    """The position of each anchor minus the centre, px."""
    return (np.asarray(minutiae.positions, float).reshape(-1, 2)[np.asarray(anchors, int)]
            - np.asarray(centre))


def order_by_place_error(anchor_a, anchor_b, place_error_px):
    """The anchor pairs ranked by e alone: e ascending, then anchor_a, then
    anchor_b."""
    return np.lexsort((np.asarray(anchor_b), np.asarray(anchor_a), np.asarray(place_error_px)))


# ------------------------------------------------------------ candidates
def count_candidates(descriptions, tolerances):
    """C[i, j]: for anchor pair (i, j) of the `descriptions` (a, b), the mean
    over the neighbours k of i of the number of neighbours l of j inside
    both windows, the `tolerances` (distance_tolerance_px,
    angle_tolerance_deg); positions in the regions. A neighbour pair whose
    angle does not exist is outside."""
    description_a, description_b = descriptions
    distance_tolerance_px, angle_tolerance_deg = tolerances
    n_region_minutiae_a, n_region_minutiae_b = (len(description_a["distances"]),
                                                len(description_b["distances"]))
    windows = _Windows(descriptor.Tolerances(distance_tolerance_px,
                                             angle_tolerance_deg * descriptor.RADIANS_PER_DEGREE),
                       ~np.eye(n_region_minutiae_b, dtype=bool))
    counts = np.zeros((n_region_minutiae_a, n_region_minutiae_b))
    if not descriptor.has_anchor_pairs(n_region_minutiae_a, n_region_minutiae_b):
        return counts
    for i in range(n_region_minutiae_a):
        counts[i] = _count_candidates_of_anchor((description_a, description_b), i, windows)
    return counts


def _count_candidates_of_anchor(descriptions, i, windows):
    """Row i of C."""
    description_a, description_b = descriptions
    distances_a, angles_a = description_a["distances"], description_a["angles"]
    neighbours_a = np.array(
        [neighbour for neighbour in range(len(distances_a)) if neighbour != i])
    distance_difference_px = np.abs(distances_a[i, neighbours_a][:, None, None]
                                    - description_b["distances"][None, :, :])
    unturned_difference_rad = np.abs(angles_a[i, neighbours_a][:, None, None]
                                     - description_b["angles"][None, :, :])
    angle_difference_rad = descriptor.compute_turned_difference(unturned_difference_rad)
    is_compatible = (descriptor.is_compatible(distance_difference_px, angle_difference_rad,
                                              windows.tolerances)
                     & windows.is_off_diagonal_b[None, :, :])
    return is_compatible.sum(axis=2).mean(axis=0)
