"""The two implementations of the descriptor, the Rust kernel (`descriptor`)
and the numpy check (`descriptor_numpy`), on every comparison of one
subset. It feeds nothing.

The owner decided on 2026-12-01 that this check runs on fvc2002/DB1_B only:
no subset is recomputed with numpy beyond it. `run` refuses any other.

The comparisons: every genuine pair of the subset's .MFR index (two files
with one sha256 left out, as in E0) and every pair of its .MFA index; both
extractors; the six variants; the parameters that `docs/descriptor.md`
quotes from the manuscript. For each comparison, the output of `compare`,
and the output of `match` for its first MATCHES anchor pairs, are compared
whole, every float bit for bit (by `repr`).

The output goes to `derived/recs/descriptor-backends/<subset>/record.json`.
"""
import logging
import os
import time

import numpy as np

from implementation.common import corpus, matching, pool, runfiles
from implementation.descriptor import descriptor, descriptor_numpy
from implementation.extraction import extraction, templates

logger = logging.getLogger(__name__)

MODULE = "implementation/descriptor/descriptor_backends.py"
MODULES = tuple("implementation/descriptor/%s.py" % m for m in (
    "descriptor", "descriptor_numpy", "descriptor_backends"))
SUBSETS = ("fvc2002/DB1_B",)
SERIAL_VAR = "DESCRIPTOR_BACKENDS_SERIAL"
MATCHES = 10      # anchor pairs per comparison whose matching is compared
EXAMPLES = 10     # differing comparisons kept in the record, at most
# the parameters of the manuscript, as docs/descriptor.md quotes them
PARAMETERS = {"square_side_px": 160.0, "distance_tolerance_px": 9.0,
              "angle_tolerance_deg": 48.0}
VARIANTS = tuple((r, a) for r in descriptor.REGIONS for a in descriptor.ANGLES)
_JOB = {}


def _canon(x):
    """Text that differs when one bit of one float differs."""
    if isinstance(x, dict):
        return "{%s}" % ", ".join("%s: %s" % (k, _canon(x[k])) for k in sorted(x))
    if isinstance(x, (list, tuple)):
        return "[%s]" % ", ".join(_canon(v) for v in x)
    if isinstance(x, np.ndarray):
        return _canon(x.tolist())
    if isinstance(x, (np.floating, np.integer)):
        return repr(x.item())
    return repr(x)


def compare(a, b, region, angle, params, matches=MATCHES):
    """`None` when both implementations give the same `compare` output, and
    the same `match` output for the first `matches` anchor pairs; otherwise
    the first output that differs, from each, as text."""
    args = (region, angle, params["square_side_px"], params["distance_tolerance_px"],
            params["angle_tolerance_deg"])
    fast = descriptor.compare(a, b, *args)
    plain = descriptor_numpy.compare(a, b, *args)
    if _canon(fast) != _canon(plain):
        return {"what": "compare", "rust": _canon(fast), "numpy": _canon(plain)}
    for i, j in list(zip(fast["anchor_a"].tolist(), fast["anchor_b"].tolist()))[:matches]:
        one = descriptor.match(a, b, i, j, *args)
        two = descriptor_numpy.match(a, b, i, j, *args)
        if _canon(one) != _canon(two):
            return {"what": "match %d %d" % (i, j), "rust": _canon(one), "numpy": _canon(two)}
    return None


def _one(task):
    k, e, v = task
    a, b = _JOB["pairs"][k]
    images = _JOB["images"]
    region, angle = VARIANTS[v]
    return compare(images[a][e]["all"], images[b][e]["all"], region, angle, PARAMETERS)


def run(repo_root, subset_id, derived_root):
    if subset_id not in SUBSETS:
        raise ValueError("%s: the backend check runs on %s only (owner decision "
                         "of 2026-12-01)" % (subset_id, ", ".join(SUBSETS)))
    started = time.time()
    res = matching.resolve(repo_root, subset_id)
    verified = matching.verify_manifests_first(
        repo_root, os.path.dirname(os.path.dirname(res["subset_dir"])))
    expected = res["checksum_list"].pop("expected")
    loaded = {e: templates.load_input(derived_root, subset_id, e)
              for e in templates.EXTRACTORS}
    names = sorted(expected)
    images = templates.load_images({e: loaded[e][0] for e in templates.EXTRACTORS}, names)
    genuine = [p for p in matching.read_index(res["index"]["MFR"]["path"])
               if expected[p[0]] != expected[p[1]]]
    impostor = matching.read_index(res["index"]["MFA"]["path"])
    logger.info("%s: %d genuine and %d impostor pairs, %d variants, both extractors", subset_id,
                len(genuine), len(impostor), len(VARIANTS))
    passes = []
    for kind, todo in (("genuine", genuine), ("impostor", impostor)):
        t0 = time.time()
        _JOB.clear()
        _JOB.update(images=images, pairs=todo)
        tasks = [(k, e, v) for k in range(len(todo)) for e in templates.EXTRACTORS
                 for v in range(len(VARIANTS))]
        differ = []
        try:
            for task, out in zip(tasks, pool.run(tasks, _one, SERIAL_VAR)):
                if out is not None:
                    k, e, v = task
                    differ.append({"a": todo[k][0], "b": todo[k][1], "extractor": e,
                                   "region": VARIANTS[v][0], "angle": VARIANTS[v][1], **out})
        finally:
            _JOB.clear()
        passes.append({"pairs": kind, "comparisons": len(tasks), "differ": len(differ),
                       "examples": differ[:EXAMPLES], "seconds": time.time() - t0})
        logger.info("%s pairs: %d comparisons, %d differ", kind, len(tasks), len(differ))
    code, provisional = extraction.provenance()
    code["modules"] = {m: corpus.sha256_of(os.path.join(repo_root, m)) for m in MODULES}
    code["descriptor_kernel"] = descriptor.info()
    inputs = {e: loaded[e][2] for e in templates.EXTRACTORS}
    provisional = provisional or any(i["extraction_provisional"] for i in inputs.values())
    record = {"record": {"kind": "descriptor, two implementations",
                         "provisional": provisional},
              "dataset": {"id": subset_id, "set": res["checksum_list"],
                          "index": {k: {"name": v["name"], "sha256": v["sha256"]}
                                    for k, v in res["index"].items()}},
              "manifests_verified_before_run": verified,
              "inputs": inputs,
              "code": code,
              "parameters": PARAMETERS, "variants": [list(v) for v in VARIANTS],
              "matches_compared_per_comparison": MATCHES,
              "comparisons": sum(p["comparisons"] for p in passes),
              "differ": sum(p["differ"] for p in passes),
              "passes": passes,
              "wall_seconds": time.time() - started, "workers": pool.cpus()}
    out = os.path.join(derived_root, "recs", "descriptor-backends",
                       subset_id.replace("/", "_"))
    os.makedirs(out, exist_ok=True)
    runfiles.write_json(os.path.join(out, "record.json"), record)
    return out, record
