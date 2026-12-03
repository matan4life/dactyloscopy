"""The two implementations of the reference methods, the Rust kernel and the
numpy reference of `references.py`, on every comparison of fvc2002/DB1_B.
It feeds nothing.

The comparisons: every genuine pair of the .MFR index (two files with one
sha256 left out, as in E0) and every pair of the .MFA index; both
extractors. For each comparison: the Jiang-Yau ranking at each c of the
grid; the Hough peaks at each m of the grid, K = 20; the verification of the
top 1 and the top 20 peaks. Each output is compared whole, every float bit
for bit (by `repr`). The weights come from the E1 levels record, the bins
and the tolerances from the E0 record of the subset.

The output goes to `derived/recs/reference-backends/<subset>/record.json`.
"""
import json
import logging
import os
import time

from implementation.alignment import alignment
from implementation.common import corpus, matching, pool, runfiles
from implementation.extraction import extraction, templates
from implementation.references import references
from implementation.descriptor.descriptor_backends import _canon

logger = logging.getLogger(__name__)

MODULE = "implementation/references/references_backends.py"
MODULES = tuple("implementation/references/%s.py" % m for m in (
    "references", "references_backends"))
SUBSETS = ("fvc2002/DB1_B",)
SERIAL_VAR = "REFERENCE_BACKENDS_SERIAL"
LEVELS = "recs/e1-levels/fvc2002_DB1_B/record.json"
PEAKS = 20
EXAMPLES = 10
_JOB = {}


def compare(A, B, Aal, Bal, levels, e, tol):
    """`None` when both backends agree on every output; otherwise the first
    output that differs, from each, as text."""
    for c in references.C_GRID:
        w = references.weights(levels, e, c)
        one, two = (references.jy_rank(A, B, *w, backend=x) for x in ("rust", "numpy"))
        if _canon(one) != _canon(two):
            return {"what": "jy_rank c=%g" % c, "rust": _canon(one), "numpy": _canon(two)}
    for m in references.M_GRID:
        bins = (m * tol[1], m * tol[0], PEAKS)
        one, two = (references.hough(Aal, Bal, *bins, backend=x) for x in ("rust", "numpy"))
        if _canon(one) != _canon(two):
            return {"what": "hough m=%g" % m, "rust": _canon(one), "numpy": _canon(two)}
        for K in (1, PEAKS):
            hyp = (one["phi"][:K], one["tx"][:K], one["ty"][:K])
            x = references.hyp_search(Aal, Bal, *tol, *hyp, backend="rust")
            y = references.hyp_search(Aal, Bal, *tol, *hyp, backend="numpy")
            if _canon(x) != _canon(y):
                return {"what": "hyp_search m=%g K=%d" % (m, K), "rust": _canon(x),
                        "numpy": _canon(y)}
    return None


def _one(task):
    k, e = task
    a, b = _JOB["pairs"][k]
    im = _JOB["images"]
    return compare(im[a][e]["all"], im[b][e]["all"], im[a][e]["align"], im[b][e]["align"],
                   _JOB["levels"], e, _JOB["tol"][e])


def run(repo_root, subset_id, derived_root):
    if subset_id not in SUBSETS:
        raise ValueError("%s: the backend check runs on %s only" % (subset_id, ", ".join(SUBSETS)))
    started = time.time()
    alignment.BACKEND = "numpy"     # the numpy reference counts with numpy
    res = matching.resolve(repo_root, subset_id)
    verified = matching.verify_manifests_first(
        repo_root, os.path.dirname(os.path.dirname(res["subset_dir"])))
    expected = res["checksum_list"].pop("expected")
    loaded = {e: templates.load_input(derived_root, subset_id, e) for e in templates.EXTRACTORS}
    names = sorted(expected)
    images = templates.load_images({e: loaded[e][0] for e in templates.EXTRACTORS}, names)
    genuine = [p for p in matching.read_index(res["index"]["MFR"]["path"])
               if expected[p[0]] != expected[p[1]]]
    impostor = matching.read_index(res["index"]["MFA"]["path"])
    levels_path = os.path.join(derived_root, LEVELS)
    with open(levels_path, encoding="utf-8") as fp:
        levels = json.load(fp)["levels"]
    e0 = runfiles.read_ground_truth(derived_root, subset_id)
    got = e0["record"]["result"]["tolerance"]
    tol = {e: (float(got[e]["position_px"]), float(got[e]["direction_deg"]))
           for e in templates.EXTRACTORS}
    logger.info("%s: %d genuine and %d impostor pairs, both extractors", subset_id, len(genuine),
                len(impostor))
    passes = []
    for kind, todo in (("genuine", genuine), ("impostor", impostor)):
        t0 = time.time()
        _JOB.clear()
        _JOB.update(images=images, pairs=todo, levels=levels, tol=tol)
        tasks = [(k, e) for k in range(len(todo)) for e in templates.EXTRACTORS]
        differ = []
        try:
            for task, out in zip(tasks, pool.run(tasks, _one, SERIAL_VAR)):
                if out is not None:
                    k, e = task
                    differ.append({"a": todo[k][0], "b": todo[k][1], "extractor": e, **out})
        finally:
            _JOB.clear()
        passes.append({"pairs": kind, "comparisons": len(tasks), "differ": len(differ),
                       "examples": differ[:EXAMPLES], "seconds": time.time() - t0})
        logger.info("%s pairs: %d comparisons, %d differ", kind, len(tasks), len(differ))
    code, provisional = extraction.provenance()
    code["modules"] = {m: corpus.sha256_of(os.path.join(repo_root, m)) for m in MODULES}
    code["references_kernel"] = references.info()
    inputs = {e: loaded[e][2] for e in templates.EXTRACTORS}
    provisional = provisional or any(i["extraction_provisional"] for i in inputs.values())
    record = {"record": {"kind": "reference methods, two implementations",
                         "provisional": provisional},
              "dataset": {"id": subset_id, "set": res["checksum_list"],
                          "index": {k: {"name": v["name"], "sha256": v["sha256"]}
                                    for k, v in res["index"].items()}},
              "manifests_verified_before_run": verified, "inputs": inputs, "code": code,
              "levels_record_sha256": corpus.sha256_of(levels_path),
              "e0_record_sha256": e0["record_sha256"],
              "c_grid": list(references.C_GRID), "m_grid": list(references.M_GRID),
              "peaks": PEAKS, "tolerances": {e: list(v) for e, v in tol.items()},
              "comparisons": sum(p["comparisons"] for p in passes),
              "differ": sum(p["differ"] for p in passes), "passes": passes,
              "wall_seconds": time.time() - started, "workers": pool.cpus()}
    out = os.path.join(derived_root, "recs", "reference-backends", subset_id.replace("/", "_"))
    os.makedirs(out, exist_ok=True)
    runfiles.write_json(os.path.join(out, "record.json"), record)
    return out, record
