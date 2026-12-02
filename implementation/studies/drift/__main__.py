"""Brief RECS-7: the drift terms of one subset, or the controlled
displacement of the centre on fvc2002/DB1_B.

Usage: python3 -m implementation.studies.drift terms <subset>
       python3 -m implementation.studies.drift controlled
       python3 -m implementation.studies.drift extracts
       python3 -m implementation.studies.drift collapse
       python3 -m implementation.studies.drift decompose
       python3 -m implementation.studies.drift controlled-ext
       python3 -m implementation.studies.drift step1
       python3 -m implementation.studies.drift checks
       python3 -m implementation.studies.drift part2 <subset>
       python3 -m implementation.studies.drift verdicts <subset>

Run it through the make target of the same name: `make drift-terms
SUBSET=...`, `make drift-controlled`, `make drift-extracts`, `make
drift-collapse`, `make drift-decompose`, `make drift-controlled-ext`,
`make drift-step1`, `make drift-checks`, `make drift-part2 SUBSET=...` or
`make drift-verdicts SUBSET=...`.
See `implementation/studies/drift/drift.py` and the drift_* modules beside it.
Exit 0; 1 when the result differs from the kept one; 2 on usage.
"""
import os
import sys
import time

from implementation.studies.drift import (drift, drift_checks, drift_collapse, drift_decompose,
                                          drift_extracts, drift_step1, drift_verdicts)


def main(argv):
    if not (argv[1:] in (["controlled"], ["extracts"], ["collapse"], ["decompose"],
                          ["controlled-ext"], ["step1"], ["checks"])
            or (len(argv) == 3 and argv[1] in ("terms", "part2", "verdicts"))):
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
    if argv[1] == "terms":
        outcome, out, rec, tracked = drift.run_terms(os.getcwd(), derived, argv[2], log=log)
    elif argv[1] == "controlled":
        outcome, out, rec, tracked = drift.run_controlled(os.getcwd(), derived, log=log)
    elif argv[1] == "extracts":
        outcome, out, rec, tracked = drift_extracts.run(os.getcwd(), derived, log=log)
    elif argv[1] == "collapse":
        outcome, out, rec, tracked = drift_collapse.run(os.getcwd(), derived, log=log)
    elif argv[1] == "decompose":
        outcome, out, rec, tracked = drift_decompose.run(os.getcwd(), derived, log=log)
    elif argv[1] == "controlled-ext":
        outcome, out, rec, tracked = drift.run_controlled(os.getcwd(), derived, log=log,
                                                          extended_recording=True)
    elif argv[1] == "step1":
        outcome, out, rec, tracked = drift_step1.run(os.getcwd(), derived, log=log)
    elif argv[1] == "checks":
        outcome, out, rec, tracked = drift_checks.run(os.getcwd(), derived, log=log)
    elif argv[1] == "part2":
        outcome, out, rec, tracked = drift.run_controlled(os.getcwd(), derived, log=log,
                                                          subset_id=argv[2], step1d=True)
    else:
        outcome, out, rec, tracked = drift_verdicts.run(os.getcwd(), derived, argv[2], log=log)
    print("provisional: %s" % rec["record"]["provisional"])
    print("tracked: %s" % tracked)
    print("%s: %s" % (outcome, out))
    return 1 if outcome == "differs" else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
