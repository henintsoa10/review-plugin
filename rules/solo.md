# Mode solo : tout l'audit par l'agent principal

Aucun sous-agent. Tu es à la fois auditeur et vérificateur ; le moteur contrôle toujours la lecture,
les extraits, la couverture et la convergence. Le projet reste en lecture seule. Regroupe les lectures
et les commandes indépendantes dans un même message ; ne relis pas un fichier déjà lu et inchangé.

## 1. Contexte (une seule fois)
- `RG tools RUN_DIR`, puis les logs des outils en échec.
- Lis `PLUGIN/rules/standard.md`, `RUN_DIR/plan.json`, `RUN_DIR/checks-solo-auditor.json`,
  `RUN_DIR/diff.patch` s'il existe, le `CLAUDE.md` du dépôt, `.claude/rules/*.md`, `docs/ai/*.md` et
  `.review-gate/architecture.md` s'ils existent.
- Lis en entier chaque fichier du lot, puis les fichiers dont il dépend (middleware, services, helpers,
  modèles) et **tous les appelants** des éléments modifiés, supprimés ou renommés (Grep sur tout le dépôt).

## 2. Passe (une sortie par ligne `SOLO_JOB`)
Passe en revue les domaines **un par un** : logique et erreurs ; sécurité (chaque route : qui y accède,
à quelles données ?) ; contrats et données ; performance ; règles du projet, duplication, code en dur,
conventions, résidus ; régressions. Un défaut = une entrée : deux défauts sur la même ligne (ex. injection
et filtre d'entreprise absent) font **deux** entrées.
Écris `OUTPUT` au format de la section 7 du standard (`agent` : `solo-auditor`), avec les contrôles
`check_sets["solo-auditor"][kind]` pour chaque fichier du lot. Puis lance `RG coverage RUN_DIR --pass <n>`
et corrige la sortie jusqu'à `COVERAGE=COMPLETE` (au plus 3 essais).

`RG merge RUN_DIR`, puis suis `DECISION:` à la lettre :
- `NEXT_PASS` → nouvelle passe avec la stratégie indiquée (`PLUGIN/rules/strategies.md`). Cherche seulement
  ce qui manque : `findings` ne contient que les **nouveaux** problèmes, et un couple déjà rapporté à une
  passe précédente est marqué `ok`. `findings: []` est une réponse normale : n'invente rien.
- `STOP=…` → étape 3.

## 3. Vérification (change de rôle : cherche à **réfuter** chaque candidat)
`RG verify-plan RUN_DIR`. Pour chaque `CHUNK`, applique le « Mode audit » de
`PLUGIN/agents/finding-verifier.md` : cherche la ligne qui protège déjà (middleware, contrainte,
validation), rejette le théorique, recalcule la gravité avec le barème. Écris `OUTPUT` et valide-le avec
`RG validate OUTPUT --kind verdict`.

## 4. Rapport
`RG finalize RUN_DIR`. Si `FINALIZE=CONSOLIDATE` : fais toi-même le « Mode consolidation » du même
fichier (`INPUT`, `OUTPUT` de la ligne `CONSOLIDATE_JOB`), puis relance `RG finalize`. Si
`FINALIZE=INCOMPLETE` : corrige les sorties citées, puis relance (au plus 2 fois).
Dans la réponse finale, précise : « Mode solo : vérification faite par le même agent que l'audit. »

## Corrections (`/review-gate:fix`)
Après `RG fix-plan`, lance `diff_command` de `LOOP_DIR/plan.json` et relis les fichiers modifiés et leurs
appelants. Puis écris toi-même :
- chaque `CHECK_JOB` : « Mode correction » de `PLUGIN/agents/finding-verifier.md`, validé avec
  `RG validate OUTPUT --kind fixcheck` ;
- `DELTA_JOB` : `{"agent": "regression-auditor", "mode": "fix-delta", "findings": [...]}`, avec les seuls
  défauts **introduits** par tes corrections (mêmes champs que le standard, `findings: []` si aucun).
