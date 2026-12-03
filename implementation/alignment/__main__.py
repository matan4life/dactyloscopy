"""The command line of the alignment. See `implementation/common/cli.py`."""
from implementation.alignment import gt_backends
from implementation.common import cli


def compare_backends(repo_root, derived_root, subset):
    """Compare the two implementations of the E0 search on every search of the
    published ground-truth run of one subset.

    Run it through `make gt-backends`, after `make ground-truth`. The record
    goes to `$LABDATA/derived/recs/backends/<subset>/record.json`; see
    `implementation/alignment/gt_backends.py`. Exit 0 when no search differs,
    1 when one does, 2 on usage.
    """
    output_dir, record = gt_backends.run(repo_root, subset, derived_root)
    print("%d searches, %d differ: %s" % (record["searches"], record["differ"], output_dir))
    return 1 if record["differ"] else 0


COMMANDS = [cli.Command("backends", compare_backends, ["subset"])]

if __name__ == "__main__":
    cli.run_command_line(cli.Program(__package__, __doc__, COMMANDS))
