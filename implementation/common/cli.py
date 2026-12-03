"""The command line of a slice.

A slice runs as `python3 -m implementation.<slice> <command> [arguments]`.
Its `__main__.py` lists its commands and calls `run_command_line`. This module parses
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
from typing import Callable, NamedTuple


class Command(NamedTuple):
    """A command: its name, the function that runs it and the names of its
    positional arguments. `choices` gives the allowed values of an argument,
    by its name.

    The function takes the repository root, the derived-data root and the
    arguments by name. It returns the exit code. Its docstring is the help
    of the command.
    """
    name: str
    run: Callable
    arguments: tuple = ()
    choices: dict = None


class Program(NamedTuple):
    """The command line of a slice: its package, its description and its
    Commands."""
    package: str
    description: str
    commands: list


def run_command_line(program, argv=None):
    """Run the command of the Program `program` that the command line names,
    and exit with its code."""
    started = time.time()
    argument_parser = build_parser(program)
    arguments = vars(argument_parser.parse_args(argv))
    command = arguments.pop("command")
    labdata = os.environ.get("LABDATA")
    if not labdata:
        argument_parser.error("LABDATA is not set")
    _start_log(started)
    sys.exit(command.run(os.getcwd(), os.path.join(labdata, "derived"), **arguments))


def build_parser(program):
    """The parser of the command line of a slice, its Program `program`."""
    formatter = argparse.RawDescriptionHelpFormatter
    argument_parser = argparse.ArgumentParser(prog="python3 -m " + program.package,
                                              description=program.description,
                                              formatter_class=formatter)
    subparsers = argument_parser.add_subparsers(metavar="<command>", required=True)
    for command in program.commands:
        _add_command(subparsers, command, formatter)
    return argument_parser


def _add_command(subparsers, command, formatter):
    """A subparser for `command`, with the docstring of its function as help."""
    text = inspect.cleandoc(command.run.__doc__ or "")
    summary = " ".join(text.split("\n\n")[0].split())
    subparser = subparsers.add_parser(command.name, help=summary, description=text,
                                      formatter_class=formatter)
    for argument in command.arguments:
        subparser.add_argument(argument, choices=(command.choices or {}).get(argument))
    subparser.set_defaults(command=command)


def _start_log(started):
    """Send the progress log to stderr, each line after the seconds since `started`."""
    handler = logging.StreamHandler()
    handler.setFormatter(_Elapsed(started))
    logging.basicConfig(level=logging.INFO, handlers=[handler])


class _Elapsed(logging.Formatter):
    """A progress line: the seconds since the start, then the message."""

    def __init__(self, started):
        super().__init__()
        self.started = started

    def format(self, log_record):
        return "[%6.0f s] %s" % (log_record.created - self.started, log_record.getMessage())


def finish(run_output, stops=()):
    """Print the stop conditions, whether the record is provisional, the
    tracked results file and the outcome. `run_output` is what the `run` of
    a study returns: (outcome, output_dir, record, tracked path). Return 1
    on a stop condition or when the result differs from the kept one, else
    0."""
    outcome, output_dir, record, tracked_path = run_output
    for stop in stops:
        print("STOP: %s" % stop)
    print("provisional: %s" % record["record"]["provisional"])
    print("tracked: %s" % tracked_path)
    print("%s: %s" % (outcome, output_dir))
    return 1 if stops or outcome == "differs" else 0
