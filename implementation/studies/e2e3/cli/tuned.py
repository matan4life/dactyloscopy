"""experiments/E2E3-DB1A-tuned.toml: step 0 on fvc2002/DB1_B or step 1 on
fvc2002/DB1_A.

Usage: python3 -m implementation.studies.e2e3 tuned step0|step1

Run it through `make tuned-step0` or `make tuned-step1`, after the owner
approves the declaration. See `implementation/studies/e2e3/tuned.py`. Exit 0; 1
on a stop condition or when the result differs from the kept one; 2 on usage.
"""
import os
import sys
import time

from implementation.studies.e2e3 import tuned


def main(argv):
    if len(argv) != 2 or argv[1] not in ("step0", "step1"):
        print(__doc__)
        return 2
    labdata = os.environ.get("LABDATA")
    if not labdata:
        print("LABDATA is not set.")
        return 2
    started = time.time()

    def log(text):
        print("[%6.0f s] %s" % (time.time() - started, text), flush=True)

    run = tuned.run_step0 if argv[1] == "step0" else tuned.run_step1
    outcome, out, rec, tracked = run(os.getcwd(), os.path.join(labdata, "derived"), log=log)
    res, times = rec["result"], rec["times"]
    if argv[1] == "step0":
        for m, c in res["chosen"].items():
            print("%s: %s, mean hit@20 %.4f%s" % (m, c["setting"], c["hit20_mean_of_extractors"],
                                                  ", on an edge" if c["edges"] else ""))
        print("pre-filter: %s" % times["prefilter"])
        print("E4 prediction: %s" % times["e4_prediction"])
    else:
        print("P1: %s" % ("holds" if res["predictions"]["P1"]["holds"] else "fails"))
        for name, c in res["predictions"]["comparisons"].items():
            print("%s: %s" % (name, {True: "holds", False: "fails", None: "no prediction"}[
                c["holds"]]))
        print("E4: %s" % times["e4_prediction"])
    for s in res.get("stops", []):
        print("STOP: %s" % s)
    print("provisional: %s" % rec["record"]["provisional"])
    print("tracked: %s" % tracked)
    print("%s: %s" % (outcome, out))
    return 1 if res.get("stops") or outcome == "differs" else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
