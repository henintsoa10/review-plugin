#!/usr/bin/env python3
"""Agrège les notes du banc : rappel moyen et minimal, faux positifs, et STABILITÉ.

Stabilité d'un scénario = part des défauts trouvés qui le sont par TOUTES les exécutions.
1.0 = chaque exécution trouve exactement les mêmes défauts : relancer ne sert à rien.
Seuils : rappel moyen ≥ 90 %, rappel minimal ≥ 80 %, stabilité ≥ 90 %, aucun faux positif sur clean.
Usage : aggregate.py <dossier de résultats>
"""
import json
import sys
from collections import defaultdict
from pathlib import Path


def main():
    out = Path(sys.argv[1])
    groups = defaultdict(list)
    for p in sorted(out.glob("*.score")):
        project, scenario, _ = p.stem.rsplit("-", 2)
        last = (p.read_text().strip().splitlines() or ["{}"])[-1]
        try:
            groups[(project, scenario)].append(json.loads(last))
        except json.JSONDecodeError:
            groups[(project, scenario)].append({"error": "illisible", "pass": False})
    ok_all = True
    for (project, scenario), runs in sorted(groups.items()):
        errors = [r for r in runs if "error" in r]
        good = [r for r in runs if "error" not in r]
        line = f"{project}/{scenario} : {len(runs)} exécution(s)"
        if errors:
            ok_all = False
            line += f" · {len(errors)} sans rapport"
        if scenario == "defects" and good:
            recalls = [r["recall"] if r.get("recall") is not None else 1.0 for r in good]
            sets = [set(r["matched"]) for r in good]
            union, inter = set().union(*sets), set.intersection(*sets)
            stability = len(inter) / len(union) if union else 1.0
            mean, low = sum(recalls) / len(recalls), min(recalls)
            ok = mean >= 0.9 and low >= 0.8 and stability >= 0.9 and not errors
            under = sum(len(r.get("under_rated", [])) for r in good)
            line += f" · rappel moyen {mean:.0%} · minimal {low:.0%} · stabilité {stability:.0%} · gravités sous-évaluées {under}"
            unstable = sorted(union - inter)
            if unstable:
                line += f" · trouvés seulement parfois : {', '.join(unstable)}"
        elif good:
            fps = [r["extra_blocking"] for r in good]
            ok = max(fps) == 0 and not errors
            line += f" · faux positifs ≥ Medium par exécution : {fps}"
        else:
            ok = False
        ok_all &= ok
        print(("✓ " if ok else "✗ ") + line)
    print("RÉSULTAT :", "RÉUSSI" if ok_all else "ÉCHEC")
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())
