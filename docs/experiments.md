# Experiments: design notes

This note describes the engineering of the `make` targets that prepare and
run experiments. The rules of an experiment are in its declaration under
`experiments/`. This note does not repeat them.

## Common rules

- Each target runs in the image through the Makefile. The Makefile reads the
  revision, the dirty state and the image id on the host and passes them in.
- A record from a dirty tree is `provisional`. It cannot support a claim.
- Each output directory is published whole. A second run compares its result
  with the kept one and replaces nothing: the outcome is `published`,
  `reproduced` or `differs`.
- An output that a later declaration or commit replaces is not deleted. It
  is renamed `<subset>.attempt-<n>` in its directory under `$LABDATA/derived`.
- `experiments/E0-ground-truth.attempts.sha256` lists the sha256 of each file
  of each E0 attempt. For a minutiae attempt, it lists `extraction.json` and
  `SHA256SUMS`, which holds the sha256 of each template. To check the list,
  run `sha256sum -c` on it in `$LABDATA/derived`.
- A minutia, a template or an image stays under `$LABDATA/derived`. A
  record in the tree carries counts and distributions only.
- Work that runs in parallel uses `pool.run`. Results arrive in task order.
  A draw from a random generator happens in the parent process.

## The command line

- A target runs `python3 -m implementation.<slice> <command> [arguments]`.
  The `__main__.py` of the slice lists its commands; `common/cli.py` parses
  the command line, reads `$LABDATA` and runs the command.
- An argument names a subset, an extractor or a step of a declaration. A
  parameter of an experiment lives in its declaration, never in a flag.
- The progress log goes to stderr through `logging`. It is not a record. The
  end of a run goes to stdout: the stop conditions, `provisional`, the tracked
  file and the outcome.
- Exit 0 on success; 1 on a stop condition or when the result differs from
  the kept one; 2 on usage. `ground-truth` exits 3 on a stop condition.

## `make extract`

- Code: `implementation/extraction/extraction.py`.
- Reads every image of a subset, checks it against the checksum list, and
  runs one extractor.
- Keeps every `mindtct` output except `.brw`, or the `iso-extract` `.ist`
  and its `.xyt`.
- Gate: the count of each image equals the count of the run under `runs/`
  for the same subset and extractor. A failed gate moves the output to
  `<dir>.rejected`.

## `make compare-extractors`

- Code: `implementation/extraction/cross_extractor.py`.
- Compares the two extractors on each image, with no transform.
- Checks the templates against their `SHA256SUMS` before it reads them.
- Gate: the median nearest distance and the median angle difference.
  The radii are those of INV-014, so the counts compare with it.

## `make ground-truth` (E0)

- Declaration: `experiments/E0-ground-truth.toml`. The code refuses a
  declaration whose status is not `approved`.
- Code, by step:

| module | steps |
|---|---|
| `alignment.py` | 1, 3: the search, exclusive support, k_min, edge classes |
| `finger_map.py` | 5, 6: poses, leave-one-out |
| `ground_truth.py` | 2 to 9: the residual report, the map decisions, provenance, true pairs, records |
| `rigid.py` | transforms and the match rule |

- The numpy search evaluates every hypothesis in chunks of 64, sorted by
  rotation. A chunk computes distances only for the minutia pairs whose own
  rotation can pass the direction tolerance. A hypothesis with fewer than
  two matches is not refined and not counted again. A match set is one row
  of indices. The Rust search (`make rust`) gives the same results.
- Tests check the batched count against `rigid.match`, and the whole search
  against a frozen copy of the plain search, `tests/alignment/reference_alignment.py`.
- Steps 3 to 8 run in the pool, one finger per task. The contamination draws
  stay in the parent, in pair order.
- Acceptance of a speed-up: `make ground-truth` on a kept subset answers
  `reproduced`.
- A genuine search keeps 30 hypotheses with distinct match sets, the largest
  exclusive support first. The distinct hypotheses for any k_min come from
  this list, so a sensitivity run on alpha needs no new search.
- A tolerance is k times a measured width: the position sigma from the
  median residual distance, both extractors pooled; the direction sigma from
  the MAD of the residual angle, for each extractor. A measuring pass at the
  tolerances of version 2 gives the widths. `[history]` records the earlier
  rules and why they went.
- The grid k x alpha runs every step nine times. The stability rule
  compares the transforms of the pairs that have a ground truth in every run.
- A tolerance is a dict, one (position, direction) per extractor. The
  position is one value for both.
- The residual report lists the distances up to `report_window_px` on the
  reliable edges. It decides nothing.
- The fixed pose of a component is the node with the most edges. The
  smaller-overlap half of step 6 is the first half of the edges sorted by
  overlap share, at least one edge.
- An edge in the map that disagrees with the map is `map-only`, with the
  reason recorded.
- Version 4: two transforms disagree when the median displacement on the
  zone minutiae is above the position tolerance. After the map refit, each
  edge gets its leave-one-out value; an edge above the tolerance, or the
  only path, is `disputed`, leaves the map, and the map is refitted once.
- Version 5: a pair is unstable when two runs in which it has a ground truth
  put its transforms more than the position tolerance apart; an impression,
  when two runs in which it is on the map put it more than that apart. A run
  without a ground truth is coverage, reported in `coverage`. A pair counts
  in the main set only when it and both impressions are stable. Each record
  carries its evidence (the larger N*) and its tercile.
- True pairs need the angle inside the direction tolerance, except a
  minutia without a type (`ground_truth.find_true_matches`).
- Outputs: `derived/recs/gt/<subset>/record.json`, `pairs.json`,
  `true_pairs.json` and `timing.json`. The wall time is kept apart, so a
  reproduction compares the result only.

## `make rust`: the compiled kernels

- Source: `implementation/alignment/kernel/` (`Cargo.toml`, `Cargo.lock`,
  `src/`). Loader: `implementation/alignment/kernels.py`, by ctypes.
- The kernels share two crates of the tree, taken by path. Cargo links
  them into each kernel library:
  - `implementation/common/kernel/` (`rigid`): the `Minutiae` of `rigid.py`
    and the arithmetic of numpy and `rigid.py`;
  - `implementation/alignment/kernel_search/` (`alignment_search`): the match
    rule, the refinement and the search of a list of hypotheses.
  The E0, E4 and reference kernels use the second crate, so they share one
  match rule. A change to a shared crate changes every kernel that uses it.
- The build runs in the official Rust image, pinned by digest in the
  Makefile, with `--locked --offline`. The output goes to `build/`, which git
  ignores. `build/TOOLCHAIN` names the image, `rustc` and `cargo`.
- The image that runs the experiments does not change. A run record keeps
  the sha256 of the library, of each source file of the kernel and of the
  crates that it takes (`runfiles.list_crate_sources`), and the toolchain
  lines.
- `gt_search` is `alignment.search`, whole. `gt_count` is its match rule,
  `alignment.find_match_sets`, kept for the tests.
- The arithmetic follows the numpy code in the same order: the same C
  library functions, numpy's pairwise sum for a sum over the minutiae, plain
  sums for the means. The two give the same bits.
- Tests compare the two searches on made-up sets of 1 to 170 minutiae, and
  `make test` builds the kernels first.
- The kernel calls `cos`, `sin`, `atan2` and `hypot` of the C library of the
  runtime image, as numpy does. The image id in the record pins them.
- `GT_BACKEND` selects `rust` (the default) or `numpy`. A missing library
  stops a run. The run never falls back to numpy without saying so.
- At the final packaging, a builder stage of the main Dockerfile builds the
  library, and the runtime image carries it.

## `make rust-descriptor`: the descriptor kernel

- Source: `implementation/descriptor/kernel/`, with `rigid`.
  Loader: `implementation/descriptor/descriptor.py`, by ctypes.
- The definition is `docs/descriptor.md`. The kernel follows its steps and
  names; the module docstring of `lib.rs` gives the arithmetic.
- The build is the build of `make rust`. The output is
  `build/libdescriptor.so`; `build/descriptor-TOOLCHAIN` names the image,
  `rustc` and `cargo`. `descriptor.collect_kernel_provenance()` gives what a run record keeps.
- An impression is the full minutia list of `templates.load_images`.
  Every index in and out is an index into that list.
- `describe` gives steps 1 to 4 for one impression. `compare` gives every
  anchor pair of two impressions, in the order of step 9. `match` gives the
  neighbour pairs of one anchor pair, in the order the matching takes them.
- Tests: a worked example for each step, fix and convention of
  `docs/descriptor.md`, with the expected values computed in the test; and
  identity, translation, rotation and order on made-up sets.

## `make descriptor-backends`

- Code: `implementation/descriptor/descriptor_numpy.py`, a check implementation
  of `docs/descriptor.md` in numpy, and
  `implementation/descriptor/descriptor_backends.py`. No experiment reads the
  check implementation. The comparison feeds nothing.
- It runs on fvc2002/DB1_B only, by decision of the owner on 2026-12-01. No
  other subset is computed with numpy.
- Comparisons: every genuine pair of the .MFR index and every pair of the
  .MFA index, both extractors, six variants, the parameters of the
  manuscript. For each comparison, the output of `compare` and the output of
  `match` for its first 10 anchor pairs are compared whole, each float by
  `repr`. Exit 1 when one differs.
- Output: `derived/recs/descriptor-backends/<subset>/record.json`, with the
  sha256 of the modules and of the kernel.
- Tests compare the two implementations on made-up sets of 2 to 170
  minutiae and on edge cases: coincident minutiae, a minutia at the centre,
  a given centre, fewer than two region minutiae, an empty set.

## `make descriptor-pilot`

- Code: `implementation/studies/development/descriptor_pilot.py`. It runs on
  fvc2002/DB1_B only and feeds nothing.
- Comparisons: the pairs of `make descriptor-backends`, both extractors, two
  variants: (`square`, `from_x_axis`) and (`disk`, `from_minutia_direction`).
- One thread: each comparison is timed in the parent. All threads: the same
  comparisons through `pool.run`, timed whole. Run it on an idle machine.
- The record keeps each comparison (region sizes, anchor pairs, seconds),
  the median and IQR per extractor and variant, and the hours for the loads
  of the briefs: E1, the tuning of six variants, and fvc2002/DB1_A with six
  variants. The DB1_A estimate scales the DB1_B time.
- Exit 1 when the DB1_A estimate on all threads exceeds 12 hours, the stop
  condition of Brief RECS-2.

## `make e1-levels` (E1, step 1)

- Code: `implementation/studies/e1/e1_levels.py`. Its docstring defines each
  level, and the record carries the definitions under `rules`.
- Reads the published E0 run of fvc2002/DB1_B, main set. It runs no search
  and draws nothing. DB1_A is not read.
- Stops when the templates differ from those of the E0 run, or when the rows
  of `pairs.json` are not in the order of the genuine index.
- Output: `derived/recs/e1-levels/<subset>/record.json`, with the sha256 of
  the E0 record, `pairs.json` and `true_pairs.json`. The E1 declaration
  quotes the levels and the sha256 of this record.
- A second run compares the levels and the rows with the kept record.

## `make e1` (E1, steps 2 to 5)

- Declaration: `experiments/E1-known-transforms.toml`. The code refuses a
  declaration whose status is not `approved`.
- Code: `implementation/descriptor/perturb.py` makes the copies;
  `implementation/studies/e1/e1.py` runs the trials and checks the
  predictions.
- The code stops when the levels or the E0 record differ from those that
  the declaration names, or when the templates differ from those of E0.
- The parent draws every copy. The pool runs one task per impression and
  extractor; the first task runs alone and gives the time estimate.
- Outputs: `derived/recs/e1/<subset>/` holds `record.json`,
  `trials.csv.gz`, `true_anchor_pairs.csv.gz` and `figures/`. The
  tracked file is `runs/<date>-<subset>-E1-<rev7>/results.json`. It holds
  hit@1, hit@20 and hit@100 of each cell, not every K.
- Tests run one made-up impression through every condition and check the
  exact predictions.

## `make e1-real` (E1, step 6)

- Code: `implementation/studies/e1/e1_real.py`. It runs after `make e1` and
  reads its trials for P7.
- The gate on `from_minutia_direction` comes first. Each pair with a ground
  truth runs as one task, both extractors.
- Outputs: `derived/recs/e1-real/<subset>/` and
  `runs/<date>-<subset>-E1-real-<rev7>/results.json`.

## `make development` (Brief RECS-4, Part A)

- Code: `implementation/studies/development/development.py` runs A0 to A6.
  `baseline.py` holds the baseline. `diagnosis.py` holds A5 and A6.
- It runs after `make e1-real` and reads E0, the E1 levels, the E1 trials
  and step 6. It reads no minutiae of fvc2002/DB1_A. A0 reads only the
  digests of the E0 outputs of that subset.
- It makes the E1 rotation copies again from the seed and draws nothing
  new.
- Checks: the copies above the angle tolerance give the E1 rows again.
  The rows without the oracle give the rows of step 6 again. The published
  point of the grid gives the rows of A1 again. The centroid drift is the
  same as in step 6. A difference is a stop.
- Outputs: `derived/recs/development/<subset>/` and
  `runs/<date>-<subset>-development-<rev7>/results.json`.

## `make tuning` (E2E3-DB1A, step 0)

- Code: `implementation/studies/e2e3/tuning.py`. `e2e3.py` reads the declaration
  `experiments/E2E3-DB1A.toml` and checks the sha256 of each record that
  [sources] names.
- It runs on fvc2002/DB1_B only, after the owner approves the declaration.
- The side `all` goes to the kernel as an infinite side: the region then
  holds every minutia.
- Check: the settings that Part A A4 also ran give its rows again. A
  difference is a stop.
- Outputs: `derived/recs/tuning/<subset>/` and
  `runs/<date>-<subset>-tuning-<rev7>/results.json`, with the chosen setting.

## `make rust-prefilter` and `make e4-gate` (E2E3-DB1A, step 0b)

- `implementation/alignment/kernel_prefilter/` is the E0 search restricted
  to a list of candidate pairs. It runs the search of `alignment_search`,
  as the E0 kernel does.
- `implementation/alignment/prefilter.py` loads it. Its numpy reference runs
  the code of `alignment.py` on the list. Tests check both bit for bit, and
  check that the exhaustive list gives `alignment.search`.
- `implementation/studies/e2e3/e4.py` holds the filters, the candidate lists and
  the success test of E4, and runs step 0b.
- Step 0b: on the main-set pairs of fvc2002/DB1_B, the exhaustive list must
  give the E0 best transform bit for bit and its match count. A difference
  is a stop.
- Outputs: `derived/recs/e4-gate/<subset>/` and
  `runs/<date>-<subset>-e4-gate-<rev7>/results.json`.

## `make e2e3` and `make e2e3-check` (E2E3-DB1A, step 1)

- Code: `implementation/studies/e2e3/e2e3_run.py` runs the arms;
  `implementation/common/stats.py` holds the bootstrap, the AUC by finger,
  Holm and McNemar.
- `make e2e3` runs on fvc2002/DB1_A once. It refuses a dirty tree, and it
  needs the records of step 0 and step 0b under this declaration.
- `make e2e3-check` runs the same code on fvc2002/DB1_B, to check the code
  before DB1_A. Its outputs go to `derived/recs/e2e3-check/`, and it writes
  no tracked file.
- The synthetic copies come from `implementation/descriptor/perturb.py`
  with the seed, the levels and the trial of E1; `trial.run_trials` runs each
  trial.
- The timing pass of E4 runs last, alone, in one process. The times go to
  `times.csv.gz` and to `times` of the record, outside `result`, so a rerun
  does not compare them.
- Outputs: `derived/recs/e2e3/<subset>/` and
  `runs/<date>-<subset>-E2E3-<rev7>/results.json`.

## `make tuned-step0` and `make tuned-step1` (E2E3-DB1A-tuned)

- Code: `implementation/studies/e2e3/tuned.py`. It reuses the arms and the tables
  of `e2e3_run.py` and the E4 search of `prefilter.py`.
- Step 0 on fvc2002/DB1_B: the grid of each variant and of the baseline,
  the setting of each method, the pre-filter (side, K), and the arms of step
  1 at those settings. Their intervals give the predictions, by the rule of
  the declaration. The record keeps the settings and the predictions.
- Step 1 on fvc2002/DB1_A refuses a dirty tree and needs the record of step
  0 under this declaration.
- The pre-filter choice and the E4 prediction rest on times. They go to
  `times` of the record, outside `result`, so a rerun does not compare them.
- Outputs: `derived/recs/tuned/<subset>/` and
  `runs/<date>-<subset>-tuned-<rev7>/results.json`.

## `make tolerance-area` (after the result)

- Code: `implementation/studies/e2e3/tolerance_area.py`. It runs on
  fvc2002/DB1_B only and tunes nothing.
- It reads the three grids of DB1_B: Part A A4, step 0 of the first run
  and step 0 of the tuned run. Each grid must digest to the sha256 in its
  committed run record.
- It also counts, for each neighbour, the neighbours of the other
  impression inside both windows, at the windows of the earlier draft and
  at the tuned windows.
- Outputs: `derived/recs/tolerance-area/<subset>/` and
  `runs/<date>-<subset>-tolerance-area-<rev7>/results.json`.

## `make cascade` and `make cascade-check` (CASCADE-DB1A)

- Code: `implementation/studies/cascade/cascade.py`. It reads the E4 rows and times
  that the two runs recorded, and computes no E4 search again.
- Each csv.gz must digest to the sha256 in its run record. Step 1 stops and
  lists each filter, K and extractor that lacks a row.
- The one new computation is the ridge period of the pairs with a false
  accept, by `pixels.Pair` from the images.
- The times come from recorded files, so they stay in `result`.
- `make cascade` runs on fvc2002/DB1_A and refuses a dirty tree.
  `make cascade-check` runs on fvc2002/DB1_B and writes no tracked file.
- Outputs: `derived/recs/cascade/<subset>/` (record, rows, `figure.svg`) and
  `runs/<date>-fvc2002_DB1_A-cascade-<rev7>/results.json`.

## `make reference-backends` and `make references-step0` (Brief RECS-6)

- Definitions: `docs/references.md`; MCC (Brief RECS-8): `docs/references-mcc.md`;
  the IBM order and M3gl (Brief RECS-9): `docs/references-ibm-m3gl.md`.
  Code: `implementation/references/references.py`, `mcc.py`, `ibm.py` and
  `m3gl.py` (the Rust kernels of `implementation/references/kernel/` and their
  numpy references).
- `experiments/REFERENCES-DB1A.toml` pins the sha256 of `docs/references.md`. Do not
  edit that file. Its code paths are from before the layout of 2026-12-02, and its
  `rigid.wrap` is `rigid.wrap_angle` now.
- `make reference-backends` runs both backends on every genuine and impostor
  pair of fvc2002/DB1_B and compares each output by `repr`: Jiang-Yau, Hough,
  the MCC16 cylinders and ranking, the IBM and radial orders, and the M3gl
  triplets, M and global step. It also compares the rankings from stored
  features with the whole rankings. It feeds nothing.
- `make references-step0` chooses c and m on fvc2002/DB1_B by the rules of
  the brief. It reads the sources, the seed and the E4 tolerances of
  `experiments/E2E3-DB1A-tuned.toml`.
- Outputs: `derived/recs/reference-backends/fvc2002_DB1_B/`,
  `derived/recs/references/fvc2002_DB1_B/` and
  `runs/<date>-fvc2002_DB1_B-references-<rev7>/results.json`.

## `make references-check` and `make references-step1` (REFERENCES-DB1A)

- Code: `implementation/studies/references/references_step1.py`. It reads c and m from
  the committed step 0 record, and the ranks of the descriptor variants from
  the recorded `genuine.csv.gz` of runs 1 and 2.
- `make references-check` runs on fvc2002/DB1_B before approval. Its record
  holds the direction of each prediction, by `stats.find_side_of_zero`.
- `make references-step1` runs on fvc2002/DB1_A once. It needs `approved`, a
  clean tree and the committed check record, and checks its directions.
- The timing pass runs last, alone. The times, the cascade, J4 and H1 go to
  `times` of the record, outside `result`.
- Outputs: `derived/recs/references-step1/<subset>/` and
  `runs/<date>-<subset>-references-step1-<rev7>/results.json`.

## `make references-mcc-step0` and `make references-mcc-step1` (Brief RECS-8)

- Definitions: `docs/references-mcc.md`. Declaration:
  `experiments/REFERENCES-MCC-DB1A.toml`. Code:
  `implementation/studies/references/references_mcc.py`.
- It reads the comparator ranks and does not compute them again: Jiang-Yau
  from `ranks.csv.gz` of the REFERENCES-DB1A step 1 run of the subset, the
  descriptor variants from `genuine.csv.gz` of runs 1 and 2.
- It runs E4, the cascade and the timing pass for MCC, Jiang-Yau and the
  manuscript filter, as `make references-step1` does.
- The timing pass also splits MCC, Jiang-Yau, the manuscript filter and
  Hough into the features of one impression and the ranking of the pair
  (`split.csv.gz`, `times.split`). It stops when the split ranking differs
  from the whole one.
- `make references-mcc-step0` runs on fvc2002/DB1_B before approval. Its
  record holds the direction of each prediction.
- `make references-mcc-step1` runs on fvc2002/DB1_A once. It needs
  `approved`, a clean tree and the committed step 0 record.
- Outputs: `derived/recs/references-mcc/<subset>/` and
  `runs/<date>-<subset>-references-mcc-<rev7>/results.json`.

## `make references-ibm-m3gl-step0` and `make references-ibm-m3gl-step1` (Brief RECS-9)

- Definitions: `docs/references-ibm-m3gl.md`. Declaration:
  `experiments/REFERENCES-IBM-M3GL-DB1A.toml`. Code:
  `implementation/studies/references/ibm_m3gl.py` and `ibm_m3gl_tables.py`.
- It reads the comparator ranks: A3 and the manuscript filter from runs 1
  and 2, Jiang-Yau and MCC from their runs. The same filters run here for E4
  and the times; a rank that differs from the recorded one stops the run.
- M3gl proposes only its list M: at K it gives min(K, abs(M)) candidates,
  and its chance is that of a random list of the same length.
- The sequential reading of the IBM order runs in the kernel
  (`references.search_sequentially`): each pair is verified as a list of
  one, in order, until one reaches k_min. Its numpy reference loops over
  `prefilter.search`; `make reference-backends` compares the two.
- The timing pass times every filter whole and in two parts, the
  sequential reading of the IBM order and the global step of M3gl. The
  times block holds the cascade and p* in the three modes of
  `make references-mcc-one-to-many`, declared before the run.
- `make references-ibm-m3gl-step0` runs on fvc2002/DB1_B before approval;
  `make references-ibm-m3gl-step1` runs on fvc2002/DB1_A once.
- Outputs: `derived/recs/references-ibm-m3gl/<subset>/` and
  `runs/<date>-<subset>-references-ibm-m3gl-<rev7>/results.json`.

## `make references-mcc-one-to-many` (after the result)

- Code: `implementation/studies/references/one_to_many.py`. It reads only the
  files of the committed MCC run on fvc2002/DB1_A, each against its sha256.
- It gives p* of each cascade in 1:1, in 1:N with the query features in each
  comparison, and in 1:N with the query features once per search. The
  filter times come from `split.csv.gz`; the other times stay as recorded.
- The 1:1 mode must give the cascade cells of the run, or it stops.
- It is post hoc and predicts nothing.
- Outputs: `derived/recs/references-mcc-one-to-many/fvc2002_DB1_A/` and
  `runs/<date>-fvc2002_DB1_A-references-mcc-one-to-many-<rev7>/results.json`.

## `make drift-terms` and `make drift-controlled` (Brief RECS-7)

- Code: `implementation/studies/drift/drift.py`. It measures and fits nothing.
- `make drift-terms SUBSET=...` records the terms of the centroid drift of
  each main-set pair: the measured drift, the foreground term, the sampling
  term and the causes. On fvc2002/DB1_A it reads no descriptor output.
- `make drift-controlled` runs on fvc2002/DB1_B only. It moves the centre of
  b to T(c_a) + d u(psi) for five settings, and records the inputs of the
  formulas for each comparison, and the same on the natural drift.
- Outputs: `derived/recs/drift-terms/<subset>/`,
  `derived/recs/drift-controlled/fvc2002_DB1_B/` and the matching
  `runs/<date>-<subset>-drift-*-<rev7>/results.json`.
- `make drift-extracts` (`drift_extracts.py`) reads the recorded files of the
  two DB1_B runs, checks their sha256, and writes two extracts: S1 by
  direction group, and the natural-drift bins with the overlap share.
- `make drift-collapse` (`drift_collapse.py`) reads the recorded comparisons,
  computes the margin M of link 3 of the theory note for each, and gives
  hit@1 in bins of M and of M - z_N. It fits nothing.
- `make drift-decompose` (`drift_decompose.py`) checks the two halves of
  that model on the same comparisons: the best wrong and the best true count
  against their predicted maxima, and hit@1 against P_lo and P_hi.
- Brief RECS-7B, Step 1: `make drift-controlled-ext` repeats Part 2 on
  fvc2002/DB1_B with the fields of Step 1b added, into
  `derived/recs/drift-controlled-ext/`, and stops unless the fields of the
  first recording are byte-identical. `make drift-step1` (`drift_step1.py`)
  then gives the truncated sides with their mid-PIT, the Step 1b report and
  the Step 1c extracts.
- `make drift-checks` (`drift_checks.py`) gives the checks of P14 and P12 on
  the recorded comparisons, before the declaration file.
- `make drift-part2 SUBSET=...` is the declared Part 2 of
  `experiments/RECS7-part2-DB1A.toml`. It needs that file approved, adds the
  Step 1d rows for S1 and S5 (`true_pairs.csv.gz`), and writes under
  `derived/recs/drift-part2/`. On fvc2002/DB1_A it needs a clean tree.
- `make drift-verdicts SUBSET=...` (`drift_verdicts.py`) judges P1 to P18
  of that declaration on the committed Part 2 record of the subset, with the
  committed code of the collapse, the decomposition, Step 1 and the checks.
- These runs have no declaration, except `make drift-part2` and
  `make drift-verdicts`. Their records give `declaration: null`
  and name in `read_from` the file whose sources and seed they read. The
  records committed before 2026-12-02 evening name that file as
  `declaration`.

## `make gt-backends`

- Code: `implementation/alignment/gt_backends.py`. It feeds nothing.
- Runs every search of the published run of a subset under both
  implementations, in one process, and compares the results whole. Every
  float is compared by `repr`.
- The searches: the measuring pass and each k of the grid; the genuine pairs
  with their candidates, and the impostor pairs.
- Output: `derived/recs/backends/<subset>/record.json`, with the hashes of
  the library, its sources and the toolchain. Exit 1 when a search differs.

## `make gt-diagnose` (E0)

- Code: `implementation/studies/ground_truth/gt_diagnose.py`. It decides nothing.
- Its points are listed in the module docstring. Point 6 reads the outputs
  of attempt 3. Point 9 draws its subsets with the seed of the declaration,
  stream 2.

## `make gt-audit` (E0, step 10)

- Code: `implementation/studies/ground_truth/gt_audit.py`.
- Draws the overlays of step 10 under `derived/recs/audit/<subset>/`, with
  the list in `audit.json`.
- A pair without a ground truth is drawn under the best direct transform at
  the first start tolerances.

## `make gt-pilot` (E0, step 11)

- Code: `implementation/studies/ground_truth/gt_pilot.py`. It feeds nothing.
- Correlates band-passed images over the overlap zone, and patches around
  true pairs and second neighbours.
- Its conventions are the constants at the top of the module. The record
  carries them under `conventions`.
- The separation is `auc@1` of `MAN-metrics.v1`, used as a statistic, not as
  a registered result.

## `make rerun-all`, `make snapshot` and `make snapshot-compare` (refactoring)

- `make rerun-all SESSION=...` runs `scripts/rerun_all.sh`: every target that
  writes a record, one after the other. It moves the new run directories out
  of `runs/` into `derived/snapshots/<session>/`, with the logs and a status
  table, so that the tree stays clean.
- `make snapshot NAME=...` hashes `derived/`: the `result` block of each
  `record.json` and the bytes of every other file.
- `make snapshot-compare A=... B=...` lists what differs; it exits 1 when
  anything does. It also compares the run records of the sessions A and B:
  the `result` block, or the record without its run id, revision and code
  hashes. A refactor must change none of them.
