# runs/

Run records: `runs/<id>/results.json`, with `observation.json` beside it (the pairs, the scores and the minutia counts).
`run_record.compose()` and `run_record.write()` write a record; `scripts/record_run.py` places it here.
The id is `<YYYYMMDD>-<subset>-<extractor>-<matcher>-<revision>`. The two oldest records keep the shorter form `<YYYYMMDD>-<subset>-<revision>`.
A record over 5 MB of observation keeps it under `$LABDATA/derived/observations/<id>/` with its sha256.
Commit each record as one `run:` commit that carries the headline metric in its subject.
Not here: images, minutiae, or any observation from which either could be reconstructed.
