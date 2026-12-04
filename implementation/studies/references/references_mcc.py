"""Brief RECS-8: the local similarity of MCC (`docs/references-mcc.md`) on
the main-set pairs of one subset, against Jiang-Yau and the descriptor
variants that earlier runs recorded (`experiments/REFERENCES-MCC-DB1A.toml`).

On fvc2002/DB1_B it is step 0 of the brief, the check before approval: its
comparisons give the direction of each prediction, by the rule of the
earlier runs (`stats.find_side_of_zero`). On fvc2002/DB1_A it is step 1: it
runs once, after approval, from a clean tree, and checks the predictions
that the committed DB1_B record holds.

- Ranking: MCC hit@1, hit@5 and hit@20 against chance, and paired
  differences with each comparator. The comparator ranks are read, not
  computed again: Jiang-Yau from ranks.csv.gz of the REFERENCES-DB1A step 1
  run of the subset, the descriptor variants from genuine.csv.gz of runs 1
  and 2.
- E4: the exhaustive search, MCC, Jiang-Yau and the manuscript filter at
  each K of the declaration; the success of each.
- Times: one pass after all other work, in this process, one warm-up pair.
  The cascade of `experiments/CASCADE-DB1A.toml` and M5 rest on these
  times, so they go to `times`, outside `result`.
- The split: the same pass times each filter (MCC, Jiang-Yau, the
  manuscript filter, Hough) in two parts, the features of a and of b, then
  the ranking of the pair from them. The ranking from the parts must equal
  the whole one on every pair, or the run stops.
- The share of the main-set pairs whose E0 rotation exceeds delta_theta.

Outputs: `derived/recs/references-mcc/<subset>/` and
`runs/<date>-<subset>-references-mcc-<rev7>/results.json`.
"""
import logging
import math
import os
import time
from typing import NamedTuple

import numpy as np

from implementation.alignment import alignment, cascades, prefilter
from implementation.common import corpus, declarations, pool, rigid, runfiles, stats
from implementation.descriptor import descriptor, filters
from implementation.extraction import extraction, templates
from implementation.references import mcc, references
from implementation.studies.references import references_run, references_step1

logger = logging.getLogger(__name__)

DECLARATION = "experiments/REFERENCES-MCC-DB1A.toml"
MODULES = ("implementation/references/mcc.py", "implementation/references/references.py",
           "implementation/studies/references/references_mcc.py",
           "implementation/studies/references/references_step1.py")
TRACKED = "fvc2002/DB1_A"
CHECK = "fvc2002/DB1_B"
OUTPUT_KIND = "references-mcc"
# the source key of the REFERENCES-DB1A step 1 run of each subset, whose ranks.csv.gz
# holds the Jiang-Yau ranks
JIANG_YAU_RUNS = {"fvc2002/DB1_A": "jiang_yau_DB1_A", "fvc2002/DB1_B": "jiang_yau_DB1_B"}
JIANG_YAU_KIND = "references-step1"
DESCRIPTOR_COMPARATORS = ("manuscript", "A3")
COMPARATORS = ("jiang_yau",) + DESCRIPTOR_COMPARATORS
FILTERS = ("mcc", "jiang_yau", "manuscript")
SPLIT_METHODS = FILTERS + ("hough",)
SPLIT_PARTS = ("features_a_ns", "features_b_ns", "pairs_ns")
SPLIT_FIELDS = ("pair", "extractor", "method") + SPLIT_PARTS
# the stages of M5: MCC and Jiang-Yau at K = 20
TIMED_STAGES = (("mcc", "20"), ("jiang_yau", "20"))
M1_NAME = "M1: hit@20 of MCC minus chance"
M1_RANK_CUTOFF = 20
# (name, comparator, rank cutoff) of M2, M3 and M4
RANK_COMPARISONS = (("M2: hit@1 of MCC minus Jiang-Yau", "jiang_yau", 1),
                    ("M3: hit@20 of MCC minus Jiang-Yau", "jiang_yau", 20),
                    ("M4: hit@1 of MCC minus A3", "A3", 1))
M5_NAME = "M5: cascade time at K = 20, MCC minus Jiang-Yau"
FIXED_DIRECTIONS = {M1_NAME: "above 0"}
_JOB = {}


class MccMeasurements(NamedTuple):
    """The rank rows, the E4 rows, the times and the split times of every
    main-set pair."""
    ranks: list
    rows: list
    times: list
    split: list


# ------------------------------------------------------------ run
def run(repo_root, derived_root, subset_id):
    """Step 0 (fvc2002/DB1_B, the check) or step 1 (fvc2002/DB1_A) of
    Brief RECS-8."""
    started = time.time()
    if subset_id not in (TRACKED, CHECK):
        raise ValueError("MCC runs on %s and %s only" % (CHECK, TRACKED))
    declared_sources, declaration_file, sources = _read_declaration(repo_root, derived_root,
                                                                    subset_id)
    inputs = _read_inputs(declared_sources, subset_id)
    measurements = _measure(inputs)
    result, timing = _build_blocks(declared_sources, inputs, measurements)
    code, is_provisional = _read_code(repo_root, inputs.loaded_subset)
    output = runfiles.open_output(derived_root, OUTPUT_KIND, subset_id)
    result["files_sha256"], timing["files_sha256"] = _write_files(output, measurements)
    report = references_run.ReferencesReport(
        subset_id, "reference methods, MCC", _label_protocol(subset_id), declaration_file,
        inputs.loaded_subset, sources, inputs.seed, result, started, code, is_provisional)
    return _publish(repo_root, output, references_step1.Step1Report(report, timing))


def _read_declaration(repo_root, derived_root, subset_id):
    """The DeclaredSources, the declaration file, and the digests of the
    sources it names; on DB1_A the declaration must be approved and the tree
    clean."""
    read_declaration = (declarations.read if subset_id == TRACKED
                        else declarations.read_without_approval)
    declaration, declaration_file = read_declaration(repo_root, DECLARATION)
    sources = declarations.check_sources(declaration, declarations.Roots(repo_root, derived_root),
                                         list_source_names(subset_id))
    if subset_id == TRACKED and extraction.read_provenance()[0]["dirty"] is not False:
        raise ValueError("step 1 on %s runs from a clean tree" % subset_id)
    return (references_step1.DeclaredSources(declaration, repo_root, derived_root),
            declaration_file, sources)


def list_source_names(subset_id):
    source_names = ["definitions", "references", "cascade", "levels_record",
                    JIANG_YAU_RUNS[subset_id]] + [
        source_key for source_key, _ in references_step1.RUNS[subset_id].values()]
    return source_names + (["check_DB1_B"] if subset_id == TRACKED else [])


def _label_protocol(subset_id):
    return "REFERENCES-MCC-DB1A, " + ("step 1" if subset_id == TRACKED else "step 0, the check")


# ------------------------------------------------------------ settings
def _read_inputs(declared_sources, subset_id):
    """The Step1Inputs of one subset."""
    declaration = declared_sources.declaration
    loaded_subset = templates.load_subset(
        declarations.Roots(declared_sources.repo_root, declared_sources.derived_root), subset_id,
        declaration)
    e0_record = loaded_subset["e0"]["record"]
    return references_step1.Step1Inputs(
        subset_id, loaded_subset, declaration["statistics"]["seed"],
        stats.draw_bootstrap(stats.read_bootstrap_stream(declaration["statistics"]),
                             loaded_subset["fingers"]),
        references_step1.read_e0_k_min(e0_record),
        _make_context(declared_sources, subset_id, e0_record),
        read_comparator_ranks(declared_sources, subset_id, loaded_subset["main"]))


def _make_context(declared_sources, subset_id, e0_record):
    """The context of the filters: the MCC parameters, c of Jiang-Yau, the
    Hough lists, the levels, the E0 tolerances, the manuscript setting and
    the K of the declaration."""
    declaration = declared_sources.declaration
    angle_weight_factor, bin_factor = read_jiang_yau_settings(declared_sources, subset_id)
    return {"mcc": read_mcc_parameters(declaration), "c": angle_weight_factor,
            "hough": references_run.HoughLists(
                bin_factor, (int(declaration["methods"]["hough"]["peaks"]),)),
            "levels": declared_sources.read("levels_record")["levels"],
            "tol": references_step1.read_e0_tolerances(e0_record),
            "manuscript": tuple(float(value)
                                for value in declaration["methods"]["manuscript_setting"]),
            "k_list": prefilter.parse_k_values({"K": declaration["step1"]["K"]})}


def read_mcc_parameters(declaration):
    """The MccParameters of [methods.mcc]; they must equal MCC16, the column
    of Table 2 of [MCC] that `mcc.py` holds."""
    declared = declaration["methods"]["mcc"]
    parameters = mcc.MccParameters(**{name: type(default)(declared[name])
                                      for name, default in mcc.MCC16._asdict().items()})
    if parameters != mcc.MCC16 or set(declared) != set(mcc.MccParameters._fields):
        raise ValueError("[methods.mcc] is %s; mcc.MCC16 is %s" % (declared, mcc.MCC16._asdict()))
    return parameters


def read_jiang_yau_settings(declared_sources, subset_id):
    """c and m of the REFERENCES-DB1A step 1 record of the subset, checked
    against [methods.jiang_yau] and [methods.hough]."""
    record = declared_sources.read(JIANG_YAU_RUNS[subset_id])
    if record["provisional"] or record["dirty"]:
        raise ValueError("the Jiang-Yau record of %s is provisional or from a dirty tree"
                         % subset_id)
    settings, methods = record["result"]["settings"], declared_sources.declaration["methods"]
    recorded = (float(settings["c"]), float(settings["m"]))
    declared = (float(methods["jiang_yau"]["c"]), float(methods["hough"]["m"]))
    if recorded != declared:
        raise ValueError("the Jiang-Yau record has (c, m) = %s; [methods] says %s"
                         % (recorded, declared))
    return recorded


def read_comparator_ranks(declared_sources, subset_id, main):
    """{(name, pair, extractor): row} of the comparators: the descriptor
    variants from runs 1 and 2, Jiang-Yau from its step 1 run."""
    out = {key: row for key, row in references_step1.read_comparator_ranks(
        declared_sources, subset_id, main).items() if key[0] in DESCRIPTOR_COMPARATORS}
    out.update(_read_jiang_yau_ranks(declared_sources, subset_id, set(main)))
    missing = [(pair_index, extractor) for pair_index in main
               for extractor in templates.EXTRACTORS if ("jiang_yau", pair_index, extractor) not in out]
    if missing:
        raise ValueError("the Jiang-Yau ranks lack %d rows, for example %s"
                         % (len(missing), missing[:references_step1.N_MISSING_EXAMPLES]))
    return out


def _read_jiang_yau_ranks(declared_sources, subset_id, main_pairs):
    """{("jiang_yau", pair, extractor): row} from ranks.csv.gz of the
    Jiang-Yau run, its sha256 checked against the run record."""
    content_sha256 = declared_sources.read(JIANG_YAU_RUNS[subset_id])["result"]["files_sha256"][
        "ranks.csv.gz"]
    directory = runfiles.locate_output_dir(declared_sources.derived_root, JIANG_YAU_KIND,
                                           subset_id)
    rows = runfiles.read_gzip_csv(os.path.join(directory, "ranks.csv.gz"), content_sha256)
    return {("jiang_yau", int(row["pair"]), row["extractor"]): {
        "pair": int(row["pair"]), "finger": row["finger"], "extractor": row["extractor"],
        "n_a": int(row["n_a"]), "n_b": int(row["n_b"]), "G": int(row["G"]),
        "rank": None if row["rank"] == "" else int(row["rank"])}
        for row in rows if int(row["pair"]) in main_pairs}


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
        for task_ranks, task_rows in pool.run(main, _measure_pair, references_run.SERIAL_VARIABLE):
            ranks.extend(task_ranks)
            rows.extend(task_rows)
        logger.info("the timing pass")
        times, split = _run_timing_pass(main)
    finally:
        _JOB.clear()
    return MccMeasurements(ranks, rows, times, split)


def _measure_pair(pair_index):
    pair_record = _JOB["records"][pair_index]
    head = corpus.make_pair_head(pair_index, pair_record)
    ranks, rows = [], []
    for extractor in templates.EXTRACTORS:
        filter_inputs = _make_filter_inputs(pair_record, extractor)
        ranks.append(dict(head, extractor=extractor,
                          **_rank_by_mcc(pair_index, filter_inputs.view)))
        rows.extend(dict(head, extractor=extractor, **row) for row in _search_e4(filter_inputs))
    return ranks, rows


def _rank_by_mcc(pair_index, view):
    """The rank of the first true anchor pair of MCC."""
    true_pairs = references_run.find_full_true_pairs(
        _JOB["lists"][str(pair_index)][view.extractor]["delta"], view.minutiae)
    order = _rank_anchor_pairs("mcc", view, _JOB["ctx"])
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
    order = _rank_anchor_pairs(name, filter_inputs.view, _JOB["ctx"])
    for list_length in _JOB["ctx"]["k_list"]:
        candidate_i, candidate_j, skipped = _select_candidates(order, list_length, filter_inputs)
        verification = prefilter.search(filter_inputs.view.make_problem(),
                                        (candidate_i, candidate_j))
        rows.append(dict(filter=name, list=prefilter.make_k_label(list_length),
                         candidates=len(candidate_i) + skipped, skipped=skipped,
                         n=verification["n"],
                         **_check_success(filter_inputs.view, verification["T"])))
    return rows


def _select_candidates(order, list_length, filter_inputs):
    return prefilter.select_candidates(
        (order["anchor_a"], order["anchor_b"]), list_length,
        (filter_inputs.alignment_map_a, filter_inputs.alignment_map_b))


def _check_success(view, transform):
    has_succeeded, apart_px = references_run.check_pair_success(view, transform)
    return {"success": has_succeeded, "apart_px": apart_px}


def _rank_anchor_pairs(name, view, context):
    """The anchor pairs of the full lists ranked by MCC, Jiang-Yau or the
    manuscript filter."""
    minutiae_pair = (view.minutiae.minutiae_a, view.minutiae.minutiae_b)
    if name == "mcc":
        return mcc.rank_by_mcc(minutiae_pair, context["mcc"])
    if name == "jiang_yau":
        return references_run.rank_pair_by_jiang_yau(view.minutiae, references.compute_weights(
            context["levels"], view.extractor, context["c"]))
    return filters.rank_anchor_pairs("published", minutiae_pair,
                                     {"published": context["manuscript"]})


def _make_filter_inputs(pair_record, extractor):
    images = _JOB["images"]
    view = references_run.PairView(
        images, pair_record, extractor, _JOB["ctx"]["tol"][extractor],
        references_run.read_pair_minutiae(images, pair_record, extractor))
    return references_step1.FilterInputs(
        view, prefilter.map_alignment_indices(images, pair_record["a"], extractor),
        prefilter.map_alignment_indices(images, pair_record["b"], extractor))


# ------------------------------------------------------------ times
def _run_timing_pass(main):
    """The times and the split times of every pair, after one warm-up
    pair."""
    _time_pair(main[0])
    _time_split_pair(main[0])
    times, split = [], []
    for position, pair_index in enumerate(main):
        times.extend(_time_pair(pair_index))
        split.extend(_time_split_pair(pair_index))
        if (position + 1) % references_step1.LOG_EVERY_PAIRS == 0:
            logger.info("timing: %d of %d pairs", position + 1, len(main))
    return times, split


def _time_pair(pair_index):
    """The times of one pair: the exhaustive search, then each filter and
    K."""
    pair_record = _JOB["records"][pair_index]
    times = []
    for extractor in templates.EXTRACTORS:
        filter_inputs = _make_filter_inputs(pair_record, extractor)
        head = {"pair": pair_index, "extractor": extractor}
        times.append(dict(head, **_time_exhaustive(filter_inputs.view)))
        for name in FILTERS:
            times.extend(dict(head, filter=name, **timing)
                         for timing in _time_ranking(name, filter_inputs))
    return times


def _time_exhaustive(view):
    start_ns = time.perf_counter_ns()
    alignment.search(view.make_problem())
    exhaustive_ns = time.perf_counter_ns() - start_ns
    return {"filter": "exhaustive", **_make_timing("all", 0, exhaustive_ns)}


def _time_ranking(name, filter_inputs):
    """The time of the ranking of a filter, then of the search of each K."""
    view, context = filter_inputs.view, _JOB["ctx"]
    start_ns = time.perf_counter_ns()
    order = _rank_anchor_pairs(name, view, context)
    filter_ns = time.perf_counter_ns() - start_ns
    timings = []
    for list_length in context["k_list"]:
        start_ns = time.perf_counter_ns()
        candidate_i, candidate_j, _ = _select_candidates(order, list_length, filter_inputs)
        prefilter.search(view.make_problem(), (candidate_i, candidate_j))
        timings.append(_make_timing(prefilter.make_k_label(list_length), filter_ns,
                                    time.perf_counter_ns() - start_ns))
    return timings


def _time_split_pair(pair_index):
    """The split times of one pair: for each extractor and method, the
    features of a and of b, and the ranking of the pair from them."""
    pair_record = _JOB["records"][pair_index]
    split = []
    for extractor in templates.EXTRACTORS:
        view = _make_filter_inputs(pair_record, extractor).view
        split.extend(dict(pair=pair_index, extractor=extractor, method=name,
                          **_time_split(name, view)) for name in SPLIT_METHODS)
    return split


def _time_split(name, view):
    """The times of the features of a, of b, and of the ranking of the pair
    from them. The ranking must equal that of the whole filter."""
    if name == "hough":
        return _time_hough(view)
    features, features_ns = [], []
    for minutiae in (view.minutiae.minutiae_a, view.minutiae.minutiae_b):
        start_ns = time.perf_counter_ns()
        features.append(_compute_features(name, minutiae))
        features_ns.append(time.perf_counter_ns() - start_ns)
    start_ns = time.perf_counter_ns()
    ranking = _rank_features(name, features, view)
    pairs_ns = time.perf_counter_ns() - start_ns
    _check_same_ranking(name, ranking, _rank_anchor_pairs(name, view, _JOB["ctx"]))
    return {"features_a_ns": features_ns[0], "features_b_ns": features_ns[1],
            "pairs_ns": pairs_ns}


def _time_hough(view):
    """Hough has no features of one impression: its votes need both. The
    pair part is the votes and the top peaks, its filter time."""
    start_ns = time.perf_counter_ns()
    references_run.find_pair_hough_peaks(view, _JOB["ctx"]["hough"])
    return {"features_a_ns": None, "features_b_ns": None,
            "pairs_ns": time.perf_counter_ns() - start_ns}


def _compute_features(name, minutiae):
    """The features of one impression: the MCC cylinders, the Jiang-Yau F_k
    or steps 1 to 4 of the descriptor at the manuscript setting."""
    context = _JOB["ctx"]
    if name == "mcc":
        return mcc.compute_cylinders(minutiae, context["mcc"])
    if name == "jiang_yau":
        return references.compute_jiang_yau_features(minutiae)
    return descriptor.describe(minutiae, *filters.MODEL, context["manuscript"][0])


def _rank_features(name, features, view):
    """The ranking of the pair from the features (a, b) of
    `_compute_features`."""
    context = _JOB["ctx"]
    if name == "mcc":
        return mcc.rank_cylinders(features, context["mcc"])
    if name == "jiang_yau":
        return references.rank_jiang_yau_features(features, references.compute_weights(
            context["levels"], view.extractor, context["c"]))
    square_side_px, distance_tolerance_px, angle_tolerance_deg = context["manuscript"]
    return descriptor.compare_described(features, (*filters.MODEL, square_side_px),
                                        (distance_tolerance_px, angle_tolerance_deg))


def _check_same_ranking(name, ranking, whole):
    if not (np.array_equal(ranking["anchor_a"], whole["anchor_a"])
            and np.array_equal(ranking["anchor_b"], whole["anchor_b"])):
        raise RuntimeError("the ranking of %s from its features differs from the whole one"
                           % name)


def _make_timing(label, filter_ns, verify_ns):
    return {"list": label, "filter_ns": filter_ns, "verify_ns": verify_ns,
            "total_ns": filter_ns + verify_ns}


# ------------------------------------------------------------ tables
def _build_blocks(declared_sources, inputs, measurements):
    """The result and the times blocks, with the predictions checked on
    DB1_A or the directions recorded on DB1_B."""
    result, timing = _build_result(inputs, measurements), _build_timing(inputs, measurements)
    if inputs.subset_id == TRACKED:
        _check_predictions(result, timing, references_step1.read_committed_check(declared_sources))
    else:
        result["directions"] = references_step1.list_directions(
            stats.make_predictions(result["comparisons"]))
        timing["directions"] = references_step1.list_directions(
            stats.make_predictions(timing["comparisons"]))
    timing["cpu"] = runfiles.read_cpu_model()
    return result, timing


def _build_result(inputs, measurements):
    """The result block: the settings, the rotation limit, the ranking, its
    comparisons, and E4."""
    tables, comparisons = build_ranking_tables(measurements.ranks, inputs.comparator_rows,
                                               inputs.bootstrap)
    e4_cells, _ = cascades.build_success_cells(measurements.rows, inputs.bootstrap)
    return {"label": "Brief RECS-8, " + _label_protocol(inputs.subset_id),
            "settings": _describe_settings(inputs),
            "rotation_limit": describe_rotation_limit(
                inputs.loaded_subset, math.degrees(inputs.context["mcc"].max_direction_difference_rad)),
            "ranking": tables, "comparisons": comparisons,
            "e4": [dict(cell, filter=filter_name, list=list_label, extractor=extractor) for (
                filter_name, list_label, extractor), cell in sorted(e4_cells.items())]}


def _describe_settings(inputs):
    context = inputs.context
    return {"mcc": dict(context["mcc"]._asdict(), n_max=mcc.count_max_cells(context["mcc"])),
            "c": context["c"], "k_min": inputs.k_min,
            "tolerances": {extractor: list(tolerances)
                           for extractor, tolerances in context["tol"].items()}}


def describe_rotation_limit(loaded_subset, limit_deg):
    """The main-set pairs whose E0 rotation exceeds `limit_deg`, the limit of
    a method on the direction difference (delta_theta of MCC): their true
    anchor pairs cannot match. Reported; not a stop."""
    records = loaded_subset["e0"]["pairs"]
    rotations_deg = np.abs(rigid.wrap_angle(np.array(
        [float(records[pair_index]["transform"][0]) for pair_index in loaded_subset["main"]])))
    n_above = int(np.sum(rotations_deg > limit_deg))
    return {"limit_deg": limit_deg, "pairs": len(rotations_deg), "above": n_above,
            "share": n_above / len(rotations_deg) if len(rotations_deg) else None}


def build_ranking_tables(mcc_rows, comparator_rows, bootstrap):
    """hit@K and chance of MCC and each comparator, the paired differences,
    and the comparisons M1 to M4, with intervals of the
    stats.FingerBootstrap `bootstrap`."""
    tables, comparisons = [], []
    for extractor in templates.EXTRACTORS:
        extractor_rows = sorted((row for row in mcc_rows if row["extractor"] == extractor),
                                key=lambda row: row["pair"])
        methods = [("mcc", extractor_rows)] + [
            (comparator, [comparator_rows[(comparator, row["pair"], extractor)]
                          for row in extractor_rows]) for comparator in COMPARATORS]
        tables.extend(dict(references_step1.build_ranking_cell(("mcc", extractor_rows), method,
                                                               bootstrap), extractor=extractor)
                      for method in methods)
        comparisons.extend(dict(comparison, extractor=extractor) for comparison
                           in _compare_rankings(extractor_rows, dict(methods), bootstrap))
    return tables, comparisons


def _compare_rankings(extractor_rows, method_rows, bootstrap):
    """M1 to M4 of one extractor."""
    differences = (stats.compute_hits(extractor_rows, M1_RANK_CUTOFF)
                   - stats.compute_chances(extractor_rows, M1_RANK_CUTOFF))
    comparisons = [dict(references_step1.compare_differences(differences, extractor_rows,
                                                             bootstrap), name=M1_NAME)]
    for comparison_name, other, rank_cutoff in RANK_COMPARISONS:
        differences = (stats.compute_hits(extractor_rows, rank_cutoff)
                       - stats.compute_hits(method_rows[other], rank_cutoff))
        comparisons.append(dict(references_step1.compare_differences(
            differences, extractor_rows, bootstrap), name=comparison_name))
    return comparisons


def _build_timing(inputs, measurements):
    """The times block: the time tables, the cascade and M5."""
    stage_rows = references_step1.build_cascade_rows(measurements.rows, measurements.times)
    cascade_cells = cascades.build_cells(stage_rows, {"main": inputs.k_min},
                                         cascades.CascadeSetting({}, inputs.bootstrap))
    return {"cpu": None, "pass": "one process, one warm-up pair, after all other work",
            "tables": references_step1.build_time_tables(measurements.times),
            "split": build_split_tables(measurements.split),
            "cascade": cascade_cells, "pays_off": cascades.list_payoffs(cascade_cells, "main"),
            "comparisons": compare_times(stage_rows, inputs.k_min, inputs.bootstrap)}


def build_split_tables(split_rows):
    """The mean and the median of each part of the split times, per method
    and extractor; None for a part that the method does not have."""
    by_key = {}
    for row in split_rows:
        by_key.setdefault((row["method"], row["extractor"]), []).append(row)
    return [dict({"method": method, "extractor": extractor, "pairs": len(rows)},
                 **{part: _summarise_part(rows, part) for part in SPLIT_PARTS})
            for (method, extractor), rows in sorted(by_key.items())]


def _summarise_part(rows, part):
    values = np.array([row[part] for row in rows if row[part] is not None], float)
    if not len(values):
        return None
    return {"mean": float(values.mean()), "median": float(np.median(values))}


def compare_times(stage_rows, k_min, bootstrap):
    """M5: the cascade time per pair at K = 20, MCC minus Jiang-Yau, with
    the interval of the stats.FingerBootstrap `bootstrap`."""
    by_key = {(row["filter"], row["list"], row["extractor"], row["pair"]): row
              for row in stage_rows}
    comparisons = []
    for extractor in templates.EXTRACTORS:
        stage_rows_of = references_step1.select_stage_rows(by_key, extractor, TIMED_STAGES)
        differences = references_step1.compute_cascade_differences(
            (stage_rows_of["mcc"], stage_rows_of["jiang_yau"]), k_min[extractor])
        comparisons.append(dict(references_step1.compare_differences(
            differences, stage_rows_of["mcc"], bootstrap), extractor=extractor, name=M5_NAME))
    return comparisons


# ------------------------------------------------------------ predictions and records
def _check_predictions(result, timing, check_record):
    """The predictions of the committed DB1_B check, M1 fixed, checked on
    this run."""
    directions = references_step1.map_directions(check_record["result"]["directions"])
    directions.update({(name, extractor): direction
                       for name, direction in FIXED_DIRECTIONS.items()
                       for extractor in templates.EXTRACTORS})
    result["predictions"] = stats.check_predictions(directions, result["comparisons"])
    timing["predictions"] = stats.check_predictions(
        references_step1.map_directions(check_record["times"]["directions"]),
        timing["comparisons"])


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
        output, {"ranks.csv.gz": (references_step1.RANK_FIELDS, measurements.ranks),
                 "e4.csv.gz": (references_step1.E4_FIELDS, measurements.rows)})
    return result_files, runfiles.write_tables(
        output, {"times.csv.gz": (references_step1.TIME_FIELDS, measurements.times),
                 "split.csv.gz": (SPLIT_FIELDS, measurements.split)})


def _publish(repo_root, output, step1_report):
    report, timing = step1_report
    record = dict(references_run.make_record(report), times=timing)
    tracked = dict(references_run.make_tracked(report, record), times=timing,
                   kernels={kernel: report.code[kernel] for kernel in references_step1.KERNELS})
    return runfiles.publish(repo_root, output, runfiles.RunRecords(record, tracked))
