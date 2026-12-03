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
import itertools
import logging
import os
import time
from typing import NamedTuple

import numpy as np

from implementation.common import corpus, matching, pool, runfiles
from implementation.descriptor import descriptor
from implementation.extraction import extraction, templates

logger = logging.getLogger(__name__)

MODULE = "implementation/studies/development/descriptor_pilot.py"
MODULES = ("implementation/descriptor/descriptor.py", MODULE)
SUBSETS = ("fvc2002/DB1_B",)
SERIAL_VARIABLE = "DESCRIPTOR_PILOT_SERIAL"
VARIANTS = (("square", "from_x_axis"), ("disk", "from_minutia_direction"))
# the parameters of the manuscript, as docs/descriptor.md quotes them
PARAMETERS = {"square_side_px": 160.0, "distance_tolerance_px": 9.0,
              "angle_tolerance_deg": 48.0}
# the loads of the briefs, in comparisons
LOADS = {
    "E1": {"comparisons": 179520 + 3228,
           "source": "Brief RECS-3: 179 520 trials, plus 269 pairs x 2 extractors x 6 variants"},
    "tuning": {"comparisons": 96 * 269 * 2 * 6,
               "source": "Brief RECS-2 v3: 96 configurations x 269 pairs x 2 extractors "
                         "x 6 variants"},
    "fvc2002/DB1_A": {"comparisons": (2560 + 4950) * 2 * 6,
                      "source": "Brief RECS-2 v3: (2560 + 4950) pairs x 2 extractors "
                                "x 6 variants"},
}
STOP_HOURS = 12.0   # Brief RECS-2 v3: stop when the DB1_A estimate exceeds it
STOP_LOAD = "fvc2002/DB1_A"
_JOB = {}
SECONDS_PER_HOUR = 3600.0
LOWER_QUARTILE_PERCENT = 25
MEDIAN_PERCENT = 50
UPPER_QUARTILE_PERCENT = 75


class PilotSources(NamedTuple):
    """What the pilot reads: the resolved subset, the report of its
    manifests, the input block of each extractor, the images, and each pair
    as (kind, (a, b))."""
    resolved: dict
    verified: object
    inputs: dict
    images: dict
    pairs: list


def run(repo_root, subset_id, derived_root):
    """The pilot on `subset_id`: (output_dir, record)."""
    check_subset(subset_id)
    started = time.time()
    sources = read_sources(repo_root, subset_id, derived_root)
    tasks = [(pair_index, extractor, variant_index) for pair_index in range(len(sources.pairs))
             for extractor in templates.EXTRACTORS for variant_index in range(len(VARIANTS))]
    logger.info("%s: %d pairs, %d comparisons", subset_id, len(sources.pairs), len(tasks))
    rows, timing = time_comparisons(tasks, sources)
    loads = extrapolate(timing["one_thread"]["seconds_per_comparison"],
                        timing["all_threads"]["seconds_per_comparison"])
    record = build_record(repo_root, subset_id, sources)
    record.update(parameters=PARAMETERS, variants=[list(variant) for variant in VARIANTS],
                  pairs=count_pairs(sources.pairs), comparisons=len(tasks), **timing,
                  summary=summarise_cells(rows), loads=loads, stop=describe_stop(loads),
                  rows=rows, wall_seconds=time.time() - started)
    output_dir = runfiles.locate_output_dir(derived_root, "descriptor-pilot", subset_id)
    os.makedirs(output_dir, exist_ok=True)
    runfiles.write_json(os.path.join(output_dir, "record.json"), record)
    return output_dir, record


def check_subset(subset_id):
    if subset_id not in SUBSETS:
        raise ValueError("%s: the pilot runs on %s only (owner decision of 2026-12-01)"
                         % (subset_id, ", ".join(SUBSETS)))


def read_sources(repo_root, subset_id, derived_root):
    """The subset after its manifests are verified, the templates, and every
    genuine pair without the duplicates and every impostor pair."""
    resolved = matching.resolve(repo_root, subset_id)
    verified = matching.verify_manifests_first(
        repo_root, os.path.dirname(os.path.dirname(resolved["subset_dir"])))
    expected = resolved["checksum_list"].pop("expected")
    loaded = {extractor: templates.load_input(derived_root, subset_id, extractor)
              for extractor in templates.EXTRACTORS}
    images = templates.load_images(
        {extractor: loaded[extractor][0] for extractor in templates.EXTRACTORS}, sorted(expected))
    pairs = [("genuine", pair) for pair in matching.read_index(resolved["index"]["MFR"]["path"])
             if expected[pair[0]] != expected[pair[1]]]
    pairs += [("impostor", pair) for pair in matching.read_index(resolved["index"]["MFA"]["path"])]
    return PilotSources(resolved, verified,
                        {extractor: loaded[extractor][2] for extractor in templates.EXTRACTORS},
                        images, pairs)


def time_comparisons(tasks, sources):
    """The row of each comparison timed on one thread, and the time per
    comparison on one thread and on all threads."""
    rows = time_one_thread(tasks, sources)
    seconds_one_thread = sum(row["seconds"] for row in rows) / len(rows)
    logger.info("one thread: %.4f s per comparison", seconds_one_thread)
    pool_wall_seconds = time_all_threads(tasks, sources, rows)
    seconds_all_threads = pool_wall_seconds / len(tasks)
    logger.info("all threads: %.4f s per comparison, %d workers", seconds_all_threads,
                pool.count_workers())
    return rows, {"one_thread": {"seconds_per_comparison": seconds_one_thread},
                  "all_threads": {"wall_seconds": pool_wall_seconds,
                                  "workers": pool.count_workers(),
                                  "seconds_per_comparison": seconds_all_threads}}


def time_one_thread(tasks, sources):
    """Each comparison timed in this process, one after another."""
    rows = []
    for pair_index, extractor, variant_index in tasks:
        kind, (name_a, name_b) = sources.pairs[pair_index]
        minutiae_a, minutiae_b = (sources.images[name_a][extractor]["all"],
                                  sources.images[name_b][extractor]["all"])
        counter_started = time.perf_counter()
        sizes, n_anchor_pairs = _compare(minutiae_a, minutiae_b, VARIANTS[variant_index])
        rows.append({"a": name_a, "b": name_b, "pairs": kind, "extractor": extractor,
                     "region": VARIANTS[variant_index][0], "angle": VARIANTS[variant_index][1],
                     "region_minutiae": sizes, "anchor_pairs": n_anchor_pairs,
                     "seconds": time.perf_counter() - counter_started})
    return rows


def time_all_threads(tasks, sources, rows):
    """The wall time of the same comparisons through `pool.run`, which must
    give the counts of `rows`."""
    _JOB.clear()
    _JOB.update(images=sources.images, pairs=[pair for _, pair in sources.pairs])
    try:
        counter_started = time.perf_counter()
        pool_outputs = list(pool.run(tasks, _compare_task, SERIAL_VARIABLE))
        pool_wall_seconds = time.perf_counter() - counter_started
    finally:
        _JOB.clear()
    if not has_same_counts(pool_outputs, rows):
        raise RuntimeError("the pool gave other region sizes or anchor counts")
    return pool_wall_seconds


def _compare(minutiae_a, minutiae_b, variant):
    region, angle = variant
    comparison = descriptor.compare(
        minutiae_a, minutiae_b, region, angle, PARAMETERS["square_side_px"],
        PARAMETERS["distance_tolerance_px"], PARAMETERS["angle_tolerance_deg"])
    return list(comparison["region_minutiae"]), int(len(comparison["anchor_a"]))


def _compare_task(task):
    pair_index, extractor, variant_index = task
    name_a, name_b = _JOB["pairs"][pair_index]
    return _compare(_JOB["images"][name_a][extractor]["all"],
                    _JOB["images"][name_b][extractor]["all"], VARIANTS[variant_index])


def has_same_counts(pool_outputs, rows):
    """True when the pool gave the region sizes and anchor counts of the
    timed pass, comparison by comparison."""
    return ([(list(sizes), int(n_anchor_pairs)) for sizes, n_anchor_pairs in pool_outputs]
            == [(list(row["region_minutiae"]), int(row["anchor_pairs"])) for row in rows])


def extrapolate(seconds_one_thread, seconds_all_threads, loads=LOADS):
    """Hours for each load, from the mean seconds per comparison."""
    return {
        name: {"comparisons": load["comparisons"], "source": load["source"],
               "hours_one_thread": load["comparisons"] * seconds_one_thread / SECONDS_PER_HOUR,
               "hours_all_threads": load["comparisons"] * seconds_all_threads / SECONDS_PER_HOUR}
        for name, load in loads.items()}


def build_record(repo_root, subset_id, sources):
    """The record without the timing."""
    code, is_provisional = extraction.read_provenance()
    code["modules"] = {module: corpus.compute_sha256(os.path.join(repo_root, module))
                       for module in MODULES}
    code["descriptor_kernel"] = descriptor.collect_kernel_provenance()
    is_provisional = is_provisional or any(extractor_input["extraction_provisional"]
                                           for extractor_input in sources.inputs.values())
    resolved = sources.resolved
    return {
        "record": {"kind": "descriptor speed pilot", "provisional": is_provisional},
        "dataset": {"id": subset_id, "set": resolved["checksum_list"],
                    "index": {kind: {"name": index_file["name"], "sha256": index_file["sha256"]}
                              for kind, index_file in resolved["index"].items()}},
        "manifests_verified_before_run": sources.verified, "inputs": sources.inputs, "code": code}


def count_pairs(pairs):
    return {"genuine": sum(1 for kind, _ in pairs if kind == "genuine"),
            "impostor": sum(1 for kind, _ in pairs if kind == "impostor")}


def summarise_cells(rows):
    """The seconds, the anchor pairs and the region sizes of each extractor
    and variant."""
    summary = {}
    for extractor, (region, angle) in itertools.product(templates.EXTRACTORS, VARIANTS):
        cell_rows = [row for row in rows if row["extractor"] == extractor
                     and row["region"] == region and row["angle"] == angle]
        summary["%s, %s, %s" % (extractor, region, angle)] = {
            "seconds": summarise([row["seconds"] for row in cell_rows]),
            "anchor_pairs": summarise([row["anchor_pairs"] for row in cell_rows]),
            "region_minutiae": summarise([size for row in cell_rows
                                          for size in row["region_minutiae"]])}
    return summary


def summarise(values):
    value_array = np.asarray(values, float)
    if not len(value_array):
        return {"n": 0}
    p25, p50, p75 = np.percentile(value_array,
                                  [LOWER_QUARTILE_PERCENT, MEDIAN_PERCENT, UPPER_QUARTILE_PERCENT])
    return {"n": int(len(value_array)), "median": float(p50), "p25": float(p25), "p75": float(p75),
            "mean": float(value_array.mean()), "max": float(value_array.max())}


def describe_stop(loads):
    """The stop condition of the brief: the estimate of fvc2002/DB1_A on all
    threads above STOP_HOURS."""
    estimate_hours = loads[STOP_LOAD]["hours_all_threads"]
    return {"limit_hours": STOP_HOURS, "load": STOP_LOAD, "estimate_hours": estimate_hours,
            "stop": estimate_hours > STOP_HOURS}
