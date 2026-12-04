"""The files of a run: where a run keeps them, write a JSON file and a
csv.gz table, read a csv.gz table back, settle a new run directory against
the kept one, write the records of a run, read the kept ground truth, and
describe the code, the Rust kernels and the CPU of the machine.
"""
import csv
import datetime
import gzip
import hashlib
import io
import json
import logging
import os
import posixpath
import shutil
import time
import tomllib
from typing import NamedTuple

from implementation.common import corpus

logger = logging.getLogger(__name__)

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SHORT_REVISION_LENGTH = 7    # characters of the code revision in a run id


class RunContext(NamedTuple):
    """The arguments of a run, its declaration and its start time."""
    repo_root: str
    subset_id: str
    derived_root: str
    declaration: dict
    declaration_file: dict
    started: float


class Output(NamedTuple):
    """Where a run writes: its kind, its subset, the kept directory under
    derived/recs and the new one beside it."""
    kind: str
    subset_id: str
    output_dir: str
    partial_dir: str


class CodeScope(NamedTuple):
    """The modules whose sha256 the code block of a record keeps, and the
    environment variable that makes the pool of the run serial."""
    modules: tuple
    serial_variable: str


class RunRecords(NamedTuple):
    """The two records of a run: the record kept beside its files under
    derived/recs, and the tracked record under runs/, without its run id."""
    record: dict
    tracked: dict


def read_ground_truth(derived_root, subset_id):
    """The kept outputs of the E0 run on one subset: `record`, `pairs`,
    `true_pairs` and `grid_pairs`, and the sha256 of the record."""
    output_dir = locate_output_dir(derived_root, "gt", subset_id)
    out = {}
    for name in ("record", "pairs", "true_pairs", "grid_pairs"):
        out[name] = corpus.read_json(os.path.join(output_dir, name + ".json"))
    out["record_sha256"] = corpus.compute_sha256(os.path.join(output_dir, "record.json"))
    return out


def read_e0_k_min(e0_record):
    """k_min of each extractor at the chosen k and alpha of an E0 record."""
    result = e0_record["result"]
    key = "k=%g alpha=%g" % (result["k"], result["alpha"])
    return {extractor: int(k_min) for extractor, k_min in result["grid"][key]["k_min"].items()}


def locate_output_dir(derived_root, kind, subset_id):
    """The directory of the run of one kind on one subset under `derived/`."""
    return os.path.join(derived_root, "recs", kind, subset_id.replace("/", "_"))


def write_json(path, value):
    with open(path, "w", encoding="utf-8", newline="\n") as file:
        json.dump(value, file, indent=1, sort_keys=True)
        file.write("\n")


def write_gzip_csv(path, fields, rows):
    """Write `rows` as a csv.gz table with the columns `fields`. Returns the
    sha256 of the content."""
    content = format_csv(fields, rows).encode("utf-8")
    with open(path, "wb") as file:
        with gzip.GzipFile(filename="", mode="wb", fileobj=file, mtime=0) as gzip_file:
            gzip_file.write(content)
    return hashlib.sha256(content).hexdigest()


def compute_csv_sha256(fields, rows):
    """The sha256 of the content that `write_gzip_csv` writes for `rows`."""
    return hashlib.sha256(format_csv(fields, rows).encode("utf-8")).hexdigest()


def format_csv(fields, rows):
    """The CSV text of `rows` with the columns `fields`."""
    text = io.StringIO()
    writer = csv.DictWriter(text, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({field: row.get(field) for field in fields})
    return text.getvalue()


def read_gzip_csv(path, sha256):
    """The rows of a csv.gz whose content digests to `sha256`."""
    with gzip.open(path, "rb") as file:
        content = file.read()
    got = hashlib.sha256(content).hexdigest()
    if got != sha256:
        raise ValueError("%s: the content digests to %s, its record says %s"
                         % (path, got, sha256))
    return list(csv.DictReader(io.StringIO(content.decode("utf-8"))))


def settle(output_dir, partial_output_dir):
    """`published`, `reproduced` (the kept result is the same) or `differs`
    (the new files go to `<out>.differs`)."""
    if not os.path.exists(output_dir):
        os.rename(partial_output_dir, output_dir)
        return "published"
    if _has_same_result(output_dir, partial_output_dir):
        shutil.rmtree(partial_output_dir)
        return "reproduced"
    _keep_as_differing(output_dir, partial_output_dir)
    return "differs"


def _has_same_result(output_dir, partial_output_dir):
    with open(os.path.join(output_dir, "record.json"), encoding="utf-8") as kept_file, \
            open(os.path.join(partial_output_dir, "record.json"), encoding="utf-8") as new_file:
        return json.load(kept_file)["result"] == json.load(new_file)["result"]


def _keep_as_differing(output_dir, partial_output_dir):
    """Move the new run to `<out>.differs`, in place of an older one."""
    if os.path.exists(output_dir + ".differs"):
        shutil.rmtree(output_dir + ".differs")
    os.rename(partial_output_dir, output_dir + ".differs")


def open_output(derived_root, kind, subset_id):
    """The Output of a run, with its new directory made."""
    output_dir = locate_output_dir(derived_root, kind, subset_id)
    partial_dir = output_dir + ".partial"
    os.makedirs(partial_dir, exist_ok=True)
    return Output(kind, subset_id, output_dir, partial_dir)


def write_tables(output, files):
    """Write each of {name: (fields, rows)} as csv.gz into the new directory;
    {name: sha256}."""
    return {name: write_gzip_csv(os.path.join(output.partial_dir, name), fields, rows)
            for name, (fields, rows) in files.items()}


def publish(repo_root, output, run_records):
    """Write the record into the new directory and settle it against the
    kept one; then write the tracked record, with its run id, unless one is
    kept. (outcome, output_dir, record, tracked path)."""
    record, tracked = run_records
    outcome = settle_record(output, record)
    run_id = make_run_id(output.kind, output.subset_id, tracked["code_revision"])
    path = write_tracked(repo_root, dict(run_id=run_id, **tracked))
    logger.info("%s: %s", outcome, output.output_dir)
    return outcome, output.output_dir, record, path


def settle_record(output, record):
    """Write the record into the new directory and settle the new directory
    against the kept one; the outcome of `settle`."""
    write_json(os.path.join(output.partial_dir, "record.json"), record)
    return settle(output.output_dir, output.partial_dir)


def settle_timed_record(output, record, started):
    """`settle_record`, after the record takes its wall time since `started`."""
    record["wall_seconds"] = time.time() - started
    return settle_record(output, record)


def make_run_id(kind, subset_id, revision):
    """The run id `<date>-<subset>-<kind>-<rev7>`."""
    return "%s-%s-%s-%s" % (datetime.date.today().strftime("%Y%m%d"),
                            subset_id.replace("/", "_"), kind, revision[:SHORT_REVISION_LENGTH])


def write_tracked(repo_root, tracked):
    """Write `runs/<run id>/results.json` unless it is kept; its path."""
    run_directory = os.path.join(repo_root, "runs", tracked["run_id"])
    path = os.path.join(run_directory, "results.json")
    if os.path.exists(path):
        return path + " (kept; not replaced)"
    os.makedirs(run_directory, exist_ok=True)
    write_json(path, tracked)
    return path


def hash_modules(repo_root, modules):
    """The sha256 of each module that a run uses, by its path in the tree."""
    return {module: corpus.compute_sha256(os.path.join(repo_root, module)) for module in modules}


def describe_kernel_build(library, toolchain, sources):
    """What a run record keeps about a Rust kernel: its library, its
    toolchain and the sha256 of the library and of each source. The paths
    are relative to the repository root."""
    with open(os.path.join(REPO_ROOT, toolchain), encoding="utf-8") as file:
        toolchain_lines = file.read().splitlines()
    return {"library": library,
            "library_sha256": corpus.compute_sha256(os.path.join(REPO_ROOT, library)),
            "toolchain": toolchain_lines,
            "sources": {source: corpus.compute_sha256(os.path.join(REPO_ROOT, source))
                        for source in sources}}


def list_crate_sources(crate):
    """The sources of the Rust crate in the directory `crate` and of each
    crate that it takes by path: `Cargo.toml`, `Cargo.lock` when the crate
    has one, and `src/*.rs`. The paths are relative to the repository root,
    the crate first."""
    sources = []
    for directory in _list_path_crates(crate):
        sources += _list_own_sources(directory)
    return tuple(sources)


def _list_path_crates(crate):
    """`crate` and each crate that it takes by path, each once."""
    crates = [crate]
    with open(os.path.join(REPO_ROOT, crate, "Cargo.toml"), "rb") as file:
        dependencies = tomllib.load(file).get("dependencies", {})
    for name, dependency in dependencies.items():
        if not isinstance(dependency, dict) or "path" not in dependency:
            raise ValueError("%s takes %s from outside the tree" % (crate, name))
        dependency_crate = posixpath.normpath(posixpath.join(crate, dependency["path"]))
        crates += [found for found in _list_path_crates(dependency_crate) if found not in crates]
    return crates


def _list_own_sources(crate):
    rust_files = sorted(name for name in os.listdir(os.path.join(REPO_ROOT, crate, "src"))
                        if name.endswith(".rs"))
    names = ["Cargo.toml", "Cargo.lock"] + ["src/" + name for name in rust_files]
    return [posixpath.join(crate, name) for name in names
            if os.path.isfile(os.path.join(REPO_ROOT, crate, name))]


def read_cpu_model():
    """The model name of the CPU from /proc/cpuinfo, or None."""
    try:
        with open("/proc/cpuinfo", encoding="utf-8") as file:
            return _find_model_name(file)
    except OSError:
        return None


def _find_model_name(lines):
    for line in lines:
        if line.startswith("model name"):
            return line.split(":", 1)[1].strip()
    return None
