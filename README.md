# review-gate — code review exhaustif et reproductible pour Claude Code

Un seul `/review-gate:audit`, et le rapport contient **dès la première exécution** tout ce qui est
détectable dans le périmètre : vérifié sur le code réel, sans doublon, classé Critical / High /
Medium / Low, avec fichier:ligne, reproduction, conséquences, cause et correction.
Ensuite, `/review-gate:fix` corrige **tout le rapport en un lot** et vérifie que les corrections
ne cassent rien.

Il se place **après DevFlow** comme contrôle final indépendant :

```
/devflow:ticket  →  /devflow:self-review  →  /review-gate:audit  →  /review-gate:fix  →  /review-gate:audit
   développer         auto-correction          contrôle à froid       correction en lot     contrôle final
```

Il fonctionne aussi sans DevFlow. S'il existe, `docs/ai/` (conventions, leçons de review,
catalogue de réutilisation) est pris en compte.

## Les problèmes qu'il résout, et comment

| Problème constaté | Cause | Mécanisme de review-gate |
|---|---|---|
| Il faut relancer 10 fois pour tout trouver | Une review = une seule lecture, qui rate toujours quelque chose | **Passes internes** avec des stratégies différentes (fichier d'abord, contrôle d'abord en ordre inverse, « ce qui a été manqué », flux de données), répétées jusqu'à **convergence** : on s'arrête quand une passe n'apporte plus rien. La décision est prise par un script, pas par le modèle. |
| Un agent dit « vérifié » sans avoir lu, ou invente une ligne | Rien ne contrôle ce qu'il affirme | **Preuves contrôlées par le moteur** : chaque fichier doit être lu jusqu'au bout (dernière ligne recopiée), et chaque problème doit citer un extrait de code qui existe réellement à la ligne indiquée. Sinon la sortie est refusée et l'agent relancé. |
| La review survole | Le modèle choisit quoi regarder et quand s'arrêter | **Checklist fermée** de 63 contrôles versionnés (`checks/catalog.json`). Chaque fichier × contrôle doit recevoir `ok`, `finding` ou `na: raison` ; une case vide = sortie refusée et agent relancé. |
| Résultats différents entre deux PC | Modèle et effort différents, mémoire et CLAUDE.md global différents, contexte de conversation | Agents en **`model: opus`** fixé, **aucune mémoire d'agent**, préférences hors dépôt **ignorées** : seule la configuration versionnée `.review-gate/config.json` compte. Périmètre, lots, tri et origine calculés par un script déterministe. **Empreinte** dans chaque rapport (plugin, Claude Code, modèles, code, config, catalogue). |
| Les problèmes arrivent petit à petit | Le modèle répond avant d'avoir fini | **Aucune sortie intermédiaire** : l'orchestrateur ne rend la main qu'après fusion, vérification et rapport. Les formulations tronquées (« etc. », « entre autres ») sont rejetées par le moteur ; toutes les occurrences d'une même cause sont listées. |
| Faux positifs | Un agent affirme sans vérifier | Un **vérificateur indépendant** confirme ou rejette chaque candidat sur le code réel (et avec les outils), recalcule la gravité avec un **barème fermé**, fusionne les doublons. Les rejetés sont listés avec leur preuve. |
| Les corrections au fil de l'eau cassent autre chose | Chaque correction partielle est suivie d'une nouvelle review qui découvre les dégâts | `/review-gate:fix` corrige **tout en une fois**, par cause racine, puis un **audit de régression des corrections** et un **contrôle de chaque problème** (corrigé / partiel / non corrigé). Au plus 2 boucles. |
| Corrections qui ignorent l'architecture | Le modèle ne connaît pas le projet | **Cartographie** avant l'audit (couches, conventions, fichier de référence par type, appelants) ; chaque correction cite le pattern existant à imiter ; contrôles dédiés (`ARCH-02` structure étrangère, `DUP-01` duplication d'un existant, `PRJ-01` règles du projet). |

Limite honnête : aucun outil à base de LLM ne garantit 100 % de détection. review-gate maximise le
rappel et la stabilité, et le **banc d'évaluation** (`evals/`) les **mesure** : rappel sur des
défauts plantés, faux positifs sur un changement propre, stabilité entre exécutions.

## Résultats mesurés (banc d'évaluation, 2026-12-22)

| Scénario | Modèle | Exécutions | Résultat |
|---|---|---|---|
| express, 12 défauts plantés | Haiku | 4 | **12/12 à chaque exécution** : rappel et stabilité de 100 % |
| express, 12 défauts plantés | **Opus** | 1 | **12/12** ; coût de 12 $ pour l'audit |
| laravel, 13 défauts plantés | Haiku | 2 | **13/13 à chaque exécution** |
| express, changement propre | Haiku | 2 (après correctifs) | **0 faux positif ≥ Medium** |
| laravel, changement propre | Haiku | 2 | un vrai défaut de la fixture trouvé ; une remarque fondée (énumération 403/404) ; une gravité surévaluée (High pour un cas limite), barème corrigé depuis |
| Cycle audit → `/review-gate:fix` → audit | Haiku | 1 | 16 problèmes : 15 corrigés et vérifiés, 1 partiel (rotation d'un secret dans l'historique git, impossible dans le code). Corrections arrêtées après 2 boucles. Écarts corrigés depuis : une modification faite hors boucle, une valeur en dur laissée par une correction |

Coût avec Haiku : environ 0,50 à 1,50 $ par audit. Coût avec Opus : environ 12 $ par audit sur un petit changement.

## Installation

Prérequis : Claude Code, `git`, `python3` (≥ 3.8, bibliothèque standard seulement), `jq`.

### Depuis GitHub (recommandé : identique sur tous les PC)

```bash
claude plugin marketplace add henintsoa10/review-plugin      # dépôt GitHub de ce plugin
claude plugin install review-gate@henintsoa-review-gate
```

### Depuis un dossier local (développement)

```bash
claude plugin marketplace add ~/dev/review-plugin
claude plugin install review-gate@henintsoa-review-gate
# ou, pour une seule session : claude --plugin-dir ~/dev/review-plugin
```

### Même configuration sur toutes les machines

1. Dans chaque projet : `/review-gate:init`, relire puis **commiter** `.review-gate/config.json`
   et `.review-gate/architecture.md`.
2. Déclarer le plugin dans le `.claude/settings.json` **du projet** (commité), pour que chaque
   collaborateur et chaque PC l'obtienne automatiquement :
   ```json
   {
     "extraKnownMarketplaces": {
       "henintsoa-review-gate": { "source": { "source": "github", "repo": "henintsoa10/review-plugin" } }
     },
     "enabledPlugins": { "review-gate@henintsoa-review-gate": true }
   }
   ```
3. Garder la même version du plugin et de Claude Code sur les PC (`claude plugin update
   review-gate@henintsoa-review-gate`, `claude update`). L'empreinte du rapport permet de vérifier
   que deux audits sont comparables.

## Utilisation

```
/review-gate:audit                         # travail en cours : commits de la branche + non commité + non suivi
/review-gate:audit --base develop          # par rapport à une autre branche
/review-gate:audit src/billing app/Http    # dossiers ou fichiers précis (aussi hors git)
/review-gate:audit --all                   # tout le projet
/review-gate:audit --solo                  # sans aucun sous-agent : économe, pour un petit changement
/review-gate:audit --quick                 # une seule passe (plus rapide, moins exhaustif)
/review-gate:audit --passes 3 paiements Stripe et droits d'accès   # nb minimal de passes + points d'attention

/review-gate:fix                           # corrige tous les problèmes du changement du dernier audit
/review-gate:fix --skip RG-004,RG-007      # sauf ceux-là
/review-gate:fix --min high                # seulement Critical et High
/review-gate:fix --include-preexisting     # y compris les problèmes préexistants
```

L'audit ne modifie **jamais** le projet : un hook (`scripts/guard.py`) bloque toute écriture hors de
`.review-gate/runs/` tant que l'audit tourne (commandes analysées, chemins normalisés, secrets jamais lus). Rapports et traces : `.review-gate/runs/<date>/` (ignoré par git) :
`report.md` (rapport complet), `report.json` (pour les outils), `plan.json`, `findings/`,
`verify/`, `tools/`, `map.md`.

## Déroulement d'un audit

1. **Périmètre** (`rg.py start`) : fichiers du diff (renommages et suppressions compris), non commités
   et non suivis ; configuration lue **depuis la base** (une branche ne choisit pas sa propre review) ; exclusions
   (dépendances, générés, binaires, secrets jamais lus) ; type de chaque fichier ; découpage
   déterministe en lots ; contrôles applicables ; verrou de lecture seule ; empreinte.
2. **Outils** (`rg.py tools`) : types, lint, syntaxe détectés automatiquement (tsc, eslint,
   php -l, phpstan, py_compile, bash -n, shellcheck) ou déclarés dans la configuration. Jamais
   de `--fix`. Tests seulement si `tools.run_tests` est vrai.
3. **Cartographie** (`architecture-mapper`) : stack, couches, conventions, fichiers de
   référence, appelants et appelés de chaque fichier du périmètre.
4. **Passes** : par lot, en parallèle, `logic-auditor`, `security-auditor`,
   `data-contract-auditor`, `performance-auditor`, `maintainability-auditor`, plus
   `regression-auditor` sur tout le diff. Après chaque passe : contrôle de couverture (relance des
   trous), fusion, décision de convergence.
5. **Vérification** (`finding-verifier`) : chaque candidat confirmé, rejeté, incertain ou doublon.
6. **Rapport** (`rg.py finalize`) : tri par gravité, origine calculée (introduit / préexistant),
   sections séparées, couverture, outils, empreinte.

## Configuration (`.review-gate/config.json`, commitée)

| Clé | Rôle | Défaut |
|---|---|---|
| `scope.exclude` | globs exclus de l'audit | `[]` |
| `layers` | corrige le classement : `[{"glob": "client/**", "kind": "frontend"}]` (types : backend, frontend, test, migration, sql, config, script, other) | `[]` |
| `batching` | taille des lots (`max_files`, `max_lines`) | 12 / 2500 |
| `passes` | `min`, `max`, `converge_min_severity` (une passe qui trouve du nouveau à ce niveau ou plus en déclenche une autre) | 2 / 4 / medium |
| `checks.disabled` | contrôles désactivés pour **tout le monde** (ex. `["I18N-01", "A11Y-01"]`) | `[]` |
| `checks.severity_overrides` | gravité imposée par contrôle (ex. `{"HARD-02": "low"}`) | `{}` |
| `ignore.paths`, `ignore.min_severity` | chemins ignorés, seuil de gravité rapporté | `[]`, low |
| `report.preexisting` | `separate` (section à part), `inline`, `hide` | separate |
| `project_rules` | contrôles propres au projet : `{"id": "PRJ-BIL-31", "agent": "security-auditor", "title": "…", "look_for": "…", "severity": "critical", "applies": ["backend"]}` | `[]` |
| `tools` | `auto`, `run_tests`, `timeout`, `commands: [{"name", "kind", "cmd"}]` | auto, false, 300 |
| `execution` | `agents` (auditeurs spécialisés en parallèle) ou `solo` (agent principal seul ; vérification moins indépendante) | agents |
| `verification.chunk_size` | candidats par vérificateur | 10 |

Une préférence d'équipe (« pas de remarques de traduction », « que les vrais bugs ») ne
s'applique de façon identique sur tous les PC que si elle est écrite ici. Les consignes de
mémoire ou de CLAUDE.md global sont volontairement ignorées par l'audit.

## Contrôles

63 contrôles, répartis entre 6 auditeurs : logique et cas limites, asynchronisme et concurrence,
gestion d'erreurs, ressources, diagnostics d'outils ; sécurité (injections, XSS, authentification,
IDOR, validation, secrets, HTTP/session, upload, SSRF, crypto, dépendances) ; contrats front ↔ back,
compatibilité d'API, validation entre couches, transactions, intégrité, requêtes, migrations,
sérialisation, idempotence, environnements ; performance (N+1, requêtes non bornées, algorithmes,
rendu, I/O, cache, bundle) ; règles du projet, architecture, duplication, code en dur, conventions,
code mort, logs, tests, i18n, accessibilité ; régressions (appelants, comportement, éléments
supprimés, effets globaux). Détail : `checks/catalog.json`. Méthode : `rules/standard.md`,
`rules/strategies.md`.

## Coût et durée

Les agents sont en Opus. Ordre de grandeur pour un changement de 10 fichiers : 1 lot × 5 auditeurs
× 2 à 4 passes + régression + vérification ≈ 15 à 25 agents. C'est voulu : la fiabilité passe avant
la rapidité. `--quick` (1 passe) ou `passes.min: 1` réduisent le coût.

Mesuré : environ 12 $ par audit en Opus sur un petit changement, contre 0,50 à 1,50 $ en Haiku, avec la
même détection sur le banc. Le modèle se choisit sans toucher au plugin :

```json
"models": { "auditors": "sonnet", "verifier": "opus" }
```

dans `.review-gate/config.json` (valeurs `default` = Opus, `opus`, `sonnet`, `haiku`), ou pour un seul
audit : `/review-gate:audit --model sonnet`. Le modèle utilisé fait partie de l'empreinte du rapport.
Usage conseillé : Sonnet au quotidien, Opus (défaut) pour l'audit avant fusion.

## Développement

```bash
bash tests/run.sh                      # moteur et garde, sans LLM (161 tests)
claude plugin validate . --strict      # manifeste, skills, agents
bash evals/run.sh express defects 3    # banc réel : rappel, faux positifs, stabilité (coûteux)
```

Structure :

```
.claude-plugin/   plugin.json, marketplace.json
skills/           audit (orchestrateur), fix (correction en lot), init (configuration)
agents/           architecture-mapper, 6 auditeurs, finding-verifier — tous model: opus
scripts/rg.py     moteur déterministe (périmètre, couverture, fusion, convergence, rapport)
scripts/guard.py  hook de lecture seule pendant l'audit
checks/           catalogue versionné des contrôles
rules/            standard d'audit et stratégies des passes
templates/        configuration par défaut d'un projet
tests/            tests du moteur et de la garde
evals/            banc d'évaluation (projets piégés express et laravel)
```

## Licence

MIT
