"""The diagnoses of Brief RECS-4, steps A5 and A6. Report only.

- The place error of an anchor pair (i, j) is
  e = ||(p_j - c_b) - (p_i - c_a)||, with the centres of the kernel.
- A5, mechanism 1 (the place in the region): `run_rotation_trial` gives a, b
  and c on one E1 rotation copy; `development.py` gives e and f on the real
  pairs.
- A5, mechanism 2 (the reciprocal pair): `run_reciprocal_rotation_trial`
  gives d as well. For a wrong anchor pair (i, j) of a copy, s is the source
  of j in a and c(i) the copy of i in b; the neighbour pair is (s, c(i)).
- A6: hit@1 with and without the oracle centre, from the E1 trials.
"""
import itertools
import math
from typing import NamedTuple

import numpy as np

from implementation.common import stats
from implementation.descriptor import descriptor, trial, truth
from implementation.extraction import templates

SHIFT_BINS_PX = (0.0, 5.0, 10.0, 20.0, 40.0, 80.0, math.inf)   # A6: convention
TOP = 20                      # A5: the top 20 anchor pairs of a comparison
ANGLE = "from_x_axis"         # A5: the angle of the model
INTERVAL_LOW_PERCENT = 2.5    # the 95 % percentile interval of the bootstrap
INTERVAL_HIGH_PERCENT = 97.5
CROP_JOINT_CONDITIONS = ("crop", "joint")
ORACLE_CONDITIONS = ("missing", "spurious", "crop", "joint")
OTHER_ANGLES = ("from_x_axis", "from_minutia_direction")   # compared with around_centre


class RotationCopy(NamedTuple):
    """Minutiae a, their copy b, and the index in a of the source of each
    minutia of b, or -1."""
    minutiae_a: object
    minutiae_b: object
    source: np.ndarray


class RotationComparison(NamedTuple):
    """A rotation copy compared with the angle of the model in one region,
    and whether each anchor pair of the list is true."""
    copy: RotationCopy
    region: str
    parameters: tuple
    comparison: dict
    is_true: np.ndarray


class SlopeSums(NamedTuple):
    count: np.ndarray
    sum_x: np.ndarray
    sum_y: np.ndarray
    sum_x_squared: np.ndarray
    sum_xy: np.ndarray


class TwinColumns(NamedTuple):
    """The copies without the oracle centre, the shift of their centre, and
    hit@1 without and with the oracle centre."""
    base_rows: list
    shifts_px: np.ndarray
    hit1_base: np.ndarray
    hit1_oracle: np.ndarray


# ------------------------------------------------------------ A5 a to d
def run_rotation_trial(rotation_copy, region, parameters):
    """A5 a, b and c on one rotation copy of the model's angle: (row, the
    place errors of the top 20, all place errors)."""
    return measure_rotation_trial(compare_rotation_copy(rotation_copy, region, parameters))


def run_reciprocal_rotation_trial(rotation_copy, region, parameters):
    """As `run_rotation_trial`, with d in the row: the reciprocal neighbour
    pair."""
    compared = compare_rotation_copy(rotation_copy, region, parameters)
    row, top_errors, all_errors = measure_rotation_trial(compared)
    row["reciprocal"] = count_reciprocal_pairs(compared)
    return row, top_errors, all_errors


def compare_rotation_copy(rotation_copy, region, parameters):
    square_side_px, distance_tolerance_px, angle_tolerance_deg = parameters
    copy = rotation_copy._replace(source=np.asarray(rotation_copy.source, int))
    comparison = descriptor.compare(copy.minutiae_a, copy.minutiae_b, region, ANGLE,
                                    square_side_px, distance_tolerance_px, angle_tolerance_deg)
    anchor_a, anchor_b = comparison["anchor_a"], comparison["anchor_b"]
    is_true = copy.source[anchor_b] == anchor_a if len(anchor_a) else np.zeros(0, bool)
    return RotationComparison(copy, region, parameters, comparison, is_true)


def measure_rotation_trial(compared):
    """a: the place errors of the top 20 and of all anchor pairs; b: the
    halves by the distance from the centre; c: the place alone."""
    comparison, copy = compared.comparison, compared.copy
    anchor_a, anchor_b = comparison["anchor_a"], comparison["anchor_b"]
    n_anchor_pairs = len(anchor_a)
    true_list_indices = np.flatnonzero(compared.is_true)
    place_errors = truth.compute_place_error((copy.minutiae_a, copy.minutiae_b),
                                             (anchor_a, anchor_b),
                                             (comparison["centre_a"], comparison["centre_b"]))
    row = {"n_a": comparison["region_minutiae"][0], "n_b": comparison["region_minutiae"][1],
           "anchor_pairs_defined": bool(comparison["anchor_pairs_defined"]), "N": n_anchor_pairs,
           "G": int(len(true_list_indices)), "rank": _find_first_rank(true_list_indices),
           "e_top_median": stats.compute_median_or_none(place_errors[:TOP]),
           "e_all_median": stats.compute_median_or_none(place_errors)}
    row.update(split_by_radius(compared, true_list_indices))
    row["overlap"] = count_place_overlap(comparison, place_errors)
    row["overlap_random"] = compute_random_overlap(n_anchor_pairs, TOP)
    return row, place_errors[:TOP], place_errors


def _find_first_rank(true_list_indices):
    return int(true_list_indices.min()) + 1 if len(true_list_indices) else None


def split_by_radius(compared, true_list_indices):
    """b: G and the rank of the inner and the outer half of the true anchor
    pairs, by the distance of their minutia of a from the centre."""
    if not len(true_list_indices):
        return {"G_inner": 0, "rank_inner": None, "G_outer": 0, "rank_outer": None,
                "radius_median_px": None}
    comparison = compared.comparison
    radii_px = np.hypot(*(np.asarray(compared.copy.minutiae_a.positions, float)[
        comparison["anchor_a"][true_list_indices]] - comparison["centre_a"]).T)
    is_inner = radii_px <= np.median(radii_px)
    return {"G_inner": int(is_inner.sum()),
            "rank_inner": _find_first_rank(true_list_indices[is_inner]),
            "G_outer": int((~is_inner).sum()),
            "rank_outer": _find_first_rank(true_list_indices[~is_inner]),
            "radius_median_px": float(np.median(radii_px))}


def count_place_overlap(comparison, place_errors):
    """c: the anchor pairs of the top 20 that are also among the 20 of the
    smallest place error."""
    anchor_a, anchor_b = comparison["anchor_a"], comparison["anchor_b"]
    place_top = truth.order_by_place_error(anchor_a, anchor_b, place_errors)[:TOP]
    top_pairs = set(zip(anchor_a[:TOP].tolist(), anchor_b[:TOP].tolist()))
    return len(top_pairs & set(zip(anchor_a[place_top].tolist(), anchor_b[place_top].tolist())))


def compute_random_overlap(n_anchor_pairs, list_length):
    """The expected overlap of two top-K lists drawn at random from N anchor
    pairs: min(K, N)^2 / N."""
    if n_anchor_pairs <= 0:
        return 0.0
    effective_length = min(list_length, n_anchor_pairs)
    return effective_length * effective_length / float(n_anchor_pairs)


def count_reciprocal_pairs(compared):
    """d: for each wrong anchor pair (i, j) of the top 20, whether the
    matching of (i, j) takes the neighbour pair (s, c(i)), and its score."""
    neighbours = find_reciprocal_neighbours(compared)
    counts = {"wrong_top": len(neighbours), "applicable": 0, "contains": 0,
              "contains_score_zero": 0, "contains_score_max": None}
    scores = []
    for neighbour in neighbours:
        if neighbour is None:
            continue
        counts["applicable"] += 1
        score = score_reciprocal_pair(compared, neighbour)
        if score is not None:
            counts["contains"] += 1
            counts["contains_score_zero"] += score <= trial.EPSILON
            scores.append(score)
    counts["contains_score_max"] = max(scores) if scores else None
    return counts


def find_reciprocal_neighbours(compared):
    """For each wrong anchor pair of the top 20: (i, j, s, c(i)), or None
    when s or c(i) is missing or outside its region."""
    copy, comparison = compared.copy, compared.comparison
    square_side_px = compared.parameters[0]
    region_a = set(int(i) for i in descriptor.describe(
        copy.minutiae_a, compared.region, ANGLE, square_side_px)["region_minutiae"])
    region_b = set(int(j) for j in descriptor.describe(
        copy.minutiae_b, compared.region, ANGLE, square_side_px)["region_minutiae"])
    copy_of = {int(i): j for j, i in enumerate(copy.source) if i >= 0}
    neighbours = []
    for list_index in range(min(TOP, len(comparison["anchor_a"]))):
        if compared.is_true[list_index]:
            continue
        i, j = int(comparison["anchor_a"][list_index]), int(comparison["anchor_b"][list_index])
        source_of_j, copy_of_i = int(copy.source[j]), copy_of.get(i)
        is_applicable = not _is_outside(source_of_j, copy_of_i, (region_a, region_b))
        neighbours.append((i, j, source_of_j, copy_of_i) if is_applicable else None)
    return neighbours


def _is_outside(source_of_j, copy_of_i, regions):
    region_a, region_b = regions
    return (source_of_j < 0 or source_of_j not in region_a or copy_of_i is None
            or copy_of_i not in region_b)


def score_reciprocal_pair(compared, neighbour):
    """The score of the neighbour pair (s, c(i)) in the matching of (i, j),
    or None when the matching does not take it."""
    i, j, source_of_j, copy_of_i = neighbour
    square_side_px, distance_tolerance_px, angle_tolerance_deg = compared.parameters
    taken = descriptor.match(compared.copy.minutiae_a, compared.copy.minutiae_b, i, j,
                             compared.region, ANGLE, square_side_px, distance_tolerance_px,
                             angle_tolerance_deg)
    matched_scores = [score for neighbour_a, neighbour_b, score in taken
                      if neighbour_a == source_of_j and neighbour_b == copy_of_i]
    return matched_scores[0] if matched_scores else None


# ------------------------------------------------------------ A6
def build_a6(trials, variants, bootstrap):
    """hit@1 with and without the oracle centre under crop and joint, and
    hit@1 against the shift of the centre under every oracle condition."""
    out = {"hit1_crop_joint": build_crop_joint_cells(trials, variants, bootstrap),
           "shift_bins_px": list_shift_bins_px(), "by_shift": [], "loss_per_px": [],
           "a2_minus": []}
    twins = trial.pair_oracle_rows(trials, ORACLE_CONDITIONS)
    slopes = {}
    for (region, angle), extractor in itertools.product(variants, templates.EXTRACTORS):
        cell = {"region": region, "angle": angle, "extractor": extractor}
        columns = read_twin_columns(select_twins(twins, cell))
        out["by_shift"].extend(build_shift_bins(cell, columns, bootstrap))
        slope_fit = estimate_slope((columns.shifts_px, columns.hit1_oracle - columns.hit1_base),
                                   columns.base_rows, bootstrap)
        slopes[(region, angle, extractor)] = slope_fit
        out["loss_per_px"].append(dict(
            cell, copies=len(columns.base_rows), slope=slope_fit["slope"], lo=slope_fit["lo"],
            hi=slope_fit["hi"], draws_without_slope=slope_fit["draws_without_slope"]))
    out["a2_minus"] = compare_slopes(slopes, variants)
    return out


def list_shift_bins_px():
    """The edges of the bins of the shift of the centre; None for infinity."""
    return [edge_px if math.isfinite(edge_px) else None for edge_px in SHIFT_BINS_PX]


def build_crop_joint_cells(trials, variants, bootstrap):
    """hit@1 with and without the oracle centre, and the gain, for each
    condition and level of crop and joint, variant and extractor."""
    twins = trial.pair_oracle_rows(trials, CROP_JOINT_CONDITIONS)
    condition_levels = sorted({(base_row["condition"], base_row["level"])
                               for base_row, _ in twins})
    cells = []
    for (condition, level), (region, angle), extractor in itertools.product(
            condition_levels, variants, templates.EXTRACTORS):
        cell_twins = select_twins(twins, {"condition": condition, "level": level,
                                          "region": region, "angle": angle,
                                          "extractor": extractor})
        cells.append(dict({"condition": condition, "level": int(level), "region": region,
                           "angle": angle, "extractor": extractor, "copies": len(cell_twins)},
                          **measure_hit1_gain(cell_twins, bootstrap)))
    return cells


def select_twins(twins, wanted):
    """The (base, oracle) rows whose base row has the values of `wanted`."""
    return [(base_row, oracle_row) for base_row, oracle_row in twins
            if all(base_row[key] == value for key, value in wanted.items())]


def measure_hit1_gain(cell_twins, bootstrap):
    base_rows = [base_row for base_row, _ in cell_twins]
    hit1_base, hit1_oracle = compute_hit1(cell_twins)
    return {"hit1": bootstrap.compute_mean_interval(hit1_base, base_rows),
            "hit1_oracle": bootstrap.compute_mean_interval(hit1_oracle, base_rows),
            "gain": bootstrap.compute_mean_interval(hit1_oracle - hit1_base, base_rows)}


def compute_hit1(cell_twins):
    """hit@1 of each copy without and with the oracle centre."""
    return (np.array([trial.compute_hit_at_1(base_row) for base_row, _ in cell_twins]),
            np.array([trial.compute_hit_at_1(oracle_row) for _, oracle_row in cell_twins]))


def read_twin_columns(cell_twins):
    base_rows = [base_row for base_row, _ in cell_twins]
    shifts_px = np.array([float(base_row["centre_shift_px"]) for base_row in base_rows])
    return TwinColumns(base_rows, shifts_px, *compute_hit1(cell_twins))


def build_shift_bins(cell, columns, bootstrap):
    """hit@1 without and with the oracle centre, and the loss, in each bin
    of the shift of the centre."""
    bins = []
    for low, high in zip(SHIFT_BINS_PX[:-1], SHIFT_BINS_PX[1:]):
        is_in_bin = (columns.shifts_px >= low) & (columns.shifts_px < high)
        bin_cell = dict(cell, from_px=low, below_px=high if math.isfinite(high) else None,
                        copies=int(is_in_bin.sum()))
        if is_in_bin.any():
            bin_rows = [row for row, should_keep in zip(columns.base_rows, is_in_bin)
                        if should_keep]
            bin_cell.update(hit1=float(columns.hit1_base[is_in_bin].mean()),
                            hit1_oracle=float(columns.hit1_oracle[is_in_bin].mean()),
                            loss=bootstrap.compute_mean_interval(
                                columns.hit1_oracle[is_in_bin] - columns.hit1_base[is_in_bin],
                                bin_rows))
        bins.append(bin_cell)
    return bins


def estimate_slope(points, rows, bootstrap):
    """The least-squares slope of y on x, `points` = (x, y), with its
    cluster bootstrap interval by the fingers of `rows`."""
    x, y = np.asarray(points[0], float), np.asarray(points[1], float)
    finger_index_array = stats.find_finger_indices(rows, bootstrap.fingers)
    by_finger = [np.bincount(finger_index_array, weights=weights,
                             minlength=len(bootstrap.fingers))
                 for weights in (np.ones(len(x)), x, y, x * x, x * y)]
    point_slope = float(_fit_slope(SlopeSums(*(sums.sum() for sums in by_finger))))
    # a draw whose shifts are all equal has no slope: NaN, left out of the
    # percentiles and counted
    bootstrap_slopes = _fit_slope(SlopeSums(*(sums[bootstrap.draws].sum(1) for sums in by_finger)))
    low, high = _compute_finite_interval(bootstrap_slopes)
    return {"slope": None if math.isnan(point_slope) else point_slope, "lo": low, "hi": high,
            "draws_without_slope": int(np.isnan(bootstrap_slopes).sum()), "boot": bootstrap_slopes}


def _fit_slope(sums):
    denominator = sums.count * sums.sum_x_squared - sums.sum_x * sums.sum_x
    return np.where(denominator > 0, (sums.count * sums.sum_xy - sums.sum_x * sums.sum_y)
                    / np.where(denominator > 0, denominator, 1.0), np.nan)


def _compute_finite_interval(values):
    """The 2.5 and 97.5 percentiles of the finite draws; None when none is."""
    finite = values[np.isfinite(values)]
    if not len(finite):
        return None, None
    return (float(np.percentile(finite, INTERVAL_LOW_PERCENT)),
            float(np.percentile(finite, INTERVAL_HIGH_PERCENT)))


def compare_slopes(slopes, variants):
    """For each region and extractor: the slope of around_centre minus that
    of each other angle."""
    rows = []
    for region, extractor, other in itertools.product(
            sorted({variant[0] for variant in variants}), templates.EXTRACTORS, OTHER_ANGLES):
        around_centre_fit = slopes.get((region, "around_centre", extractor))
        other_fit = slopes.get((region, other, extractor))
        if not _has_both_slopes(around_centre_fit, other_fit):
            continue
        low, high = _compute_finite_interval(around_centre_fit["boot"] - other_fit["boot"])
        rows.append(
            {"region": region, "extractor": extractor, "around_centre_minus": other,
             "difference": around_centre_fit["slope"] - other_fit["slope"], "lo": low,
             "hi": high,
             "around_centre_loses_more": around_centre_fit["slope"] > other_fit["slope"]})
    return rows


def _has_both_slopes(around_centre_fit, other_fit):
    return (around_centre_fit is not None and other_fit is not None
            and around_centre_fit["slope"] is not None and other_fit["slope"] is not None)
