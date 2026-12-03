"""E0: the ground truth for the genuine pairs of one subset.

`experiments/E0-ground-truth.toml` declares every rule, and this module
carries them out. The steps are those of Brief RECS-1b, version 4:

1. direct alignment of each pair with each extractor (`alignment.search`);
2. the tolerances: a measuring pass gives the widths of the true-pair
   residuals, and a tolerance is k times a width; the grid k x alpha runs
   every step again, and the stability rule compares the runs;
3. exclusive support (`rigid.count_exclusive`, `alignment.choose_distinct`);
4. the chance level k_min from the impostor pairs, and the edge classes;
5. the finger map (`finger_map`);
6. the accuracy of the map by leave-one-out;
7. the provenance of each pair and its ground-truth transform;
8. the true pairs, the contamination and the transitivity;
9. one record for each pair.

The run reads the templates that `make extract` keeps and the mindtct
quality maps beside them. It writes under `derived/recs/gt/<subset>/`.
The summary carries counts and distributions only: no position and no angle
of a minutia.

Random draws use three generators, `default_rng([seed, k])`: k = 0 for the
impostor sample, 1 for the other finger of the contamination, 2 for the
audit. A draw happens in the parent process, in pair order.
"""
import dataclasses
import datetime
import itertools
import json
import logging
import os
import shutil
import time
from typing import NamedTuple

import numpy as np

from implementation.alignment import alignment, kernels, transforms
from implementation.common import corpus, declarations, matching, pool, rigid, runfiles
from implementation.extraction import extraction, templates
from implementation.studies.ground_truth import finger_map

logger = logging.getLogger(__name__)

DECLARATION = "experiments/E0-ground-truth.toml"
SERIAL_VARIABLE = "GT_SERIAL"
RAYLEIGH_MEDIAN = float(np.sqrt(2.0 * np.log(2.0)))  # median / sigma, 2-D distance
MEDIAN_ABSOLUTE_DEVIATION_TO_SIGMA = 1.4826                                # sigma / MAD, normal
MODULES = (
    "implementation/studies/ground_truth/ground_truth.py",
    "implementation/alignment/alignment.py",
    "implementation/alignment/kernels.py",
    "implementation/common/rigid.py",
    "implementation/studies/ground_truth/finger_map.py",
    "implementation/extraction/cross_extractor.py",
    "implementation/extraction/extraction.py",
    "implementation/extraction/iso_xyt.py",
    "implementation/extraction/templates.py",
    "implementation/common/corpus.py",
    "implementation/common/matching.py",
    "implementation/common/manifest_verify.py",
    "implementation/common/pool.py",
)
IMPOSTOR_SAMPLE_STREAM = 0     # the k of default_rng([seed, k]); see the module docstring
CONTAMINATION_STREAM = 1
AUDIT_STREAM = 2
DISPLACEMENT_PERCENTILE = 90   # the "p90" of a displacement
PASS_PERCENTILE = 95           # step 6: the percentile of the pass rule of the map
TIMING_PAIRS = 50              # genuine pairs searched to time a search
SECONDS_PER_HOUR = 3600
LOGGED_DECIMALS = 3
# the keys of a distribution and the percentile of each
DISTRIBUTION_PERCENTILES = (("min", 0), ("p05", 5), ("p25", 25), ("median", 50), ("p75", 75),
                            ("p95", 95), ("max", 100))
TERCILE_BOUND_PERCENTILES = [100 / 3, 200 / 3]
TERCILES = (1, 2, 3)
CLASSES = ("reliable", "ambiguous", "weak")
PROVENANCES = ("direct", "map-only")


class Subset(NamedTuple):
    """The images of one subset, its genuine pairs and its impostor pairs."""
    images: dict
    pairs: list
    impostors: list


class Evaluation(NamedTuple):
    """The inputs of steps 3 to 9 at one tolerance and one chance level: the
    images, the genuine pairs and their searches, and k_min and the
    tolerances by extractor."""
    images: dict
    pairs: list
    genuine_searches: dict
    k_min: dict
    tolerances: object      # {extractor: (position_px, direction_deg)}, or one such pair


class Grid(NamedTuple):
    """The per-pair records of each run of the grid, by run key, and the key
    of the main run."""
    runs: dict
    main_key: str


class PairContext(NamedTuple):
    """One pair of a subset, (name_a, name_b), under the tolerances of a run."""
    images: dict
    pair: tuple
    tolerances: object


class TypedMinutiae(NamedTuple):
    """The minutiae of one image and the type of each."""
    minutiae: rigid.Minutiae
    kinds: list


class TruePairRule(NamedTuple):
    """The rule of the true pairs: under `transform`, within `tau` px by
    position and within `tolerance_deg` by direction."""
    transform: tuple
    tau: float
    tolerance_deg: float


class _Loaded(NamedTuple):
    """What a run reads before it builds."""
    subset_id: str
    declaration: dict
    declaration_file: dict
    resolved: dict
    verification_report: dict
    expected: dict          # the checksum list: the sha256 of each image
    loaded_inputs: dict


class _Outputs(NamedTuple):
    """The files of a run beside its record."""
    pair_records: list
    true_pair_lists: dict
    timing: dict
    grid_pairs: dict


class _Searched(NamedTuple):
    """The searches at one k of the grid."""
    tolerance_factor: float
    tolerances: dict
    genuine_searches: dict
    impostor_counts: dict   # by extractor: the count n of each impostor pair


class _ChanceLevel(NamedTuple):
    """One alpha and the k_min it gives for each extractor."""
    alpha: float
    k_min: dict


class _MainRun(NamedTuple):
    """The outputs of the main run of the grid."""
    pair_records: list
    true_pair_lists: dict
    summary: dict
    tolerances: dict
    impostor_counts: dict
    residuals: dict


@dataclasses.dataclass
class _GridState:
    """The runs of the grid k x alpha on one subset, as they are made."""
    subset: Subset
    declaration: dict
    seed: int
    widths: dict
    runs: dict = dataclasses.field(default_factory=dict)          # pair records by run key
    grid: dict = dataclasses.field(default_factory=dict)          # the grid block
    grid_pairs: dict = dataclasses.field(default_factory=dict)
    main_run: _MainRun = None


class _Finger(NamedTuple):
    """The pairs of one finger under one evaluation: the nodes of its map and
    the position tolerance."""
    evaluation: Evaluation
    nodes: list
    tolerance_px: float


class _FingerMap(NamedTuple):
    """The map of one finger: the poses, the components and the map edges
    it is fitted on."""
    poses: dict
    components: list
    edges: list


class _TrueLinks(NamedTuple):
    """The edges with a ground truth by (name_a, name_b), and the lists of
    their true pairs by pair index."""
    by_pair: dict
    lists: dict


class _Merged(NamedTuple):
    """The outputs of every finger, merged."""
    edges: list
    leave_one_out_px: dict
    true_pair_lists: dict
    shares: dict
    transitivity: dict


class _Checks(NamedTuple):
    """The checks of a run that its summary carries."""
    map_summary: dict
    transitivity: dict
    tau_keys: list


_JOB = {}
_EVALUATION_JOB = {}


# ------------------------------------------------------------------ the run
def run(repo_root, subset_id, derived_root):
    """Build the E0 ground truth of one subset and keep it under
    `derived/recs/gt/<subset>/`. Returns the outcome, the output directory
    and the record."""
    started = time.time()
    loaded = _load(repo_root, subset_id, derived_root)
    subset, duplicates = _read_subset(loaded)
    subset, impostors_used = _sample_impostors(subset, loaded.declaration)
    result, pair_records, true_pair_lists = build(subset, loaded.declaration,
                                                  loaded.declaration["random"]["seed"])
    grid_pairs = result.pop("_grid_pairs")
    result["duplicates_excluded"] = [list(pair) for pair in duplicates]
    result["impostors_used"] = impostors_used
    record = _build_record(repo_root, loaded, result)
    timing = {"wall_seconds": time.time() - started, "workers": pool.count_workers()}
    output_dir = runfiles.locate_output_dir(derived_root, "gt", subset_id)
    logger.info("writing")
    outcome = settle(output_dir, record, _Outputs(pair_records, true_pair_lists, timing,
                                                  grid_pairs))
    logger.info("done")
    return {"outcome": outcome, "out": output_dir, "record": record}


def _load(repo_root, subset_id, derived_root):
    """The declaration, the verified subset and its kept templates. Refuses a
    subset that the declaration does not name."""
    declaration, declaration_file = declarations.read(repo_root, DECLARATION)
    if subset_id not in declaration["scope"]["subsets"]:
        raise ValueError("%s is not in the declaration" % subset_id)
    resolved, verification_report, expected = templates.resolve_and_verify(repo_root, subset_id)
    logger.info("loading the templates")
    loaded_inputs = templates.load_inputs(derived_root, subset_id)
    return _Loaded(subset_id, declaration, declaration_file, resolved, verification_report,
                   expected, loaded_inputs)


def _read_subset(loaded):
    """The images and the pairs of the subset, and the genuine pairs of one
    image twice, which it excludes."""
    names = sorted(loaded.expected)
    images = templates.load_images(templates.find_directories(loaded.loaded_inputs), names)
    genuine = matching.read_index(loaded.resolved["index"]["MFR"]["path"])
    duplicates = [pair for pair in genuine if loaded.expected[pair[0]] == loaded.expected[pair[1]]]
    pairs = [pair for pair in genuine if pair not in duplicates]
    impostors = list_impostor_pairs(names)
    logger.info("%s: %d genuine pairs (%d duplicates excluded), %d impostor pairs",
                loaded.subset_id, len(pairs), len(duplicates), len(impostors))
    return Subset(images, pairs, impostors), duplicates


def list_impostor_pairs(names):
    """Every pair of the images `names` of two fingers, in name order."""
    return [(name_a, name_b) for index, name_a in enumerate(names) for name_b in names[index + 1:]
            if corpus.parse_finger(name_a) != corpus.parse_finger(name_b)]


def _sample_impostors(subset, declaration):
    """The impostor pairs to use: all of them, or a sample when the searches
    of all would take longer than the declaration allows. Returns the subset
    with them, and the `impostors_used` block."""
    impostors = subset.impostors
    all_used = {"set": "all", "count": len(impostors)}
    if len(impostors) <= declaration["chance"]["impostor_sample"]:
        return subset, all_used
    hours = _estimate_impostor_hours(subset, declaration)
    if hours <= declaration["chance"]["impostor_sample_when_hours_exceed"]:
        return subset, all_used
    random_generator = np.random.default_rng([declaration["random"]["seed"],
                                              IMPOSTOR_SAMPLE_STREAM])
    picked = np.sort(random_generator.choice(
        len(impostors), declaration["chance"]["impostor_sample"], replace=False))
    sampled = [impostors[index] for index in picked]
    return subset._replace(impostors=sampled), {"set": "sample", "count": len(sampled),
                                                "estimate_hours_for_all": hours}


def _estimate_impostor_hours(subset, declaration):
    """The hours that the searches of all impostor pairs would take, from the
    time of the searches of the first genuine pairs."""
    timing_started = time.time()
    count_all(subset.images, subset.pairs[:TIMING_PAIRS], _read_measuring_tolerances(declaration))
    seconds_per_search = (time.time() - timing_started) / max(1, TIMING_PAIRS)
    n_searches = 2 + len(declaration["tolerances"]["k_sensitivity"])
    return seconds_per_search * len(subset.impostors) * n_searches / SECONDS_PER_HOUR


def _read_measuring_tolerances(declaration):
    """The tolerances of the measuring pass: (position_px, direction_deg)."""
    return (float(declaration["tolerances"]["measuring_position_px"]),
            float(declaration["tolerances"]["measuring_direction_deg"]))


def _build_record(repo_root, loaded, result):
    """The record of a run: its provenance and its result block."""
    code, is_provisional = describe_code(repo_root, MODULES)
    return {
        "record": {"kind": "ground truth", "schema": "E0 v1",
                   "created": datetime.date.today().isoformat(),
                   "provisional": (is_provisional
                                   or templates.has_provisional_input(loaded.loaded_inputs))},
        "declaration": loaded.declaration_file,
        "dataset": templates.describe_dataset(loaded.subset_id, loaded.resolved),
        "manifests_verified_before_run": loaded.verification_report,
        "inputs": templates.find_inputs_entries(loaded.loaded_inputs),
        "code": code,
        "seed": loaded.declaration["random"]["seed"],
        "result": result,
    }


def describe_code(repo_root, module_paths):
    """The code block of a record of E0, with the backend of the alignment
    and its kernels, and whether the record is provisional."""
    code, is_provisional = extraction.describe_code(repo_root, module_paths)
    code["backend"] = alignment.BACKEND
    code["kernels"] = kernels.collect_kernel_provenance() if alignment.BACKEND == "rust" else None
    return code, is_provisional


def settle(output_dir, record, outputs):
    """`published` when `output_dir` does not exist; `reproduced` when the kept
    result and pairs are the same; `differs` otherwise, and the new files go
    to `<out>.differs`."""
    partial = output_dir + ".partial"
    extraction.make_empty_directory(partial)
    _write_outputs(partial, record, outputs)
    if not os.path.exists(output_dir):
        os.rename(partial, output_dir)
        return "published"
    if _is_same_result(output_dir, partial, record):
        shutil.rmtree(partial)
        return "reproduced"
    extraction.replace_directory(partial, output_dir + ".differs")
    return "differs"


def _write_outputs(directory, record, outputs):
    """Write the record and the files of a run into `directory`."""
    runfiles.write_json(os.path.join(directory, "record.json"), record)
    runfiles.write_json(os.path.join(directory, "pairs.json"), outputs.pair_records)
    runfiles.write_json(os.path.join(directory, "true_pairs.json"), {
        str(pair_index): true_pairs
        for pair_index, true_pairs in sorted(outputs.true_pair_lists.items())})
    runfiles.write_json(os.path.join(directory, "timing.json"), outputs.timing)
    runfiles.write_json(os.path.join(directory, "grid_pairs.json"), outputs.grid_pairs)


def _is_same_result(output_dir, partial, record):
    """Are the kept pairs and result the same as the new ones?"""
    is_same = True
    for name in ("pairs.json", "true_pairs.json", "grid_pairs.json"):
        is_same &= _read_text(output_dir, name) == _read_text(partial, name)
    is_same &= read_output(output_dir, "record.json")["result"] == json.loads(
        json.dumps(record["result"]))
    return is_same


def _read_text(directory, name):
    with open(os.path.join(directory, name), encoding="utf-8") as file:
        return file.read()


def read_output(directory, name):
    """One JSON file of the outputs of a run."""
    with open(os.path.join(directory, name), encoding="utf-8") as file:
        return json.load(file)


# ---------------------------------------------------------------- the build
def build(subset, declaration, seed):
    """Every step on in-memory inputs. Returns the result block, the
    per-pair records and the true-pair lists of the main run."""
    result = {"pairs": len(subset.pairs), "impostor_pairs": len(subset.impostors), "stops": []}
    result["measuring_pass"] = _run_measuring_pass(subset, declaration)
    grid_state = _run_grid(_GridState(subset, declaration, seed,
                                      result["measuring_pass"]["widths"]))
    main_run = grid_state.main_run
    result.update(_describe_main_run(grid_state))
    limit_px = find_position_tolerance(main_run.tolerances)
    logger.info("  stability")
    stability = measure_stability(subset.images,
                                  Grid(grid_state.runs, _find_main_key(declaration)), limit_px)
    logger.info("  stability done")
    main_set_indices = _select_main_set(main_run.pair_records, stability)
    tercile_bounds = _assign_terciles(main_run.pair_records, main_set_indices)
    result["stability"] = _describe_stability(main_run.pair_records, stability, limit_px)
    result["coverage"] = _describe_coverage(grid_state.runs, stability)
    result["evaluation"] = _describe_evaluation(main_run.pair_records, main_set_indices,
                                                tercile_bounds)
    result["stops"].extend(_check_stops(declaration, main_run.summary, len(subset.pairs)))
    result["_grid_pairs"] = grid_state.grid_pairs
    return result, main_run.pair_records, main_run.true_pair_lists


def _run_measuring_pass(subset, declaration):
    """The measuring pass: the searches at the measuring tolerances, their
    chance level, and the widths of the true-pair residuals."""
    measuring_tolerances = _read_measuring_tolerances(declaration)
    logger.info("  measuring pass at %g px / %g deg", *measuring_tolerances)
    genuine_searches = search_all(subset.images, subset.pairs, measuring_tolerances)
    logger.info("    genuine searches done")
    impostor_counts = _count_impostors(subset, measuring_tolerances)
    k_min = {extractor: alignment.compute_k_min(impostor_counts[extractor],
                                                declaration["chance"]["alpha"])
             for extractor in templates.EXTRACTORS}
    widths = measure_widths(Evaluation(subset.images, subset.pairs, genuine_searches, k_min,
                                       measuring_tolerances))
    return {"tolerance": {"position_px": measuring_tolerances[0],
                          "direction_deg": measuring_tolerances[1]},
            "k_min": k_min, "widths": widths}


def _count_impostors(subset, tolerances):
    """The count n of the search of each impostor pair, by extractor."""
    impostor_searches = count_all(subset.images, subset.impostors, tolerances)
    logger.info("    impostor searches done")
    return {extractor: [impostor_searches[(impostor_index, extractor)]["n"]
                        for impostor_index in range(len(subset.impostors))]
            for extractor in templates.EXTRACTORS}


def _run_grid(grid_state):
    """Every run of the grid k x alpha. Returns `grid_state`, filled."""
    declared_tolerances = grid_state.declaration["tolerances"]
    tolerance_factors = ([float(declared_tolerances["k"])]
                         + [float(value) for value in declared_tolerances["k_sensitivity"]])
    for tolerance_factor in tolerance_factors:
        _run_factor(grid_state, tolerance_factor)
    return grid_state


def _run_factor(grid_state, tolerance_factor):
    """The runs of one k: its searches, then steps 3 to 9 at each alpha."""
    searched = _search_at_factor(grid_state, tolerance_factor)
    chance = grid_state.declaration["chance"]
    for alpha in [chance["alpha"]] + list(chance["alpha_sensitivity"]):
        _run_cell(grid_state, searched, alpha)


def _search_at_factor(grid_state, tolerance_factor):
    """The searches of the genuine and the impostor pairs at k times the
    widths of the measuring pass."""
    widths, subset = grid_state.widths, grid_state.subset
    tolerances = {
        extractor: (tolerance_factor * widths["position_sigma_px"],
                    tolerance_factor * widths["direction"][extractor]["sigma_deg"])
        for extractor in templates.EXTRACTORS}
    logger.info("  k %g: %s", tolerance_factor,
                {extractor: tuple(round(value, LOGGED_DECIMALS) for value in tolerances[extractor])
                 for extractor in templates.EXTRACTORS})
    genuine_searches = search_all_with_candidates(subset.images, subset.pairs, tolerances)
    logger.info("    genuine searches done")
    return _Searched(tolerance_factor, tolerances, genuine_searches,
                     _count_impostors(subset, tolerances))


def _run_cell(grid_state, searched, alpha):
    """One run of the grid: the chance level at alpha, then steps 3 to 9."""
    k_min = {extractor: alignment.compute_k_min(searched.impostor_counts[extractor], alpha)
             for extractor in templates.EXTRACTORS}
    key = build_run_key(searched.tolerance_factor, alpha)
    logger.info("    alpha %g, k_min %s", alpha, k_min)
    evaluation = Evaluation(grid_state.subset.images, grid_state.subset.pairs,
                            searched.genuine_searches, k_min, searched.tolerances)
    pair_records, true_pair_lists, summary = evaluate(evaluation, grid_state.declaration,
                                                      grid_state.seed)
    grid_state.runs[key] = pair_records
    grid_state.grid_pairs[key] = [_select_grid_pair(pair_record) for pair_record in pair_records]
    grid_state.grid[key] = _describe_grid_run(searched, _ChanceLevel(alpha, k_min), summary)
    if key == _find_main_key(grid_state.declaration):
        grid_state.main_run = _MainRun(
            pair_records, true_pair_lists, summary, searched.tolerances, searched.impostor_counts,
            measure_residuals(evaluation,
                              float(grid_state.declaration["tolerances"]["report_window_px"])))


def build_run_key(tolerance_factor, alpha):
    """The key of a run of the grid."""
    return "k=%g alpha=%g" % (tolerance_factor, alpha)


def _find_main_key(declaration):
    """The key of the main run of the grid: the declared k and alpha."""
    return build_run_key(float(declaration["tolerances"]["k"]), declaration["chance"]["alpha"])


def _select_grid_pair(pair_record):
    """The fields of a pair record that the grid keeps for each run."""
    return ({field: pair_record[field] for field in ("a", "b", "edge_status",
                                                     "provenance", "reason", "transform",
                                                     "edge_from", "map_transform")}
            | {"per_extractor": {
                extractor: {field: pair_record["per_extractor"][extractor][field]
                            for field in ("best_transform", "n_star", "n2", "class")}
                for extractor in templates.EXTRACTORS}})


def _describe_grid_run(searched, chance, summary):
    """The entry of one run in the grid block."""
    return {"k": searched.tolerance_factor, "alpha": chance.alpha,
            "tolerance": _describe_tolerances(searched.tolerances), "k_min": chance.k_min,
            "impostor_max": _find_impostor_max(searched.impostor_counts),
            "edge_status": summary["edge_status"], "provenance": summary["provenance"],
            "map": summary["map"],
            "eligible_by_the_map_rule": summary["eligible_by_the_map_rule"],
            "true_pairs_at_tau": {extractor: summary["true_pairs"][extractor]["delta"]["all"]
                                  for extractor in templates.EXTRACTORS}}


def _describe_tolerances(tolerances):
    """The tolerance block: position_px and direction_deg by extractor."""
    return {extractor: {"position_px": tolerances[extractor][0],
                        "direction_deg": tolerances[extractor][1]}
            for extractor in templates.EXTRACTORS}


def read_tolerances(tolerance_block):
    """The tolerances of a tolerance block: (position_px, direction_deg) by
    extractor."""
    return {extractor: (tolerance["position_px"], tolerance["direction_deg"])
            for extractor, tolerance in tolerance_block.items()}


def _find_impostor_max(impostor_counts):
    """The largest impostor count of each extractor."""
    return {extractor: max(impostor_counts[extractor]) for extractor in templates.EXTRACTORS}


def _describe_main_run(grid_state):
    """The blocks of the result that come from the main run of the grid."""
    main_run, declaration = grid_state.main_run, grid_state.declaration
    return {
        "k": float(declaration["tolerances"]["k"]),
        "alpha": declaration["chance"]["alpha"],
        "tolerance": _describe_tolerances(main_run.tolerances),
        "impostor_counts": {extractor: compute_histogram(main_run.impostor_counts[extractor])
                            for extractor in templates.EXTRACTORS},
        "impostor_max": _find_impostor_max(main_run.impostor_counts),
        "residuals_report": main_run.residuals,
        "summary": main_run.summary,
        "grid": grid_state.grid}


def compute_histogram(counts):
    """The number of times each value occurs, by value as text."""
    values, value_counts = np.unique(np.asarray(counts, int), return_counts=True)
    return {str(int(value)): int(count) for value, count in zip(values, value_counts)}


# ---------------------------------------------------------- the stability
def measure_stability(images, grid, limit_px):
    """[stability], version 5: a pair or an impression is unstable when two
    runs in which it has a ground truth, or a place on the map, put it more
    than `limit_px` apart. Losing the ground truth in some runs is coverage."""
    main_run = grid.runs[grid.main_key]
    pairs = {}
    for pair_index in range(len(main_run)):
        largest_px, farthest_runs, n_runs = _measure_pair_movement(images, grid, pair_index)
        pairs[pair_index] = {"stable": largest_px <= limit_px,
                             "largest_px": largest_px, "runs": farthest_runs,
                             "runs_with_a_ground_truth": n_runs,
                             "why": None if largest_px <= limit_px else "the transform moves"}
    names = sorted(
        {name for pair_record in main_run for name in (pair_record["a"], pair_record["b"])})
    impressions = {}
    for name in names:
        largest_px, farthest_runs, n_runs = _measure_impression_movement(images, grid, name)
        impressions[name] = {"stable": largest_px <= limit_px, "largest_px": largest_px,
                             "runs": farthest_runs, "runs_on_the_map": n_runs,
                             "why": None if largest_px <= limit_px else "its position moves"}
    return pairs, impressions


def _measure_pair_movement(images, grid, pair_index):
    """The largest distance between the transforms of one pair in two runs
    where it has a ground truth, those two runs, and the number of such runs."""
    runs = grid.runs
    pair_record = runs[grid.main_key][pair_index]
    keys_with_ground_truth = [key for key in runs if runs[key][pair_index]["provenance"]]
    largest_px, farthest_runs = 0.0, None
    for first_key, second_key in itertools.combinations(keys_with_ground_truth, 2):
        apart_px = transforms.measure_apart(
            transforms.ImagePair(images, pair_record["a"], pair_record["b"]),
            (tuple(runs[first_key][pair_index]["transform"]),
             tuple(runs[second_key][pair_index]["transform"])))
        if apart_px > largest_px:
            largest_px, farthest_runs = apart_px, [first_key, second_key]
    return largest_px, farthest_runs, len(keys_with_ground_truth)


def _measure_impression_movement(images, grid, name):
    """The largest median distance, over the pairs of one impression, between
    its map transforms in two runs where it is on the map; those two runs;
    and the number of such runs."""
    runs, main_run = grid.runs, grid.runs[grid.main_key]
    own_pair_indices = [pair_index for pair_index, pair_record in enumerate(main_run)
                        if name in (pair_record["a"], pair_record["b"])]
    keys_on_map = [key for key in runs if any(
        runs[key][pair_index]["map_transform"] for pair_index in own_pair_indices)]
    largest_px, farthest_runs = 0.0, None
    for run_keys in itertools.combinations(keys_on_map, 2):
        apart_values_px = [
            transforms.measure_apart(
                transforms.ImagePair(images, main_run[pair_index]["a"],
                                     main_run[pair_index]["b"]),
                (tuple(transform_1), tuple(transform_2)))
            for pair_index, transform_1, transform_2 in _list_map_transforms(
                runs, run_keys, own_pair_indices)]
        if apart_values_px and float(np.median(apart_values_px)) > largest_px:
            largest_px, farthest_runs = float(np.median(apart_values_px)), list(run_keys)
    return largest_px, farthest_runs, len(keys_on_map)


def _list_map_transforms(runs, run_keys, pair_indices):
    """(pair index, map transform in the first run, in the second) of each
    pair that has a map transform in both runs."""
    first_key, second_key = run_keys
    listed = []
    for pair_index in pair_indices:
        transform_1 = runs[first_key][pair_index]["map_transform"]
        transform_2 = runs[second_key][pair_index]["map_transform"]
        if transform_1 and transform_2:
            listed.append((pair_index, transform_1, transform_2))
    return listed


def _select_main_set(pair_records, stability):
    """Mark each pair with its stability, its evidence N* and whether it is
    in the main set. Returns the indices of the main set."""
    pair_stability, impression_stability = stability
    main_set_indices = []
    for pair_index, pair_record in enumerate(pair_records):
        pair_evidence = max(entry["n_star"] for entry in pair_record["per_extractor"].values())
        has_stable_impressions = (impression_stability[pair_record["a"]]["stable"]
                                  and impression_stability[pair_record["b"]]["stable"])
        pair_record.update(stable_pair=pair_stability[pair_index]["stable"],
                           stable_impressions=has_stable_impressions, evidence=pair_evidence)
        pair_record["main_set"] = (bool(pair_record["provenance"])
                                   and pair_stability[pair_index]["stable"]
                                   and has_stable_impressions)
        if pair_record["main_set"]:
            main_set_indices.append(pair_index)
    return main_set_indices


def _assign_terciles(pair_records, main_set_indices):
    """Mark each pair of the main set with its tercile by evidence. Returns
    the bounds of the terciles."""
    evidence = [pair_records[pair_index]["evidence"] for pair_index in main_set_indices]
    tercile_bounds = ([float(value)
                       for value in np.percentile(evidence, TERCILE_BOUND_PERCENTILES)]
                      if evidence else None)
    for pair_record in pair_records:
        pair_record["tercile"] = (None if not pair_record["main_set"] else
                                  1 + int(pair_record["evidence"] > tercile_bounds[0]) + int(
                                      pair_record["evidence"] > tercile_bounds[1]))
    return tercile_bounds


def _describe_stability(pair_records, stability, limit_px):
    """The stability block of the result."""
    pair_stability, impression_stability = stability
    return {
        "limit_px": limit_px, "stable_pairs": sum(entry["stable"]
                                                  for entry in pair_stability.values()),
        "unstable_pairs": [
            {"a": pair_records[pair_index]["a"], "b": pair_records[pair_index]["b"],
             "largest_px": entry["largest_px"], "runs": entry["runs"], "why": entry["why"]}
            for pair_index, entry in sorted(pair_stability.items(), key=lambda item: (
                -item[1]["largest_px"], item[0])) if not entry["stable"]],
        "stable_impressions": sum(entry["stable"] for entry in impression_stability.values()),
        "impressions": len(impression_stability), "unstable_impressions": {
            name: entry for name, entry in impression_stability.items() if not entry["stable"]}}


def _describe_coverage(runs, stability):
    """The coverage block of the result: the pairs with a ground truth and
    the impressions on the map, by run."""
    pair_stability, impression_stability = stability
    n_runs = len(runs)
    return {
        "pairs_with_a_ground_truth_by_run": {
            key: sum(1 for pair_record in run_pair_records if pair_record["provenance"])
            for key, run_pair_records in runs.items()},
        "pairs_with_a_ground_truth_in_every_run": sum(
            1 for entry in pair_stability.values() if entry["runs_with_a_ground_truth"] == n_runs),
        "pairs_by_runs_with_a_ground_truth": compute_histogram(
            [entry["runs_with_a_ground_truth"] for entry in pair_stability.values()]),
        "impressions_on_the_map_in_every_run": sum(1 for entry in impression_stability.values()
                                                   if entry["runs_on_the_map"] == n_runs),
        "impressions_by_runs_on_the_map": compute_histogram(
            [entry["runs_on_the_map"] for entry in impression_stability.values()])}


def _describe_evaluation(pair_records, main_set_indices, tercile_bounds):
    """The evaluation block of the result: the main set and its terciles."""
    return {
        "main_set": len(main_set_indices), "evidence_tercile_bounds": tercile_bounds,
        "tercile_sizes": [sum(1 for pair_index in main_set_indices
                              if pair_records[pair_index]["tercile"]
                              == tercile) for tercile in TERCILES],
        "main_set_by_provenance": {provenance: sum(
            1 for pair_index in main_set_indices
            if pair_records[pair_index]["provenance"] == provenance)
                                   for provenance in PROVENANCES}}


def _check_stops(declaration, summary, n_pairs):
    """The stop conditions of the declaration that hold, as text."""
    stop_rules = declaration["stop"]
    stops = []
    n_with_ground_truth = sum(count for key, count in summary["provenance"].items()
                              if key != "None")
    if n_with_ground_truth < stop_rules["ground_truth_share_min"] * n_pairs:
        stops.append("%d of %d pairs have a ground truth" % (n_with_ground_truth, n_pairs))
    flagged = summary["edge_status"].get("flagged", 0)
    if flagged > stop_rules["flagged_share_max"] * n_pairs:
        stops.append("%d of %d edges are flagged" % (flagged, n_pairs))
    return stops


# ------------------------------------------------- widths and the residuals
def measure_widths(evaluation):
    """The widths of the true-pair residuals: the matches of the reliable
    edges under their best transform. One position sigma for both
    extractors, one direction sigma for each."""
    distances_per_edge = []
    angle_residuals_deg = {extractor: [] for extractor in templates.EXTRACTORS}
    for key in list_search_keys(evaluation.pairs):
        residuals = _measure_match_residuals(evaluation, key)
        if residuals is not None:
            distances_per_edge.append(residuals[0])
            angle_residuals_deg[key[1]].append(residuals[1])
    distances_px = np.concatenate(distances_per_edge) if distances_per_edge else np.zeros(0)
    return {"position_pairs": int(len(distances_px)),
            "position_median_px": float(np.median(distances_px)) if len(distances_px) else None,
            "position_sigma_px": float(np.median(distances_px) / RAYLEIGH_MEDIAN)
            if len(distances_px) else None,
            "direction": {extractor: _describe_direction_width(angle_residuals_deg[extractor])
                          for extractor in templates.EXTRACTORS}}


def _measure_match_residuals(evaluation, key):
    """The distances and the angle residuals of the matches of one search
    (pair index, extractor), or None when its edge is not reliable or it has
    no match."""
    reliable = _find_reliable_search(evaluation, key)
    if reliable is None:
        return None
    search, (minutiae_a, minutiae_b) = reliable
    matches = np.asarray(search["matches"], int).reshape(-1, 2)
    if not len(matches):
        return None
    return (_measure_match_distances(search["T"], (minutiae_a, minutiae_b), matches),
            rigid.wrap_angle(minutiae_b.directions[matches[:, 1]]
                             - minutiae_a.directions[matches[:, 0]] - search["T"][0]))


def _find_reliable_search(evaluation, key):
    """One search (pair index, extractor) and the minutiae of its pair that
    it aligns, or None when its edge is not reliable."""
    pair_index, extractor = key
    search = evaluation.genuine_searches[key]
    if alignment.classify_edge(search["n"], search["n2"],
                               evaluation.k_min[extractor]) != "reliable":
        return None
    name_a, name_b = evaluation.pairs[pair_index]
    return search, (evaluation.images[name_a][extractor]["align"],
                    evaluation.images[name_b][extractor]["align"])


def _measure_match_distances(transform, minutiae_pair, matches):
    """The distance of each match (i, j) between moved a[i] and b[j]."""
    minutiae_a, minutiae_b = minutiae_pair
    moved_positions_a = rigid.apply_transform(transform, minutiae_a.positions[matches[:, 0]])
    return np.hypot(*(moved_positions_a - minutiae_b.positions[matches[:, 1]]).T)


def _describe_direction_width(angle_residual_parts):
    """The direction width of one extractor: the median absolute deviation
    of its angle residuals and the sigma it gives."""
    angle_residuals = (np.concatenate(angle_residual_parts)
                       if angle_residual_parts else np.zeros(0))
    median_absolute_deviation_deg = (
        float(np.median(np.abs(angle_residuals - np.median(angle_residuals))))
        if len(angle_residuals) else None)
    return {"pairs": int(len(angle_residuals)), "mad_deg": median_absolute_deviation_deg,
            "sigma_deg": None if median_absolute_deviation_deg is None
            else MEDIAN_ABSOLUTE_DEVIATION_TO_SIGMA * median_absolute_deviation_deg}


def measure_residuals(evaluation, window_px):
    """Report only: the distances of the mutual nearest pairs, by position,
    up to `window_px`, on the reliable edges under their best transform."""
    tolerance_px = find_position_tolerance(evaluation.tolerances)
    out = {}
    for extractor in templates.EXTRACTORS:
        distances_per_edge = [
            distances_px for distances_px in (
                _measure_reliable_distances(evaluation, (pair_index, extractor), window_px)
                for pair_index in range(len(evaluation.pairs))) if distances_px is not None]
        distances_px = np.concatenate(distances_per_edge) if distances_per_edge else np.zeros(0)
        out[extractor] = {"window_px": window_px, "edges": len(distances_per_edge),
                          "pairs": int(len(distances_px)),
                          "within_tolerance": int((distances_px <= tolerance_px).sum()),
                          "beyond_tolerance": int((distances_px > tolerance_px).sum()),
                          "distance_px": describe_distribution(distances_px)}
    return out


def _measure_reliable_distances(evaluation, key, window_px):
    """The distances of the pairs within `window_px` of one search (pair
    index, extractor) under its best transform, or None when its edge is not
    reliable or it has no such pair."""
    reliable = _find_reliable_search(evaluation, key)
    if reliable is None:
        return None
    search, minutiae_pair = reliable
    matches = rigid.match_by_position(search["T"], minutiae_pair, window_px)
    if not len(matches):
        return None
    return _measure_match_distances(search["T"], minutiae_pair, matches)


# ------------------------------------------------------- steps 3 to 9
def evaluate(evaluation, declaration, seed):
    """Steps 3 to 9 for one chance level. Returns the per-pair records, the
    true-pair lists and the summary blocks."""
    tolerance_px = find_position_tolerance(evaluation.tolerances)
    tau_levels = list_taus(tolerance_px, declaration)
    merged = _merge_fingers(_run_fingers(evaluation, tau_levels), len(evaluation.pairs))
    for edge, other_name in draw_other_fingers(evaluation.images, merged.edges, seed):
        edge["contamination"] = _count_contamination(evaluation, (edge, other_name), tau_levels)
    map_summary = _check_map(merged, tolerance_px)
    pair_records = [_build_pair_record(evaluation, edge, merged.leave_one_out_px)
                    for edge in merged.edges]
    checks = _Checks(map_summary, merged.transitivity, [key for _, key in tau_levels])
    return pair_records, merged.true_pair_lists, _summarise(evaluation, pair_records, checks)


def list_taus(tolerance_px, declaration):
    """(tau, key) of each radius of the true pairs: the position tolerance,
    key "delta", then the radii of the sensitivity."""
    taus = [tolerance_px] + [float(tau) for tau in declaration["true_pairs"]["tau_px_sensitivity"]]
    return list(zip(taus, ["delta"] + ["%g" % tau for tau in taus[1:]]))


def _run_fingers(evaluation, tau_levels):
    """`run_finger_steps` for the pairs of each finger, in the pool."""
    fingers = {}
    for pair_index, (name_a, _) in enumerate(evaluation.pairs):
        fingers.setdefault(corpus.parse_finger(name_a), []).append(pair_index)
    _EVALUATION_JOB.clear()
    _EVALUATION_JOB.update(evaluation=evaluation, tau_levels=tau_levels, fingers=fingers)
    try:
        return list(pool.run(list(fingers), _run_finger_task, SERIAL_VARIABLE))
    finally:
        _EVALUATION_JOB.clear()


def _run_finger_task(finger):
    job = _EVALUATION_JOB
    return run_finger_steps(job["evaluation"], job["fingers"][finger], job["tau_levels"])


def run_finger_steps(evaluation, pair_indices, tau_levels):
    """Steps 3 to 8 for the pairs `pair_indices` of one finger, without the
    contamination, whose draws happen in the parent."""
    edges = [_decide_edge(evaluation, pair_index) for pair_index in pair_indices]
    nodes = sorted({name for edge in edges for name in (edge["a"], edge["b"])},
                   key=corpus.parse_impression)
    finger = _Finger(evaluation, nodes, find_position_tolerance(evaluation.tolerances))
    fitted, leave_one_out_px = _check_finger_map(finger, edges, _fit_finger_map(finger, edges))
    shares = {map_edge["k"]: compute_overlap_share(evaluation.images,
                                                   (map_edge["a"], map_edge["b"]), map_edge["T"])
              for map_edge in fitted.edges}
    for edge in edges:
        _set_provenance(finger, edge, fitted)
    true_pair_lists = _find_true_pairs(evaluation, edges, tau_levels)
    transitivity = _check_transitivity(edges, nodes, true_pair_lists)
    for edge in edges:
        edge.pop("pa", None)
        edge.pop("qb", None)
    return {"infos": {edge["k"]: edge for edge in edges}, "loo": leave_one_out_px,
            "lists": true_pair_lists, "shares": shares, "trans": transitivity}


def _decide_edge(evaluation, pair_index):
    """Steps 3 and 4 for one pair: the class of each extractor, the agreement
    of the two when both are reliable, and the status of the edge."""
    name_a, name_b = evaluation.pairs[pair_index]
    searches = collect_searches(evaluation.genuine_searches, pair_index)
    classes = classify_searches(searches, evaluation.k_min)
    edge = {"k": pair_index, "a": name_a, "b": name_b, "class": classes, "status": "weak"}
    reliable = list_reliable(classes)
    if len(reliable) == len(templates.EXTRACTORS):
        edge["agreement"] = _measure_displacement(
            searches["mindtct"]["T"], searches["iso-extract"]["T"],
            transforms.find_zone_positions(
                transforms.ImagePair(evaluation.images, name_a, name_b),
                searches["mindtct"]["T"]))
    if reliable:
        edge.update(_decide_reliable_edge(evaluation, edge, searches))
    elif "ambiguous" in classes.values():
        edge["status"] = "ambiguous"
    return edge


def _decide_reliable_edge(evaluation, edge, searches):
    """The joint fit of an edge from its reliable extractor with the larger
    N*, and its status: flagged when a strong hypothesis disagrees with it."""
    source_extractor = choose_extractor(
        list_reliable(edge["class"]),
        {extractor: searches[extractor]["n"] for extractor in templates.EXTRACTORS})
    context = PairContext(evaluation.images, (edge["a"], edge["b"]), evaluation.tolerances)
    transform, matched_points_a, matched_points_b = fit_jointly(
        context, searches[source_extractor]["T"])
    is_contradicted = any(is_disagreeing(context, hypothesis, transform)
                          for hypothesis in find_hypotheses_against(searches, evaluation.k_min))
    return {"status": "flagged" if is_contradicted else "map", "T": transform,
            "pa": matched_points_a, "qb": matched_points_b, "edge_from": source_extractor}


def _fit_finger_map(finger, edges):
    """Step 5: the map of the finger on its map edges, then on them and the
    ambiguous edges that the first map resolves."""
    map_edges = [_build_map_edge(edge) for edge in edges if edge["status"] == "map"]
    fitted = _fit_map(finger, map_edges)
    added = [_resolve_ambiguous_edge(finger.evaluation, edge, fitted) for edge in edges
             if _is_resolvable(edge, fitted)]
    if added:
        return _fit_map(finger, map_edges + added)
    return fitted


def _fit_map(finger, map_edges):
    """The map of the finger on `map_edges`."""
    return _FingerMap(*finger_map.fit(finger.nodes, map_edges, finger.tolerance_px), map_edges)


def _build_map_edge(edge):
    """The edge that the map takes from an edge with a transform."""
    return {"a": edge["a"], "b": edge["b"], "T": edge["T"], "weight": len(edge["pa"]),
            "pa": edge["pa"], "qb": edge["qb"], "k": edge["k"]}


def _is_resolvable(edge, fitted):
    """Is the edge ambiguous with both its images in one component of the map?"""
    return edge["status"] == "ambiguous" and finger_map.is_in_same_component(
        fitted.components, edge["a"], edge["b"])


def _resolve_ambiguous_edge(evaluation, edge, fitted):
    """Resolve an ambiguous edge by the strong hypothesis nearest to the map,
    fitted jointly. Returns its map edge."""
    map_transform = finger_map.compute_transform(fitted.poses, edge["a"], edge["b"])
    zone_positions = transforms.find_zone_positions(
        transforms.ImagePair(evaluation.images, edge["a"], edge["b"]), map_transform)
    candidates = [(extractor, hypothesis) for extractor in templates.EXTRACTORS
                  if edge["class"][extractor] == "ambiguous"
                  for hypothesis in find_strong_hypotheses(
                      evaluation.genuine_searches[(edge["k"], extractor)],
                      evaluation.k_min[extractor])]
    median_displacements_px = [
        np.median(rigid.measure_displacement(hypothesis, map_transform, zone_positions))
        if len(zone_positions) else np.inf for _, hypothesis in candidates]
    hypothesis_extractor, hypothesis = candidates[int(np.argmin(median_displacements_px))]
    transform, matched_points_a, matched_points_b = fit_jointly(
        PairContext(evaluation.images, (edge["a"], edge["b"]), evaluation.tolerances), hypothesis)
    edge.update(status="map (resolved)", T=transform, pa=matched_points_a,
                qb=matched_points_b, edge_from=hypothesis_extractor)
    return _build_map_edge(edge)


def _check_finger_map(finger, edges, fitted):
    """Step 6: the leave-one-out value of each map edge, on its zone. An edge
    above the tolerance, or a bridge, is disputed and leaves the map, which
    is fitted again. Returns the map and the values by pair index."""
    for map_edge in fitted.edges:
        map_edge["points"] = transforms.find_zone_positions(
            transforms.ImagePair(finger.evaluation.images, map_edge["a"], map_edge["b"]),
            map_edge["T"])
    first_leave_one_out_px = finger_map.leave_one_out(finger.nodes, fitted.edges,
                                                      finger.tolerance_px)
    kept = _dispute_edges(edges, zip(fitted.edges, first_leave_one_out_px), finger.tolerance_px)
    if len(kept) == len(fitted.edges):
        return fitted, dict(zip([map_edge["k"] for map_edge in fitted.edges],
                                first_leave_one_out_px))
    fitted = _fit_map(finger, kept)
    return fitted, dict(zip([map_edge["k"] for map_edge in kept],
                            finger_map.leave_one_out(finger.nodes, kept, finger.tolerance_px)))


def _dispute_edges(edges, checked, tolerance_px):
    """Mark disputed each edge whose leave-one-out value is None or above the
    tolerance. Returns the map edges that stay."""
    by_pair_index = {edge["k"]: edge for edge in edges}
    kept = []
    for map_edge, leave_one_out_px in checked:
        if leave_one_out_px is None or leave_one_out_px > tolerance_px:
            by_pair_index[map_edge["k"]].update(status="disputed",
                                                disputed_leave_one_out_px=leave_one_out_px)
        else:
            kept.append(map_edge)
    return kept


def _set_provenance(finger, edge, fitted):
    """Step 7: the provenance of one edge and its ground-truth transform."""
    name_a, name_b = edge["a"], edge["b"]
    if not finger_map.is_in_same_component(fitted.components, name_a, name_b):
        edge.update(provenance=None, reason="not in one component")
        return
    map_transform = finger_map.compute_transform(fitted.poses, name_a, name_b)
    edge["map_transform"] = map_transform
    if edge["status"].startswith("map"):
        edge["edge_vs_map"] = _measure_displacement(
            edge["T"], map_transform, transforms.find_zone_positions(
                transforms.ImagePair(finger.evaluation.images, name_a, name_b), edge["T"]))
        context = PairContext(finger.evaluation.images, (name_a, name_b),
                              finger.evaluation.tolerances)
        if not is_disagreeing(context, map_transform, edge["T"]):
            edge.update(provenance="direct", T_gt=edge["T"], reason=None)
            return
        edge["reason"] = "disagrees with the map"
    else:
        edge["reason"] = edge["status"]
    edge.update(provenance="map-only", T_gt=map_transform)


def _find_true_pairs(evaluation, edges, tau_levels):
    """Step 8: the true pairs of each edge with a ground truth at each tau,
    its overlap share and its centroid drift. Returns the lists of the true
    pairs by pair index."""
    true_pair_lists = {}
    for edge in edges:
        edge["true_pairs"] = {extractor: {} for extractor in templates.EXTRACTORS}
        if edge["provenance"] is None:
            continue
        true_pair_lists[edge["k"]] = _match_true_pairs(evaluation, edge, tau_levels)
        edge["overlap_share"] = compute_overlap_share(evaluation.images, (edge["a"], edge["b"]),
                                                      edge["T_gt"])
        edge["centroid_drift_px"] = _measure_centroid_drift(evaluation.images, edge)
    return true_pair_lists


def _match_true_pairs(evaluation, edge, tau_levels):
    """The true pairs of one edge under its ground-truth transform: their
    count into `edge["true_pairs"]`, and their lists, returned, by extractor
    and tau key."""
    lists = {extractor: {} for extractor in templates.EXTRACTORS}
    for extractor in templates.EXTRACTORS:
        typed_a = find_typed_minutiae(evaluation.images, edge["a"], extractor)
        typed_b = find_typed_minutiae(evaluation.images, edge["b"], extractor)
        tolerance_deg = transforms.build_tolerances(evaluation.tolerances)[extractor][1]
        for tau, key in tau_levels:
            matches = find_true_matches(TruePairRule(edge["T_gt"], tau, tolerance_deg),
                                        typed_a, typed_b)
            edge["true_pairs"][extractor][key] = int(len(matches))
            lists[extractor][key] = matches.tolist()
    return lists


def _measure_centroid_drift(images, edge):
    """For each extractor: the distance between the moved centroid of the
    minutiae of a and the centroid of those of b."""
    transform = edge["T_gt"]
    return {extractor: float(np.hypot(
        *(rigid.apply_transform(transform,
                                images[edge["a"]][extractor]["all"].positions.mean(0)[None])[0]
          - images[edge["b"]][extractor]["all"].positions.mean(0))))
            for extractor in templates.EXTRACTORS}


def _check_transitivity(edges, nodes, true_pair_lists):
    """Step 8: for every three nodes u < v < w with a ground truth on the
    three edges, each chain i -> j -> k of u-v and v-w at delta, and whether
    u-w pairs i with k: a miss when it pairs i with none, an error when with
    another."""
    links = _TrueLinks({(edge["a"], edge["b"]): edge for edge in edges if edge["provenance"]},
                       true_pair_lists)
    transitivity = _build_empty_transitivity()
    for triple in itertools.combinations(nodes, 3):
        _count_triple(transitivity, links, triple)
    return transitivity


def _build_empty_transitivity():
    """Zero counts of the transitivity check, by extractor and group."""
    return {extractor: {"all direct": {"chains": 0, "errors": 0, "misses": 0},
                        "any map-only": {"chains": 0, "errors": 0, "misses": 0}}
            for extractor in templates.EXTRACTORS}


def _count_triple(transitivity, links, triple):
    """Count the chains of three nodes u < v < w, for each extractor."""
    node_u, node_v, node_w = triple
    pairs = ((node_u, node_v), (node_v, node_w), (node_u, node_w))
    for extractor in templates.EXTRACTORS:
        partners = [_find_partners(links, pair, extractor) for pair in pairs]
        if any(pair_partners is None for pair_partners in partners):
            continue
        group = ("all direct" if all(_find_provenance(links, pair) == "direct" for pair in pairs)
                 else "any map-only")
        _count_chains(transitivity[extractor][group], partners)


def _find_partners(links, pair, extractor):
    """{i: j}, the true pairs at delta of a pair in its own order, or None
    when it has no ground truth."""
    name_a, name_b = pair
    if (name_a, name_b) in links.by_pair:
        return {i: j for i, j in
                links.lists[links.by_pair[(name_a, name_b)]["k"]][extractor]["delta"]}
    if (name_b, name_a) in links.by_pair:
        return {j: i for i, j in
                links.lists[links.by_pair[(name_b, name_a)]["k"]][extractor]["delta"]}
    return None


def _find_provenance(links, pair):
    """The provenance of a pair with a ground truth, in either order."""
    name_a, name_b = pair
    edge = links.by_pair.get((name_a, name_b)) or links.by_pair.get((name_b, name_a))
    return edge["provenance"]


def _count_chains(cell, partners):
    """Count the chains i -> j -> k through u-v and v-w, and the misses and
    the errors of u-w."""
    partners_uv, partners_vw, partners_uw = partners
    for i, j in partners_uv.items():
        if j not in partners_vw:
            continue
        cell["chains"] += 1
        failure = _check_chain(partners_uw, i, partners_vw[j])
        if failure:
            cell[failure] += 1


def _check_chain(partners_uw, i, k):
    """"misses" when u-w pairs i with no minutia, "errors" when with another
    than k, else None."""
    if i not in partners_uw:
        return "misses"
    return "errors" if partners_uw[i] != k else None


def _merge_fingers(finger_outputs, n_pairs):
    """The outputs of every finger, merged; the edges in pair order."""
    edges_by_pair_index, leave_one_out_px, true_pair_lists, shares = {}, {}, {}, {}
    transitivity = _build_empty_transitivity()
    for finger_output in finger_outputs:
        edges_by_pair_index.update(finger_output["infos"])
        leave_one_out_px.update(finger_output["loo"])
        true_pair_lists.update(finger_output["lists"])
        shares.update(finger_output["shares"])
        _add_transitivity(transitivity, finger_output["trans"])
    edges = [edges_by_pair_index[pair_index] for pair_index in range(n_pairs)]
    return _Merged(edges, leave_one_out_px, true_pair_lists, shares, transitivity)


def _add_transitivity(total, transitivity):
    """Add the transitivity counts of one finger to `total`."""
    for extractor in templates.EXTRACTORS:
        for group, cell in transitivity[extractor].items():
            _add_counts(total[extractor][group], cell)


def _add_counts(total_cell, cell):
    for key, value in cell.items():
        total_cell[key] += value


def draw_other_fingers(images, pair_records, seed):
    """For each pair record with a ground truth, in order: the record and an
    image of another finger, drawn with the generator of the contamination."""
    random_generator = np.random.default_rng([seed, CONTAMINATION_STREAM])
    names = sorted(images)
    drawn = []
    for pair_record in pair_records:
        if not pair_record["provenance"]:
            continue
        other_names = [name for name in names
                       if corpus.parse_finger(name) != corpus.parse_finger(pair_record["a"])]
        drawn.append((pair_record,
                      other_names[int(random_generator.integers(len(other_names)))]))
    return drawn


def _count_contamination(evaluation, drawn, tau_levels):
    """Step 8, contamination: for an edge and an image of another finger,
    the true pairs of that image with b under the ground truth of the edge,
    within the foreground of b, by extractor and tau key."""
    edge, other_name = drawn
    images, transform = evaluation.images, edge["T_gt"]
    contamination = {extractor: {} for extractor in templates.EXTRACTORS}
    for extractor in templates.EXTRACTORS:
        minutiae_other = images[other_name][extractor]["all"]
        is_inside = templates.is_in_foreground(
            images[edge["b"]], rigid.apply_transform(transform, minutiae_other.positions))
        typed_other = TypedMinutiae(rigid.select(minutiae_other, is_inside),
                                    [find_kinds(images, other_name, extractor)[i]
                                     for i in np.nonzero(is_inside)[0]])
        typed_b = find_typed_minutiae(images, edge["b"], extractor)
        tolerance_deg = transforms.build_tolerances(evaluation.tolerances)[extractor][1]
        for tau, key in tau_levels:
            contamination[extractor][key] = int(len(find_true_matches(
                TruePairRule(transform, tau, tolerance_deg), typed_other, typed_b)))
    return contamination


def _check_map(merged, tolerance_px):
    """Step 6, the pass rule over all fingers: the 95th percentile of the
    leave-one-out values, of all edges and of the half with the smaller
    overlap, is at most the tolerance. Returns the map block of the summary."""
    edges, leave_one_out_px = merged.edges, merged.leave_one_out_px
    with_leave_one_out = [edge for edge in edges if leave_one_out_px.get(edge["k"]) is not None]
    by_share = sorted(with_leave_one_out, key=lambda edge: (merged.shares[edge["k"]], edge["k"]))
    small = by_share[:max(1, len(by_share) // 2)] if by_share else []
    percentile_95_all_px = _compute_percentile_95(
        [leave_one_out_px[edge["k"]] for edge in with_leave_one_out])
    percentile_95_small_px = _compute_percentile_95(
        [leave_one_out_px[edge["k"]] for edge in small])
    return {
        "leave_one_out_px": describe_distribution([leave_one_out_px.get(edge["k"])
                                                   for edge in edges]),
        "p95_all_px": percentile_95_all_px,
        "p95_smaller_overlap_half_px": percentile_95_small_px,
        "edges_with_a_value": len(with_leave_one_out),
        "bridges": sum(1 for edge in edges if edge["k"] in leave_one_out_px
                       and leave_one_out_px[edge["k"]] is None),
        "passes": _is_below_tolerance((percentile_95_all_px, percentile_95_small_px),
                                      tolerance_px)}


def _compute_percentile_95(values):
    return float(np.percentile(values, PASS_PERCENTILE)) if values else None


def _is_below_tolerance(percentiles_px, tolerance_px):
    """Are both percentiles known and at most the tolerance?"""
    percentile_95_all_px, percentile_95_small_px = percentiles_px
    return (percentile_95_all_px is not None and percentile_95_small_px is not None
            and percentile_95_all_px <= tolerance_px
            and percentile_95_small_px <= tolerance_px)


def _build_pair_record(evaluation, edge, leave_one_out_px):
    """Step 9: the record of one pair."""
    searches = collect_searches(evaluation.genuine_searches, edge["k"])
    return {
        "a": edge["a"], "b": edge["b"], "edge_status": edge["status"],
        "provenance": edge["provenance"], "reason": edge.get("reason"),
        "transform": edge.get("T_gt"), "edge_from": edge.get("edge_from"),
        "map_transform": edge.get("map_transform"),
        "disputed_leave_one_out_px": edge.get("disputed_leave_one_out_px"), "per_extractor": {
            extractor: _describe_search(searches[extractor], edge, extractor)
            for extractor in templates.EXTRACTORS}, "overlap_share": edge.get("overlap_share"),
        "leave_one_out_px": leave_one_out_px.get(edge["k"]),
        "agreement": edge.get("agreement"), "edge_vs_map": edge.get("edge_vs_map"),
        "contamination": edge.get("contamination")}


def _describe_search(search, edge, extractor):
    """The entry of one extractor in the record of a pair."""
    return {"best_transform": search["T"],
            "n_star": search["n"], "n2": search["n2"],
            "margin": search["n"] - search["n2"],
            "rms_px": search["rms"],
            "class": edge["class"][extractor],
            "true_pairs": edge["true_pairs"][extractor],
            "centroid_drift_px": edge.get("centroid_drift_px", {}).get(extractor)}


def _summarise(evaluation, pair_records, checks):
    """The summary blocks of one chance level."""
    with_ground_truth = [pair_record for pair_record in pair_records if pair_record["provenance"]]
    return {
        "k_min": evaluation.k_min,
        "edge_status": _count_by("edge_status", pair_records),
        "classes": _count_classes(pair_records),
        "provenance": _count_by("provenance", pair_records),
        "reason_for_map_only": _count_by("reason", [pair_record for pair_record in pair_records
                                                    if pair_record["provenance"] == "map-only"]),
        "map": checks.map_summary,
        "eligible_by_the_map_rule": _describe_eligible(with_ground_truth,
                                                       checks.map_summary["passes"]),
        "distributions": _describe_distributions(pair_records, with_ground_truth),
        "true_pairs": _describe_by_tau(_describe_true_pairs, with_ground_truth, checks.tau_keys),
        "contamination": _describe_by_tau(_compute_contamination_share, with_ground_truth,
                                          checks.tau_keys),
        "transitivity_at_delta": checks.transitivity,
    }


def _describe_by_tau(describe, pair_records, tau_keys):
    """`describe(pair_records, extractor, key)` by extractor and tau key."""
    return {extractor: {key: describe(pair_records, extractor, key) for key in tau_keys}
            for extractor in templates.EXTRACTORS}


def _count_by(key, pair_records):
    """The number of records for each value of `key`, by value as text."""
    counts = {}
    for pair_record in pair_records:
        counts[str(pair_record[key])] = counts.get(str(pair_record[key]), 0) + 1
    return dict(sorted(counts.items()))


def _count_classes(pair_records):
    """The number of pairs in each class, by extractor."""
    return {
        extractor: {
            class_name: sum(pair_record["per_extractor"][extractor]["class"] == class_name
                            for pair_record in pair_records)
            for class_name in CLASSES}
        for extractor in templates.EXTRACTORS}


def _describe_eligible(with_ground_truth, has_passed):
    """The pairs that the map rule leaves: all pairs with a ground truth when
    the map passes, the direct pairs otherwise."""
    eligible = with_ground_truth if has_passed else [
        pair_record for pair_record in with_ground_truth if pair_record["provenance"] == "direct"]
    return {"rule": (("every pair with a ground truth" if has_passed else "direct pairs only")
                     + "; before the stability classification"),
            "pairs": len(eligible)}


def _describe_distributions(pair_records, with_ground_truth):
    """The distributions block of the summary."""
    return {
        "n_star": _describe_per_extractor(pair_records, "n_star"),
        "margin": _describe_per_extractor(pair_records, "margin"),
        "rms_px": _describe_per_extractor(pair_records, "rms_px"),
        "agreement_median_px": _describe_statistic(pair_records, "agreement", "median"),
        "agreement_p90_px": _describe_statistic(pair_records, "agreement", "p90"),
        "edge_vs_map_median_px": _describe_statistic(pair_records, "edge_vs_map", "median"),
        "edge_vs_map_p90_px": _describe_statistic(pair_records, "edge_vs_map", "p90"),
        "overlap_share": {
            provenance: describe_distribution(
                pair_record["overlap_share"] for pair_record in with_ground_truth
                if pair_record["provenance"] == provenance)
            for provenance in PROVENANCES},
        "centroid_drift_px": _describe_per_extractor(with_ground_truth, "centroid_drift_px")}


def _describe_per_extractor(pair_records, field):
    """The distribution of one field of the extractor entries, by extractor."""
    return {extractor: describe_distribution(
        pair_record["per_extractor"][extractor][field] for pair_record in pair_records)
            for extractor in templates.EXTRACTORS}


def _describe_statistic(pair_records, field, statistic):
    """The distribution of one statistic of a displacement block."""
    return describe_distribution(
        (pair_record[field] or {}).get(statistic) for pair_record in pair_records)


def _describe_true_pairs(pair_records, extractor, key):
    """The distribution of the true-pair counts at one tau, over all pairs
    and by provenance."""
    return {"all": _describe_true_pair_counts(pair_records, extractor, key),
            "direct": _describe_true_pair_counts(
                [pair_record for pair_record in pair_records
                 if pair_record["provenance"] == "direct"], extractor, key),
            "map-only": _describe_true_pair_counts(
                [pair_record for pair_record in pair_records
                 if pair_record["provenance"] == "map-only"], extractor, key)}


def _describe_true_pair_counts(pair_records, extractor, key):
    return describe_distribution(pair_record["per_extractor"][extractor]["true_pairs"][key]
                                 for pair_record in pair_records)


def _compute_contamination_share(pair_records, extractor, key):
    """The mean chance count over the mean true count at one tau."""
    chance_counts = [pair_record["contamination"][extractor][key] for pair_record in pair_records]
    true_counts = [pair_record["per_extractor"][extractor]["true_pairs"][key]
                   for pair_record in pair_records]
    if not true_counts or not np.mean(true_counts):
        return {"pairs": len(true_counts)}
    return {"pairs": len(true_counts), "mean_chance": float(np.mean(chance_counts)),
            "mean_true": float(np.mean(true_counts)),
            "share": float(np.mean(chance_counts) / np.mean(true_counts))}


# ------------------------------------------------------------- the searches
def search_all(images, pairs, tolerances):
    """`alignment.search` for every pair and extractor, keyed (pair index,
    extractor), with no candidate hypotheses kept."""
    return _run_searches(images, pairs, (tolerances, 0, _search_one))


def search_all_with_candidates(images, pairs, tolerances):
    """`search_all`, with `alignment.N_CANDIDATES` candidate hypotheses kept."""
    return _run_searches(images, pairs, (tolerances, alignment.N_CANDIDATES, _search_one))


def count_all(images, pairs, tolerances):
    """The count n of `alignment.search` for every pair and extractor, keyed
    as by `search_all`."""
    return _run_searches(images, pairs, (tolerances, 0, _count_one))


def _run_searches(images, pairs, job):
    """Run the search function of `job` on every pair and extractor in the
    pool. `job`: the tolerances, the candidates kept, the function."""
    tolerances, keep, function = job
    _JOB.clear()
    _JOB.update(images=images, pairs=pairs, tol=transforms.build_tolerances(tolerances), keep=keep)
    tasks = list_search_keys(pairs)
    try:
        return dict(zip(tasks, pool.run(tasks, function, SERIAL_VARIABLE)))
    finally:
        _JOB.clear()


def list_search_keys(pairs):
    """(pair index, extractor) of every search of `pairs`, pair by pair."""
    return [(pair_index, extractor) for pair_index in range(len(pairs))
            for extractor in templates.EXTRACTORS]


def _search_one(task):
    pair_index, extractor = task
    name_a, name_b = _JOB["pairs"][pair_index]
    return alignment.search(alignment.Problem(_JOB["images"][name_a][extractor]["align"],
                                              _JOB["images"][name_b][extractor]["align"],
                                              *_JOB["tol"][extractor]),
                            n_candidates=_JOB["keep"])


def _count_one(task):
    return {"n": _search_one(task)["n"]}


def collect_searches(genuine_searches, pair_index):
    """The searches of one pair, by extractor."""
    return {extractor: genuine_searches[(pair_index, extractor)]
            for extractor in templates.EXTRACTORS}


def classify_searches(searches, k_min):
    """The class of the edge of each search, by extractor."""
    return {extractor: alignment.classify_edge(searches[extractor]["n"],
                                               searches[extractor]["n2"], k_min[extractor])
            for extractor in templates.EXTRACTORS}


def list_reliable(classes):
    """The extractors whose class is reliable."""
    return [extractor for extractor in templates.EXTRACTORS if classes[extractor] == "reliable"]


def choose_extractor(extractors, counts):
    """The extractor of `extractors` with the largest count; a tie takes the
    first in `templates.EXTRACTORS`."""
    return max(extractors, key=lambda extractor: (
        counts[extractor], -templates.EXTRACTORS.index(extractor)))


def find_hypotheses_against(searches, k_min):
    """The strong hypotheses of the searches of both extractors."""
    return [hypothesis for extractor in templates.EXTRACTORS
            for hypothesis in find_strong_hypotheses(searches[extractor], k_min[extractor])]


def find_strong_hypotheses(search, k_min):
    """The hypotheses of one search that reach k: the best, then the
    distinct ones."""
    if search["n"] < k_min:
        return []
    return ([search["T"]]
            + [candidate["T"] for candidate in alignment.choose_distinct(search, k_min)])


# ------------------------------------------------------- the pair measures
def find_position_tolerance(tolerances):
    """The position tolerance, one value for both extractors."""
    tolerances_px = {tolerance_px
                     for tolerance_px, _ in transforms.build_tolerances(tolerances).values()}
    if len(tolerances_px) != 1:
        raise ValueError("the position tolerance differs between extractors")
    return tolerances_px.pop()


def compute_overlap_share(images, pair, transform):
    """The share of the foreground blocks of a that land in the foreground of
    b under the transform."""
    name_a, name_b = pair
    points = templates.compute_foreground_points(images[name_a])
    if not len(points):
        return 0.0
    return float(templates.is_in_foreground(images[name_b],
                                            rigid.apply_transform(transform, points)).mean())


def _measure_displacement(transform_1, transform_2, points):
    """The median and the 90th percentile of the displacement between two
    transforms on `points`, or None without points."""
    displacements_px = rigid.measure_displacement(transform_1, transform_2, points)
    if not len(displacements_px):
        return None
    return {"median": float(np.median(displacements_px)),
            "p90": float(np.percentile(displacements_px, DISPLACEMENT_PERCENTILE))}


def fit_jointly(context, start_transform):
    """One least-squares fit on the matches of both extractors under T0, and
    the matched points under the fitted transform."""
    matched_points_a, matched_points_b = _match_both(context, start_transform)
    transform = rigid.fit_transform(matched_points_a, matched_points_b) or tuple(start_transform)
    matched_points_a, matched_points_b = _match_both(context, transform)
    return transform, matched_points_a, matched_points_b


def _match_both(context, transform):
    """The matched points of a and of b under the transform, both extractors
    stacked."""
    images, (name_a, name_b) = context.images, context.pair
    tolerances = transforms.build_tolerances(context.tolerances)
    match_sets = {
        extractor: rigid.match(transform, (images[name_a][extractor]["align"],
                                           images[name_b][extractor]["align"]),
                               tolerances[extractor])
        for extractor in templates.EXTRACTORS}
    matched_points_a = np.vstack(
        [images[name_a][extractor]["align"].positions[match_sets[extractor][:, 0]]
         for extractor in templates.EXTRACTORS])
    matched_points_b = np.vstack(
        [images[name_b][extractor]["align"].positions[match_sets[extractor][:, 1]]
         for extractor in templates.EXTRACTORS])
    return matched_points_a, matched_points_b


def is_disagreeing(context, transform_2, transform_1):
    """Step 3: `transform_1` and `transform_2` disagree when the median
    displacement between them on the zone minutiae is above the position
    tolerance, from the zone of either transform."""
    limit_px = find_position_tolerance(context.tolerances)
    for transform in (transform_1, transform_2):
        zone_positions = transforms.find_zone_positions(
            transforms.ImagePair(context.images, *context.pair), transform)
        if len(zone_positions) and float(np.median(
                rigid.measure_displacement(transform_1, transform_2, zone_positions))) > limit_px:
            return True
    return False


def find_typed_minutiae(images, name, extractor):
    """All the minutiae of one image and their types."""
    return TypedMinutiae(images[name][extractor]["all"], find_kinds(images, name, extractor))


def find_kinds(images, name, extractor):
    """The types of the minutiae of one image; made-up inputs without types
    count as typed."""
    got = images[name][extractor].get("kind")
    return got if got is not None else ["ending"] * len(images[name][extractor]["all"].positions)


def find_true_matches(rule, typed_a, typed_b):
    """Step 8: the true pairs under the transform T of the rule. The pairs
    inside `tau` by position whose residual angle is inside `tolerance_deg`,
    with no half turn; a pair with a minutia without a type needs the
    position only. Of these, the mutual nearest neighbours by position; a
    tie takes the lower index."""
    (minutiae_a, kinds_a), (minutiae_b, kinds_b) = typed_a, typed_b
    if not len(minutiae_a.positions) or not len(minutiae_b.positions):
        return np.zeros((0, 2), int)
    moved_positions_a = rigid.apply_transform(rule.transform, minutiae_a.positions)
    distances_px = np.hypot(moved_positions_a[:, None, 0] - minutiae_b.positions[None, :, 0],
                            moved_positions_a[:, None, 1] - minutiae_b.positions[None, :, 1])
    is_angle_inside = np.abs(
        rigid.wrap_angle(minutiae_b.directions[None, :] - minutiae_a.directions[:, None]
                         - rule.transform[0])) <= rule.tolerance_deg
    is_exempt = _find_untyped_pairs(kinds_a, kinds_b)
    inside_distances_px = np.where((distances_px <= rule.tau) & (is_angle_inside | is_exempt),
                                   distances_px, np.inf)
    return _find_mutual_nearest(inside_distances_px)


def _find_untyped_pairs(kinds_a, kinds_b):
    """For each pair (i, j): has minutia i or minutia j no type?"""
    is_typed_a = np.array([kind in templates.TYPED for kind in kinds_a], bool).reshape(-1)
    is_typed_b = np.array([kind in templates.TYPED for kind in kinds_b], bool).reshape(-1)
    return ~is_typed_a[:, None] | ~is_typed_b[None, :]


def _find_mutual_nearest(inside_distances_px):
    """The rows (i, j) of the mutual nearest neighbours at a finite distance."""
    nearest_j, nearest_i = inside_distances_px.argmin(1), inside_distances_px.argmin(0)
    all_i = np.arange(len(inside_distances_px))
    is_mutual = (np.isfinite(inside_distances_px[all_i, nearest_j])
                 & (nearest_i[nearest_j] == all_i))
    i = np.nonzero(is_mutual)[0]
    return np.stack([i, nearest_j[i]], 1)


def describe_distribution(values):
    """The count, the percentiles of `DISTRIBUTION_PERCENTILES` and the mean
    of the values that are not None."""
    known = np.asarray([value for value in values if value is not None], float)
    if not len(known):
        return {"n": 0}
    percentiles = np.percentile(known, [percentile for _, percentile in DISTRIBUTION_PERCENTILES])
    summary = {"n": int(len(known))}
    summary.update((name, float(value))
                   for (name, _), value in zip(DISTRIBUTION_PERCENTILES, percentiles))
    summary["mean"] = float(known.mean())
    return summary
