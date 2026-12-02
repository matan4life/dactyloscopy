"""Step 0 of Brief RECS-6 on fvc2002/DB1_B: choose c and m.

Usage: python3 scripts/references.py step0

Run it through `make references-step0`. See
`implementation/library/references_run.py`. Exit 0; 1 when the result
differs from the kept one; 2 on usage.
"""
import os
import sys
import time

from implementation.library import references_run


def main(argv):
    if len(argv) != 2 or argv[1] != "step0":
        print(__doc__)
        return 2
    labdata = os.environ.get("LABDATA")
    if not labdata:
        print("LABDATA is not set.")
        return 2
    started = time.time()

    def log(text):
        print("[%6.0f s] %s" % (time.time() - started, text), flush=True)

    outcome, out, rec, tracked = references_run.run_step0(
        os.getcwd(), os.path.join(labdata, "derived"), log=log)
    print("provisional: %s" % rec["record"]["provisional"])
    print("tracked: %s" % tracked)
    print("%s: %s" % (outcome, out))
    return 1 if outcome == "differs" else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
