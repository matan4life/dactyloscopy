"""The command line of E2, E3 and E4 on fvc2002/DB1_A, the tuned run and the
tolerance area. See `implementation/common/cli.py`."""
from implementation.common import cli
from implementation.studies.e2e3 import e2e3_run, e4, tolerance_area, tuned, tuning


def run_tuning_grid(repo_root, derived_root):
    """Step 0 of experiments/E2E3-DB1A.toml: the extended grid on fvc2002/DB1_B.

    Run it through `make tuning`, after the owner approves the declaration.
    See `implementation/studies/e2e3/tuning.py`. Exit 0; 1 on a stop condition
    or when the result differs from the kept one; 2 on usage.
    """
    outcome, output_dir, record, tracked = tuning.run(repo_root, derived_root)
    result = record["result"]
    chosen = result["chosen"]
    print("chosen: side %s px, sigma1 %s x s_d = %.4f px, sigma2 %s deg, mean hit@20 %.4f"
          % (chosen["square_side_px"], chosen["sigma1_factor"], chosen["sigma1_px"],
             chosen["sigma2_deg"], chosen["hit20_mean_of_extractors"]))
    for edge in chosen["edges"]:
        print("on the %s edge of %s" % (edge["edge"], edge["dimension"]))
    for name, count in result["checks"].items():
        print("check %s: %d" % (name, count))
    return cli.finish((outcome, output_dir, record, tracked), result["stops"])


def run_e4_gate(repo_root, derived_root):
    """Step 0b of experiments/E2E3-DB1A.toml: the E4 search against the E0
    search on fvc2002/DB1_B.

    Run it through `make e4-gate`, after the owner approves the declaration.
    See `implementation/studies/e2e3/e4.py`. Exit 0; 1 on a stop condition or
    when the result differs from the kept one; 2 on usage.
    """
    outcome, output_dir, record, tracked = e4.run_gate(repo_root, derived_root)
    result = record["result"]
    print("searches %d: same transform %d, same match count %d"
          % (result["searches"], result["same_transform"], result["same_n"]))
    return cli.finish((outcome, output_dir, record, tracked), result["stops"])


def run(repo_root, derived_root, subset):
    """Step 1 of experiments/E2E3-DB1A.toml: E2, E3 and E4 on fvc2002/DB1_A.

    <subset> is fvc2002/DB1_A for the run, or fvc2002/DB1_B for the check of
    the code. Run it through `make e2e3` or `make e2e3-check`, after step 0
    and step 0b are committed. See `implementation/studies/e2e3/e2e3_run.py`.
    Exit 0; 1 on a stop condition or when the result differs from the kept
    one; 2 on usage.
    """
    outcome, output_dir, record, tracked = e2e3_run.run(repo_root, derived_root, subset)
    result = record["result"]
    for name, entry in result["predictions"].items():
        print("%s: %s" % (name, "holds" if entry["holds"] else "fails"))
    for entry in record["times"]["payoff"]:
        print("pay-off K, %s, %s: %s" % (entry["filter"], entry["extractor"], entry["K"]))
    return cli.finish((outcome, output_dir, record, tracked), result["stops"])


def run_tuned(repo_root, derived_root, step):
    """experiments/E2E3-DB1A-tuned.toml: step 0 on fvc2002/DB1_B or step 1 on
    fvc2002/DB1_A.

    Run it through `make tuned-step0` or `make tuned-step1`, after the owner
    approves the declaration. See `implementation/studies/e2e3/tuned.py`.
    Exit 0; 1 on a stop condition or when the result differs from the kept
    one; 2 on usage.
    """
    is_step0 = step == "step0"
    run_step = tuned.run_step0 if is_step0 else tuned.run_step1
    outcome, output_dir, record, tracked = run_step(repo_root, derived_root)
    print_step = _print_step0 if is_step0 else _print_step1
    print_step(record["result"], record["times"])
    return cli.finish((outcome, output_dir, record, tracked), record["result"].get("stops", []))


def _print_step0(result, times):
    for method, entry in result["chosen"].items():
        print("%s: %s, mean hit@20 %.4f%s"
              % (method, entry["setting"], entry["hit20_mean_of_extractors"],
                 ", on an edge" if entry["edges"] else ""))
    print("pre-filter: %s" % times["prefilter"])
    print("E4 prediction: %s" % times["e4_prediction"])


def _print_step1(result, times):
    print("P1: %s" % ("holds" if result["predictions"]["P1"]["holds"] else "fails"))
    for name, entry in result["predictions"]["comparisons"].items():
        print("%s: %s" % (name, {True: "holds", False: "fails", None: "no prediction"}[
            entry["holds"]]))
    print("E4: %s" % times["e4_prediction"])


def run_tolerance_area(repo_root, derived_root):
    """The tolerance area on fvc2002/DB1_B: an analysis after the result.

    Run it through `make tolerance-area`. See
    `implementation/studies/e2e3/tolerance_area.py`. Exit 0; 1 when the result
    differs from the kept one; 2 on usage.
    """
    return cli.finish(tolerance_area.run(repo_root, derived_root))


COMMANDS = [
    cli.Command("tuning", run_tuning_grid),
    cli.Command("e4-gate", run_e4_gate),
    cli.Command("run", run, ["subset"]),
    cli.Command("tuned", run_tuned, ["step"], choices={"step": ("step0", "step1")}),
    cli.Command("tolerance-area", run_tolerance_area),
]

if __name__ == "__main__":
    cli.run_command_line(cli.Program(__package__, __doc__, COMMANDS))
