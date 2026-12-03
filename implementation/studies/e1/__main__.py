"""The command line of E1, the known transforms. See
`implementation/common/cli.py`."""
from implementation.common import cli
from implementation.studies.e1 import e1, e1_levels, e1_real

_HOLDS = {True: "holds", False: "fails", None: "not here"}


def measure_levels(repo_root, derived_root, subset):
    """Step 1 of E1: the perturbation levels from the frozen E0 run of one
    subset, fvc2002/DB1_B only.

    Run it through `make e1-levels`, after `make ground-truth` on the subset.
    The record goes to `$LABDATA/derived/recs/e1-levels/<subset>/record.json`;
    see `implementation/studies/e1/e1_levels.py`. Exit 0, 1 when the result
    differs from the kept one, or 2 on usage.
    """
    outcome, output_dir, record = e1_levels.run(repo_root, subset, derived_root)
    measured_levels = record["levels"]
    print("sigma_pos: %.4f px" % measured_levels["sigma_pos_px"])
    for extractor, value in measured_levels["sigma_dir_deg"].items():
        print("sigma_dir, %s: %.4f deg" % (extractor, value))
    for extractor, value in measured_levels["u"].items():
        print("u, %s: %.4f over %d pairs (%d with an empty zone; %d true pairs outside the zone)"
              % (extractor, value["median"], value["pairs"], value["pairs_with_an_empty_zone"],
                 value["true_pairs_outside_the_zone"]))
    overlap_share = measured_levels["overlap_share"]
    print("overlap share: q50 %.4f, q10 %.4f, %d pairs"
          % (overlap_share["q50"], overlap_share["q10"], overlap_share["pairs"]))
    rotation_abs_deg = measured_levels["rotation_abs_deg"]
    print("rotation, absolute: median %.4f deg, p95 %.4f deg, max %.4f deg, %d pairs"
          % (rotation_abs_deg["median"], rotation_abs_deg["p95"], rotation_abs_deg["max"],
             rotation_abs_deg["pairs"]))
    print("E0 record sha256: %s" % record["e0"]["record_sha256"])
    print("provisional: %s" % record["record"]["provisional"])
    print("%s: %s" % (outcome, output_dir))
    return 1 if outcome == "differs" else 0


def run(repo_root, derived_root, subset):
    """E1, steps 2 to 5: the six variants against known copies, fvc2002/DB1_B
    only.

    Run it through `make e1`, after `make e1-levels` and the approval of
    `experiments/E1-known-transforms.toml`. See
    `implementation/studies/e1/e1.py`. Exit 0; 1 on a stop condition or when
    the result differs from the kept one; 2 on usage.
    """
    outcome, output_dir, record, tracked = e1.run(repo_root, subset, derived_root)
    result = record["result"]
    print("identity gate: %s" % ("holds" if result["identity_gate"]["holds"] else "FAILS"))
    for name, prediction in result["predictions"].items():
        print("%s: %s" % (name, _HOLDS[prediction["holds"]]))
    return cli.finish((outcome, output_dir, record, tracked), result["stops"])


def run_real(repo_root, derived_root, subset):
    """E1, step 6: the six variants on the real pairs of fvc2002/DB1_B, and P7.

    Run it through `make e1-real`, after `make e1`. See
    `implementation/studies/e1/e1_real.py`. Exit 0; 1 on a stop condition or
    when the result differs from the kept one; 2 on usage.
    """
    outcome, output_dir, record, tracked = e1_real.run(repo_root, subset, derived_root)
    result = record["result"]
    for name, gate_cell in result["a3_gate"].items():
        print("A3 gate, %s: median %.3f deg, tolerance %.3f deg, %s"
              % (name, gate_cell["median_deg"], gate_cell["tolerance_deg"],
                 "holds" if gate_cell["holds"] else "FAILS"))
    for cell in result["tables"]:
        hit = cell["main_set"]["hit"]
        print("%s, %s, %s: hit@1 %.3f, hit@20 %.3f, hit@100 %.3f"
              % (cell["region"], cell["angle"], cell["extractor"], hit["1"]["mean"],
                 hit["20"]["mean"], hit["100"]["mean"]))
    print("P7: %s" % ("holds" if result["P7"]["holds"] else "fails"))
    return cli.finish((outcome, output_dir, record, tracked), result["stops"])


COMMANDS = [
    cli.Command("levels", measure_levels, ["subset"]),
    cli.Command("run", run, ["subset"]),
    cli.Command("real", run_real, ["subset"]),
]

if __name__ == "__main__":
    cli.run_command_line(cli.Program(__package__, __doc__, COMMANDS))
