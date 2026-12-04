"""Step 1 of Brief RECS-7B on fvc2002/DB1_B, after the result, with no
declaration. It reads recorded files, checks their sha256, and fits nothing.

1a. Both sides of the decomposition of `drift_decompose`, with the predicted
    maxima truncated at c = min(n_a - 1, n_b - 1), and the mid-PIT of each
    observed count: u = P(X < x) + P(X = x) / 2, X the predicted maximum.
1b. From the extended recording of Part 2 (`make drift-controlled-ext`):
    the mean percentile of epsilon of the best wrong pair; the
    overdispersion ratio var(shares) / (p (1 - p) / (G - 1)) over the
    comparisons with G >= 3 and 0 < p < 1; the relative shortfall
    1 - mean(m) / ((n_a - 1) q) of the wrong pairs; the mean observed best
    true and best wrong counts against d.
1c. From the first recording (f05d4ff): hit@1(S2) - hit@1(S1) at each d;
    the range over the 8 directions of the mean G / true pairs of a's
    region at d = 60 and 80, square (S1) against disk (S2).

Outputs: `derived/recs/drift-step1/fvc2002_DB1_B/` and
`runs/<date>-fvc2002_DB1_B-drift-step1-<rev7>/results.json`.
"""
import itertools
import logging
import time

import numpy as np

from implementation.common import declarations, runfiles
from implementation.extraction import templates
from implementation.studies.drift import drift
from implementation.studies.drift import drift_decompose

logger = logging.getLogger(__name__)

MODULE = "implementation/studies/drift/drift_step1.py"
SUBSET = "fvc2002/DB1_B"
EXTENDED_KIND = "drift-controlled-ext"
FILE = "comparisons.csv.gz"
RANGE_D_PX = (60.0, 80.0)
SQUARE_AND_DISK = ("S1", "S2")   # the settings that Step 1c compares
FIELDS = ("pair", "extractor", "setting", "natural", "d", "psi", "c", "mw_obs", "mw_mean",
          "mw_median", "mw_pit", "mt_obs", "mt_mean", "mt_median", "mt_pit")
MIN_OVERDISPERSION_TRUE_PAIRS = 3
RUN = drift.AfterResultRun(
    module=MODULE, kind="drift-step1", subset_id=SUBSET, record_kind="drift, Step 1 of RECS-7B",
    brief="RECS-7B", protocol_id="Brief RECS-7B, Step 1, after the result",
    statistics="means and shares; not a registered metric")


# ------------------------------------------------------------ run
def run(repo_root, derived_root):
    """Step 1 on the extended and the first recording of Part 2."""
    started = time.time()
    _, declaration_file = declarations.read(repo_root, drift.TUNED_DECLARATION)
    verified = drift.verify_manifests(repo_root, SUBSET)
    extended_rows, _, extended_source = drift.read_recording(
        repo_root, derived_root, drift.Recording(find_extended_record(repo_root), SUBSET,
                                                 EXTENDED_KIND, FILE))
    first_rows, source_record, first_source = drift.read_recording(
        repo_root, derived_root, drift.FIRST_RECORDING)
    logger.info("%d comparisons in the extended recording, %d in the first", len(extended_rows),
                len(first_rows))
    side_rows = [compute_sides(comparison) for comparison in extended_rows]
    result = _build_result(extended_rows, side_rows, first_rows)
    output = runfiles.open_output(derived_root, RUN.kind, RUN.subset_id)
    result["files_sha256"] = runfiles.write_tables(output, {"sides.csv.gz": (FIELDS, side_rows)})
    inputs = drift.RecordedInputs(declaration_file, verified, source_record,
                                  {"extended": extended_source, "first": first_source})
    return drift.publish_after_result(
        repo_root, drift.AfterResultReport(RUN, inputs, output, result, started))


def find_extended_record(repo_root):
    """The one committed record of the extended recording."""
    found = drift.find_run_records(repo_root, SUBSET, EXTENDED_KIND)
    if len(found) != 1:
        raise ValueError("Step 1 needs one record of %s, found %d" % (EXTENDED_KIND, len(found)))
    return found[0]


def _build_result(extended_rows, side_rows, first_rows):
    return {
        "label": "Step 1 of Brief RECS-7B on fvc2002/DB1_B, after the result; nothing fitted",
        "curves": build_curves(extended_rows, side_rows),
        "counts_against_d": compute_counts_against_d(side_rows),
        "disk_minus_square": compute_disk_minus_square(first_rows),
        "direction_range": compute_direction_range(first_rows),
        "conventions": {"truncation": "both predicted maxima capped at c",
                        "mid_pit": "u = P(X < x) + P(X = x) / 2",
                        "overdispersion": "comparisons with G >= 3 and 0 < p < 1",
                        "shortfall": "comparisons with q > 0 and n_a >= 2"}}


# ------------------------------------------------------------ 1a
def compute_sides(comparison):
    """The truncated predictions of one comparison and the mid-PIT of its
    observed counts."""
    parameters = drift_decompose.read_model_parameters(comparison)
    count_cap = drift_decompose.compute_count_cap(parameters)
    out = dict(drift.read_comparison_head(comparison), c=count_cap, mw_obs=None, mw_mean=None,
               mw_median=None, mw_pit=None, mt_obs=None, mt_mean=None, mt_median=None,
               mt_pit=None)
    if count_cap < 1 or parameters.random_match_probability is None:
        return out
    out.update(drift_decompose.read_observed_counts(comparison, count_cap))
    if drift_decompose.count_wrong_pairs(parameters) > 0 and out["mw_obs"] is not None:
        out.update(_describe_side(
            "mw", drift_decompose.compute_capped_wrong_max(parameters, count_cap), out["mw_obs"]))
    if drift_decompose.has_true_side(parameters) and out["mt_obs"] is not None:
        out.update(_describe_side(
            "mt", drift_decompose.compute_capped_true_max(parameters, count_cap), out["mt_obs"]))
    return out


def _describe_side(side, max_distribution, observed):
    """The predicted mean and median of one side and the mid-PIT of the
    observed count."""
    pmf, cdf = max_distribution
    mean, median = drift_decompose.summarise(pmf, cdf)
    return {side + "_mean": mean, side + "_median": median,
            side + "_pit": compute_mid_probability_integral_transform(pmf, cdf, observed)}


def compute_mid_probability_integral_transform(pmf, cdf, count):
    below = cdf[count - 1] if count >= 1 else 0.0
    return float(below + drift.TIE_WEIGHT * pmf[count])


# ------------------------------------------------------------ 1b
def build_curves(extended_rows, side_rows):
    """One cell per curve: both sides, the epsilon of the best wrong pair,
    the overdispersion and the shortfall."""
    by_curve = {}
    for row in side_rows:
        by_curve.setdefault((row["setting"], row["natural"], row["extractor"]), []).append(row)
    return [_build_curve(head, curve_rows, _select_curve_side_rows(head, side_rows, by_curve))
            for head, curve_rows in drift.group_curve_rows(extended_rows, _is_natural)]


def _is_natural(row):
    return row["natural"] == "True"


def _select_curve_side_rows(head, side_rows, by_curve):
    if head["setting"] == "all":
        return side_rows
    return by_curve.get((head["setting"], head["natural"], head["extractor"]), [])


def _build_curve(head, curve_rows, curve_side_rows):
    overdispersions = [compute_overdispersion(row) for row in curve_rows]
    return dict(head, comparisons=len(curve_rows), wrong=build_side_table(curve_side_rows, "mw"),
                true=build_side_table(curve_side_rows, "mt"),
                eps_percentile_mean=_compute_mean(
                    [drift.parse_number(row["eps_wrong_pct"]) for row in curve_rows]),
                eps_px_median=_compute_epsilon_median(curve_rows),
                overdispersion_mean=_compute_mean(overdispersions),
                overdispersion_comparisons=sum(value is not None for value in overdispersions),
                shortfall_mean=_compute_mean([compute_shortfall(row) for row in curve_rows]))


def _compute_epsilon_median(curve_rows):
    values = [float(row["eps_wrong_px"]) for row in curve_rows if row["eps_wrong_px"] != ""]
    return float(np.median(values)) if values else None


def build_side_table(curve_rows, side):
    usable = [row for row in curve_rows if row[side + "_mean"] is not None]
    return {"comparisons": len(usable),
            "observed_mean": _compute_mean([row[side + "_obs"] for row in usable]),
            "predicted_mean": _compute_mean([row[side + "_mean"] for row in usable]),
            "share_above_predicted_median": _compute_mean(
                [row[side + "_obs"] > row[side + "_median"] for row in usable]),
            "mid_pit_mean": _compute_mean([row[side + "_pit"] for row in usable])}


def compute_overdispersion(comparison):
    """var(shares) / (p (1 - p) / (G - 1)); None unless G >= 3 and 0 < p < 1."""
    n_true_pairs = int(comparison["G"])
    share_mean, share_variance = (drift.parse_number(comparison["share_true_mean"]),
                                  drift.parse_number(comparison["share_true_var"]))
    if not _has_share_spread(n_true_pairs, share_mean, share_variance):
        return None
    return share_variance / (share_mean * (1.0 - share_mean) / (n_true_pairs - 1))


def _has_share_spread(n_true_pairs, share_mean, share_variance):
    return not (n_true_pairs < MIN_OVERDISPERSION_TRUE_PAIRS or share_mean is None
                or share_variance is None or not 0.0 < share_mean < 1.0)


def compute_shortfall(comparison):
    """1 - mean(m) / ((n_a - 1) q) of the wrong pairs; None without q > 0."""
    wrong_count_mean, p_rand, n_a = (drift.parse_number(comparison["m_wrong_mean"]),
                                     drift.parse_number(comparison["prand_mean"]),
                                     int(comparison["n_a"]))
    if wrong_count_mean is None or p_rand is None or n_a < 2:
        return None
    random_match_probability = drift_decompose.compute_random_match_probability(p_rand)
    return (None if random_match_probability <= 0.0
            else 1.0 - wrong_count_mean / ((n_a - 1) * random_match_probability))


def compute_counts_against_d(side_rows):
    """The mean observed best true and best wrong counts of each setting,
    extractor and d."""
    out = []
    for setting, extractor, d_px in itertools.product(drift.SETTINGS, templates.EXTRACTORS,
                                                      drift.D_PX):
        curve_rows = drift.select_rows(side_rows, setting=setting.name, extractor=extractor,
                                       natural=False, d=d_px)
        out.append({"setting": setting.name, "extractor": extractor, "d": d_px,
                    "best_true_mean": _compute_mean([row["mt_obs"] for row in curve_rows]),
                    "best_wrong_mean": _compute_mean([row["mw_obs"] for row in curve_rows])})
    return out


def _compute_mean(values):
    values = [value for value in values if value is not None]
    return float(np.mean(values)) if values else None


# ------------------------------------------------------------ 1c
def compute_disk_minus_square(first_rows):
    """hit@1(S2) - hit@1(S1) of each extractor and d."""
    out = []
    for extractor, d_px in itertools.product(templates.EXTRACTORS, drift.D_PX):
        displaced_rows = drift.select_displaced_rows(first_rows, extractor, d_px)
        hit1 = {setting: drift.compute_hit1(drift.select_rows(displaced_rows, setting=setting))
                for setting in SQUARE_AND_DISK}
        out.append({"extractor": extractor, "d": d_px, "hit1_S1": hit1["S1"],
                    "hit1_S2": hit1["S2"], "S2_minus_S1": hit1["S2"] - hit1["S1"]})
    return out


def compute_direction_range(first_rows):
    """The range over the eight directions of the mean G / (true pairs of
    a's region), square and disk, at each extractor and d of RANGE_D_PX."""
    out = []
    for extractor, d_px, setting in itertools.product(templates.EXTRACTORS, RANGE_D_PX,
                                                      SQUARE_AND_DISK):
        setting_rows = [row for row in drift.select_rows(drift.select_displaced_rows(
            first_rows, extractor, d_px), setting=setting) if int(row["true_a"]) > 0]
        means = [_compute_mean_found_share([row for row in setting_rows
                                            if float(row["psi"]) == psi_deg])
                 for psi_deg in drift.PSI_DEG]
        out.append({"extractor": extractor, "d": d_px, "setting": setting,
                    "region": "square" if setting == "S1" else "disk",
                    "by_direction": dict(zip([str(psi_deg) for psi_deg in drift.PSI_DEG], means)),
                    "range": max(means) - min(means)})
    return out


def _compute_mean_found_share(rows):
    return float(np.mean([int(row["G"]) / int(row["true_a"]) for row in rows]))
