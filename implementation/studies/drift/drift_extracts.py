"""Two extracts of Brief RECS-7 from the recorded runs on fvc2002/DB1_B. It
reads the per-comparison and per-pair files of those runs, checks their
sha256 against the run records, and computes no descriptor and no drift.

1. S1, the controlled displacement: G / (true pairs of a's region) for the
   directions along the axes (0, 90, 180, 270 deg) and along the diagonals
   (45, 135, 225, 315 deg), at each d of D, both extractors. Per pair the
   mean over the four directions of a group, then the mean over the pairs
   with the cluster interval by finger.
2. S1, the natural drift: in the bins of `drift.BINS`, the number of pairs,
   the mean E0 overlap share (from the drift terms), the mean number of true
   pairs of a's region and of G, and hit@1 and hit@20.

Outputs: `derived/recs/drift-extracts/fvc2002_DB1_B/record.json` and
`runs/<date>-fvc2002_DB1_B-drift-extracts-<rev7>/results.json`.
"""
import datetime
import math
import os
import time

import numpy as np

from implementation.common import corpus, matching, runfiles
from implementation.extraction import extraction
from implementation.studies.drift import drift
from implementation.studies.e1 import e1
from implementation.common import e2e3_stats as st
from implementation.studies.ground_truth import ground_truth as gt
from implementation.studies.e2e3 import tuned

MODULE = "implementation/studies/drift/drift_extracts.py"
NO_DECLARATION = ("none: a measurement after the result; the sources, the seed and the "
                  "tolerances are read from the file in read_from")
SUBSET = "fvc2002/DB1_B"
# name, the run record, the directory under derived/recs, the file
SOURCES = (("controlled", "runs/20261202-fvc2002_DB1_B-drift-controlled-ed36417/results.json",
            "drift-controlled", "comparisons.csv.gz"),
           ("terms", "runs/20261202-fvc2002_DB1_B-drift-terms-6165592/results.json",
            "drift-terms", "terms.csv.gz"))
SETTING = "S1"
D = (20.0, 40.0, 60.0, 80.0)
GROUPS = (("axes", (0.0, 90.0, 180.0, 270.0)), ("diagonals", (45.0, 135.0, 225.0, 315.0)),
          ("all eight", tuple(drift.PSI)))


def _num(v):
    return None if v == "" else float(v)


def read_sources(repo_root, derived_root):
    """{name: rows} and {name: {record, file}} digests."""
    import json
    tag = SUBSET.replace("/", "_")
    rows, digests, records = {}, {}, {}
    for name, record, kind, fname in SOURCES:
        path = os.path.join(repo_root, record)
        with open(path, encoding="utf-8") as fp:
            rec = json.load(fp)
        if rec["provisional"] or rec["dirty"]:
            raise ValueError("%s is provisional or from a dirty tree" % record)
        sha = rec["result"]["files_sha256"][fname]
        rows[name] = runfiles.read_csv_gz(os.path.join(derived_root, "recs", kind, tag, fname),
                                          sha)
        digests[name] = {"record": record, "record_sha256": corpus.sha256_of(path),
                         "file": fname, "content_sha256": sha}
        records[name] = rec
    return rows, digests, records


def by_direction(rows, fingers, idx):
    out = []
    for e in gt.EXTRACTORS:
        for d in D:
            for group, psis in GROUPS:
                rs = [r for r in rows if r["setting"] == SETTING and r["natural"] == "False"
                      and r["extractor"] == e and float(r["d"]) == d
                      and float(r["psi"]) in psis and int(r["true_a"]) > 0]
                per = {}
                for r in rs:
                    per.setdefault(int(r["pair"]), (r["finger"], []))[1].append(
                        int(r["G"]) / int(r["true_a"]))
                pp = [{"pair": p, "finger": f, "v": float(np.mean(v))}
                      for p, (f, v) in sorted(per.items())]
                v = np.array([x["v"] for x in pp])
                cell = st.interval(float(v.mean()), st.boot_mean(v, st.fid(pp, fingers),
                                                                 len(fingers), idx))
                out.append({"extractor": e, "d": d, "directions": group,
                            "psi_deg": list(psis), "pairs": len(pp), "comparisons": len(rs),
                            "G_over_true_a": cell})
    return out


def natural_bins(rows, terms):
    share = {}
    for t in terms:
        share[(int(t["pair"]), t["extractor"])] = _num(t["overlap_share"])
    out = []
    for e in gt.EXTRACTORS:
        nat = [r for r in rows if r["setting"] == SETTING and r["natural"] == "True"
               and r["extractor"] == e]
        bins = []
        for lo, hi in zip(drift.BINS[:-1], drift.BINS[1:]):
            b = [r for r in nat if lo <= float(r["drift_px"]) < hi]
            s = [share[(int(r["pair"]), e)] for r in b]
            rank = [None if r["rank"] == "" else int(r["rank"]) for r in b]
            bins.append({
                "drift_from_px": lo, "drift_to_px": None if math.isinf(hi) else hi,
                "pairs": len(b),
                "overlap_share_mean": float(np.mean(s)) if b else None,
                "true_a_mean": float(np.mean([int(r["true_a"]) for r in b])) if b else None,
                "G_mean": float(np.mean([int(r["G"]) for r in b])) if b else None,
                "hit@1": float(np.mean([x is not None and x <= 1 for x in rank])) if b else None,
                "hit@20": float(np.mean([x is not None and x <= 20 for x in rank])) if b
                else None})
        out.append({"extractor": e, "pairs": len(nat), "bins": bins})
    return out


def run(repo_root, derived_root, log=print):
    started = time.time()
    decl, decl_ref = tuned.read_declaration(repo_root)
    stat = decl["statistics"]
    res = matching.resolve(repo_root, SUBSET)
    log("verifying the manifests")
    verified = matching.verify_manifests_first(
        repo_root, os.path.dirname(os.path.dirname(res["subset_dir"])))
    rows, digests, records = read_sources(repo_root, derived_root)
    comps, terms = rows["controlled"], rows["terms"]
    fingers = sorted({r["finger"] for r in comps}, key=int)
    idx = e1.draws(stat["seed"], stat["streams"]["bootstrap"], fingers)
    log("%d comparisons and %d terms rows read" % (len(comps), len(terms)))
    result = {"label": "two extracts from the recorded runs of Brief RECS-7; no new computation "
                       "of the descriptor or the drift",
              "setting": SETTING, "by_direction": by_direction(comps, fingers, idx),
              "natural_bins": natural_bins(comps, terms)}
    code, provisional = extraction.provenance()
    code["modules"] = {MODULE: corpus.sha256_of(os.path.join(repo_root, MODULE))}
    src = records["controlled"]
    tag = SUBSET.replace("/", "_")
    out = os.path.join(derived_root, "recs", "drift-extracts", tag)
    partial = out + ".partial"
    os.makedirs(partial, exist_ok=True)
    record = {"record": {"kind": "drift extracts", "created": datetime.date.today().isoformat(),
                         "provisional": bool(provisional)},
              "declaration": None, "declaration_note": NO_DECLARATION, "read_from": decl_ref,
              "brief": "RECS-7", "code": code, "sources": digests,
              "manifests_verified_before_run": verified,
              "result": result, "wall_seconds": time.time() - started}
    runfiles.write_json(os.path.join(partial, "record.json"), record)
    outcome = runfiles.settle(out, partial)
    rid = "%s-%s-drift-extracts-%s" % (datetime.date.today().strftime("%Y%m%d"), tag,
                                       code["revision"][:7])
    d = os.path.join(repo_root, "runs", rid)
    path = os.path.join(d, "results.json")
    tracked = {"run_id": rid, "dataset_id": SUBSET, "set": src["set"],
               "protocol_id": "Brief RECS-7: extracts from recorded runs",
               "declaration": None, "declaration_note": NO_DECLARATION, "read_from": decl_ref,
               "metric_id": None,
               "statistics": "means with cluster intervals by finger; not a registered metric",
               "code_revision": code["revision"], "dirty": code["dirty"],
               "provisional": bool(provisional), "seed": stat["seed"],
               "n_genuine": src["n_genuine"], "n_impostor": 0, "tools": src["tools"],
               "manifests_verified_before_run": verified,
               "sources": digests, "result": result, "wall_seconds": record["wall_seconds"]}
    if os.path.exists(path):
        path += " (kept; not replaced)"
    else:
        os.makedirs(d, exist_ok=True)
        runfiles.write_json(path, tracked)
    log("%s: %s" % (outcome, out))
    return outcome, out, record, path
