"""The command line of the extraction of the minutiae. See
`implementation/common/cli.py`."""
from implementation.common import cli
from implementation.extraction import cross_extractor, extraction

DIFFERENCES_SHOWN = 10    # the differences from the reference run that are printed


def extract(repo_root, derived_root, subset, extractor):
    """Extract the minutiae of one subset with one extractor and keep them.

    Run it through `make extract`. The templates go to
    `$LABDATA/derived/minutiae/<subset>_<extractor>/`; see
    `implementation/extraction/extraction.py`. Exit 0 when the templates are
    published or reproduced byte for byte, 1 when a gate fails, 2 on usage.
    """
    extracted = extraction.run(repo_root, derived_root, extraction.TemplateSet(subset, extractor))
    record = extracted["record"]
    print("  %d images, %d minutiae, %d refused"
          % (record["counts"]["images"], record["counts"]["minutiae_total"],
             record["counts"]["refused"]))
    _print_reference(record["reference"])
    print("  provisional: %s" % record["record"]["provisional"])
    print("%s: %s" % (extracted["outcome"], extracted["out"]))
    return 0 if extracted["outcome"] in ("published", "reproduced") else 1


def _print_reference(reference_run):
    """Print how the counts compare with those of the reference run."""
    if reference_run is None:
        print("  no reference run under runs/: counts not checked")
        return
    if reference_run["counts_equal"]:
        print("  every count equals %s" % reference_run["run"])
        return
    print("  %d differences from %s, the first:"
          % (len(reference_run["differences"]), reference_run["run"]))
    for line in reference_run["differences"][:DIFFERENCES_SHOWN]:
        print("    " + line)


def compare(repo_root, derived_root, subset):
    """Compare the kept templates of mindtct and iso-extract on one subset.

    Run it through `make compare-extractors`, after `make extract` for both
    extractors. The record goes to `$LABDATA/derived/checks/`; see
    `implementation/extraction/cross_extractor.py`. Exit 0 when the gate
    passes and the record is published or reproduced, 1 otherwise, 2 on
    usage.
    """
    compared = cross_extractor.run(repo_root, subset, derived_root)
    result = compared["record"]["result"]
    median_nearest_px = result["median_nearest_px"]
    print("%s: %d images, minutiae %s" % (subset, result["images"], result["minutiae"]))
    print("  median nearest distance per image, px: smallest %s, median %s, "
          "largest %s" % (median_nearest_px["smallest"], median_nearest_px["median_over_images"],
                          median_nearest_px["largest"]))
    print("  gate (%s): %s" % (result["gate"]["rule"],
                               "passed" if result["gate"]["passed"] else "FAILED"))
    print("  mutual pairs by radius, px: %s" % result["mutual_pairs_by_radius_px"])
    _print_angle_differences(result)
    print("  provisional: %s" % compared["record"]["record"]["provisional"])
    print("%s: %s" % (compared["outcome"], compared["path"]))
    has_passed = result["gate"]["passed"] and compared["outcome"] in ("published", "reproduced")
    return 0 if has_passed else 1


def _print_angle_differences(result):
    """Print the statistics of the angle differences by type group, with the
    `.xyt` angle and with the exact angle."""
    for key in ("angle_difference", "angle_difference_exact_iso"):
        print("  %s at %d px:" % (key.replace("_", " "), cross_extractor.ANGLE_RADIUS_PX))
        for group, statistics in result[key].items():
            print("    %-24s %s" % (group, statistics))


COMMANDS = [
    cli.Command("extract", extract, ["subset", "extractor"]),
    cli.Command("compare", compare, ["subset"]),
]

if __name__ == "__main__":
    cli.run_command_line(cli.Program(__package__, __doc__, COMMANDS))
