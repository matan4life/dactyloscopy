"""The command line of the reference methods. See `implementation/common/cli.py`."""
from implementation.common import cli
from implementation.references import references_backends


def compare_backends(repo_root, derived_root, subset):
    """Compare the Rust kernels of the reference methods with their numpy
    references on fvc2002/DB1_B.

    Run it through `make reference-backends`. See
    `implementation/references/references_backends.py`. Exit 0 when every
    output agrees; 1 when one differs; 2 on usage.
    """
    out, record = references_backends.run(repo_root, subset, derived_root)
    print("%d comparisons, %d differ: %s" % (record["comparisons"], record["differ"], out))
    return 1 if record["differ"] else 0


COMMANDS = [cli.Command("backends", compare_backends, ["subset"])]

if __name__ == "__main__":
    cli.run_command_line(cli.Program(__package__, __doc__, COMMANDS))
