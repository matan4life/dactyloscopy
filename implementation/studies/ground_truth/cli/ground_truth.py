"""Build the E0 ground truth of one subset.

Usage: python3 -m implementation.studies.ground_truth run <subset>

Run it through `make ground-truth`, after `make extract` for both
extractors. The rules are in `experiments/E0-ground-truth.toml`; the code is
`implementation/studies/ground_truth/ground_truth.py`. The outputs go to
`$LABDATA/derived/recs/gt/<subset>/`. Exit 0 when the result is published or
reproduced and no stop condition holds, 3 when a stop condition holds, 1
when the result differs from the kept one, 2 on usage.
"""
import os
import sys

from implementation.extraction import templates
from implementation.studies.ground_truth import ground_truth as gt


def _line(label, value):
    print("  %-34s %s" % (label, value))


def main(argv):
    if len(argv) != 2:
        print(__doc__)
        return 2
    labdata = os.environ.get("LABDATA")
    if not labdata:
        print("LABDATA is not set.")
        return 2
    res = gt.run(os.getcwd(), argv[1], os.path.join(labdata, "derived"))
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


if __name__ == "__main__":
    sys.exit(main(sys.argv))
