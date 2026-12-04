"""Brief RECS-9: the centroid order of [IBM], the radial order and M3gl
(`docs/references-ibm-m3gl.md`) on the main-set pairs of one subset, against
the descriptor variants, Jiang-Yau and MCC that earlier runs recorded
(`experiments/REFERENCES-IBM-M3GL-DB1A.toml`).

On fvc2002/DB1_B it is step 0 of the brief, the check before approval; it
gives the direction of each prediction by `stats.find_side_of_zero`. On
fvc2002/DB1_A it is step 1: it runs once, after approval, from a clean tree.

- Ranking: hit@1, hit@5 and hit@20 against chance of the three methods; M3gl
  draws its chance at K' = min(K, abs(M)). The comparator ranks are read from
  their records; the same filters run here for E4 and the times, and each
  rank they give must equal the recorded one.
- E4: the exhaustive search and each filter at each K: the IBM order, the
  radial order, M3gl (K' candidates), MCC, Jiang-Yau, the manuscript filter
  and A3.
- The sequential reading of the IBM order, the own choice of M3gl, abs(M),
  and the share of pairs turned beyond the s_theta limit of M3gl.
- Times: one pass after all other work, in this process, one warm-up pair:
  each filter whole and in two parts, the sequential reading and the global
  step. The cascade, p* in three modes, I4 and G4 go to `times`.

Outputs: `derived/recs/references-ibm-m3gl/<subset>/` and
`runs/<date>-<subset>-references-ibm-m3gl-<rev7>/results.json`.
"""
import logging
import math
import os
import time
from typing import NamedTuple

import numpy as np

from implementation.alignment import alignment, cascades, prefilter
from implementation.common import corpus, declarations, pool, runfiles, stats
from implementation.descriptor import descriptor, filters, trial, truth
from implementation.extraction import extraction, templates
from implementation.references import ibm, m3gl, mcc, references
from implementation.studies.references import (ibm_m3gl_tables, references_mcc,
                                               references_run, references_step1)

logger = logging.getLogger(__name__)

DECLARATION = "experiments/REFERENCES-IBM-M3GL-DB1A.toml"
MODULES = tuple("implementation/%s.py" % name for name in (
    "references/ibm", "references/m3gl", "references/mcc", "references/references",
    "studies/references/ibm_m3gl", "studies/references/ibm_m3gl_tables",
    "studies/references/one_to_many", "studies/references/references_step1"))
TRACKED = "fvc2002/DB1_A"
CHECK = "fvc2002/DB1_B"
OUTPUT_KIND = "references-ibm-m3gl"
FILTERS = ("ibm", "radial", "m3gl", "mcc", "jiang_yau", "manuscript", "A3")
COMPARATOR_FILTERS = ("mcc", "jiang_yau", "manuscript", "A3")
# the comparator -> (its source key per subset, the kind of its output directory)
RECORDED_RANKS = {"jiang_yau": ({"fvc2002/DB1_A": "jiang_yau_DB1_A",
                                 "fvc2002/DB1_B": "jiang_yau_DB1_B"}, "references-step1"),
                  "mcc": ({"fvc2002/DB1_A": "mcc_DB1_A", "fvc2002/DB1_B": "mcc_DB1_B"},
                          references_mcc.OUTPUT_KIND)}
A3_METHOD = "square, from_minutia_direction"
A3_VARIANT = ("square", "from_minutia_direction")
RANK_FIELDS = ("pair", "a", "b", "finger", "extractor", "method", "n_a", "n_b", "G", "rank",
               "list_length")
SEQUENTIAL_FIELDS = ("pair", "a", "b", "finger", "extractor", "position", "n", "success")
CHOICE_FIELDS = ("pair", "a", "b", "finger", "extractor", "list_length", "reference",
                 "reference_count", "success")
SPLIT_FIELDS = ("pair", "extractor", "method") + references_mcc.SPLIT_PARTS
_JOB = {}


class Measurements(NamedTuple):
    """The rows of every main-set pair: ranks, E4, the sequential reading,
    the own choice, the times and the split times."""
    ranks: list
    rows: list
    sequential: list
    choices: list
    times: list
    split: list


# ------------------------------------------------------------ run
def run(repo_root, derived_root, subset_id):
    """Step 0 (fvc2002/DB1_B, the check) or step 1 (fvc2002/DB1_A)."""
    started = time.time()
    if subset_id not in (TRACKED, CHECK):
        raise ValueError("RECS-9 runs on %s and %s only" % (CHECK, TRACKED))
    declared_sources, declaration_file, sources = _read_declaration(
        declarations.Roots(repo_root, derived_root), subset_id)
    inputs = _read_inputs(declared_sources, subset_id)
    measurements = _measure(inputs)
    _check_recorded_ranks(measurements.ranks, inputs.comparator_rows)
    result, timing = _build_blocks(declared_sources, inputs, measurements)
    code, is_provisional = _read_code(repo_root, inputs.loaded_subset)
    output = runfiles.open_output(derived_root, OUTPUT_KIND, subset_id)
    result["files_sha256"], timing["files_sha256"] = _write_files(output, measurements)
    report = references_run.ReferencesReport(
        subset_id, "reference methods, IBM order and M3gl", _label_protocol(subset_id),
        declaration_file, inputs.loaded_subset, sources, inputs.seed, result, started, code,
        is_provisional)
    return _publish(repo_root, output, references_step1.Step1Report(report, timing))


def _read_declaration(roots, subset_id):
    """The DeclaredSources, the declaration file and the digests of its
    sources; on DB1_A the declaration must be approved and the tree clean."""
    read_declaration = (declarations.read if subset_id == TRACKED
                        else declarations.read_without_approval)
    declaration, declaration_file = read_declaration(roots.repo_root, DECLARATION)
    sources = declarations.check_sources(declaration, roots, list_source_names(subset_id))
    if subset_id == TRACKED and extraction.read_provenance()[0]["dirty"] is not False:
        raise ValueError("step 1 on %s runs from a clean tree" % subset_id)
    return (references_step1.DeclaredSources(declaration, *roots), declaration_file, sources)


def list_source_names(subset_id):
    names = ["definitions", "references", "references_mcc", "cascade", "levels_record",
             "run2_DB1_B"] + [source_key for source_key, _ in
                              references_step1.RUNS[subset_id].values()]
    names += [keys[subset_id] for keys, _ in RECORDED_RANKS.values()]
    return sorted(set(names)) + (["check_DB1_B"] if subset_id == TRACKED else [])


def _label_protocol(subset_id):
    return "REFERENCES-IBM-M3GL-DB1A, " + ("step 1" if subset_id == TRACKED
                                          else "step 0, the check")


# ------------------------------------------------------------ settings
def _read_inputs(declared_sources, subset_id):
    """The Step1Inputs of one subset."""
    declaration = declared_sources.declaration
    loaded_subset = templates.load_subset(
        declarations.Roots(declared_sources.repo_root, declared_sources.derived_root),
        subset_id, declaration)
    e0_record = loaded_subset["e0"]["record"]
    return references_step1.Step1Inputs(
        subset_id, loaded_subset, declaration["statistics"]["seed"],
        stats.draw_bootstrap(stats.read_bootstrap_stream(declaration["statistics"]),
                             loaded_subset["fingers"]),
        references_step1.read_e0_k_min(e0_record),
        _make_context(declared_sources, subset_id, e0_record),
        read_comparator_ranks(declared_sources, subset_id, loaded_subset["main"]))


def _make_context(declared_sources, subset_id, e0_record):
    """The settings of the filters, each checked against its source."""
    declaration = declared_sources.declaration
    levels_record = declared_sources.read("levels_record")
    return {"m3gl": read_m3gl_parameters(declaration),
            "mcc": _read_mcc_parameters(declared_sources),
            "c": _read_jiang_yau_c(declared_sources, subset_id),
            "levels": levels_record["levels"],
            "tol": references_step1.read_e0_tolerances(e0_record),
            "manuscript": tuple(float(value)
                                for value in declaration["methods"]["manuscript_setting"]),
            "a3": read_a3_setting(declared_sources, trial.compute_s_d(levels_record)),
            "k_list": prefilter.parse_k_values({"K": declaration["step1"]["K"]})}


def read_m3gl_parameters(declaration):
    """The M3glParameters of [methods.m3gl]; they must equal the values of
    [M3gl] Section 6 that `m3gl.PAPER` holds."""
    declared = declaration["methods"]["m3gl"]
    parameters = m3gl.M3glParameters(**{name: type(default)(declared[name])
                                        for name, default in m3gl.PAPER._asdict().items()})
    if parameters != m3gl.PAPER or set(declared) != set(m3gl.M3glParameters._fields):
        raise ValueError("[methods.m3gl] is %s; m3gl.PAPER is %s"
                         % (declared, m3gl.PAPER._asdict()))
    return parameters


def _read_mcc_parameters(declared_sources):
    """MCC16 as [methods.mcc] of REFERENCES-MCC-DB1A gives it."""
    mcc_declaration, _ = declarations.read(declared_sources.repo_root,
                                           references_mcc.DECLARATION)
    return references_mcc.read_mcc_parameters(mcc_declaration)


def _read_jiang_yau_c(declared_sources, subset_id):
    """c of the Jiang-Yau record of the subset, checked against
    [methods.jiang_yau]."""
    record = declared_sources.read(RECORDED_RANKS["jiang_yau"][0][subset_id])
    recorded = float(record["result"]["settings"]["c"])
    declared = float(declared_sources.declaration["methods"]["jiang_yau"]["c"])
    if recorded != declared or record["provisional"] or record["dirty"]:
        raise ValueError("the Jiang-Yau record has c = %g; [methods] says %g"
                         % (recorded, declared))
    return recorded


def read_a3_setting(declared_sources, s_d):
    """(side, sigma1_px, sigma2_deg) of A3: the setting that step 0 of run 2
    chose, checked against [methods.a3]; sigma1 = factor x s_d."""
    chosen = declared_sources.read("run2_DB1_B")["result"]["chosen"][A3_METHOD]["setting"]
    declared = declared_sources.declaration["methods"]["a3"]
    recorded = (chosen[0], float(chosen[1]), float(chosen[2]))
    if recorded != (declared["side"], float(declared["sigma1_factor"]),
                    float(declared["sigma2_deg"])):
        raise ValueError("run 2 chose %s for A3; [methods.a3] says %s" % (chosen, declared))
    return (math.inf if recorded[0] == "all" else float(recorded[0]), recorded[1] * s_d,
            recorded[2])


def read_comparator_ranks(declared_sources, subset_id, main):
    """{(name, pair, extractor): row} of the comparators: A3 and the
    manuscript from runs 1 and 2, Jiang-Yau and MCC from their runs."""
    out = {key: row for key, row in references_step1.read_comparator_ranks(
        declared_sources, subset_id, main).items() if key[0] in ("A3", "manuscript")}
    for name, (source_keys, kind) in RECORDED_RANKS.items():
        out.update(_read_recorded_ranks(declared_sources, (name, source_keys[subset_id], kind),
                                        set(main)))
    return out


def _read_recorded_ranks(declared_sources, comparator, main_pairs):
    """{(name, pair, extractor): row} from ranks.csv.gz of a run, its
    sha256 checked against the run record."""
    name, source_key, kind = comparator
    record = declared_sources.read(source_key)
    content_sha256 = record["result"]["files_sha256"]["ranks.csv.gz"]
    directory = runfiles.locate_output_dir(declared_sources.derived_root, kind,
                                           record["dataset_id"])
    rows = runfiles.read_gzip_csv(os.path.join(directory, "ranks.csv.gz"), content_sha256)
    return {(name, int(row["pair"]), row["extractor"]): {
        "pair": int(row["pair"]), "finger": row["finger"], "extractor": row["extractor"],
        "n_a": int(row["n_a"]), "n_b": int(row["n_b"]), "G": int(row["G"]),
        "rank": None if row["rank"] == "" else int(row["rank"])}
        for row in rows if int(row["pair"]) in main_pairs}


# ------------------------------------------------------------ per pair
def _measure(inputs):
    """The Measurements of every main-set pair: the pool, then the timing
    pass in this process."""
    main = inputs.loaded_subset["main"]
    logger.info("ranks, E4, the IBM reading and the M3gl choice on %d main-set pairs", len(main))
    _JOB.clear()
    _JOB.update(records=inputs.loaded_subset["e0"]["pairs"],
                lists=inputs.loaded_subset["e0"]["true_pairs"],
                images=inputs.loaded_subset["images"], ctx=inputs.context, k_min=inputs.k_min)
    try:
        parts = _collect_pair_parts(main)
        logger.info("the timing pass")
        times, split = _run_timing_pass(main)
    finally:
        _JOB.clear()
    return Measurements(*parts, times, split)


def _collect_pair_parts(main):
    """The four lists of rows of `_measure_pair`, over the pool."""
    parts = [[], [], [], []]
    for task_parts in pool.run(main, _measure_pair, references_run.SERIAL_VARIABLE):
        for collected, task_rows in zip(parts, task_parts):
            collected.extend(task_rows)
    return parts


def _measure_pair(pair_index):
    """(ranks, E4 rows, the sequential reading, the own choice) of one pair."""
    pair_record = _JOB["records"][pair_index]
    head = corpus.make_pair_head(pair_index, pair_record)
    parts = ([], [], [], [])
    for extractor in templates.EXTRACTORS:
        filter_inputs = _make_filter_inputs(pair_record, extractor)
        orders = {name: rank_anchor_pairs(name, filter_inputs.view) for name in FILTERS}
        fields = dict(head, extractor=extractor)
        parts[0].extend(dict(fields, **row) for row in _describe_ranks(pair_index, filter_inputs,
                                                                       orders))
        parts[1].extend(dict(fields, **row) for row in _search_e4(filter_inputs, orders))
        parts[2].append(dict(fields, **_read_sequentially(filter_inputs, orders["ibm"])))
        parts[3].append(dict(fields, **_choose_as_m3gl(filter_inputs, orders["m3gl"])))
    return parts


def rank_anchor_pairs(name, view):
    """The anchor pairs of the full lists in the order of one filter."""
    context = _JOB["ctx"]
    minutiae_pair = (view.minutiae.minutiae_a, view.minutiae.minutiae_b)
    if name in ibm.ORDERS:
        return ibm.rank_by_order(name, minutiae_pair)
    if name == "m3gl":
        return m3gl.match_locally(minutiae_pair, context["m3gl"])
    if name == "mcc":
        return mcc.rank_by_mcc(minutiae_pair, context["mcc"])
    if name == "jiang_yau":
        return references_run.rank_pair_by_jiang_yau(view.minutiae, references.compute_weights(
            context["levels"], view.extractor, context["c"]))
    if name == "manuscript":
        return filters.rank_anchor_pairs("published", minutiae_pair,
                                         {"published": context["manuscript"]})
    return descriptor.compare(*minutiae_pair, *A3_VARIANT, *context["a3"])


def _describe_ranks(pair_index, filter_inputs, orders):
    """The rank row of each filter: n_a, n_b, G, the rank of the first true
    anchor pair and the length of the list."""
    view = filter_inputs.view
    true_pairs = references_run.find_full_true_pairs(
        _JOB["lists"][str(pair_index)][view.extractor]["delta"], view.minutiae)
    return [dict(references_run.describe_rank(view.minutiae, true_pairs, orders[name]),
                 method=name, list_length=len(orders[name]["anchor_a"])) for name in FILTERS]


def _search_e4(filter_inputs, orders):
    """The E4 rows of one pair and extractor: the exhaustive search, then
    each filter and K."""
    view = filter_inputs.view
    exhaustive = alignment.search(view.make_problem())
    rows = [dict(filter="exhaustive", list="all", candidates=exhaustive["hypotheses"],
                 skipped=0, n=exhaustive["n"], **_check_success(view, exhaustive["T"]))]
    for name in FILTERS:
        rows.extend(_search_filter(filter_inputs, (name, orders[name])))
    return rows


def _search_filter(filter_inputs, named_order):
    name, order = named_order
    rows = []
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


def _read_sequentially(filter_inputs, order):
    """The IBM order verified pair by pair until one reaches k_min: its
    position from 1, its match count and its E4 success; None when none
    does. A pair outside the alignment sets takes its place and is not
    verified."""
    k_min = _JOB["k_min"][filter_inputs.view.extractor]
    for position, verification in enumerate(_verify_in_order(filter_inputs, order), 1):
        if verification is not None and verification["n"] >= k_min:
            return dict(position=position, n=verification["n"],
                        success=_check_success(filter_inputs.view, verification["T"])["success"])
    return {"position": None, "n": None, "success": None}


def _verify_in_order(filter_inputs, order):
    """The verification of each anchor pair of `order`, as a generator; None
    for a pair outside the alignment sets."""
    map_a, map_b = filter_inputs.alignment_map_a, filter_inputs.alignment_map_b
    problem = filter_inputs.view.make_problem()
    for anchor_a, anchor_b in zip(order["anchor_a"], order["anchor_b"]):
        candidate = (map_a[anchor_a], map_b[anchor_b])
        yield (None if min(candidate) < 0 else prefilter.search(
            problem, (np.array([candidate[0]]), np.array([candidate[1]]))))


def _choose_as_m3gl(filter_inputs, matches):
    """M3gl's own choice: the reference pair of M with the largest abs(E),
    and the E4 success of its hypothesis."""
    view = filter_inputs.view
    choice = m3gl.choose_reference(((view.minutiae.minutiae_a, view.minutiae.minutiae_b),
                                    matches), _JOB["ctx"]["m3gl"])
    fields = {"list_length": len(matches["anchor_a"]), "reference": None,
              "reference_count": None, "success": False}
    if choice["best"] < 0:
        return fields
    reference = (int(matches["anchor_a"][choice["best"]]),
                 int(matches["anchor_b"][choice["best"]]))
    candidate_i, candidate_j, _ = _select_candidates(
        {"anchor_a": np.array([reference[0]]), "anchor_b": np.array([reference[1]])}, None,
        filter_inputs)
    verification = prefilter.search(view.make_problem(), (candidate_i, candidate_j))
    return dict(fields, reference="%d-%d" % reference,
                reference_count=int(choice["counts"][choice["best"]]),
                success=_check_success(view, verification["T"])["success"])


def _make_filter_inputs(pair_record, extractor):
    images = _JOB["images"]
    view = references_run.PairView(
        images, pair_record, extractor, _JOB["ctx"]["tol"][extractor],
        references_run.read_pair_minutiae(images, pair_record, extractor))
    return references_step1.FilterInputs(
        view, prefilter.map_alignment_indices(images, pair_record["a"], extractor),
        prefilter.map_alignment_indices(images, pair_record["b"], extractor))


def _check_recorded_ranks(rank_rows, comparator_rows):
    """Each comparator that runs here must rank as its record says."""
    differing = [(row["method"], row["pair"], row["extractor"]) for row in rank_rows
                 if row["method"] in COMPARATOR_FILTERS
                 and row["rank"] != comparator_rows[(row["method"], row["pair"],
                                                     row["extractor"])]["rank"]]
    if differing:
        raise ValueError("%d ranks differ from the recorded ones, for example %s"
                         % (len(differing), differing[:references_step1.N_MISSING_EXAMPLES]))


# ------------------------------------------------------------ times
def _run_timing_pass(main):
    """The times and the split times of every pair, after one warm-up pair."""
    _time_pair(main[0])
    times, split = [], []
    for position, pair_index in enumerate(main):
        pair_times, pair_split = _time_pair(pair_index)
        times.extend(pair_times)
        split.extend(pair_split)
        if (position + 1) % references_step1.LOG_EVERY_PAIRS == 0:
            logger.info("timing: %d of %d pairs", position + 1, len(main))
    return times, split


def _time_pair(pair_index):
    """The times of one pair and both extractors: the exhaustive search,
    each filter whole and its K, the sequential reading, the global step,
    then the split of each filter."""
    pair_record = _JOB["records"][pair_index]
    times, split = [], []
    for extractor in templates.EXTRACTORS:
        filter_inputs = _make_filter_inputs(pair_record, extractor)
        head = {"pair": pair_index, "extractor": extractor}
        times.append(dict(head, **_time_exhaustive(filter_inputs.view)))
        for name in FILTERS:
            times.extend(dict(head, filter=name, **timing)
                         for timing in _time_ranking(name, filter_inputs))
        times.extend(dict(head, **timing) for timing in _time_own_steps(filter_inputs))
        split.extend(dict(head, method=name, **_time_split(name, filter_inputs.view))
                     for name in FILTERS)
    return times, split


def _time_exhaustive(view):
    start_ns = time.perf_counter_ns()
    alignment.search(view.make_problem())
    return {"filter": "exhaustive", **_make_timing("all", 0, time.perf_counter_ns() - start_ns)}


def _time_ranking(name, filter_inputs):
    """The time of the ranking of a filter, then of the search of each K."""
    view = filter_inputs.view
    start_ns = time.perf_counter_ns()
    order = rank_anchor_pairs(name, view)
    filter_ns = time.perf_counter_ns() - start_ns
    timings = []
    for list_length in _JOB["ctx"]["k_list"]:
        start_ns = time.perf_counter_ns()
        candidate_i, candidate_j, _ = _select_candidates(order, list_length, filter_inputs)
        prefilter.search(view.make_problem(), (candidate_i, candidate_j))
        timings.append(_make_timing(prefilter.make_k_label(list_length), filter_ns,
                                    time.perf_counter_ns() - start_ns))
    return timings


def _time_own_steps(filter_inputs):
    """The sequential reading of the IBM order, from its ranking to the
    first pair that reaches k_min, and the global step of M3gl on M."""
    view = filter_inputs.view
    start_ns = time.perf_counter_ns()
    _read_sequentially(filter_inputs, rank_anchor_pairs("ibm", view))
    sequential_ns = time.perf_counter_ns() - start_ns
    matches = rank_anchor_pairs("m3gl", view)
    start_ns = time.perf_counter_ns()
    m3gl.choose_reference(((view.minutiae.minutiae_a, view.minutiae.minutiae_b), matches),
                          _JOB["ctx"]["m3gl"])
    global_ns = time.perf_counter_ns() - start_ns
    return [dict(filter="ibm_sequential", **_make_timing("first", sequential_ns, 0)),
            dict(filter="m3gl_global", **_make_timing("own_choice", global_ns, 0))]


def _time_split(name, view):
    """The times of the features of a, of b, and of the ranking of the pair
    from them. The ranking must equal that of the whole filter."""
    features, features_ns = [], []
    for minutiae in (view.minutiae.minutiae_a, view.minutiae.minutiae_b):
        start_ns = time.perf_counter_ns()
        features.append(_compute_features(name, minutiae))
        features_ns.append(time.perf_counter_ns() - start_ns)
    start_ns = time.perf_counter_ns()
    ranking = _rank_features(name, features, view)
    pairs_ns = time.perf_counter_ns() - start_ns
    whole = rank_anchor_pairs(name, view)
    if not (np.array_equal(ranking["anchor_a"], whole["anchor_a"])
            and np.array_equal(ranking["anchor_b"], whole["anchor_b"])):
        raise RuntimeError("the ranking of %s from its features differs from the whole one" % name)
    return {"features_a_ns": features_ns[0], "features_b_ns": features_ns[1],
            "pairs_ns": pairs_ns}


def _compute_features(name, minutiae):
    """The features of one impression for one filter."""
    context = _JOB["ctx"]
    if name in ibm.ORDERS:
        return ibm.compute_features(minutiae)
    if name == "m3gl":
        return m3gl.compute_triplets(minutiae, context["m3gl"])
    if name == "mcc":
        return mcc.compute_cylinders(minutiae, context["mcc"])
    if name == "jiang_yau":
        return references.compute_jiang_yau_features(minutiae)
    return descriptor.describe(minutiae, *_describe_setting(name))


def _rank_features(name, features, view):
    """The ranking of the pair from the features (a, b) of one filter."""
    context = _JOB["ctx"]
    if name in ibm.ORDERS:
        return ibm.rank_features(name, features)
    if name == "m3gl":
        return m3gl.match_triplets(features, context["m3gl"])
    if name == "mcc":
        return mcc.rank_cylinders(features, context["mcc"])
    if name == "jiang_yau":
        return references.rank_jiang_yau_features(features, references.compute_weights(
            context["levels"], view.extractor, context["c"]))
    setting = context["manuscript"] if name == "manuscript" else context["a3"]
    return descriptor.compare_described(features, _describe_setting(name), setting[1:])


def _describe_setting(name):
    """(region, angle, square side) of the manuscript filter or of A3."""
    if name == "manuscript":
        return (*filters.MODEL, _JOB["ctx"]["manuscript"][0])
    return (*A3_VARIANT, _JOB["ctx"]["a3"][0])


def _make_timing(label, filter_ns, verify_ns):
    return {"list": label, "filter_ns": filter_ns, "verify_ns": verify_ns,
            "total_ns": filter_ns + verify_ns}


# ------------------------------------------------------------ blocks and records
def _build_blocks(declared_sources, inputs, measurements):
    """The result and the times blocks, with the predictions checked on
    DB1_A or the directions recorded on DB1_B."""
    result, timing = _build_result(inputs, measurements), _build_timing(inputs, measurements)
    if inputs.subset_id == TRACKED:
        _check_predictions(result, timing, references_step1.read_committed_check(declared_sources))
    else:
        for block in (result, timing):
            block["directions"] = references_step1.list_directions(
                stats.make_predictions(block["comparisons"]))
    timing["cpu"] = runfiles.read_cpu_model()
    return result, timing


def _build_result(inputs, measurements):
    tables, comparisons = ibm_m3gl_tables.build_ranking_tables(
        measurements.ranks, inputs.comparator_rows, inputs.bootstrap)
    e4_cells, _ = cascades.build_success_cells(measurements.rows, inputs.bootstrap)
    limit_deg = math.degrees(inputs.context["m3gl"].direction_limit_rad)
    return {"label": "Brief RECS-9, " + _label_protocol(inputs.subset_id),
            "settings": _describe_settings(inputs),
            "rotation_limit": references_mcc.describe_rotation_limit(inputs.loaded_subset,
                                                                     limit_deg),
            "ranking": tables, "comparisons": comparisons,
            "m3gl_list_length": ibm_m3gl_tables.describe_list_lengths(
                measurements.ranks, inputs.context["k_list"]),
            "ibm_sequential": ibm_m3gl_tables.describe_sequential(measurements.sequential),
            "m3gl_own_choice": ibm_m3gl_tables.describe_own_choice(measurements.choices),
            "e4": [dict(cell, filter=filter_name, list=list_label, extractor=extractor) for (
                filter_name, list_label, extractor), cell in sorted(e4_cells.items())]}


def _describe_settings(inputs):
    context = inputs.context
    return {"m3gl": context["m3gl"]._asdict(), "c": context["c"],
            "a3": {"side_px": None if math.isinf(context["a3"][0]) else context["a3"][0],
                   "side": "all" if math.isinf(context["a3"][0]) else None,
                   "sigma1_px": context["a3"][1], "sigma2_deg": context["a3"][2]},
            "k_min": inputs.k_min, "tolerances": {extractor: list(tolerances) for
                                                  extractor, tolerances in context["tol"].items()}}


def _build_timing(inputs, measurements):
    """The times block: the time tables, the split, the cascade, p* in three
    modes, I4 and G4, and the times of the sequential reading and of the
    global step."""
    blocks = ibm_m3gl_tables.build_cascade_blocks(
        (measurements.rows, measurements.times, measurements.split), inputs.k_min,
        inputs.bootstrap)
    return dict(blocks, **{"cpu": None,
                           "pass": "one process, one warm-up pair, after all other work"},
                tables=references_step1.build_time_tables(measurements.times),
                split=references_mcc.build_split_tables(measurements.split),
                steps=ibm_m3gl_tables.describe_step_times(
                    (measurements.sequential, measurements.choices), measurements.times))


def _check_predictions(result, timing, check_record):
    """The predictions of the committed DB1_B check, I1, R1 and G1 fixed,
    checked on this run."""
    directions = references_step1.map_directions(check_record["result"]["directions"])
    directions.update({(name, extractor): direction for name, direction
                       in ibm_m3gl_tables.FIXED_DIRECTIONS.items()
                       for extractor in templates.EXTRACTORS})
    result["predictions"] = stats.check_predictions(directions, result["comparisons"])
    timing["predictions"] = stats.check_predictions(
        references_step1.map_directions(check_record["times"]["directions"]),
        timing["comparisons"])


def _read_code(repo_root, loaded_subset):
    code, is_provisional = references_run.read_code(repo_root, MODULES)
    code["descriptor_kernel"] = descriptor.collect_kernel_provenance()
    code["prefilter_kernel"] = prefilter.collect_kernel_provenance()
    return code, bool(is_provisional or loaded_subset["e0"]["record"]["record"]["provisional"])


def _write_files(output, measurements):
    """The sha256 of the files of the result block and of the times block."""
    result_files = runfiles.write_tables(output, {
        "ranks.csv.gz": (RANK_FIELDS, measurements.ranks),
        "e4.csv.gz": (references_step1.E4_FIELDS, measurements.rows),
        "sequential.csv.gz": (SEQUENTIAL_FIELDS, measurements.sequential),
        "own_choice.csv.gz": (CHOICE_FIELDS, measurements.choices)})
    return result_files, runfiles.write_tables(output, {
        "times.csv.gz": (references_step1.TIME_FIELDS, measurements.times),
        "split.csv.gz": (SPLIT_FIELDS, measurements.split)})


def _publish(repo_root, output, step1_report):
    report, timing = step1_report
    record = dict(references_run.make_record(report), times=timing)
    tracked = dict(references_run.make_tracked(report, record), times=timing,
                   kernels={kernel: report.code[kernel] for kernel in references_step1.KERNELS})
    return runfiles.publish(repo_root, output, runfiles.RunRecords(record, tracked))
