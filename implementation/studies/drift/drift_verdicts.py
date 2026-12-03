"""The verdicts of experiments/RECS7-part2-DB1A.toml on the declared Part 2
recording of one subset (`make drift-part2`). It reads the recorded files,
checks their sha256, and fits nothing. Each active prediction is judged on
its point estimate; a cluster bootstrap interval by finger is given beside
the means; the withdrawn ones are reported.

It applies, unchanged, the committed code of the decomposition
(`drift_decompose.build_decomposition_row`, `compute_model_p_lo_and_p_hi`),
the collapse (`drift_collapse.compute_margin`, `compute_bins`,
`find_half_point`), Step 1 (`drift_step1.compute_sides`,
`compute_overdispersion`, `compute_shortfall`, `compute_disk_minus_square`,
`compute_direction_range`) and the checks (`drift_checks.compute_p12`,
`compute_p14`, the kappa formulas).

Conventions fixed here, before the data of P18 are read: Spearman of P18
is taken over every recorded true-pair row of the setting and extractor,
controlled and natural; the variant model replaces q by q~ = (mean m over
the wrong pairs) / (n_a - 1) in both W and the random part of T.

Outputs: `derived/recs/drift-verdicts/<subset>/` and
`runs/<date>-<subset>-drift-verdicts-<rev7>/results.json`.
"""
import datetime
import itertools
import logging
import math
import os
import time
from typing import NamedTuple

import numpy as np

from implementation.common import corpus, declarations, pool, runfiles, stats
from implementation.extraction import templates
from implementation.studies.drift import drift
from implementation.studies.drift import drift_checks
from implementation.studies.drift import drift_collapse
from implementation.studies.drift import drift_decompose
from implementation.studies.drift import drift_step1

logger = logging.getLogger(__name__)


class Evidence(NamedTuple):
    """What the verdicts judge: the recorded comparisons, the true-pair rows,
    the columns of the comparisons, the columns of the model, and the
    bootstrap."""
    rows: list
    true_pair_rows: list
    columns: dict
    model: dict
    bootstrap: stats.FingerBootstrap


class Sample(NamedTuple):
    """Values with the pair index and the finger index of each."""
    values: np.ndarray
    pair_indices: np.ndarray
    finger_indices: np.ndarray


class VerdictsReport(NamedTuple):
    """A finished run of the verdicts: what it read, where it writes, its
    result block and its start time."""
    inputs: drift.RecordedInputs
    output: runfiles.Output
    result: dict
    started: float


MODULE = "implementation/studies/drift/drift_verdicts.py"
SUBSETS = ("fvc2002/DB1_B", "fvc2002/DB1_A")
KIND = "drift-part2"
SERIAL_VARIABLE = "DRIFT_VERDICTS_SERIAL"
MIN_BIN = 30
P1_D_PX = (20.0, 30.0, 40.0, 60.0, 80.0)
P2_D_PX = (40.0, 60.0, 80.0)
SQUARES = ("S1", "S3", "S4", "S5")
AXES_DEG = (0.0, 90.0, 180.0, 270.0)
DIAGONALS_DEG = (45.0, 135.0, 225.0, 315.0)
DIRECTION_GROUPS = (("axes", AXES_DEG), ("diagonals", DIAGONALS_DEG))
P8_SETTINGS = ("S4", "S5")
NUMBER_COLUMNS = ("d", "psi", "G", "true_a", "n_a", "n_b", "eps_wrong_pct", "eps_wrong_px",
                  "drift_px")
MODEL_COLUMNS = ("P_lo", "P_hi", "M", "mw_obs", "mw_mean", "mw_pit", "mt_obs", "mt_mean", "mt_pit",
                 "Pv_lo", "Pv_hi")
SIDE_COLUMNS = ("mw_obs", "mw_mean", "mw_pit", "mt_obs", "mt_mean", "mt_pit")
_JOB = {}
CHUNK_COMPARISONS = 2000   # comparisons in one task of the pool
LOG_EVERY_CHUNKS = 100
KAPPA_TOLERANCE = 0.03     # P1 and P2: |ratio - kappa| <= 0.03
P4_TOLERANCE = 0.15
P5_BIN_LIMIT = 0.8
EDGE_TOLERANCE = 1e-12
P6_MARGIN_FROM = 0.5
P6_MARGIN_TO = 2.5
P7_FAR_D_PX = 80.0
P13_MARGIN_FROM = 3.5
P13_MIN_HIT1 = 0.9
P15_TOLERANCE = 0.05
P16_PERCENTILE_LIMIT = 0.5


# ------------------------------------------------------------ run
def run(repo_root, derived_root, subset_id):
    """The verdicts on the declared Part 2 of one subset."""
    started = time.time()
    if subset_id not in SUBSETS:
        raise ValueError("the verdicts run on %s only" % ", ".join(SUBSETS))
    declaration, declaration_file = declarations.read(repo_root, drift.DECLARATION_7B)
    verified = drift.verify_manifests(repo_root, subset_id)
    path, part2_record = read_part2_record(repo_root, subset_id, declaration_file)
    rows, true_pair_rows = read_part2_files(derived_root, subset_id, part2_record)
    logger.info("%d comparisons and %d true-pair rows", len(rows), len(true_pair_rows))
    evidence = _gather_evidence(rows, true_pair_rows, declaration["statistics"])
    logger.info("the verdicts")
    result = _build_result(declaration, evidence, subset_id)
    inputs = drift.RecordedInputs(declaration_file, verified, part2_record,
                                  _describe_sources(repo_root, path, part2_record),
                                  declaration["statistics"]["seed"])
    output = runfiles.open_output(derived_root, "drift-verdicts", subset_id)
    return _publish(repo_root, VerdictsReport(inputs, output, result, started))


# ------------------------------------------------------------ inputs
def read_part2_record(repo_root, subset_id, declaration_file):
    """The one committed record of the declared Part 2 of the subset."""
    found = drift.find_run_records(repo_root, subset_id, KIND)
    if len(found) != 1:
        raise ValueError("the verdicts need one record of %s for %s, found %d"
                         % (KIND, subset_id, len(found)))
    part2_record = drift.read_committed_record(repo_root, found[0])
    if part2_record["declaration"] != declaration_file:
        raise ValueError("%s was made under another declaration" % found[0])
    return found[0], part2_record


def read_part2_files(derived_root, subset_id, part2_record):
    """The comparisons and the true-pair rows of the declared Part 2,
    checked against their sha256."""
    directory = runfiles.locate_output_dir(derived_root, KIND, subset_id)
    files_sha256 = part2_record["result"]["files_sha256"]
    return [runfiles.read_gzip_csv(os.path.join(directory, name), files_sha256[name])
            for name in ("comparisons.csv.gz", "true_pairs.csv.gz")]


def _describe_sources(repo_root, path, part2_record):
    return {"record": path, "record_sha256": corpus.compute_sha256(os.path.join(repo_root, path)),
            "files_sha256": part2_record["result"]["files_sha256"]}


def _gather_evidence(rows, true_pair_rows, statistics):
    bootstrap = drift.draw_bootstrap(statistics, rows)
    columns = build_comparison_columns(rows, bootstrap.fingers)
    return Evidence(rows, true_pair_rows, columns, compute_model_columns(rows), bootstrap)


def _build_result(declaration, evidence, subset_id):
    verdicts, zero_true_pair_counts = judge_predictions(evidence)
    return {"label": "the verdicts of experiments/RECS7-part2-DB1A.toml on %s" % subset_id,
            "summary": summarise_verdicts(declaration, verdicts), "verdicts": verdicts,
            "G0": zero_true_pair_counts, "reported": compute_reported(evidence),
            "conventions": {"P18": "Spearman over every recorded true-pair row of the setting "
                                   "and extractor, controlled and natural",
                            "variant": "q~ = mean m over the wrong pairs / (n_a - 1)",
                            "intervals": "cluster bootstrap by finger, %d draws"
                                         % len(evidence.bootstrap.draws)}}


def summarise_verdicts(declaration, verdicts):
    """{prediction: withdrawn, held or failed}, in the order of the numbers."""
    status = {prediction: declaration["predictions"][prediction]["status"]
              for prediction in declaration["predictions"] if prediction.startswith("P")}
    return {prediction: ("withdrawn" if status[prediction] == "withdrawn" else
                         ("held" if verdicts[prediction]["held"] else "failed"))
            for prediction in sorted(status, key=lambda prediction: int(prediction[1:]))}


# ------------------------------------------------------------ the model per row
def compute_model_columns(rows):
    """{name: array} of MODEL_COLUMNS over the comparisons; NaN where a
    value is None."""
    spans = [(start, min(start + CHUNK_COMPARISONS, len(rows)))
             for start in range(0, len(rows), CHUNK_COMPARISONS)]
    _JOB.clear()
    _JOB["rows"] = rows
    out = []
    try:
        for chunk_index, chunk in enumerate(
            pool.run(spans, _compute_chunk_model_values, SERIAL_VARIABLE)):
            out.extend(chunk)
            _log_progress(chunk_index, len(spans))
    finally:
        _JOB.clear()
    return {name: np.array([np.nan if row_values[column_index] is None
                            else float(row_values[column_index]) for row_values in out])
            for column_index, name in enumerate(MODEL_COLUMNS)}


def _log_progress(chunk_index, n_chunks):
    if (chunk_index + 1) % LOG_EVERY_CHUNKS == 0:
        logger.info("model: %d of %d chunks", chunk_index + 1, n_chunks)


def _compute_chunk_model_values(span):
    start, stop = span
    return [compute_model_values(comparison) for comparison in _JOB["rows"][start:stop]]


def compute_model_values(comparison):
    """The values of MODEL_COLUMNS of one comparison: the model, its margin,
    both sides, and the variant model with q~."""
    decomposition = drift_decompose.build_decomposition_row(comparison)
    sides_row = drift_step1.compute_sides(comparison)
    parameters = drift_decompose.read_model_parameters(comparison)
    variant_p_lo, variant_p_hi = drift_decompose.compute_model_p_lo_and_p_hi(
        parameters._replace(random_match_probability=_compute_variant_probability(
            comparison, parameters.n_a)))
    values = {"P_lo": decomposition["P_lo"], "P_hi": decomposition["P_hi"],
              "M": drift_collapse.compute_margin(parameters), "Pv_lo": variant_p_lo,
              "Pv_hi": variant_p_hi, **{key: sides_row[key] for key in SIDE_COLUMNS}}
    return tuple(values[name] for name in MODEL_COLUMNS)


def _compute_variant_probability(comparison, n_a):
    """q~ = (mean m over the wrong pairs) / (n_a - 1), within [0, 1]."""
    wrong_count_mean = drift.parse_number(comparison["m_wrong_mean"])
    return (None if wrong_count_mean is None or n_a < 2
            else min(1.0, max(0.0, wrong_count_mean / (n_a - 1))))


# ------------------------------------------------------------ columns
def build_comparison_columns(rows, fingers):
    """{name: array} of the comparisons: the numbers (NaN when empty), the
    labels, the finger index "f", hit@1, hit@20, the overdispersion "over"
    and the shortfall "short"."""
    columns = {key: np.array([np.nan if row[key] == "" else float(row[key]) for row in rows])
               for key in NUMBER_COLUMNS}
    columns.update(_build_label_columns(rows, fingers))
    columns["hit1"] = np.array([row["rank"] == "1" for row in rows], float)
    columns["hit20"] = np.array(
        [row["rank"] != "" and int(row["rank"]) <= drift.WIDE_RANK_CUTOFF for row in rows], float)
    columns["over"] = _build_optional_column(map(drift_step1.compute_overdispersion, rows))
    columns["short"] = _build_optional_column(map(drift_step1.compute_shortfall, rows))
    return columns


def _build_label_columns(rows, fingers):
    finger_index = {finger: index for index, finger in enumerate(fingers)}
    return {"setting": np.array([row["setting"] for row in rows]),
            "extractor": np.array([row["extractor"] for row in rows]),
            "natural": np.array([row["natural"] == "True" for row in rows]),
            "pair": np.array([int(row["pair"]) for row in rows]),
            "f": np.array([finger_index[row["finger"]] for row in rows])}


def _build_optional_column(values):
    return np.array([np.nan if value is None else value for value in values])


# ------------------------------------------------------------ predictions
def judge_predictions(evidence):
    """The verdict of each prediction, and the counts of G = 0."""
    verdicts = {"P1": judge_p1(evidence), "P2": judge_p2(evidence)}
    verdicts["P4"], verdicts["P5"], zero_true_pair_counts = judge_p4_p5(evidence)
    verdicts.update(P6=judge_p6(evidence), P7=judge_p7(evidence), P8=judge_p8(evidence),
                    P11=judge_p11(evidence), P16=judge_p16(evidence), P17=judge_p17(evidence),
                    P12=judge_p12(evidence.rows), P13=judge_p13(evidence),
                    P14=judge_p14(evidence.rows), P15=judge_p15(evidence.rows),
                    P18=judge_p18(evidence.true_pair_rows))
    return verdicts, zero_true_pair_counts


def judge_p1(evidence):
    """P1: the controlled ratio of every setting, extractor and d of P1_D_PX
    lies within KAPPA_TOLERANCE of kappa."""
    ratio = _compute_found_ratio(evidence.columns)
    cells = []
    for setting, extractor, d_px in itertools.product(drift.SETTINGS, templates.EXTRACTORS,
                                                      P1_D_PX):
        is_selected = _is_selected(evidence.columns, setting=setting.name, extractor=extractor,
                                   natural=False, d=d_px)
        ratio_interval = _compute_per_pair_interval_of(ratio, is_selected, evidence)
        kappa = drift_checks.compute_kappa(setting.name, d_px)
        cells.append({"setting": setting.name, "extractor": extractor, "d": d_px,
                      "ratio": ratio_interval, "kappa": kappa,
                      "deviation": ratio_interval["mean"] - kappa,
                      "held": bool(abs(ratio_interval["mean"] - kappa) <= KAPPA_TOLERANCE)})
    return {"held": all(cell["held"] for cell in cells), "cells": cells}


def judge_p2(evidence):
    """P2: in the squares, the ratio along the axes lies within
    KAPPA_TOLERANCE of kappa_square, and along the diagonals above it."""
    ratio = _compute_found_ratio(evidence.columns)
    cells = []
    for setting, extractor, d_px, (group, group_psi_deg) in itertools.product(
            SQUARES, templates.EXTRACTORS, P2_D_PX, DIRECTION_GROUPS):
        is_selected = _is_selected(evidence.columns, setting=setting, extractor=extractor,
                                   natural=False, d=d_px, psi=group_psi_deg)
        ratio_interval = _compute_per_pair_interval_of(ratio, is_selected, evidence)
        kappa = float(np.mean([drift_checks.compute_kappa_square(d_px, psi_deg)
                               for psi_deg in group_psi_deg]))
        deviation = ratio_interval["mean"] - kappa
        is_cell_held = abs(deviation) <= KAPPA_TOLERANCE if group == "axes" else deviation > 0.0
        cells.append({"setting": setting, "extractor": extractor, "d": d_px,
                      "directions": group, "ratio": ratio_interval, "kappa": kappa,
                      "deviation": deviation, "held": bool(is_cell_held)})
    return {"held": all(cell["held"] for cell in cells), "cells": cells}


def _compute_per_pair_interval_of(values, is_selected, evidence):
    """`compute_per_pair_interval` of the selected values."""
    columns = evidence.columns
    return compute_per_pair_interval(
        Sample(values[is_selected], columns["pair"][is_selected], columns["f"][is_selected]),
        evidence.bootstrap)


def compute_per_pair_interval(sample, bootstrap):
    """The mean over the comparisons of each pair, then over the pairs."""
    is_finite = np.isfinite(sample.values)
    pair_keys, pair_positions = np.unique(sample.pair_indices[is_finite], return_inverse=True)
    sums = np.bincount(pair_positions, weights=sample.values[is_finite])
    counts = np.bincount(pair_positions)
    pair_fingers = np.zeros(len(pair_keys), int)
    pair_fingers[pair_positions] = sample.finger_indices[is_finite]
    return compute_mean_interval(sums / counts, pair_fingers, bootstrap)


def _compute_found_ratio(columns):
    """G / (true pairs of a's region); NaN without true pairs there."""
    return np.where(columns["true_a"] > 0,
                    columns["G"] / np.where(columns["true_a"] > 0, columns["true_a"], 1), np.nan)


def judge_p4_p5(evidence):
    """P4 and P5 over the bins of P_mid, and the counts of G = 0."""
    p_mid = drift_decompose.compute_p_mid(evidence.model["P_lo"], evidence.model["P_hi"])
    edges = np.array(drift_decompose.P_MID_EDGES)
    bin_indices = _find_bins(p_mid, edges)
    bins = []
    for bin_index in range(len(edges) - 1):
        is_in_bin = bin_indices == bin_index
        bins.append({"from": float(edges[bin_index]), "to": float(edges[bin_index + 1]),
                     "comparisons": int(is_in_bin.sum()),
                     **_measure_p_mid_bin(evidence, p_mid, is_in_bin)})
    measured = [cell for cell in bins if "difference" in cell]
    has_no_true_pairs = evidence.columns["G"] == 0
    return ({"held": all(abs(cell["difference"]["mean"]) <= P4_TOLERANCE for cell in measured),
             "bins": bins},
            {"held": all(cell["difference"]["mean"] > 0.0 for cell in measured
                         if _is_below_p5_limit(cell)),
             "bins_below": [cell for cell in bins if _is_below_p5_limit(cell)]},
            {"G0": int(has_no_true_pairs.sum()),
             "G0_hit1": int(evidence.columns["hit1"][has_no_true_pairs].sum())})


def _measure_p_mid_bin(evidence, p_mid, is_in_bin):
    """hit@1, the mean P_mid, P_lo and P_hi of a bin with MIN_BIN
    comparisons, and hit@1 - P_mid with its interval; nothing otherwise."""
    if is_in_bin.sum() < MIN_BIN:
        return {}
    columns, model = evidence.columns, evidence.model
    return {"hit1": float(columns["hit1"][is_in_bin].mean()),
            "P_mid": float(p_mid[is_in_bin].mean()),
            "P_lo": float(model["P_lo"][is_in_bin].mean()),
            "P_hi": float(model["P_hi"][is_in_bin].mean()),
            "difference": _compute_interval_of(columns["hit1"] - p_mid, is_in_bin, evidence)}


def _is_below_p5_limit(cell):
    return cell["to"] <= P5_BIN_LIMIT + EDGE_TOLERANCE


def judge_p6(evidence):
    """P6: the mean spread of hit@1 between the curves is smaller over the
    bins of P_mid than over the bins of M from 0.5 to 2.5."""
    columns, model = evidence.columns, evidence.model
    p_mid = drift_decompose.compute_p_mid(model["P_lo"], model["P_hi"])
    spread_p_mid = _compute_spread(columns, _find_bins(
        p_mid, np.array(drift_decompose.P_MID_EDGES)), range(len(drift_decompose.P_MID_EDGES) - 1))
    edges = drift_collapse.MARGIN_EDGES
    kept_bins = [bin_index for bin_index in range(len(edges) - 1)
                 if edges[bin_index] >= P6_MARGIN_FROM and edges[bin_index + 1] <= P6_MARGIN_TO]
    spread_margin = _compute_spread(columns, _find_bins(model["M"], np.array(edges)), kept_bins)
    return {"held": bool(spread_p_mid["mean"] < spread_margin["mean"]), "P_mid": spread_p_mid,
            "M_0.5_to_2.5": spread_margin}


def _compute_spread(columns, bin_indices, kept_bins):
    """For each kept bin, the spread of hit@1 between the curves with
    MIN_BIN comparisons in it, and the mean of the spreads."""
    curves = _select_curves(columns)
    spreads = [_compute_bin_spread(columns, curves, bin_indices == bin_index)
               for bin_index in kept_bins]
    defined = [spread for spread in spreads if spread is not None]
    return {"spreads": spreads, "mean": float(np.mean(defined)) if defined else None}


def _compute_bin_spread(columns, curves, is_in_bin):
    hits = [float(columns["hit1"][is_curve & is_in_bin].mean()) for _, is_curve in curves
            if (is_curve & is_in_bin).sum() >= MIN_BIN]
    return max(hits) - min(hits) if len(hits) >= 2 else None


def judge_p7(evidence):
    """P7: from d = 0 to d = 80 the best true count falls by more than the
    best wrong count changes, in every setting and extractor."""
    cells = [_judge_p7_cell(evidence, setting.name, extractor)
             for setting, extractor in itertools.product(drift.SETTINGS, templates.EXTRACTORS)]
    return {"held": all(cell["held"] for cell in cells), "cells": cells}


def _judge_p7_cell(evidence, setting_name, extractor):
    means = {}
    for d_px in (0.0, P7_FAR_D_PX):
        is_selected = _is_selected(evidence.columns, setting=setting_name, extractor=extractor,
                                   natural=False, d=d_px)
        means[("true", d_px)] = _compute_interval_of(evidence.model["mt_obs"], is_selected,
                                                     evidence)
        means[("wrong", d_px)] = _compute_interval_of(evidence.model["mw_obs"], is_selected,
                                                      evidence)
    fall = means[("true", 0.0)]["mean"] - means[("true", P7_FAR_D_PX)]["mean"]
    change = means[("wrong", P7_FAR_D_PX)]["mean"] - means[("wrong", 0.0)]["mean"]
    return {"setting": setting_name, "extractor": extractor, "true_d0": means[("true", 0.0)],
            "true_d80": means[("true", P7_FAR_D_PX)], "wrong_d0": means[("wrong", 0.0)],
            "wrong_d80": means[("wrong", P7_FAR_D_PX)], "true_fall": fall,
            "wrong_change": change, "held": bool(fall > abs(change))}


def judge_p8(evidence):
    """P8: in S4 and S5 the observed best counts of both sides lie above
    their predicted means."""
    cells = []
    for setting_name, extractor in itertools.product(P8_SETTINGS, templates.EXTRACTORS):
        is_selected = _is_selected(evidence.columns, setting=setting_name, extractor=extractor,
                                   natural=False)
        cells.extend(dict(_judge_p8_side(evidence, is_selected, side), setting=setting_name,
                          extractor=extractor) for side in ("mt", "mw"))
    return {"held": all(cell["held"] for cell in cells), "cells": cells}


def _judge_p8_side(evidence, is_selected, side):
    model = evidence.model
    has_both_values = (is_selected & np.isfinite(model[side + "_obs"])
                       & np.isfinite(model[side + "_mean"]))
    difference = _compute_interval_of(model[side + "_obs"] - model[side + "_mean"],
                                      has_both_values, evidence)
    return {"side": "true" if side == "mt" else "wrong",
            "observed": float(model[side + "_obs"][has_both_values].mean()),
            "predicted": float(model[side + "_mean"][has_both_values].mean()),
            "difference": difference, "held": bool(difference["mean"] > 0.0)}


def judge_p11(evidence):
    """P11: the shortfall of S1 is positive and larger than that of S4."""
    return _judge_setting_means(evidence, ("short", "shortfall"), _is_p11_held)


def _is_p11_held(shortfalls):
    return (shortfalls["S1"]["mean"] > 0.0
            and shortfalls["S1"]["mean"] > shortfalls["S4"]["mean"])


def judge_p16(evidence):
    """P16: the mean epsilon percentile of every setting is below
    P16_PERCENTILE_LIMIT, and lower in S1 than in S5."""
    return _judge_setting_means(evidence, ("eps_wrong_pct", "eps_percentile"), _is_p16_held)


def _is_p16_held(epsilon_percentiles):
    return (all(epsilon_percentiles[setting]["mean"] < P16_PERCENTILE_LIMIT
                for setting in epsilon_percentiles)
            and epsilon_percentiles["S1"]["mean"] < epsilon_percentiles["S5"]["mean"])


def judge_p17(evidence):
    """P17: S5 has the largest mean overdispersion."""
    return _judge_setting_means(evidence, ("over", "overdispersion"), _is_p17_held)


def _is_p17_held(overdispersions):
    return max(overdispersions, key=lambda setting: overdispersions[setting]["mean"]) == "S5"


def _judge_setting_means(evidence, column_and_key, is_held):
    """For each extractor, the controlled mean of one column in each
    setting, held when `is_held` of the means; held when every extractor
    holds."""
    column, key = column_and_key
    cells = []
    for extractor in templates.EXTRACTORS:
        means = {setting.name: _compute_interval_of(evidence.columns[column], _is_selected(
            evidence.columns, setting=setting.name, extractor=extractor, natural=False), evidence)
                 for setting in drift.SETTINGS}
        cells.append({"extractor": extractor, key: means, "held": bool(is_held(means))})
    return {"held": all(cell["held"] for cell in cells), "cells": cells}


def judge_p12(rows):
    """P12: on the natural drift, Spearman(drift, m_a) < 0 and every bin at
    least the formula."""
    cells = drift_checks.compute_p12(rows)
    return {"held": all(_is_p12_held(cell) for cell in cells), "cells": cells}


def _is_p12_held(cell):
    return cell["spearman_drift_m_a"] < 0 and all(bin_cell["ratio_at_least_formula"]
                                                  for bin_cell in cell["bins"])


def judge_p13(evidence):
    """P13: in every controlled curve, hit@1 >= P13_MIN_HIT1 in each bin of
    M with MIN_BIN comparisons from P13_MARGIN_FROM upward."""
    bin_indices = _find_bins(evidence.model["M"], np.array(drift_collapse.MARGIN_EDGES))
    cells = []
    for (setting, is_natural, extractor), is_curve in _select_curves(evidence.columns):
        if is_natural:
            continue
        bins = _measure_p13_bins(evidence.columns, is_curve, bin_indices)
        cells.append({"setting": setting, "extractor": extractor, "bins": bins,
                      "held": all(bin_cell["hit1"] >= P13_MIN_HIT1 for bin_cell in bins)})
    return {"held": all(cell["held"] for cell in cells), "cells": cells}


def _measure_p13_bins(columns, is_curve, bin_indices):
    edges = drift_collapse.MARGIN_EDGES
    bins = []
    for bin_index in range(len(edges) - 1):
        is_in_bin = is_curve & (bin_indices == bin_index)
        if edges[bin_index] < P13_MARGIN_FROM or is_in_bin.sum() < MIN_BIN:
            continue
        bins.append({"from": float(edges[bin_index]),
                     "to": None if math.isinf(edges[bin_index + 1])
                     else float(edges[bin_index + 1]), "comparisons": int(is_in_bin.sum()),
                     "hit1": float(columns["hit1"][is_in_bin].mean())})
    return bins


def judge_p14(rows):
    """P14: at d = 60 and 80, S5 has the highest hit@1, and S1 and S2 the two
    lowest."""
    cells = drift_checks.compute_p14(rows)
    return {"held": all(cell["S5_highest"] and cell["S1_S2_lowest"] for cell in cells),
            "cells": cells}


def judge_p15(rows):
    """P15: at every d, |hit@1(S2) - hit@1(S1)| <= P15_TOLERANCE."""
    cells = drift_step1.compute_disk_minus_square(rows)
    return {"held": all(abs(cell["S2_minus_S1"]) <= P15_TOLERANCE for cell in cells),
            "cells": cells}


def judge_p18(true_pair_rows):
    """P18: Spearman(|delta|, share) of S5 is negative and larger in size
    than that of S1, for each extractor."""
    cells = []
    for extractor in templates.EXTRACTORS:
        spearman = {setting: _correlate_true_pairs(true_pair_rows, extractor, setting)
                    for setting in drift.STEP1D_SETTINGS}
        cells.append({"extractor": extractor, "rho": spearman,
                      "held": bool(_is_p18_held(spearman))})
    return {"held": all(cell["held"] for cell in cells), "cells": cells}


def _correlate_true_pairs(true_pair_rows, extractor, setting):
    setting_rows = drift.select_rows(true_pair_rows, extractor=extractor, setting=setting)
    return {"rows": len(setting_rows), "spearman": stats.compute_spearman(
        np.array([float(row["abs_delta_deg"]) for row in setting_rows]),
        np.array([float(row["share"]) for row in setting_rows]))}


def _is_p18_held(spearman):
    spearman_s1, spearman_s5 = spearman["S1"]["spearman"], spearman["S5"]["spearman"]
    return (spearman_s5 is not None and spearman_s5 < 0.0 and spearman_s1 is not None
            and abs(spearman_s1) < abs(spearman_s5))


# ------------------------------------------------------------ reported; selections and intervals
def compute_reported(evidence):
    """What the declaration reports without a prediction: the ranges of P3,
    the curves, and the variant model with q~."""
    return {"P3_ranges": drift_step1.compute_direction_range(evidence.rows),
            "P9_eps_percentile_and_P10_overdispersion": "see P16 and P17",
            "curves": [_report_curve(evidence, head, is_curve)
                       for head, is_curve in _select_curves(evidence.columns)],
            "variant_q_tilde": _report_variant(evidence)}


def _select_curves(columns):
    """[((setting, natural, extractor), mask)] of each curve."""
    return [((setting.name, is_natural, extractor),
             _is_selected(columns, setting=setting.name, natural=is_natural, extractor=extractor))
            for setting, is_natural, extractor
            in itertools.product(drift.SETTINGS, (False, True), templates.EXTRACTORS)]


def _is_selected(columns, **conditions):
    is_selected = np.ones(len(columns["pair"]), bool)
    for key, value in conditions.items():
        is_selected &= (np.isin(columns[key], value) if isinstance(value, (tuple, list))
                        else (columns[key] == value))
    return is_selected


def _report_curve(evidence, head, is_curve):
    setting, is_natural, extractor = head
    columns, model = evidence.columns, evidence.model
    cell = {"setting": setting, "natural": is_natural, "extractor": extractor,
            "comparisons": int(is_curve.sum()),
            "mid_pit_wrong": _compute_interval_of(model["mw_pit"], is_curve, evidence)["mean"],
            "mid_pit_true": _compute_interval_of(model["mt_pit"], is_curve, evidence)["mean"],
            "eps_px_median": float(np.nanmedian(columns["eps_wrong_px"][is_curve]))
            if np.isfinite(columns["eps_wrong_px"][is_curve]).any() else None,
            "M_half": _find_margin_half_point(evidence, is_curve)}
    if not is_natural:
        cell["by_d"] = [_report_d(columns, is_curve & (columns["d"] == d_px), d_px)
                        for d_px in drift.D_PX]
    return cell


def _compute_interval_of(values, is_selected, evidence):
    """`compute_mean_interval` of the selected values."""
    return compute_mean_interval(values[is_selected], evidence.columns["f"][is_selected],
                                 evidence.bootstrap)


def compute_mean_interval(values, finger_indices, bootstrap):
    """The mean of the finite values and its cluster interval by finger."""
    is_finite = np.isfinite(values)
    if not is_finite.any():
        return {"mean": None, "lo": None, "hi": None, "n": 0}
    out = stats.compute_interval(float(values[is_finite].mean()), stats.compute_bootstrap_means(
        values[is_finite], finger_indices[is_finite], bootstrap))
    out["n"] = int(is_finite.sum())
    return out


def _find_margin_half_point(evidence, is_curve):
    margin_rows = [
        {"M": None if not np.isfinite(margin_value) else margin_value, "hit1": bool(hit)}
        for margin_value, hit in zip(evidence.model["M"][is_curve],
                                     evidence.columns["hit1"][is_curve])]
    return drift_collapse.find_half_point(
        drift_collapse.compute_bins(margin_rows, "M", drift_collapse.MARGIN_EDGES))


def _report_d(columns, is_at_d, d_px):
    return {"d": d_px, "hit1": float(columns["hit1"][is_at_d].mean()),
            "hit20": float(columns["hit20"][is_at_d].mean()),
            "n_b_mean": float(columns["n_b"][is_at_d].mean())}


def _report_variant(evidence):
    """hit@1 and the mean P_mid of the variant model in the bins of P_mid."""
    variant_p_mid = drift_decompose.compute_p_mid(evidence.model["Pv_lo"], evidence.model["Pv_hi"])
    edges = np.array(drift_decompose.P_MID_EDGES)
    bin_indices = _find_bins(variant_p_mid, edges)
    out = []
    for bin_index in range(len(edges) - 1):
        is_in_bin = bin_indices == bin_index
        out.append({"from": float(edges[bin_index]), "to": float(edges[bin_index + 1]),
                    "comparisons": int(is_in_bin.sum()),
                    "hit1": float(evidence.columns["hit1"][is_in_bin].mean())
                    if is_in_bin.any() else None,
                    "P_mid": float(variant_p_mid[is_in_bin].mean()) if is_in_bin.any() else None})
    return out


def _find_bins(values, edges):
    """The bin of each value: edges are increasing; the last bin is closed."""
    bin_indices = np.searchsorted(edges, values, side="right") - 1
    bin_indices = np.where(values == edges[-1], len(edges) - 2, bin_indices)
    return np.where(~np.isnan(values) & (bin_indices >= 0) & (bin_indices <= len(edges) - 2),
                    bin_indices, -1)


# ------------------------------------------------------------ records
def _publish(repo_root, report):
    code, is_provisional = drift.read_code(repo_root, MODULE)
    record = {"record": {"kind": "drift verdicts", "created": datetime.date.today().isoformat(),
                         "provisional": bool(is_provisional)},
              "declaration": report.inputs.declaration_file, "code": code,
              "sources": report.inputs.sources,
              "manifests_verified_before_run": report.inputs.verified, "result": report.result,
              "wall_seconds": time.time() - report.started}
    return runfiles.publish(repo_root, report.output,
                            runfiles.RunRecords(record, _make_tracked(report, record)))


def _make_tracked(report, record):
    part2_record = report.inputs.source_record
    return {"dataset_id": report.output.subset_id, "set": part2_record["set"],
            "protocol_id": "RECS7-part2-DB1A: the verdicts",
            "declaration": report.inputs.declaration_file, "metric_id": None,
            "statistics": "means, shares and Spearman with cluster intervals by finger; not a "
                          "registered metric",
            "code_revision": record["code"]["revision"], "dirty": record["code"]["dirty"],
            "provisional": record["record"]["provisional"], "seed": report.inputs.seed,
            "n_genuine": part2_record["n_genuine"], "n_impostor": 0,
            "tools": part2_record["tools"],
            "manifests_verified_before_run": report.inputs.verified,
            "sources": report.inputs.sources, "result": report.result,
            "wall_seconds": record["wall_seconds"]}
