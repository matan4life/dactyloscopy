"""The cascade of experiments/CASCADE-DB1A.toml on one subset.

Usage: python3 -m implementation.studies.cascade <subset>

Run it through `make cascade` (fvc2002/DB1_A) or `make cascade-check`
(fvc2002/DB1_B). See `implementation/studies/cascade/cascade.py`. Exit 0; 1 when
the result differs from the kept one; 2 on usage.
"""
import os
import sys
import time

from implementation.studies.cascade import cascade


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

    outcome, out, rec, tracked = cascade.run(os.getcwd(), os.path.join(labdata, "derived"),
                                             argv[1], log=log)
    print("provisional: %s" % rec["record"]["provisional"])
    print("tracked: %s" % tracked)
    print("%s: %s" % (outcome, out))
    return 1 if outcome == "differs" else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
