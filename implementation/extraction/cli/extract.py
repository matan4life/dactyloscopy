"""Extract the minutiae of one subset with one extractor and keep them.

Usage: python3 -m implementation.extraction extract <subset> <extractor>

Run it through `make extract`. The templates go to
`$LABDATA/derived/minutiae/<subset>_<extractor>/`; see
`implementation/extraction/extraction.py`. Exit 0 when the templates are
published or reproduced byte for byte, 1 when a gate fails, 2 on usage.
"""
import os
import sys

from implementation.extraction import extraction


def main(argv):
    if len(argv) != 3:
        print(__doc__)
        return 2
    labdata = os.environ.get("LABDATA")
    if not labdata:
        print("LABDATA is not set.")
        return 2
    subset_id, extractor = argv[1], argv[2]
    res = extraction.run(os.getcwd(), subset_id, extractor,
                         os.path.join(labdata, "derived"))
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


if __name__ == "__main__":
    sys.exit(main(sys.argv))
