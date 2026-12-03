"""Tests for `implementation/common/cli.py`. Made-up commands, and the
commands of the Makefile against the parsers of the slices."""
import importlib
import logging
import os
import re
import shlex

import pytest

from implementation.common import cli

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
EXIT_CODE = 5    # the exit code of the made-up command "one"


def test_a_command_gets_its_arguments_by_name():
    parser = cli.build_parser(cli.Program("x", "", _build_made_up_commands([])))
    arguments = vars(parser.parse_args(["one", "fvc2002/DB1_B"]))
    assert arguments["command"].name == "one" and arguments["subset"] == "fvc2002/DB1_B"


@pytest.mark.parametrize("argv", [[], ["none"], ["one"], ["one", "a", "b"], ["step", "step2"]])
def test_a_wrong_command_line_exits_2(argv):
    with pytest.raises(SystemExit) as raised:
        cli.build_parser(cli.Program("x", "", _build_made_up_commands([]))).parse_args(argv)
    assert raised.value.code == 2


def test_main_needs_labdata(monkeypatch):
    monkeypatch.delenv("LABDATA", raising=False)
    calls = []
    with pytest.raises(SystemExit) as raised:
        cli.run_command_line(cli.Program("x", "", _build_made_up_commands(calls)), ["one", "s"])
    assert raised.value.code == 2 and calls == []


def test_main_runs_the_command_and_exits_with_its_code(monkeypatch, tmp_path):
    monkeypatch.setenv("LABDATA", str(tmp_path))
    calls = []
    with pytest.raises(SystemExit) as raised:
        cli.run_command_line(cli.Program("x", "", _build_made_up_commands(calls)), ["one", "s"])
    assert raised.value.code == EXIT_CODE
    assert calls == [(os.getcwd(), os.path.join(str(tmp_path), "derived"), "s")]


@pytest.mark.parametrize("case", [("published", [], 0), ("reproduced", [], 0),
                                  ("differs", [], 1), ("published", ["x"], 1)])
def test_finish_returns_1_on_a_stop_or_a_difference(case, capsys):
    """`case`: the outcome, the stops and the exit code."""
    outcome, stops, code = case
    record = {"record": {"provisional": False}}
    assert cli.finish((outcome, "/out", record, "runs/r"), stops) == code
    lines = capsys.readouterr().out.splitlines()
    assert lines == ["STOP: %s" % stop for stop in stops] + [
        "provisional: False", "tracked: runs/r", "%s: /out" % outcome]


def test_a_progress_line_starts_with_the_seconds_since_the_start():
    log_record = logging.LogRecord("x", logging.INFO, "f", 1, "%d pairs", (3,), None)
    log_record.created = 112.4
    assert cli._Elapsed(100.0).format(log_record) == "[    12 s] 3 pairs"


def _make_commands():
    text = open(os.path.join(REPO_ROOT, "Makefile"), encoding="utf-8").read()
    out = []
    for command_match in re.finditer(r"python3 -m (implementation[\w.]*) (.*)$", text, re.M):
        arguments = command_match.group(2).replace("$(SUBSET)", "fvc2002/DB1_A")
        arguments = arguments.replace("$(EXTRACTOR)", "mindtct")
        out.append((command_match.group(1), shlex.split(arguments)))
    return out


def test_the_makefile_runs_every_slice_with_a_command_line():
    entries = set()
    for directory, _, files in os.walk(os.path.join(REPO_ROOT, "implementation")):
        if "__main__.py" in files:
            entries.add(os.path.relpath(directory, REPO_ROOT).replace(os.sep, "."))
    assert entries and entries == {package for package, _ in _make_commands()}


@pytest.mark.parametrize("package, argv", _make_commands())
def test_each_command_of_the_makefile_parses(package, argv):
    entry_module = importlib.import_module(package + ".__main__")
    arguments = vars(
        cli.build_parser(cli.Program(package, entry_module.__doc__,
                                     entry_module.COMMANDS)).parse_args(argv))
    assert arguments["command"].run.__doc__


def _build_made_up_commands(calls):
    def run_one(repo_root, derived_root, subset):
        """One subset."""
        calls.append((repo_root, derived_root, subset))
        return EXIT_CODE

    def run_step(repo_root, derived_root, step):
        """One step."""
        return 0

    return [cli.Command("one", run_one, ["subset"]),
            cli.Command("step", run_step, ["step"], choices={"step": ("step0", "step1")})]
