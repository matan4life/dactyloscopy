"""Step 1 of Brief RECS-7B on fvc2002/DB1_B, after the result, with no
declaration. It reads recorded files, checks their sha256, and fits nothing.

1a. Both sides of the decomposition of `drift_decompose`, with the predicted
    maxima truncated at c = min(n_a - 1, n_b - 1), and the mid-PIT of each
    observed count: u = P(X < x) + P(X = x) / 2, X the predicted maximum.
1b. From the extended recording of Part 2 (`make drift-controlled-ext`):
    the mean percentile of epsilon of the best wrong pair; the
    overdispersion ratio var(shares) / (p (1 - p) / (G - 1)) over the
    comparisons with G >= 3 and 0 < p < 1; the relative shortfall
    1 - mean(m) / ((n_a - 1) q) of the wrong pairs; the mean observed best
    true and best wrong counts against d.
1c. From the first recording (d723cec): hit@1(S2) - hit@1(S1) at each d;
    the range over the 8 directions of the mean G / true pairs of a's
    region at d = 60 and 80, square (S1) against disk (S2).

Outputs: `derived/recs/drift-step1/fvc2002_DB1_B/` and
`runs/<date>-fvc2002_DB1_B-drift-step1-<rev7>/results.json`.
"""
import datetime
import json
import logging
import math
import os
import time

import numpy as np

from implementation.common import corpus, declarations, matching, runfiles
from implementation.extraction import extraction, templates
from implementation.studies.drift import drift
from implementation.studies.drift import drift_decompose as dd

logger = logging.getLogger(__name__)

MODULE = "implementation/studies/drift/drift_step1.py"
NO_DECLARATION = ("none: a measurement after the result; the sources, the seed and the "
                  "tolerances are read from the file in read_from")
SUBSET = "fvc2002/DB1_B"
FIRST = ("runs/20261202-fvc2002_DB1_B-drift-controlled-ed36417/results.json",
         "drift-controlled")
EXT_KIND = "drift-controlled-ext"
FILE = "comparisons.csv.gz"
RANGE_D = (60.0, 80.0)
FIELDS = ("pair", "extractor", "setting", "natural", "d", "psi", "c", "mw_obs", "mw_mean",
          "mw_median", "mw_pit", "mt_obs", "mt_mean", "mt_median", "mt_pit")


def _num(v):
    return None if v == "" else float(v)


def _read(repo_root, derived_root, record, kind):
    path = os.path.join(repo_root, record)
    with open(path, encoding="utf-8") as fp:
        rec = json.load(fp)
    if rec["provisional"] or rec["dirty"]:
        raise ValueError("%s is provisional or from a dirty tree" % record)
    sha = rec["result"]["files_sha256"][FILE]
    rows = runfiles.read_csv_gz(os.path.join(derived_root, "recs", kind,
                                             SUBSET.replace("/", "_"), FILE), sha)
    return rows, {"record": record, "record_sha256": corpus.sha256_of(path), "file": FILE,
                  "content_sha256": sha}


def extended_record(repo_root):
    """The one committed record of the extended recording."""
    d = os.path.join(repo_root, "runs")
    tag = "-%s-%s-" % (SUBSET.replace("/", "_"), EXT_KIND)
    found = [os.path.join("runs", n, "results.json") for n in sorted(os.listdir(d)) if tag in n]
    if len(found) != 1:
        raise ValueError("Step 1 needs one record of %s, found %d" % (EXT_KIND, len(found)))
    return found[0]


# ------------------------------------------------------------ 1a
def pit(pm, F, x):
    below = F[x - 1] if x >= 1 else 0.0
    return float(below + 0.5 * pm[x])


def sides(r):
    """The truncated predictions of one comparison and the mid-PIT of its
    observed counts."""
    n_a, n_b, G = int(r["n_a"]), int(r["n_b"]), int(r["G"])
    c = min(n_a - 1, n_b - 1)
    lam = _num(r["prand_mean"])
    q = None if lam is None else 1.0 - math.exp(-lam)
    tot = int(r["ptrue_total"])
    p_true = int(r["ptrue_inside"]) / tot if tot else None
    out = {"pair": int(r["pair"]), "extractor": r["extractor"], "setting": r["setting"],
           "natural": r["natural"] == "True", "d": _num(r["d"]), "psi": _num(r["psi"]), "c": c,
           "mw_obs": None, "mw_mean": None, "mw_median": None, "mw_pit": None,
           "mt_obs": None, "mt_mean": None, "mt_median": None, "mt_pit": None}
    if c < 1 or q is None:
        return out
    for key, R in (("mw_obs", _num(r["R_wrong"])), ("mt_obs", _num(r["R_true"]))):
        if R is not None:
            out[key] = int(round(R * c))
    N_w = n_a * n_b - G
    if N_w > 0 and out["mw_obs"] is not None:
        pm, F = dd.max_of(dd.cap(dd.wrong_base(n_a, q), c), N_w)
        out["mw_mean"], out["mw_median"] = dd.summary(pm, F)
        out["mw_pit"] = pit(pm, F, out["mw_obs"])
    if G >= 1 and not (G >= 2 and p_true is None) and out["mt_obs"] is not None:
        pm, F = dd.max_of(dd.cap(dd.true_base(G, n_a, p_true, q), c), G)
        out["mt_mean"], out["mt_median"] = dd.summary(pm, F)
        out["mt_pit"] = pit(pm, F, out["mt_obs"])
    return out


def _mean(v):
    v = [x for x in v if x is not None]
    return float(np.mean(v)) if v else None


def side_table(rs, s):
    v = [r for r in rs if r[s + "_mean"] is not None]
    return {"comparisons": len(v),
            "observed_mean": _mean([r[s + "_obs"] for r in v]),
            "predicted_mean": _mean([r[s + "_mean"] for r in v]),
            "share_above_predicted_median": _mean([r[s + "_obs"] > r[s + "_median"]
                                                   for r in v]),
            "mid_pit_mean": _mean([r[s + "_pit"] for r in v])}


# ------------------------------------------------------------ 1b
def overdispersion(r):
    G = int(r["G"])
    p, v = _num(r["share_true_mean"]), _num(r["share_true_var"])
    if G < 3 or p is None or v is None or not 0.0 < p < 1.0:
        return None
    return v / (p * (1.0 - p) / (G - 1))


def shortfall(r):
    m, lam, n_a = _num(r["m_wrong_mean"]), _num(r["prand_mean"]), int(r["n_a"])
    if m is None or lam is None or n_a < 2:
        return None
    q = 1.0 - math.exp(-lam)
    return None if q <= 0.0 else 1.0 - m / ((n_a - 1) * q)


def _groups(rows, key=lambda r: r):
    out = []
    for s in drift.SETTINGS:
        for natural in ("False", "True"):
            for e in templates.EXTRACTORS:
                out.append(({"setting": s[0], "natural": natural == "True", "extractor": e},
                            [r for r in rows if key(r)["setting"] == s[0]
                             and key(r)["natural"] == natural and key(r)["extractor"] == e]))
    out.append(({"setting": "all", "natural": "both", "extractor": "both"}, rows))
    return out


def curves(ext, side_rows):
    by = {}
    for r in side_rows:
        by.setdefault((r["setting"], "True" if r["natural"] else "False", r["extractor"]),
                      []).append(r)
    out = []
    for head, rs in _groups(ext):
        if head["setting"] == "all":
            ss = side_rows
        else:
            ss = by.get((head["setting"], "True" if head["natural"] else "False",
                         head["extractor"]), [])
        od = [overdispersion(r) for r in rs]
        out.append(dict(head, comparisons=len(rs),
                        wrong=side_table(ss, "mw"), true=side_table(ss, "mt"),
                        eps_percentile_mean=_mean([_num(r["eps_wrong_pct"]) for r in rs]),
                        eps_px_median=(float(np.median([float(r["eps_wrong_px"]) for r in rs
                                                        if r["eps_wrong_px"] != ""]))
                                       if any(r["eps_wrong_px"] != "" for r in rs) else None),
                        overdispersion_mean=_mean(od),
                        overdispersion_comparisons=sum(x is not None for x in od),
                        shortfall_mean=_mean([shortfall(r) for r in rs])))
    return out


def counts_against_d(side_rows):
    out = []
    for s in drift.SETTINGS:
        for e in templates.EXTRACTORS:
            for d in drift.D_GRID:
                rs = [r for r in side_rows if r["setting"] == s[0] and r["extractor"] == e
                      and not r["natural"] and r["d"] == d]
                out.append({"setting": s[0], "extractor": e, "d": d,
                            "best_true_mean": _mean([r["mt_obs"] for r in rs]),
                            "best_wrong_mean": _mean([r["mw_obs"] for r in rs])})
    return out


# ------------------------------------------------------------ 1c
def disk_minus_square(first):
    out = []
    for e in templates.EXTRACTORS:
        for d in drift.D_GRID:
            h = {}
            for s in ("S1", "S2"):
                rs = [r for r in first if r["setting"] == s and r["extractor"] == e
                      and r["natural"] == "False" and float(r["d"]) == d]
                h[s] = float(np.mean([r["rank"] == "1" for r in rs]))
            out.append({"extractor": e, "d": d, "hit1_S1": h["S1"], "hit1_S2": h["S2"],
                        "S2_minus_S1": h["S2"] - h["S1"]})
    return out


def direction_range(first):
    out = []
    for e in templates.EXTRACTORS:
        for d in RANGE_D:
            for s in ("S1", "S2"):
                means = []
                for psi in drift.PSI:
                    rs = [r for r in first if r["setting"] == s and r["extractor"] == e
                          and r["natural"] == "False" and float(r["d"]) == d
                          and float(r["psi"]) == psi and int(r["true_a"]) > 0]
                    means.append(float(np.mean([int(r["G"]) / int(r["true_a"]) for r in rs])))
                out.append({"extractor": e, "d": d, "setting": s,
                            "region": "square" if s == "S1" else "disk",
                            "by_direction": dict(zip([str(p) for p in drift.PSI], means)),
                            "range": max(means) - min(means)})
    return out


# ------------------------------------------------------------ run
def run(repo_root, derived_root):
    started = time.time()
    decl, decl_ref = declarations.read(repo_root, drift.TUNED_DECLARATION)
    res = matching.resolve(repo_root, SUBSET)
    logger.info("verifying the manifests")
    verified = matching.verify_manifests_first(
        repo_root, os.path.dirname(os.path.dirname(res["subset_dir"])))
    ext, ext_src = _read(repo_root, derived_root, extended_record(repo_root), EXT_KIND)
    first, first_src = _read(repo_root, derived_root, *FIRST)
    logger.info("%d comparisons in the extended recording, %d in the first", len(ext), len(first))
    side_rows = [sides(r) for r in ext]
    result = {"label": "Step 1 of Brief RECS-7B on fvc2002/DB1_B, after the result; nothing "
                       "fitted",
              "curves": curves(ext, side_rows), "counts_against_d": counts_against_d(side_rows),
              "disk_minus_square": disk_minus_square(first),
              "direction_range": direction_range(first),
              "conventions": {"truncation": "both predicted maxima capped at c",
                              "mid_pit": "u = P(X < x) + P(X = x) / 2",
                              "overdispersion": "comparisons with G >= 3 and 0 < p < 1",
                              "shortfall": "comparisons with q > 0 and n_a >= 2"}}
    code, provisional = extraction.provenance()
    code["modules"] = {MODULE: corpus.sha256_of(os.path.join(repo_root, MODULE))}
    tag = SUBSET.replace("/", "_")
    out = os.path.join(derived_root, "recs", "drift-step1", tag)
    partial = out + ".partial"
    os.makedirs(partial, exist_ok=True)
    result["files_sha256"] = {"sides.csv.gz": runfiles.write_csv_gz(os.path.join(partial,
                                                                                 "sides.csv.gz"),
                                                                    FIELDS, side_rows)}
    sources = {"extended": ext_src, "first": first_src}
    record = {"record": {"kind": "drift, Step 1 of RECS-7B",
                         "created": datetime.date.today().isoformat(),
                         "provisional": bool(provisional)},
              "declaration": None, "declaration_note": NO_DECLARATION, "read_from": decl_ref,
              "brief": "RECS-7B", "code": code, "sources": sources,
              "manifests_verified_before_run": verified, "result": result,
              "wall_seconds": time.time() - started}
    runfiles.write_json(os.path.join(partial, "record.json"), record)
    outcome = runfiles.settle(out, partial)
    with open(os.path.join(repo_root, FIRST[0]), encoding="utf-8") as fp:
        src = json.load(fp)
    rid = "%s-%s-drift-step1-%s" % (datetime.date.today().strftime("%Y%m%d"), tag,
                                    code["revision"][:7])
    d = os.path.join(repo_root, "runs", rid)
    path = os.path.join(d, "results.json")
    tracked = {"run_id": rid, "dataset_id": SUBSET, "set": src["set"],
               "protocol_id": "Brief RECS-7B, Step 1, after the result",
               "declaration": None, "declaration_note": NO_DECLARATION, "read_from": decl_ref,
               "metric_id": None, "statistics": "means and shares; not a registered metric",
               "code_revision": code["revision"], "dirty": code["dirty"],
               "provisional": bool(provisional), "seed": None,
               "n_genuine": src["n_genuine"], "n_impostor": 0, "tools": src["tools"],
               "manifests_verified_before_run": verified, "sources": sources,
               "result": result, "wall_seconds": record["wall_seconds"]}
    if os.path.exists(path):
        path += " (kept; not replaced)"
    else:
        os.makedirs(d, exist_ok=True)
        runfiles.write_json(path, tracked)
    logger.info("%s: %s", outcome, out)
    return outcome, out, record, path
