"""The decomposition of the model of link 3 of the drift theory into its two
halves, after the result, on fvc2002/DB1_B. It reads the per-comparison file
of the controlled displacement run, checks its sha256, and fits nothing. It
has no declaration.

For each comparison, with c = min(n_a - 1, n_b - 1), q = 1 - exp(-p_rand),
p_true = ptrue_inside / ptrue_total:
1. The wrong side. Observed: m_w = R_wrong x c, the count of the best wrong
   anchor pair. Predicted: the maximum of N_w = n_a n_b - G independent
   Bin(n_a - 1, q).
2. The true side. Observed: m_t = R_true x c. Predicted: the maximum of G
   independent Bin(G - 1, p_true) + Bin(n_a - G, q).
3. The whole model. Both counts capped at c; with the two maxima
   independent, P_lo = P(max_true > max_wrong), P_hi = P(max_true >=
   max_wrong). G = 0 is counted apart and left out.

Report for each setting, controlled and natural, extractor, and pooled: the
mean observed and the mean predicted maximum of each side, and the share of
comparisons above the predicted median; hit@1 in bins of (P_lo + P_hi) / 2,
with the mean P_lo and P_hi of the bin, the spread over the curves, and the
share of bins whose hit@1 lies in [mean P_lo, mean P_hi].

The share of best wrong pairs within one ridge period of the true
correspondence is not computed: the run did not record the anchor pair of
the best wrong pair, its e is measured between the centres and not from the
true correspondence, and no ridge period of the DB1_B pairs is recorded.

Outputs: `derived/recs/drift-decompose/fvc2002_DB1_B/` and
`runs/<date>-fvc2002_DB1_B-drift-decompose-<rev7>/results.json`.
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
from implementation.studies.drift import drift
from implementation.studies.e1 import e1
from implementation.studies.ground_truth import ground_truth as gt
from implementation.studies.e2e3 import tuned

MODULE = "implementation/studies/drift/drift_decompose.py"
NO_DECLARATION = ("none: a measurement after the result; the sources, the seed and the "
                  "tolerances are read from the file in read_from")
SUBSET = "fvc2002/DB1_B"
SOURCE = ("runs/20261202-fvc2002_DB1_B-drift-controlled-ed36417/results.json",
          "drift-controlled", "comparisons.csv.gz")
P_EDGES = tuple(0.1 * k for k in range(11))
MIN_BIN = 30          # comparisons; convention, as drift_collapse
LF = np.concatenate([[0.0], np.cumsum(np.log(np.arange(1, 4001, dtype=float)))])
FIELDS = ("pair", "finger", "extractor", "setting", "natural", "d", "psi", "n_a", "n_b", "G",
          "c", "q", "p_true", "mw_obs", "mw_mean", "mw_median", "mt_obs", "mt_mean",
          "mt_median", "P_lo", "P_hi", "hit1")
NOT_COMPUTED = ("the share of best wrong pairs within one ridge period of the true "
                "correspondence: the run did not record the anchor pair of the best wrong "
                "pair, its e is measured between the centres, and no ridge period of the "
                "DB1_B pairs is recorded")


# ------------------------------------------------------------ distributions
def binom(n, p):
    """The pmf of Bin(n, p) on 0..n."""
    if n <= 0:
        return np.array([1.0])
    out = np.zeros(n + 1)
    if p <= 0.0:
        out[0] = 1.0
        return out
    if p >= 1.0:
        out[n] = 1.0
        return out
    k = np.arange(n + 1)
    return np.exp(LF[n] - LF[k] - LF[n - k] + k * math.log(p) + (n - k) * math.log1p(-p))


def cap(pmf, c):
    if len(pmf) <= c + 1:
        return pmf
    out = pmf[:c + 1].copy()
    out[c] += pmf[c + 1:].sum()
    return out


def max_of(pmf, N):
    """The pmf and the cdf of the maximum of N independent draws."""
    F = np.minimum(np.cumsum(pmf), 1.0) ** N
    return np.diff(np.concatenate([[0.0], F])), F


def summary(pm, F):
    return float((np.arange(len(pm)) * pm).sum()), int(np.argmax(F >= 0.5))


def wrong_base(n_a, q):
    return binom(n_a - 1, q)


def true_base(G, n_a, p_true, q):
    return np.convolve(binom(G - 1, p_true if G >= 2 else 0.0), binom(n_a - G, q))


def p_pair(t_pm, w_F):
    """P(T > W) and P(T >= W) for the pmf of T and the cdf of W, both from 0."""
    L = max(len(t_pm), len(w_F))
    t = np.concatenate([t_pm, np.zeros(L - len(t_pm))])
    w = np.concatenate([w_F, np.ones(L - len(w_F))])
    below = np.concatenate([[0.0], w[:-1]])
    return float((t * below).sum()), float((t * w).sum())


# ------------------------------------------------------------ one comparison
def _num(v):
    return None if v == "" else float(v)


def one(r):
    """The row of one recorded comparison; None for what is not defined."""
    n_a, n_b, G = int(r["n_a"]), int(r["n_b"]), int(r["G"])
    c = min(n_a - 1, n_b - 1)
    tot = int(r["ptrue_total"])
    p_true = int(r["ptrue_inside"]) / tot if tot else None
    lam = _num(r["prand_mean"])
    q = None if lam is None else 1.0 - math.exp(-lam)
    out = {"pair": int(r["pair"]), "finger": r["finger"], "extractor": r["extractor"],
           "setting": r["setting"], "natural": r["natural"] == "True", "d": _num(r["d"]),
           "psi": _num(r["psi"]), "n_a": n_a, "n_b": n_b, "G": G, "c": c, "q": q,
           "p_true": p_true, "mw_obs": None, "mw_mean": None, "mw_median": None,
           "mt_obs": None, "mt_mean": None, "mt_median": None, "P_lo": None, "P_hi": None,
           "hit1": r["rank"] == "1"}
    if c < 1 or q is None:
        return out
    for key, R in (("mw_obs", _num(r["R_wrong"])), ("mt_obs", _num(r["R_true"]))):
        if R is not None:
            m = R * c
            if abs(m - round(m)) > 1e-6:
                raise ValueError("pair %s: R x c = %r is not a whole count" % (r["pair"], m))
            out[key] = int(round(m))
    N_w = n_a * n_b - G
    if N_w > 0:
        out["mw_mean"], out["mw_median"] = summary(*max_of(wrong_base(n_a, q), N_w))
    if G == 0 or (G >= 2 and p_true is None):
        return out
    out["mt_mean"], out["mt_median"] = summary(*max_of(true_base(G, n_a, p_true, q), G))
    t_pm, _ = max_of(cap(true_base(G, n_a, p_true, q), c), G)
    if N_w > 0:
        _, w_F = max_of(cap(wrong_base(n_a, q), c), N_w)
        out["P_lo"], out["P_hi"] = p_pair(t_pm, w_F)
    else:
        out["P_lo"] = out["P_hi"] = 1.0
    return out


# ------------------------------------------------------------ tables
def _groups(rows):
    out = []
    for s in drift.SETTINGS:
        for natural in (False, True):
            for e in gt.EXTRACTORS:
                out.append(({"setting": s[0], "natural": natural, "extractor": e},
                            [r for r in rows if r["setting"] == s[0] and r["natural"] == natural
                             and r["extractor"] == e]))
    out.append(({"setting": "all", "natural": "both", "extractor": "both"}, rows))
    return out


def side(rs, obs, mean, median):
    v = [r for r in rs if r[obs] is not None and r[mean] is not None]
    if not v:
        return {"comparisons": 0}
    return {"comparisons": len(v),
            "observed_mean": float(np.mean([r[obs] for r in v])),
            "predicted_mean": float(np.mean([r[mean] for r in v])),
            "share_above_predicted_median": float(np.mean([r[obs] > r[median] for r in v]))}


def calibration(rs):
    v = [r for r in rs if r["P_lo"] is not None]
    bins = []
    for q, (lo, hi) in enumerate(zip(P_EDGES[:-1], P_EDGES[1:])):
        last = q == len(P_EDGES) - 2
        b = [r for r in v if lo <= (r["P_lo"] + r["P_hi"]) / 2.0 < hi
             or (last and (r["P_lo"] + r["P_hi"]) / 2.0 == hi)]
        cell = {"from": round(lo, 1), "to": round(hi, 1), "comparisons": len(b),
                "hit1": None, "P_lo_mean": None, "P_hi_mean": None, "within": None}
        if b:
            h = float(np.mean([r["hit1"] for r in b]))
            plo = float(np.mean([r["P_lo"] for r in b]))
            phi = float(np.mean([r["P_hi"] for r in b]))
            cell.update(hit1=h, P_lo_mean=plo, P_hi_mean=phi, within=bool(plo <= h <= phi))
        bins.append(cell)
    used = [b for b in bins if b["comparisons"] >= MIN_BIN]
    return {"comparisons": len(v), "bins": bins, "bins_used": len(used),
            "share_within": (sum(b["within"] for b in used) / len(used)) if used else None}


def tables(rows):
    out = []
    for head, rs in _groups(rows):
        out.append(dict(head, comparisons=len(rs), G0=sum(r["G"] == 0 for r in rs),
                        wrong=side(rs, "mw_obs", "mw_mean", "mw_median"),
                        true=side(rs, "mt_obs", "mt_mean", "mt_median"),
                        model=calibration(rs)))
    return out


def spread(cells):
    parts = [c for c in cells if c["setting"] != "all"]
    out = []
    for q in range(len(P_EDGES) - 1):
        ys = [c["model"]["bins"][q]["hit1"] for c in parts
              if c["model"]["bins"][q]["comparisons"] >= MIN_BIN]
        out.append({"from": round(P_EDGES[q], 1), "to": round(P_EDGES[q + 1], 1),
                    "curves": len(ys), "spread": (max(ys) - min(ys)) if len(ys) >= 2 else None})
    return out


# ------------------------------------------------------------ run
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
    log("%d comparisons" % len(comps))
    rows = [one(r) for r in comps]
    cells = tables(rows)
    result = {"label": "the decomposition of the model of link 3, after the result, on "
                       "fvc2002/DB1_B; nothing fitted",
              "min_bin": MIN_BIN, "p_edges": [round(x, 1) for x in P_EDGES],
              "curves": cells, "spread": spread(cells), "not_computed": NOT_COMPUTED,
              "counts": {"comparisons": len(rows), "G0": sum(r["G"] == 0 for r in rows),
                         "without_model": sum(r["P_lo"] is None for r in rows)}}
    code, provisional = extraction.provenance()
    code["modules"] = {MODULE: corpus.sha256_of(os.path.join(repo_root, MODULE))}
    out = os.path.join(derived_root, "recs", "drift-decompose", tag)
    partial = out + ".partial"
    os.makedirs(partial, exist_ok=True)
    result["files_sha256"] = {"decompose.csv.gz": e1._csv_gz(
        os.path.join(partial, "decompose.csv.gz"), FIELDS, rows)}
    sources = {"record": SOURCE[0], "record_sha256": corpus.sha256_of(record_path),
               "file": SOURCE[2], "content_sha256": sha}
    record = {"record": {"kind": "drift decomposition",
                         "created": datetime.date.today().isoformat(),
                         "provisional": bool(provisional)},
              "declaration": None, "declaration_note": NO_DECLARATION, "read_from": decl_ref,
              "brief": "RECS-7", "code": code, "sources": sources,
              "manifests_verified_before_run": verified, "result": result,
              "wall_seconds": time.time() - started}
    gt._dump(os.path.join(partial, "record.json"), record)
    outcome = e1.settle(out, partial)
    rid = "%s-%s-drift-decompose-%s" % (datetime.date.today().strftime("%Y%m%d"), tag,
                                        code["revision"][:7])
    d = os.path.join(repo_root, "runs", rid)
    path = os.path.join(d, "results.json")
    tracked = {"run_id": rid, "dataset_id": SUBSET, "set": src["set"],
               "protocol_id": "Brief RECS-7: the decomposition of link 3, after the result",
               "declaration": None, "declaration_note": NO_DECLARATION, "read_from": decl_ref,
               "metric_id": None, "statistics": "means and binned shares; not a registered "
                                                "metric",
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
