"""P7-03: agent scores vs Jordy's manual scores.

    python -m jobscout.evaluate labels/manual.csv out/log_<date>.jsonl

labels/manual.csv (written by Jordy, never by Claude): link, skill_match, odds, and optionally the true values of
work_type, accepts_indonesia, timezone, salary_usd_month. Rows are matched by normalised link.
Reports exact and within-1 agreement, mean absolute error and quadratic-weighted kappa for the two 1-5 scores, field
accuracy for extraction, and the cases that missed most.
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

from jobscout.tracker import normalize_link

FIELDS = {"work_type": "work_type", "accepts_indonesia": "accepts_indonesia", "timezone": "timezone",
          "salary_usd_month": "salary_usd_month"}


def weighted_kappa(a: list[int], b: list[int], k: int = 5) -> float | None:
    """Quadratic-weighted Cohen's kappa for ratings 1..k."""
    n = len(a)
    if n == 0:
        return None
    obs = [[0] * k for _ in range(k)]
    for x, y in zip(a, b):
        obs[x - 1][y - 1] += 1
    ra = [sum(r) for r in obs]
    cb = [sum(obs[i][j] for i in range(k)) for j in range(k)]
    num = den = 0.0
    for i in range(k):
        for j in range(k):
            w = (i - j) ** 2 / (k - 1) ** 2
            num += w * obs[i][j]
            den += w * ra[i] * cb[j] / n
    return None if den == 0 else round(1 - num / den, 3)


def agreement(agent: list[int], human: list[int]) -> dict:
    n = len(agent)
    return {"n": n,
            "exact": round(sum(a == h for a, h in zip(agent, human)) / n, 3) if n else None,
            "within_1": round(sum(abs(a - h) <= 1 for a, h in zip(agent, human)) / n, 3) if n else None,
            "mae": round(sum(abs(a - h) for a, h in zip(agent, human)) / n, 2) if n else None,
            "weighted_kappa": weighted_kappa(agent, human)}


def same(field: str, agent, truth: str) -> bool:
    if field == "salary_usd_month":
        if truth in ("", None):
            return agent in ("", None)
        return agent not in ("", None) and abs(float(agent) - float(truth)) <= 0.1 * float(truth)   # within 10 %
    return str(agent or "").strip().lower() == str(truth or "").strip().lower()


def evaluate(labels_path: Path, log_path: Path) -> dict:
    rows = {normalize_link(e["link"]): e["row"] for e in map(json.loads, open(log_path, encoding="utf-8"))
            if e.get("result") == "added" and e.get("link")}
    labels = list(csv.DictReader(open(labels_path, encoding="utf-8-sig")))
    pairs = [(lab, rows[normalize_link(lab["link"])]) for lab in labels if normalize_link(lab["link"]) in rows]
    out = {"labels": len(labels), "matched": len(pairs),
           "skill_match": agreement([r["skill_match"] for _, r in pairs], [int(l["skill_match"]) for l, _ in pairs]),
           "odds": agreement([r["odds"] for _, r in pairs], [int(l["odds"]) for l, _ in pairs]), "fields": {}}
    for field, key in FIELDS.items():
        judged = [(l, r) for l, r in pairs if l.get(field) not in (None, "")]
        if judged:
            out["fields"][field] = {"n": len(judged),
                                    "accuracy": round(sum(same(field, r[key], l[field]) for l, r in judged) / len(judged), 3)}
    worst = sorted(pairs, key=lambda p: -(abs(p[1]["skill_match"] - int(p[0]["skill_match"]))
                                          + abs(p[1]["odds"] - int(p[0]["odds"]))))[:5]
    out["largest_misses"] = [{"link": l["link"], "agent": [r["skill_match"], r["odds"]],
                              "human": [int(l["skill_match"]), int(l["odds"])], "notes": r["notes"][:300]}
                             for l, r in worst]
    return out


if __name__ == "__main__":
    print(json.dumps(evaluate(Path(sys.argv[1]), Path(sys.argv[2])), indent=1, ensure_ascii=False))
