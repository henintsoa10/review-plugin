---
name: init
description: Prépare un projet pour review-gate — crée la configuration versionnée .review-gate/config.json (partagée entre toutes les machines via git), détecte les outils de qualité et génère .review-gate/architecture.md, la carte de référence du projet à relire et commiter.
argument-hint: "[--no-map]"
disable-model-invocation: true
---

# Initialisation review-gate

Arguments : $ARGUMENTS

`RG` désigne : `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/rg.py"`.

1. `RG init` : crée `.review-gate/config.json` (s'il n'existe pas)
   et `.review-gate/.gitignore` (ignore `runs/` et `state/`), puis affiche le classement
   automatique des fichiers et les outils détectés.
2. Compare le classement affiché à la structure réelle. Si des fichiers sont mal classés
   (ex. du front classé `backend`), **propose** des entrées `layers`
   (`{"glob": "client/**", "kind": "frontend"}`) ; si des outils manquent (tests, phpstan,
   `dotnet build`…), **propose** des entrées `tools.commands`
   (`{"name": "phpstan", "kind": "static", "cmd": "vendor/bin/phpstan analyse --no-progress"}`).
   Montre le JSON proposé et demande validation avant de l'écrire dans `.review-gate/config.json`.
   Rappel à donner : les tests ne sont lancés que si `tools.run_tests` vaut `true`, car ils peuvent
   toucher une base de données.
3. Sauf `--no-map` : lance l'agent `review-gate:architecture-mapper` avec
   `PLUGIN=${CLAUDE_PLUGIN_ROOT}  MODE=init  OUTPUT=<ROOT>/.review-gate/architecture.md`
   (`ROOT` : ligne affichée par `RG init`).
4. Si le projet a des préférences de review propres à l'équipe (ex. « pas de remarques de
   traduction »), explique qu'elles ne s'appliquent sur toutes les machines que si elles sont
   écrites dans la configuration : `checks.disabled` (ex. `["I18N-01"]`),
   `checks.severity_overrides`, `ignore.min_severity`, ou une règle `project_rules`.
5. Termine par : fichiers créés, puis
   « Relis `.review-gate/architecture.md` et `.review-gate/config.json`, puis commite-les :
   toutes les machines utiliseront alors exactement la même configuration. »
