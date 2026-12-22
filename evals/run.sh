#!/usr/bin/env bash
# Banc d'évaluation de /review-gate:audit : rappel sur des défauts plantés, faux positifs sur un
# changement conforme, et stabilité entre exécutions (même résultat à chaque fois ?).
#
# Usage : bash evals/run.sh [projet|all] [defects|clean|all] [exécutions] [parallèle] [budget USD/exécution]
#   défauts : all all 3 2 25
# Modèle de l'orchestrateur : RG_BENCH_MODEL (défaut opus). Arguments d'audit en plus : RG_BENCH_ARGS
# (ex. « --model haiku » pour les agents). Pour un essai bon marché de la mécanique,
# copier le plugin et passer ses agents en « model: haiku » (voir README, section Développement).
# Prérequis : claude (connecté), git, jq, python3. Coûteux : chaque exécution lance des dizaines
# d'agents Opus. Les dépôts de test sont créés dans un dossier temporaire ; rien n'est modifié ici.

set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
PLUGIN="$(cd "$HERE/.." && pwd)"
PROJECT="${1:-all}"; SCENARIO="${2:-all}"; RUNS="${3:-3}"; PARALLEL="${4:-2}"; BUDGET="${5:-25}"
OUT="$HERE/results/$(date +%Y%m%d-%H%M%S)"
WORK=$(mktemp -d); trap 'rm -rf "$WORK"' EXIT
mkdir -p "$OUT"
export GIT_AUTHOR_NAME=bench GIT_AUTHOR_EMAIL=bench@example.invalid
export GIT_COMMITTER_NAME=bench GIT_COMMITTER_EMAIL=bench@example.invalid

projects() { if [ "$PROJECT" = all ]; then for d in "$HERE"/bench/*/; do basename "$d"; done; else echo "$PROJECT"; fi; }
scenarios() { if [ "$SCENARIO" = all ]; then printf 'defects\nclean\n'; else echo "$SCENARIO"; fi; }

one_run() {
  local project="$1" scenario="$2" n="$3"
  local id="$project-$scenario-$n" src="$HERE/bench/$project" repo="$WORK/$project-$scenario-$n"
  mkdir -p "$repo"; cp -R "$src/base/." "$repo/"
  git -C "$repo" init -q -b main && git -C "$repo" add -A && git -C "$repo" commit -q -m base
  git -C "$repo" checkout -q -b feature
  (cd "$src/$scenario" && find . -type f ! -name expected.json) | while read -r f; do
    mkdir -p "$(dirname "$repo/$f")"; cp "$src/$scenario/$f" "$repo/$f"
  done
  git -C "$repo" add -A && git -C "$repo" commit -q -m "feature: $scenario"
  (cd "$repo" && CLAUDE_PROJECT_DIR="$repo" claude -p "/review-gate:audit --base main ${RG_BENCH_ARGS:-}" --model "${RG_BENCH_MODEL:-opus}" \
      --plugin-dir "$PLUGIN" --output-format json --max-budget-usd "$BUDGET" \
      --allowedTools "Read" "Grep" "Glob" "Agent" "Task" "Skill" "Write" \
        "Bash(git:*)" "Bash(python3:*)" "Bash(ls:*)" "Bash(cat:*)" "Bash(grep:*)" "Bash(find:*)" "Bash(head:*)" "Bash(sed:*)" "Bash(wc:*)" \
      --disallowedTools "Edit" "NotebookEdit" \
      < /dev/null > "$OUT/$id.json" 2> "$OUT/$id.err")
  local report; report=$(ls -t "$repo"/.review-gate/runs/*/report.json 2>/dev/null | head -1)
  [ -n "$report" ] && cp "$(dirname "$report")/report.md" "$OUT/$id.report.md" && cp "$report" "$OUT/$id.report.json"
  python3 -I "$HERE/score.py" "$repo" "$src/$scenario/expected.json" "${report:-/nonexistent}" > "$OUT/$id.score" 2>&1
  echo "  fini : $id — $(tail -1 "$OUT/$id.score" | cut -c1-160)"
}

echo "▶ Banc review-gate : projets=$(projects | tr '\n' ' ')· scénarios=$(scenarios | tr '\n' ' ')· exécutions=$RUNS"
running=0
for p in $(projects); do
  [ -d "$HERE/bench/$p/base" ] || { echo "Projet inconnu : $p" >&2; exit 2; }
  for s in $(scenarios); do
    for n in $(seq 1 "$RUNS"); do
      one_run "$p" "$s" "$n" &
      running=$((running + 1))
      if [ "$running" -ge "$PARALLEL" ]; then wait -n; running=$((running - 1)); fi
    done
  done
done
wait
python3 -I "$HERE/aggregate.py" "$OUT" | tee "$OUT/summary.txt"
exit "${PIPESTATUS[0]}"
