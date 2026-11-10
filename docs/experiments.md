# Experiments

This note is the design of the experiment platform. The platform is
engineering: it declares, runs, watches and shows experiments. It computes no
number that a claim cites. A run that it makes is a matching run, and its
record has the composition that `run_record.compose()` writes.

## Declarations

A declaration is one TOML file in `experiments/`, named `<id>-<slug>.toml`.
`implementation/library/experiments.py` reads it with `tomllib` and refuses a
declaration that has a defect.

| key | value |
|---|---|
| `id` | `EXP-nnn`; the file name starts with it |
| `question` | text |
| `procedure` | `matching`, the only procedure |
| `declared` | the date of the declaration |
| `declared_after_runs` | `true` when the runs came first; `false` when absent |
| `declared_note` | text; optional |
| `[fixed]` | keys of the vocabulary, one value each |
| `[vary]` | keys of the vocabulary, a list of values each |

The vocabulary is `dataset`, `protocol`, `matcher`, `extractor` and
`metrics`. Each key occurs once, in `[fixed]` or in `[vary]`. `metrics` is
always fixed, because one run computes every metric that it names. The code
refuses a key outside the vocabulary, at the top, in `[fixed]` and in `[vary]`.

## Cells

A declaration expands into one cell for each combination of its varied
values. The first varied key changes slowest. A cell id gives each varied
key as `key=value`, joined by commas. A slash in a value becomes an
underscore, for example `dataset=fvc2002_DB1_A,extractor=mindtct`.

## Content

Each value of a cell resolves to content through the manifests:

| key | content | source |
|---|---|---|
| `dataset` | sha256 of the checksum list of the subset | `MAN-fvc2002.v1` |
| `protocol` | sha256 of the `.MFR` and `.MFA` index files for the letter of the subset | `MAN-fvc2002.v1` |
| `matcher` | sha256 of the binary, and the flags | `MAN-tools.v2` |
| `extractor` | sha256 of the binary and of its library, the flags, and the conversion that `matching.measure()` applies | `MAN-tools.v2`, `matching.py` |
| `metrics` | the version, and sha256 of the definition text | `MAN-metrics.v1` |

`organisers-lists` is the only protocol value. The code refuses a value that
the matching procedure cannot run.

A record matches a cell when it carries the same content for each key. A
record can carry more metrics than the cell names. A record of the first
composition has no `extractor` field and no `matcher` field. For such a
record, the matcher is the tool in `tools` that `matching.MATCHER` names, and
the extractor is the other tool.

## Family digest

The family digest is sha256 over the canonical JSON of the content of the
fixed keys. It groups runs for display only, and it does not decide `M-2`.

## Status

`make status LABDATA=<root>` runs in the container. It mounts
`$LABDATA/derived` read-only, and prints each cell of each declaration with
its status and its records.

| status | meaning |
|---|---|
| `ok` | a record matches the cell, and each matching record re-derives equal |
| `broken` | a matching record does not re-derive equal |
| `missing` | no record matches the cell |

"Re-derives equal" means that every check of `run_record.rederive()` holds.
When a cell has two or more records, the status compares each later record
with the first. It compares the pairs, the scores, the minutia counts and
the metric values as doubles. The status also lists the records under
`runs/` that no cell claims.

## Not now

These items stay open. The platform does not decide them.

- A new record schema label. The records keep `INV-017 candidate 1`.
- `M-2`. The family digest groups runs for display only.
- The comparison as a recorded run.
- A record for a failed run.
- `make demo`, CI, and procedures other than matching.
