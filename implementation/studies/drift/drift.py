"""Brief RECS-7: the drift of the centroid. It measures; it fits nothing and
concludes nothing.

Part 1, the drift terms (`run_terms`, fvc2002/DB1_B, then fvc2002/DB1_A).
For each main-set pair and extractor:
- the measured drift D = T(c_a) - c_b, c the mean of all minutiae, T the
  ground-truth transform of E0;
- g, the centroid of the foreground of the E0 rule (the 8 px blocks with a
  value of at least 1 in the mindtct quality map, at their centres), and g_q,
  the same weighted by the quality value; G = T(g_a) - g_b and G_q;
- n, the covariance S of the minutia positions (numpy, ddof 1), and the
  sampling term tr S_a / n_a + tr S_b / n_b; the predictions |G|^2 + sampling
  and |G_q|^2 + sampling; the residuals D - G and D - G_q;
- the causes: the length of the translation and the rotation of T; the E0
  overlap share; the foreground area of a outside b after T and of b outside
  a (block centres, 64 px^2 each); the mean quality value of the foreground
  blocks of each impression; n_a - n_b.
On DB1_A it reads the quality maps, the minutiae and the E0 transforms, and
no descriptor output. The drift there is known from E2, so the record labels
the run a check of a model without fitted parameters on known data.

Part 2, the controlled displacement (`run_controlled`, fvc2002/DB1_B only).
The centre of b is set to T(c_a) + d u(psi), c_a the descriptor centre of a;
d in D_GRID, psi in PSI, five settings S1 to S5, and the natural drift (no
override). For each comparison: the region sizes, the true pairs of a's
region and in both regions (G), the rank of the first true anchor pair, the
match_ratio of the first true and of the first wrong anchor pair in the
ranked order with the place difference e of that wrong pair, the counts of
true neighbour pairs inside both windows (p_true), and the mean number of
neighbours of b inside both windows per neighbour of a over the wrong anchor
pairs (p_rand, `tolerance_area.candidate_counts`).

Outputs: `derived/recs/drift-terms/<subset>/`,
`derived/recs/drift-controlled/fvc2002_DB1_B/`, and
`runs/<date>-<subset>-drift-terms-<rev7>/results.json`,
`runs/<date>-fvc2002_DB1_B-drift-controlled-<rev7>/results.json`.
"""
import datetime
import math
import os
import time

import numpy as np

from implementation.common import corpus, declarations, pool, rigid, runfiles, stats
from implementation.descriptor import descriptor
from implementation.extraction import extraction, templates
from implementation.studies.development import diagnosis
from implementation.studies.e1 import e1_real
from implementation.studies.e2e3 import e2e3
from implementation.studies.e2e3.e2e3_run import _rank
from implementation.studies.e2e3.tolerance_area import candidate_counts

MODULE = "implementation/studies/drift/drift.py"
NO_DECLARATION = ("none: a measurement after the result; the sources, the seed and the "
                  "tolerances are read from the file in read_from")
TUNED_DECLARATION = "experiments/E2E3-DB1A-tuned.toml"
SUBSETS = ("fvc2002/DB1_B", "fvc2002/DB1_A")
CONTROLLED = "fvc2002/DB1_B"
SERIAL_VAR = "DRIFT_SERIAL"
D_GRID = (0.0, 5.0, 10.0, 20.0, 30.0, 40.0, 60.0, 80.0)      # px, Brief RECS-7
PSI = tuple(float(x) for x in range(0, 360, 45))             # deg, Brief RECS-7
# name, region, angle, square side px, sigma1 (unit, value), sigma2 deg: Brief RECS-7
SETTINGS = (("S1", "square", "from_x_axis", 160.0, ("px", 9.0), 48.0),
            ("S2", "disk", "from_x_axis", 160.0, ("px", 9.0), 48.0),
            ("S3", "square", "from_x_axis", 160.0, ("s_d", 1.0), 48.0),
            ("S4", "square", "from_x_axis", 160.0, ("s_d", 0.35), 48.0),
            ("S5", "square", "from_minutia_direction", 160.0, ("s_d", 1.5), 12.0))
# natural drift bins for laying the natural points over the curves (convention)
BINS = (0.0, 2.5, 7.5, 15.0, 25.0, 35.0, 50.0, 70.0, math.inf)
TERM_FIELDS = ("pair", "a", "b", "finger", "extractor", "D_x", "D_y", "D2", "G_x", "G_y", "G2",
               "Gq_x", "Gq_y", "Gq2", "n_a", "n_b", "trS_a", "trS_b", "sampling", "pred",
               "pred_q", "res2", "res_q2", "t_px", "rotation_deg", "overlap_share",
               "area_a_out_px2", "area_b_out_px2", "quality_a", "quality_b", "n_a_minus_n_b")
CONTROL_FIELDS = ("pair", "finger", "extractor", "setting", "natural", "d", "psi", "drift_px",
                  "n_a", "n_b", "true_a", "G", "rank", "R_true", "R_wrong", "e_wrong",
                  "ptrue_inside", "ptrue_total", "prand_mean", "wrong_pairs")
# Brief RECS-7B, Step 1b: added to the recording of Part 2; the fields above stay as they are
EXT_FIELDS = ("eps_wrong_px", "eps_wrong_pct", "share_true_mean", "share_true_var",
              "m_wrong_mean", "m_wrong_var")
EXT_SOURCE = ("runs/20261202-fvc2002_DB1_B-drift-controlled-ed36417/results.json",
              "comparisons.csv.gz")     # the recording that the extended run must repeat
# Brief RECS-7B, Step 1d: per true anchor pair, for S1 and S5 only; written after signing
STEP1D_SETTINGS = ("S1", "S5")
TP_FIELDS = ("pair", "extractor", "setting", "natural", "d", "psi", "anchor_a", "anchor_b",
             "share", "abs_delta_deg")
DECLARATION_7B = "experiments/RECS7-part2-DB1A.toml"
_JOB = {}


# ------------------------------------------------------------ Part 1
def read_quality(directory, stem, shape):
    """The mindtct quality map, one value per 8 px block, of the shape of
    the E0 foreground."""
    with open(os.path.join(directory, stem + ".qm"), encoding="ascii") as fp:
        q = np.array([[int(v) for v in ln.split()] for ln in fp if ln.strip()])
    if q.shape != tuple(shape):
        raise ValueError("%s.qm: %s blocks, the foreground has %s" % (stem, q.shape, shape))
    return q


def foreground_centres(img, q):
    """g and g_q of one impression in the .xyt frame, the block centres, the
    quality of each block, and the mean quality of the foreground."""
    if not np.array_equal(q >= 1, img["fg"]):
        raise ValueError("the quality map and the E0 foreground differ")
    pts = templates.foreground_points(img)
    r, c = np.nonzero(img["fg"])
    w = q[r, c].astype(float)
    return pts.mean(0), (pts * w[:, None]).sum(0) / w.sum(), pts, float(w.mean())


def _sq(v):
    return float(v[0] * v[0] + v[1] * v[1])


def terms(A, B, T, fa, fb, img_a, img_b):
    """The terms of one pair and extractor; fa, fb from `foreground_centres`."""
    ca, cb = A.p.mean(0), B.p.mean(0)
    D = rigid.apply(T, ca[None])[0] - cb
    G = rigid.apply(T, fa[0][None])[0] - fb[0]
    Gq = rigid.apply(T, fa[1][None])[0] - fb[1]
    tr_a = float(np.trace(np.cov(A.p.T)))
    tr_b = float(np.trace(np.cov(B.p.T)))
    s = tr_a / len(A.t) + tr_b / len(B.t)
    out_a = int((~templates.in_foreground(img_b, rigid.apply(T, fa[2]))).sum())
    out_b = int((~templates.in_foreground(img_a, rigid.apply(rigid.inverse(T), fb[2]))).sum())
    return {"D_x": float(D[0]), "D_y": float(D[1]), "D2": _sq(D),
            "G_x": float(G[0]), "G_y": float(G[1]), "G2": _sq(G),
            "Gq_x": float(Gq[0]), "Gq_y": float(Gq[1]), "Gq2": _sq(Gq),
            "n_a": len(A.t), "n_b": len(B.t), "trS_a": tr_a, "trS_b": tr_b, "sampling": s,
            "pred": _sq(G) + s, "pred_q": _sq(Gq) + s, "res2": _sq(D - G), "res_q2": _sq(D - Gq),
            "t_px": float(math.hypot(T[1], T[2])), "rotation_deg": abs(float(rigid.wrap(T[0]))),
            "area_a_out_px2": out_a * templates.BLOCK * templates.BLOCK,
            "area_b_out_px2": out_b * templates.BLOCK * templates.BLOCK,
            "quality_a": fa[3], "quality_b": fb[3], "n_a_minus_n_b": len(A.t) - len(B.t)}


def _terms_task(k):
    rec = _JOB["records"][k]
    a, b = rec["a"], rec["b"]
    images, fg = _JOB["images"], _JOB["fg"]
    out = []
    for e in templates.EXTRACTORS:
        row = terms(images[a][e]["all"], images[b][e]["all"], tuple(rec["transform"]), fg[a],
                    fg[b], images[a], images[b])
        out.append(dict(row, pair=k, a=a, b=b, finger=corpus.finger_of(a), extractor=e,
                        overlap_share=rec.get("overlap_share")))
    return out


def _boot(rows, value, fingers, idx):
    v = np.array([value(r) for r in rows], float)
    return stats.interval(float(v.mean()), stats.boot_mean(v, stats.fid(rows, fingers),
                                                           len(fingers), idx))


def _pearson(x, y):
    return float(np.corrcoef(np.asarray(x, float), np.asarray(y, float))[0, 1])


CAUSES = ("t_px", "rotation_deg", "overlap_share", "area_a_out_px2", "area_b_out_px2",
          "quality_a", "quality_b", "n_a_minus_n_b")


def terms_tables(rows, fingers, idx):
    out = []
    for e in templates.EXTRACTORS:
        rs = sorted((r for r in rows if r["extractor"] == e), key=lambda r: r["pair"])
        cell = {"extractor": e, "pairs": len(rs)}
        for key in ("D2", "pred", "pred_q", "G2", "Gq2", "sampling", "res2", "res_q2"):
            cell["mean_" + key] = _boot(rs, lambda r: r[key], fingers, idx)
        D2 = [r["D2"] for r in rs]
        cell["pearson_D2_pred"] = _pearson(D2, [r["pred"] for r in rs])
        cell["pearson_D2_pred_q"] = _pearson(D2, [r["pred_q"] for r in rs])
        cell["spearman_D2_pred"] = stats.spearman(np.array(D2), np.array([r["pred"]
                                                                          for r in rs]))
        cell["spearman_D2_pred_q"] = stats.spearman(np.array(D2), np.array([r["pred_q"]
                                                                            for r in rs]))
        order = sorted(rs, key=lambda r: (-r["D2"], r["pair"]))
        top, rest = order[:len(rs) // 3], order[len(rs) // 3:]
        cell["top_tercile"] = {
            "pairs": len(top), "D2_min": min(r["D2"] for r in top),
            "geometric_larger": sum(r["G2"] > r["sampling"] for r in top),
            "sampling_larger": sum(r["sampling"] >= r["G2"] for r in top),
            "geometric_q_larger": sum(r["Gq2"] > r["sampling"] for r in top),
            "causes_mean": {c: float(np.mean([r[c] for r in top])) for c in CAUSES},
            "causes_abs_mean": {"n_a_minus_n_b": float(np.mean([abs(r["n_a_minus_n_b"])
                                                                for r in top]))}}
        cell["other_terciles"] = {
            "pairs": len(rest),
            "causes_mean": {c: float(np.mean([r[c] for r in rest])) for c in CAUSES},
            "causes_abs_mean": {"n_a_minus_n_b": float(np.mean([abs(r["n_a_minus_n_b"])
                                                                for r in rest]))}}
        out.append(cell)
    return out


def _common(repo_root, derived_root, subset_id, log):
    decl, decl_ref = declarations.read(repo_root, TUNED_DECLARATION)
    names = ["levels_record", "e0_record_DB1_B" if subset_id.endswith("DB1_B")
             else "e0_record_DB1_A"]
    sources = declarations.check_sources(decl, repo_root, derived_root, names)
    data = e2e3.load_subset(repo_root, derived_root, subset_id, decl, log)
    stat = decl["statistics"]
    idx = stats.draws(stat["seed"], stat["streams"]["bootstrap"], data["fingers"])
    return decl, decl_ref, sources, data, stat, idx


def _write(repo_root, derived_root, subset_id, kind, label, decl_ref, data, sources, stat,
           result, files, started, log, declared=None, streams=None):
    code, provisional = extraction.provenance()
    code["modules"] = {MODULE: corpus.sha256_of(os.path.join(repo_root, MODULE))}
    if kind.startswith("drift-controlled"):
        code["descriptor_kernel"] = descriptor.info()
    provisional = bool(provisional or data["e0"]["record"]["record"]["provisional"])
    tag = subset_id.replace("/", "_")
    out = os.path.join(derived_root, "recs", kind, tag)
    partial = out + ".partial"
    os.makedirs(partial, exist_ok=True)
    result["files_sha256"] = {name: runfiles.write_csv_gz(os.path.join(partial, name), fields,
                                                          rows)
                              for name, (fields, rows) in files.items()}
    for name, write in (streams or {}).items():
        result["files_sha256"][name] = write(os.path.join(partial, name))
    decl_fields = ({"declaration": declared, "read_from": decl_ref} if declared else
                   {"declaration": None, "declaration_note": NO_DECLARATION,
                    "read_from": decl_ref})
    record = {"record": {"kind": label, "created": datetime.date.today().isoformat(),
                         "provisional": provisional},
              **decl_fields, "brief": "RECS-7", "dataset": data["dataset"],
              "manifests_verified_before_run": data["verified"], "inputs": data["inputs"],
              "code": code, "sources_sha256": sources, "result": result,
              "wall_seconds": time.time() - started}
    runfiles.write_json(os.path.join(partial, "record.json"), record)
    outcome = runfiles.settle(out, partial)
    rid = "%s-%s-%s-%s" % (datetime.date.today().strftime("%Y%m%d"), tag, kind,
                           code["revision"][:7])
    d = os.path.join(repo_root, "runs", rid)
    path = os.path.join(d, "results.json")
    tracked = {"run_id": rid, "dataset_id": subset_id, "set": record["dataset"]["set"],
               "protocol_id": "Brief RECS-7: %s" % label, **decl_fields,
               "metric_id": None, "statistics": "means with cluster intervals by finger; "
                                                "not a registered metric",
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
        runfiles.write_json(path, tracked)
    log("%s: %s" % (outcome, out))
    return outcome, out, record, path


def run_terms(repo_root, derived_root, subset_id, log=print):
    started = time.time()
    if subset_id not in SUBSETS:
        raise ValueError("the drift terms run on %s only" % ", ".join(SUBSETS))
    decl, decl_ref, sources, data, stat, idx = _common(repo_root, derived_root, subset_id, log)
    qdir = templates.load_input(derived_root, subset_id, "mindtct")[0]
    fg = {}
    for n in data["names"]:
        img = data["images"][n]
        fg[n] = foreground_centres(img, read_quality(qdir, os.path.splitext(n)[0],
                                                     img["fg"].shape))
    log("the drift terms of %d main-set pairs" % len(data["main"]))
    _JOB.clear()
    _JOB.update(records=data["e0"]["pairs"], images=data["images"], fg=fg)
    rows = []
    try:
        for out in pool.run(data["main"], _terms_task, SERIAL_VAR):
            rows.extend(out)
    finally:
        _JOB.clear()
    label = "drift terms" + ("" if subset_id == CONTROLLED else
                             ", a check of a model without fitted parameters on known data: "
                             "the drift of DB1_A was measured in E2")
    result = {"label": label, "tables": terms_tables(rows, data["fingers"], idx),
              "conventions": {"covariance": "numpy cov, ddof 1, of all minutiae",
                              "foreground": "mindtct quality value >= 1, block centres",
                              "area": "block centres outside the other foreground, 64 px^2 "
                                      "each",
                              "quality": "the mean value over the foreground blocks"}}
    return _write(repo_root, derived_root, subset_id, "drift-terms", label, decl_ref, data,
                  sources, stat, result, {"terms.csv.gz": (TERM_FIELDS, rows)}, started, log)


# ------------------------------------------------------------ Part 2
def window(setting, s_d):
    unit, v = setting[4]
    return v if unit == "px" else v * s_d


def p_true_counts(da, db, true, s1, s2_deg):
    """Over the true anchor pairs (i, j) of both regions, and their true
    neighbour pairs (k, l), k != i, l != j, in both regions: how many lie
    inside both windows, and how many there are."""
    if not true:
        return 0, 0
    pa = {int(i): q for q, i in enumerate(da["region_minutiae"])}
    pb = {int(j): q for q, j in enumerate(db["region_minutiae"])}
    ia = np.array([pa[i] for i, _ in true])
    jb = np.array([pb[j] for _, j in true])
    dD = np.abs(da["distances"][np.ix_(ia, ia)] - db["distances"][np.ix_(jb, jb)])
    d = np.abs(da["angles"][np.ix_(ia, ia)] - db["angles"][np.ix_(jb, jb)])
    dA = np.minimum(d, 2.0 * math.pi - d)
    mask = (ia[:, None] != ia[None, :]) & (jb[:, None] != jb[None, :])
    inside = mask & (dD <= s1) & (dA <= s2_deg * (math.pi / 180.0))
    return int(inside.sum()), int(mask.sum())


def true_shares(da, db, true, s1, s2_deg):
    """For each true anchor pair of both regions, the share of its G - 1
    true neighbour pairs that lie inside both windows; empty when G < 2."""
    if len(true) < 2:
        return np.zeros(0)
    pa = {int(i): q for q, i in enumerate(da["region_minutiae"])}
    pb = {int(j): q for q, j in enumerate(db["region_minutiae"])}
    ia = np.array([pa[i] for i, _ in true])
    jb = np.array([pb[j] for _, j in true])
    dD = np.abs(da["distances"][np.ix_(ia, ia)] - db["distances"][np.ix_(jb, jb)])
    d = np.abs(da["angles"][np.ix_(ia, ia)] - db["angles"][np.ix_(jb, jb)])
    dA = np.minimum(d, 2.0 * math.pi - d)
    mask = (ia[:, None] != ia[None, :]) & (jb[:, None] != jb[None, :])
    inside = mask & (dD <= s1) & (dA <= s2_deg * (math.pi / 180.0))
    return inside.sum(1) / mask.sum(1)


def _var(v):
    return float(np.var(v, ddof=1)) if len(v) >= 2 else None


def extended(A, B, T, out, is_true, da, db, true, s1, s2):
    """The fields of Step 1b: epsilon = |T(p_k) - p_l| of the best wrong
    anchor pair (k, l) and its percentile among the other wrong pairs of the
    comparison (smaller, ties counted half); the mean and the variance
    (ddof 1) of the true-pair shares; the mean and the variance (ddof 1) of
    the match count over the wrong anchor pairs."""
    row = dict.fromkeys(EXT_FIELDS)
    aa, ab = np.asarray(out["anchor_a"], int), np.asarray(out["anchor_b"], int)
    w = ~is_true
    if w.any():
        eps = np.hypot(*(rigid.apply(T, A.p[aa[w]]) - B.p[ab[w]]).T)
        row["eps_wrong_px"] = float(eps[0])
        if len(eps) >= 2:
            rest = eps[1:]
            row["eps_wrong_pct"] = float(((rest < eps[0]).sum() + 0.5 * (rest == eps[0]).sum())
                                         / len(rest))
        m = np.asarray(out["matched_neighbours"], float)[w]
        row["m_wrong_mean"] = float(m.mean())
        row["m_wrong_var"] = _var(m)
    sh = true_shares(da, db, true, s1, s2)
    if len(sh):
        row["share_true_mean"] = float(sh.mean())
        row["share_true_var"] = _var(sh)
    return row


def compare_one(A, B, setting, s_d, lst, centre_b, T=None, pairs_record=False):
    """One comparison of Part 2; `centre_b` None is the natural drift. With
    the ground-truth transform `T`, the row also holds the fields of Step 1b."""
    name, region, angle, side, _, s2 = setting
    s1 = window(setting, s_d)
    da = descriptor.describe(A, region, angle, side)
    db = descriptor.describe(B, region, angle, side, centre=centre_b)
    out = descriptor.compare(A, B, region, angle, side, s1, s2, centre_b=centre_b)
    ra = set(int(i) for i in da["region_minutiae"])
    true_a = sum(int(i) in ra for i, _ in lst)
    true = e1_real.true_anchors(lst, da["region_minutiae"], db["region_minutiae"])
    row = {"n_a": len(da["region_minutiae"]), "n_b": len(db["region_minutiae"]),
           "true_a": true_a, "G": len(true), "rank": _rank(out, true), "R_true": None,
           "R_wrong": None, "e_wrong": None, "ptrue_inside": 0, "ptrue_total": 0,
           "prand_mean": None, "wrong_pairs": 0}
    aa, ab, R = out["anchor_a"], out["anchor_b"], out["match_ratio"]
    if len(aa):
        t = set(true)
        is_true = np.array([(int(i), int(j)) in t for i, j in zip(aa, ab)], bool)
        if is_true.any():
            row["R_true"] = float(R[int(np.argmax(is_true))])
        if (~is_true).any():
            q = int(np.argmax(~is_true))
            row["R_wrong"] = float(R[q])
            row["e_wrong"] = float(diagnosis.place_error(A, B, aa[q:q + 1], ab[q:q + 1],
                                                         out["centre_a"], out["centre_b"])[0])
        row["ptrue_inside"], row["ptrue_total"] = p_true_counts(da, db, true, s1, s2)
        pa = {int(i): x for x, i in enumerate(da["region_minutiae"])}
        pb = {int(j): x for x, j in enumerate(db["region_minutiae"])}
        mask = np.ones((len(pa), len(pb)), bool)
        for i, j in true:
            mask[pa[i], pb[j]] = False
        C = candidate_counts(da, db, s1, s2)
        if mask.any():
            row["prand_mean"] = float(C[mask].mean())
            row["wrong_pairs"] = int(mask.sum())
        if T is not None:
            row.update(extended(A, B, T, out, is_true, da, db, true, s1, s2))
        if T is not None and pairs_record and len(true) >= 2:
            ia = np.array([i for i, _ in true], int)
            jb = np.array([j for _, j in true], int)
            delta = np.abs(rigid.wrap(B.t[jb] - A.t[ia] - float(T[0])))
            row["_tp"] = (ia, jb, true_shares(da, db, true, s1, s2), delta)
    elif T is not None:
        row.update(dict.fromkeys(EXT_FIELDS))
    return row, da["centre"]


def _controlled_task(k):
    rec = _JOB["records"][k]
    a, b = rec["a"], rec["b"]
    images, s_d = _JOB["images"], _JOB["s_d"]
    T = tuple(rec["transform"])
    out = []
    for e in templates.EXTRACTORS:
        A, B = images[a][e]["all"], images[b][e]["all"]
        lst = _JOB["lists"][str(k)][e]["delta"]
        head = {"pair": k, "finger": corpus.finger_of(a), "extractor": e}
        for setting in SETTINGS:
            rec_pairs = bool(_JOB.get("step1d")) and setting[0] in STEP1D_SETTINGS
            row, ca = compare_one(A, B, setting, s_d, lst, None, T, rec_pairs)
            oc = rigid.apply(T, np.asarray(ca)[None])[0]
            cb = descriptor.describe(B, setting[1], setting[2], setting[3])["centre"]
            out.append(dict(row, **head, setting=setting[0], natural=True, d=None, psi=None,
                            drift_px=float(np.hypot(*(oc - cb)))))
            for d in D_GRID:
                for psi in PSI:
                    u = np.array([math.cos(math.radians(psi)), math.sin(math.radians(psi))])
                    row, _ = compare_one(A, B, setting, s_d, lst, oc + d * u, T, rec_pairs)
                    out.append(dict(row, **head, setting=setting[0], natural=False, d=d,
                                    psi=psi, drift_px=d))
    return out


def _per_pair(rows, value):
    """The mean of `value` over the rows of each (pair, extractor), with
    the finger of the pair."""
    by = {}
    for r in rows:
        v = value(r)
        if v is not None:
            by.setdefault((r["pair"], r["extractor"]), []).append((r["finger"], v))
    return [{"pair": p, "extractor": e, "finger": vs[0][0], "v": float(np.mean([x for _, x in vs]))}
            for (p, e), vs in sorted(by.items())]


def _curve_cell(rs, fingers, idx):
    cell = {"comparisons": len(rs)}
    for K in (1, 20):
        pp = _per_pair(rs, stats.hit(K))
        cell["hit@%d" % K] = _boot(pp, lambda r: r["v"], fingers, idx)
        pp = _per_pair(rs, lambda r: stats.chance(r["n_a"] * r["n_b"], r["G"], K))
        cell["chance@%d" % K] = float(np.mean([r["v"] for r in pp]))
    pp = _per_pair(rs, lambda r: r["G"] / r["true_a"] if r["true_a"] else None)
    cell["G_over_true_a"] = _boot(pp, lambda r: r["v"], fingers, idx) if pp else None
    ins, tot = sum(r["ptrue_inside"] for r in rs), sum(r["ptrue_total"] for r in rs)
    cell["p_true_pooled"] = ins / tot if tot else None
    pp = _per_pair(rs, lambda r: r["ptrue_inside"] / r["ptrue_total"] if r["ptrue_total"]
                   else None)
    cell["p_true"] = _boot(pp, lambda r: r["v"], fingers, idx) if pp else None
    pp = _per_pair(rs, lambda r: r["prand_mean"])
    cell["p_rand"] = _boot(pp, lambda r: r["v"], fingers, idx) if pp else None
    for key in ("n_a", "n_b", "G"):
        cell["mean_" + key] = float(np.mean([r[key] for r in rs]))
    return cell


def controlled_tables(rows, fingers, idx):
    curves, natural = [], []
    for s in SETTINGS:
        for e in templates.EXTRACTORS:
            mine = [r for r in rows if r["setting"] == s[0] and r["extractor"] == e]
            for d in D_GRID:
                rs = [r for r in mine if not r["natural"] and r["d"] == d]
                curves.append(dict(_curve_cell(rs, fingers, idx), setting=s[0], extractor=e,
                                   d=d))
            nat = [r for r in mine if r["natural"]]
            cell = dict(_curve_cell(nat, fingers, idx), setting=s[0], extractor=e,
                        drift_px_median=float(np.median([r["drift_px"] for r in nat])))
            bins = []
            for lo, hi in zip(BINS[:-1], BINS[1:]):
                b = [r for r in nat if lo <= r["drift_px"] < hi]
                bins.append({"drift_from_px": lo, "drift_to_px": None if math.isinf(hi) else hi,
                             "pairs": len(b),
                             "hit@1": float(np.mean([stats.hit(1)(r) for r in b])) if b else None,
                             "hit@20": (float(np.mean([stats.hit(20)(r) for r in b]))
                                        if b else None)})
            cell["bins"] = bins
            natural.append(cell)
    return curves, natural


def _csv_sha(fields, rows):
    """The sha256 of the CSV text that `runfiles.write_csv_gz` would write."""
    import csv
    import hashlib
    import io
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=fields, lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow({k: r.get(k) for k in fields})
    return hashlib.sha256(buf.getvalue().encode("utf-8")).hexdigest()


def write_true_pairs(path, items):
    """Write the Step 1d rows, [(head, (anchor_a, anchor_b, share, delta))],
    as `runfiles.write_csv_gz` would, in chunks; return the sha256 of the text."""
    import csv
    import gzip
    import hashlib
    import io
    h = hashlib.sha256()
    with open(path, "wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as fp:
            buf = io.StringIO()
            w = csv.writer(buf, lineterminator=chr(10))
            w.writerow(TP_FIELDS)
            for head, (ia, jb, sh, dl) in items:
                for q in range(len(ia)):
                    w.writerow([head["pair"], head["extractor"], head["setting"],
                                head["natural"], head["d"], head["psi"], int(ia[q]), int(jb[q]),
                                float(sh[q]), float(dl[q])])
                if buf.tell() > (1 << 20):
                    data = buf.getvalue().encode("utf-8")
                    h.update(data)
                    fp.write(data)
                    buf.seek(0)
                    buf.truncate()
            data = buf.getvalue().encode("utf-8")
            h.update(data)
            fp.write(data)
    return h.hexdigest()


def run_controlled(repo_root, derived_root, log=print, extended_recording=False,
                   subset_id=CONTROLLED, step1d=False):
    """Part 2. With `extended_recording` (Brief RECS-7B, Step 1b) the rows
    also carry EXT_FIELDS and go to `drift-controlled-ext`; on DB1_B the
    fields of the first recording must digest to its recorded sha256, or the
    run stops. With `step1d` the run is the declared Part 2 of
    experiments/RECS7-part2-DB1A.toml: it needs that declaration approved,
    adds the Step 1d rows for S1 and S5, and goes to `drift-part2`; on
    DB1_A it needs a clean tree."""
    started = time.time()
    declared = None
    if step1d:
        extended_recording = True
        _, declared = declarations.read(repo_root, DECLARATION_7B)
    if subset_id != CONTROLLED and not step1d:
        raise ValueError("Part 2 runs on %s only before the signed declaration" % CONTROLLED)
    if subset_id != CONTROLLED:
        code, _ = extraction.provenance()
        if code["dirty"] is not False:
            raise ValueError("Part 2 on %s runs from a clean tree" % subset_id)
    decl, decl_ref, sources, data, stat, idx = _common(repo_root, derived_root, subset_id, log)
    levels = declarations.read_source(decl, repo_root, derived_root, "levels_record")
    s_d = e2e3.s_d(levels)
    n = len(data["main"]) * 2 * len(SETTINGS) * (len(D_GRID) * len(PSI) + 1)
    log("%d comparisons on %d main-set pairs" % (n, len(data["main"])))
    _JOB.clear()
    _JOB.update(records=data["e0"]["pairs"], lists=data["e0"]["true_pairs"],
                images=data["images"], s_d=s_d, step1d=step1d)
    rows, pairs = [], []
    try:
        for out in pool.run(data["main"], _controlled_task, SERIAL_VAR):
            for r in out:
                tp = r.pop("_tp", None)
                if tp is not None:
                    pairs.append(({k: r[k] for k in ("pair", "extractor", "setting", "natural",
                                                     "d", "psi")}, tp))
            rows.extend(out)
    finally:
        _JOB.clear()
    check = None
    if extended_recording and subset_id == CONTROLLED:
        import json
        path = os.path.join(repo_root, EXT_SOURCE[0])
        with open(path, encoding="utf-8") as fp:
            want = json.load(fp)["result"]["files_sha256"][EXT_SOURCE[1]]
        got = _csv_sha(CONTROL_FIELDS, rows)
        check = {"record": EXT_SOURCE[0], "record_sha256": corpus.sha256_of(path),
                 "fields": list(CONTROL_FIELDS), "recorded_sha256": want,
                 "this_run_sha256": got, "byte_identical": got == want}
        log("the fields of the first recording are byte-identical: %s" % (got == want))
        if got != want:
            raise ValueError("the fields of %s differ from this run" % EXT_SOURCE[0])
    curves, natural = controlled_tables(rows, data["fingers"], idx)
    result = {"label": "the controlled displacement of the centre, a measurement only",
              "s_d_px": s_d, "d_px": list(D_GRID), "psi_deg": list(PSI),
              "settings": [{"name": s[0], "region": s[1], "angle": s[2], "square_side_px": s[3],
                            "sigma1_px": window(s, s_d), "sigma2_deg": s[5]} for s in SETTINGS],
              "curves": curves, "natural": natural,
              "conventions": {"ranked_first": "R_true and R_wrong belong to the first true and "
                                              "the first wrong anchor pair of the ranked order",
                              "p_true": "inside and total over all true anchor pairs and their "
                                        "true neighbour pairs; reported pooled and as the mean "
                                        "of per-pair shares",
                              "p_rand": "tolerance_area.candidate_counts, mean over the wrong "
                                        "anchor pairs",
                              "intervals": "per pair, the mean over the eight directions; "
                                           "then the cluster bootstrap by finger",
                              "natural_bins_px": [b for b in BINS if not math.isinf(b)]}}
    if not extended_recording:
        return _write(repo_root, derived_root, subset_id, "drift-controlled",
                      "controlled displacement of the centre", decl_ref, data, sources, stat,
                      result, {"comparisons.csv.gz": (CONTROL_FIELDS, rows)}, started, log)
    result["label"] += "; the recording of Brief RECS-7B, Step 1b"
    result["check_against_first_recording"] = check
    result["conventions"]["step_1b"] = (
        "epsilon = |T(p_k) - p_l| of the first wrong anchor pair; its percentile among the "
        "other wrong pairs, ties counted half; variances with ddof 1")
    files = {"comparisons.csv.gz": (CONTROL_FIELDS + EXT_FIELDS, rows)}
    if not step1d:
        return _write(repo_root, derived_root, subset_id, "drift-controlled-ext",
                      "controlled displacement of the centre, extended recording", decl_ref,
                      data, sources, stat, result, files, started, log)
    result["label"] += "; the declared Part 2 with the record of Step 1d"
    result["conventions"]["step_1d"] = (
        "for S1 and S5, every true anchor pair (i, j) of a comparison with G >= 2: its share "
        "of true neighbours inside both windows, and |delta|, delta = wrap(theta_j - theta_i "
        "- phi_T), phi_T the rotation of the E0 transform")
    result["true_pairs_rows"] = sum(len(tp[0]) for _, tp in pairs)
    return _write(repo_root, derived_root, subset_id, "drift-part2",
                  "Part 2, declared", decl_ref, data, sources, stat, result, files, started,
                  log, declared=declared,
                  streams={"true_pairs.csv.gz": lambda path: write_true_pairs(path, pairs)})
