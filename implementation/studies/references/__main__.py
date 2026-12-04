"""The command line of Briefs RECS-6 and RECS-8, the reference methods. See
`implementation/studies/references/references_run.py`, `references_step1.py`,
`references_mcc.py`, `one_to_many.py` and `implementation/common/cli.py`.

Exit 0; 1 when the result differs from the kept one; 2 on usage.
"""
from implementation.common import cli
from implementation.studies.references import (one_to_many, references_mcc, references_run,
                                               references_step1)


def run_step0(repo_root, derived_root):
    """Step 0 on fvc2002/DB1_B: choose c and m.

    Run it through `make references-step0`.
    """
    return cli.finish(references_run.run_step0(repo_root, derived_root))


def run_step1(repo_root, derived_root, subset):
    """Step 1 of experiments/REFERENCES-DB1A.toml on one subset.

    Run it through `make references-check` (fvc2002/DB1_B) or `make
    references-step1` (fvc2002/DB1_A).
    """
    return cli.finish(references_step1.run(repo_root, derived_root, subset))


def run_mcc(repo_root, derived_root, subset):
    """Brief RECS-8 on one subset: MCC against Jiang-Yau and the descriptor.

    Run it through `make references-mcc-step0` (fvc2002/DB1_B) or `make
    references-mcc-step1` (fvc2002/DB1_A).
    """
    return cli.finish(references_mcc.run(repo_root, derived_root, subset))


def run_mcc_one_to_many(repo_root, derived_root):
    """The break-even share p* of the MCC run on fvc2002/DB1_A in 1:N, after
    the result.

    Run it through `make references-mcc-one-to-many`.
    """
    return cli.finish(one_to_many.run(repo_root, derived_root))


COMMANDS = [
    cli.Command("step0", run_step0),
    cli.Command("step1", run_step1, ["subset"]),
    cli.Command("mcc", run_mcc, ["subset"]),
    cli.Command("mcc-one-to-many", run_mcc_one_to_many),
]

if __name__ == "__main__":
    cli.run_command_line(cli.Program(__package__, __doc__, COMMANDS))
