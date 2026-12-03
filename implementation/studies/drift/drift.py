"""Brief RECS-7: the drift of the centroid. It measures; it fits nothing and
concludes nothing.

Part 1, the drift terms (`run_terms`, fvc2002/DB1_B, then fvc2002/DB1_A).
For each main-set pair and extractor:
- the measured drift D = T(c_a) - c_b, c the mean of all minutiae, T the
  ground-truth transform of E0;
- g, the centroid of the foreground of the E0 rule (the 8 px blocks with a
  value of at least 1 in the mindtct quality map, at their centres), and g_q,
  the same weighted by the quality value; G = T(g_a) - g_b and G_q;
- n, the covariance S of the minutia positions (numpy, ddof 1), and the
  sampling term tr S_a / n_a + tr S_b / n_b; the predictions |G|^2 + sampling
  and |G_q|^2 + sampling; the residuals D - G and D - G_q;
- the causes: the length of the translation and the rotation of T; the E0
  overlap share; the foreground area of a outside b after T and of b outside
  a (block centres, 64 px^2 each); the mean quality value of the foreground
  blocks of each impression; n_a - n_b.
On DB1_A it reads the quality maps, the minutiae and the E0 transforms, and
no descriptor output. The drift there is known from E2, so the record labels
the run a check of a model without fitted parameters on known data.

Part 2, the controlled displacement (`run_controlled`, fvc2002/DB1_B only).
The centre of b is set to T(c_a) + d u(psi), c_a the descriptor centre of a;
d in D_GRID, psi in PSI, five settings S1 to S5, and the natural drift (no
override). For each comparison: the region sizes, the true pairs of a's
region and in both regions (G), the rank of the first true anchor pair, the
match_ratio of the first true and of the first wrong anchor pair in the
ranked order with the place difference e of that wrong pair, the counts of
true neighbour pairs inside both windows (p_true), and the mean number of
neighbours of b inside both windows per neighbour of a over the wrong anchor
pairs (p_rand, `truth.count_candidates`). `run_controlled_extended` adds the
fields of Brief RECS-7B, Step 1b; `run_part2` is the declared Part 2 with the
record of Step 1d.

The functions at the end serve every module of the study: they read the
recorded files and write the records of a run.

Outputs: `derived/recs/drift-terms/<subset>/`,
`derived/recs/drift-controlled/fvc2002_DB1_B/`, and
`runs/<date>-<subset>-drift-terms-<rev7>/results.json`,
`runs/<date>-fvc2002_DB1_B-drift-controlled-<rev7>/results.json`.
"""
import csv
import datetime
import gzip
import hashlib
import io
import itertools
import json
import logging
import math
import operator
import os
import time
from typing import NamedTuple

import numpy as np

from implementation.common import corpus, declarations, pool, rigid, runfiles, stats
from implementation.descriptor import descriptor, trial, truth
from implementation.extraction import extraction, templates

logger = logging.getLogger(__name__)


class Setting(NamedTuple):
    """A descriptor setting of Part 2, Brief RECS-7."""
    name: str
    region: str
    angle: str
    square_side_px: float
    window: tuple                 # sigma1: (unit, value), the unit "px" or "s_d"
    angle_tolerance_deg: float    # sigma2


class ResolvedSetting(NamedTuple):
    """A setting with its sigma1 in px for the s_d of the run."""
    name: str
    region: str
    angle: str
    square_side_px: float
    distance_tolerance_px: float
    angle_tolerance_deg: float


class Recording(NamedTuple):
    """A file that an earlier run recorded: its run record, its subset, its
    kind under derived/recs, and its name."""
    record_path: str
    subset_id: str
    kind: str
    file_name: str


MODULE = "implementation/studies/drift/drift.py"
NO_DECLARATION = ("none: a measurement after the result; the sources, the seed and the "
                  "tolerances are read from the file in read_from")
TUNED_DECLARATION = "experiments/E2E3-DB1A-tuned.toml"
SUBSETS = ("fvc2002/DB1_B", "fvc2002/DB1_A")
CONTROLLED = "fvc2002/DB1_B"
SERIAL_VARIABLE = "DRIFT_SERIAL"
D_PX = (0.0, 5.0, 10.0, 20.0, 30.0, 40.0, 60.0, 80.0)      # px, Brief RECS-7
PSI_DEG = tuple(float(x) for x in range(0, 360, 45))             # deg, Brief RECS-7
SETTINGS = (Setting("S1", "square", "from_x_axis", 160.0, ("px", 9.0), 48.0),
            Setting("S2", "disk", "from_x_axis", 160.0, ("px", 9.0), 48.0),
            Setting("S3", "square", "from_x_axis", 160.0, ("s_d", 1.0), 48.0),
            Setting("S4", "square", "from_x_axis", 160.0, ("s_d", 0.35), 48.0),
            Setting("S5", "square", "from_minutia_direction", 160.0, ("s_d", 1.5), 12.0))
# natural drift bins for laying the natural points over the curves (convention)
BINS_PX = (0.0, 2.5, 7.5, 15.0, 25.0, 35.0, 50.0, 70.0, math.inf)
TERM_FIELDS = ("pair", "a", "b", "finger", "extractor", "D_x", "D_y", "D2", "G_x", "G_y", "G2",
               "Gq_x", "Gq_y", "Gq2", "n_a", "n_b", "trS_a", "trS_b", "sampling", "pred",
               "pred_q", "res2", "res_q2", "t_px", "rotation_deg", "overlap_share",
               "area_a_out_px2", "area_b_out_px2", "quality_a", "quality_b", "n_a_minus_n_b")
TERM_MEANS = ("D2", "pred", "pred_q", "G2", "Gq2", "sampling", "res2", "res_q2")
TERM_CONVENTIONS = {"covariance": "numpy cov, ddof 1, of all minutiae",
                    "foreground": "mindtct quality value >= 1, block centres",
                    "area": "block centres outside the other foreground, 64 px^2 each",
                    "quality": "the mean value over the foreground blocks"}
CAUSES = ("t_px", "rotation_deg", "overlap_share", "area_a_out_px2", "area_b_out_px2",
          "quality_a", "quality_b", "n_a_minus_n_b")
CONTROL_FIELDS = ("pair", "finger", "extractor", "setting", "natural", "d", "psi", "drift_px",
                  "n_a", "n_b", "true_a", "G", "rank", "R_true", "R_wrong", "e_wrong",
                  "ptrue_inside", "ptrue_total", "prand_mean", "wrong_pairs")
# Brief RECS-7B, Step 1b: added to the recording of Part 2; the fields above stay as they are
EXTENDED_FIELDS = ("eps_wrong_px", "eps_wrong_pct", "share_true_mean", "share_true_var",
                   "m_wrong_mean", "m_wrong_var")
# the first recording of Part 2: the extended run must repeat it, and the runs after the
# result read it
FIRST_RECORDING = Recording("runs/20261202-fvc2002_DB1_B-drift-controlled-ed36417/results.json",
                            CONTROLLED, "drift-controlled", "comparisons.csv.gz")
# Brief RECS-7B, Step 1d: per true anchor pair, for S1 and S5 only; written after signing
STEP1D_SETTINGS = ("S1", "S5")
TRUE_PAIR_HEAD = ("pair", "extractor", "setting", "natural", "d", "psi")
TRUE_PAIR_FIELDS = TRUE_PAIR_HEAD + ("anchor_a", "anchor_b", "share", "abs_delta_deg")
DECLARATION_7B = "experiments/RECS7-part2-DB1A.toml"
_JOB = {}
N_TERCILES = 3               # Part 1 sets the top tercile of D^2 against the other two
HALF_TURN_DEG = 180.0
TIE_WEIGHT = 0.5             # a tie counts half in a percentile
WIDE_RANK_CUTOFF = 20        # K of hit@20
RANK_CUTOFFS = (1, WIDE_RANK_CUTOFF)
BUFFER_LIMIT_CHARACTERS = 1 << 20   # Step 1d writes its text out in chunks of this size


class SubsetInputs(NamedTuple):
    """What a run of Part 1 or Part 2 reads: the subset, the tuned
    declaration and its file, the digests of its sources, the loaded subset,
    the seed and the bootstrap."""
    subset_id: str
    declaration: dict
    declaration_file: dict
    sources: dict
    loaded_subset: dict
    seed: int
    bootstrap: stats.FingerBootstrap


class PartReport(NamedTuple):
    """A finished run of Part 1 or Part 2: its kind and label, its inputs,
    its result block, its files {name: (fields, rows)}, its start time, the
    declaration file of a declared run, and the files it streams {name:
    write(path) -> sha256}."""
    kind: str
    label: str
    inputs: SubsetInputs
    result: dict
    files: dict
    started: float
    declared: dict = None
    streams: dict = None


class ForegroundCentres(NamedTuple):
    """g and g_q of one impression in the .xyt frame, the block centres, and
    the mean quality of the foreground."""
    centroid: np.ndarray
    weighted_centroid: np.ndarray
    points: np.ndarray
    mean_quality: float


class TermImage(NamedTuple):
    """One image of a pair in Part 1: the minutiae of one extractor, the
    image with its foreground, and its ForegroundCentres."""
    minutiae: rigid.Minutiae
    image: dict
    foreground: ForegroundCentres


class ComparedPair(NamedTuple):
    """The two impressions of a comparison of Part 2 for one extractor: their
    minutiae, the ground-truth pairs (i, j), and the E0 transform; without
    the transform the row has no fields of Step 1b."""
    minutiae_a: rigid.Minutiae
    minutiae_b: rigid.Minutiae
    ground_truth_pairs: list
    transform: tuple = None


class DescribedPair(NamedTuple):
    """The two regions of a comparison as `descriptor.describe` gives them,
    their true anchor pairs, and the two windows."""
    description_a: dict
    description_b: dict
    true_pairs: list
    distance_tolerance_px: float
    angle_tolerance_deg: float


class AnchorPairs(NamedTuple):
    """The ranked anchor pairs of a comparison, `descriptor.compare`, and
    whether each is a true pair."""
    comparison: dict
    is_true: np.ndarray


class ComparisonParts(NamedTuple):
    """One comparison: its row, the centre of a's region, the described
    pair, and the anchor pairs (None when there are none)."""
    row: dict
    centre_a: np.ndarray
    described_pair: DescribedPair
    anchor_pairs: AnchorPairs


class TruePairColumns(NamedTuple):
    """The columns of Step 1d of the true anchor pairs of one comparison."""
    anchor_a: np.ndarray
    anchor_b: np.ndarray
    shares: np.ndarray
    abs_delta_deg: np.ndarray


class AfterResultRun(NamedTuple):
    """The fixed texts of a run after the result: its module, its kind (the
    directory and the run id), its subset, the kind of its record, its
    brief, its protocol, its statistics, and the note on its missing
    declaration."""
    module: str
    kind: str
    subset_id: str
    record_kind: str
    brief: str
    protocol_id: str
    statistics: str
    declaration_note: str = NO_DECLARATION


class RecordedInputs(NamedTuple):
    """What a run after the result read: the declaration file it reads its
    settings from, the manifest check, the run record of its inputs, the
    digests of its sources, and its seed."""
    declaration_file: dict
    verified: dict
    source_record: dict
    sources: dict
    seed: int = None


class AfterResultReport(NamedTuple):
    """A finished run after the result: its fixed texts, what it read, where
    it writes, its result block and its start time."""
    run: AfterResultRun
    inputs: RecordedInputs
    output: runfiles.Output
    result: dict
    started: float


# ------------------------------------------------------------ Part 1
def run_terms(repo_root, derived_root, subset_id):
    """Part 1: the drift terms of one subset."""
    started = time.time()
    if subset_id not in SUBSETS:
        raise ValueError("the drift terms run on %s only" % ", ".join(SUBSETS))
    inputs = _read_inputs(repo_root, derived_root, subset_id)
    foregrounds = _compute_foregrounds(derived_root, subset_id, inputs.loaded_subset)
    logger.info("the drift terms of %d main-set pairs", len(inputs.loaded_subset["main"]))
    rows = _compute_all_terms(inputs.loaded_subset, foregrounds)
    label = _label_terms(subset_id)
    result = {"label": label, "tables": build_terms_tables(rows, inputs.bootstrap),
              "conventions": dict(TERM_CONVENTIONS)}
    return _write_records(repo_root, derived_root, PartReport(
        "drift-terms", label, inputs, result, {"terms.csv.gz": (TERM_FIELDS, rows)}, started))


def _compute_foregrounds(derived_root, subset_id, loaded_subset):
    """{name: ForegroundCentres} of every image of the subset."""
    quality_directory = templates.load_input(derived_root, subset_id, "mindtct")[0]
    foregrounds = {}
    for name in loaded_subset["names"]:
        image = loaded_subset["images"][name]
        foregrounds[name] = compute_foreground_centres(
            image, read_quality(quality_directory, os.path.splitext(name)[0], image["fg"].shape))
    return foregrounds


def read_quality(directory, stem, shape):
    """The mindtct quality map, one value per 8 px block, of the shape of
    the E0 foreground."""
    with open(os.path.join(directory, stem + ".qm"), encoding="ascii") as quality_file:
        quality = np.array(
            [[int(value) for value in line.split()] for line in quality_file if line.strip()])
    if quality.shape != tuple(shape):
        raise ValueError("%s.qm: %s blocks, the foreground has %s" % (stem, quality.shape, shape))
    return quality


def compute_foreground_centres(image, quality):
    """The ForegroundCentres of one impression."""
    if not np.array_equal(quality >= 1, image["fg"]):
        raise ValueError("the quality map and the E0 foreground differ")
    points = templates.compute_foreground_points(image)
    row_indices, column_indices = np.nonzero(image["fg"])
    weights = quality[row_indices, column_indices].astype(float)
    return ForegroundCentres(points.mean(0), (points * weights[:, None]).sum(0) / weights.sum(),
                             points, float(weights.mean()))


def _compute_all_terms(loaded_subset, foregrounds):
    """The rows of the terms of every main-set pair and extractor."""
    _JOB.clear()
    _JOB.update(records=loaded_subset["e0"]["pairs"], images=loaded_subset["images"],
                fg=foregrounds)
    rows = []
    try:
        for task_rows in pool.run(loaded_subset["main"], _compute_pair_terms, SERIAL_VARIABLE):
            rows.extend(task_rows)
    finally:
        _JOB.clear()
    return rows


def _compute_pair_terms(pair_index):
    pair_record = _JOB["records"][pair_index]
    name_a, name_b = pair_record["a"], pair_record["b"]
    out = []
    for extractor in templates.EXTRACTORS:
        row = compute_terms(_make_term_image(name_a, extractor),
                            _make_term_image(name_b, extractor), tuple(pair_record["transform"]))
        out.append(
            dict(row, pair=pair_index, a=name_a, b=name_b, finger=corpus.parse_finger(name_a),
                 extractor=extractor, overlap_share=pair_record.get("overlap_share")))
    return out


def _make_term_image(name, extractor):
    image = _JOB["images"][name]
    return TermImage(image[extractor]["all"], image, _JOB["fg"][name])


def compute_terms(term_image_a, term_image_b, transform):
    """The terms of one pair and extractor: D, G and G_q, the sampling term,
    the predictions and the residuals, and the causes."""
    drift_px = _compute_drift_px(transform, term_image_a.minutiae.positions.mean(0),
                                 term_image_b.minutiae.positions.mean(0))
    foreground_drift_px = _compute_drift_px(transform, term_image_a.foreground.centroid,
                                            term_image_b.foreground.centroid)
    weighted_drift_px = _compute_drift_px(transform, term_image_a.foreground.weighted_centroid,
                                          term_image_b.foreground.weighted_centroid)
    row = _compute_sampling_terms(term_image_a.minutiae, term_image_b.minutiae)
    for name, vector_px in (("D", drift_px), ("G", foreground_drift_px),
                            ("Gq", weighted_drift_px)):
        row.update(_format_drift(name, vector_px))
    row.update(pred=row["G2"] + row["sampling"], pred_q=row["Gq2"] + row["sampling"],
               res2=_compute_squared_norm(drift_px - foreground_drift_px),
               res_q2=_compute_squared_norm(drift_px - weighted_drift_px))
    row.update(_compute_causes(term_image_a, term_image_b, transform))
    return row


def _compute_drift_px(transform, point_a, point_b):
    """T(point_a) - point_b."""
    return rigid.apply_transform(transform, point_a[None])[0] - point_b


def _compute_sampling_terms(minutiae_a, minutiae_b):
    """n and tr S of each impression, and the sampling term."""
    trace_a = float(np.trace(np.cov(minutiae_a.positions.T)))
    trace_b = float(np.trace(np.cov(minutiae_b.positions.T)))
    sampling = trace_a / len(minutiae_a.directions) + trace_b / len(minutiae_b.directions)
    return {"n_a": len(minutiae_a.directions), "n_b": len(minutiae_b.directions),
            "trS_a": trace_a, "trS_b": trace_b, "sampling": sampling}


def _format_drift(name, vector_px):
    """The x, y and squared length fields of one drift vector."""
    return {name + "_x": float(vector_px[0]), name + "_y": float(vector_px[1]),
            name + "2": _compute_squared_norm(vector_px)}


def _compute_squared_norm(vector):
    return float(vector[0] * vector[0] + vector[1] * vector[1])


def _compute_causes(term_image_a, term_image_b, transform):
    """The causes of one pair and extractor."""
    outside_a = _count_outside(term_image_a.foreground.points, term_image_b.image, transform)
    outside_b = _count_outside(term_image_b.foreground.points, term_image_a.image,
                               rigid.invert_transform(transform))
    return {"t_px": float(math.hypot(transform[1], transform[2])),
            "rotation_deg": abs(float(rigid.wrap_angle(transform[0]))),
            "area_a_out_px2": outside_a * templates.BLOCK_PX * templates.BLOCK_PX,
            "area_b_out_px2": outside_b * templates.BLOCK_PX * templates.BLOCK_PX,
            "quality_a": term_image_a.foreground.mean_quality,
            "quality_b": term_image_b.foreground.mean_quality,
            "n_a_minus_n_b": (len(term_image_a.minutiae.directions)
                              - len(term_image_b.minutiae.directions))}


def _count_outside(points, other_image, transform):
    """The block centres that T puts outside the foreground of the other image."""
    return int((~templates.is_in_foreground(other_image,
                                            rigid.apply_transform(transform, points))).sum())


def _label_terms(subset_id):
    return "drift terms" + ("" if subset_id == CONTROLLED else
                            ", a check of a model without fitted parameters on known data: "
                            "the drift of DB1_A was measured in E2")


def build_terms_tables(rows, bootstrap):
    """One cell per extractor: the means of the terms, their correlations,
    and the causes in the top tercile of D^2 and in the other two."""
    out = []
    for extractor in templates.EXTRACTORS:
        extractor_rows = sorted((row for row in rows if row["extractor"] == extractor),
                                key=lambda row: row["pair"])
        out.append(_build_terms_cell(extractor_rows, extractor, bootstrap))
    return out


def _build_terms_cell(extractor_rows, extractor, bootstrap):
    cell = {"extractor": extractor, "pairs": len(extractor_rows)}
    for key in TERM_MEANS:
        cell["mean_" + key] = bootstrap.compute_row_interval(extractor_rows,
                                                             operator.itemgetter(key))
    cell.update(_correlate_terms(extractor_rows))
    ordered = sorted(extractor_rows, key=lambda row: (-row["D2"], row["pair"]))
    n_top = len(extractor_rows) // N_TERCILES
    cell["top_tercile"] = _describe_top_tercile(ordered[:n_top])
    cell["other_terciles"] = _describe_causes(ordered[n_top:])
    return cell


def _correlate_terms(extractor_rows):
    """Pearson and Spearman of D^2 with each prediction."""
    squared_drifts = [row["D2"] for row in extractor_rows]
    out = {}
    for key in ("pred", "pred_q"):
        predictions = [row[key] for row in extractor_rows]
        out["pearson_D2_" + key] = _compute_pearson(squared_drifts, predictions)
        out["spearman_D2_" + key] = stats.compute_spearman(np.array(squared_drifts),
                                                           np.array(predictions))
    return out


def _compute_pearson(first, second):
    return float(np.corrcoef(np.asarray(first, float), np.asarray(second, float))[0, 1])


def _describe_top_tercile(top):
    return dict(_describe_causes(top), D2_min=min(row["D2"] for row in top),
                geometric_larger=sum(row["G2"] > row["sampling"] for row in top),
                sampling_larger=sum(row["sampling"] >= row["G2"] for row in top),
                geometric_q_larger=sum(row["Gq2"] > row["sampling"] for row in top))


def _describe_causes(rows):
    """The number of rows, the mean of each cause, and the mean |n_a - n_b|."""
    return {"pairs": len(rows),
            "causes_mean": {cause: float(np.mean([row[cause] for row in rows]))
                            for cause in CAUSES},
            "causes_abs_mean": {"n_a_minus_n_b": float(
                np.mean([abs(row["n_a_minus_n_b"]) for row in rows]))}}


# ------------------------------------------------------------ Part 2
def run_controlled(repo_root, derived_root, subset_id=CONTROLLED):
    """Part 2, the controlled displacement of the centre, on fvc2002/DB1_B."""
    started = time.time()
    if subset_id != CONTROLLED:
        raise ValueError("Part 2 runs on %s only before the signed declaration" % CONTROLLED)
    inputs, s_d = _read_controlled_inputs(repo_root, derived_root, subset_id)
    rows, _ = _compare_pairs(inputs, s_d)
    result = _build_controlled_result(rows, s_d, inputs.bootstrap)
    return _write_records(repo_root, derived_root, PartReport(
        "drift-controlled", "controlled displacement of the centre", inputs, result,
        {"comparisons.csv.gz": (CONTROL_FIELDS, rows)}, started))


def run_controlled_extended(repo_root, derived_root):
    """Part 2 on fvc2002/DB1_B with the recording of Brief RECS-7B, Step 1b:
    the rows also carry EXTENDED_FIELDS and go to `drift-controlled-ext`.
    The fields of the first recording must digest to its recorded sha256,
    or the run stops."""
    started = time.time()
    inputs, s_d = _read_controlled_inputs(repo_root, derived_root, CONTROLLED)
    rows, _ = _compare_pairs(inputs, s_d)
    check = check_first_recording(repo_root, rows)
    result = _extend_result(_build_controlled_result(rows, s_d, inputs.bootstrap), check)
    return _write_records(repo_root, derived_root, PartReport(
        "drift-controlled-ext", "controlled displacement of the centre, extended recording",
        inputs, result, {"comparisons.csv.gz": (CONTROL_FIELDS + EXTENDED_FIELDS, rows)},
        started))


def run_part2(repo_root, derived_root, subset_id):
    """The declared Part 2 of experiments/RECS7-part2-DB1A.toml: it needs
    that declaration approved, records as `run_controlled_extended` does,
    adds the rows of Step 1d for S1 and S5, and goes to `drift-part2`. On
    DB1_B it checks the first recording; on DB1_A it needs a clean tree."""
    started = time.time()
    _, declared = declarations.read(repo_root, DECLARATION_7B)
    if subset_id != CONTROLLED:
        _check_clean_tree(subset_id)
    inputs, s_d = _read_controlled_inputs(repo_root, derived_root, subset_id)
    rows, true_pair_records = _compare_pairs_recording_true_pairs(inputs, s_d)
    check = check_first_recording(repo_root, rows) if subset_id == CONTROLLED else None
    result = _add_step1d(_extend_result(_build_controlled_result(rows, s_d, inputs.bootstrap),
                                        check), true_pair_records)
    return _write_records(repo_root, derived_root, PartReport(
        "drift-part2", "Part 2, declared", inputs, result,
        {"comparisons.csv.gz": (CONTROL_FIELDS + EXTENDED_FIELDS, rows)}, started, declared,
        {"true_pairs.csv.gz": lambda path: write_true_pairs(path, true_pair_records)}))


def _check_clean_tree(subset_id):
    code, _ = extraction.read_provenance()
    if code["dirty"] is not False:
        raise ValueError("Part 2 on %s runs from a clean tree" % subset_id)


def _read_controlled_inputs(repo_root, derived_root, subset_id):
    """The SubsetInputs of Part 2 and s_d of the levels record."""
    inputs = _read_inputs(repo_root, derived_root, subset_id)
    levels = declarations.read_source(inputs.declaration,
                                      declarations.Roots(repo_root, derived_root), "levels_record")
    return inputs, trial.compute_s_d(levels)


def _read_inputs(repo_root, derived_root, subset_id):
    """The SubsetInputs of a run of Part 1 or Part 2."""
    declaration, declaration_file = declarations.read(repo_root, TUNED_DECLARATION)
    source_names = ["levels_record", "e0_record_DB1_B" if subset_id.endswith("DB1_B")
                    else "e0_record_DB1_A"]
    roots = declarations.Roots(repo_root, derived_root)
    sources = declarations.check_sources(declaration, roots, source_names)
    loaded_subset = templates.load_subset(roots, subset_id, declaration)
    statistics = declaration["statistics"]
    return SubsetInputs(subset_id, declaration, declaration_file, sources, loaded_subset,
                        statistics["seed"], stats.draw_bootstrap(
                            stats.read_bootstrap_stream(statistics), loaded_subset["fingers"]))


def _compare_pairs(inputs, s_d):
    """The rows of every comparison of Part 2, and no rows of Step 1d."""
    _start_job(inputs, s_d)
    return _collect_comparison_rows(inputs.loaded_subset["main"])


def _compare_pairs_recording_true_pairs(inputs, s_d):
    """The rows of every comparison of Part 2, and the rows of Step 1d:
    [(head, TruePairColumns)]."""
    _start_job(inputs, s_d)
    _JOB["step1d"] = True
    return _collect_comparison_rows(inputs.loaded_subset["main"])


def _start_job(inputs, s_d):
    loaded_subset = inputs.loaded_subset
    n_comparisons = (len(loaded_subset["main"]) * len(templates.EXTRACTORS) * len(SETTINGS)
                     * (len(D_PX) * len(PSI_DEG) + 1))
    logger.info("%d comparisons on %d main-set pairs", n_comparisons, len(loaded_subset["main"]))
    _JOB.clear()
    _JOB.update(records=loaded_subset["e0"]["pairs"], lists=loaded_subset["e0"]["true_pairs"],
                images=loaded_subset["images"], s_d=s_d, step1d=False)


def _collect_comparison_rows(main):
    rows, true_pair_records = [], []
    try:
        for task_rows in pool.run(main, _compare_controlled_pair, SERIAL_VARIABLE):
            true_pair_records.extend(_pop_true_pair_columns(task_rows))
            rows.extend(task_rows)
    finally:
        _JOB.clear()
    return rows, true_pair_records


def _pop_true_pair_columns(task_rows):
    """Take the columns of Step 1d out of the rows: [(head, TruePairColumns)]."""
    true_pair_records = []
    for row in task_rows:
        true_pair_columns = row.pop("_tp", None)
        if true_pair_columns is not None:
            true_pair_records.append(({field: row[field] for field in TRUE_PAIR_HEAD},
                                      true_pair_columns))
    return true_pair_records


def _compare_controlled_pair(pair_index):
    pair_record = _JOB["records"][pair_index]
    out = []
    for extractor in templates.EXTRACTORS:
        compared_pair = _make_compared_pair(pair_record, pair_index, extractor)
        head = {"pair": pair_index, "finger": corpus.parse_finger(pair_record["a"]),
                "extractor": extractor}
        for setting in SETTINGS:
            out.extend(_compare_setting(compared_pair, setting, head))
    return out


def _make_compared_pair(pair_record, pair_index, extractor):
    images = _JOB["images"]
    return ComparedPair(images[pair_record["a"]][extractor]["all"],
                        images[pair_record["b"]][extractor]["all"],
                        _JOB["lists"][str(pair_index)][extractor]["delta"],
                        tuple(pair_record["transform"]))


def _compare_setting(compared_pair, setting, head):
    """The natural comparison of one setting, then one per d and psi."""
    resolved_setting = resolve_setting(setting, _JOB["s_d"])
    compare = (compare_one_recording_true_pairs
               if bool(_JOB.get("step1d")) and setting.name in STEP1D_SETTINGS else compare_one)
    row, centre_a = compare(compared_pair, resolved_setting, None)
    centre_a_on_b = rigid.apply_transform(compared_pair.transform, np.asarray(centre_a)[None])[0]
    centre_b = descriptor.describe(compared_pair.minutiae_b, setting.region, setting.angle,
                                   setting.square_side_px)["centre"]
    rows = [dict(row, **head, setting=setting.name, natural=True, d=None, psi=None,
                 drift_px=float(np.hypot(*(centre_a_on_b - centre_b))))]
    for d_px, psi_deg in itertools.product(D_PX, PSI_DEG):
        row, _ = compare(compared_pair, resolved_setting,
                         centre_a_on_b + d_px * _compute_unit_vector(psi_deg))
        rows.append(dict(row, **head, setting=setting.name, natural=False, d=d_px, psi=psi_deg,
                         drift_px=d_px))
    return rows


def _compute_unit_vector(psi_deg):
    return np.array([math.cos(math.radians(psi_deg)), math.sin(math.radians(psi_deg))])


def resolve_setting(setting, s_d):
    """The ResolvedSetting of a setting at the s_d of a run."""
    return ResolvedSetting(setting.name, setting.region, setting.angle, setting.square_side_px,
                           compute_window(setting, s_d), setting.angle_tolerance_deg)


def compare_one(compared_pair, resolved_setting, centre_b):
    """One comparison of Part 2; `centre_b` None is the natural drift. With
    the ground-truth transform of `compared_pair`, the row also holds the
    fields of Step 1b. (row, the centre of a's region)."""
    parts = _compare(compared_pair, resolved_setting, centre_b)
    return parts.row, parts.centre_a


def compare_one_recording_true_pairs(compared_pair, resolved_setting, centre_b):
    """`compare_one`; with the transform, anchor pairs and G >= 2, the row
    also holds the TruePairColumns of Step 1d under "_tp"."""
    parts = _compare(compared_pair, resolved_setting, centre_b)
    if _is_recording_true_pairs(compared_pair, parts):
        parts.row["_tp"] = _build_true_pair_columns(compared_pair, parts.described_pair)
    return parts.row, parts.centre_a


def _is_recording_true_pairs(compared_pair, parts):
    return (parts.anchor_pairs is not None and compared_pair.transform is not None
            and len(parts.described_pair.true_pairs) >= 2)


def _compare(compared_pair, resolved_setting, centre_b):
    """The ComparisonParts of one comparison."""
    described_pair = _describe_pair(compared_pair, resolved_setting, centre_b)
    comparison = descriptor.compare(
        compared_pair.minutiae_a, compared_pair.minutiae_b, resolved_setting.region,
        resolved_setting.angle, resolved_setting.square_side_px,
        resolved_setting.distance_tolerance_px, resolved_setting.angle_tolerance_deg,
        centre_b=centre_b)
    row = _start_comparison_row(compared_pair, described_pair, comparison)
    centre_a = described_pair.description_a["centre"]
    if not len(comparison["anchor_a"]):
        if compared_pair.transform is not None:
            row.update(dict.fromkeys(EXTENDED_FIELDS))
        return ComparisonParts(row, centre_a, described_pair, None)
    anchor_pairs = AnchorPairs(comparison, _find_true_anchors(described_pair, comparison))
    row.update(_measure_anchor_pairs(compared_pair, described_pair, anchor_pairs))
    return ComparisonParts(row, centre_a, described_pair, anchor_pairs)


def _describe_pair(compared_pair, resolved_setting, centre_b):
    """The DescribedPair of one comparison."""
    description_a = descriptor.describe(compared_pair.minutiae_a, resolved_setting.region,
                                        resolved_setting.angle, resolved_setting.square_side_px)
    description_b = descriptor.describe(compared_pair.minutiae_b, resolved_setting.region,
                                        resolved_setting.angle, resolved_setting.square_side_px,
                                        centre=centre_b)
    true_pairs = truth.find_true_anchor_pairs(compared_pair.ground_truth_pairs,
                                              description_a["region_minutiae"],
                                              description_b["region_minutiae"])
    return DescribedPair(description_a, description_b, true_pairs,
                         resolved_setting.distance_tolerance_px,
                         resolved_setting.angle_tolerance_deg)


def _start_comparison_row(compared_pair, described_pair, comparison):
    """The row of a comparison before its anchor pairs are measured."""
    region_minutiae_a = described_pair.description_a["region_minutiae"]
    region_a = set(int(i) for i in region_minutiae_a)
    return {"n_a": len(region_minutiae_a),
            "n_b": len(described_pair.description_b["region_minutiae"]),
            "true_a": sum(int(i) in region_a for i, _ in compared_pair.ground_truth_pairs),
            "G": len(described_pair.true_pairs),
            "rank": truth.find_rank_in_order(comparison, described_pair.true_pairs),
            "R_true": None, "R_wrong": None, "e_wrong": None, "ptrue_inside": 0,
            "ptrue_total": 0, "prand_mean": None, "wrong_pairs": 0}


def _find_true_anchors(described_pair, comparison):
    true_set = set(described_pair.true_pairs)
    return np.array([(int(i), int(j)) in true_set
                     for i, j in zip(comparison["anchor_a"], comparison["anchor_b"])], bool)


def _measure_anchor_pairs(compared_pair, described_pair, anchor_pairs):
    """The fields of a comparison with anchor pairs: R_true, R_wrong and
    e_wrong, p_true, p_rand, and with the transform the fields of Step 1b."""
    fields = _measure_first_anchors(compared_pair, anchor_pairs)
    fields["ptrue_inside"], fields["ptrue_total"] = count_true_neighbour_pairs(described_pair)
    fields.update(_measure_random_neighbours(described_pair))
    if compared_pair.transform is not None:
        fields.update(compute_step1b_fields(compared_pair, described_pair, anchor_pairs))
    return fields


def _measure_first_anchors(compared_pair, anchor_pairs):
    """R_true of the first true anchor pair; R_wrong and e of the first
    wrong one."""
    comparison, is_true = anchor_pairs
    fields = {}
    if is_true.any():
        fields["R_true"] = float(comparison["match_ratio"][int(np.argmax(is_true))])
    if (~is_true).any():
        fields.update(_measure_first_wrong(compared_pair, comparison, int(np.argmax(~is_true))))
    return fields


def _measure_first_wrong(compared_pair, comparison, first_wrong):
    anchor_a, anchor_b = comparison["anchor_a"], comparison["anchor_b"]
    return {"R_wrong": float(comparison["match_ratio"][first_wrong]),
            "e_wrong": float(truth.compute_place_error(
                (compared_pair.minutiae_a, compared_pair.minutiae_b),
                (anchor_a[first_wrong:first_wrong + 1], anchor_b[first_wrong:first_wrong + 1]),
                (comparison["centre_a"], comparison["centre_b"]))[0])}


def _measure_random_neighbours(described_pair):
    """p_rand, the mean of `truth.count_candidates` over the wrong anchor
    pairs, and their number; nothing without wrong anchor pairs."""
    place_in_a = _map_region_places(described_pair.description_a)
    place_in_b = _map_region_places(described_pair.description_b)
    is_wrong_pair = np.ones((len(place_in_a), len(place_in_b)), bool)
    for i, j in described_pair.true_pairs:
        is_wrong_pair[place_in_a[i], place_in_b[j]] = False
    candidate_counts = truth.count_candidates(
        (described_pair.description_a, described_pair.description_b),
        (described_pair.distance_tolerance_px, described_pair.angle_tolerance_deg))
    if not is_wrong_pair.any():
        return {}
    return {"prand_mean": float(candidate_counts[is_wrong_pair].mean()),
            "wrong_pairs": int(is_wrong_pair.sum())}


def count_true_neighbour_pairs(described_pair):
    """Over the true anchor pairs (i, j) of both regions, and their true
    neighbour pairs (k, l), k != i, l != j, in both regions: how many lie
    inside both windows, and how many there are."""
    if not described_pair.true_pairs:
        return 0, 0
    is_inside, is_neighbour_pair = _find_inside_true_neighbours(described_pair)
    return int(is_inside.sum()), int(is_neighbour_pair.sum())


def compute_step1b_fields(compared_pair, described_pair, anchor_pairs):
    """The fields of Step 1b: epsilon = |T(p_k) - p_l| of the best wrong
    anchor pair (k, l) and its percentile among the other wrong pairs of the
    comparison (smaller, ties counted half); the mean and the variance
    (ddof 1) of the true-pair shares; the mean and the variance (ddof 1) of
    the match count over the wrong anchor pairs."""
    row = dict.fromkeys(EXTENDED_FIELDS)
    if (~anchor_pairs.is_true).any():
        row.update(_measure_wrong_anchors(compared_pair, anchor_pairs))
    shares = compute_true_shares(described_pair)
    if len(shares):
        row["share_true_mean"] = float(shares.mean())
        row["share_true_var"] = _compute_variance(shares)
    return row


def _measure_wrong_anchors(compared_pair, anchor_pairs):
    """epsilon of the best wrong anchor pair and its percentile, and the
    mean and the variance of the match count over the wrong anchor pairs."""
    comparison, is_wrong = anchor_pairs.comparison, ~anchor_pairs.is_true
    anchor_a, anchor_b = (np.asarray(comparison["anchor_a"], int),
                          np.asarray(comparison["anchor_b"], int))
    epsilon_px = np.hypot(
        *(rigid.apply_transform(compared_pair.transform,
                                compared_pair.minutiae_a.positions[anchor_a[is_wrong]])
          - compared_pair.minutiae_b.positions[anchor_b[is_wrong]]).T)
    matched_counts = np.asarray(comparison["matched_neighbours"], float)[is_wrong]
    return {"eps_wrong_px": float(epsilon_px[0]),
            "eps_wrong_pct": _compute_first_percentile(epsilon_px),
            "m_wrong_mean": float(matched_counts.mean()),
            "m_wrong_var": _compute_variance(matched_counts)}


def _compute_first_percentile(values):
    """The share of the other values below the first, ties counted half;
    None without other values."""
    if len(values) < 2:
        return None
    rest = values[1:]
    return float(((rest < values[0]).sum() + TIE_WEIGHT * (rest == values[0]).sum()) / len(rest))


def _compute_variance(values):
    return float(np.var(values, ddof=1)) if len(values) >= 2 else None


def _build_true_pair_columns(compared_pair, described_pair):
    """The TruePairColumns of a comparison: |delta|, delta = wrap(theta_j -
    theta_i - phi_T), and the share of each true anchor pair."""
    true_anchor_a = np.array([i for i, _ in described_pair.true_pairs], int)
    true_anchor_b = np.array([j for _, j in described_pair.true_pairs], int)
    abs_delta_deg = np.abs(
        rigid.wrap_angle(compared_pair.minutiae_b.directions[true_anchor_b]
                         - compared_pair.minutiae_a.directions[true_anchor_a]
                         - float(compared_pair.transform[0])))
    return TruePairColumns(true_anchor_a, true_anchor_b, compute_true_shares(described_pair),
                           abs_delta_deg)


def compute_true_shares(described_pair):
    """For each true anchor pair of both regions, the share of its G - 1
    true neighbour pairs that lie inside both windows; empty when G < 2."""
    if len(described_pair.true_pairs) < 2:
        return np.zeros(0)
    is_inside, is_neighbour_pair = _find_inside_true_neighbours(described_pair)
    return is_inside.sum(1) / is_neighbour_pair.sum(1)


def _find_inside_true_neighbours(described_pair):
    """For each true anchor pair and true neighbour pair: is it inside both
    windows, and is it a neighbour pair (k != i, l != j)."""
    place_in_a = _map_region_places(described_pair.description_a)
    place_in_b = _map_region_places(described_pair.description_b)
    true_places_a = np.array([place_in_a[i] for i, _ in described_pair.true_pairs])
    true_places_b = np.array([place_in_b[j] for _, j in described_pair.true_pairs])
    description_a, description_b = described_pair.description_a, described_pair.description_b
    distance_differences_px = np.abs(
        description_a["distances"][np.ix_(true_places_a, true_places_a)]
        - description_b["distances"][np.ix_(true_places_b, true_places_b)])
    raw_angle_differences_rad = np.abs(
        description_a["angles"][np.ix_(true_places_a, true_places_a)]
        - description_b["angles"][np.ix_(true_places_b, true_places_b)])
    angle_differences_rad = np.minimum(raw_angle_differences_rad,
                                       2.0 * math.pi - raw_angle_differences_rad)
    is_neighbour_pair = ((true_places_a[:, None] != true_places_a[None, :])
                         & (true_places_b[:, None] != true_places_b[None, :]))
    is_inside = (is_neighbour_pair
                 & (distance_differences_px <= described_pair.distance_tolerance_px)
                 & (angle_differences_rad
                    <= described_pair.angle_tolerance_deg * (math.pi / HALF_TURN_DEG)))
    return is_inside, is_neighbour_pair


def _map_region_places(description):
    """{minutia index: its place in the region}."""
    return {int(i): place for place, i in enumerate(description["region_minutiae"])}


def check_first_recording(repo_root, rows):
    """The check of Step 1b: the fields of the first recording, written from
    the rows of this run, must digest to its recorded sha256, or the run
    stops."""
    path = os.path.join(repo_root, FIRST_RECORDING.record_path)
    with open(path, encoding="utf-8") as record_file:
        recorded_sha256 = json.load(record_file)["result"]["files_sha256"][
            FIRST_RECORDING.file_name]
    this_run_sha256 = runfiles.compute_csv_sha256(CONTROL_FIELDS, rows)
    check = {"record": FIRST_RECORDING.record_path, "record_sha256": corpus.compute_sha256(path),
             "fields": list(CONTROL_FIELDS), "recorded_sha256": recorded_sha256,
             "this_run_sha256": this_run_sha256,
             "byte_identical": this_run_sha256 == recorded_sha256}
    logger.info("the fields of the first recording are byte-identical: %s",
                this_run_sha256 == recorded_sha256)
    if this_run_sha256 != recorded_sha256:
        raise ValueError("the fields of %s differ from this run" % FIRST_RECORDING.record_path)
    return check


def _build_controlled_result(rows, s_d, bootstrap):
    """The result block of Part 2."""
    curves, natural = build_controlled_tables(rows, bootstrap)
    return {"label": "the controlled displacement of the centre, a measurement only",
            "s_d_px": s_d, "d_px": list(D_PX), "psi_deg": list(PSI_DEG),
            "settings": _describe_settings(s_d), "curves": curves, "natural": natural,
            "conventions": _list_controlled_conventions()}


def _describe_settings(s_d):
    return [{"name": setting.name, "region": setting.region, "angle": setting.angle,
             "square_side_px": setting.square_side_px,
             "sigma1_px": compute_window(setting, s_d),
             "sigma2_deg": setting.angle_tolerance_deg} for setting in SETTINGS]


def compute_window(setting, s_d):
    unit, value = setting.window
    return value if unit == "px" else value * s_d


def _list_controlled_conventions():
    return {"ranked_first": "R_true and R_wrong belong to the first true and "
                            "the first wrong anchor pair of the ranked order",
            "p_true": "inside and total over all true anchor pairs and their "
                      "true neighbour pairs; reported pooled and as the mean "
                      "of per-pair shares",
            "p_rand": "tolerance_area.candidate_counts, mean over the wrong anchor pairs",
            "intervals": "per pair, the mean over the eight directions; "
                         "then the cluster bootstrap by finger",
            "natural_bins_px": [edge for edge in BINS_PX if not math.isinf(edge)]}


def build_controlled_tables(rows, bootstrap):
    """The curves, one cell per setting, extractor and d, and the natural
    drift, one cell per setting and extractor."""
    curves, natural = [], []
    for setting, extractor in itertools.product(SETTINGS, templates.EXTRACTORS):
        setting_rows = [row for row in rows
                        if row["setting"] == setting.name and row["extractor"] == extractor]
        head = {"setting": setting.name, "extractor": extractor}
        curves.extend(_build_curve_cells(setting_rows, head, bootstrap))
        natural.append(_build_natural_cell(setting_rows, head, bootstrap))
    return curves, natural


def _build_curve_cells(setting_rows, head, bootstrap):
    return [dict(_build_curve_cell([row for row in setting_rows
                                    if not row["natural"] and row["d"] == d_px], bootstrap),
                 **head, d=d_px) for d_px in D_PX]


def _build_natural_cell(setting_rows, head, bootstrap):
    natural_rows = [row for row in setting_rows if row["natural"]]
    cell = dict(_build_curve_cell(natural_rows, bootstrap), **head,
                drift_px_median=float(np.median([row["drift_px"] for row in natural_rows])))
    cell["bins"] = [_build_natural_bin(natural_rows, lower_px, upper_px)
                    for lower_px, upper_px in zip(BINS_PX[:-1], BINS_PX[1:])]
    return cell


def _build_natural_bin(natural_rows, lower_px, upper_px):
    bin_rows = [row for row in natural_rows if lower_px <= row["drift_px"] < upper_px]
    cell = {"drift_from_px": lower_px, "drift_to_px": None if math.isinf(upper_px) else upper_px,
            "pairs": len(bin_rows)}
    for rank_cutoff in RANK_CUTOFFS:
        cell["hit@%d" % rank_cutoff] = (
            float(np.mean([stats.make_hit_scorer(rank_cutoff)(row) for row in bin_rows]))
            if bin_rows else None)
    return cell


def _build_curve_cell(curve_rows, bootstrap):
    cell = {"comparisons": len(curve_rows)}
    for rank_cutoff in RANK_CUTOFFS:
        cell.update(_build_hit_fields(curve_rows, rank_cutoff, bootstrap))
    cell["G_over_true_a"] = _compute_pair_mean_or_none(curve_rows, _compute_found_share,
                                                       bootstrap)
    inside, total = (sum(row["ptrue_inside"] for row in curve_rows),
                     sum(row["ptrue_total"] for row in curve_rows))
    cell["p_true_pooled"] = inside / total if total else None
    cell["p_true"] = _compute_pair_mean_or_none(curve_rows, _compute_inside_share, bootstrap)
    cell["p_rand"] = _compute_pair_mean_or_none(curve_rows, operator.itemgetter("prand_mean"),
                                                bootstrap)
    for key in ("n_a", "n_b", "G"):
        cell["mean_" + key] = float(np.mean([row[key] for row in curve_rows]))
    return cell


def _build_hit_fields(curve_rows, rank_cutoff, bootstrap):
    """hit@K with its interval, and the mean chance@K, over the pairs."""
    per_pair = _average_per_pair(curve_rows, stats.make_hit_scorer(rank_cutoff))
    hit = bootstrap.compute_row_interval(per_pair, read_pair_value)
    per_pair = _average_per_pair(curve_rows, lambda row: stats.compute_chance(
        row["n_a"] * row["n_b"], row["G"], rank_cutoff))
    return {"hit@%d" % rank_cutoff: hit,
            "chance@%d" % rank_cutoff: float(np.mean([row["v"] for row in per_pair]))}


def _compute_found_share(row):
    """G / (true pairs of a's region); None without true pairs there."""
    return row["G"] / row["true_a"] if row["true_a"] else None


def _compute_inside_share(row):
    """The share of the true neighbour pairs inside both windows."""
    return row["ptrue_inside"] / row["ptrue_total"] if row["ptrue_total"] else None


def _compute_pair_mean_or_none(rows, value, bootstrap):
    """The bootstrap mean of the per-pair means of `value`; None without a
    value."""
    per_pair = _average_per_pair(rows, value)
    return bootstrap.compute_row_interval(per_pair, read_pair_value) if per_pair else None


def read_pair_value(row):
    return row["v"]


def _average_per_pair(rows, value):
    """The mean of `value` over the rows of each (pair, extractor), with
    the finger of the pair."""
    by_pair = {}
    for row in rows:
        row_value = value(row)
        if row_value is not None:
            by_pair.setdefault((row["pair"], row["extractor"]),
                               []).append((row["finger"], row_value))
    return [{"pair": pair_index, "extractor": extractor, "finger": finger_values[0][0],
             "v": float(np.mean([row_value for _, row_value in finger_values]))}
            for (pair_index, extractor), finger_values in sorted(by_pair.items())]


def _extend_result(result, check):
    """The result block of Part 2 with the recording of Step 1b."""
    result["label"] += "; the recording of Brief RECS-7B, Step 1b"
    result["check_against_first_recording"] = check
    result["conventions"]["step_1b"] = (
        "epsilon = |T(p_k) - p_l| of the first wrong anchor pair; its percentile among the "
        "other wrong pairs, ties counted half; variances with ddof 1")
    return result


def _add_step1d(result, true_pair_records):
    """The result block of the declared Part 2 with the record of Step 1d."""
    result["label"] += "; the declared Part 2 with the record of Step 1d"
    result["conventions"]["step_1d"] = (
        "for S1 and S5, every true anchor pair (i, j) of a comparison with G >= 2: its share "
        "of true neighbours inside both windows, and |delta|, delta = wrap(theta_j - theta_i "
        "- phi_T), phi_T the rotation of the E0 transform")
    result["true_pairs_rows"] = sum(len(true_pair_columns[0])
                                    for _, true_pair_columns in true_pair_records)
    return result


def write_true_pairs(path, items):
    """Write the Step 1d rows, [(head, TruePairColumns)], as
    `runfiles.write_gzip_csv` would, in chunks; return the sha256 of the text."""
    digest = hashlib.sha256()
    with (open(path, "wb") as raw_file,
          gzip.GzipFile(filename="", mode="wb", fileobj=raw_file, mtime=0) as gzip_file):
        _write_true_pair_text(items, digest, gzip_file)
    return digest.hexdigest()


def _write_true_pair_text(items, digest, gzip_file):
    """Write the header and the rows into the gzip file and the digest, a
    chunk at a time."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(TRUE_PAIR_FIELDS)
    for head, true_pair_columns in items:
        _write_true_pair_rows(writer, head, true_pair_columns)
        if buffer.tell() > BUFFER_LIMIT_CHARACTERS:
            _flush_buffer(buffer, digest, gzip_file)
    _flush_buffer(buffer, digest, gzip_file)


def _write_true_pair_rows(writer, head, true_pair_columns):
    true_anchor_a, true_anchor_b, shares, abs_delta_deg = true_pair_columns
    for row_index in range(len(true_anchor_a)):
        writer.writerow([head[field] for field in TRUE_PAIR_HEAD]
                        + [int(true_anchor_a[row_index]), int(true_anchor_b[row_index]),
                           float(shares[row_index]), float(abs_delta_deg[row_index])])


def _flush_buffer(buffer, digest, gzip_file):
    """Write the text of the buffer out, add it to the digest, and empty the
    buffer."""
    chunk = buffer.getvalue().encode("utf-8")
    digest.update(chunk)
    gzip_file.write(chunk)
    buffer.seek(0)
    buffer.truncate()


# ------------------------------------------------------------ records of Part 1 and Part 2
def _write_records(repo_root, derived_root, report):
    """Write the files and the records of a PartReport."""
    code, is_provisional = _read_part_code(repo_root, report)
    output = runfiles.open_output(derived_root, report.kind, report.inputs.subset_id)
    report.result["files_sha256"] = _write_part_files(output, report)
    record = _make_part_record(report, code, is_provisional)
    return runfiles.publish(repo_root, output,
                            runfiles.RunRecords(record, _make_part_tracked(report, record)))


def _read_part_code(repo_root, report):
    """The code block, with the descriptor kernel for the controlled kinds,
    and whether the record is provisional."""
    code, is_provisional = read_code(repo_root, MODULE)
    if report.kind.startswith("drift-controlled"):
        code["descriptor_kernel"] = descriptor.collect_kernel_provenance()
    e0_record = report.inputs.loaded_subset["e0"]["record"]
    return code, bool(is_provisional or e0_record["record"]["provisional"])


def _write_part_files(output, report):
    files_sha256 = runfiles.write_tables(output, report.files)
    for name, write in (report.streams or {}).items():
        files_sha256[name] = write(os.path.join(output.partial_dir, name))
    return files_sha256


def _make_part_record(report, code, is_provisional):
    loaded_subset = report.inputs.loaded_subset
    return {"record": {"kind": report.label, "created": datetime.date.today().isoformat(),
                       "provisional": is_provisional}, **_make_declaration_fields(report),
            "brief": "RECS-7", "dataset": loaded_subset["dataset"],
            "manifests_verified_before_run": loaded_subset["verified"],
            "inputs": loaded_subset["inputs"], "code": code,
            "sources_sha256": report.inputs.sources, "result": report.result,
            "wall_seconds": time.time() - report.started}


def _make_part_tracked(report, record):
    loaded_subset = report.inputs.loaded_subset
    return {"dataset_id": report.inputs.subset_id, "set": record["dataset"]["set"],
            "protocol_id": "Brief RECS-7: %s" % report.label, **_make_declaration_fields(report),
            "metric_id": None,
            "statistics": "means with cluster intervals by finger; not a registered metric",
            "code_revision": record["code"]["revision"], "dirty": record["code"]["dirty"],
            "provisional": record["record"]["provisional"], "seed": report.inputs.seed,
            "n_genuine": len(loaded_subset["main"]), "n_impostor": 0,
            "tools": loaded_subset["inputs"],
            "manifests_verified_before_run": loaded_subset["verified"],
            "sources_sha256": report.inputs.sources, "result": report.result,
            "wall_seconds": record["wall_seconds"]}


def _make_declaration_fields(report):
    if report.declared:
        return {"declaration": report.declared, "read_from": report.inputs.declaration_file}
    return {"declaration": None, "declaration_note": NO_DECLARATION,
            "read_from": report.inputs.declaration_file}


# ------------------------------------------------------------ for every module of the study
def read_first_recording(repo_root, derived_root):
    """What a run after the result on the first recording of Part 2 reads:
    the tuned declaration file, the manifest check and the recorded
    comparisons; (RecordedInputs, rows)."""
    _, declaration_file = declarations.read(repo_root, TUNED_DECLARATION)
    verified = verify_manifests(repo_root, FIRST_RECORDING.subset_id)
    rows, source_record, digest = read_recording(repo_root, derived_root, FIRST_RECORDING)
    return RecordedInputs(declaration_file, verified, source_record, digest), rows


def verify_manifests(repo_root, subset_id):
    """The manifest check of the corpus of a subset."""
    return templates.resolve_verified(repo_root, subset_id)[1]


def read_recording(repo_root, derived_root, recording):
    """The rows of a recorded file, checked against the sha256 in its run
    record; (rows, the run record, the digests for `sources`)."""
    source_record = read_committed_record(repo_root, recording.record_path)
    content_sha256 = source_record["result"]["files_sha256"][recording.file_name]
    directory = runfiles.locate_output_dir(derived_root, recording.kind, recording.subset_id)
    rows = runfiles.read_gzip_csv(os.path.join(directory, recording.file_name), content_sha256)
    digest = {"record": recording.record_path, "record_sha256": corpus.compute_sha256(
        os.path.join(repo_root, recording.record_path)), "file": recording.file_name,
              "content_sha256": content_sha256}
    return rows, source_record, digest


def read_committed_record(repo_root, record_path):
    """The run record at `record_path`; it refuses a provisional record and
    one from a dirty tree."""
    with open(os.path.join(repo_root, record_path), encoding="utf-8") as record_file:
        record = json.load(record_file)
    if record["provisional"] or record["dirty"]:
        raise ValueError("%s is provisional or from a dirty tree" % record_path)
    return record


def find_run_records(repo_root, subset_id, kind):
    """The paths of the committed records of one kind of run on a subset."""
    runs_directory = os.path.join(repo_root, "runs")
    pattern = "-%s-%s-" % (subset_id.replace("/", "_"), kind)
    return [os.path.join("runs", run_name, "results.json")
            for run_name in sorted(os.listdir(runs_directory)) if pattern in run_name]


def draw_bootstrap(statistics, rows):
    """The FingerBootstrap of the fingers of recorded rows, drawn as
    [statistics] of the declaration says."""
    fingers = sorted({row["finger"] for row in rows}, key=int)
    return stats.draw_bootstrap(stats.read_bootstrap_stream(statistics), fingers)


def read_comparison_head(comparison):
    """The pair, extractor, setting, natural, d and psi of a recorded
    comparison."""
    return {"pair": int(comparison["pair"]), "extractor": comparison["extractor"],
            "setting": comparison["setting"], "natural": comparison["natural"] == "True",
            "d": parse_number(comparison["d"]), "psi": parse_number(comparison["psi"])}


def parse_number(text):
    """A number of a recorded CSV field; None for an empty field."""
    return None if text == "" else float(text)


def select_displaced_rows(rows, extractor, d_px):
    """The recorded comparisons of one extractor with the centre displaced
    by d."""
    return [row for row in select_rows(rows, natural="False", extractor=extractor)
            if float(row["d"]) == d_px]


def compute_hit1(rows):
    """The share of recorded comparisons whose first true anchor pair ranks
    first."""
    return float(np.mean([row["rank"] == "1" for row in rows]))


def count_without_true_pairs(rows):
    return sum(row["G"] == 0 for row in rows)


def group_curve_rows(rows, is_natural):
    """[({setting, natural, extractor}, rows)]: the rows of each curve, one
    per setting, controlled or natural, and extractor, then all rows."""
    groups = [({"setting": setting.name, "natural": is_natural_curve, "extractor": extractor},
               [row for row in select_rows(rows, setting=setting.name, extractor=extractor)
                if is_natural(row) == is_natural_curve])
              for setting, is_natural_curve, extractor
              in itertools.product(SETTINGS, (False, True), templates.EXTRACTORS)]
    return groups + [({"setting": "all", "natural": "both", "extractor": "both"}, rows)]


def select_rows(rows, **values):
    """The rows whose fields have the given values, in their order."""
    return [row for row in rows if all(row[key] == value for key, value in values.items())]


def publish_after_result(repo_root, report):
    """Write the records of an AfterResultReport."""
    code, is_provisional = read_code(repo_root, report.run.module)
    record = _make_after_result_record(report, code, is_provisional)
    tracked = _make_after_result_tracked(report, record)
    return runfiles.publish(repo_root, report.output, runfiles.RunRecords(record, tracked))


def _make_after_result_record(report, code, is_provisional):
    return {"record": {"kind": report.run.record_kind,
                       "created": datetime.date.today().isoformat(),
                       "provisional": bool(is_provisional)},
            "declaration": None, "declaration_note": report.run.declaration_note,
            "read_from": report.inputs.declaration_file, "brief": report.run.brief,
            "code": code, "sources": report.inputs.sources,
            "manifests_verified_before_run": report.inputs.verified, "result": report.result,
            "wall_seconds": time.time() - report.started}


def _make_after_result_tracked(report, record):
    source_record = report.inputs.source_record
    return {"dataset_id": report.run.subset_id, "set": source_record["set"],
            "protocol_id": report.run.protocol_id, "declaration": None,
            "declaration_note": report.run.declaration_note,
            "read_from": report.inputs.declaration_file, "metric_id": None,
            "statistics": report.run.statistics, "code_revision": record["code"]["revision"],
            "dirty": record["code"]["dirty"], "provisional": record["record"]["provisional"],
            "seed": report.inputs.seed, "n_genuine": source_record["n_genuine"],
            "n_impostor": 0, "tools": source_record["tools"],
            "manifests_verified_before_run": report.inputs.verified,
            "sources": report.inputs.sources, "result": report.result,
            "wall_seconds": record["wall_seconds"]}


def read_code(repo_root, module):
    """The code block of a record with the sha256 of `module`, and whether
    the record is provisional."""
    code, is_provisional = extraction.read_provenance()
    code["modules"] = runfiles.hash_modules(repo_root, (module,))
    return code, is_provisional
