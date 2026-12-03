"""Part A of Brief RECS-4 on fvc2002/DB1_B: development, report only.

- A0: are the E0 outputs of the clean reruns those of the frozen run, byte
  for byte, on both subsets; the E1 levels; the share of main-set pairs
  whose rotation exceeds the angle tolerance.
- A1: the six variants on the main-set pairs, with the centre of b of step
  1 and with the oracle centre T(c_a), T the E0 transform of the pair.
- A2: the baseline of `implementation/descriptor/baseline.py`; k is chosen on
  the main set by the mean hit@20 of the two extractors, a tie takes the
  smaller k.
- A3: max match_ratio and the count at the threshold, impostor pairs of the
  MFA index against the main-set pairs.
- A4: hit@20 of (square, from_x_axis) over a grid of the three parameters.
- A5 and A6: `implementation/studies/development/diagnosis.py`.

It reads E0, the E1 levels, the E1 trials and step 6 of E1, and checks that
it makes their numbers again: the copies above the angle tolerance, the
rows of step 6 without the oracle, and the published point of the grid. A
difference is a stop. Nothing here reads the minutiae of fvc2002/DB1_A; A0
reads the digests of its E0 outputs only.

Outputs: `derived/recs/development/<subset>/` and
`runs/<date>-<subset>-development-<rev7>/results.json`.
"""
import csv
import datetime
import gzip
import itertools
import json
import logging
import math
import os
import time
from typing import NamedTuple

import numpy as np

from implementation.common import corpus, declarations, matching, pool, rigid, runfiles, stats
from implementation.descriptor import baseline, descriptor, filters, perturb, trial, truth
from implementation.extraction import templates
from implementation.studies.development import diagnosis

logger = logging.getLogger(__name__)

MODULE = "implementation/studies/development/development.py"
MODULES = (
    "implementation/descriptor/baseline.py",
    "implementation/descriptor/descriptor.py",
    "implementation/studies/development/diagnosis.py",
    "implementation/studies/e1/e1.py",
    "implementation/descriptor/perturb.py",
    "implementation/studies/e1/e1_real.py",
    MODULE,
)
E1_DECLARATION = "experiments/E1-known-transforms.toml"
SUBSETS = ("fvc2002/DB1_B",)
E0_SUBSETS = ("fvc2002/DB1_B", "fvc2002/DB1_A")
E0_FILES = ("true_pairs.json", "pairs.json", "grid_pairs.json")
A0_LEVELS = ("sigma_pos_px", "sigma_dir_deg", "u", "overlap_share_q50", "overlap_share_q10",
             "rotation_abs_deg")
SERIAL_VARIABLE = "DEVELOPMENT_SERIAL"
BRIEF = "RECS-4, 2026-12-01, Part A"
RANK_CUTOFFS = (1, 20, 100)                                # A1: hit@1, hit@20, hit@100
GRID_SIDES_PX = (100.0, 130.0, 160.0, 190.0, 220.0)   # A4: convention
GRID_SIGMA1_FACTORS = (1.0, 2.0, 3.0, 4.0)       # A4: times s_d = sqrt(2) x sigma_pos_px
GRID_SIGMA2_DEG = (12.0, 24.0, 36.0, 48.0, 60.0)  # A4: convention
TERCILES = (1, 2, 3)
REGIONS = ("square", "disk")
CRITERIA = {
    "A5a": "the median e of the top 20 lies below that of all anchor pairs when the interval "
           "of the per-trial difference of the two medians lies below 0; 'far' has no "
           "declared bound, so the ratio of the pooled medians is reported",
    "A5b": "the deficit sits in the outer half when the interval of hit@20 minus chance lies "
           "below 0 in the outer half and does not lie below 0 in the inner half",
    "A5d": "'nearly all' has no declared bound: the shares are reported; a score is 0 when "
           "it is at most 1e-9",
    "A5e": "as A5a, over the wrong anchor pairs of each comparison",
    "A4": "the plateau holds the settings whose hit@20 is at least that of the best minus "
          "the standard deviation of the bootstrap means of the best; a tie for the best "
          "takes the first setting in the order side, sigma1, sigma2",
}
STATISTICS = ("hit@K and chance as [record] of the E1 declaration defines them; "
              "the separation of A3 is the Mann-Whitney AUC with average ranks; "
              "not registered metrics")
_JOB = {}

GENUINE_FIELDS = ("pair", "a", "b", "finger", "provenance", "tercile", "extractor", "region",
                  "angle", "oracle", "n_a", "n_b", "G", "rank", "max_R", "n_R_threshold")
BASELINE_FIELDS = ("pair", "a", "b", "finger", "extractor", "k", "k_used", "n_a", "n_b", "G",
                   "rank", "min_score")
GRID_FIELDS = ("pair", "a", "b", "finger", "extractor", "side_px", "sigma1_px", "sigma2_deg",
               "n_a", "n_b", "G", "rank")
IMPOSTOR_FIELDS = ("a", "b", "extractor", "method", "k", "anchor_pairs_defined", "max_R",
                   "n_R_threshold", "min_score")
ROTATION_FIELDS = ("impression", "finger", "extractor", "region", "level", "value", "n_a", "n_b",
                   "N", "G", "rank", "e_top_median", "e_all_median", "G_inner", "rank_inner",
                   "G_outer", "rank_outer", "radius_median_px", "overlap", "overlap_random")
PLACE_FIELDS = ("pair", "a", "b", "finger", "extractor", "oracle", "wrong", "e_top_median",
                "e_wrong_median", "rho")
GRID_RANK_CUTOFF = 20                            # A4: hit@20
RECIPROCAL_ROTATION_DEG = 180.0                  # A5 d: the rotation of the reciprocal pair


class Sources(NamedTuple):
    """What Part A reads besides its declaration, each part checked."""
    resolved: dict
    verified: object
    names: list
    e0: dict
    inputs: dict
    images: dict
    levels: trial.Levels
    e1_record: dict
    e1_real_record: dict
    impostors: list


class Settings(NamedTuple):
    """The settings of Part A from the declaration, and the bootstrap."""
    parameters: tuple
    variants: list
    match_ratio_threshold: float
    s_d: float
    grid: dict
    published: tuple
    bootstrap: stats.FingerBootstrap


class PartA(NamedTuple):
    """What the steps of a run share."""
    context: runfiles.RunContext
    sources: Sources
    settings: Settings


class GenuineOutputs(NamedTuple):
    """The outputs of the tasks of the main-set pairs; the place errors are
    keyed by (pair, extractor, oracle)."""
    pair_indices: list
    rows: list
    place: list
    base_rows: list
    grid_rows: list
    drift: list
    place_errors_top: dict
    place_errors_wrong: dict


class RotationOutputs(NamedTuple):
    """The row of each rotation trial and its place errors."""
    rows: list
    top_errors: list
    all_errors: list


class Measurements(NamedTuple):
    genuine: GenuineOutputs
    impostor_pairs: list
    impostor_rows: list
    rotation: RotationOutputs


class PairTask(NamedTuple):
    """One pair and extractor in a task: the columns of its rows, its
    minutiae, and, for a genuine pair, its true pairs at tau = delta and its
    ground-truth transform."""
    head: dict
    extractor: str
    minutiae_a: object
    minutiae_b: object
    true_pairs: list = None
    transform: list = None


class CentreComparison(NamedTuple):
    """A genuine pair in one variant with one centre of b."""
    is_oracle: bool
    comparison: dict
    description_a: dict
    description_b: dict
    true_anchor_pairs: list


# ------------------------------------------------------------ the run
def run(repo_root, subset_id, derived_root):
    """Part A on `subset_id`: (outcome, output_dir, record, tracked)."""
    check_subset(subset_id)
    started = time.time()
    declaration, declaration_file = declarations.read(repo_root, E1_DECLARATION)
    context = runfiles.RunContext(repo_root, subset_id, derived_root, declaration,
                                  declaration_file, started)
    sources = read_sources(context)
    logger.info("A0")
    answers, stops = answer_a0(derived_root, declaration, sources.levels.record)
    part_a = PartA(context, sources, read_settings(declaration, sources.names))
    measurements = measure_pairs(part_a)
    checks, trials = check_against_kept(part_a, measurements)
    stops.extend("%s: %d" % (name, count) for name, count in checks.items() if count)
    logger.info("statistics")
    result = dict({"A0": answers}, **build_tables(part_a, measurements, trials), checks=checks,
                  stops=stops, criteria=CRITERIA)
    outcome, output_dir, record = write_outputs(part_a, measurements, result)
    tracked = write_tracked(repo_root, record)
    logger.info("%s: %s", outcome, output_dir)
    return outcome, output_dir, record, tracked


def check_subset(subset_id):
    if subset_id not in SUBSETS:
        raise ValueError("%s: Part A runs on %s only (Brief RECS-4)"
                         % (subset_id, ", ".join(SUBSETS)))


# ------------------------------------------------------------ the sources
def read_sources(context):
    """The subset, the levels of E1, the E0 run, the E1 trials, step 6 of
    E1, the templates and the impostor pairs, each checked."""
    resolved, verified, expected = templates.resolve_and_verify(context.repo_root,
                                                                context.subset_id)
    levels = trial.read_levels(context)
    e0 = trial.read_e0(context)
    e1_record, e1_real_record = read_e1_records(context)
    directories, inputs = templates.load_checked_inputs(context.derived_root, context.subset_id,
                                                        e0)
    names = sorted(expected)
    images = templates.load_images(directories, names)
    templates.read_genuine_pairs(resolved, expected, e0)
    impostor_index = matching.read_index(resolved["index"]["MFA"]["path"])
    impostors = [tuple(pair) for pair in impostor_index if expected[pair[0]] != expected[pair[1]]]
    return Sources(resolved, verified, names, e0, inputs, images, levels, e1_record,
                   e1_real_record, impostors)


def locate_record(context, kind):
    """The record.json of the run of `kind` on the subset of `context`."""
    return os.path.join(runfiles.locate_output_dir(context.derived_root, kind, context.subset_id),
                        "record.json")


def read_e1_records(context):
    """The records of the E1 trials and of step 6: of this declaration, and
    without a stop."""
    stage_records = []
    for kind in ("e1", "e1-real"):
        with open(locate_record(context, kind), encoding="utf-8") as file:
            stage_records.append(json.load(file))
    for name, stage_record in zip(("E1 trials", "step 6"), stage_records):
        if stage_record["declaration"]["sha256"] != context.declaration_file["sha256"]:
            raise ValueError("%s ran under another declaration" % name)
        if stage_record["result"]["stops"]:
            raise ValueError("%s stopped: %s" % (name, stage_record["result"]["stops"]))
    return stage_records


def read_settings(declaration, names):
    """The parameters, the variants, the grid of A4 and the bootstrap by the
    fingers of `names`."""
    parameters = trial.read_descriptor_parameters(declaration)
    s_d = math.sqrt(2.0) * float(declaration["levels"]["sigma_pos_px"])
    grid = {"sides": list(GRID_SIDES_PX),
            "sigma1": sorted([factor * s_d for factor in GRID_SIGMA1_FACTORS] + [parameters[1]]),
            "sigma2": list(GRID_SIGMA2_DEG)}
    fingers = sorted({corpus.parse_finger(name) for name in names}, key=int)
    return Settings(parameters, [tuple(variant) for variant in declaration["scope"]["variants"]],
                    float(declaration["descriptor"]["match_ratio_threshold"]), s_d, grid,
                    (parameters[0], parameters[1], parameters[2]),
                    stats.draw_bootstrap(stats.read_bootstrap_stream(declaration["random"]),
                                         fingers))


# ------------------------------------------------------------ A0
def answer_a0(derived_root, declaration, levels_record):
    """The digests of the E0 outputs of every run directory of both subsets,
    the E1 levels, and the rotations above the angle tolerance."""
    out = {"e0_outputs": {}}
    stops = []
    for subset_id in E0_SUBSETS:
        out["e0_outputs"][subset_id] = compare_e0_runs(derived_root, subset_id)
        if not out["e0_outputs"][subset_id]["byte_for_byte"]:
            stops.append("%s: an E0 run of the same declaration differs" % subset_id)
    out["levels"] = {key: declaration["levels"][key] for key in A0_LEVELS}
    out["rotation_above_tolerance"] = count_rotations_above_tolerance(declaration, levels_record)
    return out, stops


def compare_e0_runs(derived_root, subset_id):
    """Each run directory of E0 on one subset with the digests of its
    outputs, and whether the runs of the published declaration have the
    published outputs byte for byte."""
    published_output_dir = runfiles.locate_output_dir(derived_root, "gt", subset_id)
    parent, published_name = os.path.split(published_output_dir)
    directories = sorted(directory for directory in os.listdir(parent)
                         if directory == published_name
                         or directory.startswith(published_name + ".attempt-"))
    digests = {directory: digest_e0_outputs(os.path.join(parent, directory))
               for directory in directories}
    rows = [dict(read_e0_run(parent, directory), sha256=digests[directory], same_as_published=all(
        digests[directory][file_name] == digests[published_name][file_name]
        for file_name in E0_FILES)) for directory in directories]
    published_row = [row for row in rows if row["directory"] == published_name][0]
    same_declaration = [row for row in rows if row["directory"] != published_name
                        and row["declaration_sha256"] == published_row["declaration_sha256"]]
    return {"published": published_name, "runs": rows,
            "same_declaration": [row["directory"] for row in same_declaration],
            "byte_for_byte": all(row["same_as_published"] for row in same_declaration)}


def digest_e0_outputs(run_directory):
    """The sha256 of each output of an E0 run directory; None for a missing one."""
    return {file_name: (corpus.compute_sha256(os.path.join(run_directory, file_name))
                        if os.path.isfile(os.path.join(run_directory, file_name)) else None)
            for file_name in E0_FILES}


def read_e0_run(parent, directory):
    """What the record of an E0 run directory says of its run."""
    with open(os.path.join(parent, directory, "record.json"), encoding="utf-8") as file:
        record = json.load(file)
    return {"directory": directory, "declaration_sha256": record["declaration"]["sha256"],
            "revision": record["code"]["revision"], "dirty": record["code"]["dirty"],
            "provisional": record["record"]["provisional"],
            "created": record["record"]["created"]}


def count_rotations_above_tolerance(declaration, levels_record):
    """The main-set pairs whose rotation exceeds the angle tolerance."""
    angle_tolerance_deg = float(declaration["descriptor"]["angle_tolerance_deg"])
    rotation_abs_deg = [abs(float(row["rotation_deg"])) for row in levels_record["pairs"]]
    return {"tolerance_deg": angle_tolerance_deg, "pairs": len(rotation_abs_deg),
            "above": sum(1 for rotation_deg in rotation_abs_deg
                         if rotation_deg > angle_tolerance_deg),
            "share": sum(1 for rotation_deg in rotation_abs_deg
                         if rotation_deg > angle_tolerance_deg) / len(rotation_abs_deg)}


# ------------------------------------------------------------ the tasks
def measure_pairs(part_a):
    """The tasks of the main-set pairs, the impostor pairs and the rotation
    copies, in the pool."""
    sources, settings = part_a.sources, part_a.settings
    declaration = part_a.context.declaration
    pair_indices = [pair_index for pair_index, pair_record in enumerate(sources.e0["pairs"])
                    if pair_record.get("main_set")]
    logger.info("rebuilding the E1 rotation copies above the angle tolerance")
    copy_declaration = dict(declaration, levels=dict(declaration["levels"],
                                                     joint_rows=sources.levels.record["pairs"]))
    rotations = draw_rotation_copies(sources.images, copy_declaration, settings.parameters[0])
    _JOB.clear()
    _JOB.update(records=sources.e0["pairs"], lists=sources.e0["true_pairs"], images=sources.images,
                params=settings.parameters, variants=settings.variants,
                threshold=settings.match_ratio_threshold, grid=settings.grid,
                impostors=sources.impostors, rotations=rotations)
    try:
        genuine = run_genuine_tasks(pair_indices, sources.e0["pairs"])
        impostor_rows = run_impostor_tasks(sources.impostors)
        rotation = run_rotation_tasks(sources.names)
    finally:
        _JOB.clear()
    return Measurements(genuine, sources.impostors, impostor_rows, rotation)


def draw_rotation_copies(images, declaration, square_side_px):
    """The E1 rotation copies above the angle tolerance, made again from the
    seed as `e1.draw_copies` makes them, for each impression of `images`, in
    its order."""
    angle_tolerance_deg = float(declaration["descriptor"]["angle_tolerance_deg"])
    conditions = [entry for entry in perturb.list_conditions(declaration)
                  if entry[0] == "rotation" and entry[2] > angle_tolerance_deg]
    centres = {
        (name, extractor): descriptor.describe(
            images[name][extractor]["all"], *filters.MODEL, square_side_px)["centre"]
        for name in images for extractor in templates.EXTRACTORS}
    return perturb.draw_copies(perturb.plan_copies(declaration, conditions),
                               perturb.Impressions(images, list(images), centres))


def run_genuine_tasks(pair_indices, pair_records):
    logger.info("%d main-set pairs: A1, A2, A4, A5 e and f", len(pair_indices))
    genuine = GenuineOutputs(pair_indices, [], [], [], [], [], {}, {})
    for pair_index, pair_output in zip(
            pair_indices, pool.run(pair_indices, _measure_genuine_pair, SERIAL_VARIABLE)):
        genuine.drift.append(dict(a=pair_records[pair_index]["a"], b=pair_records[pair_index]["b"],
                                  **pair_output["drift"]))
        collect_genuine_output(genuine, pair_index, pair_output)
    return genuine


def collect_genuine_output(genuine, pair_index, pair_output):
    """Adds the rows and the place errors of one pair to `genuine`."""
    genuine.rows.extend(pair_output["rows"])
    genuine.place.extend(pair_output["place"])
    genuine.base_rows.extend(pair_output["baseline"])
    genuine.grid_rows.extend(pair_output["grid"])
    for (extractor, is_oracle), errors in pair_output["e_top"].items():
        genuine.place_errors_top[(pair_index, extractor, is_oracle)] = errors
    for (extractor, is_oracle), errors in pair_output["e_wrong"].items():
        genuine.place_errors_wrong[(pair_index, extractor, is_oracle)] = errors


def run_impostor_tasks(impostors):
    logger.info("%d impostor pairs: A3", len(impostors))
    return [row for task_rows in pool.run(list(range(len(impostors))), _measure_impostor_pair,
                                          SERIAL_VARIABLE) for row in task_rows]


def run_rotation_tasks(names):
    tasks = [(name, extractor) for name in names for extractor in templates.EXTRACTORS]
    logger.info("%d rotation tasks: A5 a to d", len(tasks))
    rotation = RotationOutputs([], [], [])
    for task_rows, task_top_errors, task_all_errors in pool.run(
        tasks, _run_rotation_task, SERIAL_VARIABLE):
        rotation.rows.extend(task_rows)
        rotation.top_errors.extend(task_top_errors)
        rotation.all_errors.extend(task_all_errors)
    return rotation


def _measure_genuine_pair(pair_index):
    """A1, A2, A4, A5 e and f, and the genuine side of A3, for one pair."""
    pair_record = _JOB["records"][pair_index]
    name_a, name_b = pair_record["a"], pair_record["b"]
    head = {"pair": pair_index, "a": name_a, "b": name_b, "finger": corpus.parse_finger(name_a),
            "provenance": pair_record["provenance"], "tercile": pair_record["tercile"]}
    output = {"rows": [], "place": [], "baseline": [], "grid": [], "drift": {}, "e_top": {},
              "e_wrong": {}}
    for extractor in templates.EXTRACTORS:
        pair = PairTask(head, extractor, _JOB["images"][name_a][extractor]["all"],
                        _JOB["images"][name_b][extractor]["all"],
                        _JOB["lists"][str(pair_index)][extractor]["delta"],
                        pair_record["transform"])
        for variant in _JOB["variants"]:
            _measure_variant(pair, variant, output)
        output["baseline"].extend(_order_baseline(pair))
        output["grid"].extend(_measure_grid(pair))
    return output


def _measure_variant(pair, variant, output):
    """A1 without and with the oracle centre; for the model, A5 e and f; in
    the first variant, the drift of the centre."""
    region, angle = variant
    oracle_centre, compared = _compare_with_both_centres(pair, variant)
    for centre_comparison in compared:
        output["rows"].append(_describe_genuine_row(pair, variant, centre_comparison))
        if (region, angle) == filters.MODEL:
            _measure_place(pair, centre_comparison, output)
    if (region, angle) == tuple(_JOB["variants"][0]):
        output["drift"][pair.extractor] = float(
            np.hypot(*(oracle_centre - compared[0].description_b["centre"])))


def _compare_with_both_centres(pair, variant):
    """The oracle centre T(c_a), and the comparison with the centre of b of
    step 1 and with the oracle centre."""
    region, angle = variant
    square_side_px, distance_tolerance_px, angle_tolerance_deg = _JOB["params"]
    description_a = descriptor.describe(pair.minutiae_a, region, angle, square_side_px)
    oracle_centre = rigid.apply_transform(pair.transform, description_a["centre"][None])[0]
    compared = []
    for is_oracle in (False, True):
        centre_b = oracle_centre if is_oracle else None
        comparison = descriptor.compare(pair.minutiae_a, pair.minutiae_b, region, angle,
                                        square_side_px, distance_tolerance_px,
                                        angle_tolerance_deg, centre_b=centre_b)
        description_b = descriptor.describe(pair.minutiae_b, region, angle, square_side_px,
                                            centre=centre_b)
        true_anchor_pairs = (truth.find_true_anchor_pairs_in_regions(
            pair.true_pairs, description_a, description_b)
                             if comparison["anchor_pairs_defined"] else [])
        compared.append(CentreComparison(is_oracle, comparison, description_a, description_b,
                                         true_anchor_pairs))
    return oracle_centre, compared


def _describe_genuine_row(pair, variant, centre_comparison):
    comparison = centre_comparison.comparison
    return dict(pair.head, extractor=pair.extractor, region=variant[0], angle=variant[1],
                oracle=centre_comparison.is_oracle,
                n_a=len(centre_comparison.description_a["region_minutiae"]),
                n_b=len(centre_comparison.description_b["region_minutiae"]),
                G=len(centre_comparison.true_anchor_pairs),
                rank=truth.find_rank(comparison["anchor_a"], comparison["anchor_b"],
                                     centre_comparison.true_anchor_pairs),
                **_measure_match_ratios(comparison["match_ratio"]))


def _measure_match_ratios(match_ratio):
    """max match_ratio, and the anchor pairs at the threshold or above."""
    return {"max_R": float(match_ratio.max()) if len(match_ratio) else None,
            "n_R_threshold": int((match_ratio >= _JOB["threshold"]).sum())}


def _measure_place(pair, centre_comparison, output):
    """A5 e and f: the place errors of the wrong anchor pairs, and their rank
    correlation with match_ratio."""
    comparison = centre_comparison.comparison
    anchor_a, anchor_b = comparison["anchor_a"], comparison["anchor_b"]
    true_set = set(centre_comparison.true_anchor_pairs)
    is_wrong = np.array([(int(i), int(j)) not in true_set for i, j in zip(anchor_a, anchor_b)],
                        bool)
    place_errors = truth.compute_place_error(
        (pair.minutiae_a, pair.minutiae_b), (anchor_a[is_wrong], anchor_b[is_wrong]),
        (comparison["centre_a"], comparison["centre_b"]))
    output["e_top"][(pair.extractor, centre_comparison.is_oracle)] = place_errors[:diagnosis.TOP]
    output["e_wrong"][(pair.extractor, centre_comparison.is_oracle)] = place_errors
    output["place"].append(dict(
        pair.head, extractor=pair.extractor, oracle=centre_comparison.is_oracle,
        wrong=int(is_wrong.sum()),
        e_top_median=stats.compute_median_or_none(place_errors[:diagnosis.TOP]),
        e_wrong_median=stats.compute_median_or_none(place_errors),
        rho=stats.compute_spearman(comparison["match_ratio"][is_wrong], -place_errors)))


def _order_baseline(pair):
    """A2: the baseline at each k, with the region and the centre of the model."""
    square_side_px = _JOB["params"][0]
    description_a = descriptor.describe(pair.minutiae_a, *filters.MODEL, square_side_px)
    description_b = descriptor.describe(pair.minutiae_b, *filters.MODEL, square_side_px)
    true_anchor_pairs = truth.find_true_anchor_pairs_in_regions(
        pair.true_pairs, description_a, description_b)
    rows = []
    for baseline_k in baseline.K_VALUES:
        baseline_order = baseline.order_anchor_pairs(description_a, description_b, baseline_k)
        rows.append(
            dict(pair.head, extractor=pair.extractor, k=baseline_k,
                 k_used=baseline_order["k_used"], n_a=len(description_a["region_minutiae"]),
                 n_b=len(description_b["region_minutiae"]), G=len(true_anchor_pairs),
                 rank=truth.find_rank(baseline_order["anchor_a"], baseline_order["anchor_b"],
                                      true_anchor_pairs),
                 min_score=_find_min_score(baseline_order)))
    return rows


def _find_min_score(baseline_order):
    return float(baseline_order["score"][0]) if len(baseline_order["score"]) else None


def _measure_grid(pair):
    """A4: the model at each point of the grid."""
    rows = []
    for grid_side_px in _JOB["grid"]["sides"]:
        rows.extend(_measure_grid_side(pair, grid_side_px))
    return rows


def _measure_grid_side(pair, grid_side_px):
    description_a = descriptor.describe(pair.minutiae_a, *filters.MODEL, grid_side_px)
    description_b = descriptor.describe(pair.minutiae_b, *filters.MODEL, grid_side_px)
    true_anchor_pairs = truth.find_true_anchor_pairs_in_regions(
        pair.true_pairs, description_a, description_b)
    rows = []
    for sigma1_px, sigma2_deg in itertools.product(_JOB["grid"]["sigma1"],
                                                   _JOB["grid"]["sigma2"]):
        comparison = descriptor.compare(pair.minutiae_a, pair.minutiae_b, *filters.MODEL,
                                        grid_side_px, sigma1_px, sigma2_deg)
        rows.append(dict(
            pair.head, extractor=pair.extractor, side_px=grid_side_px, sigma1_px=sigma1_px,
            sigma2_deg=sigma2_deg, n_a=len(description_a["region_minutiae"]),
            n_b=len(description_b["region_minutiae"]), G=len(true_anchor_pairs),
            rank=truth.find_rank(comparison["anchor_a"], comparison["anchor_b"],
                                 true_anchor_pairs)))
    return rows


def _measure_impostor_pair(impostor_pair_index):
    """A3 on one impostor pair: each variant, and the baseline at each k."""
    name_a, name_b = _JOB["impostors"][impostor_pair_index]
    rows = []
    for extractor in templates.EXTRACTORS:
        pair = PairTask({"a": name_a, "b": name_b}, extractor,
                        _JOB["images"][name_a][extractor]["all"],
                        _JOB["images"][name_b][extractor]["all"])
        rows.extend(_compare_impostor_variants(pair))
        rows.extend(_order_impostor_baseline(pair))
    return rows


def _compare_impostor_variants(pair):
    square_side_px, distance_tolerance_px, angle_tolerance_deg = _JOB["params"]
    rows = []
    for region, angle in _JOB["variants"]:
        comparison = descriptor.compare(pair.minutiae_a, pair.minutiae_b, region, angle,
                                        square_side_px, distance_tolerance_px,
                                        angle_tolerance_deg)
        rows.append(dict(pair.head, extractor=pair.extractor, method="%s, %s" % (region, angle),
                         k=None, anchor_pairs_defined=comparison["anchor_pairs_defined"],
                         **_measure_match_ratios(comparison["match_ratio"]), min_score=None))
    return rows


def _order_impostor_baseline(pair):
    square_side_px = _JOB["params"][0]
    description_a = descriptor.describe(pair.minutiae_a, *filters.MODEL, square_side_px)
    description_b = descriptor.describe(pair.minutiae_b, *filters.MODEL, square_side_px)
    rows = []
    for baseline_k in baseline.K_VALUES:
        baseline_order = baseline.order_anchor_pairs(description_a, description_b, baseline_k)
        rows.append(dict(pair.head, extractor=pair.extractor, method="baseline", k=baseline_k,
                         anchor_pairs_defined=baseline_order["anchor_pairs_defined"],
                         max_R=None, n_R_threshold=None,
                         min_score=_find_min_score(baseline_order)))
    return rows


def _run_rotation_task(task):
    """A5 a to d on the rotation copies of one impression and extractor."""
    name, extractor = task
    minutiae_a = _JOB["images"][name][extractor]["all"]
    rows, top_errors_per_trial, all_errors_per_trial = [], [], []
    for rotation_copy, region in itertools.product(_JOB["rotations"][(name, extractor)],
                                                   REGIONS):
        run_trial = (diagnosis.run_reciprocal_rotation_trial
                     if rotation_copy["value"] == RECIPROCAL_ROTATION_DEG
                     else diagnosis.run_rotation_trial)
        row, top_errors, all_errors = run_trial(diagnosis.RotationCopy(
            minutiae_a, rotation_copy["b"], rotation_copy["source"]), region, _JOB["params"])
        rows.append(
            dict(row, impression=name, finger=corpus.parse_finger(name), extractor=extractor,
                 region=region, level=rotation_copy["level"], value=rotation_copy["value"]))
        top_errors_per_trial.append(top_errors)
        all_errors_per_trial.append(all_errors)
    return rows, top_errors_per_trial, all_errors_per_trial


# ------------------------------------------------------------ checks
def check_against_kept(part_a, measurements):
    """The rows that differ from the E1 trials and from step 6, by check,
    and the E1 trials."""
    logger.info("checks")
    context, genuine = part_a.context, measurements.genuine
    trials = trial.read_trials(os.path.join(
        runfiles.locate_output_dir(context.derived_root, "e1", context.subset_id),
        "trials.csv.gz"))
    step6_rows = _read_gzip_csv(os.path.join(
        runfiles.locate_output_dir(context.derived_root, "e1-real", context.subset_id),
        "rows.csv.gz"))
    checks = {"step6_rows_differ": check_step6(genuine.rows, step6_rows),
              "rotation_copies_differ": check_rotations(measurements.rotation.rows, trials),
              "grid_published_point_differs": check_grid(genuine.grid_rows, genuine.rows,
                                                         part_a.settings.published),
              "drift_differs": count_drift_differences(genuine.drift,
                                                       part_a.sources.e1_real_record)}
    return checks, trials


def _read_gzip_csv(path):
    with gzip.open(path, "rt", encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def check_step6(rows, step6_rows):
    """The rows without the oracle must be the rows of step 6 at tau = delta."""
    want = {(row["a"], row["b"], row["extractor"], row["region"], row["angle"]):
            (_parse_int_or_none(row["n_a"]), _parse_int_or_none(row["n_b"]),
             _parse_int_or_none(row["G"]), _parse_int_or_none(row["rank"]))
            for row in step6_rows if row["tau"] == "delta" and row["main_set"] == "True"}
    got = {(row["a"], row["b"], row["extractor"], row["region"], row["angle"]):
           (row["n_a"], row["n_b"], row["G"], row["rank"]) for row in rows if not row["oracle"]}
    return sum(1 for key in got if want.get(key) != got[key]) + len(set(want) - set(got))


def _parse_int_or_none(value):
    return int(value) if value not in ("", None) else None


def check_rotations(rows, trials):
    """The rotation copies must give the counts of the E1 trials."""
    want = {(row["impression"], row["extractor"], int(row["level"]), row["region"]):
            (row["n_a"], row["n_b"], row["G"], row["rank"])
            for row in trials if row["condition"] == "rotation" and not row["oracle"]
            and row["angle"] == "from_x_axis"}
    got = {(row["impression"], row["extractor"], int(row["level"]), row["region"]):
           (row["n_a"], row["n_b"], row["G"], row["rank"]) for row in rows}
    return sum(1 for key in got if want.get(key) != got[key])


def check_grid(grid_rows, rows, published):
    """The published point of the grid must give the rows of the model."""
    want = {(row["pair"], row["extractor"]): (row["n_a"], row["n_b"], row["G"], row["rank"])
            for row in rows
            if not row["oracle"] and (row["region"], row["angle"]) == filters.MODEL}
    got = {(row["pair"], row["extractor"]): (row["n_a"], row["n_b"], row["G"], row["rank"])
           for row in grid_rows
           if (row["side_px"], row["sigma1_px"], row["sigma2_deg"]) == published}
    return sum(1 for key in want if got.get(key) != want[key])


def count_drift_differences(drift, e1_real_record):
    """The drifts of the centre that differ from those of step 6."""
    kept = {(drift_row["a"], drift_row["b"]): drift_row
            for drift_row in e1_real_record["result"]["centroid_drift_px"]["pairs"]}
    return sum(1 for drift_row in drift for extractor in templates.EXTRACTORS
               if kept[(drift_row["a"], drift_row["b"])][extractor] != drift_row[extractor])


# ------------------------------------------------------------ statistics
def build_tables(part_a, measurements, trials):
    """A1 to A6."""
    settings, genuine = part_a.settings, measurements.genuine
    bootstrap = settings.bootstrap
    model_rows = [row for row in genuine.rows
                  if not row["oracle"] and (row["region"], row["angle"]) == filters.MODEL]
    a2 = build_a2_tables(genuine.base_rows, model_rows, bootstrap)
    return {"A1": {
        "tables": build_a1_tables(genuine.rows, settings.variants, bootstrap),
        "centroid_drift_px": {extractor: stats.summarise(
            [drift_row[extractor] for drift_row in genuine.drift])
                              for extractor in templates.EXTRACTORS}}, "A2": a2,
            "A3": build_a3(measurements, settings.variants, a2["chosen_k"]), "A4": dict(
                build_a4_tables(genuine.grid_rows, bootstrap, settings.published),
                grid={"side_px": settings.grid["sides"], "sigma1_px": settings.grid["sigma1"],
                      "sigma2_deg": settings.grid["sigma2"], "s_d_px": settings.s_d}),
            "A5": {"rotation": build_a5_rotation(measurements.rotation, bootstrap),
                   "real_pairs": build_a5_real(genuine, bootstrap)},
            "A6": dict(diagnosis.build_a6(trials, settings.variants, bootstrap), label="post hoc")}


def build_hit_cell(rows, bootstrap):
    return trial.build_hit_table(rows, bootstrap, list(RANK_CUTOFFS))


def compute_paired_gain(base, other, bootstrap):
    """hit@K of `other` minus hit@K of `base`, row by row."""
    if not base:
        return {}
    return {str(rank_cutoff): bootstrap.compute_mean_interval(
        stats.compute_hits(other, rank_cutoff) - stats.compute_hits(base, rank_cutoff), base)
            for rank_cutoff in RANK_CUTOFFS}


def _make_pair_key(row):
    return (row["pair"], row["extractor"])


def build_a1_tables(rows, variants, bootstrap):
    """A1 for each variant and extractor."""
    cells = []
    for (region, angle), extractor in itertools.product(variants, templates.EXTRACTORS):
        cell_rows = [row for row in rows if (row["region"], row["angle"],
                                             row["extractor"]) == (region, angle, extractor)]
        cells.append(dict({"region": region, "angle": angle, "extractor": extractor},
                          **build_a1_cell(cell_rows, bootstrap)))
    return cells


def build_a1_cell(cell_rows, bootstrap):
    """hit@K without and with the oracle centre, and the gain, for each
    subset of the main set."""
    base_rows = sorted([row for row in cell_rows if not row["oracle"]], key=_make_pair_key)
    oracle_rows = sorted([row for row in cell_rows if row["oracle"]], key=_make_pair_key)
    cell = {}
    for name, should_keep in list_a1_subsets().items():
        base_kept = [row for row in base_rows if should_keep(row)]
        oracle_kept = [row for row in oracle_rows if should_keep(row)]
        cell[name] = {"without_oracle": build_hit_cell(base_kept, bootstrap),
                      "with_oracle": build_hit_cell(oracle_kept, bootstrap),
                      "oracle_gain": compute_paired_gain(base_kept, oracle_kept, bootstrap)}
    return cell


def list_a1_subsets():
    """The subsets of the main set that A1 reports, each with its test of a row."""
    subsets = {"main_set": lambda row: True}
    for tercile in TERCILES:
        subsets["tercile_%d" % tercile] = lambda row, tercile=tercile: row["tercile"] == tercile
    subsets["direct"] = lambda row: row["provenance"] == "direct"
    return subsets


def build_a2_tables(base_rows, model_rows, bootstrap):
    """hit@K of the baseline for each k, the chosen k, and the model minus
    the baseline at that k."""
    per_k = [build_a2_cell(base_rows, baseline_k, bootstrap) for baseline_k in baseline.K_VALUES]
    best_hit20 = max(cell["hit20_mean_of_extractors"] for cell in per_k)
    chosen_k = min(cell["k"] for cell in per_k if cell["hit20_mean_of_extractors"] == best_hit20)
    versus = {}
    for extractor in templates.EXTRACTORS:
        model_cell_rows = sorted([row for row in model_rows if row["extractor"] == extractor],
                                 key=_make_pair_key)
        versus[extractor] = compute_model_gain(
            _select_baseline_rows(base_rows, chosen_k, extractor), model_cell_rows, bootstrap)
    return {"per_k": per_k, "chosen_k": chosen_k, "model_minus_baseline": versus}


def build_a2_cell(base_rows, baseline_k, bootstrap):
    cell = {"k": baseline_k}
    hit20_means = []
    for extractor in templates.EXTRACTORS:
        cell[extractor] = build_hit_cell(_select_baseline_rows(base_rows, baseline_k, extractor),
                                         bootstrap)
        hit20_means.append(cell[extractor]["hit"]["20"]["mean"])
    cell["hit20_mean_of_extractors"] = float(np.mean(hit20_means))
    return cell


def _select_baseline_rows(base_rows, baseline_k, extractor):
    return sorted([row for row in base_rows if row["k"] == baseline_k
                   and row["extractor"] == extractor], key=_make_pair_key)


def compute_model_gain(baseline_rows, model_rows, bootstrap):
    """hit@K of the model minus that of the baseline, pair by pair."""
    if [_make_pair_key(row)
        for row in baseline_rows] != [_make_pair_key(row) for row in model_rows]:
        raise ValueError("the baseline and the model rows are not the same pairs")
    return compute_paired_gain(baseline_rows, model_rows, bootstrap)


def build_a3(measurements, variants, chosen_k):
    genuine = measurements.genuine
    return {"label": "separation of max R, not identification accuracy",
            "impostor_pairs": len(measurements.impostor_pairs),
            "genuine_pairs": len(genuine.pair_indices),
            "variants": build_a3_tables(genuine.rows, measurements.impostor_rows, variants),
            "baseline": build_a3_baseline(genuine.base_rows, measurements.impostor_rows,
                                          chosen_k)}


def build_a3_tables(genuine, impostor_rows, variants):
    """max match_ratio and the count at the threshold, genuine main-set
    pairs against impostor pairs, and the separation of max match_ratio."""
    cells = []
    for (region, angle), extractor in itertools.product(variants, templates.EXTRACTORS):
        method = "%s, %s" % (region, angle)
        genuine_cell_rows = [row for row in genuine if not row["oracle"] and (
            row["region"], row["angle"], row["extractor"]) == (region, angle, extractor)]
        impostor_cell_rows = [row for row in impostor_rows
                              if row["method"] == method and row["extractor"] == extractor]
        cells.append(dict({"method": method, "extractor": extractor},
                          **separate_max_ratios(genuine_cell_rows, impostor_cell_rows)))
    return cells


def separate_max_ratios(genuine_rows, impostor_rows):
    genuine_max_ratios = _read_max_ratios(genuine_rows)
    impostor_max_ratios = _read_max_ratios(impostor_rows)
    return {
        "genuine": len(genuine_rows), "impostor": len(impostor_rows),
        "without_anchor_pairs": {"genuine": sum(row["max_R"] is None for row in genuine_rows),
                                 "impostor": sum(row["max_R"] is None for row in impostor_rows)},
        "max_R": {"genuine": stats.summarise(genuine_max_ratios),
                  "impostor": stats.summarise(impostor_max_ratios)},
        "n_R_threshold": {
            "genuine": stats.summarise([row["n_R_threshold"] for row in genuine_rows]),
            "impostor": stats.summarise([row["n_R_threshold"] for row in impostor_rows])},
        "separation_of_max_R": matching.compute_auc_at_1(genuine_max_ratios, impostor_max_ratios)}


def _read_max_ratios(rows):
    """max match_ratio of each row; 0 for a row without an anchor pair."""
    return [0.0 if row["max_R"] is None else row["max_R"] for row in rows]


def build_a3_baseline(base_rows, impostor_rows, chosen_k):
    """The smallest score of the baseline at the chosen k, genuine against
    impostor pairs, and its separation."""
    cells = []
    for extractor in templates.EXTRACTORS:
        genuine_cell_rows = [row for row in base_rows
                             if row["k"] == chosen_k and row["extractor"] == extractor]
        impostor_cell_rows = [row for row in impostor_rows if row["method"] == "baseline"
                              and row["k"] == chosen_k and row["extractor"] == extractor]
        cells.append(dict({"method": "baseline", "k": chosen_k, "extractor": extractor},
                          **separate_min_scores(genuine_cell_rows, impostor_cell_rows)))
    return cells


def separate_min_scores(genuine_rows, impostor_rows):
    genuine_min_scores = _read_min_scores(genuine_rows)
    impostor_min_scores = _read_min_scores(impostor_rows)
    return {"genuine": len(genuine_rows), "impostor": len(impostor_rows),
            "min_score": {"genuine": stats.summarise(
                [score for score in genuine_min_scores if math.isfinite(score)]),
                          "impostor": stats.summarise(
                              [score for score in impostor_min_scores
                               if math.isfinite(score)])},
            "separation_of_min_score": matching.compute_auc_at_1(
                [-score for score in genuine_min_scores],
                [-score for score in impostor_min_scores])}


def _read_min_scores(rows):
    """The smallest score of each row; infinity for a row without one."""
    return [math.inf if row["min_score"] is None else row["min_score"] for row in rows]


def build_a4_tables(grid_rows, bootstrap, published):
    """hit@20 at each point of the grid, the best point, the plateau and the
    published point, for each extractor and for their mean."""
    rows_by_setting = {}
    for row in grid_rows:
        rows_by_setting.setdefault((row["side_px"], row["sigma1_px"], row["sigma2_deg"]),
                                   []).append(row)
    out = {}
    for who in list(templates.EXTRACTORS) + ["mean_of_extractors"]:
        cells = [build_a4_cell(rows_by_setting[setting], who, bootstrap)
                 for setting in sorted(rows_by_setting)]
        out[who] = find_plateau(cells, published)
    return out


def build_a4_cell(setting_rows, who, bootstrap):
    """hit@20 at one point of the grid, with the percentiles and the
    standard deviation of its bootstrap means, and chance."""
    first = setting_rows[0]
    if who == "mean_of_extractors":
        bootstrap_means, chance20, mean = measure_mean_of_extractors(setting_rows, bootstrap)
    else:
        bootstrap_means, chance20, mean = measure_extractor_hit20(setting_rows, who, bootstrap)
    return {"side_px": first["side_px"], "sigma1_px": first["sigma1_px"],
            "sigma2_deg": first["sigma2_deg"], "hit20": mean,
            "lo": float(np.percentile(bootstrap_means, diagnosis.INTERVAL_LOW_PERCENT)),
            "hi": float(np.percentile(bootstrap_means, diagnosis.INTERVAL_HIGH_PERCENT)),
            "se": float(np.std(bootstrap_means, ddof=1)), "chance20": chance20}


def measure_mean_of_extractors(setting_rows, bootstrap):
    """The bootstrap means, chance and hit@20 of the mean of the extractors,
    pair by pair."""
    rows_per_extractor = [
        sorted([row for row in setting_rows if row["extractor"] == extractor],
               key=_make_pair_key) for extractor in templates.EXTRACTORS]
    hits = np.mean([stats.compute_hits(extractor_rows, GRID_RANK_CUTOFF)
                    for extractor_rows in rows_per_extractor], axis=0)
    bootstrap_means = bootstrap.compute_cluster_means(hits, rows_per_extractor[0])
    chance20 = float(np.mean([stats.compute_chances(extractor_rows, GRID_RANK_CUTOFF).mean()
                              for extractor_rows in rows_per_extractor]))
    return bootstrap_means, chance20, float(hits.mean())


def measure_extractor_hit20(setting_rows, extractor, bootstrap):
    """The bootstrap means, chance and hit@20 of one extractor."""
    extractor_rows = sorted([row for row in setting_rows if row["extractor"] == extractor],
                            key=_make_pair_key)
    bootstrap_means = bootstrap.compute_cluster_means(
        stats.compute_hits(extractor_rows, GRID_RANK_CUTOFF), extractor_rows)
    chance20 = float(stats.compute_chances(extractor_rows, GRID_RANK_CUTOFF).mean())
    return (bootstrap_means, chance20,
            float(stats.compute_hits(extractor_rows, GRID_RANK_CUTOFF).mean()))


def find_plateau(cells, published):
    """The best cell, the plateau within one standard deviation of it, and
    the published point."""
    best_hit20 = max(cell["hit20"] for cell in cells)
    best_cell = [cell for cell in cells if cell["hit20"] == best_hit20][0]
    plateau = [cell for cell in cells if cell["hit20"] >= best_cell["hit20"] - best_cell["se"]]
    published_cell = [cell for cell in cells if (cell["side_px"], cell["sigma1_px"],
                                                 cell["sigma2_deg"]) == published][0]
    return {"cells": cells, "best": best_cell, "plateau_size": len(plateau),
            "plateau": [[cell["side_px"], cell["sigma1_px"], cell["sigma2_deg"]]
                        for cell in plateau], "published": published_cell,
            "published_on_plateau": published_cell["hit20"]
            >= best_cell["hit20"] - best_cell["se"]}


def build_a5_rotation(rotation, bootstrap):
    """A5 a to d over the cells of region, extractor and rotation."""
    trials_by_cell = {}
    for trial_index, row in enumerate(rotation.rows):
        trials_by_cell.setdefault((row["region"], row["extractor"], row["value"]),
                                  []).append(trial_index)
    return [build_a5_cell(rotation, trial_indices, bootstrap)
            for _, trial_indices in sorted(trials_by_cell.items())]


def build_a5_cell(rotation, trial_indices, bootstrap):
    cell_rows = [rotation.rows[trial_index] for trial_index in trial_indices]
    first = cell_rows[0]
    cell = {"region": first["region"], "angle": diagnosis.ANGLE, "extractor": first["extractor"],
            "rotation_deg": first["value"], "trials": len(cell_rows),
            "a": measure_a5a(rotation, trial_indices, bootstrap),
            "c": {"overlap_mean": float(np.mean([row["overlap"] for row in cell_rows])),
                  "overlap_random_mean": float(np.mean(
                      [row["overlap_random"] for row in cell_rows]))}}
    cell["b"] = measure_a5b(cell_rows, bootstrap)
    if first["value"] == RECIPROCAL_ROTATION_DEG:
        cell["d"] = measure_a5d(cell_rows)
    return cell


def measure_a5a(rotation, trial_indices, bootstrap):
    """a: the place error of the top 20 against that of all anchor pairs."""
    cell_rows = [rotation.rows[trial_index] for trial_index in trial_indices]
    top_errors = np.concatenate(
        [rotation.top_errors[trial_index] for trial_index in trial_indices])
    all_errors = np.concatenate(
        [rotation.all_errors[trial_index] for trial_index in trial_indices])
    with_median = [row for row in cell_rows if row["e_top_median"] is not None]
    differences = np.array(
        [row["e_top_median"] - row["e_all_median"] for row in with_median], float)
    a5a = {"e_top_median_px": float(np.median(top_errors)),
           "e_all_median_px": float(np.median(all_errors)),
           "ratio": float(np.median(top_errors) / np.median(all_errors)),
           "per_trial_difference_px": bootstrap.compute_mean_interval(differences, with_median)}
    a5a["holds"] = a5a["per_trial_difference_px"]["hi"] < 0.0
    return a5a


def measure_a5b(cell_rows, bootstrap):
    """b: hit@20 against chance in the inner and the outer half."""
    half = {}
    for half_name in ("inner", "outer"):
        hits = np.array([row["rank_" + half_name] is not None
                         and row["rank_" + half_name] <= diagnosis.TOP for row in cell_rows],
                        float)
        chances = np.array([stats.compute_chance(row["N"], row["G_" + half_name], diagnosis.TOP)
                            for row in cell_rows], float)
        half[half_name] = {"hit20": bootstrap.compute_mean_interval(hits, cell_rows),
                           "chance20": float(chances.mean()),
                           "hit20_minus_chance": bootstrap.compute_mean_interval(
                               hits - chances, cell_rows)}
    half["median_split_radius_px"] = stats.compute_median_or_none(
        [row["radius_median_px"] for row in cell_rows if row["radius_median_px"] is not None])
    half["holds"] = (half["outer"]["hit20_minus_chance"]["hi"] < 0.0
                     <= half["inner"]["hit20_minus_chance"]["hi"])
    return half


def measure_a5d(cell_rows):
    """d: the wrong anchor pairs of the top 20 whose matching takes the
    reciprocal neighbour pair."""
    totals = {key: sum(row["reciprocal"][key] for row in cell_rows)
              for key in ("wrong_top", "applicable", "contains", "contains_score_zero")}
    score_maxima = [row["reciprocal"]["contains_score_max"] for row in cell_rows
                    if row["reciprocal"]["contains_score_max"] is not None]
    totals["contains_score_max"] = max(score_maxima) if score_maxima else None
    totals["share_of_wrong_top"] = (totals["contains"] / totals["wrong_top"]
                                    if totals["wrong_top"] else None)
    totals["share_of_applicable"] = (totals["contains"] / totals["applicable"]
                                     if totals["applicable"] else None)
    totals["share_at_score_zero"] = (totals["contains_score_zero"] / totals["contains"]
                                     if totals["contains"] else None)
    return totals


def build_a5_real(genuine, bootstrap):
    """A5 e and f on the main-set pairs, without and with the oracle."""
    return [build_a5_real_cell(genuine, (extractor, is_oracle), bootstrap)
            for extractor, is_oracle in itertools.product(templates.EXTRACTORS, (False, True))]


def build_a5_real_cell(genuine, key, bootstrap):
    extractor, is_oracle = key
    cell_rows = [row for row in genuine.place
                 if row["extractor"] == extractor and row["oracle"] == is_oracle]
    keys = [(row["pair"], extractor, is_oracle) for row in cell_rows]
    top_errors = np.concatenate([genuine.place_errors_top[place_key] for place_key in keys])
    wrong_errors = np.concatenate([genuine.place_errors_wrong[place_key] for place_key in keys])
    with_median = [row for row in cell_rows if row["e_top_median"] is not None]
    rows_with_rho = [row for row in cell_rows if row["rho"] is not None]
    cell = {"extractor": extractor, "oracle": is_oracle, "comparisons": len(cell_rows),
            "e": {"e_top_wrong_median_px": float(np.median(top_errors)),
                  "e_wrong_median_px": float(np.median(wrong_errors)),
                  "ratio": float(np.median(top_errors) / np.median(wrong_errors)),
                  "per_comparison_difference_px": bootstrap.compute_mean_interval(
                      [row["e_top_median"] - row["e_wrong_median"] for row in with_median],
                      with_median)},
            "f": {"comparisons_with_rho": len(rows_with_rho),
                  "rho": bootstrap.compute_median_interval([row["rho"] for row in rows_with_rho],
                                                           rows_with_rho)}}
    cell["e"]["holds"] = cell["e"]["per_comparison_difference_px"]["hi"] < 0.0
    return cell


# ------------------------------------------------------------ the outputs
def write_outputs(part_a, measurements, result):
    """The tables and the record of the run, settled against the kept ones:
    (outcome, output_dir, record)."""
    context = part_a.context
    record = build_record(part_a)
    output = runfiles.open_output(context.derived_root, "development", context.subset_id)
    result["files_sha256"] = runfiles.write_tables(output, list_tables(measurements))
    record["result"] = result
    return (runfiles.settle_timed_record(output, record, context.started), output.output_dir,
            record)


def list_tables(measurements):
    """The rows of each task as a table: {file name: (fields, rows)}."""
    genuine = measurements.genuine
    return {"genuine.csv.gz": (GENUINE_FIELDS, genuine.rows),
            "baseline.csv.gz": (BASELINE_FIELDS, genuine.base_rows),
            "grid.csv.gz": (GRID_FIELDS, genuine.grid_rows),
            "impostors.csv.gz": (IMPOSTOR_FIELDS, measurements.impostor_rows),
            "rotation.csv.gz": (ROTATION_FIELDS, measurements.rotation.rows),
            "place.csv.gz": (PLACE_FIELDS, genuine.place)}


def build_record(part_a):
    """The record of the run without its result."""
    context, sources = part_a.context, part_a.sources
    code, is_provisional = trial.collect_code_provenance(
        context.repo_root, runfiles.CodeScope(MODULES, SERIAL_VARIABLE))
    is_provisional = is_provisional or is_any_source_provisional(sources)
    declaration = context.declaration
    return {
        "record": {"kind": "RECS-4 Part A", "created": datetime.date.today().isoformat(),
                   "provisional": is_provisional}, "brief": BRIEF,
        "declaration": context.declaration_file,
        "dataset": templates.describe_dataset(context.subset_id, sources.resolved),
        "manifests_verified_before_run": sources.verified, "inputs": sources.inputs,
        "code": code, "e0": {"record_sha256": sources.e0["record_sha256"]},
        "levels": {"sha256": sources.levels.sha256},
        "e1_trials": {"record_sha256": corpus.compute_sha256(locate_record(context, "e1"))},
        "e1_real": {"record_sha256": corpus.compute_sha256(locate_record(context, "e1-real"))},
        "seed": declaration["random"]["seed"], "parameters": dict(declaration["descriptor"]),
        "conventions": describe_conventions()}


def is_any_source_provisional(sources):
    return (sources.e1_record["record"]["provisional"]
            or sources.e1_real_record["record"]["provisional"]
            or sources.levels.record["record"]["provisional"]
            or sources.e0["record"]["record"]["provisional"]
            or any(extractor_input["extraction_provisional"]
                   for extractor_input in sources.inputs.values()))


def describe_conventions():
    return {"K": list(RANK_CUTOFFS), "top": diagnosis.TOP, "baseline_k": list(baseline.K_VALUES),
            "grid_side_px": list(GRID_SIDES_PX),
            "grid_sigma1_factors": list(GRID_SIGMA1_FACTORS),
            "grid_sigma2_deg": list(GRID_SIGMA2_DEG),
            "shift_bins_px": diagnosis.list_shift_bins_px(),
            "bootstrap": "by finger, 2000 draws, seed and stream of E1"}


def write_tracked(repo_root, record):
    """runs/<id>/results.json, with the counts of the pairs of A3."""
    run_id = runfiles.make_run_id("development", record["dataset"]["id"],
                                  record["code"]["revision"])
    return runfiles.write_tracked(repo_root, describe_tracked_run(record, run_id))


def describe_tracked_run(record, run_id):
    code, result = record["code"], record["result"]
    return {
        "run_id": run_id, "dataset_id": record["dataset"]["id"], "set": record["dataset"]["set"],
        "protocol_id": "Brief %s: development, report only" % BRIEF,
        "declaration": record["declaration"], "metric_id": None, "statistics": STATISTICS,
        "code_revision": code["revision"], "dirty": code["dirty"],
        "provisional": record["record"]["provisional"], "seed": record["seed"],
        "n_genuine": result["A3"]["genuine_pairs"], "n_impostor": result["A3"]["impostor_pairs"],
        "tools": record["inputs"], "descriptor_kernel": code["descriptor_kernel"],
        "manifests_verified_before_run": record["manifests_verified_before_run"],
        "e0": record["e0"], "levels": record["levels"], "e1_trials": record["e1_trials"],
        "e1_real": record["e1_real"], "parameters": record["parameters"],
        "conventions": record["conventions"], "result": record["result"],
        "wall_seconds": record["wall_seconds"]}
