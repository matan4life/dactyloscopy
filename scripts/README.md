# scripts/

The command forms. Each one is a Python file run as `python3 scripts/<name>.py`, with `argparse` for its arguments and imports from the tree it sits in.
A command form imports a module of `implementation/` and calls it. It holds no mechanism, and it computes no number that a result depends on.
Two scripts differ: `verify_manifests.py` formats its own report (`docs/manifests.md`), and `check_tools.sh` holds its checks, driven by `manifests/MAN-tools.v2.json`.
Measurements: one `measure_*.py` for each instrument. Each writes its aggregate under `$LABDATA/derived/<investigation>/<subset>/` (`quality/REF-015` decision 3).
Matching: `run_matching.py` and `reproduce_matching.py` run in the container. `record_run.py` runs on the host. It places a finished record under `runs/`, at the id that `quality/REF-017` gives it.
Experiments: `experiment_status.py` prints the status of each cell. `docs/experiments.md` describes it.
A form that reads a subset takes its manifest id, such as `fvc2002/DB1_B`, never a directory.
Not here: experiment logic, metric code, or anything a result depends on.
