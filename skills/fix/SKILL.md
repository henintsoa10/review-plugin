---
name: fix
description: Corrige en un seul lot tous les problèmes validés du dernier rapport /review-gate:audit, en respectant l'architecture existante, puis vérifie les corrections (statut de chaque problème + régressions introduites par les corrections), en au plus deux boucles de vérification. Ne s'exécute que sur demande explicite.
argument-hint: "[--skip RG-001,RG-004] [--min critical|high|medium|low] [--include-preexisting] [--accept-incomplete] [dossier du run]"
disable-model-invocation: true
---

# Corrections review-gate

Arguments : $ARGUMENTS

`RG` désigne : `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/rg.py"`.

Principe : **tout le rapport validé est corrigé en une fois, puis vérifié en une fois**. Pas de
correction au fil de l'eau, pas de bilan partiel entre deux corrections. Une correction ne doit
rien casser d'autre : c'est vérifié par des agents indépendants avant de rendre la main.

**Modèle des agents** : une ligne de tâche (`JOB`, `CHUNK`, `CONSOLIDATE_JOB`, `CHECK_JOB`, `DELTA_JOB`)
qui se termine par `MODEL=<m>` se lance avec le paramètre `model: <m>` de l'outil Agent ; sans `MODEL=`,
n'en passe aucun.

## 1. Sélection

- Run : l'argument « dossier du run » s'il est donné, sinon `RG latest`.
- `RG fix-start RUN_DIR [--skip …] [--min …] [--include-preexisting] [--accept-incomplete]`.
  Code 5 = audit non convergé (ex. `--quick`) : recopie le message et arrête-toi, sauf si
  l'utilisateur a passé `--accept-incomplete`.
  Par défaut : tous les problèmes confirmés du changement ; les préexistants ne sont corrigés
  qu'avec `--include-preexisting`.
- Lis le fichier `SELECTED=` affiché (`RUN_DIR/fix/selected.json`) : ce sont **les seuls** problèmes à
  corriger ; ceux listés « Non sélectionnés » ne doivent pas être touchés. Lis aussi `RUN_DIR/map.md`.

## 2. Plan de correction (interne, sans le présenter)

1. Regroupe les problèmes par **cause racine** et par fichier : une cause = une correction
   cohérente appliquée à toutes ses occurrences.
2. Pour chaque groupe : relis le code actuel, le **fichier de référence** cité par la carte ou par
   la correction recommandée, et liste les **appelants** de ce que tu vas modifier.
3. Ordonne : contrats et schémas d'abord, puis back, puis front, puis tests.
4. Contraintes :
   - diff minimal, dans le style et les couches existants ; aucune nouvelle structure,
     dépendance ou couche sans nécessité démontrée ;
   - ne jamais modifier une migration commitée (en créer une nouvelle), ne jamais toucher `.env`,
     la CI, les lockfiles ou les manifestes de dépendances sans demande explicite ;
   - ne jamais affaiblir, supprimer ou désactiver un test ;
   - si une signature, un format de réponse ou une route change : adapter **tous** les appelants ;
   - si la correction recommandée est fausse ou dangereuse, ne l'applique pas et enregistre-le :
     `RG fix-decline RUN_DIR --id RG-00X --reason "<raison>"` (tracé dans le bilan, jamais rebouclé).

## 3. Appliquer toutes les corrections

Applique l'ensemble du plan. Ajoute ou adapte les tests quand le projet teste ce type de code
(`TEST-01`). Ne présente rien à l'utilisateur à ce stade.

## 4. Vérifier

1. `RG tools RUN_DIR --phase fix` ; corrige toi-même les erreurs des outils causées par tes
   modifications, puis relance.
2. `RG fix-plan RUN_DIR` → `LOOP_DIR`, les fichiers modifiés et des lignes `CHECK_JOB` / `DELTA_JOB`
   (le verrou est reposé : plus aucune modification jusqu'à `RG fix-finalize`).
   **Si `fix-start` a affiché `EXECUTION=solo`** : n'utilise jamais l'outil Agent ; fais toi-même ces
   contrôles selon `${CLAUDE_PLUGIN_ROOT}/rules/solo.md` (section Corrections), puis passe au point 4.
3. En parallèle, dans un seul message :
   - un `review-gate:finding-verifier` par ligne `CHECK_JOB IDS=… OUTPUT=…` :
     ```
     PLUGIN=${CLAUDE_PLUGIN_ROOT}  RUN_DIR=<RUN_DIR>  LOOP_DIR=<LOOP_DIR>  MODE=fix-check
     IDS=<IDS de la ligne>  OUTPUT=<OUTPUT de la ligne>
     ```
   - un `review-gate:regression-auditor` pour la ligne `DELTA_JOB OUTPUT=…` :
     ```
     PLUGIN=${CLAUDE_PLUGIN_ROOT}  RUN_DIR=<RUN_DIR>  LOOP_DIR=<LOOP_DIR>  MODE=fix-delta
     OUTPUT=<OUTPUT de la ligne>
     ```
4. `RG fix-finalize RUN_DIR` (si `INCOMPLETE` : relance les agents cités, au plus 2 fois).

## 5. Boucler ou conclure

- `DECISION: LOOP_AGAIN` → corrige **ensemble** tous les problèmes non corrigés, partiels et
  introduits (`FX…`) listés dans le bilan, puis reprends à l'étape 4 (les `FX…` y seront contrôlés).
- `DECISION: STOP=DONE` ou `STOP=REMAINING` → étape 6. **Plus aucune modification du code après
  cette décision**, même pour un problème restant, partiel ou « à vérifier » : il est listé dans la
  réponse, jamais corrigé hors boucle (une correction non vérifiée est exactement ce que ce plugin évite).
- En cas d'erreur ou d'arrêt : `RG end` pour lever le verrou.

## 6. Réponse finale (la seule)

1. Recopie le bilan affiché par `RG fix-finalize` (statut de **chaque** problème + problèmes
   introduits par les corrections).
2. Liste les fichiers modifiés (`git status --short`) et les commandes d'outils lancées avec leur
   résultat.
3. Problèmes non appliqués volontairement : identifiant + raison.
4. « NON VÉRIFIÉ » pour tout ce qui n'a pas pu l'être.
5. Recommande un audit final de contrôle : `/review-gate:audit` (doit ne rien trouver de nouveau
   dans le changement).

Aucun commit, aucun push : l'utilisateur relit et commite lui-même.
