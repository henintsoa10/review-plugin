#!/usr/bin/env python3
"""Hook PreToolUse de review-gate : lecture seule du projet pendant un audit.

Tant que .review-gate/state/audit.lock existe (posé par rg.py start / fix-plan, retiré par
rg.py end / fix-finalize) :
  - Write/Edit/MultiEdit : seulement sous .review-gate/runs/ (chemins normalisés, liens résolus) ;
  - NotebookEdit : refusé ;
  - Read/Grep : fichiers de secrets refusés ;
  - Bash : la commande est découpée (shlex) ; seules les commandes en position de commande
    comptent (un « mkdir » cherché par grep n'est pas une écriture). Refusés : git qui modifie,
    --fix/--write, sed/perl en place, find -delete, installation de paquets, migrations,
    redirections et commandes d'écriture (rm, mv, cp, tee…) dont la cible n'est pas sous
    .review-gate/runs/ ou /dev/null, toute mention d'un fichier de secrets.
Sans verrou : ne fait rien. Verrou de plus de 6 h : considéré abandonné (avertissement).
Code 2 + stderr = action refusée, la raison est renvoyée à Claude.
Code en ligne des interpréteurs (python3 -c, node -e, php -r) : refusé s'il écrit, supprime,
renomme ou lance une commande. Limite assumée : l'analyse reste lexicale (un programme écrit dans un
fichier puis exécuté n'est pas inspecté).
"""
import json
import os
import re
import shlex
import sys
import time

LOCK_MAX_AGE = 6 * 3600
GIT_WRITE = {"commit", "push", "reset", "checkout", "switch", "stash", "restore", "clean", "rebase", "merge",
             "apply", "am", "cherry-pick", "revert", "rm", "mv", "add", "tag", "pull", "fetch", "init", "clone",
             "update-ref", "update-index", "worktree", "submodule", "notes", "branch", "config", "gc", "prune"}
GIT_READ_BRANCH = re.compile(r"^(-a|-r|--all|--list|-l|-v|-vv|--show-current|--contains|--merged|--no-merged|--format.*)$")
PKG = {"npm", "pnpm", "yarn", "bun", "composer", "pip", "pip3", "bundle", "gem", "cargo", "go", "dotnet", "mvn", "gradle", "poetry", "uv"}
PKG_WRITE = {"install", "i", "ci", "add", "remove", "rm", "update", "upgrade", "uninstall", "get", "require", "sync", "restore", "publish", "link"}
WRITERS_ALL = {"rm", "rmdir", "touch", "mkdir", "tee", "truncate", "chmod", "chown", "shred", "unlink"}
WRITERS_LAST = {"cp", "mv", "ln", "install", "rsync"}
PREFIXES = {"sudo", "env", "time", "nice", "nohup", "xargs", "command", "exec", "timeout", "stdbuf"}
SEPARATORS = {";", "&&", "||", "|", "&", "(", ")", "|&", "\n"}
REDIRECTS = {">", ">>", "&>", "&>>", ">|"}
INTERPRETERS = {"python", "python3", "node", "php", "ruby", "perl", "deno", "bun"}
INLINE_WRITE = re.compile(r"open\([^)]*['\"][wax+]|write_text|write_bytes|writeFile|appendFile|createWriteStream|"
                          r"\b(unlink|rmSync|rmdirSync|remove|rmtree|rename|renameSync|truncate|copyfile|move)\s*\(|"
                          r"file_put_contents|fwrite|fopen\([^)]*['\"][wax]|File\.write|os\.system|subprocess|child_process|exec\(")
SECRET_OK = re.compile(r"\.env\.(example|sample|dist|template)$")
SECRET = re.compile(r"(^|/)(\.env(\.[^/]*)?|[^/]*\.(pem|key|p12|pfx|jks|keystore))$")


def block(msg, root):
    print(f"BLOQUÉ par review-gate (audit en cours, lecture seule) : {msg}", file=sys.stderr)
    print(f"Si l'audit a été interrompu : python3 \"${{CLAUDE_PLUGIN_ROOT}}/scripts/rg.py\" end --root \"{root}\"", file=sys.stderr)
    sys.exit(2)


def real(path, root):
    path = os.path.expanduser(path)
    if not os.path.isabs(path):
        path = os.path.join(root, path)
    return os.path.realpath(path)


def is_secret(token):
    t = token.strip("'\"")
    return bool(SECRET.search(t)) and not SECRET_OK.search(t)


def under_runs(path, root):
    p = real(path, root)
    runs = os.path.join(root, ".review-gate", "runs")
    return p == "/dev/null" or p.startswith(runs + os.sep)


def segments(cmd):
    lex = shlex.shlex(cmd, posix=True, punctuation_chars=";&|()<>")
    lex.whitespace_split = True
    lex.commenters = ""
    tokens = list(lex)
    seg, out = [], []
    for t in tokens:
        if t in SEPARATORS:
            if seg:
                out.append(seg)
            seg = []
        else:
            seg.append(t)
    if seg:
        out.append(seg)
    return out


def check_bash(cmd, root):
    try:
        segs = segments(cmd)
    except ValueError as e:
        block(f"commande illisible ({e}) : {cmd}", root)
    for seg in segs:
        # Redirections : la cible doit être /dev/null, un descripteur ou sous .review-gate/runs/.
        i = 0
        words = []
        while i < len(seg):
            t = seg[i]
            if t in REDIRECTS or t == ">&":
                if words and i > 0 and seg[i - 1] == words[-1] and words[-1].isdigit():
                    words.pop()  # descripteur : 2>/dev/null
                target = seg[i + 1] if i + 1 < len(seg) else ""
                if not (target.isdigit() or target == "-" or under_runs(target, root)):
                    block(f"redirection vers {target} hors de .review-gate/runs/ : {cmd}", root)
                i += 2
                continue
            if t in ("<", "<<", "<<<"):
                if i + 1 < len(seg) and is_secret(seg[i + 1]):
                    block(f"lecture d'un fichier de secrets : {cmd}", root)
                i += 2
                continue
            words.append(t)
            i += 1
        for w in words:
            if is_secret(w):
                block(f"fichier de secrets cité ({w}) : {cmd}", root)
        while words and (words[0] in PREFIXES or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", words[0])):
            prefix = words.pop(0)
            if prefix == "timeout" and words and re.fullmatch(r"[\d.]+[smhd]?", words[0]):
                words.pop(0)
            while prefix in PREFIXES and words and words[0].startswith("-"):
                words.pop(0)
        if not words:
            continue
        name, args = os.path.basename(words[0]), words[1:]
        if name == "git":
            j = 0
            while j < len(args) and args[j].startswith("-"):
                j += 2 if args[j] in ("-C", "-c", "--git-dir", "--work-tree", "--namespace") else 1
            sub = args[j] if j < len(args) else ""
            rest = args[j + 1:]
            if sub == "branch" and all(GIT_READ_BRANCH.match(a) for a in rest):
                continue
            if sub == "stash" and rest[:1] in (["list"], ["show"]):
                continue
            if sub == "config" and any(a in ("--get", "--list", "-l", "--get-regexp") for a in rest):
                continue
            if sub == "tag" and (not rest or rest[:1] in (["-l"], ["--list"])):
                continue
            if sub == "worktree" and rest[:1] == ["list"]:
                continue
            if sub in GIT_WRITE:
                block(f"git {sub} modifie le dépôt : {cmd}", root)
        if any(a in ("--fix", "--write", "--fix-dry-run=false") or a.startswith("--fix=") for a in args):
            block(f"option qui réécrit des fichiers : {cmd}", root)
        if name == "sed" and any(a == "--in-place" or a.startswith("--in-place=") or re.fullmatch(r"-[a-zA-Z]*i.*", a) for a in args):
            block(f"sed en place : {cmd}", root)
        if name == "perl" and any(re.fullmatch(r"-[a-zA-Z]*i.*", a) for a in args):
            block(f"perl en place : {cmd}", root)
        if name == "find" and any(a in ("-delete", "-exec", "-execdir", "-ok", "-fprint", "-fls") for a in args):
            if "-delete" in args or any(x in args for x in ("rm", "mv", "sed", "tee")) or any(a in ("-fprint", "-fls") for a in args):
                block(f"find qui modifie des fichiers : {cmd}", root)
        if name in PKG and args and args[0] in PKG_WRITE:
            block(f"{name} {args[0]} modifie les dépendances : {cmd}", root)
        if name in ("php", "python", "python3") and args[:2] in (["artisan", "migrate"], ["manage.py", "migrate"]) \
                or (name in ("npx", "prisma") and "migrate" in args) or (name == "prisma" and args[:2] == ["db", "push"]):
            block(f"migration de base de données : {cmd}", root)
        if name in INTERPRETERS and any(a in ("-c", "-e", "-r", "--eval", "-p") for a in args) and INLINE_WRITE.search(" ".join(args)):
            block(f"code en ligne qui écrit ou supprime des fichiers : {cmd}", root)
        if name == "dd":
            for a in args:
                if a.startswith("of=") and not under_runs(a[3:], root):
                    block(f"dd vers {a[3:]} : {cmd}", root)
        paths = [a for a in args if not a.startswith("-")]
        if name in WRITERS_ALL:
            for p in paths:
                if not under_runs(p, root):
                    block(f"{name} sur {p} hors de .review-gate/runs/ : {cmd}", root)
        if name in WRITERS_LAST and paths:
            targets = paths if name == "mv" else paths[-1:]
            for p in targets:
                if not under_runs(p, root):
                    block(f"{name} vers {p} hors de .review-gate/runs/ : {cmd}", root)


def main():
    raw = sys.stdin.read()
    root = os.path.realpath(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    lock = os.path.join(root, ".review-gate", "state", "audit.lock")
    if not os.path.isfile(lock):
        return 0
    try:
        stamp = int(open(lock, encoding="utf-8").read().split()[0])
    except (OSError, ValueError, IndexError):
        stamp = int(time.time())
    if time.time() - stamp > LOCK_MAX_AGE:
        print("review-gate : verrou d'audit de plus de 6 h ignoré (audit abandonné ?).", file=sys.stderr)
        return 0
    try:
        data = json.loads(raw or "{}")
    except json.JSONDecodeError:
        block("entrée du hook illisible", root)
    tool, inp = data.get("tool_name", ""), data.get("tool_input") or {}
    if tool in ("Read", "Grep", "Glob"):
        for key in ("file_path", "path", "pattern" if tool == "Glob" else "glob"):
            v = inp.get(key) or ""
            if v and is_secret(v):
                block(f"lecture d'un fichier de secrets ({v}).", root)
    elif tool in ("Write", "Edit", "MultiEdit"):
        f = inp.get("file_path") or ""
        if not under_runs(f, root):
            block(f"écriture de {f} refusée : seul .review-gate/runs/ est modifiable pendant l'audit.", root)
    elif tool == "NotebookEdit":
        block("modification de notebook refusée pendant l'audit.", root)
    elif tool == "Bash":
        check_bash(inp.get("command") or "", root)
    return 0


if __name__ == "__main__":
    sys.exit(main())
