# The only place a "docker run" invocation is written. A command typed by hand
# is a command that can differ from the one that produced a number.

IMAGE ?= dactyloscopy:dev
LABDATA ?=
FVC_DB1_B ?=

# Under Git Bash, MSYS rewrites a POSIX path in a "-v" argument: "/work"
# becomes "C:/Program Files/Git/work", and the mount silently lands elsewhere.
# MSYS_NO_PATHCONV=1 turns that rewriting off.
DOCKER := MSYS_NO_PATHCONV=1 docker

# "pwd -W" prints the Windows form of the current directory under MSYS and
# fails elsewhere, where plain pwd is already right.
REPO := $(shell pwd -W 2>/dev/null || pwd)

# cygpath -m gives the Windows path with forward slashes, which docker accepts
# and a shell does not mangle. Absent cygpath, LABDATA is passed through.
LABDATA_HOST := $(shell cygpath -m "$(LABDATA)" 2>/dev/null || echo "$(LABDATA)")
FVC_DB1_B_HOST := $(shell cygpath -m "$(FVC_DB1_B)" 2>/dev/null || echo "$(FVC_DB1_B)")

DATA_MOUNTS := -v "$(LABDATA_HOST)/raw:/data/raw:ro" -v "$(LABDATA_HOST)/derived:/data/derived"
REPO_MOUNT := -v "$(REPO):/work"

.DEFAULT_GOAL := help
.PHONY: help image shell test check-tools verify extract compare-extractors ground-truth gt-audit gt-backends gt-diagnose gt-pilot rust rust-descriptor rust-prefilter rust-references descriptor-backends descriptor-pilot e1-levels e1 e1-real development tuning e4-gate e2e3 e2e3-check tuned-step0 tuned-step1 tolerance-area cascade cascade-check reference-backends references-step0 references-check references-step1 references-mcc-step0 references-mcc-step1 references-mcc-one-to-many references-ibm-m3gl-step0 references-ibm-m3gl-step1 drift-terms drift-controlled drift-extracts drift-collapse drift-decompose drift-controlled-ext drift-step1 drift-checks drift-part2 drift-verdicts rerun-all snapshot snapshot-compare

help: ## List the targets
	@echo "Targets:"
	@grep -E '^[a-z][a-z0-9-]*:.*## ' $(MAKEFILE_LIST) | sed 's/:.*## /|/' | awk -F'|' '{ printf "  %-19s %s\n", $$1, $$2 }'
	@echo ""
	@echo "Variables:"
	@echo "  IMAGE        image name and tag (currently $(IMAGE))"
	@echo "  LABDATA      root of the data mounted into the container; required by shell,"
	@echo "               and by verify if the corpus is to be checked"
	@echo "  FVC_DB1_B    directory of FVC2002 Db1_b images; required by check-tools"

image: ## Build the image and print its digest
	$(DOCKER) build -t "$(IMAGE)" .
	@echo ""
	@echo "image id:"
	@docker image inspect "$(IMAGE)" --format '{{.Id}}'
	@echo "base, as pinned in the Dockerfile:"
	@grep '^FROM' Dockerfile

shell: ## Interactive session in the container, with the data mounted
	@if [ -z "$(LABDATA)" ]; then \
	  echo "LABDATA is not set, so nothing was started."; \
	  echo ""; \
	  echo "It names the root the data is mounted from, and the container"; \
	  echo "expects this layout under it:"; \
	  echo ""; \
	  echo "  \$$LABDATA/raw        mounted read-only at /data/raw"; \
	  echo "  \$$LABDATA/derived    mounted read-write at /data/derived"; \
	  echo ""; \
	  echo "Set it for one command:"; \
	  echo ""; \
	  echo "  LABDATA=/path/to/labdata make shell"; \
	  echo ""; \
	  echo "or export it in the shell. See .env.example for the layout."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm -it $(REPO_MOUNT) $(DATA_MOUNTS) -w /work "$(IMAGE)" bash

# There is a suite now, so pytest's exit 5 — it collected nothing — is no
# longer the expected state and is not swallowed. It would mean the mount, the
# working directory or the suite itself is wrong, and that is a failure worth
# stopping on rather than a message.
test: rust rust-descriptor rust-prefilter rust-references ## Build the kernels, then run pytest in the container; needs no data
	$(DOCKER) run --rm $(REPO_MOUNT) -w /work "$(IMAGE)" python -m pytest tests

# LABDATA is optional here. Without it, verify prints the corpus checks as not
# run; with it, verify checks every listed digest. A skip is never a pass.
verify: ## Verify every manifest against what it names; LABDATA adds the corpus
	@if [ -n "$(LABDATA)" ]; then \
	  $(DOCKER) run --rm $(REPO_MOUNT) -v "$(LABDATA_HOST)/raw:/data/raw:ro" \
	    -w /work -e LABDATA=/data "$(IMAGE)" python3 scripts/verify_manifests.py; \
	else \
	  $(DOCKER) run --rm $(REPO_MOUNT) -w /work "$(IMAGE)" \
	    python3 scripts/verify_manifests.py; \
	fi

check-tools: ## Verify the tools in the image against manifests/MAN-tools.v2.json
	@if [ -z "$(FVC_DB1_B)" ]; then \
	  echo "FVC_DB1_B is not set, so nothing was checked."; \
	  echo ""; \
	  echo "It names the directory holding the FVC2002 Db1_b images, which the"; \
	  echo "fixture in manifests/MAN-tools.v2.json was recorded against:"; \
	  echo ""; \
	  echo "  make check-tools FVC_DB1_B=/path/to/FVC2002/Dbs/Db1_b"; \
	  echo ""; \
	  echo "The directory is mounted read-only and no layout under LABDATA is"; \
	  echo "assumed: that is not decided yet."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) -v "$(FVC_DB1_B_HOST):/fixture:ro" -w /work "$(IMAGE)" bash scripts/check_tools.sh /fixture

# The image carries no git. What a run record needs from the tree - the
# revision, whether it was dirty, the branch - is read here on the host and
# handed across in the environment, so the record can say where its code
# came from. Typed by hand without these, the record forms but marks itself
# provisional; the Makefile is the only place they are set, which is why a run
# that supports a claim is started from here.
RUN_CODE_REVISION := $(shell git rev-parse HEAD 2>/dev/null)
RUN_TREE_DIRTY := $(shell git status --porcelain 2>/dev/null | wc -l | tr -d ' ')
RUN_BRANCH := $(shell git rev-parse --abbrev-ref HEAD 2>/dev/null)
RUN_IMAGE_ID := $(shell $(DOCKER) image inspect --format '{{.Id}}' "$(IMAGE)" 2>/dev/null)
PROVENANCE := -e RUN_CODE_REVISION="$(RUN_CODE_REVISION)" \
  -e RUN_TREE_DIRTY="$(RUN_TREE_DIRTY)" -e RUN_BRANCH="$(RUN_BRANCH)" \
  -e RUN_IMAGE_ID="$(RUN_IMAGE_ID)"

EXTRACTOR ?= mindtct

# The implementation of the E0 search: rust (the default) or numpy, the
# reference. Both give the same results; make gt-backends checks it.
GT_BACKEND ?= rust

# The Rust kernels are built in the official Rust image, pinned by digest,
# into build/, and the Python code loads them with ctypes. The image that
# runs the experiments does not change. A kernel takes only the crates of the
# tree, by path, so the build needs no network.
RUST_IMAGE := rust:slim-bookworm@sha256:bb875b0f8ce726053e259034848c471840e96bfe591fd52556178ae9a05e6126

rust: ## Build the Rust kernels into build/
	$(DOCKER) run --rm $(REPO_MOUNT) -w /work/implementation/alignment/kernel -e CARGO_TARGET_DIR=/work/build/target \
	  "$(RUST_IMAGE)" sh -c 'cargo build --release --locked --offline \
	  && mkdir -p /work/build \
	  && cp /work/build/target/release/libgt_kernels.so /work/build/libgt_kernels.so \
	  && { echo "image $(RUST_IMAGE)"; rustc -V; cargo -V; } > /work/build/TOOLCHAIN'

# Each kernel is a library of its own, for the module that loads it.
rust-descriptor: ## Build the descriptor kernel into build/
	$(DOCKER) run --rm $(REPO_MOUNT) -w /work/implementation/descriptor/kernel -e CARGO_TARGET_DIR=/work/build/target \
	  "$(RUST_IMAGE)" sh -c 'cargo build --release --locked --offline \
	  && mkdir -p /work/build \
	  && cp /work/build/target/release/libdescriptor.so /work/build/libdescriptor.so \
	  && { echo "image $(RUST_IMAGE)"; rustc -V; cargo -V; } > /work/build/descriptor-TOOLCHAIN'

rust-prefilter: ## Build the E4 search kernel into build/
	$(DOCKER) run --rm $(REPO_MOUNT) -w /work/implementation/alignment/kernel_prefilter -e CARGO_TARGET_DIR=/work/build/target \
	  "$(RUST_IMAGE)" sh -c 'cargo build --release --locked --offline \
	  && mkdir -p /work/build \
	  && cp /work/build/target/release/libprefilter.so /work/build/libprefilter.so \
	  && { echo "image $(RUST_IMAGE)"; rustc -V; cargo -V; } > /work/build/prefilter-TOOLCHAIN'

rust-references: ## Build the Jiang-Yau, Hough and MCC kernels into build/
	$(DOCKER) run --rm $(REPO_MOUNT) -w /work/implementation/references/kernel -e CARGO_TARGET_DIR=/work/build/target \
	  "$(RUST_IMAGE)" sh -c 'cargo build --release --locked --offline \
	  && mkdir -p /work/build \
	  && cp /work/build/target/release/libreferences.so /work/build/libreferences.so \
	  && { echo "image $(RUST_IMAGE)"; rustc -V; cargo -V; } > /work/build/references-TOOLCHAIN'

extract: ## Extract SUBSET with EXTRACTOR and keep the templates under LABDATA/derived/minutiae
	@if [ -z "$(LABDATA)" ] || [ -z "$(SUBSET)" ]; then \
	  echo "LABDATA and SUBSET are both required, for example:"; \
	  echo ""; \
	  echo "  make extract LABDATA=/path/to/labdata SUBSET=fvc2002/DB1_B"; \
	  echo "  make extract LABDATA=/path/to/labdata SUBSET=fvc2002/DB1_B EXTRACTOR=iso-extract"; \
	  echo ""; \
	  echo "The templates go to \$$LABDATA/derived/minutiae/<subset>_<extractor>."; \
	  echo "A second run compares its templates with the kept ones."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.extraction extract "$(SUBSET)" "$(EXTRACTOR)"

compare-extractors: ## Compare the mindtct and iso-extract templates of SUBSET, with no transform
	@if [ -z "$(LABDATA)" ] || [ -z "$(SUBSET)" ]; then \
	  echo "LABDATA and SUBSET are both required, for example:"; \
	  echo ""; \
	  echo "  make compare-extractors LABDATA=/path/to/labdata SUBSET=fvc2002/DB1_B"; \
	  echo ""; \
	  echo "Run make extract for both extractors first."; \
	  echo "The record goes to \$$LABDATA/derived/checks/."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.extraction compare "$(SUBSET)"

ground-truth: ## Build the E0 ground truth of SUBSET under LABDATA/derived/recs/gt
	@if [ -z "$(LABDATA)" ] || [ -z "$(SUBSET)" ]; then \
	  echo "LABDATA and SUBSET are both required, for example:"; \
	  echo ""; \
	  echo "  make ground-truth LABDATA=/path/to/labdata SUBSET=fvc2002/DB1_B"; \
	  echo ""; \
	  echo "Run make extract for both extractors first. The rules are in"; \
	  echo "experiments/E0-ground-truth.toml."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  -e GT_BACKEND="$(GT_BACKEND)" \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.studies.ground_truth run "$(SUBSET)"

gt-backends: ## Compare the Rust and numpy searches of the E0 run of SUBSET
	@if [ -z "$(LABDATA)" ] || [ -z "$(SUBSET)" ]; then \
	  echo "LABDATA and SUBSET are both required, for example:"; \
	  echo ""; \
	  echo "  make gt-backends LABDATA=/path/to/labdata SUBSET=fvc2002/DB1_B"; \
	  echo ""; \
	  echo "Run make ground-truth first."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.alignment backends "$(SUBSET)"

descriptor-backends: ## Compare the Rust descriptor with its numpy check on fvc2002/DB1_B
	@if [ -z "$(LABDATA)" ]; then \
	  echo "LABDATA is required, for example:"; \
	  echo ""; \
	  echo "  make descriptor-backends LABDATA=/path/to/labdata"; \
	  echo ""; \
	  echo "The check runs on fvc2002/DB1_B only. Run make extract with both extractors first."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.descriptor backends fvc2002/DB1_B

descriptor-pilot: ## Time the descriptor on fvc2002/DB1_B and estimate the loads to come
	@if [ -z "$(LABDATA)" ]; then \
	  echo "LABDATA is required, for example:"; \
	  echo ""; \
	  echo "  make descriptor-pilot LABDATA=/path/to/labdata"; \
	  echo ""; \
	  echo "The pilot runs on fvc2002/DB1_B only. Run it on a machine that runs nothing else."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.studies.development descriptor-pilot fvc2002/DB1_B

e1-levels: ## Measure the E1 levels from the frozen E0 run of fvc2002/DB1_B
	@if [ -z "$(LABDATA)" ]; then \
	  echo "LABDATA is required, for example:"; \
	  echo ""; \
	  echo "  make e1-levels LABDATA=/path/to/labdata"; \
	  echo ""; \
	  echo "It reads the E0 run of fvc2002/DB1_B only."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.studies.e1 levels fvc2002/DB1_B

e1: ## Run E1 on fvc2002/DB1_B: the six variants against known copies
	@if [ -z "$(LABDATA)" ]; then \
	  echo "LABDATA is required, for example:"; \
	  echo ""; \
	  echo "  make e1 LABDATA=/path/to/labdata"; \
	  echo ""; \
	  echo "It runs on fvc2002/DB1_B only, after make e1-levels."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.studies.e1 run fvc2002/DB1_B

e1-real: ## Run step 6 of E1: the six variants on the real pairs of fvc2002/DB1_B
	@if [ -z "$(LABDATA)" ]; then \
	  echo "LABDATA is required, for example:"; \
	  echo ""; \
	  echo "  make e1-real LABDATA=/path/to/labdata"; \
	  echo ""; \
	  echo "It runs on fvc2002/DB1_B only, after make e1."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.studies.e1 real fvc2002/DB1_B

development: ## Run Part A of Brief RECS-4 on fvc2002/DB1_B: development, report only
	@if [ -z "$(LABDATA)" ]; then \
	  echo "LABDATA is required, for example:"; \
	  echo ""; \
	  echo "  make development LABDATA=/path/to/labdata"; \
	  echo ""; \
	  echo "It runs on fvc2002/DB1_B only, after make e1-real."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.studies.development run fvc2002/DB1_B

tuning: ## Run step 0 of experiments/E2E3-DB1A.toml: the extended grid on fvc2002/DB1_B
	@if [ -z "$(LABDATA)" ]; then \
	  echo "LABDATA is required, for example:"; \
	  echo ""; \
	  echo "  make tuning LABDATA=/path/to/labdata"; \
	  echo ""; \
	  echo "It runs on fvc2002/DB1_B only, after the owner approves the declaration."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.studies.e2e3 tuning

e4-gate: ## Run step 0b of experiments/E2E3-DB1A.toml: the E4 search against E0 on fvc2002/DB1_B
	@if [ -z "$(LABDATA)" ]; then \
	  echo "LABDATA is required, for example:"; \
	  echo ""; \
	  echo "  make e4-gate LABDATA=/path/to/labdata"; \
	  echo ""; \
	  echo "It runs on fvc2002/DB1_B only, after the owner approves the declaration."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.studies.e2e3 e4-gate

e2e3: ## Run step 1 of experiments/E2E3-DB1A.toml: E2, E3 and E4 on fvc2002/DB1_A, once
	@if [ -z "$(LABDATA)" ]; then \
	  echo "LABDATA is required, for example:"; \
	  echo ""; \
	  echo "  make e2e3 LABDATA=/path/to/labdata"; \
	  echo ""; \
	  echo "It runs from a clean tree, after step 0 and step 0b are committed."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.studies.e2e3 run fvc2002/DB1_A

e2e3-check: ## Check the code of step 1 on fvc2002/DB1_B; no tracked file
	@if [ -z "$(LABDATA)" ]; then \
	  echo "LABDATA is required, for example:"; \
	  echo ""; \
	  echo "  make e2e3-check LABDATA=/path/to/labdata"; \
	  echo ""; \
	  echo "It runs after step 0 and step 0b, and writes under derived/recs/e2e3-check."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.studies.e2e3 run fvc2002/DB1_B

tuned-step0: ## Run step 0 of experiments/E2E3-DB1A-tuned.toml on fvc2002/DB1_B
	@if [ -z "$(LABDATA)" ]; then \
	  echo "LABDATA is required, for example:"; \
	  echo ""; \
	  echo "  make tuned-step0 LABDATA=/path/to/labdata"; \
	  echo ""; \
	  echo "It runs on fvc2002/DB1_B, after the owner approves the declaration."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.studies.e2e3 tuned step0

tuned-step1: ## Run step 1 of experiments/E2E3-DB1A-tuned.toml on fvc2002/DB1_A, once
	@if [ -z "$(LABDATA)" ]; then \
	  echo "LABDATA is required, for example:"; \
	  echo ""; \
	  echo "  make tuned-step1 LABDATA=/path/to/labdata"; \
	  echo ""; \
	  echo "It runs from a clean tree, after step 0 is committed."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.studies.e2e3 tuned step1

tolerance-area: ## The tolerance area on fvc2002/DB1_B: an analysis after the result
	@if [ -z "$(LABDATA)" ]; then \
	  echo "LABDATA is required, for example:"; \
	  echo ""; \
	  echo "  make tolerance-area LABDATA=/path/to/labdata"; \
	  echo ""; \
	  echo "It runs on fvc2002/DB1_B only and reads the committed grids."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.studies.e2e3 tolerance-area

cascade: ## The cascade of experiments/CASCADE-DB1A.toml on fvc2002/DB1_A, once
	@if [ -z "$(LABDATA)" ]; then \
	  echo "LABDATA is required, for example:"; \
	  echo ""; \
	  echo "  make cascade LABDATA=/path/to/labdata"; \
	  echo ""; \
	  echo "It runs from a clean tree and reads the recorded E4 outputs."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.studies.cascade run fvc2002/DB1_A

cascade-check: ## Check the code of the cascade on fvc2002/DB1_B; no tracked file
	@if [ -z "$(LABDATA)" ]; then \
	  echo "LABDATA is required, for example:"; \
	  echo ""; \
	  echo "  make cascade-check LABDATA=/path/to/labdata"; \
	  echo ""; \
	  echo "It writes under derived/recs/cascade/fvc2002_DB1_B."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.studies.cascade run fvc2002/DB1_B

reference-backends: ## Compare the Rust reference kernels with their numpy references on fvc2002/DB1_B
	@if [ -z "$(LABDATA)" ]; then \
	  echo "LABDATA is required, for example:"; \
	  echo ""; \
	  echo "  make reference-backends LABDATA=/path/to/labdata"; \
	  echo ""; \
	  echo "The check runs on fvc2002/DB1_B only."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.references backends fvc2002/DB1_B

references-step0: ## Step 0 of Brief RECS-6 on fvc2002/DB1_B: choose c and m
	@if [ -z "$(LABDATA)" ]; then \
	  echo "LABDATA is required, for example:"; \
	  echo ""; \
	  echo "  make references-step0 LABDATA=/path/to/labdata"; \
	  echo ""; \
	  echo "It runs on fvc2002/DB1_B only."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.studies.references step0

references-check: ## Step 1 of experiments/REFERENCES-DB1A.toml on fvc2002/DB1_B, the check before approval
	@if [ -z "$(LABDATA)" ]; then \
	  echo "LABDATA is required, for example:"; \
	  echo ""; \
	  echo "  make references-check LABDATA=/path/to/labdata"; \
	  echo ""; \
	  echo "It runs on fvc2002/DB1_B and gives the direction of each prediction."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.studies.references step1 fvc2002/DB1_B

references-step1: ## Step 1 of experiments/REFERENCES-DB1A.toml on fvc2002/DB1_A, once, after approved
	@if [ -z "$(LABDATA)" ]; then \
	  echo "LABDATA is required, for example:"; \
	  echo ""; \
	  echo "  make references-step1 LABDATA=/path/to/labdata"; \
	  echo ""; \
	  echo "It runs from a clean tree after the DB1_B check is committed."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.studies.references step1 fvc2002/DB1_A

references-mcc-step0: ## Step 0 of Brief RECS-8 on fvc2002/DB1_B: MCC, the check before approval
	@if [ -z "$(LABDATA)" ]; then \
	  echo "LABDATA is required, for example:"; \
	  echo ""; \
	  echo "  make references-mcc-step0 LABDATA=/path/to/labdata"; \
	  echo ""; \
	  echo "It runs on fvc2002/DB1_B and gives the direction of each prediction."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.studies.references mcc fvc2002/DB1_B

references-mcc-step1: ## Step 1 of experiments/REFERENCES-MCC-DB1A.toml on fvc2002/DB1_A, once, after approved
	@if [ -z "$(LABDATA)" ]; then \
	  echo "LABDATA is required, for example:"; \
	  echo ""; \
	  echo "  make references-mcc-step1 LABDATA=/path/to/labdata"; \
	  echo ""; \
	  echo "It runs from a clean tree after the DB1_B check is committed."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.studies.references mcc fvc2002/DB1_A

references-mcc-one-to-many: ## p* of the MCC run on fvc2002/DB1_A in 1:N, from its recorded times; post hoc
	@if [ -z "$(LABDATA)" ]; then \
	  echo "LABDATA is required, for example:"; \
	  echo ""; \
	  echo "  make references-mcc-one-to-many LABDATA=/path/to/labdata"; \
	  echo ""; \
	  echo "It reads only the files of the committed MCC run on fvc2002/DB1_A."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.studies.references mcc-one-to-many

references-ibm-m3gl-step0: ## Step 0 of Brief RECS-9 on fvc2002/DB1_B: the IBM order and M3gl, the check
	@if [ -z "$(LABDATA)" ]; then \
	  echo "LABDATA is required, for example:"; \
	  echo ""; \
	  echo "  make references-ibm-m3gl-step0 LABDATA=/path/to/labdata"; \
	  echo ""; \
	  echo "It runs on fvc2002/DB1_B and gives the direction of each prediction."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.studies.references ibm-m3gl fvc2002/DB1_B

references-ibm-m3gl-step1: ## Step 1 of experiments/REFERENCES-IBM-M3GL-DB1A.toml on fvc2002/DB1_A, once, after approved
	@if [ -z "$(LABDATA)" ]; then \
	  echo "LABDATA is required, for example:"; \
	  echo ""; \
	  echo "  make references-ibm-m3gl-step1 LABDATA=/path/to/labdata"; \
	  echo ""; \
	  echo "It runs from a clean tree after the DB1_B check is committed."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.studies.references ibm-m3gl fvc2002/DB1_A

drift-terms: ## Brief RECS-7, Part 1: the terms of the centroid drift of SUBSET
	@if [ -z "$(LABDATA)" ] || [ -z "$(SUBSET)" ]; then \
	  echo "LABDATA and SUBSET are both required, for example:"; \
	  echo ""; \
	  echo "  make drift-terms LABDATA=/path/to/labdata SUBSET=fvc2002/DB1_B"; \
	  echo ""; \
	  echo "Run fvc2002/DB1_B first, then fvc2002/DB1_A."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.studies.drift terms "$(SUBSET)"

drift-controlled: ## Brief RECS-7, Part 2: the controlled displacement of the centre on fvc2002/DB1_B
	@if [ -z "$(LABDATA)" ]; then \
	  echo "LABDATA is required, for example:"; \
	  echo ""; \
	  echo "  make drift-controlled LABDATA=/path/to/labdata"; \
	  echo ""; \
	  echo "It runs on fvc2002/DB1_B only."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.studies.drift controlled

drift-extracts: ## Brief RECS-7: two extracts from the recorded drift runs on fvc2002/DB1_B
	@if [ -z "$(LABDATA)" ]; then \
	  echo "LABDATA is required, for example:"; \
	  echo ""; \
	  echo "  make drift-extracts LABDATA=/path/to/labdata"; \
	  echo ""; \
	  echo "It reads the recorded files of make drift-terms and make drift-controlled."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.studies.drift extracts

drift-collapse: ## Brief RECS-7: the collapse check of link 3 on the recorded comparisons of fvc2002/DB1_B
	@if [ -z "$(LABDATA)" ]; then \
	  echo "LABDATA is required, for example:"; \
	  echo ""; \
	  echo "  make drift-collapse LABDATA=/path/to/labdata"; \
	  echo ""; \
	  echo "It reads the recorded comparisons of make drift-controlled."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.studies.drift collapse

drift-decompose: ## Brief RECS-7: the two halves of the model of link 3 on the recorded comparisons of fvc2002/DB1_B
	@if [ -z "$(LABDATA)" ]; then \
	  echo "LABDATA is required, for example:"; \
	  echo ""; \
	  echo "  make drift-decompose LABDATA=/path/to/labdata"; \
	  echo ""; \
	  echo "It reads the recorded comparisons of make drift-controlled."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.studies.drift decompose

drift-controlled-ext: ## Brief RECS-7B, Step 1b: Part 2 on fvc2002/DB1_B with the extended recording
	@if [ -z "$(LABDATA)" ]; then \
	  echo "LABDATA is required, for example:"; \
	  echo ""; \
	  echo "  make drift-controlled-ext LABDATA=/path/to/labdata"; \
	  echo ""; \
	  echo "It stops when the fields of the first recording are not byte-identical."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.studies.drift controlled-ext

drift-step1: ## Brief RECS-7B, Step 1: the truncated sides, the Step 1b report and the Step 1c extracts on fvc2002/DB1_B
	@if [ -z "$(LABDATA)" ]; then \
	  echo "LABDATA is required, for example:"; \
	  echo ""; \
	  echo "  make drift-step1 LABDATA=/path/to/labdata"; \
	  echo ""; \
	  echo "It runs after the record of make drift-controlled-ext is committed."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.studies.drift step1

drift-checks: ## Brief RECS-7B: the checks of P14 and P12 on the recorded comparisons of fvc2002/DB1_B
	@if [ -z "$(LABDATA)" ]; then \
	  echo "LABDATA is required, for example:"; \
	  echo ""; \
	  echo "  make drift-checks LABDATA=/path/to/labdata"; \
	  echo ""; \
	  echo "It reads the recorded comparisons of make drift-controlled."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.studies.drift checks

drift-part2: ## experiments/RECS7-part2-DB1A.toml: the declared Part 2 of SUBSET with the Step 1d record
	@if [ -z "$(LABDATA)" ] || [ -z "$(SUBSET)" ]; then \
	  echo "LABDATA and SUBSET are both required, for example:"; \
	  echo ""; \
	  echo "  make drift-part2 LABDATA=/path/to/labdata SUBSET=fvc2002/DB1_B"; \
	  echo ""; \
	  echo "It needs the declaration approved; fvc2002/DB1_A also needs a clean tree."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.studies.drift part2 "$(SUBSET)"

drift-verdicts: ## experiments/RECS7-part2-DB1A.toml: the verdicts of P1-P18 on the declared Part 2 of SUBSET
	@if [ -z "$(LABDATA)" ] || [ -z "$(SUBSET)" ]; then \
	  echo "LABDATA and SUBSET are both required, for example:"; \
	  echo ""; \
	  echo "  make drift-verdicts LABDATA=/path/to/labdata SUBSET=fvc2002/DB1_A"; \
	  echo ""; \
	  echo "It reads the committed record of make drift-part2 for SUBSET."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.studies.drift verdicts "$(SUBSET)"

gt-audit: ## Draw the E0 audit overlays of SUBSET under LABDATA/derived/recs/audit
	@if [ -z "$(LABDATA)" ] || [ -z "$(SUBSET)" ]; then \
	  echo "LABDATA and SUBSET are both required, for example:"; \
	  echo ""; \
	  echo "  make gt-audit LABDATA=/path/to/labdata SUBSET=fvc2002/DB1_B"; \
	  echo ""; \
	  echo "Run make ground-truth first."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  "$(IMAGE)" python3 -m implementation.studies.ground_truth audit "$(SUBSET)"

gt-diagnose: ## Diagnose the E0 run of SUBSET under LABDATA/derived/recs/diagnose
	@if [ -z "$(LABDATA)" ] || [ -z "$(SUBSET)" ]; then \
	  echo "LABDATA and SUBSET are both required, for example:"; \
	  echo ""; \
	  echo "  make gt-diagnose LABDATA=/path/to/labdata SUBSET=fvc2002/DB1_B"; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  "$(IMAGE)" python3 -m implementation.studies.ground_truth diagnose "$(SUBSET)"

gt-pilot: ## Run the E0 image pilot of SUBSET under LABDATA/derived/recs/pilot
	@if [ -z "$(LABDATA)" ] || [ -z "$(SUBSET)" ]; then \
	  echo "LABDATA and SUBSET are both required, for example:"; \
	  echo ""; \
	  echo "  make gt-pilot LABDATA=/path/to/labdata SUBSET=fvc2002/DB1_B"; \
	  echo ""; \
	  echo "Run make ground-truth first."; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  $(PROVENANCE) "$(IMAGE)" python3 -m implementation.studies.ground_truth pilot "$(SUBSET)"

rerun-all: ## Run every target that writes a record, for the snapshot SESSION before or after a refactor
	@if [ -z "$(LABDATA)" ] || [ -z "$(SESSION)" ]; then \
	  echo "LABDATA and SESSION are both required, for example:"; \
	  echo ""; \
	  echo "  make rerun-all LABDATA=/path/to/labdata SESSION=before-layout"; \
	  echo ""; \
	  echo "Then make snapshot NAME=before-layout. Logs go to LABDATA/derived/snapshots."; \
	  exit 1; \
	fi
	LABDATA="$(LABDATA)" bash scripts/rerun_all.sh "$(SESSION)"

snapshot: ## Take the snapshot NAME of LABDATA/derived: result blocks and file contents
	@if [ -z "$(LABDATA)" ] || [ -z "$(NAME)" ]; then \
	  echo "LABDATA and NAME are both required, for example:"; \
	  echo ""; \
	  echo "  make snapshot LABDATA=/path/to/labdata NAME=before-layout"; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  "$(IMAGE)" python3 scripts/snapshot.py take "$(NAME)"

snapshot-compare: ## Compare the snapshots A and B; exit 1 when they differ
	@if [ -z "$(LABDATA)" ] || [ -z "$(A)" ] || [ -z "$(B)" ]; then \
	  echo "LABDATA, A and B are required, for example:"; \
	  echo ""; \
	  echo "  make snapshot-compare LABDATA=/path/to/labdata A=before-layout B=after-layout"; \
	  exit 1; \
	fi
	$(DOCKER) run --rm $(REPO_MOUNT) $(DATA_MOUNTS) -w /work -e LABDATA=/data \
	  "$(IMAGE)" python3 scripts/snapshot.py compare "$(A)" "$(B)"

