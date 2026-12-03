"""Minutia extraction that keeps every template outside the tree.

One run reads every image of one subset with one extractor. It writes the
templates to `$LABDATA/derived/minutiae/<subset>_<extractor>/`. A template is
biometric data, so the tree never holds one.

The extraction is the one `matching` does, but the templates are kept:

- `mindtct` reads a PNG. Its outputs are kept as written, except `.brw`,
  which is the binarised image.
- `iso-extract` reads a binary PGM. Its `.ist` is kept, and `iso_xyt.convert`
  writes a `.xyt` beside it under `matching.CONVERSION_DEFAULT`.

A directory is published whole or not at all. The run writes to
`<out>.partial`. It renames that directory to `<out>` only when the count of
every image equals the count in the reference run under `runs/`. When `<out>`
exists, the run is a reproduction: it compares the new templates with the
kept ones byte for byte and replaces nothing.
"""
import datetime
import hashlib
import json
import logging
import os
import shutil
import subprocess
from typing import NamedTuple

from PIL import Image

from implementation.common import corpus, matching, pool, runfiles
from implementation.extraction import iso_xyt

logger = logging.getLogger(__name__)

WORK_DIRECTORY = os.environ.get("EXTRACT_WORK", "/tmp/extract")
SERIAL_VARIABLE = "EXTRACT_SERIAL"

KEPT = {
    "mindtct": (".dm", ".hcm", ".lcm", ".lfm", ".min", ".qm", ".xyt"),
    "iso-extract": (".ist", ".xyt"),
}
SUMS = "SHA256SUMS"
RECORD = "extraction.json"
MODULES = (
    "implementation/extraction/extraction.py",
    "implementation/common/matching.py",
    "implementation/common/corpus.py",
    "implementation/extraction/iso_xyt.py",
    "implementation/common/manifest_verify.py",
    "implementation/common/pool.py",
    "implementation/common/runfiles.py",
)
STDERR_SHOWN_BYTES = 200   # the start of the stderr of a failed mindtct, in the message


class TemplateSet(NamedTuple):
    """One subset extracted with one extractor."""
    subset_id: str
    extractor: str


class _Checked(NamedTuple):
    """What a run checks before it extracts."""
    template_set: TemplateSet
    resolved: dict
    verification_report: dict
    digests: dict
    names: list


class _Extracted(NamedTuple):
    """What a run extracts, and how its counts compare with the reference run."""
    counts: dict
    refusals: dict
    stderr: dict
    sums: str
    reference_run: dict
    failures: list


_JOB = {}


def run(repo_root, derived_root, template_set):
    """Extract one subset with one extractor. Returns the outcome and the
    record; the record is also written beside the templates."""
    if template_set.extractor not in KEPT:
        raise ValueError("extractor must be one of %s" % sorted(KEPT))
    os.makedirs(WORK_DIRECTORY, exist_ok=True)
    checked = _check_inputs(repo_root, template_set)
    reference_run = find_reference_run(repo_root, *template_set)
    output_dir = locate_output_dir(derived_root, *template_set)
    partial = output_dir + ".partial"
    make_empty_directory(partial)
    counts, refusals, stderr = _extract_all(checked, partial)
    failures = compare_counts(counts, refusals, reference_run) if reference_run else []
    sums = _write_checksum_list(partial)
    extracted = _Extracted(counts, refusals, stderr, sums, reference_run, failures)
    record = _build_record(repo_root, checked, extracted)
    runfiles.write_json(os.path.join(partial, RECORD), record)
    outcome = settle(output_dir, partial, failures)
    return {"outcome": outcome, "out": output_dir, "record": record, "failures": failures}


def _check_inputs(repo_root, template_set):
    """Resolve the subset, verify the manifests, the tool binaries and the
    images, and list the images."""
    resolved = matching.resolve(repo_root, *template_set)
    verification_report = verify_manifests(repo_root, resolved)
    digests = matching.check_binaries(resolved["tools"])
    corpus.verify_images(resolved)
    names = sorted(resolved["checksum_list"].pop("expected"))
    logger.info("%s: %d images verified against %s", template_set.subset_id, len(names),
                resolved["checksum_list"]["path"])
    return _Checked(template_set, resolved, verification_report, digests, names)


def verify_manifests(repo_root, resolved):
    """Verify the manifests of the corpus of a resolved subset. Returns the
    report."""
    return matching.verify_manifests_first(
        repo_root, os.path.dirname(os.path.dirname(resolved["subset_dir"])))


# ------------------------------------------------------------ the reference
def find_reference_run(repo_root, subset_id, extractor):
    """The counts of the run under `runs/` for this subset and extractor.

    Returns None when no run matches. Raises when two runs match, or when
    the observation does not digest to what its `results.json` says."""
    runs_directory = os.path.join(repo_root, "runs")
    found = _find_matching_runs(runs_directory, subset_id, extractor)
    if not found:
        return None
    if len(found) > 1:
        raise ValueError("%s with %s: %d runs match: %s" % (
            subset_id, extractor, len(found), [run_id for run_id, _ in found]))
    run_id, record = found[0]
    return _read_reference_counts(runs_directory, run_id, record)


def _find_matching_runs(runs_directory, subset_id, extractor):
    """(run id, record) of each run under `runs_directory` of this subset and
    extractor, by run id."""
    run_ids = sorted(os.listdir(runs_directory)) if os.path.isdir(runs_directory) else []
    found = []
    for run_id in run_ids:
        path = os.path.join(runs_directory, run_id, "results.json")
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8") as file:
            record = json.load(file)
        if (record.get("dataset", {}).get("id") == subset_id
                and find_extractor(record) == extractor):
            found.append((run_id, record))
    return found


def find_extractor(record):
    """The extractor a run record names.

    The two mindtct records of 2026-09-22 have no `extractor` key. Their
    `tools` block names the extractor beside the matcher."""
    if record.get("extractor"):
        return record["extractor"]
    others = sorted(set(record.get("tools", {})) - {matching.MATCHER})
    return others[0] if len(others) == 1 else None


def _read_reference_counts(runs_directory, run_id, record):
    """The counts and the refusals of the observation of one run, refused
    unless the observation digests to what its record says."""
    observation_path = os.path.join(runs_directory, run_id, record["observation"]["path"])
    observation_sha256 = corpus.compute_sha256(observation_path)
    if observation_sha256 != record["observation"]["sha256"]:
        raise ValueError("%s: sha256 %s, results.json says %s"
                         % (observation_path, observation_sha256, record["observation"]["sha256"]))
    with open(observation_path, encoding="utf-8") as file:
        observation = json.load(file)
    return {"run": "runs/" + run_id, "observation_sha256": observation_sha256,
            "minutia_count": observation["minutia_count"],
            "extractor_refusals": observation.get("extractor_refusals", {})}


# ---------------------------------------------------------------- the work
def make_empty_directory(path):
    """Create `path`, after deleting what is there."""
    if os.path.exists(path):
        shutil.rmtree(path)
    os.makedirs(path)


def _extract_all(checked, partial):
    """Extract every image into `partial`. Returns the count of each image,
    the exit code of each refused image and the stderr of each image that
    wrote one."""
    extractor = checked.template_set.extractor
    _JOB.clear()
    _JOB.update({"subset_dir": checked.resolved["subset_dir"], "extractor": extractor,
                 "flags": list(checked.resolved["tools"][extractor]["flags"]),
                 "conversion": dict(matching.CONVERSION_DEFAULT), "dest": partial,
                 "work": WORK_DIRECTORY})
    counts, refusals, stderr = {}, {}, {}
    for extracted in pool.run(checked.names, _extract_one, SERIAL_VARIABLE):
        counts[extracted["name"]] = extracted["count"]
        if extracted["refused"]:
            refusals[extracted["name"]] = extracted["refused"]
        if extracted["stderr"]:
            stderr[extracted["name"]] = extracted["stderr"]
    logger.info("  extracted %d images with %s, %d refused", len(counts), extractor, len(refusals))
    return counts, refusals, stderr


def _extract_one(name):
    """One image to its kept templates in `_JOB["dest"]`."""
    scratch_directory = pool.make_scratch_directory(_JOB["work"])
    image = Image.open(os.path.join(_JOB["subset_dir"], name)).convert("L")
    if _JOB["extractor"] == "mindtct":
        refused, count, stderr = _run_mindtct(image, name, scratch_directory)
    else:
        refused, count, stderr = _run_iso_extract(image, name, scratch_directory)
    for entry in os.listdir(scratch_directory):
        os.remove(os.path.join(scratch_directory, entry))
    return {"name": name, "count": count, "refused": refused,
            "stderr": stderr.decode("utf-8", "replace")}


def _run_mindtct(image, name, scratch_directory):
    """Run `mindtct` on one image and keep its outputs. Returns (refused,
    count, stderr); `mindtct` never refuses, and a failure raises."""
    png_path = os.path.join(scratch_directory, "a.png")
    image.save(png_path)
    process = subprocess.run(["mindtct"] + _JOB["flags"]
                             + [png_path, os.path.join(scratch_directory, "a")],
                             capture_output=True)
    if process.returncode:
        raise RuntimeError("mindtct exited %d on %s: %r"
                           % (process.returncode, name, process.stderr[:STDERR_SHOWN_BYTES]))
    files = {extension: os.path.join(scratch_directory, "a" + extension)
             for extension in KEPT["mindtct"]}
    stem = os.path.splitext(name)[0]
    for extension, source in files.items():
        shutil.copyfile(source, os.path.join(_JOB["dest"], stem + extension))
    with open(files[".xyt"], "rb") as file:
        count = sum(1 for line in file.read().splitlines() if line.strip())
    return False, count, process.stderr


def _run_iso_extract(image, name, scratch_directory):
    """Run `iso-extract` on one image, keep its `.ist` and write its `.xyt`.
    Returns (refused, count, stderr); refused is the exit code of a refusal."""
    pgm_path = os.path.join(scratch_directory, "a.pgm")
    image.save(pgm_path)
    ist_path = os.path.join(scratch_directory, "a.ist")
    process = subprocess.run(["iso-extract"] + _JOB["flags"] + [pgm_path, ist_path],
                             capture_output=True)
    if process.returncode:
        return process.returncode, 0, process.stderr
    with open(ist_path, "rb") as file:
        template = file.read()
    xyt, count = iso_xyt.convert(template, image.size[1], **_JOB["conversion"])
    stem = os.path.splitext(name)[0]
    shutil.copyfile(ist_path, os.path.join(_JOB["dest"], stem + ".ist"))
    with open(os.path.join(_JOB["dest"], stem + ".xyt"), "wb") as file:
        file.write(xyt)
    return False, count, process.stderr


def compare_counts(counts, refusals, reference_run):
    """Every difference between this run and the reference, as text.

    An empty list means the same images, the same count for each image and
    the same refusals."""
    differences = []
    reference_counts = reference_run["minutia_count"]
    for name in sorted(set(reference_counts) - set(counts)):
        differences.append("%s: in the reference, not extracted" % name)
    for name in sorted(set(counts) - set(reference_counts)):
        differences.append("%s: extracted, not in the reference" % name)
    for name in sorted(set(counts) & set(reference_counts)):
        if counts[name] != reference_counts[name]:
            differences.append("%s: %d minutiae, the reference has %d"
                               % (name, counts[name], reference_counts[name]))
    reference_refusals = {name: int(exit_code)
                          for name, exit_code in reference_run["extractor_refusals"].items()}
    own_refusals = {name: int(exit_code) for name, exit_code in refusals.items()}
    if own_refusals != reference_refusals:
        differences.append("refusals %s, the reference has %s"
                           % (sorted(own_refusals.items()), sorted(reference_refusals.items())))
    return differences


# --------------------------------------------------------------- the files
def _write_checksum_list(directory):
    """Write the checksum list of the templates in `directory`. Returns it."""
    sums = compute_checksum_lines(directory)
    with open(os.path.join(directory, SUMS), "w", encoding="ascii", newline="\n") as file:
        file.write(sums)
    return sums


def compute_checksum_lines(directory):
    """`sha256sum` lines for every template file in `directory`, by name."""
    names = sorted(name for name in os.listdir(directory) if name not in (SUMS, RECORD))
    return "".join("%s  %s\n" % (corpus.compute_sha256(os.path.join(directory, name)),
                                 name) for name in names)


def _build_record(repo_root, checked, extracted):
    """The record of a run: what it checked, the tool, the code, the
    counts and the comparison with the reference run."""
    extractor = checked.template_set.extractor
    code, is_provisional = describe_code(repo_root, MODULES)
    record = {
        "record": {"kind": "extraction", "schema": "extraction v1",
                   "created": datetime.date.today().isoformat(),
                   "provisional": is_provisional},
        "dataset": _describe_dataset(checked),
        "extractor": extractor,
        "tool": _describe_tool(checked),
        "tools_manifest": checked.resolved["tools_manifest"],
        "manifests_verified_before_run": checked.verification_report,
        "conversion": _describe_conversion(extractor),
        "kept_extensions": list(KEPT[extractor]),
        "code": code,
        "seed": None,
        "seed_note": "The extraction draws nothing at random.",
    }
    record.update(_describe_outputs(extracted))
    return record


def _describe_dataset(checked):
    """The dataset block: the subset, its manifest and its checksum list,
    and the images used, each verified against the list."""
    return {"id": checked.template_set.subset_id,
            "manifest": checked.resolved["corpus_manifest"],
            "set": checked.resolved["checksum_list"],
            "images_used": len(checked.names),
            "every_image_verified_against_the_list": True}


def _describe_conversion(extractor):
    """The conversion of the `.ist` to the `.xyt`, for iso-extract only."""
    if extractor != "iso-extract":
        return None
    return dict(matching.CONVERSION_DEFAULT, module="implementation/extraction/iso_xyt.py")


def describe_code(repo_root, module_paths):
    """The code block of a record, with the sha256 of each module, and
    whether the record is provisional; see `read_provenance`."""
    code, is_provisional = read_provenance()
    code["modules"] = {module_path: corpus.compute_sha256(os.path.join(repo_root, module_path))
                       for module_path in module_paths}
    return code, is_provisional


def read_provenance(environment=None):
    """The code block of the record, read from what the Makefile passes.

    The image has no git, so the host reads the revision and the dirty
    state. A missing value or a dirty tree makes the record provisional."""
    environment = os.environ if environment is None else environment
    revision = environment.get("RUN_CODE_REVISION") or None
    dirty_value = environment.get("RUN_TREE_DIRTY")
    is_dirty = None if dirty_value in (None, "") else dirty_value != "0"
    code = {"revision": revision, "dirty": is_dirty,
            "dirty_files": None if is_dirty is None else int(dirty_value),
            "branch": environment.get("RUN_BRANCH") or None,
            "image_id": environment.get("RUN_IMAGE_ID") or None}
    is_provisional = revision is None or is_dirty is None or is_dirty
    return code, is_provisional


def _describe_tool(checked):
    """The tool block: the tool of the manifest and its measured digests."""
    extractor = checked.template_set.extractor
    tool = dict(checked.resolved["tools"][extractor], sha256_measured=checked.digests[extractor])
    if extractor + " library" in checked.digests:
        tool["library_sha256_measured"] = checked.digests[extractor + " library"]
    return tool


def _describe_outputs(extracted):
    """The counts, the templates and the reference blocks of a record."""
    reference_run = extracted.reference_run
    return {
        "counts": {"images": len(extracted.counts),
                   "minutiae_total": sum(extracted.counts.values()),
                   "refused": len(extracted.refusals)},
        "minutia_count": extracted.counts,
        "extractor_refusals": extracted.refusals,
        "stderr_by_image": extracted.stderr,
        "templates": {"checksum_list": SUMS,
                      "sha256": hashlib.sha256(extracted.sums.encode("ascii")).hexdigest(),
                      "files": extracted.sums.count("\n")},
        "reference": (None if reference_run is None else {
            "run": reference_run["run"], "observation_sha256": reference_run["observation_sha256"],
            "counts_equal": not extracted.failures, "differences": extracted.failures}),
    }


def settle(output_dir, partial, gate_failures):
    """Publish, reject or compare `partial`, and return what happened.

    - `rejected`: a gate failed. `partial` moves to `<out>.rejected`.
    - `published`: `output_dir` did not exist. `partial` becomes `output_dir`.
    - `reproduced`: `output_dir` exists and its templates are byte-identical.
      `partial` is deleted.
    - `differs`: `output_dir` exists and its templates differ. `partial` moves to
      `<output_dir>.differs`. `output_dir` is not touched."""
    if gate_failures:
        replace_directory(partial, output_dir + ".rejected")
        return "rejected"
    if not os.path.exists(output_dir):
        os.rename(partial, output_dir)
        return "published"
    if _read_checksum_list(output_dir) == _read_checksum_list(partial):
        shutil.rmtree(partial)
        return "reproduced"
    replace_directory(partial, output_dir + ".differs")
    return "differs"


def replace_directory(source, destination):
    """Rename `source` to `destination`, after deleting what is there."""
    if os.path.exists(destination):
        shutil.rmtree(destination)
    os.rename(source, destination)


def _read_checksum_list(directory):
    with open(os.path.join(directory, SUMS), encoding="ascii") as file:
        return file.read()


def locate_output_dir(derived_root, subset_id, extractor):
    """The directory of one subset and one extractor under `derived/`."""
    return os.path.join(derived_root, "minutiae",
                        "%s_%s" % (subset_id.replace("/", "_"), extractor))
