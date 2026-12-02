"""Part A of Brief RECS-4 on fvc2002/DB1_B: development, report only.

- A0: are the E0 outputs of the clean reruns those of the frozen run, byte
  for byte, on both subsets; the E1 levels; the share of main-set pairs
  whose rotation exceeds the angle tolerance.
- A1: the six variants on the main-set pairs, with the centre of b of step
  1 and with the oracle centre T(c_a), T the E0 transform of the pair.
- A2: the baseline of `implementation/descriptor/baseline.py`; k is chosen on
  the main set by the mean hit@20 of the two extractors, a tie takes the
  smaller k.
- A3: max match_ratio and the count at the threshold, impostor pairs of the
  MFA index against the main-set pairs.
- A4: hit@20 of (square, from_x_axis) over a grid of the three parameters.
- A5 and A6: `implementation/studies/development/diagnosis.py`.

It reads E0, the E1 levels, the E1 trials and step 6 of E1, and checks that
it makes their numbers again: the copies above the angle tolerance, the
rows of step 6 without the oracle, and the published point of the grid. A
difference is a stop. Nothing here reads the minutiae of fvc2002/DB1_A; A0
reads the digests of its E0 outputs only.

Outputs: `derived/recs/development/<subset>/` and
`runs/<date>-<subset>-development-<rev7>/results.json`.
"""
import csv
import datetime
import gzip
import json
import math
import os
import time

import numpy as np

from implementation.common import corpus, declarations, matching, pool, rigid, runfiles, stats
from implementation.descriptor import baseline, descriptor
from implementation.extraction import extraction, templates
from implementation.studies.development import diagnosis
from implementation.studies.e1 import e1, e1_copies, e1_levels, e1_real
from implementation.studies.ground_truth import ground_truth as gt

MODULE = "implementation/studies/development/development.py"
MODULES = (
    "implementation/descriptor/baseline.py",
    "implementation/descriptor/descriptor.py",
    "implementation/studies/development/diagnosis.py",
    "implementation/studies/e1/e1.py",
    "implementation/studies/e1/e1_copies.py",
    "implementation/studies/e1/e1_real.py",
    MODULE,
)
E1_DECLARATION = "experiments/E1-known-transforms.toml"
SUBSETS = ("fvc2002/DB1_B",)
E0_SUBSETS = ("fvc2002/DB1_B", "fvc2002/DB1_A")
E0_FILES = ("true_pairs.json", "pairs.json", "grid_pairs.json")
SERIAL_VAR = "DEVELOPMENT_SERIAL"
BRIEF = "RECS-4, 2026-12-01, Part A"
MODEL = ("square", "from_x_axis")
TOP = 20                                         # A5: the top 20
KS = (1, 20, 100)                                # A1: hit@1, hit@20, hit@100
GRID_SIDES_PX = (100.0, 130.0, 160.0, 190.0, 220.0)   # A4: convention
GRID_SIGMA1_FACTORS = (1.0, 2.0, 3.0, 4.0)       # A4: times s_d = sqrt(2) x sigma_pos_px
GRID_SIGMA2_DEG = (12.0, 24.0, 36.0, 48.0, 60.0)  # A4: convention
CRITERIA = {
    "A5a": "the median e of the top 20 lies below that of all anchor pairs when the interval "
           "of the per-trial difference of the two medians lies below 0; 'far' has no "
           "declared bound, so the ratio of the pooled medians is reported",
    "A5b": "the deficit sits in the outer half when the interval of hit@20 minus chance lies "
           "below 0 in the outer half and does not lie below 0 in the inner half",
    "A5d": "'nearly all' has no declared bound: the shares are reported; a score is 0 when "
           "it is at most 1e-9",
    "A5e": "as A5a, over the wrong anchor pairs of each comparison",
    "A4": "the plateau holds the settings whose hit@20 is at least that of the best minus "
          "the standard deviation of the bootstrap means of the best; a tie for the best "
          "takes the first setting in the order side, sigma1, sigma2",
}
_JOB = {}

GENUINE_FIELDS = ("pair", "a", "b", "finger", "provenance", "tercile", "extractor", "region",
                  "angle", "oracle", "n_a", "n_b", "G", "rank", "max_R", "n_R_threshold")
BASELINE_FIELDS = ("pair", "a", "b", "finger", "extractor", "k", "k_used", "n_a", "n_b", "G",
                   "rank", "min_score")
GRID_FIELDS = ("pair", "a", "b", "finger", "extractor", "side_px", "sigma1_px", "sigma2_deg",
               "n_a", "n_b", "G", "rank")
IMPOSTOR_FIELDS = ("a", "b", "extractor", "method", "k", "anchor_pairs_defined", "max_R",
                   "n_R_threshold", "min_score")
ROTATION_FIELDS = ("impression", "finger", "extractor", "region", "level", "value", "n_a", "n_b",
                   "N", "G", "rank", "e_top_median", "e_all_median", "G_inner", "rank_inner",
                   "G_outer", "rank_outer", "radius_median_px", "overlap", "overlap_random")
PLACE_FIELDS = ("pair", "a", "b", "finger", "extractor", "oracle", "wrong", "e_top_median",
                "e_wrong_median", "rho")


# ------------------------------------------------------------ A0
def a0(derived_root, decl, lev_rec):
    """The digests of the E0 outputs of every run directory of both subsets,
    the E1 levels, and the rotations above the angle tolerance."""
    out = {"e0_outputs": {}}
    stops = []
    for subset in E0_SUBSETS:
        pub = gt.output_dir(derived_root, subset)
        parent, name = os.path.split(pub)
        dirs = sorted(d for d in os.listdir(parent)
                      if d == name or d.startswith(name + ".attempt-"))
        digest = {}
        for d in dirs:
            digest[d] = {f: (corpus.sha256_of(os.path.join(parent, d, f))
                             if os.path.isfile(os.path.join(parent, d, f)) else None)
                         for f in E0_FILES}
        rows = []
        for d in dirs:
            with open(os.path.join(parent, d, "record.json"), encoding="utf-8") as fp:
                rec = json.load(fp)
            rows.append({"directory": d, "declaration_sha256": rec["declaration"]["sha256"],
                         "revision": rec["code"]["revision"], "dirty": rec["code"]["dirty"],
                         "provisional": rec["record"]["provisional"],
                         "created": rec["record"]["created"], "sha256": digest[d],
                         "same_as_published": all(digest[d][f] == digest[name][f]
                                                  for f in E0_FILES)})
        pub_row = [r for r in rows if r["directory"] == name][0]
        same_decl = [r for r in rows if r["directory"] != name
                     and r["declaration_sha256"] == pub_row["declaration_sha256"]]
        ok = all(r["same_as_published"] for r in same_decl)
        out["e0_outputs"][subset] = {"published": name, "runs": rows,
                                     "same_declaration": [r["directory"] for r in same_decl],
                                     "byte_for_byte": ok}
        if not ok:
            stops.append("%s: an E0 run of the same declaration differs" % subset)
    tol = float(decl["descriptor"]["angle_tolerance_deg"])
    lev = decl["levels"]
    rot = [abs(float(r["rotation_deg"])) for r in lev_rec["pairs"]]
    out["levels"] = {k: lev[k] for k in ("sigma_pos_px", "sigma_dir_deg", "u", "overlap_share_q50",
                                         "overlap_share_q10", "rotation_abs_deg")}
    out["rotation_above_tolerance"] = {"tolerance_deg": tol, "pairs": len(rot),
                                       "above": sum(1 for v in rot if v > tol),
                                       "share": sum(1 for v in rot if v > tol) / len(rot)}
    return out, stops


# ------------------------------------------------------------ the tasks
def _rank(anchor_a, anchor_b, true):
    """The position, from 1, of the first true anchor pair, or None."""
    if not true or not len(anchor_a):
        return None
    big = np.int64(1) << 32
    codes = np.asarray(anchor_a, np.int64) * big + np.asarray(anchor_b, np.int64)
    hit = np.isin(codes, np.array([i * big + j for i, j in true], np.int64))
    return int(np.argmax(hit)) + 1 if hit.any() else None


def _true(lst, da, db):
    if len(da["region_minutiae"]) < 2 or len(db["region_minutiae"]) < 2:
        return []
    return e1_real.true_anchors(lst, da["region_minutiae"], db["region_minutiae"])


def _genuine_task(k):
    """A1, A2, A4, A5 e and f, and the genuine side of A3, for one pair."""
    rec = _JOB["records"][k]
    a, b = rec["a"], rec["b"]
    side, tol_d, tol_a = _JOB["params"]
    thr = _JOB["threshold"]
    head = {"pair": k, "a": a, "b": b, "finger": corpus.finger_of(a),
            "provenance": rec["provenance"], "tercile": rec["tercile"]}
    rows, place, base_rows, grid_rows, drift, e_top, e_wrong = [], [], [], [], {}, {}, {}
    for e in templates.EXTRACTORS:
        A, B = _JOB["images"][a][e]["all"], _JOB["images"][b][e]["all"]
        lst = _JOB["lists"][str(k)][e]["delta"]
        for region, angle in _JOB["variants"]:
            da = descriptor.describe(A, region, angle, side)
            oc = rigid.apply(rec["transform"], da["centre"][None])[0]
            for oracle in (False, True):
                cb = oc if oracle else None
                out = descriptor.compare(A, B, region, angle, side, tol_d, tol_a, centre_b=cb)
                db = descriptor.describe(B, region, angle, side, centre=cb)
                true = _true(lst, da, db) if out["anchor_pairs_defined"] else []
                aa, ab, R = out["anchor_a"], out["anchor_b"], out["match_ratio"]
                rows.append(dict(head, extractor=e, region=region, angle=angle, oracle=oracle,
                                 n_a=len(da["region_minutiae"]), n_b=len(db["region_minutiae"]),
                                 G=len(true), rank=_rank(aa, ab, true),
                                 max_R=float(R.max()) if len(R) else None,
                                 n_R_threshold=int((R >= thr).sum())))
                if (region, angle) == MODEL:
                    t = set(true)
                    wrong = np.array([(int(i), int(j)) not in t for i, j in zip(aa, ab)], bool)
                    ev = diagnosis.place_error(A, B, aa[wrong], ab[wrong], out["centre_a"],
                                               out["centre_b"])
                    e_top[(e, oracle)] = ev[:TOP]
                    e_wrong[(e, oracle)] = ev
                    place.append(dict(head, extractor=e, oracle=oracle, wrong=int(wrong.sum()),
                                      e_top_median=stats.median_or_none(ev[:TOP]),
                                      e_wrong_median=stats.median_or_none(ev),
                                      rho=stats.spearman(R[wrong], -ev)))
                if not oracle and (region, angle) == tuple(_JOB["variants"][0]):
                    drift[e] = float(np.hypot(*(oc - db["centre"])))
        # A2: the baseline, region and centre of the model
        da = descriptor.describe(A, *MODEL, side)
        db = descriptor.describe(B, *MODEL, side)
        true = _true(lst, da, db)
        for kk in baseline.K_VALUES:
            o = baseline.order(da, db, kk)
            base_rows.append(dict(head, extractor=e, k=kk, k_used=o["k_used"],
                                  n_a=len(da["region_minutiae"]), n_b=len(db["region_minutiae"]),
                                  G=len(true), rank=_rank(o["anchor_a"], o["anchor_b"], true),
                                  min_score=float(o["score"][0]) if len(o["score"]) else None))
        # A4: the grid of the model
        for s in _JOB["grid"]["sides"]:
            dga = descriptor.describe(A, *MODEL, s)
            dgb = descriptor.describe(B, *MODEL, s)
            true = _true(lst, dga, dgb)
            for s1 in _JOB["grid"]["sigma1"]:
                for s2 in _JOB["grid"]["sigma2"]:
                    out = descriptor.compare(A, B, *MODEL, s, s1, s2)
                    grid_rows.append(dict(head, extractor=e, side_px=s, sigma1_px=s1,
                                          sigma2_deg=s2, n_a=len(dga["region_minutiae"]),
                                          n_b=len(dgb["region_minutiae"]), G=len(true),
                                          rank=_rank(out["anchor_a"], out["anchor_b"], true)))
    return {"rows": rows, "place": place, "baseline": base_rows, "grid": grid_rows,
            "drift": drift, "e_top": e_top, "e_wrong": e_wrong}


def _impostor_task(q):
    a, b = _JOB["impostors"][q]
    side, tol_d, tol_a = _JOB["params"]
    thr = _JOB["threshold"]
    rows = []
    for e in templates.EXTRACTORS:
        A, B = _JOB["images"][a][e]["all"], _JOB["images"][b][e]["all"]
        for region, angle in _JOB["variants"]:
            out = descriptor.compare(A, B, region, angle, side, tol_d, tol_a)
            R = out["match_ratio"]
            rows.append({"a": a, "b": b, "extractor": e, "method": "%s, %s" % (region, angle),
                         "k": None, "anchor_pairs_defined": out["anchor_pairs_defined"],
                         "max_R": float(R.max()) if len(R) else None,
                         "n_R_threshold": int((R >= thr).sum()), "min_score": None})
        da = descriptor.describe(A, *MODEL, side)
        db = descriptor.describe(B, *MODEL, side)
        for kk in baseline.K_VALUES:
            o = baseline.order(da, db, kk)
            rows.append({"a": a, "b": b, "extractor": e, "method": "baseline", "k": kk,
                         "anchor_pairs_defined": o["anchor_pairs_defined"], "max_R": None,
                         "n_R_threshold": None,
                         "min_score": float(o["score"][0]) if len(o["score"]) else None})
    return rows


def _rotation_task(task):
    name, e = task
    a = _JOB["images"][name][e]["all"]
    rows, tops, alls = [], [], []
    for c in _JOB["rotations"][(name, e)]:
        for region in ("square", "disk"):
            row, top, every = diagnosis.rotation_trial(a, c["b"], c["source"], region,
                                                       _JOB["params"], K=TOP,
                                                       reciprocal=c["value"] == 180.0)
            rows.append(dict(row, impression=name, finger=corpus.finger_of(name), extractor=e,
                             region=region, level=c["level"], value=c["value"]))
            tops.append(top)
            alls.append(every)
    return rows, tops, alls


def rotation_copies(images, names, decl, side):
    """The E1 rotation copies above the angle tolerance, made again from the
    seed as `e1.draw_copies` makes them."""
    seed = decl["random"]["seed"]
    stream = decl["random"]["streams"]["copies"]
    tol = float(decl["descriptor"]["angle_tolerance_deg"])
    conds = [c for c in e1_copies.conditions(decl) if c[0] == "rotation" and c[2] > tol]
    out = {}
    for ni, name in enumerate(names):
        for ei, e in enumerate(templates.EXTRACTORS):
            a = images[name][e]["all"]
            centre = descriptor.describe(a, *MODEL, side)["centre"]
            perm = e1_copies.generator(seed, stream, ni, ei, "identity", 0, 0).permutation(len(a.t))
            got = []
            for cond, level, value in conds:
                rng = e1_copies.generator(seed, stream, ni, ei, cond, level, 0)
                b, src, _ = e1_copies.make(a, centre, cond, value, decl, e, rng, permutation=perm)
                got.append({"level": level, "value": value, "b": b, "source": src})
            out[(name, e)] = got
    return out


# ------------------------------------------------------------ statistics
def _fid(rows, fingers):
    fid = {f: q for q, f in enumerate(fingers)}
    return [fid[r["finger"]] for r in rows]


def hit_cell(rows, fingers, idx, Ks=KS):
    cell = e1_real.hit_table(rows, fingers, idx, list(Ks))
    return cell


def paired_gain(base, other, fingers, idx, Ks=KS):
    """hit@K of `other` minus hit@K of `base`, row by row."""
    if not base:
        return {}
    f = _fid(base, fingers)
    return {str(K): stats.mean_interval(stats.hits(other, K) - stats.hits(base, K), f,
                                        len(fingers), idx)
            for K in Ks}


def _key(r):
    return (r["pair"], r["extractor"])


def a1_tables(rows, variants, fingers, idx):
    out = []
    for region, angle in variants:
        for e in templates.EXTRACTORS:
            sel = [r for r in rows if r["region"] == region and r["angle"] == angle
                   and r["extractor"] == e]
            base = sorted([r for r in sel if not r["oracle"]], key=_key)
            orc = sorted([r for r in sel if r["oracle"]], key=_key)
            subsets = {"main_set": lambda r: True,
                       "tercile_1": lambda r: r["tercile"] == 1,
                       "tercile_2": lambda r: r["tercile"] == 2,
                       "tercile_3": lambda r: r["tercile"] == 3,
                       "direct": lambda r: r["provenance"] == "direct"}
            cell = {"region": region, "angle": angle, "extractor": e}
            for name, keep in subsets.items():
                b = [r for r in base if keep(r)]
                o = [r for r in orc if keep(r)]
                cell[name] = {"without_oracle": hit_cell(b, fingers, idx),
                              "with_oracle": hit_cell(o, fingers, idx),
                              "oracle_gain": paired_gain(b, o, fingers, idx)}
            out.append(cell)
    return out


def a2_tables(base_rows, model_rows, fingers, idx):
    """hit@K of the baseline for each k, the chosen k, and the model minus
    the baseline at that k."""
    per_k = []
    for kk in baseline.K_VALUES:
        cell = {"k": kk}
        h20 = []
        for e in templates.EXTRACTORS:
            rs = sorted([r for r in base_rows if r["k"] == kk and r["extractor"] == e], key=_key)
            cell[e] = hit_cell(rs, fingers, idx)
            h20.append(cell[e]["hit"]["20"]["mean"])
        cell["hit20_mean_of_extractors"] = float(np.mean(h20))
        per_k.append(cell)
    best = max(c["hit20_mean_of_extractors"] for c in per_k)
    chosen = min(c["k"] for c in per_k if c["hit20_mean_of_extractors"] == best)
    versus = {}
    for e in templates.EXTRACTORS:
        rs = sorted([r for r in base_rows if r["k"] == chosen and r["extractor"] == e], key=_key)
        ms = sorted([r for r in model_rows if r["extractor"] == e], key=_key)
        if [_key(r) for r in rs] != [_key(r) for r in ms]:
            raise ValueError("the baseline and the model rows are not the same pairs")
        versus[e] = paired_gain(rs, ms, fingers, idx)
    return {"per_k": per_k, "chosen_k": chosen, "model_minus_baseline": versus}


def _boot_hits(rows, K, fingers, idx):
    f = _fid(rows, fingers)
    return stats.boot_means(stats.hits(rows, K), f, len(fingers), idx)


def a4_tables(grid_rows, fingers, idx, published):
    settings = sorted({(r["side_px"], r["sigma1_px"], r["sigma2_deg"]) for r in grid_rows})
    by = {}
    for r in grid_rows:
        by.setdefault((r["side_px"], r["sigma1_px"], r["sigma2_deg"]), []).append(r)
    out = {}
    for who in list(templates.EXTRACTORS) + ["mean_of_extractors"]:
        cells = []
        for s in settings:
            rs = by[s]
            if who == "mean_of_extractors":
                parts = [sorted([r for r in rs if r["extractor"] == e], key=_key)
                         for e in templates.EXTRACTORS]
                h = np.mean([stats.hits(p, 20) for p in parts], axis=0)
                f = _fid(parts[0], fingers)
                boot = stats.boot_means(h, f, len(fingers), idx)
                ch = float(np.mean([stats.chances(p, 20).mean() for p in parts]))
                mean = float(h.mean())
            else:
                p = sorted([r for r in rs if r["extractor"] == who], key=_key)
                boot = _boot_hits(p, 20, fingers, idx)
                ch = float(stats.chances(p, 20).mean())
                mean = float(stats.hits(p, 20).mean())
            cells.append({"side_px": s[0], "sigma1_px": s[1], "sigma2_deg": s[2], "hit20": mean,
                          "lo": float(np.percentile(boot, 2.5)),
                          "hi": float(np.percentile(boot, 97.5)),
                          "se": float(np.std(boot, ddof=1)), "chance20": ch})
        best = max(c["hit20"] for c in cells)
        top = [c for c in cells if c["hit20"] == best][0]
        plateau = [c for c in cells if c["hit20"] >= top["hit20"] - top["se"]]
        pub = [c for c in cells if (c["side_px"], c["sigma1_px"], c["sigma2_deg"]) == published][0]
        out[who] = {"cells": cells, "best": top, "plateau_size": len(plateau),
                    "plateau": [[c["side_px"], c["sigma1_px"], c["sigma2_deg"]] for c in plateau],
                    "published": pub,
                    "published_on_plateau": pub["hit20"] >= top["hit20"] - top["se"]}
    return out


def a3_tables(genuine, impostor_rows, variants, chosen_k):
    """max match_ratio and the count at the threshold, genuine main-set
    pairs against impostor pairs, and the separation of max match_ratio."""
    out = []
    for region, angle in variants:
        for e in templates.EXTRACTORS:
            g = [r for r in genuine if r["region"] == region and r["angle"] == angle
                 and r["extractor"] == e and not r["oracle"]]
            i = [r for r in impostor_rows if r["method"] == "%s, %s" % (region, angle)
                 and r["extractor"] == e]
            gv = [0.0 if r["max_R"] is None else r["max_R"] for r in g]
            iv = [0.0 if r["max_R"] is None else r["max_R"] for r in i]
            out.append({"method": "%s, %s" % (region, angle), "extractor": e,
                        "genuine": len(g), "impostor": len(i),
                        "without_anchor_pairs": {"genuine": sum(r["max_R"] is None for r in g),
                                                 "impostor": sum(r["max_R"] is None for r in i)},
                        "max_R": {"genuine": stats.summary(gv), "impostor": stats.summary(iv)},
                        "n_R_threshold": {
                            "genuine": stats.summary([r["n_R_threshold"] for r in g]),
                            "impostor": stats.summary([r["n_R_threshold"] for r in i])},
                        "separation_of_max_R": matching.auc_at_1(gv, iv)})
    return out


def a3_baseline(base_rows, impostor_rows, chosen_k):
    out = []
    for e in templates.EXTRACTORS:
        g = [r for r in base_rows if r["k"] == chosen_k and r["extractor"] == e]
        i = [r for r in impostor_rows if r["method"] == "baseline" and r["k"] == chosen_k
             and r["extractor"] == e]
        gv = [math.inf if r["min_score"] is None else r["min_score"] for r in g]
        iv = [math.inf if r["min_score"] is None else r["min_score"] for r in i]
        out.append({"method": "baseline", "k": chosen_k, "extractor": e, "genuine": len(g),
                    "impostor": len(i),
                    "min_score": {"genuine": stats.summary([v for v in gv if math.isfinite(v)]),
                                  "impostor": stats.summary([v for v in iv if math.isfinite(v)])},
                    "separation_of_min_score": matching.auc_at_1([-v for v in gv],
                                                                 [-v for v in iv])})
    return out


def a5_rotation(rows, tops, alls, fingers, idx):
    """A5 a to d over the cells of region, extractor and rotation."""
    nf = len(fingers)
    cells = {}
    for q, r in enumerate(rows):
        cells.setdefault((r["region"], r["extractor"], r["value"]), []).append(q)
    out = []
    for (region, e, value), qs in sorted(cells.items()):
        rs = [rows[q] for q in qs]
        f = _fid(rs, fingers)
        top = np.concatenate([tops[q] for q in qs])
        every = np.concatenate([alls[q] for q in qs])
        ok = [r for r in rs if r["e_top_median"] is not None]
        d = np.array([r["e_top_median"] - r["e_all_median"] for r in ok], float)
        cell = {"region": region, "angle": "from_x_axis", "extractor": e, "rotation_deg": value,
                "trials": len(rs),
                "a": {"e_top_median_px": float(np.median(top)),
                      "e_all_median_px": float(np.median(every)),
                      "ratio": float(np.median(top) / np.median(every)),
                      "per_trial_difference_px": stats.mean_interval(d, _fid(ok, fingers), nf,
                                                                     idx)},
                "c": {"overlap_mean": float(np.mean([r["overlap"] for r in rs])),
                      "overlap_random_mean": float(np.mean([r["overlap_random"] for r in rs]))}}
        cell["a"]["holds"] = cell["a"]["per_trial_difference_px"]["hi"] < 0.0
        half = {}
        for side in ("inner", "outer"):
            h = np.array([r["rank_" + side] is not None and r["rank_" + side] <= TOP for r in rs],
                         float)
            c = np.array([stats.chance(r["N"], r["G_" + side], TOP) for r in rs], float)
            half[side] = {"hit20": stats.mean_interval(h, f, nf, idx), "chance20": float(c.mean()),
                          "hit20_minus_chance": stats.mean_interval(h - c, f, nf, idx)}
        half["median_split_radius_px"] = stats.median_or_none(
            [r["radius_median_px"] for r in rs if r["radius_median_px"] is not None])
        half["holds"] = (half["outer"]["hit20_minus_chance"]["hi"] < 0.0
                         <= half["inner"]["hit20_minus_chance"]["hi"])
        cell["b"] = half
        if value == 180.0:
            tot = {k: sum(r["reciprocal"][k] for r in rs)
                   for k in ("wrong_top", "applicable", "contains", "contains_score_zero")}
            mx = [r["reciprocal"]["contains_score_max"] for r in rs
                  if r["reciprocal"]["contains_score_max"] is not None]
            tot["contains_score_max"] = max(mx) if mx else None
            tot["share_of_wrong_top"] = tot["contains"] / tot["wrong_top"] if tot["wrong_top"] else None
            tot["share_of_applicable"] = (tot["contains"] / tot["applicable"]
                                          if tot["applicable"] else None)
            tot["share_at_score_zero"] = (tot["contains_score_zero"] / tot["contains"]
                                          if tot["contains"] else None)
            cell["d"] = tot
        out.append(cell)
    return out


def a5_real(place, e_top, e_wrong, fingers, idx):
    """A5 e and f on the main-set pairs, without and with the oracle."""
    nf = len(fingers)
    out = []
    for e in templates.EXTRACTORS:
        for oracle in (False, True):
            rs = [r for r in place if r["extractor"] == e and r["oracle"] == oracle]
            keys = [(r["pair"], e, oracle) for r in rs]
            top = np.concatenate([e_top[k] for k in keys])
            every = np.concatenate([e_wrong[k] for k in keys])
            ok = [r for r in rs if r["e_top_median"] is not None]
            d = [r["e_top_median"] - r["e_wrong_median"] for r in ok]
            rho = [r for r in rs if r["rho"] is not None]
            cell = {"extractor": e, "oracle": oracle, "comparisons": len(rs),
                    "e": {"e_top_wrong_median_px": float(np.median(top)),
                          "e_wrong_median_px": float(np.median(every)),
                          "ratio": float(np.median(top) / np.median(every)),
                          "per_comparison_difference_px": stats.mean_interval(
                              d, _fid(ok, fingers), nf, idx)},
                    "f": {"comparisons_with_rho": len(rho),
                          "rho": stats.median_interval([r["rho"] for r in rho], _fid(rho, fingers),
                                                       nf, idx)}}
            cell["e"]["holds"] = cell["e"]["per_comparison_difference_px"]["hi"] < 0.0
            out.append(cell)
    return out


# ------------------------------------------------------------ checks
def _read_csv_gz(path):
    with gzip.open(path, "rt", encoding="utf-8", newline="") as fp:
        return list(csv.DictReader(fp))


def _int(v):
    return int(v) if v not in ("", None) else None


def check_step6(rows, step6_rows):
    """The rows without the oracle must be the rows of step 6 at tau = delta."""
    want = {(r["a"], r["b"], r["extractor"], r["region"], r["angle"]):
            (_int(r["n_a"]), _int(r["n_b"]), _int(r["G"]), _int(r["rank"]))
            for r in step6_rows if r["tau"] == "delta" and r["main_set"] == "True"}
    got = {(r["a"], r["b"], r["extractor"], r["region"], r["angle"]):
           (r["n_a"], r["n_b"], r["G"], r["rank"]) for r in rows if not r["oracle"]}
    return sum(1 for k in got if want.get(k) != got[k]) + len(set(want) - set(got))


def check_rotations(rows, trials):
    want = {(r["impression"], r["extractor"], int(r["level"]), r["region"]):
            (r["n_a"], r["n_b"], r["G"], r["rank"])
            for r in trials if r["condition"] == "rotation" and not r["oracle"]
            and r["angle"] == "from_x_axis"}
    got = {(r["impression"], r["extractor"], int(r["level"]), r["region"]):
           (r["n_a"], r["n_b"], r["G"], r["rank"]) for r in rows}
    return sum(1 for k in got if want.get(k) != got[k])


def check_grid(grid_rows, rows, published):
    want = {(r["pair"], r["extractor"]): (r["n_a"], r["n_b"], r["G"], r["rank"])
            for r in rows if not r["oracle"] and (r["region"], r["angle"]) == MODEL}
    got = {(r["pair"], r["extractor"]): (r["n_a"], r["n_b"], r["G"], r["rank"])
           for r in grid_rows if (r["side_px"], r["sigma1_px"], r["sigma2_deg"]) == published}
    return sum(1 for k in want if got.get(k) != want[k])


# ------------------------------------------------------------ the run
def run(repo_root, subset_id, derived_root, log=print):
    if subset_id not in SUBSETS:
        raise ValueError("%s: Part A runs on %s only (Brief RECS-4)"
                         % (subset_id, ", ".join(SUBSETS)))
    started = time.time()
    decl, decl_ref = declarations.read(repo_root, E1_DECLARATION)
    res = matching.resolve(repo_root, subset_id)
    log("verifying the manifests")
    verified = matching.verify_manifests_first(
        repo_root, os.path.dirname(os.path.dirname(res["subset_dir"])))
    expected = res["checksum_list"].pop("expected")
    lev_path = os.path.join(e1_levels.output_dir(derived_root, subset_id), "record.json")
    lev_sha = corpus.sha256_of(lev_path)
    with open(lev_path, encoding="utf-8") as fp:
        lev_rec = json.load(fp)
    e1.check_levels(decl, lev_rec, lev_sha)
    e0 = gt.read_published(derived_root, subset_id)
    if e0["record_sha256"] != decl["levels"]["e0_record_sha256"]:
        raise ValueError("the E0 record is not the one the declaration names")
    tag = subset_id.replace("/", "_")
    e1_dir = os.path.join(derived_root, "recs", "e1", tag)
    real_dir = os.path.join(derived_root, "recs", "e1-real", tag)
    with open(os.path.join(e1_dir, "record.json"), encoding="utf-8") as fp:
        e1_rec = json.load(fp)
    with open(os.path.join(real_dir, "record.json"), encoding="utf-8") as fp:
        real_rec = json.load(fp)
    for name, r in (("E1 trials", e1_rec), ("step 6", real_rec)):
        if r["declaration"]["sha256"] != decl_ref["sha256"]:
            raise ValueError("%s ran under another declaration" % name)
        if r["result"]["stops"]:
            raise ValueError("%s stopped: %s" % (name, r["result"]["stops"]))
    loaded = {e: templates.load_input(derived_root, subset_id, e) for e in templates.EXTRACTORS}
    inputs = {e: loaded[e][2] for e in templates.EXTRACTORS}
    for e in templates.EXTRACTORS:
        if inputs[e]["templates_sha256"] != e0["record"]["inputs"][e]["templates_sha256"]:
            raise ValueError("%s: the templates differ from those of the E0 run" % e)
    names = sorted(expected)
    images = templates.load_images({e: loaded[e][0] for e in templates.EXTRACTORS}, names)
    genuine = matching.read_index(res["index"]["MFR"]["path"])
    pairs = [tuple(p) for p in genuine if expected[p[0]] != expected[p[1]]]
    for k, (rec, p) in enumerate(zip(e0["pairs"], pairs)):
        if (rec["a"], rec["b"]) != p:
            raise ValueError("pairs.json row %d is not the pair of the index" % k)
    impostor_index = matching.read_index(res["index"]["MFA"]["path"])
    impostors = [tuple(p) for p in impostor_index if expected[p[0]] != expected[p[1]]]

    log("A0")
    answers, stops = a0(derived_root, decl, lev_rec)
    prm = e1.params(decl)
    variants = [tuple(v) for v in decl["scope"]["variants"]]
    thr = float(decl["descriptor"]["match_ratio_threshold"])
    s_d = math.sqrt(2.0) * float(decl["levels"]["sigma_pos_px"])
    grid = {"sides": list(GRID_SIDES_PX),
            "sigma1": sorted([f * s_d for f in GRID_SIGMA1_FACTORS] + [prm[1]]),
            "sigma2": list(GRID_SIGMA2_DEG)}
    published = (prm[0], prm[1], prm[2])
    fingers = sorted({corpus.finger_of(n) for n in names}, key=int)
    idx = stats.draws(decl["random"]["seed"], decl["random"]["streams"]["bootstrap"], fingers)
    main = [k for k, rec in enumerate(e0["pairs"]) if rec.get("main_set")]

    log("rebuilding the E1 rotation copies above the angle tolerance")
    decl_copies = dict(decl, levels=dict(decl["levels"], joint_rows=lev_rec["pairs"]))
    rotations = rotation_copies(images, names, decl_copies, prm[0])
    _JOB.clear()
    _JOB.update(records=e0["pairs"], lists=e0["true_pairs"], images=images, params=prm,
                variants=variants, threshold=thr, grid=grid, impostors=impostors,
                rotations=rotations)
    rows, place, base_rows, grid_rows, drift = [], [], [], [], []
    e_top, e_wrong = {}, {}
    imp_rows, rot_rows, rot_tops, rot_alls = [], [], [], []
    try:
        log("%d main-set pairs: A1, A2, A4, A5 e and f" % len(main))
        for k, out in zip(main, pool.run(main, _genuine_task, SERIAL_VAR)):
            rows.extend(out["rows"])
            place.extend(out["place"])
            base_rows.extend(out["baseline"])
            grid_rows.extend(out["grid"])
            drift.append(dict(a=e0["pairs"][k]["a"], b=e0["pairs"][k]["b"], **out["drift"]))
            for (e, oracle), v in out["e_top"].items():
                e_top[(k, e, oracle)] = v
            for (e, oracle), v in out["e_wrong"].items():
                e_wrong[(k, e, oracle)] = v
        log("%d impostor pairs: A3" % len(impostors))
        for out in pool.run(list(range(len(impostors))), _impostor_task, SERIAL_VAR):
            imp_rows.extend(out)
        tasks = [(n, e) for n in names for e in templates.EXTRACTORS]
        log("%d rotation tasks: A5 a to d" % len(tasks))
        for r, t, a_ in pool.run(tasks, _rotation_task, SERIAL_VAR):
            rot_rows.extend(r)
            rot_tops.extend(t)
            rot_alls.extend(a_)
    finally:
        _JOB.clear()

    log("checks")
    trials = e1_real.read_trials(os.path.join(e1_dir, "trials.csv.gz"))
    step6 = _read_csv_gz(os.path.join(real_dir, "rows.csv.gz"))
    checks = {"step6_rows_differ": check_step6(rows, step6),
              "rotation_copies_differ": check_rotations(rot_rows, trials),
              "grid_published_point_differs": check_grid(grid_rows, rows, published)}
    kept = {(d["a"], d["b"]): d for d in real_rec["result"]["centroid_drift_px"]["pairs"]}
    checks["drift_differs"] = sum(1 for d in drift for e in templates.EXTRACTORS
                                  if kept[(d["a"], d["b"])][e] != d[e])
    for name, n in checks.items():
        if n:
            stops.append("%s: %d" % (name, n))

    log("statistics")
    model_rows = [r for r in rows if not r["oracle"] and (r["region"], r["angle"]) == MODEL]
    a2 = a2_tables(base_rows, model_rows, fingers, idx)
    result = {
        "A0": answers,
        "A1": {"tables": a1_tables(rows, variants, fingers, idx),
               "centroid_drift_px": {e: stats.summary([d[e] for d in drift])
                                     for e in templates.EXTRACTORS}},
        "A2": a2,
        "A3": {"label": "separation of max R, not identification accuracy",
               "impostor_pairs": len(impostors), "genuine_pairs": len(main),
               "variants": a3_tables(rows, imp_rows, variants, a2["chosen_k"]),
               "baseline": a3_baseline(base_rows, imp_rows, a2["chosen_k"])},
        "A4": dict(a4_tables(grid_rows, fingers, idx, published),
                   grid={"side_px": grid["sides"], "sigma1_px": grid["sigma1"],
                         "sigma2_deg": grid["sigma2"], "s_d_px": s_d}),
        "A5": {"rotation": a5_rotation(rot_rows, rot_tops, rot_alls, fingers, idx),
               "real_pairs": a5_real(place, e_top, e_wrong, fingers, idx)},
        "A6": dict(diagnosis.a6(trials, variants, templates.EXTRACTORS, fingers, idx),
                   label="post hoc"),
        "checks": checks, "stops": stops, "criteria": CRITERIA}

    code, provisional = extraction.provenance()
    code["modules"] = {m: corpus.sha256_of(os.path.join(repo_root, m)) for m in MODULES}
    code["descriptor_kernel"] = descriptor.info()
    code["serial_var"] = SERIAL_VAR
    provisional = (provisional or e1_rec["record"]["provisional"]
                   or real_rec["record"]["provisional"] or lev_rec["record"]["provisional"]
                   or e0["record"]["record"]["provisional"]
                   or any(i["extraction_provisional"] for i in inputs.values()))
    out = os.path.join(derived_root, "recs", "development", tag)
    partial = out + ".partial"
    os.makedirs(partial, exist_ok=True)
    digests = {
        "genuine.csv.gz": runfiles.write_csv_gz(os.path.join(partial, "genuine.csv.gz"),
                                                GENUINE_FIELDS, rows),
        "baseline.csv.gz": runfiles.write_csv_gz(os.path.join(partial, "baseline.csv.gz"),
                                                 BASELINE_FIELDS, base_rows),
        "grid.csv.gz": runfiles.write_csv_gz(os.path.join(partial, "grid.csv.gz"), GRID_FIELDS,
                                             grid_rows),
        "impostors.csv.gz": runfiles.write_csv_gz(os.path.join(partial, "impostors.csv.gz"),
                                                  IMPOSTOR_FIELDS, imp_rows),
        "rotation.csv.gz": runfiles.write_csv_gz(os.path.join(partial, "rotation.csv.gz"),
                                                 ROTATION_FIELDS, rot_rows),
        "place.csv.gz": runfiles.write_csv_gz(os.path.join(partial, "place.csv.gz"), PLACE_FIELDS,
                                              place)}
    result["files_sha256"] = digests
    record = {"record": {"kind": "RECS-4 Part A", "created": datetime.date.today().isoformat(),
                         "provisional": provisional},
              "brief": BRIEF, "declaration": decl_ref,
              "dataset": {"id": subset_id, "manifest": res["corpus_manifest"],
                          "set": res["checksum_list"],
                          "index": {k: {"name": v["name"], "sha256": v["sha256"]}
                                    for k, v in res["index"].items()}},
              "manifests_verified_before_run": verified, "inputs": inputs, "code": code,
              "e0": {"record_sha256": e0["record_sha256"]},
              "levels": {"sha256": lev_sha},
              "e1_trials": {"record_sha256": corpus.sha256_of(os.path.join(e1_dir, "record.json"))},
              "e1_real": {"record_sha256": corpus.sha256_of(os.path.join(real_dir, "record.json"))},
              "seed": decl["random"]["seed"], "parameters": dict(decl["descriptor"]),
              "conventions": {"K": list(KS), "top": TOP, "baseline_k": list(baseline.K_VALUES),
                              "grid_side_px": list(GRID_SIDES_PX),
                              "grid_sigma1_factors": list(GRID_SIGMA1_FACTORS),
                              "grid_sigma2_deg": list(GRID_SIGMA2_DEG),
                              "shift_bins_px": [b if math.isfinite(b) else None
                                                for b in diagnosis.SHIFT_BINS_PX],
                              "bootstrap": "by finger, 2000 draws, seed and stream of E1"},
              "result": result, "wall_seconds": time.time() - started}
    runfiles.write_json(os.path.join(partial, "record.json"), record)
    outcome = runfiles.settle(out, partial)
    tracked = write_tracked(repo_root, subset_id, record, decl_ref, len(main), len(impostors))
    log("%s: %s" % (outcome, out))
    return outcome, out, record, tracked


def write_tracked(repo_root, subset_id, record, decl_ref, n_genuine, n_impostor):
    code = record["code"]
    rid = "%s-%s-development-%s" % (datetime.date.today().strftime("%Y%m%d"),
                                    subset_id.replace("/", "_"), code["revision"][:7])
    d = os.path.join(repo_root, "runs", rid)
    path = os.path.join(d, "results.json")
    tracked = {"run_id": rid, "dataset_id": subset_id, "set": record["dataset"]["set"],
               "protocol_id": "Brief %s: development, report only" % BRIEF,
               "declaration": decl_ref, "metric_id": None,
               "statistics": "hit@K and chance as [record] of the E1 declaration defines them; "
                             "the separation of A3 is the Mann-Whitney AUC with average ranks; "
                             "not registered metrics",
               "code_revision": code["revision"], "dirty": code["dirty"],
               "provisional": record["record"]["provisional"], "seed": record["seed"],
               "n_genuine": n_genuine, "n_impostor": n_impostor,
               "tools": record["inputs"], "descriptor_kernel": code["descriptor_kernel"],
               "manifests_verified_before_run": record["manifests_verified_before_run"],
               "e0": record["e0"], "levels": record["levels"], "e1_trials": record["e1_trials"],
               "e1_real": record["e1_real"], "parameters": record["parameters"],
               "conventions": record["conventions"], "result": record["result"],
               "wall_seconds": record["wall_seconds"]}
    if os.path.exists(path):
        return path + " (kept; not replaced)"
    os.makedirs(d, exist_ok=True)
    runfiles.write_json(path, tracked)
    return path
