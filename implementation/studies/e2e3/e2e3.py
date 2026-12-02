"""The declaration `experiments/E2E3-DB1A.toml` and what each of its steps
reads: the records that [sources] names, and the inputs of one subset.

A step refuses to run when the status of the declaration is not
"approved", when a record of [sources] does not digest to its sha256, or
when the templates differ from those of the E0 run of the subset.
"""
import hashlib
import json
import math
import os
import tomllib

from implementation.common import corpus, matching
from implementation.extraction import cross_extractor
from implementation.studies.ground_truth import ground_truth as gt

DECLARATION = "experiments/E2E3-DB1A.toml"
MODEL = ("square", "from_x_axis")
E0_SOURCE = {"fvc2002/DB1_B": "e0_record_DB1_B", "fvc2002/DB1_A": "e0_record_DB1_A"}


def read_declaration(repo_root, approved=True, path=DECLARATION):
    """The declaration at `path` and its sha256. Refuses a declaration that
    the owner has not approved, unless `approved` is False."""
    with open(os.path.join(repo_root, path), "rb") as fp:
        raw = fp.read()
    decl = tomllib.loads(raw.decode("utf-8"))
    if approved and decl["declaration"]["status"] != "approved":
        raise ValueError("%s: status is %r, not 'approved'"
                         % (path, decl["declaration"]["status"]))
    return decl, {"path": path, "sha256": hashlib.sha256(raw).hexdigest()}


def source_path(repo_root, derived_root, path):
    """A path of [sources]: under LABDATA when it starts with derived/, else
    in the repository."""
    head, _, rest = path.partition("/")
    if head == "derived":
        return os.path.join(derived_root, rest)
    return os.path.join(repo_root, path)


def check_sources(decl, repo_root, derived_root, names):
    """Each named source must digest to the sha256 of [sources]. Returns
    {name: sha256}."""
    src = decl["sources"]
    out = {}
    for name in names:
        path = source_path(repo_root, derived_root, src[name])
        got = corpus.sha256_of(path)
        if got != src[name + "_sha256"]:
            raise ValueError("%s: %s digests to %s, the declaration says %s"
                             % (name, src[name], got, src[name + "_sha256"]))
        out[name] = got
    return out


def read_source(decl, repo_root, derived_root, name):
    with open(source_path(repo_root, derived_root, decl["sources"][name]),
              encoding="utf-8") as fp:
        return json.load(fp)


def s_d(levels_record):
    """s_d = sqrt(2) x sigma_pos_px of the levels record."""
    return math.sqrt(2.0) * float(levels_record["levels"]["sigma_pos_px"])


def side_value(side):
    """The square side for the kernel: "all" is the limit of the side, a
    region that holds every minutia."""
    return math.inf if side == "all" else float(side)


def load_subset(repo_root, derived_root, subset_id, decl, log=print):
    """The manifests, the E0 run, the templates and the pairs of a subset."""
    res = matching.resolve(repo_root, subset_id)
    log("verifying the manifests")
    verified = matching.verify_manifests_first(
        repo_root, os.path.dirname(os.path.dirname(res["subset_dir"])))
    expected = res["checksum_list"].pop("expected")
    e0 = gt.read_published(derived_root, subset_id)
    want = decl["sources"][E0_SOURCE[subset_id] + "_sha256"]
    if e0["record_sha256"] != want:
        raise ValueError("%s: the E0 record digests to %s, the declaration says %s"
                         % (subset_id, e0["record_sha256"], want))
    loaded = {e: cross_extractor._load_input(derived_root, subset_id, e) for e in gt.EXTRACTORS}
    inputs = {e: loaded[e][2] for e in gt.EXTRACTORS}
    for e in gt.EXTRACTORS:
        if inputs[e]["templates_sha256"] != e0["record"]["inputs"][e]["templates_sha256"]:
            raise ValueError("%s: the templates differ from those of the E0 run" % e)
    names = sorted(expected)
    images = gt.load_images({e: loaded[e][0] for e in gt.EXTRACTORS}, names)
    genuine = matching.read_index(res["index"]["MFR"]["path"])
    pairs = [tuple(p) for p in genuine if expected[p[0]] != expected[p[1]]]
    for k, (rec, p) in enumerate(zip(e0["pairs"], pairs)):
        if (rec["a"], rec["b"]) != p:
            raise ValueError("pairs.json row %d is not the pair of the index" % k)
    impostors = [tuple(p) for p in matching.read_index(res["index"]["MFA"]["path"])
                 if expected[p[0]] != expected[p[1]]]
    fingers = sorted({gt.finger_of(n) for n in names}, key=int)
    main = [k for k, rec in enumerate(e0["pairs"]) if rec.get("main_set")]
    return {"res": res, "verified": verified, "e0": e0, "inputs": inputs, "names": names,
            "images": images, "pairs": pairs, "impostors": impostors, "fingers": fingers,
            "main": main,
            "dataset": {"id": subset_id, "manifest": res["corpus_manifest"],
                        "set": res["checksum_list"],
                        "index": {k: {"name": v["name"], "sha256": v["sha256"]}
                                  for k, v in res["index"].items()}}}
