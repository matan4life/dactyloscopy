"""E4 of `experiments/E2E3-DB1A.toml`: the descriptor as a pre-filter for
the rigid alignment of E0, and step 0b, its gate on fvc2002/DB1_B.

A filter ranks the anchor pairs of the regions of two impressions. Its
first K anchor pairs are the candidates of `prefilter.search`, the E0
search restricted to a list. The kept transform succeeds when
`transforms.apart`, the E0 stability measure, puts it at most the E0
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
import logging
import os
import time

import numpy as np

from implementation.alignment import prefilter
from implementation.common import corpus, declarations, pool, runfiles
from implementation.extraction import extraction, templates
from implementation.studies.e2e3 import e2e3

logger = logging.getLogger(__name__)

MODULE = "implementation/studies/e2e3/e4.py"
MODULES = ("implementation/alignment/alignment.py", "implementation/alignment/prefilter.py",
           "implementation/studies/e2e3/e2e3.py", MODULE)
GATE_SUBSET = "fvc2002/DB1_B"
GATE_SERIAL_VAR = "E4_GATE_SERIAL"
GATE_SOURCES = ("e0_record_DB1_B",)
_JOB = {}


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


def run_gate(repo_root, derived_root):
    started = time.time()
    decl, decl_ref = declarations.read(repo_root, e2e3.DECLARATION)
    if decl["step0b"]["subset"] != GATE_SUBSET:
        raise ValueError("step 0b runs on %s" % GATE_SUBSET)
    sources = declarations.check_sources(decl, repo_root, derived_root, GATE_SOURCES)
    data = templates.load_subset(repo_root, derived_root, GATE_SUBSET, decl)
    e0 = data["e0"]
    tol = prefilter.gate_tolerances(decl, e0["record"], "tolerance_DB1_B")
    main = data["main"]
    _JOB.clear()
    _JOB.update(records=e0["pairs"], images=data["images"], tol=tol)
    rows = []
    try:
        logger.info("%d main-set pairs, both extractors, the exhaustive list", len(main))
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
    logger.info("%s: %s", outcome, out)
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
