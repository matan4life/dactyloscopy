"""The two implementations of the E0 search, `rust` and `numpy`, on every
search that `make ground-truth` makes for one subset. It feeds nothing.

The searches are those of the published run: the measuring pass and each k
of the grid, at the tolerances its record gives; every genuine pair with the
candidates the run keeps, and every impostor pair. Each search runs under
both implementations in the same process, and the two results are compared
whole: the transform, the counts, the RMS, the match set and every
candidate, every float bit for bit (by `repr`).

The output goes to `derived/recs/backends/<subset>/record.json`.
"""
import logging
import os
import time

from implementation.alignment import alignment, kernels, transforms
from implementation.common import corpus, matching, pool, runfiles
from implementation.extraction import extraction, templates

logger = logging.getLogger(__name__)

MODULE = "implementation/alignment/gt_backends.py"
MODULES = (
    MODULE,
    "implementation/alignment/alignment.py",
    "implementation/alignment/kernels.py",
    "implementation/alignment/transforms.py",
    "implementation/common/corpus.py",
    "implementation/common/matching.py",
    "implementation/common/manifest_verify.py",
    "implementation/common/pool.py",
    "implementation/common/rigid.py",
    "implementation/common/runfiles.py",
    "implementation/extraction/extraction.py",
    "implementation/extraction/iso_xyt.py",
    "implementation/extraction/templates.py",
)
SERIAL_VAR = "GT_BACKENDS_SERIAL"
EXAMPLES = 10     # differing searches kept in the record, at most
_JOB = {}


def compare(A, B, tol_p, tol_d, keep):
    """`None` when both implementations give the same result, otherwise the
    two results as text."""
    before = alignment.BACKEND
    try:
        alignment.BACKEND = "rust"
        fast = repr(alignment.search(A, B, tol_p, tol_d, keep=keep))
        alignment.BACKEND = "numpy"
        plain = repr(alignment.search(A, B, tol_p, tol_d, keep=keep))
    finally:
        alignment.BACKEND = before
    return None if fast == plain else {"rust": fast, "numpy": plain}


def _one(task):
    k, e = task
    a, b = _JOB["pairs"][k]
    images, keep = _JOB["images"], _JOB["keep"]
    return compare(images[a][e]["align"], images[b][e]["align"], *_JOB["tol"][e], keep)


def _passes(result):
    """The tolerances of the published run: the measuring pass and each k."""
    t = result["measuring_pass"]["tolerance"]
    out = [("measuring pass", {e: (t["position_px"], t["direction_deg"])
                               for e in templates.EXTRACTORS})]
    seen = set()
    for g in result["grid"].values():
        if g["k"] in seen:
            continue
        seen.add(g["k"])
        out.append(("k %g" % g["k"], {e: (v["position_px"], v["direction_deg"])
                                      for e, v in g["tolerance"].items()}))
    return out


def run(repo_root, subset_id, derived_root):
    started = time.time()
    data = runfiles.read_ground_truth(derived_root, subset_id)
    res = matching.resolve(repo_root, subset_id)
    verified = matching.verify_manifests_first(
        repo_root, os.path.dirname(os.path.dirname(res["subset_dir"])))
    expected = res["checksum_list"].pop("expected")
    loaded = {e: templates.load_input(derived_root, subset_id, e)
              for e in templates.EXTRACTORS}
    names = sorted(expected)
    images = templates.load_images({e: loaded[e][0] for e in templates.EXTRACTORS}, names)
    genuine = matching.read_index(res["index"]["MFR"]["path"])
    pairs = [p for p in genuine if expected[p[0]] != expected[p[1]]]
    impostors = [(a, b) for k, a in enumerate(names) for b in names[k + 1:]
                 if corpus.finger_of(a) != corpus.finger_of(b)]
    result = data["record"]["result"]
    used = result["impostors_used"]
    if used["set"] != "all":
        raise ValueError("the run used a sample of the impostor pairs; "
                         "this comparison covers only a run that used all")
    passes = []
    for label, tol in _passes(result):
        for kind, todo, keep in (("genuine", pairs, alignment.KEEP), ("impostor", impostors, 0)):
            t0 = time.time()
            _JOB.clear()
            _JOB.update(images=images, pairs=todo, tol=transforms.tolerances(tol), keep=keep)
            tasks = [(k, e) for k in range(len(todo)) for e in templates.EXTRACTORS]
            differ = []
            try:
                for task, out in zip(tasks, pool.run(tasks, _one, SERIAL_VAR)):
                    if out is not None:
                        differ.append({"a": todo[task[0]][0], "b": todo[task[0]][1],
                                       "extractor": task[1], **out})
            finally:
                _JOB.clear()
            passes.append({"pass": label, "pairs": kind, "keep": keep,
                           "tolerance": {e: {"position_px": v[0], "direction_deg": v[1]}
                                         for e, v in tol.items()},
                           "searches": len(tasks), "differ": len(differ),
                           "examples": differ[:EXAMPLES],
                           "seconds": time.time() - t0})
            logger.info("%s, %s pairs: %d searches, %d differ", label, kind, len(tasks),
                        len(differ))
    code, provisional = extraction.provenance()
    code["modules"] = {m: corpus.sha256_of(os.path.join(repo_root, m))
                       for m in MODULES}
    code["kernels"] = kernels.info()
    record = {"record": {"kind": "E0 search, two implementations",
                         "provisional": provisional},
              "dataset": {"id": subset_id, "set": res["checksum_list"]},
              "manifests_verified_before_run": verified,
              "ground_truth_record_sha256": data["record_sha256"],
              "code": code,
              "searches": sum(p["searches"] for p in passes),
              "differ": sum(p["differ"] for p in passes),
              "passes": passes,
              "wall_seconds": time.time() - started, "workers": pool.cpus()}
    out = os.path.join(derived_root, "recs", "backends", subset_id.replace("/", "_"))
    os.makedirs(out, exist_ok=True)
    runfiles.write_json(os.path.join(out, "record.json"), record)
    return out, record
