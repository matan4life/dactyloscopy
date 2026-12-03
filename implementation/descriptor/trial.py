"""One trial of E1 (`experiments/E1-known-transforms.toml`): a copy of an
impression, a variant of the descriptor and a centre of b, measured against
the identity copy of the same permutation. Also the reading and the tables
of the trial rows.

P1 and P2 compare the anchor lists of a copy with those of the identity copy
of the same permutation. A difference is allowed when a minutia lies within
EPS of a region boundary, when a tolerance or two scores of the matching lie
within EPS, or, for P1 and `around_centre`, when two anchor pairs with score
sums within EPS swap. Each allowed case is counted.

`run_trials` runs in a worker of the pool; the parent fills `JOB` first.
"""
import csv
import gzip
import itertools
import json
import math
import os
from typing import Callable, NamedTuple

import numpy as np

from implementation.common import corpus, rigid, runfiles, stats
from implementation.descriptor import descriptor, perturb
from implementation.extraction import extraction, templates

EPSILON = 1e-9
JOB = {}

QUARTER_TURN_DEG = 90.0
HALF_TURN_DEG = 180.0
# the counts of a trial row over its true anchor pairs
_COUNT_NAMES = ("true_exact", "exempt", "correct_sum", "correct_max", "bound_sum", "present_sum",
                "over_bound", "bound_ne_present", "scale_violations", "scale_present_fail")
_NO_ANCHOR_CHECK = (0, 0, 0)    # P2 (differ, allowed, failed) of a trial without P2


class Levels(NamedTuple):
    """The record of step 1 of E1, its path and its sha256."""
    path: str
    sha256: str
    record: dict


class TrialSetting(NamedTuple):
    """Impression a under one variant of the descriptor: what P1 and P2
    compare a copy with."""
    minutiae_a: rigid.Minutiae
    description_a: dict
    variant: tuple          # (region, angle)
    parameters: tuple       # (square_side_px, distance_tolerance_px, angle_tolerance_deg)


class TrialOptions(NamedTuple):
    """The match_ratio threshold of a trial, the centre of b (None: the
    centre that b gives), and the scale of the copy (None: not scaled)."""
    threshold: float
    centre_b: object = None
    scale: object = None


class _Trial(NamedTuple):
    """One trial: a copy of `JOB["copies"]`, the index of the variant, the
    setting, and whether b takes the oracle centre."""
    copy: dict
    variant_index: int
    setting: TrialSetting
    is_oracle: bool


class _Pairing(NamedTuple):
    """How a copy b maps onto impression a."""
    region_indices_a: dict      # full-list index -> region index
    region_indices_b: dict
    source: np.ndarray          # for each minutia of b, its minutia in a, or -1
    copy_of: dict               # for each minutia of a that b keeps, its index in b


class _TrueAnchorContext(NamedTuple):
    """What each true anchor pair of one trial is measured with."""
    descriptions: tuple         # (description_a, description_b)
    pairing: _Pairing
    out: dict                   # the output of `descriptor.compare`
    tolerances: descriptor.Tolerances
    scale: object               # the scale of the copy, or None
    match_anchor_pair: Callable     # (i, j) -> the output of `descriptor.match`


def read_levels(context):
    """The record of step 1 of E1 on the subset of the runfiles.RunContext
    `context`, checked against its declaration."""
    path = os.path.join(
        runfiles.locate_output_dir(context.derived_root, "e1-levels", context.subset_id),
        "record.json")
    sha256 = corpus.compute_sha256(path)
    with open(path, encoding="utf-8") as file:
        record = json.load(file)
    check_levels(context.declaration, record, sha256)
    return Levels(path, sha256, record)


def read_e0(context):
    """The frozen E0 run that the declaration of `context` names."""
    e0 = runfiles.read_ground_truth(context.derived_root, context.subset_id)
    if e0["record_sha256"] != context.declaration["levels"]["e0_record_sha256"]:
        raise ValueError("the E0 record is not the one the declaration names")
    return e0


def collect_code_provenance(repo_root, scope):
    """The code block of a record, with the sha256 of the modules of the
    runfiles.CodeScope `scope`, the descriptor kernel and the serial
    variable, and whether the code is provisional."""
    code, is_provisional = extraction.read_provenance()
    code["modules"] = runfiles.hash_modules(repo_root, scope.modules)
    code["descriptor_kernel"] = descriptor.collect_kernel_provenance()
    code["serial_var"] = scope.serial_variable
    return code, is_provisional


def check_levels(declaration, levels_record, levels_sha256):
    """The levels of the declaration must be those of the record it names."""
    levels = declaration["levels"]
    if levels_sha256 != levels["record_sha256"]:
        raise ValueError("the levels record digests to %s, the declaration says %s"
                         % (levels_sha256, levels["record_sha256"]))
    for key, value in _read_expected_levels(levels_record["levels"]).items():
        if levels[key] != value:
            raise ValueError("levels.%s: the declaration says %r, the record %r"
                             % (key, levels[key], value))


def _read_expected_levels(recorded):
    """The levels that the declaration must copy from the record."""
    return {"sigma_pos_px": recorded["sigma_pos_px"],
            "sigma_dir_deg": recorded["sigma_dir_deg"],
            "u": {extractor: value["median"] for extractor, value in recorded["u"].items()},
            "overlap_share_q50": recorded["overlap_share"]["q50"],
            "overlap_share_q10": recorded["overlap_share"]["q10"], "rotation_abs_deg": {
                key: recorded["rotation_abs_deg"][key] for key in ("median", "p95", "max")}}


def describe_impressions(images, variants, square_side_px):
    """The description of a in each variant, and its centre in the first
    variant, for each impression of `images` and each extractor."""
    descriptions_a, centres = {}, {}
    for name, extractor in itertools.product(images, templates.EXTRACTORS):
        for variant_index, (region, angle) in enumerate(variants):
            descriptions_a[(name, extractor, variant_index)] = descriptor.describe(
                images[name][extractor]["all"], region, angle, square_side_px)
        centres[(name, extractor)] = descriptions_a[(name, extractor, 0)]["centre"]
    return descriptions_a, centres


def read_descriptor_parameters(declaration):
    declared = declaration["descriptor"]
    return (float(declared["square_side_px"]), float(declared["distance_tolerance_px"]),
            float(declared["angle_tolerance_deg"]))


def run_trials(task):
    """Every trial of one impression and extractor."""
    name_a, extractor = task
    threshold = JOB["threshold"]
    rows, true_rows = [], []
    identity_lists = {}
    for one_trial in _list_trials(name_a, extractor):
        row, trial_true_rows, lists = _measure_trial(one_trial, threshold)
        checks = _check_trial(one_trial, lists, identity_lists)
        row.update({**_describe_trial(one_trial, task, row.pop("centre_b")), **checks})
        rows.append(row)
        true_rows.append(trial_true_rows)
    return rows, true_rows


def _list_trials(name_a, extractor):
    """Each trial of one impression and extractor, in the order of the rows:
    copy, then variant, then the centre of b."""
    minutiae_a = JOB["images"][name_a][extractor]["all"]
    for copy in JOB["copies"][(name_a, extractor)]:
        for variant_index, variant in enumerate(JOB["variants"]):
            setting = TrialSetting(minutiae_a,
                                   JOB["describe_a"][(name_a, extractor, variant_index)],
                                   variant, JOB["params"])
            yield from (_Trial(copy, variant_index, setting, is_oracle)
                        for is_oracle in _list_oracle_flags(copy))


def _list_oracle_flags(copy):
    return (False, True) if copy["condition"] in perturb.ORACLE else (False,)


def _measure_trial(one_trial, threshold):
    copy, setting = one_trial.copy, one_trial.setting
    centre_b = copy["oracle"] if one_trial.is_oracle else None
    scale = copy["value"] if copy["condition"] == "scale" else None
    return measure(setting, perturb.Copy(copy["b"], copy["source"]),
                   TrialOptions(threshold, centre_b, scale))


def _check_trial(one_trial, lists, identity_lists):
    """P1 for a translation, P2 where it applies. The lists of an identity
    copy go to `identity_lists`, by variant, for the copies after it."""
    copy, setting = one_trial.copy, one_trial.setting
    if copy["condition"] == "identity":
        identity_lists[one_trial.variant_index] = lists
        return _build_checks("", _NO_ANCHOR_CHECK)
    if copy["condition"] == "translation":
        return _build_checks(check_list(identity_lists[one_trial.variant_index], lists, setting),
                             _NO_ANCHOR_CHECK)
    if is_p2_applicable(copy["condition"], copy["value"], setting.variant):
        return _build_checks("", check_anchors(identity_lists[one_trial.variant_index], lists,
                                               setting))
    return _build_checks("", _NO_ANCHOR_CHECK)


def _build_checks(list_check, anchor_check):
    """The check fields of a trial row: P1, then P2 as (differ, allowed, failed)."""
    differ, allowed, failed = anchor_check
    return {"list_check": list_check, "anchors_differ": differ, "anchors_allowed": allowed,
            "anchors_failed": failed}


def _describe_trial(one_trial, task, centre_b):
    """The fields that name a trial, and the shift of the centre of b from
    the oracle centre."""
    name_a, extractor = task
    copy, (region, angle) = one_trial.copy, one_trial.setting.variant
    return {"impression": name_a, "finger": corpus.parse_finger(name_a), "extractor": extractor,
            "condition": copy["condition"], "level": copy["level"],
            "value": json.dumps(copy["value"]), "repeat": copy["repeat"],
            "oracle": one_trial.is_oracle, "region": region, "angle": angle,
            "centre_shift_px": float(np.hypot(*(np.asarray(centre_b) - copy["oracle"])))}


def measure(setting, copy, options):
    """One trial of one variant, the TrialSetting `setting`, on the
    perturb.Copy b `copy` under the TrialOptions `options`: the row counts,
    the rows of the true anchor pairs, and what P1 and P2 compare."""
    region, angle = setting.variant
    square_side_px, distance_tolerance_px, angle_tolerance_deg = setting.parameters
    out = descriptor.compare(setting.minutiae_a, copy.minutiae, region, angle, square_side_px,
                             distance_tolerance_px, angle_tolerance_deg,
                             centre_b=options.centre_b)
    description_b = descriptor.describe(copy.minutiae, region, angle, square_side_px,
                                        centre=options.centre_b)
    pairing = _pair_regions(setting.description_a, description_b, copy.source)
    # step 8 of docs/descriptor.md: a region with fewer than 2 minutiae
    # gives no anchor pairs, so the trial has no true anchor pair
    true_anchor_pairs = _find_true_anchor_pairs(pairing) if out["anchor_pairs_defined"] else []
    context = _TrueAnchorContext(
        (setting.description_a, description_b), pairing, out,
        descriptor.Tolerances(distance_tolerance_px,
                              angle_tolerance_deg * descriptor.RADIANS_PER_DEGREE),
        options.scale, _make_anchor_matcher(setting, copy.minutiae, options.centre_b))
    rows, counts = _measure_true_anchor_pairs(context, true_anchor_pairs)
    row = {**_summarise_trial(context, len(true_anchor_pairs), options.threshold), **counts}
    return row, rows, _build_lists(out, description_b, copy.minutiae)


def _make_anchor_matcher(setting, minutiae_b, centre_b):
    """(i, j) -> the output of `descriptor.match` for the anchor pair (i, j)
    of the TrialSetting and the copy b."""
    region, angle = setting.variant
    square_side_px, distance_tolerance_px, angle_tolerance_deg = setting.parameters
    return lambda i, j: descriptor.match(
        setting.minutiae_a, minutiae_b, i, j, region, angle, square_side_px,
        distance_tolerance_px, angle_tolerance_deg, centre_b=centre_b)


def _build_lists(out, description_b, minutiae_b):
    """What P1 and P2 compare: the anchor lists of the copy b."""
    return {"anchor_a": out["anchor_a"], "anchor_b": out["anchor_b"],
            "match_ratio": out["match_ratio"], "score_sum": out["score_sum"],
            "db": description_b, "b": minutiae_b, "centre_b": out["centre_b"]}


def _pair_regions(description_a, description_b, source):
    source = np.asarray(source, int)
    return _Pairing(_map_region_indices(description_a["region_minutiae"]),
                    _map_region_indices(description_b["region_minutiae"]), source,
                    {int(i): j for j, i in enumerate(source) if i >= 0})


def _map_region_indices(region_minutiae):
    return {int(i): region_index for region_index, i in enumerate(region_minutiae)}


def _find_true_anchor_pairs(pairing):
    """(i, copy of i) for each region minutia i of a whose copy lies in the
    region of b."""
    return [(i, pairing.copy_of[i]) for i in pairing.region_indices_a
            if _is_copied_into_region(pairing, i)]


def _is_copied_into_region(pairing, i):
    return i in pairing.copy_of and pairing.copy_of[i] in pairing.region_indices_b


def _summarise_trial(context, n_true_anchor_pairs, threshold):
    """The fields of a trial row before its counts."""
    out, pairing = context.out, context.pairing
    is_true = (pairing.source[out["anchor_b"]] == out["anchor_a"] if len(out["anchor_a"])
               else np.zeros(0, bool))
    return {"n_a": len(pairing.region_indices_a), "n_b": len(pairing.region_indices_b),
            "G": n_true_anchor_pairs,
            "rank": int(np.argmax(is_true)) + 1 if is_true.any() else None,
            "anchor_pairs_defined": bool(out["anchor_pairs_defined"]),
            **_measure_wrong_shares(out["match_ratio"], ~is_true, threshold),
            "centre_b": out["centre_b"]}


def _measure_wrong_shares(match_ratio, is_wrong, threshold):
    """The shares of the wrong anchor pairs at or above the threshold, and
    at 1; None without a wrong anchor pair."""
    if not is_wrong.any():
        return {"wrong_share_threshold": None, "wrong_share_one": None}
    return {"wrong_share_threshold": float(np.mean(match_ratio[is_wrong] >= threshold)),
            "wrong_share_one": float(np.mean(match_ratio[is_wrong] == 1.0))}


def _measure_true_anchor_pairs(context, true_anchor_pairs):
    """The row of each true anchor pair, in order, and their counts."""
    output_index_of = {(int(i), int(j)): output_index for output_index, (i, j)
                       in enumerate(zip(context.out["anchor_a"], context.out["anchor_b"]))}
    counts = dict.fromkeys(_COUNT_NAMES, 0)
    rows = []
    for anchor_pair in sorted(true_anchor_pairs):
        row, row_counts = _measure_true_anchor_pair(context, anchor_pair,
                                                    output_index_of[anchor_pair])
        _add_counts(counts, row, row_counts)
        rows.append(row)
    return rows, counts


def _measure_true_anchor_pair(context, anchor_pair, output_index):
    """The row of one true anchor pair, and its counts that the row does not
    hold."""
    i, j = anchor_pair
    region_i = context.pairing.region_indices_a[i]
    present = _list_present_neighbours(context.pairing, i)
    bound, n_present_fail = _measure_bound(
        context, (region_i, context.pairing.region_indices_b[j]), present)
    correct = [(neighbour_a, neighbour_b)
               for neighbour_a, neighbour_b, _ in context.match_anchor_pair(i, j)
               if context.pairing.source[neighbour_b] == neighbour_a]
    match_ratio = context.out["match_ratio"][output_index]
    score_sum = context.out["score_sum"][output_index]
    row = {"anchor_a": i, "anchor_b": j, "match_ratio": float(match_ratio),
           "score_sum": float(score_sum), "correct": len(correct), "bound": bound,
           "present": len(present), "exempt": _is_exempt(context, region_i)}
    row_counts = {"true_exact": bool(match_ratio == 1.0 and score_sum == 0.0),
                  "scale_present_fail": n_present_fail,
                  "scale_violations": _count_scale_violations(context, region_i, correct)}
    return row, row_counts


def _list_present_neighbours(pairing, i):
    """(k, copy of k) for each other region minutia k of a whose copy lies
    in the region of b."""
    return [(neighbour_a, pairing.copy_of[neighbour_a]) for neighbour_a in pairing.region_indices_a
            if neighbour_a != i and _is_copied_into_region(pairing, neighbour_a)]


def _measure_bound(context, region_pair, present):
    """The bound of a true anchor pair, region indices (i, j): its present
    neighbour pairs within both tolerances; and, for a scale copy, those
    outside the distance tolerance."""
    if not present:
        return 0, 0
    (description_a, description_b), pairing = context.descriptions, context.pairing
    region_i, region_j = region_pair
    present_region_a = np.array([pairing.region_indices_a[neighbour_a]
                                 for neighbour_a, _ in present])
    present_region_b = np.array([pairing.region_indices_b[neighbour_b]
                                 for _, neighbour_b in present])
    distance_difference_px = np.abs(description_a["distances"][region_i, present_region_a]
                                    - description_b["distances"][region_j, present_region_b])
    unturned_difference_rad = np.abs(description_a["angles"][region_i, present_region_a]
                                     - description_b["angles"][region_j, present_region_b])
    angle_difference_rad = descriptor.compute_turned_difference(unturned_difference_rad)
    bound = int(np.sum(descriptor.is_compatible(distance_difference_px, angle_difference_rad,
                                                context.tolerances)))
    if context.scale is None:
        return bound, 0
    return bound, int(np.sum(distance_difference_px > context.tolerances.distance_px))


def _count_scale_violations(context, region_i, correct):
    """The correct matches whose distance in a, scaled by |s - 1|, exceeds
    the distance tolerance by more than EPS; 0 for a copy that is not a
    scale."""
    if context.scale is None:
        return 0
    distances_a, region_indices_a = (context.descriptions[0]["distances"],
                                     context.pairing.region_indices_a)
    return sum(1 for neighbour_a, _ in correct
               if abs(context.scale - 1.0) * distances_a[region_i, region_indices_a[neighbour_a]]
               > context.tolerances.distance_px + EPSILON)


def _is_exempt(context, region_i):
    """Does an angle from region minutia i of a to another not exist?"""
    others = [region_index for region_index in range(len(context.pairing.region_indices_a))
              if region_index != region_i]
    return (bool(np.any(np.isnan(context.descriptions[0]["angles"][region_i, others])))
            if others else False)


def _add_counts(counts, row, row_counts):
    counts["true_exact"] += row_counts["true_exact"]
    counts["exempt"] += row["exempt"]
    counts["correct_sum"] += row["correct"]
    counts["correct_max"] = max(counts["correct_max"], row["correct"])
    counts["bound_sum"] += row["bound"]
    counts["present_sum"] += row["present"]
    counts["over_bound"] += row["correct"] > row["bound"]
    counts["bound_ne_present"] += row["bound"] != row["present"]
    counts["scale_violations"] += row_counts["scale_violations"]
    counts["scale_present_fail"] += row_counts["scale_present_fail"]


def check_list(identity_lists, copy_lists, setting):
    """P1: 'equal', 'swap', 'boundary' or 'failed'."""
    is_exact = setting.variant[1] != "around_centre"
    if _has_same_order(identity_lists, copy_lists):
        if is_exact and np.array_equal(identity_lists["score_sum"], copy_lists["score_sum"]):
            return "equal"
        if not is_exact and _has_close_score_sums(identity_lists, copy_lists):
            return "equal"
    if not is_exact and _is_swap(identity_lists, copy_lists):
        return "swap"
    return "boundary" if _has_boundary_minutia(identity_lists, copy_lists, setting) else "failed"


def _has_same_order(identity_lists, copy_lists):
    return (np.array_equal(identity_lists["anchor_a"], copy_lists["anchor_a"])
            and np.array_equal(identity_lists["anchor_b"], copy_lists["anchor_b"])
            and np.array_equal(identity_lists["match_ratio"], copy_lists["match_ratio"]))


def _has_close_score_sums(identity_lists, copy_lists):
    return np.all(np.abs(identity_lists["score_sum"] - copy_lists["score_sum"]) <= EPSILON)


def _is_swap(identity_lists, copy_lists):
    """The same anchor pairs with the same match ratios, and score sums
    within EPS: anchor pairs with close score sums swapped."""
    identity_table, copy_table = _build_score_table(identity_lists), _build_score_table(copy_lists)
    return identity_table.keys() == copy_table.keys() and all(
        identity_table[anchor_pair][0] == copy_table[anchor_pair][0]
        and abs(identity_table[anchor_pair][1] - copy_table[anchor_pair][1]) <= EPSILON
        for anchor_pair in identity_table)


def _build_score_table(lists):
    return {(int(i), int(j)): (match_ratio, score_sum) for i, j, match_ratio, score_sum in
            zip(lists["anchor_a"], lists["anchor_b"], lists["match_ratio"], lists["score_sum"])}


def _has_boundary_minutia(identity_lists, copy_lists, setting):
    """Does a minutia of a, of the identity copy or of the copy lie within
    EPS of the boundary of its region?"""
    region, square_side_px = setting.variant[0], setting.parameters[0]
    impressions = ((setting.minutiae_a, setting.description_a["centre"]),
                   (identity_lists["b"], identity_lists["centre_b"]),
                   (copy_lists["b"], copy_lists["centre_b"]))
    return min(measure_boundary_gap(impression, region, square_side_px)
               for impression in impressions) <= EPSILON


def check_anchors(identity_lists, copy_lists, setting):
    """P2: (differ, allowed, failed) over the anchor pairs whose match_ratio
    is not the same in the two lists."""
    differ = _list_ratio_differences(identity_lists, copy_lists)
    if not differ:
        return 0, 0, 0
    if _has_boundary_minutia(identity_lists, copy_lists, setting):
        return len(differ), len(differ), 0
    allowed = sum(1 for anchor_pair in differ
                  if any(is_near_edge((setting.description_a, lists["db"]), anchor_pair,
                                      setting.parameters)
                         for lists in (identity_lists, copy_lists)))
    return len(differ), allowed, len(differ) - allowed


def _list_ratio_differences(identity_lists, copy_lists):
    """The anchor pairs whose match_ratio differs, or that one list lacks."""
    identity_table, copy_table = _build_ratio_table(identity_lists), _build_ratio_table(copy_lists)
    return [anchor_pair for anchor_pair in sorted(set(identity_table) | set(copy_table))
            if identity_table.get(anchor_pair) != copy_table.get(anchor_pair)]


def _build_ratio_table(lists):
    return {(int(i), int(j)): match_ratio for i, j, match_ratio in
            zip(lists["anchor_a"], lists["anchor_b"], lists["match_ratio"])}


def is_near_edge(descriptions, anchor_pair, parameters):
    """True when a difference of anchor pair (i, j) of the two descriptions
    lies within EPS of a tolerance, or two compatible scores of one row or
    one column lie within EPS of each other."""
    region_indices_a, region_indices_b = (_map_region_indices(description["region_minutiae"])
                                          for description in descriptions)
    i, j = anchor_pair
    if i not in region_indices_a or j not in region_indices_b:
        return False
    _, distance_tolerance_px, angle_tolerance_deg = parameters
    tolerances = descriptor.Tolerances(distance_tolerance_px,
                                       angle_tolerance_deg * descriptor.RADIANS_PER_DEGREE)
    differences = _compute_differences(descriptions, (region_indices_a[i], region_indices_b[j]))
    return _is_near_tolerance(differences, tolerances) or _has_close_scores(differences,
                                                                            tolerances)


def _compute_differences(descriptions, region_pair):
    """Distance and turned angle differences between the neighbours of
    anchor i in a (rows) and of anchor j in b (columns), region indices, as
    step 5 computes them."""
    description_a, description_b = descriptions
    region_i, region_j = region_pair
    neighbours_a = np.array([region_index for region_index in range(
        len(description_a["region_minutiae"])) if region_index != region_i], int)
    neighbours_b = np.array([region_index for region_index in range(
        len(description_b["region_minutiae"])) if region_index != region_j], int)
    distance_difference_px = np.abs(description_a["distances"][region_i, neighbours_a][:, None]
                                    - description_b["distances"][region_j, neighbours_b][None, :])
    unturned_difference_rad = np.abs(description_a["angles"][region_i, neighbours_a][:, None]
                                     - description_b["angles"][region_j, neighbours_b][None, :])
    return distance_difference_px, descriptor.compute_turned_difference(unturned_difference_rad)


def _is_near_tolerance(differences, tolerances):
    distance_difference_px, angle_difference_rad = differences
    return bool(np.any(np.abs(distance_difference_px - tolerances.distance_px) <= EPSILON)
                or np.any(np.abs(angle_difference_rad - tolerances.angle_rad) <= EPSILON))


def _has_close_scores(differences, tolerances):
    """Do two compatible scores of one row or one column lie within EPS?"""
    distance_difference_px, angle_difference_rad = differences
    neighbour_score = np.where(
        descriptor.is_compatible(distance_difference_px, angle_difference_rad, tolerances),
        descriptor.compute_neighbour_score(distance_difference_px, angle_difference_rad,
                                           tolerances), np.nan)
    return any(_has_close_finite_scores(line)
               for score_matrix in (neighbour_score, neighbour_score.T) for line in score_matrix)


def _has_close_finite_scores(line):
    finite_scores = np.sort(line[np.isfinite(line)])
    return len(finite_scores) > 1 and np.any(np.diff(finite_scores) <= EPSILON)


def measure_boundary_gap(impression, region, square_side_px):
    """The smallest distance of a minutia of `impression` (minutiae,
    centre) to the boundary of its region."""
    minutiae, centre = impression
    if not len(minutiae.directions):
        return math.inf
    offsets_px = np.asarray(minutiae.positions, float) - np.asarray(centre, float)
    if region == "square":
        return float(np.min(np.abs(np.max(np.abs(offsets_px), 1) - square_side_px / 2.0)))
    return float(np.min(np.abs(np.hypot(offsets_px[:, 0], offsets_px[:, 1])
                               - square_side_px / math.sqrt(math.pi))))


def is_p2_applicable(condition, value, variant):
    """P2, and the part of P3 that is P2: the disk with a rotation-free
    angle at every rotation; the square with one at 90 and 180 degrees."""
    region, angle = variant
    if condition != "rotation" or angle == "from_x_axis":
        return False
    return region == "disk" or value in (QUARTER_TURN_DEG, HALF_TURN_DEG)


def pair_oracle_rows(trials, conditions):
    """The E1 trials of `conditions` as (base, oracle) rows of one copy,
    variant and centre."""
    base = {_build_copy_key(row): row for row in trials
            if row["condition"] in conditions and not row["oracle"]}
    oracle = {_build_copy_key(row): row for row in trials
              if row["condition"] in conditions and row["oracle"]}
    if base.keys() != oracle.keys():
        raise ValueError("a copy lacks its oracle twin")
    return [(base[copy_key], oracle[copy_key]) for copy_key in sorted(base)]


def _build_copy_key(row):
    return (row["impression"], row["extractor"], row["condition"], row["level"], row["repeat"],
            row["region"], row["angle"])


def compute_hit_at_1(row):
    return 1.0 if row["rank"] == 1 else 0.0


def build_hit_table(rows, bootstrap, rank_cutoffs):
    """hit@K, with its interval in the stats.FingerBootstrap `bootstrap`,
    and chance@K at each rank cutoff."""
    if not rows:
        return {"pairs": 0}
    cell = {"pairs": len(rows), "share_G0": float(np.mean([row["G"] == 0 for row in rows])),
            "hit": {}, "chance": {}}
    for rank_cutoff in rank_cutoffs:
        hits = stats.compute_hits(rows, rank_cutoff)
        cell["hit"][str(rank_cutoff)] = bootstrap.compute_mean_interval(hits, rows)
        cell["chance"][str(rank_cutoff)] = float(stats.compute_chances(rows, rank_cutoff).mean())
    return cell


def read_trials(path):
    with gzip.open(path, "rt", encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    for row in rows:
        row["rank"] = int(row["rank"]) if row["rank"] else None
        for column in ("n_a", "n_b", "G"):
            row[column] = int(row[column])
        row["oracle"] = row["oracle"] == "True"
    return rows


def compute_s_d(levels_record):
    """s_d = sqrt(2) x sigma_pos_px of the levels record."""
    return math.sqrt(2.0) * float(levels_record["levels"]["sigma_pos_px"])
