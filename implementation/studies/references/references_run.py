"""Step 0 of Brief RECS-6 on fvc2002/DB1_B: the constant c of Jiang-Yau and
the bin factor m of Hough, chosen by the rules of the brief, which
`docs/references.md` quotes.

- c: the highest hit@20 on the 269 main-set pairs, mean of the two
  extractors; a tie takes the c nearest to 1 on a log scale, then the
  smaller one.
- m: the highest E4 success of the top peak (K = 1), same pairs, mean of the
  extractors; a tie takes m = 1 when it is tied, then the smaller m.

The true anchor pairs are those of E0 at tau "delta"; Jiang-Yau ranks every
pair of the full lists, so N = n_a n_b. The sources, the seed and the E4
tolerances are those of `experiments/E2E3-DB1A-tuned.toml`, whose step 0
chose every other setting on the same pairs.

The functions at the end serve step 1 too: they run the methods on one pair
and write the records of a run.

Outputs: `derived/recs/references/<subset>/` and
`runs/<date>-<subset>-references-<rev7>/results.json`.
"""
import datetime
import logging
import math
import os
import time
from fractions import Fraction
from typing import NamedTuple

import numpy as np

from implementation.alignment import alignment, prefilter, transforms
from implementation.common import corpus, declarations, pool, rigid, runfiles, stats
from implementation.descriptor import truth
from implementation.extraction import extraction, templates
from implementation.references import references

logger = logging.getLogger(__name__)


class PairMinutiae(NamedTuple):
    """The minutiae of a pair for one extractor: all of a and b, and their
    alignment sets."""
    minutiae_a: rigid.Minutiae
    minutiae_b: rigid.Minutiae
    alignment_minutiae_a: rigid.Minutiae
    alignment_minutiae_b: rigid.Minutiae


class PairView(NamedTuple):
    """One pair for one extractor: the images, the record of the pair, the
    extractor, the E0 tolerances (position, direction) and the
    PairMinutiae."""
    images: dict
    pair_record: dict
    extractor: str
    tolerances: tuple
    minutiae: PairMinutiae

    def make_problem(self):
        """The alignment.Problem of the alignment sets at the tolerances."""
        return alignment.Problem(self.minutiae.alignment_minutiae_a,
                                 self.minutiae.alignment_minutiae_b, *self.tolerances)


class HoughLists(NamedTuple):
    """Hough with the bin factor m and the lengths K of the lists of its top
    peaks."""
    bin_factor: float
    list_lengths: tuple


class Step0Inputs(NamedTuple):
    """What step 0 reads: the declaration file, the digests of its sources,
    the loaded subset, the levels, the E4 tolerances, the seed and the
    bootstrap."""
    declaration_file: dict
    sources: dict
    loaded_subset: dict
    levels: dict
    gate_tolerances: dict
    seed: int
    bootstrap: stats.FingerBootstrap


class ReferencesReport(NamedTuple):
    """A finished run of the reference methods: its subset, the kind of its
    record, its protocol, its declaration file, the loaded subset, the
    digests of its sources, the seed, its result block, its start time, its
    code block and whether its record is provisional."""
    subset_id: str
    record_kind: str
    protocol_id: str
    declaration_file: dict
    loaded_subset: dict
    sources: dict
    seed: int
    result: dict
    started: float
    code: dict
    is_provisional: bool


MODULES = (
    "implementation/references/references.py",
    "implementation/studies/references/references_run.py",
)
TUNED_DECLARATION = "experiments/E2E3-DB1A-tuned.toml"
SUBSET = "fvc2002/DB1_B"
SERIAL_VARIABLE = "REFERENCES_SERIAL"
HIT_K = (1, 5, 20)
HOUGH_K = (1, 5, 10, 20)
JIANG_YAU_FIELDS = ("pair", "a", "b", "finger", "extractor", "c", "n_a", "n_b", "G", "rank")
HOUGH_FIELDS = ("pair", "a", "b", "finger", "extractor", "m", "K", "peaks", "n", "success",
                "apart_px")
STATISTICS = "hit@K and the E4 success as the declarations define them; not a registered metric"
_JOB = {}
PREFERRED_BIN_FACTOR = 1.0           # a tie of Hough takes m = 1 when it is tied
REPORTED_ANGLE_WEIGHT_FACTOR = 1.0   # the record gives the weights at c = 1


# ------------------------------------------------------------ step 0
def run_step0(repo_root, derived_root):
    """Step 0 on fvc2002/DB1_B: choose c and m."""
    started = time.time()
    inputs = _read_inputs(repo_root, derived_root)
    jiang_yau_rows, hough_rows = _measure_pairs(inputs)
    result = _build_result(inputs, jiang_yau_rows, hough_rows)
    code, is_provisional = read_code(repo_root, MODULES)
    output = runfiles.open_output(derived_root, "references", SUBSET)
    result["files_sha256"] = runfiles.write_tables(
        output, {"jiang_yau.csv.gz": (JIANG_YAU_FIELDS, jiang_yau_rows),
                 "hough.csv.gz": (HOUGH_FIELDS, hough_rows)})
    return _publish(repo_root, output, ReferencesReport(
        SUBSET, "reference methods, step 0",
        "Brief RECS-6, step 0: the constants of the reference methods", inputs.declaration_file,
        inputs.loaded_subset, inputs.sources, inputs.seed, result, started, code,
        is_provisional or inputs.loaded_subset["e0"]["record"]["record"]["provisional"]))


def _read_inputs(repo_root, derived_root):
    declaration, declaration_file = declarations.read(repo_root, TUNED_DECLARATION)
    roots = declarations.Roots(repo_root, derived_root)
    sources = declarations.check_sources(declaration, roots, ("levels_record", "e0_record_DB1_B"))
    loaded_subset = templates.load_subset(roots, SUBSET, declaration)
    levels = declarations.read_source(declaration, roots, "levels_record")["levels"]
    gate_tolerances = prefilter.check_gate_tolerances(declaration, loaded_subset["e0"]["record"],
                                                      "tolerance_DB1_B")
    statistics = declaration["statistics"]
    return Step0Inputs(declaration_file, sources, loaded_subset, levels, gate_tolerances,
                       statistics["seed"], stats.draw_bootstrap(
                           stats.read_bootstrap_stream(statistics), loaded_subset["fingers"]))


def _measure_pairs(inputs):
    """The Jiang-Yau rows and the Hough rows of every main-set pair."""
    loaded_subset = inputs.loaded_subset
    logger.info("the rankings and the peaks of %d main-set pairs", len(loaded_subset["main"]))
    _JOB.clear()
    _JOB.update(records=loaded_subset["e0"]["pairs"], lists=loaded_subset["e0"]["true_pairs"],
                images=loaded_subset["images"], levels=inputs.levels, tol=inputs.gate_tolerances)
    jiang_yau_rows, hough_rows = [], []
    try:
        for task_jiang_yau_rows, task_hough_rows in pool.run(
            loaded_subset["main"], _measure_pair, SERIAL_VARIABLE):
            jiang_yau_rows.extend(task_jiang_yau_rows)
            hough_rows.extend(task_hough_rows)
    finally:
        _JOB.clear()
    return jiang_yau_rows, hough_rows


def _measure_pair(pair_index):
    pair_record = _JOB["records"][pair_index]
    head = corpus.make_pair_head(pair_index, pair_record)
    jiang_yau_rows, hough_rows = [], []
    for extractor in templates.EXTRACTORS:
        view = PairView(_JOB["images"], pair_record, extractor, _JOB["tol"][extractor],
                        read_pair_minutiae(_JOB["images"], pair_record, extractor))
        true_pairs = find_full_true_pairs(_JOB["lists"][str(pair_index)][extractor]["delta"],
                                          view.minutiae)
        jiang_yau_rows.extend(dict(head, extractor=extractor, **row)
                              for row in _rank_on_c_grid(view, true_pairs))
        hough_rows.extend(dict(head, extractor=extractor, **row)
                          for row in _search_on_m_grid(view))
    return jiang_yau_rows, hough_rows


def _rank_on_c_grid(view, true_pairs):
    """The rank of the first true anchor pair of Jiang-Yau at each c."""
    rows = []
    for angle_weight_factor in references.C_GRID:
        order = rank_pair_by_jiang_yau(view.minutiae, references.compute_weights(
            _JOB["levels"], view.extractor, angle_weight_factor))
        rows.append(dict(describe_rank(view.minutiae, true_pairs, order), c=angle_weight_factor))
    return rows


def _search_on_m_grid(view):
    """The E4 search of Hough at each m and each K of its top peaks."""
    rows = []
    for bin_factor in references.M_GRID:
        peaks = find_pair_hough_peaks(view, HoughLists(bin_factor, HOUGH_K))
        rows.extend(dict(_verify_top_peaks(view, peaks, list_length), m=bin_factor)
                    for list_length in HOUGH_K)
    return rows


def _verify_top_peaks(view, peaks, list_length):
    top_peaks = cut_peaks(peaks, list_length)
    verification = verify_peaks(view, top_peaks)
    has_succeeded, apart_px = check_pair_success(view, verification["T"])
    return {"K": list_length, "peaks": len(top_peaks[0]), "n": verification["n"],
            "success": has_succeeded, "apart_px": apart_px}


def _build_result(inputs, jiang_yau_rows, hough_rows):
    jiang_yau_table, hough_table = (build_jiang_yau_cells(jiang_yau_rows, inputs.bootstrap),
                                    build_hough_cells(hough_rows, inputs.bootstrap))
    return {"label": "step 0 of Brief RECS-6 on fvc2002/DB1_B",
            "rules": {"c": "the highest hit@20, mean of the extractors; a tie takes the c "
                           "nearest to 1 on a log scale, then the smaller",
                      "m": "the highest E4 success of the top peak, mean of the extractors; "
                           "a tie takes m = 1 when it is tied, then the smaller"},
            "c_grid": list(references.C_GRID), "m_grid": list(references.M_GRID),
            "weights": _list_weights(inputs.levels),
            "tolerances": {extractor: list(tolerances)
                           for extractor, tolerances in inputs.gate_tolerances.items()},
            "jiang_yau": jiang_yau_table, "hough": hough_table,
            "chosen": {"c": choose_angle_weight_factor(jiang_yau_table),
                       "m": choose_bin_factor(hough_table)}}


def _list_weights(levels):
    """The weights w_d and w_a of Jiang-Yau of each extractor at c = 1."""
    out = {}
    for extractor in templates.EXTRACTORS:
        distance_weight, angle_weight = references.compute_weights(
            levels, extractor, REPORTED_ANGLE_WEIGHT_FACTOR)
        out[extractor] = {"w_d_at_c_1": distance_weight, "w_a_at_c_1": angle_weight}
    return out


def build_jiang_yau_cells(rows, bootstrap):
    """One cell per c: hit@K, the hits and chance@K of each extractor, and
    the exact mean hit@20."""
    out = []
    for angle_weight_factor in references.C_GRID:
        cell = {"c": angle_weight_factor, "extractors": {
            extractor: _build_jiang_yau_cell(sorted(
                (row for row in rows if row["c"] == angle_weight_factor
                 and row["extractor"] == extractor), key=lambda row: row["pair"]), bootstrap)
            for extractor in templates.EXTRACTORS}}
        cell["hit@20_mean"] = float(compute_exact_mean(cell, "hits@20"))
        out.append(cell)
    return out


def _build_jiang_yau_cell(extractor_rows, bootstrap):
    extractor_cell = {"pairs": len(extractor_rows),
                      "G0": sum(row["G"] == 0 for row in extractor_rows)}
    for rank_cutoff in HIT_K:
        extractor_cell["hit@%d" % rank_cutoff] = bootstrap.compute_row_interval(
            extractor_rows, stats.make_hit_scorer(rank_cutoff))
        extractor_cell["hits@%d" % rank_cutoff] = int(
            sum(stats.make_hit_scorer(rank_cutoff)(row) for row in extractor_rows))
        extractor_cell["chance@%d" % rank_cutoff] = float(
            np.mean(stats.compute_chances(extractor_rows, rank_cutoff)))
    return extractor_cell


def build_hough_cells(rows, bootstrap):
    """One cell per m and K: the successes of each extractor and the exact
    mean success."""
    out = []
    for bin_factor in references.M_GRID:
        for list_length in HOUGH_K:
            cell = {"m": bin_factor, "K": list_length, "extractors": {
                extractor: _build_hough_cell(sorted(
                    (row for row in rows if row["m"] == bin_factor and row["K"] == list_length
                     and row["extractor"] == extractor), key=lambda row: row["pair"]), bootstrap)
                for extractor in templates.EXTRACTORS}}
            cell["success_mean"] = float(compute_exact_mean(cell, "successes"))
            out.append(cell)
    return out


def _build_hough_cell(extractor_rows, bootstrap):
    return {"pairs": len(extractor_rows),
            "successes": sum(bool(row["success"]) for row in extractor_rows),
            "success": bootstrap.compute_row_interval(extractor_rows, _score_success)}


def _score_success(row):
    return 1.0 if row["success"] else 0.0


def choose_angle_weight_factor(cells):
    exact_means = [compute_exact_mean(cell, "hits@20") for cell in cells]
    best = max(exact_means)
    tied = [cell["c"] for cell, mean in zip(cells, exact_means) if mean == best]
    angle_weight_factor = min(tied, key=lambda factor: (abs(math.log(factor)), factor))
    grid = references.C_GRID
    return {"c": angle_weight_factor, "hit@20_mean": float(best), "tied": tied,
            "edge": "lowest" if angle_weight_factor == grid[0] else "highest"
            if angle_weight_factor == grid[-1] else None}


def choose_bin_factor(cells):
    top = [cell for cell in cells if cell["K"] == 1]
    exact_means = [compute_exact_mean(cell, "successes") for cell in top]
    best = max(exact_means)
    tied = [cell["m"] for cell, mean in zip(top, exact_means) if mean == best]
    bin_factor = PREFERRED_BIN_FACTOR if PREFERRED_BIN_FACTOR in tied else min(tied)
    grid = references.M_GRID
    return {"m": bin_factor, "success_mean": float(best), "tied": tied, "edge": "lowest"
            if bin_factor == grid[0] else "highest" if bin_factor == grid[-1] else None}


def compute_exact_mean(cell, key):
    """The mean over the extractors of count / pairs, as an exact fraction,
    so that equal shares tie exactly."""
    extractor_cells = cell["extractors"].values()
    return sum(Fraction(int(extractor_cell[key]), int(extractor_cell["pairs"]))
               for extractor_cell in extractor_cells) / len(extractor_cells)


def _publish(repo_root, output, report):
    record = dict(make_record(report), brief="RECS-6, Step 0",
                  definitions={"docs/references.md": corpus.compute_sha256(
                      os.path.join(repo_root, "docs", "references.md"))})
    tracked = dict(make_tracked(report, record), definitions=record["definitions"],
                   references_kernel=report.code["references_kernel"])
    return runfiles.publish(repo_root, output, runfiles.RunRecords(record, tracked))


# ------------------------------------------------------------ one pair, for both steps
def read_pair_minutiae(images, pair_record, extractor):
    """The PairMinutiae of a pair for one extractor."""
    image_a, image_b = images[pair_record["a"]][extractor], images[pair_record["b"]][extractor]
    return PairMinutiae(image_a["all"], image_b["all"], image_a["align"], image_b["align"])


def find_full_true_pairs(ground_truth_pairs, pair_minutiae):
    """The true anchor pairs of the full lists."""
    return truth.find_true_anchor_pairs(ground_truth_pairs,
                                        range(len(pair_minutiae.minutiae_a.directions)),
                                        range(len(pair_minutiae.minutiae_b.directions)))


def rank_pair_by_jiang_yau(pair_minutiae, weights):
    """The anchor pairs of the full lists ranked by Jiang-Yau with the
    weights (w_d, w_a)."""
    return references.rank_by_jiang_yau((pair_minutiae.minutiae_a, pair_minutiae.minutiae_b),
                                        weights)


def describe_rank(pair_minutiae, true_pairs, order):
    """n_a, n_b, G and the rank of the first true anchor pair in an order."""
    return {"n_a": len(pair_minutiae.minutiae_a.directions),
            "n_b": len(pair_minutiae.minutiae_b.directions), "G": len(true_pairs),
            "rank": truth.find_rank_in_order(order, true_pairs)}


def find_pair_hough_peaks(view, hough_lists):
    """The top peaks of Hough on the alignment sets, as many as the longest
    list."""
    pair_minutiae = view.minutiae
    return references.find_hough_peaks(
        (pair_minutiae.alignment_minutiae_a, pair_minutiae.alignment_minutiae_b),
        references.HoughSetting(hough_lists.bin_factor * view.tolerances[1],
                                hough_lists.bin_factor * view.tolerances[0],
                                max(hough_lists.list_lengths)))


def cut_peaks(peaks, list_length):
    """(phi, tx, ty) of the first K peaks."""
    return peaks["phi"][:list_length], peaks["tx"][:list_length], peaks["ty"][:list_length]


def verify_peaks(view, top_peaks):
    """The verification of the hypotheses (phi, tx, ty) on the alignment
    sets."""
    return references.verify_hypotheses(view.make_problem(), top_peaks)


def check_pair_success(view, transform):
    """(succeeded, apart in px) of a kept transform against the ground truth
    of the pair."""
    return transforms.check_success(
        transforms.ImagePair(view.images, view.pair_record["a"], view.pair_record["b"]),
        (transform, view.pair_record["transform"]), view.tolerances[0])


# ------------------------------------------------------------ records, for both steps
def read_code(repo_root, modules):
    """The code block of a record with the sha256 of the modules and the
    references kernel, and whether the record is provisional."""
    code, is_provisional = extraction.read_provenance()
    code["modules"] = runfiles.hash_modules(repo_root, modules)
    code["references_kernel"] = references.collect_kernel_provenance()
    return code, is_provisional


def make_record(report):
    """The fields of the record that both steps write."""
    loaded_subset = report.loaded_subset
    return {"record": {"kind": report.record_kind, "created": datetime.date.today().isoformat(),
                       "provisional": report.is_provisional},
            "declaration": report.declaration_file, "dataset": loaded_subset["dataset"],
            "manifests_verified_before_run": loaded_subset["verified"],
            "inputs": loaded_subset["inputs"], "code": report.code,
            "sources_sha256": report.sources,
            "result": report.result, "wall_seconds": time.time() - report.started}


def make_tracked(report, record):
    """The fields of the tracked record that both steps write."""
    loaded_subset = report.loaded_subset
    return {"dataset_id": report.subset_id, "set": record["dataset"]["set"],
            "protocol_id": report.protocol_id, "declaration": report.declaration_file,
            "metric_id": None, "statistics": STATISTICS,
            "code_revision": record["code"]["revision"], "dirty": record["code"]["dirty"],
            "provisional": record["record"]["provisional"], "seed": report.seed,
            "n_genuine": len(loaded_subset["main"]), "n_impostor": 0,
            "tools": loaded_subset["inputs"],
            "manifests_verified_before_run": loaded_subset["verified"],
            "sources_sha256": report.sources, "result": report.result,
            "wall_seconds": record["wall_seconds"]}
