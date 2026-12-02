"""E0: the ground truth for the genuine pairs of one subset.

`experiments/E0-ground-truth.toml` declares every rule, and this module
carries them out. The steps are those of Brief RECS-1b, version 4:

1. direct alignment of each pair with each extractor (`alignment.search`);
2. the tolerances: a measuring pass gives the widths of the true-pair
   residuals, and a tolerance is k times a width; the grid k x alpha runs
   every step again, and the stability rule compares the runs;
3. exclusive support (`rigid.exclusive`, `alignment.distinct`);
4. the chance level k_min from the impostor pairs, and the edge classes;
5. the finger map (`finger_map`);
6. the accuracy of the map by leave-one-out;
7. the provenance of each pair and its ground-truth transform;
8. the true pairs, the contamination and the transitivity;
9. one record for each pair.

The run reads the templates that `make extract` keeps and the mindtct
quality maps beside them. It writes under `derived/recs/gt/<subset>/`.
The summary carries counts and distributions only: no position and no angle
of a minutia.

Random draws use three generators, `default_rng([seed, k])`: k = 0 for the
impostor sample, 1 for the other finger of the contamination, 2 for the
audit. A draw happens in the parent process, in pair order.
"""
import datetime
import hashlib
import json
import os
import shutil
import time
import tomllib

import numpy as np

from implementation.alignment import alignment, kernels
from implementation.common import corpus, matching, pool, rigid
from implementation.extraction import cross_extractor, extraction
from implementation.studies.ground_truth import finger_map

DECLARATION = "experiments/E0-ground-truth.toml"
SERIAL_VAR = "GT_SERIAL"
EXTRACTORS = cross_extractor.EXTRACTORS
KEEP = 30        # hypotheses kept per genuine search for the distinct ones
BLOCK = 8        # px: the block of the mindtct maps, MAP_BLOCKSIZE_V2
TYPED = ("ending", "bifurcation")
RAYLEIGH_MEDIAN = float(np.sqrt(2.0 * np.log(2.0)))  # median / sigma, 2-D distance
MAD_TO_SIGMA = 1.4826                                # sigma / MAD, normal
MODULES = (
    "implementation/studies/ground_truth/ground_truth.py",
    "implementation/alignment/alignment.py",
    "implementation/alignment/kernels.py",
    "implementation/common/rigid.py",
    "implementation/studies/ground_truth/finger_map.py",
    "implementation/extraction/cross_extractor.py",
    "implementation/extraction/extraction.py",
    "implementation/extraction/iso_xyt.py",
    "implementation/common/corpus.py",
    "implementation/common/matching.py",
    "implementation/common/manifest_verify.py",
    "implementation/common/pool.py",
)


# ------------------------------------------------------------- the inputs
def read_declaration(repo_root):
    """The declaration and its sha256, whatever its status."""
    with open(os.path.join(repo_root, DECLARATION), "rb") as fp:
        raw = fp.read()
    return tomllib.loads(raw.decode("utf-8")), {
        "path": DECLARATION, "sha256": hashlib.sha256(raw).hexdigest()}


def declaration(repo_root):
    """The declaration and its sha256. Refuses a declaration that the owner
    has not approved."""
    decl, ref = read_declaration(repo_root)
    if decl["declaration"]["status"] != "approved":
        raise ValueError("%s: status is %r, not 'approved'"
                         % (DECLARATION, decl["declaration"]["status"]))
    return decl, ref


def finger_of(name):
    return name.split("_")[0]


def impression_of(name):
    return int(os.path.splitext(name)[0].split("_")[1])


def read_foreground(directory, stem, width, height):
    """The blocks of the mindtct quality map with a value of at least 1."""
    with open(os.path.join(directory, stem + ".qm"), encoding="ascii") as fp:
        q = np.array([[int(v) for v in ln.split()] for ln in fp if ln.strip()])
    want = (-(-height // BLOCK), -(-width // BLOCK))
    if q.shape != want:
        raise ValueError("%s.qm: %s blocks, the image gives %s"
                         % (stem, q.shape, want))
    return q >= 1


def in_foreground(img, P):
    """For points in the .xyt frame: is each in a foreground block?"""
    P = np.asarray(P, float).reshape(-1, 2)
    col = np.floor(P[:, 0] / BLOCK).astype(int)
    row = np.floor((img["height"] - P[:, 1]) / BLOCK).astype(int)
    fg = img["fg"]
    ok = (col >= 0) & (row >= 0) & (col < fg.shape[1]) & (row < fg.shape[0])
    out = np.zeros(len(P), bool)
    out[ok] = fg[row[ok], col[ok]]
    return out


def foreground_points(img):
    """The centres of the foreground blocks, in the .xyt frame."""
    r, c = np.nonzero(img["fg"])
    return np.stack([c * BLOCK + BLOCK / 2.0,
                     img["height"] - (r * BLOCK + BLOCK / 2.0)], 1)


def load_images(dirs, names):
    """The minutiae and the foreground of each image."""
    images = {}
    for name in names:
        stem = os.path.splitext(name)[0]
        rows_m, size = cross_extractor.read_mindtct(dirs["mindtct"], stem)
        rows_i, size_i = cross_extractor.read_iso(dirs["iso-extract"], stem)
        if size != size_i:
            raise ValueError("%s: image size %s and %s" % (stem, size, size_i))
        iso = rigid.minutiae(rows_i)
        typed = np.array([r[3] in TYPED for r in rows_i], bool)
        images[name] = {
            "height": size[1],
            "fg": read_foreground(dirs["mindtct"], stem, *size),
            "mindtct": {"all": rigid.minutiae(rows_m),
                        "align": rigid.minutiae(rows_m),
                        "kind": [r[3] for r in rows_m]},
            "iso-extract": {"all": iso, "align": rigid.subset(iso, typed),
                            "kind": [r[3] for r in rows_i]}}
    return images


# ---------------------------------------------------------- the tolerances
def tolerances(tol):
    """A tolerance for each extractor, {e: (position, direction)}, from such
    a dict or from one (position, direction) pair for both."""
    if isinstance(tol, dict):
        return {e: (float(tol[e][0]), float(tol[e][1])) for e in EXTRACTORS}
    return {e: (float(tol[0]), float(tol[1])) for e in EXTRACTORS}


def position_of(tol):
    """The position tolerance, one value for both extractors."""
    vals = {p for p, _ in tolerances(tol).values()}
    if len(vals) != 1:
        raise ValueError("the position tolerance differs between extractors")
    return vals.pop()


# -------------------------------------------------------------- the search
_JOB = {}


def _search_one(task):
    k, e = task
    a, b = _JOB["pairs"][k]
    r = alignment.search(_JOB["images"][a][e]["align"],
                         _JOB["images"][b][e]["align"],
                         *_JOB["tol"][e], keep=_JOB["keep"])
    return r if _JOB["full"] else {"n": r["n"]}


def search_all(images, pairs, tol, keep=0, full=True):
    """`alignment.search` for every pair and extractor, keyed (k, e)."""
    _JOB.clear()
    _JOB.update(images=images, pairs=pairs, tol=tolerances(tol), keep=keep,
                full=full)
    tasks = [(k, e) for k in range(len(pairs)) for e in EXTRACTORS]
    try:
        return dict(zip(tasks, pool.run(tasks, _search_one, SERIAL_VAR)))
    finally:
        _JOB.clear()


# ------------------------------------------------------------- the helpers
def dist(values):
    v = np.asarray([x for x in values if x is not None], float)
    if not len(v):
        return {"n": 0}
    q = np.percentile(v, [0, 5, 25, 50, 75, 95, 100])
    return {"n": int(len(v)), "min": float(q[0]), "p05": float(q[1]),
            "p25": float(q[2]), "median": float(q[3]), "p75": float(q[4]),
            "p95": float(q[5]), "max": float(q[6]), "mean": float(v.mean())}


def histogram(counts):
    vals, n = np.unique(np.asarray(counts, int), return_counts=True)
    return {str(int(v)): int(c) for v, c in zip(vals, n)}


def zone(images, a, b, T):
    """The minutiae of a, both extractors, whose image under T lies in the
    foreground of b."""
    P = np.vstack([images[a][e]["all"].p for e in EXTRACTORS])
    return P[in_foreground(images[b], rigid.apply(T, P))]


def overlap_share(images, a, b, T):
    P = foreground_points(images[a])
    if not len(P):
        return 0.0
    return float(in_foreground(images[b], rigid.apply(T, P)).mean())


def _disp(T1, T2, P):
    d = rigid.displacement(T1, T2, P)
    if not len(d):
        return None
    return {"median": float(np.median(d)), "p90": float(np.percentile(d, 90))}


def _match_both(images, a, b, T, tol):
    tol = tolerances(tol)
    sets = {e: rigid.match(T, images[a][e]["align"], images[b][e]["align"], *tol[e])
            for e in EXTRACTORS}
    pa = np.vstack([images[a][e]["align"].p[sets[e][:, 0]] for e in EXTRACTORS])
    qb = np.vstack([images[b][e]["align"].p[sets[e][:, 1]] for e in EXTRACTORS])
    return pa, qb


def joint(images, a, b, T0, tol):
    """One least-squares fit on the matches of both extractors under T0, and
    the matched points under the fitted transform."""
    pa, qb = _match_both(images, a, b, T0, tol)
    T = rigid.fit(pa, qb) or tuple(T0)
    pa, qb = _match_both(images, a, b, T, tol)
    return T, pa, qb


def disagrees(images, a, b, T2, T1, tol, kmin=None):
    """Step 3: T1 and T2 disagree when the median displacement between them
    on the zone minutiae is above the position tolerance, from the zone of
    either transform. `kmin` is not used; version 3 used it."""
    limit = position_of(tol)
    for T in (T1, T2):
        pts = zone(images, a, b, T)
        if len(pts) and float(np.median(rigid.displacement(T1, T2, pts))) > limit:
            return True
    return False


def true_match(T, A, B, kinds_a, kinds_b, tau, tol_d):
    """Step 8: the true pairs under T. The pairs inside `tau` by position
    whose residual angle is inside `tol_d`, with no half turn; a pair with a
    minutia without a type needs the position only. Of these, the mutual
    nearest neighbours by position; a tie takes the lower index."""
    if not len(A.p) or not len(B.p):
        return np.zeros((0, 2), int)
    pa = rigid.apply(T, A.p)
    d = np.hypot(pa[:, None, 0] - B.p[None, :, 0], pa[:, None, 1] - B.p[None, :, 1])
    angle_ok = np.abs(rigid.wrap(B.t[None, :] - A.t[:, None] - T[0])) <= tol_d
    typed_a = np.array([k in TYPED for k in kinds_a], bool).reshape(-1)
    typed_b = np.array([k in TYPED for k in kinds_b], bool).reshape(-1)
    exempt = ~typed_a[:, None] | ~typed_b[None, :]
    dm = np.where((d <= tau) & (angle_ok | exempt), d, np.inf)
    ja, ib = dm.argmin(1), dm.argmin(0)
    rows = np.arange(len(pa))
    keep = np.isfinite(dm[rows, ja]) & (ib[ja] == rows)
    i = np.nonzero(keep)[0]
    return np.stack([i, ja[i]], 1)


def kinds(images, name, e):
    """The types of the minutiae of one image; made-up inputs without types
    count as typed."""
    got = images[name][e].get("kind")
    return got if got is not None else ["ending"] * len(images[name][e]["all"].p)


def strong(g, k):
    """The hypotheses of one search that reach k: the best, then the
    distinct ones."""
    if g["n"] < k:
        return []
    return [g["T"]] + [c["T"] for c in alignment.distinct(g, k)]


# ------------------------------------------------------------ the residuals
def residuals(images, pairs, gen, kmin, tol_p, window):
    """Report only: the distances of the mutual nearest pairs, by position,
    up to `window`, on the reliable edges under their best transform."""
    out = {}
    for e in EXTRACTORS:
        rs = []
        for k, (a, b) in enumerate(pairs):
            g = gen[(k, e)]
            if alignment.edge_class(g["n"], g["n2"], kmin[e]) != "reliable":
                continue
            A, B = images[a][e]["align"], images[b][e]["align"]
            m = rigid.match(g["T"], A, B, window)
            if len(m):
                pa = rigid.apply(g["T"], A.p[m[:, 0]])
                rs.append(np.hypot(*(pa - B.p[m[:, 1]]).T))
        r = np.concatenate(rs) if rs else np.zeros(0)
        out[e] = {"window_px": window, "edges": len(rs), "pairs": int(len(r)),
                  "within_tolerance": int((r <= tol_p).sum()),
                  "beyond_tolerance": int((r > tol_p).sum()),
                  "distance_px": dist(r)}
    return out


# ------------------------------------------------------- steps 3 to 9
_EVAL = {}


def _finger_task(f):
    J = _EVAL
    return finger_steps(J["images"], J["pairs"], J["fingers"][f], J["gen"],
                        J["kmin"], J["tol"], J["taus"], J["tau_keys"])


def finger_steps(images, pairs, ks, gen, kmin, tol, taus, tau_keys):
    """Steps 3 to 8 for the pairs `ks` of one finger, without the
    contamination, whose draws happen in the parent."""
    delta = position_of(tol)

    # steps 3 and 4: classes and the edge decision
    edges = []
    for k in ks:
        a, b = pairs[k]
        g = {e: gen[(k, e)] for e in EXTRACTORS}
        cls = {e: alignment.edge_class(g[e]["n"], g[e]["n2"], kmin[e])
               for e in EXTRACTORS}
        info = {"k": k, "a": a, "b": b, "class": cls, "status": "weak"}
        reliable = [e for e in EXTRACTORS if cls[e] == "reliable"]
        if len(reliable) == 2:
            info["agreement"] = _disp(g["mindtct"]["T"], g["iso-extract"]["T"],
                                      zone(images, a, b, g["mindtct"]["T"]))
        if reliable:
            e0 = max(reliable, key=lambda e: (g[e]["n"], -EXTRACTORS.index(e)))
            T, pa, qb = joint(images, a, b, g[e0]["T"], tol)
            against = [H for e in EXTRACTORS for H in strong(g[e], kmin[e])]
            contra = any(disagrees(images, a, b, H, T, tol) for H in against)
            info.update(status="flagged" if contra else "map", T=T, pa=pa, qb=qb,
                        edge_from=e0)
        elif "ambiguous" in cls.values():
            info["status"] = "ambiguous"
        edges.append(info)

    # steps 5 and 6: the map of the finger
    nodes = sorted({n for i in edges for n in (i["a"], i["b"])}, key=impression_of)

    def as_edge(i):
        return {"a": i["a"], "b": i["b"], "T": i["T"], "weight": len(i["pa"]),
                "pa": i["pa"], "qb": i["qb"], "k": i["k"]}

    in_map = [as_edge(i) for i in edges if i["status"] == "map"]
    poses, comps = finger_map.fit(nodes, in_map, delta)
    added = []
    for i in edges:
        if i["status"] != "ambiguous" or not finger_map.same_component(
                comps, i["a"], i["b"]):
            continue
        Tm = finger_map.transform(poses, i["a"], i["b"])
        pts = zone(images, i["a"], i["b"], Tm)
        cands = [(e, H) for e in EXTRACTORS if i["class"][e] == "ambiguous"
                 for H in strong(gen[(i["k"], e)], kmin[e])]
        score = [np.median(rigid.displacement(H, Tm, pts)) if len(pts)
                 else np.inf for _, H in cands]
        e_h, H = cands[int(np.argmin(score))]
        T, pa, qb = joint(images, i["a"], i["b"], H, tol)
        i.update(status="map (resolved)", T=T, pa=pa, qb=qb, edge_from=e_h)
        added.append(as_edge(i))
    if added:
        poses, comps = finger_map.fit(nodes, in_map + added, delta)
    all_map = in_map + added
    pts = [zone(images, e["a"], e["b"], e["T"]) for e in all_map]
    first = finger_map.leave_one_out(nodes, all_map, delta, pts)
    by_k = {i["k"]: i for i in edges}
    kept, kept_pts = [], []
    for e, v, p in zip(all_map, first, pts):
        if v is None or v > delta:
            by_k[e["k"]].update(status="disputed", disputed_leave_one_out_px=v)
        else:
            kept.append(e)
            kept_pts.append(p)
    if len(kept) < len(all_map):
        poses, comps = finger_map.fit(nodes, kept, delta)
        all_map = kept
        loo = dict(zip([e["k"] for e in kept],
                       finger_map.leave_one_out(nodes, kept, delta, kept_pts)))
    else:
        loo = dict(zip([e["k"] for e in all_map], first))
    shares = {e["k"]: overlap_share(images, e["a"], e["b"], e["T"]) for e in all_map}

    # step 7: provenance and the ground-truth transform
    for info in edges:
        a, b = info["a"], info["b"]
        if not finger_map.same_component(comps, a, b):
            info.update(provenance=None, reason="not in one component")
            continue
        Tm = finger_map.transform(poses, a, b)
        info["map_transform"] = Tm
        if info["status"].startswith("map"):
            info["edge_vs_map"] = _disp(info["T"], Tm, zone(images, a, b, info["T"]))
            if not disagrees(images, a, b, Tm, info["T"], tol):
                info.update(provenance="direct", T_gt=info["T"], reason=None)
                continue
            info["reason"] = "disagrees with the map"
        else:
            info["reason"] = info["status"]
        info.update(provenance="map-only", T_gt=Tm)

    # step 8: true pairs and transitivity
    lists = {}
    for info in edges:
        a, b = info["a"], info["b"]
        info["true_pairs"] = {e: {} for e in EXTRACTORS}
        if info["provenance"] is None:
            continue
        T = info["T_gt"]
        lists[info["k"]] = {e: {} for e in EXTRACTORS}
        for e in EXTRACTORS:
            A, B = images[a][e]["all"], images[b][e]["all"]
            ka, kb = kinds(images, a, e), kinds(images, b, e)
            for tau, key in zip(taus, tau_keys):
                m = true_match(T, A, B, ka, kb, tau, tolerances(tol)[e][1])
                info["true_pairs"][e][key] = int(len(m))
                lists[info["k"]][e][key] = m.tolist()
        info["overlap_share"] = overlap_share(images, a, b, T)
        info["centroid_drift_px"] = {
            e: float(np.hypot(*(rigid.apply(T, images[a][e]["all"].p.mean(0)[None])[0]
                                - images[b][e]["all"].p.mean(0))))
            for e in EXTRACTORS}

    by_pair = {(i["a"], i["b"]): i for i in edges if i["provenance"]}
    trans = {e: {"all direct": {"chains": 0, "errors": 0, "misses": 0},
                 "any map-only": {"chains": 0, "errors": 0, "misses": 0}}
             for e in EXTRACTORS}

    def partner(u, v, e):
        if (u, v) in by_pair:
            return {i: j for i, j in lists[by_pair[(u, v)]["k"]][e]["delta"]}
        if (v, u) in by_pair:
            return {j: i for i, j in lists[by_pair[(v, u)]["k"]][e]["delta"]}
        return None

    def prov(u, v):
        return (by_pair.get((u, v)) or by_pair.get((v, u)))["provenance"]

    for x in range(len(nodes)):
        for y in range(x + 1, len(nodes)):
            for z in range(y + 1, len(nodes)):
                u, v, w = nodes[x], nodes[y], nodes[z]
                for e in EXTRACTORS:
                    uv, vw, uw = partner(u, v, e), partner(v, w, e), partner(u, w, e)
                    if uv is None or vw is None or uw is None:
                        continue
                    group = ("all direct" if all(prov(*p) == "direct" for p in
                                                 ((u, v), (v, w), (u, w)))
                             else "any map-only")
                    cell = trans[e][group]
                    for i, j in uv.items():
                        if j not in vw:
                            continue
                        cell["chains"] += 1
                        if i not in uw:
                            cell["misses"] += 1
                        elif uw[i] != vw[j]:
                            cell["errors"] += 1

    for info in edges:
        info.pop("pa", None)
        info.pop("qb", None)
    return {"infos": {i["k"]: i for i in edges}, "loo": loo, "lists": lists,
            "shares": shares, "trans": trans}


def evaluate(images, pairs, gen, kmin, tol, decl, seed):
    """Steps 3 to 9 for one chance level. Returns the per-pair records, the
    true-pair lists and the summary blocks."""
    delta = position_of(tol)
    taus = [delta] + [float(v) for v in decl["true_pairs"]["tau_px_sensitivity"]]
    tau_keys = ["delta"] + ["%g" % v for v in taus[1:]]

    fingers = {}
    for k, (a, b) in enumerate(pairs):
        fingers.setdefault(finger_of(a), []).append(k)
    _EVAL.clear()
    _EVAL.update(images=images, pairs=pairs, gen=gen, kmin=kmin, tol=tol,
                 taus=taus, tau_keys=tau_keys, fingers=fingers)
    try:
        done = list(pool.run(list(fingers), _finger_task, SERIAL_VAR))
    finally:
        _EVAL.clear()
    infos, loo, lists, shares = {}, {}, {}, {}
    trans = {e: {"all direct": {"chains": 0, "errors": 0, "misses": 0},
                 "any map-only": {"chains": 0, "errors": 0, "misses": 0}}
             for e in EXTRACTORS}
    for got in done:
        infos.update(got["infos"])
        loo.update(got["loo"])
        lists.update(got["lists"])
        shares.update(got["shares"])
        for e in EXTRACTORS:
            for g, cell in got["trans"][e].items():
                for key, v in cell.items():
                    trans[e][g][key] += v
    edges = [infos[k] for k in range(len(pairs))]

    # step 8, contamination: the draws happen here, in pair order
    rng = np.random.default_rng([seed, 1])
    names = sorted(images)
    for info in edges:
        if info["provenance"] is None:
            continue
        a, b, T = info["a"], info["b"], info["T_gt"]
        others = [n for n in names if finger_of(n) != finger_of(a)]
        other = others[int(rng.integers(len(others)))]
        info["contamination"] = {e: {} for e in EXTRACTORS}
        for e in EXTRACTORS:
            B, C = images[b][e]["all"], images[other][e]["all"]
            inside = in_foreground(images[b], rigid.apply(T, C.p))
            C = rigid.subset(C, inside)
            kc = [kinds(images, other, e)[i] for i in np.nonzero(inside)[0]]
            kb = kinds(images, b, e)
            for tau, key in zip(taus, tau_keys):
                info["contamination"][e][key] = int(len(
                    true_match(T, C, B, kc, kb, tau, tolerances(tol)[e][1])))

    # step 6, the pass rule, over all fingers
    with_loo = [i for i in edges if loo.get(i["k"]) is not None]
    by_share = sorted(with_loo, key=lambda i: (shares[i["k"]], i["k"]))
    small = by_share[:max(1, len(by_share) // 2)] if by_share else []
    p95 = lambda xs: float(np.percentile(xs, 95)) if xs else None  # noqa: E731
    loo_all = p95([loo[i["k"]] for i in with_loo])
    loo_small = p95([loo[i["k"]] for i in small])
    passes = (loo_all is not None and loo_small is not None
              and loo_all <= delta and loo_small <= delta)

    records = []
    for info in edges:
        k = info["k"]
        g = {e: gen[(k, e)] for e in EXTRACTORS}
        records.append({
            "a": info["a"], "b": info["b"], "edge_status": info["status"],
            "provenance": info["provenance"], "reason": info.get("reason"),
            "transform": info.get("T_gt"), "edge_from": info.get("edge_from"),
            "map_transform": info.get("map_transform"),
            "disputed_leave_one_out_px": info.get("disputed_leave_one_out_px"),
            "per_extractor": {e: {
                "best_transform": g[e]["T"],
                "n_star": g[e]["n"], "n2": g[e]["n2"],
                "margin": g[e]["n"] - g[e]["n2"], "rms_px": g[e]["rms"],
                "class": info["class"][e],
                "true_pairs": info["true_pairs"][e],
                "centroid_drift_px": info.get("centroid_drift_px", {}).get(e)}
                for e in EXTRACTORS},
            "overlap_share": info.get("overlap_share"),
            "leave_one_out_px": loo.get(k),
            "agreement": info.get("agreement"),
            "edge_vs_map": info.get("edge_vs_map"),
            "contamination": info.get("contamination")})

    def count(key, rs):
        out = {}
        for r in rs:
            out[str(r[key])] = out.get(str(r[key]), 0) + 1
        return dict(sorted(out.items()))

    with_gt = [r for r in records if r["provenance"]]
    main = with_gt if passes else [r for r in with_gt if r["provenance"] == "direct"]
    summary = {
        "k_min": kmin,
        "edge_status": count("edge_status", records),
        "classes": {e: {c: sum(r["per_extractor"][e]["class"] == c for r in records)
                        for c in ("reliable", "ambiguous", "weak")}
                    for e in EXTRACTORS},
        "provenance": count("provenance", records),
        "reason_for_map_only": count("reason", [r for r in records
                                                if r["provenance"] == "map-only"]),
        "map": {"leave_one_out_px": dist([loo.get(r["k"]) for r in edges]),
                "p95_all_px": loo_all, "p95_smaller_overlap_half_px": loo_small,
                "edges_with_a_value": len(with_loo),
                "bridges": sum(1 for i in edges if i["k"] in loo and loo[i["k"]] is None),
                "passes": passes},
        "eligible_by_the_map_rule": {
            "rule": ("every pair with a ground truth" if passes else "direct pairs only")
                    + "; before the stability classification",
            "pairs": len(main)},
        "distributions": {
            "n_star": {e: dist(r["per_extractor"][e]["n_star"] for r in records)
                       for e in EXTRACTORS},
            "margin": {e: dist(r["per_extractor"][e]["margin"] for r in records)
                       for e in EXTRACTORS},
            "rms_px": {e: dist(r["per_extractor"][e]["rms_px"] for r in records)
                       for e in EXTRACTORS},
            "agreement_median_px": dist((r["agreement"] or {}).get("median")
                                        for r in records),
            "agreement_p90_px": dist((r["agreement"] or {}).get("p90") for r in records),
            "edge_vs_map_median_px": dist((r["edge_vs_map"] or {}).get("median")
                                          for r in records),
            "edge_vs_map_p90_px": dist((r["edge_vs_map"] or {}).get("p90")
                                       for r in records),
            "overlap_share": {p: dist(r["overlap_share"] for r in with_gt
                                      if r["provenance"] == p)
                              for p in ("direct", "map-only")},
            "centroid_drift_px": {e: dist(r["per_extractor"][e]["centroid_drift_px"]
                                          for r in with_gt) for e in EXTRACTORS}},
        "true_pairs": {e: {key: {"all": dist(r["per_extractor"][e]["true_pairs"][key]
                                            for r in with_gt),
                                 "direct": dist(r["per_extractor"][e]["true_pairs"][key]
                                                for r in with_gt
                                                if r["provenance"] == "direct"),
                                 "map-only": dist(r["per_extractor"][e]["true_pairs"][key]
                                                  for r in with_gt
                                                  if r["provenance"] == "map-only")}
                           for key in tau_keys} for e in EXTRACTORS},
        "contamination": {e: {key: _share(with_gt, e, key) for key in tau_keys}
                          for e in EXTRACTORS},
        "transitivity_at_delta": trans,
    }
    for r, info in zip(records, edges):
        r.pop("k", None)
    return records, lists, summary


def _share(rs, e, key):
    chance = [r["contamination"][e][key] for r in rs]
    true = [r["per_extractor"][e]["true_pairs"][key] for r in rs]
    if not true or not np.mean(true):
        return {"pairs": len(true)}
    return {"pairs": len(true), "mean_chance": float(np.mean(chance)),
            "mean_true": float(np.mean(true)),
            "share": float(np.mean(chance) / np.mean(true))}


# ------------------------------------------------- widths and the grid checks
def widths(images, pairs, gen, kmin):
    """The widths of the true-pair residuals: the matches of the reliable
    edges under their best transform. One position sigma for both
    extractors, one direction sigma for each."""
    r_all, x_by = [], {e: [] for e in EXTRACTORS}
    for k, (a, b) in enumerate(pairs):
        for e in EXTRACTORS:
            g = gen[(k, e)]
            if alignment.edge_class(g["n"], g["n2"], kmin[e]) != "reliable":
                continue
            m = np.asarray(g["matches"], int).reshape(-1, 2)
            if not len(m):
                continue
            A, B = images[a][e]["align"], images[b][e]["align"]
            pa = rigid.apply(g["T"], A.p[m[:, 0]])
            r_all.append(np.hypot(*(pa - B.p[m[:, 1]]).T))
            x_by[e].append(rigid.wrap(B.t[m[:, 1]] - A.t[m[:, 0]] - g["T"][0]))
    r = np.concatenate(r_all) if r_all else np.zeros(0)
    out = {"position_pairs": int(len(r)),
           "position_median_px": float(np.median(r)) if len(r) else None,
           "position_sigma_px": float(np.median(r) / RAYLEIGH_MEDIAN) if len(r) else None,
           "direction": {}}
    for e in EXTRACTORS:
        x = np.concatenate(x_by[e]) if x_by[e] else np.zeros(0)
        mad = float(np.median(np.abs(x - np.median(x)))) if len(x) else None
        out["direction"][e] = {"pairs": int(len(x)), "mad_deg": mad,
                               "sigma_deg": None if mad is None else MAD_TO_SIGMA * mad}
    return out


def apart(images, a, b, T1, T2):
    """The larger, over the zones of T1 and T2, median displacement of the
    zone minutiae between T1 and T2; 0 when both zones are empty."""
    out = 0.0
    for T in (T1, T2):
        pts = zone(images, a, b, T)
        if len(pts):
            out = max(out, float(np.median(rigid.displacement(T1, T2, pts))))
    return out


def stability(images, runs, main_key, limit):
    """[stability], version 5: a pair or an impression is unstable when two
    runs in which it has a ground truth, or a place on the map, put it more
    than `limit` apart. Losing the ground truth in some runs is coverage."""
    keys = list(runs)
    main = runs[main_key]
    pairs = {}
    for k, r in enumerate(main):
        have = [key for key in keys if runs[key][k]["provenance"]]
        T = {key: tuple(runs[key][k]["transform"]) for key in have}
        worst, where = 0.0, None
        for x in range(len(have)):
            for y in range(x + 1, len(have)):
                d = apart(images, r["a"], r["b"], T[have[x]], T[have[y]])
                if d > worst:
                    worst, where = d, [have[x], have[y]]
        pairs[k] = {"stable": worst <= limit, "largest_px": worst, "runs": where,
                    "runs_with_a_ground_truth": len(have),
                    "why": None if worst <= limit else "the transform moves"}
    names = sorted({n for r in main for n in (r["a"], r["b"])})
    impressions = {}
    for v in names:
        mine = [k for k, r in enumerate(main) if v in (r["a"], r["b"])]
        on_map = [key for key in keys if any(runs[key][k]["map_transform"] for k in mine)]
        worst, where = 0.0, None
        for x in range(len(on_map)):
            for y in range(x + 1, len(on_map)):
                disps = []
                for k in mine:
                    t1 = runs[on_map[x]][k]["map_transform"]
                    t2 = runs[on_map[y]][k]["map_transform"]
                    if t1 and t2:
                        disps.append(apart(images, main[k]["a"], main[k]["b"],
                                           tuple(t1), tuple(t2)))
                if disps and float(np.median(disps)) > worst:
                    worst, where = float(np.median(disps)), [on_map[x], on_map[y]]
        impressions[v] = {"stable": worst <= limit, "largest_px": worst, "runs": where,
                          "runs_on_the_map": len(on_map),
                          "why": None if worst <= limit else "its position moves"}
    return pairs, impressions


# ------------------------------------------------------------------ the run
def output_dir(derived_root, subset_id):
    return os.path.join(derived_root, "recs", "gt", subset_id.replace("/", "_"))


def read_published(derived_root, subset_id):
    """The published outputs of a run: `record`, `pairs`, `true_pairs` and
    `grid_pairs`, and the sha256 of the record."""
    d = output_dir(derived_root, subset_id)
    out = {}
    for name in ("record", "pairs", "true_pairs", "grid_pairs"):
        with open(os.path.join(d, name + ".json"), encoding="utf-8") as fp:
            out[name] = json.load(fp)
    out["record_sha256"] = corpus.sha256_of(os.path.join(d, "record.json"))
    return out


def _run_key(k, alpha):
    return "k=%g alpha=%g" % (k, alpha)


def build(images, pairs, impostors, decl, seed, log=print):
    """Every step on in-memory inputs. Returns the result block, the
    per-pair records and the true-pair lists of the main run."""
    t = decl["tolerances"]
    result = {"pairs": len(pairs), "impostor_pairs": len(impostors), "stops": []}

    # the measuring pass
    tol0 = (float(t["measuring_position_px"]), float(t["measuring_direction_deg"]))
    alpha = decl["chance"]["alpha"]
    log("  measuring pass at %g px / %g deg" % tol0)
    gen0 = search_all(images, pairs, tol0)
    log("    genuine searches done")
    imp0 = search_all(images, impostors, tol0, full=False)
    log("    impostor searches done")
    kmin0 = {e: alignment.k_min([imp0[(k, e)]["n"] for k in range(len(impostors))],
                                alpha) for e in EXTRACTORS}
    w = widths(images, pairs, gen0, kmin0)
    result["measuring_pass"] = {"tolerance": {"position_px": tol0[0],
                                              "direction_deg": tol0[1]},
                                "k_min": kmin0, "widths": w}
    del gen0, imp0

    k_main = float(t["k"])
    ks = [k_main] + [float(v) for v in t["k_sensitivity"]]
    alphas = [alpha] + list(decl["chance"]["alpha_sensitivity"])
    main_key = _run_key(k_main, alpha)
    runs, grid, grid_pairs = {}, {}, {}
    for k in ks:
        tol = {e: (k * w["position_sigma_px"], k * w["direction"][e]["sigma_deg"])
               for e in EXTRACTORS}
        log("  k %g: %s" % (k, {e: tuple(round(v, 3) for v in tol[e])
                                for e in EXTRACTORS}))
        gen = search_all(images, pairs, tol, keep=KEEP)
        log("    genuine searches done")
        imp = search_all(images, impostors, tol, full=False)
        log("    impostor searches done")
        counts = {e: [imp[(i, e)]["n"] for i in range(len(impostors))]
                  for e in EXTRACTORS}
        for a in alphas:
            kmin = {e: alignment.k_min(counts[e], a) for e in EXTRACTORS}
            key = _run_key(k, a)
            log("    alpha %g, k_min %s" % (a, kmin))
            records, lists, summary = evaluate(images, pairs, gen, kmin, tol, decl, seed)
            runs[key] = records
            grid_pairs[key] = [{f: r[f] for f in ("a", "b", "edge_status", "provenance",
                                                  "reason", "transform", "edge_from",
                                                  "map_transform")}
                               | {"per_extractor": {e: {f: r["per_extractor"][e][f] for f in
                                                        ("best_transform", "n_star", "n2",
                                                         "class")}
                                                    for e in EXTRACTORS}}
                               for r in records]
            grid[key] = {"k": k, "alpha": a,
                         "tolerance": {e: {"position_px": tol[e][0],
                                           "direction_deg": tol[e][1]}
                                       for e in EXTRACTORS},
                         "k_min": kmin, "impostor_max": {e: max(counts[e])
                                                         for e in EXTRACTORS},
                         "edge_status": summary["edge_status"],
                         "provenance": summary["provenance"],
                         "map": summary["map"],
                         "eligible_by_the_map_rule": summary["eligible_by_the_map_rule"],
                         "true_pairs_at_tau": {e: summary["true_pairs"][e]["delta"]["all"]
                                               for e in EXTRACTORS}}
            if key == main_key:
                main = {"records": records, "lists": lists, "summary": summary,
                        "tol": tol, "kmin": kmin, "counts": counts,
                        "residuals": residuals(images, pairs, gen, kmin,
                                               position_of(tol),
                                               float(t["report_window_px"]))}
        del gen, imp

    tol = main["tol"]
    result["k"] = k_main
    result["alpha"] = alpha
    result["tolerance"] = {e: {"position_px": tol[e][0], "direction_deg": tol[e][1]}
                           for e in EXTRACTORS}
    result["impostor_counts"] = {e: histogram(main["counts"][e]) for e in EXTRACTORS}
    result["impostor_max"] = {e: max(main["counts"][e]) for e in EXTRACTORS}
    result["residuals_report"] = main["residuals"]
    result["summary"] = main["summary"]
    result["grid"] = grid
    limit = position_of(tol)
    log("  stability")
    pair_st, imp_st = stability(images, runs, main_key, limit)
    log("  stability done")
    records = main["records"]
    in_main = []
    for k, r in enumerate(records):
        ev = max(v["n_star"] for v in r["per_extractor"].values())
        both = imp_st[r["a"]]["stable"] and imp_st[r["b"]]["stable"]
        r.update(stable_pair=pair_st[k]["stable"], stable_impressions=both,
                 evidence=ev)
        r["main_set"] = bool(r["provenance"]) and pair_st[k]["stable"] and both
        if r["main_set"]:
            in_main.append(k)
    evidence = [records[k]["evidence"] for k in in_main]
    bounds = ([float(v) for v in np.percentile(evidence, [100 / 3, 200 / 3])]
              if evidence else None)
    for r in records:
        r["tercile"] = (None if not r["main_set"] else
                        1 + int(r["evidence"] > bounds[0]) + int(r["evidence"] > bounds[1]))
    n_runs = len(runs)
    result["stability"] = {
        "limit_px": limit,
        "stable_pairs": sum(v["stable"] for v in pair_st.values()),
        "unstable_pairs": [
            {"a": records[k]["a"], "b": records[k]["b"], "largest_px": v["largest_px"],
             "runs": v["runs"], "why": v["why"]}
            for k, v in sorted(pair_st.items(), key=lambda kv: (
                -kv[1]["largest_px"], kv[0])) if not v["stable"]],
        "stable_impressions": sum(v["stable"] for v in imp_st.values()),
        "impressions": len(imp_st),
        "unstable_impressions": {n: v for n, v in imp_st.items() if not v["stable"]}}
    result["coverage"] = {
        "pairs_with_a_ground_truth_by_run": {
            key: sum(1 for r in recs if r["provenance"]) for key, recs in runs.items()},
        "pairs_with_a_ground_truth_in_every_run": sum(
            1 for v in pair_st.values() if v["runs_with_a_ground_truth"] == n_runs),
        "pairs_by_runs_with_a_ground_truth": histogram(
            [v["runs_with_a_ground_truth"] for v in pair_st.values()]),
        "impressions_on_the_map_in_every_run": sum(
            1 for v in imp_st.values() if v["runs_on_the_map"] == n_runs),
        "impressions_by_runs_on_the_map": histogram(
            [v["runs_on_the_map"] for v in imp_st.values()])}
    result["evaluation"] = {
        "main_set": len(in_main),
        "evidence_tercile_bounds": bounds,
        "tercile_sizes": [sum(1 for k in in_main if records[k]["tercile"] == t)
                          for t in (1, 2, 3)],
        "main_set_by_provenance": {p: sum(1 for k in in_main
                                          if records[k]["provenance"] == p)
                                   for p in ("direct", "map-only")}}

    stop = decl["stop"]
    summary = main["summary"]
    n = len(pairs)
    with_gt = sum(v for key, v in summary["provenance"].items() if key != "None")
    if with_gt < stop["ground_truth_share_min"] * n:
        result["stops"].append("%d of %d pairs have a ground truth" % (with_gt, n))
    flagged = summary["edge_status"].get("flagged", 0)
    if flagged > stop["flagged_share_max"] * n:
        result["stops"].append("%d of %d edges are flagged" % (flagged, n))
    result["_grid_pairs"] = grid_pairs
    return result, main["records"], main["lists"]


def run(repo_root, subset_id, derived_root):
    started = time.time()

    def log(text):
        print("[%6.0f s] %s" % (time.time() - started, text), flush=True)

    decl, decl_ref = declaration(repo_root)
    if subset_id not in decl["scope"]["subsets"]:
        raise ValueError("%s is not in the declaration" % subset_id)
    res = matching.resolve(repo_root, subset_id)
    log("verifying the manifests")
    verified = matching.verify_manifests_first(
        repo_root, os.path.dirname(os.path.dirname(res["subset_dir"])))
    expected = res["checksum_list"].pop("expected")
    log("loading the templates")
    loaded = {e: cross_extractor._load_input(derived_root, subset_id, e)
              for e in EXTRACTORS}
    names = sorted(expected)
    images = load_images({e: loaded[e][0] for e in EXTRACTORS}, names)
    genuine = matching.read_index(res["index"]["MFR"]["path"])
    duplicates = [p for p in genuine if expected[p[0]] == expected[p[1]]]
    pairs = [p for p in genuine if p not in duplicates]
    impostors = [(a, b) for k, a in enumerate(names) for b in names[k + 1:]
                 if finger_of(a) != finger_of(b)]
    seed = decl["random"]["seed"]
    log("%s: %d genuine pairs (%d duplicates excluded), %d impostor pairs"
        % (subset_id, len(pairs), len(duplicates), len(impostors)))
    imp_used = {"set": "all", "count": len(impostors)}
    if len(impostors) > decl["chance"]["impostor_sample"]:
        t0 = time.time()
        search_all(images, pairs[:50],
                   (float(decl["tolerances"]["measuring_position_px"]),
                    float(decl["tolerances"]["measuring_direction_deg"])),
                   full=False)
        per = (time.time() - t0) / max(1, 50)
        searches = 2 + len(decl["tolerances"]["k_sensitivity"])
        hours = per * len(impostors) * searches / 3600
        if hours > decl["chance"]["impostor_sample_when_hours_exceed"]:
            rng = np.random.default_rng([seed, 0])
            pick = np.sort(rng.choice(len(impostors), decl["chance"]["impostor_sample"],
                                      replace=False))
            impostors = [impostors[k] for k in pick]
            imp_used = {"set": "sample", "count": len(impostors),
                        "estimate_hours_for_all": hours}

    result, records, lists = build(images, pairs, impostors, decl, seed, log=log)
    grid_pairs = result.pop("_grid_pairs")
    result["duplicates_excluded"] = [list(p) for p in duplicates]
    result["impostors_used"] = imp_used

    code, provisional = extraction.provenance()
    code["modules"] = {m: corpus.sha256_of(os.path.join(repo_root, m)) for m in MODULES}
    code["backend"] = alignment.BACKEND
    code["kernels"] = kernels.info() if alignment.BACKEND == "rust" else None
    inputs = {e: loaded[e][2] for e in EXTRACTORS}
    provisional = provisional or any(i["extraction_provisional"] for i in inputs.values())
    record = {
        "record": {"kind": "ground truth", "schema": "E0 v1",
                   "created": datetime.date.today().isoformat(),
                   "provisional": provisional},
        "declaration": decl_ref,
        "dataset": {"id": subset_id, "manifest": res["corpus_manifest"],
                    "set": res["checksum_list"],
                    "index": {k: {"name": v["name"], "sha256": v["sha256"]}
                              for k, v in res["index"].items()}},
        "manifests_verified_before_run": verified,
        "inputs": inputs,
        "code": code,
        "seed": seed,
        "result": result,
    }
    timing = {"wall_seconds": time.time() - started, "workers": pool.cpus()}
    out = output_dir(derived_root, subset_id)
    log("writing")
    outcome = settle(out, record, records, lists, timing, grid_pairs)
    log("done")
    return {"outcome": outcome, "out": out, "record": record}


def _dump(path, obj):
    with open(path, "w", encoding="utf-8", newline="\n") as fp:
        json.dump(obj, fp, indent=1, sort_keys=True)
        fp.write("\n")


def settle(out, record, records, lists, timing, grid_pairs=None):
    """`published` when `out` does not exist; `reproduced` when the kept
    result and pairs are the same; `differs` otherwise, and the new files go
    to `<out>.differs`."""
    partial = out + ".partial"
    if os.path.exists(partial):
        shutil.rmtree(partial)
    os.makedirs(partial)
    _dump(os.path.join(partial, "record.json"), record)
    _dump(os.path.join(partial, "pairs.json"), records)
    _dump(os.path.join(partial, "true_pairs.json"),
          {str(k): v for k, v in sorted(lists.items())})
    _dump(os.path.join(partial, "timing.json"), timing)
    _dump(os.path.join(partial, "grid_pairs.json"), grid_pairs or {})
    if not os.path.exists(out):
        os.rename(partial, out)
        return "published"
    same = True
    for name in ("pairs.json", "true_pairs.json", "grid_pairs.json"):
        with open(os.path.join(out, name), encoding="utf-8") as a, \
                open(os.path.join(partial, name), encoding="utf-8") as b:
            same &= a.read() == b.read()
    with open(os.path.join(out, "record.json"), encoding="utf-8") as fp:
        same &= json.load(fp)["result"] == json.loads(json.dumps(record["result"]))
    if same:
        shutil.rmtree(partial)
        return "reproduced"
    if os.path.exists(out + ".differs"):
        shutil.rmtree(out + ".differs")
    os.rename(partial, out + ".differs")
    return "differs"
