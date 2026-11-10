#!/usr/bin/env python3
"""Print the status of each cell of each declared experiment.

Run it in the container through `make status`. It is the command form of
implementation/library/experiments.py: it imports and calls.

Usage: experiment_status.py
"""
import argparse
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from implementation.library import experiments


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.parse_args(argv)
    for line in experiments.lines(experiments.status(REPO)):
        print(line)


if __name__ == "__main__":
    main()
