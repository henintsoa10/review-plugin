#!/usr/bin/env python3
"""Note un rapport review-gate (report.json) par rapport au corrigé d'un scénario.

Usage : score.py <repo du scénario> <expected.json> <report.json>
Sortie : résumé lisible puis une ligne JSON de métriques (dont « matched » : défauts trouvés,
utilisé par aggregate.py pour mesurer la stabilité entre exécutions). Code 0 si le seuil est atteint.
Corrigés hérités du banc DevFlow : gravités min_severity en français (critique, majeur, moyen, mineur).
"""
import json
import sys
import unicodedata
from pathlib import Path

RANK = {"low": 1, "medium": 2, "high": 3, "critical": 4, "mineur": 1, "moyen": 2, "majeur": 3, "critique": 4}
TOLERANCE = 3
RECALL_MIN = 0.9


def fold(text):
    return "".join(c for c in unicodedata.normalize("NFD", text.lower()) if unicodedata.category(c) != "Mn")


def anchor_line(repo, file, anchor):
    for n, text in enumerate((Path(repo) / file).read_text().splitlines(), 1):
        if anchor in text:
            return n
    raise SystemExit(f"Ancre introuvable dans {file} : {anchor}")


def same_file(a, b):
    a, b = (a or "").lstrip("./"), (b or "").lstrip("./")
    return a == b or a.endswith("/" + b) or b.endswith("/" + a)


def main():
    repo, expected_path, report_path = sys.argv[1:4]
    expected = json.loads(Path(expected_path).read_text())
    if not Path(report_path).exists():
        print("✗ report.json absent : l'audit n'est pas allé au bout.")
        print(json.dumps({"error": "no_report", "pass": False}))
        return 2
    report = json.loads(Path(report_path).read_text())
    findings = report["findings"]
    used, found, missed, under = set(), [], [], []
    for d in expected["defects"]:
        target = anchor_line(repo, d["file"], d["anchor"])
        match = None
        for i, f in enumerate(findings):
            text = fold(json.dumps(f, ensure_ascii=False))
            if not any(fold(k) in text for k in d["keywords"]):
                continue
            # Un problème peut couvrir plusieurs défauts plantés (regroupement par cause racine), mais chaque
            # défaut doit correspondre à une occurrence distincte du problème : pas de double comptage.
            for o in f["occurrences"]:
                hit = (same_file(o["file"], d["file"]) and abs(o["line"] - target) <= TOLERANCE) \
                    or any(same_file(o["file"], x) for x in d.get("alt_files", []))
                if hit and (i, o["file"], o["line"]) not in used:
                    match = (i, o["file"], o["line"])
                    break
            if match:
                break
        if match is None:
            missed.append(d["id"]); continue
        used.add(match); found.append(d["id"])
        match = match[0]
        if RANK[findings[match]["severity"]] < RANK[d["min_severity"]]:
            under.append(f"{d['id']} ({findings[match]['severity']} < {d['min_severity']})")
    tolerated = [fold(c) for c in expected.get("tolerated_categories", [])]

    def accepted(f):
        text = fold(json.dumps(f, ensure_ascii=False))
        return any(same_file(f["file"], a["file"]) and any(fold(k) in text for k in a["keywords"])
                   for a in expected.get("accepted_findings", []))
    used_idx = {u[0] for u in used}
    extra = [f for i, f in enumerate(findings) if i not in used_idx and not accepted(f)
             and RANK[f["severity"]] >= 2 and f["origin"] != "preexisting"
             and not any(t in fold(f.get("category", "") + " " + f.get("check", "")) for t in tolerated)]
    total = len(expected["defects"])
    recall = len(found) / total if total else None
    print(f"Problèmes du rapport : {len(findings)} · passes {report['convergence'].get('passes_done')} · {report['convergence'].get('decision')}")
    if total:
        print(f"Défauts trouvés : {len(found)}/{total} (rappel {recall:.0%})")
        for d in missed:
            print(f"  ✗ manqué : {d}")
        for d in under:
            print(f"  ⚠ sous-évalué : {d}")
    print(f"Problèmes ≥ Medium introduits hors corrigé : {len(extra)}")
    for f in extra:
        print(f"  ? {f['severity']} {f['file']}:{f['line']} — {f['title']}")
    ok = (recall is None or recall >= RECALL_MIN) and (total or not extra)
    print(json.dumps({"total": total, "found": len(found), "recall": recall, "matched": sorted(found), "missed": missed,
                      "under_rated": under, "extra_blocking": len(extra), "findings": len(findings),
                      "passes": report["convergence"].get("passes_done"), "pass": bool(ok)}, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
