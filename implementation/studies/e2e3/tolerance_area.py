"""The tolerance area: an analysis after the result, on fvc2002/DB1_B only.

The question: does the hit@20 of the descriptor follow the product of the
two windows, sigma1 x sigma2, more than each window on its own?

1. The grids already computed on DB1_B: Part A A4 (b8cec14), step 0 of
   experiments/E2E3-DB1A.toml (1b78ad1) and step 0 of
   experiments/E2E3-DB1A-tuned.toml (ab6438f). Each grid file must digest to
   the sha256 that its committed run record names. For each grid, angle
   (from_x_axis, from_minutia_direction) and side (160, all): for each
   sigma2, the sigma1 with the best hit@20 (mean of the two extractors; a
   tie takes the smaller sigma1) and the product; and every cell, the curve.
   The plateau is the set of cells whose hit@20 is at least that of the best
   minus the standard deviation of the bootstrap means of the best, as in
   Part A A4.
2. Random candidates: for each anchor pair (i, j) and each neighbour k of
   i, the number of neighbours l of j inside both windows, the
   compatibility of step 5 of docs/descriptor.md. The mean over k, then
   over the wrong and over the true anchor pairs of each comparison, then
   over the comparisons. At the windows of the earlier draft (9 px, 48 deg)
   and at the windows that step 0 of the tuned run chose, for both angles
   and both sides.

Nothing is tuned here. Nothing reads fvc2002/DB1_A.

Outputs: `derived/recs/tolerance-area/<subset>/` and
`runs/<date>-<subset>-tolerance-area-<rev7>/results.json`.
"""
import csv
import datetime
import gzip
import hashlib
import json
import math
import os
import time

import numpy as np

from implementation.common import corpus, declarations, pool, runfiles
from implementation.descriptor import descriptor
from implementation.extraction import extraction
from implementation.studies.e1 import e1, e1_real
from implementation.studies.e2e3 import e2e3
from implementation.common import e2e3_stats as st
from implementation.studies.ground_truth import ground_truth as gt
from implementation.studies.e2e3 import tuned

MODULE = "implementation/studies/e2e3/tolerance_area.py"
SUBSET = "fvc2002/DB1_B"
SERIAL_VAR = "TOLERANCE_AREA_SERIAL"
GRIDS = (("part_a", "runs/20261201-fvc2002_DB1_B-development-b8cec14/results.json",
          "derived/recs/development/fvc2002_DB1_B/grid.csv.gz"),
         ("first_step0", "runs/20261202-fvc2002_DB1_B-tuning-1b78ad1/results.json",
          "derived/recs/tuning/fvc2002_DB1_B/grid.csv.gz"),
         ("tuned_step0", "runs/20261202-fvc2002_DB1_B-tuned-ab6438f/results.json",
          "derived/recs/tuned/fvc2002_DB1_B/grid.csv.gz"))
ANGLES = ("from_x_axis", "from_minutia_direction")
SIDES = (160.0, "all")
DRAFT_WINDOWS = (9.0, 48.0)      # the earlier draft; see docs/descriptor.md, Parameters
CURVE_FIELDS = ("grid", "angle", "side_px", "sigma1_px", "sigma2_deg", "product",
                "hit20_mindtct", "hit20_iso_extract", "hit20_mean", "on_plateau")
_JOB = {}


# ------------------------------------------------------------ 1. the grids
def read_grid(repo_root, derived_root, record, path):
    """The rows of a grid file, after its digest is checked against the
    committed run record."""
    with open(os.path.join(repo_root, record), encoding="utf-8") as fp:
        want = json.load(fp)["result"]["files_sha256"]["grid.csv.gz"]
    with gzip.open(declarations.source_path(repo_root, derived_root, path), "rb") as fp:
        data = fp.read()
    got = hashlib.sha256(data).hexdigest()
    if got != want:
        raise ValueError("%s digests to %s, %s says %s" % (path, got, record, want))
    rows = list(csv.DictReader(data.decode("utf-8").splitlines()))
    for r in rows:
        r.setdefault("method", "square, from_x_axis")
        r["rank"] = int(r["rank"]) if r["rank"] else None
    return rows, got


def side_of(v):
    return "all" if v == "all" else float(v)


def cells(rows, angle, side, fingers, idx):
    """hit@20 of each (sigma1, sigma2) of one angle and side, with the
    bootstrap standard deviation of the mean of the two extractors."""
    method = "square, %s" % angle
    by = {}
    for r in rows:
        if r["method"] == method and side_of(r["side_px"]) == side:
            by.setdefault((float(r["sigma1_px"]), float(r["sigma2_deg"])), []).append(r)
    out = []
    for (s1, s2), rs in sorted(by.items()):
        parts = [sorted([r for r in rs if r["extractor"] == e], key=lambda r: int(r["pair"]))
                 for e in gt.EXTRACTORS]
        if [r["pair"] for r in parts[0]] != [r["pair"] for r in parts[1]]:
            raise ValueError("the extractors do not cover the same pairs")
        h = np.mean([e1.hits(p, 20) for p in parts], axis=0)
        boot = st.boot_mean(h, st.fid(parts[0], fingers), len(fingers), idx)
        out.append({"sigma1_px": s1, "sigma2_deg": s2, "product": s1 * s2,
                    "hit20": {e: float(e1.hits(p, 20).mean()) for e, p in zip(gt.EXTRACTORS,
                                                                            parts)},
                    "hit20_mean": float(h.mean()), "se": float(np.std(boot, ddof=1)),
                    "pairs": len(parts[0])})
    return out


def table(cs):
    """For each sigma2: the sigma1 with the best hit@20 and the product; the
    best cell; the plateau."""
    if not cs:
        return None
    rows = []
    for s2 in sorted({c["sigma2_deg"] for c in cs}):
        sel = [c for c in cs if c["sigma2_deg"] == s2]
        top = max(c["hit20_mean"] for c in sel)
        best = min((c for c in sel if c["hit20_mean"] == top), key=lambda c: c["sigma1_px"])
        rows.append({"sigma2_deg": s2, "best_sigma1_px": best["sigma1_px"],
                     "product": best["product"], "hit20_mean": best["hit20_mean"],
                     "sigma1_values": len(sel),
                     "best_on_edge_of_sigma1": best["sigma1_px"] in (
                         min(c["sigma1_px"] for c in sel), max(c["sigma1_px"] for c in sel))})
    top = max(c["hit20_mean"] for c in cs)
    best = min((c for c in cs if c["hit20_mean"] == top),
               key=lambda c: (c["sigma1_px"], c["sigma2_deg"]))
    plateau = [c for c in cs if c["hit20_mean"] >= best["hit20_mean"] - best["se"]]
    for c in cs:
        c["on_plateau"] = c in plateau
    finite = [r["product"] for r in rows if r["sigma2_deg"] < 180.0]
    return {"by_sigma2": rows, "best": {k: best[k] for k in ("sigma1_px", "sigma2_deg",
                                                            "product", "hit20_mean", "se")},
            "plateau": [[c["sigma1_px"], c["sigma2_deg"], c["product"], c["hit20_mean"]]
                        for c in plateau],
            "best_products_below_180": {"min": min(finite) if finite else None,
                                        "max": max(finite) if finite else None,
                                        "ratio": (max(finite) / min(finite)) if finite else None}}


# ------------------------------------------------------------ 2. candidates
def candidate_counts(da, db, s1, s2_deg):
    """C[i, j]: for anchor pair (i, j), the mean over the neighbours k of i
    of the number of neighbours l of j inside both windows; positions in
    the regions. A neighbour pair whose angle does not exist is outside."""
    Da, Db = da["distances"], db["distances"]
    Aa, Ab = da["angles"], db["angles"]
    na, nb = len(Da), len(Db)
    rad = s2_deg * (math.pi / 180.0)
    C = np.zeros((na, nb))
    if na < 2 or nb < 2:
        return C
    offb = ~np.eye(nb, dtype=bool)
    for i in range(na):
        ks = np.array([k for k in range(na) if k != i])
        dD = np.abs(Da[i, ks][:, None, None] - Db[None, :, :])
        d = np.abs(Aa[i, ks][:, None, None] - Ab[None, :, :])
        dA = np.minimum(d, 2.0 * math.pi - d)
        ok = (dD <= s1) & (dA <= rad) & offb[None, :, :]
        C[i] = ok.sum(axis=2).mean(axis=0)
    return C


def _task(k):
    rec = _JOB["records"][k]
    a, b = rec["a"], rec["b"]
    out = []
    for e in gt.EXTRACTORS:
        A, B = _JOB["images"][a][e]["all"], _JOB["images"][b][e]["all"]
        lst = _JOB["lists"][str(k)][e]["delta"]
        for angle in ANGLES:
            for side in SIDES:
                da = descriptor.describe(A, "square", angle, e2e3.side_value(side))
                db = descriptor.describe(B, "square", angle, e2e3.side_value(side))
                if len(da["region_minutiae"]) < 2 or len(db["region_minutiae"]) < 2:
                    continue
                pa = {int(i): q for q, i in enumerate(da["region_minutiae"])}
                pb = {int(j): q for q, j in enumerate(db["region_minutiae"])}
                true = e1_real.true_anchors(lst, da["region_minutiae"], db["region_minutiae"])
                is_true = np.zeros((len(pa), len(pb)), bool)
                for i, j in true:
                    is_true[pa[i], pb[j]] = True
                for name, (s1, s2) in _JOB["windows"][angle].items():
                    C = candidate_counts(da, db, s1, s2)
                    out.append({"pair": k, "finger": gt.finger_of(a), "extractor": e,
                                "angle": angle, "side_px": side, "windows": name,
                                "sigma1_px": s1, "sigma2_deg": s2,
                                "neighbours_a": len(pa) - 1, "neighbours_b": len(pb) - 1,
                                "wrong": float(C[~is_true].mean()) if (~is_true).any() else None,
                                "true": float(C[is_true].mean()) if is_true.any() else None})
    return out


def candidate_table(rows, fingers, idx):
    out = []
    keys = sorted({(r["angle"], str(r["side_px"]), r["windows"], r["extractor"]) for r in rows})
    for angle, side, name, e in keys:
        rs = [r for r in rows if (r["angle"], str(r["side_px"]), r["windows"], r["extractor"])
              == (angle, side, name, e)]
        cell = {"angle": angle, "side_px": rs[0]["side_px"], "windows": name, "extractor": e,
                "sigma1_px": rs[0]["sigma1_px"], "sigma2_deg": rs[0]["sigma2_deg"],
                "product": rs[0]["sigma1_px"] * rs[0]["sigma2_deg"], "comparisons": len(rs),
                "neighbours_b_median": float(np.median([r["neighbours_b"] for r in rs]))}
        for kind in ("wrong", "true"):
            v = [r for r in rs if r[kind] is not None]
            x = np.array([r[kind] for r in v])
            cell["%s_candidates_per_neighbour" % kind] = st.interval(
                float(x.mean()), st.boot_mean(x, st.fid(v, fingers), len(fingers), idx))
        out.append(cell)
    return out


# ------------------------------------------------------------ the run
def run(repo_root, derived_root, log=print):
    started = time.time()
    decl, decl_ref = declarations.read(repo_root, tuned.DECLARATION)
    sources = declarations.check_sources(decl, repo_root, derived_root, ("levels_record",
                                                                  "e0_record_DB1_B"))
    data = e2e3.load_subset(repo_root, derived_root, SUBSET, decl, log)
    fingers = data["fingers"]
    stat = decl["statistics"]
    idx = e1.draws(stat["seed"], stat["streams"]["bootstrap"], fingers)

    log("1. the grids")
    grids, digests, curve = {}, {}, []
    for name, record, path in GRIDS:
        rows, digests[name] = read_grid(repo_root, derived_root, record, path)
        grids[name] = {}
        for angle in ANGLES:
            for side in SIDES:
                cs = cells(rows, angle, side, fingers, idx)
                t = table(cs)
                if t is None:
                    continue
                grids[name]["%s, side %s" % (angle, side)] = t
                for c in cs:
                    curve.append({"grid": name, "angle": angle, "side_px": side,
                                  "sigma1_px": c["sigma1_px"], "sigma2_deg": c["sigma2_deg"],
                                  "product": c["product"],
                                  "hit20_mindtct": c["hit20"]["mindtct"],
                                  "hit20_iso_extract": c["hit20"]["iso-extract"],
                                  "hit20_mean": c["hit20_mean"], "on_plateau": c["on_plateau"]})

    log("2. random candidates")
    with open(os.path.join(repo_root, GRIDS[2][1]), encoding="utf-8") as fp:
        step0 = json.load(fp)["result"]
    sd = step0["s_d_px"]
    windows = {}
    for angle in ANGLES:
        _, f, s2 = step0["chosen"]["square, %s" % angle]["setting"]
        windows[angle] = {"earlier draft": DRAFT_WINDOWS, "tuned": (float(f) * sd, float(s2))}
    _JOB.clear()
    _JOB.update(records=data["e0"]["pairs"], lists=data["e0"]["true_pairs"],
                images=data["images"], windows=windows)
    cand = []
    try:
        for out in pool.run(data["main"], _task, SERIAL_VAR):
            cand.extend(out)
    finally:
        _JOB.clear()
    result = {"label": "an analysis after the result, on fvc2002/DB1_B only; report only",
              "grids_sha256": digests, "grids": grids,
              "windows": {a: {n: list(w) for n, w in v.items()} for a, v in windows.items()},
              "candidates": candidate_table(cand, fingers, idx)}

    code, provisional = extraction.provenance()
    code["modules"] = {m: corpus.sha256_of(os.path.join(repo_root, m)) for m in (MODULE,)}
    code["descriptor_kernel"] = descriptor.info()
    provisional = provisional or data["e0"]["record"]["record"]["provisional"]
    tag = SUBSET.replace("/", "_")
    out = os.path.join(derived_root, "recs", "tolerance-area", tag)
    partial = out + ".partial"
    os.makedirs(partial, exist_ok=True)
    result["files_sha256"] = {"curve.csv.gz": runfiles.write_csv_gz(os.path.join(partial,
                                                                                 "curve.csv.gz"),
                                                                    CURVE_FIELDS, curve)}
    record = {"record": {"kind": "tolerance area, after the result",
                         "created": datetime.date.today().isoformat(),
                         "provisional": provisional},
              "declaration": decl_ref, "dataset": data["dataset"],
              "manifests_verified_before_run": data["verified"], "inputs": data["inputs"],
              "code": code, "sources_sha256": sources, "result": result,
              "wall_seconds": time.time() - started}
    runfiles.write_json(os.path.join(partial, "record.json"), record)
    outcome = runfiles.settle(out, partial)
    rid = "%s-%s-tolerance-area-%s" % (datetime.date.today().strftime("%Y%m%d"), tag,
                                       code["revision"][:7])
    d = os.path.join(repo_root, "runs", rid)
    path = os.path.join(d, "results.json")
    tracked = {"run_id": rid, "dataset_id": SUBSET, "set": record["dataset"]["set"],
               "protocol_id": "tolerance area: an analysis after the result, report only",
               "declaration": decl_ref, "metric_id": None,
               "statistics": "hit@20 as the declarations define it; not a registered metric",
               "code_revision": code["revision"], "dirty": code["dirty"],
               "provisional": provisional, "seed": stat["seed"],
               "n_genuine": len(data["main"]), "n_impostor": 0, "tools": data["inputs"],
               "descriptor_kernel": code["descriptor_kernel"],
               "manifests_verified_before_run": data["verified"],
               "sources_sha256": sources, "result": result,
               "wall_seconds": record["wall_seconds"]}
    if os.path.exists(path):
        path += " (kept; not replaced)"
    else:
        os.makedirs(d, exist_ok=True)
        runfiles.write_json(path, tracked)
    log("%s: %s" % (outcome, out))
    return outcome, out, record, path
