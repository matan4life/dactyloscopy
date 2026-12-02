"""Run the E0 image pilot of one subset.

Usage: python3 -m implementation.studies.ground_truth pilot <subset>

Run it through `make gt-pilot`, after `make ground-truth`. The record goes
to `$LABDATA/derived/recs/pilot/<subset>/`; see
`implementation/studies/ground_truth/gt_pilot.py`. The pilot feeds nothing.
"""
import json
import os
import sys

from implementation.studies.ground_truth import gt_pilot


def main(argv):
    if len(argv) != 2:
        print(__doc__)
        return 2
    labdata = os.environ.get("LABDATA")
    if not labdata:
        print("LABDATA is not set.")
        return 2
    out, record = gt_pilot.run(os.getcwd(), argv[1], os.path.join(labdata, "derived"))
    r = record["result"]
    print(json.dumps({k: r[k] for k in ("pairs", "pairs_skipped_small_zone",
                                        "impostor_pairs", "ground_truth_above_its_shift",
                                        "separation")}, indent=1))
    for e, v in r["patches"].items():
        print("  patches, %s: %s" % (e, json.dumps(v["separation by second-neighbour distance"])))
    print("  provisional: %s" % record["record"]["provisional"])
    print("written: %s" % out)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
