"""The two mechanical checks of Brief RECS-7B before its declaration file,
on the recorded comparisons of Part 2 on fvc2002/DB1_B (d723cec). It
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
import datetime
import json
import math
import os
import time

import numpy as np

from implementation.common import corpus, matching
from implementation.extraction import extraction
from implementation.studies.cascade import cascade
from implementation.studies.development import diagnosis
from implementation.studies.drift import drift
from implementation.studies.e1 import e1
from implementation.studies.ground_truth import ground_truth as gt
from implementation.studies.e2e3 import tuned

MODULE = "implementation/studies/drift/drift_checks.py"
NO_DECLARATION = ("none: a check on recorded values before the declaration file; the "
                  "sources are read from the file in read_from")
SUBSET = "fvc2002/DB1_B"
SOURCE = ("runs/20261202-fvc2002_DB1_B-drift-controlled-ed36417/results.json",
          "drift-controlled", "comparisons.csv.gz")
SIDE = 160.0
P14_D = (60.0, 80.0)
P12_BINS = ((50.0, 70.0), (70.0, math.inf))


def kappa_square(d, psi_deg, side=SIDE):
    c, s = abs(math.cos(math.radians(psi_deg))), abs(math.sin(math.radians(psi_deg)))
    return max(0.0, 1.0 - d * c / side) * max(0.0, 1.0 - d * s / side)


def kappa_square_mean(d, side=SIDE):
    return float(np.mean([kappa_square(d, p, side) for p in drift.PSI]))


def kappa_disk(d, side=SIDE):
    r = side / math.sqrt(math.pi)
    x = d / (2.0 * r)
    if x >= 1.0:
        return 0.0
    return (2.0 / math.pi) * (math.acos(x) - x * math.sqrt(1.0 - x * x))


def formula(setting, d):
    return kappa_disk(d) if setting == "S2" else kappa_square_mean(d)


def p14(rows):
    out = []
    for e in gt.EXTRACTORS:
        for d in P14_D:
            h = {}
            for s in drift.SETTINGS:
                rs = [r for r in rows if r["setting"] == s[0] and r["extractor"] == e
                      and r["natural"] == "False" and float(r["d"]) == d]
                h[s[0]] = float(np.mean([r["rank"] == "1" for r in rs]))
            order = sorted(h, key=lambda k: (h[k], k))
            out.append({"extractor": e, "d": d, "hit1": h, "lowest_two": order[:2],
                        "highest": order[-1], "S5_highest": order[-1] == "S5",
                        "S1_S2_lowest": set(order[:2]) == {"S1", "S2"}})
    return out


def p12(rows):
    out = []
    for s in drift.SETTINGS:
        for e in gt.EXTRACTORS:
            nat = [r for r in rows if r["setting"] == s[0] and r["extractor"] == e
                   and r["natural"] == "True"]
            rho = diagnosis.spearman(np.array([float(r["drift_px"]) for r in nat]),
                                     np.array([float(r["true_a"]) for r in nat]))
            bins = []
            for lo, hi in P12_BINS:
                b = [r for r in nat if lo <= float(r["drift_px"]) < hi and int(r["true_a"]) > 0]
                mean_d = float(np.mean([float(r["drift_px"]) for r in b])) if b else None
                ratio = float(np.mean([int(r["G"]) / int(r["true_a"]) for r in b])) if b else None
                f = formula(s[0], mean_d) if b else None
                bins.append({"from_px": lo, "to_px": None if math.isinf(hi) else hi,
                             "pairs": len(b), "mean_drift_px": mean_d, "mean_ratio": ratio,
                             "formula": f, "ratio_at_least_formula":
                             None if not b else bool(ratio >= f)})
            out.append({"setting": s[0], "extractor": e, "pairs": len(nat),
                        "spearman_drift_m_a": rho, "bins": bins})
    return out


def run(repo_root, derived_root, log=print):
    started = time.time()
    decl, decl_ref = tuned.read_declaration(repo_root)
    res = matching.resolve(repo_root, SUBSET)
    log("verifying the manifests")
    verified = matching.verify_manifests_first(
        repo_root, os.path.dirname(os.path.dirname(res["subset_dir"])))
    record_path = os.path.join(repo_root, SOURCE[0])
    with open(record_path, encoding="utf-8") as fp:
        src = json.load(fp)
    if src["provisional"] or src["dirty"]:
        raise ValueError("%s is provisional or from a dirty tree" % SOURCE[0])
    sha = src["result"]["files_sha256"][SOURCE[2]]
    tag = SUBSET.replace("/", "_")
    rows = cascade.read_csv(os.path.join(derived_root, "recs", SOURCE[1], tag, SOURCE[2]), sha)
    log("%d comparisons" % len(rows))
    result = {"label": "the mechanical checks of Brief RECS-7B on fvc2002/DB1_B",
              "p14": p14(rows), "p12": p12(rows),
              "formula": {"square_side_px": SIDE,
                          "square": "the mean of kappa over the eight directions of the grid",
                          "disk": "radius = side / sqrt(pi)"}}
    code, provisional = extraction.provenance()
    code["modules"] = {MODULE: corpus.sha256_of(os.path.join(repo_root, MODULE))}
    sources = {"record": SOURCE[0], "record_sha256": corpus.sha256_of(record_path),
               "file": SOURCE[2], "content_sha256": sha}
    out = os.path.join(derived_root, "recs", "drift-checks", tag)
    partial = out + ".partial"
    os.makedirs(partial, exist_ok=True)
    record = {"record": {"kind": "drift checks", "created": datetime.date.today().isoformat(),
                         "provisional": bool(provisional)},
              "declaration": None, "declaration_note": NO_DECLARATION, "read_from": decl_ref,
              "brief": "RECS-7B", "code": code, "sources": sources,
              "manifests_verified_before_run": verified, "result": result,
              "wall_seconds": time.time() - started}
    gt._dump(os.path.join(partial, "record.json"), record)
    outcome = e1.settle(out, partial)
    rid = "%s-%s-drift-checks-%s" % (datetime.date.today().strftime("%Y%m%d"), tag,
                                     code["revision"][:7])
    d = os.path.join(repo_root, "runs", rid)
    path = os.path.join(d, "results.json")
    tracked = {"run_id": rid, "dataset_id": SUBSET, "set": src["set"],
               "protocol_id": "Brief RECS-7B: the checks before the declaration",
               "declaration": None, "declaration_note": NO_DECLARATION, "read_from": decl_ref,
               "metric_id": None, "statistics": "means and Spearman; not a registered metric",
               "code_revision": code["revision"], "dirty": code["dirty"],
               "provisional": bool(provisional), "seed": None,
               "n_genuine": src["n_genuine"], "n_impostor": 0, "tools": src["tools"],
               "manifests_verified_before_run": verified, "sources": sources,
               "result": result, "wall_seconds": record["wall_seconds"]}
    if os.path.exists(path):
        path += " (kept; not replaced)"
    else:
        os.makedirs(d, exist_ok=True)
        gt._dump(path, tracked)
    log("%s: %s" % (outcome, out))
    return outcome, out, record, path
