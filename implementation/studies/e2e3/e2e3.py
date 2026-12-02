"""The inputs of one subset for the steps of `experiments/E2E3-DB1A.toml`.
`common/declarations.py` reads the declaration and its [sources].

A step refuses to run when the E0 record does not digest to the sha256 of
the declaration, or when the templates differ from those of the E0 run.
"""
import math
import os

from implementation.common import corpus, matching
from implementation.extraction import templates
from implementation.studies.ground_truth import ground_truth as gt

DECLARATION = "experiments/E2E3-DB1A.toml"
MODEL = ("square", "from_x_axis")
E0_SOURCE = {"fvc2002/DB1_B": "e0_record_DB1_B", "fvc2002/DB1_A": "e0_record_DB1_A"}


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
    loaded = {e: templates.load_input(derived_root, subset_id, e) for e in templates.EXTRACTORS}
    inputs = {e: loaded[e][2] for e in templates.EXTRACTORS}
    for e in templates.EXTRACTORS:
        if inputs[e]["templates_sha256"] != e0["record"]["inputs"][e]["templates_sha256"]:
            raise ValueError("%s: the templates differ from those of the E0 run" % e)
    names = sorted(expected)
    images = templates.load_images({e: loaded[e][0] for e in templates.EXTRACTORS}, names)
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
