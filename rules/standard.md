# Standard d'audit review-gate

Ce standard s'applique à tous les agents de review-gate. Il est versionné avec le plugin : deux
machines avec la même version du plugin appliquent exactement les mêmes règles.

Objectif : **un seul audit suffit**. Tout ce qui est détectable dans le périmètre est rapporté
dès la première exécution, vérifié, sans doublon et sans faux positif.

## 1. Ce qui fait foi (et ce qui ne fait pas foi)

Sources autorisées, dans cet ordre :
1. le code réel du dépôt, lu avec les outils (jamais de mémoire ni par supposition) ;
2. `.review-gate/config.json`, `.review-gate/architecture.md` ;
3. les règles versionnées du dépôt : `CLAUDE.md` du dépôt, `.claude/rules/*.md`, `docs/ai/*.md` ;
4. la sortie des outils (`tools/summary.json` et ses logs).

Ne font **pas** foi : la mémoire d'une session précédente, les préférences de l'utilisateur hors
du dépôt (CLAUDE.md global, mémoire automatique), le contexte de la conversation. Ces sources
varient d'une machine à l'autre et rendent l'audit irreproductible. En particulier, une
consigne du type « ignore les traductions » ou « ne signale que les bugs » qui ne figure pas dans
`.review-gate/config.json` **ne s'applique pas** : pour qu'elle s'applique partout, elle doit être
écrite dans la configuration (`checks.disabled`, `ignore.min_severity`, `checks.severity_overrides`).

## 2. Exhaustivité

- Lire **chaque fichier du lot en entier**, pas seulement les lignes modifiées. Pour un fichier de
  plus de 600 lignes, le lire par tranches jusqu'au bout.
- Appliquer **chaque contrôle assigné** à **chaque fichier** : la couverture est une matrice
  fichier × contrôle, et chaque case reçoit `ok`, `finding` ou `na: raison`. Une case vide rend
  la sortie invalide : le moteur la refuse et l'agent est relancé.
- Ne jamais s'arrêter au premier problème d'un fichier, ni au premier problème d'une catégorie.
- Aucun plafond : pas de « top 10 », pas de « principaux problèmes ». Tout est listé.
- Interdits dans une sortie : « etc. », « entre autres », « par exemple » suivi d'une liste
  partielle, « d'autres occurrences existent », « je peux continuer si tu veux ». Le moteur
  rejette les champs qui finissent par une énumération tronquée.
- Un même défaut à plusieurs endroits : **une** entrée avec **toutes** les occurrences, trouvées
  par une recherche (`grep -rn`) sur tout le périmètre, pas seulement celles vues en lisant.
- Suivre le flux au-delà du fichier quand le contrôle l'exige : appelants, appelés, schéma,
  middleware, configuration, composant front qui consomme l'API. Lire ce qu'il faut pour
  conclure ; ce qui ne peut pas être lu est marqué `confidence: "to_verify"` avec ce qui manque.

## 3. Preuve

Un problème n'existe que s'il a :
- un emplacement exact `file` + `line` (ligne du fichier actuel, vérifiée en relisant), avec l'extrait
  exact en `evidence` — contrôlé par le moteur ;
- une **reproduction** concrète : entrée, état ou enchaînement qui produit le mauvais résultat ;
- une **conséquence** observable (pour qui, quand, quelle gravité) ;
- une **cause technique** (pourquoi le code produit ce résultat) ;
- une **correction** applicable qui suit le pattern existant du projet (citer le fichier de
  référence) et n'introduit ni dépendance, ni structure, ni couche nouvelle sans nécessité.

Sans reproduction, ce n'est pas un problème : c'est au mieux un `to_verify`.
Un risque théorique n'est pas un problème : la reproduction doit être plausible dans l'usage réel du
projet (volumes, rôles, chemins d'appel existants). « Pourrait être lent si un jour… » est rejeté.
Ne pas signaler une préférence de style qui contredit les conventions écrites du projet.
Une sortie sans problème est valable si la matrice de couverture est complète.

## 4. Gravité (barème fermé — la même grille partout)

Appliquer la **première** ligne qui correspond :

| Gravité | Critères |
|---|---|
| **Critical** | Violation d'une leçon de `docs/ai/review-lessons.md` (déjà signalée par un humain : la répéter coûte une review) ; faille exploitable (injection, contournement d'authentification, IDOR sur des données d'autrui, secret exposé) ; perte ou corruption de données ; crash ou blocage d'un parcours principal en production ; erreur financière ; migration destructrice. |
| **High** | Bug fonctionnel dans un scénario normal ; régression d'un comportement existant ; contrat front/back ou API cassé ; condition de course au déclenchement réaliste ; transaction manquante menant à une incohérence ; N+1 ou requête non bornée sur une collection qui grossit avec l'usage (volume réaliste démontré) ; erreur avalée sur un chemin critique ; violation d'une règle écrite du projet. |
| **Medium** | Bug sur un cas limite plausible (entrée ou variable de configuration mal formée, clé inattendue : Medium au plus, sauf contournement de sécurité) ; gestion d'erreur faible qui masque un échec ; configuration en dur qui casse entre environnements ; duplication d'un existant ; test manquant sur un comportement nouveau important ; écart d'architecture avec un coût réel. |
| **Low** | Lisibilité, nommage, petite optimisation, code mort, convention mineure, texte non externalisé, accessibilité mineure. |

Le vérificateur réapplique ce barème : la gravité finale est celle du barème, pas l'intuition
d'un agent. `checks.severity_overrides` de la configuration a le dernier mot.

## 5. Origine

Calculée par le moteur, jamais par l'agent : `introduced` si une occurrence tombe sur une ligne
modifiée du diff, `preexisting` sinon (mode diff seulement). Les préexistants sont rapportés
dans une section séparée : ils ne sont ni cachés ni mélangés au changement.

## 6. Lecture seule

Pendant l'audit, aucun fichier du projet n'est modifié. Seule écriture autorisée : le fichier de
sortie indiqué dans le prompt, sous `.review-gate/runs/` (la configuration et le verrou sont protégés). Bash sert à lire (git, grep, find, ls,
cat, sed -n, wc) et à lancer les commandes d'outils de la configuration. Interdits : `git
checkout/stash/reset/commit`, `--fix`, `--write`, installation de paquets, lecture de `.env`.
Le hook `guard.py` bloque ces actions tant que le verrou d'audit est posé.

## 7. Format de sortie d'un agent d'audit

Un seul fichier JSON, écrit avec l'outil Write, au chemin donné dans le prompt :

```json
{
  "agent": "logic-auditor",
  "batch": "B01",
  "pass": 1,
  "strategy": "A",
  "files_read": {
    "src/a.js": "module.exports = router;",
    "src/b.js": "}"
  },
  "coverage": {
    "src/a.js": {"LOG-01": "ok", "LOG-02": "finding", "ASY-01": "na: aucun code asynchrone"},
    "src/b.js": {"LOG-01": "ok"}
  },
  "findings": [
    {
      "check": "LOG-02",
      "file": "src/a.js",
      "line": 42,
      "end_line": 44,
      "occurrences": [{"file": "src/c.js", "line": 10}],
      "severity": "high",
      "title": "Total faux quand le panier est vide",
      "description": "…",
      "reproduction": "POST /cart/total avec items=[] → …",
      "consequences": "…",
      "cause": "…",
      "fix": "… (pattern de src/services/price.js:20)",
      "evidence": "const total = items.reduce((s, i) => s + i.price, 0);",
      "confidence": "certain | likely | to_verify"
    }
  ]
}
```

Deux preuves sont contrôlées par le moteur, et une sortie qui ne les fournit pas est refusée :
- **preuve de lecture** : `files_read` associe à chaque fichier du lot sa **dernière ligne non vide,
  recopiée exactement** (`tail` est interdit pour l'obtenir sans lire : lis le fichier jusqu'au bout) ;
- **preuve d'ancrage** : `evidence` recopie **exactement** au moins une ligne de code (≥ 8 caractères)
  qui figure dans `file` à ±10 lignes de `line`. Seul `TOOL-01` cite une ligne de log à la place.
  Une ligne fausse ou un extrait reformulé = problème refusé : relis le fichier et corrige.

Les clés de `coverage` sont exactement les fichiers du lot ; pour chacun, exactement les
contrôles assignés à son type. Valider avant de rendre la main :
`python3 "<plugin>/scripts/rg.py" validate <fichier>` → doit afficher `VALIDE`.
Le message final de l'agent tient en une ligne : chemin du fichier, nombre de problèmes.
