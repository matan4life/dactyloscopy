"""The declaration of `experiments/E2E3-DB1A.toml`, the square side of its
steps, and what the steps of E2E3 share: the pairs and the grid sides they
read, the bootstrap by finger, and the files of a run.
`common/declarations.py` reads the declaration; `templates.load_subset`
loads the inputs of a subset.
"""
import csv
import datetime
import gzip
import hashlib
import json
import math
import os
from typing import NamedTuple

import numpy as np

from implementation.alignment import prefilter
from implementation.common import corpus, pool, runfiles, stats
from implementation.descriptor import descriptor, truth
from implementation.extraction import templates

DECLARATION = "experiments/E2E3-DB1A.toml"
HIT_RANK_CUTOFF = 20         # the K of hit@20
STEP0_SUBSET = "fvc2002/DB1_B"    # the subset of step 0 and step 0b of both declarations


class PairMinutiae(NamedTuple):
    """One pair for one extractor: the head of its rows, the minutiae and the
    E0 true pairs at each tau."""
    head: dict
    extractor: str
    minutiae_a: object
    minutiae_b: object
    true_pair_lists: dict


class GridSide(NamedTuple):
    """The regions of a pair at one side of a grid, and the true anchor pairs
    in them at tau = delta."""
    region: str
    side_px: object
    kernel_side_px: float
    description_a: dict
    description_b: dict
    true_anchor_pairs: list


def convert_to_kernel_side_px(square_side_px):
    """The square side for the kernel: "all" is the limit of the side, a
    region that holds every minutia."""
    return math.inf if square_side_px == "all" else float(square_side_px)


def parse_side_px(square_side_px):
    """A declared square side: "all", or a float."""
    return square_side_px if square_side_px == "all" else float(square_side_px)


# ------------------------------------------------------------ pairs and grids
def collect_task_rows(tasks, function, serial_variable):
    """The rows of every task of `pool.run`, in task order."""
    rows = []
    for task_rows in pool.run(tasks, function, serial_variable):
        rows.extend(task_rows)
    return rows


def read_pair_minutiae(job, head, extractor):
    """The minutiae of a pair from `job["images"]`, its true pairs from
    `job["lists"]`."""
    images = job["images"]
    return PairMinutiae(head, extractor, images[head["a"]][extractor]["all"],
                        images[head["b"]][extractor]["all"],
                        job["lists"][str(head["pair"])][extractor])


def describe_grid_side(pair_minutiae, region, square_side_px):
    """The regions of a pair at one side, described from the x axis."""
    kernel_side_px = convert_to_kernel_side_px(square_side_px)
    description_a = descriptor.describe(pair_minutiae.minutiae_a, region, "from_x_axis",
                                        kernel_side_px)
    description_b = descriptor.describe(pair_minutiae.minutiae_b, region, "from_x_axis",
                                        kernel_side_px)
    return GridSide(region, square_side_px, kernel_side_px, description_a, description_b,
                    truth.find_true_anchor_pairs_in_regions(pair_minutiae.true_pair_lists["delta"],
                                                            description_a, description_b))


def compare_at_side(pair_minutiae, side, angle_settings):
    """Yield each setting of `angle_settings`, (angle, [(side, sigma1 factor,
    sigma1, sigma2)]), at the side of `side`, with its comparison."""
    angle, settings = angle_settings
    for setting in settings:
        if setting[0] == side.side_px:
            yield setting, descriptor.compare(pair_minutiae.minutiae_a,
                                              pair_minutiae.minutiae_b, side.region,
                                              angle, side.kernel_side_px, setting[2], setting[3])


def rank_on_side(side, ranking):
    """The fields of a grid row: the side, the sizes of the regions, G and the
    rank of the first true anchor pair in `ranking`."""
    return {"side_px": side.side_px, "n_a": len(side.description_a["region_minutiae"]),
            "n_b": len(side.description_b["region_minutiae"]), "G": len(side.true_anchor_pairs),
            "rank": truth.find_rank_in_order(ranking, side.true_anchor_pairs)}


def split_by_extractor(rows, sort_key):
    """The rows of each extractor, in the order of `templates.EXTRACTORS`."""
    return [sorted([row for row in rows if row["extractor"] == extractor], key=sort_key)
            for extractor in templates.EXTRACTORS]


def check_same_pairs(rows_by_extractor):
    if [row["pair"]
        for row in rows_by_extractor[0]] != [row["pair"] for row in rows_by_extractor[1]]:
        raise ValueError("the extractors do not cover the same pairs")


def compute_mean_hits(rows_by_extractor):
    """hit@20 of each pair, the mean of the extractors."""
    return np.mean([stats.compute_hits(extractor_rows, HIT_RANK_CUTOFF)
                    for extractor_rows in rows_by_extractor], axis=0)


def compute_hit20(rows):
    return float(stats.compute_hits(rows, HIT_RANK_CUTOFF).mean())


def find_first_best(cells):
    """The first cell, in the given order, with the highest mean hit@20."""
    best = max(cell["hit20_mean_of_extractors"] for cell in cells)
    return [cell for cell in cells if cell["hit20_mean_of_extractors"] == best][0]


def find_grid_edges(dimensions):
    """The dimensions, [(name, values, value)], in which the value lies on an
    edge of the grid."""
    out = []
    for name, values, value in dimensions:
        if value in (values[0], values[-1]):
            out.append({"dimension": name, "value": value,
                        "edge": "lowest" if value == values[0] else "highest"})
    return out


# ------------------------------------------------------------ the files of a run
def list_committed_records(repo_root, declaration_file, kind):
    """[(path, record)]: the tracked records of `kind` on fvc2002/DB1_B made
    under this declaration and not provisional."""
    runs_directory = os.path.join(repo_root, "runs")
    found = []
    for name in sorted(os.listdir(runs_directory)):
        if "-%s-%s-" % (STEP0_SUBSET.replace("/", "_"), kind) not in name:
            continue
        path = os.path.join(runs_directory, name, "results.json")
        with open(path, encoding="utf-8") as file:
            record = json.load(file)
        if (record["declaration"]["sha256"] == declaration_file["sha256"]
            and not record["provisional"]):
            found.append((path, record))
    return found


def check_one_record(found, label):
    """The one record of `found`."""
    if len(found) != 1:
        raise ValueError("step 1 needs one record of %s under this declaration, found %d"
                         % (label, len(found)))
    return found[0]


def check_tree_is_clean(code, label):
    """In a strict run the tree must be clean, so that the record is committed."""
    if code["dirty"] is not False:
        raise ValueError("the tree is not clean: the record of %s cannot be shown committed"
                         % label)


def describe_record_file(repo_root, path):
    return {"path": os.path.relpath(path, repo_root), "sha256": corpus.compute_sha256(path)}


def read_gzip_bytes(path):
    """The content of a csv.gz and its sha256."""
    with gzip.open(path, "rb") as file:
        csv_bytes = file.read()
    return csv_bytes, hashlib.sha256(csv_bytes).hexdigest()


def parse_csv_bytes(csv_bytes):
    return list(csv.DictReader(csv_bytes.decode("utf-8").splitlines()))


def complete_code(code, repo_root, scope):
    """Add to the code block of a record the sha256 of the modules of the
    runfiles.CodeScope `scope`, the descriptor and the prefilter kernels,
    and the variable that makes the pool serial."""
    code["modules"] = runfiles.hash_modules(repo_root, scope.modules)
    code["descriptor_kernel"] = descriptor.collect_kernel_provenance()
    code["prefilter_kernel"] = prefilter.collect_kernel_provenance()
    code["serial_var"] = scope.serial_variable


def is_subset_provisional(loaded_subset):
    """Whether the E0 record or an extraction of the subset is provisional."""
    return (loaded_subset["e0"]["record"]["record"]["provisional"]
            or any(extractor_input["extraction_provisional"]
                   for extractor_input in loaded_subset["inputs"].values()))


def start_record(kind, is_provisional, loaded_subset):
    """The fields that every record of E2E3 starts with."""
    return {"record": {"kind": kind, "created": datetime.date.today().isoformat(),
                       "provisional": is_provisional},
            "dataset": loaded_subset["dataset"],
            "manifests_verified_before_run": loaded_subset["verified"],
            "inputs": loaded_subset["inputs"]}


def start_tracked_record(subset, kind, record):
    """The fields that every tracked record of E2E3 starts with; its run id is
    `<date>-<subset>-<kind>-<rev7>`."""
    code = record["code"]
    return {"run_id": runfiles.make_run_id(kind, subset, code["revision"]),
            "dataset_id": subset, "set": record["dataset"]["set"],
            "declaration": record["declaration"], "metric_id": None,
            "code_revision": code["revision"], "dirty": code["dirty"],
            "provisional": record["record"]["provisional"], "tools": record["inputs"],
            "manifests_verified_before_run": record["manifests_verified_before_run"],
            "sources_sha256": record["sources_sha256"], "wall_seconds": record["wall_seconds"]}
