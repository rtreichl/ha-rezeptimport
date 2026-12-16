#!/usr/bin/env bash
set -euo pipefail

worker=custom_components/rezeptimport/worker/codexinha-worker.sh
schema="$PWD/custom_components/rezeptimport/worker/rezept.schema.json"
job=$(mktemp -d)
trap 'rm -rf -- "$job"' EXIT

# Load just the nutrition function, without starting the production queue.
source <(sed -n '/^estimate_nutrition() {/,/^}/p' "$worker")
timeout() {
  local output
  while [[ $1 != -o ]]; do shift; done
  output=$2
  cat >/dev/null
  printf '%s\n' '{"calories":420,"proteinContent":25,"carbohydrateContent":54,"fatContent":11}' > "$output"
}

cat > "$job/codex.tmp" <<'JSON'
{"portionen":4,"zutaten":[{"name":"Reis","menge":400}],"geschaetzte_naehrwerte":{"calories":null,"proteinContent":30},"pruefhinweise":[]}
JSON
estimate_nutrition "$job"
jq -e '.geschaetzte_naehrwerte == {"calories":420,"proteinContent":30,"carbohydrateContent":54,"fatContent":11}' "$job/codex.tmp"

jq '.portionen = null | .geschaetzte_naehrwerte = {}' "$job/codex.tmp" > "$job/no-portions"
cp "$job/no-portions" "$job/codex.tmp"
estimate_nutrition "$job"
cmp "$job/no-portions" "$job/codex.tmp"

cat > "$job/with-sources" <<'JSON'
{"portionen":4,"zutaten":[{"name":"Reis","menge":400}],"geschaetzte_naehrwerte":{},"quellnaehrwerte":[{"feld":"Brennwert","wert":"1.250 kcal","bezug":"pro Rezept"},{"feld":"Eiweiß","wert":"25 g","bezug":"pro Portion"},{"feld":"Kohlenhydrate","wert":"54 g","bezug":"je Portion"},{"feld":"Fett","wert":"11 g","bezug":"pro Portion"}],"pruefhinweise":[]}
JSON
cp "$job/with-sources" "$job/codex.tmp"
estimate_nutrition "$job"
cmp "$job/with-sources" "$job/codex.tmp"

jq '.quellnaehrwerte[0].bezug = "pro 100 g"' "$job/with-sources" > "$job/codex.tmp"
estimate_nutrition "$job"
jq -e '.geschaetzte_naehrwerte.calories == 420' "$job/codex.tmp"
