"""The tolerance area on fvc2002/DB1_B: an analysis after the result.

Usage: python3 -m implementation.studies.e2e3 tolerance-area

Run it through `make tolerance-area`. See
`implementation/studies/e2e3/tolerance_area.py`. Exit 0; 1 when the result
differs from the kept one; 2 on usage.
"""
import os
import sys
import time

from implementation.studies.e2e3 import tolerance_area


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

    outcome, out, rec, tracked = tolerance_area.run(os.getcwd(), os.path.join(labdata, "derived"),
                                                    log=log)
    print("provisional: %s" % rec["record"]["provisional"])
    print("tracked: %s" % tracked)
    print("%s: %s" % (outcome, out))
    return 1 if outcome == "differs" else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
