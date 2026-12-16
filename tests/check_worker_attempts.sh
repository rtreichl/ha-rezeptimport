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

mkdir "$task/corrupt" "$task/next"
for invalid in '' '{' 'null' '{"status":"liest","versuche":"1"}'; do
  printf '%s' "$invalid" > "$task/corrupt/status.json"
  if begin_attempt "$task/corrupt"; then exit 1; fi
  jq -e '.status == "fehler" and (.meldung | contains("beschädigt"))' "$task/corrupt/status.json"
done
begin_attempt "$task/next"
jq -e '.status == "liest" and .versuche == 1' "$task/next/status.json"

printf '%s\n' '{"status":"liest","versuche":2}' > "$task/status.json"
expected=$(cat "$task/status.json")
ln -s /dev/full "$task/status.tmp"
if (begin_attempt "$task" || true; touch "$task/codex-called"); then
  echo "Worker continued despite a failed status write" >&2
  exit 1
fi
[[ ! -e "$task/codex-called" && $(cat "$task/status.json") == "$expected" ]]
