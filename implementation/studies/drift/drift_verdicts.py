"""The verdicts of experiments/RECS7-part2-DB1A.toml on the declared Part 2
recording of one subset (`make drift-part2`). It reads the recorded files,
checks their sha256, and fits nothing. Each active prediction is judged on
its point estimate; a cluster bootstrap interval by finger is given beside
the means; the withdrawn ones are reported.

It applies, unchanged, the committed code of the decomposition
(`drift_decompose.one`), the collapse (`drift_collapse.margin`,
`binned`, `half_point`), Step 1 (`drift_step1.sides`, `overdispersion`,
`shortfall`, `disk_minus_square`, `direction_range`) and the checks
(`drift_checks.p12`, `p14`, the kappa formulas).

Conventions fixed here, before the data of P18 are read: Spearman of P18
is taken over every recorded true-pair row of the setting and extractor,
controlled and natural; the variant model replaces q by q~ = (mean m over
the wrong pairs) / (n_a - 1) in both W and the random part of T.

Outputs: `derived/recs/drift-verdicts/<subset>/` and
`runs/<date>-<subset>-drift-verdicts-<rev7>/results.json`.
"""
import datetime
import json
import math
import os
import time

import numpy as np

from implementation.common import corpus
from implementation.extraction import extraction
from implementation.studies.cascade import cascade
from implementation.studies.development import diagnosis
from implementation.studies.drift import drift
from implementation.studies.e1 import e1
from implementation.studies.e2e3 import e2e3
from implementation.common import matching, pool
from implementation.studies.drift import drift_checks as dk
from implementation.studies.drift import drift_collapse as dc
from implementation.studies.drift import drift_decompose as dd
from implementation.studies.drift import drift_step1 as s1
from implementation.common import e2e3_stats as st
from implementation.studies.ground_truth import ground_truth as gt

MODULE = "implementation/studies/drift/drift_verdicts.py"
SUBSETS = ("fvc2002/DB1_B", "fvc2002/DB1_A")
KIND = "drift-part2"
SERIAL_VAR = "DRIFT_VERDICTS_SERIAL"
MIN_BIN = 30
P1_D = (20.0, 30.0, 40.0, 60.0, 80.0)
P2_D = (40.0, 60.0, 80.0)
SQUARES = ("S1", "S3", "S4", "S5")
AXES = (0.0, 90.0, 180.0, 270.0)
DIAGONALS = (45.0, 135.0, 225.0, 315.0)
_JOB = {}


# ------------------------------------------------------------ inputs
def recording(repo_root, subset_id, decl_ref):
    """The one committed record of the declared Part 2 of the subset."""
    d = os.path.join(repo_root, "runs")
    tag = "-%s-%s-" % (subset_id.replace("/", "_"), KIND)
    found = [os.path.join("runs", n, "results.json") for n in sorted(os.listdir(d)) if tag in n]
    if len(found) != 1:
        raise ValueError("the verdicts need one record of %s for %s, found %d"
                         % (KIND, subset_id, len(found)))
    with open(os.path.join(repo_root, found[0]), encoding="utf-8") as fp:
        rec = json.load(fp)
    if rec["provisional"] or rec["dirty"]:
        raise ValueError("%s is provisional or from a dirty tree" % found[0])
    if rec["declaration"] != decl_ref:
        raise ValueError("%s was made under another declaration" % found[0])
    return found[0], rec


def read_files(repo_root, derived_root, subset_id, path, rec):
    tag = subset_id.replace("/", "_")
    d = os.path.join(derived_root, "recs", KIND, tag)
    sha = rec["result"]["files_sha256"]
    rows = cascade.read_csv(os.path.join(d, "comparisons.csv.gz"), sha["comparisons.csv.gz"])
    pairs = cascade.read_csv(os.path.join(d, "true_pairs.csv.gz"), sha["true_pairs.csv.gz"])
    return rows, pairs, {"record": path, "record_sha256": corpus.sha256_of(
        os.path.join(repo_root, path)), "files_sha256": sha}


# ------------------------------------------------------------ the model per row
def model_p(G, n_a, n_b, p_true, q):
    """(P_lo, P_hi) of the exact-count model with a given q, by the
    primitives of drift_decompose; None where it is not defined."""
    c = min(n_a - 1, n_b - 1)
    if G == 0 or q is None or c < 1 or (G >= 2 and p_true is None):
        return None, None
    t_pm, _ = dd.max_of(dd.cap(dd.true_base(G, n_a, p_true, q), c), G)
    N_w = n_a * n_b - G
    if N_w <= 0:
        return 1.0, 1.0
    _, w_F = dd.max_of(dd.cap(dd.wrong_base(n_a, q), c), N_w)
    return dd.p_pair(t_pm, w_F)


def per_row(r):
    one = dd.one(r)
    sd = s1.sides(r)
    G, n_a, n_b = int(r["G"]), int(r["n_a"]), int(r["n_b"])
    lam = s1._num(r["prand_mean"])
    tot = int(r["ptrue_total"])
    p_true = int(r["ptrue_inside"]) / tot if tot else None
    _, M = dc.margin(G, n_a, p_true, lam)
    m = s1._num(r["m_wrong_mean"])
    qv = None if m is None or n_a < 2 else min(1.0, max(0.0, m / (n_a - 1)))
    v_lo, v_hi = model_p(G, n_a, n_b, p_true, qv)
    return (one["P_lo"], one["P_hi"], M, sd["mw_obs"], sd["mw_mean"], sd["mw_pit"],
            sd["mt_obs"], sd["mt_mean"], sd["mt_pit"], v_lo, v_hi)


def _chunk_task(span):
    lo, hi = span
    return [per_row(r) for r in _JOB["rows"][lo:hi]]


def model_columns(rows, log):
    spans = [(q, min(q + 2000, len(rows))) for q in range(0, len(rows), 2000)]
    _JOB.clear()
    _JOB["rows"] = rows
    out = []
    try:
        for n, part in enumerate(pool.run(spans, _chunk_task, SERIAL_VAR)):
            out.extend(part)
            if (n + 1) % 100 == 0:
                log("model: %d of %d chunks" % (n + 1, len(spans)))
    finally:
        _JOB.clear()
    names = ("P_lo", "P_hi", "M", "mw_obs", "mw_mean", "mw_pit", "mt_obs", "mt_mean", "mt_pit",
             "Pv_lo", "Pv_hi")
    return {k: np.array([np.nan if x[q] is None else float(x[q]) for x in out])
            for q, k in enumerate(names)}


# ------------------------------------------------------------ columns
def columns(rows, fingers):
    pos = {f: q for q, f in enumerate(fingers)}

    def num(k):
        return np.array([np.nan if r[k] == "" else float(r[k]) for r in rows])
    col = {k: num(k) for k in ("d", "psi", "G", "true_a", "n_a", "n_b", "eps_wrong_pct",
                                "eps_wrong_px", "drift_px")}
    col["setting"] = np.array([r["setting"] for r in rows])
    col["extractor"] = np.array([r["extractor"] for r in rows])
    col["natural"] = np.array([r["natural"] == "True" for r in rows])
    col["pair"] = np.array([int(r["pair"]) for r in rows])
    col["f"] = np.array([pos[r["finger"]] for r in rows])
    col["hit1"] = np.array([r["rank"] == "1" for r in rows], float)
    col["hit20"] = np.array([r["rank"] != "" and int(r["rank"]) <= 20 for r in rows], float)
    col["over"] = np.array([np.nan if x is None else x for x in map(s1.overdispersion, rows)])
    col["short"] = np.array([np.nan if x is None else x for x in map(s1.shortfall, rows)])
    return col


def ci(v, f, nf, idx):
    ok = np.isfinite(v)
    if not ok.any():
        return {"mean": None, "lo": None, "hi": None, "n": 0}
    out = st.interval(float(v[ok].mean()), st.boot_mean(v[ok], f[ok], nf, idx))
    out["n"] = int(ok.sum())
    return out


def per_pair_ci(v, pair, f, nf, idx):
    """The mean over the comparisons of each pair, then over the pairs."""
    ok = np.isfinite(v)
    keys, inv = np.unique(pair[ok], return_inverse=True)
    s = np.bincount(inv, weights=v[ok])
    n = np.bincount(inv)
    fp = np.zeros(len(keys), int)
    fp[inv] = f[ok]
    return ci(s / n, fp, nf, idx)


# ------------------------------------------------------------ predictions
def _sel(col, **kw):
    m = np.ones(len(col["pair"]), bool)
    for k, v in kw.items():
        m &= (np.isin(col[k], v) if isinstance(v, (tuple, list)) else (col[k] == v))
    return m


def p1(col, nf, idx):
    out, ok = [], True
    ratio = np.where(col["true_a"] > 0, col["G"] / np.where(col["true_a"] > 0, col["true_a"], 1),
                     np.nan)
    for s in drift.SETTINGS:
        for e in gt.EXTRACTORS:
            for d in P1_D:
                m = _sel(col, setting=s[0], extractor=e, natural=False, d=d)
                c = per_pair_ci(ratio[m], col["pair"][m], col["f"][m], nf, idx)
                k = dk.formula(s[0], d)
                held = abs(c["mean"] - k) <= 0.03
                ok &= held
                out.append({"setting": s[0], "extractor": e, "d": d, "ratio": c, "kappa": k,
                            "deviation": c["mean"] - k, "held": bool(held)})
    return {"held": bool(ok), "cells": out}


def p2(col, nf, idx):
    out, ok = [], True
    ratio = np.where(col["true_a"] > 0, col["G"] / np.where(col["true_a"] > 0, col["true_a"], 1),
                     np.nan)
    for s in SQUARES:
        for e in gt.EXTRACTORS:
            for d in P2_D:
                for group, psis in (("axes", AXES), ("diagonals", DIAGONALS)):
                    m = _sel(col, setting=s, extractor=e, natural=False, d=d, psi=psis)
                    c = per_pair_ci(ratio[m], col["pair"][m], col["f"][m], nf, idx)
                    k = float(np.mean([dk.kappa_square(d, p) for p in psis]))
                    dev = c["mean"] - k
                    held = abs(dev) <= 0.03 if group == "axes" else dev > 0.0
                    ok &= held
                    out.append({"setting": s, "extractor": e, "d": d, "directions": group,
                                "ratio": c, "kappa": k, "deviation": dev, "held": bool(held)})
    return {"held": bool(ok), "cells": out}


def _curves(col):
    out = []
    for s in drift.SETTINGS:
        for natural in (False, True):
            for e in gt.EXTRACTORS:
                out.append(((s[0], natural, e), _sel(col, setting=s[0], natural=natural,
                                                     extractor=e)))
    return out


def _bins_of(x, edges):
    """The bin of each value: edges are increasing; the last bin is closed."""
    b = np.searchsorted(edges, x, side="right") - 1
    b = np.where(x == edges[-1], len(edges) - 2, b)
    return np.where(~np.isnan(x) & (b >= 0) & (b <= len(edges) - 2), b, -1)


def p4_p5(col, mc, nf, idx):
    pmid = (mc["P_lo"] + mc["P_hi"]) / 2.0
    edges = np.array(dd.P_EDGES)
    b = _bins_of(pmid, edges)
    bins, ok4, ok5 = [], True, True
    for q in range(len(edges) - 1):
        m = b == q
        cell = {"from": float(edges[q]), "to": float(edges[q + 1]), "comparisons": int(m.sum())}
        if m.sum() >= MIN_BIN:
            diff = ci(col["hit1"][m] - pmid[m], col["f"][m], nf, idx)
            cell.update(hit1=float(col["hit1"][m].mean()), P_mid=float(pmid[m].mean()),
                        P_lo=float(mc["P_lo"][m].mean()), P_hi=float(mc["P_hi"][m].mean()),
                        difference=diff)
            ok4 &= abs(diff["mean"]) <= 0.15
            if edges[q + 1] <= 0.8 + 1e-12:
                ok5 &= diff["mean"] > 0.0
        bins.append(cell)
    g0 = col["G"] == 0
    return ({"held": bool(ok4), "bins": bins},
            {"held": bool(ok5), "bins_below": [x for x in bins if x["to"] <= 0.8 + 1e-12]},
            {"G0": int(g0.sum()), "G0_hit1": int(col["hit1"][g0].sum())})


def _spread(col, x, edges, keep):
    b = _bins_of(x, np.array(edges))
    spreads = []
    for q in keep:
        ys = []
        for _, m in _curves(col):
            mm = m & (b == q)
            if mm.sum() >= MIN_BIN:
                ys.append(float(col["hit1"][mm].mean()))
        spreads.append(max(ys) - min(ys) if len(ys) >= 2 else None)
    v = [x for x in spreads if x is not None]
    return {"spreads": spreads, "mean": float(np.mean(v)) if v else None}


def p6(col, mc):
    pmid = (mc["P_lo"] + mc["P_hi"]) / 2.0
    sp_p = _spread(col, pmid, dd.P_EDGES, range(len(dd.P_EDGES) - 1))
    edges = dc.M_EDGES
    keep = [q for q in range(len(edges) - 1) if edges[q] >= 0.5 and edges[q + 1] <= 2.5]
    sp_m = _spread(col, mc["M"], edges, keep)
    return {"held": bool(sp_p["mean"] < sp_m["mean"]), "P_mid": sp_p, "M_0.5_to_2.5": sp_m}


def p7_p8(col, mc, nf, idx):
    c7, c8, ok7, ok8 = [], [], True, True
    for s in drift.SETTINGS:
        for e in gt.EXTRACTORS:
            mean = {}
            for d in (0.0, 80.0):
                m = _sel(col, setting=s[0], extractor=e, natural=False, d=d)
                mean[("true", d)] = ci(mc["mt_obs"][m], col["f"][m], nf, idx)
                mean[("wrong", d)] = ci(mc["mw_obs"][m], col["f"][m], nf, idx)
            fall = mean[("true", 0.0)]["mean"] - mean[("true", 80.0)]["mean"]
            change = mean[("wrong", 80.0)]["mean"] - mean[("wrong", 0.0)]["mean"]
            held = fall > abs(change)
            ok7 &= held
            c7.append({"setting": s[0], "extractor": e, "true_d0": mean[("true", 0.0)],
                       "true_d80": mean[("true", 80.0)], "wrong_d0": mean[("wrong", 0.0)],
                       "wrong_d80": mean[("wrong", 80.0)], "true_fall": fall,
                       "wrong_change": change, "held": bool(held)})
            if s[0] in ("S4", "S5"):
                m = _sel(col, setting=s[0], extractor=e, natural=False)
                for side in ("mt", "mw"):
                    both = m & np.isfinite(mc[side + "_obs"]) & np.isfinite(mc[side + "_mean"])
                    diff = ci(mc[side + "_obs"][both] - mc[side + "_mean"][both],
                              col["f"][both], nf, idx)
                    held = diff["mean"] > 0.0
                    ok8 &= held
                    c8.append({"setting": s[0], "extractor": e,
                               "side": "true" if side == "mt" else "wrong",
                               "observed": float(mc[side + "_obs"][both].mean()),
                               "predicted": float(mc[side + "_mean"][both].mean()),
                               "difference": diff, "held": bool(held)})
    return {"held": bool(ok7), "cells": c7}, {"held": bool(ok8), "cells": c8}


def p11_p16_p17(col, nf, idx):
    c11, c16, c17 = [], [], []
    ok11 = ok16 = ok17 = True
    for e in gt.EXTRACTORS:
        short, eps, over = {}, {}, {}
        for s in drift.SETTINGS:
            m = _sel(col, setting=s[0], extractor=e, natural=False)
            short[s[0]] = ci(col["short"][m], col["f"][m], nf, idx)
            eps[s[0]] = ci(col["eps_wrong_pct"][m], col["f"][m], nf, idx)
            over[s[0]] = ci(col["over"][m], col["f"][m], nf, idx)
            ok16 &= eps[s[0]]["mean"] < 0.5
        h11 = short["S1"]["mean"] > 0.0 and short["S1"]["mean"] > short["S4"]["mean"]
        h16 = all(eps[s]["mean"] < 0.5 for s in eps) and eps["S1"]["mean"] < eps["S5"]["mean"]
        h17 = max(over, key=lambda s: over[s]["mean"]) == "S5"
        ok11 &= h11
        ok16 &= h16
        ok17 &= h17
        c11.append({"extractor": e, "shortfall": short, "held": bool(h11)})
        c16.append({"extractor": e, "eps_percentile": eps, "held": bool(h16)})
        c17.append({"extractor": e, "overdispersion": over, "held": bool(h17)})
    return ({"held": bool(ok11), "cells": c11}, {"held": bool(ok16), "cells": c16},
            {"held": bool(ok17), "cells": c17})


def p13(col, mc):
    cells, ok = [], True
    edges = np.array(dc.M_EDGES)
    b = _bins_of(mc["M"], edges)
    for (s, natural, e), m in _curves(col):
        if natural:
            continue
        bins = []
        for q in range(len(edges) - 1):
            if edges[q] < 3.5:
                continue
            mm = m & (b == q)
            if mm.sum() >= MIN_BIN:
                h = float(col["hit1"][mm].mean())
                bins.append({"from": float(edges[q]), "to": None if math.isinf(edges[q + 1])
                             else float(edges[q + 1]), "comparisons": int(mm.sum()), "hit1": h})
                ok &= h >= 0.90
        cells.append({"setting": s, "extractor": e, "bins": bins,
                      "held": all(x["hit1"] >= 0.90 for x in bins)})
    return {"held": bool(ok), "cells": cells}


def p18(pairs):
    cells, ok = [], True
    for e in gt.EXTRACTORS:
        rho = {}
        for s in drift.STEP1D_SETTINGS:
            rs = [r for r in pairs if r["extractor"] == e and r["setting"] == s]
            rho[s] = {"rows": len(rs), "spearman": diagnosis.spearman(
                np.array([float(r["abs_delta_deg"]) for r in rs]),
                np.array([float(r["share"]) for r in rs]))}
        held = (rho["S5"]["spearman"] is not None and rho["S5"]["spearman"] < 0.0
                and rho["S1"]["spearman"] is not None
                and abs(rho["S1"]["spearman"]) < abs(rho["S5"]["spearman"]))
        ok &= held
        cells.append({"extractor": e, "rho": rho, "held": bool(held)})
    return {"held": bool(ok), "cells": cells}


def reported(rows, col, mc, nf, idx):
    out = {"P3_ranges": s1.direction_range(rows),
           "P9_eps_percentile_and_P10_overdispersion": "see P16 and P17"}
    curves = []
    for (s, natural, e), m in _curves(col):
        cell = {"setting": s, "natural": natural, "extractor": e, "comparisons": int(m.sum()),
                "mid_pit_wrong": ci(mc["mw_pit"][m], col["f"][m], nf, idx)["mean"],
                "mid_pit_true": ci(mc["mt_pit"][m], col["f"][m], nf, idx)["mean"],
                "eps_px_median": float(np.nanmedian(col["eps_wrong_px"][m]))
                if np.isfinite(col["eps_wrong_px"][m]).any() else None}
        sub = [{"M": None if not np.isfinite(x) else x, "hit1": bool(h)}
               for x, h in zip(mc["M"][m], col["hit1"][m])]
        cell["M_half"] = dc.half_point(dc.binned(sub, "M", dc.M_EDGES))
        if not natural:
            cell["by_d"] = []
            for d in drift.D_GRID:
                mm = m & (col["d"] == d)
                cell["by_d"].append({"d": d, "hit1": float(col["hit1"][mm].mean()),
                                     "hit20": float(col["hit20"][mm].mean()),
                                     "n_b_mean": float(col["n_b"][mm].mean())})
        curves.append(cell)
    out["curves"] = curves
    pv = (mc["Pv_lo"] + mc["Pv_hi"]) / 2.0
    edges = np.array(dd.P_EDGES)
    b = _bins_of(pv, edges)
    out["variant_q_tilde"] = [
        {"from": float(edges[q]), "to": float(edges[q + 1]), "comparisons": int((b == q).sum()),
         "hit1": float(col["hit1"][b == q].mean()) if (b == q).any() else None,
         "P_mid": float(pv[b == q].mean()) if (b == q).any() else None}
        for q in range(len(edges) - 1)]
    return out


# ------------------------------------------------------------ run
def run(repo_root, derived_root, subset_id, log=print):
    started = time.time()
    if subset_id not in SUBSETS:
        raise ValueError("the verdicts run on %s only" % ", ".join(SUBSETS))
    decl, decl_ref = e2e3.read_declaration(repo_root, True, drift.DECLARATION_7B)
    res = matching.resolve(repo_root, subset_id)
    log("verifying the manifests")
    verified = matching.verify_manifests_first(
        repo_root, os.path.dirname(os.path.dirname(res["subset_dir"])))
    path, rec = recording(repo_root, subset_id, decl_ref)
    rows, pairs, sources = read_files(repo_root, derived_root, subset_id, path, rec)
    log("%d comparisons and %d true-pair rows" % (len(rows), len(pairs)))
    fingers = sorted({r["finger"] for r in rows}, key=int)
    stat = decl["statistics"]
    idx = e1.draws(stat["seed"], stat["streams"]["bootstrap"], fingers)
    nf = len(fingers)
    col = columns(rows, fingers)
    mc = model_columns(rows, log)
    log("the verdicts")
    v = {"P1": p1(col, nf, idx), "P2": p2(col, nf, idx)}
    v["P4"], v["P5"], g0 = p4_p5(col, mc, nf, idx)
    v["P6"] = p6(col, mc)
    v["P7"], v["P8"] = p7_p8(col, mc, nf, idx)
    v["P11"], v["P16"], v["P17"] = p11_p16_p17(col, nf, idx)
    p12 = dk.p12(rows)
    v["P12"] = {"held": all(x["spearman_drift_m_a"] < 0 and all(
        b["ratio_at_least_formula"] for b in x["bins"]) for x in p12), "cells": p12}
    v["P13"] = p13(col, mc)
    p14 = dk.p14(rows)
    v["P14"] = {"held": all(x["S5_highest"] and x["S1_S2_lowest"] for x in p14), "cells": p14}
    p15 = s1.disk_minus_square(rows)
    v["P15"] = {"held": all(abs(x["S2_minus_S1"]) <= 0.05 for x in p15), "cells": p15}
    v["P18"] = p18(pairs)
    status = {k: decl["predictions"][k]["status"] for k in decl["predictions"]
              if k.startswith("P")}
    summary = {k: ("withdrawn" if status[k] == "withdrawn" else
                   ("held" if v[k]["held"] else "failed"))
               for k in sorted(status, key=lambda x: int(x[1:]))}
    result = {"label": "the verdicts of experiments/RECS7-part2-DB1A.toml on %s" % subset_id,
              "summary": summary, "verdicts": v, "G0": g0,
              "reported": reported(rows, col, mc, nf, idx),
              "conventions": {"P18": "Spearman over every recorded true-pair row of the setting "
                                     "and extractor, controlled and natural",
                              "variant": "q~ = mean m over the wrong pairs / (n_a - 1)",
                              "intervals": "cluster bootstrap by finger, %d draws" % len(idx)}}
    code, provisional = extraction.provenance()
    code["modules"] = {MODULE: corpus.sha256_of(os.path.join(repo_root, MODULE))}
    tag = subset_id.replace("/", "_")
    out = os.path.join(derived_root, "recs", "drift-verdicts", tag)
    partial = out + ".partial"
    os.makedirs(partial, exist_ok=True)
    record = {"record": {"kind": "drift verdicts", "created": datetime.date.today().isoformat(),
                         "provisional": bool(provisional)},
              "declaration": decl_ref, "code": code, "sources": sources,
              "manifests_verified_before_run": verified, "result": result,
              "wall_seconds": time.time() - started}
    gt._dump(os.path.join(partial, "record.json"), record)
    outcome = e1.settle(out, partial)
    rid = "%s-%s-drift-verdicts-%s" % (datetime.date.today().strftime("%Y%m%d"), tag,
                                       code["revision"][:7])
    d = os.path.join(repo_root, "runs", rid)
    tracked_path = os.path.join(d, "results.json")
    tracked = {"run_id": rid, "dataset_id": subset_id, "set": rec["set"],
               "protocol_id": "RECS7-part2-DB1A: the verdicts", "declaration": decl_ref,
               "metric_id": None, "statistics": "means, shares and Spearman with cluster "
                                                "intervals by finger; not a registered metric",
               "code_revision": code["revision"], "dirty": code["dirty"],
               "provisional": bool(provisional), "seed": stat["seed"],
               "n_genuine": rec["n_genuine"], "n_impostor": 0, "tools": rec["tools"],
               "manifests_verified_before_run": verified, "sources": sources,
               "result": result, "wall_seconds": record["wall_seconds"]}
    if os.path.exists(tracked_path):
        tracked_path += " (kept; not replaced)"
    else:
        os.makedirs(d, exist_ok=True)
        gt._dump(tracked_path, tracked)
    log("%s: %s" % (outcome, out))
    return outcome, out, record, tracked_path
