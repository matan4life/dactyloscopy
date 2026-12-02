"""Tests for `scripts/snapshot.py`. Made-up files only."""
import importlib.util
import json
import os

SPEC = importlib.util.spec_from_file_location(
    "snapshot", os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "snapshot.py"))
snapshot = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(snapshot)


def _write(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fp:
        json.dump(obj, fp)


def test_a_snapshot_sees_results_and_files_but_not_the_code(tmp_path, capsys):
    d = tmp_path / "derived"
    _write(str(d / "recs" / "x" / "record.json"), {"result": {"a": 1}, "code": {"rev": "1"}})
    _write(str(d / "recs" / "y" / "record.json"), {"value": 2, "wall_seconds": 3.0})
    (d / "recs" / "x" / "rows.csv").write_text("a,b\n1,2\n")
    snapshot.take(str(d), "one")
    _write(str(d / "recs" / "x" / "record.json"), {"result": {"a": 1}, "code": {"rev": "2"}})
    _write(str(d / "recs" / "y" / "record.json"), {"value": 2, "wall_seconds": 9.0})
    snapshot.take(str(d), "two")
    assert snapshot.compare(str(d), "one", "two") == 0
    (d / "recs" / "x" / "rows.csv").write_text("a,b\n1,3\n")
    snapshot.take(str(d), "three")
    assert snapshot.compare(str(d), "one", "three") == 1
    assert "recs/x/rows.csv" in capsys.readouterr().out
