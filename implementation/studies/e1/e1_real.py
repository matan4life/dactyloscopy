"""Step 6 of E1 (`experiments/E1-known-transforms.toml`, [real_pairs]): the
six variants on the genuine pairs of fvc2002/DB1_B with a ground truth, at
the published parameters, and P7.

- A true anchor pair is an E0 true pair at tau with both minutiae in their
  regions. tau is delta; 5 and 12 px are a sensitivity.
- The gate on from_minutia_direction comes first: over the main set, the
  median turned difference of its angle between the true anchor pairs and
  their true neighbours must be below the E0 direction tolerance.
- The main set and the other pairs are reported apart.
- P7 compares hit@20 of the main set with that of the joint condition of the
  E1 trials, by a cluster bootstrap over the fingers of both.

Outputs: `derived/recs/e1-real/<subset>/` and
`runs/<date>-<subset>-E1-real-<rev7>/results.json`.
"""
import datetime
import itertools
import json
import logging
import os
import time
from typing import NamedTuple

import numpy as np

from implementation.common import corpus, declarations, pool, rigid, runfiles, stats
from implementation.descriptor import descriptor, trial, truth
from implementation.extraction import templates
from implementation.studies.e1 import e1

logger = logging.getLogger(__name__)

MODULE = "implementation/studies/e1/e1_real.py"
MODULES = ("implementation/descriptor/descriptor.py", "implementation/studies/e1/e1.py", MODULE)
SERIAL_VARIABLE = "E1_REAL_SERIAL"
TAUS = ("delta", "5", "12")
TERCILES = (1, 2, 3)
ROW_FIELDS = ("a", "b", "finger", "extractor", "region", "angle", "tau", "main_set",
              "provenance", "tercile", "disputed", "n_a", "n_b", "G", "rank")
_JOB = {}
INTERVAL_LOW_PERCENT = 2.5    # the 95 % percentile interval of the bootstrap
INTERVAL_HIGH_PERCENT = 97.5
N_DISPUTED_PAIRS = 7          # [real_pairs]: 7 disputed pairs, 5 with 110_6 and 2 with 103_6
DISPUTED_BY_B = {"110_6.tif": 5, "103_6.tif": 2}


class StepSources(NamedTuple):
    """What step 6 reads: the sources of E1, the record of the E1 trials,
    and the pairs that the image test disputed, with the path of its file."""
    common: e1.Sources
    e1_record: dict
    diagnose_path: str
    disputed: list


class Comparisons(NamedTuple):
    """The pairs with a ground truth, the row of each comparison, the A3
    differences of the main set by (extractor, region), and the drift of the
    centre of each pair."""
    pair_indices: list
    rows: list
    a3: dict
    drift: list


class PairVariant(NamedTuple):
    pair_index: int
    extractor: str
    variant: tuple


class Descriptions(NamedTuple):
    """The comparison of a pair in one variant, and the descriptions of a and b."""
    comparison: dict
    description_a: dict
    description_b: dict


class Cell(NamedTuple):
    region: str
    angle: str
    extractor: str


def run(repo_root, subset_id, derived_root):
    """Step 6 on `subset_id`: (outcome, output_dir, record, tracked)."""
    e1.check_subset(subset_id)
    started = time.time()
    declaration, declaration_file = declarations.read(repo_root, e1.DECLARATION)
    context = runfiles.RunContext(repo_root, subset_id, derived_root, declaration,
                                  declaration_file, started)
    sources = read_sources(context)
    comparisons = compare_pairs(declaration, sources)
    analysis = analyse(context, sources, comparisons)
    record = build_record(context, sources)
    output = runfiles.open_output(context.derived_root, "e1-real", context.subset_id)
    rows_sha256 = runfiles.write_gzip_csv(os.path.join(output.partial_dir, "rows.csv.gz"),
                                          ROW_FIELDS, comparisons.rows)
    record["result"] = dict(count_pairs(sources, comparisons), rows_csv_sha256=rows_sha256,
                            **analysis)
    outcome = runfiles.settle_timed_record(output, record, context.started)
    tracked = write_tracked(repo_root, record)
    logger.info("%s: %s", outcome, output.output_dir)
    return outcome, output.output_dir, record, tracked


# ------------------------------------------------------------ the sources
def read_sources(context):
    """The subset, the E0 run, the E1 trials, the templates and the pairs
    that the image test disputed, each checked."""
    resolved, verified, expected = templates.resolve_and_verify(context.repo_root,
                                                                context.subset_id)
    e0 = trial.read_e0(context)
    e1_record = read_e1_record(context)
    directories, inputs = templates.load_checked_inputs(context.derived_root, context.subset_id,
                                                        e0)
    names = sorted(expected)
    images = templates.load_images(directories, names)
    templates.read_genuine_pairs(resolved, expected, e0)
    diagnose_path, disputed = read_disputed_pairs(context)
    return StepSources(e1.Sources(resolved, verified, names, e0, inputs, images), e1_record,
                       diagnose_path, disputed)


def read_e1_record(context):
    """The record of the E1 trials: of this declaration, and without a stop."""
    with open(locate_e1_record(context), encoding="utf-8") as file:
        e1_record = json.load(file)
    if e1_record["declaration"]["sha256"] != context.declaration_file["sha256"]:
        raise ValueError("the E1 trials were run under another declaration")
    if e1_record["result"]["stops"]:
        raise ValueError("the E1 trials stopped: %s" % e1_record["result"]["stops"])
    return e1_record


def locate_e1_record(context):
    return os.path.join(runfiles.locate_output_dir(context.derived_root, "e1", context.subset_id),
                        "record.json")


def read_disputed_pairs(context):
    """The path of the diagnosis and the pairs it disputes, which must be
    those of the declaration."""
    diagnose_path = os.path.join(
        runfiles.locate_output_dir(context.derived_root, "diagnose", context.subset_id),
        "diagnose.json")
    with open(diagnose_path, encoding="utf-8") as file:
        disputed = find_disputed_pairs(json.load(file))
    counts_by_b = {name_b: sum(name_b in pair for pair in disputed) for name_b in DISPUTED_BY_B}
    if len(disputed) != N_DISPUTED_PAIRS or counts_by_b != DISPUTED_BY_B:
        raise ValueError("the disputed pairs are not those of the declaration: %s" % disputed)
    return diagnose_path, disputed


def find_disputed_pairs(diagnose):
    """The main-set pairs whose alignment the image test disputed: the rows of
    versus_attempt_3 in the main set whose `near` is neither the image's
    choice nor both."""
    return sorted((row["a"], row["b"]) for row in diagnose["versus_attempt_3"]["rows"]
                  if row["main_set"] and row["near"] not in ("the image's choice", "both"))


# ------------------------------------------------------------ the comparisons
def compare_pairs(declaration, sources):
    """Every variant and tau of each pair with a ground truth, in the pool."""
    e0 = sources.common.e0
    parameters = trial.read_descriptor_parameters(declaration)
    variants = e1.list_variants(declaration)
    pair_indices = [pair_index for pair_index, pair_record in enumerate(e0["pairs"])
                    if pair_record["provenance"]]
    _JOB.clear()
    _JOB.update(records=e0["pairs"], lists=e0["true_pairs"], images=sources.common.images,
                params=parameters, variants=variants, disputed=set(sources.disputed))
    comparisons = Comparisons(pair_indices, [], {}, [])
    try:
        for pair_index, pair_output in zip(
                pair_indices, pool.run(pair_indices, _run_pair_task, SERIAL_VARIABLE)):
            collect_pair_output(comparisons, e0["pairs"][pair_index], pair_output)
    finally:
        _JOB.clear()
    logger.info("%d pairs with a ground truth, %d rows", len(pair_indices),
                len(comparisons.rows))
    return comparisons


def collect_pair_output(comparisons, pair_record, pair_output):
    """Adds the rows, the A3 differences of a main-set pair and the drift of
    one pair to `comparisons`."""
    pair_rows, pair_a3, pair_drift = pair_output
    comparisons.rows.extend(pair_rows)
    if pair_record.get("main_set"):
        for key, differences in pair_a3.items():
            comparisons.a3.setdefault(key, []).extend(differences)
    comparisons.drift.append({"a": pair_record["a"], "b": pair_record["b"],
                              "main_set": bool(pair_record.get("main_set")), **pair_drift})


def _run_pair_task(pair_index):
    """Every variant and tau of one pair and both extractors."""
    rows, a3, drift = [], {}, {}
    for extractor, variant in itertools.product(templates.EXTRACTORS, _JOB["variants"]):
        variant_rows, differences, drift_px = _compare_pair_variant(
            PairVariant(pair_index, extractor, variant))
        rows.extend(variant_rows)
        if differences is not None:
            a3[(extractor, variant[0])] = differences
        if drift_px is not None:
            drift[extractor] = drift_px
    return rows, a3, drift


def _compare_pair_variant(task):
    """The row of each tau, the A3 differences of from_minutia_direction at
    tau = delta, and the drift of the centre in the first variant."""
    pair_record = _JOB["records"][task.pair_index]
    descriptions = _describe_pair(pair_record, task)
    true_pairs = _JOB["lists"][str(task.pair_index)][task.extractor]
    head = _describe_row(pair_record, task, descriptions)
    rows, differences = [], None
    for tau in TAUS:
        true_anchor_pairs = (truth.find_true_anchor_pairs(
            true_pairs[tau], descriptions.description_a["region_minutiae"],
            descriptions.description_b["region_minutiae"])
                             if descriptions.comparison["anchor_pairs_defined"] else [])
        rows.append(dict(head, tau=tau, G=len(true_anchor_pairs), rank=find_true_anchor_rank(
            descriptions.comparison, true_anchor_pairs)))
        if tau == "delta" and task.variant[1] == "from_minutia_direction":
            differences = truth.compute_a3_differences(
                descriptions.description_a, descriptions.description_b, true_anchor_pairs)
    drift_px = (measure_drift(pair_record["transform"], descriptions)
                if task.variant == _JOB["variants"][0] else None)
    return rows, differences, drift_px


def _describe_pair(pair_record, task):
    square_side_px, distance_tolerance_px, angle_tolerance_deg = _JOB["params"]
    region, angle = task.variant
    minutiae_a = _JOB["images"][pair_record["a"]][task.extractor]["all"]
    minutiae_b = _JOB["images"][pair_record["b"]][task.extractor]["all"]
    comparison = descriptor.compare(minutiae_a, minutiae_b, region, angle, square_side_px,
                                    distance_tolerance_px, angle_tolerance_deg)
    return Descriptions(comparison, descriptor.describe(minutiae_a, region, angle, square_side_px),
                        descriptor.describe(minutiae_b, region, angle, square_side_px))


def _describe_row(pair_record, task, descriptions):
    """The columns of a row that do not depend on tau."""
    name_a, name_b = pair_record["a"], pair_record["b"]
    return {"a": name_a, "b": name_b, "finger": corpus.parse_finger(name_a),
            "extractor": task.extractor, "region": task.variant[0], "angle": task.variant[1],
            "main_set": bool(pair_record.get("main_set")),
            "provenance": pair_record["provenance"], "tercile": pair_record.get("tercile"),
            "disputed": (name_a, name_b) in _JOB["disputed"],
            "n_a": len(descriptions.description_a["region_minutiae"]),
            "n_b": len(descriptions.description_b["region_minutiae"])}


def find_true_anchor_rank(comparison, true_anchor_pairs):
    true_set = set(true_anchor_pairs)
    for position, (i, j) in enumerate(zip(comparison["anchor_a"], comparison["anchor_b"])):
        if (int(i), int(j)) in true_set:
            return position + 1
    return None


def measure_drift(transform, descriptions):
    """The distance from T(c_a) to c_b."""
    moved_centre_a = rigid.apply_transform(transform,
                                           descriptions.description_a["centre"][None])[0]
    return float(np.hypot(*(moved_centre_a - descriptions.description_b["centre"])))


# ------------------------------------------------------------ the analysis
def analyse(context, sources, comparisons):
    """The A3 gate, the tables of the variants, P7 and the drift of the centre."""
    declaration = context.declaration
    gate, stops = check_a3_gate(comparisons.a3, sources.common.e0["record"]["result"]["tolerance"])
    bootstrap = e1.draw_bootstrap(declaration, sources.common.names)
    rank_cutoffs = e1.read_rank_cutoffs(declaration)
    trials = trial.read_trials(os.path.join(
        runfiles.locate_output_dir(context.derived_root, "e1", context.subset_id),
        "trials.csv.gz"))
    cells = [Cell(region, angle, extractor) for (region, angle), extractor
             in itertools.product(e1.list_variants(declaration), templates.EXTRACTORS)]
    tables = [dict(cell._asdict(), **build_table(select_cell_rows(comparisons.rows, cell),
                                                 bootstrap, rank_cutoffs)) for cell in cells]
    p7_cells = [dict(compute_p7(select_main_delta_rows(select_cell_rows(comparisons.rows, cell)),
                                select_joint_rows(trials, cell), bootstrap), **cell._asdict())
                for cell in cells]
    return {"a3_gate": gate, "stops": stops,
            "disputed_by_the_image_test": [list(pair) for pair in sources.disputed],
            "tables": tables,
            "P7": {"cells": p7_cells, "holds": all(cell["holds"] for cell in p7_cells)},
            "centroid_drift_px": {"main_set": summarise_drift(comparisons.drift),
                                  "pairs": comparisons.drift}}


def check_a3_gate(a3, tolerance):
    """For each extractor and region: the median A3 difference below the E0
    direction tolerance. Returns the gate and its stops."""
    gate = {}
    for (extractor, region), differences in sorted(a3.items()):
        median_deg = float(np.median(differences)) if differences else None
        tolerance_deg = tolerance[extractor]["direction_deg"]
        gate["%s, %s" % (extractor, region)] = {
            "median_deg": median_deg, "pairs": len(differences), "tolerance_deg": tolerance_deg,
            "holds": median_deg is not None and median_deg < tolerance_deg}
    is_gate_holding = all(gate_cell["holds"] for gate_cell in gate.values())
    return gate, [] if is_gate_holding else ["the from_minutia_direction gate fails"]


def select_cell_rows(rows, cell):
    return [row for row in rows if (row["region"], row["angle"], row["extractor"]) == cell]


def select_main_delta_rows(cell_rows):
    return [row for row in cell_rows if row["main_set"] and row["tau"] == "delta"]


def select_joint_rows(trials, cell):
    """The E1 trials of the joint condition without the oracle, in one cell."""
    return [row for row in trials if row["condition"] == "joint" and not row["oracle"]
            and (row["region"], row["angle"], row["extractor"]) == cell]


def build_table(cell_rows, bootstrap, rank_cutoffs):
    """hit@K of the main set at tau = delta: overall, by tercile, for the
    direct pairs and without the disputed pairs; at the other taus; and
    outside the main set."""
    main_rows = [row for row in cell_rows if row["main_set"]]
    main_delta_rows = select_main_delta_rows(cell_rows)
    return {
        "main_set": _build_hit_table(main_delta_rows, bootstrap, rank_cutoffs),
        "by_tercile": {str(tercile): _build_hit_table(
            [row for row in main_delta_rows if row["tercile"] == tercile], bootstrap,
            rank_cutoffs) for tercile in TERCILES},
        "direct": _build_hit_table([row for row in main_delta_rows
                                    if row["provenance"] == "direct"], bootstrap, rank_cutoffs),
        "without_disputed": _build_hit_table(
            [row for row in main_delta_rows if not row["disputed"]], bootstrap,
            [e1.HIT_RANK_CUTOFF]),
        "tau": {tau: _build_hit_table([row for row in main_rows if row["tau"] == tau], bootstrap,
                                      rank_cutoffs) for tau in TAUS[1:]},
        "outside_main_set": _build_hit_table(
            [row for row in cell_rows if not row["main_set"] and row["tau"] == "delta"],
            bootstrap, rank_cutoffs)}


def _build_hit_table(rows, bootstrap, rank_cutoffs):
    return trial.build_hit_table(rows, bootstrap, rank_cutoffs)


def compute_p7(real_rows, joint_rows, bootstrap):
    """hit@20 of the real main-set pairs minus that of the joint condition,
    with one bootstrap draw of the fingers for both."""
    real_hit_sums, real_counts, real_hit20 = _sum_hits_by_finger(real_rows, bootstrap.fingers)
    joint_hit_sums, joint_counts, joint_hit20 = _sum_hits_by_finger(joint_rows, bootstrap.fingers)
    draws = bootstrap.draws
    bootstrap_differences = (real_hit_sums[draws].sum(1) / np.maximum(real_counts[draws].sum(1), 1)
                             - joint_hit_sums[draws].sum(1)
                             / np.maximum(joint_counts[draws].sum(1), 1))
    low, high = (float(np.percentile(bootstrap_differences, INTERVAL_LOW_PERCENT)),
                 float(np.percentile(bootstrap_differences, INTERVAL_HIGH_PERCENT)))
    return {"real_hit20": real_hit20, "joint_hit20": joint_hit20,
            "difference": real_hit20 - joint_hit20, "lo": low, "hi": high, "holds": low <= 0.0}


def _sum_hits_by_finger(rows, fingers):
    """The hits@20 of each finger, the rows of each finger, and hit@20."""
    n_fingers = len(fingers)
    hits = stats.compute_hits(rows, e1.HIT_RANK_CUTOFF)
    finger_indices = stats.find_finger_indices(rows, fingers)
    return (np.bincount(finger_indices, weights=hits, minlength=n_fingers),
            np.bincount(finger_indices, minlength=n_fingers).astype(float), float(hits.mean()))


def summarise_drift(drift):
    return {extractor: stats.summarise(
        [drift_row[extractor] for drift_row in drift if drift_row["main_set"]])
            for extractor in templates.EXTRACTORS}


# ------------------------------------------------------------ the outputs
def count_pairs(sources, comparisons):
    """The pairs with a ground truth, and those of the main set."""
    pair_records = sources.common.e0["pairs"]
    return {"pairs_with_a_ground_truth": len(comparisons.pair_indices),
            "main_set": sum(1 for pair_index in comparisons.pair_indices
                            if pair_records[pair_index].get("main_set"))}


def build_record(context, sources):
    """The record of the run without its result."""
    common = sources.common
    code, is_provisional = trial.collect_code_provenance(
        context.repo_root, runfiles.CodeScope(MODULES, SERIAL_VARIABLE))
    is_provisional = (
        is_provisional or sources.e1_record["record"]["provisional"]
        or common.e0["record"]["record"]["provisional"]
        or e1.is_any_input_provisional(common.inputs))
    declaration = context.declaration
    return {
        "record": {"kind": "E1 real pairs", "created": datetime.date.today().isoformat(),
                   "provisional": is_provisional}, "declaration": context.declaration_file,
        "dataset": templates.describe_dataset(context.subset_id, common.resolved),
        "manifests_verified_before_run": common.verified, "inputs": common.inputs,
        "code": code, "e0": {"record_sha256": common.e0["record_sha256"]},
        "e1_trials": {"record_sha256": corpus.compute_sha256(locate_e1_record(context))},
        "diagnose": {"sha256": corpus.compute_sha256(sources.diagnose_path)},
        "seed": declaration["random"]["seed"], "parameters": dict(declaration["descriptor"])}


def write_tracked(repo_root, record):
    """runs/<id>/results.json: counts and distributions only."""
    result = record["result"]
    run_id = runfiles.make_run_id("E1-real", record["dataset"]["id"],
                                  record["code"]["revision"])
    tracked = e1.describe_tracked_run(record, run_id, "E1-known-transforms v1, step 6")
    tracked.update(n_genuine=result["main_set"], n_impostor=0, e1_trials=record["e1_trials"],
                   diagnose=record["diagnose"], a3_gate=result["a3_gate"], stops=result["stops"],
                   disputed_by_the_image_test=result["disputed_by_the_image_test"],
                   tables=result["tables"], P7=result["P7"],
                   centroid_drift_px=result["centroid_drift_px"]["main_set"])
    return runfiles.write_tracked(repo_root, tracked)
