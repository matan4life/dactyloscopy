"""Compare the kept templates of mindtct and iso-extract on one subset.

Usage: python3 -m implementation.extraction compare <subset>

Run it through `make compare-extractors`, after `make extract` for both
extractors. The record goes to `$LABDATA/derived/checks/`; see
`implementation/extraction/cross_extractor.py`. Exit 0 when the gate passes and
the record is published or reproduced, 1 otherwise, 2 on usage.
"""
import os
import sys

from implementation.extraction import cross_extractor as cx


def main(argv):
    if len(argv) != 2:
        print(__doc__)
        return 2
    labdata = os.environ.get("LABDATA")
    if not labdata:
        print("LABDATA is not set.")
        return 2
    res = cx.run(os.getcwd(), argv[1], os.path.join(labdata, "derived"))
    r = res["record"]["result"]
    near = r["median_nearest_px"]
    print("%s: %d images, minutiae %s" % (argv[1], r["images"], r["minutiae"]))
    print("  median nearest distance per image, px: smallest %s, median %s, "
          "largest %s" % (near["smallest"], near["median_over_images"],
                          near["largest"]))
    print("  gate (%s): %s" % (r["gate"]["rule"],
                               "passed" if r["gate"]["passed"] else "FAILED"))
    print("  mutual pairs by radius, px: %s" % r["mutual_pairs_by_radius_px"])
    for key in ("angle_difference", "angle_difference_exact_iso"):
        print("  %s at %d px:" % (key.replace("_", " "), cx.ANGLE_RADIUS))
        for group, stats in r[key].items():
            print("    %-24s %s" % (group, stats))
    print("  provisional: %s" % res["record"]["record"]["provisional"])
    print("%s: %s" % (res["outcome"], res["path"]))
    ok = r["gate"]["passed"] and res["outcome"] in ("published", "reproduced")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
