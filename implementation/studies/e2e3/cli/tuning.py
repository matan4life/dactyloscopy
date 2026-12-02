"""Step 0 of experiments/E2E3-DB1A.toml: the extended grid on fvc2002/DB1_B.

Usage: python3 -m implementation.studies.e2e3 tuning

Run it through `make tuning`, after the owner approves the declaration. See
`implementation/studies/e2e3/tuning.py`. Exit 0; 1 on a stop condition or when
the result differs from the kept one; 2 on usage.
"""
import os
import sys
import time

from implementation.studies.e2e3 import tuning


def main(argv):
    if len(argv) != 1:
        print(__doc__)
        return 2
    labdata = os.environ.get("LABDATA")
    if not labdata:
        print("LABDATA is not set.")
        return 2
    started = time.time()

    def log(text):
        print("[%6.0f s] %s" % (time.time() - started, text), flush=True)

    outcome, out, rec, tracked = tuning.run(os.getcwd(), os.path.join(labdata, "derived"),
                                            log=log)
    res = rec["result"]
    c = res["chosen"]
    print("chosen: side %s px, sigma1 %s x s_d = %.4f px, sigma2 %s deg, mean hit@20 %.4f"
          % (c["square_side_px"], c["sigma1_factor"], c["sigma1_px"], c["sigma2_deg"],
             c["hit20_mean_of_extractors"]))
    for edge in c["edges"]:
        print("on the %s edge of %s" % (edge["edge"], edge["dimension"]))
    for name, n in res["checks"].items():
        print("check %s: %d" % (name, n))
    for s in res["stops"]:
        print("STOP: %s" % s)
    print("provisional: %s" % rec["record"]["provisional"])
    print("tracked: %s" % tracked)
    print("%s: %s" % (outcome, out))
    return 1 if res["stops"] or outcome == "differs" else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
