"""Cheap, explainable pre-filter for scanned postings: role, location and pay. No model call; the local-model scoring
(`python -m jobscout run inbox/`) only runs on what passes here, so a scan of a few hundred postings stays fast.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from jobscout.patterns import ONLY_ELSEWHERE, OPEN_TO_ID, find_location, find_salary
from jobscout.rules import salary_usd_month
from jobscout.sources import Posting, short_location

ROLE = re.compile(r"\b(qa|q\.a\.|quality assurance|quality engineer(ing)?|test(ing|er|s)?|sdet|"
                  r"automation engineer|ai (quality|evaluation|safety|red team)|llm (evaluation|evals?|quality)|"
                  r"evals? engineer|red team(ing|er)?)\b", re.I)
NOT_ROLE = re.compile(r"\b(director|vp|vice president|head of|manager|intern(ship)?|sales|marketing|recruit(er|ing)|"
                      r"account executive|nurse|teacher|driver|clinical|lab(oratory)? tech|linguist(ic)?|"
                      r"translator|game tester|user tester|usability tester|food|beauty|"
                      # subject-matter "AI evaluation expert" gigs (2026-11-30: "Physics & Chemistry - AI Evaluation Expert")
                      r"physics|chemistry|biology|mathematics|medical|medicine|legal|law|lawyer|doctor)\b", re.I)
OPEN_LOC = re.compile(r"^\s*(remote|global|anywhere|worldwide)?\s*$", re.I)
LOCAL = re.compile(r"\b(jakarta|indonesia)\b", re.I)
NAMED_ELSEWHERE = re.compile(r"\b(usa?|united states|canada|uk|united kingdom|europe|eu|emea|latam|germany|france|"
                             r"spain|india|brazil|mexico|australia|new york|london|berlin|san francisco|"
                             r"north america|americas?)\b", re.I)


@dataclass
class Verdict:
    relevant: bool
    pipeline_type: str                 # REMOTE_JOB | ONSITE_JOB
    reasons: list[str] = field(default_factory=list)
    salary_usd: float | None = None


def judge(p: Posting, min_usd: float, rates: dict) -> Verdict:
    reasons, ok = [], True
    if not ROLE.search(p.title):
        ok = False
        reasons.append("title is not a QA/test/eval role")
    elif NOT_ROLE.search(p.title):
        ok = False
        reasons.append("title is a management, intern or non-engineering role")
    else:
        reasons.append("QA/test/eval role")

    loc = p.location or ""
    remote, accepts = find_location(f"{loc}\n{p.description[:3000]}")
    remote = p.remote if p.remote is not None else remote
    pipeline = "REMOTE_JOB"
    if LOCAL.search(loc):
        pipeline = "REMOTE_JOB" if remote else "ONSITE_JOB"
        reasons.append(f"location includes Indonesia/Jakarta ({short_location(loc)})")
    elif not remote:
        ok = False
        reasons.append(f"not remote and not in Jakarta ({loc or 'location not stated'})")
    elif OPEN_TO_ID.search(loc) or re.search(r"\bworldwide|anywhere\b", loc, re.I):
        reasons.append(f"remote, open region ({loc})")
    elif loc and (NAMED_ELSEWHERE.search(loc) or not OPEN_LOC.match(loc)):
        ok = False                                   # a named place that is not open to Indonesia (e.g. "Cyprus")
        reasons.append(f"remote but limited to {loc}")
    elif accepts == "Tidak" or ONLY_ELSEWHERE.search(p.description[:3000]):
        ok = False
        reasons.append("description limits the role to another country")
    else:
        reasons.append(f"remote, region not stated ({loc or 'no location'}): check the posting")

    usd = None
    sal = find_salary(f"{p.salary_text}\n{p.description[:4000]}")
    if sal:
        usd, how = salary_usd_month(sal, rates)
        if usd is not None and usd < min_usd:
            ok = False
            reasons.append(f"pay below target: about USD {usd:,.0f}/month ({how})")
        elif usd is not None:
            reasons.append(f"pay about USD {usd:,.0f}/month")
    return Verdict(ok, pipeline, reasons, usd)
