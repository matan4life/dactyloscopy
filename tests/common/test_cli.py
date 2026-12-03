"""Tests for `implementation/common/cli.py`. Made-up commands, and the
commands of the Makefile against the parsers of the slices."""
import importlib
import logging
import os
import re
import shlex

import pytest

from implementation.common import cli

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _commands(calls):
    def one(repo_root, derived_root, subset):
        """One subset."""
        calls.append((repo_root, derived_root, subset))
        return 5

    def step(repo_root, derived_root, step):
        """One step."""
        return 0

    return [cli.Command("one", one, ["subset"]),
            cli.Command("step", step, ["step"], choices={"step": ("step0", "step1")})]


def test_a_command_gets_its_arguments_by_name():
    args = vars(cli.parser("x", "", _commands([])).parse_args(["one", "fvc2002/DB1_B"]))
    assert args["command"].name == "one" and args["subset"] == "fvc2002/DB1_B"


@pytest.mark.parametrize("argv", [[], ["none"], ["one"], ["one", "a", "b"], ["step", "step2"]])
def test_a_wrong_command_line_exits_2(argv):
    with pytest.raises(SystemExit) as e:
        cli.parser("x", "", _commands([])).parse_args(argv)
    assert e.value.code == 2


def test_main_needs_labdata(monkeypatch):
    monkeypatch.delenv("LABDATA", raising=False)
    calls = []
    with pytest.raises(SystemExit) as e:
        cli.main("x", "", _commands(calls), ["one", "s"])
    assert e.value.code == 2 and calls == []


def test_main_runs_the_command_and_exits_with_its_code(monkeypatch, tmp_path):
    monkeypatch.setenv("LABDATA", str(tmp_path))
    calls = []
    with pytest.raises(SystemExit) as e:
        cli.main("x", "", _commands(calls), ["one", "s"])
    assert e.value.code == 5
    assert calls == [(os.getcwd(), os.path.join(str(tmp_path), "derived"), "s")]


@pytest.mark.parametrize("outcome, stops, code", [("published", [], 0), ("reproduced", [], 0),
                                                  ("differs", [], 1), ("published", ["x"], 1)])
def test_finish_returns_1_on_a_stop_or_a_difference(outcome, stops, code, capsys):
    rec = {"record": {"provisional": False}}
    assert cli.finish(outcome, "/out", rec, "runs/r", stops) == code
    lines = capsys.readouterr().out.splitlines()
    assert lines == ["STOP: %s" % s for s in stops] + [
        "provisional: False", "tracked: runs/r", "%s: /out" % outcome]


def test_a_progress_line_starts_with_the_seconds_since_the_start():
    record = logging.LogRecord("x", logging.INFO, "f", 1, "%d pairs", (3,), None)
    record.created = 112.4
    assert cli._Elapsed(100.0).format(record) == "[    12 s] 3 pairs"


def _make_commands():
    text = open(os.path.join(ROOT, "Makefile"), encoding="utf-8").read()
    out = []
    for m in re.finditer(r"python3 -m (implementation[\w.]*) (.*)$", text, re.M):
        args = m.group(2).replace("$(SUBSET)", "fvc2002/DB1_A")
        args = args.replace("$(EXTRACTOR)", "mindtct")
        out.append((m.group(1), shlex.split(args)))
    return out


def test_the_makefile_runs_every_slice_with_a_command_line():
    entries = set()
    for d, _, files in os.walk(os.path.join(ROOT, "implementation")):
        if "__main__.py" in files:
            entries.add(os.path.relpath(d, ROOT).replace(os.sep, "."))
    assert entries and entries == {package for package, _ in _make_commands()}


@pytest.mark.parametrize("package, argv", _make_commands())
def test_each_command_of_the_makefile_parses(package, argv):
    entry = importlib.import_module(package + ".__main__")
    args = vars(cli.parser(package, entry.__doc__, entry.COMMANDS).parse_args(argv))
    assert args["command"].run.__doc__
