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


def terms(repo_root, derived_root, subset):
    """Part 1: the drift terms of one subset."""
    return cli.finish(*drift.run_terms(repo_root, derived_root, subset))


def controlled(repo_root, derived_root):
    """Part 2: the controlled displacement of the centre on fvc2002/DB1_B."""
    return cli.finish(*drift.run_controlled(repo_root, derived_root))


def controlled_ext(repo_root, derived_root):
    """Part 2 again, with the extended recording."""
    return cli.finish(*drift.run_controlled(repo_root, derived_root, extended_recording=True))


def extracts(repo_root, derived_root):
    """Two extracts from the recorded runs on fvc2002/DB1_B."""
    return cli.finish(*drift_extracts.run(repo_root, derived_root))


def collapse(repo_root, derived_root):
    """The collapse check of link 3 of the drift theory."""
    return cli.finish(*drift_collapse.run(repo_root, derived_root))


def decompose(repo_root, derived_root):
    """The decomposition of the model of link 3 into its two halves."""
    return cli.finish(*drift_decompose.run(repo_root, derived_root))


def step1(repo_root, derived_root):
    """Step 1 of Brief RECS-7B on fvc2002/DB1_B."""
    return cli.finish(*drift_step1.run(repo_root, derived_root))


def checks(repo_root, derived_root):
    """The two mechanical checks of Brief RECS-7B."""
    return cli.finish(*drift_checks.run(repo_root, derived_root))


def part2(repo_root, derived_root, subset):
    """The declared Part 2 of one subset, with the record of Step 1d."""
    return cli.finish(*drift.run_controlled(repo_root, derived_root, subset_id=subset,
                                            step1d=True))


def verdicts(repo_root, derived_root, subset):
    """The verdicts of experiments/RECS7-part2-DB1A.toml on one subset."""
    return cli.finish(*drift_verdicts.run(repo_root, derived_root, subset))


COMMANDS = [
    cli.Command("terms", terms, ["subset"]),
    cli.Command("controlled", controlled),
    cli.Command("extracts", extracts),
    cli.Command("collapse", collapse),
    cli.Command("decompose", decompose),
    cli.Command("controlled-ext", controlled_ext),
    cli.Command("step1", step1),
    cli.Command("checks", checks),
    cli.Command("part2", part2, ["subset"]),
    cli.Command("verdicts", verdicts, ["subset"]),
]

if __name__ == "__main__":
    cli.main(__package__, __doc__, COMMANDS)
