"""The command line of the development of Brief RECS-4 and the descriptor
pilot. See `implementation/common/cli.py`."""
from implementation.common import cli
from implementation.studies.development import descriptor_pilot, development


def run(repo_root, derived_root, subset):
    """Part A of Brief RECS-4 on fvc2002/DB1_B: development, report only.

    Run it through `make development`, after `make e1-real`. See
    `implementation/studies/development/development.py`. Exit 0; 1 on a stop
    condition or when the result differs from the kept one; 2 on usage.
    """
    outcome, out, rec, tracked = development.run(repo_root, subset, derived_root)
    res = rec["result"]
    for sub, v in res["A0"]["e0_outputs"].items():
        print("A0, %s: byte for byte %s over %s" % (sub, v["byte_for_byte"],
                                                    ", ".join(v["same_declaration"])))
    print("A2: chosen k = %d" % res["A2"]["chosen_k"])
    for who, v in res["A4"].items():
        if who != "grid":
            print("A4, %s: published point on the plateau: %s" % (who, v["published_on_plateau"]))
    for name, n in res["checks"].items():
        print("check %s: %d" % (name, n))
    return cli.finish(outcome, out, rec, tracked, res["stops"])


def pilot(repo_root, derived_root, subset):
    """The speed pilot of the descriptor on one subset: fvc2002/DB1_B only.

    Run it through `make descriptor-pilot`, after `make extract` with both
    extractors, on a machine that runs nothing else. The record goes to
    `$LABDATA/derived/recs/descriptor-pilot/<subset>/record.json`; see
    `implementation/studies/development/descriptor_pilot.py`. Exit 0, or 1
    when the estimate for fvc2002/DB1_A exceeds the limit of the brief, or 2
    on usage.
    """
    out, rec = descriptor_pilot.run(repo_root, subset, derived_root)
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


COMMANDS = [
    cli.Command("run", run, ["subset"]),
    cli.Command("descriptor-pilot", pilot, ["subset"]),
]

if __name__ == "__main__":
    cli.main(__package__, __doc__, COMMANDS)
