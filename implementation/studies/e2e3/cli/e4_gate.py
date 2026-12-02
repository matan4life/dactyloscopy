"""Step 0b of experiments/E2E3-DB1A.toml: the E4 search against the E0 search
on fvc2002/DB1_B.

Usage: python3 -m implementation.studies.e2e3 e4-gate

Run it through `make e4-gate`, after the owner approves the declaration. See
`implementation/studies/e2e3/e4.py`. Exit 0; 1 on a stop condition or when the
result differs from the kept one; 2 on usage.
"""
import os
import sys
import time

from implementation.studies.e2e3 import e4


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

    outcome, out, rec, tracked = e4.run_gate(os.getcwd(), os.path.join(labdata, "derived"),
                                             log=log)
    res = rec["result"]
    print("searches %d: same transform %d, same match count %d"
          % (res["searches"], res["same_transform"], res["same_n"]))
    for s in res["stops"]:
        print("STOP: %s" % s)
    print("provisional: %s" % rec["record"]["provisional"])
    print("tracked: %s" % tracked)
    print("%s: %s" % (outcome, out))
    return 1 if res["stops"] or outcome == "differs" else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
