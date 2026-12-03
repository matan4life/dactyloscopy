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
from typing import NamedTuple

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
SERIAL_VARIABLE = "GT_BACKENDS_SERIAL"
EXAMPLES = 10     # differing searches kept in the record, at most
_JOB = {}


class SearchSet(NamedTuple):
    """The templates of the subset, the genuine pairs of two distinct
    images and every impostor pair."""
    images: dict
    genuine: list
    impostor: list


class SearchPass(NamedTuple):
    """One pass of the published run on one kind of pair."""
    label: str
    tolerance: dict
    kind: str
    pairs: list
    n_candidates: int


def run(repo_root, subset_id, derived_root):
    """Compare the two implementations on every search of the published
    ground-truth run of one subset, and write the record."""
    started = time.time()
    ground_truth = runfiles.read_ground_truth(derived_root, subset_id)
    resolved = matching.resolve(repo_root, subset_id)
    verified = matching.verify_manifests_first(
        repo_root, os.path.dirname(os.path.dirname(resolved["subset_dir"])))
    search_set = _load_search_set(derived_root, subset_id, resolved)
    result = ground_truth["record"]["result"]
    _check_every_impostor_was_used(result)
    passes = _compare_every_pass(result, search_set)
    code, is_provisional = _collect_code_provenance(repo_root)
    record = {"record": {"kind": "E0 search, two implementations",
                         "provisional": is_provisional},
              "dataset": {"id": subset_id, "set": resolved["checksum_list"]},
              "manifests_verified_before_run": verified,
              "ground_truth_record_sha256": ground_truth["record_sha256"],
              "code": code,
              **_summarise_passes(passes),
              "wall_seconds": time.time() - started, "workers": pool.count_workers()}
    return _write_record(derived_root, subset_id, record), record


def _load_search_set(derived_root, subset_id, resolved):
    """The templates of every image of the checksum list, and the pairs to search."""
    expected = resolved["checksum_list"].pop("expected")
    loaded = {extractor: templates.load_input(derived_root, subset_id, extractor)
              for extractor in templates.EXTRACTORS}
    names = sorted(expected)
    images = templates.load_images(
        {extractor: loaded[extractor][0] for extractor in templates.EXTRACTORS}, names)
    genuine = matching.read_index(resolved["index"]["MFR"]["path"])
    pairs = [pair for pair in genuine if expected[pair[0]] != expected[pair[1]]]
    impostor = [(name_a, name_b) for index, name_a in enumerate(names)
                for name_b in names[index + 1:]
                if corpus.parse_finger(name_a) != corpus.parse_finger(name_b)]
    return SearchSet(images, pairs, impostor)


def _check_every_impostor_was_used(result):
    if result["impostors_used"]["set"] != "all":
        raise ValueError("the run used a sample of the impostor pairs; "
                         "this comparison covers only a run that used all")


def _compare_every_pass(result, search_set):
    """Each pass of the published run, on the genuine and then the impostor pairs."""
    passes = []
    for label, tolerance in _list_passes(result):
        for kind, todo, n_candidates in (("genuine", search_set.genuine, alignment.N_CANDIDATES),
                                         ("impostor", search_set.impostor, 0)):
            passes.append(_compare_pass(SearchPass(label, tolerance, kind, todo, n_candidates),
                                        search_set.images))
    return passes


def _list_passes(result):
    """The tolerances of the published run: the measuring pass and each k."""
    tolerance = result["measuring_pass"]["tolerance"]
    out = [("measuring pass", {extractor: (tolerance["position_px"], tolerance["direction_deg"])
                               for extractor in templates.EXTRACTORS})]
    seen = set()
    for grid_entry in result["grid"].values():
        if grid_entry["k"] in seen:
            continue
        seen.add(grid_entry["k"])
        out.append(("k %g" % grid_entry["k"], {
            extractor: (extractor_tolerance["position_px"], extractor_tolerance["direction_deg"])
            for extractor, extractor_tolerance in grid_entry["tolerance"].items()}))
    return out


def _compare_pass(search_pass, images):
    pass_started = time.time()
    tasks = [(index, extractor) for index in range(len(search_pass.pairs))
             for extractor in templates.EXTRACTORS]
    differing = _run_comparisons(search_pass, images, tasks)
    logger.info("%s, %s pairs: %d searches, %d differ", search_pass.label, search_pass.kind,
                len(tasks), len(differing))
    return {"pass": search_pass.label, "pairs": search_pass.kind,
            "keep": search_pass.n_candidates, "tolerance": {
                extractor: {"position_px": extractor_tolerance[0],
                            "direction_deg": extractor_tolerance[1]}
                for extractor, extractor_tolerance in search_pass.tolerance.items()},
            "searches": len(tasks), "differ": len(differing), "examples": differing[:EXAMPLES],
            "seconds": time.time() - pass_started}


def _run_comparisons(search_pass, images, tasks):
    """The searches of `tasks` that differ, run in the pool."""
    _JOB.clear()
    _JOB.update(images=images, pairs=search_pass.pairs,
                tol=transforms.build_tolerances(search_pass.tolerance),
                keep=search_pass.n_candidates)
    try:
        return _collect_differences(search_pass.pairs, tasks)
    finally:
        _JOB.clear()


def _collect_differences(pairs, tasks):
    differing = []
    for task, difference in zip(tasks, pool.run(tasks, _compare_task, SERIAL_VARIABLE)):
        if difference is not None:
            differing.append({"a": pairs[task[0]][0], "b": pairs[task[0]][1],
                              "extractor": task[1], **difference})
    return differing


def _compare_task(task):
    pair_index, extractor = task
    name_a, name_b = _JOB["pairs"][pair_index]
    images, n_candidates = _JOB["images"], _JOB["keep"]
    return compare(alignment.Problem(images[name_a][extractor]["align"],
                                     images[name_b][extractor]["align"], *_JOB["tol"][extractor]),
                   n_candidates)


def compare(problem, n_candidates):
    """`None` when both implementations give the same result for the search
    `problem`, an `alignment.Problem`; otherwise the two results as text."""
    before = alignment.BACKEND
    try:
        fast = _search_as_text("rust", problem, n_candidates)
        plain = _search_as_text("numpy", problem, n_candidates)
    finally:
        alignment.BACKEND = before
    return None if fast == plain else {"rust": fast, "numpy": plain}


def _search_as_text(backend, problem, n_candidates):
    alignment.BACKEND = backend
    return repr(alignment.search(problem, n_candidates=n_candidates))


def _collect_code_provenance(repo_root):
    """The provenance of the code, with the sha256 of each module and the
    kernels; and whether the record is provisional."""
    code, is_provisional = extraction.read_provenance()
    code["modules"] = {module: corpus.compute_sha256(os.path.join(repo_root, module))
                       for module in MODULES}
    code["kernels"] = kernels.collect_kernel_provenance()
    return code, is_provisional


def _summarise_passes(passes):
    return {"searches": sum(search_pass["searches"] for search_pass in passes),
            "differ": sum(search_pass["differ"] for search_pass in passes),
            "passes": passes}


def _write_record(derived_root, subset_id, record):
    """Write the record to its run directory under `derived/`, and return the directory."""
    output_dir = runfiles.locate_output_dir(derived_root, "backends", subset_id)
    os.makedirs(output_dir, exist_ok=True)
    runfiles.write_json(os.path.join(output_dir, "record.json"), record)
    return output_dir
