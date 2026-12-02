"""Step 1 of experiments/E2E3-DB1A.toml: E2, E3 and E4 on fvc2002/DB1_A.

Usage: python3 -m implementation.studies.e2e3 run <subset>

<subset> is fvc2002/DB1_A for the run, or fvc2002/DB1_B for the check of
the code. Run it through `make e2e3` or `make e2e3-check`, after step 0 and
step 0b are committed. See `implementation/studies/e2e3/e2e3_run.py`. Exit 0; 1
on a stop condition or when the result differs from the kept one; 2 on usage.
"""
import os
import sys
import time

from implementation.studies.e2e3 import e2e3_run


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

    outcome, out, rec, tracked = e2e3_run.run(os.getcwd(), os.path.join(labdata, "derived"),
                                              argv[1], log=log)
    res = rec["result"]
    for name, p in res["predictions"].items():
        print("%s: %s" % (name, "holds" if p["holds"] else "fails"))
    for p in rec["times"]["payoff"]:
        print("pay-off K, %s, %s: %s" % (p["filter"], p["extractor"], p["K"]))
    for s in res["stops"]:
        print("STOP: %s" % s)
    print("provisional: %s" % rec["record"]["provisional"])
    print("tracked: %s" % tracked)
    print("%s: %s" % (outcome, out))
    return 1 if res["stops"] or outcome == "differs" else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
