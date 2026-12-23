# Changelog

## Non publié

- `/review-gate:audit --solo` (ou `execution: "solo"`) : audit complet sans sous-agent.
- Audit lancé depuis un sous-dossier : la racine du dépôt git est utilisée (moteur et garde).
- Garde : commandes multi-lignes, opérateurs collés, `bash -c`, `eval`, substitutions, mots-clés du
  shell, `prettier -w`, options avant `install` et `migrate:*` sont maintenant analysés.
- Les outils Python n'écrivent plus de `__pycache__` dans le projet.
- Régression rapportée sur l'appelant cassé : la sortie n'est plus refusée à tort (relance évitée).
- Moins de tokens : chaque auditeur lit seulement ses contrôles, et le diff est fourni (`diff.patch`).
- `/review-gate:fix` : le contenu des nouveaux fichiers figure dans le diff à vérifier.

## 1.0.0 — 2026-12-22

Première version.
- `/review-gate:audit` : audit en lecture seule, passes internes jusqu'à convergence, checklist
  fermée de 63 contrôles, vérification de chaque problème, rapport unique avec empreinte.
- `/review-gate:fix` : correction en un lot, vérification des corrections et des régressions
  qu'elles introduisent, au plus 2 boucles.
- `/review-gate:init` : configuration versionnée par projet et carte d'architecture.
- Moteur déterministe `scripts/rg.py`, garde de lecture seule `scripts/guard.py`, tests et banc
  d'évaluation (rappel, faux positifs, stabilité).
