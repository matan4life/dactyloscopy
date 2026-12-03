"""Step 1 of E1 (Brief RECS-3): the perturbation levels, read from the
frozen E0 run of fvc2002/DB1_B, main set. It draws nothing and runs no
search.

- sigma_pos: the position sigma of the E0 measuring pass.
- sigma_dir: the direction sigma of each extractor, from the same pass.
- u: for each extractor, the median over the main-set pairs of the share of
  the zone minutiae of a with no true pair at tau = delta. The zone of one
  extractor is E0 [overlap] for that extractor only: the minutiae of a whose
  image under the ground-truth transform lies in the foreground of b.
- q50, q10: the median and the 10th percentile of the overlap share.
- rotations: the rotation of each ground-truth transform, in [-180, 180):
  the median and the 95th percentile of its absolute value, its maximum, and
  the list of (rotation, overlap share) of each pair for the joint condition.

Percentiles are those of numpy, linear. The templates must be those of the
E0 run: the code compares their digests with the E0 record.

The output goes to `derived/recs/e1-levels/<subset>/record.json`.
"""
import datetime
import json
import logging
import os
from typing import NamedTuple

import numpy as np

from implementation.common import corpus, rigid, runfiles
from implementation.extraction import extraction, templates

logger = logging.getLogger(__name__)

MODULE = "implementation/studies/e1/e1_levels.py"
SUBSETS = ("fvc2002/DB1_B",)
TAU_KEY = "delta"
RULES = {
    "sigma_pos_px": "result.measuring_pass.widths.position_sigma_px of the E0 record",
    "sigma_dir_deg": "result.measuring_pass.widths.direction.<extractor>.sigma_deg of the E0 "
                     "record",
    "u": "per extractor: the median over the main-set pairs of the share of the zone "
         "minutiae of a with no true pair at tau = delta; zone: the minutiae of a of "
         "that extractor whose image under the ground-truth transform lies in the "
         "foreground of b; a pair with an empty zone is left out and counted",
    "overlap_share": "the E0 overlap share of each main-set pair; q50 and q10 are its "
                     "50th and 10th percentiles",
    "rotation_abs_deg": "the rotation of each main-set ground-truth transform, wrapped "
                        "to [-180, 180); the median and the 95th percentile of its "
                        "absolute value, and the maximum",
    "percentiles": "numpy.percentile, linear interpolation",
}
MEDIAN_PERCENT = 50
OVERLAP_LOW_PERCENT = 10      # q10 of the overlap share
ROTATION_HIGH_PERCENT = 95    # p95 of the absolute rotation


class Sources(NamedTuple):
    """What step 1 reads, each part checked, and the reference to the E0 run."""
    subset_id: str
    resolved: dict
    verified: object
    inputs: dict
    e0_reference: dict


def run(repo_root, subset_id, derived_root):
    """Step 1 on `subset_id`: (outcome, output_dir, record)."""
    check_subset(subset_id)
    resolved, verified, expected = templates.resolve_and_verify(repo_root, subset_id)
    e0 = runfiles.read_ground_truth(derived_root, subset_id)
    directories, inputs = templates.load_checked_inputs(derived_root, subset_id, e0)
    images = templates.load_images(directories, sorted(expected))
    rows = build_pair_rows(images, e0, templates.list_genuine_pairs(resolved, expected))
    measured_levels = measure_levels(rows, e0["record"]["result"])
    logger.info("%s: %d main-set pairs", subset_id, len(rows))
    sources = Sources(subset_id, resolved, verified, inputs,
                      describe_e0_run(derived_root, subset_id, e0))
    record = build_record(repo_root, sources)
    record.update(rules=RULES, levels=measured_levels, pairs=rows)
    output_dir = runfiles.locate_output_dir(derived_root, "e1-levels", subset_id)
    return settle(output_dir, record), output_dir, record


def check_subset(subset_id):
    if subset_id not in SUBSETS:
        raise ValueError("%s: step 1 of E1 reads %s only (Brief RECS-3)"
                         % (subset_id, ", ".join(SUBSETS)))


def build_pair_rows(images, e0, pairs):
    """One row for each main-set pair. The E0 run gives `pairs.json` and
    `true_pairs.json`; `pairs` is the genuine index without the duplicates,
    in the order of E0."""
    records = e0["pairs"]
    if len(records) != len(pairs):
        raise ValueError("pairs.json has %d rows, the index %d pairs"
                         % (len(records), len(pairs)))
    rows = []
    for pair_index, (record, (name_a, name_b)) in enumerate(zip(records, pairs)):
        if (record["a"], record["b"]) != (name_a, name_b):
            raise ValueError("pairs.json row %d names %s and %s, the index %s and %s"
                             % (pair_index, record["a"], record["b"], name_a, name_b))
        if record.get("main_set"):
            rows.append(build_pair_row(images, record, e0["true_pairs"][str(pair_index)]))
    return rows


def build_pair_row(images, record, pair_true_pairs):
    """The rotation, the overlap share, and for each extractor the share of
    the zone without a true pair and the true pairs outside the zone."""
    name_a, name_b = record["a"], record["b"]
    transform = record["transform"]
    unmatched_shares, outside = {}, {}
    for extractor in templates.EXTRACTORS:
        is_inside = templates.is_in_foreground(images[name_b], rigid.apply_transform(
            transform, images[name_a][extractor]["all"].positions))
        zone = np.nonzero(is_inside)[0]
        matched = [i for i, _ in pair_true_pairs[extractor][TAU_KEY]]
        unmatched_shares[extractor] = compute_unmatched_share(zone, matched)
        outside[extractor] = len(set(int(i) for i in matched) - set(int(i) for i in zone))
    return {"a": name_a, "b": name_b, "provenance": record["provenance"],
            "rotation_deg": float(rigid.wrap_angle(transform[0])),
            "overlap_share": float(record["overlap_share"]),
            "unmatched_share": unmatched_shares, "true_pairs_outside_the_zone": outside}


def compute_unmatched_share(zone, matched):
    """The share of the indices in `zone` that are not in `matched`; None for
    an empty zone."""
    zone = {int(i) for i in zone}
    if not zone:
        return None
    return len(zone - {int(i) for i in matched}) / len(zone)


def measure_levels(rows, e0_result):
    """The levels of the main-set rows, with the widths of the E0 measuring
    pass; the rows must be the main set of the E0 record."""
    if len(rows) != e0_result["evaluation"]["main_set"]:
        raise ValueError("%d main-set rows, the E0 record says %d"
                         % (len(rows), e0_result["evaluation"]["main_set"]))
    widths = e0_result["measuring_pass"]["widths"]
    return compute_levels(rows, widths["position_sigma_px"],
                          {extractor: widths["direction"][extractor]["sigma_deg"]
                           for extractor in templates.EXTRACTORS})


def compute_levels(rows, sigma_pos_px, sigma_dir_deg):
    """The levels from the rows of `build_pair_rows`."""
    if not rows:
        raise ValueError("no main-set pair")
    rotation_abs_deg = np.abs([row["rotation_deg"] for row in rows])
    overlap_share = [row["overlap_share"] for row in rows]
    unpaired_shares = measure_unpaired_shares(rows)
    return {"sigma_pos_px": float(sigma_pos_px), "sigma_dir_deg": {extractor: float(
        sigma_dir_deg[extractor]) for extractor in templates.EXTRACTORS}, "u": unpaired_shares,
            "overlap_share": {"q50": float(np.percentile(overlap_share, MEDIAN_PERCENT)),
                              "q10": float(np.percentile(overlap_share, OVERLAP_LOW_PERCENT)),
                              "pairs": len(overlap_share)},
            "rotation_abs_deg": {"median": float(np.median(rotation_abs_deg)),
                                 "p95": float(np.percentile(rotation_abs_deg,
                                                            ROTATION_HIGH_PERCENT)),
                                 "max": float(rotation_abs_deg.max()), "pairs": len(rows)}}


def measure_unpaired_shares(rows):
    """u of each extractor: the median unmatched share over the pairs whose
    zone is not empty, with the counts of the pairs."""
    unpaired_shares = {}
    for extractor in templates.EXTRACTORS:
        unmatched_shares = [row["unmatched_share"][extractor] for row in rows
                            if row["unmatched_share"][extractor] is not None]
        if not unmatched_shares:
            raise ValueError("%s: every zone is empty" % extractor)
        unpaired_shares[extractor] = {
            "median": float(np.median(unmatched_shares)), "pairs": len(unmatched_shares),
            "pairs_with_an_empty_zone": len(rows) - len(unmatched_shares),
            "true_pairs_outside_the_zone": sum(row["true_pairs_outside_the_zone"][extractor]
                                               for row in rows)}
    return unpaired_shares


def describe_e0_run(derived_root, subset_id, e0):
    """The reference of the record to the E0 run and its files."""
    e0_output_dir = runfiles.locate_output_dir(derived_root, "gt", subset_id)
    return {
        "directory": os.path.relpath(e0_output_dir, derived_root).replace(os.sep, "/"),
        "record_sha256": e0["record_sha256"],
        "pairs_sha256": corpus.compute_sha256(os.path.join(e0_output_dir, "pairs.json")),
        "true_pairs_sha256": corpus.compute_sha256(os.path.join(e0_output_dir, "true_pairs.json")),
        "declaration": e0["record"]["declaration"], "revision": e0["record"]["code"]["revision"],
        "provisional": e0["record"]["record"]["provisional"]}


def build_record(repo_root, sources):
    """The record without the rules, the levels and the rows."""
    code, is_provisional = extraction.read_provenance()
    code["modules"] = runfiles.hash_modules(repo_root, (MODULE,))
    is_provisional = (is_provisional or sources.e0_reference["provisional"] or any(
        extractor_input["extraction_provisional"] for extractor_input in sources.inputs.values()))
    return {
        "record": {"kind": "E1 levels", "brief": "RECS-3, step 1",
                   "created": datetime.date.today().isoformat(), "provisional": is_provisional},
        "dataset": templates.describe_dataset(sources.subset_id, sources.resolved),
        "manifests_verified_before_run": sources.verified, "inputs": sources.inputs, "code": code,
        "e0": sources.e0_reference}


def settle(output_dir, record):
    """`published` when `output_dir` does not exist; `reproduced` when the kept
    levels and rows are the same; `differs` otherwise, and the new record
    goes to `<output_dir>.differs`."""
    path = os.path.join(output_dir, "record.json")
    if not os.path.exists(path):
        _write_record(output_dir, record)
        return "published"
    if is_same_as_kept(path, record):
        return "reproduced"
    _write_record(output_dir + ".differs", record)
    return "differs"


def is_same_as_kept(path, record):
    """Are the levels and the rows of `record` those of the record at `path`?"""
    with open(path, encoding="utf-8") as file:
        kept = json.load(file)
    new = json.loads(json.dumps(record))
    return all(kept.get(key) == new[key] for key in ("levels", "pairs"))


def _write_record(output_dir, record):
    os.makedirs(output_dir, exist_ok=True)
    runfiles.write_json(os.path.join(output_dir, "record.json"), record)
