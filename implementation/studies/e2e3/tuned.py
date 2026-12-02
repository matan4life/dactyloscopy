"""`experiments/E2E3-DB1A-tuned.toml`: every parameter chosen on
fvc2002/DB1_B, then one run on fvc2002/DB1_A.

Step 0, on DB1_B:
- the grid of each variant (side, sigma1, sigma2) and of the baseline
  (side, k); the setting of each method by the rule of [step0];
- for Q+A1, the best (sigma1, sigma2) at each side, measured as a
  pre-filter (E4 success and time), and the pre-filter (side, K) by the
  rule of [step0.prefilter];
- the arms of step 1 on DB1_B at the chosen settings. Their intervals give
  the predictions by the rule of [step0.predictions].
Step 1, on DB1_A: the same arms; each prediction holds or fails.

Times are measurements of the machine. The pre-filter choice and the E4
prediction rest on them, so they go to `times` of the record, outside the
compared `result`.
"""
import datetime
import json
import os
import time

import numpy as np

from implementation.alignment import alignment, prefilter, transforms
from implementation.common import corpus, declarations, pool, rigid, runfiles, stats
from implementation.descriptor import baseline, descriptor, truth
from implementation.extraction import extraction, templates
from implementation.studies.e2e3 import e2e3
from implementation.studies.e2e3 import e2e3_run as run1

DECLARATION = "experiments/E2E3-DB1A-tuned.toml"
MODULE = "implementation/studies/e2e3/tuned.py"
MODULES = (
    "implementation/descriptor/baseline.py",
    "implementation/descriptor/descriptor.py",
    "implementation/studies/e2e3/e2e3.py",
    "implementation/studies/e2e3/e2e3_run.py",
    "implementation/common/stats.py",
    "implementation/studies/e2e3/e4.py",
    "implementation/alignment/prefilter.py",
    "implementation/alignment/alignment.py",
    MODULE,
)
SUBSET_B = "fvc2002/DB1_B"
SUBSET_A = "fvc2002/DB1_A"
SERIAL_VAR = "TUNED_SERIAL"
SOURCES = ("levels_record", "e0_record_DB1_B", "e0_record_DB1_A")
TAUS = ("delta", "5", "12")
TOLERANCES = {SUBSET_B: "tolerance_DB1_B", SUBSET_A: "tolerance_DB1_A"}
E4_FILTERS = ("tuned", "prefilter", "prefilter_oracle", "baseline", "random")
GRID_FIELDS = ("pair", "a", "b", "finger", "extractor", "method", "side_px", "sigma1_factor",
               "sigma1_px", "sigma2_deg", "k", "n_a", "n_b", "G", "rank")
_JOB = {}


def method_of(region, angle):
    return "%s, %s" % (region, angle)


MODEL = method_of("square", "from_x_axis")


def side_key(side):
    return side if side == "all" else float(side)


# ------------------------------------------------------------ step 0: grid
def variant_settings(step0, sd):
    return [(side_key(s), f, f * sd, float(s2)) for s in step0["square_side_px"]
            for f in step0["sigma1_factors"] for s2 in step0["sigma2_deg"]]


def baseline_settings(step0):
    return [(side_key(s), int(k)) for s in step0["square_side_px"] for k in step0["baseline_k"]]


def _grid_task(k):
    rec = _JOB["records"][k]
    a, b = rec["a"], rec["b"]
    head = {"pair": k, "a": a, "b": b, "finger": corpus.finger_of(a)}
    rows = []
    sides = [side_key(s) for s in _JOB["step0"]["square_side_px"]]
    for e in templates.EXTRACTORS:
        A, B = _JOB["images"][a][e]["all"], _JOB["images"][b][e]["all"]
        lst = _JOB["lists"][str(k)][e]["delta"]
        for region in ("square", "disk"):
            angles = [g for r, g in _JOB["variants"] if r == region]
            for side in sides:
                s = e2e3.side_value(side)
                da = descriptor.describe(A, region, "from_x_axis", s)
                db = descriptor.describe(B, region, "from_x_axis", s)
                true = truth.true_in_regions(lst, da, db)
                for angle in angles:
                    for side_, f, s1, s2 in _JOB["variant_settings"]:
                        if side_ != side:
                            continue
                        out = descriptor.compare(A, B, region, angle, s, s1, s2)
                        rows.append(dict(head, extractor=e, method=method_of(region, angle),
                                         side_px=side, sigma1_factor=f, sigma1_px=s1,
                                         sigma2_deg=s2, k=None,
                                         n_a=len(da["region_minutiae"]),
                                         n_b=len(db["region_minutiae"]), G=len(true),
                                         rank=truth.rank_in(out, true)))
        for side in sides:
            s = e2e3.side_value(side)
            da = descriptor.describe(A, "square", "from_x_axis", s)
            db = descriptor.describe(B, "square", "from_x_axis", s)
            true = truth.true_in_regions(lst, da, db)
            for side_, kk in _JOB["baseline_settings"]:
                if side_ != side:
                    continue
                o = baseline.order(da, db, kk)
                rows.append(dict(head, extractor=e, method="baseline", side_px=side,
                                 sigma1_factor=None, sigma1_px=None, sigma2_deg=None, k=kk,
                                 n_a=len(da["region_minutiae"]), n_b=len(db["region_minutiae"]),
                                 G=len(true), rank=truth.rank_in(o, true)))
    return rows


def setting_of(r):
    if r["method"] == "baseline":
        return (r["side_px"], r["k"])
    return (r["side_px"], r["sigma1_factor"], r["sigma2_deg"])


def grid_cells(rows, method, order, fingers, idx):
    """hit@20 of each setting of one method, in the declared order."""
    by = {}
    for r in rows:
        if r["method"] == method:
            by.setdefault(setting_of(r), []).append(r)
    cells = []
    for key in order:
        rs = by[key]
        parts = [sorted([r for r in rs if r["extractor"] == e], key=lambda r: r["pair"])
                 for e in templates.EXTRACTORS]
        h = np.mean([stats.hits(p, 20) for p in parts], axis=0)
        boot = stats.boot_mean(h, stats.fid(parts[0], fingers), len(fingers), idx)
        cell = {"setting": list(key), "hit20_mean_of_extractors": float(h.mean()),
                "hit20_mean_interval": stats.interval(float(h.mean()), boot)}
        for e, p in zip(templates.EXTRACTORS, parts):
            cell[e] = {"hit20": float(stats.hits(p, 20).mean()),
                       "chance20": float(stats.chances(p, 20).mean())}
        cells.append(cell)
    return cells


def first_best(cells):
    best = max(c["hit20_mean_of_extractors"] for c in cells)
    return [c for c in cells if c["hit20_mean_of_extractors"] == best][0]


def edges_of(step0, method, setting):
    dims = [("square_side_px", [side_key(s) for s in step0["square_side_px"]])]
    if method == "baseline":
        dims.append(("k", [int(k) for k in step0["baseline_k"]]))
    else:
        dims += [("sigma1_factor", list(step0["sigma1_factors"])),
                 ("sigma2_deg", [float(v) for v in step0["sigma2_deg"]])]
    out = []
    for (name, values), v in zip(dims, setting):
        if v in (values[0], values[-1]):
            out.append({"dimension": name, "value": v,
                        "edge": "lowest" if v == values[0] else "highest"})
    return out


# ------------------------------------------------------------ the arms
def descriptor_setting(settings, method, sd=None):
    side, f, s2 = settings[method]
    return e2e3.side_value(side), float(f) * settings["s_d"], float(s2)


def _genuine_task(k):
    rec = _JOB["records"][k]
    a, b = rec["a"], rec["b"]
    S = _JOB["settings"]
    head = {"pair": k, "a": a, "b": b, "finger": corpus.finger_of(a),
            "main_set": bool(rec.get("main_set")), "provenance": rec["provenance"],
            "tercile": rec.get("tercile")}
    rows, a3, drift = [], {}, {}
    for e in templates.EXTRACTORS:
        A, B = _JOB["images"][a][e]["all"], _JOB["images"][b][e]["all"]
        lists = _JOB["lists"][str(k)][e]

        def trues(da, db, defined=True):
            return {tau: (truth.true_anchors(lists[tau], da["region_minutiae"],
                                             db["region_minutiae"]) if defined else [])
                    for tau in TAUS}
        oc = None
        for region, angle in _JOB["variants"]:
            m = method_of(region, angle)
            side, s1, s2 = descriptor_setting(S, m)
            da = descriptor.describe(A, region, angle, side)
            oc = rigid.apply(rec["transform"], da["centre"][None])[0]
            for oracle in (False, True):
                cb = oc if oracle else None
                out = descriptor.compare(A, B, region, angle, side, s1, s2, centre_b=cb)
                db = descriptor.describe(B, region, angle, side, centre=cb)
                tr = trues(da, db, out["anchor_pairs_defined"])
                R = out["match_ratio"]
                for tau in TAUS:
                    rows.append(run1._row(head, e, m, oracle, tau, da, db, tr[tau],
                                          truth.rank_in(out, tr[tau]),
                                          max_R=float(R.max()) if len(R) else None,
                                          n_R_threshold=None, min_score=None))
                if not oracle and angle == "from_minutia_direction":
                    a3[(e, region)] = truth.a3_differences(da, db, tr["delta"])
                if not oracle and m == MODEL:
                    drift[e] = float(np.hypot(*(oc - db["centre"])))
        side, kk = e2e3.side_value(S["baseline"][0]), int(S["baseline"][1])
        da = descriptor.describe(A, "square", "from_x_axis", side)
        for oracle in (False, True):
            db = descriptor.describe(B, "square", "from_x_axis", side,
                                     centre=oc if oracle else None)
            o = baseline.order(da, db, kk)
            tr = trues(da, db, o["anchor_pairs_defined"])
            for tau in TAUS:
                rows.append(run1._row(head, e, "baseline", oracle, tau, da, db, tr[tau],
                                      truth.rank_in(o, tr[tau]), max_R=None, n_R_threshold=None,
                                      min_score=float(o["score"][0]) if len(o["score"])
                                      else None))
    return {"rows": rows, "a3": a3, "drift": drift}


def _impostor_task(q):
    a, b = _JOB["impostors"][q]
    S = _JOB["settings"]
    head = {"a": a, "b": b, "finger_a": corpus.finger_of(a), "finger_b": corpus.finger_of(b)}
    rows = []
    for e in templates.EXTRACTORS:
        A, B = _JOB["images"][a][e]["all"], _JOB["images"][b][e]["all"]
        for region, angle in _JOB["variants"]:
            m = method_of(region, angle)
            side, s1, s2 = descriptor_setting(S, m)
            out = descriptor.compare(A, B, region, angle, side, s1, s2)
            R = out["match_ratio"]
            rows.append(dict(head, extractor=e, method=m,
                             anchor_pairs_defined=out["anchor_pairs_defined"],
                             max_R=float(R.max()) if len(R) else None, n_R_threshold=None,
                             min_score=None))
        side, kk = e2e3.side_value(S["baseline"][0]), int(S["baseline"][1])
        o = baseline.order(descriptor.describe(A, "square", "from_x_axis", side),
                           descriptor.describe(B, "square", "from_x_axis", side), kk)
        rows.append(dict(head, extractor=e, method="baseline",
                         anchor_pairs_defined=o["anchor_pairs_defined"], max_R=None,
                         n_R_threshold=None,
                         min_score=float(o["score"][0]) if len(o["score"]) else None))
    return rows


# ------------------------------------------------------------ E4 rankings
def ranked(spec, A, B, transform, key):
    """The anchor pairs of a filter, full-list indices, in its order.
    spec: ("descriptor", side, s1, s2, oracle), ("baseline", side, k) or
    ("random", side)."""
    kind = spec[0]
    if kind == "descriptor":
        _, side, s1, s2, oracle = spec
        cb = None
        if oracle:
            ca = descriptor.describe(A, "square", "from_x_axis", side)["centre"]
            cb = rigid.apply(transform, ca[None])[0]
        out = descriptor.compare(A, B, "square", "from_x_axis", side, s1, s2, centre_b=cb)
        return out["anchor_a"], out["anchor_b"]
    side = spec[1]
    da = descriptor.describe(A, "square", "from_x_axis", side)
    db = descriptor.describe(B, "square", "from_x_axis", side)
    if kind == "baseline":
        o = baseline.order(da, db, spec[2])
        return o["anchor_a"], o["anchor_b"]
    ia = np.asarray(da["region_minutiae"], np.int64)
    ib = np.asarray(db["region_minutiae"], np.int64)
    if len(ia) < 2 or len(ib) < 2:
        return np.zeros(0, np.int64), np.zeros(0, np.int64)
    aa, ab = np.repeat(ia, len(ib)), np.tile(ib, len(ia))
    q = np.random.default_rng(key).permutation(len(aa))
    return aa[q], ab[q]


def filter_specs(S, pre):
    """The E4 filters of step 1. Without a pre-filter setting, the three
    filters that need it are left out."""
    side, s1, s2 = descriptor_setting(S, MODEL)
    out = {"tuned": ("descriptor", side, s1, s2, False),
           "baseline": ("baseline", e2e3.side_value(S["baseline"][0]), int(S["baseline"][1]))}
    if pre is not None:
        p = (e2e3.side_value(pre["side_px"]), float(pre["sigma1_factor"]) * S["s_d"],
             float(pre["sigma2_deg"]))
        out["prefilter"] = ("descriptor",) + p + (False,)
        out["prefilter_oracle"] = ("descriptor",) + p + (True,)
        out["random"] = ("random", p[0])
    return out


def _e4_rows(k, specs, labels_of):
    """Success rows of one pair: the exhaustive search and each filter and
    list. `labels_of(name)` gives the [(label, K)] of a filter."""
    rec = _JOB["records"][k]
    a, b = rec["a"], rec["b"]
    head = {"pair": k, "a": a, "b": b, "finger": corpus.finger_of(a)}
    rows = []
    for ei, e in enumerate(templates.EXTRACTORS):
        A, B = _JOB["images"][a][e]["all"], _JOB["images"][b][e]["all"]
        Aal, Bal = _JOB["images"][a][e]["align"], _JOB["images"][b][e]["align"]
        ma, mb = prefilter.align_map(_JOB["images"], a, e), prefilter.align_map(_JOB["images"], b,
                                                                                e)
        tol = _JOB["tol"][e]
        ex = alignment.search(Aal, Bal, *tol)
        ok, d = transforms.success(_JOB["images"], a, b, ex["T"], rec["transform"], tol[0])
        rows.append(dict(head, extractor=e, filter="exhaustive", list="all",
                         candidates=ex["hypotheses"], skipped=0, hypotheses=ex["hypotheses"],
                         n=ex["n"], success=ok, apart_px=d))
        key = [int(_JOB["seed"]), int(_JOB["e4_stream"]), int(k), int(ei)]
        for name, spec in specs.items():
            aa, ab = ranked(spec, A, B, rec["transform"], key)
            for label, K in labels_of(name):
                ci, cj, skipped = prefilter.candidates(aa, ab, K, ma, mb)
                out = prefilter.search(Aal, Bal, *tol, ci, cj)
                ok, d = transforms.success(_JOB["images"], a, b, out["T"], rec["transform"],
                                           tol[0])
                rows.append(dict(head, extractor=e, filter=name, list=label,
                                 candidates=len(ci) + skipped, skipped=skipped,
                                 hypotheses=out["hypotheses"], n=out["n"], success=ok,
                                 apart_px=d))
    return rows


def _e4_times(k, specs, labels_of, keep):
    rec = _JOB["records"][k]
    a, b = rec["a"], rec["b"]
    clock = time.perf_counter_ns
    for ei, e in enumerate(templates.EXTRACTORS):
        A, B = _JOB["images"][a][e]["all"], _JOB["images"][b][e]["all"]
        Aal, Bal = _JOB["images"][a][e]["align"], _JOB["images"][b][e]["align"]
        ma, mb = prefilter.align_map(_JOB["images"], a, e), prefilter.align_map(_JOB["images"], b,
                                                                                e)
        tol = _JOB["tol"][e]
        t0 = clock()
        alignment.search(Aal, Bal, *tol)
        t_ex = clock() - t0
        keep.append({"pair": k, "extractor": e, "filter": "exhaustive", "list": "all",
                     "filter_ns": 0, "verify_ns": t_ex, "total_ns": t_ex})
        key = [int(_JOB["seed"]), int(_JOB["e4_stream"]), int(k), int(ei)]
        for name, spec in specs.items():
            t0 = clock()
            aa, ab = ranked(spec, A, B, rec["transform"], key)
            t_f = clock() - t0
            for label, K in labels_of(name):
                t0 = clock()
                ci, cj, _ = prefilter.candidates(aa, ab, K, ma, mb)
                prefilter.search(Aal, Bal, *tol, ci, cj)
                t_v = clock() - t0
                keep.append({"pair": k, "extractor": e, "filter": name, "list": label,
                             "filter_ns": t_f, "verify_ns": t_v, "total_ns": t_f + t_v})


def _labels(k_list):
    return [(prefilter.k_label(K), K) for K in k_list]


def _e4_task(k):
    return _e4_rows(k, _JOB["specs"], lambda name: _labels(_JOB["k_list"]))


def timing(main, specs, labels_of, log):
    """Alone, in this process: one warm-up pair, then every main-set pair."""
    _e4_times(main[0], specs, labels_of, [])
    keep = []
    for n, k in enumerate(main):
        _e4_times(k, specs, labels_of, keep)
        if (n + 1) % 500 == 0:
            log("timing: %d of %d pairs" % (n + 1, len(main)))
    return keep


def medians(times):
    by = {}
    for r in times:
        by.setdefault((r["filter"], r["list"], r["extractor"]), []).append(r)
    out = {}
    for key, rs in by.items():
        v = {f: np.asarray([r[f] for r in rs], float) for f in ("filter_ns", "verify_ns",
                                                                 "total_ns")}
        out[key] = {f: {"median": float(np.median(x)), "q25": float(np.percentile(x, 25)),
                        "q75": float(np.percentile(x, 75))} for f, x in v.items()}
    return out


def success_cells(rows, fingers, idx):
    """Success of each filter, list and extractor, and against the
    exhaustive search, paired by pair."""
    by = {}
    for r in rows:
        by.setdefault((r["filter"], r["list"], r["extractor"]), []).append(r)
    for key in by:
        by[key].sort(key=lambda r: r["pair"])
    out = {}
    for (name, label, e), rs in by.items():
        v = np.array([1.0 if r["success"] else 0.0 for r in rs])
        cell = {"pairs": len(rs), "skipped": int(sum(r["skipped"] for r in rs)),
                "success": stats.interval(float(v.mean()), stats.boot_mean(v, stats.fid(rs,
                                                                                        fingers),
                                                                           len(fingers), idx))}
        if name != "exhaustive":
            cell["minus_exhaustive"] = stats.paired(rs, by[("exhaustive", "all", e)],
                                                    run1._success, fingers, idx)
        out[(name, label, e)] = cell
    return out, by


def pays_off(cells, med, name, label):
    """For both extractors: the interval of success minus the exhaustive
    success does not lie below 0, and the median total time is below the
    exhaustive one."""
    out = {}
    for e in templates.EXTRACTORS:
        d = cells[(name, label, e)]["minus_exhaustive"]
        t, x = med[(name, label, e)]["total_ns"]["median"], med[("exhaustive", "all", e)][
            "total_ns"]["median"]
        out[e] = {"minus_exhaustive": d, "total_ns": t, "exhaustive_ns": x,
                  "pays_off": bool(d["hi"] >= 0.0 and t < x)}
    return {"by_extractor": out, "pays_off": all(v["pays_off"] for v in out.values())}


# ------------------------------------------------------------ evaluation
def evaluate(data, S, pre, decl, tol, log):
    """The arms of step 1 on one subset at the settings S: the result, the
    E4 rows and the times."""
    stat = decl["statistics"]
    variants = [tuple(v) for v in decl["methods"]["variants"]]
    e0, images, fingers = data["e0"], data["images"], data["fingers"]
    idx = stats.draws(stat["seed"], stat["streams"]["bootstrap"], fingers)
    k_list = prefilter.k_values({"K": decl["step0"]["prefilter"]["K"]})
    with_gt = [k for k, r in enumerate(e0["pairs"]) if r.get("provenance")]
    main = data["main"]
    specs = filter_specs(S, pre)
    _JOB.clear()
    _JOB.update(records=e0["pairs"], lists=e0["true_pairs"], images=images, variants=variants,
                settings=S, impostors=data["impostors"], tol=tol, k_list=k_list,
                seed=stat["seed"], e4_stream=stat["streams"]["e4_random"], specs=specs)
    rows, imp_rows, e4_rows, drift, a3 = [], [], [], [], {}
    try:
        log("genuine pairs")
        for k, out in zip(with_gt, pool.run(with_gt, _genuine_task, SERIAL_VAR)):
            rows.extend(out["rows"])
            if e0["pairs"][k].get("main_set"):
                drift.append(out["drift"])
                for key, v in out["a3"].items():
                    a3.setdefault(key, []).extend(v)
        log("impostor pairs")
        for out in pool.run(list(range(len(data["impostors"]))), _impostor_task, SERIAL_VAR):
            imp_rows.extend(out)
        log("E4")
        for out in pool.run(main, _e4_task, SERIAL_VAR):
            e4_rows.extend(out)
        log("E4 timing pass")
        times = timing(main, specs, lambda name: _labels(k_list), log)
    finally:
        _JOB.clear()
    gate = {}
    for (e, region), v in sorted(a3.items()):
        med = float(np.median(v)) if v else None
        gate["%s, %s" % (e, region)] = {"median_deg": med, "values": len(v),
                                        "tolerance_deg": tol[e][1],
                                        "holds": med is not None and med < tol[e][1]}
    res = {"pairs": len(e0["pairs"]), "pairs_with_ground_truth": len(with_gt),
           "main_set": len(main), "impostor_pairs": len(data["impostors"]), "a3_gate": gate,
           "centroid_drift_px": {e: stats.summary([x[e] for x in drift])
                                 for e in templates.EXTRACTORS}}
    res["genuine"] = run1.genuine_tables(rows, fingers, idx)
    res["oracle_gain"] = run1.gains(rows, [method_of(*v) for v in variants] + ["baseline"],
                                    fingers, idx)
    res["versus"] = {
        "model_minus_baseline": run1.versus(rows, MODEL, False, "baseline", False, fingers, idx),
        "model_minus_baseline_with_oracle": run1.versus(rows, MODEL, True, "baseline", True,
                                                        fingers, idx)}
    res["holm"] = {"hit20": run1.holm_family(rows, variants, 20, fingers, idx),
                   "hit1": run1.holm_family(rows, variants, 1, fingers, idx)}
    res["impostors"] = run1.impostor_tables(rows, imp_rows, variants, fingers, idx)
    cells, by = success_cells(e4_rows, fingers, idx)
    res["e4"] = {"cells": [dict(filter=n, list=l, extractor=e, **c)
                           for (n, l, e), c in sorted(cells.items())],
                 "tuned_minus_baseline_K20": run1.e4_versus(by, "tuned", "baseline", "20",
                                                            fingers, idx)}
    res["comparisons"] = comparisons(res)
    med = medians(times)
    tm = {"cells": [dict(filter=n, list=l, extractor=e, **v)
                    for (n, l, e), v in sorted(med.items())]}
    if pre is not None:
        tm["prefilter_pays_off"] = pays_off(cells, med, "prefilter", prefilter.k_label(pre["K"]))
    return res, rows, imp_rows, e4_rows, times, tm


def comparisons(res):
    """Each comparison of [step1.comparisons], per extractor."""
    out = []
    for e in templates.EXTRACTORS:
        v = res["versus"]["model_minus_baseline"][e]
        for K in ("20", "1"):
            out.append(dict(name="model_minus_baseline hit@%s" % K, extractor=e, holm=False,
                            **{x: v[K][x] for x in ("mean", "lo", "hi")}))
        d = res["e4"]["tuned_minus_baseline_K20"][e]
        out.append(dict(name="model_minus_baseline E4 success at K = 20", extractor=e,
                        holm=False, **{x: d[x] for x in ("mean", "lo", "hi")}))
        d = res["impostors"]["p7"][e]["difference"]
        out.append(dict(name="separation model_minus_baseline", extractor=e, holm=False,
                        **{x: d[x] for x in ("mean", "lo", "hi")}))
    for c in res["oracle_gain"]:
        for K in ("20", "1"):
            g = c["main_set"][K]
            out.append(dict(name="oracle_gain %s hit@%s" % (c["method"], K),
                            extractor=c["extractor"], holm=False,
                            **{x: g[x] for x in ("mean", "lo", "hi")}))
    for K, fam in (("20", "hit20"), ("1", "hit1")):
        for c in res["holm"][fam]:
            out.append(dict(name="%s minus model hit@%s" % (c["method"], K),
                            extractor=c["extractor"], holm=True, rejected=c["rejected"],
                            **{x: c[x] for x in ("mean", "lo", "hi")}))
    return out


def direction(c):
    if c["lo"] is not None and c["lo"] > 0.0:
        return "above 0"
    if c["hi"] is not None and c["hi"] < 0.0:
        return "below 0"
    return "no prediction"


def predictions_from(comps_b):
    return {(c["name"], c["extractor"]): direction(c) for c in comps_b}


def check(preds, comps_a):
    """Each comparison: the predicted direction per extractor and whether it
    holds on DB1_A; a comparison holds when every predicted extractor holds."""
    out = {}
    for c in comps_a:
        want = preds[(c["name"], c["extractor"])]
        if want == "no prediction":
            ok = None
        elif c["holm"]:
            ok = bool(c["rejected"]) and ((c["mean"] > 0.0) == (want == "above 0"))
        else:
            ok = direction(c) == want
        cell = out.setdefault(c["name"], {"extractors": {}})
        cell["extractors"][c["extractor"]] = {"predicted": want, "holds": ok,
                                              "mean": c["mean"], "lo": c["lo"], "hi": c["hi"]}
    for cell in out.values():
        got = [v["holds"] for v in cell["extractors"].values() if v["holds"] is not None]
        cell["holds"] = None if not got else all(got)
    return out


def choose_prefilter(s_cells, s_med, sides, k_list, per_side):
    """[step0.prefilter]: the (side, K) with the highest success, mean of
    the two extractors, among those faster than the exhaustive search for
    both; a tie takes the smaller side, then the smaller K."""
    options = []
    for n_side, s in enumerate(sides):
        name = "side %s" % s
        for n_k, K in enumerate(k_list):
            label = prefilter.k_label(K)
            succ = float(np.mean([s_cells[(name, label, e)]["success"]["mean"]
                                  for e in templates.EXTRACTORS]))
            faster = all(s_med[(name, label, e)]["total_ns"]["median"]
                         < s_med[("exhaustive", "all", e)]["total_ns"]["median"]
                         for e in templates.EXTRACTORS)
            options.append({"side_px": s, "K": label, "success_mean_of_extractors": succ,
                            "faster": faster, "order": (n_side, n_k)})
    fast = [o for o in options if o["faster"]]
    pre = None
    if fast:
        top = max(o["success_mean_of_extractors"] for o in fast)
        o = sorted([o for o in fast if o["success_mean_of_extractors"] == top],
                   key=lambda o: o["order"])[0]
        cell = per_side[o["side_px"]]
        pre = {"side_px": o["side_px"], "K": None if o["K"] == "all" else int(o["K"]),
               "sigma1_factor": cell["setting"][1], "sigma2_deg": cell["setting"][2],
               "success_mean_of_extractors": o["success_mean_of_extractors"]}
    for o in options:
        o.pop("order")
    return pre, options


# ------------------------------------------------------------ step 0
def run_step0(repo_root, derived_root, log=print):
    started = time.time()
    decl, decl_ref = declarations.read(repo_root, DECLARATION)
    step0 = decl["step0"]
    sources = declarations.check_sources(decl, repo_root, derived_root, SOURCES)
    lev = declarations.read_source(decl, repo_root, derived_root, "levels_record")
    data = e2e3.load_subset(repo_root, derived_root, SUBSET_B, decl, log)
    e0, fingers = data["e0"], data["fingers"]
    tol = prefilter.gate_tolerances(decl, e0["record"], TOLERANCES[SUBSET_B])
    sd = e2e3.s_d(lev)
    stat = decl["statistics"]
    idx = stats.draws(stat["seed"], stat["streams"]["bootstrap"], fingers)
    variants = [tuple(v) for v in decl["methods"]["variants"]]
    vset, bset = variant_settings(step0, sd), baseline_settings(step0)
    main = data["main"]
    _JOB.clear()
    _JOB.update(records=e0["pairs"], lists=e0["true_pairs"], images=data["images"],
                variants=variants, step0=step0, variant_settings=vset,
                baseline_settings=bset)
    grid = []
    try:
        log("the grid: %d pairs, %d variant settings, %d baseline settings"
            % (len(main), len(vset), len(bset)))
        for out in pool.run(main, _grid_task, SERIAL_VAR):
            grid.extend(out)
    finally:
        _JOB.clear()

    log("the settings")
    vorder = [(s, f, s2) for s, f, _, s2 in vset]
    chosen, cells_all = {}, {}
    for region, angle in variants:
        m = method_of(region, angle)
        cells = grid_cells(grid, m, vorder, fingers, idx)
        best = first_best(cells)
        cells_all[m] = cells
        chosen[m] = {"setting": best["setting"], "hit20_mean_of_extractors":
                     best["hit20_mean_of_extractors"],
                     "edges": edges_of(step0, m, tuple(best["setting"]))}
    cells = grid_cells(grid, "baseline", bset, fingers, idx)
    best = first_best(cells)
    cells_all["baseline"] = cells
    chosen["baseline"] = {"setting": best["setting"],
                          "hit20_mean_of_extractors": best["hit20_mean_of_extractors"],
                          "edges": edges_of(step0, "baseline", tuple(best["setting"]))}
    same = {}
    for m, c in chosen.items():
        same.setdefault(json.dumps(c["setting"]), []).append(m)
    per_side = {}
    for c in cells_all[MODEL]:
        s = c["setting"][0]
        if s not in per_side or c["hit20_mean_of_extractors"] > per_side[s][
                "hit20_mean_of_extractors"]:
            per_side[s] = c

    log("the pre-filter on DB1_B")
    side_specs = {}
    for s in [side_key(x) for x in step0["square_side_px"]]:
        f, s2 = per_side[s]["setting"][1], per_side[s]["setting"][2]
        side_specs["side %s" % s] = ("descriptor", e2e3.side_value(s), f * sd, float(s2), False)
    k_list = prefilter.k_values({"K": step0["prefilter"]["K"]})
    _JOB.update(records=e0["pairs"], images=data["images"], tol=tol, seed=stat["seed"],
                e4_stream=stat["streams"]["e4_random"], specs=side_specs, k_list=k_list)
    side_rows = []
    try:
        for out in pool.run(main, _e4_task, SERIAL_VAR):
            side_rows.extend(out)
        side_times = timing(main, side_specs, lambda name: _labels(k_list), log)
    finally:
        _JOB.clear()
    s_cells, _ = success_cells(side_rows, fingers, idx)
    s_med = medians(side_times)
    pre, options = choose_prefilter(s_cells, s_med, [side_key(x) for x in
                                                     step0["square_side_px"]], k_list, per_side)

    log("the arms of step 1 on DB1_B")
    S = settings_from(chosen, sd)
    res_b, rows_b, imp_b, e4_b, times_b, tm_b = evaluate(data, S, pre, decl, tol, log)
    preds = predictions_from(res_b["comparisons"])
    e4_pred = ("pays off" if pre is not None and tm_b.get("prefilter_pays_off", {})
               .get("pays_off") else "no prediction")
    top = {m: sorted(c, key=lambda x: -x["hit20_mean_of_extractors"])[:5]
           for m, c in cells_all.items()}
    result = {"pairs": len(main), "grid_top5": top, "chosen": chosen, "same_setting": [v for v in same.values()
                                                                     if len(v) > 1],
              "per_side_model": {str(s): {"setting": c["setting"],
                                          "hit20_mean_of_extractors":
                                          c["hit20_mean_of_extractors"]}
                                 for s, c in per_side.items()},
              "prefilter_success": [dict(filter=n, list=l, extractor=e, **c)
                                    for (n, l, e), c in sorted(s_cells.items())],
              "evaluation_DB1_B": res_b,
              "predictions": [{"name": k[0], "extractor": k[1], "predicted": v}
                              for k, v in sorted(preds.items())],
              "s_d_px": sd, "stops": []}
    times = {"note": "measurements of the machine: a rerun reports them and does not compare "
                     "them", "cpu": runfiles.cpu_model(),
             "prefilter_options": options, "prefilter": pre, "e4_prediction": e4_pred,
             "prefilter_times": [dict(filter=n, list=l, extractor=e, **v)
                                 for (n, l, e), v in sorted(s_med.items())],
             "evaluation_DB1_B": tm_b}
    code, provisional = extraction.provenance()
    return _write(repo_root, derived_root, SUBSET_B, decl_ref, data, code, provisional
                  or lev["record"]["provisional"], sources, result, times,
                  {"grid.csv.gz": (GRID_FIELDS, grid),
                   "prefilter.csv.gz": (run1.E4_FIELDS, side_rows),
                   "genuine.csv.gz": (run1.GENUINE_FIELDS, rows_b),
                   "impostors.csv.gz": (run1.IMPOSTOR_FIELDS, imp_b),
                   "e4.csv.gz": (run1.E4_FIELDS, e4_b)},
                  {"prefilter_times.csv.gz": (run1.TIME_FIELDS, side_times),
                   "times.csv.gz": (run1.TIME_FIELDS, times_b)}, started, log, "step 0")


def settings_from(chosen, sd):
    S = {"s_d": sd}
    for m, c in chosen.items():
        S[m] = tuple(c["setting"])
    return S


# ------------------------------------------------------------ step 1
def committed_step0(repo_root, decl_ref, code, strict):
    d = os.path.join(repo_root, "runs")
    found = []
    for name in sorted(os.listdir(d)):
        if "-%s-tuned-" % SUBSET_B.replace("/", "_") not in name:
            continue
        path = os.path.join(d, name, "results.json")
        with open(path, encoding="utf-8") as fp:
            rec = json.load(fp)
        if rec["declaration"]["sha256"] == decl_ref["sha256"] and not rec["provisional"]:
            found.append((path, rec))
    if len(found) != 1:
        raise ValueError("step 1 needs one record of step 0 under this declaration, found %d"
                         % len(found))
    if strict and code["dirty"] is not False:
        raise ValueError("the tree is not clean: the record of step 0 cannot be shown committed")
    return found[0]


def run_step1(repo_root, derived_root, log=print):
    started = time.time()
    decl, decl_ref = declarations.read(repo_root, DECLARATION)
    code, provisional = extraction.provenance()
    path0, rec0 = committed_step0(repo_root, decl_ref, code, strict=True)
    sources = declarations.check_sources(decl, repo_root, derived_root, SOURCES)
    lev = declarations.read_source(decl, repo_root, derived_root, "levels_record")
    data = e2e3.load_subset(repo_root, derived_root, SUBSET_A, decl, log)
    tol = prefilter.gate_tolerances(decl, data["e0"]["record"], TOLERANCES[SUBSET_A])
    r0, t0 = rec0["result"], rec0["times"]
    S = settings_from(r0["chosen"], r0["s_d_px"])
    pre = t0["prefilter"]
    res, rows, imp, e4_rows, times, tm = evaluate(data, S, pre, decl, tol, log)
    preds = {(p["name"], p["extractor"]): p["predicted"] for p in r0["predictions"]}
    checked = check(preds, res["comparisons"])
    g = {(c["method"], c["oracle"], c["extractor"]): c for c in res["genuine"]}
    p1 = {e: g[(MODEL, False,
                e)]["main_set"]["hit_minus_chance"]["20"] for e in templates.EXTRACTORS}
    res["predictions"] = {"P1": {"cells": p1, "holds": all(stats.above(c) for c in p1.values())},
                          "comparisons": checked}
    stops = [] if all(x["holds"] for x in res["a3_gate"].values()) else [
        "the A3 gate of E1 fails"]
    res["stops"] = stops
    res["settings"] = r0["chosen"]
    if pre is not None and t0["e4_prediction"] == "pays off":
        tm["e4_prediction"] = {"predicted": "pays off",
                               "holds": tm["prefilter_pays_off"]["pays_off"]}
    else:
        tm["e4_prediction"] = {"predicted": "no prediction", "holds": None}
    tm["prefilter"] = pre
    tm["cpu"] = runfiles.cpu_model()
    tm["note"] = "measurements of the machine: a rerun reports them and does not compare them"
    step0 = {"path": os.path.relpath(path0, repo_root), "sha256": corpus.sha256_of(path0)}
    return _write(repo_root, derived_root, SUBSET_A, decl_ref, data, code, provisional
                  or lev["record"]["provisional"], sources, res, tm,
                  {"genuine.csv.gz": (run1.GENUINE_FIELDS, rows),
                   "impostors.csv.gz": (run1.IMPOSTOR_FIELDS, imp),
                   "e4.csv.gz": (run1.E4_FIELDS, e4_rows)},
                  {"times.csv.gz": (run1.TIME_FIELDS, times)}, started, log, "step 1",
                  step0=step0)


# ------------------------------------------------------------ outputs
def _write(repo_root, derived_root, subset, decl_ref, data, code, provisional, sources, result,
           times, files, time_files, started, log, kind, step0=None):
    code["modules"] = {m: corpus.sha256_of(os.path.join(repo_root, m)) for m in MODULES}
    code["descriptor_kernel"] = descriptor.info()
    code["prefilter_kernel"] = prefilter.info()
    code["serial_var"] = SERIAL_VAR
    provisional = (provisional or data["e0"]["record"]["record"]["provisional"]
                   or any(i["extraction_provisional"] for i in data["inputs"].values()))
    tag = subset.replace("/", "_")
    out = os.path.join(derived_root, "recs", "tuned", tag)
    partial = out + ".partial"
    os.makedirs(partial, exist_ok=True)
    result["files_sha256"] = {n: runfiles.write_csv_gz(os.path.join(partial, n), f, r)
                              for n, (f, r) in files.items()}
    times["files_sha256"] = {n: runfiles.write_csv_gz(os.path.join(partial, n), f, r)
                             for n, (f, r) in time_files.items()}
    record = {"record": {"kind": "E2E3-DB1A-tuned " + kind,
                         "created": datetime.date.today().isoformat(),
                         "provisional": provisional},
              "declaration": decl_ref, "dataset": data["dataset"],
              "manifests_verified_before_run": data["verified"], "inputs": data["inputs"],
              "code": code, "sources_sha256": sources, "step0": step0, "result": result,
              "times": times, "wall_seconds": time.time() - started}
    runfiles.write_json(os.path.join(partial, "record.json"), record)
    outcome = runfiles.settle(out, partial)
    tracked = write_tracked(repo_root, subset, record, kind)
    log("%s: %s" % (outcome, out))
    return outcome, out, record, tracked


def write_tracked(repo_root, subset, record, kind):
    code = record["code"]
    rid = "%s-%s-tuned-%s" % (datetime.date.today().strftime("%Y%m%d"),
                              subset.replace("/", "_"), code["revision"][:7])
    d = os.path.join(repo_root, "runs", rid)
    path = os.path.join(d, "results.json")
    res = dict(record["result"])
    tracked = {"run_id": rid, "dataset_id": subset, "set": record["dataset"]["set"],
               "protocol_id": "E2E3-DB1A-tuned %s" % kind,
               "declaration": record["declaration"], "metric_id": None,
               "statistics": "hit@K, chance and E4 success as the declarations define them; "
                             "the separation is auc@1 of MAN-metrics used as a statistic; not "
                             "registered metrics",
               "code_revision": code["revision"], "dirty": code["dirty"],
               "provisional": record["record"]["provisional"],
               "seed": 20261201, "n_genuine": res.get("main_set", res.get("pairs")),
               "n_impostor": res.get("impostor_pairs",
                                     res.get("evaluation_DB1_B", {}).get("impostor_pairs")),
               "tools": record["inputs"], "descriptor_kernel": code["descriptor_kernel"],
               "prefilter_kernel": code["prefilter_kernel"],
               "manifests_verified_before_run": record["manifests_verified_before_run"],
               "sources_sha256": record["sources_sha256"], "step0": record["step0"],
               "result": res, "times": record["times"], "wall_seconds": record["wall_seconds"]}
    if os.path.exists(path):
        return path + " (kept; not replaced)"
    os.makedirs(d, exist_ok=True)
    runfiles.write_json(path, tracked)
    return path
