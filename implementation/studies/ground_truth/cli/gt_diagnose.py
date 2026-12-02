"""Diagnose an E0 run of one subset: unstable pairs, overlays, true pairs
with the direction check.

Usage: python3 -m implementation.studies.ground_truth diagnose <subset>

Run it through `make gt-diagnose`, after `make ground-truth`. The outputs go
to `$LABDATA/derived/recs/diagnose/<subset>/`; see
`implementation/studies/ground_truth/gt_diagnose.py`. It decides nothing.
"""
import json
import os
import sys

from implementation.studies.ground_truth import gt_diagnose


def _round(x):
    return None if x is None else round(x, 2)


def main(argv):
    if len(argv) != 2:
        print(__doc__)
        return 2
    labdata = os.environ.get("LABDATA")
    if not labdata:
        print("LABDATA is not set.")
        return 2
    out, rec = gt_diagnose.run(os.getcwd(), argv[1], os.path.join(labdata, "derived"))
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


if __name__ == "__main__":
    sys.exit(main(sys.argv))
