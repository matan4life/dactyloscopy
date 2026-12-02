"""Draw the E0 audit overlays of one subset.

Usage: python3 -m implementation.studies.ground_truth audit <subset>

Run it through `make gt-audit`, after `make ground-truth`. The overlays go
to `$LABDATA/derived/recs/audit/<subset>/`; see
`implementation/studies/ground_truth/gt_audit.py`.
"""
import os
import sys

from implementation.studies.ground_truth import gt_audit


def main(argv):
    if len(argv) != 2:
        print(__doc__)
        return 2
    labdata = os.environ.get("LABDATA")
    if not labdata:
        print("LABDATA is not set.")
        return 2
    out, drawn = gt_audit.run(os.getcwd(), argv[1], os.path.join(labdata, "derived"))
    for d in drawn:
        print("  %-28s %s" % (d["reason"], d["file"]))
    print("%d overlays: %s" % (len(drawn), out))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
