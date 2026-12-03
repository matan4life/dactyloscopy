"""The speed pilot of the descriptor (Brief RECS-2, version 3): the wall time
of `descriptor.compare` on the pairs of fvc2002/DB1_B, and what it gives for
the loads to come. It feeds nothing. It decides one thing: the stop
condition of the brief, an estimate above STOP_HOURS for fvc2002/DB1_A.

The pilot runs on fvc2002/DB1_B only (owner decision of 2026-12-01: no
subset beyond it is computed now). The estimate for DB1_A scales the time
measured on DB1_B; it assumes impressions of the same size, as both subsets
come from one sensor.

Input: every genuine pair of the .MFR index (two files with one sha256 left
out, as in E0) and every pair of the .MFA index; both extractors; two
variants, the model of the manuscript and (disk, from_minutia_direction);
the parameters of the manuscript.

- One thread: each comparison is timed in the parent, one after another.
- All threads: the same comparisons through `pool.run`, timed whole.

The output goes to `derived/recs/descriptor-pilot/<subset>/record.json`.
"""
import logging
import os
import time

import numpy as np

from implementation.common import corpus, matching, pool, runfiles
from implementation.descriptor import descriptor
from implementation.extraction import extraction, templates

logger = logging.getLogger(__name__)

MODULE = "implementation/studies/development/descriptor_pilot.py"
MODULES = ("implementation/descriptor/descriptor.py", MODULE)
SUBSETS = ("fvc2002/DB1_B",)
SERIAL_VAR = "DESCRIPTOR_PILOT_SERIAL"
VARIANTS = (("square", "from_x_axis"), ("disk", "from_minutia_direction"))
# the parameters of the manuscript, as docs/descriptor.md quotes them
PARAMETERS = {"square_side_px": 160.0, "distance_tolerance_px": 9.0,
              "angle_tolerance_deg": 48.0}
# the loads of the briefs, in comparisons
LOADS = {
    "E1": {"comparisons": 179520 + 3228,
           "source": "Brief RECS-3: 179 520 trials, plus 269 pairs x 2 extractors x 6 variants"},
    "tuning": {"comparisons": 96 * 269 * 2 * 6,
               "source": "Brief RECS-2 v3: 96 configurations x 269 pairs x 2 extractors x 6 variants"},
    "fvc2002/DB1_A": {"comparisons": (2560 + 4950) * 2 * 6,
                      "source": "Brief RECS-2 v3: (2560 + 4950) pairs x 2 extractors x 6 variants"},
}
STOP_HOURS = 12.0   # Brief RECS-2 v3: stop when the DB1_A estimate exceeds it
_JOB = {}


def summarise(values):
    v = np.asarray(values, float)
    if not len(v):
        return {"n": 0}
    p25, p50, p75 = np.percentile(v, [25, 50, 75])
    return {"n": int(len(v)), "median": float(p50), "p25": float(p25), "p75": float(p75),
            "mean": float(v.mean()), "max": float(v.max())}


def extrapolate(seconds_one_thread, seconds_all_threads, loads=LOADS):
    """Hours for each load, from the mean seconds per comparison."""
    return {name: {"comparisons": load["comparisons"], "source": load["source"],
                   "hours_one_thread": load["comparisons"] * seconds_one_thread / 3600.0,
                   "hours_all_threads": load["comparisons"] * seconds_all_threads / 3600.0}
            for name, load in loads.items()}


def same_counts(pool_out, rows):
    """True when the pool gave the region sizes and anchor counts of the
    timed pass, comparison by comparison."""
    return ([(list(sizes), int(n)) for sizes, n in pool_out]
            == [(list(r["region_minutiae"]), int(r["anchor_pairs"])) for r in rows])


def _compare(a, b, region, angle):
    out = descriptor.compare(a, b, region, angle, PARAMETERS["square_side_px"],
                             PARAMETERS["distance_tolerance_px"],
                             PARAMETERS["angle_tolerance_deg"])
    return list(out["region_minutiae"]), int(len(out["anchor_a"]))


def _one(task):
    k, e, v = task
    a, b = _JOB["pairs"][k]
    return _compare(_JOB["images"][a][e]["all"], _JOB["images"][b][e]["all"], *VARIANTS[v])


def run(repo_root, subset_id, derived_root):
    if subset_id not in SUBSETS:
        raise ValueError("%s: the pilot runs on %s only (owner decision of 2026-12-01)"
                         % (subset_id, ", ".join(SUBSETS)))
    started = time.time()
    res = matching.resolve(repo_root, subset_id)
    verified = matching.verify_manifests_first(
        repo_root, os.path.dirname(os.path.dirname(res["subset_dir"])))
    expected = res["checksum_list"].pop("expected")
    loaded = {e: templates.load_input(derived_root, subset_id, e)
              for e in templates.EXTRACTORS}
    names = sorted(expected)
    images = templates.load_images({e: loaded[e][0] for e in templates.EXTRACTORS}, names)
    pairs = [("genuine", p) for p in matching.read_index(res["index"]["MFR"]["path"])
             if expected[p[0]] != expected[p[1]]]
    pairs += [("impostor", p) for p in matching.read_index(res["index"]["MFA"]["path"])]
    tasks = [(k, e, v) for k in range(len(pairs)) for e in templates.EXTRACTORS
             for v in range(len(VARIANTS))]
    logger.info("%s: %d pairs, %d comparisons", subset_id, len(pairs), len(tasks))

    rows = []
    for k, e, v in tasks:
        kind, (a, b) = pairs[k]
        A, B = images[a][e]["all"], images[b][e]["all"]
        t0 = time.perf_counter()
        sizes, anchors = _compare(A, B, *VARIANTS[v])
        rows.append({"a": a, "b": b, "pairs": kind, "extractor": e,
                     "region": VARIANTS[v][0], "angle": VARIANTS[v][1],
                     "region_minutiae": sizes, "anchor_pairs": anchors,
                     "seconds": time.perf_counter() - t0})
    one = sum(r["seconds"] for r in rows) / len(rows)
    logger.info("one thread: %.4f s per comparison", one)

    _JOB.clear()
    _JOB.update(images=images, pairs=[p for _, p in pairs])
    try:
        t0 = time.perf_counter()
        again = list(pool.run(tasks, _one, SERIAL_VAR))
        pool_wall = time.perf_counter() - t0
    finally:
        _JOB.clear()
    if not same_counts(again, rows):
        raise RuntimeError("the pool gave other region sizes or anchor counts")
    every = pool_wall / len(tasks)
    logger.info("all threads: %.4f s per comparison, %d workers", every, pool.cpus())

    summary = {}
    for e in templates.EXTRACTORS:
        for region, angle in VARIANTS:
            sel = [r for r in rows if r["extractor"] == e and r["region"] == region
                   and r["angle"] == angle]
            summary["%s, %s, %s" % (e, region, angle)] = {
                "seconds": summarise([r["seconds"] for r in sel]),
                "anchor_pairs": summarise([r["anchor_pairs"] for r in sel]),
                "region_minutiae": summarise([m for r in sel for m in r["region_minutiae"]])}
    loads = extrapolate(one, every)
    stop = loads["fvc2002/DB1_A"]["hours_all_threads"] > STOP_HOURS
    code, provisional = extraction.provenance()
    code["modules"] = {m: corpus.sha256_of(os.path.join(repo_root, m)) for m in MODULES}
    code["descriptor_kernel"] = descriptor.info()
    inputs = {e: loaded[e][2] for e in templates.EXTRACTORS}
    provisional = provisional or any(i["extraction_provisional"] for i in inputs.values())
    record = {"record": {"kind": "descriptor speed pilot", "provisional": provisional},
              "dataset": {"id": subset_id, "set": res["checksum_list"],
                          "index": {k: {"name": v["name"], "sha256": v["sha256"]}
                                    for k, v in res["index"].items()}},
              "manifests_verified_before_run": verified,
              "inputs": inputs, "code": code,
              "parameters": PARAMETERS, "variants": [list(v) for v in VARIANTS],
              "pairs": {"genuine": sum(1 for k, _ in pairs if k == "genuine"),
                        "impostor": sum(1 for k, _ in pairs if k == "impostor")},
              "comparisons": len(tasks),
              "one_thread": {"seconds_per_comparison": one},
              "all_threads": {"wall_seconds": pool_wall, "workers": pool.cpus(),
                              "seconds_per_comparison": every},
              "summary": summary, "loads": loads,
              "stop": {"limit_hours": STOP_HOURS, "load": "fvc2002/DB1_A",
                       "estimate_hours": loads["fvc2002/DB1_A"]["hours_all_threads"],
                       "stop": stop},
              "rows": rows, "wall_seconds": time.time() - started}
    out = os.path.join(derived_root, "recs", "descriptor-pilot", subset_id.replace("/", "_"))
    os.makedirs(out, exist_ok=True)
    runfiles.write_json(os.path.join(out, "record.json"), record)
    return out, record
