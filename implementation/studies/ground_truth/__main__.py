"""The command line of the E0 ground truth. See
`implementation/common/cli.py`."""
import json

from implementation.common import cli
from implementation.extraction import templates
from implementation.studies.ground_truth import ground_truth
from implementation.studies.ground_truth import gt_audit, gt_diagnose, gt_pilot

SHOWN_DECIMALS = 3
ROUNDED_DECIMALS = 2      # of a distance or a period in a diagnostic line
EXIT_STOP = 3             # a stop condition of the declaration holds


def run(repo_root, derived_root, subset):
    """Build the E0 ground truth of one subset.

    Run it through `make ground-truth`, after `make extract` for both
    extractors. The rules are in `experiments/E0-ground-truth.toml`; the code is
    `implementation/studies/ground_truth/ground_truth.py`. The outputs go to
    `$LABDATA/derived/recs/gt/<subset>/`. Exit 0 when the result is published or
    reproduced and no stop condition holds, 3 when a stop condition holds, 1
    when the result differs from the kept one, 2 on usage.
    """
    built = ground_truth.run(repo_root, subset, derived_root)
    result = built["record"]["result"]
    if result.get("summary"):
        _print_grid(result)
        _print_stability(result)
        _print_summary(result)
    for stop in result["stops"]:
        _print_line("STOP", stop)
    _print_line("provisional", built["record"]["record"]["provisional"])
    print("%s: %s" % (built["outcome"], built["out"]))
    if built["outcome"] not in ("published", "reproduced"):
        return 1
    return EXIT_STOP if result["stops"] else 0


def _print_line(label, value):
    print("  %-34s %s" % (label, value))


def _round(value):
    return None if value is None else round(value, ROUNDED_DECIMALS)


def _print_grid(result):
    """Print the widths, the main run, its tolerance and each run of the grid."""
    widths = result["measuring_pass"]["widths"]
    _print_line("widths (measuring pass)", "position sigma %.3f px; direction sigma %s" % (
        widths["position_sigma_px"], {extractor: round(entry["sigma_deg"], SHOWN_DECIMALS)
                                      for extractor, entry in widths["direction"].items()}))
    _print_line("main run", "k %g, alpha %g" % (result["k"], result["alpha"]))
    _print_line("tolerance",
                {extractor: (round(entry["position_px"], SHOWN_DECIMALS),
                             round(entry["direction_deg"], SHOWN_DECIMALS))
                 for extractor, entry in result["tolerance"].items()})
    for key, grid_run in result["grid"].items():
        _print_line("grid " + key, "k_min %s, provenance %s, flagged %s" % (
            grid_run["k_min"], grid_run["provenance"],
            grid_run["edge_status"].get("flagged", 0)))


def _print_stability(result):
    """Print the stability, the coverage and the main set."""
    stability = result["stability"]
    _print_line("stability", "%d of %d pairs stable; %d of %d impressions stable; "
                "limit %.3f px" % (stability["stable_pairs"], result["pairs"],
                                   stability["stable_impressions"], stability["impressions"],
                                   stability["limit_px"]))
    for name, entry in stability["unstable_impressions"].items():
        _print_line("  unstable impression %s" % name, "%s, %.2f px, runs %s"
                    % (entry["why"], entry["largest_px"], entry["runs"]))
    for entry in stability["unstable_pairs"]:
        _print_line("  unstable pair %s %s" % (entry["a"], entry["b"]), "%.2f px, runs %s"
                    % (entry["largest_px"], entry["runs"]))
    coverage = result["coverage"]
    _print_line("coverage", "%d pairs with a ground truth in every run; %d impressions "
                "on the map in every run" % (
                    coverage["pairs_with_a_ground_truth_in_every_run"],
                    coverage["impressions_on_the_map_in_every_run"]))
    evaluation = result["evaluation"]
    _print_line("main set", "%d pairs %s; tercile bounds %s, sizes %s"
                % (evaluation["main_set"], evaluation["main_set_by_provenance"],
                   evaluation["evidence_tercile_bounds"], evaluation["tercile_sizes"]))


def _print_summary(result):
    """Print the summary of the main run."""
    summary = result["summary"]
    _print_line("k_min (impostor max)", "%s (%s)" % (summary["k_min"], result["impostor_max"]))
    for extractor, entry in result["residuals_report"].items():
        _print_line("residuals up to %g px, %s" % (entry["window_px"], extractor),
                    "%d within, %d beyond the tolerance; median %s px"
                    % (entry["within_tolerance"], entry["beyond_tolerance"],
                       entry["distance_px"].get("median")))
    _print_line("edge status", summary["edge_status"])
    _print_line("provenance", summary["provenance"])
    _print_line("map", "p95 %s px, smaller-overlap half %s px, passes %s"
                % (summary["map"]["p95_all_px"], summary["map"]["p95_smaller_overlap_half_px"],
                   summary["map"]["passes"]))
    _print_line("eligible by the map rule", summary["eligible_by_the_map_rule"])
    _print_true_pairs(summary)


def _print_true_pairs(summary):
    """Print the true pairs, the contamination and the transitivity at delta
    of each extractor."""
    for extractor in templates.EXTRACTORS:
        true_pairs = summary["true_pairs"][extractor]["delta"]["all"]
        _print_line("true pairs at delta, %s" % extractor, "median %s, mean %s"
                    % (true_pairs.get("median"), true_pairs.get("mean")))
        _print_line("contamination at delta, %s" % extractor,
                    summary["contamination"][extractor]["delta"])
        _print_line("transitivity at delta, %s" % extractor,
                    summary["transitivity_at_delta"][extractor])


def audit(repo_root, derived_root, subset):
    """Draw the E0 audit overlays of one subset.

    Run it through `make gt-audit`, after `make ground-truth`. The overlays go
    to `$LABDATA/derived/recs/audit/<subset>/`; see
    `implementation/studies/ground_truth/gt_audit.py`.
    """
    output_dir, drawn = gt_audit.run(repo_root, subset, derived_root)
    for overlay in drawn:
        print("  %-28s %s" % (overlay["reason"], overlay["file"]))
    print("%d overlays: %s" % (len(drawn), output_dir))
    return 0


def diagnose(repo_root, derived_root, subset):
    """Diagnose an E0 run of one subset: unstable pairs, overlays, true pairs
    with the direction check.

    Run it through `make gt-diagnose`, after `make ground-truth`. The outputs go
    to `$LABDATA/derived/recs/diagnose/<subset>/`; see
    `implementation/studies/ground_truth/gt_diagnose.py`. It decides nothing.
    """
    output_dir, record = gt_diagnose.run(repo_root, subset, derived_root)
    _print_unstable(record)
    _print_position_only(record["position_only"])
    _print_image_measures(record)
    _print_versus_attempt_3(record["versus_attempt_3"])
    _print_in_periods(record["unstable_in_periods"])
    _print_selection(record["selection"])
    _print_k_min_spread(record["k_min_spread"])
    print("%d overlays: %s" % (len(record["overlays"]), output_dir))
    return 0


def _print_unstable(record):
    """Print each unstable pair in its two runs."""
    print("unstable pairs: %s" % json.dumps(record["unstable_counts"]))
    for row in record["unstable"]:
        first_run, second_run = list(row["runs"].values())
        print("  %s %s %5.1f px | %s/%s from %s | %s/%s from %s | apart %s px"
              % (row["a"], row["b"], row["largest_px"], first_run["provenance"],
                 first_run["edge_status"], first_run["edge_from"], second_run["provenance"],
                 second_run["edge_status"], second_run["edge_from"],
                 None if second_run.get("extractors_apart_px") is None
                 else round(second_run["extractors_apart_px"], 1)))


def _print_position_only(position_only):
    """Print the true pairs by the rule and by position, at each tau."""
    for extractor, by_key in position_only.items():
        for key, measures in by_key.items():
            print("  %s, tau %s: true median %s by the rule, %s by position; "
                  "contamination by position %s" % (
                      extractor, key, measures["true_pairs_by_the_rule"].get("median"),
                      measures["true_pairs_by_position"].get("median"),
                      None if measures["contamination_share_by_position"] is None
                      else round(measures["contamination_share_by_position"], SHOWN_DECIMALS)))


def _print_image_measures(record):
    """Print the strong alternatives and the image agreement."""
    alternatives = record["alternatives_vs_ridge"]
    print("  flagged outside the main run: %d edges; gap to the nearest disagreeing "
          "strong hypothesis, in ridge periods: %s" % (alternatives["edges"],
                                                       json.dumps(
                                                           alternatives["gap_in_periods_bins"])))
    agreement = record["image_agreement"]
    print("  image agreement, unstable pairs (margin %s): %s"
          % (agreement["margin"], json.dumps(agreement["unstable"]["counts"])))
    ridge_shift = agreement["ridge_shift"]
    print("  ridge shift better than the transform: %d of %d pairs; by provenance %s; "
          "among unstable %d" % (ridge_shift["shift_better"], ridge_shift["pairs_measured"],
                                 json.dumps(ridge_shift["shift_better_by_provenance"]),
                                 ridge_shift["shift_better_among_unstable"]))
    print("  impressions in those pairs: %s" % json.dumps(ridge_shift["shift_better_impressions"]))


def _print_versus_attempt_3(versus):
    """Print the comparison with attempt 3, when there is one."""
    if not versus:
        return
    print("against attempt 3: %d pairs where the image chose the other transform; "
          "this run is near %s" % (versus["pairs"], json.dumps(versus["near"])))
    print("  not near the image's choice, by tercile: %s"
          % json.dumps(versus["not_near_the_image_choice_by_tercile"]))
    for entry in versus["rows"]:
        print("  %s %s  %s  image %s px, attempt-3 main %s px  %s, tercile %s"
              % (entry["a"], entry["b"], entry["near"],
                 _round(entry.get("apart_from_the_image_choice_px")),
                 _round(entry.get("apart_from_the_attempt_3_main_px")),
                 entry["provenance"], entry["tercile"]))


def _print_in_periods(in_periods):
    """Print the unstable pairs and impressions in ridge periods."""
    for key in ("pairs", "impressions"):
        print("unstable %s in ridge periods: %d; %s" % (
            key, in_periods[key]["count"], json.dumps(in_periods[key]["gap_in_periods_bins"])))
    for entry in in_periods["impressions"]["rows"]:
        print("  %s  %s px, period %s px, %s periods" % (
            entry["impression"], _round(entry["gap_px"]), _round(entry["period_px"]),
            _round(entry["gap_in_periods"])))


def _print_selection(selection):
    """Print the selection from all pairs to the main set."""
    print("selection: %d pairs; %d without a ground truth %s; %d with; excluded %s; "
          "main set %d" % (selection["pairs"], selection["without_a_ground_truth"]["count"],
                           json.dumps(selection["without_a_ground_truth"]["by_edge_status"]),
                           selection["with_a_ground_truth"], json.dumps(selection["excluded"]),
                           selection["main_set"]))
    print("  unstable pairs: %d, %d with a ground truth in the main run"
          % (selection["unstable_pairs"]["count"],
             selection["unstable_pairs"]["with_a_ground_truth_in_the_main_run"]))
    for unstable_pair in selection["unstable_pairs"]["rows"]:
        if not unstable_pair["ground_truth_in_the_main_run"]:
            print("  %s %s  %s px, no ground truth in the main run (%s), in %d runs"
                  % (unstable_pair["a"], unstable_pair["b"], _round(unstable_pair["largest_px"]),
                     unstable_pair["edge_status_in_the_main_run"],
                     unstable_pair["runs_with_a_ground_truth"]))


def _print_k_min_spread(spread):
    """Print k_min on the draws of fingers, when the subset has enough."""
    if not spread:
        return
    print("k_min on %d draws of %d of %d fingers (alpha %g): whole subset %s, run %s"
          % (spread["draws"], spread["fingers"], spread["of"], spread["alpha"],
             json.dumps(spread["k_min_of_the_whole_subset"]),
             json.dumps(spread["k_min_of_the_run"])))
    for extractor, histogram in spread["k_min_by_draw"].items():
        print("  %s: %s; central 95%% %s" % (extractor, json.dumps(histogram),
                                             spread["k_min_central_95"][extractor]))


def run_pilot(repo_root, derived_root, subset):
    """Run the E0 image pilot of one subset.

    Run it through `make gt-pilot`, after `make ground-truth`. The record goes
    to `$LABDATA/derived/recs/pilot/<subset>/`; see
    `implementation/studies/ground_truth/gt_pilot.py`. The pilot feeds nothing.
    """
    output_dir, record = gt_pilot.run(repo_root, subset, derived_root)
    result = record["result"]
    print(json.dumps({key: result[key]
                      for key in ("pairs", "pairs_skipped_small_zone", "impostor_pairs",
                                  "ground_truth_above_its_shift", "separation")}, indent=1))
    for extractor, extractor_patches in result["patches"].items():
        print("  patches, %s: %s" % (
            extractor, json.dumps(extractor_patches["separation by second-neighbour distance"])))
    print("  provisional: %s" % record["record"]["provisional"])
    print("written: %s" % output_dir)
    return 0


COMMANDS = [
    cli.Command("run", run, ["subset"]),
    cli.Command("audit", audit, ["subset"]),
    cli.Command("diagnose", diagnose, ["subset"]),
    cli.Command("pilot", run_pilot, ["subset"]),
]

if __name__ == "__main__":
    cli.run_command_line(cli.Program(__package__, __doc__, COMMANDS))
