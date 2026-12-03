"""The command line of the E0 ground truth. See
`implementation/common/cli.py`."""
import json

from implementation.common import cli
from implementation.extraction import templates
from implementation.studies.ground_truth import ground_truth as gt
from implementation.studies.ground_truth import gt_audit, gt_diagnose, gt_pilot


def _line(label, value):
    print("  %-34s %s" % (label, value))


def _round(x):
    return None if x is None else round(x, 2)


def run(repo_root, derived_root, subset):
    """Build the E0 ground truth of one subset.

    Run it through `make ground-truth`, after `make extract` for both
    extractors. The rules are in `experiments/E0-ground-truth.toml`; the code is
    `implementation/studies/ground_truth/ground_truth.py`. The outputs go to
    `$LABDATA/derived/recs/gt/<subset>/`. Exit 0 when the result is published or
    reproduced and no stop condition holds, 3 when a stop condition holds, 1
    when the result differs from the kept one, 2 on usage.
    """
    res = gt.run(repo_root, subset, derived_root)
    r = res["record"]["result"]
    if r.get("summary"):
        s = r["summary"]
        w = r["measuring_pass"]["widths"]
        _line("widths (measuring pass)", "position sigma %.3f px; direction sigma %s"
              % (w["position_sigma_px"], {e: round(v["sigma_deg"], 3)
                                          for e, v in w["direction"].items()}))
        _line("main run", "k %g, alpha %g" % (r["k"], r["alpha"]))
        _line("tolerance", {e: (round(v["position_px"], 3), round(v["direction_deg"], 3))
                            for e, v in r["tolerance"].items()})
        for key, g in r["grid"].items():
            _line("grid " + key, "k_min %s, provenance %s, flagged %s"
                  % (g["k_min"], g["provenance"], g["edge_status"].get("flagged", 0)))
        st = r["stability"]
        _line("stability", "%d of %d pairs stable; %d of %d impressions stable; "
              "limit %.3f px" % (st["stable_pairs"], r["pairs"],
                                 st["stable_impressions"], st["impressions"],
                                 st["limit_px"]))
        for n, v in st["unstable_impressions"].items():
            _line("  unstable impression %s" % n, "%s, %.2f px, runs %s"
                  % (v["why"], v["largest_px"], v["runs"]))
        for v in st["unstable_pairs"]:
            _line("  unstable pair %s %s" % (v["a"], v["b"]), "%.2f px, runs %s"
                  % (v["largest_px"], v["runs"]))
        cov = r["coverage"]
        _line("coverage", "%d pairs with a ground truth in every run; %d impressions "
              "on the map in every run" % (cov["pairs_with_a_ground_truth_in_every_run"],
                                           cov["impressions_on_the_map_in_every_run"]))
        ev = r["evaluation"]
        _line("main set", "%d pairs %s; tercile bounds %s, sizes %s"
              % (ev["main_set"], ev["main_set_by_provenance"],
                 ev["evidence_tercile_bounds"], ev["tercile_sizes"]))
        _line("k_min (impostor max)", "%s (%s)" % (s["k_min"], r["impostor_max"]))
        for e, v in r["residuals_report"].items():
            _line("residuals up to %g px, %s" % (v["window_px"], e),
                  "%d within, %d beyond the tolerance; median %s px"
                  % (v["within_tolerance"], v["beyond_tolerance"],
                     v["distance_px"].get("median")))
        _line("edge status", s["edge_status"])
        _line("provenance", s["provenance"])
        _line("map", "p95 %s px, smaller-overlap half %s px, passes %s"
              % (s["map"]["p95_all_px"], s["map"]["p95_smaller_overlap_half_px"],
                 s["map"]["passes"]))
        _line("eligible by the map rule", s["eligible_by_the_map_rule"])
        for e in templates.EXTRACTORS:
            tp = s["true_pairs"][e]["delta"]["all"]
            _line("true pairs at delta, %s" % e, "median %s, mean %s"
                  % (tp.get("median"), tp.get("mean")))
            _line("contamination at delta, %s" % e, s["contamination"][e]["delta"])
            _line("transitivity at delta, %s" % e, s["transitivity_at_delta"][e])
    for stop in r["stops"]:
        _line("STOP", stop)
    _line("provisional", res["record"]["record"]["provisional"])
    print("%s: %s" % (res["outcome"], res["out"]))
    if res["outcome"] not in ("published", "reproduced"):
        return 1
    return 3 if r["stops"] else 0


def audit(repo_root, derived_root, subset):
    """Draw the E0 audit overlays of one subset.

    Run it through `make gt-audit`, after `make ground-truth`. The overlays go
    to `$LABDATA/derived/recs/audit/<subset>/`; see
    `implementation/studies/ground_truth/gt_audit.py`.
    """
    out, drawn = gt_audit.run(repo_root, subset, derived_root)
    for d in drawn:
        print("  %-28s %s" % (d["reason"], d["file"]))
    print("%d overlays: %s" % (len(drawn), out))
    return 0


def diagnose(repo_root, derived_root, subset):
    """Diagnose an E0 run of one subset: unstable pairs, overlays, true pairs
    with the direction check.

    Run it through `make gt-diagnose`, after `make ground-truth`. The outputs go
    to `$LABDATA/derived/recs/diagnose/<subset>/`; see
    `implementation/studies/ground_truth/gt_diagnose.py`. It decides nothing.
    """
    out, rec = gt_diagnose.run(repo_root, subset, derived_root)
    print("unstable pairs: %s" % json.dumps(rec["unstable_counts"]))
    for row in rec["unstable"]:
        m, o = list(row["runs"].values())
        print("  %s %s %5.1f px | %s/%s from %s | %s/%s from %s | apart %s px"
              % (row["a"], row["b"], row["largest_px"], m["provenance"], m["edge_status"],
                 m["edge_from"], o["provenance"], o["edge_status"], o["edge_from"],
                 None if o.get("extractors_apart_px") is None
                 else round(o["extractors_apart_px"], 1)))
    for e, v in rec["position_only"].items():
        for key, x in v.items():
            print("  %s, tau %s: true median %s by the rule, %s by position; "
                  "contamination by position %s" % (
                      e, key, x["true_pairs_by_the_rule"].get("median"),
                      x["true_pairs_by_position"].get("median"),
                      None if x["contamination_share_by_position"] is None
                      else round(x["contamination_share_by_position"], 3)))
    av = rec["alternatives_vs_ridge"]
    print("  flagged outside the main run: %d edges; gap to the nearest disagreeing "
          "strong hypothesis, in ridge periods: %s" % (av["edges"],
                                                       json.dumps(av["gap_in_periods_bins"])))
    ia = rec["image_agreement"]
    print("  image agreement, unstable pairs (margin %s): %s"
          % (ia["margin"], json.dumps(ia["unstable"]["counts"])))
    rs = ia["ridge_shift"]
    print("  ridge shift better than the transform: %d of %d pairs; by provenance %s; "
          "among unstable %d" % (rs["shift_better"], rs["pairs_measured"],
                                 json.dumps(rs["shift_better_by_provenance"]),
                                 rs["shift_better_among_unstable"]))
    print("  impressions in those pairs: %s" % json.dumps(rs["shift_better_impressions"]))
    va = rec["versus_attempt_3"]
    if va:
        print("against attempt 3: %d pairs where the image chose the other transform; "
              "this run is near %s" % (va["pairs"], json.dumps(va["near"])))
        print("  not near the image's choice, by tercile: %s"
              % json.dumps(va["not_near_the_image_choice_by_tercile"]))
        for r in va["rows"]:
            print("  %s %s  %s  image %s px, attempt-3 main %s px  %s, tercile %s"
                  % (r["a"], r["b"], r["near"],
                     _round(r.get("apart_from_the_image_choice_px")),
                     _round(r.get("apart_from_the_attempt_3_main_px")),
                     r["provenance"], r["tercile"]))
    up = rec["unstable_in_periods"]
    for key in ("pairs", "impressions"):
        print("unstable %s in ridge periods: %d; %s" % (key, up[key]["count"],
                                                       json.dumps(up[key]["gap_in_periods_bins"])))
    for r in up["impressions"]["rows"]:
        print("  %s  %s px, period %s px, %s periods" % (
            r["impression"], _round(r["gap_px"]), _round(r["period_px"]),
            _round(r["gap_in_periods"])))
    sel = rec["selection"]
    print("selection: %d pairs; %d without a ground truth %s; %d with; excluded %s; "
          "main set %d" % (sel["pairs"], sel["without_a_ground_truth"]["count"],
                           json.dumps(sel["without_a_ground_truth"]["by_edge_status"]),
                           sel["with_a_ground_truth"], json.dumps(sel["excluded"]),
                           sel["main_set"]))
    print("  unstable pairs: %d, %d with a ground truth in the main run"
          % (sel["unstable_pairs"]["count"],
             sel["unstable_pairs"]["with_a_ground_truth_in_the_main_run"]))
    for u in sel["unstable_pairs"]["rows"]:
        if not u["ground_truth_in_the_main_run"]:
            print("  %s %s  %s px, no ground truth in the main run (%s), in %d runs"
                  % (u["a"], u["b"], _round(u["largest_px"]),
                     u["edge_status_in_the_main_run"], u["runs_with_a_ground_truth"]))
    ks = rec["k_min_spread"]
    if ks:
        print("k_min on %d draws of %d of %d fingers (alpha %g): whole subset %s, run %s"
              % (ks["draws"], ks["fingers"], ks["of"], ks["alpha"],
                 json.dumps(ks["k_min_of_the_whole_subset"]),
                 json.dumps(ks["k_min_of_the_run"])))
        for e, h in ks["k_min_by_draw"].items():
            print("  %s: %s; central 95%% %s" % (e, json.dumps(h),
                                                 ks["k_min_central_95"][e]))
    print("%d overlays: %s" % (len(rec["overlays"]), out))
    return 0


def pilot(repo_root, derived_root, subset):
    """Run the E0 image pilot of one subset.

    Run it through `make gt-pilot`, after `make ground-truth`. The record goes
    to `$LABDATA/derived/recs/pilot/<subset>/`; see
    `implementation/studies/ground_truth/gt_pilot.py`. The pilot feeds nothing.
    """
    out, record = gt_pilot.run(repo_root, subset, derived_root)
    r = record["result"]
    print(json.dumps({k: r[k] for k in ("pairs", "pairs_skipped_small_zone",
                                        "impostor_pairs", "ground_truth_above_its_shift",
                                        "separation")}, indent=1))
    for e, v in r["patches"].items():
        print("  patches, %s: %s" % (e, json.dumps(v["separation by second-neighbour distance"])))
    print("  provisional: %s" % record["record"]["provisional"])
    print("written: %s" % out)
    return 0


COMMANDS = [
    cli.Command("run", run, ["subset"]),
    cli.Command("audit", audit, ["subset"]),
    cli.Command("diagnose", diagnose, ["subset"]),
    cli.Command("pilot", pilot, ["subset"]),
]

if __name__ == "__main__":
    cli.main(__package__, __doc__, COMMANDS)
