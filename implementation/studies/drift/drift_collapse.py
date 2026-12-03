"""The collapse check of link 3 of the drift theory (the note
RECS-CENTROID-DRIFT-THEORY-2026-12-02), after the result, on fvc2002/DB1_B.
It reads the per-comparison file of the controlled displacement run, checks
its sha256 against the run record, and fits nothing.

For each comparison:
- lambda = p_rand, the mean number of random candidates per neighbour;
  q = 1 - exp(-lambda);
- p_true = ptrue_inside / ptrue_total of the comparison;
- n = n_a, the minutiae of the region of a;
- M = (G - 1)(p_true - q) / sqrt((n - 1) q (1 - q));
- z_N = Phi^-1(1 - 1/N), N = n_a n_b; Phi^-1 is `statistics.NormalDist`;
- hit@1: the first true anchor pair ranks first.
Conventions: G = 0 has no M and is counted apart; G = 1 gives M = 0; q = 0
with a positive numerator gives M = +inf; N < 2 has no z_N.

Report: hit@1 in bins of M and of M - z_N for each setting, for the
controlled displacements and for the natural drift, both extractors, and
pooled; for each bin, the spread of hit@1 over the curves with at least
MIN_BIN comparisons in it; for each curve, the M where hit@1 first reaches
0.5, by linear interpolation between the centres of the two bins around it.

Outputs: `derived/recs/drift-collapse/fvc2002_DB1_B/` and
`runs/<date>-fvc2002_DB1_B-drift-collapse-<rev7>/results.json`.
"""
import logging
import math
import operator
import time
from statistics import NormalDist

import numpy as np

from implementation.common import runfiles
from implementation.studies.drift import drift, drift_decompose

logger = logging.getLogger(__name__)

MODULE = "implementation/studies/drift/drift_collapse.py"
SUBSET = "fvc2002/DB1_B"
THEORY = "RECS-CENTROID-DRIFT-THEORY-2026-12-02 (chat assistant), section 3"
MARGIN_EDGES = (-math.inf, 0.0) + tuple(0.5 * index
                                        for index in range(1, 21)) + (12.0, 15.0, math.inf)
MARGIN_MINUS_QUANTILE_EDGES = ((-math.inf,) + tuple(-4.0 + 0.5 * index for index in range(0, 29))
                               + (math.inf,))
MIN_BIN = 30          # comparisons; convention
FIELDS = ("pair", "finger", "extractor", "setting", "natural", "d", "psi", "n_a", "n_b", "G",
          "p_true", "lambda", "q", "M", "z_N", "M_minus_z", "hit1")
HALF_POINT_HIT1 = 0.5   # the hit@1 whose M `find_half_point` finds
RUN = drift.AfterResultRun(
    module=MODULE, kind="drift-collapse", subset_id=SUBSET, record_kind="drift collapse check",
    brief="RECS-7", protocol_id="Brief RECS-7: the collapse check of link 3, after the result",
    statistics="hit@1 in bins; not a registered metric")


def run(repo_root, derived_root):
    """The collapse check on the first recording of Part 2."""
    started = time.time()
    inputs, comparisons = drift.read_first_recording(repo_root, derived_root)
    rows = build_collapse_rows(comparisons)
    logger.info("%d comparisons", len(rows))
    result = _build_result(rows)
    output = runfiles.open_output(derived_root, RUN.kind, RUN.subset_id)
    result["files_sha256"] = runfiles.write_tables(output, {"collapse.csv.gz": (FIELDS, rows)})
    return drift.publish_after_result(
        repo_root, drift.AfterResultReport(RUN, inputs, output, result, started))


def build_collapse_rows(comparisons):
    return [_build_collapse_row(comparison) for comparison in comparisons]


def _build_collapse_row(comparison):
    parameters = drift_decompose.read_model_parameters(comparison)
    margin_value = compute_margin(parameters)
    quantile = compute_normal_quantile(parameters.n_a * parameters.n_b)
    return {**drift.read_comparison_head(comparison), "finger": comparison["finger"],
            "n_a": parameters.n_a, "n_b": parameters.n_b, "G": parameters.n_true_pairs,
            "p_true": parameters.p_true, "lambda": drift.parse_number(comparison["prand_mean"]),
            "q": parameters.random_match_probability, "M": margin_value, "z_N": quantile,
            "M_minus_z": (None if margin_value is None or quantile is None
                          else margin_value - quantile), "hit1": comparison["rank"] == "1"}


def compute_margin(parameters):
    """M of one comparison of the ModelParameters; None when G = 0 or when
    p_true, q or n >= 2 is missing."""
    n_true_pairs, n_a, p_true, random_match_probability = (
        parameters.n_true_pairs, parameters.n_a, parameters.p_true,
        parameters.random_match_probability)
    if n_true_pairs == 0:
        return None
    if n_true_pairs == 1:
        return 0.0
    if random_match_probability is None or p_true is None or n_a < 2:
        return None
    numerator = (n_true_pairs - 1) * (p_true - random_match_probability)
    denominator = math.sqrt((n_a - 1) * random_match_probability
                            * (1.0 - random_match_probability))
    if denominator == 0.0:
        return math.inf if numerator > 0 else (0.0 if numerator == 0 else -math.inf)
    return numerator / denominator


def compute_normal_quantile(n_anchor_pairs):
    return None if n_anchor_pairs < 2 else NormalDist().inv_cdf(1.0 - 1.0 / n_anchor_pairs)


def _build_result(rows):
    cells = build_curves(rows)
    return {"label": "the collapse check of link 3, after the result, on fvc2002/DB1_B; "
                     "nothing fitted",
            "theory": THEORY, "min_bin": MIN_BIN, "m_edges": _list_edges(MARGIN_EDGES),
            "m_minus_z_edges": _list_edges(MARGIN_MINUS_QUANTILE_EDGES),
            "curves": cells, "spread_M": compute_spread(cells, "M"),
            "spread_M_minus_z": compute_spread(cells, "M_minus_z"),
            "counts": {"comparisons": len(rows), "G0": drift.count_without_true_pairs(rows),
                       "M_infinite": sum(row["M"] is not None and math.isinf(row["M"])
                                         for row in rows)}}


def _list_edges(edges):
    return [None if math.isinf(edge) else edge for edge in edges]


def build_curves(rows):
    """One cell per curve: hit@1, and hit@1 in the bins of M and of M - z_N
    with the half point of each."""
    return [_build_curve(head, curve_rows) for head, curve_rows
            in drift.group_curve_rows(rows, operator.itemgetter("natural"))]


def _build_curve(head, curve_rows):
    cell = dict(head, comparisons=len(curve_rows),
                G0=drift.count_without_true_pairs(curve_rows),
                hit1=float(np.mean([row["hit1"] for row in curve_rows])) if curve_rows else None)
    for key, edges in (("M", MARGIN_EDGES), ("M_minus_z", MARGIN_MINUS_QUANTILE_EDGES)):
        bins = compute_bins(curve_rows, key, edges)
        cell["by_" + key] = bins
        cell["half_" + key] = find_half_point(bins)
    return cell


def compute_bins(rows, key, edges):
    """hit@1 in the bins of `key`; the last bin holds its upper edge when
    that is infinite."""
    out = []
    values = [(row[key], row["hit1"]) for row in rows if row[key] is not None]
    for lower, upper in zip(edges[:-1], edges[1:]):
        hits = [is_hit for value, is_hit in values
                if lower <= value < upper or (math.isinf(upper) and value == upper)]
        out.append({"from": None if math.isinf(lower) else lower, "to": None if math.isinf(upper)
                    else upper, "centre": _compute_centre(lower, upper), "comparisons": len(hits),
                    "hit1": float(np.mean(hits)) if hits else None})
    return out


def _compute_centre(lower, upper):
    return None if math.isinf(lower) or math.isinf(upper) else (lower + upper) / 2.0


def find_half_point(bins):
    """The value where hit@1 first reaches 0.5, scanning the bins upwards,
    by linear interpolation between the centres of the bins around it; only
    bins with a centre and at least MIN_BIN comparisons."""
    points = [(cell["centre"], cell["hit1"]) for cell in bins
              if cell["centre"] is not None and cell["comparisons"] >= MIN_BIN]
    for (centre_low, hit_low), (centre_high, hit_high) in zip(points, points[1:]):
        if hit_low < HALF_POINT_HIT1 <= hit_high:
            return (centre_low + (HALF_POINT_HIT1 - hit_low) * (centre_high - centre_low)
                    / (hit_high - hit_low))
    return None


def compute_spread(cells, key):
    """For each bin, max - min of hit@1 over the curves of one setting,
    natural or not, and extractor, that have MIN_BIN comparisons in it."""
    parts = [cell for cell in cells if cell["setting"] != "all"]
    out = []
    for bin_index, bin_cell in enumerate(parts[0]["by_" + key]):
        hits = [cell["by_" + key][bin_index]["hit1"] for cell in parts
                if cell["by_" + key][bin_index]["comparisons"] >= MIN_BIN]
        out.append({"from": bin_cell["from"], "to": bin_cell["to"], "curves": len(hits),
                    "spread": (max(hits) - min(hits)) if len(hits) >= 2 else None,
                    "min": min(hits) if hits else None, "max": max(hits) if hits else None})
    return out
