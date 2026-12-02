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
import datetime
import json
import math
import os
import time
from statistics import NormalDist

import numpy as np

from implementation.common import corpus, matching
from implementation.extraction import extraction
from implementation.studies.cascade import cascade
from implementation.studies.drift import drift
from implementation.studies.e1 import e1
from implementation.studies.ground_truth import ground_truth as gt
from implementation.studies.e2e3 import tuned

MODULE = "implementation/studies/drift/drift_collapse.py"
NO_DECLARATION = ("none: a measurement after the result; the sources, the seed and the "
                  "tolerances are read from the file in read_from")
SUBSET = "fvc2002/DB1_B"
SOURCE = ("runs/20261202-fvc2002_DB1_B-drift-controlled-ed36417/results.json",
          "drift-controlled", "comparisons.csv.gz")
THEORY = "RECS-CENTROID-DRIFT-THEORY-2026-12-02 (chat assistant), section 3"
M_EDGES = (-math.inf, 0.0) + tuple(0.5 * k for k in range(1, 21)) + (12.0, 15.0, math.inf)
MZ_EDGES = (-math.inf,) + tuple(-4.0 + 0.5 * k for k in range(0, 29)) + (math.inf,)
MIN_BIN = 30          # comparisons; convention
FIELDS = ("pair", "finger", "extractor", "setting", "natural", "d", "psi", "n_a", "n_b", "G",
          "p_true", "lambda", "q", "M", "z_N", "M_minus_z", "hit1")


def z_of(N):
    return None if N < 2 else NormalDist().inv_cdf(1.0 - 1.0 / N)


def margin(G, n, p_true, lam):
    """(q, M) of one comparison; M is None when G = 0."""
    q = 1.0 - math.exp(-lam) if lam is not None else None
    if G == 0:
        return q, None
    if G == 1:
        return q, 0.0
    if q is None or p_true is None or n < 2:
        return q, None
    num = (G - 1) * (p_true - q)
    den = math.sqrt((n - 1) * q * (1.0 - q))
    if den == 0.0:
        return q, (math.inf if num > 0 else (0.0 if num == 0 else -math.inf))
    return q, num / den


def rows_of(comparisons):
    out = []
    for r in comparisons:
        G, n_a, n_b = int(r["G"]), int(r["n_a"]), int(r["n_b"])
        tot = int(r["ptrue_total"])
        p_true = int(r["ptrue_inside"]) / tot if tot else None
        lam = None if r["prand_mean"] == "" else float(r["prand_mean"])
        q, M = margin(G, n_a, p_true, lam)
        z = z_of(n_a * n_b)
        out.append({"pair": int(r["pair"]), "finger": r["finger"], "extractor": r["extractor"],
                    "setting": r["setting"], "natural": r["natural"] == "True",
                    "d": None if r["d"] == "" else float(r["d"]),
                    "psi": None if r["psi"] == "" else float(r["psi"]),
                    "n_a": n_a, "n_b": n_b, "G": G, "p_true": p_true, "lambda": lam, "q": q,
                    "M": M, "z_N": z,
                    "M_minus_z": None if M is None or z is None else M - z,
                    "hit1": r["rank"] == "1"})
    return out


def _centre(lo, hi):
    return None if math.isinf(lo) or math.isinf(hi) else (lo + hi) / 2.0


def binned(rows, key, edges):
    out = []
    v = [(r[key], r["hit1"]) for r in rows if r[key] is not None]
    for lo, hi in zip(edges[:-1], edges[1:]):
        b = [h for x, h in v if lo <= x < hi or (math.isinf(hi) and x == hi)]
        out.append({"from": None if math.isinf(lo) else lo, "to": None if math.isinf(hi) else hi,
                    "centre": _centre(lo, hi), "comparisons": len(b),
                    "hit1": float(np.mean(b)) if b else None})
    return out


def half_point(bins):
    """The value where hit@1 first reaches 0.5, scanning the bins upwards,
    by linear interpolation between the centres of the bins around it; only
    bins with a centre and at least MIN_BIN comparisons."""
    pts = [(b["centre"], b["hit1"]) for b in bins
           if b["centre"] is not None and b["comparisons"] >= MIN_BIN]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if y0 < 0.5 <= y1:
            return x0 + (0.5 - y0) * (x1 - x0) / (y1 - y0)
    return None


def curves(rows):
    groups = []
    for s in drift.SETTINGS:
        for natural in (False, True):
            for e in gt.EXTRACTORS:
                groups.append(({"setting": s[0], "natural": natural, "extractor": e},
                               [r for r in rows if r["setting"] == s[0]
                                and r["natural"] == natural and r["extractor"] == e]))
    groups.append(({"setting": "all", "natural": "both", "extractor": "both"}, rows))
    out = []
    for head, rs in groups:
        cell = dict(head, comparisons=len(rs), G0=sum(r["G"] == 0 for r in rs),
                    hit1=float(np.mean([r["hit1"] for r in rs])) if rs else None)
        for key, edges in (("M", M_EDGES), ("M_minus_z", MZ_EDGES)):
            b = binned(rs, key, edges)
            cell["by_" + key] = b
            cell["half_" + key] = half_point(b)
        out.append(cell)
    return out


def spread(cells, key):
    """For each bin, max - min of hit@1 over the curves of one setting,
    natural or not, and extractor, that have MIN_BIN comparisons in it."""
    parts = [c for c in cells if c["setting"] != "all"]
    out = []
    for q, b in enumerate(parts[0]["by_" + key]):
        ys = [c["by_" + key][q]["hit1"] for c in parts
              if c["by_" + key][q]["comparisons"] >= MIN_BIN]
        out.append({"from": b["from"], "to": b["to"], "curves": len(ys),
                    "spread": (max(ys) - min(ys)) if len(ys) >= 2 else None,
                    "min": min(ys) if ys else None, "max": max(ys) if ys else None})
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
    comps = cascade.read_csv(os.path.join(derived_root, "recs", SOURCE[1], tag, SOURCE[2]), sha)
    rows = rows_of(comps)
    log("%d comparisons" % len(rows))
    cells = curves(rows)
    result = {"label": "the collapse check of link 3, after the result, on fvc2002/DB1_B; "
                       "nothing fitted",
              "theory": THEORY, "min_bin": MIN_BIN,
              "m_edges": [None if math.isinf(x) else x for x in M_EDGES],
              "m_minus_z_edges": [None if math.isinf(x) else x for x in MZ_EDGES],
              "curves": cells, "spread_M": spread(cells, "M"),
              "spread_M_minus_z": spread(cells, "M_minus_z"),
              "counts": {"comparisons": len(rows), "G0": sum(r["G"] == 0 for r in rows),
                         "M_infinite": sum(r["M"] is not None and math.isinf(r["M"])
                                           for r in rows)}}
    code, provisional = extraction.provenance()
    code["modules"] = {MODULE: corpus.sha256_of(os.path.join(repo_root, MODULE))}
    out = os.path.join(derived_root, "recs", "drift-collapse", tag)
    partial = out + ".partial"
    os.makedirs(partial, exist_ok=True)
    result["files_sha256"] = {"collapse.csv.gz": e1._csv_gz(os.path.join(partial,
                                                                         "collapse.csv.gz"),
                                                            FIELDS, rows)}
    sources = {"record": SOURCE[0], "record_sha256": corpus.sha256_of(record_path),
               "file": SOURCE[2], "content_sha256": sha}
    record = {"record": {"kind": "drift collapse check",
                         "created": datetime.date.today().isoformat(),
                         "provisional": bool(provisional)},
              "declaration": None, "declaration_note": NO_DECLARATION, "read_from": decl_ref,
              "brief": "RECS-7", "code": code, "sources": sources,
              "manifests_verified_before_run": verified, "result": result,
              "wall_seconds": time.time() - started}
    gt._dump(os.path.join(partial, "record.json"), record)
    outcome = e1.settle(out, partial)
    rid = "%s-%s-drift-collapse-%s" % (datetime.date.today().strftime("%Y%m%d"), tag,
                                       code["revision"][:7])
    d = os.path.join(repo_root, "runs", rid)
    path = os.path.join(d, "results.json")
    tracked = {"run_id": rid, "dataset_id": SUBSET, "set": src["set"],
               "protocol_id": "Brief RECS-7: the collapse check of link 3, after the result",
               "declaration": None, "declaration_note": NO_DECLARATION, "read_from": decl_ref,
               "metric_id": None,
               "statistics": "hit@1 in bins; not a registered metric",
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
