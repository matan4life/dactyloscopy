"""The command line of Brief RECS-7 and RECS-7B, the drift of the centroid.
See `implementation/studies/drift/drift.py` and the drift_* modules beside
it, and `implementation/common/cli.py`.

Run each command through the make target of the same name, for example
`make drift-terms SUBSET=...`. Exit 0; 1 when the result differs from the
kept one; 2 on usage.
"""
from implementation.common import cli
from implementation.studies.drift import (drift, drift_checks, drift_collapse, drift_decompose,
                                          drift_extracts, drift_step1, drift_verdicts)


def run_terms(repo_root, derived_root, subset):
    """Part 1: the drift terms of one subset."""
    return cli.finish(drift.run_terms(repo_root, derived_root, subset))


def run_controlled(repo_root, derived_root):
    """Part 2: the controlled displacement of the centre on fvc2002/DB1_B."""
    return cli.finish(drift.run_controlled(repo_root, derived_root))


def run_controlled_extended(repo_root, derived_root):
    """Part 2 again, with the extended recording."""
    return cli.finish(drift.run_controlled_extended(repo_root, derived_root))


def run_extracts(repo_root, derived_root):
    """Two extracts from the recorded runs on fvc2002/DB1_B."""
    return cli.finish(drift_extracts.run(repo_root, derived_root))


def run_collapse(repo_root, derived_root):
    """The collapse check of link 3 of the drift theory."""
    return cli.finish(drift_collapse.run(repo_root, derived_root))


def decompose(repo_root, derived_root):
    """The decomposition of the model of link 3 into its two halves."""
    return cli.finish(drift_decompose.run(repo_root, derived_root))


def run_step1(repo_root, derived_root):
    """Step 1 of Brief RECS-7B on fvc2002/DB1_B."""
    return cli.finish(drift_step1.run(repo_root, derived_root))


def run_checks(repo_root, derived_root):
    """The two mechanical checks of Brief RECS-7B."""
    return cli.finish(drift_checks.run(repo_root, derived_root))


def run_part2(repo_root, derived_root, subset):
    """The declared Part 2 of one subset, with the record of Step 1d."""
    return cli.finish(drift.run_part2(repo_root, derived_root, subset))


def run_verdicts(repo_root, derived_root, subset):
    """The verdicts of experiments/RECS7-part2-DB1A.toml on one subset."""
    return cli.finish(drift_verdicts.run(repo_root, derived_root, subset))


COMMANDS = [
    cli.Command("terms", run_terms, ["subset"]),
    cli.Command("controlled", run_controlled),
    cli.Command("extracts", run_extracts),
    cli.Command("collapse", run_collapse),
    cli.Command("decompose", decompose),
    cli.Command("controlled-ext", run_controlled_extended),
    cli.Command("step1", run_step1),
    cli.Command("checks", run_checks),
    cli.Command("part2", run_part2, ["subset"]),
    cli.Command("verdicts", run_verdicts, ["subset"]),
]

if __name__ == "__main__":
    cli.run_command_line(cli.Program(__package__, __doc__, COMMANDS))
