"""The command line of the extraction of the minutiae.

Usage: python3 -m implementation.extraction <command> [arguments]

Commands:
  extract  cli/extract.py
  compare  cli/compare_extractors.py

Each command is a module of `cli/`; its docstring gives its arguments. The
Makefile runs them. Exit 2 on usage.
"""
import importlib
import sys

COMMANDS = {
    "extract": "extract",
    "compare": "compare_extractors",
}


def main(argv):
    if len(argv) < 2 or argv[1] not in COMMANDS:
        print(__doc__)
        return 2
    cli = importlib.import_module(__package__ + ".cli." + COMMANDS[argv[1]])
    return cli.main(["%s %s" % (argv[0], argv[1])] + argv[2:])


if __name__ == "__main__":
    sys.exit(main(sys.argv))
