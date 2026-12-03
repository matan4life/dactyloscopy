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
    outcome, output_dir, record, tracked = development.run(repo_root, subset, derived_root)
    result = record["result"]
    for subset_id, entry in result["A0"]["e0_outputs"].items():
        print("A0, %s: byte for byte %s over %s" % (subset_id, entry["byte_for_byte"],
                                                    ", ".join(entry["same_declaration"])))
    print("A2: chosen k = %d" % result["A2"]["chosen_k"])
    for who, entry in result["A4"].items():
        if who != "grid":
            print("A4, %s: published point on the plateau: %s"
                  % (who, entry["published_on_plateau"]))
    for name, count in result["checks"].items():
        print("check %s: %d" % (name, count))
    return cli.finish((outcome, output_dir, record, tracked), result["stops"])


def run_pilot(repo_root, derived_root, subset):
    """The speed pilot of the descriptor on one subset: fvc2002/DB1_B only.

    Run it through `make descriptor-pilot`, after `make extract` with both
    extractors, on a machine that runs nothing else. The record goes to
    `$LABDATA/derived/recs/descriptor-pilot/<subset>/record.json`; see
    `implementation/studies/development/descriptor_pilot.py`. Exit 0, or 1
    when the estimate for fvc2002/DB1_A exceeds the limit of the brief, or 2
    on usage.
    """
    output_dir, record = descriptor_pilot.run(repo_root, subset, derived_root)
    for name, entry in record["summary"].items():
        seconds = entry["seconds"]
        print("%s: %.4f s median (%.4f to %.4f), %d anchor pairs median"
              % (name, seconds["median"], seconds["p25"], seconds["p75"],
                 entry["anchor_pairs"]["median"]))
    for name, entry in record["loads"].items():
        print("%s: %d comparisons, %.2f h on one thread, %.2f h on %d workers"
              % (name, entry["comparisons"], entry["hours_one_thread"], entry["hours_all_threads"],
                 record["all_threads"]["workers"]))
    stop = record["stop"]
    if stop["stop"]:
        print("STOP: the estimate for %s, %.2f h, exceeds %.0f h"
              % (stop["load"], stop["estimate_hours"], stop["limit_hours"]))
    print(output_dir)
    return 1 if stop["stop"] else 0


COMMANDS = [
    cli.Command("run", run, ["subset"]),
    cli.Command("descriptor-pilot", run_pilot, ["subset"]),
]

if __name__ == "__main__":
    cli.run_command_line(cli.Program(__package__, __doc__, COMMANDS))
