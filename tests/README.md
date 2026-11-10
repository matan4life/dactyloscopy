# tests/

Tests, run by `pytest` in the image that `make image` builds. `make test` runs them, and they need no data.
A test checks a property that could be wrong: exact bytes where the bytes are stable, and a stated tolerance where they are not (`quality/REF-013` decision 2).
A test makes its inputs from constants that it states, or reads a manifest or a declaration in the tree.
Modules with a test: `angle_conventions_statistics`, `corpus`, `corpus_inventory`, `experiments`, `iso_xyt`, `manifest_verify`, `matching` and `pool`.
`test_iso_extract.py` drives the binary built from `implementation/tools/iso-extract.c`.
The other modules have no test. Commit 8fb8443 checked the measurement modules by a re-run of their records. No refinement and no issue has decided since whether they get tests.
Not here: a corpus image, a minutia, a template, a fixture outside the tree, or a test whose failure would not matter.
