"""The decomposition of the model of link 3 of the drift theory into its two
halves, after the result, on fvc2002/DB1_B. It reads the per-comparison file
of the controlled displacement run, checks its sha256, and fits nothing. It
has no declaration.

For each comparison, with c = min(n_a - 1, n_b - 1), q = 1 - exp(-p_rand),
p_true = ptrue_inside / ptrue_total:
1. The wrong side. Observed: m_w = R_wrong x c, the count of the best wrong
   anchor pair. Predicted: the maximum of N_w = n_a n_b - G independent
   Bin(n_a - 1, q).
2. The true side. Observed: m_t = R_true x c. Predicted: the maximum of G
   independent Bin(G - 1, p_true) + Bin(n_a - G, q).
3. The whole model. Both counts capped at c; with the two maxima
   independent, P_lo = P(max_true > max_wrong), P_hi = P(max_true >=
   max_wrong). G = 0 is counted apart and left out.

Report for each setting, controlled and natural, extractor, and pooled: the
mean observed and the mean predicted maximum of each side, and the share of
comparisons above the predicted median; hit@1 in bins of (P_lo + P_hi) / 2,
with the mean P_lo and P_hi of the bin, the spread over the curves, and the
share of bins whose hit@1 lies in [mean P_lo, mean P_hi].

The share of best wrong pairs within one ridge period of the true
correspondence is not computed: the run did not record the anchor pair of
the best wrong pair, its e is measured between the centres and not from the
true correspondence, and no ridge period of the DB1_B pairs is recorded.

The model functions here serve the collapse check, Step 1 and the verdicts.

Outputs: `derived/recs/drift-decompose/fvc2002_DB1_B/` and
`runs/<date>-fvc2002_DB1_B-drift-decompose-<rev7>/results.json`.
"""
import logging
import math
import operator
import time
from typing import NamedTuple

import numpy as np

from implementation.common import runfiles
from implementation.studies.drift import drift

logger = logging.getLogger(__name__)


class ModelParameters(NamedTuple):
    """The counts of one recorded comparison for the model of link 3: G,
    n_a, n_b, p_true and q, each None where the comparison has none."""
    n_true_pairs: int
    n_a: int
    n_b: int
    p_true: float
    random_match_probability: float


MODULE = "implementation/studies/drift/drift_decompose.py"
SUBSET = "fvc2002/DB1_B"
P_MID_EDGES = tuple(0.1 * index for index in range(11))
MIN_BIN = 30          # comparisons; convention, as drift_collapse
# log k! for k = 0 to 4000
LOG_FACTORIALS = np.concatenate([[0.0], np.cumsum(np.log(np.arange(1, 4001, dtype=float)))])
FIELDS = ("pair", "finger", "extractor", "setting", "natural", "d", "psi", "n_a", "n_b", "G",
          "c", "q", "p_true", "mw_obs", "mw_mean", "mw_median", "mt_obs", "mt_mean",
          "mt_median", "P_lo", "P_hi", "hit1")
NOT_COMPUTED = ("the share of best wrong pairs within one ridge period of the true "
                "correspondence: the run did not record the anchor pair of the best wrong "
                "pair, its e is measured between the centres, and no ridge period of the "
                "DB1_B pairs is recorded")
MEDIAN_PROBABILITY = 0.5
WHOLE_COUNT_TOLERANCE = 1e-6   # R x c of a recorded comparison lies this near a whole count
OBSERVED_RATIOS = (("mw_obs", "R_wrong"), ("mt_obs", "R_true"))   # the observed count: R x c
RUN = drift.AfterResultRun(
    module=MODULE, kind="drift-decompose", subset_id=SUBSET, record_kind="drift decomposition",
    brief="RECS-7", protocol_id="Brief RECS-7: the decomposition of link 3, after the result",
    statistics="means and binned shares; not a registered metric")


# ------------------------------------------------------------ run
def run(repo_root, derived_root):
    """The decomposition on the first recording of Part 2."""
    started = time.time()
    inputs, comparisons = drift.read_first_recording(repo_root, derived_root)
    logger.info("%d comparisons", len(comparisons))
    rows = [build_decomposition_row(comparison) for comparison in comparisons]
    result = _build_result(rows)
    output = runfiles.open_output(derived_root, RUN.kind, RUN.subset_id)
    result["files_sha256"] = runfiles.write_tables(output, {"decompose.csv.gz": (FIELDS, rows)})
    return drift.publish_after_result(
        repo_root, drift.AfterResultReport(RUN, inputs, output, result, started))


def _build_result(rows):
    cells = build_tables(rows)
    return {"label": "the decomposition of the model of link 3, after the result, on "
                     "fvc2002/DB1_B; nothing fitted",
            "min_bin": MIN_BIN, "p_edges": [round(edge, 1) for edge in P_MID_EDGES],
            "curves": cells, "spread": compute_spread(cells), "not_computed": NOT_COMPUTED,
            "counts": {"comparisons": len(rows), "G0": drift.count_without_true_pairs(rows),
                       "without_model": sum(row["P_lo"] is None for row in rows)}}


# ------------------------------------------------------------ one comparison
def build_decomposition_row(comparison):
    """The row of one recorded comparison; None for what is not defined."""
    parameters = read_model_parameters(comparison)
    count_cap = compute_count_cap(parameters)
    row = _start_row(comparison, parameters, count_cap)
    if count_cap < 1 or parameters.random_match_probability is None:
        return row
    check_whole_counts(comparison, count_cap)
    row.update(read_observed_counts(comparison, count_cap))
    n_wrong_pairs = count_wrong_pairs(parameters)
    if n_wrong_pairs > 0:
        row["mw_mean"], row["mw_median"] = summarise(*compute_max_distribution(
            compute_wrong_base_pmf(parameters), n_wrong_pairs))
    if not has_true_side(parameters):
        return row
    row["mt_mean"], row["mt_median"] = summarise(*compute_max_distribution(
        compute_true_base_pmf(parameters), parameters.n_true_pairs))
    row["P_lo"], row["P_hi"] = compute_model_p_lo_and_p_hi(parameters)
    return row


def read_model_parameters(comparison):
    """The ModelParameters of one recorded comparison."""
    p_rand = drift.parse_number(comparison["prand_mean"])
    return ModelParameters(int(comparison["G"]), int(comparison["n_a"]), int(comparison["n_b"]),
                           read_p_true(comparison), compute_random_match_probability(p_rand))


def read_p_true(comparison):
    """ptrue_inside / ptrue_total of a recorded comparison; None without
    true neighbour pairs."""
    total = int(comparison["ptrue_total"])
    return int(comparison["ptrue_inside"]) / total if total else None


def compute_random_match_probability(p_rand):
    """q = 1 - exp(-p_rand); None without p_rand."""
    return None if p_rand is None else 1.0 - math.exp(-p_rand)


def _start_row(comparison, parameters, count_cap):
    return dict(drift.read_comparison_head(comparison), finger=comparison["finger"],
                n_a=parameters.n_a, n_b=parameters.n_b, G=parameters.n_true_pairs, c=count_cap,
                q=parameters.random_match_probability, p_true=parameters.p_true, mw_obs=None,
                mw_mean=None, mw_median=None, mt_obs=None, mt_mean=None, mt_median=None,
                P_lo=None, P_hi=None, hit1=comparison["rank"] == "1")


def check_whole_counts(comparison, count_cap):
    """Refuse a recorded R whose R x c is not a whole count."""
    for _, ratio_field in OBSERVED_RATIOS:
        match_ratio = drift.parse_number(comparison[ratio_field])
        if match_ratio is None:
            continue
        count = match_ratio * count_cap
        if abs(count - round(count)) > WHOLE_COUNT_TOLERANCE:
            raise ValueError("pair %s: R x c = %r is not a whole count"
                             % (comparison["pair"], count))


def read_observed_counts(comparison, count_cap):
    """{mw_obs, mt_obs}: the recorded R x c rounded, of the best wrong and the
    best true anchor pair that the comparison recorded."""
    counts = {}
    for key, ratio_field in OBSERVED_RATIOS:
        match_ratio = drift.parse_number(comparison[ratio_field])
        if match_ratio is not None:
            counts[key] = int(round(match_ratio * count_cap))
    return counts


def compute_model_p_lo_and_p_hi(parameters):
    """(P_lo, P_hi) of the exact-count model of the ModelParameters, both
    counts capped at c; (None, None) where the model is not defined."""
    if not is_model_defined(parameters):
        return None, None
    count_cap = compute_count_cap(parameters)
    true_pmf, _ = compute_capped_true_max(parameters, count_cap)
    if count_wrong_pairs(parameters) <= 0:
        return 1.0, 1.0
    _, wrong_cdf = compute_capped_wrong_max(parameters, count_cap)
    return compute_p_lo_and_p_hi(true_pmf, wrong_cdf)


def is_model_defined(parameters):
    return (parameters.random_match_probability is not None
            and compute_count_cap(parameters) >= 1 and has_true_side(parameters))


def compute_count_cap(parameters):
    """c = min(n_a - 1, n_b - 1)."""
    return min(parameters.n_a - 1, parameters.n_b - 1)


def has_true_side(parameters):
    """Whether the true side has a model: G > 0, and p_true when G >= 2."""
    return parameters.n_true_pairs != 0 and not (parameters.n_true_pairs >= 2
                                                 and parameters.p_true is None)


def compute_capped_true_max(parameters, count_cap):
    """The pmf and the cdf of the maximum of the true side, capped at c."""
    return compute_max_distribution(cap(compute_true_base_pmf(parameters), count_cap),
                                    parameters.n_true_pairs)


def compute_capped_wrong_max(parameters, count_cap):
    """The pmf and the cdf of the maximum of the wrong side, capped at c."""
    return compute_max_distribution(cap(compute_wrong_base_pmf(parameters), count_cap),
                                    count_wrong_pairs(parameters))


def count_wrong_pairs(parameters):
    """N_w = n_a n_b - G."""
    return parameters.n_a * parameters.n_b - parameters.n_true_pairs


# ------------------------------------------------------------ distributions
def compute_wrong_base_pmf(parameters):
    """Bin(n_a - 1, q)."""
    return compute_binomial_pmf(parameters.n_a - 1, parameters.random_match_probability)


def compute_true_base_pmf(parameters):
    """Bin(G - 1, p_true) + Bin(n_a - G, q); p_true counts only when G >= 2."""
    n_true_pairs = parameters.n_true_pairs
    return np.convolve(
        compute_binomial_pmf(n_true_pairs - 1,
                             parameters.p_true if n_true_pairs >= 2 else 0.0),
        compute_binomial_pmf(parameters.n_a - n_true_pairs,
                             parameters.random_match_probability))


def compute_binomial_pmf(n_trials, probability):
    """The pmf of Bin(n, p) on 0..n."""
    if n_trials <= 0:
        return np.array([1.0])
    pmf = np.zeros(n_trials + 1)
    if probability <= 0.0:
        pmf[0] = 1.0
        return pmf
    if probability >= 1.0:
        pmf[n_trials] = 1.0
        return pmf
    successes = np.arange(n_trials + 1)
    return np.exp(LOG_FACTORIALS[n_trials] - LOG_FACTORIALS[successes]
                  - LOG_FACTORIALS[n_trials - successes] + successes * math.log(probability)
                  + (n_trials - successes) * math.log1p(-probability))


def cap(pmf, count_cap):
    if len(pmf) <= count_cap + 1:
        return pmf
    out = pmf[:count_cap + 1].copy()
    out[count_cap] += pmf[count_cap + 1:].sum()
    return out


def compute_max_distribution(pmf, n_draws):
    """The pmf and the cdf of the maximum of N independent draws."""
    cdf = np.minimum(np.cumsum(pmf), 1.0) ** n_draws
    return np.diff(np.concatenate([[0.0], cdf])), cdf


def summarise(pmf, cdf):
    """The mean and the median of a distribution on 0, 1, ..."""
    return float((np.arange(len(pmf)) * pmf).sum()), int(np.argmax(cdf >= MEDIAN_PROBABILITY))


def compute_p_lo_and_p_hi(true_pmf, wrong_cdf):
    """P(T > W) and P(T >= W) for the pmf of T and the cdf of W, both from 0."""
    length = max(len(true_pmf), len(wrong_cdf))
    true_padded = np.concatenate([true_pmf, np.zeros(length - len(true_pmf))])
    wrong_padded = np.concatenate([wrong_cdf, np.ones(length - len(wrong_cdf))])
    below = np.concatenate([[0.0], wrong_padded[:-1]])
    return float((true_padded * below).sum()), float((true_padded * wrong_padded).sum())


# ------------------------------------------------------------ tables
def build_tables(rows):
    """One cell per curve: both sides and the calibration of the model."""
    return [dict(head, comparisons=len(curve_rows), G0=drift.count_without_true_pairs(curve_rows),
                 wrong=summarise_side(curve_rows, "mw"), true=summarise_side(curve_rows, "mt"),
                 model=compute_calibration(curve_rows))
            for head, curve_rows in drift.group_curve_rows(rows, operator.itemgetter("natural"))]


def summarise_side(curve_rows, side):
    """The observed and the predicted mean of one side ("mw" or "mt"), and
    the share of observed counts above the predicted median."""
    usable = [row for row in curve_rows
              if row[side + "_obs"] is not None and row[side + "_mean"] is not None]
    if not usable:
        return {"comparisons": 0}
    return {"comparisons": len(usable),
            "observed_mean": float(np.mean([row[side + "_obs"] for row in usable])),
            "predicted_mean": float(np.mean([row[side + "_mean"] for row in usable])),
            "share_above_predicted_median": float(
                np.mean([row[side + "_obs"] > row[side + "_median"] for row in usable]))}


def compute_calibration(curve_rows):
    """hit@1 in the bins of P_mid, and the share of bins with MIN_BIN
    comparisons whose hit@1 lies in [mean P_lo, mean P_hi]."""
    usable = [row for row in curve_rows if row["P_lo"] is not None]
    bins = [_compute_calibration_bin(usable, bin_index)
            for bin_index in range(len(P_MID_EDGES) - 1)]
    used = [bin_cell for bin_cell in bins if bin_cell["comparisons"] >= MIN_BIN]
    return {"comparisons": len(usable), "bins": bins, "bins_used": len(used), "share_within": (
        sum(bin_cell["within"] for bin_cell in used) / len(used)) if used else None}


def _compute_calibration_bin(usable, bin_index):
    lower, upper = P_MID_EDGES[bin_index], P_MID_EDGES[bin_index + 1]
    is_last = bin_index == len(P_MID_EDGES) - 2
    bin_rows = [row for row in usable
                if lower <= compute_p_mid(row["P_lo"], row["P_hi"]) < upper
                or (is_last and compute_p_mid(row["P_lo"], row["P_hi"]) == upper)]
    cell = {"from": round(lower, 1), "to": round(upper, 1), "comparisons": len(bin_rows),
            "hit1": None, "P_lo_mean": None, "P_hi_mean": None, "within": None}
    if bin_rows:
        cell.update(_measure_calibration_bin(bin_rows))
    return cell


def compute_p_mid(p_lo, p_hi):
    """(P_lo + P_hi) / 2."""
    return (p_lo + p_hi) / 2.0


def _measure_calibration_bin(bin_rows):
    hit1 = float(np.mean([row["hit1"] for row in bin_rows]))
    p_lo = float(np.mean([row["P_lo"] for row in bin_rows]))
    p_hi = float(np.mean([row["P_hi"] for row in bin_rows]))
    return {"hit1": hit1, "P_lo_mean": p_lo, "P_hi_mean": p_hi,
            "within": bool(p_lo <= hit1 <= p_hi)}


def compute_spread(cells):
    """For each bin of P_mid, max - min of hit@1 over the curves with
    MIN_BIN comparisons in it."""
    parts = [cell for cell in cells if cell["setting"] != "all"]
    out = []
    for bin_index in range(len(P_MID_EDGES) - 1):
        hits = [cell["model"]["bins"][bin_index]["hit1"] for cell in parts
                if cell["model"]["bins"][bin_index]["comparisons"] >= MIN_BIN]
        out.append(
            {"from": round(P_MID_EDGES[bin_index], 1), "to": round(P_MID_EDGES[bin_index + 1], 1),
             "curves": len(hits), "spread": (max(hits) - min(hits)) if len(hits) >= 2 else None})
    return out
