"""The command line of the cascade. See `implementation/common/cli.py`."""
from implementation.common import cli
from implementation.studies.cascade import cascade


def run(repo_root, derived_root, subset):
    """The cascade of experiments/CASCADE-DB1A.toml on one subset.

    Run it through `make cascade` (fvc2002/DB1_A) or `make cascade-check`
    (fvc2002/DB1_B). See `implementation/studies/cascade/cascade.py`. Exit 0;
    1 when the result differs from the kept one; 2 on usage.
    """
    return cli.finish(cascade.run(repo_root, derived_root, subset))


COMMANDS = [cli.Command("run", run, ["subset"])]

if __name__ == "__main__":
    cli.run_command_line(cli.Program(__package__, __doc__, COMMANDS))
