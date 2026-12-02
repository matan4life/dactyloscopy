"""The command line of E2, E3 and E4 on fvc2002/DB1_A, the tuned run and the tolerance area.

Usage: python3 -m implementation.studies.e2e3 <command> [arguments]

Commands:
  tuning          cli/tuning.py
  e4-gate         cli/e4_gate.py
  run             cli/e2e3.py
  tuned           cli/tuned.py
  tolerance-area  cli/tolerance_area.py

Each command is a module of `cli/`; its docstring gives its arguments. The
Makefile runs them. Exit 2 on usage.
"""
import importlib
import sys

COMMANDS = {
    "tuning": "tuning",
    "e4-gate": "e4_gate",
    "run": "e2e3",
    "tuned": "tuned",
    "tolerance-area": "tolerance_area",
}


def main(argv):
    if len(argv) < 2 or argv[1] not in COMMANDS:
        print(__doc__)
        return 2
    cli = importlib.import_module(__package__ + ".cli." + COMMANDS[argv[1]])
    return cli.main(["%s %s" % (argv[0], argv[1])] + argv[2:])


if __name__ == "__main__":
    sys.exit(main(sys.argv))
