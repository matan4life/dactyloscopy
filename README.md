# Dactyloscopy

A laboratory for fingerprint matching: declare an experiment, run it with one command, watch it, and get a report.
Every number traces to the data, the tools, the metric definition and the code revision that made it.
Start with `make image`, then `make test`. `make help` lists every target.
Declarations are in `experiments/`, run records in `runs/`, and the design in `docs/experiments.md`.
Input data stays outside the tree, under `$LABDATA` (`.env.example`). Never commit an image, a minutia or a template (`SECURITY.md`).
The image builds NBIS 5.0.0 and FingerJetFXOSE from pinned sources (`Dockerfile`). This repository distributes neither.
This product includes the DigitalPersona FingerJetFX OSE fingerprint feature extractor. (http://digitalpersona.com/fingerjetfx)
Code is MIT (`LICENSE`). Everything else is CC BY 4.0 (`LICENSES/CC-BY-4.0.txt`). Cite with `CITATION.cff`.
