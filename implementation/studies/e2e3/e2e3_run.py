"""Step 1 of `experiments/E2E3-DB1A.toml`: E2, E3 and E4 on fvc2002/DB1_A,
in one run.

- Genuine pairs, every pair with a ground truth: the six variants without
  and with the oracle centre, the baseline (k = 6) without and with it,
  place alone without and with it, and tuned Q+A1; each at tau = delta, 5
  and 12. Mechanism 1 and the A3 gate of E1 on the main set.
- Impostor pairs of the MFA index: max match_ratio and the count at the
  threshold for the six variants; the smallest baseline score.
- Synthetic: the identity copy (the gate of E1), crop at q50 and q10, and
  joint, drawn as E1 draws them, with the seed and the levels of E1; each
  copy without and with the oracle centre. `e1._task` runs each trial.
- E4 on the main set: the six filters, the exhaustive search, and then a
  timing pass of its own, alone, in one process. The times go to a file of
  their own and to `times` of the record, outside `result`: a rerun
  reports them and does not compare them.

Step 1 refuses to run on fvc2002/DB1_A unless the tree is clean and the
committed records of step 0 and step 0b, under this declaration, are
there. `make e2e3-check` runs the same code on fvc2002/DB1_B as a check of
the code: its outputs go to `derived/recs/e2e3-check/` and no tracked file
is written.
"""
import datetime
import json
import math
import os
import time

import numpy as np

from implementation.alignment import alignment, prefilter
from implementation.common import corpus, declarations, pool, rigid, runfiles, stats
from implementation.descriptor import baseline, descriptor
from implementation.extraction import extraction, templates
from implementation.studies.development import diagnosis
from implementation.studies.e1 import e1, e1_copies, e1_real
from implementation.studies.e2e3 import e2e3, e4

MODULE = "implementation/studies/e2e3/e2e3_run.py"
MODULES = ("implementation/descriptor/baseline.py", "implementation/descriptor/descriptor.py",
           "implementation/studies/development/diagnosis.py", "implementation/studies/e1/e1.py",
           "implementation/studies/e1/e1_copies.py", "implementation/studies/e1/e1_real.py",
           "implementation/studies/e2e3/e2e3.py", "implementation/common/stats.py",
           "implementation/studies/e2e3/e4.py", "implementation/alignment/prefilter.py",
           "implementation/alignment/alignment.py", MODULE)
E1_DECLARATION = "experiments/E1-known-transforms.toml"
SUBSET = "fvc2002/DB1_A"
CHECK_SUBSET = "fvc2002/DB1_B"
SERIAL_VAR = "E2E3_SERIAL"
SOURCES = ("development_results", "development_record", "levels_record", "e1_declaration",
           "e0_record_DB1_B", "e0_record_DB1_A")
TAUS = ("delta", "5", "12")
KS = (1, 20, 100)
TOP = 20
SYNTHETIC = ("identity", "crop", "joint")
TOLERANCE_KEY = {"fvc2002/DB1_A": "tolerance_DB1_A", "fvc2002/DB1_B": "tolerance_DB1_B"}
_JOB = {}

GENUINE_FIELDS = ("pair", "a", "b", "finger", "main_set", "provenance", "tercile", "extractor",
                  "method", "oracle", "tau", "n_a", "n_b", "G", "rank", "max_R",
                  "n_R_threshold", "min_score")
IMPOSTOR_FIELDS = ("a", "b", "finger_a", "finger_b", "extractor", "method",
                   "anchor_pairs_defined", "max_R", "n_R_threshold", "min_score")
PLACE_FIELDS = ("pair", "a", "b", "finger", "extractor", "oracle", "wrong", "e_top_median",
                "e_wrong_median", "rho")
SYNTHETIC_FIELDS = ("impression", "finger", "extractor", "condition", "level", "value", "repeat",
                    "oracle", "region", "angle", "n_a", "n_b", "anchor_pairs_defined", "G", "rank",
                    "true_exact", "exempt", "over_bound", "centre_shift_px")
E4_FIELDS = ("pair", "a", "b", "finger", "extractor", "filter", "list", "candidates", "skipped",
             "hypotheses", "n", "success", "apart_px")
TIME_FIELDS = ("pair", "a", "b", "extractor", "filter", "list", "filter_ns", "verify_ns",
               "total_ns")


def method_of(region, angle):
    return "%s, %s" % (region, angle)


def _rank(order, true):
    """The position, from 1, of the first true anchor pair in an order, or
    None; `e1_real.rank_of` with numpy."""
    aa, ab = order["anchor_a"], order["anchor_b"]
    if not true or not len(aa):
        return None
    big = np.int64(1) << 32
    codes = np.asarray(aa, np.int64) * big + np.asarray(ab, np.int64)
    hit = np.isin(codes, np.array([i * big + j for i, j in true], np.int64))
    return int(np.argmax(hit)) + 1 if hit.any() else None


MODEL_METHOD = method_of(*e2e3.MODEL)


# ------------------------------------------------------------ step 0 and 0b
def committed(repo_root, decl_ref, kind, code, strict):
    """The tracked record of step 0 ("tuning") or step 0b ("e4-gate") made
    under this declaration. In a strict run the tree must be clean, so that
    the record is committed."""
    d = os.path.join(repo_root, "runs")
    found = []
    for name in sorted(os.listdir(d)):
        if "-%s-%s-" % (CHECK_SUBSET.replace("/", "_"), kind) not in name:
            continue
        path = os.path.join(d, name, "results.json")
        with open(path, encoding="utf-8") as fp:
            rec = json.load(fp)
        if rec["declaration"]["sha256"] == decl_ref["sha256"] and not rec["provisional"]:
            found.append((path, rec))
    if len(found) != 1:
        raise ValueError("step 1 needs one record of %s under this declaration, found %d"
                         % (kind, len(found)))
    if strict and code["dirty"] is not False:
        raise ValueError("the tree is not clean: the record of %s cannot be shown committed"
                         % kind)
    path, rec = found[0]
    if rec["result"]["stops"]:
        raise ValueError("%s stopped: %s" % (kind, rec["result"]["stops"]))
    return path, rec


# ------------------------------------------------------------ genuine pairs
def _row(head, e, method, oracle, tau, da, db, true, rank, **kw):
    return dict(head, extractor=e, method=method, oracle=oracle, tau=tau,
                n_a=len(da["region_minutiae"]), n_b=len(db["region_minutiae"]), G=len(true),
                rank=rank, **kw)


def _genuine_task(k):
    rec = _JOB["records"][k]
    a, b = rec["a"], rec["b"]
    side, tol_d, tol_a = _JOB["published"]
    t_side, t_s1, t_s2 = _JOB["tuned"]
    thr = _JOB["threshold"]
    head = {"pair": k, "a": a, "b": b, "finger": corpus.finger_of(a),
            "main_set": bool(rec.get("main_set")), "provenance": rec["provenance"],
            "tercile": rec.get("tercile")}
    rows, place, a3, drift, e_top, e_wrong = [], [], {}, {}, {}, {}
    for e in templates.EXTRACTORS:
        A, B = _JOB["images"][a][e]["all"], _JOB["images"][b][e]["all"]
        lists = _JOB["lists"][str(k)][e]

        def trues(da, db, defined=True):
            return {tau: (e1_real.true_anchors(lists[tau], da["region_minutiae"],
                                               db["region_minutiae"]) if defined else [])
                    for tau in TAUS}
        oc = None
        for region, angle in _JOB["variants"]:
            da = descriptor.describe(A, region, angle, side)
            oc = rigid.apply(rec["transform"], da["centre"][None])[0]
            for oracle in (False, True):
                cb = oc if oracle else None
                out = descriptor.compare(A, B, region, angle, side, tol_d, tol_a, centre_b=cb)
                db = descriptor.describe(B, region, angle, side, centre=cb)
                tr = trues(da, db, out["anchor_pairs_defined"])
                aa, ab, R = out["anchor_a"], out["anchor_b"], out["match_ratio"]
                for tau in TAUS:
                    rows.append(_row(head, e, method_of(region, angle), oracle, tau, da, db,
                                     tr[tau], _rank(out, tr[tau]),
                                     max_R=float(R.max()) if len(R) else None,
                                     n_R_threshold=int((R >= thr).sum()), min_score=None))
                if not oracle and angle == "from_minutia_direction":
                    a3[(e, region)] = e1_real.a3_differences(da, db, tr["delta"])
                if (region, angle) == e2e3.MODEL:
                    t = set(tr["delta"])
                    wrong = np.array([(int(i), int(j)) not in t for i, j in zip(aa, ab)], bool)
                    ev = diagnosis.place_error(A, B, aa[wrong], ab[wrong], out["centre_a"],
                                               out["centre_b"])
                    e_top[(e, oracle)] = ev[:TOP]
                    e_wrong[(e, oracle)] = ev
                    place.append(dict({x: head[x] for x in ("pair", "a", "b", "finger")},
                                      extractor=e, oracle=oracle, wrong=int(wrong.sum()),
                                      e_top_median=stats.median_or_none(ev[:TOP]),
                                      e_wrong_median=stats.median_or_none(ev),
                                      rho=stats.spearman(R[wrong], -ev)))
                if not oracle and (region, angle) == tuple(_JOB["variants"][0]):
                    drift[e] = float(np.hypot(*(oc - db["centre"])))
        # the baseline and place alone: region and centre of Q+A1
        da = descriptor.describe(A, *e2e3.MODEL, side)
        for oracle in (False, True):
            cb = oc if oracle else None
            db = descriptor.describe(B, *e2e3.MODEL, side, centre=cb)
            o = baseline.order(da, db, _JOB["baseline_k"])
            tr = trues(da, db, o["anchor_pairs_defined"])
            for tau in TAUS:
                rows.append(_row(head, e, "baseline", oracle, tau, da, db, tr[tau],
                                 _rank(o, tr[tau]), max_R=None, n_R_threshold=None,
                                 min_score=float(o["score"][0]) if len(o["score"]) else None))
            ia = np.asarray(da["region_minutiae"], np.int64)
            ib = np.asarray(db["region_minutiae"], np.int64)
            if len(ia) >= 2 and len(ib) >= 2:
                pa, pb = np.repeat(ia, len(ib)), np.tile(ib, len(ia))
                ev = diagnosis.place_error(A, B, pa, pb, da["centre"], db["centre"])
                q = diagnosis.place_order(pa, pb, ev)
                po = {"anchor_a": pa[q], "anchor_b": pb[q]}
                tr = trues(da, db)
            else:
                po = {"anchor_a": [], "anchor_b": []}
                tr = trues(da, db, False)
            for tau in TAUS:
                rows.append(_row(head, e, "place", oracle, tau, da, db, tr[tau],
                                 _rank(po, tr[tau]), max_R=None, n_R_threshold=None,
                                 min_score=None))
        # tuned Q+A1, without the oracle centre
        dta = descriptor.describe(A, *e2e3.MODEL, t_side)
        dtb = descriptor.describe(B, *e2e3.MODEL, t_side)
        out = descriptor.compare(A, B, *e2e3.MODEL, t_side, t_s1, t_s2)
        tr = trues(dta, dtb, out["anchor_pairs_defined"])
        for tau in TAUS:
            rows.append(_row(head, e, "tuned", False, tau, dta, dtb, tr[tau],
                             _rank(out, tr[tau]),
                             max_R=float(out["match_ratio"].max()) if len(out["match_ratio"])
                             else None, n_R_threshold=None, min_score=None))
    return {"rows": rows, "place": place, "a3": a3, "drift": drift, "e_top": e_top,
            "e_wrong": e_wrong}


# ------------------------------------------------------------ impostors
def _impostor_task(q):
    a, b = _JOB["impostors"][q]
    side, tol_d, tol_a = _JOB["published"]
    thr = _JOB["threshold"]
    head = {"a": a, "b": b, "finger_a": corpus.finger_of(a), "finger_b": corpus.finger_of(b)}
    rows = []
    for e in templates.EXTRACTORS:
        A, B = _JOB["images"][a][e]["all"], _JOB["images"][b][e]["all"]
        for region, angle in _JOB["variants"]:
            out = descriptor.compare(A, B, region, angle, side, tol_d, tol_a)
            R = out["match_ratio"]
            rows.append(dict(head, extractor=e, method=method_of(region, angle),
                             anchor_pairs_defined=out["anchor_pairs_defined"],
                             max_R=float(R.max()) if len(R) else None,
                             n_R_threshold=int((R >= thr).sum()), min_score=None))
        o = baseline.order(descriptor.describe(A, *e2e3.MODEL, side),
                           descriptor.describe(B, *e2e3.MODEL, side), _JOB["baseline_k"])
        rows.append(dict(head, extractor=e, method="baseline",
                         anchor_pairs_defined=o["anchor_pairs_defined"], max_R=None,
                         n_R_threshold=None,
                         min_score=float(o["score"][0]) if len(o["score"]) else None))
    return rows


# ------------------------------------------------------------ synthetic
def draw_copies(images, names, decl_e1, centres):
    """The copies of SYNTHETIC, drawn as `e1.draw_copies` draws them."""
    seed = decl_e1["random"]["seed"]
    stream = decl_e1["random"]["streams"]["copies"]
    reps = int(decl_e1["repeats"]["random"])
    conds = [c for c in e1_copies.conditions(decl_e1) if c[0] in SYNTHETIC]
    out = {}
    for ni, name in enumerate(names):
        for ei, e in enumerate(templates.EXTRACTORS):
            a = images[name][e]["all"]
            perm = e1_copies.generator(seed, stream, ni, ei, "identity", 0, 0).permutation(len(a.t))
            got = []
            for cond, level, value in conds:
                for r in range(reps if cond in e1_copies.RANDOM else 1):
                    rng = e1_copies.generator(seed, stream, ni, ei, cond, level, r)
                    b, src, oracle = e1_copies.make(a, centres[(name, e)], cond, value, decl_e1,
                                                    e, rng, permutation=perm)
                    got.append({"condition": cond, "level": level, "value": value, "repeat": r,
                                "b": b, "source": src, "oracle": oracle})
            out[(name, e)] = got
    return out


def _synthetic_task(task):
    """`e1._task`, with the identity gate counted here and the rows cut to
    the fields that step 1 uses."""
    rows, trues = e1._task(task)
    gate = {"trials": 0, "true_pairs": 0, "not_exact_and_not_exempt": 0, "rank_not_1": 0,
            "exempt_trials": 0}
    for r, t in zip(rows, trues):
        if r["condition"] != "identity":
            continue
        gate["trials"] += 1
        gate["true_pairs"] += r["G"]
        gate["rank_not_1"] += int(r["G"] >= 1 and r["rank"] != 1)
        gate["not_exact_and_not_exempt"] += sum(
            1 for x in t if not x["exempt"] and not (x["match_ratio"] == 1.0
                                                      and x["score_sum"] == 0.0))
        gate["exempt_trials"] += int(any(x["exempt"] for x in t))
    return [{k: r[k] for k in SYNTHETIC_FIELDS} for r in rows], gate


# ------------------------------------------------------------ E4
def _e4_context(k, ei):
    rec = _JOB["records"][k]
    return {"published": _JOB["published"], "tuned": _JOB["tuned"],
            "transform": rec["transform"], "baseline_k": _JOB["baseline_k"],
            "random_key": [int(_JOB["seed"]), int(_JOB["e4_stream"]), int(k), int(ei)]}


def _e4_task(k):
    rec = _JOB["records"][k]
    a, b = rec["a"], rec["b"]
    rows = []
    head = {"pair": k, "a": a, "b": b, "finger": corpus.finger_of(a)}
    for ei, e in enumerate(templates.EXTRACTORS):
        A, B = _JOB["images"][a][e]["all"], _JOB["images"][b][e]["all"]
        Aal, Bal = _JOB["images"][a][e]["align"], _JOB["images"][b][e]["align"]
        ma, mb = e4.align_map(_JOB["images"], a, e), e4.align_map(_JOB["images"], b, e)
        tol = _JOB["tol"][e]
        ex = alignment.search(Aal, Bal, *tol)
        ok, d = e4.success(_JOB["images"], a, b, ex["T"], rec["transform"], tol[0])
        rows.append(dict(head, extractor=e, filter="exhaustive", list="all",
                         candidates=ex["hypotheses"], skipped=0, hypotheses=ex["hypotheses"],
                         n=ex["n"], success=ok, apart_px=d))
        ctx = _e4_context(k, ei)
        for name in e4.FILTERS:
            rk = e4.ranked(name, A, B, ctx)
            for label, ci, cj, skipped in e4.lists_of(rk, _JOB["k_list"], _JOB["threshold"],
                                                      ma, mb):
                out = prefilter.search(Aal, Bal, *tol, ci, cj)
                ok, d = e4.success(_JOB["images"], a, b, out["T"], rec["transform"], tol[0])
                n_list = len(ci) + skipped
                rows.append(dict(head, extractor=e, filter=name, list=label, candidates=n_list,
                                 skipped=skipped, hypotheses=out["hypotheses"], n=out["n"],
                                 success=ok, apart_px=d))
    return rows


def _timed_pair(k, keep):
    """The times of one main-set pair, both extractors."""
    rec = _JOB["records"][k]
    a, b = rec["a"], rec["b"]
    clock = time.perf_counter_ns
    for ei, e in enumerate(templates.EXTRACTORS):
        A, B = _JOB["images"][a][e]["all"], _JOB["images"][b][e]["all"]
        Aal, Bal = _JOB["images"][a][e]["align"], _JOB["images"][b][e]["align"]
        ma, mb = e4.align_map(_JOB["images"], a, e), e4.align_map(_JOB["images"], b, e)
        tol = _JOB["tol"][e]
        t0 = clock()
        alignment.search(Aal, Bal, *tol)
        t_ex = clock() - t0
        keep.append({"pair": k, "a": a, "b": b, "extractor": e, "filter": "exhaustive",
                     "list": "all", "filter_ns": 0, "verify_ns": t_ex, "total_ns": t_ex})
        ctx = _e4_context(k, ei)
        for name in e4.FILTERS:
            t0 = clock()
            rk = e4.ranked(name, A, B, ctx)
            t_f = clock() - t0
            labels = [(e4.k_label(K), K, None) for K in _JOB["k_list"]]
            if rk["match_ratio"] is not None:
                labels.append(("threshold", None, _JOB["threshold"]))
            for label, K, thr in labels:
                t0 = clock()
                aa, ab = rk["anchor_a"], rk["anchor_b"]
                if thr is not None:
                    m = np.asarray(rk["match_ratio"]) >= thr
                    aa, ab = np.asarray(aa)[m], np.asarray(ab)[m]
                ci, cj, _ = e4.candidates(aa, ab, K, ma, mb)
                prefilter.search(Aal, Bal, *tol, ci, cj)
                t_v = clock() - t0
                keep.append({"pair": k, "a": a, "b": b, "extractor": e, "filter": name,
                             "list": label, "filter_ns": t_f, "verify_ns": t_v,
                             "total_ns": t_f + t_v})


def timing_pass(main, log):
    """Alone, in this process, after all other work: one warm-up pair, then
    every main-set pair."""
    _timed_pair(main[0], [])
    keep = []
    for n, k in enumerate(main):
        _timed_pair(k, keep)
        if (n + 1) % 500 == 0:
            log("timing: %d of %d pairs" % (n + 1, len(main)))
    return keep


# ------------------------------------------------------------ tables
def _sel(rows, **kw):
    return [r for r in rows if all(r[k] == v for k, v in kw.items())]


def _by_pair(rows):
    return sorted(rows, key=lambda r: (r["pair"], r["extractor"]))


def genuine_tables(rows, fingers, idx):
    """hit@K of each method, centre and extractor: the main set by stratum,
    and the pairs with a ground truth outside it."""
    out = []
    keys = sorted({(r["method"], r["oracle"], r["extractor"]) for r in rows})
    strata = {"main_set": lambda r: r["main_set"] and r["tau"] == "delta",
              "tercile_1": lambda r: r["main_set"] and r["tau"] == "delta" and r["tercile"] == 1,
              "tercile_2": lambda r: r["main_set"] and r["tau"] == "delta" and r["tercile"] == 2,
              "tercile_3": lambda r: r["main_set"] and r["tau"] == "delta" and r["tercile"] == 3,
              "direct": lambda r: (r["main_set"] and r["tau"] == "delta"
                                   and r["provenance"] == "direct"),
              "tau_5": lambda r: r["main_set"] and r["tau"] == "5",
              "tau_12": lambda r: r["main_set"] and r["tau"] == "12",
              "outside_main_set": lambda r: not r["main_set"] and r["tau"] == "delta"}
    for method, oracle, e in keys:
        sel = _sel(rows, method=method, oracle=oracle, extractor=e)
        cell = {"method": method, "oracle": oracle, "extractor": e}
        for name, keep in strata.items():
            cell[name] = stats.hit_cell(_by_pair([r for r in sel if keep(r)]), fingers, idx, KS)
        out.append(cell)
    return out


def _main(rows, method, oracle, e, tau="delta", tercile=None):
    return _by_pair([r for r in rows if r["method"] == method and r["oracle"] == oracle
                     and r["extractor"] == e and r["main_set"] and r["tau"] == tau
                     and (tercile is None or r["tercile"] == tercile)])


def gains(rows, methods, fingers, idx):
    """The oracle gain of each method in hit@K, the main set and its
    terciles."""
    out = []
    for method in methods:
        for e in templates.EXTRACTORS:
            cell = {"method": method, "extractor": e}
            for name, ter in (("main_set", None), ("tercile_1", 1), ("tercile_2", 2),
                              ("tercile_3", 3)):
                x, y = _main(rows, method, True, e, tercile=ter), _main(rows, method, False, e,
                                                                        tercile=ter)
                cell[name] = {str(K): stats.paired(x, y, stats.hit(K), fingers, idx) for K in KS}
            out.append(cell)
    return out


def versus(rows, x_method, x_oracle, y_method, y_oracle, fingers, idx):
    out = {}
    for e in templates.EXTRACTORS:
        x, y = _main(rows, x_method, x_oracle, e), _main(rows, y_method, y_oracle, e)
        out[e] = {str(K): stats.paired(x, y, stats.hit(K), fingers, idx) for K in KS}
    return out


def holm_family(rows, variants, K, fingers, idx):
    """Each of the 5 variants that are not Q+A1 minus Q+A1, both extractors,
    hit@K without the oracle, with Holm over the 10."""
    cells = []
    for region, angle in variants:
        method = method_of(region, angle)
        if method == MODEL_METHOD:
            continue
        for e in templates.EXTRACTORS:
            d = stats.paired(_main(rows, method, False, e), _main(rows, MODEL_METHOD, False, e),
                             stats.hit(K), fingers, idx)
            cells.append(dict(d, method=method, extractor=e))
    rejected = stats.holm([c["p"] for c in cells])
    for c, r in zip(cells, rejected):
        c["rejected"] = r
    return cells


def impostor_tables(genuine, imp_rows, variants, fingers, idx):
    """max match_ratio and the count at the threshold, genuine main-set pairs
    against impostor pairs, the separation of each method, and P7."""
    pos = {f: q for q, f in enumerate(fingers)}
    nf = len(fingers)
    out = {"methods": [], "p7": {}}
    scores = {}
    for e in templates.EXTRACTORS:
        for method in [method_of(*v) for v in variants] + ["baseline"]:
            g = _main(genuine, method, False, e)
            i = sorted([r for r in imp_rows if r["method"] == method and r["extractor"] == e],
                       key=lambda r: (r["a"], r["b"]))
            if method == "baseline":
                gv = [-(math.inf if r["min_score"] is None else r["min_score"]) for r in g]
                iv = [-(math.inf if r["min_score"] is None else r["min_score"]) for r in i]
            else:
                gv = [0.0 if r["max_R"] is None else r["max_R"] for r in g]
                iv = [0.0 if r["max_R"] is None else r["max_R"] for r in i]
            scores[(method, e)] = (gv, iv, [pos[r["finger"]] for r in g],
                                   [(pos[r["finger_a"]], pos[r["finger_b"]]) for r in i])
            cell = {"method": method, "extractor": e, "genuine": len(g), "impostor": len(i),
                    "separation": stats.matching.auc_at_1(gv, iv)}
            if method != "baseline":
                cell["max_R"] = {"genuine": stats.summary(gv), "impostor": stats.summary(iv)}
                if all(r["n_R_threshold"] is not None for r in g + i):
                    cell["n_R_threshold"] = {
                        "genuine": stats.summary([r["n_R_threshold"] for r in g]),
                        "impostor": stats.summary([r["n_R_threshold"] for r in i])}
            else:
                cell["min_score"] = {
                    "genuine": stats.summary([r["min_score"] for r in g
                                              if r["min_score"] is not None]),
                    "impostor": stats.summary([r["min_score"] for r in i
                                               if r["min_score"] is not None])}
            out["methods"].append(cell)
        x, y = scores[(MODEL_METHOD, e)], scores[("baseline", e)]
        if x[2] != y[2] or x[3] != y[3]:
            raise ValueError("the methods do not cover the same pairs")
        out["p7"][e] = stats.auc_difference((x[0], x[1]), (y[0], y[1]), x[2], x[3], idx, nf)
    return out


def mechanism_tables(place, e_top, e_wrong, fingers, idx):
    """P6: e of the top 20 wrong anchor pairs against all wrong ones, and
    the Spearman of match_ratio and -e, on the main set."""
    out = []
    for e in templates.EXTRACTORS:
        for oracle in (False, True):
            rs = sorted([r for r in place if r["extractor"] == e and r["oracle"] == oracle],
                        key=lambda r: r["pair"])
            keys = [(r["pair"], e, oracle) for r in rs]
            top = np.concatenate([e_top[k] for k in keys]) if keys else np.zeros(0)
            every = np.concatenate([e_wrong[k] for k in keys]) if keys else np.zeros(0)
            ok = [r for r in rs if r["e_top_median"] is not None]
            d = [r["e_top_median"] - r["e_wrong_median"] for r in ok]
            rho = [r for r in rs if r["rho"] is not None]
            f_ok, f_rho = stats.fid(ok, fingers), stats.fid(rho, fingers)
            cell = {"extractor": e, "oracle": oracle, "pairs": len(rs),
                    "e_top_wrong_median_px": float(np.median(top)) if len(top) else None,
                    "e_wrong_median_px": float(np.median(every)) if len(every) else None,
                    "difference_px": stats.interval(float(np.mean(d)) if d else None,
                                                    stats.boot_mean(d, f_ok, len(fingers), idx)),
                    "pairs_with_rho": len(rho),
                    "rho": stats.median_interval([r["rho"] for r in rho], f_rho, len(fingers),
                                                 idx)}
            out.append(cell)
    return out


def synthetic_tables(trials, variants, fingers, idx):
    """hit@1 without and with the oracle centre, and the gain, for each copy
    condition, variant and extractor."""
    pos = {f: q for q, f in enumerate(fingers)}
    pairs = diagnosis.oracle_pairs(trials, ("crop", "joint"))
    out = []
    for cond, level in sorted({(b["condition"], b["level"]) for b, _ in pairs}):
        for region, angle in variants:
            for e in templates.EXTRACTORS:
                sel = [(b, o) for b, o in pairs if b["condition"] == cond and b["level"] == level
                       and b["region"] == region and b["angle"] == angle and b["extractor"] == e]
                f = np.array([pos[b["finger"]] for b, _ in sel], int)
                hb = np.array([diagnosis.hit1(b) for b, _ in sel])
                ho = np.array([diagnosis.hit1(o) for _, o in sel])
                nf = len(fingers)
                out.append({"condition": cond, "level": int(level), "region": region,
                            "angle": angle, "extractor": e, "copies": len(sel),
                            "hit1": stats.interval(hb.mean(), stats.boot_mean(hb, f, nf, idx)),
                            "hit1_oracle": stats.interval(ho.mean(), stats.boot_mean(ho, f, nf,
                                                                                     idx)),
                            "gain": stats.interval((ho - hb).mean(),
                                                   stats.boot_mean(ho - hb, f, nf, idx))})
    return out


def e4_tables(rows, fingers, idx):
    """Success of each filter, list and extractor, and each against the
    exhaustive search, paired by pair."""
    out = []
    by = {}
    for r in rows:
        by.setdefault((r["filter"], r["list"], r["extractor"]), []).append(r)
    for key in by:
        by[key].sort(key=lambda r: r["pair"])
    for (name, label, e), rs in sorted(by.items()):
        f = stats.fid(rs, fingers)
        v = np.array([1.0 if r["success"] else 0.0 for r in rs])
        cell = {"filter": name, "list": label, "extractor": e, "pairs": len(rs),
                "success": stats.interval(v.mean(), stats.boot_mean(v, f, len(fingers), idx)),
                "skipped": int(sum(r["skipped"] for r in rs)),
                "hypotheses_median": float(np.median([r["hypotheses"] for r in rs]))}
        if name != "exhaustive":
            ex = by[("exhaustive", "all", e)]
            cell["minus_exhaustive"] = stats.paired(rs, ex, _success, fingers, idx)
        out.append(cell)
    return out, by


def _success(r):
    return 1.0 if r["success"] else 0.0


def e4_versus(by, x, y, label, fingers, idx):
    out = {}
    for e in templates.EXTRACTORS:
        out[e] = stats.paired(by[(x, label, e)], by[(y, label, e)], _success, fingers, idx)
    return out


def time_tables(times, e4_cells, k_list):
    """Median and interquartile range of each time; the pay-off K."""
    by = {}
    for r in times:
        by.setdefault((r["filter"], r["list"], r["extractor"]), []).append(r)

    def q(v):
        v = np.asarray(v, float)
        return {"median": float(np.median(v)), "q25": float(np.percentile(v, 25)),
                "q75": float(np.percentile(v, 75))}
    cells = []
    for (name, label, e), rs in sorted(by.items()):
        cells.append({"filter": name, "list": label, "extractor": e, "pairs": len(rs),
                      "filter_ns": q([r["filter_ns"] for r in rs]),
                      "verify_ns": q([r["verify_ns"] for r in rs]),
                      "total_ns": q([r["total_ns"] for r in rs])})
    med = {(c["filter"], c["list"], c["extractor"]): c["total_ns"]["median"] for c in cells}
    succ = {(c["filter"], c["list"], c["extractor"]): c for c in e4_cells}
    payoff = []
    for name in e4.FILTERS:
        for e in templates.EXTRACTORS:
            ex = med[("exhaustive", "all", e)]
            chosen = None
            for K in k_list:
                label = e4.k_label(K)
                d = succ[(name, label, e)]["minus_exhaustive"]
                if d["hi"] >= 0.0 and med[(name, label, e)] < ex:
                    chosen = label
                    break
            payoff.append({"filter": name, "extractor": e, "K": chosen or "none",
                           "exhaustive_median_ns": ex})
    return {"cells": cells, "payoff": payoff}


# ------------------------------------------------------------ predictions
def both(f):
    return {e: f(e) for e in templates.EXTRACTORS}


def predictions(res, variants):
    g = {(c["method"], c["oracle"], c["extractor"]): c for c in res["genuine"]}
    out = {}
    p1 = both(lambda e: g[(MODEL_METHOD, False, e)]["main_set"]["hit_minus_chance"]["20"])
    out["P1"] = {"cells": p1, "holds": all(stats.above(c) for c in p1.values())}
    vb = res["versus"]["model_minus_baseline"]
    out["P2"] = {"cells": {e: vb[e]["20"] for e in vb},
                 "mcnemar": res["mcnemar_p2"],
                 "holds": all(not stats.above(vb[e]["20"]) for e in vb)}
    out["P3"] = {"cells": {e: vb[e]["1"] for e in vb},
                 "holds": (all(vb[e]["1"]["mean"] > 0.0 for e in vb)
                           and stats.above(vb["iso-extract"]["1"]))}
    vg = [c for c in res["oracle_gain"] if c["method"] in [method_of(*v) for v in variants]]
    out["P4"] = {"holds": all(stats.above(c["main_set"][K]) for c in vg for K in ("1", "20"))}
    p5 = []
    for c in vg:
        m = [c["tercile_%d" % t]["20"]["mean"] for t in (1, 2, 3)]
        p5.append({"method": c["method"], "extractor": c["extractor"], "gain20": m,
                   "holds": m[0] > m[1] and m[0] > m[2] and m[2] < m[1]})
    out["P5"] = {"cells": p5, "holds": all(c["holds"] for c in p5)}
    mech = [c for c in res["mechanism_1"] if not c["oracle"]]
    out["P6"] = {"holds": all(stats.below(c["difference_px"]) and c["rho"]["lo"] > 0.0
                              for c in mech)}
    p7 = res["impostors"]["p7"]
    out["P7"] = {"cells": {e: p7[e]["difference"] for e in p7},
                 "holds": all(stats.below(p7[e]["difference"]) for e in p7)}
    fam20 = res["holm"]["hit20"]
    out["P8"] = {"holds": not any(c["rejected"] and c["mean"] > 0.0 for c in fam20)}
    fam1 = res["holm"]["hit1"]
    want = [c for c in fam1 if c["method"] in ("square, around_centre", "disk, around_centre")]
    out["P9"] = {"holds": len(want) == 4 and all(c["rejected"] and c["mean"] < 0.0 for c in want)}
    syn = res["synthetic"]
    raises = all(stats.above(c["gain"]) for c in syn)
    order = []
    for cond, level, e, region in sorted({(c["condition"], c["level"], c["extractor"],
                                           c["region"]) for c in syn}):
        gs = {c["angle"]: c["gain"]["mean"] for c in syn if (c["condition"], c["level"],
                                                                c["extractor"], c["region"])
              == (cond, level, e, region)}
        order.append({"condition": cond, "level": level, "extractor": e, "region": region,
                      "holds": all(gs["around_centre"] > gs[o]
                                   for o in ("from_x_axis", "from_minutia_direction"))})
    out["P10"] = {"raises": raises, "order": order,
                  "holds": raises and all(c["holds"] for c in order)}
    tv = res["versus"]["tuned_minus_published"]
    out["P11"] = {"cells": {e: tv[e]["20"] for e in tv},
                  "holds": all(stats.above(tv[e]["20"]) for e in tv)}
    ev = res["e4"]["versus"]
    out["E4-1"] = {"cells": ev["published_minus_random"],
                   "holds": all(stats.above(c) for c in ev["published_minus_random"].values())}
    out["E4-2"] = {"cells": ev["published_minus_baseline"],
                   "holds": all(not stats.above(c)
                                for c in ev["published_minus_baseline"].values())}
    out["E4-3"] = {"cells": ev["oracle_minus_published"],
                   "holds": all(stats.above(c) for c in ev["oracle_minus_published"].values())}
    return out


# ------------------------------------------------------------ the run
def run(repo_root, derived_root, subset_id=SUBSET, log=print):
    started = time.time()
    if subset_id not in (SUBSET, CHECK_SUBSET):
        raise ValueError("step 1 runs on %s; the check runs on %s" % (SUBSET, CHECK_SUBSET))
    check = subset_id == CHECK_SUBSET
    decl, decl_ref = declarations.read(repo_root, e2e3.DECLARATION)
    if decl["step1"]["subset"] != SUBSET:
        raise ValueError("the declaration names step 1 on %s" % decl["step1"]["subset"])
    code, provisional = extraction.provenance()
    tuning_path, tuning = committed(repo_root, decl_ref, "tuning", code, strict=not check)
    gate_path, gate_rec = committed(repo_root, decl_ref, "e4-gate", code, strict=not check)
    sources = declarations.check_sources(decl, repo_root, derived_root, SOURCES)
    lev = declarations.read_source(decl, repo_root, derived_root, "levels_record")
    decl_e1, _ = declarations.read(repo_root, E1_DECLARATION)
    lev_sha = corpus.sha256_of(os.path.join(runfiles.recs_dir(derived_root, "e1-levels",
                                                              CHECK_SUBSET),
                                            "record.json"))
    e1.check_levels(decl_e1, lev, lev_sha)
    decl_e1["levels"] = dict(decl_e1["levels"], joint_rows=lev["pairs"])
    data = e2e3.load_subset(repo_root, derived_root, subset_id, decl, log)
    e0, images, names, fingers = data["e0"], data["images"], data["names"], data["fingers"]
    tol = e4.gate_tolerances(decl, e0["record"], TOLERANCE_KEY[subset_id])
    d = decl["descriptor"]
    published = (float(d["square_side_px"]), float(d["distance_tolerance_px"]),
                 float(d["angle_tolerance_deg"]))
    ch = tuning["result"]["chosen"]
    tuned = (e2e3.side_value(ch["square_side_px"]), float(ch["sigma1_px"]),
             float(ch["sigma2_deg"]))
    variants = [tuple(v) for v in d["variants"]]
    thr = float(d["match_ratio_threshold"])
    stat = decl["statistics"]
    seed = int(stat["seed"])
    idx = stats.draws(seed, stat["streams"]["bootstrap"], fingers)
    k_list = e4.k_values(decl["e4"])
    with_gt = [k for k, r in enumerate(e0["pairs"]) if r.get("provenance")]
    main = data["main"]
    log("%d pairs, %d with a ground truth, %d in the main set, %d impostor pairs"
        % (len(e0["pairs"]), len(with_gt), len(main), len(data["impostors"])))

    _JOB.clear()
    _JOB.update(records=e0["pairs"], lists=e0["true_pairs"], images=images, variants=variants,
                published=published, tuned=tuned, threshold=thr,
                baseline_k=int(decl["baseline"]["k"]), impostors=data["impostors"], tol=tol,
                k_list=k_list, seed=seed, e4_stream=stat["streams"]["e4_random"])
    rows, place, drift, imp_rows, e4_rows = [], [], [], [], []
    a3, e_top, e_wrong = {}, {}, {}
    try:
        log("genuine pairs")
        for k, out in zip(with_gt, pool.run(with_gt, _genuine_task, SERIAL_VAR)):
            rows.extend(out["rows"])
            if e0["pairs"][k].get("main_set"):
                place.extend(out["place"])
                drift.append(dict(a=e0["pairs"][k]["a"], b=e0["pairs"][k]["b"], **out["drift"]))
                for key, v in out["a3"].items():
                    a3.setdefault(key, []).extend(v)
                for (e, oracle), v in out["e_top"].items():
                    e_top[(k, e, oracle)] = v
                for (e, oracle), v in out["e_wrong"].items():
                    e_wrong[(k, e, oracle)] = v
        log("impostor pairs")
        for out in pool.run(list(range(len(data["impostors"]))), _impostor_task, SERIAL_VAR):
            imp_rows.extend(out)
        log("E4")
        for out in pool.run(main, _e4_task, SERIAL_VAR):
            e4_rows.extend(out)
    finally:
        _JOB.clear()

    log("synthetic copies")
    describe_a, centres = {}, {}
    for name in names:
        for e in templates.EXTRACTORS:
            for v, (region, angle) in enumerate(variants):
                describe_a[(name, e, v)] = descriptor.describe(images[name][e]["all"], region,
                                                               angle, published[0])
            centres[(name, e)] = describe_a[(name, e, 0)]["centre"]
    copies = draw_copies(images, names, decl_e1, centres)
    tasks = [(name, e) for name in names for e in templates.EXTRACTORS]
    e1._JOB.clear()
    e1._JOB.update(images=images, copies=copies, params=published, variants=variants,
                   threshold=thr, describe_a=describe_a)
    trials = []
    identity = {"trials": 0, "true_pairs": 0, "not_exact_and_not_exempt": 0, "rank_not_1": 0,
                "exempt_trials": 0}
    try:
        for t_rows, gate in pool.run(tasks, _synthetic_task, SERIAL_VAR):
            trials.extend(t_rows)
            for key, v in gate.items():
                identity[key] += v
    finally:
        e1._JOB.clear()
    del copies
    log("%d synthetic trials" % len(trials))

    log("timing pass")
    _JOB.update(records=e0["pairs"], images=images, published=published, tuned=tuned,
                threshold=thr, baseline_k=int(decl["baseline"]["k"]), tol=tol, k_list=k_list,
                seed=seed, e4_stream=stat["streams"]["e4_random"])
    try:
        times = timing_pass(main, log)
    finally:
        _JOB.clear()

    log("gates")
    stops = []
    identity["holds"] = identity["not_exact_and_not_exempt"] == 0 and identity["rank_not_1"] == 0
    if not identity["holds"]:
        stops.append("the identity gate fails")
    over = sum(r["over_bound"] for r in trials)
    if over:
        stops.append("%d true anchor pairs have more correct matches than their bound" % over)
    gate_a3 = {}
    for (e, region), v in sorted(a3.items()):
        med = float(np.median(v)) if v else None
        gate_a3["%s, %s" % (e, region)] = {"median_deg": med, "values": len(v),
                                          "tolerance_deg": tol[e][1],
                                          "holds": med is not None and med < tol[e][1]}
    if not all(x["holds"] for x in gate_a3.values()):
        stops.append("the A3 gate of E1 fails")

    log("statistics")
    res = {"pairs": len(e0["pairs"]), "pairs_with_ground_truth": len(with_gt),
           "main_set": len(main), "outside_main_set_with_ground_truth": len(with_gt) - len(main),
           "without_ground_truth": len(e0["pairs"]) - len(with_gt),
           "impostor_pairs": len(data["impostors"]), "synthetic_trials": len(trials),
           "tuned_setting": ch, "identity_gate": identity, "over_bound": over,
           "a3_gate": gate_a3,
           "centroid_drift_px": {e: stats.summary([x[e] for x in drift])
                                 for e in templates.EXTRACTORS}}
    res["genuine"] = genuine_tables(rows, fingers, idx)
    res["oracle_gain"] = gains(rows, [method_of(*v) for v in variants] + ["baseline", "place"],
                               fingers, idx)
    res["versus"] = {
        "model_minus_baseline": versus(rows, MODEL_METHOD, False, "baseline", False, fingers, idx),
        "model_minus_baseline_with_oracle": versus(rows, MODEL_METHOD, True, "baseline", True,
                                                   fingers, idx),
        "model_minus_place": versus(rows, MODEL_METHOD, False, "place", False, fingers, idx),
        "tuned_minus_published": versus(rows, "tuned", False, MODEL_METHOD, False, fingers, idx)}
    res["mcnemar_p2"] = {e: stats.mcnemar(stats.hits(_main(rows, MODEL_METHOD, False, e), 20),
                                          stats.hits(_main(rows, "baseline", False, e), 20))
                         for e in templates.EXTRACTORS}
    res["holm"] = {"hit20": holm_family(rows, variants, 20, fingers, idx),
                   "hit1": holm_family(rows, variants, 1, fingers, idx)}
    res["impostors"] = impostor_tables(rows, imp_rows, variants, fingers, idx)
    res["mechanism_1"] = mechanism_tables(place, e_top, e_wrong, fingers, idx)
    res["synthetic"] = synthetic_tables(trials, variants, fingers, idx)
    e4_cells, e4_by = e4_tables(e4_rows, fingers, idx)
    res["e4"] = {"cells": e4_cells, "versus": {
        "published_minus_random": e4_versus(e4_by, "published", "random", "20", fingers, idx),
        "published_minus_baseline": e4_versus(e4_by, "published", "baseline", "20", fingers,
                                              idx),
        "oracle_minus_published": e4_versus(e4_by, "oracle", "published", "20", fingers, idx)}}
    res["predictions"] = predictions(res, variants)
    res["stops"] = stops
    timing = dict(time_tables(times, e4_cells, k_list), cpu=runfiles.cpu_model(),
                  note="measurements of the machine: a rerun reports them and does not "
                       "compare them")

    code["modules"] = {m: corpus.sha256_of(os.path.join(repo_root, m)) for m in MODULES}
    code["descriptor_kernel"] = descriptor.info()
    code["prefilter_kernel"] = prefilter.info()
    code["serial_var"] = SERIAL_VAR
    provisional = (provisional or check or lev["record"]["provisional"]
                   or e0["record"]["record"]["provisional"]
                   or any(i["extraction_provisional"] for i in data["inputs"].values()))
    tag = subset_id.replace("/", "_")
    out = os.path.join(derived_root, "recs", "e2e3-check" if check else "e2e3", tag)
    partial = out + ".partial"
    os.makedirs(partial, exist_ok=True)
    res["files_sha256"] = {
        "genuine.csv.gz": runfiles.write_csv_gz(os.path.join(partial, "genuine.csv.gz"),
                                                GENUINE_FIELDS, rows),
        "impostors.csv.gz": runfiles.write_csv_gz(os.path.join(partial, "impostors.csv.gz"),
                                                  IMPOSTOR_FIELDS, imp_rows),
        "place.csv.gz": runfiles.write_csv_gz(os.path.join(partial, "place.csv.gz"), PLACE_FIELDS,
                                              place),
        "synthetic.csv.gz": runfiles.write_csv_gz(os.path.join(partial, "synthetic.csv.gz"),
                                                  SYNTHETIC_FIELDS, trials),
        "e4.csv.gz": runfiles.write_csv_gz(os.path.join(partial, "e4.csv.gz"), E4_FIELDS, e4_rows)}
    timing["file_sha256"] = runfiles.write_csv_gz(os.path.join(partial, "times.csv.gz"),
                                                  TIME_FIELDS, times)
    record = {"record": {"kind": "E2E3 step 1" + (" check" if check else ""),
                         "created": datetime.date.today().isoformat(),
                         "provisional": provisional},
              "declaration": decl_ref, "dataset": data["dataset"],
              "manifests_verified_before_run": data["verified"], "inputs": data["inputs"],
              "code": code, "sources_sha256": sources,
              "step0": {"path": os.path.relpath(tuning_path, repo_root),
                        "sha256": corpus.sha256_of(tuning_path)},
              "step0b": {"path": os.path.relpath(gate_path, repo_root),
                         "sha256": corpus.sha256_of(gate_path)},
              "seed": seed, "parameters": dict(d), "result": res, "times": timing,
              "wall_seconds": time.time() - started}
    runfiles.write_json(os.path.join(partial, "record.json"), record)
    outcome = runfiles.settle(out, partial)
    tracked = None if check else write_tracked(repo_root, record, len(main),
                                               len(data["impostors"]))
    log("%s: %s" % (outcome, out))
    return outcome, out, record, tracked


def write_tracked(repo_root, record, n_genuine, n_impostor):
    code = record["code"]
    rid = "%s-%s-E2E3-%s" % (datetime.date.today().strftime("%Y%m%d"),
                             SUBSET.replace("/", "_"), code["revision"][:7])
    d = os.path.join(repo_root, "runs", rid)
    path = os.path.join(d, "results.json")
    res = record["result"]
    keep = ("pairs", "pairs_with_ground_truth", "main_set", "outside_main_set_with_ground_truth",
            "without_ground_truth", "impostor_pairs", "synthetic_trials", "tuned_setting",
            "identity_gate", "over_bound", "a3_gate", "centroid_drift_px", "genuine",
            "oracle_gain", "versus", "mcnemar_p2", "holm", "impostors", "mechanism_1",
            "synthetic", "e4", "predictions", "stops", "files_sha256")
    tracked = {"run_id": rid, "dataset_id": SUBSET, "set": record["dataset"]["set"],
               "protocol_id": "E2E3-DB1A step 1: E2, E3 and E4",
               "declaration": record["declaration"], "metric_id": None,
               "statistics": "hit@K, chance and success as the declaration defines them; the "
                             "separation is auc@1 of MAN-metrics used as a statistic; not "
                             "registered metrics",
               "code_revision": code["revision"], "dirty": code["dirty"],
               "provisional": record["record"]["provisional"], "seed": record["seed"],
               "n_genuine": n_genuine, "n_impostor": n_impostor, "tools": record["inputs"],
               "descriptor_kernel": code["descriptor_kernel"],
               "prefilter_kernel": code["prefilter_kernel"],
               "manifests_verified_before_run": record["manifests_verified_before_run"],
               "sources_sha256": record["sources_sha256"], "step0": record["step0"],
               "step0b": record["step0b"], "parameters": record["parameters"],
               "result": {k: res[k] for k in keep}, "times": record["times"],
               "wall_seconds": record["wall_seconds"]}
    if os.path.exists(path):
        return path + " (kept; not replaced)"
    os.makedirs(d, exist_ok=True)
    runfiles.write_json(path, tracked)
    return path
