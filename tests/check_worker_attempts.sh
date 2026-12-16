#!/usr/bin/env bash
set -euo pipefail

task=$(mktemp -d)
trap 'rm -rf -- "$task"' EXIT
source <(sed -n '/^status() {/,/^begin_attempt() {/p' custom_components/rezeptimport/worker/codexinha-worker.sh | sed '$d')
source <(sed -n '/^begin_attempt() {/,/^}/p' custom_components/rezeptimport/worker/codexinha-worker.sh)
for expected in 1 2 3; do
  begin_attempt "$task"
  jq -e --argjson count "$expected" '.status == "liest" and .versuche == $count' "$task/status.json"
done
if begin_attempt "$task"; then exit 1; fi
jq -e '.status == "fehler"' "$task/status.json"
