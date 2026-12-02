"""Step 6 of E1 (`experiments/E1-known-transforms.toml`, [real_pairs]): the
six variants on the genuine pairs of fvc2002/DB1_B with a ground truth, at
the published parameters, and P7.

- A true anchor pair is an E0 true pair at tau with both minutiae in their
  regions. tau is delta; 5 and 12 px are a sensitivity.
- The gate on from_minutia_direction comes first: over the main set, the
  median turned difference of its angle between the true anchor pairs and
  their true neighbours must be below the E0 direction tolerance.
- The main set and the other pairs are reported apart.
- P7 compares hit@20 of the main set with that of the joint condition of the
  E1 trials, by a cluster bootstrap over the fingers of both.

Outputs: `derived/recs/e1-real/<subset>/` and
`runs/<date>-<subset>-E1-real-<rev7>/results.json`.
"""
import csv
import datetime
import gzip
import json
import math
import os
import time

import numpy as np

from implementation.common import corpus, declarations, matching, pool, rigid, runfiles, stats
from implementation.descriptor import descriptor
from implementation.extraction import extraction, templates
from implementation.studies.e1 import e1
from implementation.studies.ground_truth import ground_truth as gt

MODULE = "implementation/studies/e1/e1_real.py"
MODULES = ("implementation/descriptor/descriptor.py", "implementation/studies/e1/e1.py", MODULE)
SUBSETS = ("fvc2002/DB1_B",)
SERIAL_VAR = "E1_REAL_SERIAL"
TAUS = ("delta", "5", "12")
ROW_FIELDS = ("a", "b", "finger", "extractor", "region", "angle", "tau", "main_set",
              "provenance", "tercile", "disputed", "n_a", "n_b", "G", "rank")
_JOB = {}


def disputed_pairs(diagnose):
    """The main-set pairs whose alignment the image test disputed: the rows of
    versus_attempt_3 in the main set whose `near` is neither the image's
    choice nor both."""
    return sorted((r["a"], r["b"]) for r in diagnose["versus_attempt_3"]["rows"]
                  if r["main_set"] and r["near"] not in ("the image's choice", "both"))


def true_anchors(pairs, region_a, region_b):
    ra, rb = set(int(i) for i in region_a), set(int(j) for j in region_b)
    return [(int(i), int(j)) for i, j in pairs if int(i) in ra and int(j) in rb]


def rank_of(out, true):
    t = set(true)
    for q, (i, j) in enumerate(zip(out["anchor_a"], out["anchor_b"])):
        if (int(i), int(j)) in t:
            return q + 1
    return None


def a3_differences(da, db, true):
    """The turned differences, in degrees, of the from_minutia_direction
    angle between each true anchor pair and each of its true neighbours."""
    pa = {int(i): q for q, i in enumerate(da["region_minutiae"])}
    pb = {int(j): q for q, j in enumerate(db["region_minutiae"])}
    out = []
    for i, j in true:
        for k, l in true:
            if k == i:
                continue
            x, y = da["angles"][pa[i], pa[k]], db["angles"][pb[j], pb[l]]
            if math.isnan(x) or math.isnan(y):
                continue
            d = abs(x - y)
            out.append(math.degrees(min(d, 2.0 * math.pi - d)))
    return out


def _task(k):
    """Every variant and tau of one pair and both extractors."""
    rec = _JOB["records"][k]
    a, b = rec["a"], rec["b"]
    prm, variants = _JOB["params"], _JOB["variants"]
    side, tol_d, tol_a = prm
    rows, a3, drift = [], {}, {}
    for e in templates.EXTRACTORS:
        A, B = _JOB["images"][a][e]["all"], _JOB["images"][b][e]["all"]
        lists = _JOB["lists"][str(k)][e]
        for region, angle in variants:
            out = descriptor.compare(A, B, region, angle, side, tol_d, tol_a)
            da = descriptor.describe(A, region, angle, side)
            db = descriptor.describe(B, region, angle, side)
            for tau in TAUS:
                true = (true_anchors(lists[tau], da["region_minutiae"], db["region_minutiae"])
                        if out["anchor_pairs_defined"] else [])
                rows.append({"a": a, "b": b, "finger": corpus.finger_of(a), "extractor": e,
                             "region": region, "angle": angle, "tau": tau,
                             "main_set": bool(rec.get("main_set")),
                             "provenance": rec["provenance"], "tercile": rec.get("tercile"),
                             "disputed": (a, b) in _JOB["disputed"],
                             "n_a": len(da["region_minutiae"]),
                             "n_b": len(db["region_minutiae"]), "G": len(true),
                             "rank": rank_of(out, true)})
                if tau == "delta" and angle == "from_minutia_direction":
                    a3[(e, region)] = a3_differences(da, db, true)
            if (region, angle) == variants[0]:
                ca = rigid.apply(rec["transform"], da["centre"][None])[0]
                drift[e] = float(np.hypot(*(ca - db["centre"])))
    return rows, a3, drift


def hit_table(rows, fingers, idx, Ks):
    if not rows:
        return {"pairs": 0}
    fid = {f: q for q, f in enumerate(fingers)}
    f = [fid[r["finger"]] for r in rows]
    cell = {"pairs": len(rows), "share_G0": float(np.mean([r["G"] == 0 for r in rows])),
            "hit": {}, "chance": {}}
    for K in Ks:
        h = stats.hits(rows, K)
        cell["hit"][str(K)] = stats.mean_interval(h, f, len(fingers), idx)
        cell["chance"][str(K)] = float(stats.chances(rows, K).mean())
    return cell


def p7(rows, joint, fingers, idx):
    """hit@20 of the real main-set pairs minus that of the joint condition,
    with one bootstrap draw of the fingers for both."""
    fid = {f: q for q, f in enumerate(fingers)}
    n = len(fingers)

    def per_finger(rs):
        h = stats.hits(rs, 20)
        f = np.array([fid[r["finger"]] for r in rs], int)
        return (np.bincount(f, weights=h, minlength=n),
                np.bincount(f, minlength=n).astype(float), float(h.mean()))
    s1, n1, m1 = per_finger(rows)
    s2, n2, m2 = per_finger(joint)
    boot = (s1[idx].sum(1) / np.maximum(n1[idx].sum(1), 1)
            - s2[idx].sum(1) / np.maximum(n2[idx].sum(1), 1))
    lo, hi = float(np.percentile(boot, 2.5)), float(np.percentile(boot, 97.5))
    return {"real_hit20": m1, "joint_hit20": m2, "difference": m1 - m2, "lo": lo, "hi": hi,
            "holds": lo <= 0.0}


def read_trials(path):
    with gzip.open(path, "rt", encoding="utf-8", newline="") as fp:
        rows = list(csv.DictReader(fp))
    for r in rows:
        r["rank"] = int(r["rank"]) if r["rank"] else None
        for k in ("n_a", "n_b", "G"):
            r[k] = int(r[k])
        r["oracle"] = r["oracle"] == "True"
    return rows


def run(repo_root, subset_id, derived_root, log=print):
    if subset_id not in SUBSETS:
        raise ValueError("%s: E1 runs on %s only (Brief RECS-3)" % (subset_id, ", ".join(SUBSETS)))
    started = time.time()
    decl, decl_ref = declarations.read(repo_root, e1.DECLARATION)
    res = matching.resolve(repo_root, subset_id)
    log("verifying the manifests")
    verified = matching.verify_manifests_first(
        repo_root, os.path.dirname(os.path.dirname(res["subset_dir"])))
    expected = res["checksum_list"].pop("expected")
    e0 = gt.read_published(derived_root, subset_id)
    if e0["record_sha256"] != decl["levels"]["e0_record_sha256"]:
        raise ValueError("the E0 record is not the one the declaration names")
    e1_dir = os.path.join(derived_root, "recs", "e1", subset_id.replace("/", "_"))
    with open(os.path.join(e1_dir, "record.json"), encoding="utf-8") as fp:
        e1_rec = json.load(fp)
    if e1_rec["declaration"]["sha256"] != decl_ref["sha256"]:
        raise ValueError("the E1 trials were run under another declaration")
    if e1_rec["result"]["stops"]:
        raise ValueError("the E1 trials stopped: %s" % e1_rec["result"]["stops"])
    loaded = {e: templates.load_input(derived_root, subset_id, e) for e in templates.EXTRACTORS}
    inputs = {e: loaded[e][2] for e in templates.EXTRACTORS}
    for e in templates.EXTRACTORS:
        if inputs[e]["templates_sha256"] != e0["record"]["inputs"][e]["templates_sha256"]:
            raise ValueError("%s: the templates differ from those of the E0 run" % e)
    names = sorted(expected)
    images = templates.load_images({e: loaded[e][0] for e in templates.EXTRACTORS}, names)
    genuine = matching.read_index(res["index"]["MFR"]["path"])
    pairs = [tuple(p) for p in genuine if expected[p[0]] != expected[p[1]]]
    for k, (rec, p) in enumerate(zip(e0["pairs"], pairs)):
        if (rec["a"], rec["b"]) != p:
            raise ValueError("pairs.json row %d is not the pair of the index" % k)
    diag_path = os.path.join(derived_root, "recs", "diagnose", subset_id.replace("/", "_"),
                             "diagnose.json")
    with open(diag_path, encoding="utf-8") as fp:
        disputed = disputed_pairs(json.load(fp))
    with_b = {"110_6.tif": sum("110_6.tif" in p for p in disputed),
              "103_6.tif": sum("103_6.tif" in p for p in disputed)}
    if len(disputed) != 7 or with_b != {"110_6.tif": 5, "103_6.tif": 2}:
        raise ValueError("the disputed pairs are not those of the declaration: %s" % disputed)

    prm = e1.params(decl)
    variants = [tuple(v) for v in decl["scope"]["variants"]]
    ks = [k for k, rec in enumerate(e0["pairs"]) if rec["provenance"]]
    _JOB.clear()
    _JOB.update(records=e0["pairs"], lists=e0["true_pairs"], images=images, params=prm,
                variants=variants, disputed=set(disputed))
    rows, a3, drift = [], {}, []
    try:
        for k, (r, d3, dr) in zip(ks, pool.run(ks, _task, SERIAL_VAR)):
            rows.extend(r)
            for key, v in d3.items():
                if e0["pairs"][k].get("main_set"):
                    a3.setdefault(key, []).extend(v)
            drift.append({"a": e0["pairs"][k]["a"], "b": e0["pairs"][k]["b"],
                          "main_set": bool(e0["pairs"][k].get("main_set")), **dr})
    finally:
        _JOB.clear()
    log("%d pairs with a ground truth, %d rows" % (len(ks), len(rows)))

    stops = []
    tol = e0["record"]["result"]["tolerance"]
    gate = {}
    for (e, region), v in sorted(a3.items()):
        med = float(np.median(v)) if v else None
        gate["%s, %s" % (e, region)] = {"median_deg": med, "pairs": len(v),
                                        "tolerance_deg": tol[e]["direction_deg"],
                                        "holds": med is not None and med < tol[e]["direction_deg"]}
    gate_ok = all(g["holds"] for g in gate.values())
    if not gate_ok:
        stops.append("the from_minutia_direction gate fails")

    fingers = sorted({corpus.finger_of(n) for n in names}, key=int)
    idx = stats.draws(decl["random"]["seed"], decl["random"]["streams"]["bootstrap"], fingers)
    Ks = [int(k) for k in decl["record"]["K"]]
    trials = read_trials(os.path.join(e1_dir, "trials.csv.gz"))
    tables, p7_out = [], []
    for region, angle in variants:
        for e in templates.EXTRACTORS:
            sel = [r for r in rows if r["region"] == region and r["angle"] == angle
                   and r["extractor"] == e]
            main = [r for r in sel if r["main_set"]]
            md = [r for r in main if r["tau"] == "delta"]
            cell = {"region": region, "angle": angle, "extractor": e,
                    "main_set": hit_table(md, fingers, idx, Ks),
                    "by_tercile": {str(t): hit_table([r for r in md if r["tercile"] == t],
                                                     fingers, idx, Ks) for t in (1, 2, 3)},
                    "direct": hit_table([r for r in md if r["provenance"] == "direct"],
                                        fingers, idx, Ks),
                    "without_disputed": hit_table([r for r in md if not r["disputed"]],
                                                  fingers, idx, [20]),
                    "tau": {t: hit_table([r for r in main if r["tau"] == t], fingers, idx, Ks)
                            for t in TAUS[1:]},
                    "outside_main_set": hit_table(
                        [r for r in sel if not r["main_set"] and r["tau"] == "delta"],
                        fingers, idx, Ks)}
            tables.append(cell)
            joint = [r for r in trials if r["condition"] == "joint" and not r["oracle"]
                     and r["region"] == region and r["angle"] == angle and r["extractor"] == e]
            p7_out.append(dict(p7(md, joint, fingers, idx), region=region, angle=angle,
                               extractor=e))
    drift_summary = {e: stats.summary([d[e] for d in drift if d["main_set"]])
                     for e in templates.EXTRACTORS}

    code, provisional = extraction.provenance()
    code["modules"] = {m: corpus.sha256_of(os.path.join(repo_root, m)) for m in MODULES}
    code["descriptor_kernel"] = descriptor.info()
    code["serial_var"] = SERIAL_VAR
    provisional = (provisional or e1_rec["record"]["provisional"]
                   or e0["record"]["record"]["provisional"]
                   or any(i["extraction_provisional"] for i in inputs.values()))
    out = os.path.join(derived_root, "recs", "e1-real", subset_id.replace("/", "_"))
    partial = out + ".partial"
    os.makedirs(partial, exist_ok=True)
    rows_sha = runfiles.write_csv_gz(os.path.join(partial, "rows.csv.gz"), ROW_FIELDS, rows)
    result = {"pairs_with_a_ground_truth": len(ks),
              "main_set": sum(1 for k in ks if e0["pairs"][k].get("main_set")),
              "rows_csv_sha256": rows_sha, "a3_gate": gate, "stops": stops,
              "disputed_by_the_image_test": [list(p) for p in disputed],
              "tables": tables,
              "P7": {"cells": p7_out, "holds": all(c["holds"] for c in p7_out)},
              "centroid_drift_px": {"main_set": drift_summary, "pairs": drift}}
    record = {"record": {"kind": "E1 real pairs", "created": datetime.date.today().isoformat(),
                         "provisional": provisional},
              "declaration": decl_ref,
              "dataset": {"id": subset_id, "manifest": res["corpus_manifest"],
                          "set": res["checksum_list"],
                          "index": {k: {"name": v["name"], "sha256": v["sha256"]}
                                    for k, v in res["index"].items()}},
              "manifests_verified_before_run": verified, "inputs": inputs, "code": code,
              "e0": {"record_sha256": e0["record_sha256"]},
              "e1_trials": {"record_sha256": corpus.sha256_of(os.path.join(e1_dir, "record.json"))},
              "diagnose": {"sha256": corpus.sha256_of(diag_path)},
              "seed": decl["random"]["seed"], "parameters": dict(decl["descriptor"]),
              "result": result, "wall_seconds": time.time() - started}
    runfiles.write_json(os.path.join(partial, "record.json"), record)
    outcome = runfiles.settle(out, partial)
    tracked = write_tracked(repo_root, subset_id, record, decl_ref)
    log("%s: %s" % (outcome, out))
    return outcome, out, record, tracked


def write_tracked(repo_root, subset_id, record, decl_ref):
    code = record["code"]
    rid = "%s-%s-E1-real-%s" % (datetime.date.today().strftime("%Y%m%d"),
                                subset_id.replace("/", "_"), code["revision"][:7])
    d = os.path.join(repo_root, "runs", rid)
    path = os.path.join(d, "results.json")
    res = record["result"]
    tracked = {"run_id": rid, "dataset_id": subset_id, "set": record["dataset"]["set"],
               "protocol_id": "E1-known-transforms v1, step 6", "declaration": decl_ref,
               "metric_id": None,
               "statistics": "hit@K and chance as [record] of the declaration defines them; "
                             "not a registered metric",
               "code_revision": code["revision"], "dirty": code["dirty"],
               "provisional": record["record"]["provisional"], "seed": record["seed"],
               "n_genuine": res["main_set"], "n_impostor": 0,
               "tools": record["inputs"], "descriptor_kernel": code["descriptor_kernel"],
               "manifests_verified_before_run": record["manifests_verified_before_run"],
               "e0": record["e0"], "e1_trials": record["e1_trials"],
               "diagnose": record["diagnose"], "parameters": record["parameters"],
               "a3_gate": res["a3_gate"], "stops": res["stops"],
               "disputed_by_the_image_test": res["disputed_by_the_image_test"],
               "tables": res["tables"], "P7": res["P7"],
               "centroid_drift_px": res["centroid_drift_px"]["main_set"],
               "wall_seconds": record["wall_seconds"]}
    if os.path.exists(path):
        return path + " (kept; not replaced)"
    os.makedirs(d, exist_ok=True)
    runfiles.write_json(path, tracked)
    return path
