"""Two extracts of Brief RECS-7 from the recorded runs on fvc2002/DB1_B. It
reads the per-comparison and per-pair files of those runs, checks their
sha256 against the run records, and computes no descriptor and no drift.

1. S1, the controlled displacement: G / (true pairs of a's region) for the
   directions along the axes (0, 90, 180, 270 deg) and along the diagonals
   (45, 135, 225, 315 deg), at each d of D, both extractors. Per pair the
   mean over the four directions of a group, then the mean over the pairs
   with the cluster interval by finger.
2. S1, the natural drift: in the bins of `drift.BINS_PX`, the number of pairs,
   the mean E0 overlap share (from the drift terms), the mean number of true
   pairs of a's region and of G, and hit@1 and hit@20.

Outputs: `derived/recs/drift-extracts/fvc2002_DB1_B/record.json` and
`runs/<date>-fvc2002_DB1_B-drift-extracts-<rev7>/results.json`.
"""
import itertools
import logging
import math
import time

import numpy as np

from implementation.common import declarations, runfiles
from implementation.extraction import templates
from implementation.studies.drift import drift

logger = logging.getLogger(__name__)

MODULE = "implementation/studies/drift/drift_extracts.py"
SUBSET = "fvc2002/DB1_B"
# the name and the recording of each source
SOURCES = (("controlled", drift.FIRST_RECORDING),
           ("terms", drift.Recording(
               "runs/20261202-fvc2002_DB1_B-drift-terms-44b32d4/results.json", SUBSET,
               "drift-terms", "terms.csv.gz")))
SETTING = "S1"
D_PX = (20.0, 40.0, 60.0, 80.0)
GROUPS = (("axes", (0.0, 90.0, 180.0, 270.0)), ("diagonals", (45.0, 135.0, 225.0, 315.0)),
          ("all eight", tuple(drift.PSI_DEG)))
RUN = drift.AfterResultRun(
    module=MODULE, kind="drift-extracts", subset_id=SUBSET, record_kind="drift extracts",
    brief="RECS-7", protocol_id="Brief RECS-7: extracts from recorded runs",
    statistics="means with cluster intervals by finger; not a registered metric")


def run(repo_root, derived_root):
    """The two extracts from the first recording of Part 2 and the terms."""
    started = time.time()
    declaration, declaration_file = declarations.read(repo_root, drift.TUNED_DECLARATION)
    verified = drift.verify_manifests(repo_root, SUBSET)
    rows, digests, records = read_sources(repo_root, derived_root)
    comparisons, terms = rows["controlled"], rows["terms"]
    bootstrap = drift.draw_bootstrap(declaration["statistics"], comparisons)
    logger.info("%d comparisons and %d terms rows read", len(comparisons), len(terms))
    result = {"label": "two extracts from the recorded runs of Brief RECS-7; no new computation "
                       "of the descriptor or the drift",
              "setting": SETTING, "by_direction": extract_by_direction(comparisons, bootstrap),
              "natural_bins": extract_natural_bins(comparisons, terms)}
    inputs = drift.RecordedInputs(declaration_file, verified, records["controlled"], digests,
                                  declaration["statistics"]["seed"])
    output = runfiles.open_output(derived_root, RUN.kind, RUN.subset_id)
    return drift.publish_after_result(
        repo_root, drift.AfterResultReport(RUN, inputs, output, result, started))


def read_sources(repo_root, derived_root):
    """{name: rows}, {name: {record, file} digests} and {name: run record}."""
    rows, digests, records = {}, {}, {}
    for name, recording in SOURCES:
        rows[name], records[name], digests[name] = drift.read_recording(
            repo_root, derived_root, recording)
    return rows, digests, records


def extract_by_direction(rows, bootstrap):
    """G / (true pairs of a's region) of S1 for each extractor, d and group
    of directions: per pair the mean over the directions, then the mean over
    the pairs with its cluster interval by finger."""
    out = []
    for extractor, d_px in itertools.product(templates.EXTRACTORS, D_PX):
        displaced_rows = drift.select_rows(drift.select_displaced_rows(rows, extractor, d_px),
                                           setting=SETTING)
        out.extend(dict(_extract_group(displaced_rows, group, bootstrap), extractor=extractor,
                        d=d_px) for group in GROUPS)
    return out


def _extract_group(displaced_rows, group, bootstrap):
    name, group_psi_deg = group
    group_rows = [row for row in displaced_rows
                  if float(row["psi"]) in group_psi_deg and int(row["true_a"]) > 0]
    pair_means = _average_found_share_per_pair(group_rows)
    return {"directions": name, "psi_deg": list(group_psi_deg), "pairs": len(pair_means),
            "comparisons": len(group_rows), "G_over_true_a": bootstrap.compute_row_interval(
                pair_means, drift.read_pair_value)}


def _average_found_share_per_pair(group_rows):
    """[{pair, finger, v}]: the mean G / (true pairs of a's region) of each
    pair."""
    per_pair = {}
    for row in group_rows:
        per_pair.setdefault(int(row["pair"]), (row["finger"], []))[1].append(
            int(row["G"]) / int(row["true_a"]))
    return [{"pair": pair_index, "finger": finger, "v": float(np.mean(values))}
            for pair_index, (finger, values) in sorted(per_pair.items())]


def extract_natural_bins(rows, terms):
    """The natural drift of S1 in the bins of `drift.BINS_PX`, per extractor."""
    overlap_shares = {(int(term["pair"]), term["extractor"]):
                      drift.parse_number(term["overlap_share"]) for term in terms}
    out = []
    for extractor in templates.EXTRACTORS:
        natural_rows = drift.select_rows(rows, setting=SETTING, natural="True",
                                         extractor=extractor)
        bins = [_extract_natural_bin(natural_rows, bin_px, overlap_shares)
                for bin_px in zip(drift.BINS_PX[:-1], drift.BINS_PX[1:])]
        out.append({"extractor": extractor, "pairs": len(natural_rows), "bins": bins})
    return out


def _extract_natural_bin(natural_rows, bin_px, overlap_shares):
    lower_px, upper_px = bin_px
    bin_rows = [row for row in natural_rows if lower_px <= float(row["drift_px"]) < upper_px]
    cell = {"drift_from_px": lower_px, "drift_to_px": None if math.isinf(upper_px) else upper_px,
            "pairs": len(bin_rows), "overlap_share_mean": None, "true_a_mean": None,
            "G_mean": None, "hit@1": None, "hit@20": None}
    if bin_rows:
        cell.update(_measure_natural_bin(bin_rows, overlap_shares))
    return cell


def _measure_natural_bin(bin_rows, overlap_shares):
    ranks = [None if row["rank"] == "" else int(row["rank"]) for row in bin_rows]
    cell = {"overlap_share_mean": float(
        np.mean([overlap_shares[(int(row["pair"]), row["extractor"])] for row in bin_rows])),
            "true_a_mean": float(np.mean([int(row["true_a"]) for row in bin_rows])),
            "G_mean": float(np.mean([int(row["G"]) for row in bin_rows]))}
    for rank_cutoff in drift.RANK_CUTOFFS:
        cell["hit@%d" % rank_cutoff] = float(
            np.mean([rank is not None and rank <= rank_cutoff for rank in ranks]))
    return cell
