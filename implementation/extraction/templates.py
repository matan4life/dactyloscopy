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

import numpy as np

from implementation.common import corpus, matching, rigid, runfiles
from implementation.extraction import extraction, iso_xyt

logger = logging.getLogger(__name__)

EXTRACTORS = ("mindtct", "iso-extract")
MINDTCT_TYPE = {"RIG": "ending", "BIF": "bifurcation"}
ISO_TYPE = {1: "ending", 2: "bifurcation"}
TYPED = ("ending", "bifurcation")
BLOCK = 8        # px: the block of the mindtct maps, MAP_BLOCKSIZE_V2
E0_SOURCE = {"fvc2002/DB1_B": "e0_record_DB1_B", "fvc2002/DB1_A": "e0_record_DB1_A"}

_MIN_SIZE = re.compile(r"^Image \(w,h\) (\d+) (\d+)\s*$")
_MIN_ROW = re.compile(r"^\s*(\d+)\s*:\s*(\d+),\s*(\d+)\s*:\s*(\d+)\s*:"
                      r"\s*(\S+)\s*:\s*(RIG|BIF)\s*:")


def read_xyt(path):
    """The rows of one `.xyt` file: four integers each."""
    rows = []
    with open(path, encoding="ascii") as fp:
        for line in fp:
            if line.strip():
                row = tuple(int(v) for v in line.split())
                if len(row) != 4:
                    raise ValueError("%s: a row has %d fields" % (path, len(row)))
                rows.append(row)
    return rows


def read_mindtct(directory, stem):
    """The minutiae of one `mindtct` template: (x, y, theta, type) each, in
    the `.xyt` frame, and the image size from the `.min` file.

    The `.min` file gives the type. It is in the image frame, so each row
    must agree with its `.xyt` row: the same x, and y equal to H minus the
    `.min` y (INV-002 F-5)."""
    with open(os.path.join(directory, stem + ".min"), encoding="ascii") as fp:
        lines = fp.read().splitlines()
    size = _MIN_SIZE.match(lines[0]) if lines else None
    if not size:
        raise ValueError("%s.min: line 1 gives no image size" % stem)
    w, h = int(size.group(1)), int(size.group(2))
    rows = [m for m in (_MIN_ROW.match(ln) for ln in lines[1:]) if m]
    xyt = read_xyt(os.path.join(directory, stem + ".xyt"))
    if len(rows) != len(xyt):
        raise ValueError("%s: %d rows in .min, %d in .xyt"
                         % (stem, len(rows), len(xyt)))
    out = []
    for k, (m, (x, y, t, _q)) in enumerate(zip(rows, xyt)):
        if int(m.group(2)) != x or h - int(m.group(3)) != y:
            raise ValueError("%s: minutia %d: .min and .xyt disagree" % (stem, k))
        out.append((x, y, t, MINDTCT_TYPE[m.group(6)]))
    return out, (w, h)


def read_iso(directory, stem):
    """The minutiae of one `iso-extract` template: (x, y, theta, type,
    exact theta) each, in the `.xyt` frame, and the image size from the
    `.ist` header.

    The `.ist` gives the type and the exact theta: the angle byte times
    360/256, turned as the `.xyt` is turned. Each minutia must agree with its
    `.xyt` row: the same x, and y equal to H minus the template y."""
    turn = matching.CONVERSION_DEFAULT["turn_deg"]
    with open(os.path.join(directory, stem + ".ist"), "rb") as fp:
        minutiae, w, h = iso_xyt.read_ist(fp.read())
    xyt = read_xyt(os.path.join(directory, stem + ".xyt"))
    if len(minutiae) != len(xyt):
        raise ValueError("%s: %d minutiae in .ist, %d rows in .xyt"
                         % (stem, len(minutiae), len(xyt)))
    out = []
    for k, ((x, y, tb, _q, typ), (xx, yy, t, _)) in enumerate(zip(minutiae, xyt)):
        if x != xx or h - y != yy:
            raise ValueError("%s: minutia %d: .ist and .xyt disagree" % (stem, k))
        out.append((xx, yy, t, ISO_TYPE.get(typ, "type %d" % typ),
                    (tb * iso_xyt.XYT_FRACTION + turn) % 360.0))
    return out, (w, h)


def load_input(derived_root, subset_id, extractor):
    """The extraction record of one directory, after its files are checked
    against its checksum list."""
    d = extraction.output_dir(derived_root, subset_id, extractor)
    with open(os.path.join(d, extraction.RECORD), encoding="utf-8") as fp:
        rec = json.load(fp)
    if rec["dataset"]["id"] != subset_id or rec["extractor"] != extractor:
        raise ValueError("%s: the record names %s with %s" % (
            d, rec["dataset"]["id"], rec["extractor"]))
    with open(os.path.join(d, extraction.SUMS), encoding="ascii") as fp:
        sums = fp.read()
    if extraction.checksum_lines(d) != sums:
        raise ValueError("%s: the files differ from %s" % (d, extraction.SUMS))
    sha = hashlib.sha256(sums.encode("ascii")).hexdigest()
    if sha != rec["templates"]["sha256"]:
        raise ValueError("%s: %s digests to %s, the record says %s" % (
            d, extraction.SUMS, sha, rec["templates"]["sha256"]))
    return d, rec, {
        "directory": os.path.relpath(d, derived_root).replace(os.sep, "/"),
        "templates_sha256": sha,
        "extraction_provisional": rec["record"]["provisional"],
        "extraction_code_revision": rec["code"]["revision"]}


def read_foreground(directory, stem, width, height):
    """The blocks of the mindtct quality map with a value of at least 1."""
    with open(os.path.join(directory, stem + ".qm"), encoding="ascii") as fp:
        q = np.array([[int(v) for v in ln.split()] for ln in fp if ln.strip()])
    want = (-(-height // BLOCK), -(-width // BLOCK))
    if q.shape != want:
        raise ValueError("%s.qm: %s blocks, the image gives %s"
                         % (stem, q.shape, want))
    return q >= 1


def in_foreground(img, P):
    """For points in the .xyt frame: is each in a foreground block?"""
    P = np.asarray(P, float).reshape(-1, 2)
    col = np.floor(P[:, 0] / BLOCK).astype(int)
    row = np.floor((img["height"] - P[:, 1]) / BLOCK).astype(int)
    fg = img["fg"]
    ok = (col >= 0) & (row >= 0) & (col < fg.shape[1]) & (row < fg.shape[0])
    out = np.zeros(len(P), bool)
    out[ok] = fg[row[ok], col[ok]]
    return out


def foreground_points(img):
    """The centres of the foreground blocks, in the .xyt frame."""
    r, c = np.nonzero(img["fg"])
    return np.stack([c * BLOCK + BLOCK / 2.0,
                     img["height"] - (r * BLOCK + BLOCK / 2.0)], 1)


def load_images(dirs, names):
    """The minutiae and the foreground of each image."""
    images = {}
    for name in names:
        stem = os.path.splitext(name)[0]
        rows_m, size = read_mindtct(dirs["mindtct"], stem)
        rows_i, size_i = read_iso(dirs["iso-extract"], stem)
        if size != size_i:
            raise ValueError("%s: image size %s and %s" % (stem, size, size_i))
        iso = rigid.minutiae(rows_i)
        typed = np.array([r[3] in TYPED for r in rows_i], bool)
        images[name] = {
            "height": size[1],
            "fg": read_foreground(dirs["mindtct"], stem, *size),
            "mindtct": {"all": rigid.minutiae(rows_m),
                        "align": rigid.minutiae(rows_m),
                        "kind": [r[3] for r in rows_m]},
            "iso-extract": {"all": iso, "align": rigid.subset(iso, typed),
                            "kind": [r[3] for r in rows_i]}}
    return images


def load_subset(repo_root, derived_root, subset_id, decl):
    """The manifests, the E0 run, the templates and the pairs of a subset."""
    res = matching.resolve(repo_root, subset_id)
    logger.info("verifying the manifests")
    verified = matching.verify_manifests_first(
        repo_root, os.path.dirname(os.path.dirname(res["subset_dir"])))
    expected = res["checksum_list"].pop("expected")
    e0 = runfiles.read_ground_truth(derived_root, subset_id)
    want = decl["sources"][E0_SOURCE[subset_id] + "_sha256"]
    if e0["record_sha256"] != want:
        raise ValueError("%s: the E0 record digests to %s, the declaration says %s"
                         % (subset_id, e0["record_sha256"], want))
    loaded = {e: load_input(derived_root, subset_id, e) for e in EXTRACTORS}
    inputs = {e: loaded[e][2] for e in EXTRACTORS}
    for e in EXTRACTORS:
        if inputs[e]["templates_sha256"] != e0["record"]["inputs"][e]["templates_sha256"]:
            raise ValueError("%s: the templates differ from those of the E0 run" % e)
    names = sorted(expected)
    images = load_images({e: loaded[e][0] for e in EXTRACTORS}, names)
    genuine = matching.read_index(res["index"]["MFR"]["path"])
    pairs = [tuple(p) for p in genuine if expected[p[0]] != expected[p[1]]]
    for k, (rec, p) in enumerate(zip(e0["pairs"], pairs)):
        if (rec["a"], rec["b"]) != p:
            raise ValueError("pairs.json row %d is not the pair of the index" % k)
    impostors = [tuple(p) for p in matching.read_index(res["index"]["MFA"]["path"])
                 if expected[p[0]] != expected[p[1]]]
    fingers = sorted({corpus.finger_of(n) for n in names}, key=int)
    main = [k for k, rec in enumerate(e0["pairs"]) if rec.get("main_set")]
    return {"res": res, "verified": verified, "e0": e0, "inputs": inputs, "names": names,
            "images": images, "pairs": pairs, "impostors": impostors, "fingers": fingers,
            "main": main,
            "dataset": {"id": subset_id, "manifest": res["corpus_manifest"],
                        "set": res["checksum_list"],
                        "index": {k: {"name": v["name"], "sha256": v["sha256"]}
                                  for k, v in res["index"].items()}}}
