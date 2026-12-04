"""The two mechanical checks of Brief RECS-7B before its declaration file,
on the recorded comparisons of Part 2 on fvc2002/DB1_B (f05d4ff). It
computes no descriptor, fits nothing, and has no declaration.

- P14: at d = 60 and 80, the controlled hit@1, mean over the comparisons of
  the eight directions, per setting and extractor; is S5 the highest, and
  are S1 and S2 the two lowest?
- P12: on the natural drift, per setting and extractor, Spearman(drift, m_a)
  with m_a the true pairs of a's region; and in the drift bins 50-70 px and
  >= 70 px, the mean ratio G / m_a (m_a > 0) against the formula at the
  bin's mean drift: kappa of the disk for S2, and for the square the mean of
  kappa over the eight directions of the grid.

Outputs: `derived/recs/drift-checks/fvc2002_DB1_B/record.json` and
`runs/<date>-fvc2002_DB1_B-drift-checks-<rev7>/results.json`.
"""
import itertools
import logging
import math
import time

import numpy as np

from implementation.common import runfiles, stats
from implementation.extraction import templates
from implementation.studies.drift import drift

logger = logging.getLogger(__name__)

MODULE = "implementation/studies/drift/drift_checks.py"
NO_DECLARATION = ("none: a check on recorded values before the declaration file; the "
                  "sources are read from the file in read_from")
SUBSET = "fvc2002/DB1_B"
SQUARE_SIDE_PX = 160.0
P14_D_PX = (60.0, 80.0)
P12_BINS_PX = ((50.0, 70.0), (70.0, math.inf))
RUN = drift.AfterResultRun(
    module=MODULE, kind="drift-checks", subset_id=SUBSET, record_kind="drift checks",
    brief="RECS-7B", protocol_id="Brief RECS-7B: the checks before the declaration",
    statistics="means and Spearman; not a registered metric", declaration_note=NO_DECLARATION)


def run(repo_root, derived_root):
    """P14 and P12 on the first recording of Part 2."""
    started = time.time()
    inputs, rows = drift.read_first_recording(repo_root, derived_root)
    logger.info("%d comparisons", len(rows))
    result = {"label": "the mechanical checks of Brief RECS-7B on fvc2002/DB1_B",
              "p14": compute_p14(rows), "p12": compute_p12(rows),
              "formula": {"square_side_px": SQUARE_SIDE_PX,
                          "square": "the mean of kappa over the eight directions of the grid",
                          "disk": "radius = side / sqrt(pi)"}}
    output = runfiles.open_output(derived_root, RUN.kind, RUN.subset_id)
    return drift.publish_after_result(
        repo_root, drift.AfterResultReport(RUN, inputs, output, result, started))


def compute_p14(rows):
    """For each extractor and d of P14: the controlled hit@1 of each setting,
    and whether S5 is the highest and S1 and S2 are the two lowest."""
    return [_compute_p14_cell(rows, extractor, d_px)
            for extractor, d_px in itertools.product(templates.EXTRACTORS, P14_D_PX)]


def _compute_p14_cell(rows, extractor, d_px):
    displaced_rows = drift.select_displaced_rows(rows, extractor, d_px)
    hit1 = {setting.name: drift.compute_hit1(
        drift.select_rows(displaced_rows, setting=setting.name)) for setting in drift.SETTINGS}
    ordered = sorted(hit1, key=lambda setting_name: (hit1[setting_name], setting_name))
    return {"extractor": extractor, "d": d_px, "hit1": hit1, "lowest_two": ordered[:2],
            "highest": ordered[-1], "S5_highest": ordered[-1] == "S5",
            "S1_S2_lowest": set(ordered[:2]) == {"S1", "S2"}}


def compute_p12(rows):
    """For each setting and extractor of the natural drift: Spearman(drift,
    m_a), and in the bins of P12 the mean G / m_a against the formula."""
    return [_compute_p12_cell(rows, setting.name, extractor)
            for setting, extractor in itertools.product(drift.SETTINGS, templates.EXTRACTORS)]


def _compute_p12_cell(rows, setting_name, extractor):
    natural_rows = drift.select_rows(rows, setting=setting_name, extractor=extractor,
                                     natural="True")
    spearman = stats.compute_spearman(
        np.array([float(row["drift_px"]) for row in natural_rows]),
        np.array([float(row["true_a"]) for row in natural_rows]))
    return {"setting": setting_name, "extractor": extractor, "pairs": len(natural_rows),
            "spearman_drift_m_a": spearman,
            "bins": [_compute_p12_bin(natural_rows, setting_name, bin_px)
                     for bin_px in P12_BINS_PX]}


def _compute_p12_bin(natural_rows, setting_name, bin_px):
    lower_px, upper_px = bin_px
    bin_rows = [row for row in natural_rows
                if lower_px <= float(row["drift_px"]) < upper_px and int(row["true_a"]) > 0]
    cell = {"from_px": lower_px, "to_px": None if math.isinf(upper_px) else upper_px,
            "pairs": len(bin_rows), "mean_drift_px": None, "mean_ratio": None, "formula": None,
            "ratio_at_least_formula": None}
    if not bin_rows:
        return cell
    mean_drift_px = float(np.mean([float(row["drift_px"]) for row in bin_rows]))
    ratio = float(np.mean([int(row["G"]) / int(row["true_a"]) for row in bin_rows]))
    kappa_at_mean_drift = compute_kappa(setting_name, mean_drift_px)
    cell.update(mean_drift_px=mean_drift_px, mean_ratio=ratio, formula=kappa_at_mean_drift,
                ratio_at_least_formula=bool(ratio >= kappa_at_mean_drift))
    return cell


def compute_kappa(setting, d_px):
    return compute_kappa_disk(d_px) if setting == "S2" else compute_kappa_square_mean(d_px)


def compute_kappa_square_mean(d_px, square_side_px=SQUARE_SIDE_PX):
    return float(np.mean(
        [compute_kappa_square(d_px, psi_deg, square_side_px) for psi_deg in drift.PSI_DEG]))


def compute_kappa_square(d_px, psi_deg, square_side_px=SQUARE_SIDE_PX):
    absolute_cosine, absolute_sine = (abs(math.cos(math.radians(psi_deg))),
                                      abs(math.sin(math.radians(psi_deg))))
    return (max(0.0, 1.0 - d_px * absolute_cosine / square_side_px)
            * max(0.0, 1.0 - d_px * absolute_sine / square_side_px))


def compute_kappa_disk(d_px, square_side_px=SQUARE_SIDE_PX):
    radius_px = square_side_px / math.sqrt(math.pi)
    relative_distance = d_px / (2.0 * radius_px)
    if relative_distance >= 1.0:
        return 0.0
    return (2.0 / math.pi) * (math.acos(relative_distance) - relative_distance
                              * math.sqrt(1.0 - relative_distance * relative_distance))
