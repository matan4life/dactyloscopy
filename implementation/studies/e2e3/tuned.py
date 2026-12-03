"""`experiments/E2E3-DB1A-tuned.toml`: every parameter chosen on
fvc2002/DB1_B, then one run on fvc2002/DB1_A.

Step 0, on DB1_B:
- the grid of each variant (side, sigma1, sigma2) and of the baseline
  (side, k); the setting of each method by the rule of [step0];
- for Q+A1, the best (sigma1, sigma2) at each side, measured as a
  pre-filter (E4 success and time), and the pre-filter (side, K) by the
  rule of [step0.prefilter];
- the arms of step 1 on DB1_B at the chosen settings. Their intervals give
  the predictions by the rule of [step0.predictions].
Step 1, on DB1_A: the same arms; each prediction holds or fails.

Times are measurements of the machine. The pre-filter choice and the E4
prediction rest on them, so they go to `times` of the record, outside the
compared `result`.
"""
import functools
import json
import logging
import operator
import time
from typing import NamedTuple

import numpy as np

from implementation.alignment import cascades, prefilter
from implementation.common import corpus, declarations, pool, rigid, runfiles, stats
from implementation.descriptor import baseline, descriptor, filters, trial
from implementation.extraction import extraction, templates
from implementation.studies.e2e3 import e2e3
from implementation.studies.e2e3 import e2e3_run

logger = logging.getLogger(__name__)

DECLARATION = "experiments/E2E3-DB1A-tuned.toml"
MODULE = "implementation/studies/e2e3/tuned.py"
MODULES = (
    "implementation/descriptor/baseline.py",
    "implementation/descriptor/descriptor.py",
    "implementation/studies/e2e3/e2e3.py",
    "implementation/studies/e2e3/e2e3_run.py",
    "implementation/common/stats.py",
    "implementation/studies/e2e3/e4.py",
    "implementation/alignment/prefilter.py",
    "implementation/alignment/alignment.py",
    MODULE,
)
SUBSET_B = "fvc2002/DB1_B"
SUBSET_A = "fvc2002/DB1_A"
SERIAL_VARIABLE = "TUNED_SERIAL"
SOURCES = ("levels_record", "e0_record_DB1_B", "e0_record_DB1_A")
TOLERANCE_KEY = {SUBSET_B: "tolerance_DB1_B", SUBSET_A: "tolerance_DB1_A"}
E4_FILTERS = ("tuned", "prefilter", "prefilter_oracle", "baseline", "random")
GRID_FIELDS = ("pair", "a", "b", "finger", "extractor", "method", "side_px", "sigma1_factor",
               "sigma1_px", "sigma2_deg", "k", "n_a", "n_b", "G", "rank")
_JOB = {}
N_TOP_CELLS = 5    # the best cells of each method that grid_top5 keeps
DECLARED_SEED = 20261201    # the seed of [statistics] in the declaration


class Subset(NamedTuple):
    """A loaded subset under the declaration, with its E0 tolerances."""
    declaration: dict
    loaded_subset: dict
    tolerances: dict


class E4Plan(NamedTuple):
    """The filters of an E4 measurement, {name: definition}, and its values of
    K."""
    filter_definitions: dict
    list_lengths: list


class E4Trial(NamedTuple):
    """The success cells and the median times of an E4 measurement, by
    (filter, list, extractor)."""
    cells: dict
    median_times: dict


class PrefilterGrid(NamedTuple):
    sides_px: list
    list_lengths: list


class ArmPlan(NamedTuple):
    """What the arms of step 1 need besides the subset and the settings."""
    variants: list
    bootstrap: stats.FingerBootstrap
    e4_plan: E4Plan
    with_ground_truth: list


class ArmMeasurements(NamedTuple):
    rows: list
    drift: list
    a3: dict
    impostor_rows: list
    e4_rows: list
    time_rows: list


class Evaluation(NamedTuple):
    result: dict
    rows: list
    impostor_rows: list
    e4_rows: list
    time_rows: list
    times: dict


class Step0Inputs(NamedTuple):
    """What step 0 reads. `paths`: (repo_root, derived_root)."""
    paths: tuple
    declaration_file: dict
    sources: dict
    levels_record: dict
    subset: Subset
    s_d: float
    bootstrap: stats.FingerBootstrap
    variants: list


class Grid(NamedTuple):
    rows: list
    variant_settings: list
    baseline_settings: list


class SettingChoice(NamedTuple):
    """The chosen setting of each method, the cells of each method, and the
    best cell of Q+A1 at each side."""
    chosen: dict
    cells_by_method: dict
    best_per_side: dict


class SideMeasurement(NamedTuple):
    """The pre-filter measured at each side: the rows, the times, the cells
    and the choice."""
    rows: list
    time_rows: list
    trial: E4Trial
    prefilter_setting: object
    options: list


class Step0Outcome(NamedTuple):
    grid: Grid
    choice: SettingChoice
    sides: SideMeasurement
    evaluation: Evaluation


class StepHeader(NamedTuple):
    """What a step records besides its result and its times. `step0`: the
    record file of step 0, or None."""
    subset: str
    kind: str
    declaration_file: dict
    loaded_subset: dict
    sources: dict
    code: dict
    is_provisional: bool
    step0: object
    started: float


class StepOutputs(NamedTuple):
    """The result and the times of a step, and its tables: {file name:
    (fields, rows)}."""
    result: dict
    times: dict
    files: dict
    time_files: dict


# ------------------------------------------------------------ step 0
def run_step0(repo_root, derived_root):
    """Step 0 on fvc2002/DB1_B: (outcome, output_dir, record, tracked path)."""
    started = time.time()
    inputs = _read_step0_inputs(repo_root, derived_root)
    grid = _measure_grid(inputs)
    choice = _choose_settings(inputs, grid)
    sides = _measure_prefilter_sides(inputs, choice.best_per_side)
    logger.info("the arms of step 1 on DB1_B")
    evaluation = evaluate(inputs.subset, build_settings(choice.chosen, inputs.s_d),
                          sides.prefilter_setting)
    return _write_step0(inputs, Step0Outcome(grid, choice, sides, evaluation), started)


def _read_step0_inputs(repo_root, derived_root):
    declaration, declaration_file = declarations.read(repo_root, DECLARATION)
    roots = declarations.Roots(repo_root, derived_root)
    sources = declarations.check_sources(declaration, roots, SOURCES)
    levels_record = declarations.read_source(declaration, roots, "levels_record")
    loaded_subset = templates.load_subset(roots, SUBSET_B, declaration)
    tolerances = prefilter.check_gate_tolerances(declaration, loaded_subset["e0"]["record"],
                                                 TOLERANCE_KEY[SUBSET_B])
    s_d = trial.compute_s_d(levels_record)
    statistics, fingers = declaration["statistics"], loaded_subset["fingers"]
    return Step0Inputs((repo_root, derived_root), declaration_file, sources, levels_record,
                       Subset(declaration, loaded_subset, tolerances), s_d,
                       stats.draw_bootstrap(stats.read_bootstrap_stream(statistics), fingers),
                       [tuple(variant) for variant in declaration["methods"]["variants"]])


def _measure_grid(inputs):
    """The grid rows of every main-set pair."""
    step0, loaded_subset = inputs.subset.declaration["step0"], inputs.subset.loaded_subset
    variant_settings = list_variant_settings(step0, inputs.s_d)
    baseline_settings = list_baseline_settings(step0)
    _JOB.clear()
    _JOB.update(records=loaded_subset["e0"]["pairs"], lists=loaded_subset["e0"]["true_pairs"],
                images=loaded_subset["images"], variants=inputs.variants, step0=step0,
                variant_settings=variant_settings, baseline_settings=baseline_settings)
    try:
        logger.info("the grid: %d pairs, %d variant settings, %d baseline settings",
                    len(loaded_subset["main"]), len(variant_settings), len(baseline_settings))
        rows = e2e3.collect_task_rows(loaded_subset["main"], _measure_grid_pair, SERIAL_VARIABLE)
    finally:
        _JOB.clear()
    return Grid(rows, variant_settings, baseline_settings)


def list_variant_settings(step0, s_d):
    """(side, sigma1 factor, sigma1, sigma2) in the declared order."""
    return [(e2e3.parse_side_px(side_px), sigma1_factor, sigma1_factor * s_d, float(sigma2_deg))
            for side_px in step0["square_side_px"]
            for sigma1_factor in step0["sigma1_factors"] for sigma2_deg in step0["sigma2_deg"]]


def list_baseline_settings(step0):
    return [(e2e3.parse_side_px(side_px), int(baseline_k)) for side_px in step0["square_side_px"]
            for baseline_k in step0["baseline_k"]]


def _measure_grid_pair(pair_index):
    """The grid rows of one pair: each variant setting of each region, then
    each baseline setting, both extractors."""
    head = corpus.make_pair_head(pair_index, _JOB["records"][pair_index])
    sides_px = [e2e3.parse_side_px(side_px) for side_px in _JOB["step0"]["square_side_px"]]
    rows = []
    for extractor in templates.EXTRACTORS:
        pair_minutiae = e2e3.read_pair_minutiae(_JOB, head, extractor)
        for region in ("square", "disk"):
            rows.extend(_measure_region_grid(pair_minutiae, region, sides_px))
        rows.extend(_measure_baseline_grid(pair_minutiae, sides_px))
    return rows


def _measure_region_grid(pair_minutiae, region, sides_px):
    angles = [variant_angle for variant_region, variant_angle in _JOB["variants"]
              if variant_region == region]
    rows = []
    for square_side_px in sides_px:
        side = e2e3.describe_grid_side(pair_minutiae, region, square_side_px)
        for angle in angles:
            rows.extend(_measure_variant_settings(pair_minutiae, side, (region, angle)))
    return rows


def _measure_variant_settings(pair_minutiae, side, variant):
    """The rows of one variant at each of its settings at one side."""
    region, angle = variant
    fields = e2e3_run.make_arm_fields(pair_minutiae, e2e3_run.format_method(region, angle))
    return [dict(fields, sigma1_factor=sigma1_factor, sigma1_px=sigma1_px, sigma2_deg=sigma2_deg,
                 k=None, **e2e3.rank_on_side(side, comparison))
            for (_, sigma1_factor, sigma1_px, sigma2_deg), comparison
            in e2e3.compare_at_side(pair_minutiae, side, (angle, _JOB["variant_settings"]))]


def _measure_baseline_grid(pair_minutiae, sides_px):
    rows = []
    for square_side_px in sides_px:
        rows.extend(_measure_baseline_settings(
            pair_minutiae, e2e3.describe_grid_side(pair_minutiae, "square", square_side_px)))
    return rows


def _measure_baseline_settings(pair_minutiae, side):
    """The rows of the baseline at each of its settings at one side."""
    fields = e2e3_run.make_arm_fields(pair_minutiae, "baseline")
    rows = []
    for setting_side_px, baseline_k in _JOB["baseline_settings"]:
        if setting_side_px != side.side_px:
            continue
        baseline_order = baseline.order_anchor_pairs(side.description_a, side.description_b,
                                                     baseline_k)
        rows.append(dict(fields, sigma1_factor=None, sigma1_px=None, sigma2_deg=None,
                         k=baseline_k, **e2e3.rank_on_side(side, baseline_order)))
    return rows


def _choose_settings(inputs, grid):
    """The setting of each method by the rule of [step0], and the best cell of
    Q+A1 at each side."""
    logger.info("the settings")
    variant_order = [(side_px, sigma1_factor, sigma2_deg)
                     for side_px, sigma1_factor, _, sigma2_deg in grid.variant_settings]
    cells_by_method = {}
    for region, angle in inputs.variants:
        method = e2e3_run.format_method(region, angle)
        cells_by_method[method] = compute_grid_cells(_select_method_rows(grid.rows, method),
                                                     variant_order, inputs.bootstrap)
    cells_by_method["baseline"] = compute_grid_cells(
        _select_method_rows(grid.rows, "baseline"), grid.baseline_settings, inputs.bootstrap)
    step0 = inputs.subset.declaration["step0"]
    chosen = {method: _describe_choice(step0, method, cells)
              for method, cells in cells_by_method.items()}
    return SettingChoice(chosen, cells_by_method,
                         _find_best_per_side(cells_by_method[e2e3_run.MODEL_METHOD]))


def _select_method_rows(rows, method):
    return [row for row in rows if row["method"] == method]


def read_setting(row):
    if row["method"] == "baseline":
        return (row["side_px"], row["k"])
    return (row["side_px"], row["sigma1_factor"], row["sigma2_deg"])


def compute_grid_cells(method_rows, order, bootstrap):
    """hit@20 of each setting of one method, in the declared order."""
    rows_by_setting = {}
    for row in method_rows:
        rows_by_setting.setdefault(read_setting(row), []).append(row)
    return [_compute_grid_cell(rows_by_setting[setting], setting, bootstrap) for setting in order]


def _compute_grid_cell(setting_rows, setting, bootstrap):
    rows_by_extractor = e2e3.split_by_extractor(setting_rows, operator.itemgetter("pair"))
    mean_hits = e2e3.compute_mean_hits(rows_by_extractor)
    bootstrap_means = stats.compute_bootstrap_means(mean_hits, stats.find_finger_indices(
        rows_by_extractor[0], bootstrap.fingers), bootstrap)
    cell = {"setting": list(setting), "hit20_mean_of_extractors": float(mean_hits.mean()),
            "hit20_mean_interval": stats.compute_interval(float(mean_hits.mean()),
                                                          bootstrap_means)}
    for extractor, extractor_rows in zip(templates.EXTRACTORS, rows_by_extractor):
        cell[extractor] = {"hit20": e2e3.compute_hit20(extractor_rows), "chance20": float(
            stats.compute_chances(extractor_rows, e2e3.HIT_RANK_CUTOFF).mean())}
    return cell


def _describe_choice(step0, method, cells):
    best = e2e3.find_first_best(cells)
    return {"setting": best["setting"],
            "hit20_mean_of_extractors": best["hit20_mean_of_extractors"],
            "edges": find_edges(step0, method, tuple(best["setting"]))}


def find_edges(step0, method, setting):
    """The dimensions of the grid of `method` in which `setting` lies on an
    edge."""
    dimensions = [("square_side_px",
                   [e2e3.parse_side_px(side_px) for side_px in step0["square_side_px"]])]
    if method == "baseline":
        dimensions.append(("k", [int(baseline_k) for baseline_k in step0["baseline_k"]]))
    else:
        dimensions += [("sigma1_factor", list(step0["sigma1_factors"])),
                       ("sigma2_deg", [float(value) for value in step0["sigma2_deg"]])]
    return e2e3.find_grid_edges(
        [(name, values, value) for (name, values), value in zip(dimensions, setting)])


def _find_best_per_side(model_cells):
    """The first cell of Q+A1 with the highest hit@20 at each side."""
    best_per_side = {}
    for cell in model_cells:
        side_px = cell["setting"][0]
        if (side_px not in best_per_side or cell["hit20_mean_of_extractors"]
            > best_per_side[side_px]["hit20_mean_of_extractors"]):
            best_per_side[side_px] = cell
    return best_per_side


def _measure_prefilter_sides(inputs, best_per_side):
    """Q+A1 at the best setting of each side, as a pre-filter on DB1_B, and the
    pre-filter by the rule of [step0.prefilter]."""
    logger.info("the pre-filter on DB1_B")
    step0 = inputs.subset.declaration["step0"]
    sides_px = [e2e3.parse_side_px(declared_side_px)
                for declared_side_px in step0["square_side_px"]]
    e4_plan = E4Plan(_define_side_filters(sides_px, best_per_side, inputs.s_d),
                     prefilter.parse_k_values({"K": step0["prefilter"]["K"]}))
    side_rows, side_time_rows = _measure_e4_plan(inputs.subset, e4_plan)
    side_cells, _ = cascades.build_success_cells(side_rows, inputs.bootstrap)
    side_trial = E4Trial(side_cells, compute_median_times(side_time_rows))
    prefilter_setting, options = choose_prefilter(
        side_trial, PrefilterGrid(sides_px, e4_plan.list_lengths), best_per_side)
    return SideMeasurement(side_rows, side_time_rows, side_trial, prefilter_setting, options)


def _define_side_filters(sides_px, best_per_side, s_d):
    return {"side %s" % side_px: (
        "descriptor", e2e3.convert_to_kernel_side_px(side_px),
        best_per_side[side_px]["setting"][1] * s_d,
        float(best_per_side[side_px]["setting"][2]), False) for side_px in sides_px}


def _measure_e4_plan(subset, e4_plan):
    """The success rows and the time rows of an E4 plan on the main set."""
    loaded_subset, statistics = subset.loaded_subset, subset.declaration["statistics"]
    _JOB.update(records=loaded_subset["e0"]["pairs"], images=loaded_subset["images"],
                tol=subset.tolerances, seed=statistics["seed"],
                e4_stream=statistics["streams"]["e4_random"],
                specs=e4_plan.filter_definitions, k_list=e4_plan.list_lengths)
    try:
        side_rows = e2e3.collect_task_rows(loaded_subset["main"], _measure_e4_pair,
                                           SERIAL_VARIABLE)
        side_time_rows = run_timing_pass(loaded_subset["main"], e4_plan)
    finally:
        _JOB.clear()
    return side_rows, side_time_rows


def choose_prefilter(side_trial, prefilter_grid, best_per_side):
    """[step0.prefilter]: the (side, K) with the highest success, mean of
    the two extractors, among those faster than the exhaustive search for
    both; a tie takes the smaller side, then the smaller K."""
    options = [_build_prefilter_option(side_trial, side, cutoff)
               for side in enumerate(prefilter_grid.sides_px)
               for cutoff in enumerate(prefilter_grid.list_lengths)]
    faster_options = [option for option in options if option["faster"]]
    prefilter_setting = (_take_best_option(faster_options, best_per_side) if faster_options
                         else None)
    for option in options:
        option.pop("order")
    return prefilter_setting, options


def _build_prefilter_option(side_trial, side, cutoff):
    """One (side, K); `side` and `cutoff` are (position, value)."""
    side_position, side_px = side
    cutoff_position, list_length = cutoff
    name, label = "side %s" % side_px, prefilter.make_k_label(list_length)
    success_mean = float(np.mean([side_trial.cells[(name, label, extractor)]["success"]["mean"]
                                  for extractor in templates.EXTRACTORS]))
    is_faster = all(
        side_trial.median_times[(name, label, extractor)]["total_ns"]["median"]
        < side_trial.median_times[("exhaustive", "all", extractor)]["total_ns"]["median"]
        for extractor in templates.EXTRACTORS)
    return {"side_px": side_px, "K": label, "success_mean_of_extractors": success_mean,
            "faster": is_faster, "order": (side_position, cutoff_position)}


def _take_best_option(faster_options, best_per_side):
    top = max(option["success_mean_of_extractors"] for option in faster_options)
    option = sorted(
        [option for option in faster_options if option["success_mean_of_extractors"] == top],
        key=lambda option: option["order"])[0]
    cell = best_per_side[option["side_px"]]
    return {"side_px": option["side_px"], "K": None if option["K"] == "all" else int(option["K"]),
            "sigma1_factor": cell["setting"][1], "sigma2_deg": cell["setting"][2],
            "success_mean_of_extractors": option["success_mean_of_extractors"]}


def build_settings(chosen, s_d):
    settings = {"s_d": s_d}
    for method, cell in chosen.items():
        settings[method] = tuple(cell["setting"])
    return settings


def _write_step0(inputs, outcome, started):
    code, is_provisional = extraction.read_provenance()
    evaluation = outcome.evaluation
    header = StepHeader(SUBSET_B, "step 0", inputs.declaration_file, inputs.subset.loaded_subset,
                        inputs.sources, code,
                        is_provisional or inputs.levels_record["record"]["provisional"], None,
                        started)
    files = {"grid.csv.gz": (GRID_FIELDS, outcome.grid.rows),
             "prefilter.csv.gz": (e2e3_run.E4_FIELDS, outcome.sides.rows),
             "genuine.csv.gz": (e2e3_run.GENUINE_FIELDS, evaluation.rows),
             "impostors.csv.gz": (e2e3_run.IMPOSTOR_FIELDS, evaluation.impostor_rows),
             "e4.csv.gz": (e2e3_run.E4_FIELDS, evaluation.e4_rows)}
    time_files = {"prefilter_times.csv.gz": (e2e3_run.TIME_FIELDS, outcome.sides.time_rows),
                  "times.csv.gz": (e2e3_run.TIME_FIELDS, evaluation.time_rows)}
    return _write(inputs.paths, header, StepOutputs(
        _build_step0_result(inputs, outcome), _build_step0_times(outcome), files, time_files))


def _build_step0_result(inputs, outcome):
    choice, evaluation = outcome.choice, outcome.evaluation
    predictions = stats.make_predictions(evaluation.result["comparisons"])
    return {"pairs": len(inputs.subset.loaded_subset["main"]),
            "grid_top5": {method: _list_top_cells(method_cells)
                          for method, method_cells in choice.cells_by_method.items()},
            "chosen": choice.chosen, "same_setting": _find_same_settings(choice.chosen),
            "per_side_model": {
                str(side_px): {"setting": cell["setting"],
                               "hit20_mean_of_extractors": cell["hit20_mean_of_extractors"]}
                for side_px, cell in choice.best_per_side.items()},
            "prefilter_success": list_cells(outcome.sides.trial.cells),
            "evaluation_DB1_B": evaluation.result, "predictions": [
                {"name": prediction_key[0], "extractor": prediction_key[1], "predicted": predicted}
                for prediction_key, predicted in sorted(predictions.items())],
            "s_d_px": inputs.s_d, "stops": []}


def _list_top_cells(method_cells):
    """The cells of one method with the highest hit@20."""
    return sorted(method_cells, key=lambda cell: -cell["hit20_mean_of_extractors"])[:N_TOP_CELLS]


def _find_same_settings(chosen):
    """The groups of methods that chose one setting."""
    methods_by_setting = {}
    for method, cell in chosen.items():
        methods_by_setting.setdefault(json.dumps(cell["setting"]), []).append(method)
    return [methods for methods in methods_by_setting.values() if len(methods) > 1]


def _build_step0_times(outcome):
    sides, evaluation_times = outcome.sides, outcome.evaluation.times
    e4_prediction = ("pays off" if sides.prefilter_setting is not None and evaluation_times.get(
        "prefilter_pays_off", {}).get("pays_off") else "no prediction")
    return {"note": e2e3_run.TIMES_NOTE, "cpu": runfiles.read_cpu_model(),
            "prefilter_options": sides.options, "prefilter": sides.prefilter_setting,
            "e4_prediction": e4_prediction,
            "prefilter_times": list_cells(sides.trial.median_times),
            "evaluation_DB1_B": evaluation_times}


def list_cells(cells_by_key):
    """The cells of a {(filter, list, extractor): cell} table, in key order."""
    return [dict(filter=filter_name, list=label, extractor=extractor, **cell)
            for (filter_name, label, extractor), cell in sorted(cells_by_key.items())]


# ------------------------------------------------------------ step 1
def run_step1(repo_root, derived_root):
    """Step 1 on fvc2002/DB1_A at the settings of the committed step 0:
    (outcome, output_dir, record, tracked path)."""
    started = time.time()
    declaration, declaration_file = declarations.read(repo_root, DECLARATION)
    code, is_provisional = extraction.read_provenance()
    step0_path, step0_record = find_committed_step0(repo_root, declaration_file, code)
    roots = declarations.Roots(repo_root, derived_root)
    sources = declarations.check_sources(declaration, roots, SOURCES)
    levels_record = declarations.read_source(declaration, roots, "levels_record")
    subset = _load_subset_a(repo_root, derived_root, declaration)
    step0_result = step0_record["result"]
    evaluation = evaluate(subset, build_settings(step0_result["chosen"], step0_result["s_d_px"]),
                          step0_record["times"]["prefilter"])
    header = StepHeader(SUBSET_A, "step 1", declaration_file, subset.loaded_subset, sources, code,
                        is_provisional or levels_record["record"]["provisional"],
                        e2e3.describe_record_file(repo_root, step0_path), started)
    return _write((repo_root, derived_root), header,
                  _build_step1_outputs(step0_record, evaluation))


def find_committed_step0(repo_root, declaration_file, code):
    """The record of step 0 under this declaration: (path, record). The tree
    must be clean, so that the record is committed."""
    found = e2e3.check_one_record(
        e2e3.list_committed_records(repo_root, declaration_file, "tuned"), "step 0")
    e2e3.check_tree_is_clean(code, "step 0")
    return found


def _load_subset_a(repo_root, derived_root, declaration):
    loaded_subset = templates.load_subset(declarations.Roots(repo_root, derived_root), SUBSET_A,
                                          declaration)
    return Subset(declaration, loaded_subset, prefilter.check_gate_tolerances(
        declaration, loaded_subset["e0"]["record"], TOLERANCE_KEY[SUBSET_A]))


def _build_step1_outputs(step0_record, evaluation):
    """The predictions of step 0 checked, the gates and the settings; the
    E4 prediction in the times."""
    step0_result, step0_times = step0_record["result"], step0_record["times"]
    result, times = evaluation.result, evaluation.times
    predictions = {(prediction["name"], prediction["extractor"]): prediction["predicted"]
                   for prediction in step0_result["predictions"]}
    result["predictions"] = {
        "P1": e2e3_run.check_p1(result),
        "comparisons": stats.check_predictions(predictions, result["comparisons"])}
    result["stops"] = ([] if all(gate_cell["holds"] for gate_cell in result["a3_gate"].values())
                       else ["the A3 gate of E1 fails"])
    result["settings"] = step0_result["chosen"]
    times.update(e4_prediction=_check_e4_prediction(step0_times, times),
                 prefilter=step0_times["prefilter"], cpu=runfiles.read_cpu_model(),
                 note=e2e3_run.TIMES_NOTE)
    return StepOutputs(result, times, {
        "genuine.csv.gz": (e2e3_run.GENUINE_FIELDS, evaluation.rows),
        "impostors.csv.gz": (e2e3_run.IMPOSTOR_FIELDS, evaluation.impostor_rows),
        "e4.csv.gz": (e2e3_run.E4_FIELDS, evaluation.e4_rows)},
                       {"times.csv.gz": (e2e3_run.TIME_FIELDS, evaluation.time_rows)})


def _check_e4_prediction(step0_times, times):
    if step0_times["prefilter"] is not None and step0_times["e4_prediction"] == "pays off":
        return {"predicted": "pays off", "holds": times["prefilter_pays_off"]["pays_off"]}
    return {"predicted": "no prediction", "holds": None}


# ------------------------------------------------------------ the arms
def evaluate(subset, settings, prefilter_setting):
    """The arms of step 1 on one subset at the chosen settings: the result,
    the rows and the times."""
    plan = _plan_arms(subset, settings, prefilter_setting)
    measurements = _measure_arms(subset, settings, plan)
    result, success_cells = _build_arm_result(subset, plan, measurements)
    times = _build_arm_times(measurements.time_rows, success_cells, prefilter_setting)
    return Evaluation(result, measurements.rows, measurements.impostor_rows,
                      measurements.e4_rows, measurements.time_rows, times)


def _plan_arms(subset, settings, prefilter_setting):
    declaration, loaded_subset = subset.declaration, subset.loaded_subset
    statistics = declaration["statistics"]
    variants = [tuple(variant) for variant in declaration["methods"]["variants"]]
    fingers = loaded_subset["fingers"]
    list_lengths = prefilter.parse_k_values({"K": declaration["step0"]["prefilter"]["K"]})
    return ArmPlan(variants,
                   stats.draw_bootstrap(stats.read_bootstrap_stream(statistics), fingers),
                   E4Plan(define_e4_filters(settings, prefilter_setting), list_lengths),
                   e2e3_run.list_pairs_with_ground_truth(loaded_subset["e0"]["pairs"]))


def define_e4_filters(settings, prefilter_setting):
    """The E4 filters of step 1. Without a pre-filter setting, the three
    filters that need it are left out."""
    kernel_side_px, sigma1_px, sigma2_deg = compute_descriptor_setting(
        settings, e2e3_run.MODEL_METHOD)
    filter_definitions = {
        "tuned": ("descriptor", kernel_side_px, sigma1_px, sigma2_deg, False),
        "baseline": ("baseline", e2e3.convert_to_kernel_side_px(settings["baseline"][0]),
                     int(settings["baseline"][1]))}
    if prefilter_setting is not None:
        prefilter_parameters = (e2e3.convert_to_kernel_side_px(prefilter_setting["side_px"]),
                                float(prefilter_setting["sigma1_factor"]) * settings["s_d"],
                                float(prefilter_setting["sigma2_deg"]))
        filter_definitions["prefilter"] = ("descriptor",) + prefilter_parameters + (False,)
        filter_definitions["prefilter_oracle"] = ("descriptor",) + prefilter_parameters + (True,)
        filter_definitions["random"] = ("random", prefilter_parameters[0])
    return filter_definitions


def compute_descriptor_setting(settings, method):
    """(kernel side, sigma1, sigma2) of a variant at its chosen setting."""
    square_side_px, sigma1_factor, sigma2_deg = settings[method]
    return (e2e3.convert_to_kernel_side_px(square_side_px), float(sigma1_factor) * settings["s_d"],
            float(sigma2_deg))


def _measure_arms(subset, settings, plan):
    """The genuine, impostor and E4 pairs through the pool, then the timing
    pass."""
    loaded_subset, statistics = subset.loaded_subset, subset.declaration["statistics"]
    e0 = loaded_subset["e0"]
    _JOB.clear()
    _JOB.update(records=e0["pairs"], lists=e0["true_pairs"], images=loaded_subset["images"],
                variants=plan.variants, settings=settings, impostors=loaded_subset["impostors"],
                tol=subset.tolerances, k_list=plan.e4_plan.list_lengths, seed=statistics["seed"],
                e4_stream=statistics["streams"]["e4_random"],
                specs=plan.e4_plan.filter_definitions)
    try:
        return _measure_arms_in_pool(loaded_subset, plan)
    finally:
        _JOB.clear()


def _measure_arms_in_pool(loaded_subset, plan):
    logger.info("genuine pairs")
    rows, drift, a3 = _measure_genuine_pairs(loaded_subset["e0"]["pairs"], plan.with_ground_truth)
    logger.info("impostor pairs")
    impostor_rows = e2e3.collect_task_rows(list(range(len(loaded_subset["impostors"]))),
                                           _measure_impostor_pair, SERIAL_VARIABLE)
    logger.info("E4")
    e4_rows = e2e3.collect_task_rows(loaded_subset["main"], _measure_e4_pair, SERIAL_VARIABLE)
    logger.info("E4 timing pass")
    time_rows = run_timing_pass(loaded_subset["main"], plan.e4_plan)
    return ArmMeasurements(rows, drift, a3, impostor_rows, e4_rows, time_rows)


def _measure_genuine_pairs(pair_records, with_ground_truth):
    """The genuine rows; on the main set, the drift and the A3 differences."""
    rows, drift, a3 = [], [], {}
    for pair_index, pair_output in zip(with_ground_truth, pool.run(
        with_ground_truth, _measure_genuine_pair, SERIAL_VARIABLE)):
        rows.extend(pair_output["rows"])
        if pair_records[pair_index].get("main_set"):
            drift.append(pair_output["drift"])
            e2e3_run.add_a3_differences(a3, pair_output["a3"])
    return rows, drift, a3


def _measure_genuine_pair(pair_index):
    """The rows of one pair at the chosen settings, both extractors, and its
    A3 differences and drift."""
    head = e2e3_run.make_genuine_head(pair_index, _JOB["records"][pair_index])
    output = {"rows": [], "a3": {}, "drift": {}}
    for extractor in templates.EXTRACTORS:
        pair_minutiae = e2e3.read_pair_minutiae(_JOB, head, extractor)
        oracle_centre = None
        for variant in _JOB["variants"]:
            oracle_centre = _measure_variant(pair_minutiae, variant, output)
        output["rows"].extend(_measure_baseline(pair_minutiae, oracle_centre))
    return output


def _measure_variant(pair_minutiae, variant, output):
    """The rows of one variant at its setting, without and with the oracle
    centre: its oracle centre."""
    region, angle = variant
    setting = compute_descriptor_setting(_JOB["settings"], e2e3_run.format_method(region, angle))
    description_a = descriptor.describe(pair_minutiae.minutiae_a, region, angle, setting[0])
    oracle_centre = rigid.apply_transform(_JOB["records"][pair_minutiae.head["pair"]]["transform"],
                                          description_a["centre"][None])[0]
    for has_oracle in (False, True):
        _measure_variant_arm(e2e3_run.VariantArm(pair_minutiae, region, angle, description_a,
                                                 oracle_centre, has_oracle), setting, output)
    return oracle_centre


def _measure_variant_arm(arm, setting, output):
    method = e2e3_run.format_method(arm.region, arm.angle)
    ordering = e2e3_run.compare_variant(arm, setting)
    output["rows"].extend(e2e3_run.build_tau_rows(
        e2e3_run.make_arm_fields(arm.pair_minutiae, method), ordering,
        {"max_R": e2e3_run.find_max_match_ratio(ordering.ranking["match_ratio"]),
         "n_R_threshold": None, "min_score": None}))
    if e2e3_run.is_a3_arm(arm):
        output["a3"][(arm.pair_minutiae.extractor, arm.region)] = (
            e2e3_run.compute_a3_differences(ordering))
    if not arm.has_oracle and method == e2e3_run.MODEL_METHOD:
        output["drift"][arm.pair_minutiae.extractor] = e2e3_run.measure_drift(arm, ordering)


def _measure_baseline(pair_minutiae, oracle_centre):
    """The rows of the baseline at its setting, without and with the oracle
    centre of the last variant."""
    baseline_setting = _JOB["settings"]["baseline"]
    rows = []
    for regions in e2e3_run.describe_model_regions(
        pair_minutiae, e2e3.convert_to_kernel_side_px(baseline_setting[0]), oracle_centre):
        rows.extend(
            e2e3_run.measure_baseline_arm(pair_minutiae, regions, int(baseline_setting[1])))
    return rows


def _measure_impostor_pair(impostor_index):
    name_a, name_b = _JOB["impostors"][impostor_index]
    head = e2e3_run.make_impostor_head(name_a, name_b)
    rows = []
    for extractor in templates.EXTRACTORS:
        rows.extend(_measure_impostor_extractor(dict(head, extractor=extractor)))
    return rows


def _measure_impostor_extractor(fields):
    settings = _JOB["settings"]
    minutiae_a, minutiae_b = e2e3_run.read_minutiae(_JOB["images"], fields)
    rows = []
    for region, angle in _JOB["variants"]:
        method = e2e3_run.format_method(region, angle)
        kernel_side_px, sigma1_px, sigma2_deg = compute_descriptor_setting(settings, method)
        comparison = descriptor.compare(minutiae_a, minutiae_b, region, angle, kernel_side_px,
                                        sigma1_px, sigma2_deg)
        rows.append(dict(fields, method=method,
                         anchor_pairs_defined=comparison["anchor_pairs_defined"],
                         max_R=e2e3_run.find_max_match_ratio(comparison["match_ratio"]),
                         n_R_threshold=None, min_score=None))
    baseline_setting = (e2e3.convert_to_kernel_side_px(settings["baseline"][0]),
                        int(settings["baseline"][1]))
    rows.append(e2e3_run.measure_baseline_impostor(fields, _JOB["images"], baseline_setting))
    return rows


# ------------------------------------------------------------ E4
def _measure_e4_pair(pair_index):
    return _build_e4_rows(E4Plan(_JOB["specs"], _JOB["k_list"]), pair_index)


def _build_e4_rows(e4_plan, pair_index):
    """Success rows of one pair: the exhaustive search and each filter and
    list."""
    head = corpus.make_pair_head(pair_index, _JOB["records"][pair_index])
    e4_lists = prefilter.E4Lists(e4_plan.list_lengths, None)
    rows = []
    for extractor_index, extractor in enumerate(templates.EXTRACTORS):
        alignment_pair = e2e3_run.read_alignment_pair(_JOB, pair_index, extractor)
        fields = dict(head, extractor=extractor)
        rows.append(dict(fields, **e2e3_run.search_exhaustively(alignment_pair)))
        random_key = e2e3_run.make_random_key(_JOB, pair_index, extractor_index)
        for filter_name, filter_definition in e4_plan.filter_definitions.items():
            ranking = rank_anchor_pairs(filter_definition, alignment_pair, random_key)
            rows.extend(dict(fields, filter=filter_name, **search) for search
                        in e2e3_run.search_ranking(alignment_pair, ranking, e4_lists))
    return rows


def rank_anchor_pairs(filter_definition, alignment_pair, random_key):
    """The anchor pairs of a filter, full-list indices, in its order:
    {anchor_a, anchor_b, match_ratio: None}. `filter_definition`:
    ("descriptor", side, s1, s2, oracle), ("baseline", side, k) or
    ("random", side)."""
    kind = filter_definition[0]
    if kind == "descriptor":
        anchor_a, anchor_b = _rank_by_descriptor(filter_definition, alignment_pair)
    elif kind == "baseline":
        anchor_a, anchor_b = _rank_by_baseline(filter_definition, alignment_pair)
    else:
        anchor_a, anchor_b = _rank_randomly(filter_definition, alignment_pair, random_key)
    return {"anchor_a": anchor_a, "anchor_b": anchor_b, "match_ratio": None}


def _rank_by_descriptor(filter_definition, alignment_pair):
    _, kernel_side_px, sigma1_px, sigma2_deg, has_oracle = filter_definition
    centre_b = None
    if has_oracle:
        centre_a = descriptor.describe(alignment_pair.minutiae_a, *filters.MODEL,
                                       kernel_side_px)["centre"]
        centre_b = rigid.apply_transform(alignment_pair.transform, centre_a[None])[0]
    comparison = descriptor.compare(alignment_pair.minutiae_a, alignment_pair.minutiae_b,
                                    *filters.MODEL, kernel_side_px, sigma1_px, sigma2_deg,
                                    centre_b=centre_b)
    return comparison["anchor_a"], comparison["anchor_b"]


def _describe_model_pair(alignment_pair, kernel_side_px):
    return (descriptor.describe(alignment_pair.minutiae_a, *filters.MODEL, kernel_side_px),
            descriptor.describe(alignment_pair.minutiae_b, *filters.MODEL, kernel_side_px))


def _rank_by_baseline(filter_definition, alignment_pair):
    description_a, description_b = _describe_model_pair(alignment_pair, filter_definition[1])
    baseline_order = baseline.order_anchor_pairs(description_a, description_b,
                                                 filter_definition[2])
    return baseline_order["anchor_a"], baseline_order["anchor_b"]


def _rank_randomly(filter_definition, alignment_pair, random_key):
    anchors = e2e3_run.pair_every_region_minutia(
        *_describe_model_pair(alignment_pair, filter_definition[1]))
    if anchors is None:
        return np.zeros(0, np.int64), np.zeros(0, np.int64)
    anchor_a, anchor_b = anchors
    permutation = np.random.default_rng(random_key).permutation(len(anchor_a))
    return anchor_a[permutation], anchor_b[permutation]


def run_timing_pass(main_set, e4_plan):
    """`e2e3_run.run_timing_pass` of the filters of `e4_plan`."""
    return e2e3_run.run_timing_pass(main_set, functools.partial(_time_pair, e4_plan))


def _time_pair(e4_plan, pair_index, time_rows):
    e4_lists = prefilter.E4Lists(e4_plan.list_lengths, None)
    for extractor_index, extractor in enumerate(templates.EXTRACTORS):
        alignment_pair = e2e3_run.read_alignment_pair(_JOB, pair_index, extractor)
        fields = {"pair": pair_index, "extractor": extractor}
        time_rows.append(dict(fields, **e2e3_run.time_exhaustive_search(alignment_pair)))
        random_key = e2e3_run.make_random_key(_JOB, pair_index, extractor_index)
        for filter_name, filter_definition in e4_plan.filter_definitions.items():
            timed_ranking = e2e3_run.rank_timed(functools.partial(
                rank_anchor_pairs, filter_definition, alignment_pair, random_key))
            time_rows.extend(dict(fields, filter=filter_name, **times) for times in
                             e2e3_run.time_ranking(alignment_pair, timed_ranking, e4_lists))


def compute_median_times(time_rows):
    return {key: e2e3_run.compute_time_quartiles(cell_rows)
            for key, cell_rows in e2e3_run.group_by_cell(time_rows).items()}


def pays_off(e4_trial, key):
    """For both extractors and `key`, (filter, list): the interval of success
    minus the exhaustive success does not lie below 0, and the median total
    time is below the exhaustive one."""
    filter_name, label = key
    out = {}
    for extractor in templates.EXTRACTORS:
        difference = e4_trial.cells[(filter_name, label, extractor)]["minus_exhaustive"]
        total_ns, exhaustive_ns = (
            e4_trial.median_times[(filter_name, label, extractor)]["total_ns"]["median"],
            e4_trial.median_times[("exhaustive", "all", extractor)]["total_ns"]["median"])
        out[extractor] = {"minus_exhaustive": difference, "total_ns": total_ns,
                          "exhaustive_ns": exhaustive_ns,
                          "pays_off": bool(difference["hi"] >= 0.0 and total_ns < exhaustive_ns)}
    return {"by_extractor": out,
            "pays_off": all(extractor_payoff["pays_off"] for extractor_payoff in out.values())}


# ------------------------------------------------------------ the result of the arms
def _build_arm_result(subset, plan, measurements):
    """The result of the arms, and the success cells of E4 by (filter, list,
    extractor)."""
    loaded_subset = subset.loaded_subset
    sample = e2e3_run.GenuineSample(measurements.rows, plan.variants, plan.bootstrap)
    result = {"pairs": len(loaded_subset["e0"]["pairs"]),
              "pairs_with_ground_truth": len(plan.with_ground_truth),
              "main_set": len(loaded_subset["main"]),
              "impostor_pairs": len(loaded_subset["impostors"]),
              "a3_gate": e2e3_run.check_a3_gate(measurements.a3, subset.tolerances),
              "centroid_drift_px": e2e3_run.summarise_drift(measurements.drift)}
    result.update(e2e3_run.build_arm_tables(sample, measurements.impostor_rows, ["baseline"]))
    success_cells, rows_by_cell = cascades.build_success_cells(measurements.e4_rows,
                                                               plan.bootstrap)
    result["e4"] = {"cells": list_cells(success_cells),
                    "tuned_minus_baseline_K20": e2e3_run.compare_e4_filters(
                        rows_by_cell, ("tuned", "baseline", "20"), plan.bootstrap)}
    result["comparisons"] = list_comparisons(result)
    return result, success_cells


def _build_arm_times(time_rows, success_cells, prefilter_setting):
    median_times = compute_median_times(time_rows)
    times = {"cells": list_cells(median_times)}
    if prefilter_setting is not None:
        times["prefilter_pays_off"] = pays_off(
            E4Trial(success_cells, median_times),
            ("prefilter", prefilter.make_k_label(prefilter_setting["K"])))
    return times


def list_comparisons(result):
    """Each comparison of [step1.comparisons], per extractor."""
    out = []
    for extractor in templates.EXTRACTORS:
        out.extend(_list_baseline_comparisons(result, extractor))
    for cell in result["oracle_gain"]:
        out.extend(dict(name="oracle_gain %s hit@%s" % (cell["method"], rank_cutoff),
                        extractor=cell["extractor"], holm=False,
                        **_take_interval(cell["main_set"][rank_cutoff]))
                   for rank_cutoff in ("20", "1"))
    for rank_cutoff, family in (("20", "hit20"), ("1", "hit1")):
        out.extend(dict(name="%s minus model hit@%s" % (cell["method"], rank_cutoff),
                        extractor=cell["extractor"], holm=True, rejected=cell["rejected"],
                        **_take_interval(cell)) for cell in result["holm"][family])
    return out


def _list_baseline_comparisons(result, extractor):
    model_minus_baseline = result["versus"]["model_minus_baseline"][extractor]
    out = [dict(name="model_minus_baseline hit@%s" % rank_cutoff, extractor=extractor,
                holm=False, **_take_interval(model_minus_baseline[rank_cutoff]))
           for rank_cutoff in ("20", "1")]
    out.append(dict(name="model_minus_baseline E4 success at K = 20", extractor=extractor,
                    holm=False,
                    **_take_interval(result["e4"]["tuned_minus_baseline_K20"][extractor])))
    out.append(dict(name="separation model_minus_baseline", extractor=extractor, holm=False,
                    **_take_interval(result["impostors"]["p7"][extractor]["difference"])))
    return out


def _take_interval(cell):
    return {field: cell[field] for field in ("mean", "lo", "hi")}


# ------------------------------------------------------------ outputs
def _write(paths, header, outputs):
    """Write the tables, the times, the record and the tracked record of a
    step. `paths`: (repo_root, derived_root)."""
    repo_root, derived_root = paths
    e2e3.complete_code(header.code, repo_root, runfiles.CodeScope(MODULES, SERIAL_VARIABLE))
    output = runfiles.open_output(derived_root, "tuned", header.subset)
    outputs.result["files_sha256"] = runfiles.write_tables(output, outputs.files)
    outputs.times["files_sha256"] = runfiles.write_tables(output, outputs.time_files)
    is_provisional = header.is_provisional or e2e3.is_subset_provisional(header.loaded_subset)
    record = dict(
        e2e3.start_record("E2E3-DB1A-tuned " + header.kind, is_provisional,
                          header.loaded_subset),
        declaration=header.declaration_file, code=header.code, sources_sha256=header.sources,
        step0=header.step0, result=outputs.result, times=outputs.times,
        wall_seconds=time.time() - header.started)
    outcome = runfiles.settle_record(output, record)
    tracked = write_tracked(repo_root, header, record)
    logger.info("%s: %s", outcome, output.output_dir)
    return outcome, output.output_dir, record, tracked


def write_tracked(repo_root, header, record):
    result = dict(record["result"])
    tracked = dict(
        e2e3.start_tracked_record(header.subset, "tuned", record),
        protocol_id="E2E3-DB1A-tuned %s" % header.kind,
        statistics="hit@K, chance and E4 success as the declarations define them; "
                   "the separation is auc@1 of MAN-metrics used as a statistic; not "
                   "registered metrics",
        seed=DECLARED_SEED, n_genuine=result.get("main_set", result.get("pairs")),
        n_impostor=result.get("impostor_pairs",
                              result.get("evaluation_DB1_B", {}).get("impostor_pairs")),
        descriptor_kernel=record["code"]["descriptor_kernel"],
        prefilter_kernel=record["code"]["prefilter_kernel"], step0=record["step0"],
        result=result, times=record["times"])
    return runfiles.write_tracked(repo_root, tracked)
