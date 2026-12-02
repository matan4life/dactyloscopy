"""Part A of Brief RECS-4 on fvc2002/DB1_B: development, report only.

Usage: python3 -m implementation.studies.development run <subset>

Run it through `make development`, after `make e1-real`. See
`implementation/studies/development/development.py`. Exit 0; 1 on a stop condition or
when the result differs from the kept one; 2 on usage.
"""
import os
import sys
import time

from implementation.studies.development import development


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

    outcome, out, rec, tracked = development.run(os.getcwd(), argv[1],
                                                 os.path.join(labdata, "derived"), log=log)
    res = rec["result"]
    for subset, v in res["A0"]["e0_outputs"].items():
        print("A0, %s: byte for byte %s over %s" % (subset, v["byte_for_byte"],
                                                    ", ".join(v["same_declaration"])))
    print("A2: chosen k = %d" % res["A2"]["chosen_k"])
    for who, v in res["A4"].items():
        if who != "grid":
            print("A4, %s: published point on the plateau: %s" % (who, v["published_on_plateau"]))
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
