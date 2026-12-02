"""E1 on fvc2002/DB1_B, steps 2 to 5 of `experiments/E1-known-transforms.toml`:
the six variants of the descriptor against copies made by known
perturbations.

- The parent draws every copy (`e1_copies`) in a fixed order, then the pool
  runs one task per impression and extractor. Results arrive in task order.
- A trial is one copy, one variant and one centre of b. Its row keeps the
  counts of [record]; each true anchor pair keeps its own row.
- P1 and P2 compare the anchor lists of a copy with those of the identity
  copy of the same permutation. A difference is allowed when a minutia lies
  within EPS of a region boundary, when a tolerance or two scores of the
  matching lie within EPS, or, for P1 and `around_centre`, when two anchor
  pairs with score sums within EPS swap. Each allowed case is counted.
- Intervals are percentile intervals of a cluster bootstrap by finger.

Outputs: `derived/recs/e1/<subset>/` and `runs/<date>-<subset>-E1-<rev7>/results.json`.
"""
import csv
import datetime
import gzip
import hashlib
import io
import json
import math
import os
import time
import tomllib

import numpy as np

from implementation.common import corpus, matching, pool
from implementation.descriptor import descriptor
from implementation.extraction import cross_extractor, extraction
from implementation.studies.e1 import e1_copies, e1_levels
from implementation.studies.ground_truth import ground_truth as gt

DECLARATION = "experiments/E1-known-transforms.toml"
MODULE = "implementation/studies/e1/e1.py"
MODULES = ("implementation/descriptor/descriptor.py", "implementation/studies/e1/e1_copies.py",
           MODULE)
SUBSETS = ("fvc2002/DB1_B",)
SERIAL_VAR = "E1_SERIAL"
EPS = 1e-9
_JOB = {}

ROW_FIELDS = ("impression", "finger", "extractor", "condition", "level", "value", "repeat",
              "oracle", "region", "angle", "n_a", "n_b", "anchor_pairs_defined", "G", "rank",
              "true_exact",
              "exempt", "correct_sum", "correct_max", "bound_sum", "present_sum",
              "over_bound", "bound_ne_present", "scale_violations", "scale_present_fail",
              "centre_shift_px", "wrong_share_threshold", "wrong_share_one",
              "list_check", "anchors_differ", "anchors_allowed", "anchors_failed")
TRUE_FIELDS = ("trial", "anchor_a", "anchor_b", "match_ratio", "score_sum", "correct",
               "bound", "present", "exempt")


# ------------------------------------------------------------ declaration
def read_declaration(repo_root, approved=True):
    """The declaration and its sha256. Refuses a declaration that the owner
    has not approved, unless `approved` is False."""
    with open(os.path.join(repo_root, DECLARATION), "rb") as fp:
        raw = fp.read()
    decl = tomllib.loads(raw.decode("utf-8"))
    if approved and decl["declaration"]["status"] != "approved":
        raise ValueError("%s: status is %r, not 'approved'"
                         % (DECLARATION, decl["declaration"]["status"]))
    return decl, {"path": DECLARATION, "sha256": hashlib.sha256(raw).hexdigest()}


def check_levels(decl, levels_record, levels_sha256):
    """The levels of the declaration must be those of the record it names."""
    lev, got = decl["levels"], levels_record["levels"]
    if levels_sha256 != lev["record_sha256"]:
        raise ValueError("the levels record digests to %s, the declaration says %s"
                         % (levels_sha256, lev["record_sha256"]))
    want = {"sigma_pos_px": got["sigma_pos_px"], "sigma_dir_deg": got["sigma_dir_deg"],
            "u": {e: v["median"] for e, v in got["u"].items()},
            "overlap_share_q50": got["overlap_share"]["q50"],
            "overlap_share_q10": got["overlap_share"]["q10"],
            "rotation_abs_deg": {k: got["rotation_abs_deg"][k] for k in ("median", "p95", "max")}}
    for k, v in want.items():
        if lev[k] != v:
            raise ValueError("levels.%s: the declaration says %r, the record %r" % (k, lev[k], v))


def params(decl):
    d = decl["descriptor"]
    return (float(d["square_side_px"]), float(d["distance_tolerance_px"]),
            float(d["angle_tolerance_deg"]))


# ------------------------------------------------------------ one trial
def _positions(region_minutiae):
    return {int(i): q for q, i in enumerate(region_minutiae)}


def boundary_gap(m, centre, region, side):
    """The smallest distance of a minutia to the region boundary."""
    if not len(m.t):
        return math.inf
    d = np.asarray(m.p, float) - np.asarray(centre, float)
    if region == "square":
        return float(np.min(np.abs(np.max(np.abs(d), 1) - side / 2.0)))
    return float(np.min(np.abs(np.hypot(d[:, 0], d[:, 1]) - side / math.sqrt(math.pi))))


def _differences(da, db, ia, jb):
    """Distance and turned angle differences between the neighbours of
    anchor ia in a (rows) and of jb in b (columns), as step 5 computes them."""
    oa = np.array([q for q in range(len(da["region_minutiae"])) if q != ia], int)
    ob = np.array([q for q in range(len(db["region_minutiae"])) if q != jb], int)
    D = np.abs(da["distances"][ia, oa][:, None] - db["distances"][jb, ob][None, :])
    delta = np.abs(da["angles"][ia, oa][:, None] - db["angles"][jb, ob][None, :])
    return D, np.minimum(delta, 2.0 * math.pi - delta)


def near_edge(da, db, i, j, prm):
    """True when a difference of anchor pair (i, j) lies within EPS of a
    tolerance, or two compatible scores of one row or one column lie within
    EPS of each other."""
    pa, pb = _positions(da["region_minutiae"]), _positions(db["region_minutiae"])
    if i not in pa or j not in pb:
        return False
    _, tol_d, tol_a = prm
    rad = tol_a * (math.pi / 180.0)
    D, A = _differences(da, db, pa[i], pb[j])
    if np.any(np.abs(D - tol_d) <= EPS) or np.any(np.abs(A - rad) <= EPS):
        return True
    ok = (D <= tol_d) & (A <= rad)
    S = np.where(ok, 0.5 * (D / tol_d + A / rad), np.nan)
    for M in (S, S.T):
        for line in M:
            v = np.sort(line[np.isfinite(line)])
            if len(v) > 1 and np.any(np.diff(v) <= EPS):
                return True
    return False


def measure(a, b, source, variant, prm, threshold, da, centre_b=None, scale=None):
    """One trial of one variant: the row counts, the rows of the true anchor
    pairs, and what P1 and P2 compare."""
    region, angle = variant
    side, tol_d, tol_a = prm
    out = descriptor.compare(a, b, region, angle, side, tol_d, tol_a, centre_b=centre_b)
    db = descriptor.describe(b, region, angle, side, centre=centre_b)
    pa, pb = _positions(da["region_minutiae"]), _positions(db["region_minutiae"])
    source = np.asarray(source, int)
    copy = {int(s): q for q, s in enumerate(source) if s >= 0}
    # step 8 of docs/descriptor.md: a region with fewer than 2 minutiae
    # gives no anchor pairs, so the trial has no true anchor pair
    defined = bool(out["anchor_pairs_defined"])
    true = [(i, copy[i]) for i in pa if i in copy and copy[i] in pb] if defined else []
    aa, ab = out["anchor_a"], out["anchor_b"]
    R, S = out["match_ratio"], out["score_sum"]
    is_true = source[ab] == aa if len(aa) else np.zeros(0, bool)
    rank = int(np.argmax(is_true)) + 1 if is_true.any() else None
    row_of = {(int(x), int(y)): q for q, (x, y) in enumerate(zip(aa, ab))}
    rad = tol_a * (math.pi / 180.0)
    rows = []
    c = {"true_exact": 0, "exempt": 0, "correct_sum": 0, "correct_max": 0, "bound_sum": 0,
         "present_sum": 0, "over_bound": 0, "bound_ne_present": 0, "scale_violations": 0,
         "scale_present_fail": 0}
    for i, j in sorted(true):
        q = row_of[(i, j)]
        ia, jb = pa[i], pb[j]
        present = [(k, copy[k]) for k in pa if k != i and k in copy and copy[k] in pb]
        bound = 0
        if present:
            ka = np.array([pa[k] for k, _ in present])
            lb = np.array([pb[l] for _, l in present])
            dD = np.abs(da["distances"][ia, ka] - db["distances"][jb, lb])
            delta = np.abs(da["angles"][ia, ka] - db["angles"][jb, lb])
            dA = np.minimum(delta, 2.0 * math.pi - delta)
            bound = int(np.sum((dD <= tol_d) & (dA <= rad)))
            if scale is not None:
                c["scale_present_fail"] += int(np.sum(dD > tol_d))
        taken = descriptor.match(a, b, i, j, region, angle, side, tol_d, tol_a,
                                 centre_b=centre_b)
        correct = [(k, l) for k, l, _ in taken if source[l] == k]
        if scale is not None:
            c["scale_violations"] += sum(
                1 for k, _ in correct
                if abs(scale - 1.0) * da["distances"][ia, pa[k]] > tol_d + EPS)
        others = [q2 for q2 in range(len(pa)) if q2 != ia]
        exempt = bool(np.any(np.isnan(da["angles"][ia, others]))) if others else False
        exact = bool(R[q] == 1.0 and S[q] == 0.0)
        c["true_exact"] += exact
        c["exempt"] += exempt
        c["correct_sum"] += len(correct)
        c["correct_max"] = max(c["correct_max"], len(correct))
        c["bound_sum"] += bound
        c["present_sum"] += len(present)
        c["over_bound"] += len(correct) > bound
        c["bound_ne_present"] += bound != len(present)
        rows.append({"anchor_a": i, "anchor_b": j, "match_ratio": float(R[q]),
                     "score_sum": float(S[q]), "correct": len(correct), "bound": bound,
                     "present": len(present), "exempt": exempt})
    wrong = ~is_true
    row = dict(n_a=len(pa), n_b=len(pb), G=len(true), rank=rank, anchor_pairs_defined=defined,
               wrong_share_threshold=float(np.mean(R[wrong] >= threshold)) if wrong.any() else None,
               wrong_share_one=float(np.mean(R[wrong] == 1.0)) if wrong.any() else None,
               centre_b=out["centre_b"], **c)
    lists = {"anchor_a": aa, "anchor_b": ab, "match_ratio": R, "score_sum": S,
             "db": db, "b": b, "centre_b": out["centre_b"]}
    return row, rows, lists


def check_list(ref, got, angle, prm, region, a, da):
    """P1: 'equal', 'swap', 'boundary' or 'failed'."""
    exact = angle != "around_centre"
    same = (np.array_equal(ref["anchor_a"], got["anchor_a"])
            and np.array_equal(ref["anchor_b"], got["anchor_b"])
            and np.array_equal(ref["match_ratio"], got["match_ratio"]))
    if same:
        if exact and np.array_equal(ref["score_sum"], got["score_sum"]):
            return "equal"
        if not exact and np.all(np.abs(ref["score_sum"] - got["score_sum"]) <= EPS):
            return "equal"
    if not exact:
        def table(x):
            return {(int(p), int(q)): (r, s) for p, q, r, s in
                    zip(x["anchor_a"], x["anchor_b"], x["match_ratio"], x["score_sum"])}
        t1, t2 = table(ref), table(got)
        if t1.keys() == t2.keys() and all(t1[k][0] == t2[k][0] and abs(t1[k][1] - t2[k][1]) <= EPS
                                          for k in t1):
            return "swap"
    side = prm[0]
    gaps = [boundary_gap(a, da["centre"], region, side),
            boundary_gap(ref["b"], ref["centre_b"], region, side),
            boundary_gap(got["b"], got["centre_b"], region, side)]
    return "boundary" if min(gaps) <= EPS else "failed"


def check_anchors(ref, got, prm, region, a, da):
    """P2: (differ, allowed, failed) over the anchor pairs whose match_ratio
    is not the same in the two lists."""
    def table(x):
        return {(int(p), int(q)): r for p, q, r in
                zip(x["anchor_a"], x["anchor_b"], x["match_ratio"])}
    t1, t2 = table(ref), table(got)
    differ = [k for k in sorted(set(t1) | set(t2)) if t1.get(k) != t2.get(k)]
    if not differ:
        return 0, 0, 0
    side = prm[0]
    if min(boundary_gap(a, da["centre"], region, side),
           boundary_gap(ref["b"], ref["centre_b"], region, side),
           boundary_gap(got["b"], got["centre_b"], region, side)) <= EPS:
        return len(differ), len(differ), 0
    allowed = sum(1 for i, j in differ
                  if near_edge(da, ref["db"], i, j, prm) or near_edge(da, got["db"], i, j, prm))
    return len(differ), allowed, len(differ) - allowed


def p2_applies(condition, value, variant):
    """P2, and the part of P3 that is P2: the disk with a rotation-free
    angle at every rotation; the square with one at 90 and 180 degrees."""
    region, angle = variant
    if condition != "rotation" or angle == "from_x_axis":
        return False
    return region == "disk" or value in (90.0, 180.0)


# ------------------------------------------------------------ the task
def _task(task):
    """Every trial of one impression and extractor."""
    name, e = task
    a = _JOB["images"][name][e]["all"]
    prm, variants, thr = _JOB["params"], _JOB["variants"], _JOB["threshold"]
    rows, trues = [], []
    ident = {}
    for c in _JOB["copies"][(name, e)]:
        for v, variant in enumerate(variants):
            da = _JOB["describe_a"][(name, e, v)]
            for oracle in ((False, True) if c["condition"] in e1_copies.ORACLE else (False,)):
                cb = c["oracle"] if oracle else None
                scale = c["value"] if c["condition"] == "scale" else None
                row, tr, lists = measure(a, c["b"], c["source"], variant, prm, thr, da,
                                         centre_b=cb, scale=scale)
                check = ""
                differ = allowed = failed = 0
                if c["condition"] == "identity":
                    ident[v] = lists
                elif c["condition"] == "translation":
                    check = check_list(ident[v], lists, variant[1], prm, variant[0], a, da)
                elif p2_applies(c["condition"], c["value"], variant):
                    differ, allowed, failed = check_anchors(ident[v], lists, prm, variant[0], a, da)
                shift = float(np.hypot(*(np.asarray(row.pop("centre_b")) - c["oracle"])))
                row.update(impression=name, finger=gt.finger_of(name), extractor=e,
                           condition=c["condition"], level=c["level"],
                           value=json.dumps(c["value"]), repeat=c["repeat"], oracle=oracle,
                           region=variant[0], angle=variant[1], centre_shift_px=shift,
                           list_check=check, anchors_differ=differ, anchors_allowed=allowed,
                           anchors_failed=failed)
                rows.append(row)
                trues.append(tr)
    return rows, trues


def draw_copies(images, names, decl, centres):
    """Every copy, drawn in the parent in the order of the declaration."""
    seed = decl["random"]["seed"]
    stream = decl["random"]["streams"]["copies"]
    reps = int(decl["repeats"]["random"])
    conds = e1_copies.conditions(decl)
    out = {}
    for ni, name in enumerate(names):
        for ei, e in enumerate(gt.EXTRACTORS):
            a = images[name][e]["all"]
            perm = e1_copies.generator(seed, stream, ni, ei, "identity", 0, 0).permutation(len(a.t))
            got = []
            for cond, level, value in conds:
                for r in range(reps if cond in e1_copies.RANDOM else 1):
                    rng = e1_copies.generator(seed, stream, ni, ei, cond, level, r)
                    b, src, oracle = e1_copies.make(a, centres[(name, e)], cond, value, decl, e,
                                                    rng, permutation=perm)
                    got.append({"condition": cond, "level": level, "value": value, "repeat": r,
                                "b": b, "source": src, "oracle": oracle})
            out[(name, e)] = got
    return out


# ------------------------------------------------------------ statistics
def chance(N, G, K):
    """1 - C(N - G, K) / C(N, K): the chance that K anchor pairs drawn at
    random include a true one."""
    if G <= 0 or N <= 0:
        return 0.0
    if K >= N or N - G < K:
        return 1.0
    return 1.0 - math.prod((N - G - q) / (N - q) for q in range(K))


def draws(seed, stream, fingers, B=2000):
    rng = np.random.default_rng([int(seed), int(stream)])
    return rng.integers(0, len(fingers), (B, len(fingers)))


def mean_interval(values, finger_ids, n_fingers, idx):
    """The mean and the bootstrap interval of the mean, by finger."""
    v = np.asarray(values, float)
    f = np.asarray(finger_ids, int)
    s = np.bincount(f, weights=v, minlength=n_fingers)
    n = np.bincount(f, minlength=n_fingers).astype(float)
    boot = s[idx].sum(1) / np.maximum(n[idx].sum(1), 1)
    return {"mean": float(v.mean()) if len(v) else None,
            "lo": float(np.percentile(boot, 2.5)), "hi": float(np.percentile(boot, 97.5))}


def median_interval(values, finger_ids, n_fingers, idx):
    v = np.asarray(values, float)
    f = np.asarray(finger_ids, int)
    groups = [v[f == k] for k in range(n_fingers)]
    boot = [np.median(np.concatenate([groups[k] for k in row])) for row in idx]
    return {"median": float(np.median(v)), "lo": float(np.percentile(boot, 2.5)),
            "hi": float(np.percentile(boot, 97.5))}


def kappa(theta_deg):
    t = math.radians(theta_deg)
    return 2.0 / (1.0 + abs(math.sin(t)) + abs(math.cos(t)))


def cell_key(r):
    return (r["condition"], int(r["level"]), bool(r["oracle"]), r["region"], r["angle"],
            r["extractor"])


def hits(rows, K):
    return np.array([r["rank"] is not None and r["rank"] <= K for r in rows], float)


def chances(rows, K):
    return np.array([chance(r["n_a"] * r["n_b"], r["G"], K) for r in rows], float)


def tables(rows, fingers, idx, Ks):
    """One cell for each condition, level, centre, variant and extractor."""
    fid = {f: k for k, f in enumerate(fingers)}
    cells = {}
    for r in rows:
        cells.setdefault(cell_key(r), []).append(r)
    out = []
    for key, rs in sorted(cells.items(), key=lambda kv: str(kv[0])):
        f = [fid[r["finger"]] for r in rs]
        cell = {"condition": key[0], "level": key[1], "value": json.loads(rs[0]["value"]),
                "oracle": key[2], "region": key[3], "angle": key[4], "extractor": key[5],
                "trials": len(rs), "share_G0": float(np.mean([r["G"] == 0 for r in rs])),
                "anchor_pairs_undefined": sum(1 for r in rs if not r["anchor_pairs_defined"]),
                "G": summary([r["G"] for r in rs]),
                "n_a": summary([r["n_a"] for r in rs]),
                "n_b": summary([r["n_b"] for r in rs]),
                "centre_shift_px": summary([r["centre_shift_px"] for r in rs]),
                "wrong_share_threshold": _mean([r["wrong_share_threshold"] for r in rs]),
                "wrong_share_one": _mean([r["wrong_share_one"] for r in rs]),
                "hit": {}, "chance": {}, "hit_minus_chance": {}}
        for K in Ks:
            h, c = hits(rs, K), chances(rs, K)
            cell["hit"][str(K)] = mean_interval(h, f, len(fingers), idx)
            cell["chance"][str(K)] = float(c.mean())
            cell["hit_minus_chance"][str(K)] = mean_interval(h - c, f, len(fingers), idx)
        if len({r["repeat"] for r in rs}) > 1:
            per = [hits([r for r in rs if r["repeat"] == q], 20).mean()
                   for q in sorted({r["repeat"] for r in rs})]
            cell["monte_carlo_error_hit20"] = float(np.std(per, ddof=1) / math.sqrt(len(per)))
        out.append(cell)
    return out


def _mean(values):
    v = [x for x in values if x is not None]
    return float(np.mean(v)) if v else None


def summary(values):
    v = np.asarray(values, float)
    if not len(v):
        return {"n": 0}
    return {"n": int(len(v)), "median": float(np.median(v)), "p10": float(np.percentile(v, 10)),
            "p90": float(np.percentile(v, 90)), "max": float(v.max())}


# ------------------------------------------------------------ predictions
def _sel(rows, **kw):
    return [r for r in rows if all(r[k] == v for k, v in kw.items())]


def predictions(rows, decl, fingers, idx, variants):
    tol = float(decl["descriptor"]["angle_tolerance_deg"])
    tol_d = float(decl["descriptor"]["distance_tolerance_px"])
    Ks = [int(k) for k in decl["record"]["K"]]
    fid = {f: k for k, f in enumerate(fingers)}
    out = {}
    exts = gt.EXTRACTORS

    # P1
    tr = _sel(rows, condition="translation")
    counts = {}
    for r in tr:
        counts[r["list_check"]] = counts.get(r["list_check"], 0) + 1
    bad = [r for r in tr if r["list_check"] == "failed"
           or (r["list_check"] == "swap" and r["angle"] != "around_centre")]
    out["P1"] = {"holds": not bad, "checks": counts,
                 "listed": [{k: r[k] for k in ("impression", "extractor", "region", "angle",
                                               "list_check")}
                            for r in tr if r["list_check"] not in ("equal",)]}

    # P2 and the P2 part of P3
    def p2(rs):
        return {"trials": len(rs), "anchors_differ": sum(r["anchors_differ"] for r in rs),
                "anchors_allowed": sum(r["anchors_allowed"] for r in rs),
                "anchors_failed": sum(r["anchors_failed"] for r in rs)}
    rot = _sel(rows, condition="rotation", oracle=False)
    disk = [r for r in rot if r["region"] == "disk" and r["angle"] != "from_x_axis"]
    out["P2"] = dict(p2(disk), holds=all(r["anchors_failed"] == 0 for r in disk))

    # P3
    sq = [r for r in rot if r["region"] == "square"]
    sym = [r for r in sq if r["angle"] != "from_x_axis" and json.loads(r["value"]) in (90.0, 180.0)]
    p3 = {"symmetric": dict(p2(sym), holds=all(r["anchors_failed"] == 0 for r in sym)),
          "area": [], "disk_not_whole": 0}
    area_ok = True
    for (region, angle) in variants:
        if region != "square":
            continue
        for e in exts:
            for value in sorted({json.loads(r["value"]) for r in sq}):
                if value in (90.0, 180.0):
                    continue
                rs = [r for r in sq if r["angle"] == angle and r["extractor"] == e
                      and json.loads(r["value"]) == value]
                share = [r["G"] / r["n_a"] if r["n_a"] else 0.0 for r in rs]
                k = kappa(value)
                mi = median_interval(np.asarray(share) - k, [fid[r["finger"]] for r in rs],
                                     len(fingers), idx)
                ok = mi["hi"] >= 0.0
                area_ok &= ok
                p3["area"].append({"angle": angle, "extractor": e, "rotation_deg": value,
                                   "kappa": k, "median_share": float(np.median(share)),
                                   "median_minus_kappa": mi, "holds": ok,
                                   "hit20": mean_interval(hits(rs, 20),
                                                          [fid[r["finger"]] for r in rs],
                                                          len(fingers), idx)})
    dk = [r for r in rot if r["region"] == "disk"]
    p3["disk_not_whole"] = sum(1 for r in dk if r["G"] != r["n_a"])
    p3["holds"] = p3["symmetric"]["holds"] and area_ok and p3["disk_not_whole"] == 0
    out["P3"] = p3

    # P4
    a1 = [r for r in rot if r["angle"] == "from_x_axis"]
    above = [r for r in a1 if json.loads(r["value"]) > tol]
    below = [r for r in a1 if json.loads(r["value"]) < tol]
    chance_cells, chance_ok = [], True
    for region in ("square", "disk"):
        for e in exts:
            for value in sorted({json.loads(r["value"]) for r in above}):
                rs = [r for r in above if r["region"] == region and r["extractor"] == e
                      and json.loads(r["value"]) == value]
                for K in Ks:
                    mi = mean_interval(hits(rs, K) - chances(rs, K),
                                       [fid[r["finger"]] for r in rs], len(fingers), idx)
                    ok = mi["lo"] <= 0.0 <= mi["hi"]
                    chance_ok &= ok
                    chance_cells.append({"region": region, "extractor": e,
                                         "rotation_deg": value, "K": K,
                                         "hit_minus_chance": mi, "holds": ok})
    out["P4"] = {"above_correct_max": max([r["correct_max"] for r in above] or [0]),
                 "below_bound_ne_present": sum(r["bound_ne_present"] for r in below),
                 "at_chance": chance_cells}
    out["P4"]["holds"] = (out["P4"]["above_correct_max"] == 0 and chance_ok
                          and out["P4"]["below_bound_ne_present"] == 0)

    # P5
    sc = _sel(rows, condition="scale", oracle=False)
    side = float(decl["descriptor"]["square_side_px"])
    small = [r for r in sc if abs(json.loads(r["value"]) - 1.0) * side * math.sqrt(2.0) < tol_d]
    out["P5"] = {"violations": sum(r["scale_violations"] for r in sc),
                 "present_fail_at_small_scales": sum(r["scale_present_fail"] for r in small),
                 "small_scales": sorted({json.loads(r["value"]) for r in small})}
    out["P5"]["holds"] = (out["P5"]["violations"] == 0
                          and out["P5"]["present_fail_at_small_scales"] == 0)

    # P6
    gains, ok_all, order_ok = [], True, True
    for cond in ("crop", "joint", "missing", "spurious"):
        levels = sorted({r["level"] for r in rows if r["condition"] == cond})
        for level in levels:
            for e in exts:
                by_angle = {}
                for region, angle in variants:
                    base = _sel(rows, condition=cond, level=level, oracle=False, region=region,
                                angle=angle, extractor=e)
                    orc = _sel(rows, condition=cond, level=level, oracle=True, region=region,
                               angle=angle, extractor=e)
                    key = lambda r: (r["impression"], r["repeat"])
                    base.sort(key=key)
                    orc.sort(key=key)
                    g = hits(orc, 20) - hits(base, 20)
                    mi = mean_interval(g, [fid[r["finger"]] for r in base], len(fingers), idx)
                    row = {"condition": cond, "level": level, "extractor": e, "region": region,
                           "angle": angle, "gain_hit20": mi,
                           "centre_shift_px": summary([r["centre_shift_px"]
                                                                 for r in base])}
                    if cond in ("crop", "joint"):
                        row["holds"] = mi["lo"] > 0.0
                        ok_all &= row["holds"]
                    by_angle[(region, angle)] = (mi["mean"], g, [fid[r["finger"]] for r in base])
                    gains.append(row)
                if cond in ("crop", "joint"):
                    for region in ("square", "disk"):
                        g2, v2, f2 = by_angle[(region, "around_centre")]
                        for other in ("from_x_axis", "from_minutia_direction"):
                            g1, v1, _ = by_angle[(region, other)]
                            ok = g2 > g1
                            order_ok &= ok
                            gains.append({"condition": cond, "level": level, "extractor": e,
                                          "region": region,
                                          "around_centre_minus": other,
                                          "difference": mean_interval(v2 - v1, f2, len(fingers),
                                                                      idx),
                                          "holds": ok})
    out["P6"] = {"gains": gains, "holds": ok_all and order_ok}
    out["P7"] = {"holds": None, "note": "evaluated by make e1-real, step 6"}
    return out


# ------------------------------------------------------------ outputs
def _csv_gz(path, fields, rows):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=fields, lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow({k: r.get(k) for k in fields})
    data = buf.getvalue().encode("utf-8")
    with open(path, "wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as fp:
            fp.write(data)
    return hashlib.sha256(data).hexdigest()


def _csv(path, fields, rows):
    with open(path, "w", encoding="utf-8", newline="\n") as fp:
        w = csv.DictWriter(fp, fieldnames=fields, lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k) for k in fields})


def figures(out_dir, cells, decl, levels):
    os.makedirs(out_dir, exist_ok=True)
    tol = float(decl["descriptor"]["angle_tolerance_deg"])
    lev = levels["rotation_abs_deg"]
    pick = lambda c: {"region": c["region"], "angle": c["angle"], "extractor": c["extractor"],
                      "hit20": c["hit"]["20"]["mean"], "lo": c["hit"]["20"]["lo"],
                      "hi": c["hit"]["20"]["hi"], "chance20": c["chance"]["20"]}
    rot = [dict(pick(c), rotation_deg=c["value"], tolerance_deg=tol,
                real_p95_deg=lev["p95"], real_max_deg=lev["max"])
           for c in cells if c["condition"] in ("identity", "rotation") and not c["oracle"]]
    for r in rot:
        if r["rotation_deg"] is None:
            r["rotation_deg"] = 0.0
    _csv(os.path.join(out_dir, "hit20_rotation.csv"),
         ("rotation_deg", "region", "angle", "extractor", "hit20", "lo", "hi", "chance20",
          "tolerance_deg", "real_p95_deg", "real_max_deg"), rot)
    sc = [dict(pick(c), scale=c["value"] if c["value"] is not None else 1.0)
          for c in cells if c["condition"] in ("identity", "scale") and not c["oracle"]]
    _csv(os.path.join(out_dir, "hit20_scale.csv"),
         ("scale", "region", "angle", "extractor", "hit20", "lo", "hi", "chance20"), sc)
    orc = [dict(pick(c), condition=c["condition"], level=c["level"], value=c["value"],
                oracle=c["oracle"])
           for c in cells if c["condition"] in e1_copies.ORACLE]
    _csv(os.path.join(out_dir, "hit20_oracle_centre.csv"),
         ("condition", "level", "value", "oracle", "region", "angle", "extractor", "hit20",
          "lo", "hi", "chance20"), orc)


def run_id(subset_id, revision):
    return "%s-%s-E1-%s" % (datetime.date.today().strftime("%Y%m%d"),
                            subset_id.replace("/", "_"), revision[:7])


# ------------------------------------------------------------ the run
def run(repo_root, subset_id, derived_root, log=print):
    if subset_id not in SUBSETS:
        raise ValueError("%s: E1 runs on %s only (Brief RECS-3)" % (subset_id, ", ".join(SUBSETS)))
    started = time.time()
    decl, decl_ref = read_declaration(repo_root)
    res = matching.resolve(repo_root, subset_id)
    log("verifying the manifests")
    verified = matching.verify_manifests_first(
        repo_root, os.path.dirname(os.path.dirname(res["subset_dir"])))
    expected = res["checksum_list"].pop("expected")
    lev_path = os.path.join(e1_levels.output_dir(derived_root, subset_id), "record.json")
    lev_sha = corpus.sha256_of(lev_path)
    with open(lev_path, encoding="utf-8") as fp:
        lev_rec = json.load(fp)
    check_levels(decl, lev_rec, lev_sha)
    e0 = gt.read_published(derived_root, subset_id)
    if e0["record_sha256"] != decl["levels"]["e0_record_sha256"]:
        raise ValueError("the E0 record is not the one the declaration names")
    loaded = {e: cross_extractor._load_input(derived_root, subset_id, e) for e in gt.EXTRACTORS}
    inputs = {e: loaded[e][2] for e in gt.EXTRACTORS}
    for e in gt.EXTRACTORS:
        if inputs[e]["templates_sha256"] != e0["record"]["inputs"][e]["templates_sha256"]:
            raise ValueError("%s: the templates differ from those of the E0 run" % e)
    names = sorted(expected)
    images = gt.load_images({e: loaded[e][0] for e in gt.EXTRACTORS}, names)
    decl["levels"] = dict(decl["levels"], joint_rows=lev_rec["pairs"])
    prm = params(decl)
    variants = [tuple(v) for v in decl["scope"]["variants"]]
    thr = float(decl["descriptor"]["match_ratio_threshold"])

    log("drawing the copies")
    describe_a, centres = {}, {}
    for name in names:
        for e in gt.EXTRACTORS:
            for v, (region, angle) in enumerate(variants):
                describe_a[(name, e, v)] = descriptor.describe(images[name][e]["all"], region,
                                                               angle, prm[0])
            centres[(name, e)] = describe_a[(name, e, 0)]["centre"]
    copies = draw_copies(images, names, decl, centres)
    tasks = [(name, e) for name in names for e in gt.EXTRACTORS]
    _JOB.clear()
    _JOB.update(images=images, copies=copies, params=prm, variants=variants, threshold=thr,
                describe_a=describe_a)
    stops = []
    results = []
    try:
        t0 = time.time()
        results.append(_task(tasks[0]))
        estimate = (time.time() - t0) * len(tasks) / pool.cpus() / 3600.0
        log("first task: %.1f s; estimate %.2f h on %d workers"
            % (time.time() - t0, estimate, pool.cpus()))
        if estimate > float(decl["stop"]["hours"]):
            stops.append("the estimate, %.2f h, exceeds %.0f h" % (estimate, decl["stop"]["hours"]))
        else:
            for k, out in enumerate(pool.run(tasks[1:], _task, SERIAL_VAR)):
                results.append(out)
                if (k + 2) % 20 == 0:
                    log("%d of %d tasks" % (k + 2, len(tasks)))
    finally:
        _JOB.clear()
    rows, trues = [], []
    for task_rows, task_trues in results:
        for r, t in zip(task_rows, task_trues):
            for x in t:
                trues.append(dict(x, trial=len(rows)))
            rows.append(r)
    log("%d trials" % len(rows))

    # gates
    ident = _sel(rows, condition="identity")
    gate = {"trials": len(ident),
            "true_pairs": sum(r["G"] for r in ident),
            "not_exact": sum(r["G"] - r["true_exact"] for r in ident),
            "exempt": sum(r["exempt"] for r in ident),
            "rank_not_1": sum(1 for r in ident if r["G"] >= 1 and r["rank"] != 1)}
    exempt_rows = {(t["trial"]) for t in trues if t["exempt"]}
    not_exact_unexempt = [t for t in trues if rows[t["trial"]]["condition"] == "identity"
                          and not t["exempt"]
                          and not (t["match_ratio"] == 1.0 and t["score_sum"] == 0.0)]
    gate["not_exact_and_not_exempt"] = len(not_exact_unexempt)
    gate["holds"] = gate["not_exact_and_not_exempt"] == 0 and gate["rank_not_1"] == 0
    gate["exempt_trials"] = len(exempt_rows & {k for k, r in enumerate(rows)
                                               if r["condition"] == "identity"})
    if not gate["holds"]:
        stops.append("the identity gate fails")
    over = sum(r["over_bound"] for r in rows)
    if over:
        stops.append("%d true anchor pairs have more correct matches than their bound" % over)

    fingers = sorted({gt.finger_of(n) for n in names}, key=int)
    idx = draws(decl["random"]["seed"], decl["random"]["streams"]["bootstrap"], fingers)
    Ks = [int(k) for k in decl["record"]["K"]]
    cells = tables(rows, fingers, idx, Ks)
    preds = predictions(rows, decl, fingers, idx, variants)
    if not preds["P1"]["holds"]:
        stops.append("P1 fails beyond its allowed cases")

    code, provisional = extraction.provenance()
    code["modules"] = {m: corpus.sha256_of(os.path.join(repo_root, m)) for m in MODULES}
    code["descriptor_kernel"] = descriptor.info()
    code["serial_var"] = SERIAL_VAR
    provisional = (provisional or lev_rec["record"]["provisional"]
                   or e0["record"]["record"]["provisional"]
                   or any(i["extraction_provisional"] for i in inputs.values()))
    out = os.path.join(derived_root, "recs", "e1", subset_id.replace("/", "_"))
    partial = out + ".partial"
    os.makedirs(partial, exist_ok=True)
    rows_sha = _csv_gz(os.path.join(partial, "trials.csv.gz"), ROW_FIELDS, rows)
    trues_sha = _csv_gz(os.path.join(partial, "true_anchor_pairs.csv.gz"), TRUE_FIELDS, trues)
    figures(os.path.join(partial, "figures"), cells, decl, lev_rec["levels"])
    result = {"trials": len(rows), "true_anchor_pairs": len(trues),
              "trials_csv_sha256": rows_sha, "true_anchor_pairs_csv_sha256": trues_sha,
              "identity_gate": gate, "over_bound": over, "stops": stops,
              "predictions": preds, "tables": cells}
    record = {"record": {"kind": "E1 trials", "created": datetime.date.today().isoformat(),
                         "provisional": provisional},
              "declaration": decl_ref,
              "dataset": {"id": subset_id, "manifest": res["corpus_manifest"],
                          "set": res["checksum_list"],
                          "index": {k: {"name": v["name"], "sha256": v["sha256"]}
                                    for k, v in res["index"].items()}},
              "manifests_verified_before_run": verified,
              "inputs": inputs, "code": code,
              "levels": {"record": lev_path.replace(derived_root, "derived"), "sha256": lev_sha},
              "e0": {"record_sha256": e0["record_sha256"]},
              "seed": decl["random"]["seed"], "parameters": dict(decl["descriptor"]),
              "result": result, "wall_seconds": time.time() - started}
    gt._dump(os.path.join(partial, "record.json"), record)
    outcome = settle(out, partial)
    tracked = write_tracked(repo_root, subset_id, record, decl_ref)
    log("%s: %s" % (outcome, out))
    return outcome, out, record, tracked


def settle(out, partial):
    """`published`, `reproduced` (the kept result is the same) or `differs`
    (the new files go to `<out>.differs`)."""
    import shutil
    if not os.path.exists(out):
        os.rename(partial, out)
        return "published"
    with open(os.path.join(out, "record.json"), encoding="utf-8") as a, \
            open(os.path.join(partial, "record.json"), encoding="utf-8") as b:
        same = json.load(a)["result"] == json.load(b)["result"]
    if same:
        shutil.rmtree(partial)
        return "reproduced"
    if os.path.exists(out + ".differs"):
        shutil.rmtree(out + ".differs")
    os.rename(partial, out + ".differs")
    return "differs"


def compact(cells):
    """The cells of the tracked file: hit@1, hit@20 and hit@100 with their
    intervals and chance, the share with G = 0, and the medians."""
    keep = ("1", "20", "100")
    return [{"condition": c["condition"], "level": c["level"], "value": c["value"],
             "oracle": c["oracle"], "region": c["region"], "angle": c["angle"],
             "extractor": c["extractor"], "trials": c["trials"], "share_G0": c["share_G0"],
             "anchor_pairs_undefined": c["anchor_pairs_undefined"],
             "hit": {k: c["hit"][k] for k in keep if k in c["hit"]},
             "chance": {k: c["chance"][k] for k in keep if k in c["chance"]},
             "median_G": c["G"].get("median"), "median_n_a": c["n_a"].get("median"),
             "median_n_b": c["n_b"].get("median"),
             "median_centre_shift_px": c["centre_shift_px"].get("median"),
             "wrong_share_threshold": c["wrong_share_threshold"],
             "wrong_share_one": c["wrong_share_one"],
             "monte_carlo_error_hit20": c.get("monte_carlo_error_hit20")}
            for c in cells]


def write_tracked(repo_root, subset_id, record, decl_ref):
    """runs/<id>/results.json: counts and distributions only."""
    code = record["code"]
    rid = run_id(subset_id, code["revision"])
    d = os.path.join(repo_root, "runs", rid)
    path = os.path.join(d, "results.json")
    res = record["result"]
    tracked = {"run_id": rid, "dataset_id": subset_id, "set": record["dataset"]["set"],
               "protocol_id": "%s v%s" % ("E1-known-transforms", 1),
               "declaration": decl_ref,
               "metric_id": None,
               "statistics": "hit@K and chance as [record] of the declaration defines them; "
                             "not a registered metric",
               "code_revision": code["revision"], "dirty": code["dirty"],
               "provisional": record["record"]["provisional"],
               "seed": record["seed"], "n_trials": res["trials"],
               "n_genuine": 0, "n_impostor": 0,
               "tools": {e: v for e, v in record["inputs"].items()},
               "descriptor_kernel": code["descriptor_kernel"],
               "manifests_verified_before_run": record["manifests_verified_before_run"],
               "levels": record["levels"], "e0": record["e0"],
               "parameters": record["parameters"],
               "identity_gate": res["identity_gate"], "over_bound": res["over_bound"],
               "stops": res["stops"], "predictions": res["predictions"],
               "tables": compact(res["tables"]),
               "wall_seconds": record["wall_seconds"]}
    if os.path.exists(path):
        return path + " (kept; not replaced)"
    os.makedirs(d, exist_ok=True)
    gt._dump(path, tracked)
    return path
