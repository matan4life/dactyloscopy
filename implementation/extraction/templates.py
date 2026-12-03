"""The kept templates of a subset, as a run reads them: the minutiae of both
extractors in the `.xyt` frame, and the foreground of `mindtct`.

A reader refuses a directory whose files differ from its checksum list, and
a template whose `.xyt` rows disagree with its `.min` or its `.ist`.

`load_subset` loads the inputs of a subset for the steps of a declaration:
the manifests, the E0 run, the templates and the pairs. It refuses an E0
record that does not digest to the sha256 of the declaration, and templates
that differ from those of the E0 run.
"""
import hashlib
import json
import logging
import os
import re
from typing import NamedTuple

import numpy as np

from implementation.common import corpus, matching, rigid, runfiles
from implementation.extraction import extraction, iso_xyt

logger = logging.getLogger(__name__)

EXTRACTORS = ("mindtct", "iso-extract")
MINDTCT_TYPE = {"RIG": "ending", "BIF": "bifurcation"}
ISO_TYPE = {1: "ending", 2: "bifurcation"}
TYPED = ("ending", "bifurcation")
BLOCK_PX = 8        # px: the block of the mindtct maps, MAP_BLOCKSIZE_V2
E0_SOURCE = {"fvc2002/DB1_B": "e0_record_DB1_B", "fvc2002/DB1_A": "e0_record_DB1_A"}

_MIN_FILE_SIZE = re.compile(r"^Image \(w,h\) (\d+) (\d+)\s*$")
_MIN_FILE_ROW = re.compile(r"^\s*(\d+)\s*:\s*(\d+),\s*(\d+)\s*:\s*(\d+)\s*:"
                           r"\s*(\S+)\s*:\s*(RIG|BIF)\s*:")
MIN_ROW_X_GROUP = 2                # the groups of _MIN_FILE_ROW
MIN_ROW_Y_GROUP = 3
MIN_ROW_KIND_GROUP = 6
XYT_FIELDS = 4                     # x, y, theta, quality
KIND_FIELD = 3                     # a row of the readers: (x, y, theta, type[, exact theta])
EXACT_ANGLE_FIELD = 4


class LoadedInput(NamedTuple):
    """The kept templates of one extractor: their directory, the record of
    the extraction, and the entry of the extractor in the `inputs` block of
    a run record."""
    directory: str
    record: dict
    inputs_entry: dict


def load_subset(roots, subset_id, declaration):
    """The manifests, the E0 run, the templates and the pairs of a subset,
    under the declarations.Roots `roots`."""
    repo_root, derived_root = roots
    resolved, verification_report, expected = resolve_and_verify(repo_root, subset_id)
    ground_truth = _read_e0_run(derived_root, subset_id, declaration)
    directories, inputs = load_checked_inputs(derived_root, subset_id, ground_truth)
    names = sorted(expected)
    images = load_images(directories, names)
    pairs = read_genuine_pairs(resolved, expected, ground_truth)
    impostors = [tuple(pair) for pair in matching.read_index(resolved["index"]["MFA"]["path"])
                 if expected[pair[0]] != expected[pair[1]]]
    fingers = sorted({corpus.parse_finger(name) for name in names}, key=int)
    main_set = [index for index, pair_record in enumerate(ground_truth["pairs"])
                if pair_record.get("main_set")]
    return {
        "res": resolved, "verified": verification_report, "e0": ground_truth, "inputs": inputs,
        "names": names, "images": images, "pairs": pairs, "impostors": impostors,
        "fingers": fingers, "main": main_set, "dataset": describe_dataset(subset_id, resolved)}


def resolve_and_verify(repo_root, subset_id):
    """`resolve_verified`, and the expected sha256 of each file, taken out
    of the checksum list: (resolved, the report, expected)."""
    resolved, verification_report = resolve_verified(repo_root, subset_id)
    return resolved, verification_report, resolved["checksum_list"].pop("expected")


def resolve_verified(repo_root, subset_id):
    """The resolved subset, and the report of its manifests, verified first."""
    resolved = matching.resolve(repo_root, subset_id)
    logger.info("verifying the manifests")
    return resolved, extraction.verify_manifests(repo_root, resolved)


def _read_e0_run(derived_root, subset_id, declaration):
    """The E0 run of a subset, refused unless its record digests to the
    sha256 that the declaration names."""
    ground_truth = runfiles.read_ground_truth(derived_root, subset_id)
    declared_sha256 = declaration["sources"][E0_SOURCE[subset_id] + "_sha256"]
    if ground_truth["record_sha256"] != declared_sha256:
        raise ValueError("%s: the E0 record digests to %s, the declaration says %s"
                         % (subset_id, ground_truth["record_sha256"], declared_sha256))
    return ground_truth


def load_checked_inputs(derived_root, subset_id, ground_truth):
    """The template directory and the `inputs` entry of each extractor,
    after the templates are checked against those of the E0 run
    `ground_truth`."""
    loaded_inputs = load_inputs(derived_root, subset_id)
    inputs = find_inputs_entries(loaded_inputs)
    _check_e0_templates(inputs, ground_truth)
    return find_directories(loaded_inputs), inputs


def load_inputs(derived_root, subset_id):
    """`load_input` of each extractor, by extractor."""
    return {extractor: load_input(derived_root, subset_id, extractor) for extractor in EXTRACTORS}


def load_input(derived_root, subset_id, extractor):
    """The kept templates of one extractor, a `LoadedInput`, after their
    files are checked against their checksum list."""
    directory = extraction.locate_output_dir(derived_root, subset_id, extractor)
    with open(os.path.join(directory, extraction.RECORD), encoding="utf-8") as file:
        record = json.load(file)
    if record["dataset"]["id"] != subset_id or record["extractor"] != extractor:
        raise ValueError("%s: the record names %s with %s" % (
            directory, record["dataset"]["id"], record["extractor"]))
    sha256 = _check_checksum_list(directory, record)
    return LoadedInput(directory, record, {
        "directory": os.path.relpath(directory, derived_root).replace(os.sep, "/"),
        "templates_sha256": sha256,
        "extraction_provisional": record["record"]["provisional"],
        "extraction_code_revision": record["code"]["revision"]})


def _check_checksum_list(directory, record):
    """The sha256 of the checksum list of `directory`, refused unless the
    files match the list and the list digests to what the record says."""
    with open(os.path.join(directory, extraction.SUMS), encoding="ascii") as file:
        sums = file.read()
    if extraction.compute_checksum_lines(directory) != sums:
        raise ValueError("%s: the files differ from %s" % (directory, extraction.SUMS))
    sha256 = hashlib.sha256(sums.encode("ascii")).hexdigest()
    if sha256 != record["templates"]["sha256"]:
        raise ValueError("%s: %s digests to %s, the record says %s" % (
            directory, extraction.SUMS, sha256, record["templates"]["sha256"]))
    return sha256


def find_inputs_entries(loaded_inputs):
    """The `inputs` block of a run record: the entry of each extractor."""
    return {extractor: loaded.inputs_entry for extractor, loaded in loaded_inputs.items()}


def has_provisional_input(loaded_inputs):
    """Is the extraction of some extractor provisional?"""
    return any(entry["extraction_provisional"]
               for entry in find_inputs_entries(loaded_inputs).values())


def _check_e0_templates(inputs, ground_truth):
    """Refuse templates that differ from those of the E0 run."""
    for extractor in EXTRACTORS:
        if (inputs[extractor]["templates_sha256"]
                != ground_truth["record"]["inputs"][extractor]["templates_sha256"]):
            raise ValueError("%s: the templates differ from those of the E0 run" % extractor)


def find_directories(loaded_inputs):
    """The template directory of each extractor."""
    return {extractor: loaded.directory for extractor, loaded in loaded_inputs.items()}


def load_images(directories, names):
    """The minutiae and the foreground of each image."""
    return {name: _load_image(directories, name) for name in names}


def _load_image(directories, name):
    """The minutiae of both extractors and the foreground of one image."""
    stem = os.path.splitext(name)[0]
    rows_mindtct, size_mindtct = read_mindtct(directories["mindtct"], stem)
    rows_iso, size_iso = read_iso(directories["iso-extract"], stem)
    if size_mindtct != size_iso:
        raise ValueError("%s: image size %s and %s" % (stem, size_mindtct, size_iso))
    iso_minutiae = rigid.build_minutiae(rows_iso)
    is_typed = np.array([row[KIND_FIELD] in TYPED for row in rows_iso], bool)
    return {
        "height": size_mindtct[1],
        "fg": read_foreground(directories["mindtct"], stem, size_mindtct),
        "mindtct": {"all": rigid.build_minutiae(rows_mindtct),
                    "align": rigid.build_minutiae(rows_mindtct),
                    "kind": [row[KIND_FIELD] for row in rows_mindtct]},
        "iso-extract": {"all": iso_minutiae, "align": rigid.select(iso_minutiae, is_typed),
                        "kind": [row[KIND_FIELD] for row in rows_iso]}}


def read_mindtct(directory, stem):
    """The minutiae of one `mindtct` template: (x, y, theta, type) each, in
    the `.xyt` frame, and the image size from the `.min` file.

    The `.min` file gives the type. It is in the image frame, so each row
    must agree with its `.xyt` row: the same x, and y equal to H minus the
    `.min` y (INV-002 F-5)."""
    with open(os.path.join(directory, stem + ".min"), encoding="ascii") as file:
        lines = file.read().splitlines()
    size_match = _MIN_FILE_SIZE.match(lines[0]) if lines else None
    if not size_match:
        raise ValueError("%s.min: line 1 gives no image size" % stem)
    width, height = int(size_match.group(1)), int(size_match.group(2))
    min_file_rows = [row_match for row_match in (_MIN_FILE_ROW.match(line) for line in lines[1:])
                     if row_match]
    xyt_rows = read_xyt(os.path.join(directory, stem + ".xyt"))
    if len(min_file_rows) != len(xyt_rows):
        raise ValueError("%s: %d rows in .min, %d in .xyt"
                         % (stem, len(min_file_rows), len(xyt_rows)))
    minutiae = []
    for index, (row_match, (x, y, angle_deg, _)) in enumerate(zip(min_file_rows, xyt_rows)):
        if (int(row_match.group(MIN_ROW_X_GROUP)) != x
                or height - int(row_match.group(MIN_ROW_Y_GROUP)) != y):
            raise ValueError("%s: minutia %d: .min and .xyt disagree" % (stem, index))
        minutiae.append((x, y, angle_deg, MINDTCT_TYPE[row_match.group(MIN_ROW_KIND_GROUP)]))
    return minutiae, (width, height)


def read_xyt(path):
    """The rows of one `.xyt` file: four integers each."""
    with open(path, encoding="ascii") as file:
        return [_parse_xyt_row(path, line) for line in file if line.strip()]


def _parse_xyt_row(path, line):
    """The four integers of one line of a `.xyt` file."""
    row = tuple(int(field) for field in line.split())
    if len(row) != XYT_FIELDS:
        raise ValueError("%s: a row has %d fields" % (path, len(row)))
    return row


def read_iso(directory, stem):
    """The minutiae of one `iso-extract` template: (x, y, theta, type,
    exact theta) each, in the `.xyt` frame, and the image size from the
    `.ist` header.

    The `.ist` gives the type and the exact theta: the angle byte times
    360/256, turned as the `.xyt` is turned. Each minutia must agree with its
    `.xyt` row: the same x, and y equal to H minus the template y."""
    turn_deg = matching.CONVERSION_DEFAULT["turn_deg"]
    with open(os.path.join(directory, stem + ".ist"), "rb") as file:
        minutiae, width, height = iso_xyt.read_ist(file.read())
    xyt_rows = read_xyt(os.path.join(directory, stem + ".xyt"))
    if len(minutiae) != len(xyt_rows):
        raise ValueError("%s: %d minutiae in .ist, %d rows in .xyt"
                         % (stem, len(minutiae), len(xyt_rows)))
    rows = []
    for index, ((x, y, angle_byte, _, type_code),
                (x_xyt, y_xyt, angle_deg, _)) in enumerate(zip(minutiae, xyt_rows)):
        if x != x_xyt or height - y != y_xyt:
            raise ValueError("%s: minutia %d: .ist and .xyt disagree" % (stem, index))
        rows.append((x_xyt, y_xyt, angle_deg, ISO_TYPE.get(type_code, "type %d" % type_code),
                     (angle_byte * iso_xyt.ISO_STEP_DEG + turn_deg) % 360.0))
    return rows, (width, height)


def read_foreground(directory, stem, size):
    """The blocks of the mindtct quality map with a value of at least 1, for
    an image of `size` (width, height)."""
    width, height = size
    with open(os.path.join(directory, stem + ".qm"), encoding="ascii") as file:
        quality_map = np.array(
            [[int(value) for value in line.split()] for line in file if line.strip()])
    expected_shape = (-(-height // BLOCK_PX), -(-width // BLOCK_PX))
    if quality_map.shape != expected_shape:
        raise ValueError("%s.qm: %s blocks, the image gives %s"
                         % (stem, quality_map.shape, expected_shape))
    return quality_map >= 1


def read_genuine_pairs(resolved, expected, ground_truth):
    """The genuine pairs of the index, without the pairs of one image twice,
    refused unless they are the pairs of the E0 run, in order."""
    pairs = list_genuine_pairs(resolved, expected)
    for index, (pair_record, pair) in enumerate(zip(ground_truth["pairs"], pairs)):
        if (pair_record["a"], pair_record["b"]) != pair:
            raise ValueError("pairs.json row %d is not the pair of the index" % index)
    return pairs


def list_genuine_pairs(resolved, expected):
    """The genuine pairs of the index without the pairs of one image twice,
    in its order."""
    genuine = matching.read_index(resolved["index"]["MFR"]["path"])
    return [tuple(pair) for pair in genuine if expected[pair[0]] != expected[pair[1]]]


def describe_dataset(subset_id, resolved):
    """The `dataset` block of a run record: the subset, its manifest, its
    checksum list and its index files."""
    return {"id": subset_id, "manifest": resolved["corpus_manifest"],
            "set": resolved["checksum_list"],
            "index": {kind: {"name": index_file["name"], "sha256": index_file["sha256"]}
                      for kind, index_file in resolved["index"].items()}}


def is_in_foreground(image, points):
    """For points in the .xyt frame: is each in a foreground block?"""
    points = np.asarray(points, float).reshape(-1, 2)
    block_column = np.floor(points[:, 0] / BLOCK_PX).astype(int)
    block_row = np.floor((image["height"] - points[:, 1]) / BLOCK_PX).astype(int)
    is_foreground = image["fg"]
    is_inside_grid = ((block_column >= 0) & (block_row >= 0) & (
        block_column < is_foreground.shape[1]) & (block_row < is_foreground.shape[0]))
    is_inside = np.zeros(len(points), bool)
    is_inside[is_inside_grid] = (
        is_foreground[block_row[is_inside_grid], block_column[is_inside_grid]])
    return is_inside


def compute_foreground_points(image):
    """The centres of the foreground blocks, in the .xyt frame."""
    block_rows, block_columns = np.nonzero(image["fg"])
    return np.stack([block_columns * BLOCK_PX + BLOCK_PX / 2.0,
                     image["height"] - (block_rows * BLOCK_PX + BLOCK_PX / 2.0)], 1)
