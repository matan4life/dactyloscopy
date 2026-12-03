"""The command line of the extraction of the minutiae. See
`implementation/common/cli.py`."""
from implementation.common import cli
from implementation.extraction import cross_extractor, extraction


def extract(repo_root, derived_root, subset, extractor):
    """Extract the minutiae of one subset with one extractor and keep them.

    Run it through `make extract`. The templates go to
    `$LABDATA/derived/minutiae/<subset>_<extractor>/`; see
    `implementation/extraction/extraction.py`. Exit 0 when the templates are
    published or reproduced byte for byte, 1 when a gate fails, 2 on usage.
    """
    res = extraction.run(repo_root, subset, extractor, derived_root)
    rec = res["record"]
    print("  %d images, %d minutiae, %d refused"
          % (rec["counts"]["images"], rec["counts"]["minutiae_total"],
             rec["counts"]["refused"]))
    ref = rec["reference"]
    if ref is None:
        print("  no reference run under runs/: counts not checked")
    elif ref["counts_equal"]:
        print("  every count equals %s" % ref["run"])
    else:
        print("  %d differences from %s, the first:"
              % (len(ref["differences"]), ref["run"]))
        for line in ref["differences"][:10]:
            print("    " + line)
    print("  provisional: %s" % rec["record"]["provisional"])
    print("%s: %s" % (res["outcome"], res["out"]))
    return 0 if res["outcome"] in ("published", "reproduced") else 1


def compare(repo_root, derived_root, subset):
    """Compare the kept templates of mindtct and iso-extract on one subset.

    Run it through `make compare-extractors`, after `make extract` for both
    extractors. The record goes to `$LABDATA/derived/checks/`; see
    `implementation/extraction/cross_extractor.py`. Exit 0 when the gate
    passes and the record is published or reproduced, 1 otherwise, 2 on
    usage.
    """
    res = cross_extractor.run(repo_root, subset, derived_root)
    r = res["record"]["result"]
    near = r["median_nearest_px"]
    print("%s: %d images, minutiae %s" % (subset, r["images"], r["minutiae"]))
    print("  median nearest distance per image, px: smallest %s, median %s, "
          "largest %s" % (near["smallest"], near["median_over_images"],
                          near["largest"]))
    print("  gate (%s): %s" % (r["gate"]["rule"],
                               "passed" if r["gate"]["passed"] else "FAILED"))
    print("  mutual pairs by radius, px: %s" % r["mutual_pairs_by_radius_px"])
    for key in ("angle_difference", "angle_difference_exact_iso"):
        print("  %s at %d px:" % (key.replace("_", " "), cross_extractor.ANGLE_RADIUS))
        for group, stats in r[key].items():
            print("    %-24s %s" % (group, stats))
    print("  provisional: %s" % res["record"]["record"]["provisional"])
    print("%s: %s" % (res["outcome"], res["path"]))
    ok = r["gate"]["passed"] and res["outcome"] in ("published", "reproduced")
    return 0 if ok else 1


COMMANDS = [
    cli.Command("extract", extract, ["subset", "extractor"]),
    cli.Command("compare", compare, ["subset"]),
]

if __name__ == "__main__":
    cli.main(__package__, __doc__, COMMANDS)
