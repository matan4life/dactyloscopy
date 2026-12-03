"""Tests for `scripts/snapshot.py`. Made-up files only."""
import importlib.util
import json
import os

SPEC = importlib.util.spec_from_file_location(
    "snapshot", os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "snapshot.py"))
snapshot = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(snapshot)


def test_a_snapshot_sees_results_and_files_but_not_the_code(tmp_path, capsys):
    derived_root = tmp_path / "derived"
    _write(str(derived_root / "recs" / "x" / "record.json"),
           {"result": {"a": 1}, "code": {"rev": "1"}})
    _write(str(derived_root / "recs" / "y" / "record.json"), {"value": 2, "wall_seconds": 3.0})
    (derived_root / "recs" / "x" / "rows.csv").write_text("a,b\n1,2\n")
    snapshot.take(str(derived_root), "one")
    _write(str(derived_root / "recs" / "x" / "record.json"),
           {"result": {"a": 1}, "code": {"rev": "2"}})
    _write(str(derived_root / "recs" / "y" / "record.json"), {"value": 2, "wall_seconds": 9.0})
    snapshot.take(str(derived_root), "two")
    assert snapshot.compare(str(derived_root), "one", "two") == 0
    (derived_root / "recs" / "x" / "rows.csv").write_text("a,b\n1,3\n")
    snapshot.take(str(derived_root), "three")
    assert snapshot.compare(str(derived_root), "one", "three") == 1
    assert "recs/x/rows.csv" in capsys.readouterr().out


def test_a_comparison_sees_the_run_records_of_the_sessions(tmp_path, capsys):
    derived_root = tmp_path / "derived"
    (derived_root / "recs").mkdir(parents=True)
    _write_run(derived_root, "one", "01-20260101-set-E9-aaaaaaa", {"a": 1})
    _write_run(derived_root, "two", "01-20260102-set-E9-bbbbbbb", {"a": 1})
    _write_run(derived_root, "three", "01-20260103-set-E9-ccccccc", {"a": 2})
    for name in ("one", "two", "three"):
        snapshot.take(str(derived_root), name)
    assert snapshot.compare(str(derived_root), "one", "two") == 0
    assert snapshot.compare(str(derived_root), "one", "three") == 1
    assert "session/runs/01-set-E9/results.json" in capsys.readouterr().out


def _write_run(derived_root, session, run_name, result):
    record = {"result": result, "run_id": run_name[3:], "code_revision": run_name[-7:]}
    _write(str(derived_root / "snapshots" / session / "runs" / run_name / "results.json"), record)


def _write(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as file:
        json.dump(value, file)
