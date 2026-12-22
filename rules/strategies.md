# Stratégies des passes internes

Une seule lecture rate toujours quelque chose. Relancer dix fois le même prompt revient à
retirer au sort dix lectures ; review-gate fait ces lectures lui-même, mais **différentes à
chaque passe**, et s'arrête quand une passe n'apporte plus rien (convergence décidée par
`rg.py merge`, pas par l'agent).

Chaque passe garde la même exigence : matrice de couverture complète, même format de sortie.

## Passe 1 — Stratégie A : fichier d'abord
Lire chaque fichier du lot en entier, de haut en bas, dans l'ordre du lot. Pour chaque fonction,
appliquer tous les contrôles assignés. Puis remplir la matrice.

## Passe 2 — Stratégie B : contrôle d'abord, ordre inverse
Parcourir les fichiers **en ordre inverse**. Pour **chaque contrôle**, l'un après l'autre,
chercher activement ses motifs dans tout le lot (`grep -n` sur les mots-clés du contrôle :
`await`, `catch`, `query`, `raw`, `req.`, `v-html`, `forEach`, `setInterval`…), puis lire le
contexte de chaque résultat. Cette passe trouve ce que la lecture linéaire a survolé.

## Passe 3 — Stratégie C : ce qui a été manqué
Lire `candidates.json` (problèmes déjà trouvés) : ne pas les redire. Chercher **délibérément** ce
que les deux passes précédentes ont pu rater :
- chemins d'erreur, branches `else`, `catch`, `finally`, valeurs par défaut ;
- cas limites (vide, null, 0, max, doublon, concurrence) de chaque entrée ;
- interactions entre fichiers du lot et avec leurs appelants ;
- mêmes défauts que ceux déjà trouvés, à d'autres endroits (même cause racine).
Si un problème déjà connu a des occurrences manquantes, le rapporter avec les occurrences
complètes : la fusion les regroupera.

## Passe 4 — Stratégie D : flux de données
Pour chaque entrée (paramètre de requête, corps, formulaire, événement, fichier, message de file,
variable d'environnement), suivre la donnée jusqu'à sa sortie (BDD, réponse, rendu, log, appel
externe) à travers les couches, front compris. À chaque étape : validation, autorisation,
transformation, format, gestion d'erreur.

Au-delà de 4 passes (configuration `passes.max`), la stratégie C est réutilisée.
