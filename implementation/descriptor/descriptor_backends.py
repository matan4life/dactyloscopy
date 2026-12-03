"""The two implementations of the descriptor, the Rust kernel (`descriptor`)
and the numpy check (`descriptor_numpy`), on every comparison of one
subset. It feeds nothing.

The owner decided on 2026-12-01 that this check runs on fvc2002/DB1_B only:
no subset is recomputed with numpy beyond it. `run` refuses any other.

The comparisons: every genuine pair of the subset's .MFR index (two files
with one sha256 left out, as in E0) and every pair of its .MFA index; both
extractors; the six variants; the parameters that `docs/descriptor.md`
quotes from the manuscript. For each comparison, the output of `compare`,
and the output of `match` for its first N_MATCHINGS_COMPARED anchor pairs, are
compared
whole, every float bit for bit (by `repr`).

The output goes to `derived/recs/descriptor-backends/<subset>/record.json`.
"""
import logging
import os
import time
from typing import Callable, NamedTuple

import numpy as np

from implementation.common import corpus, matching, pool, runfiles
from implementation.descriptor import descriptor, descriptor_numpy
from implementation.extraction import extraction, templates

logger = logging.getLogger(__name__)

MODULES = tuple("implementation/descriptor/%s.py" % module_name for module_name in (
    "descriptor", "descriptor_numpy", "descriptor_backends"))
SUBSETS = ("fvc2002/DB1_B",)
SERIAL_VARIABLE = "DESCRIPTOR_BACKENDS_SERIAL"
N_MATCHINGS_COMPARED = 10      # anchor pairs per comparison whose matching is compared
EXAMPLES = 10     # differing comparisons kept in the record, at most
# the parameters of the manuscript, as docs/descriptor.md quotes them
PARAMETERS = {"square_side_px": 160.0, "distance_tolerance_px": 9.0,
              "angle_tolerance_deg": 48.0}
VARIANTS = tuple((region, angle) for region in descriptor.REGIONS for angle in descriptor.ANGLES)
_JOB = {}


class Setting(NamedTuple):
    """One variant of the descriptor, its parameters ({square_side_px,
    distance_tolerance_px, angle_tolerance_deg}), and the number of anchor
    pairs whose matching is compared."""
    region: str
    angle: str
    parameters: dict
    n_matchings: int = N_MATCHINGS_COMPARED


class Subset(NamedTuple):
    """A subset whose manifests are verified: its pairs and its images."""
    subset_id: str
    resolved: dict
    verified: dict
    loaded: dict            # extractor -> the output of `templates.load_input`
    images: dict
    genuine: list
    impostor: list


class BackendCheck(NamedTuple):
    """What a backend check gives to `run_pass`."""
    job: dict                   # the `_JOB` of the module of `compare_task`
    compare_task: Callable      # `pool.run` calls it on each task
    serial_variable: str
    list_tasks: Callable        # the number of pairs -> the tasks of a pass
    describe_task: Callable     # (pairs, task) -> the fields that name the task


class Provenance(NamedTuple):
    code: dict
    inputs: dict
    is_provisional: bool


def _compare_task(task):
    pair_index, extractor, variant_index = task
    name_a, name_b = _JOB["pairs"][pair_index]
    images = _JOB["images"]
    region, angle = VARIANTS[variant_index]
    return compare(images[name_a][extractor]["all"], images[name_b][extractor]["all"],
                   Setting(region, angle, PARAMETERS))


def run(repo_root, subset_id, derived_root):
    """Compare the two implementations on every comparison of `subset_id`,
    and write the record. Returns (the output directory, the record)."""
    if subset_id not in SUBSETS:
        raise ValueError("%s: the backend check runs on %s only (owner decision "
                         "of 2026-12-01)" % (subset_id, ", ".join(SUBSETS)))
    started = time.time()
    subset = load_subset(repo_root, subset_id, derived_root)
    logger.info("%s: %d genuine and %d impostor pairs, %d variants, both extractors", subset_id,
                len(subset.genuine), len(subset.impostor), len(VARIANTS))
    check = BackendCheck(_JOB, _compare_task, SERIAL_VARIABLE, _list_tasks, _describe_task)
    passes = [run_pass(check, kind, {"images": subset.images, "pairs": pairs})
              for kind, pairs in list_pair_kinds(subset)]
    record = {**_build_record_head(repo_root, subset), "parameters": PARAMETERS,
              "variants": [list(variant) for variant in VARIANTS],
              "matches_compared_per_comparison": N_MATCHINGS_COMPARED,
              **build_record_tail(passes, started)}
    return write_record(runfiles.locate_output_dir(derived_root, "descriptor-backends", subset_id),
                        record)


def _build_record_head(repo_root, subset):
    provenance = collect_provenance(repo_root, MODULES, subset.loaded)
    provenance.code["descriptor_kernel"] = descriptor.collect_kernel_provenance()
    return build_record_head("descriptor, two implementations", subset, provenance)


def compare(minutiae_a, minutiae_b, setting):
    """`None` when both implementations give the same `compare` output, and
    the same `match` output for the first `setting.n_matchings` anchor
    pairs; otherwise the first output that differs, from each, as text."""
    arguments = (setting.region, setting.angle, setting.parameters["square_side_px"],
                 setting.parameters["distance_tolerance_px"],
                 setting.parameters["angle_tolerance_deg"])
    rust_output = descriptor.compare(minutiae_a, minutiae_b, *arguments)
    numpy_output = descriptor_numpy.compare(minutiae_a, minutiae_b, *arguments)
    difference = describe_difference("compare", rust_output, numpy_output)
    if difference is not None:
        return difference
    anchor_pairs = list(zip(rust_output["anchor_a"].tolist(), rust_output["anchor_b"].tolist()))
    return find_first_difference(
        _compare_matchings((minutiae_a, minutiae_b), anchor_pair, arguments)
        for anchor_pair in anchor_pairs[:setting.n_matchings])


def _compare_matchings(minutiae_pair, anchor_pair, arguments):
    i, j = anchor_pair
    rust_matching = descriptor.match(*minutiae_pair, i, j, *arguments)
    numpy_matching = descriptor_numpy.match(*minutiae_pair, i, j, *arguments)
    return describe_difference("match %d %d" % (i, j), rust_matching, numpy_matching)


def describe_difference(what, rust_output, numpy_output):
    """`None` when the two outputs agree bit for bit; otherwise both, as text."""
    if format_canonical_text(rust_output) == format_canonical_text(numpy_output):
        return None
    return {"what": what, "rust": format_canonical_text(rust_output),
            "numpy": format_canonical_text(numpy_output)}


def find_first_difference(differences):
    """The first difference that is not `None`, or `None`. `differences` is
    a generator: the comparisons after the first difference do not run."""
    return next((difference for difference in differences if difference is not None), None)


def format_canonical_text(value):
    """Text that differs when one bit of one float differs."""
    if isinstance(value, dict):
        return "{%s}" % ", ".join("%s: %s" % (key, format_canonical_text(value[key]))
                                  for key in sorted(value))
    if isinstance(value, (list, tuple)):
        return "[%s]" % ", ".join(format_canonical_text(item) for item in value)
    if isinstance(value, np.ndarray):
        return format_canonical_text(value.tolist())
    if isinstance(value, (np.floating, np.integer)):
        return repr(value.item())
    return repr(value)


def load_subset(repo_root, subset_id, derived_root):
    """The pairs and the images of a subset, after its manifests are
    verified: every genuine pair of its .MFR index, except two files with
    one sha256, and every pair of its .MFA index."""
    resolved = matching.resolve(repo_root, subset_id)
    verified = matching.verify_manifests_first(
        repo_root, os.path.dirname(os.path.dirname(resolved["subset_dir"])))
    expected = resolved["checksum_list"].pop("expected")
    loaded = {extractor: templates.load_input(derived_root, subset_id, extractor)
              for extractor in templates.EXTRACTORS}
    names = sorted(expected)
    images = templates.load_images(
        {extractor: loaded[extractor][0] for extractor in templates.EXTRACTORS}, names)
    genuine = [pair for pair in matching.read_index(resolved["index"]["MFR"]["path"])
               if expected[pair[0]] != expected[pair[1]]]
    impostor = matching.read_index(resolved["index"]["MFA"]["path"])
    return Subset(subset_id, resolved, verified, loaded, images, genuine, impostor)


def list_pair_kinds(subset):
    return (("genuine", subset.genuine), ("impostor", subset.impostor))


def _list_tasks(n_pairs):
    return [(pair_index, extractor, variant_index) for pair_index in range(n_pairs)
            for extractor in templates.EXTRACTORS for variant_index in range(len(VARIANTS))]


def _describe_task(pairs, task):
    pair_index, extractor, variant_index = task
    return {"a": pairs[pair_index][0], "b": pairs[pair_index][1], "extractor": extractor,
            "region": VARIANTS[variant_index][0], "angle": VARIANTS[variant_index][1]}


def run_pass(check, kind, job_values):
    """One pass over the genuine or the impostor pairs, `job_values["pairs"]`:
    the number of comparisons, of those that differ, and the first EXAMPLES
    of them."""
    pass_started = time.time()
    check.job.clear()
    check.job.update(job_values)
    tasks = check.list_tasks(len(job_values["pairs"]))
    try:
        differ = _find_differences(check, job_values["pairs"], tasks)
    finally:
        check.job.clear()
    check_pass = {"pairs": kind, "comparisons": len(tasks), "differ": len(differ),
                  "examples": differ[:EXAMPLES], "seconds": time.time() - pass_started}
    logger.info("%s pairs: %d comparisons, %d differ", kind, len(tasks), len(differ))
    return check_pass


def _find_differences(check, pairs, tasks):
    """Each task whose two outputs differ: the fields that name it and the
    difference."""
    outputs = pool.run(tasks, check.compare_task, check.serial_variable)
    return [{**check.describe_task(pairs, task), **out}
            for task, out in zip(tasks, outputs) if out is not None]


def collect_provenance(repo_root, modules, loaded):
    """The code of the run with the sha256 of `modules`, the inputs of each
    extractor, and whether the run is provisional."""
    code, is_provisional = extraction.read_provenance()
    code["modules"] = {module_path: corpus.compute_sha256(os.path.join(repo_root, module_path))
                       for module_path in modules}
    inputs = {extractor: loaded[extractor][2] for extractor in templates.EXTRACTORS}
    is_provisional = is_provisional or any(extraction_input["extraction_provisional"]
                                           for extraction_input in inputs.values())
    return Provenance(code, inputs, is_provisional)


def build_record_head(kind, subset, provenance):
    """The fields that open the record of a backend check."""
    return {"record": {"kind": kind, "provisional": provenance.is_provisional},
            "dataset": {"id": subset.subset_id, "set": subset.resolved["checksum_list"],
                        "index": {index_name: {"name": index_file["name"],
                                               "sha256": index_file["sha256"]}
                                  for index_name, index_file in subset.resolved["index"].items()}},
            "manifests_verified_before_run": subset.verified, "inputs": provenance.inputs,
            "code": provenance.code}


def build_record_tail(passes, started):
    """The fields that close the record of a backend check."""
    return {"comparisons": sum(check_pass["comparisons"] for check_pass in passes),
            "differ": sum(check_pass["differ"] for check_pass in passes), "passes": passes,
            "wall_seconds": time.time() - started, "workers": pool.count_workers()}


def write_record(output_dir, record):
    os.makedirs(output_dir, exist_ok=True)
    runfiles.write_json(os.path.join(output_dir, "record.json"), record)
    return output_dir, record
