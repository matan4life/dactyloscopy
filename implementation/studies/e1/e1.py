"""E1 on fvc2002/DB1_B, steps 2 to 5 of `experiments/E1-known-transforms.toml`:
the six variants of the descriptor against copies made by known
perturbations.

- The parent draws every copy (`descriptor/perturb.py`) in a fixed order,
  then the pool runs one task per impression and extractor. Results arrive
  in task order.
- A trial is one copy, one variant and one centre of b. Its row keeps the
  counts of [record]; each true anchor pair keeps its own row.
- `descriptor/trial.py` runs a trial and says what P1 and P2 allow.
- Intervals are percentile intervals of a cluster bootstrap by finger.

Outputs: `derived/recs/e1/<subset>/` and `runs/<date>-<subset>-E1-<rev7>/results.json`.
"""
import csv
import datetime
import itertools
import json
import logging
import math
import os
import time
from typing import NamedTuple

import numpy as np

from implementation.common import corpus, declarations, pool, runfiles, stats
from implementation.descriptor import perturb, trial
from implementation.extraction import templates

logger = logging.getLogger(__name__)

DECLARATION = "experiments/E1-known-transforms.toml"
MODULE = "implementation/studies/e1/e1.py"
MODULES = ("implementation/descriptor/descriptor.py", "implementation/descriptor/perturb.py",
           MODULE)
SUBSETS = ("fvc2002/DB1_B",)
SERIAL_VARIABLE = "E1_SERIAL"

ROW_FIELDS = ("impression", "finger", "extractor", "condition", "level", "value", "repeat",
              "oracle", "region", "angle", "n_a", "n_b", "anchor_pairs_defined", "G", "rank",
              "true_exact",
              "exempt", "correct_sum", "correct_max", "bound_sum", "present_sum",
              "over_bound", "bound_ne_present", "scale_violations", "scale_present_fail",
              "centre_shift_px", "wrong_share_threshold", "wrong_share_one",
              "list_check", "anchors_differ", "anchors_allowed", "anchors_failed")
TRUE_FIELDS = ("trial", "anchor_a", "anchor_b", "match_ratio", "score_sum", "correct",
               "bound", "present", "exempt")
ROTATION_FIGURE_FIELDS = ("rotation_deg", "region", "angle", "extractor", "hit20", "lo", "hi",
                          "chance20", "tolerance_deg", "real_p95_deg", "real_max_deg")
SCALE_FIGURE_FIELDS = ("scale", "region", "angle", "extractor", "hit20", "lo", "hi", "chance20")
ORACLE_FIGURE_FIELDS = ("condition", "level", "value", "oracle", "region", "angle", "extractor",
                        "hit20", "lo", "hi", "chance20")
P1_LISTED_FIELDS = ("impression", "extractor", "region", "angle", "list_check")
COMPACT_FIELDS = ("condition", "level", "value", "oracle", "region", "angle", "extractor",
                  "trials", "share_G0", "anchor_pairs_undefined")
HIT_RANK_CUTOFF = 20        # hit@20: P3, P6, the Monte Carlo error and step 6
KEPT_RANK_CUTOFFS = ("1", "20", "100")       # the tracked file keeps hit@1, hit@20, hit@100
SQUARE_SYMMETRIES_DEG = (90.0, 180.0)        # P3: the turns that map the square onto itself
REGIONS = ("square", "disk")
OTHER_ANGLES = ("from_x_axis", "from_minutia_direction")   # P6: compared with around_centre
P6_CONDITIONS = ("crop", "joint", "missing", "spurious")
CENTRE_MOVING_CONDITIONS = ("crop", "joint")   # P6: the oracle centre must raise hit@20 here
SECONDS_PER_HOUR = 3600.0
LOG_EVERY_TASKS = 20
STATISTICS = ("hit@K and chance as [record] of the declaration defines them; "
              "not a registered metric")


class Sources(NamedTuple):
    """What a run reads besides its declaration, each part checked."""
    resolved: dict
    verified: object
    names: list
    e0: dict
    inputs: dict
    images: dict
    levels: trial.Levels = None


class Trials(NamedTuple):
    """The row of each trial and the row of each true anchor pair."""
    rows: list
    true_rows: list


class Measurement(NamedTuple):
    """The trials of a run and the part of its result that they give."""
    trials: Trials
    analysis: dict


class P6Group(NamedTuple):
    condition: str
    level: int
    extractor: str


class OracleGain(NamedTuple):
    """The gain of hit@20 from the oracle centre, copy by copy, the rows
    without the oracle, and the interval of the mean gain."""
    copy_gains: np.ndarray
    base_rows: list
    interval: dict


# ------------------------------------------------------------ the run
def run(repo_root, subset_id, derived_root):
    """Steps 2 to 5 on `subset_id`: (outcome, output_dir, record, tracked)."""
    check_subset(subset_id)
    started = time.time()
    declaration, declaration_file = declarations.read(repo_root, DECLARATION)
    context = runfiles.RunContext(repo_root, subset_id, derived_root, declaration,
                                  declaration_file, started)
    sources = read_sources(context)
    declaration["levels"] = dict(declaration["levels"], joint_rows=sources.levels.record["pairs"])
    trials, stops = run_all_trials(declaration, sources.images)
    analysis = analyse(trials, declaration, sources.names)
    analysis["stops"] = stops + analysis["stops"]
    outcome, output_dir, record = write_outputs(context, sources, Measurement(trials, analysis))
    tracked = write_tracked(repo_root, record)
    logger.info("%s: %s", outcome, output_dir)
    return outcome, output_dir, record, tracked


def check_subset(subset_id):
    if subset_id not in SUBSETS:
        raise ValueError("%s: E1 runs on %s only (Brief RECS-3)" % (subset_id, ", ".join(SUBSETS)))


def read_sources(context):
    """The subset, the levels of step 1, the E0 run and the templates."""
    resolved, verified, expected = templates.resolve_and_verify(context.repo_root,
                                                                context.subset_id)
    levels = trial.read_levels(context)
    e0 = trial.read_e0(context)
    directories, inputs = templates.load_checked_inputs(context.derived_root, context.subset_id,
                                                        e0)
    names = sorted(expected)
    images = templates.load_images(directories, names)
    return Sources(resolved, verified, names, e0, inputs, images, levels)


# ------------------------------------------------------------ the trials
def run_all_trials(declaration, images):
    """Every trial of every impression and extractor, and the stops of the
    estimate."""
    parameters = trial.read_descriptor_parameters(declaration)
    variants = list_variants(declaration)
    match_ratio_threshold = float(declaration["descriptor"]["match_ratio_threshold"])
    logger.info("drawing the copies")
    descriptions_a, centres = trial.describe_impressions(images, variants, parameters[0])
    copies = draw_copies(images, declaration, centres)
    tasks = [(name, extractor) for name in images for extractor in templates.EXTRACTORS]
    trial.JOB.clear()
    trial.JOB.update(images=images, copies=copies, params=parameters, variants=variants,
                     threshold=match_ratio_threshold, describe_a=descriptions_a)
    try:
        outputs, stops = run_tasks(tasks, declaration)
    finally:
        trial.JOB.clear()
    trials = collect_trials(outputs)
    logger.info("%d trials", len(trials.rows))
    return trials, stops


def list_variants(declaration):
    return [tuple(variant) for variant in declaration["scope"]["variants"]]


def draw_copies(images, declaration, centres):
    """Every copy, drawn in the parent in the order of the declaration, for
    each impression of `images`, in its order, and each extractor."""
    return perturb.draw_copies(
        perturb.plan_copies(declaration, perturb.list_conditions(declaration)),
        perturb.Impressions(images, list(images), centres))


def run_tasks(tasks, declaration):
    """The output of each task, in task order, and the stops: the first task
    runs alone, and the run stops when it estimates more hours than [stop]."""
    first_started = time.time()
    outputs = [trial.run_trials(tasks[0])]
    estimate = (time.time() - first_started) * len(tasks) / pool.count_workers() / (
        SECONDS_PER_HOUR)
    logger.info("first task: %.1f s; estimate %.2f h on %d workers",
                time.time() - first_started, estimate, pool.count_workers())
    if estimate > float(declaration["stop"]["hours"]):
        return outputs, ["the estimate, %.2f h, exceeds %.0f h"
                         % (estimate, declaration["stop"]["hours"])]
    for index, trial_output in enumerate(pool.run(tasks[1:], trial.run_trials, SERIAL_VARIABLE)):
        outputs.append(trial_output)
        if (index + 2) % LOG_EVERY_TASKS == 0:
            logger.info("%d of %d tasks", index + 2, len(tasks))
    return outputs, []


def collect_trials(outputs):
    """The rows of every task, and each row of a true anchor pair with the
    index of its trial."""
    rows, true_rows = [], []
    for task_rows, task_true_rows in outputs:
        for row, trial_true_rows in zip(task_rows, task_true_rows):
            true_rows.extend(dict(true_row, trial=len(rows)) for true_row in trial_true_rows)
            rows.append(row)
    return Trials(rows, true_rows)


# ------------------------------------------------------------ the analysis
def analyse(trials, declaration, names):
    """The gates, the tables and the predictions, with their stops."""
    gate = check_identity_gate(trials)
    over_bound = sum(row["over_bound"] for row in trials.rows)
    stops = [] if gate["holds"] else ["the identity gate fails"]
    if over_bound:
        stops.append("%d true anchor pairs have more correct matches than their bound"
                     % over_bound)
    bootstrap = draw_bootstrap(declaration, names)
    cells = build_tables(trials.rows, bootstrap, read_rank_cutoffs(declaration))
    checked_predictions = check_predictions(trials.rows, declaration, bootstrap)
    if not checked_predictions["P1"]["holds"]:
        stops.append("P1 fails beyond its allowed cases")
    return {"identity_gate": gate, "over_bound": over_bound, "stops": stops,
            "predictions": checked_predictions, "tables": cells}


def check_identity_gate(trials):
    """The identity copies: every true anchor pair exact or exempt, and a
    true anchor pair first."""
    rows = trials.rows
    identity_rows = _select(rows, condition="identity")
    gate = {"trials": len(identity_rows),
            "true_pairs": sum(row["G"] for row in identity_rows),
            "not_exact": sum(row["G"] - row["true_exact"] for row in identity_rows),
            "exempt": sum(row["exempt"] for row in identity_rows),
            "rank_not_1": sum(1 for row in identity_rows if row["G"] >= 1 and row["rank"] != 1)}
    exempt_trials = {(true_row["trial"]) for true_row in trials.true_rows if true_row["exempt"]}
    gate["not_exact_and_not_exempt"] = sum(
        1 for true_row in trials.true_rows if _is_identity_failure(true_row, rows))
    gate["holds"] = gate["not_exact_and_not_exempt"] == 0 and gate["rank_not_1"] == 0
    gate["exempt_trials"] = len(exempt_trials & {index for index, row in enumerate(rows)
                                                 if row["condition"] == "identity"})
    return gate


def _is_identity_failure(true_row, rows):
    """A true anchor pair of an identity copy that is neither exempt nor exact."""
    if rows[true_row["trial"]]["condition"] != "identity" or true_row["exempt"]:
        return False
    return not (true_row["match_ratio"] == 1.0 and true_row["score_sum"] == 0.0)


def _select(rows, **wanted):
    return [row for row in rows if all(row[key] == value for key, value in wanted.items())]


def draw_bootstrap(declaration, names):
    """The bootstrap by the fingers of `names`, from the seed of the declaration."""
    fingers = sorted({corpus.parse_finger(name) for name in names}, key=int)
    return stats.draw_bootstrap(stats.read_bootstrap_stream(declaration["random"]), fingers)


def read_rank_cutoffs(declaration):
    return [int(rank_cutoff) for rank_cutoff in declaration["record"]["K"]]


# ------------------------------------------------------------ the tables
def build_tables(rows, bootstrap, rank_cutoffs):
    """One cell for each condition, level, centre, variant and extractor."""
    rows_by_key = {}
    for row in rows:
        rows_by_key.setdefault(make_cell_key(row), []).append(row)
    return [build_cell(cell_rows, bootstrap, rank_cutoffs)
            for _, cell_rows in sorted(rows_by_key.items(), key=lambda item: str(item[0]))]


def make_cell_key(row):
    return (row["condition"], int(row["level"]), bool(row["oracle"]), row["region"], row["angle"],
            row["extractor"])


def build_cell(cell_rows, bootstrap, rank_cutoffs):
    """The cell of the rows of one key."""
    condition, level, is_oracle, region, angle, extractor = make_cell_key(cell_rows[0])
    cell = {"condition": condition, "level": level,
            "value": json.loads(cell_rows[0]["value"]), "oracle": is_oracle, "region": region,
            "angle": angle, "extractor": extractor, "trials": len(cell_rows),
            "share_G0": float(np.mean([row["G"] == 0 for row in cell_rows])),
            "anchor_pairs_undefined": sum(1 for row in cell_rows
                                          if not row["anchor_pairs_defined"])}
    for column in ("G", "n_a", "n_b", "centre_shift_px"):
        cell[column] = stats.summarise([row[column] for row in cell_rows])
    for column in ("wrong_share_threshold", "wrong_share_one"):
        cell[column] = _compute_mean_or_none([row[column] for row in cell_rows])
    cell.update(measure_hits(cell_rows, bootstrap, rank_cutoffs))
    if len({row["repeat"] for row in cell_rows}) > 1:
        cell["monte_carlo_error_hit20"] = compute_monte_carlo_error(cell_rows)
    return cell


def _compute_mean_or_none(values):
    present = [value for value in values if value is not None]
    return float(np.mean(present)) if present else None


def measure_hits(cell_rows, bootstrap, rank_cutoffs):
    """hit@K with its interval, its chance, and hit@K minus chance, for each K."""
    hit, chance, hit_minus_chance = {}, {}, {}
    for rank_cutoff in rank_cutoffs:
        hits, chances = (stats.compute_hits(cell_rows, rank_cutoff),
                         stats.compute_chances(cell_rows, rank_cutoff))
        hit[str(rank_cutoff)] = bootstrap.compute_mean_interval(hits, cell_rows)
        chance[str(rank_cutoff)] = float(chances.mean())
        hit_minus_chance[str(rank_cutoff)] = bootstrap.compute_mean_interval(
            hits - chances, cell_rows)
    return {"hit": hit, "chance": chance, "hit_minus_chance": hit_minus_chance}


def compute_monte_carlo_error(cell_rows):
    """The standard error of hit@20 over the repeats of a random condition."""
    per_repeat = [stats.compute_hits(
        [row for row in cell_rows if row["repeat"] == repeat], HIT_RANK_CUTOFF).mean()
                  for repeat in sorted({row["repeat"] for row in cell_rows})]
    return float(np.std(per_repeat, ddof=1) / math.sqrt(len(per_repeat)))


# ------------------------------------------------------------ the predictions
def check_predictions(rows, declaration, bootstrap):
    """P1 to P6 of the declaration; P7 is step 6."""
    variants = list_variants(declaration)
    rotation_rows = _select(rows, condition="rotation", oracle=False)
    return {"P1": check_p1(rows), "P2": check_p2(rotation_rows),
            "P3": check_p3(rotation_rows, bootstrap, variants),
            "P4": check_p4(rotation_rows, declaration, bootstrap),
            "P5": check_p5(rows, declaration),
            "P6": check_p6(rows, bootstrap, variants),
            "P7": {"holds": None, "note": "evaluated by make e1-real, step 6"}}


def check_p1(rows):
    """Translation keeps the anchor list, but for the listed cases."""
    translation_rows = _select(rows, condition="translation")
    counts = {}
    for row in translation_rows:
        counts[row["list_check"]] = counts.get(row["list_check"], 0) + 1
    failed_rows = [row for row in translation_rows if row["list_check"] == "failed"
                   or (row["list_check"] == "swap" and row["angle"] != "around_centre")]
    return {"holds": not failed_rows, "checks": counts,
            "listed": [{key: row[key] for key in P1_LISTED_FIELDS} for row in translation_rows
                       if row["list_check"] not in ("equal",)]}


def check_p2(rotation_rows):
    """Rotation keeps the anchor list of the disk turned with the minutiae."""
    p2_rows = [row for row in rotation_rows
               if row["region"] == "disk" and row["angle"] != "from_x_axis"]
    return dict(count_anchor_checks(p2_rows),
                holds=all(row["anchors_failed"] == 0 for row in p2_rows))


def count_anchor_checks(cell_rows):
    """The trials and the anchor pairs that differ, are allowed and fail."""
    return {"trials": len(cell_rows),
            "anchors_differ": sum(row["anchors_differ"] for row in cell_rows),
            "anchors_allowed": sum(row["anchors_allowed"] for row in cell_rows),
            "anchors_failed": sum(row["anchors_failed"] for row in cell_rows)}


def check_p3(rotation_rows, bootstrap, variants):
    """The square under rotation: P2 at its symmetries, the area share at
    the other angles; the whole disk at every angle."""
    square_rows = [row for row in rotation_rows if row["region"] == "square"]
    symmetric_rows = [row for row in square_rows if row["angle"] != "from_x_axis"
                      and json.loads(row["value"]) in SQUARE_SYMMETRIES_DEG]
    area_cells = build_p3_area_cells(square_rows, bootstrap, variants)
    p3 = {"symmetric": dict(count_anchor_checks(symmetric_rows), holds=all(
        row["anchors_failed"] == 0 for row in symmetric_rows)), "area": area_cells,
          "disk_not_whole": 0}
    is_area_holding = all(cell["holds"] for cell in area_cells)
    disk_rows = [row for row in rotation_rows if row["region"] == "disk"]
    p3["disk_not_whole"] = sum(1 for row in disk_rows if row["G"] != row["n_a"])
    p3["holds"] = p3["symmetric"]["holds"] and is_area_holding and p3["disk_not_whole"] == 0
    return p3


def build_p3_area_cells(square_rows, bootstrap, variants):
    """For each square variant, extractor and turn that is not a symmetry:
    the median share G / n_a against kappa, and hit@20."""
    square_angles = [angle for region, angle in variants if region == "square"]
    rotations_deg = [value for value in sorted({json.loads(row["value"]) for row in square_rows})
                     if value not in SQUARE_SYMMETRIES_DEG]
    cells = []
    for angle, extractor, value in itertools.product(square_angles, templates.EXTRACTORS,
                                                     rotations_deg):
        cell_rows = [row for row in square_rows
                     if row["angle"] == angle and row["extractor"] == extractor
                     and json.loads(row["value"]) == value]
        cells.append(dict({"angle": angle, "extractor": extractor, "rotation_deg": value},
                          **measure_area_share(cell_rows, value, bootstrap)))
    return cells


def measure_area_share(cell_rows, rotation_deg, bootstrap):
    """The median share G / n_a minus kappa, whether its interval reaches 0,
    and hit@20."""
    shares = [row["G"] / row["n_a"] if row["n_a"] else 0.0 for row in cell_rows]
    kappa_value = compute_kappa(rotation_deg)
    interval = bootstrap.compute_median_interval(np.asarray(shares) - kappa_value, cell_rows)
    return {"kappa": kappa_value, "median_share": float(np.median(shares)),
            "median_minus_kappa": interval, "holds": interval["hi"] >= 0.0,
            "hit20": bootstrap.compute_mean_interval(
                stats.compute_hits(cell_rows, HIT_RANK_CUTOFF), cell_rows)}


def compute_kappa(theta_deg):
    theta_rad = math.radians(theta_deg)
    return 2.0 / (1.0 + abs(math.sin(theta_rad)) + abs(math.cos(theta_rad)))


def check_p4(rotation_rows, declaration, bootstrap):
    """from_x_axis under rotation: above the angle tolerance no correct
    match and hit@K at chance; below it the bound equals the present count."""
    angle_tolerance_deg = float(declaration["descriptor"]["angle_tolerance_deg"])
    from_x_axis_rows = [row for row in rotation_rows if row["angle"] == "from_x_axis"]
    above = [row for row in from_x_axis_rows if json.loads(row["value"]) > angle_tolerance_deg]
    below = [row for row in from_x_axis_rows if json.loads(row["value"]) < angle_tolerance_deg]
    chance_cells = build_p4_chance_cells(above, read_rank_cutoffs(declaration), bootstrap)
    p4 = {"above_correct_max": max([row["correct_max"] for row in above] or [0]),
          "below_bound_ne_present": sum(row["bound_ne_present"] for row in below),
          "at_chance": chance_cells}
    p4["holds"] = (p4["above_correct_max"] == 0 and all(cell["holds"] for cell in chance_cells)
                   and p4["below_bound_ne_present"] == 0)
    return p4


def build_p4_chance_cells(above, rank_cutoffs, bootstrap):
    """hit@K minus chance above the angle tolerance, for each region,
    extractor, turn and K."""
    cells = []
    for region, extractor, value in itertools.product(
            REGIONS, templates.EXTRACTORS, sorted({json.loads(row["value"]) for row in above})):
        cell_rows = [row for row in above
                     if row["region"] == region and row["extractor"] == extractor
                     and json.loads(row["value"]) == value]
        for rank_cutoff in rank_cutoffs:
            interval = bootstrap.compute_mean_interval(
                stats.compute_hits(cell_rows, rank_cutoff)
                - stats.compute_chances(cell_rows, rank_cutoff), cell_rows)
            cells.append({"region": region, "extractor": extractor, "rotation_deg": value,
                          "K": rank_cutoff, "hit_minus_chance": interval,
                          "holds": interval["lo"] <= 0.0 <= interval["hi"]})
    return cells


def check_p5(rows, declaration):
    """Scale: no neighbour beyond the distance tolerance matched correctly,
    and none lost to the tolerance at the small scales."""
    scale_rows = _select(rows, condition="scale", oracle=False)
    square_side_px = float(declaration["descriptor"]["square_side_px"])
    distance_tolerance_px = float(declaration["descriptor"]["distance_tolerance_px"])
    small_scale_rows = [row for row in scale_rows if abs(
        json.loads(row["value"]) - 1.0) * square_side_px * math.sqrt(2.0) < distance_tolerance_px]
    p5 = {"violations": sum(row["scale_violations"] for row in scale_rows),
          "present_fail_at_small_scales": sum(row["scale_present_fail"]
                                              for row in small_scale_rows),
          "small_scales": sorted({json.loads(row["value"]) for row in small_scale_rows})}
    p5["holds"] = p5["violations"] == 0 and p5["present_fail_at_small_scales"] == 0
    return p5


def check_p6(rows, bootstrap, variants):
    """The gain of hit@20 from the oracle centre for each condition, level,
    extractor and variant; under crop and joint, the gain of around_centre
    against those of the other angles."""
    gains = []
    for group in list_p6_groups(rows):
        group_rows = _select(rows, condition=group.condition, level=group.level,
                             extractor=group.extractor)
        oracle_gains = {variant: measure_oracle_gain(group_rows, variant, bootstrap)
                        for variant in variants}
        gains.extend(describe_oracle_gain(group, variant, oracle_gain)
                     for variant, oracle_gain in oracle_gains.items())
        if group.condition in CENTRE_MOVING_CONDITIONS:
            gains.extend(compare_angle_gains(group, oracle_gains, bootstrap))
    return {"gains": gains, "holds": all(gain["holds"] for gain in gains if "holds" in gain)}


def list_p6_groups(rows):
    groups = []
    for condition in P6_CONDITIONS:
        levels = sorted({row["level"] for row in rows if row["condition"] == condition})
        groups.extend(P6Group(condition, level, extractor)
                      for level, extractor in itertools.product(levels, templates.EXTRACTORS))
    return groups


def measure_oracle_gain(group_rows, variant, bootstrap):
    """hit@20 with the oracle centre minus hit@20 without, copy by copy."""
    region, angle = variant
    base_rows = sorted(_select(group_rows, oracle=False, region=region, angle=angle),
                       key=_make_copy_key)
    oracle_rows = sorted(_select(group_rows, oracle=True, region=region, angle=angle),
                         key=_make_copy_key)
    copy_gains = (stats.compute_hits(oracle_rows, HIT_RANK_CUTOFF)
                  - stats.compute_hits(base_rows, HIT_RANK_CUTOFF))
    return OracleGain(copy_gains, base_rows,
                      bootstrap.compute_mean_interval(copy_gains, base_rows))


def _make_copy_key(row):
    return (row["impression"], row["repeat"])


def describe_oracle_gain(group, variant, oracle_gain):
    gain_row = {"condition": group.condition, "level": group.level,
                "extractor": group.extractor, "region": variant[0], "angle": variant[1],
                "gain_hit20": oracle_gain.interval, "centre_shift_px": stats.summarise(
                    [row["centre_shift_px"] for row in oracle_gain.base_rows])}
    if group.condition in CENTRE_MOVING_CONDITIONS:
        gain_row["holds"] = oracle_gain.interval["lo"] > 0.0
    return gain_row


def compare_angle_gains(group, oracle_gains, bootstrap):
    """For each region: the gain of around_centre minus that of each other
    angle; it holds when the mean gain of around_centre is larger."""
    rows = []
    for region, other in itertools.product(REGIONS, OTHER_ANGLES):
        around_centre_gain = oracle_gains[(region, "around_centre")]
        other_gain = oracle_gains[(region, other)]
        rows.append({"condition": group.condition, "level": group.level,
                     "extractor": group.extractor, "region": region,
                     "around_centre_minus": other,
                     "difference": bootstrap.compute_mean_interval(
                         around_centre_gain.copy_gains - other_gain.copy_gains,
                         around_centre_gain.base_rows),
                     "holds": (around_centre_gain.interval["mean"]
                               > other_gain.interval["mean"])})
    return rows


# ------------------------------------------------------------ the outputs
def write_outputs(context, sources, measurement):
    """The files and the record of the run, settled against the kept ones:
    (outcome, output_dir, record)."""
    trials, analysis = measurement
    record = build_record(context, sources)
    output = runfiles.open_output(context.derived_root, "e1", context.subset_id)
    rows_sha256 = runfiles.write_gzip_csv(os.path.join(output.partial_dir, "trials.csv.gz"),
                                          ROW_FIELDS, trials.rows)
    true_rows_sha256 = runfiles.write_gzip_csv(
        os.path.join(output.partial_dir, "true_anchor_pairs.csv.gz"), TRUE_FIELDS,
        trials.true_rows)
    write_figures(os.path.join(output.partial_dir, "figures"), analysis["tables"],
                  read_rotation_marks(context.declaration, sources.levels.record["levels"]))
    record["result"] = dict({"trials": len(trials.rows),
                             "true_anchor_pairs": len(trials.true_rows),
                             "trials_csv_sha256": rows_sha256,
                             "true_anchor_pairs_csv_sha256": true_rows_sha256}, **analysis)
    return (runfiles.settle_timed_record(output, record, context.started), output.output_dir,
            record)


def build_record(context, sources):
    """The record of the run without its result."""
    code, is_provisional = trial.collect_code_provenance(
        context.repo_root, runfiles.CodeScope(MODULES, SERIAL_VARIABLE))
    is_provisional = (
        is_provisional or sources.levels.record["record"]["provisional"]
        or sources.e0["record"]["record"]["provisional"]
        or is_any_input_provisional(sources.inputs))
    declaration = context.declaration
    return {
        "record": {"kind": "E1 trials", "created": datetime.date.today().isoformat(),
                   "provisional": is_provisional}, "declaration": context.declaration_file,
        "dataset": templates.describe_dataset(context.subset_id, sources.resolved),
        "manifests_verified_before_run": sources.verified, "inputs": sources.inputs,
        "code": code,
        "levels": {"record": sources.levels.path.replace(context.derived_root, "derived"),
                   "sha256": sources.levels.sha256},
        "e0": {"record_sha256": sources.e0["record_sha256"]},
        "seed": declaration["random"]["seed"], "parameters": dict(declaration["descriptor"])}


def is_any_input_provisional(inputs):
    return any(extractor_input["extraction_provisional"] for extractor_input in inputs.values())


def read_rotation_marks(declaration, measured_levels):
    """The angle tolerance and the real rotations that the rotation figure marks."""
    rotation_abs_deg = measured_levels["rotation_abs_deg"]
    return {"tolerance_deg": float(declaration["descriptor"]["angle_tolerance_deg"]),
            "real_p95_deg": rotation_abs_deg["p95"], "real_max_deg": rotation_abs_deg["max"]}


def write_figures(output_dir, cells, rotation_marks):
    """The tables of hit@20 behind the figures: against the rotation, the
    scale, and with and without the oracle centre."""
    os.makedirs(output_dir, exist_ok=True)
    rotation_rows = [dict(select_hit20_columns(cell), rotation_deg=cell["value"],
                          **rotation_marks) for cell in cells
                     if cell["condition"] in ("identity", "rotation") and not cell["oracle"]]
    for row in rotation_rows:
        if row["rotation_deg"] is None:
            row["rotation_deg"] = 0.0
    _write_csv(os.path.join(output_dir, "hit20_rotation.csv"), ROTATION_FIGURE_FIELDS,
               rotation_rows)
    scale_rows = [
        dict(select_hit20_columns(cell), scale=cell["value"] if cell["value"] is not None else 1.0)
        for cell in cells if cell["condition"] in ("identity", "scale") and not cell["oracle"]]
    _write_csv(os.path.join(output_dir, "hit20_scale.csv"), SCALE_FIGURE_FIELDS, scale_rows)
    oracle_rows = [dict(select_hit20_columns(cell), condition=cell["condition"],
                        level=cell["level"], value=cell["value"], oracle=cell["oracle"])
                   for cell in cells if cell["condition"] in perturb.ORACLE]
    _write_csv(os.path.join(output_dir, "hit20_oracle_centre.csv"), ORACLE_FIGURE_FIELDS,
               oracle_rows)


def select_hit20_columns(cell):
    return {"region": cell["region"], "angle": cell["angle"], "extractor": cell["extractor"],
            "hit20": cell["hit"]["20"]["mean"], "lo": cell["hit"]["20"]["lo"],
            "hi": cell["hit"]["20"]["hi"], "chance20": cell["chance"]["20"]}


def _write_csv(path, fields, rows):
    with open(path, "w", encoding="utf-8", newline="\n") as file:
        writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field) for field in fields})


# ------------------------------------------------------------ the tracked file
def write_tracked(repo_root, record):
    """runs/<id>/results.json: counts and distributions only."""
    result = record["result"]
    run_id = runfiles.make_run_id("E1", record["dataset"]["id"], record["code"]["revision"])
    tracked = describe_tracked_run(record, run_id, "%s v%s" % ("E1-known-transforms", 1))
    tracked.update(n_trials=result["trials"], n_genuine=0, n_impostor=0,
                   levels=record["levels"], identity_gate=result["identity_gate"],
                   over_bound=result["over_bound"], stops=result["stops"],
                   predictions=result["predictions"], tables=compact_cells(result["tables"]))
    return runfiles.write_tracked(repo_root, tracked)


def describe_tracked_run(record, run_id, protocol_id):
    """The fields of a tracked file of E1 that its record gives."""
    code = record["code"]
    return {"run_id": run_id, "dataset_id": record["dataset"]["id"],
            "set": record["dataset"]["set"], "protocol_id": protocol_id,
            "declaration": record["declaration"], "metric_id": None, "statistics": STATISTICS,
            "code_revision": code["revision"], "dirty": code["dirty"],
            "provisional": record["record"]["provisional"], "seed": record["seed"],
            "tools": record["inputs"], "descriptor_kernel": code["descriptor_kernel"],
            "manifests_verified_before_run": record["manifests_verified_before_run"],
            "e0": record["e0"], "parameters": record["parameters"],
            "wall_seconds": record["wall_seconds"]}


def compact_cells(cells):
    """The cells of the tracked file: hit@1, hit@20 and hit@100 with their
    intervals and chance, the share with G = 0, and the medians."""
    return [compact_cell(cell) for cell in cells]


def compact_cell(cell):
    tracked_cell = {key: cell[key] for key in COMPACT_FIELDS}
    tracked_cell.update(hit=_keep_rank_cutoffs(cell["hit"]),
                        chance=_keep_rank_cutoffs(cell["chance"]),
                        median_G=cell["G"].get("median"), median_n_a=cell["n_a"].get("median"),
                        median_n_b=cell["n_b"].get("median"),
                        median_centre_shift_px=cell["centre_shift_px"].get("median"),
                        wrong_share_threshold=cell["wrong_share_threshold"],
                        wrong_share_one=cell["wrong_share_one"],
                        monte_carlo_error_hit20=cell.get("monte_carlo_error_hit20"))
    return tracked_cell


def _keep_rank_cutoffs(values):
    return {rank_cutoff: values[rank_cutoff] for rank_cutoff in KEPT_RANK_CUTOFFS
            if rank_cutoff in values}
