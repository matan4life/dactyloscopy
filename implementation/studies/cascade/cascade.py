"""The cascade of `experiments/CASCADE-DB1A.toml`: the descriptor as a
pre-filter with a fallback to the exhaustive search, computed from the E4
outputs that the two runs on fvc2002/DB1_A recorded.

Stage 1 is the E4 search over the top K candidates of a filter; its kept
transform has n matches. A pair is accepted when n >= k_min of the E0 run.
Otherwise the exhaustive search of the same pair and run is the answer. The
time of a pair is the filter plus the verification, plus the exhaustive time
when the pair falls back. Each part is the time E4 recorded for that pair.

Step 1 of the declaration is `assemble`: it stops and lists what is missing.
Nothing of E4 is computed again. The one new computation reads the images:
the ridge period of the overlap zone at the ground-truth transform, by
`gt_pilot.Pair` as in point 4 of `gt_diagnose`, for the false accepts only.

Outputs: `derived/recs/cascade/<subset>/`; on fvc2002/DB1_A also
`runs/<date>-<subset>-cascade-<rev7>/results.json`. On fvc2002/DB1_B the run
checks the code only and writes no tracked file.
"""
import collections
import csv
import datetime
import gzip
import hashlib
import io
import os
import time

import numpy as np

from implementation.common import corpus, pool
from implementation.extraction import extraction
from implementation.studies.e1 import e1
from implementation.studies.e2e3 import e2e3, e4
from implementation.common import e2e3_stats as st
from implementation.studies.ground_truth import ground_truth as gt

DECLARATION = "experiments/CASCADE-DB1A.toml"
MODULE = "implementation/studies/cascade/cascade.py"
SERIAL_VAR = "CASCADE_SERIAL"
TRACKED = "fvc2002/DB1_A"
# run -> (its key in [sources], the directory of its E4 files under derived/recs)
RUNS = {"fvc2002/DB1_A": {"run1": ("run1_DB1_A", "e2e3"), "run2": ("run2_DB1_A", "tuned")},
        "fvc2002/DB1_B": {"run1": ("run1_DB1_B", "e2e3-check"),
                          "run2": ("run2_DB1_B", "tuned")}}
# the name in [filters] -> (its run, its name in the E4 output); the order of the report
FILTERS = (("manuscript", "run1", "published"), ("prefilter", "run2", "prefilter"),
           ("baseline", "run1", "baseline"), ("random", "run1", "random"))
ONE_RIDGE = (0.75, 1.25)     # [measures] one_ridge: the bin of the E0 diagnostic
C2_SHARE = 0.001             # [predictions] C2
C3_SHARE = 0.5               # [predictions] C3: more than half
ROW_FIELDS = ("pair", "a", "b", "finger", "extractor", "filter", "list", "n",
              "stage1_success", "apart_px", "exhaustive_success", "filter_ns", "verify_ns",
              "exhaustive_ns", "accepted", "final_success", "total_ns", "period_px")
_JOB = {}


def read_declaration(repo_root, approved=True):
    return e2e3.read_declaration(repo_root, approved, DECLARATION)


def k_labels(decl):
    return [e4.k_label(None if K == "all" else K) for K in decl["filters"]["K"]]


# ------------------------------------------------------------ sources
def k_min_levels(decl, e0_record, subset_id):
    """{level: {extractor: k_min}} for the main alpha and the sensitivity
    levels of [cascade], each checked against the grid of the E0 record at
    its k. Returns the levels and the name of the main one."""
    tag = subset_id.split("/")[1]
    res = e0_record["result"]
    main = "alpha %g" % res["alpha"]
    want = {main: decl["cascade"]["k_min_" + tag]}
    want.update(decl["cascade"]["sensitivity_" + tag])
    out = {}
    for level, values in want.items():
        key = "k=%g %s" % (res["k"], level.replace(" ", "="))
        got = {e: int(res["grid"][key]["k_min"][e]) for e in gt.EXTRACTORS}
        if got != {e: int(values[e]) for e in gt.EXTRACTORS}:
            raise ValueError("k_min at %s: the E0 record says %s, the declaration %s"
                             % (key, got, values))
        out[level] = got
    return out, main


def read_csv(path, sha256):
    """The rows of a csv.gz whose content digests to `sha256`."""
    with gzip.open(path, "rb") as fp:
        raw = fp.read()
    got = hashlib.sha256(raw).hexdigest()
    if got != sha256:
        raise ValueError("%s: the content digests to %s, its record says %s"
                         % (path, got, sha256))
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8"))))


def file_digests(record):
    """The sha256 of e4.csv.gz and times.csv.gz that a run record names."""
    times = record["times"]
    t = times["file_sha256"] if "file_sha256" in times else times["files_sha256"]["times.csv.gz"]
    return record["result"]["files_sha256"]["e4.csv.gz"], t


def load_runs(decl, repo_root, derived_root, subset_id):
    tag = subset_id.replace("/", "_")
    out = {}
    for run, (name, kind) in RUNS[subset_id].items():
        record = e2e3.read_source(decl, repo_root, derived_root, name)
        e4_sha, t_sha = file_digests(record)
        d = os.path.join(derived_root, "recs", kind, tag)
        out[run] = {"e4": read_csv(os.path.join(d, "e4.csv.gz"), e4_sha),
                    "times": read_csv(os.path.join(d, "times.csv.gz"), t_sha),
                    "provisional": bool(record.get("provisional")
                                        or record.get("record", {}).get("provisional"))}
    return out


# ------------------------------------------------------------ step 1
def _index(rows, what):
    out = {}
    for r in rows:
        key = (r["filter"], r["list"], r["extractor"], int(r["pair"]))
        if key in out:
            raise ValueError("%s: two rows for %s" % (what, key))
        out[key] = r
    return out


def _complete(r, t):
    return (r is not None and t is not None and r["n"] != ""
            and r["success"] in ("True", "False")
            and all(t[f] != "" for f in ("filter_ns", "verify_ns", "total_ns")))


def _apart(v):
    return None if v in ("", None) else float(v)


def assemble(runs, pairs, main, labels):
    """Step 1: for each main-set pair, extractor, filter and K, the stage-1
    row, the exhaustive row of its run and the three times. Raises with the
    list of what is missing, and when the exhaustive success of the two runs
    differs for a pair."""
    e4i = {run: _index(v["e4"], run + " e4") for run, v in runs.items()}
    ti = {run: _index(v["times"], run + " times") for run, v in runs.items()}
    missing = collections.Counter()
    rows = []
    for k in main:
        a, b = pairs[k]["a"], pairs[k]["b"]
        for e in gt.EXTRACTORS:
            ex = {}
            for run in runs:
                key = ("exhaustive", "all", e, k)
                x, tx = e4i[run].get(key), ti[run].get(key)
                if not _complete(x, tx):
                    missing[(run, "exhaustive", "all", e)] += 1
                    continue
                if (x["a"], x["b"]) != (a, b):
                    raise ValueError("%s: E4 row of pair %d is %s, %s" % (run, k, x["a"], x["b"]))
                ex[run] = (x, tx)
            if len(ex) == len(runs) and len({v[0]["success"] for v in ex.values()}) > 1:
                raise ValueError("pair %d, %s: the exhaustive success of the two runs differs"
                                 % (k, e))
            for name, run, filt in FILTERS:
                for label in labels:
                    key = (filt, label, e, k)
                    r, t = e4i[run].get(key), ti[run].get(key)
                    if not _complete(r, t) or run not in ex:
                        missing[(run, filt, label, e)] += 1
                        continue
                    x, tx = ex[run]
                    rows.append({"pair": k, "a": a, "b": b, "finger": r["finger"],
                                 "extractor": e, "filter": name, "list": label,
                                 "n": int(r["n"]), "stage1_success": r["success"] == "True",
                                 "apart_px": _apart(r["apart_px"]),
                                 "exhaustive_success": x["success"] == "True",
                                 "filter_ns": int(t["filter_ns"]),
                                 "verify_ns": int(t["verify_ns"]),
                                 "exhaustive_ns": int(tx["total_ns"])})
    if missing:
        lines = ["%s %s K=%s %s: %d pairs" % (k + (v,)) for k, v in sorted(missing.items())]
        raise ValueError("step 1: the E4 outputs lack rows:\n  " + "\n  ".join(lines))
    return rows


# ------------------------------------------------------------ the cascade
def outcome(row, k_min):
    """(accepted, final success, false accept, total time) of one row."""
    acc = row["n"] >= k_min
    final = row["stage1_success"] if acc else row["exhaustive_success"]
    t = row["filter_ns"] + row["verify_ns"] + (0 if acc else row["exhaustive_ns"])
    return acc, final, acc and not row["stage1_success"], t


def false_accept_pairs(rows, levels):
    """The pairs that are a false accept in some cell at some level."""
    out = set()
    for r in rows:
        for km in levels.values():
            if outcome(r, km[r["extractor"]])[2]:
                out.add(r["pair"])
    return sorted(out)


def about_one_ridge(apart_px, period_px):
    """apart / period in [0.75, 1.25); a false accept without a period is
    not about one ridge period."""
    if apart_px is None or not period_px:
        return False
    return ONE_RIDGE[0] <= apart_px / period_px < ONE_RIDGE[1]


def _q(v):
    v = np.asarray(v, float)
    return {"mean": float(v.mean()), "median": float(np.median(v))}


def cells(rows, levels, periods, fingers, idx):
    """One cell per filter, K, extractor and level, in the order of rows."""
    by = {}
    for r in rows:
        by.setdefault((r["filter"], r["list"], r["extractor"]), []).append(r)
    out = []
    for (name, label, e), rs in by.items():
        f = st.fid(rs, fingers)
        ex_s = np.array([r["exhaustive_success"] for r in rs], float)
        ex_t = np.array([r["exhaustive_ns"] for r in rs], float)
        stage = np.array([r["filter_ns"] + r["verify_ns"] for r in rs], float)
        for level, km in levels.items():
            res = [outcome(r, km[e]) for r in rs]
            acc = np.array([x[0] for x in res], bool)
            final = np.array([x[1] for x in res], float)
            t = np.array([x[3] for x in res], float)
            fa = [r for r, x in zip(rs, res) if x[2]]
            ridge = [about_one_ridge(r["apart_px"], periods.get(r["pair"])) for r in fa]
            d = final - ex_s
            boot = st.boot_mean(d, f, len(fingers), idx)
            minus = dict(st.interval(float(d.mean()), boot), p=st.p_value(float(d.mean()), boot))
            saving = float(ex_t.mean() - t.mean())
            extra = float(stage.mean())
            out.append({
                "filter": name, "list": label, "extractor": e, "level": level,
                "k_min": km[e], "pairs": len(rs),
                "success": st.interval(float(final.mean()),
                                       st.boot_mean(final, f, len(fingers), idx)),
                "minus_exhaustive": minus,
                "accepted": float(acc.mean()), "fallback": float(1.0 - acc.mean()),
                "false_accepts": {"count": len(fa), "share": len(fa) / len(rs)},
                "one_ridge": {"count": int(sum(ridge)),
                              "share_of_false_accepts": sum(ridge) / len(fa) if fa else None,
                              "without_period": sum(not periods.get(r["pair"]) for r in fa)},
                "time_ns": _q(t), "exhaustive_ns": _q(ex_t),
                "speed_up": float(ex_t.mean() / t.mean()),
                "break_even": {"extra_ns": extra, "saving_ns": saving,
                               "p_star": extra / (extra + saving) if saving > 0 else None},
                "pays_off": bool(minus["hi"] >= 0.0 and t.mean() < ex_t.mean())})
    return out


def exhaustive_cells(rows, fingers, idx):
    """The exhaustive search of each run and extractor, over the main set."""
    run_of = {name: run for name, run, _ in FILTERS}
    seen, out = set(), []
    for r in rows:
        seen.add((run_of[r["filter"]], r["extractor"]))
    for run, e in sorted(seen):
        name = next(n for n, r_, _ in FILTERS if r_ == run)
        rs = [r for r in rows if r["filter"] == name and r["extractor"] == e
              and r["list"] == rows[0]["list"]]
        s = np.array([r["exhaustive_success"] for r in rs], float)
        out.append({"run": run, "extractor": e, "pairs": len(rs),
                    "success": st.interval(float(s.mean()),
                                           st.boot_mean(s, st.fid(rs, fingers), len(fingers),
                                                        idx)),
                    "time_ns": _q([r["exhaustive_ns"] for r in rs])})
    return out


def payoff_list(cs, main):
    """The (filter, K) that pay off for both extractors at the main level."""
    by = {}
    for c in cs:
        if c["level"] == main:
            by.setdefault((c["filter"], c["list"]), []).append(c["pays_off"])
    return [list(k) for k, v in by.items() if len(v) == len(gt.EXTRACTORS) and all(v)]


def _both(per):
    vals = [v["holds"] for v in per.values()]
    holds = False if False in vals else (True if all(v is True for v in vals) else None)
    return {"extractors": per, "holds": holds}


def predictions(cs, main):
    """C1 to C4 of the declaration at the main level."""
    c = {(x["filter"], x["list"], x["extractor"]): x for x in cs if x["level"] == main}

    def m(e):
        return c[("manuscript", "20", e)]

    x = m("mindtct")
    out = {"C1": {"extractors": {"mindtct": {
        "mean_ns": x["time_ns"]["mean"], "exhaustive_mean_ns": x["exhaustive_ns"]["mean"],
        "holds": x["time_ns"]["mean"] < x["exhaustive_ns"]["mean"]}}}}
    out["C1"]["holds"] = out["C1"]["extractors"]["mindtct"]["holds"]
    out["C2"] = _both({e: {"share": m(e)["false_accepts"]["share"],
                           "holds": m(e)["false_accepts"]["share"] > C2_SHARE}
                       for e in gt.EXTRACTORS})
    per = {}
    for e in gt.EXTRACTORS:
        fa, one = m(e)["false_accepts"]["count"], m(e)["one_ridge"]
        per[e] = {"false_accepts": fa, "about_one_ridge": one["count"],
                  "share": one["share_of_false_accepts"],
                  "holds": None if not fa else one["share_of_false_accepts"] > C3_SHARE}
    out["C3"] = _both(per)
    out["C4"] = _both({e: {"manuscript_mean_ns": m(e)["time_ns"]["mean"],
                           "baseline_mean_ns": c[("baseline", "20", e)]["time_ns"]["mean"],
                           "holds": m(e)["time_ns"]["mean"]
                           >= c[("baseline", "20", e)]["time_ns"]["mean"]}
                       for e in gt.EXTRACTORS})
    return out


# ------------------------------------------------------------ ridge period
def _period_task(k):
    from implementation.studies.ground_truth import gt_pilot as gp
    rec = _JOB["pairs"][k]
    p = gp.Pair(_JOB["gray"], _JOB["images"], rec["a"], rec["b"], tuple(rec["transform"]))
    return k, (float(p.period) if p.ok else None)


def ridge_periods(ks, pairs, images, subset_dir):
    """{pair: the ridge period of its overlap zone at the ground-truth
    transform, or None}, as point 4 of the E0 diagnostic."""
    from PIL import Image
    names = sorted({pairs[k][s] for k in ks for s in ("a", "b")})
    gray = {n: np.asarray(Image.open(os.path.join(subset_dir, n)).convert("L"), np.float64)
            for n in names}
    _JOB.clear()
    _JOB.update(pairs=pairs, images=images, gray=gray)
    try:
        return dict(pool.run(list(ks), _period_task, SERIAL_VAR))
    finally:
        _JOB.clear()


# ------------------------------------------------------------ figure
COLOURS = {"manuscript": "#257de0", "prefilter": "#f47230", "baseline": "#00b894",
           "random": "#f2a600"}   # the reference categorical palette, slots 1 to 4


def figure(cs, ex, main, title):
    """An SVG: final success against mean time per pair, one panel per
    extractor, one point per (filter, K) at the main level; the exhaustive
    search of each run is a cross."""
    W, H, L, R, T, B, gap = 920, 420, 64, 16, 64, 48, 56
    pw = (W - L - R - gap) / 2.0
    ph = H - T - B
    main_cs = [c for c in cs if c["level"] == main]
    xs = [c["time_ns"]["mean"] / 1e6 for c in main_cs] + [x["time_ns"]["mean"] / 1e6 for x in ex]
    ys = [c["success"]["mean"] for c in main_cs] + [x["success"]["mean"] for x in ex]
    x1 = max(xs) * 1.08
    y0, y1 = min(ys), max(ys)
    pad = max((y1 - y0) * 0.08, 0.005)
    y0, y1 = y0 - pad, min(1.0, y1 + pad)
    out = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
           'font-family="sans-serif" font-size="12">' % (W, H),
           '<rect width="%d" height="%d" fill="#ffffff"/>' % (W, H),
           '<text x="%d" y="20" font-size="14" fill="#191919">%s</text>' % (L, title)]
    lx = L
    for name, colour in COLOURS.items():
        out.append('<circle cx="%.1f" cy="40" r="4" fill="%s"/>' % (lx + 4, colour))
        out.append('<text x="%.1f" y="44" fill="#191919">%s</text>' % (lx + 12, name))
        lx += 24 + 8 * len(name)
    out.append('<text x="%.1f" y="44" fill="#191919">&#215; exhaustive</text>' % (lx + 4))
    for p, e in enumerate(gt.EXTRACTORS):
        ox = L + p * (pw + gap)

        def X(v):
            return ox + v / x1 * pw

        def Y(v):
            return T + (y1 - v) / (y1 - y0) * ph
        out.append('<text x="%.1f" y="%d" fill="#666666">%s</text>' % (ox, T - 6, e))
        for q in range(5):
            yv = y0 + (y1 - y0) * q / 4.0
            out.append('<line x1="%.1f" x2="%.1f" y1="%.1f" y2="%.1f" stroke="#e7e7e7"/>'
                       % (ox, ox + pw, Y(yv), Y(yv)))
            out.append('<text x="%.1f" y="%.1f" text-anchor="end" fill="#666666">%.3f</text>'
                       % (ox - 4, Y(yv) + 4, yv))
            xv = x1 * q / 4.0
            out.append('<text x="%.1f" y="%d" text-anchor="middle" fill="#666666">%.1f</text>'
                       % (X(xv), T + ph + 16, xv))
        out.append('<text x="%.1f" y="%d" text-anchor="middle" fill="#666666">'
                   'mean time per pair, ms</text>' % (ox + pw / 2.0, T + ph + 34))
        for name, colour in COLOURS.items():
            pts = [c for c in main_cs if c["filter"] == name and c["extractor"] == e]
            if not pts:
                continue
            path = " ".join("%.1f,%.1f" % (X(c["time_ns"]["mean"] / 1e6), Y(c["success"]["mean"]))
                            for c in pts)
            out.append('<polyline points="%s" fill="none" stroke="%s" stroke-width="2"/>'
                       % (path, colour))
            for c in pts:
                cx, cy = X(c["time_ns"]["mean"] / 1e6), Y(c["success"]["mean"])
                out.append('<circle cx="%.1f" cy="%.1f" r="4" fill="%s" stroke="#ffffff" '
                           'stroke-width="2"><title>%s, K = %s: success %.4f, %.2f ms</title>'
                           '</circle>' % (cx, cy, colour, name, c["list"],
                                          c["success"]["mean"], c["time_ns"]["mean"] / 1e6))
            for c in (pts[0], pts[-1]):
                out.append('<text x="%.1f" y="%.1f" font-size="10" fill="#666666">K %s</text>'
                           % (X(c["time_ns"]["mean"] / 1e6) + 6, Y(c["success"]["mean"]) - 6,
                              c["list"]))
        for x in ex:
            if x["extractor"] != e:
                continue
            cx, cy = X(x["time_ns"]["mean"] / 1e6), Y(x["success"]["mean"])
            out.append('<path d="M%.1f %.1fl10 10m0 -10l-10 10" stroke="#191919" '
                       'stroke-width="2"><title>exhaustive, %s: success %.4f, %.2f ms</title>'
                       '</path>' % (cx - 5, cy - 5, x["run"], x["success"]["mean"],
                                    x["time_ns"]["mean"] / 1e6))
            out.append('<text x="%.1f" y="%.1f" font-size="10" fill="#191919">%s</text>'
                       % (cx + 8, cy + 14, x["run"]))
    out.append("</svg>")
    return "\n".join(out) + "\n"


# ------------------------------------------------------------ run
def run(repo_root, derived_root, subset_id, log=print):
    started = time.time()
    if subset_id not in RUNS:
        raise ValueError("the cascade runs on %s only" % ", ".join(RUNS))
    decl, decl_ref = read_declaration(repo_root)
    names = [name for name, _ in RUNS[subset_id].values()]
    sources = e2e3.check_sources(decl, repo_root, derived_root, names)
    code, provisional = extraction.provenance()
    strict = subset_id == TRACKED
    if strict and code["dirty"] is not False:
        raise ValueError("the cascade on %s runs from a clean tree" % subset_id)
    data = e2e3.load_subset(repo_root, derived_root, subset_id, decl, log)
    fingers = data["fingers"]
    stat = decl["statistics"]
    idx = e1.draws(stat["seed"], stat["streams"]["bootstrap"], fingers)
    levels, main = k_min_levels(decl, data["e0"]["record"], subset_id)

    log("step 1: the E4 outputs")
    runs = load_runs(decl, repo_root, derived_root, subset_id)
    rows = assemble(runs, data["e0"]["pairs"], data["main"], k_labels(decl))
    log("step 1: %d rows, nothing missing" % len(rows))

    ks = false_accept_pairs(rows, levels)
    log("the ridge period of %d pairs with a false accept" % len(ks))
    periods = ridge_periods(ks, data["e0"]["pairs"], data["images"], data["res"]["subset_dir"])
    log("the cells")
    cs = cells(rows, levels, periods, fingers, idx)
    ex = exhaustive_cells(rows, fingers, idx)
    result = {"label": ("the cascade from the recorded E4 outputs"
                        + ("" if strict else "; a check of the code, no decision")),
              "k_min": levels, "main_level": main,
              "periods": {"pairs": len(ks), "without_period": sum(v is None for v in
                                                                  periods.values())},
              "exhaustive": ex, "cells": cs, "pays_off": payoff_list(cs, main),
              "predictions": predictions(cs, main)}

    code["modules"] = {m: corpus.sha256_of(os.path.join(repo_root, m)) for m in (MODULE,)}
    provisional = bool(provisional or data["e0"]["record"]["record"]["provisional"]
                       or any(v["provisional"] for v in runs.values()))
    tag = subset_id.replace("/", "_")
    out = os.path.join(derived_root, "recs", "cascade", tag)
    partial = out + ".partial"
    os.makedirs(partial, exist_ok=True)
    flat = []
    for r in rows:
        acc, final, _, t = outcome(r, levels[main][r["extractor"]])
        flat.append(dict(r, accepted=acc, final_success=final, total_ns=t,
                         period_px=periods.get(r["pair"])))
    svg = figure(cs, ex, main, "%s: the cascade, k_min at %s" % (subset_id, main))
    with open(os.path.join(partial, "figure.svg"), "w", encoding="utf-8", newline="\n") as fp:
        fp.write(svg)
    result["files_sha256"] = {
        "rows.csv.gz": e1._csv_gz(os.path.join(partial, "rows.csv.gz"), ROW_FIELDS, flat),
        "figure.svg": hashlib.sha256(svg.encode("utf-8")).hexdigest()}
    record = {"record": {"kind": "cascade" if strict else "cascade, check of the code",
                         "created": datetime.date.today().isoformat(),
                         "provisional": provisional},
              "declaration": decl_ref, "dataset": data["dataset"],
              "manifests_verified_before_run": data["verified"], "inputs": data["inputs"],
              "code": code, "sources_sha256": sources, "result": result,
              "wall_seconds": time.time() - started}
    gt._dump(os.path.join(partial, "record.json"), record)
    outcome_ = e1.settle(out, partial)
    path = None
    if strict:
        rid = "%s-%s-cascade-%s" % (datetime.date.today().strftime("%Y%m%d"), tag,
                                    code["revision"][:7])
        d = os.path.join(repo_root, "runs", rid)
        path = os.path.join(d, "results.json")
        tracked = {"run_id": rid, "dataset_id": subset_id, "set": record["dataset"]["set"],
                   "protocol_id": "CASCADE-DB1A: the cascade from the recorded E4 outputs",
                   "declaration": decl_ref, "metric_id": None,
                   "statistics": "the success of E4 and the recorded times; not a registered metric",
                   "code_revision": code["revision"], "dirty": code["dirty"],
                   "provisional": provisional, "seed": stat["seed"],
                   "n_genuine": len(data["main"]), "n_impostor": 0, "tools": data["inputs"],
                   "manifests_verified_before_run": data["verified"],
                   "sources_sha256": sources, "result": result,
                   "wall_seconds": record["wall_seconds"]}
        if os.path.exists(path):
            path += " (kept; not replaced)"
        else:
            os.makedirs(d, exist_ok=True)
            gt._dump(path, tracked)
    log("%s: %s" % (outcome_, out))
    return outcome_, out, record, path
