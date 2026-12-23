---
name: audit
description: Code review exhaustif et reproductible en une seule exécution, en lecture seule — cartographie de l'architecture, outils (lint, types), passes internes multiples jusqu'à convergence par agents spécialisés (logique, sécurité, contrats et BDD, performance, maintenabilité, régressions), vérification de chaque problème sur le code réel, puis UN rapport final complet (gravité, fichier:ligne, reproduction, conséquences, cause, correction). À utiliser après le développement et l'auto-review DevFlow, avant la review humaine ou la fusion.
argument-hint: "[chemins… | --base <ref> | --all] [--solo] [--quick] [--passes N] [--model opus|sonnet|haiku] [points d'attention]"
---

# Audit review-gate

Arguments : $ARGUMENTS

Tu es l'**orchestrateur**. Tu ne cherches pas les problèmes toi-même et tu ne modifies **aucun**
fichier du projet : tu enchaînes les étapes ci-dessous, sans en sauter, sans demander de
confirmation entre elles, et tu ne rends la main qu'une fois le rapport final produit.

Règles absolues :
- **Aucune sortie intermédiaire** à l'utilisateur : pas de « premiers résultats », pas de liste
  partielle, pas de « veux-tu que je continue ». Une seule réponse finale, à l'étape 7.
- Les décisions (périmètre, lots, couverture, convergence, origine, tri) sont prises par
  `rg.py`. Tu suis ses lignes `DECISION:`, `COVERAGE=`, `FINALIZE=` à la lettre.
- Les préférences hors dépôt (mémoire, CLAUDE.md global) ne réduisent pas l'audit : voir
  `${CLAUDE_PLUGIN_ROOT}/rules/standard.md` section 1.

`RG` désigne : `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/rg.py"`.
Lance-la telle quelle, une commande par appel (sans `cd`, `;` ni `echo` autour : cela provoque des refus de permission) ;
elle trouve seule la racine du projet.

## 1. Démarrer

Traduis les arguments : chemins → arguments positionnels ; `--base <ref>`, `--all`, `--solo`, `--quick`,
`--passes N`, `--model <m>` tels quels ; le texte restant → `--focus "<texte>"`. Sans argument : le travail en
cours (branche + non commité + non suivi).

```
RG start <arguments traduits>
```
Note `RUN_DIR` et les lignes `JOB …` (tâches de la passe 1). Code 3 = périmètre vide : dis-le en une
ligne et arrête-toi. Code 2 = erreur (configuration invalide, audit déjà en cours…) : rapporte le
message tel quel et arrête-toi.
Le verrou d'audit est posé : le hook bloque toute modification du projet jusqu'à `RG end`.

**Modèle des agents** : une ligne de tâche (`JOB`, `CHUNK`, `CONSOLIDATE_JOB`, `CHECK_JOB`, `DELTA_JOB`)
qui se termine par `MODEL=<m>` se lance avec le paramètre `model: <m>` de l'outil Agent ; sans `MODEL=`,
n'en passe aucun.

**Si `start` affiche `EXECUTION=solo`** : n'utilise **jamais** l'outil Agent. Lis
`${CLAUDE_PLUGIN_ROOT}/rules/solo.md` et suis-le à la place des étapes 2 à 5, puis reprends à l'étape 6.

## 2. Outils et cartographie (en parallèle, dans un seul message)

- Bash : `RG tools RUN_DIR` (lint, types, syntaxe ; tests seulement si la configuration le permet).
- Agent `review-gate:architecture-mapper` avec le prompt :
  `PLUGIN=${CLAUDE_PLUGIN_ROOT}  RUN_DIR=<RUN_DIR>  OUTPUT=<RUN_DIR>/map.md`
  (avec `model: <a>` si la ligne `MODELS auditors=<a>` de `start` ne dit pas `default`).

## 3. Passes d'audit (boucle)

Commence à `PASS=1`. Pour chaque passe :

**a. Lancer** en parallèle, dans **un seul message**, exactement un agent par ligne `JOB` affichée
par `rg.py` (par `start` pour la passe 1, par `merge` pour les suivantes ; `RG jobs RUN_DIR --pass <n>`
les réaffiche). Ne calcule jamais toi-même la liste des tâches.

Une ligne `JOB agent=review-gate:<agent> BATCH=<b> PASS=<n> STRATEGY=<s> OUTPUT=<chemin>` donne le
`subagent_type` et le prompt, qui contient ces lignes et rien d'autre (aucun avis sur le code) :
```
PLUGIN=${CLAUDE_PLUGIN_ROOT}
RUN_DIR=<RUN_DIR>
BATCH=<b>
PASS=<n>
STRATEGY=<s>
OUTPUT=<chemin>
FOCUS=<points d'attention ou « aucun »>
```

**b. Couverture** : `RG coverage RUN_DIR --pass <n>`.
Si `COVERAGE=INCOMPLETE` : relance **uniquement** les lignes `JOB` réaffichées, avec le même prompt
plus `COMPLETE=<couples manquants et erreurs affichés pour cet agent>`. Puis relance `RG coverage`.
Au plus 2 relances par agent ; au-delà, continue : le moteur l'écrira « NON VÉRIFIÉ » dans le rapport.

**c. Fusion et décision** : `RG merge RUN_DIR`.
- `MERGE=INVALID` → relance les agents des sorties citées avec `COMPLETE=<erreurs>`, puis `RG merge` ;
- `DECISION: NEXT_PASS=<n+1> STRATEGY=<X>` → recommence en a. avec les lignes `JOB` affichées ;
- `DECISION: STOP=…` → passe à l'étape 4.
Ne décide jamais toi-même d'arrêter ou de continuer.

## 4. Vérification de chaque candidat

`RG verify-plan RUN_DIR` → une ligne `CHUNK=<chemin> (…) → OUTPUT=<chemin>` par lot de candidats.
Lance en parallèle, dans un seul message, un `review-gate:finding-verifier` par ligne :
```
PLUGIN=${CLAUDE_PLUGIN_ROOT}
RUN_DIR=<RUN_DIR>
CHUNK=<chemin du chunk>
OUTPUT=<chemin donné par OUTPUT=>
```
Aucun candidat → étape 5 directement.

## 5. Rapport

`RG finalize RUN_DIR`.
Si `FINALIZE=CONSOLIDATE` (code 4) : lance **un** `review-gate:finding-verifier` avec
`PLUGIN=${CLAUDE_PLUGIN_ROOT}  RUN_DIR=<RUN_DIR>  MODE=consolidate  INPUT=<INPUT>  OUTPUT=<OUTPUT>`
(valeurs de la ligne `CONSOLIDATE_JOB`), puis relance `RG finalize RUN_DIR` (au plus 2 fois).
Si `FINALIZE=INCOMPLETE` : relance le vérificateur sur les lots cités (au plus 2 fois), puis
`RG finalize` à nouveau. `--accept-incomplete` n'est permis que si une passe demandée n'a pas pu être
menée au bout après 2 relances : le rapport l'indique alors « NON VÉRIFIÉ ».

## 6. Lever le verrou

`RG end` — **toujours**, y compris après une erreur ou un arrêt.

## 7. Réponse finale (la seule)

1. Recopie **tel quel** le tableau affiché par `RG finalize` (il contient **tous** les problèmes
   confirmés, sans exception).
2. Sous le tableau, pour chaque problème Critical et High : 2 lignes (reproduction, correction).
3. Donne le chemin de `REPORT_MD` : rapport complet (détail de chaque problème avec reproduction,
   conséquences, cause, correction, preuve ; préexistants ; à vérifier ; faux positifs écartés ;
   outils ; couverture ; empreinte).
4. Recopie les lignes `NON VÉRIFIÉ : …` affichées par `RG finalize` (convergence non atteinte,
   couverture incomplète, outils absents), ou écris « Tout a été vérifié » s'il n'y en a aucune.
5. Termine par : « Pour corriger tout le rapport en un seul lot : `/review-gate:fix`
   (exclure : `--skip RG-00X,…`). »

N'ajoute aucun problème qui n'est pas dans le rapport et n'en retire aucun.
