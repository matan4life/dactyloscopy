"""Step 1 of `experiments/REFERENCES-DB1A.toml`: Jiang-Yau and Hough on one
subset, against the descriptor variants that runs 1 and 2 recorded.

On fvc2002/DB1_B it is the check that the declaration asks for before it is
signed: its comparisons give the direction of each prediction, by the rule
of the earlier runs (`stats.direction`). On fvc2002/DB1_A it runs once,
after approval, from a clean tree, and checks the predictions that the
committed DB1_B record holds.

- Ranking: Jiang-Yau hit@1, hit@5 and hit@20 against chance, and paired
  differences with each comparator, whose ranks are read from the recorded
  genuine.csv.gz of runs 1 and 2.
- E4: the exhaustive search, Jiang-Yau and the manuscript filter at each K
  of the declaration, Hough at each K of its peaks; the success of each.
- Times: one pass after all other work, in this process, one warm-up pair.
  The cascade of `experiments/CASCADE-DB1A.toml` and the time comparisons
  rest on these times, so they go to `times`, outside `result`.

Outputs: `derived/recs/references-step1/<subset>/` and
`runs/<date>-<subset>-references-step1-<rev7>/results.json`.
"""
import datetime
import logging
import os
import time

import numpy as np

from implementation.alignment import alignment, cascades, prefilter, transforms
from implementation.common import corpus, declarations, pool, runfiles, stats
from implementation.descriptor import descriptor, filters, truth
from implementation.extraction import extraction, templates
from implementation.references import references

logger = logging.getLogger(__name__)

DECLARATION = "experiments/REFERENCES-DB1A.toml"
MODULES = ("implementation/references/references.py",
           "implementation/studies/references/references_step1.py")
TRACKED = "fvc2002/DB1_A"
CHECK = "fvc2002/DB1_B"
SERIAL_VAR = "REFERENCES_SERIAL"
HIT_K = (1, 5, 20)
# the comparator -> (its run, its method in genuine.csv.gz)
COMPARATORS = (("manuscript", "run1", "square, from_x_axis"),
               ("tuned_model", "run2", "square, from_x_axis"),
               ("A3", "run2", "square, from_minutia_direction"),
               ("baseline", "run2", "baseline"))
# run -> (its key in [sources] for the subset, the directory of its files under derived/recs)
RUNS = {"fvc2002/DB1_A": {"run1": ("run1_DB1_A", "e2e3"), "run2": ("run2_DB1_A", "tuned")},
        "fvc2002/DB1_B": {"run1": ("run1_DB1_B", "e2e3-check"),
                          "run2": ("run2_DB1_B", "tuned")}}
FILTERS = ("jiang_yau", "hough", "manuscript")
RANK_FIELDS = ("pair", "a", "b", "finger", "extractor", "n_a", "n_b", "G", "rank")
E4_FIELDS = ("pair", "a", "b", "finger", "extractor", "filter", "list", "candidates",
             "skipped", "n", "success", "apart_px")
TIME_FIELDS = ("pair", "extractor", "filter", "list", "filter_ns", "verify_ns", "total_ns")
_JOB = {}


# ------------------------------------------------------------ settings
def settings(decl, repo_root, derived_root):
    """c and m of the committed step 0 record, checked against [methods]."""
    rec = declarations.read_source(decl, repo_root, derived_root, "step0")
    if rec["provisional"] or rec["dirty"]:
        raise ValueError("the step 0 record is provisional or from a dirty tree")
    chosen = rec["result"]["chosen"]
    c, m = float(chosen["c"]["c"]), float(chosen["m"]["m"])
    want = (float(decl["methods"]["jiang_yau"]["c"]), float(decl["methods"]["hough"]["m"]))
    if (c, m) != want:
        raise ValueError("step 0 chose c = %g and m = %g; [methods] says %s" % (c, m, want))
    return c, m


def k_min(e0_record):
    res = e0_record["result"]
    key = "k=%g alpha=%g" % (res["k"], res["alpha"])
    return {e: int(res["grid"][key]["k_min"][e]) for e in templates.EXTRACTORS}


def tolerances(e0_record):
    got = e0_record["result"]["tolerance"]
    return {e: (float(got[e]["position_px"]), float(got[e]["direction_deg"]))
            for e in templates.EXTRACTORS}


def comparator_ranks(decl, repo_root, derived_root, subset_id, main):
    """{(name, pair, extractor): row} of the comparators, from the recorded
    genuine.csv.gz of runs 1 and 2: main set, tau delta, no oracle."""
    tag = subset_id.replace("/", "_")
    want = set(main)
    out = {}
    for run, (key, kind) in RUNS[subset_id].items():
        record = declarations.read_source(decl, repo_root, derived_root, key)
        sha = record["result"]["files_sha256"]["genuine.csv.gz"]
        rows = runfiles.read_csv_gz(os.path.join(derived_root, "recs", kind, tag,
                                                 "genuine.csv.gz"),
                                    sha)
        methods = {m: n for n, r, m in COMPARATORS if r == run}
        for r in rows:
            name = methods.get(r["method"])
            k = int(r["pair"])
            if name is None or r["tau"] != "delta" or r["oracle"] != "False" or k not in want:
                continue
            out[(name, k, r["extractor"])] = {
                "pair": k, "finger": r["finger"], "extractor": r["extractor"],
                "n_a": int(r["n_a"]), "n_b": int(r["n_b"]), "G": int(r["G"]),
                "rank": None if r["rank"] == "" else int(r["rank"])}
    missing = [(n, k, e) for n, _, _ in COMPARATORS for k in main for e in templates.EXTRACTORS
               if (n, k, e) not in out]
    if missing:
        raise ValueError("the recorded ranks lack %d rows, for example %s"
                         % (len(missing), missing[:3]))
    return out


# ------------------------------------------------------------ per pair
def _lists(name, ctx, e, A, B, Aal, Bal, ma, mb, k_list):
    """[(label, kind, payload)]: the candidate pairs or the peak hypotheses
    of one filter for each K."""
    if name == "hough":
        tol = ctx["tol"][e]
        pk = references.hough(Aal, Bal, ctx["m"] * tol[1], ctx["m"] * tol[0],
                              max(ctx["hough_k"]))
        return [(str(K), "peaks", (pk["phi"][:K], pk["tx"][:K], pk["ty"][:K]))
                for K in ctx["hough_k"]]
    if name == "jiang_yau":
        order = references.jy_rank(A, B, *references.weights(ctx["levels"], e, ctx["c"]))
    else:
        order = filters.ranked("published", A, B, {"published": ctx["manuscript"]})
    return [(prefilter.k_label(K), "pairs", prefilter.candidates(order["anchor_a"],
                                                                 order["anchor_b"], K,
                                                                 ma, mb)) for K in k_list]


def _verify(kind, payload, Aal, Bal, tol):
    if kind == "peaks":
        return references.hyp_search(Aal, Bal, *tol, *payload), len(payload[0]), 0
    ci, cj, skipped = payload
    return prefilter.search(Aal, Bal, *tol, ci, cj), len(ci) + skipped, skipped


def _task(k):
    rec = _JOB["records"][k]
    a, b = rec["a"], rec["b"]
    images, ctx = _JOB["images"], _JOB["ctx"]
    head = {"pair": k, "a": a, "b": b, "finger": corpus.finger_of(a)}
    ranks, rows = [], []
    for e in templates.EXTRACTORS:
        A, B = images[a][e]["all"], images[b][e]["all"]
        Aal, Bal = images[a][e]["align"], images[b][e]["align"]
        ma, mb = prefilter.align_map(images, a, e), prefilter.align_map(images, b, e)
        tol = ctx["tol"][e]
        true = truth.true_anchors(_JOB["lists"][str(k)][e]["delta"], range(len(A.t)),
                                  range(len(B.t)))
        order = references.jy_rank(A, B, *references.weights(ctx["levels"], e, ctx["c"]))
        ranks.append(dict(head, extractor=e, n_a=len(A.t), n_b=len(B.t), G=len(true),
                          rank=truth.rank_in(order, true)))
        ex = alignment.search(Aal, Bal, *tol)
        ok, d = transforms.success(images, a, b, ex["T"], rec["transform"], tol[0])
        rows.append(dict(head, extractor=e, filter="exhaustive", list="all",
                         candidates=ex["hypotheses"], skipped=0, n=ex["n"], success=ok,
                         apart_px=d))
        for name in FILTERS:
            for label, kind, payload in _lists(name, ctx, e, A, B, Aal, Bal, ma, mb,
                                               ctx["k_list"]):
                out, n_list, skipped = _verify(kind, payload, Aal, Bal, tol)
                ok, d = transforms.success(images, a, b, out["T"], rec["transform"], tol[0])
                rows.append(dict(head, extractor=e, filter=name, list=label, candidates=n_list,
                                 skipped=skipped, n=out["n"], success=ok, apart_px=d))
    return ranks, rows


def _timed_pair(k, keep):
    rec = _JOB["records"][k]
    a, b = rec["a"], rec["b"]
    images, ctx = _JOB["images"], _JOB["ctx"]
    clock = time.perf_counter_ns
    for e in templates.EXTRACTORS:
        A, B = images[a][e]["all"], images[b][e]["all"]
        Aal, Bal = images[a][e]["align"], images[b][e]["align"]
        ma, mb = prefilter.align_map(images, a, e), prefilter.align_map(images, b, e)
        tol = ctx["tol"][e]
        t0 = clock()
        alignment.search(Aal, Bal, *tol)
        t_ex = clock() - t0
        keep.append({"pair": k, "extractor": e, "filter": "exhaustive", "list": "all",
                     "filter_ns": 0, "verify_ns": t_ex, "total_ns": t_ex})
        for name in FILTERS:
            if name == "hough":
                t0 = clock()
                pk = references.hough(Aal, Bal, ctx["m"] * tol[1], ctx["m"] * tol[0],
                                      max(ctx["hough_k"]))
                t_f = clock() - t0
                for K in ctx["hough_k"]:
                    t0 = clock()
                    references.hyp_search(Aal, Bal, *tol, pk["phi"][:K], pk["tx"][:K],
                                          pk["ty"][:K])
                    t_v = clock() - t0
                    keep.append({"pair": k, "extractor": e, "filter": name, "list": str(K),
                                 "filter_ns": t_f, "verify_ns": t_v, "total_ns": t_f + t_v})
                continue
            t0 = clock()
            if name == "jiang_yau":
                order = references.jy_rank(A, B, *references.weights(ctx["levels"], e,
                                                                     ctx["c"]))
            else:
                order = filters.ranked("published", A, B, {"published": ctx["manuscript"]})
            t_f = clock() - t0
            for K in ctx["k_list"]:
                t0 = clock()
                ci, cj, _ = prefilter.candidates(order["anchor_a"], order["anchor_b"], K, ma, mb)
                prefilter.search(Aal, Bal, *tol, ci, cj)
                t_v = clock() - t0
                keep.append({"pair": k, "extractor": e, "filter": name,
                             "list": prefilter.k_label(K),
                             "filter_ns": t_f, "verify_ns": t_v, "total_ns": t_f + t_v})


def timing_pass(main):
    _timed_pair(main[0], [])
    keep = []
    for n, k in enumerate(main):
        _timed_pair(k, keep)
        if (n + 1) % 500 == 0:
            logger.info("timing: %d of %d pairs", n + 1, len(main))
    return keep


# ------------------------------------------------------------ tables
def _by(rows):
    return sorted(rows, key=lambda r: (r["extractor"], r["pair"]))


def _comparison(name, e, d, rows, fingers, idx):
    boot = stats.boot_mean(d, stats.fid(rows, fingers), len(fingers), idx)
    m = float(np.mean(d))
    return dict(stats.interval(m, boot), name=name, extractor=e, holm=False,
                p=stats.p_value(m, boot), pairs=len(d))


def ranking_tables(jy, comp, fingers, idx):
    """hit@K and chance of Jiang-Yau and each comparator, the paired
    differences, and the comparisons J1, J2 and J3."""
    tables, comps = [], []
    for e in templates.EXTRACTORS:
        x = _by([r for r in jy if r["extractor"] == e])
        methods = [("jiang_yau", x)] + [
            (n, [comp[(n, r["pair"], e)] for r in x]) for n, _, _ in COMPARATORS]
        for name, rs in methods:
            cell = {"method": name, "extractor": e, "pairs": len(rs),
                    "share_G0": float(np.mean([r["G"] == 0 for r in rs]))}
            for K in HIT_K:
                cell["hit@%d" % K] = stats.interval(
                    float(np.mean([stats.hit(K)(r) for r in rs])),
                    stats.boot_mean([stats.hit(K)(r) for r in rs], stats.fid(rs, fingers),
                                    len(fingers),
                                    idx))
                cell["chance@%d" % K] = float(np.mean(stats.chances(rs, K)))
            if name != "jiang_yau":
                cell["jiang_yau_minus"] = {"hit@%d" % K: stats.paired(x, rs, stats.hit(K), fingers,
                                                                      idx)
                                           for K in HIT_K}
            tables.append(cell)
        d = np.array([stats.hit(20)(r) for r in x]) - stats.chances(x, 20)
        comps.append(_comparison("J1: hit@20 of Jiang-Yau minus chance", e, d, x, fingers, idx))
        for pname, other, K in (("J2: hit@1 of Jiang-Yau minus the manuscript", "manuscript", 1),
                                ("J3: hit@20 of Jiang-Yau minus A3", "A3", 20)):
            y = [comp[(other, r["pair"], e)] for r in x]
            d = np.array([stats.hit(K)(r) for r in x]) - np.array([stats.hit(K)(r) for r in y])
            comps.append(_comparison(pname, e, d, x, fingers, idx))
    return tables, comps


def cascade_rows(rows, times):
    """The rows of `cascades.cells`: stage 1 of each filter and K, with the
    exhaustive row of the pair and the three times."""
    ex = {(r["pair"], r["extractor"]): r for r in rows if r["filter"] == "exhaustive"}
    tx = {(t["pair"], t["extractor"]): t for t in times if t["filter"] == "exhaustive"}
    ti = {(t["pair"], t["extractor"], t["filter"], t["list"]): t for t in times}
    out = []
    for r in rows:
        if r["filter"] == "exhaustive":
            continue
        key = (r["pair"], r["extractor"])
        t = ti[key + (r["filter"], r["list"])]
        out.append({"pair": r["pair"], "finger": r["finger"], "extractor": r["extractor"],
                    "filter": r["filter"], "list": r["list"], "n": r["n"],
                    "stage1_success": bool(r["success"]), "apart_px": r["apart_px"],
                    "exhaustive_success": bool(ex[key]["success"]),
                    "filter_ns": t["filter_ns"], "verify_ns": t["verify_ns"],
                    "exhaustive_ns": tx[key]["total_ns"]})
    return sorted(out, key=lambda r: (r["filter"], r["list"], r["extractor"], r["pair"]))


def time_comparisons(crows, times, kmin, fingers, idx):
    """J4: the cascade time per pair at K = 20, Jiang-Yau minus the
    manuscript filter. H1: Hough with the top peak minus the exhaustive
    search."""
    comps = []
    by = {(r["filter"], r["list"], r["extractor"], r["pair"]): r for r in crows}
    tx = {(t["pair"], t["extractor"]): t["total_ns"] for t in times if t["filter"] == "exhaustive"}
    for e in templates.EXTRACTORS:
        pairs = sorted(p for f, l_, x, p in by if f == "jiang_yau" and l_ == "20" and x == e)
        x = [by[("jiang_yau", "20", e, p)] for p in pairs]
        y = [by[("manuscript", "20", e, p)] for p in pairs]
        d = np.array([cascades.outcome(a, kmin[e])[3] - cascades.outcome(b, kmin[e])[3]
                      for a, b in zip(x, y)], float)
        comps.append(_comparison("J4: cascade time at K = 20, Jiang-Yau minus the manuscript",
                                 e, d, x, fingers, idx))
        h = [by[("hough", "1", e, p)] for p in pairs]
        d = np.array([r["filter_ns"] + r["verify_ns"] - tx[(r["pair"], e)] for r in h], float)
        comps.append(_comparison("H1: time of Hough with the top peak minus the exhaustive "
                                 "search", e, d, h, fingers, idx))
    return comps


def time_tables(times):
    by = {}
    for t in times:
        by.setdefault((t["filter"], t["list"], t["extractor"]), []).append(t)
    out = []
    for (f, label, e), ts in sorted(by.items()):
        cell = {"filter": f, "list": label, "extractor": e, "pairs": len(ts)}
        for key in ("filter_ns", "verify_ns", "total_ns"):
            v = np.array([t[key] for t in ts], float)
            cell[key] = {"mean": float(v.mean()), "median": float(np.median(v))}
        out.append(cell)
    return out


def _keyed(preds):
    return [{"name": n, "extractor": e, "direction": d} for (n, e), d in sorted(preds.items())]


def _unkeyed(items):
    return {(x["name"], x["extractor"]): x["direction"] for x in items}


# ------------------------------------------------------------ run
def committed_check(decl, repo_root, derived_root):
    rec = declarations.read_source(decl, repo_root, derived_root, "check_DB1_B")
    if rec["provisional"] or rec["dirty"]:
        raise ValueError("the DB1_B check record is provisional or from a dirty tree")
    return rec


def run(repo_root, derived_root, subset_id):
    started = time.time()
    strict = subset_id == TRACKED
    if subset_id not in (TRACKED, CHECK):
        raise ValueError("step 1 runs on %s and %s only" % (CHECK, TRACKED))
    decl, decl_ref = declarations.read(repo_root, DECLARATION, approved=strict)
    names = ["definitions", "step0", "levels_record"] + [k for k, _ in RUNS[subset_id].values()]
    if strict:
        names.append("check_DB1_B")
    sources = declarations.check_sources(decl, repo_root, derived_root, names)
    code, provisional = extraction.provenance()
    if strict and code["dirty"] is not False:
        raise ValueError("step 1 on %s runs from a clean tree" % subset_id)
    c, m = settings(decl, repo_root, derived_root)
    data = templates.load_subset(repo_root, derived_root, subset_id, decl)
    levels = declarations.read_source(decl, repo_root, derived_root, "levels_record")["levels"]
    e0rec = data["e0"]["record"]
    fingers, main = data["fingers"], data["main"]
    stat = decl["statistics"]
    idx = stats.draws(stat["seed"], stat["streams"]["bootstrap"], fingers)
    kmin = k_min(e0rec)
    ctx = {"c": c, "m": m, "levels": levels, "tol": tolerances(e0rec),
           "manuscript": tuple(float(v) for v in decl["methods"]["manuscript_setting"]),
           "k_list": prefilter.k_values({"K": decl["step1"]["K"]}),
           "hough_k": [int(K) for K in decl["step1"]["hough_K"]]}
    comp = comparator_ranks(decl, repo_root, derived_root, subset_id, main)

    logger.info("ranks and E4 on %d main-set pairs", len(main))
    _JOB.clear()
    _JOB.update(records=data["e0"]["pairs"], lists=data["e0"]["true_pairs"],
                images=data["images"], ctx=ctx)
    ranks, rows = [], []
    try:
        for r, x in pool.run(main, _task, SERIAL_VAR):
            ranks.extend(r)
            rows.extend(x)
        logger.info("the timing pass")
        times = timing_pass(main)
    finally:
        _JOB.clear()

    tables, comps = ranking_tables(ranks, comp, fingers, idx)
    e4_cells, _ = cascades.success_cells(rows, fingers, idx)
    crows = cascade_rows(rows, times)
    ccells = cascades.cells(crows, {"main": kmin}, {}, fingers, idx)
    tcomps = time_comparisons(crows, times, kmin, fingers, idx)
    result = {"label": "step 1 of experiments/REFERENCES-DB1A.toml"
                       + ("" if strict else ", the check on fvc2002/DB1_B"),
              "settings": {"c": c, "m": m, "k_min": kmin,
                           "tolerances": {e: list(v) for e, v in ctx["tol"].items()}},
              "ranking": tables, "comparisons": comps,
              "e4": [dict(cell, filter=f, list=l_, extractor=e)
                     for (f, l_, e), cell in sorted(e4_cells.items())]}
    timing = {"cpu": None, "pass": "one process, one warm-up pair, after all other work",
              "tables": time_tables(times), "cascade": ccells,
              "pays_off": cascades.payoff_list(ccells, "main"), "comparisons": tcomps}
    if strict:
        chk = committed_check(decl, repo_root, derived_root)
        result["predictions"] = stats.check_predictions(_unkeyed(chk["result"]["directions"]),
                                                        comps)
        timing["predictions"] = stats.check_predictions(_unkeyed(chk["times"]["directions"]),
                                                        tcomps)
    else:
        result["directions"] = _keyed(stats.predictions_from(comps))
        timing["directions"] = _keyed(stats.predictions_from(tcomps))
    timing["cpu"] = runfiles.cpu_model()

    code["modules"] = {x: corpus.sha256_of(os.path.join(repo_root, x)) for x in MODULES}
    code["references_kernel"] = references.info()
    code["descriptor_kernel"] = descriptor.info()
    code["prefilter_kernel"] = prefilter.info()
    provisional = bool(provisional or e0rec["record"]["provisional"])
    tag = subset_id.replace("/", "_")
    out = os.path.join(derived_root, "recs", "references-step1", tag)
    partial = out + ".partial"
    os.makedirs(partial, exist_ok=True)
    result["files_sha256"] = {
        "ranks.csv.gz": runfiles.write_csv_gz(os.path.join(partial, "ranks.csv.gz"), RANK_FIELDS,
                                              ranks),
        "e4.csv.gz": runfiles.write_csv_gz(os.path.join(partial, "e4.csv.gz"), E4_FIELDS, rows)}
    timing["files_sha256"] = {
        "times.csv.gz": runfiles.write_csv_gz(os.path.join(partial, "times.csv.gz"), TIME_FIELDS,
                                              times)}
    record = {"record": {"kind": "reference methods, step 1",
                         "created": datetime.date.today().isoformat(),
                         "provisional": provisional},
              "declaration": decl_ref, "dataset": data["dataset"],
              "manifests_verified_before_run": data["verified"], "inputs": data["inputs"],
              "code": code, "sources_sha256": sources, "result": result, "times": timing,
              "wall_seconds": time.time() - started}
    runfiles.write_json(os.path.join(partial, "record.json"), record)
    outcome = runfiles.settle(out, partial)
    rid = "%s-%s-references-step1-%s" % (datetime.date.today().strftime("%Y%m%d"), tag,
                                         code["revision"][:7])
    d = os.path.join(repo_root, "runs", rid)
    path = os.path.join(d, "results.json")
    tracked = {"run_id": rid, "dataset_id": subset_id, "set": record["dataset"]["set"],
               "protocol_id": "REFERENCES-DB1A, step 1" + ("" if strict else ", check"),
               "declaration": decl_ref, "metric_id": None,
               "statistics": "hit@K and the E4 success as the declarations define them; "
                             "not a registered metric",
               "code_revision": code["revision"], "dirty": code["dirty"],
               "provisional": provisional, "seed": stat["seed"],
               "n_genuine": len(main), "n_impostor": 0, "tools": data["inputs"],
               "kernels": {k: code[k] for k in ("references_kernel", "descriptor_kernel",
                                                "prefilter_kernel")},
               "manifests_verified_before_run": data["verified"],
               "sources_sha256": sources, "result": result, "times": timing,
               "wall_seconds": record["wall_seconds"]}
    if os.path.exists(path):
        path += " (kept; not replaced)"
    else:
        os.makedirs(d, exist_ok=True)
        runfiles.write_json(path, tracked)
    logger.info("%s: %s", outcome, out)
    return outcome, out, record, path
