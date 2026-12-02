"""Brief RECS-6: step 0 on fvc2002/DB1_B (choose c and m), and step 1 of
experiments/REFERENCES-DB1A.toml on one subset.

Usage: python3 -m implementation.studies.references step0
       python3 -m implementation.studies.references step1 <subset>

Run it through `make references-step0`, `make references-check`
(fvc2002/DB1_B) or `make references-step1` (fvc2002/DB1_A). See
`implementation/studies/references/references_run.py` and `references_step1.py`.
Exit 0; 1 when the result differs from the kept one; 2 on usage.
"""
import os
import sys
import time

from implementation.studies.references import references_run, references_step1


def main(argv):
    if not (argv[1:] == ["step0"] or (len(argv) == 3 and argv[1] == "step1")):
        print(__doc__)
        return 2
    labdata = os.environ.get("LABDATA")
    if not labdata:
        print("LABDATA is not set.")
        return 2
    started = time.time()

    def log(text):
        print("[%6.0f s] %s" % (time.time() - started, text), flush=True)

    derived = os.path.join(labdata, "derived")
    if argv[1] == "step0":
        outcome, out, rec, tracked = references_run.run_step0(os.getcwd(), derived, log=log)
    else:
        outcome, out, rec, tracked = references_step1.run(os.getcwd(), derived, argv[2], log=log)
    print("provisional: %s" % rec["record"]["provisional"])
    print("tracked: %s" % tracked)
    print("%s: %s" % (outcome, out))
    return 1 if outcome == "differs" else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
