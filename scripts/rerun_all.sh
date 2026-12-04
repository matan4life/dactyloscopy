#!/usr/bin/env bash
# Run every make target that writes a record, one after the other, for a
# snapshot before and after a refactor (docs/experiments.md). After each target the new
# untracked run directories move out of runs/ into the session, so that the
# tree stays clean for the targets that refuse a dirty one.
#
# Usage: scripts/rerun_all.sh <session>, with LABDATA set. Run it through
# `make rerun-all SESSION=...`; then `make snapshot NAME=<session>`.
# The logs and a status table go to $LABDATA/derived/snapshots/<session>/.
set -u
session="${1:?usage: scripts/rerun_all.sh <session>}"
: "${LABDATA:?LABDATA is required}"
export MSYS_NO_PATHCONV=1
repo="$(git rev-parse --show-toplevel)"
dest="$LABDATA/derived/snapshots/$session"
if [ -e "$dest" ]; then
  echo "$dest exists; choose another session name" >&2
  exit 2
fi
mkdir -p "$dest/logs" "$dest/runs"
status="$dest/status.tsv"
printf 'n\ttarget\tvariables\texit\tseconds\n' > "$status"

targets=(
  "extract SUBSET=fvc2002/DB1_B EXTRACTOR=mindtct"
  "extract SUBSET=fvc2002/DB1_B EXTRACTOR=iso-extract"
  "extract SUBSET=fvc2002/DB1_A EXTRACTOR=mindtct"
  "extract SUBSET=fvc2002/DB1_A EXTRACTOR=iso-extract"
  "compare-extractors SUBSET=fvc2002/DB1_B"
  "compare-extractors SUBSET=fvc2002/DB1_A"
  "ground-truth SUBSET=fvc2002/DB1_B"
  "ground-truth SUBSET=fvc2002/DB1_A"
  "gt-backends SUBSET=fvc2002/DB1_B"
  "gt-audit SUBSET=fvc2002/DB1_B"
  "gt-audit SUBSET=fvc2002/DB1_A"
  "gt-diagnose SUBSET=fvc2002/DB1_B"
  "gt-diagnose SUBSET=fvc2002/DB1_A"
  "descriptor-backends"
  "descriptor-pilot"
  "e1-levels"
  "e1"
  "e1-real"
  "development"
  "tuning"
  "e4-gate"
  "e2e3-check"
  "e2e3"
  "tuned-step0"
  "tuned-step1"
  "tolerance-area"
  "cascade-check"
  "cascade"
  "reference-backends"
  "references-step0"
  "references-check"
  "references-step1"
  "references-mcc-step0"
  "references-mcc-step1"
  "references-mcc-one-to-many"
  "references-ibm-m3gl-step0"
  "references-ibm-m3gl-step1"
  "drift-terms SUBSET=fvc2002/DB1_B"
  "drift-terms SUBSET=fvc2002/DB1_A"
  "drift-controlled"
  "drift-extracts"
  "drift-collapse"
  "drift-decompose"
  "drift-controlled-ext"
  "drift-step1"
  "drift-checks"
  "drift-part2 SUBSET=fvc2002/DB1_B"
  "drift-part2 SUBSET=fvc2002/DB1_A"
  "drift-verdicts SUBSET=fvc2002/DB1_B"
  "drift-verdicts SUBSET=fvc2002/DB1_A"
)

n=0
for entry in "${targets[@]}"; do
  n=$((n + 1))
  read -r target vars <<< "$entry"
  log="$dest/logs/$(printf '%02d' "$n")-$target.log"
  start=$(date +%s)
  # shellcheck disable=SC2086
  make -C "$repo" "$target" LABDATA="$LABDATA" $vars < /dev/null > "$log" 2>&1
  rc=$?
  git -C "$repo" status --porcelain --untracked-files=normal -- runs |
    while read -r code path; do
      if [ "$code" = "??" ]; then
        mv "$repo/${path%/}" "$dest/runs/$(printf '%02d' "$n")-$(basename "${path%/}")"
      fi
    done
  printf '%s\t%s\t%s\t%s\t%s\n' "$n" "$target" "$vars" "$rc" "$(( $(date +%s) - start ))" \
    >> "$status"
  echo "[$n/${#targets[@]}] $target $vars: exit $rc"
done
echo "status: $status"
