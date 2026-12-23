#!/usr/bin/env python3
"""review-gate : moteur déterministe de l'audit.

Tout ce qui peut être décidé sans LLM est décidé ici, de la même façon sur chaque machine :
périmètre, découpage en lots, contrôles à appliquer, couverture exigée, dédoublonnage,
convergence des passes, origine des problèmes, tri, rendu du rapport et empreinte.

Bibliothèque standard uniquement (Python 3.8+).

Sous-commandes :
  start       verrou + périmètre + plan        (rg.py start --root DIR [--base REF | --all | chemins…] [--quick] [--passes N])
  tools       lint / types / tests configurés  (rg.py tools RUN [--phase audit|fix])
  coverage    couverture d'une passe           (rg.py coverage RUN --pass N)
  merge       fusion + décision de convergence (rg.py merge RUN)
  verify-plan découpe des candidats à vérifier (rg.py verify-plan RUN)
  finalize    rapport final                    (rg.py finalize RUN)
  end         retire le verrou                 (rg.py end --root DIR)
  latest      dernier audit terminé            (rg.py latest --root DIR)
  fix-start   instantané avant corrections     (rg.py fix-start RUN [--skip RG-001,…] [--min SEV])
  fix-plan    périmètre de la vérification     (rg.py fix-plan RUN)
  fix-finalize bilan des corrections           (rg.py fix-finalize RUN)
  init        configuration du projet          (rg.py init --root DIR)
  jobs        tâches (agent, lot) d'une passe   (rg.py jobs RUN --pass N)
  lock        pose le verrou à la main         (rg.py lock --root DIR [--reason TXT])
  fix-decline correction refusée, avec raison  (rg.py fix-decline RUN --id RG-003 --reason TXT)
  validate    contrôle d'un fichier d'agent    (rg.py validate FICHIER --kind agent|verdict|fixcheck)
"""
import argparse
import datetime as dt
import fnmatch
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SEVERITIES = ["low", "medium", "high", "critical"]
KINDS = ["backend", "frontend", "test", "migration", "sql", "config", "script", "other", "docs"]
SEV_RANK = {s: i for i, s in enumerate(SEVERITIES)}
SEV_LABEL = {"critical": "Critical", "high": "High", "medium": "Medium", "low": "Low"}
SEV_ICON = {"critical": "🔴", "high": "🟠", "medium": "🟡", "low": "🔵"}
STRATEGIES = {1: "A", 2: "B", 3: "C", 4: "D"}
LOCK_MAX_AGE = 6 * 3600
LINE_TOLERANCE = 3

DEFAULT_EXCLUDE = [
    "**/.git/**", "**/node_modules/**", "**/vendor/**", "**/dist/**", "**/build/**", "**/out/**",
    "**/target/**", "**/bin/**", "**/obj/**", "**/.next/**", "**/.nuxt/**", "**/coverage/**",
    "**/__pycache__/**", "**/.venv/**", "**/venv/**", "**/.idea/**", "**/.vscode/**",
    ".review-gate/**", "**/*.min.js", "**/*.min.css", "**/*.map", "**/*.lock",
    "**/package-lock.json", "**/npm-shrinkwrap.json", "**/pnpm-lock.yaml", "**/composer.lock",
    "**/*.png", "**/*.jpg", "**/*.jpeg", "**/*.gif", "**/*.ico", "**/*.webp", "**/*.pdf",
    "**/*.woff", "**/*.woff2", "**/*.ttf", "**/*.eot", "**/*.mp4", "**/*.zip", "**/*.gz",
]
SECRET_NAMES = re.compile(r"(^|/)(\.env(\.[^/]*)?|[^/]*\.(pem|key|p12|pfx|keystore|jks))$")
SECRET_OK = re.compile(r"\.env\.(example|sample|dist|template)$")

DEFAULT_CONFIG = {
    "version": 1,
    "scope": {"exclude": [], "include_docs": False},
    "layers": [],
    "batching": {"max_files": 12, "max_lines": 2500},
    "passes": {"min": 2, "max": 4, "converge_min_severity": "medium"},
    "checks": {"disabled": [], "severity_overrides": {}},
    "ignore": {"paths": [], "min_severity": "low"},
    "report": {"preexisting": "separate"},
    "project_rules": [],
    "tools": {"auto": True, "run_tests": False, "timeout": 300, "commands": []},
    "verification": {"chunk_size": 10},
    # Modèle des agents : default = celui de leur fichier (opus). auditors couvre aussi le cartographe.
    "models": {"auditors": "default", "verifier": "default"},
    # agents = sous-agents spécialisés en parallèle ; solo = l'agent principal fait tout (économe).
    "execution": "agents",
}
SOLO = "solo-auditor"


# ----------------------------------------------------------------------------- utilitaires

def die(msg, code=2):
    print(f"ERREUR : {msg}", file=sys.stderr)
    sys.exit(code)


def sha(text, n=12):
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:n]


def read_json(path, default=None):
    p = Path(path)
    if not p.exists():
        return default
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        die(f"JSON invalide dans {p} : {e}")


def write_json(path, data):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def git(root, *args, check=False):
    r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    if check and r.returncode != 0:
        die(f"git {' '.join(args)} : {r.stderr.strip()}")
    return r.stdout if r.returncode == 0 else ""


def is_git(root):
    return git(root, "rev-parse", "--is-inside-work-tree").strip() == "true"


def project_root(path):
    """Racine du dépôt git contenant `path` (git diff donne des chemins relatifs à elle), sinon `path` lui-même."""
    root = Path(path).resolve()
    top = git(root, "rev-parse", "--show-toplevel").strip()
    return Path(top).resolve() if top else root


def glob_to_re(pattern):
    """Glob avec ** (n'importe quelle profondeur), * et ? (sans traverser /)."""
    i, out = 0, ""
    while i < len(pattern):
        c = pattern[i]
        if pattern.startswith("**/", i):
            out += "(?:.*/)?"; i += 3; continue
        if pattern.startswith("**", i):
            out += ".*"; i += 2; continue
        out += "[^/]*" if c == "*" else "[^/]" if c == "?" else re.escape(c)
        i += 1
    return re.compile("^" + out + "$")


def matches(path, patterns):
    return any(glob_to_re(p).match(path) for p in patterns)


def deep_merge(base, over):
    out = dict(base)
    for k, v in (over or {}).items():
        out[k] = deep_merge(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return out


def validate_config(cfg, source):
    errors = []
    sev_keys = [("passes.converge_min_severity", cfg["passes"].get("converge_min_severity")),
                ("ignore.min_severity", cfg["ignore"].get("min_severity"))]
    sev_keys += [(f"checks.severity_overrides.{k}", v) for k, v in cfg["checks"].get("severity_overrides", {}).items()]
    for key, v in sev_keys:
        if v not in SEV_RANK:
            errors.append(f"{key} = {v!r} (attendu : critical | high | medium | low, en minuscules)")
    for key in ("min", "max"):
        if not isinstance(cfg["passes"].get(key), int) or cfg["passes"][key] < 1:
            errors.append(f"passes.{key} doit être un entier ≥ 1")
    if isinstance(cfg["passes"].get("min"), int) and isinstance(cfg["passes"].get("max"), int) and cfg["passes"]["max"] < cfg["passes"]["min"]:
        errors.append("passes.max doit être ≥ passes.min")
    for key in ("max_files", "max_lines"):
        if not isinstance(cfg["batching"].get(key), int) or cfg["batching"][key] < 1:
            errors.append(f"batching.{key} doit être un entier ≥ 1")
    if cfg["report"].get("preexisting") not in ("separate", "inline", "hide"):
        errors.append("report.preexisting : separate | inline | hide")
    for layer in cfg.get("layers", []):
        if not isinstance(layer, dict) or not layer.get("glob") or layer.get("kind") not in KINDS:
            errors.append(f"layers : {layer} (attendu {{glob, kind}}, kind parmi {', '.join(KINDS)})")
    for c in cfg["tools"].get("commands", []):
        if not isinstance(c, dict) or not c.get("name") or not c.get("cmd"):
            errors.append(f"tools.commands : {c} (attendu {{name, cmd, kind}})")
    if cfg.get("execution") not in ("agents", "solo"):
        errors.append("execution : agents | solo")
    for key, val in cfg.get("models", {}).items():
        if key not in ("auditors", "verifier") or val not in MODEL_CHOICES:
            errors.append(f"models.{key} : {val} (clés auditors | verifier, valeurs {' | '.join(MODEL_CHOICES)})")
    if errors:
        die(f"configuration invalide ({source}) :\n  " + "\n  ".join(errors))


def load_config(root, base=None):
    """Configuration du projet. En mode diff, celle de la BASE fait foi : le changement audité ne choisit pas
    sa propre review. Renvoie (config fusionnée, config brute, avertissement éventuel)."""
    path = Path(root) / ".review-gate" / "config.json"
    work = read_json(path, {})
    raw, warning = work, ""
    if base:
        text = git(root, "show", f"{base}:.review-gate/config.json")
        if text:
            try:
                raw = json.loads(text)
            except json.JSONDecodeError:
                die("configuration de la base illisible (.review-gate/config.json)")
            if raw != work:
                warning = ("la configuration .review-gate/config.json est modifiée par le changement : celle de la base "
                           "est appliquée ; la nouvelle s'appliquera une fois fusionnée")
    cfg = deep_merge(DEFAULT_CONFIG, raw)
    validate_config(cfg, "base" if raw is not work else str(path))
    return cfg, raw, warning


def plugin_version():
    return (read_json(PLUGIN_ROOT / ".claude-plugin" / "plugin.json", {}) or {}).get("version", "?")


MODEL_CHOICES = ("default", "opus", "sonnet", "haiku")


def effective_models(cfg, override=None):
    m = dict(DEFAULT_CONFIG["models"], **cfg.get("models", {}))
    if override:
        m = {k: override for k in m}
    return m


def model_tag(plan, role):
    """Suffixe MODEL=… des lignes de tâche ; rien si le modèle du fichier de l'agent s'applique."""
    m = (plan.get("models") or {}).get(role, "default")
    return "" if m == "default" else f" MODEL={m}"


def agent_models():
    out = {}
    for f in sorted((PLUGIN_ROOT / "agents").glob("*.md")):
        m = re.search(r"^model:\s*(\S+)", f.read_text(encoding="utf-8"), re.M)
        out[f.stem] = m.group(1) if m else "?"
    return out


def claude_version():
    """Version de Claude Code : l'alias de modèle (opus) en dépend, elle fait donc partie de l'empreinte."""
    try:
        r = subprocess.run(["claude", "--version"], capture_output=True, text=True, timeout=15)
        return r.stdout.strip().split(" ")[0] or "?"
    except (OSError, subprocess.TimeoutExpired):
        return "?"


def method_hash():
    """Agents, skills, standard et stratégies : modifier un prompt change l'empreinte, même sans nouvelle version."""
    parts = []
    for pattern in ("agents/*.md", "skills/*/SKILL.md", "rules/*.md"):
        for f in sorted(PLUGIN_ROOT.glob(pattern)):
            parts.append(f.name + file_hash(f))
    return sha("".join(parts), 16)


def file_hash(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]
    except OSError:
        return "absent"


def is_binary(path):
    try:
        with open(path, "rb") as fh:
            return b"\0" in fh.read(8192)
    except OSError:
        return True


def count_lines(path):
    try:
        with open(path, "rb") as fh:
            return sum(1 for _ in fh)
    except OSError:
        return 0


# ----------------------------------------------------------------------------- catalogue

def load_catalog(cfg):
    cat = read_json(PLUGIN_ROOT / "checks" / "catalog.json")
    checks = list(cat["checks"])
    known = {c["id"] for c in checks}
    for rule in cfg.get("project_rules", []):
        missing = [k for k in ("id", "agent", "title", "look_for") if not rule.get(k)]
        if missing:
            die(f"règle de projet incomplète ({', '.join(missing)}) : {rule}")
        if rule["id"] in known:
            die(f"règle de projet {rule['id']} : identifiant déjà utilisé par le catalogue")
        if rule["agent"] not in cat["agents"] or rule["agent"] in ("finding-verifier", "architecture-mapper"):
            die(f"règle de projet {rule['id']} : agent inconnu {rule['agent']}")
        checks.append({"category": "Projet", "applies": ["*"], "severity": "medium", **rule, "project": True})
    disabled = set(cfg["checks"].get("disabled", []))
    checks = [c for c in checks if c["id"] not in disabled]
    return cat, checks


# ----------------------------------------------------------------------------- périmètre

def classify(path, cfg):
    for layer in cfg.get("layers", []):
        if matches(path, [layer["glob"]]):
            return layer["kind"]
    low = path.lower()
    name = low.rsplit("/", 1)[-1]
    ext = "." + name.rsplit(".", 1)[-1] if "." in name else ""
    base_name = path.rsplit("/", 1)[-1]
    if re.search(r"(^|/)(tests?|__tests__|spec|e2e|cypress)/", low) or re.search(r"\.(test|spec|e2e|cy)\.[a-z]+$", low) \
            or re.search(r"[a-z0-9](Test|Tests|Spec|IT)\.(php|java|cs|kt|scala|groovy)$", base_name) \
            or re.search(r"_(test|spec)\.(go|py|rb|ex|exs)$", name) or re.fullmatch(r"test_.+\.py", name):
        return "test"
    if re.search(r"(^|/)(migrations?|db/migrate|database/migrations|flyway|liquibase)/", low):
        return "migration"
    if ext == ".sql":
        return "sql"
    if ext in (".md", ".rst", ".txt", ".adoc"):
        return "docs"
    if ext in (".sh", ".bash", ".ps1", ".bat") or name in ("makefile",):
        return "script"
    if name in ("dockerfile", "docker-compose.yml", "docker-compose.yaml") or low.startswith(".github/") \
            or ext in (".json", ".yml", ".yaml", ".toml", ".ini", ".xml", ".properties", ".conf", ".neon") \
            or re.search(r"(^|/)\.env\.(example|sample|dist|template)$", low):
        return "config"
    if ext in (".vue", ".jsx", ".tsx", ".svelte", ".html", ".htm", ".css", ".scss", ".sass", ".less") \
            or re.search(r"\.(blade\.php|twig|cshtml|razor)$", name):
        return "frontend"
    if ext in (".js", ".ts", ".mjs", ".cjs"):
        strong_front = r"\.(component|directive|pipe|module|guard|resolver|interceptor)\.ts$|(^|/)(frontend|client|web|ui|webapp)/"
        front = r"(^|/)(components?|pages|views|layouts|hooks|composables|stores?|public|assets|app/src)/"
        back = r"(^|/)(server|api|routes?|controllers?|services?|models?|middlewares?|repositories|backend|lambda|functions|jobs|workers|policies)/"
        if re.search(strong_front, low) or (cfg.get("_angular") and re.search(r"(^|/)src/app/", low)):
            return "frontend"
        if re.search(back, low):
            return "backend"
        if re.search(front, low):
            return "frontend"
        return "backend"
    if ext in (".php", ".java", ".cs", ".py", ".go", ".rb", ".kt", ".scala", ".rs", ".ex", ".exs"):
        return "backend"
    return "other"


def resolve_base(root, explicit):
    def ok(ref):
        return git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").strip()
    if explicit:
        b = ok(explicit)
        if not b:
            die(f"référence de base introuvable : {explicit}")
        return b, f"fournie explicitement ({explicit})"
    default = ""
    head_ref = git(root, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD").strip()
    for cand in [head_ref, "origin/main", "origin/master", "origin/develop", "main", "master", "develop"]:
        if cand and ok(cand):
            default = cand
            break
    current = git(root, "branch", "--show-current").strip()
    if default and current != default.split("/", 1)[-1]:
        mb = git(root, "merge-base", "HEAD", default).strip()
        if mb and mb != ok("HEAD"):
            return mb, f"merge-base de {current or 'HEAD détaché'} avec {default}"
    up = git(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}").strip()
    if up:
        mb = git(root, "merge-base", "HEAD", up).strip()
        if mb and mb != ok("HEAD"):
            return mb, f"commits non poussés par rapport à {up}"
    head = ok("HEAD")
    if head:
        return head, "HEAD (modifications non commitées seulement)"
    return git(root, "hash-object", "-t", "tree", "/dev/null").strip(), "dépôt sans commit"


def changed_ranges(root, base, file, old_path=None):
    """Plages de lignes modifiées dans l'arbre de travail par rapport à la base (diff -U0).
    Une suppression pure (+N,0) marque les lignes N et N+1, entre lesquelles le code a disparu.
    Pour un renommage, l'ancien chemin est passé à git pour ne compter que les vraies modifications."""
    paths = [old_path, file] if old_path else [file]
    out = git(root, "diff", "-M", "-U0", "--no-color", base, "--", *paths)
    ranges = []
    for m in re.finditer(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", out, re.M):
        start, count = int(m.group(1)), int(m.group(2) or 1)
        ranges.append([start, start + count - 1] if count > 0 else [max(start, 1), start + 1])
    return ranges


def git_z(root, *args):
    return [x for x in git(root, *args, "-z").split("\0") if x]


def diff_status(root, base):
    """{chemin: (statut, ancien chemin)} — lu avec -z : chemins avec espaces ou accents intacts."""
    out = git(root, "diff", "--name-status", "-M", "-z", base).split("\0")
    status, i = {}, 0
    while i < len(out) and out[i]:
        code = out[i]
        if code[0] in "RC":
            old, new = out[i + 1], out[i + 2]
            status[new] = ("renamed" if code[0] == "R" else "added", old if code[0] == "R" else None)
            i += 3
        else:
            status[out[i + 1]] = ({"A": "added", "D": "deleted"}.get(code[0], "modified"), None)
            i += 2
    for f in git_z(root, "ls-files", "--others", "--exclude-standard"):
        status[f] = ("untracked", None)
    return status


def list_files(root, paths, all_files):
    if is_git(root):
        tracked = git_z(root, "ls-files")
        untracked = git_z(root, "ls-files", "--others", "--exclude-standard")
        universe = sorted({f for f in tracked + untracked if f and (Path(root) / f).is_file()})
    else:
        universe = sorted(str(p.relative_to(root)).replace(os.sep, "/") for p in Path(root).rglob("*") if p.is_file())
    if all_files:
        return universe
    out = []
    for raw in paths:
        rel = os.path.relpath(os.path.abspath(os.path.join(root, raw)), root).replace(os.sep, "/")
        if rel == ".":
            return universe
        if rel.startswith(".."):
            die(f"chemin hors du projet : {raw}")
        hits = [f for f in universe if f == rel or f.startswith(rel.rstrip("/") + "/") or fnmatch.fnmatch(f, rel)]
        if not hits:
            die(f"aucun fichier pour : {raw}")
        out.extend(hits)
    return sorted(set(out))


def build_scope(root, args, cfg, base=None, reason=""):
    mode, status = "diff", {}
    if args.all or args.paths:
        mode = "full" if args.all else "paths"
        files = list_files(root, args.paths, args.all)
    else:
        status = diff_status(root, base)
        files = sorted(f for f, (st, _) in status.items() if st != "deleted")
    exclude = DEFAULT_EXCLUDE + cfg["scope"].get("exclude", []) + cfg["ignore"].get("paths", [])
    kept, skipped = [], []
    for f in files:
        full = Path(root) / f
        if matches(f, exclude):
            skipped.append([f, "exclu"]); continue
        if SECRET_NAMES.search(f) and not SECRET_OK.search(f):
            skipped.append([f, "secret (jamais lu)"]); continue
        if not full.is_file() or is_binary(full):
            skipped.append([f, "binaire ou absent"]); continue
        kind = classify(f, cfg)
        if kind == "docs" and not cfg["scope"].get("include_docs"):
            skipped.append([f, "documentation"]); continue
        st, old = status.get(f, (mode, None))
        entry = {"path": f, "kind": kind, "lines": count_lines(full), "status": st, "hash": file_hash(full)}
        if old:
            entry["renamed_from"] = old
        if mode == "diff":
            entry["changed"] = [[1, entry["lines"]]] if st in ("added", "untracked") else changed_ranges(root, base, f, old)
        kept.append(entry)
    deleted = sorted(f for f, (st, _) in status.items() if st == "deleted")
    renamed_from = sorted(e["renamed_from"] for e in kept if e.get("renamed_from"))
    return {"mode": mode, "base": base, "base_reason": reason, "files": kept, "skipped": skipped, "deleted": deleted,
            "renamed_from": renamed_from}


def make_batches(files, cfg):
    max_files, max_lines = cfg["batching"]["max_files"], cfg["batching"]["max_lines"]
    groups = {}
    for f in files:
        parts = f["path"].split("/")
        groups.setdefault("/".join(parts[:2]) if len(parts) > 2 else parts[0] if len(parts) > 1 else ".", []).append(f)
    batches, cur, cur_lines = [], [], 0
    for key in sorted(groups):
        for f in groups[key]:
            if cur and (len(cur) >= max_files or cur_lines + f["lines"] > max_lines):
                batches.append(cur); cur, cur_lines = [], 0
            cur.append(f["path"]); cur_lines += f["lines"]
    if cur:
        batches.append(cur)
    return [{"id": f"B{i + 1:02d}", "files": b} for i, b in enumerate(batches)]


def check_sets(catalog, checks, kinds):
    out = {}
    for agent in catalog["agents"]:
        if agent in ("finding-verifier", "architecture-mapper"):
            continue
        out[agent] = {}
        for kind in sorted(kinds):
            ids = [c["id"] for c in checks if c["agent"] == agent and ("*" in c["applies"] or kind in c["applies"])]
            if ids:
                out[agent][kind] = ids
    return out


def expected_pairs(plan, agent, batch_id):
    files = {f["path"]: f["kind"] for f in plan["files"]}
    batch = plan["regression_files"] if batch_id == "ALL" else next(b["files"] for b in plan["batches"] if b["id"] == batch_id)
    sets = plan["check_sets"].get(agent, {})
    return {(p, c) for p in batch for c in sets.get(files[p], [])}


def lock_path(root):
    return Path(root) / ".review-gate" / "state" / "audit.lock"


def write_diff(root, scope, out):
    """Diff du périmètre (hors exclus et secrets), prêt à lire : les agents n'ont pas besoin de git."""
    paths = [f["path"] for f in scope["files"]] + scope["deleted"] + scope["renamed_from"]
    paths = [p for p in paths if not SECRET_NAMES.search(p) or SECRET_OK.search(p)]
    r = subprocess.run(["git", "--literal-pathspecs", "-C", str(root), "diff", "--no-ext-diff", "--no-color", "-M", scope["base"],
                        "--", *paths], capture_output=True) if paths else None
    out.write_bytes(r.stdout if r else b"")


def cmd_start(a):
    root = project_root(a.root)
    a.paths = [os.path.join(Path(a.root).resolve(), p) for p in a.paths]  # relatifs au dossier courant
    if a.passes is not None and a.passes < 1:
        die("--passes doit être ≥ 1")
    if a.base and (a.paths or a.all):
        die("--base ne se combine pas avec des chemins ou --all (ces modes auditent les fichiers entiers, sans diff)")
    lp = lock_path(root)
    if lp.exists() and time.time() - lp.stat().st_mtime < LOCK_MAX_AGE:
        die(f"un audit est déjà en cours ({lp.read_text(encoding='utf-8').strip()}). S'il a été interrompu : "
            f"python3 {PLUGIN_ROOT / 'scripts' / 'rg.py'} end --root {root}")
    base, reason = None, ""
    if not (a.all or a.paths):
        if not is_git(root):
            die("pas un dépôt git : indique des chemins ou --all")
        base, reason = resolve_base(root, a.base)
    cfg, raw, cfg_warning = load_config(root, base)
    cfg["_angular"] = (root / "angular.json").exists()
    catalog, checks = load_catalog(cfg)
    scope = build_scope(root, a, cfg, base, reason)
    if not scope["files"] and not scope["deleted"]:
        print("PÉRIMÈTRE VIDE : rien à auditer.")
        for f, why in scope["skipped"]:
            print(f"  ignoré : {f} ({why})")
        sys.exit(3)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    run = root / ".review-gate" / "runs" / stamp
    if run.exists():
        run = run.with_name(stamp + "-" + sha(str(time.time()), 4))
    for sub in ("findings", "verify", "tools"):
        (run / sub).mkdir(parents=True, exist_ok=True)
    gi = root / ".review-gate" / ".gitignore"
    if not gi.exists():
        gi.write_text("runs/\nstate/\n", encoding="utf-8")

    kinds = {f["kind"] for f in scope["files"]}
    sets = check_sets(catalog, checks, kinds)
    regression = scope["mode"] == "diff" and (any(f["status"] in ("modified", "renamed") for f in scope["files"]) or bool(scope["deleted"]))
    passes = dict(cfg["passes"])
    solo = a.solo or cfg["execution"] == "solo"
    if solo:
        # Un seul relecteur applique tous les contrôles ; une passe sans problème suffit à converger.
        merged = {}
        for agent, by_kind in sets.items():
            for kind, ids in by_kind.items():
                if agent != "regression-auditor" or regression:
                    merged.setdefault(kind, []).extend(ids)
        sets = {SOLO: merged}
        passes["min"] = 1
    if a.quick:
        passes.update(min=1, max=1)
    if a.passes:
        passes.update(min=a.passes, max=max(a.passes, passes["max"]))
    fp_parts = {
        "plugin": plugin_version(),
        "claude_code": os.environ.get("RG_CLAUDE_VERSION") or claude_version(),
        "models": {"agents": agent_models(), "effective": effective_models(cfg, a.model)},
        "head": git(root, "rev-parse", "HEAD").strip() or "non-git",
        "base": scope["base"] or "-",
        "tree": sha("".join(f["path"] + f["hash"] for f in scope["files"]), 16),
        "config": sha(json.dumps(raw, sort_keys=True), 16),
        "catalog": sha(json.dumps(checks, sort_keys=True), 16),
        "method": method_hash(),
        "execution": "solo" if solo else "agents",
    }
    plan = {
        "execution": "solo" if solo else "agents",
        "models": effective_models(cfg, a.model),
        "run_id": run.name,
        "root": str(root),
        "run_dir": str(run),
        "created": dt.datetime.now().isoformat(timespec="seconds"),
        "focus": a.focus or "",
        "scope_label": a.label or (f"{scope['mode']} {scope['base'][:8]}" if scope["base"] else scope["mode"]),
        **scope,
        "batches": make_batches(scope["files"], cfg),
        "check_sets": sets,
        "regression": regression,
        "regression_files": [f["path"] for f in scope["files"]] if regression else [],
        "passes": passes,
        "config_warning": cfg_warning,
        "fingerprint": {"id": sha(json.dumps(fp_parts, sort_keys=True), 16), **fp_parts},
        "config": cfg,
    }
    write_json(run / "plan.json", plan)
    write_json(run / "checks.json", {c["id"]: c for c in checks})
    for agent, by_kind in sets.items():  # chaque auditeur ne lit que ses contrôles (moins de contexte)
        ids = {i for v in by_kind.values() for i in v}
        write_json(run / f"checks-{agent}.json", {c["id"]: c for c in checks if c["id"] in ids})
    if scope["base"]:
        write_diff(root, scope, run / "diff.patch")
    lp.parent.mkdir(parents=True, exist_ok=True)
    lp.write_text(f"{int(time.time())} {run.name}\n", encoding="utf-8")

    print(f"RUN_DIR={run}")
    print(f"EXECUTION={plan['execution']}")
    print(f"MODELS auditors={plan['models']['auditors']} verifier={plan['models']['verifier']}")
    if cfg_warning:
        print(f"ATTENTION : {cfg_warning}")
    print(f"Empreinte : {plan['fingerprint']['id']} · plugin {fp_parts['plugin']} · Claude Code {fp_parts['claude_code']} · HEAD {fp_parts['head'][:10]}")
    if scope["base"]:
        print(f"Base : {scope['base'][:10]} — {scope['base_reason']}")
    print(f"Mode : {scope['mode']} · {len(scope['files'])} fichiers · {sum(f['lines'] for f in scope['files'])} lignes · {len(plan['batches'])} lots")
    print(f"Passes : min {passes['min']} · max {passes['max']} · régression : {'oui' if regression else 'non'}")
    for b in plan["batches"]:
        print(f"  {b['id']} ({len(b['files'])} fichiers) : {', '.join(b['files'][:4])}{' …' if len(b['files']) > 4 else ''}")
    for f, why in scope["skipped"]:
        print(f"  ignoré : {f} ({why})")
    if scope["deleted"]:
        print(f"  supprimés (à couvrir par la régression) : {', '.join(scope['deleted'])}")
    if scope["renamed_from"]:
        print(f"  renommés (anciens chemins à couvrir par la régression) : {', '.join(scope['renamed_from'])}")
    n_jobs = len(expected_jobs(plan))
    if solo:
        print(f"Estimation : aucun sous-agent · {n_jobs} lot(s) × {passes['min']} à {passes['max']} passes")
        if n_jobs > 2:
            print("ATTENTION : périmètre large pour --solo : la relecture perd en finesse. Audite par dossier ou sans --solo.")
    else:
        print(f"Estimation : {n_jobs} agents par passe × {passes['min']} à {passes['max']} passes + cartographie + vérification")
    if n_jobs > 40:
        print(f"ATTENTION : périmètre large ({n_jobs} agents par passe). Pour réduire : auditer par dossier, "
              "augmenter batching.max_files/max_lines, ou --quick.")
    print_jobs(plan, 1)


def cmd_end(a):
    lp = lock_path(project_root(a.root))
    if lp.exists():
        lp.unlink()
    print("Verrou d'audit retiré.")


def cmd_lock(a):
    lp = lock_path(project_root(a.root))
    lp.parent.mkdir(parents=True, exist_ok=True)
    lp.write_text(f"{int(time.time())} {a.reason}\n", encoding="utf-8")
    print("Verrou d'audit posé.")


# ----------------------------------------------------------------------------- outils

def detect_tools(root, scope_files, cfg):
    tools, notes = [], []
    pkg = read_json(root / "package.json", {}) or {}
    scripts = pkg.get("scripts", {}) if isinstance(pkg, dict) else {}
    bin_ = root / "node_modules" / ".bin"
    js = [f for f in scope_files if re.search(r"\.(js|jsx|ts|tsx|vue|mjs|cjs)$", f)]
    php = [f for f in scope_files if f.endswith(".php")]
    for name in ("typecheck", "type-check", "check-types", "tsc"):
        if name in scripts:
            tools.append({"name": f"npm:{name}", "kind": "types", "cmd": ["npm", "run", "--silent", name]}); break
    else:
        if (root / "tsconfig.json").exists() and (bin_ / "tsc").exists():
            tools.append({"name": "tsc", "kind": "types", "cmd": [str(bin_ / "tsc"), "--noEmit", "-p", "."]})
    if js and (bin_ / "eslint").exists():
        tools.append({"name": "eslint", "kind": "lint", "cmd": [str(bin_ / "eslint"), "--no-error-on-unmatched-pattern", *js]})
    elif "lint" in scripts:
        if re.search(r"--fix|--write", scripts["lint"]):
            notes.append("script npm « lint » ignoré : il modifie les fichiers (--fix/--write)")
        else:
            tools.append({"name": "npm:lint", "kind": "lint", "cmd": ["npm", "run", "--silent", "lint"]})
    if php and shutil.which("php"):
        for f in php:
            tools.append({"name": f"php -l {f}", "kind": "syntax", "cmd": ["php", "-l", f]})
    if php and (root / "vendor" / "bin" / "phpstan").exists():
        tools.append({"name": "phpstan", "kind": "static", "cmd": [str(root / "vendor/bin/phpstan"), "analyse", "--no-progress", "--error-format=raw", *php]})
    py = [f for f in scope_files if f.endswith(".py")]
    if py:
        tools.append({"name": "python -m py_compile", "kind": "syntax", "cmd": [sys.executable, "-m", "py_compile", *py]})
    sh = [f for f in scope_files if f.endswith(".sh")]
    if sh:
        tools.append({"name": "bash -n", "kind": "syntax", "cmd": ["bash", "-c", 'for f; do bash -n "$f" || exit 1; done', "_", *sh]})
        if shutil.which("shellcheck"):
            tools.append({"name": "shellcheck", "kind": "lint", "cmd": ["shellcheck", "-S", "warning", *sh]})
    if cfg["tools"].get("run_tests") and "test" in scripts:
        tools.append({"name": "npm:test", "kind": "test", "cmd": ["npm", "test", "--silent"]})
    return tools, notes


def run_tool(cmd, root, timeout):
    """Lance un outil dans son propre groupe de processus : au délai, tout le groupe est tué
    (un serveur ou un watcher petit-enfant ne peut pas bloquer l'audit)."""
    pycache = tempfile.mkdtemp(prefix="review-gate-pycache-")  # privé (0700) : pas de bytecode dans le projet
    try:
        return run_process(cmd, root, timeout, {"PYTHONPYCACHEPREFIX": pycache})
    finally:
        shutil.rmtree(pycache, ignore_errors=True)


def run_process(cmd, root, timeout, extra_env):
    proc = subprocess.Popen(cmd, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            start_new_session=True, env={**os.environ, "CI": "1", "NO_COLOR": "1", "FORCE_COLOR": "0", **extra_env})
    try:
        out, _ = proc.communicate(timeout=timeout)
        return proc.returncode, out
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, 9)
        except OSError:
            pass
        out, _ = proc.communicate()
        return "timeout", (out or "") + f"\n[délai de {timeout} s dépassé : processus tué]"


def cmd_tools(a):
    run = Path(a.run)
    plan = read_json(run / "plan.json")
    root, cfg = Path(plan["root"]), plan["config"]
    scope_files = [f["path"] for f in plan["files"]]
    tools, notes = [], []
    if cfg["tools"].get("auto", True):
        tools, notes = detect_tools(root, scope_files, cfg)
    for c in cfg["tools"].get("commands", []):
        if c.get("kind") == "test" and not cfg["tools"].get("run_tests"):
            notes.append(f"{c['name']} ignoré : tools.run_tests vaut false"); continue
        tools.append({"name": c["name"], "kind": c.get("kind", "lint"), "cmd": ["bash", "-c", c["cmd"]]})
    outdir = run / ("tools" if a.phase == "audit" else f"fix/tools-{int(time.time())}")
    outdir.mkdir(parents=True, exist_ok=True)
    before = git(root, "status", "--porcelain")
    results = []
    for n, t in enumerate(tools, 1):
        start = time.time()
        try:
            code, out = run_tool(t["cmd"], root, cfg["tools"].get("timeout", 300))
        except OSError as e:
            code, out = "erreur", str(e)
        log = outdir / f"{n:02d}-{re.sub(r'[^A-Za-z0-9_.-]+', '_', t['name'])[:60]}.log"
        log.write_text(out, encoding="utf-8")
        mentions = sorted({f for f in scope_files if f in out})
        results.append({"name": t["name"], "kind": t["kind"], "exit": code, "seconds": round(time.time() - start, 1),
                        "log": str(log), "scope_files_mentioned": mentions})
        print(f"  {t['name']} → {'OK' if code == 0 else 'ÉCHEC (' + str(code) + ')'} · {len(mentions)} fichier(s) du périmètre cités · {log}")
    after = git(root, "status", "--porcelain")
    if before != after:
        notes.append("ATTENTION : l'arbre de travail a changé pendant les outils (outil qui écrit ?). Vérifie git status.")
    write_json(outdir / "summary.json", {"tools": results, "notes": notes})
    for n in notes:
        print(f"  note : {n}")
    if not tools:
        print("  Aucun outil détecté ni configuré (voir tools.commands dans .review-gate/config.json).")
    print(f"TOOLS_SUMMARY={outdir / 'summary.json'}")


# ----------------------------------------------------------------------------- validation

FINDING_FIELDS = ["check", "file", "line", "severity", "title", "description", "reproduction", "consequences", "cause", "fix"]
NA_RE = re.compile(r"^na:\s*\S")


def norm_code(text):
    text = re.sub(r"^\s*\d+\s*[:|]\s?", "", str(text))  # préfixe « 42: » ou « 42 | » éventuel
    return re.sub(r"\s+", " ", text).strip()


def file_lines(root, file):
    try:
        return (Path(root) / file).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None


def excerpt_error(root, f):
    """Preuve d'ancrage : au moins une ligne significative de « evidence » doit exister dans le fichier,
    à ±10 lignes de « line ». Empêche les emplacements inventés ou décalés. TOOL-01 cite un log : exempté."""
    if str(f.get("check", "")).startswith("TOOL-"):
        return None
    lines = file_lines(root, f["file"])
    if lines is None:
        return f"fichier introuvable : {f['file']}"
    if f["line"] > len(lines):
        return f"ligne {f['line']} au-delà de la fin de {f['file']} ({len(lines)} lignes)"
    wanted = [norm_code(x) for x in str(f.get("evidence", "")).splitlines()]
    wanted = [w for w in wanted if len(w) >= 8 and not w.startswith(("...", "…", "//", "#"))]
    if not wanted:
        return "« evidence » doit recopier au moins une ligne de code exacte (≥ 8 caractères) du fichier"
    window = [norm_code(x) for x in lines[max(0, f["line"] - 11): f["line"] + 10]]
    window = [w for w in window if w]
    if any(w in line or (len(line) >= 8 and line in w) for w in wanted for line in window):
        return None
    return f"aucune ligne de « evidence » ne figure dans {f['file']} autour de la ligne {f['line']} : relis le fichier et corrige line/evidence"


def last_line(root, file):
    lines = file_lines(root, file) or []
    rest = [norm_code(x) for x in lines if x.strip()]
    return rest[-1] if rest else ""


def validate_finding(f, where, errors, checks=None, root=None):
    if not isinstance(f, dict):
        errors.append(f"{where} : un problème doit être un objet"); return
    for k in FINDING_FIELDS:
        if f.get(k) in (None, "", []):
            errors.append(f"{where} : champ « {k} » manquant ou vide")
    if f.get("severity") not in SEV_RANK:
        errors.append(f"{where} : gravité invalide « {f.get('severity')} » (critical|high|medium|low)")
    if not isinstance(f.get("line"), int) or isinstance(f.get("line"), bool) or f.get("line", 0) < 1:
        errors.append(f"{where} : « line » doit être un entier ≥ 1")
    if checks is not None and f.get("check") and f["check"] not in checks:
        errors.append(f"{where} : contrôle inconnu « {f['check']} »")
    occ = f.get("occurrences") or []
    if not isinstance(occ, list):
        errors.append(f"{where} : « occurrences » doit être une liste"); occ = []
    for o in occ:
        if not isinstance(o, dict) or not o.get("file") or not isinstance(o.get("line"), int):
            errors.append(f"{where} : occurrence invalide {o} (attendu {{file, line}})")
    if root is not None and f.get("file") and isinstance(f.get("line"), int) and f.get("line", 0) >= 1:
        err = excerpt_error(root, f)
        if err:
            errors.append(f"{where} : preuve d'ancrage — {err}")
        for o in occ:
            if isinstance(o, dict) and o.get("file") and isinstance(o.get("line"), int):
                lines = file_lines(root, o["file"])
                if lines is None or not 1 <= o["line"] <= len(lines):
                    errors.append(f"{where} : occurrence {o['file']}:{o['line']} inexistante")
    truncated = any(re.search(r"(\betc\b\.?|\bet autres\b|\band others\b|\bentre autres\b|…|\.\.\.)\s*\)?\.?\s*$", str(f.get(k, "")).lower())
                    for k in ("description", "fix", "consequences"))
    if truncated:
        errors.append(f"{where} : liste tronquée (« etc. », « entre autres ») : énumère toutes les occurrences")


def finding_ok(f, checks=None, root=None):
    errs = []
    validate_finding(f, "-", errs, checks, root)
    return not errs


def batch_files(plan, batch_id):
    if batch_id == "ALL":
        return plan["regression_files"]
    return next((b["files"] for b in plan["batches"] if b["id"] == batch_id), None)


def validate_agent_output(data, plan, checks, path, name_parts=None):
    """Sortie d'un auditeur : structure, cohérence avec le nom du fichier, matrice de couverture COMPLÈTE."""
    if not isinstance(data, dict):
        return [f"{path} : la sortie doit être un objet JSON"]
    if name_parts:
        # Le chemin OUTPUT fait foi : les métadonnées recopiées par l'agent sont recalées dessus, la matrice
        # de couverture (fichiers du lot × contrôles) prouve toujours que le bon lot a été audité.
        p, agent, batch = name_parts
        data.update({"pass": p, "agent": agent, "batch": batch})
    errors = [f"{path} : clé « {k} » manquante" for k in ("agent", "batch", "pass", "coverage", "findings") if k not in data]
    if errors:
        return errors
    files = batch_files(plan, data["batch"])
    if files is None:
        return errors + [f"{path} : lot inconnu {data['batch']}"]
    if not isinstance(data["findings"], list):
        return errors + [f"{path} : « findings » doit être une liste"]
    cov = data["coverage"]
    if not isinstance(cov, dict):
        return errors + [f"{path} : « coverage » doit être un objet {{fichier: {{contrôle: statut}}}}"]
    finding_pairs = set()
    for i, f in enumerate(data["findings"]):
        validate_finding(f, f"{path} findings[{i}]", errors, checks, plan["root"])
        if isinstance(f, dict):
            finding_pairs.add((f.get("file"), f.get("check")))
            for o in f.get("occurrences") or []:
                if isinstance(o, dict):
                    finding_pairs.add((o.get("file"), f.get("check")))
    # Preuve de lecture : la dernière ligne non vide de chaque fichier du lot, recopiée exactement.
    proof = data.get("files_read")
    if not isinstance(proof, dict):
        errors.append(f"{path} : « files_read » doit être un objet {{fichier: dernière ligne non vide recopiée}}")
        proof = {}
    for file in files:
        expected_last = last_line(plan["root"], file)
        if expected_last and norm_code(proof.get(file, "")) != expected_last:
            errors.append(f"{path} : preuve de lecture absente ou fausse pour {file} (recopie sa dernière ligne non vide)")
    expected = expected_pairs(plan, data["agent"], data["batch"])
    got = set()
    for file, statuses in cov.items():
        if not isinstance(statuses, dict):
            errors.append(f"{path} : coverage[{file}] doit être un objet"); continue
        for check, st in statuses.items():
            got.add((file, check))
            st = str(st)
            if st == "finding":
                # Une régression (REG-*) se rapporte sur l'appelant cassé, pas sur le fichier modifié qui la cause.
                elsewhere = check.startswith("REG-") and any(c == check for _, c in finding_pairs)
                if (file, check) not in finding_pairs and not elsewhere:
                    errors.append(f"{path} : {file} × {check} marqué « finding » sans problème correspondant")
            elif st.startswith("na"):
                if not NA_RE.match(st):
                    errors.append(f"{path} : {file} × {check} « {st} » : format « na: raison »")
            elif st != "ok":
                errors.append(f"{path} : {file} × {check} statut invalide « {st} » (ok | finding | na: raison)")
            elif (file, check) in finding_pairs:
                errors.append(f"{path} : {file} × {check} marqué « ok » alors qu'un problème est rapporté : « finding »")
    for file, check in sorted(expected - got):
        errors.append(f"{path} : manque : {file} × {check}")
    for file, check in sorted(got - expected):
        if file not in files:
            errors.append(f"{path} : {file} n'est pas un fichier du lot {data['batch']} (retire-le de coverage)")
            break
    return errors


def outputs(run, pass_no=None):
    for p in sorted((Path(run) / "findings").glob("p*-*.json")):
        m = re.match(r"p(\d+)-(.+)-(B\d+|ALL)\.json$", p.name)
        if not m:
            continue
        if pass_no is not None and int(m.group(1)) != pass_no:
            continue
        yield p, int(m.group(1)), m.group(2), m.group(3)


def load_output(path):
    """(données, erreur) : un JSON illisible désigne l'agent à relancer au lieu d'arrêter le moteur."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8")), None
    except (OSError, json.JSONDecodeError) as e:
        return None, f"{Path(path).name} : JSON illisible ({e})"


def cmd_validate(a):
    data, err = load_output(a.file)
    if err:
        print(err); print("INVALIDE (1 erreur(s))"); sys.exit(1)
    errors = []
    if a.kind == "agent":
        run = Path(a.file).resolve().parent.parent
        m = re.match(r"p(\d+)-(.+)-(B\d+|ALL)\.json$", Path(a.file).name)
        parts = (int(m.group(1)), m.group(2), m.group(3)) if m else None
        if not m:
            errors.append(f"{a.file} : nom de fichier attendu p<passe>-<agent>-<lot>.json")
        errors += validate_agent_output(data, read_json(run / "plan.json"), read_json(run / "checks.json"), a.file, parts)
    elif a.kind == "verdict":
        run = Path(a.file).resolve().parent.parent
        errors = validate_verdicts(data, a.file, (read_json(run / "plan.json") or {}).get("root"))
    elif a.kind == "fixcheck":
        errors = validate_fixcheck(data, a.file)
    for e in errors:
        print(e)
    print("VALIDE" if not errors else f"INVALIDE ({len(errors)} erreur(s))")
    sys.exit(1 if errors else 0)


# ----------------------------------------------------------------------------- tâches et couverture

def expected_jobs(plan):
    """Liste déterministe des tâches (agent, lot) d'une passe : l'orchestrateur ne la calcule pas lui-même."""
    jobs = []
    for agent in sorted(plan["check_sets"]):
        if agent == "regression-auditor":
            continue
        for b in plan["batches"]:
            if expected_pairs(plan, agent, b["id"]):
                jobs.append((agent, b["id"]))
    if plan.get("execution") == "solo":
        if not plan["batches"]:  # suppressions seules : pas de lot, mais les appelants restent à contrôler
            jobs.append((SOLO, "ALL"))
    elif plan["regression"]:
        jobs.append(("regression-auditor", "ALL"))
    return jobs


def print_jobs(plan, pass_no, only=None):
    strategy = STRATEGIES.get(pass_no, "C")
    for agent, batch in expected_jobs(plan):
        if only is not None and (agent, batch) not in only:
            continue
        if agent == SOLO:
            print(f"SOLO_JOB BATCH={batch} PASS={pass_no} STRATEGY={strategy} "
                  f"OUTPUT={Path(plan['run_dir']) / 'findings' / f'p{pass_no}-{agent}-{batch}.json'}")
            continue
        print(f"JOB agent=review-gate:{agent} BATCH={batch} PASS={pass_no} STRATEGY={strategy} "
              f"OUTPUT={Path(plan['run_dir']) / 'findings' / f'p{pass_no}-{agent}-{batch}.json'}{model_tag(plan, 'auditors')}")


def cmd_jobs(a):
    print_jobs(read_json(Path(a.run) / "plan.json"), a.pass_no)


def cmd_coverage(a):
    run = Path(a.run)
    plan, checks = read_json(run / "plan.json"), read_json(run / "checks.json")
    jobs = expected_jobs(plan)
    done = {(ag, b): (p, n) for p, n, ag, b in outputs(run, a.pass_no)}
    missing_jobs, problems = [], []
    for agent, batch in jobs:
        if (agent, batch) not in done:
            missing_jobs.append({"agent": agent, "batch": batch, "reason": "sortie absente"}); continue
        path, n = done[(agent, batch)]
        data, err = load_output(path)
        errors = [err] if err else validate_agent_output(data, plan, checks, path.name, (n, agent, batch))
        holes = [e for e in errors if " : manque : " in e]
        if errors:
            problems.append({"agent": agent, "batch": batch, "errors": [e for e in errors if e not in holes],
                             "missing_pairs": [e.split(" : manque : ", 1)[1] for e in holes],
                             "unreadable": bool(err)})
    total = sum(len(expected_pairs(plan, ag, b)) for ag, b in jobs)
    holes_n = sum(len(expected_pairs(plan, p["agent"], p["batch"])) if p["unreadable"] else len(p["missing_pairs"]) for p in problems) \
        + sum(len(expected_pairs(plan, j["agent"], j["batch"])) for j in missing_jobs)
    write_json(run / f"coverage-p{a.pass_no}.json", {"pass": a.pass_no, "expected_pairs": total, "missing": holes_n,
                                                     "missing_jobs": missing_jobs, "problems": problems})
    print(f"Passe {a.pass_no} : {total - holes_n}/{total} couples fichier × contrôle couverts.")
    for j in missing_jobs:
        print(f"  À RELANCER : {j['agent']} lot {j['batch']} — {j['reason']}")
    for p in problems:
        print(f"  À COMPLÉTER : {p['agent']} lot {p['batch']} — {len(p['missing_pairs'])} couple(s) manquant(s), {len(p['errors'])} erreur(s)")
        for e in p["errors"][:15]:
            print(f"      {e}")
        for h in p["missing_pairs"][:30]:
            print(f"      manque : {h}")
    if missing_jobs or problems:
        print_jobs(plan, a.pass_no, {(j["agent"], j["batch"]) for j in missing_jobs + problems})
        print("COVERAGE=INCOMPLETE")
        sys.exit(1)
    print("COVERAGE=COMPLETE")


# ----------------------------------------------------------------------------- fusion

def cluster_findings(items):
    """items : (problème, source). Même fichier + même contrôle + ligne à ±3 de la ligne d'ancrage du groupe
    = un seul problème (ancrage fixe : pas de chaîne 10 → 13 → 16)."""
    clusters = []
    for f, src in items:
        target = next((c for c in clusters if c["file"] == f["file"] and c["check"] == f["check"]
                       and abs(f["line"] - c["anchor"]) <= LINE_TOLERANCE), None)
        if target is None:
            target = {"key": sha(f"{f['check']}|{f['file']}|{f['line']}|{len(clusters)}"), "file": f["file"], "check": f["check"],
                      "anchor": f["line"], "lines": [], "severity": f["severity"], "occurrences": [], "sources": [], "reports": []}
            clusters.append(target)
        target["lines"].append(f["line"])
        if SEV_RANK[f["severity"]] > SEV_RANK[target["severity"]]:
            target["severity"] = f["severity"]
        for o in [{"file": f["file"], "line": f["line"]}] + [{"file": o["file"], "line": o["line"]} for o in f.get("occurrences") or []]:
            if o not in target["occurrences"]:
                target["occurrences"].append(o)
        target["sources"].append(src)
        target["reports"].append({k: f.get(k) for k in FINDING_FIELDS + ["end_line", "evidence", "confidence", "verified_by"] if f.get(k) is not None})
    for c in clusters:
        c["line"] = min(c["lines"])
        c["occurrences"].sort(key=lambda o: (o["file"], o["line"]))
        passes = [s["pass"] for s in c["sources"] if isinstance(s.get("pass"), int)]
        c["first_pass"] = min(passes) if passes else None
    clusters.sort(key=lambda c: (-SEV_RANK[c["severity"]], c["file"], c["line"], c["check"]))
    for c in clusters:  # clé stable : contrôle + fichier + texte de la ligne d'ancrage
        c["key"] = sha(f"{c['check']}|{c['file']}|{c['anchor']}")
    return clusters


def cmd_merge(a):
    run = Path(a.run)
    plan, checks = read_json(run / "plan.json"), read_json(run / "checks.json")
    items, invalid = [], []
    passes_done = 0
    for path, p, agent, batch in outputs(run):
        data, err = load_output(path)
        if err:
            invalid.append((path.name, [err])); continue
        errs = validate_agent_output(data, plan, checks, path.name, (p, agent, batch))
        if errs:
            invalid.append((path.name, errs))
        passes_done = max(passes_done, p)
        for f in data.get("findings", []) if isinstance(data.get("findings"), list) else []:
            if finding_ok(f, checks, plan["root"]):  # mal formé ou mal ancré : exclu (et signalé via la sortie invalide)
                items.append((f, {"pass": p, "agent": agent, "batch": batch, "strategy": STRATEGIES.get(p, "C")}))
    clusters = cluster_findings(items)
    write_json(run / "candidates.json", {"passes_done": passes_done, "candidates": clusters})

    threshold = SEV_RANK[plan["passes"]["converge_min_severity"]]
    per_pass = {p: sum(1 for c in clusters if c["first_pass"] == p) for p in range(1, passes_done + 1)}
    new_last = sum(1 for c in clusters if c["first_pass"] == passes_done and SEV_RANK[c["severity"]] >= threshold)
    pmin, pmax = plan["passes"]["min"], plan["passes"]["max"]
    label = SEV_LABEL[plan["passes"]["converge_min_severity"]]
    if passes_done < pmin or (new_last > 0 and passes_done < pmax):
        nxt = passes_done + 1
        decision = f"NEXT_PASS={nxt} STRATEGY={STRATEGIES.get(nxt, 'C')}"
        why = "minimum de passes non atteint" if passes_done < pmin else f"{new_last} problème(s) ≥ {label} apparu(s) à la passe {passes_done}"
    elif new_last > 0:
        decision, why = "STOP=MAX_PASSES", f"maximum de {pmax} passes atteint SANS convergence ({new_last} nouveau(x) à la dernière passe)"
    else:
        decision, why = "STOP=CONVERGED", f"la passe {passes_done} n'a rien apporté de nouveau ≥ {label}"
    state = {"passes_done": passes_done, "new_per_pass": per_pass, "new_in_last_pass": new_last, "decision": decision, "why": why}
    write_json(run / "convergence.json", state)
    for name, errs in invalid:
        print(f"  SORTIE INVALIDE : {name} — {errs[0]}" + (f" (+{len(errs) - 1})" if len(errs) > 1 else ""))
    print(f"Candidats : {len(clusters)} · nouveaux par passe : {per_pass}")
    if invalid:
        print("MERGE=INVALID — relance les agents cités avec COMPLETE=<erreurs>, puis relance merge.")
        sys.exit(1)
    print(f"DECISION: {decision} — {why}")
    if decision.startswith("NEXT_PASS"):
        print_jobs(plan, passes_done + 1)


# ----------------------------------------------------------------------------- vérification

def cmd_verify_plan(a):
    run = Path(a.run)
    plan = read_json(run / "plan.json")
    cands = read_json(run / "candidates.json", {}).get("candidates", [])
    size = plan["config"]["verification"].get("chunk_size", 10)
    for old in list((run / "verify").glob("chunk-*.json")) + list((run / "verify").glob("verdict-*.json")):
        old.unlink()  # verdicts périmés compris : finalize ne lit que ceux de ce plan
    chunks, cur = [], []
    for c in sorted(cands, key=lambda c: (c["file"], c["line"])):
        cur.append(c)
        if len(cur) >= size:
            chunks.append(cur); cur = []
    if cur:
        chunks.append(cur)
    for i, ch in enumerate(chunks, 1):
        write_json(run / "verify" / f"chunk-{i:02d}.json", {"chunk": i, "candidates": ch})
        print(f"CHUNK={run / 'verify' / f'chunk-{i:02d}.json'} ({len(ch)} candidats) → OUTPUT={run / 'verify' / f'verdict-{i:02d}.json'}{model_tag(plan, 'verifier')}")
    if not chunks:
        print("Aucun candidat : rien à vérifier.")


def validate_verdicts(data, path, root=None):
    if not isinstance(data, dict) or not isinstance(data.get("verdicts", []), list):
        return [f"{path} : objet {{verdicts: [...], new_findings: [...]}} attendu"]
    errors = []
    for i, v in enumerate(data.get("verdicts", [])):
        where = f"{path} verdicts[{i}]"
        if not isinstance(v, dict) or not v.get("key") or v.get("verdict") not in ("confirmed", "rejected", "uncertain", "duplicate"):
            errors.append(f"{where} : key et verdict (confirmed|rejected|uncertain|duplicate) obligatoires"); continue
        if not v.get("reason"):
            errors.append(f"{where} : « reason » obligatoire (preuve tirée du code)")
        if v["verdict"] == "confirmed":
            validate_finding(v, where, errors, None, root)
            if not v.get("verified_by"):
                errors.append(f"{where} : « verified_by » obligatoire (comment le problème a été vérifié)")
        if v["verdict"] == "duplicate" and (not v.get("duplicate_of") or v["duplicate_of"] == v["key"]):
            errors.append(f"{where} : « duplicate_of » obligatoire et différent de key")
    for i, n in enumerate(data.get("new_findings", [])):
        validate_finding(n, f"{path} new_findings[{i}]", errors, None, root)
        if isinstance(n, dict) and not n.get("verified_by"):
            errors.append(f"{path} new_findings[{i}] : « verified_by » obligatoire")
    return errors


def validate_fixcheck(data, path):
    if not isinstance(data, dict) or not isinstance(data.get("results"), list):
        return [f"{path} : objet {{results: [...]}} attendu"]
    return [f"{path} results[{i}] : id, status (fixed|not_fixed|partial|obsolete) et evidence obligatoires"
            for i, r in enumerate(data["results"])
            if not isinstance(r, dict) or not r.get("id") or r.get("status") not in FIX_STATUSES or not r.get("evidence")]


FIX_STATUSES = ("fixed", "not_fixed", "partial", "obsolete")


def origin_of(plan, file, lines, check=""):
    if plan["mode"] != "diff":
        return "n/a"
    if check.startswith("REG-"):
        return "introduced"  # une régression est causée par le changement, même si elle se manifeste ailleurs
    info = next((f for f in plan["files"] if f["path"] == file), None)
    if info is None:
        return "preexisting"
    for ln in lines:
        if any(s <= ln <= e for s, e in info.get("changed", [])):
            return "introduced"
    return "preexisting"


def resolve_duplicates(verdicts):
    """Résout duplicate_of (chaînes et cycles) : chaque clé pointe vers son représentant final.
    Représentant = premier membre non « duplicate » de la chaîne ; cycle sans représentant = None."""
    rep = {}
    for key in verdicts:
        seen, cur = [], key
        while cur in verdicts and verdicts[cur]["verdict"] == "duplicate" and cur not in seen:
            seen.append(cur)
            cur = verdicts[cur].get("duplicate_of")
        rep[key] = cur if cur in verdicts and verdicts[cur]["verdict"] != "duplicate" else None
    return rep


def union_occurrences(*lists):
    seen, out = set(), []
    for lst in lists:
        for o in lst or []:
            if isinstance(o, dict) and o.get("file") and isinstance(o.get("line"), int) and (o["file"], o["line"]) not in seen:
                seen.add((o["file"], o["line"])); out.append({"file": o["file"], "line": o["line"]})
    return sorted(out, key=lambda o: (o["file"], o["line"]))


def consolidate(run, items, skip=False):
    for i, f in enumerate(items, 1):
        f["_ckey"] = f"C{i:03d}"
    if len(items) < 2 or skip:
        return items
    view = [{"ckey": f["_ckey"], "check": f["check"], "file": f["file"], "line": f["line"], "severity": f["severity"],
             "title": f["title"], "cause": f.get("cause", ""), "occurrences": f.get("occurrences", [])} for f in items]
    digest = sha(json.dumps(view, sort_keys=True, ensure_ascii=False), 16)
    inp, out = run / "verify" / "consolidate-input.json", run / "verify" / "consolidation.json"
    write_json(inp, {"input_hash": digest, "findings": view})
    data, err = load_output(out) if out.exists() else (None, None)
    if data is None or err or data.get("input_hash") != digest:
        if err:
            print(f"  {err}")
        print(f"CONSOLIDATE_JOB INPUT={inp} OUTPUT={out}{model_tag(read_json(run / 'plan.json', {}) or {}, 'verifier')}")
        print("FINALIZE=CONSOLIDATE — lance le vérificateur en mode consolidation, puis relance finalize.")
        sys.exit(4)
    keys = {f["_ckey"]: f for f in items}
    errors, used = [], set()
    groups = data.get("groups", [])
    if not isinstance(groups, list):
        errors.append("« groups » doit être une liste")
        groups = []
    for i, g in enumerate(groups):
        members = [g.get("keep")] + list(g.get("merge") or []) if isinstance(g, dict) else []
        if not members or not g.get("merge") or not g.get("reason"):
            errors.append(f"groups[{i}] : keep, merge (non vide) et reason obligatoires"); continue
        for k in members:
            if k not in keys:
                errors.append(f"groups[{i}] : clé inconnue {k}")
            elif k in used:
                errors.append(f"groups[{i}] : {k} figure dans deux groupes")
            used.add(k)
    if errors:
        for e in errors:
            print(f"  {out.name} : {e}")
        print(f"CONSOLIDATE_JOB INPUT={inp} OUTPUT={out}{model_tag(read_json(run / 'plan.json', {}) or {}, 'verifier')}")
        print("FINALIZE=CONSOLIDATE — consolidation invalide : relance le vérificateur, puis finalize.")
        sys.exit(4)
    dropped = set()
    for g in groups:
        keep = keys[g["keep"]]
        for k in g["merge"]:
            other = keys[k]
            keep["occurrences"] = union_occurrences(keep.get("occurrences"), other.get("occurrences"),
                                                    [{"file": other["file"], "line": other["line"]}])
            keep["_sources"] = keep.get("_sources", []) + other.get("_sources", [])
            if SEV_RANK[other["severity"]] > SEV_RANK[keep["severity"]]:
                keep["severity"] = other["severity"]
            keep.setdefault("merged", []).append({"check": other["check"], "title": other["title"], "reason": g["reason"]})
            dropped.add(k)
    print(f"Consolidation : {len(dropped)} doublon(s) de cause racine fusionné(s) dans {len(groups)} groupe(s).")
    return [f for f in items if f["_ckey"] not in dropped]


def cmd_finalize(a):
    run = Path(a.run)
    plan = read_json(run / "plan.json")
    checks = read_json(run / "checks.json")
    cfg = plan["config"]
    conv = read_json(run / "convergence.json", {})
    if str(conv.get("decision", "")).startswith("NEXT_PASS") and not a.accept_incomplete:
        print(f"FINALIZE=INCOMPLETE — la convergence demande encore une passe ({conv['decision']}). "
              "Termine les passes, ou relance avec --accept-incomplete (sera écrit NON VÉRIFIÉ).")
        sys.exit(1)
    cands = {c["key"]: c for c in read_json(run / "candidates.json", {}).get("candidates", [])}
    verdicts, new_findings, errors = {}, [], []
    for vf in sorted((run / "verify").glob("verdict-*.json")):
        data, err = load_output(vf)
        if err:
            errors.append(err); continue
        errors += validate_verdicts(data, vf.name, plan["root"])
        for v in data.get("verdicts", []):
            if isinstance(v, dict) and v.get("key") in cands:
                verdicts[v["key"]] = v
        new_findings += [n for n in data.get("new_findings", []) if finding_ok(n, None, plan["root"])]
    missing = [k for k in cands if k not in verdicts]
    if errors or missing:
        for e in errors[:40]:
            print(f"  {e}")
        if missing:
            chunks = sorted({p.name for p in (run / "verify").glob("chunk-*.json")
                             for c in read_json(p)["candidates"] if c["key"] in missing})
            print(f"  {len(missing)} candidat(s) sans verdict, dans : {', '.join(chunks)}")
        print("FINALIZE=INCOMPLETE — relance le vérificateur sur les lots cités, puis relance finalize.")
        sys.exit(1)

    rep = resolve_duplicates(verdicts)
    confirmed, uncertain, rejected, unverified = [], [], [], []
    for key, c in cands.items():
        v = verdicts[key]
        v.setdefault("_sources", [])
        v["_candidate"] = c
        if v["verdict"] != "duplicate":
            v["_sources"].extend(c["sources"])
            v["occurrences"] = union_occurrences(v.get("occurrences"), c["occurrences"]) if v["verdict"] == "confirmed" else v.get("occurrences")
            (confirmed if v["verdict"] == "confirmed" else uncertain if v["verdict"] == "uncertain" else rejected).append(v)
    for key, c in cands.items():
        v = verdicts[key]
        if v["verdict"] != "duplicate":
            continue
        target = verdicts.get(rep[key]) if rep[key] else None
        if target is None:  # cycle de doublons sans aucun représentant : rien n'est perdu, il reste à vérifier
            unverified.append({**c["reports"][0], "reason": "doublons circulaires sans verdict de fond : à vérifier"})
            uncertain.append({"file": c["file"], "line": c["line"], "title": c["reports"][0].get("title"),
                              "reason": "désigné comme doublon dans un cycle sans verdict de fond"})
        elif target["verdict"] == "confirmed":
            target["occurrences"] = union_occurrences(target.get("occurrences"), c["occurrences"])
            target["_sources"].extend(c["sources"])
        elif target["verdict"] == "rejected":
            uncertain.append({"file": c["file"], "line": c["line"], "title": c["reports"][0].get("title"),
                              "reason": f"désigné comme doublon d'un candidat rejeté ({rep[key]}) : à vérifier séparément"})
        else:
            target["_sources"].extend(c["sources"])
    for n in new_findings:
        confirmed.append({**n, "_sources": [{"pass": None, "agent": "finding-verifier", "batch": "-", "strategy": "V"}]})

    # Dédoublonnage final : deux vérificateurs peuvent confirmer ou découvrir le même problème.
    merged = []
    for f in confirmed:
        twin = next((m for m in merged if m["file"] == f["file"] and m["check"] == f["check"]
                     and abs(m["line"] - f["line"]) <= LINE_TOLERANCE), None)
        if twin:
            twin["occurrences"] = union_occurrences(twin.get("occurrences"), f.get("occurrences"), [{"file": f["file"], "line": f["line"]}])
            twin["_sources"] = twin.get("_sources", []) + f.get("_sources", [])
            if SEV_RANK[f["severity"]] > SEV_RANK[twin["severity"]]:
                twin["severity"] = f["severity"]
        else:
            merged.append(f)

    # Consolidation par cause racine : un même défaut peut être rapporté sous deux contrôles (ex. « catch vide »
    # en ERR-01 et en RES-01). Seul un relecteur peut en juger ; le moteur valide et applique ses regroupements.
    merged = consolidate(run, merged, a.no_consolidation)

    floor = SEV_RANK[cfg["ignore"].get("min_severity", "low")]
    overrides = cfg["checks"].get("severity_overrides", {})
    final, below = [], 0
    for f in merged:
        if f.get("check") in overrides:
            f["severity_original"], f["severity"] = f["severity"], overrides[f["check"]]
        if SEV_RANK[f["severity"]] < floor:
            below += 1; continue
        f["occurrences"] = union_occurrences([{"file": f["file"], "line": f["line"]}], f.get("occurrences"))
        introduced = any(origin_of(plan, o["file"], [o["line"]], f["check"]) == "introduced" for o in f["occurrences"])
        f["origin"] = "introduced" if introduced else origin_of(plan, f["file"], [f["line"]], f["check"])
        f["category"] = (checks.get(f.get("check")) or {}).get("category", f.get("category", "?"))
        final.append(f)
    final.sort(key=lambda f: (-SEV_RANK[f["severity"]], f["origin"] != "introduced", f["file"], f["line"]))
    for i, f in enumerate(final, 1):
        f["id"] = f"RG-{i:03d}"

    cov = [read_json(p) for p in sorted(run.glob("coverage-p*.json"))]
    tools = read_json(run / "tools" / "summary.json", {"tools": [], "notes": []})
    not_verified = []
    if not str(conv.get("decision", "")).startswith("STOP=CONVERGED"):
        not_verified.append(f"Convergence : {conv.get('decision', 'aucune fusion')} — {conv.get('why', '')}")
    for c in cov:
        if c.get("missing"):
            not_verified.append(f"Passe {c['pass']} : {c['missing']} couple(s) fichier × contrôle non couverts — "
                                + ", ".join(f"{j['agent']} {j['batch']}" for j in c.get("missing_jobs", []) + c.get("problems", [])))
    if not tools["tools"]:
        not_verified.append("Aucun outil (lint, types, tests) exécuté.")
    not_verified += [f"Doublon circulaire : {u.get('file')}:{u.get('line')} — {u.get('title')}" for u in unverified]
    clean = lambda f: {k: v for k, v in f.items() if not k.startswith("_")}
    report = {
        "run_id": plan["run_id"], "scope": plan["scope_label"], "mode": plan["mode"], "base": plan["base"],
        "fingerprint": plan["fingerprint"], "created": dt.datetime.now().isoformat(timespec="seconds"),
        "counts": {s: sum(1 for f in final if f["severity"] == s) for s in reversed(SEVERITIES)},
        "convergence": conv, "coverage": cov, "tools": tools, "below_floor": below, "not_verified": not_verified,
        "config_warning": plan.get("config_warning", ""),
        "findings": [{**clean(f), "found_by": sorted({(f"p{s['pass']}:" if isinstance(s.get("pass"), int) else "") + s["agent"]
                                                       for s in f.get("_sources", [])})} for f in final],
        "uncertain": [clean(u) for u in uncertain],
        "rejected": [{"key": r["key"], "file": r["_candidate"]["file"], "line": r["_candidate"]["line"],
                      "check": r["_candidate"]["check"], "title": r["_candidate"]["reports"][0].get("title"), "reason": r["reason"]} for r in rejected],
        "files": [{"path": f["path"], "kind": f["kind"], "status": f["status"], "lines": f["lines"]} for f in plan["files"]],
        "skipped": plan["skipped"], "deleted": plan.get("deleted", []), "renamed_from": plan.get("renamed_from", []),
    }
    write_json(run / "report.json", report)
    md = render_report(report, plan)
    (run / "report.md").write_text(md, encoding="utf-8")
    print(compact_table(report))
    for n in not_verified:
        print(f"NON VÉRIFIÉ : {n}")
    print(f"REPORT_MD={run / 'report.md'}")
    print(f"REPORT_JSON={run / 'report.json'}")


def loc(f):
    return f"{f['file']}:{f['line']}" + (f"-{f['end_line']}" if f.get("end_line") and f["end_line"] != f["line"] else "")


def md_cell(text):
    return str(text or "").replace("|", "\\|").replace("\n", " ")


def verdict_of(report):
    c = report["counts"]
    intro = [f for f in report["findings"] if f["origin"] in ("introduced", "n/a")]
    blocking = [f for f in intro if f["severity"] in ("critical", "high")]
    if blocking:
        return f"BLOQUANT — {len(blocking)} problème(s) Critical/High à corriger avant fusion"
    if intro:
        return "À CORRIGER — aucun Critical/High, mais des problèmes Medium/Low"
    if c and sum(c.values()):
        return "OK POUR LE CHANGEMENT — seuls des problèmes préexistants"
    return "PROPRE — aucun problème confirmé"


def compact_table(report):
    c = report["counts"]
    conv = report["convergence"]
    lines = [f"## Audit review-gate — {report['scope']} — {verdict_of(report)}",
             f"Critical {c['critical']} · High {c['high']} · Medium {c['medium']} · Low {c['low']}"
             f" · à vérifier {len(report['uncertain'])} · faux positifs écartés {len(report['rejected'])}",
             f"Passes : {conv.get('passes_done', '?')} — {conv.get('why', '')} · empreinte {report['fingerprint']['id']}", "",
             "| ID | Gravité | Origine | Emplacement | Problème |", "|---|---|---|---|---|"]
    for f in report["findings"]:
        more = f" (+{len(f['occurrences']) - 1})" if len(f["occurrences"]) > 1 else ""
        lines.append(f"| {f['id']} | {SEV_ICON[f['severity']]} {SEV_LABEL[f['severity']]} | {ORIGIN[f['origin']]} | `{loc(f)}`{more} | {md_cell(f['title'])} |")
    if not report["findings"]:
        lines.append("| — | — | — | — | Aucun problème confirmé |")
    return "\n".join(lines)


ORIGIN = {"introduced": "introduit", "preexisting": "préexistant", "n/a": "—"}


def render_finding(f):
    occ = f["occurrences"]
    out = [f"### {f['id']} — {SEV_ICON[f['severity']]} {SEV_LABEL[f['severity']]} — {f['title']}",
           f"- **Catégorie / contrôle** : {f['category']} · `{f['check']}` · origine : {ORIGIN[f['origin']]}",
           f"- **Emplacement** : `{loc(f)}`"]
    if len(occ) > 1:
        out.append(f"- **Toutes les occurrences ({len(occ)})** : " + ", ".join(f"`{o['file']}:{o['line']}`" for o in occ))
    out += [f"- **Description** : {f['description']}",
            f"- **Reproduction** : {f['reproduction']}",
            f"- **Conséquences** : {f['consequences']}",
            f"- **Cause technique** : {f['cause']}",
            f"- **Correction recommandée** : {f['fix']}"]
    if f.get("evidence"):
        out.append(f"- **Preuve** :\n\n```\n{str(f['evidence']).strip()}\n```")
    out.append(f"- **Vérifié par** : {', '.join(f['verified_by']) if isinstance(f.get('verified_by'), list) else f.get('verified_by', '—')}"
               f" · trouvé par : {', '.join(f.get('found_by', [])) or '—'}")
    for m in f.get("merged", []):
        out.append(f"- Regroupe aussi `{m['check']}` « {m['title']} » — {m['reason']}")
    if f.get("severity_original"):
        out.append(f"- Gravité imposée par la configuration du projet (évaluée {SEV_LABEL[f['severity_original']]}).")
    return "\n".join(out) + "\n"


def render_report(r, plan):
    c = r["counts"]
    fp = r["fingerprint"]
    conv = r["convergence"]
    sep = plan["config"]["report"].get("preexisting", "separate")
    main = [f for f in r["findings"] if sep == "inline" or f["origin"] != "preexisting"]
    pre = [f for f in r["findings"] if sep != "inline" and f["origin"] == "preexisting"]
    pre_hidden = len(pre) if sep == "hide" else 0
    if sep == "hide":
        pre = []
    num = iter(range(1, 20))
    o = [f"# Rapport d'audit — {r['scope']}", "",
         f"Généré le {r['created']} par review-gate {fp['plugin']} · empreinte `{fp['id']}`", "",
         f"## {next(num)}. Synthèse", "",
         f"**Verdict : {verdict_of(r)}**", "",
         "| Critical | High | Medium | Low | À vérifier | Faux positifs écartés |",
         "|---|---|---|---|---|---|",
         f"| {c['critical']} | {c['high']} | {c['medium']} | {c['low']} | {len(r['uncertain'])} | {len(r['rejected'])} |", ""]
    total_cov = sum(x["expected_pairs"] for x in r["coverage"])
    miss_cov = sum(x["missing"] for x in r["coverage"])
    o += [f"- Périmètre : {len(r['files'])} fichiers ({r['mode']}" + (f", base `{(r['base'] or '')[:10]}`" if r["base"] else "") + ")"
          + (f" · supprimés : {', '.join(r['deleted'])}" if r.get("deleted") else "")
          + (f" · renommés depuis : {', '.join(r['renamed_from'])}" if r.get("renamed_from") else ""),
          f"- Passes : {conv.get('passes_done', '?')} · nouveaux par passe : {conv.get('new_per_pass', {})} · {conv.get('why', '')}",
          f"- Couverture : {total_cov - miss_cov}/{total_cov} couples fichier × contrôle, cumulés sur {len(r['coverage'])} passe(s)",
          "- Outils : " + (", ".join(f"{t['name']} {'OK' if t['exit'] == 0 else 'ÉCHEC'}" for t in r["tools"]["tools"]) or "aucun"),
          ""]
    if r.get("config_warning"):
        o.append(f"- ⚠️ {r['config_warning']}.\n")
    if r["below_floor"]:
        o.append(f"- {r['below_floor']} problème(s) sous le seuil `ignore.min_severity` de la configuration, non listés.\n")
    if pre_hidden:
        o.append(f"- {pre_hidden} problème(s) préexistant(s) masqué(s) (`report.preexisting = hide`).\n")
    if r["not_verified"]:
        o += ["**NON VÉRIFIÉ :**", ""] + [f"- {n}" for n in r["not_verified"]] + [""]
    o += [f"## {next(num)}. Liste complète", "", "| ID | Gravité | Catégorie | Emplacement | Problème | Origine |", "|---|---|---|---|---|---|"]
    for f in main + pre:
        o.append(f"| {f['id']} | {SEV_ICON[f['severity']]} {SEV_LABEL[f['severity']]} | {f['category']} | `{loc(f)}` | {md_cell(f['title'])} | {ORIGIN[f['origin']]} |")
    if not main and not pre:
        o.append("| — | — | — | — | Aucun problème confirmé | — |")
    o += ["", f"## {next(num)}. Détail" + (" — problèmes du changement" if pre else ""), ""]
    o += [render_finding(f) for f in main] or ["Aucun.\n"]
    if pre:
        o += [f"## {next(num)}. Problèmes préexistants (hors changement, à décider séparément)", ""]
        o += [render_finding(f) for f in pre]
    o += [f"## {next(num)}. À vérifier (non confirmés, exclus des compteurs)", ""]
    o += [f"- `{u.get('file', '?')}:{u.get('line', '?')}` — {u.get('title', '')} — ce qui manque pour trancher : {u.get('reason', '')}"
          for u in r["uncertain"]] or ["Aucun."]
    o += ["", f"## {next(num)}. Faux positifs écartés", ""]
    o += [f"- `{x['file']}:{x['line']}` [{x['check']}] {x['title']} — {x['reason']}" for x in r["rejected"]] or ["Aucun."]
    o += ["", f"## {next(num)}. Outils", ""]
    for t in r["tools"]["tools"]:
        o.append(f"- {t['name']} ({t['kind']}) → code {t['exit']} en {t['seconds']} s · fichiers du périmètre cités : {', '.join(t['scope_files_mentioned']) or 'aucun'} · `{t['log']}`")
    o += [f"- note : {n}" for n in r["tools"]["notes"]]
    if not r["tools"]["tools"]:
        o.append("Aucun outil exécuté. NON VÉRIFIÉ par outil : lint, types, tests.")
    o += ["", f"## {next(num)}. Couverture et méthode", "", "| Fichier | Type | Statut | Lignes | Problèmes |", "|---|---|---|---|---|"]
    for f in r["files"]:
        n = sum(1 for x in r["findings"] if any(oc["file"] == f["path"] for oc in x["occurrences"]))
        o.append(f"| `{f['path']}` | {f['kind']} | {f['status']} | {f['lines']} | {n} |")
    for path, why in r["skipped"]:
        o.append(f"| `{path}` | — | ignoré : {why} | — | — |")
    o += ["", "Empreinte (deux audits de même empreinte portent sur le même code, la même configuration et la même méthode) :", "",
          "```", json.dumps(fp, ensure_ascii=False, indent=2), "```", ""]
    return "\n".join(o)


# ----------------------------------------------------------------------------- dernier audit

def cmd_latest(a):
    runs = sorted((project_root(a.root) / ".review-gate" / "runs").glob("*/report.json"))
    if not runs:
        die("aucun audit terminé dans .review-gate/runs/ : lance d'abord /review-gate:audit", 3)
    print(f"RUN_DIR={runs[-1].parent}")


# ----------------------------------------------------------------------------- corrections

MAX_FIX_LOOPS = 2


def snapshot_hashes(root, cfg):
    """Empreinte de tous les fichiers du projet (hors exclusions) : hors git, c'est le seul moyen de voir
    qu'un appelant ou un nouveau test a été modifié par les corrections."""
    exclude = DEFAULT_EXCLUDE + cfg["scope"].get("exclude", [])
    return {f: file_hash(Path(root) / f) for f in list_files(root, [], True)
            if not matches(f, exclude) and not (SECRET_NAMES.search(f) and not SECRET_OK.search(f))}


def cmd_fix_start(a):
    run = Path(a.run)
    report, plan = read_json(run / "report.json"), read_json(run / "plan.json")
    if report is None:
        die("report.json absent : l'audit n'est pas terminé")
    conv = report.get("convergence") or {}
    if conv.get("decision") != "STOP=CONVERGED" and not a.accept_incomplete:
        # Corriger un audit incomplet, c'est découvrir le reste au prochain audit : la boucle « petit à petit ».
        die(f"audit non convergé ({conv.get('decision', '?')} : {conv.get('why', '')}). Un audit complet trouverait "
            f"probablement d'autres problèmes : relance /review-gate:audit sans --quick, puis corrige tout en une fois. "
            f"Pour corriger quand même : --accept-incomplete.", 5)
    root = Path(plan["root"])
    skip = {s.strip() for s in (a.skip or "").split(",") if s.strip()}
    unknown = skip - {f["id"] for f in report["findings"]}
    if unknown:
        die(f"identifiants inconnus : {', '.join(sorted(unknown))}")
    floor = SEV_RANK[a.min]
    selected = [f for f in report["findings"] if f["id"] not in skip and SEV_RANK[f["severity"]] >= floor
                and (a.include_preexisting or f["origin"] != "preexisting")]
    if not selected:
        die("aucun problème sélectionné", 3)
    fixdir = run / "fix"
    if fixdir.exists():
        shutil.rmtree(fixdir)
    fixdir.mkdir()
    git_snap, untracked, hashes = "", {}, {}
    if is_git(root):
        git_snap = git(root, "stash", "create").strip() or git(root, "rev-parse", "HEAD").strip()
        untracked = {f: file_hash(root / f) for f in git_z(root, "ls-files", "--others", "--exclude-standard")}
    if not git_snap:
        hashes = snapshot_hashes(root, plan["config"])
        snap = fixdir / "snapshot"
        for f in hashes:
            (snap / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(root / f, snap / f)
    state = {"selected": [f["id"] for f in selected], "skipped": sorted(skip), "declined": {}, "carried": [],
             "min": a.min, "git_snapshot": git_snap, "hashes": hashes, "untracked": untracked, "loops": 0,
             "started": dt.datetime.now().isoformat(timespec="seconds")}
    write_json(fixdir / "state.json", state)
    write_json(fixdir / "selected.json", {"selected": selected})
    lp = lock_path(root)
    if lp.exists():
        lp.unlink()
    print(f"Instantané : {git_snap[:10] or 'copie des fichiers'} · {len(selected)} problème(s) à corriger : {', '.join(state['selected'])}")
    excluded = [f["id"] for f in report["findings"] if f["id"] not in state["selected"]]
    if excluded:
        print(f"Non sélectionnés (ne pas corriger) : {', '.join(excluded)}")
    print(f"EXECUTION={plan.get('execution', 'agents')}")
    print(f"SELECTED={fixdir / 'selected.json'}")
    print(f"FIX_DIR={fixdir}")


def cmd_fix_decline(a):
    """Problème volontairement non corrigé (correction recommandée fausse ou dangereuse) : tracé, jamais rebouclé."""
    run = Path(a.run)
    state = read_json(run / "fix" / "state.json")
    if a.id not in state["selected"] and a.id not in [c["id"] for c in state["carried"]]:
        die(f"{a.id} n'est pas dans la sélection en cours")
    if not a.reason.strip():
        die("--reason obligatoire")
    state["declined"][a.id] = a.reason.strip()
    write_json(run / "fix" / "state.json", state)
    print(f"{a.id} : non corrigé volontairement — {a.reason.strip()}")


def changed_since_snapshot(root, state):
    changed = set()
    if state["git_snapshot"]:
        changed |= set(git_z(root, "diff", "--name-only", state["git_snapshot"]))
        changed |= {f for f in git_z(root, "ls-files", "--others", "--exclude-standard")
                    if state["untracked"].get(f) != file_hash(root / f)}
    else:
        now = {f for f in list_files(root, [], True)}
        changed |= {f for f, h in state["hashes"].items() if file_hash(root / f) != h}
        changed |= {f for f in now if f not in state["hashes"] and not matches(f, DEFAULT_EXCLUDE)}
    return sorted(f for f in changed if not f.startswith(".review-gate/"))


def cmd_fix_plan(a):
    run = Path(a.run)
    plan, report = read_json(run / "plan.json"), read_json(run / "report.json")
    state = read_json(run / "fix" / "state.json")
    root = Path(plan["root"])
    state["loops"] += 1
    loop = run / "fix" / f"loop-{state['loops']}"
    if loop.exists():
        shutil.rmtree(loop)
    (loop / "findings").mkdir(parents=True)
    changed = changed_since_snapshot(root, state)
    if not changed:
        die("aucun fichier modifié depuis l'instantané : rien à vérifier", 3)
    quoted = " ".join(shlex.quote(f) for f in changed)
    git_c = f"git -C {shlex.quote(str(root))}"
    # git diff <instantané> ignore les fichiers non suivis : leur contenu est ajouté explicitement.
    others = set(git_z(root, "ls-files", "--others", "--exclude-standard")) if state["git_snapshot"] else set()
    new_files = "".join(f" ; {git_c} diff --no-index -- /dev/null {shlex.quote(f)}" for f in changed if f in others)
    diff_cmd = f"{git_c} diff {state['git_snapshot']} -- {quoted}{new_files}" if state["git_snapshot"] else \
        f"diff -ru {shlex.quote(str(run / 'fix' / 'snapshot'))} {shlex.quote(str(root))}   # fichiers : {quoted}"
    selected = [f for f in report["findings"] if f["id"] in state["selected"] and f["id"] not in state["declined"]]
    carried = [c for c in state["carried"] if c["id"] not in state["declined"]]
    write_json(loop / "plan.json", {"loop": state["loops"], "changed_files": changed, "diff_command": diff_cmd,
                                    "selected": selected + carried})
    write_json(run / "fix" / "state.json", state)
    lp = lock_path(root)
    lp.parent.mkdir(parents=True, exist_ok=True)
    lp.write_text(f"{int(time.time())} fix-verify\n", encoding="utf-8")
    ids = [f["id"] for f in selected + carried]
    print(f"LOOP_DIR={loop}")
    print(f"Boucle {state['loops']}/{MAX_FIX_LOOPS} · fichiers modifiés par les corrections ({len(changed)}) : {', '.join(changed)}")
    print(f"À contrôler ({len(ids)}) : {', '.join(ids)}")
    for i in range(0, len(ids), 10):
        print(f"CHECK_JOB IDS={','.join(ids[i:i + 10])} OUTPUT={loop / f'check-{i // 10 + 1}.json'}{model_tag(plan, 'verifier')}")
    print(f"DELTA_JOB OUTPUT={loop / 'findings' / 'regression.json'}{model_tag(plan, 'auditors')}")
    print(f"Diff des corrections : {diff_cmd}")


def cmd_fix_finalize(a):
    run = Path(a.run)
    state = read_json(run / "fix" / "state.json")
    loop = run / "fix" / f"loop-{state['loops']}"
    lplan = read_json(loop / "plan.json")
    results, errors = {}, []
    for p in sorted(loop.glob("check-*.json")):
        data, err = load_output(p)
        if err:
            errors.append(err); continue
        errors += validate_fixcheck(data, p.name)
        for r in data.get("results", []) if isinstance(data.get("results"), list) else []:
            if isinstance(r, dict) and r.get("status") in FIX_STATUSES:
                results[r.get("id")] = r
    missing = [f["id"] for f in lplan["selected"] if f["id"] not in results]
    delta, delta_files = [], sorted((loop / "findings").glob("*.json"))
    if not delta_files:
        errors.append("sortie du regression-auditor (mode fix-delta) absente")
    for p in delta_files:
        data, err = load_output(p)
        if err:
            errors.append(err); continue
        for i, f in enumerate(data.get("findings", []) if isinstance(data, dict) else []):
            errs = []
            validate_finding(f, f"{p.name} findings[{i}]", errs, None, read_json(run / "plan.json")["root"])
            errors += errs
            if not errs:
                delta.append(f)
    if errors or missing:
        for e in errors[:30]:
            print(f"  {e}")
        if missing:
            print(f"  sans statut : {', '.join(missing)}")
        print("FIX_FINALIZE=INCOMPLETE")
        sys.exit(1)
    for i, f in enumerate(sorted(delta, key=lambda f: (-SEV_RANK[f["severity"]], f["file"], f["line"])), 1):
        f["id"] = f"FX{state['loops']}-{i:02d}"
    open_items = [f for f in lplan["selected"] if results[f["id"]]["status"] in ("not_fixed", "partial")]
    blocking_delta = [f for f in delta if SEV_RANK[f["severity"]] >= SEV_RANK["medium"]]
    if (open_items or blocking_delta) and state["loops"] < MAX_FIX_LOOPS:
        decision = "LOOP_AGAIN"
    elif open_items or blocking_delta:
        decision = "STOP=REMAINING"
    else:
        decision = "STOP=DONE"
    # Les problèmes introduits par les corrections sont contrôlés à la boucle suivante comme les autres.
    known = {c["id"] for c in state["carried"]}
    state["carried"] += [{**{k: f[k] for k in FINDING_FIELDS + ["id"] if k in f}, "occurrences": f.get("occurrences", [])}
                         for f in delta if f["id"] not in known]
    write_json(run / "fix" / "state.json", state)
    plan = read_json(run / "plan.json")
    lp = lock_path(Path(plan["root"]))
    if lp.exists():
        lp.unlink()
    icons = {"fixed": "✅ corrigé", "not_fixed": "❌ non corrigé", "partial": "⚠️ partiel", "obsolete": "➖ sans objet"}
    lines = [f"## Bilan des corrections — boucle {state['loops']}/{MAX_FIX_LOOPS} — {decision}", "",
             "| ID | Gravité | Emplacement | Problème | Statut | Preuve |", "|---|---|---|---|---|---|"]
    for f in lplan["selected"]:
        r = results[f["id"]]
        lines.append(f"| {f['id']} | {SEV_LABEL[f['severity']]} | `{loc(f)}` | {md_cell(f['title'])} | {icons[r['status']]} | {md_cell(r['evidence'])[:240]} |")
    for i, why in state["declined"].items():
        lines.append(f"| {i} | — | — | — | 🚫 non corrigé volontairement | {md_cell(why)[:240]} |")
    lines += ["", f"### Problèmes introduits par les corrections ({len(delta)})", ""]
    for f in delta:
        lines.append(f"- {f['id']} {SEV_ICON[f['severity']]} {SEV_LABEL[f['severity']]} `{loc(f)}` — {f['title']} — {f['description']} — correction : {f['fix']}")
    if not delta:
        lines.append("Aucun.")
    md = "\n".join(lines) + "\n"
    (loop / "fix-report.md").write_text(md, encoding="utf-8")
    write_json(loop / "fix-report.json", {"decision": decision, "results": results, "introduced": delta, "declined": state["declined"]})
    print(md)
    print(f"DECISION: {decision}")
    print(f"FIX_REPORT={loop / 'fix-report.md'}")


# ----------------------------------------------------------------------------- init

def cmd_init(a):
    root = project_root(a.root)
    rg = root / ".review-gate"
    rg.mkdir(exist_ok=True)
    cfg_path = rg / "config.json"
    created = []
    if not cfg_path.exists():
        shutil.copy(PLUGIN_ROOT / "templates" / "config.json", cfg_path)
        created.append(str(cfg_path))
    gi = rg / ".gitignore"
    if not gi.exists():
        gi.write_text("runs/\nstate/\n", encoding="utf-8")
        created.append(str(gi))
    cfg, _, _ = load_config(root)
    cfg["_angular"] = (root / "angular.json").exists()
    files = list_files(root, [], True)
    kinds = {}
    for f in files:
        if not matches(f, DEFAULT_EXCLUDE + cfg["scope"].get("exclude", [])):
            kinds.setdefault(classify(f, cfg), []).append(f)
    tools, notes = detect_tools(root, files[:2000], cfg)
    print(f"ROOT={root}")
    print("Créés : " + (", ".join(created) or "rien (déjà présents)"))
    print("Classement automatique des fichiers (à corriger via « layers » si faux) :")
    for k in sorted(kinds):
        sample = ", ".join(kinds[k][:3])
        print(f"  {k:10s} {len(kinds[k]):5d}  ex. {sample}")
    print("Outils détectés : " + (", ".join(sorted({t['name'].split(' ')[0] for t in tools})) or "aucun"))
    for n in notes:
        print(f"  note : {n}")


# ----------------------------------------------------------------------------- CLI

def main(argv=None):
    p = argparse.ArgumentParser(prog="rg.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    root_default = os.environ.get("CLAUDE_PROJECT_DIR", ".")
    s = sub.add_parser("start"); s.add_argument("--root", default=root_default)
    s.add_argument("--base"); s.add_argument("--all", action="store_true"); s.add_argument("--quick", action="store_true"); s.add_argument("--solo", action="store_true")
    s.add_argument("--passes", type=int); s.add_argument("--model", choices=MODEL_CHOICES[1:]); s.add_argument("--focus"); s.add_argument("--label"); s.add_argument("paths", nargs="*")
    s.set_defaults(fn=cmd_start)
    s = sub.add_parser("tools"); s.add_argument("run"); s.add_argument("--phase", default="audit", choices=["audit", "fix"]); s.set_defaults(fn=cmd_tools)
    s = sub.add_parser("jobs"); s.add_argument("run"); s.add_argument("--pass", dest="pass_no", type=int, required=True); s.set_defaults(fn=cmd_jobs)
    s = sub.add_parser("coverage"); s.add_argument("run"); s.add_argument("--pass", dest="pass_no", type=int, required=True); s.set_defaults(fn=cmd_coverage)
    s = sub.add_parser("merge"); s.add_argument("run"); s.set_defaults(fn=cmd_merge)
    s = sub.add_parser("verify-plan"); s.add_argument("run"); s.set_defaults(fn=cmd_verify_plan)
    s = sub.add_parser("finalize"); s.add_argument("run"); s.add_argument("--accept-incomplete", action="store_true")
    s.add_argument("--no-consolidation", action="store_true", help=argparse.SUPPRESS); s.set_defaults(fn=cmd_finalize)
    for name, fn in (("end", cmd_end), ("latest", cmd_latest), ("init", cmd_init)):
        s = sub.add_parser(name); s.add_argument("--root", default=root_default); s.set_defaults(fn=fn)
    s = sub.add_parser("lock"); s.add_argument("--root", default=root_default); s.add_argument("--reason", default="manuel"); s.set_defaults(fn=cmd_lock)
    s = sub.add_parser("fix-start"); s.add_argument("run"); s.add_argument("--skip"); s.add_argument("--min", default="low", choices=SEVERITIES)
    s.add_argument("--include-preexisting", action="store_true"); s.add_argument("--accept-incomplete", action="store_true")
    s.set_defaults(fn=cmd_fix_start)
    s = sub.add_parser("fix-decline"); s.add_argument("run"); s.add_argument("--id", required=True); s.add_argument("--reason", required=True); s.set_defaults(fn=cmd_fix_decline)
    s = sub.add_parser("fix-plan"); s.add_argument("run"); s.set_defaults(fn=cmd_fix_plan)
    s = sub.add_parser("fix-finalize"); s.add_argument("run"); s.set_defaults(fn=cmd_fix_finalize)
    s = sub.add_parser("validate"); s.add_argument("file"); s.add_argument("--kind", default="agent", choices=["agent", "verdict", "fixcheck"]); s.set_defaults(fn=cmd_validate)
    a = p.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
