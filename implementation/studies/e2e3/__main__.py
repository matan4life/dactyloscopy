"""The command line of E2, E3 and E4 on fvc2002/DB1_A, the tuned run and the
tolerance area. See `implementation/common/cli.py`."""
from implementation.common import cli
from implementation.studies.e2e3 import e2e3_run, e4, tolerance_area, tuned, tuning


def tuning_grid(repo_root, derived_root):
    """Step 0 of experiments/E2E3-DB1A.toml: the extended grid on fvc2002/DB1_B.

    Run it through `make tuning`, after the owner approves the declaration.
    See `implementation/studies/e2e3/tuning.py`. Exit 0; 1 on a stop condition
    or when the result differs from the kept one; 2 on usage.
    """
    outcome, out, rec, tracked = tuning.run(repo_root, derived_root)
    res = rec["result"]
    c = res["chosen"]
    print("chosen: side %s px, sigma1 %s x s_d = %.4f px, sigma2 %s deg, mean hit@20 %.4f"
          % (c["square_side_px"], c["sigma1_factor"], c["sigma1_px"], c["sigma2_deg"],
             c["hit20_mean_of_extractors"]))
    for edge in c["edges"]:
        print("on the %s edge of %s" % (edge["edge"], edge["dimension"]))
    for name, n in res["checks"].items():
        print("check %s: %d" % (name, n))
    return cli.finish(outcome, out, rec, tracked, res["stops"])


def e4_gate(repo_root, derived_root):
    """Step 0b of experiments/E2E3-DB1A.toml: the E4 search against the E0
    search on fvc2002/DB1_B.

    Run it through `make e4-gate`, after the owner approves the declaration.
    See `implementation/studies/e2e3/e4.py`. Exit 0; 1 on a stop condition or
    when the result differs from the kept one; 2 on usage.
    """
    outcome, out, rec, tracked = e4.run_gate(repo_root, derived_root)
    res = rec["result"]
    print("searches %d: same transform %d, same match count %d"
          % (res["searches"], res["same_transform"], res["same_n"]))
    return cli.finish(outcome, out, rec, tracked, res["stops"])


def run(repo_root, derived_root, subset):
    """Step 1 of experiments/E2E3-DB1A.toml: E2, E3 and E4 on fvc2002/DB1_A.

    <subset> is fvc2002/DB1_A for the run, or fvc2002/DB1_B for the check of
    the code. Run it through `make e2e3` or `make e2e3-check`, after step 0
    and step 0b are committed. See `implementation/studies/e2e3/e2e3_run.py`.
    Exit 0; 1 on a stop condition or when the result differs from the kept
    one; 2 on usage.
    """
    outcome, out, rec, tracked = e2e3_run.run(repo_root, derived_root, subset)
    res = rec["result"]
    for name, p in res["predictions"].items():
        print("%s: %s" % (name, "holds" if p["holds"] else "fails"))
    for p in rec["times"]["payoff"]:
        print("pay-off K, %s, %s: %s" % (p["filter"], p["extractor"], p["K"]))
    return cli.finish(outcome, out, rec, tracked, res["stops"])


def tuned_run(repo_root, derived_root, step):
    """experiments/E2E3-DB1A-tuned.toml: step 0 on fvc2002/DB1_B or step 1 on
    fvc2002/DB1_A.

    Run it through `make tuned-step0` or `make tuned-step1`, after the owner
    approves the declaration. See `implementation/studies/e2e3/tuned.py`.
    Exit 0; 1 on a stop condition or when the result differs from the kept
    one; 2 on usage.
    """
    run_step = tuned.run_step0 if step == "step0" else tuned.run_step1
    outcome, out, rec, tracked = run_step(repo_root, derived_root)
    res, times = rec["result"], rec["times"]
    if step == "step0":
        for m, c in res["chosen"].items():
            print("%s: %s, mean hit@20 %.4f%s" % (m, c["setting"], c["hit20_mean_of_extractors"],
                                                  ", on an edge" if c["edges"] else ""))
        print("pre-filter: %s" % times["prefilter"])
        print("E4 prediction: %s" % times["e4_prediction"])
    else:
        print("P1: %s" % ("holds" if res["predictions"]["P1"]["holds"] else "fails"))
        for name, c in res["predictions"]["comparisons"].items():
            print("%s: %s" % (name, {True: "holds", False: "fails", None: "no prediction"}[
                c["holds"]]))
        print("E4: %s" % times["e4_prediction"])
    return cli.finish(outcome, out, rec, tracked, res.get("stops", []))


def tolerance(repo_root, derived_root):
    """The tolerance area on fvc2002/DB1_B: an analysis after the result.

    Run it through `make tolerance-area`. See
    `implementation/studies/e2e3/tolerance_area.py`. Exit 0; 1 when the result
    differs from the kept one; 2 on usage.
    """
    return cli.finish(*tolerance_area.run(repo_root, derived_root))


COMMANDS = [
    cli.Command("tuning", tuning_grid),
    cli.Command("e4-gate", e4_gate),
    cli.Command("run", run, ["subset"]),
    cli.Command("tuned", tuned_run, ["step"], choices={"step": ("step0", "step1")}),
    cli.Command("tolerance-area", tolerance),
]

if __name__ == "__main__":
    cli.main(__package__, __doc__, COMMANDS)
