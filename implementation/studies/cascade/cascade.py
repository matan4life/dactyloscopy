"""The cascade of `experiments/CASCADE-DB1A.toml`: the descriptor as a
pre-filter with a fallback to the exhaustive search, computed from the E4
outputs that the two runs on fvc2002/DB1_A recorded.

Stage 1 is the E4 search over the top K candidates of a filter; its kept
transform has n matches. A pair is accepted when n >= k_min of the E0 run.
Otherwise the exhaustive search of the same pair and run is the answer. The
time of a pair is the filter plus the verification, plus the exhaustive time
when the pair falls back. Each part is the time E4 recorded for that pair.

Step 1 of the declaration is `assemble`: it stops and lists what is missing.
Nothing of E4 is computed again. The one new computation reads the images:
the ridge period of the overlap zone at the ground-truth transform, by
`pixels.Pair` as in point 4 of `gt_diagnose`, for the false accepts only.

Outputs: `derived/recs/cascade/<subset>/`; on fvc2002/DB1_A also
`runs/<date>-<subset>-cascade-<rev7>/results.json`. On fvc2002/DB1_B the run
checks the code only and writes no tracked file.
"""
import collections
import datetime
import hashlib
import itertools
import logging
import operator
import os
import time
from typing import NamedTuple

import numpy as np

from implementation.alignment import cascades, pixels, prefilter, transforms
from implementation.common import declarations, pool, runfiles, stats
from implementation.extraction import extraction, templates

logger = logging.getLogger(__name__)

DECLARATION = "experiments/CASCADE-DB1A.toml"
MODULE = "implementation/studies/cascade/cascade.py"
SERIAL_VARIABLE = "CASCADE_SERIAL"
TRACKED = "fvc2002/DB1_A"
# run -> (its key in [sources], the directory of its E4 files under derived/recs)
RUNS = {"fvc2002/DB1_A": {"run1": ("run1_DB1_A", "e2e3"), "run2": ("run2_DB1_A", "tuned")},
        "fvc2002/DB1_B": {"run1": ("run1_DB1_B", "e2e3-check"),
                          "run2": ("run2_DB1_B", "tuned")}}
# the name in [filters] -> (its run, its name in the E4 output); the order of the report
FILTERS = (("manuscript", "run1", "published"), ("prefilter", "run2", "prefilter"),
           ("baseline", "run1", "baseline"), ("random", "run1", "random"))
PREDICTION_LIST = "20"       # [predictions]: K = 20
C2_SHARE = 0.001             # [predictions] C2
C3_SHARE = 0.5               # [predictions] C3: more than half
ROW_FIELDS = ("pair", "a", "b", "finger", "extractor", "filter", "list", "n",
              "stage1_success", "apart_px", "exhaustive_success", "filter_ns", "verify_ns",
              "exhaustive_ns", "accepted", "final_success", "total_ns", "period_px")
_JOB = {}
NS_PER_MS = 1e6
# the figure: its size, its margins and the gap between its two panels
FIGURE_WIDTH_PX = 920
FIGURE_HEIGHT_PX = 420
MARGIN_LEFT_PX = 64
MARGIN_RIGHT_PX = 16
MARGIN_TOP_PX = 64
MARGIN_BOTTOM_PX = 48
PANEL_GAP_PX = 56
PANEL_WIDTH_PX = (FIGURE_WIDTH_PX - MARGIN_LEFT_PX - MARGIN_RIGHT_PX - PANEL_GAP_PX) / 2.0
PANEL_HEIGHT_PX = FIGURE_HEIGHT_PX - MARGIN_TOP_PX - MARGIN_BOTTOM_PX
TIME_AXIS_HEADROOM = 1.08      # the time axis ends 8 % above the longest mean time
SUCCESS_PADDING_SHARE = 0.08   # the success axis extends 8 % of its range on each side,
SUCCESS_PADDING_MIN = 0.005    # and at least this much
LEGEND_MARKER_OFFSET_PX = 4
LEGEND_TEXT_OFFSET_PX = 12
LEGEND_ENTRY_PX = 24           # a legend entry takes 24 px and 8 px per character
LEGEND_CHARACTER_PX = 8
PANEL_TITLE_OFFSET_PX = 6
N_TICKS = 5
TICK_INTERVALS = 4.0           # N_TICKS - 1
TICK_LABEL_GAP_PX = 4
TICK_LABEL_BASELINE_PX = 4
TIME_TICK_LABEL_OFFSET_PX = 16
AXIS_TITLE_OFFSET_PX = 34
POINT_LABEL_OFFSET_PX = 6
CROSS_HALF_SIZE_PX = 5         # the exhaustive search is a cross of 10 px
CROSS_LABEL_DX_PX = 8
CROSS_LABEL_DY_PX = 14
COLOURS = {"manuscript": "#257de0", "prefilter": "#f47230", "baseline": "#00b894",
           "random": "#f2a600"}   # the reference categorical palette, slots 1 to 4


class RunContext(NamedTuple):
    """The arguments of a run, its declaration, the sha256 of its sources,
    the code block, and its start time."""
    repo_root: str
    derived_root: str
    subset_id: str
    declaration: dict
    declaration_file: dict
    sources_sha256: dict
    code: dict
    is_code_provisional: bool
    started: float


class IndexedRuns(NamedTuple):
    """The E4 rows and the times of each run, by (filter, list, extractor, pair)."""
    e4_by_key: dict
    times_by_key: dict


class PairExtractor(NamedTuple):
    pair_index: int
    name_a: str
    name_b: str
    extractor: str


class Cascade(NamedTuple):
    """The rows of step 1, the levels of k_min and the main one, the ridge
    period of each pair with a false accept, the cells, the exhaustive
    search, and whether a run is provisional."""
    rows: list
    levels: dict
    main_level: str
    periods: dict
    cells: list
    exhaustive: list
    is_any_run_provisional: bool


class Axes(NamedTuple):
    """The scales of the figure: the end of the time axis and the range of
    the success axis."""
    time_max_ms: float
    success_min: float
    success_max: float


class Panel(NamedTuple):
    """The panel of one extractor: its left edge and the scales."""
    left_px: float
    extractor: str
    axes: Axes

    def compute_x_px(self, time_ms):
        return self.left_px + time_ms / self.axes.time_max_ms * PANEL_WIDTH_PX

    def compute_y_px(self, success):
        return MARGIN_TOP_PX + (self.axes.success_max - success) / (
            self.axes.success_max - self.axes.success_min) * PANEL_HEIGHT_PX

    def locate(self, cell):
        """The point of a cell: its mean time against its success."""
        return (self.compute_x_px(cell["time_ns"]["mean"] / NS_PER_MS),
                self.compute_y_px(cell["success"]["mean"]))


# ------------------------------------------------------------ run
def run(repo_root, derived_root, subset_id):
    """The cascade on `subset_id`: (outcome, output_dir, record, the path of
    the tracked file or None)."""
    started = time.time()
    check_subset(subset_id)
    declaration, declaration_file = declarations.read(repo_root, DECLARATION)
    roots = declarations.Roots(repo_root, derived_root)
    sources_sha256 = declarations.check_sources(
        declaration, roots, [source_key for source_key, _ in RUNS[subset_id].values()])
    code, is_provisional = extraction.read_provenance()
    if subset_id == TRACKED and code["dirty"] is not False:
        raise ValueError("the cascade on %s runs from a clean tree" % subset_id)
    context = RunContext(repo_root, derived_root, subset_id, declaration, declaration_file,
                         sources_sha256, code, is_provisional, started)
    loaded_subset = templates.load_subset(roots, subset_id, declaration)
    cascade = compute_cascade(context, loaded_subset)
    outcome, output_dir, record = write_outputs(context, loaded_subset, cascade)
    path = write_tracked(context, record, loaded_subset) if subset_id == TRACKED else None
    logger.info("%s: %s", outcome, output_dir)
    return outcome, output_dir, record, path


def check_subset(subset_id):
    if subset_id not in RUNS:
        raise ValueError("the cascade runs on %s only" % ", ".join(RUNS))


def compute_cascade(context, loaded_subset):
    """Step 1, the ridge periods of the false accepts, and the cells."""
    declaration = context.declaration
    bootstrap = stats.draw_bootstrap(stats.read_bootstrap_stream(declaration["statistics"]),
                                     loaded_subset["fingers"])
    levels, main_level = read_k_min_levels(declaration, loaded_subset["e0"]["record"],
                                           context.subset_id)
    logger.info("step 1: the E4 outputs")
    runs = load_runs(context)
    pair_records = loaded_subset["e0"]["pairs"]
    rows = assemble(runs, {pair_index: pair_records[pair_index]
                           for pair_index in loaded_subset["main"]}, make_k_labels(declaration))
    logger.info("step 1: %d rows, nothing missing", len(rows))
    false_accept_indices = find_false_accept_pairs(rows, levels)
    logger.info("the ridge period of %d pairs with a false accept", len(false_accept_indices))
    periods = measure_ridge_periods(false_accept_indices, loaded_subset)
    logger.info("the cells")
    cells = cascades.build_cells(rows, levels, cascades.CascadeSetting(periods, bootstrap))
    return Cascade(rows, levels, main_level, periods, cells,
                   build_exhaustive_cells(rows, bootstrap),
                   any(loaded_run["provisional"] for loaded_run in runs.values()))


def make_k_labels(declaration):
    return [prefilter.make_k_label(None if list_length == "all" else list_length)
            for list_length in declaration["filters"]["K"]]


# ------------------------------------------------------------ sources
def read_k_min_levels(declaration, e0_record, subset_id):
    """{level: {extractor: k_min}} for the main alpha and the sensitivity
    levels of [cascade], each checked against the grid of the E0 record at
    its k. Returns the levels and the name of the main one."""
    subset_name = subset_id.split("/")[1]
    result = e0_record["result"]
    main_level = "alpha %g" % result["alpha"]
    want = {main_level: declaration["cascade"]["k_min_" + subset_name]}
    want.update(declaration["cascade"]["sensitivity_" + subset_name])
    out = {}
    for level, values in want.items():
        key = "k=%g %s" % (result["k"], level.replace(" ", "="))
        got = {extractor: int(result["grid"][key]["k_min"][extractor])
               for extractor in templates.EXTRACTORS}
        if got != {extractor: int(values[extractor]) for extractor in templates.EXTRACTORS}:
            raise ValueError("k_min at %s: the E0 record says %s, the declaration %s"
                             % (key, got, values))
        out[level] = got
    return out, main_level


def load_runs(context):
    """The E4 rows and times of each run, checked against the sha256 that
    its record names."""
    out = {}
    for run_name, (source_key, directory_name) in RUNS[context.subset_id].items():
        record = declarations.read_source(
            context.declaration, declarations.Roots(context.repo_root, context.derived_root),
            source_key)
        out[run_name] = read_e4_outputs(
            runfiles.locate_output_dir(context.derived_root, directory_name, context.subset_id),
            record)
    return out


def read_e4_outputs(e4_output_dir, record):
    e4_sha256, times_sha256 = read_file_digests(record)
    return {"e4": runfiles.read_gzip_csv(os.path.join(e4_output_dir, "e4.csv.gz"), e4_sha256),
            "times": runfiles.read_gzip_csv(os.path.join(e4_output_dir, "times.csv.gz"),
                                            times_sha256),
            "provisional": bool(record.get("provisional")
                                or record.get("record", {}).get("provisional"))}


def read_file_digests(record):
    """The sha256 of e4.csv.gz and times.csv.gz that a run record names."""
    times = record["times"]
    times_sha256 = (times["file_sha256"] if "file_sha256" in times
                    else times["files_sha256"]["times.csv.gz"])
    return record["result"]["files_sha256"]["e4.csv.gz"], times_sha256


# ------------------------------------------------------------ step 1
def assemble(runs, main_pairs, labels):
    """Step 1: for each main-set pair, {pair index: pair record}, extractor,
    filter and K, the stage-1 row, the exhaustive row of its run and the
    three times. Raises with the list of what is missing, and when the
    exhaustive success of the two runs differs for a pair."""
    indexed = IndexedRuns(
        {run_name: _index_rows_by_key(loaded_run["e4"], run_name + " e4")
         for run_name, loaded_run in runs.items()},
        {run_name: _index_rows_by_key(loaded_run["times"], run_name + " times")
         for run_name, loaded_run in runs.items()})
    missing = collections.Counter()
    rows = []
    for (pair_index, pair_record), extractor in itertools.product(
        main_pairs.items(), templates.EXTRACTORS):
        pair = PairExtractor(pair_index, pair_record["a"], pair_record["b"], extractor)
        pair_rows, pair_missing = assemble_pair(indexed, pair, labels)
        rows.extend(pair_rows)
        missing.update(pair_missing)
    if missing:
        lines = ["%s %s K=%s %s: %d pairs" % (missing_key + (count,))
                 for missing_key, count in sorted(missing.items())]
        raise ValueError("step 1: the E4 outputs lack rows:\n  " + "\n  ".join(lines))
    return rows


def _index_rows_by_key(rows, label):
    out = {}
    for row in rows:
        key = (row["filter"], row["list"], row["extractor"], int(row["pair"]))
        if key in out:
            raise ValueError("%s: two rows for %s" % (label, key))
        out[key] = row
    return out


def assemble_pair(indexed, pair, labels):
    """The rows of one pair and extractor, and the keys of what is missing."""
    exhaustive, missing = find_exhaustive_rows(indexed, pair)
    rows = []
    for (filter_name, run_name, e4_filter), label in itertools.product(FILTERS, labels):
        key = (e4_filter, label, pair.extractor, pair.pair_index)
        row, times_row = (indexed.e4_by_key[run_name].get(key),
                          indexed.times_by_key[run_name].get(key))
        if not _is_complete(row, times_row) or run_name not in exhaustive:
            missing.append((run_name, e4_filter, label, pair.extractor))
            continue
        exhaustive_row, exhaustive_times = exhaustive[run_name]
        rows.append(
            {"pair": pair.pair_index, "a": pair.name_a, "b": pair.name_b, "finger": row["finger"],
             "extractor": pair.extractor, "filter": filter_name, "list": label,
             "n": int(row["n"]), "stage1_success": row["success"] == "True",
             "apart_px": _parse_float_or_none(row["apart_px"]),
             "exhaustive_success": exhaustive_row["success"] == "True",
             "filter_ns": int(times_row["filter_ns"]), "verify_ns": int(times_row["verify_ns"]),
             "exhaustive_ns": int(exhaustive_times["total_ns"])})
    return rows, missing


def find_exhaustive_rows(indexed, pair):
    """The exhaustive row and times of each run for one pair and extractor,
    and the keys of what is missing. Raises when a row names another pair,
    or when the exhaustive success of the two runs differs."""
    exhaustive, missing = {}, []
    key = ("exhaustive", "all", pair.extractor, pair.pair_index)
    for run_name in indexed.e4_by_key:
        exhaustive_row = indexed.e4_by_key[run_name].get(key)
        exhaustive_times = indexed.times_by_key[run_name].get(key)
        if not _is_complete(exhaustive_row, exhaustive_times):
            missing.append((run_name, "exhaustive", "all", pair.extractor))
            continue
        if (exhaustive_row["a"], exhaustive_row["b"]) != (pair.name_a, pair.name_b):
            raise ValueError("%s: E4 row of pair %d is %s, %s" % (
                run_name, pair.pair_index, exhaustive_row["a"], exhaustive_row["b"]))
        exhaustive[run_name] = (exhaustive_row, exhaustive_times)
    if len(exhaustive) == len(indexed.e4_by_key) and len(
            {row_and_times[0]["success"] for row_and_times in exhaustive.values()}) > 1:
        raise ValueError("pair %d, %s: the exhaustive success of the two runs differs"
                         % (pair.pair_index, pair.extractor))
    return exhaustive, missing


def _is_complete(row, times_row):
    return (row is not None and times_row is not None and row["n"] != ""
            and row["success"] in ("True", "False")
            and all(times_row[field] != "" for field in ("filter_ns", "verify_ns", "total_ns")))


def _parse_float_or_none(value):
    return None if value in ("", None) else float(value)


# ------------------------------------------------------------ the cascade
def find_false_accept_pairs(rows, levels):
    """The pairs that are a false accept in some cell at some level."""
    return sorted({row["pair"] for row in rows if any(
        cascades.compute_outcome(row, k_min[row["extractor"]])[2] for k_min in levels.values())})


def build_exhaustive_cells(rows, bootstrap):
    """The exhaustive search of each run and extractor, over the main set,
    with intervals of the stats.FingerBootstrap `bootstrap`."""
    run_of_filter = {filter_name: run_name for filter_name, run_name, _ in FILTERS}
    seen, out = set(), []
    for row in rows:
        seen.add((run_of_filter[row["filter"]], row["extractor"]))
    for run_name, extractor in sorted(seen):
        filter_name = next(filter_name for filter_name, filter_run, _ in FILTERS
                           if filter_run == run_name)
        cell_rows = [row for row in rows if row["filter"] == filter_name
                     and row["extractor"] == extractor and row["list"] == rows[0]["list"]]
        out.append(
            {"run": run_name, "extractor": extractor, "pairs": len(cell_rows),
             "success": bootstrap.compute_row_interval(
                 cell_rows, operator.itemgetter("exhaustive_success")),
             "time_ns": cascades.compute_mean_and_median(
                 [row["exhaustive_ns"] for row in cell_rows])})
    return out


# ------------------------------------------------------------ ridge period
def measure_ridge_periods(pair_indices, loaded_subset):
    """{pair: the ridge period of its overlap zone at the ground-truth
    transform, or None}, as point 4 of the E0 diagnostic."""
    from PIL import Image
    pair_records = loaded_subset["e0"]["pairs"]
    names = sorted(
        {pair_records[pair_index][key] for pair_index in pair_indices for key in ("a", "b")})
    gray = {name: np.asarray(Image.open(os.path.join(loaded_subset["res"]["subset_dir"],
                                                     name)).convert("L"), np.float64)
            for name in names}
    _JOB.clear()
    _JOB.update(pairs=pair_records, images=loaded_subset["images"], gray=gray)
    try:
        return dict(pool.run(list(pair_indices), _run_period_task, SERIAL_VARIABLE))
    finally:
        _JOB.clear()


def _run_period_task(pair_index):
    pair_record = _JOB["pairs"][pair_index]
    pixel_pair = pixels.Pair(
        _JOB["gray"], transforms.ImagePair(_JOB["images"], pair_record["a"], pair_record["b"]),
        tuple(pair_record["transform"]))
    return pair_index, (float(pixel_pair.period) if pixel_pair.ok else None)


# ------------------------------------------------------------ outputs
def write_outputs(context, loaded_subset, cascade):
    """The rows, the figure and the record, settled against the kept ones:
    (outcome, output_dir, record)."""
    result = describe_result(context.subset_id, cascade)
    record = build_record(context, loaded_subset, cascade)
    output = runfiles.open_output(context.derived_root, "cascade", context.subset_id)
    result["files_sha256"] = write_files(output.partial_dir, context.subset_id, cascade)
    record["result"] = result
    return (runfiles.settle_timed_record(output, record, context.started), output.output_dir,
            record)


def describe_result(subset_id, cascade):
    return {"label": ("the cascade from the recorded E4 outputs"
                      + ("" if subset_id == TRACKED else "; a check of the code, no decision")),
            "k_min": cascade.levels, "main_level": cascade.main_level,
            "periods": {"pairs": len(cascade.periods), "without_period": sum(
                period is None for period in cascade.periods.values())},
            "exhaustive": cascade.exhaustive, "cells": cascade.cells,
            "pays_off": cascades.list_payoffs(cascade.cells, cascade.main_level),
            "predictions": check_predictions(cascade.cells, cascade.main_level)}


# ------------------------------------------------------------ predictions
def check_predictions(cells, main_level):
    """C1 to C4 of the declaration at the main level."""
    cell_by_key = {(cell["filter"], cell["list"], cell["extractor"]): cell for cell in cells
                   if cell["level"] == main_level}
    return {"C1": check_c1(cell_by_key), "C2": check_c2(cell_by_key),
            "C3": check_c3(cell_by_key), "C4": check_c4(cell_by_key)}


def _find_cell(cell_by_key, filter_name, extractor):
    return cell_by_key[(filter_name, PREDICTION_LIST, extractor)]


def check_c1(cell_by_key):
    """With mindtct, the manuscript cascade is faster than the exhaustive search."""
    cell = _find_cell(cell_by_key, "manuscript", "mindtct")
    mindtct_cell = {"mean_ns": cell["time_ns"]["mean"],
                    "exhaustive_mean_ns": cell["exhaustive_ns"]["mean"],
                    "holds": cell["time_ns"]["mean"] < cell["exhaustive_ns"]["mean"]}
    return {"extractors": {"mindtct": mindtct_cell}, "holds": mindtct_cell["holds"]}


def check_c2(cell_by_key):
    """The manuscript cascade has false accepts above C2_SHARE of the pairs."""
    per_extractor = {}
    for extractor in templates.EXTRACTORS:
        share = _find_cell(cell_by_key, "manuscript", extractor)["false_accepts"]["share"]
        per_extractor[extractor] = {"share": share, "holds": share > C2_SHARE}
    return _check_both_extractors(per_extractor)


def check_c3(cell_by_key):
    """More than half of the false accepts of the manuscript cascade lie
    about one ridge period from the ground truth."""
    per_extractor = {}
    for extractor in templates.EXTRACTORS:
        cell = _find_cell(cell_by_key, "manuscript", extractor)
        false_accepts, one_ridge = cell["false_accepts"]["count"], cell["one_ridge"]
        per_extractor[extractor] = {
            "false_accepts": false_accepts, "about_one_ridge": one_ridge["count"],
            "share": one_ridge["share_of_false_accepts"],
            "holds": None if not false_accepts else one_ridge["share_of_false_accepts"] > C3_SHARE}
    return _check_both_extractors(per_extractor)


def check_c4(cell_by_key):
    """The manuscript cascade is not faster than the baseline cascade."""
    per_extractor = {}
    for extractor in templates.EXTRACTORS:
        manuscript_mean_ns = _find_cell(cell_by_key, "manuscript", extractor)["time_ns"]["mean"]
        baseline_mean_ns = _find_cell(cell_by_key, "baseline", extractor)["time_ns"]["mean"]
        per_extractor[extractor] = {"manuscript_mean_ns": manuscript_mean_ns,
                                    "baseline_mean_ns": baseline_mean_ns,
                                    "holds": manuscript_mean_ns >= baseline_mean_ns}
    return _check_both_extractors(per_extractor)


def _check_both_extractors(per_extractor):
    holds_values = [extractor_cell["holds"] for extractor_cell in per_extractor.values()]
    is_holding = (False if False in holds_values
                  else (True if all(value is True for value in holds_values) else None))
    return {"extractors": per_extractor, "holds": is_holding}


def build_record(context, loaded_subset, cascade):
    """The record of the run without its result."""
    code = context.code
    code["modules"] = runfiles.hash_modules(context.repo_root, (MODULE,))
    is_provisional = bool(context.is_code_provisional
                          or loaded_subset["e0"]["record"]["record"]["provisional"]
                          or cascade.is_any_run_provisional)
    return {
        "record": {"kind": "cascade" if context.subset_id == TRACKED
                   else "cascade, check of the code",
                   "created": datetime.date.today().isoformat(), "provisional": is_provisional},
        "declaration": context.declaration_file, "dataset": loaded_subset["dataset"],
        "manifests_verified_before_run": loaded_subset["verified"],
        "inputs": loaded_subset["inputs"], "code": code,
        "sources_sha256": context.sources_sha256}


def write_files(partial, subset_id, cascade):
    """Writes the rows with their outcome at the main level and the figure;
    returns their sha256."""
    flat_rows = [describe_outcome(row, cascade) for row in cascade.rows]
    svg = draw_figure_svg([cell for cell in cascade.cells if cell["level"] == cascade.main_level],
                          cascade.exhaustive,
                          "%s: the cascade, k_min at %s" % (subset_id, cascade.main_level))
    with open(os.path.join(partial, "figure.svg"), "w", encoding="utf-8", newline="\n") as file:
        file.write(svg)
    return {"rows.csv.gz": runfiles.write_gzip_csv(os.path.join(partial, "rows.csv.gz"),
                                                   ROW_FIELDS, flat_rows),
            "figure.svg": hashlib.sha256(svg.encode("utf-8")).hexdigest()}


def describe_outcome(row, cascade):
    """The row with its outcome at the main level and the ridge period of its pair."""
    is_accepted, is_final_success, _, total_ns = cascades.compute_outcome(
        row, cascade.levels[cascade.main_level][row["extractor"]])
    return dict(row, accepted=is_accepted, final_success=is_final_success, total_ns=total_ns,
                period_px=cascade.periods.get(row["pair"]))


def write_tracked(context, record, loaded_subset):
    """runs/<id>/results.json, or the one kept there."""
    run_id = runfiles.make_run_id("cascade", context.subset_id, record["code"]["revision"])
    return runfiles.write_tracked(context.repo_root, dict(
        {"run_id": run_id}, **describe_tracked_run(context, record, loaded_subset)))


def describe_tracked_run(context, record, loaded_subset):
    code = record["code"]
    return {
        "dataset_id": context.subset_id, "set": record["dataset"]["set"],
        "protocol_id": "CASCADE-DB1A: the cascade from the recorded E4 outputs",
        "declaration": context.declaration_file, "metric_id": None,
        "statistics": "the success of E4 and the recorded times; not a registered metric",
        "code_revision": code["revision"], "dirty": code["dirty"],
        "provisional": record["record"]["provisional"],
        "seed": context.declaration["statistics"]["seed"],
        "n_genuine": len(loaded_subset["main"]), "n_impostor": 0,
        "tools": loaded_subset["inputs"],
        "manifests_verified_before_run": loaded_subset["verified"],
        "sources_sha256": context.sources_sha256, "result": record["result"],
        "wall_seconds": record["wall_seconds"]}


# ------------------------------------------------------------ figure
def draw_figure_svg(main_cells, exhaustive, title):
    """An SVG: final success against mean time per pair, one panel per
    extractor, one point per (filter, K) of `main_cells`, the cells at the
    main level; the exhaustive search of each run is a cross."""
    axes = find_axes(main_cells, exhaustive)
    lines = draw_heading(title)
    for panel_index, extractor in enumerate(templates.EXTRACTORS):
        panel = Panel(MARGIN_LEFT_PX + panel_index * (PANEL_WIDTH_PX + PANEL_GAP_PX), extractor,
                      axes)
        lines.extend(draw_axes(panel))
        for filter_name in COLOURS:
            lines.extend(draw_filter(panel, [cell for cell in main_cells
                                             if cell["filter"] == filter_name
                                             and cell["extractor"] == extractor]))
        lines.extend(draw_exhaustive_crosses(panel, exhaustive))
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def find_axes(main_cells, exhaustive):
    """The time axis to the longest mean time and some headroom; the success
    axis over the range of success with some padding, at most to 1."""
    times_ms = (
        [cell["time_ns"]["mean"] / NS_PER_MS for cell in main_cells]
        + [exhaustive_cell["time_ns"]["mean"] / NS_PER_MS for exhaustive_cell in exhaustive])
    successes = ([cell["success"]["mean"] for cell in main_cells]
                 + [exhaustive_cell["success"]["mean"] for exhaustive_cell in exhaustive])
    time_max_ms = max(times_ms) * TIME_AXIS_HEADROOM
    success_min, success_max = min(successes), max(successes)
    padding = max((success_max - success_min) * SUCCESS_PADDING_SHARE, SUCCESS_PADDING_MIN)
    return Axes(time_max_ms, success_min - padding, min(1.0, success_max + padding))


def draw_heading(title):
    """The opening of the SVG, its background, the title and the legend."""
    lines = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
             'font-family="sans-serif" font-size="12">' % (FIGURE_WIDTH_PX, FIGURE_HEIGHT_PX),
             '<rect width="%d" height="%d" fill="#ffffff"/>' % (FIGURE_WIDTH_PX, FIGURE_HEIGHT_PX),
             '<text x="%d" y="20" font-size="14" fill="#191919">%s</text>'
             % (MARGIN_LEFT_PX, title)]
    legend_x_px = MARGIN_LEFT_PX
    for filter_name, colour in COLOURS.items():
        lines.append('<circle cx="%.1f" cy="40" r="4" fill="%s"/>'
                     % (legend_x_px + LEGEND_MARKER_OFFSET_PX, colour))
        lines.append('<text x="%.1f" y="44" fill="#191919">%s</text>'
                     % (legend_x_px + LEGEND_TEXT_OFFSET_PX, filter_name))
        legend_x_px += LEGEND_ENTRY_PX + LEGEND_CHARACTER_PX * len(filter_name)
    lines.append('<text x="%.1f" y="44" fill="#191919">&#215; exhaustive</text>'
                 % (legend_x_px + LEGEND_MARKER_OFFSET_PX))
    return lines


def draw_axes(panel):
    """The name of the extractor, the ticks and the title of the time axis."""
    lines = ['<text x="%.1f" y="%d" fill="#666666">%s</text>'
             % (panel.left_px, MARGIN_TOP_PX - PANEL_TITLE_OFFSET_PX, panel.extractor)]
    for tick in range(N_TICKS):
        lines.extend(draw_tick(panel, tick))
    lines.append('<text x="%.1f" y="%d" text-anchor="middle" fill="#666666">'
                 'mean time per pair, ms</text>'
                 % (panel.left_px + PANEL_WIDTH_PX / 2.0,
                    MARGIN_TOP_PX + PANEL_HEIGHT_PX + AXIS_TITLE_OFFSET_PX))
    return lines


def draw_tick(panel, tick):
    """The grid line and the label of one tick of success, and the label of
    one tick of time."""
    axes = panel.axes
    success_tick = axes.success_min + (axes.success_max - axes.success_min) * tick / TICK_INTERVALS
    time_tick_ms = axes.time_max_ms * tick / TICK_INTERVALS
    return ['<line x1="%.1f" x2="%.1f" y1="%.1f" y2="%.1f" stroke="#e7e7e7"/>'
            % (panel.left_px, panel.left_px + PANEL_WIDTH_PX, panel.compute_y_px(success_tick),
               panel.compute_y_px(success_tick)),
            '<text x="%.1f" y="%.1f" text-anchor="end" fill="#666666">%.3f</text>'
            % (panel.left_px - TICK_LABEL_GAP_PX,
               panel.compute_y_px(success_tick) + TICK_LABEL_BASELINE_PX, success_tick),
            '<text x="%.1f" y="%d" text-anchor="middle" fill="#666666">%.1f</text>'
            % (panel.compute_x_px(time_tick_ms),
               MARGIN_TOP_PX + PANEL_HEIGHT_PX + TIME_TICK_LABEL_OFFSET_PX, time_tick_ms)]


def draw_filter(panel, filter_cells):
    """The line of one filter through its points, and the labels of its
    first and last K."""
    if not filter_cells:
        return []
    filter_name = filter_cells[0]["filter"]
    colour = COLOURS[filter_name]
    points = [panel.locate(cell) for cell in filter_cells]
    lines = ['<polyline points="%s" fill="none" stroke="%s" stroke-width="2"/>'
             % (" ".join("%.1f,%.1f" % point for point in points), colour)]
    for cell, (point_x_px, point_y_px) in zip(filter_cells, points):
        lines.append('<circle cx="%.1f" cy="%.1f" r="4" fill="%s" stroke="#ffffff" '
                     'stroke-width="2"><title>%s, K = %s: success %.4f, %.2f ms</title>'
                     '</circle>'
                     % (point_x_px, point_y_px, colour, filter_name, cell["list"],
                        cell["success"]["mean"], cell["time_ns"]["mean"] / NS_PER_MS))
    for cell in (filter_cells[0], filter_cells[-1]):
        point_x_px, point_y_px = panel.locate(cell)
        lines.append('<text x="%.1f" y="%.1f" font-size="10" fill="#666666">K %s</text>'
                     % (point_x_px + POINT_LABEL_OFFSET_PX, point_y_px - POINT_LABEL_OFFSET_PX,
                        cell["list"]))
    return lines


def draw_exhaustive_crosses(panel, exhaustive):
    """A cross and the name of the run for the exhaustive search of each run."""
    lines = []
    for exhaustive_cell in exhaustive:
        if exhaustive_cell["extractor"] != panel.extractor:
            continue
        point_x_px, point_y_px = panel.locate(exhaustive_cell)
        lines.append('<path d="M%.1f %.1fl10 10m0 -10l-10 10" stroke="#191919" '
                     'stroke-width="2"><title>exhaustive, %s: success %.4f, %.2f ms</title>'
                     '</path>' % (point_x_px - CROSS_HALF_SIZE_PX, point_y_px - CROSS_HALF_SIZE_PX,
                                  exhaustive_cell["run"], exhaustive_cell["success"]["mean"],
                                  exhaustive_cell["time_ns"]["mean"] / NS_PER_MS))
        lines.append('<text x="%.1f" y="%.1f" font-size="10" fill="#191919">%s</text>'
                     % (point_x_px + CROSS_LABEL_DX_PX, point_y_px + CROSS_LABEL_DY_PX,
                        exhaustive_cell["run"]))
    return lines
