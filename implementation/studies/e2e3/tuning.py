"""Step 0 of `experiments/E2E3-DB1A.toml` on fvc2002/DB1_B: the extended grid
of (square, from_x_axis) and the tuned setting.

For each main-set pair, extractor and setting (square side, sigma1, sigma2)
the row keeps n_a, n_b, G and the rank of the first true anchor pair, as
Part A A4 does. The rule of [step0] takes the setting with the highest
hit@20, mean of the two extractors; a tie takes the first setting in the
declared order. A setting on an edge of the grid is still taken, and the
record names the edge.

The settings that Part A A4 also ran must give its rows again; a difference
is a stop. Nothing here reads fvc2002/DB1_A.

Outputs: `derived/recs/tuning/<subset>/` and
`runs/<date>-<subset>-tuning-<rev7>/results.json`.
"""
import logging
import operator
import os
import time
from typing import NamedTuple

import numpy as np

from implementation.common import corpus, declarations, runfiles, stats
from implementation.descriptor import filters, trial
from implementation.extraction import templates
from implementation.studies.e2e3 import e2e3

logger = logging.getLogger(__name__)

MODULE = "implementation/studies/e2e3/tuning.py"
MODULES = (
    "implementation/descriptor/descriptor.py",
    "implementation/studies/development/development.py",
    "implementation/studies/e2e3/e2e3.py",
    MODULE,
)
SUBSET = "fvc2002/DB1_B"
SERIAL_VARIABLE = "TUNING_SERIAL"
SOURCES = ("development_record", "levels_record", "e0_record_DB1_B")
FIELDS = ("pair", "a", "b", "finger", "extractor", "side_px", "sigma1_factor", "sigma1_px",
          "sigma2_deg", "n_a", "n_b", "G", "rank")
_JOB = {}
INTERVAL_LOW_PERCENT = 2.5     # the bounds of the 95 % bootstrap interval
INTERVAL_HIGH_PERCENT = 97.5


class Inputs(NamedTuple):
    """What step 0 reads. `paths`: (repo_root, derived_root)."""
    paths: tuple
    declaration: dict
    declaration_file: dict
    sources: dict
    levels_record: dict
    development_record: dict
    loaded_subset: dict
    s_d: float
    setting_list: list
    bootstrap: stats.FingerBootstrap


class Outputs(NamedTuple):
    result: dict
    rows: list


def run(repo_root, derived_root):
    """Step 0 on fvc2002/DB1_B: (outcome, output_dir, record, tracked path)."""
    started = time.time()
    inputs = _read_inputs(repo_root, derived_root)
    rows = _measure_grid(inputs)
    result = _build_result(inputs, rows, _check_against_part_a(inputs, rows))
    return _write_outputs(inputs, Outputs(result, rows), started)


def _read_inputs(repo_root, derived_root):
    declaration, declaration_file = _read_declaration(repo_root)
    roots = declarations.Roots(repo_root, derived_root)
    sources = declarations.check_sources(declaration, roots, SOURCES)
    levels_record = declarations.read_source(declaration, roots, "levels_record")
    development_record = declarations.read_source(declaration, roots, "development_record")
    loaded_subset = templates.load_subset(roots, SUBSET, declaration)
    s_d = trial.compute_s_d(levels_record)
    setting_list = list_variant_settings(declaration["step0"], s_d)
    return Inputs((repo_root, derived_root), declaration, declaration_file, sources,
                  levels_record, development_record, loaded_subset, s_d, setting_list,
                  stats.draw_bootstrap(stats.read_bootstrap_stream(declaration["statistics"]),
                                       loaded_subset["fingers"]))


def _read_declaration(repo_root):
    declaration, declaration_file = declarations.read(repo_root, e2e3.DECLARATION)
    if declaration["step0"]["subset"] != SUBSET:
        raise ValueError("step 0 runs on %s, not %s" % (SUBSET, declaration["step0"]["subset"]))
    return declaration, declaration_file


def list_variant_settings(step0, s_d):
    """The settings in the declared order: side, then sigma1, then sigma2."""
    return [(square_side_px, sigma1_factor, sigma1_factor * s_d, float(sigma2_deg))
            for square_side_px in step0["square_side_px"]
            for sigma1_factor in step0["sigma1_factors"] for sigma2_deg in step0["sigma2_deg"]]


def _measure_grid(inputs):
    """The grid rows of every main-set pair."""
    loaded_subset = inputs.loaded_subset
    _JOB.clear()
    _JOB.update(records=loaded_subset["e0"]["pairs"], lists=loaded_subset["e0"]["true_pairs"],
                images=loaded_subset["images"],
                sides=list(inputs.declaration["step0"]["square_side_px"]),
                settings=inputs.setting_list)
    try:
        logger.info("%d main-set pairs x %d settings", len(loaded_subset["main"]),
                    len(inputs.setting_list))
        return e2e3.collect_task_rows(loaded_subset["main"], _measure_grid_pair, SERIAL_VARIABLE)
    finally:
        _JOB.clear()


def _measure_grid_pair(pair_index):
    """The rows of one pair, both extractors, at each setting."""
    head = corpus.make_pair_head(pair_index, _JOB["records"][pair_index])
    rows = []
    for extractor in templates.EXTRACTORS:
        pair_minutiae = e2e3.read_pair_minutiae(_JOB, head, extractor)
        for square_side_px in _JOB["sides"]:
            side = e2e3.describe_grid_side(pair_minutiae, filters.MODEL[0], square_side_px)
            rows.extend(_measure_side(pair_minutiae, side))
    return rows


def _measure_side(pair_minutiae, side):
    """The rows of Q+A1 at each setting at one side."""
    fields = dict(pair_minutiae.head, extractor=pair_minutiae.extractor)
    return [dict(fields, sigma1_factor=sigma1_factor, sigma1_px=sigma1_px, sigma2_deg=sigma2_deg,
                 **e2e3.rank_on_side(side, comparison))
            for (_, sigma1_factor, sigma1_px, sigma2_deg), comparison
            in e2e3.compare_at_side(pair_minutiae, side, (filters.MODEL[1], _JOB["settings"]))]


def _check_against_part_a(inputs, rows):
    """The grid of Part A must be the file its record names, and the
    settings it shares with this grid must give its rows again: (checks,
    stops)."""
    logger.info("checks")
    stops = []
    repo_root, derived_root = inputs.paths
    development_directory = declarations.resolve_source_path(
        declarations.Roots(repo_root, derived_root),
        os.path.dirname(inputs.declaration["sources"]["development_record"]))
    grid_bytes, grid_sha256 = e2e3.read_gzip_bytes(
        os.path.join(development_directory, "grid.csv.gz"))
    if grid_sha256 != inputs.development_record["result"]["files_sha256"]["grid.csv.gz"]:
        stops.append("the grid of Part A is not the file its record names")
    n_settings, n_rows, n_rows_differ = check_part_a(rows, e2e3.parse_csv_bytes(grid_bytes))
    if not n_settings or n_rows_differ:
        stops.append("Part A grid: %d settings, %d of %d rows differ"
                     % (n_settings, n_rows_differ, n_rows))
    return {"part_a_settings": n_settings, "part_a_rows": n_rows,
            "part_a_rows_differ": n_rows_differ}, stops


def check_part_a(rows, grid_rows):
    """The settings that Part A A4 also ran: the same n_a, n_b, G and rank.
    Returns (settings compared, rows compared, rows that differ)."""
    want = {(_make_setting_key(row["side_px"], row["sigma1_px"], row["sigma2_deg"]),
             int(row["pair"]), row["extractor"]): (
                 int(row["n_a"]), int(row["n_b"]), int(row["G"]),
                 int(row["rank"]) if row["rank"] else None) for row in grid_rows}
    have = {want_key[0] for want_key in want}
    common = set()
    compared = differ = 0
    for row in rows:
        if row["side_px"] == "all":
            continue
        setting = _make_setting_key(row["side_px"], row["sigma1_px"], row["sigma2_deg"])
        if setting not in have:
            continue
        common.add(setting)
        compared += 1
        differ += int(want.get((setting, row["pair"], row["extractor"]))
                      != (row["n_a"], row["n_b"], row["G"], row["rank"]))
    return len(common), compared, differ


def _make_setting_key(square_side_px, sigma1_px, sigma2_deg):
    return (float(square_side_px), float(sigma1_px), float(sigma2_deg))


def _build_result(inputs, rows, checks_and_stops):
    logger.info("statistics")
    checks, stops = checks_and_stops
    cells = compute_grid_cells(rows, inputs.setting_list, inputs.bootstrap)
    return {"pairs": len(inputs.loaded_subset["main"]), "settings": len(inputs.setting_list),
            "cells": cells, "chosen": _describe_choice(inputs.declaration["step0"], cells),
            "s_d_px": inputs.s_d, "checks": checks, "stops": stops}


def compute_grid_cells(rows, setting_list, bootstrap):
    """hit@20 of each setting for each extractor and their mean, with the
    bootstrap intervals and chance."""
    rows_by_setting = {}
    for row in rows:
        rows_by_setting.setdefault((row["side_px"], row["sigma1_factor"], row["sigma2_deg"]),
                                   []).append(row)
    return [_compute_grid_cell(rows_by_setting[(setting[0], setting[1], setting[3])], setting,
                               bootstrap) for setting in setting_list]


def _compute_grid_cell(setting_rows, setting, bootstrap):
    square_side_px, sigma1_factor, sigma1_px, sigma2_deg = setting
    rows_by_extractor = e2e3.split_by_extractor(setting_rows, operator.itemgetter("pair"))
    e2e3.check_same_pairs(rows_by_extractor)
    cell = {"side_px": square_side_px, "sigma1_factor": sigma1_factor, "sigma1_px": sigma1_px,
            "sigma2_deg": sigma2_deg}
    for extractor, extractor_rows in zip(templates.EXTRACTORS, rows_by_extractor):
        cell[extractor] = _summarise_extractor(extractor_rows, bootstrap)
    cell.update(_compute_mean_of_extractors(rows_by_extractor, bootstrap))
    return cell


def _summarise_extractor(extractor_rows, bootstrap):
    """hit@20 and its interval, chance and the share of pairs with G = 0."""
    finger_indices = stats.find_finger_indices(extractor_rows, bootstrap.fingers)
    return {"hit20": stats.compute_mean_interval(
        stats.compute_hits(extractor_rows, e2e3.HIT_RANK_CUTOFF), finger_indices,
        bootstrap),
            "chance20": float(stats.compute_chances(extractor_rows, e2e3.HIT_RANK_CUTOFF).mean()),
            "share_G0": float(np.mean([row["G"] == 0 for row in extractor_rows]))}


def _compute_mean_of_extractors(rows_by_extractor, bootstrap):
    """hit@20, the mean of the extractors, and its cluster bootstrap
    interval."""
    mean_hits = e2e3.compute_mean_hits(rows_by_extractor)
    bootstrap_means = stats.compute_cluster_bootstrap_means(
        mean_hits, stats.find_finger_indices(rows_by_extractor[0], bootstrap.fingers),
        bootstrap)
    return {"hit20_mean_of_extractors": float(mean_hits.mean()),
            "hit20_mean_interval": {
                "lo": float(np.percentile(bootstrap_means, INTERVAL_LOW_PERCENT)),
                "hi": float(np.percentile(bootstrap_means, INTERVAL_HIGH_PERCENT))}}


def _describe_choice(step0, cells):
    """The setting by the rule of [step0], its ties and its edges."""
    chosen = e2e3.find_first_best(cells)
    chosen_setting = (chosen["side_px"], chosen["sigma1_factor"], chosen["sigma1_px"],
                      chosen["sigma2_deg"])
    return {"square_side_px": chosen["side_px"], "sigma1_factor": chosen["sigma1_factor"],
            "sigma1_px": chosen["sigma1_px"], "sigma2_deg": chosen["sigma2_deg"],
            "hit20_mean_of_extractors": chosen["hit20_mean_of_extractors"],
            "ties": sum(1 for cell in cells if cell["hit20_mean_of_extractors"]
                        == chosen["hit20_mean_of_extractors"]),
            "edges": find_edges(step0, chosen_setting)}


def find_edges(step0, setting):
    """The dimensions in which `setting` lies on an edge of the grid."""
    square_side_px, sigma1_factor, _, sigma2_deg = setting
    return e2e3.find_grid_edges((("square_side_px", step0["square_side_px"], square_side_px),
                                 ("sigma1_factor", step0["sigma1_factors"], sigma1_factor),
                                 ("sigma2_deg", step0["sigma2_deg"], sigma2_deg)))


def _write_outputs(inputs, outputs, started):
    """Write the grid, the record and the tracked record."""
    repo_root, derived_root = inputs.paths
    code, is_provisional = trial.collect_code_provenance(
        repo_root, runfiles.CodeScope(MODULES, SERIAL_VARIABLE))
    output = runfiles.open_output(derived_root, "tuning", SUBSET)
    outputs.result["files_sha256"] = runfiles.write_tables(
        output, {"grid.csv.gz": (FIELDS, outputs.rows)})
    record = dict(
        e2e3.start_record("E2E3 step 0", is_provisional or _is_input_provisional(inputs),
                          inputs.loaded_subset),
        declaration=inputs.declaration_file, code=code, sources_sha256=inputs.sources,
        seed=inputs.declaration["statistics"]["seed"], step0=dict(inputs.declaration["step0"]),
        result=outputs.result, wall_seconds=time.time() - started)
    outcome = runfiles.settle_record(output, record)
    tracked = write_tracked(repo_root, record, len(inputs.loaded_subset["main"]))
    logger.info("%s: %s", outcome, output.output_dir)
    return outcome, output.output_dir, record, tracked


def _is_input_provisional(inputs):
    return (inputs.levels_record["record"]["provisional"]
            or inputs.development_record["record"]["provisional"]
            or e2e3.is_subset_provisional(inputs.loaded_subset))


def write_tracked(repo_root, record, n_genuine):
    tracked = dict(
        e2e3.start_tracked_record(SUBSET, "tuning", record),
        protocol_id="E2E3-DB1A step 0: the extended grid and the tuned setting",
        statistics="hit@20 and chance as [statistics] of the declaration defines "
                   "them; not a registered metric",
        seed=record["seed"], n_genuine=n_genuine, n_impostor=0,
        descriptor_kernel=record["code"]["descriptor_kernel"], step0=record["step0"],
        result=record["result"])
    return runfiles.write_tracked(repo_root, tracked)
