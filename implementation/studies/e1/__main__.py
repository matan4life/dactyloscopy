"""The command line of E1, the known transforms. See
`implementation/common/cli.py`."""
from implementation.common import cli
from implementation.studies.e1 import e1, e1_levels, e1_real

_HOLDS = {True: "holds", False: "fails", None: "not here"}


def levels(repo_root, derived_root, subset):
    """Step 1 of E1: the perturbation levels from the frozen E0 run of one
    subset, fvc2002/DB1_B only.

    Run it through `make e1-levels`, after `make ground-truth` on the subset.
    The record goes to `$LABDATA/derived/recs/e1-levels/<subset>/record.json`;
    see `implementation/studies/e1/e1_levels.py`. Exit 0, 1 when the result
    differs from the kept one, or 2 on usage.
    """
    outcome, out, rec = e1_levels.run(repo_root, subset, derived_root)
    lev = rec["levels"]
    print("sigma_pos: %.4f px" % lev["sigma_pos_px"])
    for e, v in lev["sigma_dir_deg"].items():
        print("sigma_dir, %s: %.4f deg" % (e, v))
    for e, v in lev["u"].items():
        print("u, %s: %.4f over %d pairs (%d with an empty zone; %d true pairs outside the zone)"
              % (e, v["median"], v["pairs"], v["pairs_with_an_empty_zone"],
                 v["true_pairs_outside_the_zone"]))
    s = lev["overlap_share"]
    print("overlap share: q50 %.4f, q10 %.4f, %d pairs" % (s["q50"], s["q10"], s["pairs"]))
    r = lev["rotation_abs_deg"]
    print("rotation, absolute: median %.4f deg, p95 %.4f deg, max %.4f deg, %d pairs"
          % (r["median"], r["p95"], r["max"], r["pairs"]))
    print("E0 record sha256: %s" % rec["e0"]["record_sha256"])
    print("provisional: %s" % rec["record"]["provisional"])
    print("%s: %s" % (outcome, out))
    return 1 if outcome == "differs" else 0


def run(repo_root, derived_root, subset):
    """E1, steps 2 to 5: the six variants against known copies, fvc2002/DB1_B
    only.

    Run it through `make e1`, after `make e1-levels` and the approval of
    `experiments/E1-known-transforms.toml`. See
    `implementation/studies/e1/e1.py`. Exit 0; 1 on a stop condition or when
    the result differs from the kept one; 2 on usage.
    """
    outcome, out, rec, tracked = e1.run(repo_root, subset, derived_root)
    res = rec["result"]
    print("identity gate: %s" % ("holds" if res["identity_gate"]["holds"] else "FAILS"))
    for name, p in res["predictions"].items():
        print("%s: %s" % (name, _HOLDS[p["holds"]]))
    return cli.finish(outcome, out, rec, tracked, res["stops"])


def real(repo_root, derived_root, subset):
    """E1, step 6: the six variants on the real pairs of fvc2002/DB1_B, and P7.

    Run it through `make e1-real`, after `make e1`. See
    `implementation/studies/e1/e1_real.py`. Exit 0; 1 on a stop condition or
    when the result differs from the kept one; 2 on usage.
    """
    outcome, out, rec, tracked = e1_real.run(repo_root, subset, derived_root)
    res = rec["result"]
    for name, g in res["a3_gate"].items():
        print("A3 gate, %s: median %.3f deg, tolerance %.3f deg, %s"
              % (name, g["median_deg"], g["tolerance_deg"], "holds" if g["holds"] else "FAILS"))
    for c in res["tables"]:
        h = c["main_set"]["hit"]
        print("%s, %s, %s: hit@1 %.3f, hit@20 %.3f, hit@100 %.3f"
              % (c["region"], c["angle"], c["extractor"], h["1"]["mean"], h["20"]["mean"],
                 h["100"]["mean"]))
    print("P7: %s" % ("holds" if res["P7"]["holds"] else "fails"))
    return cli.finish(outcome, out, rec, tracked, res["stops"])


COMMANDS = [
    cli.Command("levels", levels, ["subset"]),
    cli.Command("run", run, ["subset"]),
    cli.Command("real", real, ["subset"]),
]

if __name__ == "__main__":
    cli.main(__package__, __doc__, COMMANDS)
