"""E1, steps 2 to 5: the six variants against known copies, fvc2002/DB1_B only.

Usage: python3 -m implementation.studies.e1 run <subset>

Run it through `make e1`, after `make e1-levels` and the approval of
`experiments/E1-known-transforms.toml`. See `implementation/studies/e1/e1.py`.
Exit 0; 1 on a stop condition or when the result differs from the kept one;
2 on usage.
"""
import os
import sys
import time

from implementation.studies.e1 import e1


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

    outcome, out, rec, tracked = e1.run(os.getcwd(), argv[1], os.path.join(labdata, "derived"),
                                        log=log)
    res = rec["result"]
    print("identity gate: %s" % ("holds" if res["identity_gate"]["holds"] else "FAILS"))
    for name, p in res["predictions"].items():
        print("%s: %s" % (name, {True: "holds", False: "fails", None: "not here"}[p["holds"]]))
    for s in res["stops"]:
        print("STOP: %s" % s)
    print("provisional: %s" % rec["record"]["provisional"])
    print("tracked: %s" % tracked)
    print("%s: %s" % (outcome, out))
    return 1 if res["stops"] or outcome == "differs" else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
