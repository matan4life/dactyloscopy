"""E4 of `experiments/E2E3-DB1A.toml`: the descriptor as a pre-filter for
the rigid alignment of E0, and step 0b, its gate on fvc2002/DB1_B.

A filter ranks the anchor pairs of the regions of two impressions. Its
first K anchor pairs are the candidates of `prefilter.search`, the E0
search restricted to a list. The kept transform succeeds when
`ground_truth.apart`, the E0 stability measure, puts it at most the E0
position tolerance from the ground-truth transform.

Indices: a filter gives indices into the full list of an impression (`all`);
the search takes indices into the E0 alignment set (`align`): for mindtct
every minutia, for iso-extract the minutiae with a type. A candidate with a
minutia outside the alignment set gives no hypothesis; it keeps its place
in K and is counted.

Step 0b: on the main-set pairs of fvc2002/DB1_B, the exhaustive list must
give the E0 best transform bit for bit and its match count. Otherwise stop.
"""
import datetime
import os
import time

import numpy as np

from implementation.alignment import prefilter
from implementation.common import corpus, declarations, pool, rigid, runfiles
from implementation.descriptor import baseline, descriptor
from implementation.extraction import extraction, templates
from implementation.studies.development import diagnosis
from implementation.studies.e2e3 import e2e3
from implementation.studies.ground_truth import ground_truth as gt

MODULE = "implementation/studies/e2e3/e4.py"
MODULES = ("implementation/alignment/alignment.py", "implementation/alignment/prefilter.py",
           "implementation/studies/e2e3/e2e3.py", MODULE)
GATE_SUBSET = "fvc2002/DB1_B"
GATE_SERIAL_VAR = "E4_GATE_SERIAL"
GATE_SOURCES = ("e0_record_DB1_B",)
FILTERS = ("published", "tuned", "oracle", "baseline", "place", "random")
THRESHOLD_FILTERS = ("published", "tuned", "oracle")
_JOB = {}


# ------------------------------------------------------------ indices
def align_map(images, name, e):
    """For each minutia of the full list, its index in the alignment set,
    or -1."""
    kinds = images[name][e]["kind"]
    if e == "iso-extract":
        keep = np.array([k in templates.TYPED for k in kinds], bool)
    else:
        keep = np.ones(len(kinds), bool)
    out = np.full(len(kinds), -1, np.int64)
    out[keep] = np.arange(int(keep.sum()))
    if int(keep.sum()) != len(images[name][e]["align"].t):
        raise ValueError("%s %s: the alignment set is not the typed minutiae" % (name, e))
    return out


def candidates(anchor_a, anchor_b, K, map_a, map_b):
    """The first K anchor pairs as alignment indices: (ci, cj, skipped).
    K None takes every anchor pair."""
    aa = np.asarray(anchor_a, np.int64)
    ab = np.asarray(anchor_b, np.int64)
    if K is not None:
        aa, ab = aa[:K], ab[:K]
    ci, cj = map_a[aa], map_b[ab]
    ok = (ci >= 0) & (cj >= 0)
    return ci[ok], cj[ok], int((~ok).sum())


def k_label(K):
    return "all" if K is None else str(K)


def k_values(e4):
    return [None if k == "all" else int(k) for k in e4["K"]]


# ------------------------------------------------------------ filters
def ranked(name, A, B, ctx):
    """The ranked anchor pairs of one filter, full-list indices:
    {anchor_a, anchor_b, match_ratio (None if the filter has none)}."""
    side, tol_d, tol_a = ctx["published"]
    if name in ("published", "tuned", "oracle"):
        if name == "tuned":
            side, tol_d, tol_a = ctx["tuned"]
        cb = None
        if name == "oracle":
            ca = descriptor.describe(A, *e2e3.MODEL, side)["centre"]
            cb = rigid.apply(ctx["transform"], ca[None])[0]
        out = descriptor.compare(A, B, *e2e3.MODEL, side, tol_d, tol_a, centre_b=cb)
        return {"anchor_a": out["anchor_a"], "anchor_b": out["anchor_b"],
                "match_ratio": out["match_ratio"]}
    da = descriptor.describe(A, *e2e3.MODEL, side)
    db = descriptor.describe(B, *e2e3.MODEL, side)
    if name == "baseline":
        o = baseline.order(da, db, ctx["baseline_k"])
        return {"anchor_a": o["anchor_a"], "anchor_b": o["anchor_b"], "match_ratio": None}
    ia = np.asarray(da["region_minutiae"], np.int64)
    ib = np.asarray(db["region_minutiae"], np.int64)
    if len(ia) < 2 or len(ib) < 2:
        none = np.zeros(0, np.int64)
        return {"anchor_a": none, "anchor_b": none.copy(), "match_ratio": None}
    aa, ab = np.repeat(ia, len(ib)), np.tile(ib, len(ia))
    if name == "place":
        e = diagnosis.place_error(A, B, aa, ab, da["centre"], db["centre"])
        q = diagnosis.place_order(aa, ab, e)
    elif name == "random":
        q = np.random.default_rng(ctx["random_key"]).permutation(len(aa))
    else:
        raise ValueError("unknown filter %r" % name)
    return {"anchor_a": aa[q], "anchor_b": ab[q], "match_ratio": None}


def lists_of(rk, K_list, thr, map_a, map_b):
    """The candidate lists of one ranking: one for each K and, when the
    filter has match_ratio, the threshold mode. [(label, ci, cj, skipped)]."""
    out = []
    for K in K_list:
        ci, cj, skipped = candidates(rk["anchor_a"], rk["anchor_b"], K, map_a, map_b)
        out.append((k_label(K), ci, cj, skipped))
    if rk["match_ratio"] is not None:
        keep = np.asarray(rk["match_ratio"]) >= thr
        ci, cj, skipped = candidates(np.asarray(rk["anchor_a"])[keep],
                                     np.asarray(rk["anchor_b"])[keep], None, map_a, map_b)
        out.append(("threshold", ci, cj, skipped))
    return out


def success(images, a, b, T, T_gt, limit):
    """(succeeded, apart in px); no transform fails."""
    if T is None:
        return False, None
    d = gt.apart(images, a, b, tuple(T), tuple(T_gt))
    return bool(d <= limit), float(d)


# ------------------------------------------------------------ step 0b
def _gate_task(k):
    rec = _JOB["records"][k]
    out = []
    for e in templates.EXTRACTORS:
        A = _JOB["images"][rec["a"]][e]["align"]
        B = _JOB["images"][rec["b"]][e]["align"]
        ii, jj = prefilter.every_pair(len(A.t), len(B.t))
        got = prefilter.search(A, B, *_JOB["tol"][e], ii, jj)
        want = rec["per_extractor"][e]
        same_T = (got["T"] is not None and want["best_transform"] is not None
                  and np.array_equal(np.array(got["T"], np.float64).view(np.uint64),
                                     np.array(want["best_transform"], np.float64).view(np.uint64)))
        out.append({"pair": k, "a": rec["a"], "b": rec["b"], "extractor": e,
                    "hypotheses": got["hypotheses"], "n": got["n"], "n_star": want["n_star"],
                    "same_transform": bool(same_T), "same_n": got["n"] == want["n_star"]})
    return out


def gate_tolerances(decl, e0_record, key):
    """The E0 tolerances of the record, checked against the declaration."""
    want = decl["e4"][key]
    got = e0_record["result"]["tolerance"]
    out = {}
    for e in templates.EXTRACTORS:
        t = (float(got[e]["position_px"]), float(got[e]["direction_deg"]))
        if list(t) != [float(v) for v in want[e]]:
            raise ValueError("%s: the E0 tolerances %s are not those of [e4] %s"
                             % (e, t, want[e]))
        out[e] = t
    return out


def run_gate(repo_root, derived_root, log=print):
    started = time.time()
    decl, decl_ref = declarations.read(repo_root, e2e3.DECLARATION)
    if decl["step0b"]["subset"] != GATE_SUBSET:
        raise ValueError("step 0b runs on %s" % GATE_SUBSET)
    sources = declarations.check_sources(decl, repo_root, derived_root, GATE_SOURCES)
    data = e2e3.load_subset(repo_root, derived_root, GATE_SUBSET, decl, log)
    e0 = data["e0"]
    tol = gate_tolerances(decl, e0["record"], "tolerance_DB1_B")
    main = data["main"]
    _JOB.clear()
    _JOB.update(records=e0["pairs"], images=data["images"], tol=tol)
    rows = []
    try:
        log("%d main-set pairs, both extractors, the exhaustive list" % len(main))
        for out in pool.run(main, _gate_task, GATE_SERIAL_VAR):
            rows.extend(out)
    finally:
        _JOB.clear()
    differ = [r for r in rows if not (r["same_transform"] and r["same_n"])]
    stops = ["step 0b: %d of %d searches differ from E0" % (len(differ), len(rows))] if differ else []
    result = {"pairs": len(main), "searches": len(rows),
              "same_transform": sum(r["same_transform"] for r in rows),
              "same_n": sum(r["same_n"] for r in rows),
              "differ": [{k: r[k] for k in ("a", "b", "extractor", "n", "n_star")} for r in differ],
              "hypotheses": int(sum(r["hypotheses"] for r in rows)),
              "tolerances": {e: list(v) for e, v in tol.items()}, "stops": stops}
    code, provisional = extraction.provenance()
    code["modules"] = {m: corpus.sha256_of(os.path.join(repo_root, m)) for m in MODULES}
    code["prefilter_kernel"] = prefilter.info()
    code["serial_var"] = GATE_SERIAL_VAR
    provisional = (provisional or e0["record"]["record"]["provisional"]
                   or any(i["extraction_provisional"] for i in data["inputs"].values()))
    tag = GATE_SUBSET.replace("/", "_")
    out = os.path.join(derived_root, "recs", "e4-gate", tag)
    partial = out + ".partial"
    os.makedirs(partial, exist_ok=True)
    record = {"record": {"kind": "E2E3 step 0b", "created": datetime.date.today().isoformat(),
                         "provisional": provisional},
              "declaration": decl_ref, "dataset": data["dataset"],
              "manifests_verified_before_run": data["verified"], "inputs": data["inputs"],
              "code": code, "sources_sha256": sources, "result": result,
              "wall_seconds": time.time() - started}
    runfiles.write_json(os.path.join(partial, "record.json"), record)
    outcome = runfiles.settle(out, partial)
    tracked = write_gate(repo_root, record, len(main))
    log("%s: %s" % (outcome, out))
    return outcome, out, record, tracked


def write_gate(repo_root, record, n_genuine):
    code = record["code"]
    rid = "%s-%s-e4-gate-%s" % (datetime.date.today().strftime("%Y%m%d"),
                                GATE_SUBSET.replace("/", "_"), code["revision"][:7])
    d = os.path.join(repo_root, "runs", rid)
    path = os.path.join(d, "results.json")
    tracked = {"run_id": rid, "dataset_id": GATE_SUBSET, "set": record["dataset"]["set"],
               "protocol_id": "E2E3-DB1A step 0b: the E4 search against the E0 search",
               "declaration": record["declaration"], "metric_id": None,
               "statistics": "counts of equal searches; no metric",
               "code_revision": code["revision"], "dirty": code["dirty"],
               "provisional": record["record"]["provisional"], "seed": None,
               "n_genuine": n_genuine, "n_impostor": 0, "tools": record["inputs"],
               "prefilter_kernel": code["prefilter_kernel"],
               "manifests_verified_before_run": record["manifests_verified_before_run"],
               "sources_sha256": record["sources_sha256"], "result": record["result"],
               "wall_seconds": record["wall_seconds"]}
    if os.path.exists(path):
        return path + " (kept; not replaced)"
    os.makedirs(d, exist_ok=True)
    runfiles.write_json(path, tracked)
    return path
