"""Step 1 of E1: the perturbation levels from the frozen E0 run of one
subset, fvc2002/DB1_B only.

Usage: python3 -m implementation.studies.e1 levels <subset>

Run it through `make e1-levels`, after `make ground-truth` on the subset.
The record goes to `$LABDATA/derived/recs/e1-levels/<subset>/record.json`;
see `implementation/studies/e1/e1_levels.py`. Exit 0, 1 when the result differs
from the kept one, or 2 on usage.
"""
import os
import sys
import time

from implementation.studies.e1 import e1_levels


def main(argv):
    if len(argv) != 2:
        print(__doc__)
        return 2
    labdata = os.environ.get("LABDATA")
    if not labdata:
        print("LABDATA is not set.")
        return 2
    started = time.time()

    def log(text):
        print("[%6.0f s] %s" % (time.time() - started, text), flush=True)

    outcome, out, rec = e1_levels.run(os.getcwd(), argv[1],
                                      os.path.join(labdata, "derived"), log=log)
    lev = rec["levels"]
    print("sigma_pos: %.4f px" % lev["sigma_pos_px"])
    for e, v in lev["sigma_dir_deg"].items():
        print("sigma_dir, %s: %.4f deg" % (e, v))
    for e, v in lev["u"].items():
        print("u, %s: %.4f over %d pairs (%d with an empty zone; %d true pairs outside the zone)"
              % (e, v["median"], v["pairs"], v["pairs_with_an_empty_zone"],
                 v["true_pairs_outside_the_zone"]))
    s = lev["overlap_share"]
    print("overlap share: q50 %.4f, q10 %.4f, %d pairs" % (s["q50"], s["q10"], s["pairs"]))
    r = lev["rotation_abs_deg"]
    print("rotation, absolute: median %.4f deg, p95 %.4f deg, max %.4f deg, %d pairs"
          % (r["median"], r["p95"], r["max"], r["pairs"]))
    print("E0 record sha256: %s" % rec["e0"]["record_sha256"])
    print("provisional: %s" % rec["record"]["provisional"])
    print("%s: %s" % (outcome, out))
    return 1 if outcome == "differs" else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
