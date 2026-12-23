#!/usr/bin/env bash
# Tests du moteur review-gate (rg.py) et de la garde (guard.py), sans LLM.
# Simule un audit complet avec de fausses sorties d'agents : périmètre, couverture, fusion,
# convergence, vérification, rapport, corrections. Dépendances : bash, git, jq, python3.
# Usage : bash tests/run.sh

set -u
export PYTHONDONTWRITEBYTECODE=1
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export RG_CLAUDE_VERSION=test
RG="python3 $ROOT/scripts/rg.py"
PASS=0; FAIL=0
TMP=$(mktemp -d); [ -n "${KEEP:-}" ] && echo "Dossier conservé : $TMP" || trap 'rm -rf "$TMP"' EXIT
export GIT_AUTHOR_NAME=test GIT_AUTHOR_EMAIL=test@example.invalid
export GIT_COMMITTER_NAME=test GIT_COMMITTER_EMAIL=test@example.invalid

ok() { PASS=$((PASS + 1)); echo "  ✓ $1"; }
ko() { FAIL=$((FAIL + 1)); echo "  ✗ $1"; }
check() { if eval "$2"; then ok "$1"; else ko "$1"; fi; }

# ------------------------------------------------------------------ dépôt de test
P="$TMP/proj"; mkdir -p "$P/src/routes" "$P/src/components" "$P/test"
git -C "$P" init -q -b main
cat > "$P/src/routes/users.js" <<'EOF'
const db = require('../db');
module.exports = (router) => {
  router.get('/users/:id', async (req, res) => {
    const user = await db.find(req.params.id);
    res.json(user);
  });
};
EOF
echo "module.exports = { find: async (id) => ({ id }) };" > "$P/src/db.js"
echo "SECRET=1" > "$P/.env"
git -C "$P" add -A && git -C "$P" commit -q -m base
git -C "$P" checkout -q -b feature
cat >> "$P/src/routes/users.js" <<'EOF'
module.exports.search = (router) => {
  router.get('/search', async (req, res) => {
    const rows = await db.query("SELECT * FROM users WHERE name = '" + req.query.q + "'");
    res.json(rows);
  });
};
EOF
echo "<template><div v-html=\"bio\"></div></template>" > "$P/src/components/Bio.vue"
echo "test('x', () => {});" > "$P/test/users.test.js"
git -C "$P" add -A && git -C "$P" commit -q -m feature
echo "// non commité" >> "$P/src/db.js"

# Consolidation : simule le vérificateur (groupes donnés en JSON, [] par défaut).
consolidate() {  # run [groups_json]
  python3 - "$1" "${2:-[]}" <<'PY'
import json, sys
run, groups = sys.argv[1], json.loads(sys.argv[2])
h = json.load(open(f"{run}/verify/consolidate-input.json"))["input_hash"]
json.dump({"input_hash": h, "groups": groups}, open(f"{run}/verify/consolidation.json", "w"))
PY
}
# ------------------------------------------------------------------ start
echo "start"
OUT=$($RG start --root "$P" 2>&1); CODE=$?
RUN=$(printf '%s\n' "$OUT" | sed -n 's/^RUN_DIR=//p')
check "start réussit" '[ "$CODE" = 0 ] && [ -d "$RUN" ]'
check "base = merge-base avec main" 'printf "%s" "$OUT" | grep -q "merge-base de feature avec main"'
check ".env jamais dans le périmètre" '! jq -e ".files[] | select(.path==\".env\")" "$RUN/plan.json" >/dev/null'
check "fichier non commité inclus" 'jq -e ".files[] | select(.path==\"src/db.js\")" "$RUN/plan.json" >/dev/null'
check "classement vue → frontend" '[ "$(jq -r ".files[] | select(.path==\"src/components/Bio.vue\") | .kind" "$RUN/plan.json")" = frontend ]'
check "classement test → test" '[ "$(jq -r ".files[] | select(.path==\"test/users.test.js\") | .kind" "$RUN/plan.json")" = test ]'
check "lignes modifiées calculées" '[ "$(jq -r ".files[] | select(.path==\"src/routes/users.js\") | .changed[0][0]" "$RUN/plan.json")" = 8 ]'
check "régression activée (fichier modifié)" '[ "$(jq -r .regression "$RUN/plan.json")" = true ]'
check "verrou posé" '[ -f "$P/.review-gate/state/audit.lock" ]'
check ".review-gate/.gitignore créé" 'grep -qx "runs/" "$P/.review-gate/.gitignore"'
FP1=$(jq -r .fingerprint.id "$RUN/plan.json")

# ------------------------------------------------------------------ guard
echo "guard"
gd() { jq -n --arg t "$1" --arg k "$2" --arg v "$3" '{tool_name:$t, tool_input:{($k):$v}}' \
  | CLAUDE_PROJECT_DIR="$P" python3 "$ROOT/scripts/guard.py" 2>/dev/null; echo $?; }
R="$P/.review-gate/runs/x"
check "Write dans src refusé"                   '[ "$(gd Write file_path "$P/src/a.js")" = 2 ]'
check "Write dans runs/ autorisé"               '[ "$(gd Write file_path "$R/findings/a.json")" = 0 ]'
check "Write traversée ../ refusée"             '[ "$(gd Write file_path "$P/.review-gate/runs/../../src/b.js")" = 2 ]'
check "Write config.json refusé"                '[ "$(gd Write file_path "$P/.review-gate/config.json")" = 2 ]'
check "Edit refusé"                             '[ "$(gd Edit file_path "$P/src/db.js")" = 2 ]'
check "Read .env refusé"                        '[ "$(gd Read file_path "$P/.env")" = 2 ]'
check "Grep sur .env refusé"                    '[ "$(gd Grep path "$P/.env")" = 2 ]'
check "Read .env.example autorisé"              '[ "$(gd Read file_path "$P/.env.example")" = 0 ]'
check "Read code autorisé"                      '[ "$(gd Read file_path "$P/src/db.js")" = 0 ]'
check "git diff autorisé"                       '[ "$(gd Bash command "git diff main -- src")" = 0 ]'
check "git branch --show-current autorisé"      '[ "$(gd Bash command "git branch --show-current")" = 0 ]'
check "git -C x checkout refusé"                '[ "$(gd Bash command "git -C /x checkout -- src/a.js")" = 2 ]'
check "git -c k=v checkout refusé"              '[ "$(gd Bash command "git -c core.x=1 checkout -- src")" = 2 ]'
check "git stash refusé"                        '[ "$(gd Bash command "git stash")" = 2 ]'
check "eslint --fix refusé"                     '[ "$(gd Bash command "npx eslint --fix src")" = 2 ]'
check "sed -i refusé"                           '[ "$(gd Bash command "sed -i s/a/b/ src/a.js")" = 2 ]'
check "sed --in-place refusé"                   '[ "$(gd Bash command "sed --in-place s/a/b/ src/a.js")" = 2 ]'
check "npm install refusé"                      '[ "$(gd Bash command "npm install lodash")" = 2 ]'
check "npm ci refusé"                           '[ "$(gd Bash command "npm ci")" = 2 ]'
check "find -delete refusé"                     '[ "$(gd Bash command "find src -name x -delete")" = 2 ]'
check "cat .env refusé"                         '[ "$(gd Bash command "cat .env")" = 2 ]'
check "redirection vers src refusée"            '[ "$(gd Bash command "echo x > src/a.js")" = 2 ]'
check "citer .review-gate ne suffit pas"        '[ "$(gd Bash command "cat .review-gate/runs/x/plan.json > src/b.js")" = 2 ]'
check "rm du verrou refusé"                     '[ "$(gd Bash command "rm .review-gate/state/audit.lock")" = 2 ]'
check "2>/dev/null autorisé"                    '[ "$(gd Bash command "grep -rn foo src 2>/dev/null | head")" = 0 ]'
check "2>&1 autorisé"                           '[ "$(gd Bash command "npm test 2>&1 | tail")" = 0 ]'
check "grep \"=>\" autorisé (pas une redirection)" '[ "$(gd Bash command "grep -rn \"=>\" src")" = 0 ]'
check "grep PHP -> autorisé"                    '[ "$(gd Bash command "grep -rn '"'"'\\->where('"'"' app")" = 0 ]'
check "grep mkdir autorisé (argument)"          '[ "$(gd Bash command "grep -rn mkdir src")" = 0 ]'
check "écriture sous runs/ autorisée"           '[ "$(gd Bash command "cat a > .review-gate/runs/x/t.txt")" = 0 ]'
check "rg.py validate autorisé"                 '[ "$(gd Bash command "python3 /p/scripts/rg.py validate .review-gate/runs/x/a.json")" = 0 ]'
check "commande illisible refusée"              '[ "$(gd Bash command "echo \"unterminated")" = 2 ]'
ln -s "$P" "$TMP/lien"
check "lien symbolique vers le projet : runs/ autorisé" '[ "$(jq -n --arg v "$TMP/lien/.review-gate/runs/x/a.json" "{tool_name:\"Write\",tool_input:{file_path:\$v}}" | CLAUDE_PROJECT_DIR="$TMP/lien" python3 "$ROOT/scripts/guard.py" 2>/dev/null; echo $?)" = 0 ]'

# ------------------------------------------------------------------ couverture
echo "coverage"
$RG coverage "$RUN" --pass 1 >/dev/null 2>&1
check "couverture vide = INCOMPLETE (code 1)" '[ $? = 1 ]'

# Écrit une sortie d'agent complète (tout « ok ») ; $4 = problèmes JSON, $5 = statut forcé.
write_output() {  # agent batch pass findings_json [override_jq]
  python3 - "$RUN" "$1" "$2" "$3" "$4" <<'PY'
import json, sys
run, agent, batch, p, findings = sys.argv[1:6]
plan = json.load(open(f"{run}/plan.json"))
kinds = {f["path"]: f["kind"] for f in plan["files"]}
files = plan["regression_files"] if batch == "ALL" else next(b["files"] for b in plan["batches"] if b["id"] == batch)
findings = json.loads(findings)
cov = {}
for f in files:
    ids = plan["check_sets"].get(agent, {}).get(kinds[f], [])
    if ids:
        cov[f] = {c: "ok" for c in ids}
for x in findings:
    cov.setdefault(x["file"], {})[x["check"]] = "finding"
proof = {}
for f in files:
    rest = [l for l in open(f"{plan['root']}/{f}", encoding="utf-8").read().splitlines() if l.strip()]
    proof[f] = rest[-1] if rest else ""
out = {"agent": agent, "batch": batch, "pass": int(p), "strategy": "A", "files_read": proof, "coverage": cov, "findings": findings}
json.dump(out, open(f"{run}/findings/p{p}-{agent}-{batch}.json", "w"), ensure_ascii=False)
PY
}

SQLI='[{"check":"SEC-01","file":"src/routes/users.js","line":10,"severity":"critical","title":"Injection SQL dans /search","description":"q concaténé dans la requête","reproduction":"GET /search?q=%27%20OR%201%3D1--","consequences":"lecture de toute la table","cause":"concaténation de req.query.q","fix":"requête paramétrée db.query(sql, [q])","confidence":"certain","evidence":"const rows = await db.query("}]'
SQLI_DUP='[{"check":"SEC-01","file":"src/routes/users.js","line":11,"severity":"high","title":"SQL injection","description":"concaténation","reproduction":"q=1 OR 1=1","consequences":"fuite","cause":"concat","fix":"paramétrer","confidence":"likely","evidence":"const rows = await db.query("}]'
XSS='[{"check":"SEC-02","file":"src/components/Bio.vue","line":1,"severity":"high","title":"XSS via v-html","description":"bio rendue sans échappement","reproduction":"bio = <img src=x onerror=alert(1)>","consequences":"exécution de script","cause":"v-html","fix":"interpolation {{ bio }}","confidence":"certain","evidence":"<template><div v-html=\"bio\"></div></template>"}]'

jobs() { jq -r '.check_sets | to_entries[] | select(.value|length>0) | .key' "$RUN/plan.json"; }
BATCHES=$(jq -r '.batches[].id' "$RUN/plan.json")
run_pass() {  # pass ; les sorties « security » de cette passe sont passées en $2 (B01)
  for a in $(jobs); do
    if [ "$a" = regression-auditor ]; then write_output "$a" ALL "$1" '[]'; continue; fi
    for b in $BATCHES; do
      has=$(python3 -c "import json,sys;p=json.load(open('$RUN/plan.json'));k={f['path']:f['kind'] for f in p['files']};b=[x for x in p['batches'] if x['id']=='$b'][0];print(int(any(p['check_sets']['$a'].get(k[f]) for f in b['files'])))")
      [ "$has" = 1 ] || continue
      if [ "$a" = security-auditor ] && [ -n "${2:-}" ]; then write_output "$a" "$b" "$1" "$2"; else write_output "$a" "$b" "$1" '[]'; fi
    done
  done
}

run_pass 1 "$SQLI"
# Trou volontaire : retire un contrôle d'une sortie.
F=$(ls "$RUN"/findings/p1-logic-auditor-*.json | head -1)
jq '(.coverage | to_entries[0].key) as $f | del(.coverage[$f]["LOG-01"])' "$F" > "$F.tmp" && mv "$F.tmp" "$F"
OUT=$($RG coverage "$RUN" --pass 1 2>&1); CODE=$?
check "couple manquant détecté" '[ "$CODE" = 1 ] && printf "%s" "$OUT" | grep -q "manque : .* × LOG-01"'
run_pass 1 "$SQLI"
OUT=$($RG coverage "$RUN" --pass 1 2>&1); CODE=$?
check "couverture complète" '[ "$CODE" = 0 ] && printf "%s" "$OUT" | grep -q COVERAGE=COMPLETE'

# Sortie invalide : statut « na » sans raison et liste tronquée.
cp "$F" "$TMP/backup.json"
jq '(.coverage | to_entries[0].key) as $f | .coverage[$f]["LOG-01"] = "na"' "$F" > "$F.tmp" && mv "$F.tmp" "$F"
OUT=$($RG validate "$F" 2>&1); CODE=$?
check "validate refuse « na » sans raison" '[ "$CODE" = 1 ] && printf "%s" "$OUT" | grep -q "na: raison"'
cp "$TMP/backup.json" "$F"
BAD=$(printf '%s' "$SQLI" | jq '.[0].description = "injection dans search, export, etc."')
write_output security-auditor B01 9 "$BAD"
OUT=$($RG validate "$RUN/findings/p9-security-auditor-B01.json" 2>&1)
check "validate refuse une liste tronquée « etc. »" 'printf "%s" "$OUT" | grep -q "tronquée"'
rm -f "$RUN/findings/p9-security-auditor-B01.json"

# ------------------------------------------------------------------ fusion et convergence
echo "merge"
OUT=$($RG merge "$RUN" 2>&1)
check "passe 1 < min → NEXT_PASS=2 STRATEGY=B" 'printf "%s" "$OUT" | grep -q "NEXT_PASS=2 STRATEGY=B"'
run_pass 2 "$(jq -s 'add' <(echo "$SQLI_DUP") <(echo "$XSS"))"
$RG coverage "$RUN" --pass 2 >/dev/null
OUT=$($RG merge "$RUN" 2>&1)
check "doublon fusionné (2 candidats, pas 3)" '[ "$(jq ".candidates|length" "$RUN/candidates.json")" = 2 ]'
check "gravité max conservée (critical)" '[ "$(jq -r ".candidates[] | select(.check==\"SEC-01\") | .severity" "$RUN/candidates.json")" = critical ]'
check "nouveau en passe 2 → passe 3 (C)" 'printf "%s" "$OUT" | grep -q "NEXT_PASS=3 STRATEGY=C"'
run_pass 3 "$SQLI"
$RG coverage "$RUN" --pass 3 >/dev/null
OUT=$($RG merge "$RUN" 2>&1)
check "passe 3 sans nouveauté → CONVERGED" 'printf "%s" "$OUT" | grep -q "STOP=CONVERGED"'

# ------------------------------------------------------------------ vérification et rapport
echo "finalize"
$RG verify-plan "$RUN" >/dev/null
check "un lot de vérification" '[ -f "$RUN/verify/chunk-01.json" ]'
OUT=$($RG finalize "$RUN" 2>&1); CODE=$?
check "finalize refuse sans verdicts" '[ "$CODE" = 1 ] && printf "%s" "$OUT" | grep -q "sans verdict"'
python3 - "$RUN" <<'PY'
import json, sys
run = sys.argv[1]
cands = json.load(open(f"{run}/verify/chunk-01.json"))["candidates"]
verdicts = []
for c in cands:
    r = c["reports"][0]
    if c["check"] == "SEC-01":
        verdicts.append({**r, "key": c["key"], "verdict": "confirmed", "reason": "concaténation ligne 10",
                         "severity": "critical", "verified_by": ["lecture src/routes/users.js:8-13"],
                         "occurrences": [{"file": "src/routes/users.js", "line": 10}]})
    else:
        verdicts.append({"key": c["key"], "verdict": "rejected", "reason": "bio est assaini par DOMPurify en amont (preuve fictive)"})
new = [{"check": "LOG-02", "file": "src/db.js", "line": 1, "severity": "low", "title": "id non validé", "description": "find accepte undefined",
        "reproduction": "find()", "consequences": "objet {id: undefined}", "cause": "aucune garde", "fix": "valider id", "verified_by": ["lecture src/db.js:1"], "evidence": "module.exports = { find: async (id) => ({ id }) };"}]
json.dump({"chunk": 1, "verdicts": verdicts, "new_findings": new}, open(f"{run}/verify/verdict-01.json", "w"))
PY
OUT=$($RG validate "$RUN/verify/verdict-01.json" --kind verdict 2>&1)
check "verdicts valides" 'printf "%s" "$OUT" | grep -q "^VALIDE"'
OUT=$($RG finalize "$RUN" 2>&1); CODE=$?
check "finalize demande la consolidation (code 4)" '[ "$CODE" = 4 ] && printf "%s" "$OUT" | grep -q CONSOLIDATE_JOB'
echo '{"input_hash":"périmé","groups":[]}' > "$RUN/verify/consolidation.json"
$RG finalize "$RUN" >/dev/null 2>&1; check "consolidation périmée refusée" '[ $? = 4 ]'
consolidate "$RUN" '[{"keep":"C001","merge":["C001"],"reason":"x"}]'
$RG finalize "$RUN" >/dev/null 2>&1; check "consolidation invalide refusée" '[ $? = 4 ]'
consolidate "$RUN"
OUT=$($RG finalize "$RUN" 2>&1); CODE=$?
check "finalize réussit" '[ "$CODE" = 0 ] && [ -f "$RUN/report.md" ]'
check "RG-001 = injection critical introduite" '[ "$(jq -r ".findings[0] | .id+\" \"+.severity+\" \"+.origin" "$RUN/report.json")" = "RG-001 critical introduced" ]'
check "nouveau problème du vérificateur inclus" '[ "$(jq ".findings|length" "$RUN/report.json")" = 2 ]'
check "faux positif listé à part" '[ "$(jq ".rejected|length" "$RUN/report.json")" = 1 ]'
check "rapport : verdict BLOQUANT" 'grep -q "BLOQUANT" "$RUN/report.md"'
check "rapport : champs obligatoires" 'grep -q "Reproduction" "$RUN/report.md" && grep -q "Cause technique" "$RUN/report.md" && grep -q "Correction recommandée" "$RUN/report.md"'
check "rapport : empreinte" 'grep -q "$FP1" "$RUN/report.md"'

$RG end --root "$P" >/dev/null
check "verrou retiré" '[ ! -f "$P/.review-gate/state/audit.lock" ]'

# ------------------------------------------------------------------ reproductibilité
echo "reproductibilité"
RUN2=$($RG start --root "$P" | sed -n 's/^RUN_DIR=//p')
check "même code → même empreinte" '[ "$(jq -r .fingerprint.id "$RUN2/plan.json")" = "$FP1" ]'
check "même code → mêmes lots" '[ "$(jq -c .batches "$RUN2/plan.json")" = "$(jq -c .batches "$RUN/plan.json")" ]'
$RG end --root "$P" >/dev/null
echo '{"checks":{"disabled":["I18N-01"]}}' > "$P/.review-gate/config.json"
RUN3=$($RG start --root "$P" | sed -n 's/^RUN_DIR=//p')
check "config modifiée → empreinte différente" '[ "$(jq -r .fingerprint.id "$RUN3/plan.json")" != "$FP1" ]'
check "contrôle désactivé absent" '! jq -e ".[\"I18N-01\"]" "$RUN3/checks.json" >/dev/null'
$RG end --root "$P" >/dev/null
rm -rf "$RUN2" "$RUN3"

# ------------------------------------------------------------------ corrections
echo "fix"
OUT=$($RG latest --root "$P"); check "latest trouve le run" '[ "$OUT" = "RUN_DIR=$RUN" ]'
cp "$RUN/report.json" "$TMP/report.bak"
jq '.convergence.decision = "STOP=MAX_PASSES"' "$TMP/report.bak" > "$RUN/report.json"
OUT=$($RG fix-start "$RUN" 2>&1); CODE=$?
check "fix-start : audit non convergé refusé (code 5)" '[ "$CODE" = 5 ] && printf "%s" "$OUT" | grep -q "non convergé"'
$RG fix-start "$RUN" --accept-incomplete >/dev/null 2>&1; check "fix-start : --accept-incomplete l'autorise" '[ $? = 0 ]'
cp "$TMP/report.bak" "$RUN/report.json"
OUT=$($RG fix-start "$RUN" --skip RG-002 2>&1)
check "fix-start : RG-001 seul sélectionné" 'jq -e ".selected == [\"RG-001\"]" "$RUN/fix/state.json" >/dev/null'
OUT=$($RG fix-start "$RUN" --skip RG-099 2>&1); check "fix-start : id inconnu refusé" 'printf "%s" "$OUT" | grep -q "inconnus"'
$RG fix-start "$RUN" --skip RG-002 >/dev/null
sed -i "s/\"SELECT \* FROM users WHERE name = '\" + req.query.q + \"'\"/'SELECT * FROM users WHERE name = ?', [req.query.q]/" "$P/src/routes/users.js"
OUT=$($RG fix-plan "$RUN" 2>&1)
LOOP=$(printf '%s\n' "$OUT" | sed -n 's/^LOOP_DIR=//p')
check "fix-plan : fichier modifié détecté" 'jq -e ".changed_files | index(\"src/routes/users.js\")" "$LOOP/plan.json" >/dev/null'
check "fix-plan : verrou reposé" '[ -f "$P/.review-gate/state/audit.lock" ]'
OUT=$($RG fix-finalize "$RUN" 2>&1); check "fix-finalize refuse sans statut" 'printf "%s" "$OUT" | grep -q INCOMPLETE'
echo '{"results":[{"id":"RG-001","status":"fixed","evidence":"requête paramétrée ligne 10"}]}' > "$LOOP/check-1.json"
echo '{"agent":"regression-auditor","mode":"fix-delta","findings":[]}' > "$LOOP/findings/regression.json"
OUT=$($RG fix-finalize "$RUN" 2>&1)
check "fix-finalize : DONE" 'printf "%s" "$OUT" | grep -q "DECISION: STOP=DONE"'
check "fix-finalize : verrou retiré" '[ ! -f "$P/.review-gate/state/audit.lock" ]'

# ------------------------------------------------------------------ cas limites
echo "cas limites"
E="$TMP/empty"; mkdir -p "$E"; git -C "$E" init -q -b main; git -C "$E" commit -q --allow-empty -m init
$RG start --root "$E" >/dev/null 2>&1; check "périmètre vide → code 3" '[ $? = 3 ]'
N="$TMP/nogit"; mkdir -p "$N/app"; echo "<?php echo 1;" > "$N/app/a.php"
OUT=$($RG start --root "$N" app 2>&1); CODE=$?
check "hors git avec chemins : fonctionne" '[ "$CODE" = 0 ]'
check "hors git : origine n/a (mode paths)" '[ "$(jq -r .mode "$(printf "%s\n" "$OUT" | sed -n "s/^RUN_DIR=//p")/plan.json")" = paths ]'
$RG start --root "$N" >/dev/null 2>&1; check "hors git sans chemin : refusé" '[ $? = 2 ]'
OUT=$($RG init --root "$N" 2>&1); check "init crée la configuration" '[ -f "$N/.review-gate/config.json" ]'

# ------------------------------------------------------------------ défauts corrigés (review du plugin)
echo "régressions du moteur"
Q="$TMP/q"; mkdir -p "$Q/src"; git -C "$Q" init -q -b main
printf 'function f(x) {\n  if (!x) return;\n  use(x);\n}\n' > "$Q/src/guard.js"
printf 'export const a = 1;\n' > "$Q/src/old.js"
printf 'line1\nline2\nline3\n' > "$Q/src/moved.js"
printf 'export const z = 1;\n' > "$Q/src/gone.js"
mkdir -p "$Q/.review-gate"; echo '{"checks":{"disabled":[]}}' > "$Q/.review-gate/config.json"
git -C "$Q" add -A && git -C "$Q" commit -q -m base && git -C "$Q" checkout -q -b feature
printf 'function f(x) {\n  use(x);\n}\n' > "$Q/src/guard.js"                       # suppression de la garde
git -C "$Q" mv src/moved.js src/renamed.js && printf 'line4\n' >> "$Q/src/renamed.js"
git -C "$Q" rm -q src/gone.js
printf 'x\n' > "$Q/src/café espace.js"
echo '{"checks":{"disabled":["SEC-01"]},"ignore":{"min_severity":"critical"}}' > "$Q/.review-gate/config.json"
OUT=$($RG start --root "$Q" 2>&1); OUT0=$OUT; QR=$(printf '%s\n' "$OUT" | sed -n 's/^RUN_DIR=//p')
check "suppression de lignes = lignes modifiées" '[ "$(jq -c ".files[] | select(.path==\"src/guard.js\") | .changed" "$QR/plan.json")" = "[[1,2]]" ]'
check "renommage : seule la ligne ajoutée compte" '[ "$(jq -c ".files[] | select(.path==\"src/renamed.js\") | .changed" "$QR/plan.json")" = "[[4,4]]" ]'
check "renommage : ancien chemin conservé"     'jq -e ".renamed_from == [\"src/moved.js\"]" "$QR/plan.json" >/dev/null'
check "chemin avec accent et espace inclus"     'jq -e ".files[] | select(.path==\"src/café espace.js\")" "$QR/plan.json" >/dev/null'
check "fichier supprimé listé"                  'jq -e ".deleted == [\"src/gone.js\"]" "$QR/plan.json" >/dev/null'
check "config de la base appliquée"             '[ "$(jq -r ".config.ignore.min_severity" "$QR/plan.json")" = low ] && printf "%s" "$OUT" | grep -q "celle de la base"'
check "SEC-01 actif malgré la branche"          'jq -e ".[\"SEC-01\"]" "$QR/checks.json" >/dev/null'
check "start liste les tâches (JOB)"            'printf "%s" "$OUT" | grep -q "^JOB agent=review-gate:regression-auditor BATCH=ALL PASS=1"'
OUT=$($RG start --root "$Q" 2>&1); check "second audit refusé pendant le premier" 'printf "%s" "$OUT" | grep -q "déjà en cours"'
$RG end --root "$Q" >/dev/null
check "modèle par défaut : pas de MODEL= sur les tâches" 'printf "%s" "$OUT0" | grep -q "^MODELS auditors=default verifier=default" && ! printf "%s" "$OUT0" | grep -q "MODEL="'
OUT=$($RG start --root "$Q" --model sonnet 2>&1)
check "--model sonnet : tâches marquées MODEL=sonnet" 'printf "%s" "$OUT" | grep "^JOB" | grep -q "MODEL=sonnet$" && [ "$(jq -r .models.verifier "$(printf "%s" "$OUT" | sed -n "s/^RUN_DIR=//p")/plan.json")" = sonnet ]'
$RG end --root "$Q" >/dev/null

# suppression seule → audit de régression
D="$TMP/d"; mkdir -p "$D"; git -C "$D" init -q -b main; echo "x" > "$D/a.js"; echo "require('./a')" > "$D/b.js"
git -C "$D" add -A && git -C "$D" commit -q -m base && git -C "$D" checkout -q -b feature && git -C "$D" rm -q a.js
OUT=$($RG start --root "$D" 2>&1); CODE=$?; DR=$(printf '%s\n' "$OUT" | sed -n 's/^RUN_DIR=//p')
check "suppression seule : audit de régression"  '[ "$CODE" = 0 ] && [ "$(jq -r .regression "$DR/plan.json")" = true ]'
echo '{"agent":"regression-auditor","batch":"ALL","pass":1,"strategy":"A","files_read":{},"coverage":{},"findings":[{"check":"REG-03","file":"b.js","line":1,"severity":"high","title":"Import cassé","description":"b.js importe a.js supprimé","reproduction":"node b.js","consequences":"crash au démarrage","cause":"a.js supprimé","fix":"retirer l import","evidence":"require('"'"'./a'"'"')"}]}' > "$DR/findings/p1-regression-auditor-ALL.json"
OUT=$($RG coverage "$DR" --pass 1 2>&1); check "suppression seule : couverture complète" 'printf "%s" "$OUT" | grep -q COVERAGE=COMPLETE'
$RG merge "$DR" >/dev/null; $RG verify-plan "$DR" >/dev/null
K=$(jq -r '.candidates[0].key' "$DR/candidates.json")
jq -n --arg k "$K" '{chunk:1, verdicts:[{key:$k, verdict:"confirmed", reason:"import ligne 1", check:"REG-03", file:"b.js", line:1, severity:"high", title:"Import cassé", description:"b.js importe a.js supprimé", reproduction:"node b.js", consequences:"crash", cause:"suppression", fix:"retirer l import", evidence:"require('"'"'./a'"'"')", verified_by:["lecture b.js:1"]}], new_findings:[]}' > "$DR/verify/verdict-01.json"
OUT=$($RG finalize "$DR" 2>&1); check "finalize refuse si une passe est encore demandée" 'printf "%s" "$OUT" | grep -q "demande encore une passe"'
$RG finalize "$DR" --accept-incomplete >/dev/null
check "régression hors périmètre = introduite"  '[ "$(jq -r ".findings[0].origin" "$DR/report.json")" = introduced ]'
check "convergence non atteinte = NON VÉRIFIÉ"  'jq -e ".not_verified | map(select(test(\"Convergence\"))) | length == 1" "$DR/report.json" >/dev/null'
$RG end --root "$D" >/dev/null

# doublons : cycle, chaîne, nouveaux problèmes identiques, verdicts périmés
cp -R "$RUN" "$TMP/dup"; DU="$TMP/dup"
python3 - "$DU" <<'PY'
import json, sys
run = sys.argv[1]
c = json.load(open(f"{run}/candidates.json"))
base = c["candidates"][0]
def cand(key, line, check):
    return {**base, "key": key, "check": check, "line": line, "anchor": line, "occurrences": [{"file": base["file"], "line": line}]}
c["candidates"] = [cand("A", 1, "LOG-01"), cand("B", 5, "LOG-02"), cand("C", 9, "LOG-03"), cand("D", 12, "LOG-04")]
json.dump(c, open(f"{run}/candidates.json", "w"))
PY
$RG verify-plan "$DU" >/dev/null
check "verify-plan efface les verdicts périmés" '[ ! -f "$DU/verify/verdict-01.json" ]'
python3 - "$DU" <<'PY'
import json, sys
run = sys.argv[1]
full = dict(check="LOG-04", file="src/routes/users.js", line=12, severity="medium", title="t", description="d", reproduction="r",
            consequences="c", cause="k", fix="f", verified_by=["lecture"], evidence="res.json(rows);")
v = [{"key": "A", "verdict": "duplicate", "duplicate_of": "B", "reason": "même cause"},
     {"key": "B", "verdict": "duplicate", "duplicate_of": "A", "reason": "même cause"},
     {"key": "C", "verdict": "duplicate", "duplicate_of": "D", "reason": "même cause"},
     {**full, "key": "D", "verdict": "confirmed", "reason": "vu"}]
new = [dict(full, check="PERF-03", line=3), dict(full, check="PERF-03", line=4)]
json.dump({"chunk": 1, "verdicts": v, "new_findings": new}, open(f"{run}/verify/verdict-01.json", "w"))
PY
$RG finalize "$DU" >/dev/null 2>&1; consolidate "$DU"; $RG finalize "$DU" >/dev/null 2>&1
check "cycle de doublons : rien ne disparaît (à vérifier)" '[ "$(jq "[.uncertain[] | select(.reason|test(\"cycle\"))] | length" "$DU/report.json")" = 2 ]'
check "chaîne de doublons : occurrences transmises" 'jq -e ".findings[] | select(.check==\"LOG-04\") | .occurrences | map(.line) | index(9)" "$DU/report.json" >/dev/null'
check "nouveaux problèmes identiques fusionnés" '[ "$(jq "[.findings[] | select(.check==\"PERF-03\")] | length" "$DU/report.json")" = 1 ]'
consolidate "$DU" '[{"keep":"C001","merge":["C002"],"reason":"même cause"}]'
$RG finalize "$DU" >/dev/null 2>&1
check "consolidation : groupe fusionné (1 problème de moins)" '[ "$(jq ".findings|length" "$DU/report.json")" = 1 ] && jq -e ".findings[0].merged[0].reason == \"même cause\"" "$DU/report.json" >/dev/null'

# validation : matrice incomplète, nom incohérent, ligne non entière ; config invalide ; classement
F1=$(ls "$RUN"/findings/p1-logic-auditor-*.json | head -1)
jq '.coverage = {}' "$F1" > "$TMP/p1-logic-auditor-B01.json"; mkdir -p "$TMP/vr/findings"; cp "$RUN/plan.json" "$RUN/checks.json" "$TMP/vr/"
cp "$TMP/p1-logic-auditor-B01.json" "$TMP/vr/findings/"
OUT=$($RG validate "$TMP/vr/findings/p1-logic-auditor-B01.json" 2>&1); check "validate : matrice vide refusée" 'printf "%s" "$OUT" | grep -q "manque :"'
jq '.pass = 2 | .batch = "ALL"' "$F1" > "$TMP/vr/findings/p1-logic-auditor-B01.json"
OUT=$($RG validate "$TMP/vr/findings/p1-logic-auditor-B01.json" 2>&1); check "validate : métadonnées recalées sur le chemin OUTPUT" '[ "$OUT" = VALIDE ]'
C="$TMP/c"; mkdir -p "$C/.review-gate" "$C/src"; echo x > "$C/src/a.py"
echo '{"checks":{"severity_overrides":{"LOG-01":"High"}}}' > "$C/.review-gate/config.json"
OUT=$($RG start --root "$C" src 2>&1); check "config invalide refusée avec message" 'printf "%s" "$OUT" | grep -q "configuration invalide"'
echo '{"models":{"auditors":"gpt"}}' > "$C/.review-gate/config.json"
OUT=$($RG start --root "$C" src 2>&1); check "modèle inconnu refusé" 'printf "%s" "$OUT" | grep -q "models.auditors"'
python3 -c "
import sys; sys.path.insert(0, '$ROOT/scripts'); import rg
cfg = rg.DEFAULT_CONFIG
assert rg.classify('src/latest.py', cfg) == 'backend', rg.classify('src/latest.py', cfg)
assert rg.classify('app/Contest.php', cfg) == 'backend'
assert rg.classify('tests/Unit/UserTest.php', cfg) == 'test'
assert rg.classify('src/UserServiceTest.java', cfg) == 'test'
assert rg.classify('src/app/services/user.service.ts', dict(cfg, _angular=True)) == 'frontend'
assert rg.classify('src/app/user.component.ts', cfg) == 'frontend'
assert rg.classify('client/api/users.ts', cfg) == 'frontend'
assert rg.classify('.env.example', cfg) == 'config'
" 2>&1 && ok "classement : tests, Angular, client, .env.example" || ko "classement : tests, Angular, client, .env.example"

# correction refusée volontairement et problème introduit repris à la boucle suivante
$RG fix-start "$RUN" --include-preexisting >/dev/null
sed -i 's/db.find(req.params.id)/db.find(String(req.params.id))/' "$P/src/routes/users.js"
$RG fix-decline "$RUN" --id RG-002 --reason "correction recommandée hors périmètre" >/dev/null
OUT=$($RG fix-plan "$RUN" 2>&1); LOOP=$(printf '%s\n' "$OUT" | sed -n 's/^LOOP_DIR=//p')
check "fix : problème refusé exclu du contrôle" '! jq -e ".selected[] | select(.id==\"RG-002\")" "$LOOP/plan.json" >/dev/null'
echo '{"results":[{"id":"RG-001","status":"fixed","evidence":"ok"}]}' > "$LOOP/check-1.json"
echo '{"agent":"regression-auditor","mode":"fix-delta","findings":[{"check":"LOG-04","file":"src/routes/users.js","line":4,"severity":"medium","title":"String(undefined)","description":"id absent devient la chaîne undefined","reproduction":"GET /users/","consequences":"requête fausse","cause":"conversion","fix":"valider id","evidence":"db.find(String(req.params.id))"}]}' > "$LOOP/findings/regression.json"
OUT=$($RG fix-finalize "$RUN" 2>&1)
check "fix : problème introduit → LOOP_AGAIN" 'printf "%s" "$OUT" | grep -q "DECISION: LOOP_AGAIN"'
check "fix : refus tracé dans le bilan" 'printf "%s" "$OUT" | grep -q "non corrigé volontairement"'
OUT=$($RG fix-plan "$RUN" 2>&1); LOOP=$(printf '%s\n' "$OUT" | sed -n 's/^LOOP_DIR=//p')
check "fix : problème introduit contrôlé à la boucle 2" 'jq -e ".selected[] | select(.id==\"FX1-01\")" "$LOOP/plan.json" >/dev/null'
$RG end --root "$P" >/dev/null

# ------------------------------------------------------------------ preuves de lecture et d'ancrage
echo "preuves"
F1=$(ls "$RUN"/findings/p1-security-auditor-*.json | head -1)
mkdir -p "$TMP/pr/findings"; cp "$RUN/plan.json" "$RUN/checks.json" "$TMP/pr/"
NAME=$(basename "$F1")
jq '.files_read |= with_entries(.value = "ligne inventée")' "$F1" > "$TMP/pr/findings/$NAME"
OUT=$($RG validate "$TMP/pr/findings/$NAME" 2>&1); check "preuve de lecture fausse refusée" 'printf "%s" "$OUT" | grep -q "preuve de lecture"'
jq '.findings = [{"check":"SEC-01","file":"src/routes/users.js","line":3,"severity":"high","title":"t","description":"d","reproduction":"r","consequences":"c","cause":"k","fix":"f","evidence":"db.query(userInput) inventé"}] | .coverage["src/routes/users.js"]["SEC-01"]="finding"' "$F1" > "$TMP/pr/findings/$NAME"
OUT=$($RG validate "$TMP/pr/findings/$NAME" 2>&1); check "extrait inventé refusé" 'printf "%s" "$OUT" | grep -q "preuve d.ancrage"'
jq '.findings = [{"check":"SEC-01","file":"src/routes/users.js","line":99,"severity":"high","title":"t","description":"d","reproduction":"r","consequences":"c","cause":"k","fix":"f","evidence":"res.json(rows);"}] | .coverage["src/routes/users.js"]["SEC-01"]="finding"' "$F1" > "$TMP/pr/findings/$NAME"
OUT=$($RG validate "$TMP/pr/findings/$NAME" 2>&1); check "ligne au-delà de la fin refusée" 'printf "%s" "$OUT" | grep -q "au-delà de la fin"'
jq '.findings = [{"check":"SEC-01","file":"src/routes/users.js","line":11,"severity":"high","title":"t","description":"d","reproduction":"r","consequences":"c","cause":"k","fix":"f","evidence":"11:     res.json(rows);"}] | .coverage["src/routes/users.js"]["SEC-01"]="finding"' "$F1" > "$TMP/pr/findings/$NAME"
OUT=$($RG validate "$TMP/pr/findings/$NAME" 2>&1); check "extrait exact (préfixe de ligne toléré) accepté" '! printf "%s" "$OUT" | grep -q "preuve d.ancrage"'
gd2() { jq -n --arg v "$1" '{tool_name:"Bash", tool_input:{command:$v}}' | CLAUDE_PROJECT_DIR="$P" python3 "$ROOT/scripts/guard.py" 2>/dev/null; echo $?; }
$RG lock --root "$P" >/dev/null
check "python -c qui écrit refusé"   '[ "$(gd2 "python3 -c \"open('"'"'src/a.js'"'"','"'"'w'"'"').write('"'"'x'"'"')\"")" = 2 ]'
check "node -e writeFileSync refusé" '[ "$(gd2 "node -e \"require('"'"'fs'"'"').writeFileSync('"'"'a'"'"','"'"'b'"'"')\"")" = 2 ]'
check "python -c pur autorisé"       '[ "$(gd2 "python3 -c \"print(int('"'"'08'"'"', 10))\"")" = 0 ]'
while IFS= read -r c; do
  c=$(printf '%b' "$c"); check "contournement refusé : $(printf '%s' "$c" | tr '\n' '~')" '[ "$(gd2 "$c")" = 2 ]'
done <<'CASES'
ls\nrm src/a.js
git status\ngit checkout main
(ls);rm src/a.js
bash -c 'rm src/a.js'
sh -lc 'git reset --hard'
eval 'rm src/a.js'
echo `rm src/a.js`
echo "$(rm src/a.js)"
if true; then rm src/a.js; fi
ls | xargs -n 1 rm src/a.js
npx prettier -w src
npm --prefix . install
php artisan migrate:fresh
r\\\nm src/a.js
ls # l'un\nrm src/a.js\n# l'autre
CASES
while IFS= read -r c; do
  c=$(printf '%b' "$c"); check "lecture autorisée : $(printf '%s' "$c" | tr '\n' '~')" '[ "$(gd2 "$c")" = 0 ]'
done <<'CASES'
ls src\ngit status 2>&1 | head
for f in src/*; do wc -l $f; done
bash -c 'git diff | head'
echo "$(git rev-parse HEAD)"
php artisan migrate:status
npm run lint
ls src # l'appel
grep -n '#x' src/a.js
CASES
$RG end --root "$P" >/dev/null

# ------------------------------------------------------------------ sous-dossier, outils, nouveaux fichiers
echo "sous-dossier"
M="$TMP/mono"; mkdir -p "$M/app"; git -C "$M" init -q -b main
echo 'x = 1' > "$M/app/a.py"; git -C "$M" add -A
git -C "$M" -c user.name=t -c user.email=t@example.invalid commit -q -m base
echo 'x = 2' > "$M/app/a.py"
OUT=$(cd "$M/app" && $RG start --root "" 2>&1); MR=$(printf '%s\n' "$OUT" | sed -n 's/^RUN_DIR=//p')
check "audit depuis un sous-dossier : fichier trouvé" '[ "$(jq -r ".files[0].path" "$MR/plan.json")" = app/a.py ]'
CODE=$(jq -n --arg v "$M/app/a.py" '{tool_name:"Edit",tool_input:{file_path:$v}}' | CLAUDE_PROJECT_DIR="$M/app" python3 "$ROOT/scripts/guard.py" 2>/dev/null; echo $?)
check "garde active depuis un sous-dossier" '[ "$CODE" = 2 ]'
$RG tools "$MR" >/dev/null 2>&1
check "py_compile n'écrit pas dans le projet" '[ ! -e "$M/app/__pycache__" ]'
check "diff fourni aux agents" 'grep -q "^+x = 2" "$MR/diff.patch"'
check "contrôles par auditeur : seulement les siens" 'jq -e "length > 0 and all(.[]; .agent == \"security-auditor\")" "$MR/checks-security-auditor.json" >/dev/null'
REGF="$MR/findings/p1-regression-auditor-ALL.json"
echo 'print(1 + 1)' > "$M/app/b.py"
jq -n '{files_read:{"app/a.py":"x = 2"},coverage:{"app/a.py":{"REG-01":"finding","REG-02":"ok","REG-03":"ok","REG-04":"ok"}},agent:"regression-auditor",batch:"ALL",pass:1,
  findings:[{check:"REG-01",file:"app/b.py",line:1,severity:"high",title:"t",description:"d",reproduction:"r",consequences:"c",cause:"k",fix:"f",evidence:"print(1 + 1)"}]}' > "$REGF"
check "régression sur un appelant hors du lot acceptée" '$RG validate "$REGF" | grep -qx VALIDE'
jq '.findings=[]' "$REGF" > "$REGF.x"; mv "$REGF.x" "$REGF"
check "régression annoncée sans problème refusée" '! $RG validate "$REGF" | grep -qx VALIDE'
rm "$M/app/b.py"
(cd "$M/app" && $RG end --root "") >/dev/null
OUT=$(cd "$M/app" && $RG start --root "" a.py 2>&1); MP=$(printf '%s\n' "$OUT" | sed -n 's/^RUN_DIR=//p')
check "chemin relatif au sous-dossier" '[ "$(jq -r ".files[0].path" "$MP/plan.json")" = app/a.py ]'
(cd "$M/app" && $RG end --root "") >/dev/null
OUT=$($RG start --root "$M" --solo 2>&1); MS=$(printf '%s\n' "$OUT" | sed -n 's/^RUN_DIR=//p')
check "solo : une seule tâche, aucun agent" '[ "$(printf "%s\n" "$OUT" | grep -c "^SOLO_JOB")" = 1 ] && ! printf "%s\n" "$OUT" | grep -q "^JOB"'
check "solo : tous les domaines couverts" '[ "$(jq -r "[.[].agent] | unique | length" "$MS/checks-solo-auditor.json")" = 6 ]'
jq '{files_read:{"app/a.py":"x = 2"},findings:[],agent:"solo-auditor",batch:"B01",pass:1,coverage:{"app/a.py":(.check_sets["solo-auditor"].backend | map({(.):"ok"}) | add)}}' "$MS/plan.json" > "$MS/findings/p1-solo-auditor-B01.json"
check "solo : couverture complète" '$RG coverage "$MS" --pass 1 | grep -q "COVERAGE=COMPLETE"'
check "solo : une passe sans problème converge" '$RG merge "$MS" | grep -q "STOP=CONVERGED"'
$RG end --root "$M" >/dev/null
echo '{"convergence":{"decision":"STOP=CONVERGED"},"findings":[{"id":"RG-001","severity":"high","origin":"introduced"}]}' > "$MR/report.json"
$RG fix-start "$MR" >/dev/null; echo 'nouveau_contenu = 1' > "$M/app/new.py"
OUT=$($RG fix-plan "$MR" 2>&1); LOOP=$(printf '%s\n' "$OUT" | sed -n 's/^LOOP_DIR=//p')
check "nouveau fichier présent dans le diff de correction" 'bash -c "$(jq -r .diff_command "$LOOP/plan.json")" | grep -q "+nouveau_contenu"'
$RG end --root "$M" >/dev/null

# ------------------------------------------------------------------ banc : stabilité
echo "banc"
A="$TMP/agg"; mkdir -p "$A"
echo '{"recall":1.0,"matched":["a","b"],"extra_blocking":0}' > "$A/x-defects-1.score"
echo '{"recall":0.5,"matched":["a"],"extra_blocking":0}' > "$A/x-defects-2.score"
OUT=$(python3 "$ROOT/evals/aggregate.py" "$A" 2>&1); CODE=$?
check "banc : instabilité détectée" '[ "$CODE" = 1 ] && printf "%s" "$OUT" | grep -q "stabilité 50%" && printf "%s" "$OUT" | grep -q "seulement parfois : b"'
echo '{"recall":1.0,"matched":["a","b"],"extra_blocking":0}' > "$A/x-defects-2.score"
OUT=$(python3 "$ROOT/evals/aggregate.py" "$A" 2>&1); CODE=$?
check "banc : stable et complet → réussi" '[ "$CODE" = 0 ]'

echo
echo "Résultat : $PASS réussis, $FAIL échoués"
[ "$FAIL" -eq 0 ]
