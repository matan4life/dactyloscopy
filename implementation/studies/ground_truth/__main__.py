"""The command line of the E0 ground truth.

Usage: python3 -m implementation.studies.ground_truth <command> [arguments]

Commands:
  run       cli/ground_truth.py
  audit     cli/gt_audit.py
  diagnose  cli/gt_diagnose.py
  pilot     cli/gt_pilot.py

Each command is a module of `cli/`; its docstring gives its arguments. The
Makefile runs them. Exit 2 on usage.
"""
import importlib
import sys

COMMANDS = {
    "run": "ground_truth",
    "audit": "gt_audit",
    "diagnose": "gt_diagnose",
    "pilot": "gt_pilot",
}


def main(argv):
    if len(argv) < 2 or argv[1] not in COMMANDS:
        print(__doc__)
        return 2
    cli = importlib.import_module(__package__ + ".cli." + COMMANDS[argv[1]])
    return cli.main(["%s %s" % (argv[0], argv[1])] + argv[2:])


if __name__ == "__main__":
    sys.exit(main(sys.argv))
