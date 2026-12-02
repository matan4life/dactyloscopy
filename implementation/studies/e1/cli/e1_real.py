"""E1, step 6: the six variants on the real pairs of fvc2002/DB1_B, and P7.

Usage: python3 -m implementation.studies.e1 real <subset>

Run it through `make e1-real`, after `make e1`. See
`implementation/studies/e1/e1_real.py`. Exit 0; 1 on a stop condition or when
the result differs from the kept one; 2 on usage.
"""
import os
import sys
import time

from implementation.studies.e1 import e1_real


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

    outcome, out, rec, tracked = e1_real.run(os.getcwd(), argv[1],
                                             os.path.join(labdata, "derived"), log=log)
    res = rec["result"]
    for name, g in res["a3_gate"].items():
        print("A3 gate, %s: median %.3f deg, tolerance %.3f deg, %s"
              % (name, g["median_deg"], g["tolerance_deg"], "holds" if g["holds"] else "FAILS"))
    for c in res["tables"]:
        h = c["main_set"]["hit"]
        print("%s, %s, %s: hit@1 %.3f, hit@20 %.3f, hit@100 %.3f"
              % (c["region"], c["angle"], c["extractor"], h["1"]["mean"], h["20"]["mean"],
                 h["100"]["mean"]))
    print("P7: %s" % ("holds" if res["P7"]["holds"] else "fails"))
    for s in res["stops"]:
        print("STOP: %s" % s)
    print("provisional: %s" % rec["record"]["provisional"])
    print("tracked: %s" % tracked)
    print("%s: %s" % (outcome, out))
    return 1 if res["stops"] or outcome == "differs" else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
