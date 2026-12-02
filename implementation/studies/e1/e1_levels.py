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
import os

import numpy as np

from implementation.common import corpus, matching, rigid, runfiles
from implementation.extraction import extraction, templates
from implementation.studies.ground_truth import ground_truth as gt

MODULE = "implementation/studies/e1/e1_levels.py"
SUBSETS = ("fvc2002/DB1_B",)
TAU_KEY = "delta"
RULES = {
    "sigma_pos_px": "result.measuring_pass.widths.position_sigma_px of the E0 record",
    "sigma_dir_deg": "result.measuring_pass.widths.direction.<extractor>.sigma_deg of the E0 record",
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


def output_dir(derived_root, subset_id):
    return os.path.join(derived_root, "recs", "e1-levels", subset_id.replace("/", "_"))


def unmatched_share(zone, matched):
    """The share of the indices in `zone` that are not in `matched`; None for
    an empty zone."""
    zone = {int(i) for i in zone}
    if not zone:
        return None
    return len(zone - {int(i) for i in matched}) / len(zone)


def pair_rows(images, records, lists, pairs):
    """One row for each main-set pair. `records` and `lists` are the E0
    `pairs.json` and `true_pairs.json`; `pairs` is the genuine index without
    the duplicates, in the order of E0."""
    if len(records) != len(pairs):
        raise ValueError("pairs.json has %d rows, the index %d pairs"
                         % (len(records), len(pairs)))
    rows = []
    for k, (rec, (a, b)) in enumerate(zip(records, pairs)):
        if (rec["a"], rec["b"]) != (a, b):
            raise ValueError("pairs.json row %d names %s and %s, the index %s and %s"
                             % (k, rec["a"], rec["b"], a, b))
        if not rec.get("main_set"):
            continue
        T = rec["transform"]
        share, outside = {}, {}
        for e in templates.EXTRACTORS:
            inside = templates.in_foreground(images[b], rigid.apply(T, images[a][e]["all"].p))
            zone = np.nonzero(inside)[0]
            matched = [i for i, _ in lists[str(k)][e][TAU_KEY]]
            share[e] = unmatched_share(zone, matched)
            outside[e] = len(set(int(i) for i in matched) - set(int(i) for i in zone))
        rows.append({"a": a, "b": b, "provenance": rec["provenance"],
                     "rotation_deg": float(rigid.wrap(T[0])),
                     "overlap_share": float(rec["overlap_share"]),
                     "unmatched_share": share,
                     "true_pairs_outside_the_zone": outside})
    return rows


def levels(rows, sigma_pos, sigma_dir):
    """The levels from the rows of `pair_rows`."""
    if not rows:
        raise ValueError("no main-set pair")
    rot = np.abs([r["rotation_deg"] for r in rows])
    share = [r["overlap_share"] for r in rows]
    u = {}
    for e in templates.EXTRACTORS:
        v = [r["unmatched_share"][e] for r in rows if r["unmatched_share"][e] is not None]
        if not v:
            raise ValueError("%s: every zone is empty" % e)
        u[e] = {"median": float(np.median(v)), "pairs": len(v),
                "pairs_with_an_empty_zone": len(rows) - len(v),
                "true_pairs_outside_the_zone": sum(r["true_pairs_outside_the_zone"][e]
                                                   for r in rows)}
    return {"sigma_pos_px": float(sigma_pos),
            "sigma_dir_deg": {e: float(sigma_dir[e]) for e in templates.EXTRACTORS},
            "u": u,
            "overlap_share": {"q50": float(np.percentile(share, 50)),
                              "q10": float(np.percentile(share, 10)),
                              "pairs": len(share)},
            "rotation_abs_deg": {"median": float(np.median(rot)),
                                 "p95": float(np.percentile(rot, 95)),
                                 "max": float(rot.max()), "pairs": len(rows)}}


def settle(out, record):
    """`published` when `out` does not exist; `reproduced` when the kept
    levels and rows are the same; `differs` otherwise, and the new record
    goes to `<out>.differs`."""
    path = os.path.join(out, "record.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fp:
            kept = json.load(fp)
        new = json.loads(json.dumps(record))
        if all(kept.get(k) == new[k] for k in ("levels", "pairs")):
            return "reproduced"
        out = out + ".differs"
        outcome = "differs"
    else:
        outcome = "published"
    os.makedirs(out, exist_ok=True)
    runfiles.write_json(os.path.join(out, "record.json"), record)
    return outcome


def run(repo_root, subset_id, derived_root, log=print):
    if subset_id not in SUBSETS:
        raise ValueError("%s: step 1 of E1 reads %s only (Brief RECS-3)"
                         % (subset_id, ", ".join(SUBSETS)))
    res = matching.resolve(repo_root, subset_id)
    log("verifying the manifests")
    verified = matching.verify_manifests_first(
        repo_root, os.path.dirname(os.path.dirname(res["subset_dir"])))
    expected = res["checksum_list"].pop("expected")
    e0 = gt.read_published(derived_root, subset_id)
    loaded = {e: templates.load_input(derived_root, subset_id, e)
              for e in templates.EXTRACTORS}
    inputs = {e: loaded[e][2] for e in templates.EXTRACTORS}
    for e in templates.EXTRACTORS:
        if inputs[e]["templates_sha256"] != e0["record"]["inputs"][e]["templates_sha256"]:
            raise ValueError("%s: the templates differ from those of the E0 run" % e)
    names = sorted(expected)
    images = templates.load_images({e: loaded[e][0] for e in templates.EXTRACTORS}, names)
    genuine = matching.read_index(res["index"]["MFR"]["path"])
    pairs = [tuple(p) for p in genuine if expected[p[0]] != expected[p[1]]]
    rows = pair_rows(images, e0["pairs"], e0["true_pairs"], pairs)
    result = e0["record"]["result"]
    if len(rows) != result["evaluation"]["main_set"]:
        raise ValueError("%d main-set rows, the E0 record says %d"
                         % (len(rows), result["evaluation"]["main_set"]))
    w = result["measuring_pass"]["widths"]
    lev = levels(rows, w["position_sigma_px"],
                 {e: w["direction"][e]["sigma_deg"] for e in templates.EXTRACTORS})
    log("%s: %d main-set pairs" % (subset_id, len(rows)))

    code, provisional = extraction.provenance()
    code["modules"] = {m: corpus.sha256_of(os.path.join(repo_root, m)) for m in (MODULE,)}
    gt_dir = gt.output_dir(derived_root, subset_id)
    e0_ref = {"directory": os.path.relpath(gt_dir, derived_root).replace(os.sep, "/"),
              "record_sha256": e0["record_sha256"],
              "pairs_sha256": corpus.sha256_of(os.path.join(gt_dir, "pairs.json")),
              "true_pairs_sha256": corpus.sha256_of(os.path.join(gt_dir, "true_pairs.json")),
              "declaration": e0["record"]["declaration"],
              "revision": e0["record"]["code"]["revision"],
              "provisional": e0["record"]["record"]["provisional"]}
    provisional = (provisional or e0_ref["provisional"]
                   or any(i["extraction_provisional"] for i in inputs.values()))
    record = {"record": {"kind": "E1 levels", "brief": "RECS-3, step 1",
                         "created": datetime.date.today().isoformat(),
                         "provisional": provisional},
              "dataset": {"id": subset_id, "manifest": res["corpus_manifest"],
                          "set": res["checksum_list"],
                          "index": {k: {"name": v["name"], "sha256": v["sha256"]}
                                    for k, v in res["index"].items()}},
              "manifests_verified_before_run": verified,
              "inputs": inputs, "code": code, "e0": e0_ref, "rules": RULES,
              "levels": lev, "pairs": rows}
    out = output_dir(derived_root, subset_id)
    outcome = settle(out, record)
    return outcome, out, record
