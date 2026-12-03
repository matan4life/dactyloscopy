"""The baseline of Brief RECS-4, step A2, as the section Baseline of
`docs/descriptor.md` defines it: the region and the centre of
(square, from_x_axis), the sorted distances from each region minutia to the
other region minutiae, no angles, nothing learned. numpy only.
"""
from typing import NamedTuple

import numpy as np

from implementation.descriptor import descriptor

REGION = "square"
ANGLE = "from_x_axis"
K_VALUES = tuple(range(1, 9))   # Brief RECS-4, A2: convention


class Setting(NamedTuple):
    """The k of the baseline and the square side of its region."""
    n_neighbours: int
    square_side_px: float


def compare(minutiae_pair, setting, centres=(None, None)):
    """The baseline order for the impressions `minutiae_pair` (a, b) under
    the Setting, the regions about the `centres` (a, b); a centre of None is
    the one that the impression gives."""
    description_a = descriptor.describe(minutiae_pair[0], REGION, ANGLE, setting.square_side_px,
                                        centre=centres[0])
    description_b = descriptor.describe(minutiae_pair[1], REGION, ANGLE, setting.square_side_px,
                                        centre=centres[1])
    return order_anchor_pairs(description_a, description_b, setting.n_neighbours)


def order_anchor_pairs(description_a, description_b, n_neighbours):
    """Every anchor pair of M'_a x M'_b with its score, in the order of the
    baseline: score ascending, then anchor_a, then anchor_b. `description_a` and `description_b`
    come from `descriptor.describe`. A region with fewer than 2 minutiae
    gives no anchor pairs."""
    region_minutiae_a = np.asarray(description_a["region_minutiae"], np.int64)
    region_minutiae_b = np.asarray(description_b["region_minutiae"], np.int64)
    n_region_minutiae_a, n_region_minutiae_b = len(region_minutiae_a), len(region_minutiae_b)
    if not descriptor.has_anchor_pairs(n_region_minutiae_a, n_region_minutiae_b):
        empty = np.zeros(0, np.int64)
        return {"anchor_pairs_defined": False, "anchor_a": empty, "anchor_b": empty.copy(),
                "score": np.zeros(0), "k_used": 0}
    k_used = min(int(n_neighbours), n_region_minutiae_a - 1, n_region_minutiae_b - 1)
    profiles_a, profiles_b = (compute_profiles(description_a["distances"], k_used),
                              compute_profiles(description_b["distances"], k_used))
    scores = np.abs(profiles_a[:, None, :] - profiles_b[None, :, :]).sum(axis=2).ravel()
    anchor_a = np.repeat(region_minutiae_a, n_region_minutiae_b)
    anchor_b = np.tile(region_minutiae_b, n_region_minutiae_a)
    ranking = np.lexsort((anchor_b, anchor_a, scores))
    return {"anchor_pairs_defined": True, "anchor_a": anchor_a[ranking],
            "anchor_b": anchor_b[ranking], "score": scores[ranking], "k_used": k_used}


def compute_profiles(distances, n_neighbours):
    """v(m) of each region minutia: its k smallest distances to the other
    region minutiae, ascending. `distances` is the matrix of step 3."""
    distance_matrix = np.array(distances, float)
    n_region_minutiae = len(distance_matrix)
    if n_region_minutiae < descriptor.MIN_REGION_MINUTIAE:
        return np.zeros((n_region_minutiae, 0))
    np.fill_diagonal(distance_matrix, np.inf)
    return np.sort(distance_matrix, axis=1)[:, :min(int(n_neighbours), n_region_minutiae - 1)]
