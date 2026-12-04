"""Step 1 of `experiments/REFERENCES-DB1A.toml`: Jiang-Yau and Hough on one
subset, against the descriptor variants that runs 1 and 2 recorded.

On fvc2002/DB1_B it is the check that the declaration asks for before it is
signed: its comparisons give the direction of each prediction, by the rule
of the earlier runs (`stats.find_side_of_zero`). On fvc2002/DB1_A it runs once,
after approval, from a clean tree, and checks the predictions that the
committed DB1_B record holds.

- Ranking: Jiang-Yau hit@1, hit@5 and hit@20 against chance, and paired
  differences with each comparator, whose ranks are read from the recorded
  genuine.csv.gz of runs 1 and 2.
- E4: the exhaustive search, Jiang-Yau and the manuscript filter at each K
  of the declaration, Hough at each K of its peaks; the success of each.
- Times: one pass after all other work, in this process, one warm-up pair.
  The cascade of `experiments/CASCADE-DB1A.toml` and the time comparisons
  rest on these times, so they go to `times`, outside `result`.

Outputs: `derived/recs/references-step1/<subset>/` and
`runs/<date>-<subset>-references-step1-<rev7>/results.json`.
"""
import logging
import os
import time
from typing import NamedTuple

import numpy as np

from implementation.alignment import alignment, cascades, prefilter
from implementation.common import corpus, declarations, pool, runfiles, stats
from implementation.descriptor import descriptor, filters
from implementation.extraction import extraction, templates
from implementation.references import references
from implementation.studies.references import references_run

logger = logging.getLogger(__name__)


class DeclaredSources(NamedTuple):
    """The declaration of step 1 and the roots that its [sources] resolve
    against."""
    declaration: dict
    repo_root: str
    derived_root: str

    def read(self, name):
        """The JSON source `name` of the declaration."""
        return declarations.read_source(
            self.declaration, declarations.Roots(self.repo_root, self.derived_root), name)


class Step1Inputs(NamedTuple):
    """What step 1 reads: the subset, the loaded subset, the seed and the
    bootstrap, k_min of E0, the context of the filters, and the ranks of the
    comparators."""
    subset_id: str
    loaded_subset: dict
    seed: int
    bootstrap: stats.FingerBootstrap
    k_min: dict
    context: dict
    comparator_rows: dict


class Measurements(NamedTuple):
    """The rank rows, the E4 rows and the times of every main-set pair."""
    ranks: list
    rows: list
    times: list


class TimedRows(NamedTuple):
    """The cascade rows of each stage, and the times of each pair."""
    stage_rows: list
    times: list


class FilterInputs(NamedTuple):
    """What the filters of step 1 work on: a PairView and the map of each
    full list into its alignment set."""
    view: references_run.PairView
    alignment_map_a: np.ndarray
    alignment_map_b: np.ndarray


class Step1Report(NamedTuple):
    """A finished run of step 1: its ReferencesReport and its times block."""
    report: references_run.ReferencesReport
    timing: dict


DECLARATION = "experiments/REFERENCES-DB1A.toml"
MODULES = ("implementation/references/references.py",
           "implementation/studies/references/references_step1.py")
TRACKED = "fvc2002/DB1_A"
CHECK = "fvc2002/DB1_B"
# the comparator -> (its run, its method in genuine.csv.gz)
COMPARATORS = (("manuscript", "run1", "square, from_x_axis"),
               ("tuned_model", "run2", "square, from_x_axis"),
               ("A3", "run2", "square, from_minutia_direction"),
               ("baseline", "run2", "baseline"))
# run -> (its key in [sources] for the subset, the directory of its files under derived/recs)
RUNS = {"fvc2002/DB1_A": {"run1": ("run1_DB1_A", "e2e3"), "run2": ("run2_DB1_A", "tuned")},
        "fvc2002/DB1_B": {"run1": ("run1_DB1_B", "e2e3-check"),
                          "run2": ("run2_DB1_B", "tuned")}}
FILTERS = ("jiang_yau", "hough", "manuscript")
RANK_FIELDS = ("pair", "a", "b", "finger", "extractor", "n_a", "n_b", "G", "rank")
E4_FIELDS = ("pair", "a", "b", "finger", "extractor", "filter", "list", "candidates",
             "skipped", "n", "success", "apart_px")
TIME_FIELDS = ("pair", "extractor", "filter", "list", "filter_ns", "verify_ns", "total_ns")
KERNELS = ("references_kernel", "descriptor_kernel", "prefilter_kernel")
_JOB = {}
N_MISSING_EXAMPLES = 3       # missing ranks named in the error
LOG_EVERY_PAIRS = 500
J1_RANK_CUTOFF = 20
J2_RANK_CUTOFF = 1
J3_RANK_CUTOFF = 20
OUTCOME_TIME_INDEX = 3       # the total time in the tuple of `cascades.compute_outcome`
# the stages of J4 and H1: Jiang-Yau and the manuscript at K = 20, Hough with the top peak
TIMED_STAGES = (("jiang_yau", "20"), ("manuscript", "20"), ("hough", "1"))


# ------------------------------------------------------------ run
def run(repo_root, derived_root, subset_id):
    """Step 1 on one subset: on fvc2002/DB1_B the check, on fvc2002/DB1_A
    the declared run, which checks the predictions of the check."""
    started = time.time()
    if subset_id not in (TRACKED, CHECK):
        raise ValueError("step 1 runs on %s and %s only" % (CHECK, TRACKED))
    declared_sources, declaration_file, sources = _read_declaration(repo_root, derived_root,
                                                                    subset_id)
    inputs = _read_inputs(declared_sources, subset_id)
    measurements = _measure(inputs)
    result, timing = _build_blocks(declared_sources, inputs, measurements)
    code, is_provisional = _read_code(repo_root, inputs.loaded_subset)
    output = runfiles.open_output(derived_root, "references-step1", subset_id)
    result["files_sha256"], timing["files_sha256"] = _write_files(output, measurements)
    report = references_run.ReferencesReport(
        subset_id, "reference methods, step 1", _label_protocol(subset_id), declaration_file,
        inputs.loaded_subset, sources, inputs.seed, result, started, code, is_provisional)
    return _publish(repo_root, output, Step1Report(report, timing))


def _read_declaration(repo_root, derived_root, subset_id):
    """The DeclaredSources of step 1, the declaration file, and the digests
    of the sources it names; on DB1_A the declaration must be approved and
    the tree clean."""
    read_declaration = (declarations.read if subset_id == TRACKED
                        else declarations.read_without_approval)
    declaration, declaration_file = read_declaration(repo_root, DECLARATION)
    sources = declarations.check_sources(declaration, declarations.Roots(repo_root, derived_root),
                                         _list_source_names(subset_id))
    if subset_id == TRACKED:
        _check_clean_tree(subset_id)
    return DeclaredSources(declaration, repo_root, derived_root), declaration_file, sources


def _list_source_names(subset_id):
    source_names = ["definitions", "step0", "levels_record"] + [
        source_key for source_key, _ in RUNS[subset_id].values()]
    return source_names + (["check_DB1_B"] if subset_id == TRACKED else [])


def _check_clean_tree(subset_id):
    code, _ = extraction.read_provenance()
    if code["dirty"] is not False:
        raise ValueError("step 1 on %s runs from a clean tree" % subset_id)


def _label_protocol(subset_id):
    return "REFERENCES-DB1A, step 1" + ("" if subset_id == TRACKED else ", check")


# ------------------------------------------------------------ settings
def _read_inputs(declared_sources, subset_id):
    """The Step1Inputs of one subset."""
    settings = read_settings(declared_sources)
    loaded_subset = templates.load_subset(
        declarations.Roots(declared_sources.repo_root, declared_sources.derived_root), subset_id,
        declared_sources.declaration)
    statistics = declared_sources.declaration["statistics"]
    e0_record = loaded_subset["e0"]["record"]
    return Step1Inputs(subset_id, loaded_subset, statistics["seed"],
                       stats.draw_bootstrap(stats.read_bootstrap_stream(statistics),
                                            loaded_subset["fingers"]),
                       read_e0_k_min(e0_record),
                       _make_context(declared_sources, settings, e0_record),
                       read_comparator_ranks(declared_sources, subset_id, loaded_subset["main"]))


def read_settings(declared_sources):
    """c and m of the committed step 0 record, checked against [methods]."""
    step0_record = declared_sources.read("step0")
    if step0_record["provisional"] or step0_record["dirty"]:
        raise ValueError("the step 0 record is provisional or from a dirty tree")
    chosen = step0_record["result"]["chosen"]
    angle_weight_factor, bin_factor = float(chosen["c"]["c"]), float(chosen["m"]["m"])
    methods = declared_sources.declaration["methods"]
    declared = (float(methods["jiang_yau"]["c"]), float(methods["hough"]["m"]))
    if (angle_weight_factor, bin_factor) != declared:
        raise ValueError("step 0 chose c = %g and m = %g; [methods] says %s"
                         % (angle_weight_factor, bin_factor, declared))
    return angle_weight_factor, bin_factor


def read_e0_k_min(e0_record):
    result = e0_record["result"]
    key = "k=%g alpha=%g" % (result["k"], result["alpha"])
    return {extractor: int(result["grid"][key]["k_min"][extractor])
            for extractor in templates.EXTRACTORS}


def _make_context(declared_sources, settings, e0_record):
    """The context of the filters: c, m, the levels, the E0 tolerances, the
    manuscript setting, the K of the declaration and the K of Hough."""
    declaration = declared_sources.declaration
    angle_weight_factor, bin_factor = settings
    return {"c": angle_weight_factor, "m": bin_factor,
            "levels": declared_sources.read("levels_record")["levels"],
            "tol": read_e0_tolerances(e0_record), "manuscript": tuple(
                float(value) for value in declaration["methods"]["manuscript_setting"]),
            "k_list": prefilter.parse_k_values({"K": declaration["step1"]["K"]}),
            "hough_k": [int(list_length) for list_length in declaration["step1"]["hough_K"]]}


def read_e0_tolerances(e0_record):
    tolerance = e0_record["result"]["tolerance"]
    return {extractor: (float(tolerance[extractor]["position_px"]), float(
        tolerance[extractor]["direction_deg"])) for extractor in templates.EXTRACTORS}


def read_comparator_ranks(declared_sources, subset_id, main):
    """{(name, pair, extractor): row} of the comparators, from the recorded
    genuine.csv.gz of runs 1 and 2: main set, tau delta, no oracle."""
    main_pairs = set(main)
    out = {}
    for run_name, run_source in RUNS[subset_id].items():
        rows = _read_genuine_rows(declared_sources, subset_id, run_source)
        out.update(_select_comparator_rows(rows, run_name, main_pairs))
    missing = [(comparator, pair_index, extractor) for comparator, _, _ in COMPARATORS
               for pair_index in main for extractor in templates.EXTRACTORS
               if (comparator, pair_index, extractor) not in out]
    if missing:
        raise ValueError("the recorded ranks lack %d rows, for example %s"
                         % (len(missing), missing[:N_MISSING_EXAMPLES]))
    return out


def _read_genuine_rows(declared_sources, subset_id, run_source):
    source_key, kind = run_source
    content_sha256 = declared_sources.read(source_key)["result"]["files_sha256"][
        "genuine.csv.gz"]
    directory = runfiles.locate_output_dir(declared_sources.derived_root, kind, subset_id)
    return runfiles.read_gzip_csv(os.path.join(directory, "genuine.csv.gz"), content_sha256)


def _select_comparator_rows(rows, run_name, main_pairs):
    """{(name, pair, extractor): row} of the comparators of one run."""
    methods = {method: comparator for comparator, comparator_run, method in COMPARATORS
               if comparator_run == run_name}
    out = {}
    for row in rows:
        name = methods.get(row["method"])
        if name is None or not _is_main_delta_row(row, main_pairs):
            continue
        out[(name, int(row["pair"]), row["extractor"])] = {
            "pair": int(row["pair"]), "finger": row["finger"], "extractor": row["extractor"],
            "n_a": int(row["n_a"]), "n_b": int(row["n_b"]), "G": int(row["G"]),
            "rank": None if row["rank"] == "" else int(row["rank"])}
    return out


def _is_main_delta_row(row, main_pairs):
    return (row["tau"] == "delta" and row["oracle"] == "False"
            and int(row["pair"]) in main_pairs)


# ------------------------------------------------------------ per pair
def _measure(inputs):
    """The Measurements of every main-set pair: ranks and E4 in the pool,
    then the timing pass in this process."""
    main = inputs.loaded_subset["main"]
    logger.info("ranks and E4 on %d main-set pairs", len(main))
    _JOB.clear()
    _JOB.update(records=inputs.loaded_subset["e0"]["pairs"],
                lists=inputs.loaded_subset["e0"]["true_pairs"],
                images=inputs.loaded_subset["images"], ctx=inputs.context)
    ranks, rows = [], []
    try:
        for task_ranks, task_rows in pool.run(main, _measure_pair,
                                              references_run.SERIAL_VARIABLE):
            ranks.extend(task_ranks)
            rows.extend(task_rows)
        logger.info("the timing pass")
        times = run_timing_pass(main)
    finally:
        _JOB.clear()
    return Measurements(ranks, rows, times)


def _measure_pair(pair_index):
    pair_record = _JOB["records"][pair_index]
    head = corpus.make_pair_head(pair_index, pair_record)
    ranks, rows = [], []
    for extractor in templates.EXTRACTORS:
        filter_inputs = _make_filter_inputs(pair_record, extractor)
        ranks.append(dict(head, extractor=extractor,
                          **_rank_by_jiang_yau(pair_index, filter_inputs.view)))
        rows.extend(dict(head, extractor=extractor, **row) for row in _search_e4(filter_inputs))
    return ranks, rows


def _rank_by_jiang_yau(pair_index, view):
    """The rank of the first true anchor pair of Jiang-Yau at the chosen c."""
    true_pairs = references_run.find_full_true_pairs(
        _JOB["lists"][str(pair_index)][view.extractor]["delta"], view.minutiae)
    order = _rank_anchor_pairs("jiang_yau", view, _JOB["ctx"])
    return references_run.describe_rank(view.minutiae, true_pairs, order)


def _search_e4(filter_inputs):
    """The E4 rows of one pair and extractor: the exhaustive search, then
    each filter and K."""
    view = filter_inputs.view
    exhaustive = alignment.search(view.make_problem())
    rows = [dict(filter="exhaustive", list="all", candidates=exhaustive["hypotheses"], skipped=0,
                 n=exhaustive["n"], **_check_success(view, exhaustive["T"]))]
    for name in FILTERS:
        rows.extend(_search_filter(filter_inputs, name))
    return rows


def _search_filter(filter_inputs, name):
    rows = []
    for label, kind, payload in _build_candidate_lists(name, filter_inputs, _JOB["ctx"]):
        verification, n_candidates, skipped = _verify(kind, payload, filter_inputs.view)
        rows.append(dict(filter=name, list=label, candidates=n_candidates, skipped=skipped,
                         n=verification["n"],
                         **_check_success(filter_inputs.view, verification["T"])))
    return rows


def _check_success(view, transform):
    has_succeeded, apart_px = references_run.check_pair_success(view, transform)
    return {"success": has_succeeded, "apart_px": apart_px}


def _build_candidate_lists(name, filter_inputs, context):
    """[(label, kind, payload)]: the candidate pairs or the peak hypotheses
    of one filter for each K."""
    view = filter_inputs.view
    if name == "hough":
        peaks = references_run.find_pair_hough_peaks(
            view, references_run.HoughLists(context["m"], context["hough_k"]))
        return [(str(list_length), "peaks", references_run.cut_peaks(peaks, list_length))
                for list_length in context["hough_k"]]
    order = _rank_anchor_pairs(name, view, context)
    anchor_pairs = (order["anchor_a"], order["anchor_b"])
    alignment_maps = (filter_inputs.alignment_map_a, filter_inputs.alignment_map_b)
    return [(prefilter.make_k_label(list_length), "pairs",
             prefilter.select_candidates(anchor_pairs, list_length, alignment_maps))
            for list_length in context["k_list"]]


def _verify(kind, payload, view):
    """The verification of the peak hypotheses or of the candidate pairs;
    with the number of candidates and of the skipped ones."""
    if kind == "peaks":
        return references_run.verify_peaks(view, payload), len(payload[0]), 0
    candidate_i, candidate_j, skipped = payload
    return (prefilter.search(view.make_problem(), (candidate_i, candidate_j)),
            len(candidate_i) + skipped, skipped)


def run_timing_pass(main):
    _time_pair(main[0])
    times = []
    for position, pair_index in enumerate(main):
        times.extend(_time_pair(pair_index))
        if (position + 1) % LOG_EVERY_PAIRS == 0:
            logger.info("timing: %d of %d pairs", position + 1, len(main))
    return times


def _time_pair(pair_index):
    """The times of one pair: the exhaustive search, then each filter and K."""
    pair_record = _JOB["records"][pair_index]
    times = []
    for extractor in templates.EXTRACTORS:
        filter_inputs = _make_filter_inputs(pair_record, extractor)
        head = {"pair": pair_index, "extractor": extractor}
        times.append(dict(head, **_time_exhaustive(filter_inputs.view)))
        for name in FILTERS:
            times.extend(dict(head, filter=name, **timing)
                         for timing in _time_filter(name, filter_inputs))
    return times


def _make_filter_inputs(pair_record, extractor):
    images = _JOB["images"]
    view = references_run.PairView(
        images, pair_record, extractor, _JOB["ctx"]["tol"][extractor],
        references_run.read_pair_minutiae(images, pair_record, extractor))
    return FilterInputs(view, prefilter.map_alignment_indices(images, pair_record["a"], extractor),
                        prefilter.map_alignment_indices(images, pair_record["b"], extractor))


def _time_exhaustive(view):
    start_ns = time.perf_counter_ns()
    alignment.search(view.make_problem())
    exhaustive_ns = time.perf_counter_ns() - start_ns
    return {"filter": "exhaustive", "list": "all", "filter_ns": 0, "verify_ns": exhaustive_ns,
            "total_ns": exhaustive_ns}


def _time_filter(name, filter_inputs):
    if name == "hough":
        return _time_hough(filter_inputs.view)
    return _time_ranking(name, filter_inputs)


def _time_hough(view):
    """The time of the peaks of Hough, then of the verification of each K."""
    context = _JOB["ctx"]
    start_ns = time.perf_counter_ns()
    peaks = references_run.find_pair_hough_peaks(
        view, references_run.HoughLists(context["m"], context["hough_k"]))
    filter_ns = time.perf_counter_ns() - start_ns
    timings = []
    for list_length in context["hough_k"]:
        start_ns = time.perf_counter_ns()
        references_run.verify_peaks(view, references_run.cut_peaks(peaks, list_length))
        timings.append(_make_timing(str(list_length), filter_ns,
                                    time.perf_counter_ns() - start_ns))
    return timings


def _time_ranking(name, filter_inputs):
    """The time of the ranking of a filter, then of the search of each K."""
    view, context = filter_inputs.view, _JOB["ctx"]
    start_ns = time.perf_counter_ns()
    order = _rank_anchor_pairs(name, view, context)
    filter_ns = time.perf_counter_ns() - start_ns
    timings = []
    for list_length in context["k_list"]:
        start_ns = time.perf_counter_ns()
        candidate_i, candidate_j, _ = prefilter.select_candidates(
            (order["anchor_a"], order["anchor_b"]), list_length,
            (filter_inputs.alignment_map_a, filter_inputs.alignment_map_b))
        prefilter.search(view.make_problem(), (candidate_i, candidate_j))
        timings.append(_make_timing(prefilter.make_k_label(list_length), filter_ns,
                                    time.perf_counter_ns() - start_ns))
    return timings


def _rank_anchor_pairs(name, view, context):
    """The anchor pairs of the full lists ranked by Jiang-Yau or by the
    manuscript filter."""
    if name == "jiang_yau":
        return references_run.rank_pair_by_jiang_yau(view.minutiae, references.compute_weights(
            context["levels"], view.extractor, context["c"]))
    return filters.rank_anchor_pairs("published",
                                     (view.minutiae.minutiae_a, view.minutiae.minutiae_b),
                                     {"published": context["manuscript"]})


def _make_timing(label, filter_ns, verify_ns):
    return {"list": label, "filter_ns": filter_ns, "verify_ns": verify_ns,
            "total_ns": filter_ns + verify_ns}


# ------------------------------------------------------------ tables
def _build_blocks(declared_sources, inputs, measurements):
    """The result and the times blocks, with the predictions checked on
    DB1_A or the directions recorded on DB1_B."""
    result, timing = _build_result(inputs, measurements), _build_timing(inputs, measurements)
    if inputs.subset_id == TRACKED:
        _check_predictions(result, timing, read_committed_check(declared_sources))
    else:
        _record_directions(result, timing)
    timing["cpu"] = runfiles.read_cpu_model()
    return result, timing


def read_committed_check(declared_sources):
    check_record = declared_sources.read("check_DB1_B")
    if check_record["provisional"] or check_record["dirty"]:
        raise ValueError("the DB1_B check record is provisional or from a dirty tree")
    return check_record


def _build_result(inputs, measurements):
    """The result block: the settings, the ranking, its comparisons, and E4."""
    tables, comparisons = build_ranking_tables(measurements.ranks, inputs.comparator_rows,
                                               inputs.bootstrap)
    e4_cells, _ = cascades.build_success_cells(measurements.rows, inputs.bootstrap)
    context = inputs.context
    return {"label": "step 1 of experiments/REFERENCES-DB1A.toml" + (
        "" if inputs.subset_id == TRACKED else ", the check on fvc2002/DB1_B"),
            "settings": {"c": context["c"], "m": context["m"], "k_min": inputs.k_min,
                         "tolerances": {extractor: list(tolerances)
                                        for extractor, tolerances in context["tol"].items()}},
            "ranking": tables, "comparisons": comparisons,
            "e4": [dict(cell, filter=filter_name, list=list_label, extractor=extractor) for (
                filter_name, list_label, extractor), cell in sorted(e4_cells.items())]}


def _build_timing(inputs, measurements):
    """The times block: the time tables, the cascade and its comparisons."""
    stage_rows = build_cascade_rows(measurements.rows, measurements.times)
    cascade_cells = cascades.build_cells(stage_rows, {"main": inputs.k_min},
                                         cascades.CascadeSetting({}, inputs.bootstrap))
    return {"cpu": None, "pass": "one process, one warm-up pair, after all other work",
            "tables": build_time_tables(measurements.times), "cascade": cascade_cells,
            "pays_off": cascades.list_payoffs(cascade_cells, "main"),
            "comparisons": compare_times(TimedRows(stage_rows, measurements.times),
                                         inputs.k_min, inputs.bootstrap)}


def build_ranking_tables(jiang_yau_rows, comparator_rows, bootstrap):
    """hit@K and chance of Jiang-Yau and each comparator, the paired
    differences, and the comparisons J1, J2 and J3, with intervals of the
    stats.FingerBootstrap `bootstrap`."""
    tables, comparisons = [], []
    for extractor in templates.EXTRACTORS:
        extractor_rows = _sort_by_extractor_and_pair(
            [row for row in jiang_yau_rows if row["extractor"] == extractor])
        methods = [("jiang_yau", extractor_rows)] + [
            (comparator, [comparator_rows[(comparator, row["pair"], extractor)]
                          for row in extractor_rows]) for comparator, _, _ in COMPARATORS]
        tables.extend(dict(build_ranking_cell(("jiang_yau", extractor_rows), method, bootstrap),
                           extractor=extractor) for method in methods)
        comparisons.extend(dict(comparison, extractor=extractor) for comparison
                           in _compare_rankings(extractor_rows, dict(methods), bootstrap))
    return tables, comparisons


def _sort_by_extractor_and_pair(rows):
    return sorted(rows, key=lambda row: (row["extractor"], row["pair"]))


def build_ranking_cell(main_method, method, bootstrap):
    """hit@K and chance@K of one method, and for a comparator the paired
    differences of the main method minus it. `main_method` and `method` are
    (name, rows)."""
    main_name, main_rows = main_method
    name, method_rows = method
    cell = {"method": name, "pairs": len(method_rows),
            "share_G0": float(np.mean([row["G"] == 0 for row in method_rows]))}
    for rank_cutoff in references_run.HIT_K:
        cell["hit@%d" % rank_cutoff] = bootstrap.compute_row_interval(
            method_rows, stats.make_hit_scorer(rank_cutoff))
        cell["chance@%d" % rank_cutoff] = float(
            np.mean(stats.compute_chances(method_rows, rank_cutoff)))
    if name != main_name:
        cell[main_name + "_minus"] = {
            "hit@%d" % rank_cutoff: stats.compute_paired_difference(
                (main_rows, method_rows), stats.make_hit_scorer(rank_cutoff), bootstrap)
            for rank_cutoff in references_run.HIT_K}
    return cell


def _compare_rankings(extractor_rows, method_rows, bootstrap):
    """J1, J2 and J3 of one extractor."""
    differences = (stats.compute_hits(extractor_rows, J1_RANK_CUTOFF)
                   - stats.compute_chances(extractor_rows, J1_RANK_CUTOFF))
    comparisons = [dict(compare_differences(differences, extractor_rows, bootstrap),
                        name="J1: hit@20 of Jiang-Yau minus chance")]
    for comparison_name, other, rank_cutoff in (
        ("J2: hit@1 of Jiang-Yau minus the manuscript", "manuscript", J2_RANK_CUTOFF),
        ("J3: hit@20 of Jiang-Yau minus A3", "A3", J3_RANK_CUTOFF)):
        differences = (stats.compute_hits(extractor_rows, rank_cutoff)
                       - stats.compute_hits(method_rows[other], rank_cutoff))
        comparisons.append(dict(compare_differences(differences, extractor_rows, bootstrap),
                                name=comparison_name))
    return comparisons


def build_cascade_rows(rows, times):
    """The rows of `cascades.build_cells`: stage 1 of each filter and K, with the
    exhaustive row of the pair and the three times."""
    exhaustive = {(row["pair"], row["extractor"]): row for row in rows
                  if row["filter"] == "exhaustive"}
    exhaustive_times = {(timing["pair"], timing["extractor"]): timing for timing in times
                        if timing["filter"] == "exhaustive"}
    times_by_key = {(timing["pair"], timing["extractor"], timing["filter"], timing["list"]): timing
                    for timing in times}
    out = []
    for row in rows:
        if row["filter"] == "exhaustive":
            continue
        key = (row["pair"], row["extractor"])
        timing = times_by_key[key + (row["filter"], row["list"])]
        out.append({"pair": row["pair"], "finger": row["finger"], "extractor": row["extractor"],
                    "filter": row["filter"], "list": row["list"], "n": row["n"],
                    "stage1_success": bool(row["success"]), "apart_px": row["apart_px"],
                    "exhaustive_success": bool(exhaustive[key]["success"]),
                    "filter_ns": timing["filter_ns"], "verify_ns": timing["verify_ns"],
                    "exhaustive_ns": exhaustive_times[key]["total_ns"]})
    return sorted(out, key=lambda row: (row["filter"], row["list"], row["extractor"], row["pair"]))


def compare_times(timed_rows, k_min, bootstrap):
    """J4: the cascade time per pair at K = 20, Jiang-Yau minus the
    manuscript filter. H1: Hough with the top peak minus the exhaustive
    search. `timed_rows` are TimedRows; the intervals are those of the
    stats.FingerBootstrap `bootstrap`."""
    stage_rows, times = timed_rows
    by_key = {(row["filter"], row["list"], row["extractor"], row["pair"]): row
              for row in stage_rows}
    exhaustive_times = {(timing["pair"], timing["extractor"]): timing["total_ns"]
                        for timing in times if timing["filter"] == "exhaustive"}
    comparisons = []
    for extractor in templates.EXTRACTORS:
        stage_rows_of = select_stage_rows(by_key, extractor, TIMED_STAGES)
        comparisons.append(dict(
            compare_differences(
                compute_cascade_differences(
                    (stage_rows_of["jiang_yau"], stage_rows_of["manuscript"]), k_min[extractor]),
                stage_rows_of["jiang_yau"], bootstrap), extractor=extractor,
            name="J4: cascade time at K = 20, Jiang-Yau minus the manuscript"))
        comparisons.append(dict(
            compare_differences(
                _compute_hough_differences(stage_rows_of["hough"], exhaustive_times),
                stage_rows_of["hough"], bootstrap), extractor=extractor,
            name="H1: time of Hough with the top peak minus the exhaustive search"))
    return comparisons


def compare_differences(differences, rows, bootstrap):
    """The mean of the paired differences, its cluster interval by finger,
    and its p-value."""
    bootstrap_means = stats.compute_bootstrap_means(
        differences, stats.find_finger_indices(rows, bootstrap.fingers), bootstrap)
    mean = float(np.mean(differences))
    return dict(stats.compute_interval(mean, bootstrap_means), holm=False,
                p=stats.compute_p_value(mean, bootstrap_means), pairs=len(differences))


def select_stage_rows(by_key, extractor, stages):
    """{filter: rows} of each stage (filter, K) of `stages` for one
    extractor, over the pairs of the first stage."""
    first_filter, first_label = stages[0]
    pair_indices = sorted(
        pair_index for filter_name, list_label, row_extractor, pair_index in by_key
        if filter_name == first_filter and list_label == first_label
        and row_extractor == extractor)
    return {filter_name: [by_key[(filter_name, list_label, extractor, pair_index)]
                          for pair_index in pair_indices]
            for filter_name, list_label in stages}


def compute_cascade_differences(row_lists, k_min):
    """The cascade time of each pair of the first rows minus that of the
    second rows; `row_lists` is (first rows, second rows), paired by
    position."""
    return np.array(
        [cascades.compute_outcome(first_row, k_min)[OUTCOME_TIME_INDEX]
         - cascades.compute_outcome(second_row, k_min)[OUTCOME_TIME_INDEX]
         for first_row, second_row in zip(*row_lists)], float)


def _compute_hough_differences(hough_rows, exhaustive_times):
    return np.array(
        [row["filter_ns"] + row["verify_ns"] - exhaustive_times[(row["pair"], row["extractor"])]
         for row in hough_rows], float)


def build_time_tables(times):
    by_key = {}
    for timing in times:
        by_key.setdefault((timing["filter"], timing["list"], timing["extractor"]),
                          []).append(timing)
    out = []
    for (filter_name, label, extractor), timings in sorted(by_key.items()):
        cell = {"filter": filter_name, "list": label, "extractor": extractor,
                "pairs": len(timings)}
        for key in ("filter_ns", "verify_ns", "total_ns"):
            values = np.array([timing[key] for timing in timings], float)
            cell[key] = {"mean": float(values.mean()), "median": float(np.median(values))}
        out.append(cell)
    return out


# ------------------------------------------------------------ predictions and records
def _check_predictions(result, timing, check_record):
    """The predictions of the committed DB1_B check, checked on this run."""
    result["predictions"] = stats.check_predictions(
        map_directions(check_record["result"]["directions"]), result["comparisons"])
    timing["predictions"] = stats.check_predictions(
        map_directions(check_record["times"]["directions"]), timing["comparisons"])


def _record_directions(result, timing):
    """The direction of each comparison, for the declaration to predict."""
    result["directions"] = list_directions(stats.make_predictions(result["comparisons"]))
    timing["directions"] = list_directions(stats.make_predictions(timing["comparisons"]))


def list_directions(predictions):
    return [{"name": name, "extractor": extractor, "direction": direction}
            for (name, extractor), direction in sorted(predictions.items())]


def map_directions(items):
    return {(item["name"], item["extractor"]): item["direction"] for item in items}


def _read_code(repo_root, loaded_subset):
    """The code block with the three kernels, and whether the record is
    provisional."""
    code, is_provisional = references_run.read_code(repo_root, MODULES)
    code["descriptor_kernel"] = descriptor.collect_kernel_provenance()
    code["prefilter_kernel"] = prefilter.collect_kernel_provenance()
    return code, bool(is_provisional or loaded_subset["e0"]["record"]["record"]["provisional"])


def _write_files(output, measurements):
    """The sha256 of the files of the result block and of the times block."""
    result_files = runfiles.write_tables(
        output, {"ranks.csv.gz": (RANK_FIELDS, measurements.ranks),
                 "e4.csv.gz": (E4_FIELDS, measurements.rows)})
    return result_files, runfiles.write_tables(
        output, {"times.csv.gz": (TIME_FIELDS, measurements.times)})


def _publish(repo_root, output, step1_report):
    report, timing = step1_report
    record = dict(references_run.make_record(report), times=timing)
    tracked = dict(references_run.make_tracked(report, record), times=timing,
                   kernels={kernel: report.code[kernel] for kernel in KERNELS})
    return runfiles.publish(repo_root, output, runfiles.RunRecords(record, tracked))
