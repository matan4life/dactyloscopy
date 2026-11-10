# experiments/

Experiment declarations: one TOML file for each experiment, named `<id>-<slug>.toml`.
A declaration names a procedure, the fixed values and the varied values, by manifest id and by tool name.
A declaration holds no result and no measured number. Results go in `runs/`.
`docs/experiments.md` gives the keys, the vocabulary, and how a record matches a cell.
`make status` shows each cell of each declaration.
Not here: data, derived artifacts, or a declaration that addresses a dataset by path.
