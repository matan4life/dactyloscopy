"""The tolerance area: an analysis after the result, on fvc2002/DB1_B only.

The question: does the hit@20 of the descriptor follow the product of the
two windows, sigma1 x sigma2, more than each window on its own?

1. The grids already computed on DB1_B: Part A A4 (d72bf8c), step 0 of
   experiments/E2E3-DB1A.toml (35aeec9) and step 0 of
   experiments/E2E3-DB1A-tuned.toml (ec25619). Each grid file must digest to
   the sha256 that its committed run record names. For each grid, angle
   (from_x_axis, from_minutia_direction) and side (160, all): for each
   sigma2, the sigma1 with the best hit@20 (mean of the two extractors; a
   tie takes the smaller sigma1) and the product; and every cell, the curve.
   The plateau is the set of cells whose hit@20 is at least that of the best
   minus the standard deviation of the bootstrap means of the best, as in
   Part A A4.
2. Random candidates: for each anchor pair (i, j) and each neighbour k of
   i, the number of neighbours l of j inside both windows, the
   compatibility of step 5 of docs/descriptor.md. The mean over k, then
   over the wrong and over the true anchor pairs of each comparison, then
   over the comparisons. At the windows of the earlier draft (9 px, 48 deg)
   and at the windows that step 0 of the tuned run chose, for both angles
   and both sides.

Nothing is tuned here. Nothing reads fvc2002/DB1_A.

Outputs: `derived/recs/tolerance-area/<subset>/` and
`runs/<date>-<subset>-tolerance-area-<rev7>/results.json`.
"""
import itertools
import json
import logging
import os
import time
from typing import NamedTuple

import numpy as np

from implementation.common import corpus, declarations, runfiles, stats
from implementation.descriptor import descriptor, truth
from implementation.extraction import extraction, templates
from implementation.studies.e2e3 import e2e3
from implementation.studies.e2e3 import tuned

logger = logging.getLogger(__name__)

MODULE = "implementation/studies/e2e3/tolerance_area.py"
SUBSET = "fvc2002/DB1_B"
SERIAL_VARIABLE = "TOLERANCE_AREA_SERIAL"
GRIDS = (("part_a", "runs/20261201-fvc2002_DB1_B-development-d72bf8c/results.json",
          "derived/recs/development/fvc2002_DB1_B/grid.csv.gz"),
         ("first_step0", "runs/20261202-fvc2002_DB1_B-tuning-35aeec9/results.json",
          "derived/recs/tuning/fvc2002_DB1_B/grid.csv.gz"),
         ("tuned_step0", "runs/20261202-fvc2002_DB1_B-tuned-ec25619/results.json",
          "derived/recs/tuned/fvc2002_DB1_B/grid.csv.gz"))
ANGLES = ("from_x_axis", "from_minutia_direction")
SIDES = (160.0, "all")
DRAFT_WINDOWS = (9.0, 48.0)      # the earlier draft; see docs/descriptor.md, Parameters
CURVE_FIELDS = ("grid", "angle", "side_px", "sigma1_px", "sigma2_deg", "product",
                "hit20_mindtct", "hit20_iso_extract", "hit20_mean", "on_plateau")
_JOB = {}
OPEN_DIRECTION_WINDOW_DEG = 180.0    # sigma2 at 180 deg accepts every direction


class Inputs(NamedTuple):
    """What the analysis reads. `paths`: (repo_root, derived_root)."""
    paths: tuple
    declaration_file: dict
    sources: dict
    loaded_subset: dict
    seed: int
    bootstrap: stats.FingerBootstrap


class Outputs(NamedTuple):
    result: dict
    curve: list


class CandidateRegions(NamedTuple):
    """The regions of a pair at one angle and side, the number of neighbours
    in each, and whether each anchor pair, by region positions, is true."""
    description_a: dict
    description_b: dict
    n_neighbours_a: int
    n_neighbours_b: int
    is_true: np.ndarray


def run(repo_root, derived_root):
    """The tolerance area on fvc2002/DB1_B: (outcome, output_dir, record,
    tracked path)."""
    started = time.time()
    inputs = _read_inputs(repo_root, derived_root)
    grids, digests, curve = _analyse_grids(inputs)
    windows = _read_windows(repo_root)
    candidate_rows = _count_candidates_of_main_set(inputs, windows)
    result = {"label": "an analysis after the result, on fvc2002/DB1_B only; report only",
              "grids_sha256": digests, "grids": grids,
              "windows": {angle: {label: list(window) for label, window in angle_windows.items()}
                          for angle, angle_windows in windows.items()},
              "candidates": build_candidate_table(candidate_rows, inputs.bootstrap)}
    return _write_outputs(inputs, Outputs(result, curve), started)


def _read_inputs(repo_root, derived_root):
    declaration, declaration_file = declarations.read(repo_root, tuned.DECLARATION)
    roots = declarations.Roots(repo_root, derived_root)
    sources = declarations.check_sources(declaration, roots, ("levels_record", "e0_record_DB1_B"))
    loaded_subset = templates.load_subset(roots, SUBSET, declaration)
    statistics = declaration["statistics"]
    return Inputs((repo_root, derived_root), declaration_file, sources, loaded_subset,
                  statistics["seed"], stats.draw_bootstrap(
                      stats.read_bootstrap_stream(statistics), loaded_subset["fingers"]))


# ------------------------------------------------------------ 1. the grids
def _analyse_grids(inputs):
    """The table of each grid, angle and side: (tables, sha256 of each grid,
    curve rows)."""
    logger.info("1. the grids")
    grids, digests, curve = {}, {}, []
    for grid in GRIDS:
        name = grid[0]
        rows, digests[name] = read_grid(inputs.paths, grid)
        grids[name], grid_curve = _analyse_grid(name, rows, inputs.bootstrap)
        curve.extend(grid_curve)
    return grids, digests, curve


def read_grid(paths, grid):
    """The rows of a grid file, (name, record path, path), after its digest is
    checked against the committed run record: (rows, sha256)."""
    repo_root, derived_root = paths
    _, record_path, path = grid
    with open(os.path.join(repo_root, record_path), encoding="utf-8") as file:
        want = json.load(file)["result"]["files_sha256"]["grid.csv.gz"]
    grid_bytes, got = e2e3.read_gzip_bytes(
        declarations.resolve_source_path(declarations.Roots(repo_root, derived_root), path))
    if got != want:
        raise ValueError("%s digests to %s, %s says %s" % (path, got, record_path, want))
    rows = e2e3.parse_csv_bytes(grid_bytes)
    for row in rows:
        row.setdefault("method", "square, from_x_axis")
        row["rank"] = int(row["rank"]) if row["rank"] else None
    return rows, got


def _analyse_grid(name, rows, bootstrap):
    """The table of each angle and side of one grid, and its curve rows."""
    tables, curve = {}, []
    for angle, square_side_px in itertools.product(ANGLES, SIDES):
        cells = compute_window_cells(rows, (angle, square_side_px), bootstrap)
        grid_table = build_grid_table(cells)
        if grid_table is None:
            continue
        tables["%s, side %s" % (angle, square_side_px)] = grid_table
        curve.extend({"grid": name, "angle": angle, "side_px": square_side_px,
                      "sigma1_px": cell["sigma1_px"], "sigma2_deg": cell["sigma2_deg"],
                      "product": cell["product"], "hit20_mindtct": cell["hit20"]["mindtct"],
                      "hit20_iso_extract": cell["hit20"]["iso-extract"],
                      "hit20_mean": cell["hit20_mean"], "on_plateau": cell["on_plateau"]}
                     for cell in cells)
    return tables, curve


def compute_window_cells(rows, angle_side, bootstrap):
    """hit@20 of each (sigma1, sigma2) of one (angle, side), with the
    bootstrap standard deviation of the mean of the two extractors."""
    angle, square_side_px = angle_side
    method = "square, %s" % angle
    rows_by_window = {}
    for row in rows:
        if row["method"] == method and e2e3.parse_side_px(row["side_px"]) == square_side_px:
            rows_by_window.setdefault((float(row["sigma1_px"]), float(row["sigma2_deg"])),
                                      []).append(row)
    return [_compute_window_cell(window, window_rows, bootstrap)
            for window, window_rows in sorted(rows_by_window.items())]


def _compute_window_cell(window, window_rows, bootstrap):
    sigma1_px, sigma2_deg = window
    rows_by_extractor = e2e3.split_by_extractor(window_rows, lambda row: int(row["pair"]))
    e2e3.check_same_pairs(rows_by_extractor)
    mean_hits = e2e3.compute_mean_hits(rows_by_extractor)
    bootstrap_means = stats.compute_bootstrap_means(mean_hits, stats.find_finger_indices(
        rows_by_extractor[0], bootstrap.fingers), bootstrap)
    return {"sigma1_px": sigma1_px, "sigma2_deg": sigma2_deg, "product": sigma1_px * sigma2_deg,
            "hit20": {extractor: e2e3.compute_hit20(extractor_rows) for extractor, extractor_rows
                      in zip(templates.EXTRACTORS, rows_by_extractor)},
            "hit20_mean": float(mean_hits.mean()), "se": float(np.std(bootstrap_means, ddof=1)),
            "pairs": len(rows_by_extractor[0])}


def build_grid_table(cells):
    """For each sigma2: the sigma1 with the best hit@20 and the product; the
    best cell; the plateau."""
    if not cells:
        return None
    rows = [_find_best_sigma1(cells, sigma2_deg)
            for sigma2_deg in sorted({cell["sigma2_deg"] for cell in cells})]
    best = _find_best_cell(cells)
    plateau = [cell for cell in cells if cell["hit20_mean"] >= best["hit20_mean"] - best["se"]]
    for cell in cells:
        cell["on_plateau"] = cell in plateau
    return {"by_sigma2": rows,
            "best": {field: best[field]
                     for field in ("sigma1_px", "sigma2_deg", "product", "hit20_mean", "se")},
            "plateau": [[cell["sigma1_px"], cell["sigma2_deg"], cell["product"],
                         cell["hit20_mean"]] for cell in plateau],
            "best_products_below_180": _summarise_finite_products(rows)}


def _find_best_sigma1(cells, sigma2_deg):
    """The sigma1 with the best hit@20 at one sigma2; a tie takes the smaller
    sigma1."""
    sigma2_cells = [cell for cell in cells if cell["sigma2_deg"] == sigma2_deg]
    top = max(cell["hit20_mean"] for cell in sigma2_cells)
    best = min((cell for cell in sigma2_cells if cell["hit20_mean"] == top),
               key=lambda cell: cell["sigma1_px"])
    return {"sigma2_deg": sigma2_deg, "best_sigma1_px": best["sigma1_px"],
            "product": best["product"], "hit20_mean": best["hit20_mean"],
            "sigma1_values": len(sigma2_cells),
            "best_on_edge_of_sigma1": best["sigma1_px"] in (
                min(cell["sigma1_px"] for cell in sigma2_cells),
                max(cell["sigma1_px"] for cell in sigma2_cells))}


def _find_best_cell(cells):
    """The cell with the best hit@20; a tie takes the smaller sigma1, then
    the smaller sigma2."""
    top = max(cell["hit20_mean"] for cell in cells)
    return min((cell for cell in cells if cell["hit20_mean"] == top),
               key=lambda cell: (cell["sigma1_px"], cell["sigma2_deg"]))


def _summarise_finite_products(rows):
    finite = [row["product"] for row in rows if row["sigma2_deg"] < OPEN_DIRECTION_WINDOW_DEG]
    return {"min": min(finite) if finite else None, "max": max(finite) if finite else None,
            "ratio": (max(finite) / min(finite)) if finite else None}


# ------------------------------------------------------------ 2. candidates
def _read_windows(repo_root):
    """The windows of the earlier draft and those that step 0 of the tuned
    run chose, for each angle."""
    logger.info("2. random candidates")
    with open(os.path.join(repo_root, GRIDS[2][1]), encoding="utf-8") as file:
        step0 = json.load(file)["result"]
    s_d = step0["s_d_px"]
    windows = {}
    for angle in ANGLES:
        _, sigma1_factor, sigma2_deg = step0["chosen"]["square, %s" % angle]["setting"]
        windows[angle] = {"earlier draft": DRAFT_WINDOWS,
                          "tuned": (float(sigma1_factor) * s_d, float(sigma2_deg))}
    return windows


def _count_candidates_of_main_set(inputs, windows):
    loaded_subset = inputs.loaded_subset
    _JOB.clear()
    _JOB.update(records=loaded_subset["e0"]["pairs"], lists=loaded_subset["e0"]["true_pairs"],
                images=loaded_subset["images"], windows=windows)
    try:
        return e2e3.collect_task_rows(loaded_subset["main"], _count_candidates, SERIAL_VARIABLE)
    finally:
        _JOB.clear()


def _count_candidates(pair_index):
    """The candidate counts of one pair, both extractors, angles and sides,
    at each window."""
    head = corpus.make_pair_head(pair_index, _JOB["records"][pair_index])
    rows = []
    for extractor in templates.EXTRACTORS:
        pair_minutiae = e2e3.read_pair_minutiae(_JOB, head, extractor)
        for angle, square_side_px in itertools.product(ANGLES, SIDES):
            rows.extend(_count_side_candidates(pair_minutiae, angle, square_side_px))
    return rows


def _count_side_candidates(pair_minutiae, angle, square_side_px):
    regions = _describe_candidate_regions(pair_minutiae, angle, square_side_px)
    if regions is None:
        return []
    fields = {"pair": pair_minutiae.head["pair"], "finger": pair_minutiae.head["finger"],
              "extractor": pair_minutiae.extractor, "angle": angle, "side_px": square_side_px,
              "neighbours_a": regions.n_neighbours_a, "neighbours_b": regions.n_neighbours_b}
    return [dict(fields, **_count_window_candidates(regions, window_name, window))
            for window_name, window in _JOB["windows"][angle].items()]


def _describe_candidate_regions(pair_minutiae, angle, square_side_px):
    """The regions of a pair with its true anchor pairs marked; None when a
    region has fewer than two minutiae."""
    description_a = descriptor.describe(pair_minutiae.minutiae_a, "square", angle,
                                        e2e3.convert_to_kernel_side_px(square_side_px))
    description_b = descriptor.describe(pair_minutiae.minutiae_b, "square", angle,
                                        e2e3.convert_to_kernel_side_px(square_side_px))
    if len(description_a["region_minutiae"]) < 2 or len(description_b["region_minutiae"]) < 2:
        return None
    region_position_a = {int(i): position
                         for position, i in enumerate(description_a["region_minutiae"])}
    region_position_b = {int(j): position
                         for position, j in enumerate(description_b["region_minutiae"])}
    is_true = np.zeros((len(region_position_a), len(region_position_b)), bool)
    for i, j in truth.find_true_anchor_pairs(pair_minutiae.true_pair_lists["delta"],
                                             description_a["region_minutiae"],
                                             description_b["region_minutiae"]):
        is_true[region_position_a[i], region_position_b[j]] = True
    return CandidateRegions(description_a, description_b, len(region_position_a) - 1,
                            len(region_position_b) - 1, is_true)


def _count_window_candidates(regions, window_name, window):
    """The mean candidate count of the wrong and of the true anchor pairs at
    one window, (sigma1, sigma2)."""
    sigma1_px, sigma2_deg = window
    candidate_counts = truth.count_candidates((regions.description_a, regions.description_b),
                                              (sigma1_px, sigma2_deg))
    is_true = regions.is_true
    return {"windows": window_name, "sigma1_px": sigma1_px, "sigma2_deg": sigma2_deg,
            "wrong": float(candidate_counts[~is_true].mean()) if (~is_true).any() else None,
            "true": float(candidate_counts[is_true].mean()) if is_true.any() else None}


def build_candidate_table(rows, bootstrap):
    """The candidates per neighbour of the wrong and of the true anchor pairs
    for each angle, side, window and extractor."""
    keys = sorted({_read_candidate_key(row) for row in rows})
    return [_build_candidate_cell([row for row in rows if _read_candidate_key(row) == key],
                                  bootstrap) for key in keys]


def _read_candidate_key(row):
    return (row["angle"], str(row["side_px"]), row["windows"], row["extractor"])


def _build_candidate_cell(cell_rows, bootstrap):
    first_row = cell_rows[0]
    cell = {"angle": first_row["angle"], "side_px": first_row["side_px"],
            "windows": first_row["windows"], "extractor": first_row["extractor"],
            "sigma1_px": first_row["sigma1_px"], "sigma2_deg": first_row["sigma2_deg"],
            "product": first_row["sigma1_px"] * first_row["sigma2_deg"],
            "comparisons": len(cell_rows),
            "neighbours_b_median": float(np.median([row["neighbours_b"] for row in cell_rows]))}
    for kind in ("wrong", "true"):
        kind_rows = [row for row in cell_rows if row[kind] is not None]
        cell["%s_candidates_per_neighbour" % kind] = bootstrap.compute_index_interval(
            np.array([row[kind] for row in kind_rows]),
            stats.find_finger_indices(kind_rows, bootstrap.fingers))
    return cell


# ------------------------------------------------------------ outputs
def _write_outputs(inputs, outputs, started):
    """Write the curve, the record and the tracked record."""
    repo_root, derived_root = inputs.paths
    code, is_provisional = extraction.read_provenance()
    code["modules"] = runfiles.hash_modules(repo_root, (MODULE,))
    code["descriptor_kernel"] = descriptor.collect_kernel_provenance()
    is_provisional = (is_provisional
                      or inputs.loaded_subset["e0"]["record"]["record"]["provisional"])
    output = runfiles.open_output(derived_root, "tolerance-area", SUBSET)
    outputs.result["files_sha256"] = runfiles.write_tables(
        output, {"curve.csv.gz": (CURVE_FIELDS, outputs.curve)})
    record = dict(e2e3.start_record("tolerance area, after the result", is_provisional,
                                    inputs.loaded_subset),
                  declaration=inputs.declaration_file, code=code, sources_sha256=inputs.sources,
                  result=outputs.result, wall_seconds=time.time() - started)
    outcome = runfiles.settle_record(output, record)
    tracked = write_tracked(repo_root, record, inputs)
    logger.info("%s: %s", outcome, output.output_dir)
    return outcome, output.output_dir, record, tracked


def write_tracked(repo_root, record, inputs):
    tracked = dict(
        e2e3.start_tracked_record(SUBSET, "tolerance-area", record),
        protocol_id="tolerance area: an analysis after the result, report only",
        statistics="hit@20 as the declarations define it; not a registered metric",
        seed=inputs.seed, n_genuine=len(inputs.loaded_subset["main"]), n_impostor=0,
        descriptor_kernel=record["code"]["descriptor_kernel"], result=record["result"])
    return runfiles.write_tracked(repo_root, tracked)
