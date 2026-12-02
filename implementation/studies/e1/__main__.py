"""The command line of E1, the known transforms.

Usage: python3 -m implementation.studies.e1 <command> [arguments]

Commands:
  levels  cli/e1_levels.py
  run     cli/e1.py
  real    cli/e1_real.py

Each command is a module of `cli/`; its docstring gives its arguments. The
Makefile runs them. Exit 2 on usage.
"""
import importlib
import sys

COMMANDS = {
    "levels": "e1_levels",
    "run": "e1",
    "real": "e1_real",
}


def main(argv):
    if len(argv) < 2 or argv[1] not in COMMANDS:
        print(__doc__)
        return 2
    cli = importlib.import_module(__package__ + ".cli." + COMMANDS[argv[1]])
    return cli.main(["%s %s" % (argv[0], argv[1])] + argv[2:])


if __name__ == "__main__":
    sys.exit(main(sys.argv))
