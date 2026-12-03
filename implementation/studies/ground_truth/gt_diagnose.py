"""Diagnostics of an E0 run. They decide nothing; they show what the owner
needs to decide.

1. Every pair above the stability limit: its state in the main run and in
   the run where its transform moved most, the extractor each transform
   came from, the best transform of each extractor with its count against
   k_min, and the exclusive support of each extractor's best transform
   against the other, on both extractors.
2. Overlays: each unstable pair under both transforms, side by side; every
   pair of the impressions that had no ground truth in attempt 2.
3. True pairs by position only, against the rule of the run (with the
   direction check): the counts and the contamination by position only, with
   the same draws as the run.
4. Image agreement: the band-passed correlation of the moved image a with
   image b over the overlap zone, as in the pilot. For each unstable pair,
   its main transform against its other transform. For every pair of the
   main run, its transform against the same transform moved by one ridge
   period across the ridges, both ways.
5. Strong alternatives: for each edge flagged in some run and not in the
   main run, the nearest strong hypothesis against it, in ridge periods.
6. Against attempt 3, where one is named for the subset: for each pair where
   the image agreed better with the other transform than with the main one,
   whether this run's ground truth is near the image's choice or near the
   main transform of attempt 3, and its tercile by N*.
7. The unstable pairs and impressions in ridge periods: how far apart the two
   runs farthest apart put them, over the ridge period of the overlap zone.
8. The selection: from all pairs to the main set, with the reason each pair
   leaves, and where each unstable pair is.
9. k_min on subsets of SUBSAMPLE_FINGERS fingers drawn from the subset, at
   the tolerance and alpha of the main run, when the subset has more fingers.

Outputs go to `derived/recs/diagnose/<subset>/`.
"""
import itertools
import os
from typing import NamedTuple

import numpy as np
from PIL import Image, ImageDraw

from collections import Counter

from implementation.alignment import alignment, pixels, transforms
from implementation.common import corpus, declarations, runfiles
from implementation.extraction import templates
from implementation.studies.ground_truth import ground_truth
from implementation.common import rigid
from implementation.studies.ground_truth import gt_audit

FORMERLY_ISOLATED = {"fvc2002/DB1_B": ("101_5.tif", "103_8.tif", "109_6.tif")}
# the outputs of attempt 3 (declaration version 3), whose image verdicts point 6 reads
ATTEMPT_3 = {"fvc2002/DB1_B": "fvc2002_DB1_B.attempt-3"}
MARGIN = 0.05    # diagnostic convention: a smaller gap in correlation is no difference
SUBSAMPLE_FINGERS = 10   # as many fingers as fvc2002/DB1_B has
SUBSAMPLE_DRAWS = 1000   # diagnostic convention
BELOW_ONE_PERIOD = 0.75  # the edges of the bins of a gap in ridge periods
ABOVE_ONE_PERIOD = 1.25
BELOW_TWO_PERIODS = 1.75
ABOVE_TWO_PERIODS = 2.25
PANEL_GAP_PX = 12
SEPARATOR_START_PX = 4   # the black bar inside the gap between two panels
SEPARATOR_END_PX = 7
CENTRAL_95_LOW_PERCENTILE = 2.5
CENTRAL_95_HIGH_PERCENTILE = 97.5
IMAGE_SUFFIX_CHARACTERS = 4   # ".tif"
# each bin of a gap in ridge periods with its upper edge, then the last bin
PERIOD_BINS = (("below 0.75", BELOW_ONE_PERIOD), ("0.75 to 1.25", ABOVE_ONE_PERIOD),
               ("1.25 to 1.75", BELOW_TWO_PERIODS), ("1.75 to 2.25", ABOVE_TWO_PERIODS))
LAST_PERIOD_BIN = "above 2.25"
# the pairs (one, other) of the exclusive support of point 1
EXTRACTORS_AGAINST = (("iso-extract", "mindtct"), ("mindtct", "iso-extract"))
NEAR_THE_IMAGE = ("the image's choice", "both")


class Diagnosis(NamedTuple):
    """What the diagnostics read: the gray images as float64, the templates
    of the images, the outputs of the E0 run, and the index of each pair
    (name_a, name_b) in its pair records."""
    gray: dict
    images: dict
    loaded_run: dict
    index: dict


class _Request(NamedTuple):
    """The subset of the diagnostics, where they read, and the declaration."""
    subset_id: str
    derived_root: str
    declaration: dict
    declaration_file: dict


class _OverlaySources(NamedTuple):
    """The gray images, the template directories, and the directory of the
    overlays."""
    gray: dict
    directories: dict
    directory: str


class _Alternative(NamedTuple):
    """One edge flagged in a run of the grid, searched again at the
    tolerances of that run."""
    key: str
    pair: tuple
    searches: dict
    tolerances: dict


class _Attempt(NamedTuple):
    """The image verdicts of attempt 3, the key of its main run, its grid
    pairs, and the index of each pair in its main run."""
    verdicts: list
    main_key: str
    grid_pairs: dict
    index: dict


class _PositionOnly(NamedTuple):
    """The counts of point 3 at each tau: by position, by the rule of the
    run, and of chance, by extractor and tau key."""
    tau_levels: list
    true: dict
    rule: dict
    chance: dict


class _Spread(NamedTuple):
    """The inputs of the draws of point 9."""
    impostor_counts: dict           # by extractor: the count n of each impostor pair
    finger_indices_a: np.ndarray    # the finger of image a of each impostor pair
    finger_indices_b: np.ndarray
    n_fingers: int
    alpha: float


def run(repo_root, subset_id, derived_root):
    """Diagnose the E0 run of one subset. Returns the output directory and
    the record."""
    declaration, declaration_file = declarations.read(repo_root, ground_truth.DECLARATION)
    request = _Request(subset_id, derived_root, declaration, declaration_file)
    loaded_run = _read_run_outputs(derived_root, subset_id)
    subset_dir, names, directories = gt_audit.locate_images(repo_root, subset_id, derived_root)
    images = templates.load_images(directories, names)
    output_dir = runfiles.locate_output_dir(derived_root, "diagnose", subset_id)
    os.makedirs(os.path.join(output_dir, "overlays"), exist_ok=True)
    rows = explain_unstable_pairs(images, loaded_run)
    gray = {name: Image.open(os.path.join(subset_dir, name)).convert("L") for name in names}
    sources = _OverlaySources(gray, directories, os.path.join(output_dir, "overlays"))
    drawn = (_draw_unstable_overlays(sources, loaded_run, rows)
             + _draw_isolated_overlays(sources, loaded_run, subset_id))
    inputs = Diagnosis({name: np.asarray(gray[name], np.float64) for name in names}, images,
                       loaded_run, _index_pairs(loaded_run["pairs"]))
    record = _describe_unstable(request, inputs, rows)
    record.update(_measure_points(request, inputs, rows))
    record["overlays"] = drawn
    runfiles.write_json(os.path.join(output_dir, "diagnose.json"), record)
    return output_dir, record


def _read_run_outputs(derived_root, subset_id):
    """The record, the pairs, the true pairs and the grid pairs of the E0 run."""
    ground_truth_directory = runfiles.locate_output_dir(derived_root, "gt", subset_id)
    return {name.split(".")[0]: ground_truth.read_output(ground_truth_directory, name)
            for name in ("record.json", "pairs.json", "true_pairs.json", "grid_pairs.json")}


def _index_pairs(pair_records):
    """The index of each pair (name_a, name_b) in `pair_records`."""
    return {(pair_record["a"], pair_record["b"]): pair_index
            for pair_index, pair_record in enumerate(pair_records)}


def _find_main_key(loaded_run):
    """The key of the main run of the grid of the E0 run."""
    result = loaded_run["record"]["result"]
    return ground_truth.build_run_key(result["k"], result["alpha"])


def _describe_unstable(request, inputs, rows):
    """The head of the record: the provenance, the main run and point 1."""
    return {"record": {"kind": "E0 diagnostics", "provisional": True},
            "declaration": request.declaration_file, "dataset": {"id": request.subset_id},
            "ground_truth_record_sha256": corpus.compute_sha256(os.path.join(
                runfiles.locate_output_dir(request.derived_root, "gt", request.subset_id),
                "record.json")),
            "main_run": _find_main_key(inputs.loaded_run), "unstable": rows,
            "unstable_counts": {"pairs": len(rows),
                                "both_direct": sum(row["both_direct"] for row in rows),
                                "source_switched": sum(row["source_switched"] for row in rows),
                                "both_direct_and_source_switched": sum(
                                    row["both_direct"] and row["source_switched"]
                                    for row in rows)}}


def _measure_points(request, inputs, rows):
    """Points 3 to 9."""
    return {"position_only": measure_position_only(inputs.images, inputs.loaded_run,
                                                   request.declaration),
            "alternatives_vs_ridge": measure_alternatives_versus_ridge(inputs),
            "image_agreement": measure_image_agreement(inputs, rows),
            "versus_attempt_3": compare_with_attempt_3(inputs, request.derived_root,
                                                       request.subset_id),
            "unstable_in_periods": measure_unstable_in_periods(inputs),
            "selection": summarise_selection(inputs.loaded_run),
            "k_min_spread": measure_k_min_spread(inputs.images, inputs.loaded_run,
                                                 request.declaration)}


# ------------------------------------------------------------------ point 1
def explain_unstable_pairs(images, loaded_run):
    """Point 1: the pairs above the stability limit, and why."""
    index = _index_pairs(loaded_run["pairs"])
    return [_explain_unstable_pair(images, loaded_run, (item, index[(item["a"], item["b"])]))
            for item in loaded_run["record"]["result"]["stability"]["unstable_pairs"]
            if item["runs"]]


def _explain_unstable_pair(images, loaded_run, unstable):
    """The state of one unstable pair (item, pair index) in its two runs."""
    item, pair_index = unstable
    row = {"a": item["a"], "b": item["b"], "largest_px": item["largest_px"],
           "runs": {key: _explain_run(images, loaded_run, (key, pair_index))
                    for key in item["runs"]}}
    first_run, second_run = (row["runs"][key] for key in item["runs"])
    row["source_switched"] = first_run["edge_from"] != second_run["edge_from"]
    row["both_direct"] = first_run["provenance"] == second_run["provenance"] == "direct"
    return row


def _explain_run(images, loaded_run, run_pair):
    """The state of one pair in one run (key, pair index): its status, the
    source of its transform, the counts of each extractor against k_min,
    and how the best transforms of the two extractors compare."""
    key, pair_index = run_pair
    grid_pair = loaded_run["grid_pairs"][key][pair_index]
    grid_run = loaded_run["record"]["result"]["grid"][key]
    tolerances = transforms.build_tolerances(ground_truth.read_tolerances(grid_run["tolerance"]))
    best_transforms = {extractor: grid_pair["per_extractor"][extractor]["best_transform"]
                       for extractor in templates.EXTRACTORS}
    zone_positions = transforms.find_zone_positions(
        transforms.ImagePair(images, grid_pair["a"], grid_pair["b"]),
        tuple(grid_pair["transform"] or best_transforms["mindtct"]))
    entry = {
        "edge_status": grid_pair["edge_status"], "provenance": grid_pair["provenance"],
        "edge_from": grid_pair["edge_from"], "k_min": grid_run["k_min"], "per_extractor": {
            extractor: {field: grid_pair["per_extractor"][extractor][field]
                        for field in ("n_star", "n2", "class")}
            for extractor in templates.EXTRACTORS}}
    if all(best_transforms[extractor] for extractor in templates.EXTRACTORS):
        entry["extractors_apart_px"] = _measure_extractors_apart(best_transforms, zone_positions)
        entry["exclusive_support"] = _count_exclusive_support(images, grid_pair, tolerances)
    return entry


def _measure_extractors_apart(best_transforms, zone_positions):
    """The median displacement on the zone between the best transforms of the
    two extractors, or None without a zone."""
    displacements_px = rigid.measure_displacement(
        tuple(best_transforms["mindtct"]), tuple(best_transforms["iso-extract"]), zone_positions)
    return float(np.median(displacements_px)) if len(displacements_px) else None


def _count_exclusive_support(images, grid_pair, tolerances):
    """The exclusive support of the best transform of each extractor against
    that of the other, on each extractor."""
    name_a, name_b = grid_pair["a"], grid_pair["b"]
    best_transforms = {extractor: tuple(grid_pair["per_extractor"][extractor]["best_transform"])
                       for extractor in templates.EXTRACTORS}
    exclusive_support = {}
    for (one, other), extractor in itertools.product(EXTRACTORS_AGAINST, templates.EXTRACTORS):
        minutiae_a, minutiae_b = (images[name_a][extractor]["align"],
                                  images[name_b][extractor]["align"])
        exclusive_support["%s against %s, on %s" % (one, other, extractor)] = (
            rigid.count_exclusive(
                rigid.match(best_transforms[one], (minutiae_a, minutiae_b),
                            tolerances[extractor]),
                rigid.match(best_transforms[other], (minutiae_a, minutiae_b),
                            tolerances[extractor])))
    return exclusive_support


# ------------------------------------------------------------------ point 2
def _draw_unstable_overlays(sources, loaded_run, rows):
    """Each unstable pair under the transforms of its two runs, side by side."""
    index = _index_pairs(loaded_run["pairs"])
    drawn = []
    for row in rows:
        pair = (row["a"], row["b"])
        grid_pairs = [loaded_run["grid_pairs"][key][index[pair]] for key in row["runs"]]
        panels = [gt_audit.draw_overlay(_load_overlay_pair(sources, pair),
                                        _choose_panel_transform(row, key, grid_pair),
                                        _build_run_caption(row, key, grid_pair))
                  for key, grid_pair in zip(row["runs"], grid_pairs)]
        file_name = "unstable_%s__%s.png" % (row["a"][:-IMAGE_SUFFIX_CHARACTERS],
                                             row["b"][:-IMAGE_SUFFIX_CHARACTERS])
        _place_side_by_side(*panels).save(os.path.join(sources.directory, file_name))
        drawn.append({"reason": "unstable", "a": row["a"], "b": row["b"], "file": file_name})
    return drawn


def _load_overlay_pair(sources, pair):
    """The gray images and the mindtct minutiae of a pair."""
    name_a, name_b = pair
    return gt_audit.OverlayPair(
        sources.gray[name_a], sources.gray[name_b],
        *[gt_audit.read_mindtct_minutiae(sources.directories, name) for name in pair])


def _choose_panel_transform(row, key, grid_pair):
    """The transform of a pair in one run, or the best transform of the
    extractor it came from, mindtct when none."""
    return tuple(grid_pair["transform"] or grid_pair["per_extractor"][
        row["runs"][key]["edge_from"] or "mindtct"]["best_transform"])


def _build_run_caption(row, key, grid_pair):
    """The caption lines of the panel of an unstable pair in one run."""
    run_entry = row["runs"][key]
    return [
        "%s -> %s   run %s" % (row["a"], row["b"], key), "%s / %s, transform from %s" % (
            grid_pair["provenance"], grid_pair["edge_status"], grid_pair["edge_from"]),
        "   ".join("%s N* %d %s" % (extractor, entry["n_star"], entry["class"])
                   for extractor, entry in run_entry["per_extractor"].items())
        + "   k_min %s" % run_entry["k_min"]]


def _place_side_by_side(left, right):
    """Two panels side by side, with a black bar between them."""
    canvas = Image.new("RGB", (left.size[0] + right.size[0] + PANEL_GAP_PX,
                               max(left.size[1], right.size[1])), "white")
    canvas.paste(left, (0, 0))
    canvas.paste(right, (left.size[0] + PANEL_GAP_PX, 0))
    ImageDraw.Draw(canvas).rectangle([left.size[0] + SEPARATOR_START_PX, 0,
                                      left.size[0] + SEPARATOR_END_PX, canvas.size[1]],
                                     fill="black")
    return canvas


def _draw_isolated_overlays(sources, loaded_run, subset_id):
    """Every pair with a transform of the impressions that had no ground
    truth in attempt 2."""
    drawn = []
    for isolated_name, pair_record in _list_isolated_pairs(loaded_run, subset_id):
        pair = (pair_record["a"], pair_record["b"])
        caption = ["%s -> %s   formerly isolated: %s" % (*pair, isolated_name),
                   "%s / %s, transform from %s"
                   % (pair_record["provenance"], pair_record["edge_status"],
                      pair_record.get("edge_from")),
                   "   ".join("%s N* %d %s" % (extractor, entry["n_star"], entry["class"])
                              for extractor, entry in pair_record["per_extractor"].items())]
        file_name = "isolated_%s__%s.png" % (pair_record["a"][:-IMAGE_SUFFIX_CHARACTERS],
                                             pair_record["b"][:-IMAGE_SUFFIX_CHARACTERS])
        gt_audit.draw_overlay(_load_overlay_pair(sources, pair), tuple(pair_record["transform"]),
                              caption).save(os.path.join(sources.directory, file_name))
        drawn.append({"reason": "formerly isolated", "a": pair_record["a"],
                      "b": pair_record["b"], "file": file_name})
    return drawn


def _list_isolated_pairs(loaded_run, subset_id):
    """(isolated name, pair record) of each pair with a transform of each
    formerly isolated impression of the subset."""
    return [(isolated_name, pair_record)
            for isolated_name in FORMERLY_ISOLATED.get(subset_id, ())
            for pair_record in loaded_run["pairs"]
            if isolated_name in (pair_record["a"], pair_record["b"]) and pair_record["transform"]]


# ------------------------------------------------------------------ point 3
def measure_position_only(images, loaded_run, declaration):
    """Point 3: true pairs and contamination by position only, beside the
    rule of the run."""
    tolerances = transforms.build_tolerances(
        ground_truth.read_tolerances(loaded_run["record"]["result"]["tolerance"]))
    tau_levels = ground_truth.list_taus(ground_truth.find_position_tolerance(tolerances),
                                        declaration)
    position_only = _PositionOnly(tau_levels, _build_empty_counts(tau_levels),
                                  _build_empty_counts(tau_levels), _build_empty_counts(tau_levels))
    for drawn in ground_truth.draw_other_fingers(images, loaded_run["pairs"],
                                                 declaration["random"]["seed"]):
        _count_by_position(images, drawn, position_only)
    return {extractor: {key: _describe_position_only(position_only, extractor, key)
                        for _, key in tau_levels}
            for extractor in templates.EXTRACTORS}


def _build_empty_counts(tau_levels):
    """An empty list of counts for each extractor and tau key."""
    return {extractor: {key: [] for _, key in tau_levels} for extractor in templates.EXTRACTORS}


def _count_by_position(images, drawn, position_only):
    """For one pair and an image of another finger: the pairs by position
    only, the true pairs by the rule of the run, and the chance pairs of the
    other image within the foreground of b, at each tau."""
    pair_record, other_name = drawn
    name_a, name_b, transform = (pair_record["a"], pair_record["b"],
                                 tuple(pair_record["transform"]))
    for extractor in templates.EXTRACTORS:
        minutiae_a, minutiae_b, minutiae_other = (
            images[name][extractor]["all"] for name in (name_a, name_b, other_name))
        minutiae_other = rigid.select(minutiae_other, templates.is_in_foreground(
            images[name_b], rigid.apply_transform(transform, minutiae_other.positions)))
        for tau, key in position_only.tau_levels:
            position_only.true[extractor][key].append(
                len(rigid.match_by_position(transform, (minutiae_a, minutiae_b), tau)))
            position_only.rule[extractor][key].append(
                pair_record["per_extractor"][extractor]["true_pairs"][key])
            position_only.chance[extractor][key].append(
                len(rigid.match_by_position(transform, (minutiae_other, minutiae_b), tau)))


def _describe_position_only(position_only, extractor, key):
    """The true pairs by position and by the rule, and the contamination
    share by position, of one extractor at one tau."""
    true_counts = position_only.true[extractor][key]
    return {"true_pairs_by_position": ground_truth.describe_distribution(true_counts),
            "true_pairs_by_the_rule": ground_truth.describe_distribution(
                position_only.rule[extractor][key]),
            "contamination_share_by_position": (
                float(np.mean(position_only.chance[extractor][key]) / np.mean(true_counts))
                if np.mean(true_counts) else None)}


# ------------------------------------------------------------------ point 4
def measure_image_agreement(inputs, rows):
    """Point 4."""
    unstable_rows = [_compare_transforms(inputs, row) for row in rows]
    unstable_pairs = {(row["a"], row["b"]) for row in rows}
    all_rows = [row for row in (_measure_ridge_shift(inputs, pair_record, unstable_pairs)
                                for pair_record in inputs.loaded_run["pairs"])
                if row is not None]
    return {"margin": MARGIN,
            "unstable": {"counts": dict(Counter(row["better"] for row in unstable_rows)),
                         "pairs": unstable_rows},
            "ridge_shift": _summarise_ridge_shift(all_rows)}


def _compare_transforms(inputs, row):
    """An unstable pair under the transforms of its two runs: the correlation
    of each, and the better one."""
    pair_index = inputs.index[(row["a"], row["b"])]
    first, second = list(row["runs"])
    transform_1, transform_2 = (inputs.loaded_run["grid_pairs"][key][pair_index]["transform"]
                                for key in (first, second))
    main_key = _find_main_key(inputs.loaded_run)
    unstable_row = {"a": row["a"], "b": row["b"], "runs": [first, second],
                    "main_run_is": ("first" if first == main_key else
                                    "second" if second == main_key else "neither")}
    if transform_1 and transform_2:
        pixel_pair = pixels.Pair(inputs.gray,
                                 transforms.ImagePair(inputs.images, row["a"], row["b"]),
                                 transform_1)
        if pixel_pair.ok:
            unstable_row.update(first=pixel_pair.compute_correlation(),
                                second=pixel_pair.compute_correlation(tuple(transform_2)))
    unstable_row["better"] = _find_verdict(unstable_row.get("first"), unstable_row.get("second"))
    return unstable_row


def _find_verdict(first, second):
    """Which correlation is larger by more than the margin."""
    if first is None or second is None:
        return "not measured"
    if second - first > MARGIN:
        return "second"
    if first - second > MARGIN:
        return "first"
    return "no difference"


def _measure_ridge_shift(inputs, pair_record, unstable_pairs):
    """One pair of the main run under its transform and under it moved by
    one ridge period both ways, or None without a transform or a zone."""
    if not pair_record["transform"]:
        return None
    pixel_pair = pixels.Pair(
        inputs.gray, transforms.ImagePair(inputs.images, pair_record["a"], pair_record["b"]),
        pair_record["transform"])
    if not pixel_pair.ok:
        return None
    ncc_value = pixel_pair.compute_correlation()
    plus, minus = (pixel_pair.compute_correlation(pixel_pair.shift_by_one_period(1)),
                   pixel_pair.compute_correlation(pixel_pair.shift_by_one_period(-1)))
    shifts = [value for value in (plus, minus) if value is not None]
    shift = max(shifts) if shifts else None
    return {"a": pair_record["a"], "b": pair_record["b"], "provenance": pair_record["provenance"],
            "unstable": (pair_record["a"], pair_record["b"]) in unstable_pairs,
            "period_px": pixel_pair.period, "ncc": ncc_value, "ncc_plus": plus,
            "ncc_minus": minus, "shift_better": _find_verdict(ncc_value, shift) == "second"}


def _summarise_ridge_shift(all_rows):
    """The pairs where a shift by one ridge period agrees better."""
    beaten = [row for row in all_rows if row["shift_better"]]
    return {
        "pairs_measured": len(all_rows),
        "shift_better": len(beaten),
        "shift_better_by_provenance": dict(Counter(row["provenance"] for row in beaten)),
        "shift_better_among_unstable": sum(row["unstable"] for row in beaten),
        "shift_better_impressions": dict(Counter(
            name for row in beaten for name in (row["a"], row["b"])).most_common()),
        "ncc": ground_truth.describe_distribution(row["ncc"] for row in all_rows),
        "pairs": all_rows}


# ------------------------------------------------------------------ point 5
def measure_alternatives_versus_ridge(inputs):
    """Point 5: for each edge flagged in some run of the grid and not in the
    main run, the strong hypothesis that disagrees with the edge and is
    nearest to it, and its distance in ridge periods."""
    rows = []
    for _, items in sorted(_find_flagged_outside_main(inputs.loaded_run).items()):
        rows += _measure_alternatives(inputs, items)
    ratios = [row["gap_in_periods"] for row in rows if row["gap_in_periods"] is not None]
    return {"edges": len(rows), "gap_in_periods": ground_truth.describe_distribution(ratios),
            "gap_in_periods_bins": count_period_bins(ratios), "rows": rows}


def _find_flagged_outside_main(loaded_run):
    """(run key, pair index) of each edge flagged in a run and not in the
    main run, by the k of the run."""
    grid, grid_pairs = loaded_run["record"]["result"]["grid"], loaded_run["grid_pairs"]
    main_key = _find_main_key(loaded_run)
    flagged = [(key, pair_index) for key, run_pairs in grid_pairs.items()
               for pair_index, pair_record in enumerate(run_pairs)
               if pair_record["edge_status"] == "flagged"
               and grid_pairs[main_key][pair_index]["edge_status"] != "flagged"]
    by_tolerance_factor = {}
    for key, pair_index in flagged:
        by_tolerance_factor.setdefault(grid[key]["k"], []).append((key, pair_index))
    return by_tolerance_factor


def _measure_alternatives(inputs, items):
    """The rows of point 5 of the flagged edges (run key, pair index) of one
    k, searched again at its tolerances."""
    grid = inputs.loaded_run["record"]["result"]["grid"]
    pairs = [(pair_record["a"], pair_record["b"]) for pair_record in inputs.loaded_run["pairs"]]
    pair_indices = sorted({pair_index for _, pair_index in items})
    tolerances = transforms.build_tolerances(
        ground_truth.read_tolerances(grid[items[0][0]]["tolerance"]))
    genuine_searches = ground_truth.search_all_with_candidates(
        inputs.images, [pairs[pair_index] for pair_index in pair_indices], tolerances)
    local_index_of = {pair_index: index for index, pair_index in enumerate(pair_indices)}
    rows = []
    for key, pair_index in items:
        searches = ground_truth.collect_searches(genuine_searches, local_index_of[pair_index])
        row = _measure_gap(inputs, _Alternative(key, pairs[pair_index], searches, tolerances))
        if row is not None:
            rows.append(row)
    return rows


def _measure_gap(inputs, alternative):
    """The gap between a flagged edge, fitted from its reliable extractor,
    and the nearest strong hypothesis that disagrees with it, in ridge
    periods; None without a reliable extractor or such a hypothesis."""
    k_min = inputs.loaded_run["record"]["result"]["grid"][alternative.key]["k_min"]
    classes = ground_truth.classify_searches(alternative.searches, k_min)
    reliable = ground_truth.list_reliable(classes)
    if not reliable:
        return None
    best_extractor = ground_truth.choose_extractor(reliable, {
        extractor: alternative.searches[extractor]["n"] for extractor in templates.EXTRACTORS})
    context = ground_truth.PairContext(inputs.images, alternative.pair, alternative.tolerances)
    transform, _, _ = ground_truth.fit_jointly(context, alternative.searches[best_extractor]["T"])
    image_pair = transforms.ImagePair(inputs.images, *alternative.pair)
    gaps_px = [transforms.measure_apart(image_pair, (transform, tuple(hypothesis)))
               for hypothesis in ground_truth.find_hypotheses_against(alternative.searches, k_min)
               if ground_truth.is_disagreeing(context, tuple(hypothesis), transform)]
    if not gaps_px:
        return None
    period_px = _measure_ridge_period_px(inputs, alternative.pair, transform)
    gap_px = min(gaps_px)
    return {"run": alternative.key, "a": alternative.pair[0], "b": alternative.pair[1],
            "classes": classes, "gap_px": gap_px, "period_px": period_px,
            "gap_in_periods": None if period_px is None else gap_px / period_px}


def _measure_ridge_period_px(inputs, pair, transform):
    """The ridge period of the overlap zone of a pair under the transform,
    or None when the zone is too small."""
    pixel_pair = pixels.Pair(inputs.gray, transforms.ImagePair(inputs.images, *pair),
                             tuple(transform))
    return pixel_pair.period if pixel_pair.ok else None


def count_period_bins(ratios):
    """Gaps in ridge periods, in bins half a period wide around 1 and 2."""
    bins = {name: 0 for name, _ in PERIOD_BINS}
    bins[LAST_PERIOD_BIN] = 0
    for ratio in ratios:
        bins[_find_period_bin(ratio)] += 1
    return bins


def _find_period_bin(ratio):
    for name, upper_edge in PERIOD_BINS:
        if ratio < upper_edge:
            return name
    return LAST_PERIOD_BIN


# ------------------------------------------------------------------ point 6
def compare_with_attempt_3(inputs, derived_root, subset_id):
    """Point 6."""
    attempt_name = ATTEMPT_3.get(subset_id)
    if attempt_name is None:
        return None
    attempt = _read_attempt_3(derived_root, attempt_name)
    limit_px = _find_position_tolerance(inputs.loaded_run["record"]["result"])
    rows = [_compare_with_attempt(inputs, attempt, verdict) for verdict in attempt.verdicts
            if verdict["better"] == "other"]
    not_near_image = [row for row in rows if row["near"] not in NEAR_THE_IMAGE]
    return {"limit_px": limit_px, "pairs": len(rows),
            "near": dict(Counter(row["near"] for row in rows)),
            "not_near_the_image_choice_by_tercile": dict(Counter(
                "not in the main set" if row["tercile"] is None else "tercile %d" % row["tercile"]
                for row in not_near_image)),
            "rows": rows}


def _read_attempt_3(derived_root, attempt_name):
    """The image verdicts and the grid pairs of attempt 3."""
    records_directory = os.path.join(derived_root, "recs")
    verdicts = ground_truth.read_output(os.path.join(records_directory, "diagnose", attempt_name),
                                        "diagnose.json")["image_agreement"]["unstable"]["pairs"]
    attempt_directory = os.path.join(records_directory, "gt", attempt_name)
    old_result = ground_truth.read_output(attempt_directory, "record.json")["result"]
    main_key = ground_truth.build_run_key(old_result["k"], old_result["alpha"])
    grid_pairs = ground_truth.read_output(attempt_directory, "grid_pairs.json")
    return _Attempt(verdicts, main_key, grid_pairs, _index_pairs(grid_pairs[main_key]))


def _find_position_tolerance(result):
    """The position tolerance of the main run of a result block."""
    return ground_truth.find_position_tolerance(transforms.build_tolerances(
        ground_truth.read_tolerances(result["tolerance"])))


def _compare_with_attempt(inputs, attempt, verdict):
    """How near the ground truth of one pair is to the image's choice of
    attempt 3 and to its main transform."""
    old_pair_index = attempt.index[(verdict["a"], verdict["b"])]
    main_transform = attempt.grid_pairs[attempt.main_key][old_pair_index]["transform"]
    image_transform = attempt.grid_pairs[verdict["other_run"]][old_pair_index]["transform"]
    pair_record = inputs.loaded_run["pairs"][inputs.index[(verdict["a"], verdict["b"])]]
    row = _describe_attempt_row(attempt, verdict, pair_record)
    if not pair_record["transform"]:
        row["near"] = "no ground truth"
        return row
    pair, transform = (verdict["a"], verdict["b"]), tuple(pair_record["transform"])
    apart_from_image_px = _measure_apart(inputs.images, pair, (transform, image_transform))
    apart_from_main_px = _measure_apart(inputs.images, pair, (transform, main_transform))
    limit_px = _find_position_tolerance(inputs.loaded_run["record"]["result"])
    row.update(apart_from_the_image_choice_px=apart_from_image_px,
               apart_from_the_attempt_3_main_px=apart_from_main_px,
               near=_find_nearness(apart_from_image_px, apart_from_main_px, limit_px))
    return row


def _describe_attempt_row(attempt, verdict, pair_record):
    """The head of the row of point 6 of one pair."""
    return {"a": verdict["a"], "b": verdict["b"],
            "attempt_3": {"main_run": attempt.main_key, "other_run": verdict["other_run"],
                          "ncc_main": verdict["main"], "ncc_other": verdict["other"]},
            "provenance": pair_record["provenance"], "main_set": pair_record["main_set"],
            "evidence": pair_record["evidence"], "tercile": pair_record["tercile"]}


def _measure_apart(images, pair, compared_transforms):
    """How far apart two transforms of a pair put it, or None when the
    second is missing."""
    transform, other_transform = compared_transforms
    if not other_transform:
        return None
    return transforms.measure_apart(transforms.ImagePair(images, *pair),
                                    (transform, tuple(other_transform)))


def _find_nearness(apart_from_image_px, apart_from_main_px, limit_px):
    """Which of the two transforms of attempt 3 the ground truth is near."""
    is_near_image = apart_from_image_px is not None and apart_from_image_px <= limit_px
    is_near_main = apart_from_main_px is not None and apart_from_main_px <= limit_px
    return ("both" if is_near_image and is_near_main else
            "the image's choice" if is_near_image else
            "the main transform of attempt 3" if is_near_main else
            "neither")


# ------------------------------------------------------------------ point 7
def measure_unstable_in_periods(inputs):
    """Point 7."""
    stability = inputs.loaded_run["record"]["result"]["stability"]
    pair_rows = [_measure_pair_in_periods(inputs, item) for item in stability["unstable_pairs"]
                 if item["runs"]]
    impression_rows = [_measure_impression_in_periods(inputs, name, entry)
                       for name, entry in sorted(stability["unstable_impressions"].items())]
    out = {}
    for key, rows in (("pairs", pair_rows), ("impressions", impression_rows)):
        ratios = [row["gap_in_periods"] for row in rows if row["gap_in_periods"] is not None]
        out[key] = {"count": len(rows),
                    "gap_in_periods": ground_truth.describe_distribution(ratios),
                    "gap_in_periods_bins": count_period_bins(ratios), "rows": rows}
    return out


def _measure_pair_in_periods(inputs, item):
    """The gap of an unstable pair over the ridge period under the transform
    of its first run."""
    pair = (item["a"], item["b"])
    period_px = _measure_ridge_period_px(
        inputs, pair, inputs.loaded_run["grid_pairs"][item["runs"][0]][inputs.index[pair]][
            "transform"])
    return {"a": item["a"], "b": item["b"], "runs": item["runs"],
            "gap_px": item["largest_px"], "period_px": period_px,
            "gap_in_periods": None if period_px is None else item["largest_px"] / period_px}


def _measure_impression_in_periods(inputs, name, entry):
    """The gap of an unstable impression over the median ridge period of its
    pairs on the map in both runs."""
    periods_px = [period_px for period_px in (
        _measure_ridge_period_px(inputs, pair, transform)
        for pair, transform in _list_moved_pairs(inputs, name, entry["runs"]))
                  if period_px is not None]
    period_px = float(np.median(periods_px)) if periods_px else None
    return {"impression": name, "runs": entry["runs"],
            "gap_px": entry["largest_px"], "period_px": period_px,
            "gap_in_periods": None if period_px is None else entry["largest_px"] / period_px}


def _list_moved_pairs(inputs, name, runs):
    """(pair, map transform in the first run) of each pair of an impression
    with a map transform in both runs."""
    first, second = runs
    grid_pairs = inputs.loaded_run["grid_pairs"]
    moved = []
    for pair_index, pair_record in enumerate(inputs.loaded_run["pairs"]):
        transform_1, transform_2 = (grid_pairs[first][pair_index]["map_transform"],
                                    grid_pairs[second][pair_index]["map_transform"])
        if name in (pair_record["a"], pair_record["b"]) and transform_1 and transform_2:
            moved.append(((pair_record["a"], pair_record["b"]), transform_1))
    return moved


# ------------------------------------------------------------------ point 8
def summarise_selection(loaded_run):
    """Point 8."""
    result, pair_records = loaded_run["record"]["result"], loaded_run["pairs"]
    with_ground_truth = [pair_record for pair_record in pair_records if pair_record["provenance"]]
    unstable = _list_unstable_selection(loaded_run)
    return {"pairs": len(pair_records), "duplicates_excluded": len(result["duplicates_excluded"]),
            "without_a_ground_truth": {"count": len(pair_records) - len(
                with_ground_truth), "by_edge_status": dict(
                    Counter(pair_record["edge_status"] for pair_record in pair_records
                            if not pair_record["provenance"]))},
            "with_a_ground_truth": len(with_ground_truth),
            "excluded": _count_exclusions(with_ground_truth),
            "main_set": sum(1 for pair_record in pair_records if pair_record["main_set"]),
            "unstable_pairs": {"count": len(unstable), "with_a_ground_truth_in_the_main_run": sum(
                unstable_pair["ground_truth_in_the_main_run"] for unstable_pair in unstable),
                               "rows": unstable}}


def _list_unstable_selection(loaded_run):
    """Where each unstable pair is in the main run and in the grid."""
    pair_records, grid_pairs = loaded_run["pairs"], loaded_run["grid_pairs"]
    index = _index_pairs(pair_records)
    unstable = []
    for item in loaded_run["record"]["result"]["stability"]["unstable_pairs"]:
        pair_index = index[(item["a"], item["b"])]
        pair_record = pair_records[pair_index]
        unstable.append(
            {"a": pair_record["a"], "b": pair_record["b"], "largest_px": item["largest_px"],
             "ground_truth_in_the_main_run": bool(pair_record["provenance"]),
             "edge_status_in_the_main_run": pair_record["edge_status"],
             "runs_with_a_ground_truth": sum(1 for run_pairs in grid_pairs.values()
                                             if run_pairs[pair_index]["provenance"])})
    return unstable


def _count_exclusions(with_ground_truth):
    """The pairs with a ground truth that leave the main set, by reason."""
    return {"the pair is unstable": sum(1 for pair_record in with_ground_truth
                                        if not pair_record["stable_pair"]
                                        and pair_record["stable_impressions"]),
            "an impression is unstable": sum(1 for pair_record in with_ground_truth
                                             if pair_record["stable_pair"]
                                             and not pair_record["stable_impressions"]),
            "both": sum(1 for pair_record in with_ground_truth
                        if not pair_record["stable_pair"]
                        and not pair_record["stable_impressions"])}


# ------------------------------------------------------------------ point 9
def measure_k_min_spread(images, loaded_run, declaration):
    """Point 9."""
    fingers = sorted({corpus.parse_finger(name) for name in images})
    if len(fingers) <= SUBSAMPLE_FINGERS:
        return None
    result = loaded_run["record"]["result"]
    spread = _prepare_spread(images, result, fingers)
    seed = [declaration["random"]["seed"], ground_truth.AUDIT_STREAM]
    draws, sizes = _draw_k_min(spread, seed)
    return {"fingers": SUBSAMPLE_FINGERS, "of": spread.n_fingers, "draws": SUBSAMPLE_DRAWS,
            "seed": seed, "alpha": spread.alpha, "impostor_pairs_per_draw": sorted(sizes),
            "k_min_of_the_whole_subset": {extractor: alignment.compute_k_min(
                spread.impostor_counts[extractor], spread.alpha)
                                          for extractor in templates.EXTRACTORS},
            "k_min_of_the_run": result["grid"][_find_main_key(loaded_run)]["k_min"],
            "k_min_by_draw": {extractor: ground_truth.compute_histogram(draws[extractor])
                              for extractor in templates.EXTRACTORS}, "k_min_central_95": {
                                  extractor: [float(np.percentile(draws[extractor],
                                                                  CENTRAL_95_LOW_PERCENTILE)),
                                              float(np.percentile(draws[extractor],
                                                                  CENTRAL_95_HIGH_PERCENTILE))]
                                  for extractor in templates.EXTRACTORS}}


def _prepare_spread(images, result, fingers):
    """The impostor counts of the whole subset at the tolerance of the main
    run, and the fingers of each impostor pair."""
    impostors = ground_truth.list_impostor_pairs(sorted(images))
    impostor_searches = ground_truth.count_all(images, impostors,
                                               ground_truth.read_tolerances(result["tolerance"]))
    finger_index_of = {finger: index for index, finger in enumerate(fingers)}
    return _Spread(
        {extractor: np.array([impostor_searches[(index, extractor)]["n"]
                              for index in range(len(impostors))])
         for extractor in templates.EXTRACTORS},
        np.array([finger_index_of[corpus.parse_finger(name_a)] for name_a, _ in impostors]),
        np.array([finger_index_of[corpus.parse_finger(name_b)] for _, name_b in impostors]),
        len(fingers), result["alpha"])


def _draw_k_min(spread, seed):
    """k_min on SUBSAMPLE_DRAWS draws of SUBSAMPLE_FINGERS fingers: the k_min
    of each draw by extractor, and the numbers of impostor pairs of the draws."""
    random_generator = np.random.default_rng(seed)
    draws = {extractor: [] for extractor in templates.EXTRACTORS}
    sizes = set()
    for _ in range(SUBSAMPLE_DRAWS):
        is_in_draw = _draw_fingers(random_generator, spread)
        sizes.add(int(is_in_draw.sum()))
        for extractor in templates.EXTRACTORS:
            draws[extractor].append(
                alignment.compute_k_min(spread.impostor_counts[extractor][is_in_draw],
                                        spread.alpha))
    return draws, sizes


def _draw_fingers(random_generator, spread):
    """One draw of SUBSAMPLE_FINGERS fingers: is each impostor pair inside it?"""
    is_chosen = np.zeros(spread.n_fingers, bool)
    is_chosen[random_generator.choice(spread.n_fingers, SUBSAMPLE_FINGERS, replace=False)] = True
    return is_chosen[spread.finger_indices_a] & is_chosen[spread.finger_indices_b]
