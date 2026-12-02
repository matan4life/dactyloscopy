"""The declaration of `experiments/E2E3-DB1A.toml` and the square side of
its steps. `common/declarations.py` reads the declaration;
`templates.load_subset` loads the inputs of a subset.
"""
import math


DECLARATION = "experiments/E2E3-DB1A.toml"


def side_value(side):
    """The square side for the kernel: "all" is the limit of the side, a
    region that holds every minutia."""
    return math.inf if side == "all" else float(side)
