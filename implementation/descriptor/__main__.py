"""The command line of the descriptor. See `implementation/common/cli.py`."""
from implementation.common import cli
from implementation.descriptor import descriptor_backends


def compare_backends(repo_root, derived_root, subset):
    """Compare the Rust kernel of the descriptor with its numpy check on every
    comparison of one subset: fvc2002/DB1_B only.

    Run it through `make descriptor-backends`, after `make extract` with both
    extractors. The record goes to
    `$LABDATA/derived/recs/descriptor-backends/<subset>/record.json`; see
    `implementation/descriptor/descriptor_backends.py`. Exit 0 when no
    comparison differs, 1 when one does, 2 on usage.
    """
    out, record = descriptor_backends.run(repo_root, subset, derived_root)
    print("%d comparisons, %d differ: %s" % (record["comparisons"], record["differ"], out))
    return 1 if record["differ"] else 0


COMMANDS = [cli.Command("backends", compare_backends, ["subset"])]

if __name__ == "__main__":
    cli.run_command_line(cli.Program(__package__, __doc__, COMMANDS))
