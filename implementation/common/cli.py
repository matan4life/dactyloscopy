"""The command line of a slice.

A slice runs as `python3 -m implementation.<slice> <command> [arguments]`.
Its `__main__.py` lists its commands and calls `main`. This module parses
the command line, reads $LABDATA, starts the progress log and prints the end
of a run.

The progress log goes to stderr. Each line starts with the seconds since the
command started. The log is not a record: a number comes only from a results
file.

Exit 0 on success; 1 on a stop condition or when the result differs from
the kept one; 2 on usage. A command can add a code of its own.
"""
import argparse
import inspect
import logging
import os
import sys
import time


class Command:
    """A command: its name, the function that runs it and the names of its
    positional arguments. `choices` gives the allowed values of an argument.

    The function takes the repository root, the derived-data root and the
    arguments by name. It returns the exit code. Its docstring is the help
    of the command.
    """

    def __init__(self, name, run, arguments=(), choices=None):
        self.name = name
        self.run = run
        self.arguments = tuple(arguments)
        self.choices = dict(choices or {})


class _Elapsed(logging.Formatter):
    """A progress line: the seconds since the start, then the message."""

    def __init__(self, started):
        super().__init__()
        self.started = started

    def format(self, record):
        return "[%6.0f s] %s" % (record.created - self.started, record.getMessage())


def parser(package, doc, commands):
    """The parser of the command line of a slice."""
    raw = argparse.RawDescriptionHelpFormatter
    out = argparse.ArgumentParser(prog="python3 -m " + package, description=doc,
                                  formatter_class=raw)
    sub = out.add_subparsers(metavar="<command>", required=True)
    for c in commands:
        text = inspect.cleandoc(c.run.__doc__ or "")
        summary = " ".join(text.split("\n\n")[0].split())
        p = sub.add_parser(c.name, help=summary, description=text, formatter_class=raw)
        for name in c.arguments:
            p.add_argument(name, choices=c.choices.get(name))
        p.set_defaults(command=c)
    return out


def main(package, doc, commands, argv=None):
    """Run the command that the command line names, and exit with its code."""
    started = time.time()
    p = parser(package, doc, commands)
    args = vars(p.parse_args(argv))
    command = args.pop("command")
    labdata = os.environ.get("LABDATA")
    if not labdata:
        p.error("LABDATA is not set")
    handler = logging.StreamHandler()
    handler.setFormatter(_Elapsed(started))
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    sys.exit(command.run(os.getcwd(), os.path.join(labdata, "derived"), **args))


def finish(outcome, out, rec, tracked, stops=()):
    """Print the stop conditions, whether the record is provisional, the
    tracked results file and the outcome. The first four arguments are what
    the `run` of a study returns. Return 1 on a stop condition or when the
    result differs from the kept one, else 0."""
    for s in stops:
        print("STOP: %s" % s)
    print("provisional: %s" % rec["record"]["provisional"])
    print("tracked: %s" % tracked)
    print("%s: %s" % (outcome, out))
    return 1 if stops or outcome == "differs" else 0
