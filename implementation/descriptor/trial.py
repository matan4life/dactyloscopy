"""One trial of E1 (`experiments/E1-known-transforms.toml`): a copy of an
impression, a variant of the descriptor and a centre of b, measured against
the identity copy of the same permutation. Also the reading and the tables
of the trial rows.

P1 and P2 compare the anchor lists of a copy with those of the identity copy
of the same permutation. A difference is allowed when a minutia lies within
EPS of a region boundary, when a tolerance or two scores of the matching lie
within EPS, or, for P1 and `around_centre`, when two anchor pairs with score
sums within EPS swap. Each allowed case is counted.

`task` runs in a worker of the pool; the parent fills `JOB` first.
"""
import csv
import gzip
import json
import math

import numpy as np

from implementation.common import corpus, stats
from implementation.descriptor import descriptor, perturb

EPS = 1e-9
JOB = {}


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


def task(task):
    """Every trial of one impression and extractor."""
    name, e = task
    a = JOB["images"][name][e]["all"]
    prm, variants, thr = JOB["params"], JOB["variants"], JOB["threshold"]
    rows, trues = [], []
    ident = {}
    for c in JOB["copies"][(name, e)]:
        for v, variant in enumerate(variants):
            da = JOB["describe_a"][(name, e, v)]
            for oracle in ((False, True) if c["condition"] in perturb.ORACLE else (False,)):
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
                row.update(impression=name, finger=corpus.finger_of(name), extractor=e,
                           condition=c["condition"], level=c["level"],
                           value=json.dumps(c["value"]), repeat=c["repeat"], oracle=oracle,
                           region=variant[0], angle=variant[1], centre_shift_px=shift,
                           list_check=check, anchors_differ=differ, anchors_allowed=allowed,
                           anchors_failed=failed)
                rows.append(row)
                trues.append(tr)
    return rows, trues


def oracle_pairs(trials, conditions):
    """The E1 trials of `conditions` as (base, oracle) rows of one copy,
    variant and centre."""
    key = lambda r: (r["impression"], r["extractor"], r["condition"], r["level"], r["repeat"],
                     r["region"], r["angle"])
    base = {key(r): r for r in trials if r["condition"] in conditions and not r["oracle"]}
    orc = {key(r): r for r in trials if r["condition"] in conditions and r["oracle"]}
    if base.keys() != orc.keys():
        raise ValueError("a copy lacks its oracle twin")
    return [(base[k], orc[k]) for k in sorted(base)]


def hit1(r):
    return 1.0 if r["rank"] == 1 else 0.0


def hit_table(rows, fingers, idx, Ks):
    if not rows:
        return {"pairs": 0}
    fid = {f: q for q, f in enumerate(fingers)}
    f = [fid[r["finger"]] for r in rows]
    cell = {"pairs": len(rows), "share_G0": float(np.mean([r["G"] == 0 for r in rows])),
            "hit": {}, "chance": {}}
    for K in Ks:
        h = stats.hits(rows, K)
        cell["hit"][str(K)] = stats.mean_interval(h, f, len(fingers), idx)
        cell["chance"][str(K)] = float(stats.chances(rows, K).mean())
    return cell


def read_trials(path):
    with gzip.open(path, "rt", encoding="utf-8", newline="") as fp:
        rows = list(csv.DictReader(fp))
    for r in rows:
        r["rank"] = int(r["rank"]) if r["rank"] else None
        for k in ("n_a", "n_b", "G"):
            r[k] = int(r[k])
        r["oracle"] = r["oracle"] == "True"
    return rows


def s_d(levels_record):
    """s_d = sqrt(2) x sigma_pos_px of the levels record."""
    return math.sqrt(2.0) * float(levels_record["levels"]["sigma_pos_px"])
