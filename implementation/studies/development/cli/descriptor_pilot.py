"""The speed pilot of the descriptor on one subset: fvc2002/DB1_B only.

Usage: python3 -m implementation.studies.development descriptor-pilot <subset>

Run it through `make descriptor-pilot`, after `make extract` with both
extractors, on a machine that runs nothing else. The record goes to
`$LABDATA/derived/recs/descriptor-pilot/<subset>/record.json`; see
`implementation/studies/development/descriptor_pilot.py`. Exit 0, or 1 when the estimate
for fvc2002/DB1_A exceeds the limit of the brief, or 2 on usage.
"""
import os
import sys
import time

from implementation.studies.development import descriptor_pilot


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

    out, rec = descriptor_pilot.run(os.getcwd(), argv[1], os.path.join(labdata, "derived"),
                                    log=log)
    for name, v in rec["summary"].items():
        s = v["seconds"]
        print("%s: %.4f s median (%.4f to %.4f), %d anchor pairs median"
              % (name, s["median"], s["p25"], s["p75"], v["anchor_pairs"]["median"]))
    for name, v in rec["loads"].items():
        print("%s: %d comparisons, %.2f h on one thread, %.2f h on %d workers"
              % (name, v["comparisons"], v["hours_one_thread"], v["hours_all_threads"],
                 rec["all_threads"]["workers"]))
    stop = rec["stop"]
    if stop["stop"]:
        print("STOP: the estimate for %s, %.2f h, exceeds %.0f h"
              % (stop["load"], stop["estimate_hours"], stop["limit_hours"]))
    print(out)
    return 1 if stop["stop"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
