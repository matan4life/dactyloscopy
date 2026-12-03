"""Step 1 of `experiments/E2E3-DB1A.toml`: E2, E3 and E4 on fvc2002/DB1_A,
in one run.

- Genuine pairs, every pair with a ground truth: the six variants without
  and with the oracle centre, the baseline (k = 6) without and with it,
  place alone without and with it, and tuned Q+A1; each at tau = delta, 5
  and 12. Mechanism 1 and the A3 gate of E1 on the main set.
- Impostor pairs of the MFA index: max match_ratio and the count at the
  threshold for the six variants; the smallest baseline score.
- Synthetic: the identity copy (the gate of E1), crop at q50 and q10, and
  joint, drawn as E1 draws them, with the seed and the levels of E1; each
  copy without and with the oracle centre. `trial.run_trials` runs each trial.
- E4 on the main set: the six filters, the exhaustive search, and then a
  timing pass of its own, alone, in one process. The times go to a file of
  their own and to `times` of the record, outside `result`: a rerun
  reports them and does not compare them.

Step 1 refuses to run on fvc2002/DB1_A unless the tree is clean and the
committed records of step 0 and step 0b, under this declaration, are
there. `make e2e3-check` runs the same code on fvc2002/DB1_B as a check of
the code: its outputs go to `derived/recs/e2e3-check/` and no tracked file
is written.
"""
import functools
import logging
import math
import os
import time
from typing import NamedTuple

import numpy as np

from implementation.alignment import alignment, cascades, prefilter, transforms
from implementation.common import corpus, declarations, pool, rigid, runfiles, stats
from implementation.descriptor import baseline, descriptor, filters, perturb, trial, truth
from implementation.extraction import extraction, templates
from implementation.studies.e2e3 import e2e3

logger = logging.getLogger(__name__)

MODULE = "implementation/studies/e2e3/e2e3_run.py"
MODULES = ("implementation/descriptor/baseline.py", "implementation/descriptor/descriptor.py",
           "implementation/studies/development/diagnosis.py", "implementation/studies/e1/e1.py",
           "implementation/descriptor/perturb.py", "implementation/studies/e1/e1_real.py",
           "implementation/studies/e2e3/e2e3.py", "implementation/common/stats.py",
           "implementation/studies/e2e3/e4.py", "implementation/alignment/prefilter.py",
           "implementation/alignment/alignment.py", MODULE)
E1_DECLARATION = "experiments/E1-known-transforms.toml"
SUBSET = "fvc2002/DB1_A"
CHECK_SUBSET = "fvc2002/DB1_B"
SERIAL_VARIABLE = "E2E3_SERIAL"
SOURCES = ("development_results", "development_record", "levels_record", "e1_declaration",
           "e0_record_DB1_B", "e0_record_DB1_A")
STEPS_BEFORE = (("step0", "tuning"), ("step0b", "e4-gate"))    # (step, kind of its record)
TAUS = ("delta", "5", "12")
RANK_CUTOFFS = (1, 20, 100)
TOP = 20
SYNTHETIC = ("identity", "crop", "joint")
TOLERANCE_KEY = {"fvc2002/DB1_A": "tolerance_DB1_A", "fvc2002/DB1_B": "tolerance_DB1_B"}
_JOB = {}
TIMING_JOB_KEYS = ("records", "images", "published", "tuned", "threshold", "baseline_k", "tol",
                   "k_list", "seed", "e4_stream")    # the part of `_JOB` that the timing reads
# The strata of the hit@K tables: (in the main set, tau, a field and its value or None).
STRATA = {"main_set": (True, "delta", None), "tercile_1": (True, "delta", ("tercile", 1)),
          "tercile_2": (True, "delta", ("tercile", 2)),
          "tercile_3": (True, "delta", ("tercile", 3)),
          "direct": (True, "delta", ("provenance", "direct")), "tau_5": (True, "5", None),
          "tau_12": (True, "12", None), "outside_main_set": (False, "delta", None)}
TERCILES = (1, 2, 3)
GAIN_STRATA = (("main_set", None), ("tercile_1", 1), ("tercile_2", 2), ("tercile_3", 3))
E4_COMPARISONS = (("published_minus_random", ("published", "random", "20")),
                  ("published_minus_baseline", ("published", "baseline", "20")),
                  ("oracle_minus_published", ("oracle", "published", "20")))
TIME_NS_FIELDS = ("filter_ns", "verify_ns", "total_ns")
TIMES_NOTE = "measurements of the machine: a rerun reports them and does not compare them"
TRACKED_FIELDS = ("pairs", "pairs_with_ground_truth", "main_set",
                  "outside_main_set_with_ground_truth", "without_ground_truth", "impostor_pairs",
                  "synthetic_trials", "tuned_setting", "identity_gate", "over_bound", "a3_gate",
                  "centroid_drift_px", "genuine", "oracle_gain", "versus", "mcnemar_p2", "holm",
                  "impostors", "mechanism_1", "synthetic", "e4", "predictions", "stops",
                  "files_sha256")

GENUINE_FIELDS = ("pair", "a", "b", "finger", "main_set", "provenance", "tercile", "extractor",
                  "method", "oracle", "tau", "n_a", "n_b", "G", "rank", "max_R",
                  "n_R_threshold", "min_score")
IMPOSTOR_FIELDS = ("a", "b", "finger_a", "finger_b", "extractor", "method",
                   "anchor_pairs_defined", "max_R", "n_R_threshold", "min_score")
PLACE_FIELDS = ("pair", "a", "b", "finger", "extractor", "oracle", "wrong", "e_top_median",
                "e_wrong_median", "rho")
SYNTHETIC_FIELDS = ("impression", "finger", "extractor", "condition", "level", "value", "repeat",
                    "oracle", "region", "angle", "n_a", "n_b", "anchor_pairs_defined", "G", "rank",
                    "true_exact", "exempt", "over_bound", "centre_shift_px")
E4_FIELDS = ("pair", "a", "b", "finger", "extractor", "filter", "list", "candidates", "skipped",
             "hypotheses", "n", "success", "apart_px")
TIME_FIELDS = ("pair", "a", "b", "extractor", "filter", "list", "filter_ns", "verify_ns",
               "total_ns")
PROGRESS_INTERVAL_PAIRS = 500    # the timing pass logs its progress after so many pairs
QUARTILE_LOW_PERCENT = 25
QUARTILE_HIGH_PERCENT = 75
N_P9_CELLS = 4    # the two methods around the centre, for each of the two extractors


def format_method(region, angle):
    return "%s, %s" % (region, angle)


MODEL_METHOD = format_method(*filters.MODEL)


class RunPaths(NamedTuple):
    """The roots of step 1 and the subset it runs on."""
    repo_root: str
    derived_root: str
    subset_id: str


class Parameters(NamedTuple):
    """The declared parameters of step 1, the tuned setting of step 0 and the
    bootstrap."""
    published: tuple
    tuned: tuple
    variants: list
    threshold: float
    seed: int
    bootstrap: stats.FingerBootstrap
    list_lengths: list
    baseline_k: int
    e4_stream: object


class Inputs(NamedTuple):
    """What step 1 reads before it measures. `step_records`: {step: (path,
    record)} of step 0 and step 0b."""
    paths: RunPaths
    declaration: dict
    declaration_file: dict
    code: dict
    is_provisional: bool
    step_records: dict
    sources: dict
    levels_record: dict
    e1_declaration: dict
    loaded_subset: dict
    tolerances: dict
    chosen: dict
    parameters: Parameters
    with_ground_truth: list


class GenuineMeasurements(NamedTuple):
    """The genuine rows of every pair with a ground truth; for the main set,
    the place rows, the drift, the A3 differences and the place errors of the
    wrong anchor pairs, by (pair, extractor, oracle)."""
    rows: list
    place: list
    drift: list
    a3: dict
    place_errors_top: dict
    place_errors_wrong: dict

    def add_main_set_pair(self, pair_index, pair_record, pair_output):
        self.place.extend(pair_output["place"])
        self.drift.append(dict(a=pair_record["a"], b=pair_record["b"], **pair_output["drift"]))
        add_a3_differences(self.a3, pair_output["a3"])
        for (extractor, has_oracle), place_errors in pair_output["e_top"].items():
            self.place_errors_top[(pair_index, extractor, has_oracle)] = place_errors
        for (extractor, has_oracle), place_errors in pair_output["e_wrong"].items():
            self.place_errors_wrong[(pair_index, extractor, has_oracle)] = place_errors


class Measurements(NamedTuple):
    genuine: GenuineMeasurements
    impostor_rows: list
    e4_rows: list
    trials: list
    identity: dict
    time_rows: list


class Gates(NamedTuple):
    stops: list
    n_over_bound: int
    a3_gate: dict


class Outputs(NamedTuple):
    result: dict
    times: dict
    measurements: Measurements


class Regions(NamedTuple):
    """The descriptions of a and b; b about its own centre or the oracle
    centre."""
    description_a: dict
    description_b: dict
    has_oracle: bool


class Ordering(NamedTuple):
    """A ranking of the anchor pairs of two regions, and the true anchor
    pairs in them at each tau."""
    regions: Regions
    ranking: dict
    true_anchor_pairs: dict


class VariantArm(NamedTuple):
    """One variant of one pair and extractor, without or with the oracle
    centre of b."""
    pair_minutiae: e2e3.PairMinutiae
    region: str
    angle: str
    description_a: dict
    oracle_centre: object
    has_oracle: bool


class AlignmentPair(NamedTuple):
    """One pair and extractor as the E4 search takes it: the full lists, the
    alignment sets, the map of the one into the other, and the tolerances."""
    images: dict
    name_a: str
    name_b: str
    transform: list
    minutiae_a: object
    minutiae_b: object
    alignment_minutiae_a: object
    alignment_minutiae_b: object
    alignment_map_a: np.ndarray
    alignment_map_b: np.ndarray
    tolerances: tuple

    def make_problem(self):
        """The alignment.Problem of the alignment sets at the tolerances."""
        return alignment.Problem(self.alignment_minutiae_a, self.alignment_minutiae_b,
                                 *self.tolerances)


class ArmKey(NamedTuple):
    """One method, centre and extractor of the genuine rows, and a tercile."""
    method: str
    has_oracle: bool
    extractor: str
    tercile: object = None


class GenuineSample(NamedTuple):
    """The genuine rows, the variants and the bootstrap of the fingers."""
    rows: list
    variants: list
    bootstrap: stats.FingerBootstrap


class MethodRows(NamedTuple):
    """The genuine main-set rows and the impostor rows of one method and
    extractor."""
    method: str
    extractor: str
    genuine: list
    impostor: list


class MethodScores(NamedTuple):
    """Scores that grow with the evidence of a genuine pair, and the finger
    indices of the pairs."""
    genuine: list
    impostor: list
    genuine_fingers: list
    impostor_fingers: list


class SyntheticKey(NamedTuple):
    condition: str
    level: object
    region: str
    angle: str
    extractor: str


class PayoffTables(NamedTuple):
    """The median total time and the success cell of each (filter, list,
    extractor), and the values of K."""
    median_total_ns: dict
    success_cells: dict
    list_lengths: list


# ------------------------------------------------------------ the run
def run(repo_root, derived_root, subset_id=SUBSET):
    """Step 1 on `subset_id`: (outcome, output_dir, record, tracked path)."""
    started = time.time()
    inputs = read_inputs(RunPaths(repo_root, derived_root, subset_id))
    measurements = measure(inputs)
    result = build_result(inputs, measurements, check_gates(inputs, measurements))
    times = dict(build_time_tables(measurements.time_rows, result["e4"]["cells"],
                                   inputs.parameters.list_lengths),
                 cpu=runfiles.read_cpu_model(), note=TIMES_NOTE)
    return write_outputs(inputs, Outputs(result, times, measurements), started)


# ------------------------------------------------------------ the inputs
def read_inputs(paths):
    """Check the subset and the declaration; read the records of step 0 and
    step 0b, the sources, the levels of E1, the subset and the parameters."""
    if paths.subset_id not in (SUBSET, CHECK_SUBSET):
        raise ValueError("step 1 runs on %s; the check runs on %s" % (SUBSET, CHECK_SUBSET))
    declaration, declaration_file = _read_declaration(paths.repo_root)
    code, is_provisional = extraction.read_provenance()
    step_records = _find_step_records(paths, declaration_file, code)
    roots = declarations.Roots(paths.repo_root, paths.derived_root)
    sources = declarations.check_sources(declaration, roots, SOURCES)
    e1_declaration, levels_record = _read_e1_levels(paths, declaration)
    loaded_subset = templates.load_subset(roots, paths.subset_id, declaration)
    tolerances = prefilter.check_gate_tolerances(declaration, loaded_subset["e0"]["record"],
                                                 TOLERANCE_KEY[paths.subset_id])
    chosen = step_records["step0"][1]["result"]["chosen"]
    inputs = Inputs(paths, declaration, declaration_file, code, is_provisional, step_records,
                    sources, levels_record, e1_declaration, loaded_subset, tolerances, chosen,
                    _read_parameters(declaration, chosen, loaded_subset["fingers"]),
                    list_pairs_with_ground_truth(loaded_subset["e0"]["pairs"]))
    _log_pair_counts(inputs)
    return inputs


def _read_declaration(repo_root):
    declaration, declaration_file = declarations.read(repo_root, e2e3.DECLARATION)
    if declaration["step1"]["subset"] != SUBSET:
        raise ValueError("the declaration names step 1 on %s" % declaration["step1"]["subset"])
    return declaration, declaration_file


def _find_step_records(paths, declaration_file, code):
    """{step: (path, record)} of step 0 and step 0b. Outside the check the
    tree must be clean."""
    step_records = {}
    for step, kind in STEPS_BEFORE:
        step_records[step] = find_step_record(paths.repo_root, declaration_file, kind)
        if paths.subset_id != CHECK_SUBSET:
            e2e3.check_tree_is_clean(code, kind)
        check_not_stopped(step_records[step][1], kind)
    return step_records


def find_step_record(repo_root, declaration_file, kind):
    """The tracked record of step 0 ("tuning") or step 0b ("e4-gate") made
    under this declaration: (path, record)."""
    return e2e3.check_one_record(
        e2e3.list_committed_records(repo_root, declaration_file, kind), kind)


def check_not_stopped(record, kind):
    if record["result"]["stops"]:
        raise ValueError("%s stopped: %s" % (kind, record["result"]["stops"]))


def _read_e1_levels(paths, declaration):
    """The declaration of E1, checked against the levels record and given
    its joint rows: (E1 declaration, levels record)."""
    levels_record = declarations.read_source(
        declaration, declarations.Roots(paths.repo_root, paths.derived_root), "levels_record")
    e1_declaration, _ = declarations.read(paths.repo_root, E1_DECLARATION)
    levels_sha256 = corpus.compute_sha256(os.path.join(
        runfiles.locate_output_dir(paths.derived_root, "e1-levels", CHECK_SUBSET), "record.json"))
    trial.check_levels(e1_declaration, levels_record, levels_sha256)
    e1_declaration["levels"] = dict(e1_declaration["levels"], joint_rows=levels_record["pairs"])
    return e1_declaration, levels_record


def _read_parameters(declaration, chosen, fingers):
    descriptor_parameters, statistics = declaration["descriptor"], declaration["statistics"]
    published = (float(descriptor_parameters["square_side_px"]),
                 float(descriptor_parameters["distance_tolerance_px"]),
                 float(descriptor_parameters["angle_tolerance_deg"]))
    tuned = (e2e3.convert_to_kernel_side_px(chosen["square_side_px"]), float(chosen["sigma1_px"]),
             float(chosen["sigma2_deg"]))
    variants = [tuple(variant) for variant in descriptor_parameters["variants"]]
    match_ratio_threshold = float(descriptor_parameters["match_ratio_threshold"])
    seed = int(statistics["seed"])
    return Parameters(published, tuned, variants, match_ratio_threshold, seed,
                      stats.draw_bootstrap(
                          stats.RandomStream(seed, statistics["streams"]["bootstrap"]), fingers),
                      prefilter.parse_k_values(declaration["e4"]),
                      int(declaration["baseline"]["k"]), statistics["streams"]["e4_random"])


def list_pairs_with_ground_truth(pair_records):
    return [pair_index for pair_index, pair_record in enumerate(pair_records)
            if pair_record.get("provenance")]


def _log_pair_counts(inputs):
    loaded_subset = inputs.loaded_subset
    logger.info("%d pairs, %d with a ground truth, %d in the main set, %d impostor pairs",
                len(loaded_subset["e0"]["pairs"]), len(inputs.with_ground_truth),
                len(loaded_subset["main"]), len(loaded_subset["impostors"]))


# ------------------------------------------------------------ the measurements
def measure(inputs):
    """The genuine, impostor and E4 pairs through the pool, the synthetic
    copies, then the timing pass alone."""
    _JOB.clear()
    _JOB.update(_make_job_values(inputs))
    try:
        genuine = _measure_genuine_pairs(inputs)
        logger.info("impostor pairs")
        impostor_rows = e2e3.collect_task_rows(list(range(len(inputs.loaded_subset["impostors"]))),
                                               _measure_impostor_pair, SERIAL_VARIABLE)
        logger.info("E4")
        e4_rows = e2e3.collect_task_rows(inputs.loaded_subset["main"], _measure_e4_pair,
                                         SERIAL_VARIABLE)
    finally:
        _JOB.clear()
    trials, identity = run_synthetic_copies(inputs)
    return Measurements(genuine, impostor_rows, e4_rows, trials, identity,
                        _run_timing_pass_alone(inputs))


def _make_job_values(inputs):
    """The values that the tasks read from `_JOB`."""
    e0, parameters = inputs.loaded_subset["e0"], inputs.parameters
    return dict(records=e0["pairs"], lists=e0["true_pairs"], images=inputs.loaded_subset["images"],
                variants=parameters.variants, published=parameters.published,
                tuned=parameters.tuned, threshold=parameters.threshold,
                baseline_k=parameters.baseline_k, impostors=inputs.loaded_subset["impostors"],
                tol=inputs.tolerances, k_list=parameters.list_lengths, seed=parameters.seed,
                e4_stream=parameters.e4_stream)


def _measure_genuine_pairs(inputs):
    logger.info("genuine pairs")
    genuine = GenuineMeasurements([], [], [], {}, {}, {})
    pair_records = inputs.loaded_subset["e0"]["pairs"]
    for pair_index, pair_output in zip(inputs.with_ground_truth, pool.run(
        inputs.with_ground_truth, _measure_genuine_pair, SERIAL_VARIABLE)):
        genuine.rows.extend(pair_output["rows"])
        if pair_records[pair_index].get("main_set"):
            genuine.add_main_set_pair(pair_index, pair_records[pair_index], pair_output)
    return genuine


def add_a3_differences(a3, pair_a3):
    """Add the A3 differences of one pair to those of each (extractor,
    region)."""
    for extractor_region, a3_values in pair_a3.items():
        a3.setdefault(extractor_region, []).extend(a3_values)


def _run_timing_pass_alone(inputs):
    logger.info("timing pass")
    job_values = _make_job_values(inputs)
    _JOB.update({key: job_values[key] for key in TIMING_JOB_KEYS})
    try:
        return run_timing_pass(inputs.loaded_subset["main"], _time_pair)
    finally:
        _JOB.clear()


def run_timing_pass(main_set, time_pair):
    """Alone, in this process, after all other work: one warm-up pair, then
    every main-set pair. `time_pair(pair_index, time_rows)` adds the times of
    one pair."""
    time_pair(main_set[0], [])
    time_rows = []
    for position, pair_index in enumerate(main_set):
        time_pair(pair_index, time_rows)
        if (position + 1) % PROGRESS_INTERVAL_PAIRS == 0:
            logger.info("timing: %d of %d pairs", position + 1, len(main_set))
    return time_rows


# ------------------------------------------------------------ genuine pairs
def _measure_genuine_pair(pair_index):
    """The rows of one pair, both extractors, and what mechanism 1, the A3
    gate and the drift need: the place rows and errors, the A3 differences
    and the drift."""
    head = make_genuine_head(pair_index, _JOB["records"][pair_index])
    output = {"rows": [], "place": [], "a3": {}, "drift": {}, "e_top": {}, "e_wrong": {}}
    for extractor in templates.EXTRACTORS:
        pair_minutiae = e2e3.read_pair_minutiae(_JOB, head, extractor)
        oracle_centre = None
        for variant in _JOB["variants"]:
            oracle_centre = _measure_variant(pair_minutiae, variant, output)
        output["rows"].extend(_measure_baseline_and_place(pair_minutiae, oracle_centre))
        output["rows"].extend(_measure_tuned_arm(pair_minutiae))
    return output


def make_genuine_head(pair_index, pair_record):
    return dict(corpus.make_pair_head(pair_index, pair_record),
                main_set=bool(pair_record.get("main_set")),
                provenance=pair_record["provenance"], tercile=pair_record.get("tercile"))


def _measure_variant(pair_minutiae, variant, output):
    """The rows of one variant at the published setting, without and with the
    oracle centre: its oracle centre."""
    region, angle = variant
    description_a = descriptor.describe(pair_minutiae.minutiae_a, region, angle,
                                        _JOB["published"][0])
    oracle_centre = rigid.apply_transform(_JOB["records"][pair_minutiae.head["pair"]]["transform"],
                                          description_a["centre"][None])[0]
    for has_oracle in (False, True):
        _measure_variant_arm(VariantArm(pair_minutiae, region, angle, description_a, oracle_centre,
                                        has_oracle), output)
    return oracle_centre


def _measure_variant_arm(arm, output):
    """The rows of one variant at one centre; the A3 differences, the place
    errors of Q+A1 and the drift."""
    ordering = compare_variant(arm, _JOB["published"])
    match_ratio = ordering.ranking["match_ratio"]
    output["rows"].extend(build_tau_rows(
        make_arm_fields(arm.pair_minutiae, format_method(arm.region, arm.angle)), ordering,
        {"max_R": find_max_match_ratio(match_ratio),
         "n_R_threshold": int((match_ratio >= _JOB["threshold"]).sum()), "min_score": None}))
    if is_a3_arm(arm):
        output["a3"][(arm.pair_minutiae.extractor, arm.region)] = compute_a3_differences(ordering)
    if (arm.region, arm.angle) == filters.MODEL:
        _add_place_errors(arm, ordering, output)
    if not arm.has_oracle and (arm.region, arm.angle) == tuple(_JOB["variants"][0]):
        output["drift"][arm.pair_minutiae.extractor] = measure_drift(arm, ordering)


def compare_variant(arm, setting):
    """`descriptor.compare` of one variant at one centre of b, with the
    region of b and the true anchor pairs. `setting`: (side, sigma1,
    sigma2)."""
    square_side_px, sigma1_px, sigma2_deg = setting
    centre_b = arm.oracle_centre if arm.has_oracle else None
    comparison = descriptor.compare(arm.pair_minutiae.minutiae_a, arm.pair_minutiae.minutiae_b,
                                    arm.region, arm.angle, square_side_px, sigma1_px, sigma2_deg,
                                    centre_b=centre_b)
    description_b = descriptor.describe(arm.pair_minutiae.minutiae_b, arm.region, arm.angle,
                                        square_side_px, centre=centre_b)
    return make_ordering(arm.pair_minutiae.true_pair_lists,
                         Regions(arm.description_a, description_b, arm.has_oracle), comparison)


def make_ordering(true_pair_lists, regions, ranking):
    """A ranking with the true anchor pairs at each tau: none when the
    ranking defines no anchor pair."""
    if not ranking["anchor_pairs_defined"]:
        return Ordering(regions, ranking, {tau: [] for tau in TAUS})
    return Ordering(regions, ranking, {tau: truth.find_true_anchor_pairs(
        true_pair_lists[tau], regions.description_a["region_minutiae"],
        regions.description_b["region_minutiae"]) for tau in TAUS})


def make_arm_fields(pair_minutiae, method):
    return dict(pair_minutiae.head, extractor=pair_minutiae.extractor, method=method)


def build_tau_rows(fields, ordering, scores):
    """One genuine row at each tau: `fields`, the centre, the sizes of the
    regions, G, the rank and `scores` (max_R, n_R_threshold, min_score)."""
    regions = ordering.regions
    return [dict(fields, oracle=regions.has_oracle, tau=tau,
                 n_a=len(regions.description_a["region_minutiae"]),
                 n_b=len(regions.description_b["region_minutiae"]),
                 G=len(ordering.true_anchor_pairs[tau]),
                 rank=truth.find_rank_in_order(ordering.ranking, ordering.true_anchor_pairs[tau]),
                 **scores) for tau in TAUS]


def find_max_match_ratio(match_ratio):
    return float(match_ratio.max()) if len(match_ratio) else None


def find_min_score(baseline_order):
    return float(baseline_order["score"][0]) if len(baseline_order["score"]) else None


def is_a3_arm(arm):
    """Whether the arm gives the A3 differences of E1: from the minutia
    direction, without the oracle centre."""
    return not arm.has_oracle and arm.angle == "from_minutia_direction"


def compute_a3_differences(ordering):
    regions = ordering.regions
    return truth.compute_a3_differences(regions.description_a, regions.description_b,
                                        ordering.true_anchor_pairs["delta"])


def measure_drift(arm, ordering):
    """The distance from the oracle centre to the centre of b."""
    return float(np.hypot(*(arm.oracle_centre - ordering.regions.description_b["centre"])))


def _add_place_errors(arm, ordering, output):
    """Mechanism 1: the place error e of each wrong anchor pair, in the order
    of the comparison, its top and its rank correlation with match_ratio."""
    comparison = ordering.ranking
    true_set = set(ordering.true_anchor_pairs["delta"])
    is_wrong = np.array([(int(i), int(j)) not in true_set
                         for i, j in zip(comparison["anchor_a"], comparison["anchor_b"])], bool)
    place_errors = truth.compute_place_error(
        (arm.pair_minutiae.minutiae_a, arm.pair_minutiae.minutiae_b),
        (comparison["anchor_a"][is_wrong], comparison["anchor_b"][is_wrong]),
        (comparison["centre_a"], comparison["centre_b"]))
    output["e_top"][(arm.pair_minutiae.extractor, arm.has_oracle)] = place_errors[:TOP]
    output["e_wrong"][(arm.pair_minutiae.extractor, arm.has_oracle)] = place_errors
    output["place"].append(dict(
        {field: arm.pair_minutiae.head[field] for field in ("pair", "a", "b", "finger")},
        extractor=arm.pair_minutiae.extractor, oracle=arm.has_oracle, wrong=int(is_wrong.sum()),
        e_top_median=stats.compute_median_or_none(place_errors[:TOP]),
        e_wrong_median=stats.compute_median_or_none(place_errors),
        rho=stats.compute_spearman(comparison["match_ratio"][is_wrong], -place_errors)))


def _measure_baseline_and_place(pair_minutiae, oracle_centre):
    """The baseline and place alone: region and centre of Q+A1."""
    rows = []
    for regions in describe_model_regions(pair_minutiae, _JOB["published"][0], oracle_centre):
        rows.extend(measure_baseline_arm(pair_minutiae, regions, _JOB["baseline_k"]))
        rows.extend(_measure_place_arm(pair_minutiae, regions))
    return rows


def describe_model_regions(pair_minutiae, square_side_px, oracle_centre):
    """Yield the regions of Q+A1 at one side: b about its own centre, then
    about the oracle centre."""
    description_a = descriptor.describe(pair_minutiae.minutiae_a, *filters.MODEL, square_side_px)
    for has_oracle in (False, True):
        description_b = descriptor.describe(
            pair_minutiae.minutiae_b, *filters.MODEL, square_side_px,
            centre=oracle_centre if has_oracle else None)
        yield Regions(description_a, description_b, has_oracle)


def measure_baseline_arm(pair_minutiae, regions, baseline_k):
    """The rows of the baseline at each tau."""
    baseline_order = baseline.order_anchor_pairs(regions.description_a, regions.description_b,
                                                 baseline_k)
    return build_tau_rows(make_arm_fields(pair_minutiae, "baseline"),
                          make_ordering(pair_minutiae.true_pair_lists, regions, baseline_order),
                          {"max_R": None, "n_R_threshold": None,
                           "min_score": find_min_score(baseline_order)})


def _measure_place_arm(pair_minutiae, regions):
    """The rows of place alone at each tau: every anchor pair of the regions
    in the order of e."""
    anchors = pair_every_region_minutia(regions.description_a, regions.description_b)
    if anchors is None:
        place_ranking = {"anchor_a": [], "anchor_b": [], "anchor_pairs_defined": False}
    else:
        place_ranking = _order_by_place_error(pair_minutiae, regions, anchors)
    return build_tau_rows(make_arm_fields(pair_minutiae, "place"),
                          make_ordering(pair_minutiae.true_pair_lists, regions, place_ranking),
                          {"max_R": None, "n_R_threshold": None, "min_score": None})


def pair_every_region_minutia(description_a, description_b):
    """Every anchor pair of the two regions, (anchor_a, anchor_b); None when a
    region has fewer than two minutiae."""
    region_minutiae_a = np.asarray(description_a["region_minutiae"], np.int64)
    region_minutiae_b = np.asarray(description_b["region_minutiae"], np.int64)
    if len(region_minutiae_a) < 2 or len(region_minutiae_b) < 2:
        return None
    return (np.repeat(region_minutiae_a, len(region_minutiae_b)),
            np.tile(region_minutiae_b, len(region_minutiae_a)))


def _order_by_place_error(pair_minutiae, regions, anchors):
    place_anchor_a, place_anchor_b = anchors
    place_errors = truth.compute_place_error(
        (pair_minutiae.minutiae_a, pair_minutiae.minutiae_b), (place_anchor_a, place_anchor_b),
        (regions.description_a["centre"], regions.description_b["centre"]))
    permutation = truth.order_by_place_error(place_anchor_a, place_anchor_b, place_errors)
    return {"anchor_a": place_anchor_a[permutation], "anchor_b": place_anchor_b[permutation],
            "anchor_pairs_defined": True}


def _measure_tuned_arm(pair_minutiae):
    """The rows of tuned Q+A1, without the oracle centre."""
    tuned_side_px = _JOB["tuned"][0]
    tuned_description_a = descriptor.describe(pair_minutiae.minutiae_a, *filters.MODEL,
                                              tuned_side_px)
    tuned_description_b = descriptor.describe(pair_minutiae.minutiae_b, *filters.MODEL,
                                              tuned_side_px)
    comparison = descriptor.compare(pair_minutiae.minutiae_a,
                                    pair_minutiae.minutiae_b, *filters.MODEL, *_JOB["tuned"])
    ordering = make_ordering(pair_minutiae.true_pair_lists,
                             Regions(tuned_description_a, tuned_description_b, False), comparison)
    return build_tau_rows(make_arm_fields(pair_minutiae, "tuned"), ordering,
                          {"max_R": find_max_match_ratio(comparison["match_ratio"]),
                           "n_R_threshold": None, "min_score": None})


# ------------------------------------------------------------ impostors
def _measure_impostor_pair(impostor_index):
    name_a, name_b = _JOB["impostors"][impostor_index]
    head = make_impostor_head(name_a, name_b)
    rows = []
    for extractor in templates.EXTRACTORS:
        rows.extend(_measure_impostor_extractor(dict(head, extractor=extractor)))
    return rows


def make_impostor_head(name_a, name_b):
    return {"a": name_a, "b": name_b, "finger_a": corpus.parse_finger(name_a),
            "finger_b": corpus.parse_finger(name_b)}


def read_minutiae(images, fields):
    """The full lists of a and b for the extractor of `fields`."""
    return (images[fields["a"]][fields["extractor"]]["all"],
            images[fields["b"]][fields["extractor"]]["all"])


def _measure_impostor_extractor(fields):
    minutiae_a, minutiae_b = read_minutiae(_JOB["images"], fields)
    square_side_px, sigma1_px, sigma2_deg = _JOB["published"]
    rows = []
    for region, angle in _JOB["variants"]:
        comparison = descriptor.compare(minutiae_a, minutiae_b, region, angle, square_side_px,
                                        sigma1_px, sigma2_deg)
        match_ratio = comparison["match_ratio"]
        rows.append(dict(fields, method=format_method(region, angle),
                         anchor_pairs_defined=comparison["anchor_pairs_defined"],
                         max_R=find_max_match_ratio(match_ratio),
                         n_R_threshold=int((match_ratio >= _JOB["threshold"]).sum()),
                         min_score=None))
    rows.append(measure_baseline_impostor(fields, _JOB["images"],
                                          (square_side_px, _JOB["baseline_k"])))
    return rows


def measure_baseline_impostor(fields, images, baseline_setting):
    """The baseline row of an impostor pair. `baseline_setting`: (side, k)."""
    square_side_px, baseline_k = baseline_setting
    minutiae_a, minutiae_b = read_minutiae(images, fields)
    baseline_order = baseline.order_anchor_pairs(
        descriptor.describe(minutiae_a, *filters.MODEL, square_side_px),
        descriptor.describe(minutiae_b, *filters.MODEL, square_side_px), baseline_k)
    return dict(fields, method="baseline",
                anchor_pairs_defined=baseline_order["anchor_pairs_defined"], max_R=None,
                n_R_threshold=None, min_score=find_min_score(baseline_order))


# ------------------------------------------------------------ synthetic
def run_synthetic_copies(inputs):
    """The copies of SYNTHETIC through `trial.run_trials`: (trial rows, the
    counts of the identity gate)."""
    logger.info("synthetic copies")
    loaded_subset, parameters = inputs.loaded_subset, inputs.parameters
    descriptions_a, centres = trial.describe_impressions(
        loaded_subset["images"], parameters.variants, parameters.published[0])
    copies = draw_copies(
        perturb.Impressions(loaded_subset["images"], loaded_subset["names"], centres),
        inputs.e1_declaration)
    tasks = [(name, extractor) for name in loaded_subset["names"]
             for extractor in templates.EXTRACTORS]
    trial.JOB.clear()
    trial.JOB.update(images=loaded_subset["images"], copies=copies, params=parameters.published,
                     variants=parameters.variants, threshold=parameters.threshold,
                     describe_a=descriptions_a)
    try:
        trials, identity = _collect_trials(tasks)
    finally:
        trial.JOB.clear()
    logger.info("%d synthetic trials", len(trials))
    return trials, identity


def draw_copies(impressions, e1_declaration):
    """The copies of SYNTHETIC of each impression and extractor, drawn as
    `e1.draw_copies` draws them."""
    return perturb.draw_copies(perturb.plan_copies(
        e1_declaration, [condition for condition in perturb.list_conditions(e1_declaration)
                         if condition[0] in SYNTHETIC]), impressions)


def _collect_trials(tasks):
    trials = []
    identity = make_identity_counts()
    for trial_rows, gate in pool.run(tasks, _run_synthetic_trials, SERIAL_VARIABLE):
        trials.extend(trial_rows)
        for count_name, count in gate.items():
            identity[count_name] += count
    return trials, identity


def make_identity_counts():
    return {"trials": 0, "true_pairs": 0, "not_exact_and_not_exempt": 0, "rank_not_1": 0,
            "exempt_trials": 0}


def _run_synthetic_trials(task):
    """`trial.run_trials`, with the identity gate counted here and the rows cut to
    the fields that step 1 uses."""
    rows, true_anchors = trial.run_trials(task)
    gate = make_identity_counts()
    for row, row_true_anchors in zip(rows, true_anchors):
        if row["condition"] == "identity":
            _count_identity_trial(gate, row, row_true_anchors)
    return [{field: row[field] for field in SYNTHETIC_FIELDS} for row in rows], gate


def _count_identity_trial(gate, row, row_true_anchors):
    gate["trials"] += 1
    gate["true_pairs"] += row["G"]
    gate["rank_not_1"] += int(row["G"] >= 1 and row["rank"] != 1)
    gate["not_exact_and_not_exempt"] += sum(
        1 for true_anchor in row_true_anchors if not true_anchor["exempt"]
        and not (true_anchor["match_ratio"] == 1.0 and true_anchor["score_sum"] == 0.0))
    gate["exempt_trials"] += int(any(true_anchor["exempt"] for true_anchor in row_true_anchors))


# ------------------------------------------------------------ E4
def _measure_e4_pair(pair_index):
    """The success rows of one pair: the exhaustive search, then each filter
    and candidate list."""
    head = corpus.make_pair_head(pair_index, _JOB["records"][pair_index])
    e4_lists = prefilter.E4Lists(_JOB["k_list"], _JOB["threshold"])
    rows = []
    for extractor_index, extractor in enumerate(templates.EXTRACTORS):
        alignment_pair = read_alignment_pair(_JOB, pair_index, extractor)
        fields = dict(head, extractor=extractor)
        rows.append(dict(fields, **search_exhaustively(alignment_pair)))
        context = _build_e4_context(pair_index, extractor_index)
        for filter_name in filters.FILTERS:
            ranking = filters.rank_anchor_pairs(
                filter_name, (alignment_pair.minutiae_a, alignment_pair.minutiae_b), context)
            rows.extend(dict(fields, filter=filter_name, **search)
                        for search in search_ranking(alignment_pair, ranking, e4_lists))
    return rows


def _build_e4_context(pair_index, extractor_index):
    pair_record = _JOB["records"][pair_index]
    return {"published": _JOB["published"], "tuned": _JOB["tuned"],
            "transform": pair_record["transform"], "baseline_k": _JOB["baseline_k"],
            "random_key": make_random_key(_JOB, pair_index, extractor_index)}


def make_random_key(job, pair_index, extractor_index):
    """The key of the random filter of E4: seed, stream, pair, extractor."""
    return [int(job["seed"]), int(job["e4_stream"]), int(pair_index), int(extractor_index)]


def read_alignment_pair(job, pair_index, extractor):
    """One pair and extractor from `job["records"]`, `job["images"]` and
    `job["tol"]`."""
    pair_record = job["records"][pair_index]
    name_a, name_b = pair_record["a"], pair_record["b"]
    images = job["images"]
    return AlignmentPair(images, name_a, name_b, pair_record["transform"],
                         images[name_a][extractor]["all"], images[name_b][extractor]["all"],
                         images[name_a][extractor]["align"], images[name_b][extractor]["align"],
                         prefilter.map_alignment_indices(images, name_a, extractor),
                         prefilter.map_alignment_indices(images, name_b, extractor),
                         job["tol"][extractor])


def search_exhaustively(alignment_pair):
    """The fields of the row of the exhaustive search."""
    exhaustive_output = alignment.search(alignment_pair.make_problem())
    return dict(filter="exhaustive", list="all", candidates=exhaustive_output["hypotheses"],
                skipped=0, **_describe_search(alignment_pair, exhaustive_output))


def search_ranking(alignment_pair, ranking, e4_lists):
    """The fields of the row of each candidate list of one ranking."""
    rows = []
    for label, candidate_i, candidate_j, skipped in prefilter.build_candidate_lists(
        ranking, e4_lists, (alignment_pair.alignment_map_a, alignment_pair.alignment_map_b)):
        restricted_output = prefilter.search(alignment_pair.make_problem(),
                                             (candidate_i, candidate_j))
        rows.append(dict(list=label, candidates=len(candidate_i) + skipped, skipped=skipped,
                         **_describe_search(alignment_pair, restricted_output)))
    return rows


def _describe_search(alignment_pair, output):
    """The hypotheses and the match count of a search, and whether its
    transform succeeds."""
    has_succeeded, apart_px = transforms.check_success(
        transforms.ImagePair(alignment_pair.images, alignment_pair.name_a, alignment_pair.name_b),
        (output["T"], alignment_pair.transform), alignment_pair.tolerances[0])
    return {"hypotheses": output["hypotheses"], "n": output["n"], "success": has_succeeded,
            "apart_px": apart_px}


def _time_pair(pair_index, time_rows):
    """The times of one main-set pair, both extractors."""
    e4_lists = prefilter.E4Lists(_JOB["k_list"], _JOB["threshold"])
    for extractor_index, extractor in enumerate(templates.EXTRACTORS):
        alignment_pair = read_alignment_pair(_JOB, pair_index, extractor)
        fields = {"pair": pair_index, "a": alignment_pair.name_a, "b": alignment_pair.name_b,
                  "extractor": extractor}
        time_rows.append(dict(fields, **time_exhaustive_search(alignment_pair)))
        context = _build_e4_context(pair_index, extractor_index)
        for filter_name in filters.FILTERS:
            timed_ranking = rank_timed(functools.partial(
                filters.rank_anchor_pairs, filter_name,
                (alignment_pair.minutiae_a, alignment_pair.minutiae_b), context))
            time_rows.extend(dict(fields, filter=filter_name, **times)
                             for times in time_ranking(alignment_pair, timed_ranking, e4_lists))


def time_exhaustive_search(alignment_pair):
    start_ns = time.perf_counter_ns()
    alignment.search(alignment_pair.make_problem())
    exhaustive_ns = time.perf_counter_ns() - start_ns
    return {"filter": "exhaustive", "list": "all", "filter_ns": 0, "verify_ns": exhaustive_ns,
            "total_ns": exhaustive_ns}


def rank_timed(rank):
    """`rank()` and the time it takes: (ranking, filter_ns)."""
    start_ns = time.perf_counter_ns()
    ranking = rank()
    return ranking, time.perf_counter_ns() - start_ns


def time_ranking(alignment_pair, timed_ranking, e4_lists):
    """The times of each candidate list of one ranking."""
    ranking, filter_ns = timed_ranking
    rows = []
    for label, list_length, match_ratio_threshold in list_selections(ranking, e4_lists):
        verify_ns = _time_candidate_list(alignment_pair, ranking,
                                         (list_length, match_ratio_threshold))
        rows.append({"list": label, "filter_ns": filter_ns, "verify_ns": verify_ns,
                     "total_ns": filter_ns + verify_ns})
    return rows


def list_selections(ranking, e4_lists):
    """(label, K, threshold) of each candidate list: each K and, when the
    filter has match_ratio, the threshold list."""
    selections = [(prefilter.make_k_label(list_length), list_length, None)
                  for list_length in e4_lists.list_lengths]
    if ranking["match_ratio"] is not None:
        selections.append(("threshold", None, e4_lists.match_ratio_threshold))
    return selections


def _time_candidate_list(alignment_pair, ranking, selection):
    """verify_ns: the selection of the candidates and the restricted search."""
    list_length, match_ratio_threshold = selection
    start_ns = time.perf_counter_ns()
    anchor_a, anchor_b = ranking["anchor_a"], ranking["anchor_b"]
    if match_ratio_threshold is not None:
        is_above_threshold = np.asarray(ranking["match_ratio"]) >= match_ratio_threshold
        anchor_a, anchor_b = (np.asarray(anchor_a)[is_above_threshold],
                              np.asarray(anchor_b)[is_above_threshold])
    candidate_i, candidate_j, _ = prefilter.select_candidates(
        (anchor_a, anchor_b), list_length,
        (alignment_pair.alignment_map_a, alignment_pair.alignment_map_b))
    prefilter.search(alignment_pair.make_problem(), (candidate_i, candidate_j))
    return time.perf_counter_ns() - start_ns


# ------------------------------------------------------------ gates
def check_gates(inputs, measurements):
    """The identity gate, the bound of the true anchor pairs and the A3 gate
    of E1: each that fails is a stop."""
    logger.info("gates")
    stops = []
    identity = measurements.identity
    identity["holds"] = identity["not_exact_and_not_exempt"] == 0 and identity["rank_not_1"] == 0
    if not identity["holds"]:
        stops.append("the identity gate fails")
    n_over_bound = sum(trial_row["over_bound"] for trial_row in measurements.trials)
    if n_over_bound:
        stops.append("%d true anchor pairs have more correct matches than their bound"
                     % n_over_bound)
    a3_gate = check_a3_gate(measurements.genuine.a3, inputs.tolerances)
    if not all(gate_cell["holds"] for gate_cell in a3_gate.values()):
        stops.append("the A3 gate of E1 fails")
    return Gates(stops, n_over_bound, a3_gate)


def check_a3_gate(a3, tolerances):
    """The A3 gate of E1: the median difference of each extractor and region
    lies below the direction tolerance."""
    gate = {}
    for (extractor, region), a3_values in sorted(a3.items()):
        median_deg = float(np.median(a3_values)) if a3_values else None
        gate["%s, %s" % (extractor, region)] = {
            "median_deg": median_deg, "values": len(a3_values),
            "tolerance_deg": tolerances[extractor][1],
            "holds": median_deg is not None and median_deg < tolerances[extractor][1]}
    return gate


# ------------------------------------------------------------ the result
def build_result(inputs, measurements, gates):
    """The counts, the gates, the tables and the predictions of step 1."""
    logger.info("statistics")
    parameters, genuine = inputs.parameters, measurements.genuine
    sample = GenuineSample(genuine.rows, parameters.variants, parameters.bootstrap)
    result = dict(_count_pairs(inputs, measurements, gates),
                  **build_arm_tables(sample, measurements.impostor_rows, ["baseline", "place"]))
    result["versus"].update(
        model_minus_place=compare_methods(sample, (MODEL_METHOD, False), ("place", False)),
        tuned_minus_published=compare_methods(sample, ("tuned", False), (MODEL_METHOD, False)))
    result["mcnemar_p2"] = _compute_mcnemar_p2(genuine.rows)
    result["mechanism_1"] = build_mechanism_tables(genuine, parameters.bootstrap)
    result["synthetic"] = build_synthetic_tables(measurements.trials, parameters.variants,
                                                 parameters.bootstrap)
    result["e4"] = _build_e4_result(measurements.e4_rows, parameters.bootstrap)
    result["predictions"] = check_predictions(result, parameters.variants)
    result["stops"] = gates.stops
    return result


def _count_pairs(inputs, measurements, gates):
    loaded_subset = inputs.loaded_subset
    n_pairs, n_with_ground_truth, n_main_set = (len(loaded_subset["e0"]["pairs"]),
                                                len(inputs.with_ground_truth),
                                                len(loaded_subset["main"]))
    return {"pairs": n_pairs, "pairs_with_ground_truth": n_with_ground_truth,
            "main_set": n_main_set,
            "outside_main_set_with_ground_truth": n_with_ground_truth - n_main_set,
            "without_ground_truth": n_pairs - n_with_ground_truth,
            "impostor_pairs": len(loaded_subset["impostors"]),
            "synthetic_trials": len(measurements.trials), "tuned_setting": inputs.chosen,
            "identity_gate": measurements.identity, "over_bound": gates.n_over_bound,
            "a3_gate": gates.a3_gate,
            "centroid_drift_px": summarise_drift(measurements.genuine.drift)}


def summarise_drift(drift):
    return {extractor: stats.summarise([pair_drift[extractor] for pair_drift in drift])
            for extractor in templates.EXTRACTORS}


def build_arm_tables(sample, impostor_rows, other_methods):
    """The tables of the arms that step 1 of both declarations shares; the
    oracle gains of the variants and of `other_methods`."""
    return {"genuine": build_genuine_tables(sample), "oracle_gain": compute_oracle_gains(
        sample, [format_method(*variant) for variant in sample.variants] + other_methods),
            "versus": {"model_minus_baseline": compare_methods(
                sample, (MODEL_METHOD, False), ("baseline", False)),
                       "model_minus_baseline_with_oracle": compare_methods(
                           sample, (MODEL_METHOD, True), ("baseline", True))},
            "holm": {"hit20": compute_holm_family(sample, e2e3.HIT_RANK_CUTOFF),
                     "hit1": compute_holm_family(sample, 1)},
            "impostors": build_impostor_tables(sample, impostor_rows)}


def _compute_mcnemar_p2(rows):
    return {extractor: stats.compute_mcnemar(
        stats.compute_hits(_select_main_set_rows(rows, ArmKey(MODEL_METHOD, False, extractor)),
                           e2e3.HIT_RANK_CUTOFF),
        stats.compute_hits(_select_main_set_rows(rows, ArmKey("baseline", False, extractor)),
                           e2e3.HIT_RANK_CUTOFF)) for extractor in templates.EXTRACTORS}


def _build_e4_result(e4_rows, bootstrap):
    e4_cells, e4_rows_by_cell = build_e4_tables(e4_rows, bootstrap)
    return {"cells": e4_cells, "versus": {
        name: compare_e4_filters(e4_rows_by_cell, comparison, bootstrap)
        for name, comparison in E4_COMPARISONS}}


# ------------------------------------------------------------ tables
def _sort_by_pair(rows):
    return sorted(rows, key=lambda row: (row["pair"], row["extractor"]))


def build_genuine_tables(sample):
    """hit@K of each method, centre and extractor: the main set by stratum,
    and the pairs with a ground truth outside it."""
    keys = sorted({(row["method"], row["oracle"], row["extractor"]) for row in sample.rows})
    return [_build_genuine_cell(sample, key) for key in keys]


def _build_genuine_cell(sample, key):
    method, has_oracle, extractor = key
    cell_rows = [row for row in sample.rows
                 if (row["method"], row["oracle"], row["extractor"]) == key]
    cell = {"method": method, "oracle": has_oracle, "extractor": extractor}
    for name, stratum in STRATA.items():
        cell[name] = stats.build_hit_cell(
            _sort_by_pair([row for row in cell_rows if _is_in_stratum(row, stratum)]),
            sample.bootstrap, RANK_CUTOFFS)
    return cell


def _is_in_stratum(row, stratum):
    is_main_set, tau, condition = stratum
    return (bool(row["main_set"]) == is_main_set and row["tau"] == tau
            and (condition is None or row[condition[0]] == condition[1]))


def _select_main_set_rows(rows, key):
    """The main-set rows at tau = delta of one arm, sorted by pair."""
    return _sort_by_pair([row for row in rows if _is_main_set_row_of(row, key)])


def _is_main_set_row_of(row, key):
    return (row["method"] == key.method and row["oracle"] == key.has_oracle
            and row["extractor"] == key.extractor and row["main_set"] and row["tau"] == "delta"
            and (key.tercile is None or row["tercile"] == key.tercile))


def compute_oracle_gains(sample, methods):
    """The oracle gain of each method in hit@K, the main set and its
    terciles."""
    return [_compute_oracle_gain(sample, method, extractor)
            for method in methods for extractor in templates.EXTRACTORS]


def _compute_oracle_gain(sample, method, extractor):
    cell = {"method": method, "extractor": extractor}
    for name, tercile in GAIN_STRATA:
        cell[name] = _compare_hits(
            _select_main_set_rows(sample.rows, ArmKey(method, True, extractor, tercile)),
            _select_main_set_rows(sample.rows, ArmKey(method, False, extractor, tercile)),
            sample.bootstrap)
    return cell


def _compare_hits(first_rows, second_rows, bootstrap):
    """The first rows minus the second in hit@K, paired by pair."""
    return {
        str(rank_cutoff): stats.compute_paired_difference(
            (first_rows, second_rows), stats.make_hit_scorer(rank_cutoff), bootstrap)
        for rank_cutoff in RANK_CUTOFFS}


def compare_methods(sample, first_arm, second_arm):
    """One arm, (method, has_oracle), minus another in hit@K on the main set,
    for each extractor."""
    return {extractor: _compare_hits(
        _select_main_set_rows(sample.rows, ArmKey(*first_arm, extractor)),
        _select_main_set_rows(sample.rows, ArmKey(*second_arm, extractor)), sample.bootstrap)
            for extractor in templates.EXTRACTORS}


def compute_holm_family(sample, rank_cutoff):
    """Each of the 5 variants that are not Q+A1 minus Q+A1, both extractors,
    hit@K without the oracle, with Holm over the 10."""
    cells = []
    for region, angle in sample.variants:
        method = format_method(region, angle)
        if method != MODEL_METHOD:
            cells.extend(_compare_with_model(sample, method, rank_cutoff))
    rejected = stats.apply_holm([cell["p"] for cell in cells])
    for cell, is_rejected in zip(cells, rejected):
        cell["rejected"] = is_rejected
    return cells


def _compare_with_model(sample, method, rank_cutoff):
    return [dict(stats.compute_paired_difference(
        (_select_main_set_rows(sample.rows, ArmKey(method, False, extractor)),
         _select_main_set_rows(sample.rows, ArmKey(MODEL_METHOD, False, extractor))),
        stats.make_hit_scorer(rank_cutoff), sample.bootstrap),
                 method=method, extractor=extractor) for extractor in templates.EXTRACTORS]


def build_impostor_tables(sample, impostor_rows):
    """max match_ratio and the count at the threshold, genuine main-set pairs
    against impostor pairs, the separation of each method, and P7."""
    finger_index_of = {finger: finger_index
                       for finger_index, finger in enumerate(sample.bootstrap.fingers)}
    out = {"methods": [], "p7": {}}
    scores = {}
    for extractor in templates.EXTRACTORS:
        for method in [format_method(*variant) for variant in sample.variants] + ["baseline"]:
            method_rows = _select_method_rows(sample.rows, impostor_rows, (method, extractor))
            scores[(method, extractor)] = _score_method(method_rows, finger_index_of)
            out["methods"].append(_build_separation_cell(method_rows,
                                                         scores[(method, extractor)]))
        out["p7"][extractor] = _compute_p7(scores, extractor, sample.bootstrap)
    return out


def _select_method_rows(genuine_rows, impostor_rows, key):
    method, extractor = key
    return MethodRows(
        method, extractor, _select_main_set_rows(genuine_rows, ArmKey(method, False, extractor)),
        sorted([row for row in impostor_rows
                if row["method"] == method and row["extractor"] == extractor],
               key=lambda row: (row["a"], row["b"])))


def _score_method(method_rows, finger_index_of):
    """The baseline scores by -min_score, a missing one as -inf; a variant by
    max_R, a missing one as 0."""
    score = _score_baseline_row if method_rows.method == "baseline" else _score_variant_row
    return MethodScores([score(row) for row in method_rows.genuine],
                        [score(row) for row in method_rows.impostor],
                        [finger_index_of[row["finger"]] for row in method_rows.genuine],
                        [(finger_index_of[row["finger_a"]], finger_index_of[row["finger_b"]])
                         for row in method_rows.impostor])


def _score_baseline_row(row):
    return -(math.inf if row["min_score"] is None else row["min_score"])


def _score_variant_row(row):
    return 0.0 if row["max_R"] is None else row["max_R"]


def _build_separation_cell(method_rows, method_scores):
    cell = {"method": method_rows.method, "extractor": method_rows.extractor,
            "genuine": len(method_rows.genuine), "impostor": len(method_rows.impostor),
            "separation": stats.matching.compute_auc_at_1(method_scores.genuine,
                                                          method_scores.impostor)}
    if method_rows.method == "baseline":
        cell["min_score"] = _summarise_field(method_rows, "min_score")
        return cell
    cell["max_R"] = {"genuine": stats.summarise(method_scores.genuine),
                     "impostor": stats.summarise(method_scores.impostor)}
    if all(row["n_R_threshold"] is not None
           for row in method_rows.genuine + method_rows.impostor):
        cell["n_R_threshold"] = _summarise_field(method_rows, "n_R_threshold")
    return cell


def _summarise_field(method_rows, field):
    """`stats.summarise` of a field over the genuine and over the impostor
    rows that have it."""
    return {"genuine": stats.summarise([row[field] for row in method_rows.genuine
                                        if row[field] is not None]),
            "impostor": stats.summarise([row[field] for row in method_rows.impostor
                                         if row[field] is not None])}


def _compute_p7(scores, extractor, bootstrap):
    """P7: the separation of Q+A1 minus that of the baseline."""
    model_scores, baseline_scores = (scores[(MODEL_METHOD, extractor)],
                                     scores[("baseline", extractor)])
    if (model_scores.genuine_fingers != baseline_scores.genuine_fingers
        or model_scores.impostor_fingers != baseline_scores.impostor_fingers):
        raise ValueError("the methods do not cover the same pairs")
    return stats.compute_auc_difference(
        (model_scores.genuine, model_scores.impostor),
        (baseline_scores.genuine, baseline_scores.impostor),
        stats.ScoreFingers(model_scores.genuine_fingers, model_scores.impostor_fingers,
                           bootstrap))


def build_mechanism_tables(genuine, bootstrap):
    """P6: e of the top 20 wrong anchor pairs against all wrong ones, and
    the Spearman of match_ratio and -e, on the main set."""
    return [_build_mechanism_cell(genuine, (extractor, has_oracle), bootstrap)
            for extractor in templates.EXTRACTORS for has_oracle in (False, True)]


def _build_mechanism_cell(genuine, key, bootstrap):
    extractor, has_oracle = key
    place_rows = sorted([row for row in genuine.place if row["extractor"] == extractor
                         and row["oracle"] == has_oracle], key=lambda row: row["pair"])
    keys = [(row["pair"], extractor, has_oracle) for row in place_rows]
    rows_with_spearman = [row for row in place_rows if row["rho"] is not None]
    return {"extractor": extractor, "oracle": has_oracle, "pairs": len(place_rows),
            "e_top_wrong_median_px": _compute_pooled_median(genuine.place_errors_top, keys),
            "e_wrong_median_px": _compute_pooled_median(genuine.place_errors_wrong, keys),
            "difference_px": _compute_top_minus_wrong(place_rows, bootstrap),
            "pairs_with_rho": len(rows_with_spearman),
            "rho": stats.compute_median_interval(
                [row["rho"] for row in rows_with_spearman],
                stats.find_finger_indices(rows_with_spearman, bootstrap.fingers),
                bootstrap)}


def _compute_pooled_median(place_errors, keys):
    """The median of the place errors of every pair in `keys`, or None."""
    pooled_place_errors = (np.concatenate([place_errors[key] for key in keys]) if keys
                           else np.zeros(0))
    return stats.compute_median_or_none(pooled_place_errors)


def _compute_top_minus_wrong(place_rows, bootstrap):
    """The median e of the top minus that of all wrong anchor pairs, the mean
    over the pairs and its interval."""
    rows_with_top = [row for row in place_rows if row["e_top_median"] is not None]
    differences = [row["e_top_median"] - row["e_wrong_median"] for row in rows_with_top]
    return stats.compute_interval(
        float(np.mean(differences)) if differences else None,
        stats.compute_bootstrap_means(differences,
                                      stats.find_finger_indices(rows_with_top, bootstrap.fingers),
                                      bootstrap))


def build_synthetic_tables(trials, variants, bootstrap):
    """hit@1 without and with the oracle centre, and the gain, for each copy
    condition, variant and extractor."""
    trial_pairs = trial.pair_oracle_rows(trials, ("crop", "joint"))
    levels = sorted({(without_oracle["condition"], without_oracle["level"])
                     for without_oracle, _ in trial_pairs})
    return [_build_synthetic_cell(trial_pairs,
                                  SyntheticKey(condition, level, region, angle, extractor),
                                  bootstrap)
            for condition, level in levels for region, angle in variants
            for extractor in templates.EXTRACTORS]


def _build_synthetic_cell(trial_pairs, key, bootstrap):
    cell_pairs = [(without_oracle, with_oracle) for without_oracle, with_oracle in trial_pairs
                  if _is_in_synthetic_cell(without_oracle, key)]
    finger_indices = stats.find_finger_indices(
        [without_oracle for without_oracle, _ in cell_pairs], bootstrap.fingers)
    hits_without_oracle = np.array(
        [trial.compute_hit_at_1(without_oracle) for without_oracle, _ in cell_pairs])
    hits_with_oracle = np.array(
        [trial.compute_hit_at_1(with_oracle) for _, with_oracle in cell_pairs])
    return {"condition": key.condition, "level": int(key.level), "region": key.region,
            "angle": key.angle, "extractor": key.extractor, "copies": len(cell_pairs),
            "hit1": bootstrap.compute_index_interval(hits_without_oracle, finger_indices),
            "hit1_oracle": bootstrap.compute_index_interval(hits_with_oracle, finger_indices),
            "gain": bootstrap.compute_index_interval(hits_with_oracle - hits_without_oracle,
                                                     finger_indices)}


def _is_in_synthetic_cell(row, key):
    return (row["condition"], row["level"], row["region"], row["angle"],
            row["extractor"]) == tuple(key)


def group_by_cell(rows):
    """The rows of each (filter, list, extractor), in the order of `rows`."""
    rows_by_cell = {}
    for row in rows:
        rows_by_cell.setdefault((row["filter"], row["list"], row["extractor"]), []).append(row)
    return rows_by_cell


def build_e4_tables(rows, bootstrap):
    """Success of each filter, list and extractor, and each against the
    exhaustive search, paired by pair: (cells, rows by cell)."""
    rows_by_cell = group_by_cell(rows)
    for key in rows_by_cell:
        rows_by_cell[key].sort(key=lambda row: row["pair"])
    cells = [_build_e4_cell(rows_by_cell, key, bootstrap) for key in sorted(rows_by_cell)]
    return cells, rows_by_cell


def _build_e4_cell(rows_by_cell, key, bootstrap):
    filter_name, label, extractor = key
    cell_rows = rows_by_cell[key]
    successes = np.array([1.0 if row["success"] else 0.0 for row in cell_rows])
    cell = {"filter": filter_name, "list": label, "extractor": extractor,
            "pairs": len(cell_rows),
            "success": bootstrap.compute_index_interval(
                successes, stats.find_finger_indices(cell_rows, bootstrap.fingers)),
            "skipped": int(sum(row["skipped"] for row in cell_rows)),
            "hypotheses_median": float(np.median([row["hypotheses"] for row in cell_rows]))}
    if filter_name != "exhaustive":
        cell["minus_exhaustive"] = stats.compute_paired_difference(
            (cell_rows, rows_by_cell[("exhaustive", "all", extractor)]), cascades.score_success,
            bootstrap)
    return cell


def compare_e4_filters(rows_by_cell, comparison, bootstrap):
    """Success of one filter minus another at one list, (first, second,
    label), for each extractor."""
    first_filter, second_filter, label = comparison
    return {
        extractor: stats.compute_paired_difference(
            (rows_by_cell[(first_filter, label, extractor)],
             rows_by_cell[(second_filter, label, extractor)]), cascades.score_success, bootstrap)
        for extractor in templates.EXTRACTORS}


def build_time_tables(time_rows, e4_cells, list_lengths):
    """Median and interquartile range of each time; the pay-off K."""
    rows_by_cell = group_by_cell(time_rows)
    cells = [dict({"filter": key[0], "list": key[1], "extractor": key[2],
                   "pairs": len(rows_by_cell[key])}, **compute_time_quartiles(rows_by_cell[key]))
             for key in sorted(rows_by_cell)]
    tables = PayoffTables(
        {(cell["filter"], cell["list"], cell["extractor"]): cell["total_ns"]["median"]
         for cell in cells},
        {(cell["filter"], cell["list"], cell["extractor"]): cell for cell in e4_cells},
        list_lengths)
    return {"cells": cells,
            "payoff": [_find_payoff(tables, filter_name, extractor)
                       for filter_name in filters.FILTERS for extractor in templates.EXTRACTORS]}


def compute_time_quartiles(cell_rows):
    """The quartiles of filter_ns, verify_ns and total_ns."""
    return {field: compute_quartiles([row[field] for row in cell_rows])
            for field in TIME_NS_FIELDS}


def compute_quartiles(values):
    value_array = np.asarray(values, float)
    return {"median": float(np.median(value_array)),
            "q25": float(np.percentile(value_array, QUARTILE_LOW_PERCENT)),
            "q75": float(np.percentile(value_array, QUARTILE_HIGH_PERCENT))}


def _find_payoff(tables, filter_name, extractor):
    exhaustive_median_ns = tables.median_total_ns[("exhaustive", "all", extractor)]
    return {"filter": filter_name, "extractor": extractor,
            "K": _find_payoff_label(tables, filter_name, extractor) or "none",
            "exhaustive_median_ns": exhaustive_median_ns}


def _find_payoff_label(tables, filter_name, extractor):
    """The first K at which the success interval minus the exhaustive one
    reaches 0 and the median total time is below the exhaustive one."""
    exhaustive_median_ns = tables.median_total_ns[("exhaustive", "all", extractor)]
    for list_length in tables.list_lengths:
        key = (filter_name, prefilter.make_k_label(list_length), extractor)
        difference = tables.success_cells[key]["minus_exhaustive"]
        if difference["hi"] >= 0.0 and tables.median_total_ns[key] < exhaustive_median_ns:
            return key[1]
    return None


# ------------------------------------------------------------ predictions
def check_predictions(result, variants):
    """P1 to P11 and E4-1 to E4-3 of the declaration on the tables of
    `result`."""
    variant_methods = [format_method(*variant) for variant in variants]
    variant_gains = [cell for cell in result["oracle_gain"] if cell["method"] in variant_methods]
    return {"P1": check_p1(result), "P2": _check_p2(result),
            "P3": _check_p3(result["versus"]["model_minus_baseline"]),
            "P4": _check_p4(variant_gains), "P5": _check_p5(variant_gains),
            "P6": _check_p6(result["mechanism_1"]),
            "P7": _check_below_zero({extractor: entry["difference"] for extractor, entry
                                     in result["impostors"]["p7"].items()}),
            "P8": _check_p8(result["holm"]["hit20"]), "P9": _check_p9(result["holm"]["hit1"]),
            "P10": _check_p10(result["synthetic"]),
            "P11": _check_above_zero({extractor: cells["20"] for extractor, cells
                                      in result["versus"]["tuned_minus_published"].items()}),
            **_check_e4_predictions(result["e4"]["versus"])}


def check_p1(result):
    """P1: Q+A1 without the oracle beats chance at hit@20 on the main set."""
    genuine_cells = {(cell["method"], cell["oracle"], cell["extractor"]): cell
                     for cell in result["genuine"]}
    return _check_above_zero({extractor: genuine_cells[(
        MODEL_METHOD, False, extractor)]["main_set"]["hit_minus_chance"]["20"]
                              for extractor in templates.EXTRACTORS})


def _check_above_zero(cells):
    return {"cells": cells, "holds": all(stats.is_above_zero(cell) for cell in cells.values())}


def _check_not_above_zero(cells):
    return {"cells": cells,
            "holds": all(not stats.is_above_zero(cell) for cell in cells.values())}


def _check_below_zero(cells):
    return {"cells": cells, "holds": all(stats.is_below_zero(cell) for cell in cells.values())}


def _check_p2(result):
    model_minus_baseline = result["versus"]["model_minus_baseline"]
    return dict(_check_not_above_zero({extractor: model_minus_baseline[extractor]["20"]
                                       for extractor in model_minus_baseline}),
                mcnemar=result["mcnemar_p2"])


def _check_p3(model_minus_baseline):
    return {"cells": {extractor: model_minus_baseline[extractor]["1"]
                      for extractor in model_minus_baseline},
            "holds": (all(model_minus_baseline[extractor]["1"]["mean"] > 0.0
                          for extractor in model_minus_baseline)
                      and stats.is_above_zero(model_minus_baseline["iso-extract"]["1"]))}


def _check_p4(variant_gains):
    return {"holds": all(stats.is_above_zero(cell["main_set"][rank_cutoff])
                         for cell in variant_gains for rank_cutoff in ("1", "20"))}


def _check_p5(variant_gains):
    cells = []
    for cell in variant_gains:
        gains_by_tercile = [cell["tercile_%d" % tercile]["20"]["mean"] for tercile in TERCILES]
        cells.append({"method": cell["method"], "extractor": cell["extractor"],
                      "gain20": gains_by_tercile,
                      "holds": gains_by_tercile[0] > gains_by_tercile[1]
                      and gains_by_tercile[0] > gains_by_tercile[2]
                      and gains_by_tercile[2] < gains_by_tercile[1]})
    return {"cells": cells, "holds": all(cell["holds"] for cell in cells)}


def _check_p6(mechanism):
    return {"holds": all(stats.is_below_zero(cell["difference_px"]) and cell["rho"]["lo"] > 0.0
                         for cell in mechanism if not cell["oracle"])}


def _check_p8(hit20_family):
    return {"holds": not any(cell["rejected"] and cell["mean"] > 0.0 for cell in hit20_family)}


def _check_p9(hit1_family):
    around_centre = [cell for cell in hit1_family
                     if cell["method"] in ("square, around_centre", "disk, around_centre")]
    return {"holds": len(around_centre) == N_P9_CELLS
            and all(cell["rejected"] and cell["mean"] < 0.0 for cell in around_centre)}


def _check_p10(synthetic):
    is_raised = all(stats.is_above_zero(cell["gain"]) for cell in synthetic)
    order = [_check_angle_order(synthetic, key) for key in sorted(
        {(cell["condition"], cell["level"], cell["extractor"], cell["region"])
         for cell in synthetic})]
    return {"raises": is_raised, "order": order,
            "holds": is_raised and all(cell["holds"] for cell in order)}


def _check_angle_order(synthetic, key):
    """Around the centre gains more than from the x axis and than from the
    minutia direction, in one condition, level, extractor and region."""
    condition, level, extractor, region = key
    gains_by_angle = {cell["angle"]: cell["gain"]["mean"] for cell in synthetic
                      if (cell["condition"], cell["level"], cell["extractor"],
                          cell["region"]) == key}
    return {"condition": condition, "level": level, "extractor": extractor, "region": region,
            "holds": all(gains_by_angle["around_centre"] > gains_by_angle[angle]
                         for angle in ("from_x_axis", "from_minutia_direction"))}


def _check_e4_predictions(e4_comparisons):
    return {"E4-1": _check_above_zero(e4_comparisons["published_minus_random"]),
            "E4-2": _check_not_above_zero(e4_comparisons["published_minus_baseline"]),
            "E4-3": _check_above_zero(e4_comparisons["oracle_minus_published"])}


# ------------------------------------------------------------ outputs
def write_outputs(inputs, outputs, started):
    """Write the tables, the times and the record; outside the check, the
    tracked record too."""
    paths, measurements = inputs.paths, outputs.measurements
    e2e3.complete_code(inputs.code, paths.repo_root,
                       runfiles.CodeScope(MODULES, SERIAL_VARIABLE))
    is_check = paths.subset_id == CHECK_SUBSET
    output = runfiles.open_output(paths.derived_root, "e2e3-check" if is_check else "e2e3",
                                  paths.subset_id)
    outputs.result["files_sha256"] = runfiles.write_tables(output, _list_tables(measurements))
    outputs.times["file_sha256"] = runfiles.write_gzip_csv(
        os.path.join(output.partial_dir, "times.csv.gz"), TIME_FIELDS, measurements.time_rows)
    record = _build_record(inputs, outputs, started)
    outcome = runfiles.settle_record(output, record)
    tracked = None if is_check else write_tracked(paths.repo_root, record)
    logger.info("%s: %s", outcome, output.output_dir)
    return outcome, output.output_dir, record, tracked


def _list_tables(measurements):
    return {"genuine.csv.gz": (GENUINE_FIELDS, measurements.genuine.rows),
            "impostors.csv.gz": (IMPOSTOR_FIELDS, measurements.impostor_rows),
            "place.csv.gz": (PLACE_FIELDS, measurements.genuine.place),
            "synthetic.csv.gz": (SYNTHETIC_FIELDS, measurements.trials),
            "e4.csv.gz": (E4_FIELDS, measurements.e4_rows)}


def _build_record(inputs, outputs, started):
    paths = inputs.paths
    is_check = paths.subset_id == CHECK_SUBSET
    is_provisional = (inputs.is_provisional or is_check
                      or inputs.levels_record["record"]["provisional"]
                      or e2e3.is_subset_provisional(inputs.loaded_subset))
    record = e2e3.start_record("E2E3 step 1" + (" check" if is_check else ""), is_provisional,
                               inputs.loaded_subset)
    record.update(
        declaration=inputs.declaration_file, code=inputs.code, sources_sha256=inputs.sources,
        step0=e2e3.describe_record_file(paths.repo_root, inputs.step_records["step0"][0]),
        step0b=e2e3.describe_record_file(paths.repo_root, inputs.step_records["step0b"][0]),
        seed=inputs.parameters.seed, parameters=dict(inputs.declaration["descriptor"]),
        result=outputs.result, times=outputs.times, wall_seconds=time.time() - started)
    return record


def write_tracked(repo_root, record):
    result = record["result"]
    tracked = dict(
        e2e3.start_tracked_record(SUBSET, "E2E3", record),
        protocol_id="E2E3-DB1A step 1: E2, E3 and E4",
        statistics="hit@K, chance and success as the declaration defines them; the "
                   "separation is auc@1 of MAN-metrics used as a statistic; not "
                   "registered metrics",
        seed=record["seed"], n_genuine=result["main_set"], n_impostor=result["impostor_pairs"],
        descriptor_kernel=record["code"]["descriptor_kernel"],
        prefilter_kernel=record["code"]["prefilter_kernel"], step0=record["step0"],
        step0b=record["step0b"], parameters=record["parameters"],
        result={field: result[field] for field in TRACKED_FIELDS}, times=record["times"])
    return runfiles.write_tracked(repo_root, tracked)
