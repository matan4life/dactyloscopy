"""Step 0 of Brief RECS-6 on fvc2002/DB1_B: the constant c of Jiang-Yau and
the bin factor m of Hough, chosen by the rules of the brief, which
`docs/references.md` quotes.

- c: the highest hit@20 on the 269 main-set pairs, mean of the two
  extractors; a tie takes the c nearest to 1 on a log scale, then the
  smaller one.
- m: the highest E4 success of the top peak (K = 1), same pairs, mean of the
  extractors; a tie takes m = 1 when it is tied, then the smaller m.

The true anchor pairs are those of E0 at tau "delta"; Jiang-Yau ranks every
pair of the full lists, so N = n_a n_b. The sources, the seed and the E4
tolerances are those of `experiments/E2E3-DB1A-tuned.toml`, whose step 0
chose every other setting on the same pairs.

Outputs: `derived/recs/references/<subset>/` and
`runs/<date>-<subset>-references-<rev7>/results.json`.
"""
import datetime
import logging
import math
import os
import time
from fractions import Fraction

import numpy as np

from implementation.alignment import prefilter, transforms
from implementation.common import corpus, declarations, pool, runfiles, stats
from implementation.descriptor import truth
from implementation.extraction import extraction, templates
from implementation.references import references

logger = logging.getLogger(__name__)

MODULES = (
    "implementation/references/references.py",
    "implementation/studies/references/references_run.py",
)
TUNED_DECLARATION = "experiments/E2E3-DB1A-tuned.toml"
SUBSET = "fvc2002/DB1_B"
SERIAL_VAR = "REFERENCES_SERIAL"
HIT_K = (1, 5, 20)
HOUGH_K = (1, 5, 10, 20)
JY_FIELDS = ("pair", "a", "b", "finger", "extractor", "c", "n_a", "n_b", "G", "rank")
HOUGH_FIELDS = ("pair", "a", "b", "finger", "extractor", "m", "K", "peaks", "n", "success",
                "apart_px")
_JOB = {}


def _task(k):
    rec = _JOB["records"][k]
    a, b = rec["a"], rec["b"]
    images, levels = _JOB["images"], _JOB["levels"]
    head = {"pair": k, "a": a, "b": b, "finger": corpus.finger_of(a)}
    jy, hough = [], []
    for e in templates.EXTRACTORS:
        A, B = images[a][e]["all"], images[b][e]["all"]
        Aal, Bal = images[a][e]["align"], images[b][e]["align"]
        true = truth.true_anchors(_JOB["lists"][str(k)][e]["delta"], range(len(A.t)),
                                  range(len(B.t)))
        for c in references.C_GRID:
            order = references.jy_rank(A, B, *references.weights(levels, e, c))
            jy.append(dict(head, extractor=e, c=c, n_a=len(A.t), n_b=len(B.t), G=len(true),
                           rank=truth.rank_in(order, true)))
        tol = _JOB["tol"][e]
        for m in references.M_GRID:
            peaks = references.hough(Aal, Bal, m * tol[1], m * tol[0], max(HOUGH_K))
            for K in HOUGH_K:
                out = references.hyp_search(Aal, Bal, *tol, peaks["phi"][:K], peaks["tx"][:K],
                                            peaks["ty"][:K])
                ok, d = transforms.success(images, a, b, out["T"], rec["transform"], tol[0])
                hough.append(dict(head, extractor=e, m=m, K=K, peaks=len(peaks["phi"][:K]),
                                  n=out["n"], success=ok, apart_px=d))
    return jy, hough


def _mean(rows, value, fingers, idx):
    v = np.array([value(r) for r in rows], float)
    return stats.interval(float(v.mean()), stats.boot_mean(v, stats.fid(rows, fingers),
                                                           len(fingers), idx))


def jy_cells(rows, fingers, idx):
    out = []
    for c in references.C_GRID:
        cell = {"c": c, "extractors": {}}
        for e in templates.EXTRACTORS:
            rs = sorted((r for r in rows if r["c"] == c and r["extractor"] == e),
                        key=lambda r: r["pair"])
            x = {"pairs": len(rs), "G0": sum(r["G"] == 0 for r in rs)}
            for K in HIT_K:
                x["hit@%d" % K] = _mean(rs, stats.hit(K), fingers, idx)
                x["hits@%d" % K] = int(sum(stats.hit(K)(r) for r in rs))
                x["chance@%d" % K] = float(np.mean(stats.chances(rs, K)))
            cell["extractors"][e] = x
        cell["hit@20_mean"] = float(exact_mean(cell, "hits@20"))
        out.append(cell)
    return out


def hough_cells(rows, fingers, idx):
    out = []
    for m in references.M_GRID:
        for K in HOUGH_K:
            cell = {"m": m, "K": K, "extractors": {}}
            for e in templates.EXTRACTORS:
                rs = sorted((r for r in rows if r["m"] == m and r["K"] == K
                             and r["extractor"] == e), key=lambda r: r["pair"])
                cell["extractors"][e] = {"pairs": len(rs), "successes": sum(
                    bool(r["success"]) for r in rs), "success": _mean(
                    rs, lambda r: 1.0 if r["success"] else 0.0, fingers, idx)}
            cell["success_mean"] = float(exact_mean(cell, "successes"))
            out.append(cell)
    return out


def exact_mean(cell, key):
    """The mean over the extractors of count / pairs, as an exact fraction,
    so that equal shares tie exactly."""
    xs = cell["extractors"].values()
    return sum(Fraction(int(x[key]), int(x["pairs"])) for x in xs) / len(xs)


def choose_c(cells):
    exact = [exact_mean(c, "hits@20") for c in cells]
    best = max(exact)
    tied = [c["c"] for c, v in zip(cells, exact) if v == best]
    c = min(tied, key=lambda x: (abs(math.log(x)), x))
    grid = references.C_GRID
    return {"c": c, "hit@20_mean": float(best), "tied": tied,
            "edge": "lowest" if c == grid[0] else "highest" if c == grid[-1] else None}


def choose_m(cells):
    top = [c for c in cells if c["K"] == 1]
    exact = [exact_mean(c, "successes") for c in top]
    best = max(exact)
    tied = [c["m"] for c, v in zip(top, exact) if v == best]
    m = 1.0 if 1.0 in tied else min(tied)
    grid = references.M_GRID
    return {"m": m, "success_mean": float(best), "tied": tied,
            "edge": "lowest" if m == grid[0] else "highest" if m == grid[-1] else None}


def run_step0(repo_root, derived_root):
    started = time.time()
    decl, decl_ref = declarations.read(repo_root, TUNED_DECLARATION)
    sources = declarations.check_sources(decl, repo_root, derived_root, ("levels_record",
                                                                  "e0_record_DB1_B"))
    data = templates.load_subset(repo_root, derived_root, SUBSET, decl)
    levels = declarations.read_source(decl, repo_root, derived_root, "levels_record")["levels"]
    tol = prefilter.gate_tolerances(decl, data["e0"]["record"], "tolerance_DB1_B")
    fingers = data["fingers"]
    stat = decl["statistics"]
    idx = stats.draws(stat["seed"], stat["streams"]["bootstrap"], fingers)
    logger.info("the rankings and the peaks of %d main-set pairs", len(data["main"]))
    _JOB.clear()
    _JOB.update(records=data["e0"]["pairs"], lists=data["e0"]["true_pairs"],
                images=data["images"], levels=levels, tol=tol)
    jy, hough = [], []
    try:
        for a, b in pool.run(data["main"], _task, SERIAL_VAR):
            jy.extend(a)
            hough.extend(b)
    finally:
        _JOB.clear()
    jc, hc = jy_cells(jy, fingers, idx), hough_cells(hough, fingers, idx)
    result = {"label": "step 0 of Brief RECS-6 on fvc2002/DB1_B",
              "rules": {"c": "the highest hit@20, mean of the extractors; a tie takes the c "
                             "nearest to 1 on a log scale, then the smaller",
                        "m": "the highest E4 success of the top peak, mean of the extractors; "
                             "a tie takes m = 1 when it is tied, then the smaller"},
              "c_grid": list(references.C_GRID), "m_grid": list(references.M_GRID),
              "weights": {e: {"w_d_at_c_1": references.weights(levels, e, 1.0)[0],
                              "w_a_at_c_1": references.weights(levels, e, 1.0)[1]}
                          for e in templates.EXTRACTORS},
              "tolerances": {e: list(v) for e, v in tol.items()},
              "jiang_yau": jc, "hough": hc,
              "chosen": {"c": choose_c(jc), "m": choose_m(hc)}}

    code, provisional = extraction.provenance()
    code["modules"] = {m: corpus.sha256_of(os.path.join(repo_root, m)) for m in MODULES}
    code["references_kernel"] = references.info()
    provisional = provisional or data["e0"]["record"]["record"]["provisional"]
    tag = SUBSET.replace("/", "_")
    out = os.path.join(derived_root, "recs", "references", tag)
    partial = out + ".partial"
    os.makedirs(partial, exist_ok=True)
    result["files_sha256"] = {
        "jiang_yau.csv.gz": runfiles.write_csv_gz(os.path.join(partial, "jiang_yau.csv.gz"),
                                                  JY_FIELDS, jy),
        "hough.csv.gz": runfiles.write_csv_gz(os.path.join(partial, "hough.csv.gz"), HOUGH_FIELDS,
                                              hough)}
    record = {"record": {"kind": "reference methods, step 0",
                         "created": datetime.date.today().isoformat(),
                         "provisional": provisional},
              "declaration": decl_ref, "brief": "RECS-6, Step 0",
              "definitions": {"docs/references.md": corpus.sha256_of(
                  os.path.join(repo_root, "docs", "references.md"))},
              "dataset": data["dataset"], "manifests_verified_before_run": data["verified"],
              "inputs": data["inputs"], "code": code, "sources_sha256": sources,
              "result": result, "wall_seconds": time.time() - started}
    runfiles.write_json(os.path.join(partial, "record.json"), record)
    outcome = runfiles.settle(out, partial)
    rid = "%s-%s-references-%s" % (datetime.date.today().strftime("%Y%m%d"), tag,
                                   code["revision"][:7])
    d = os.path.join(repo_root, "runs", rid)
    path = os.path.join(d, "results.json")
    tracked = {"run_id": rid, "dataset_id": SUBSET, "set": record["dataset"]["set"],
               "protocol_id": "Brief RECS-6, step 0: the constants of the reference methods",
               "declaration": decl_ref, "definitions": record["definitions"],
               "metric_id": None,
               "statistics": "hit@K and the E4 success as the declarations define them; "
                             "not a registered metric",
               "code_revision": code["revision"], "dirty": code["dirty"],
               "provisional": provisional, "seed": stat["seed"],
               "n_genuine": len(data["main"]), "n_impostor": 0, "tools": data["inputs"],
               "references_kernel": code["references_kernel"],
               "manifests_verified_before_run": data["verified"],
               "sources_sha256": sources, "result": result,
               "wall_seconds": record["wall_seconds"]}
    if os.path.exists(path):
        path += " (kept; not replaced)"
    else:
        os.makedirs(d, exist_ok=True)
        runfiles.write_json(path, tracked)
    logger.info("%s: %s", outcome, out)
    return outcome, out, record, path
