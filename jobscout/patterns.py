"""Rule-based readers for facts with reliable text patterns: salary, time zone, location limits, seniority.

Added after the first live run (2026-11-14): llama3.2:3b left salary, time zone, remote and location null on all
three sample postings and rated a PhD-only senior role 5/5. Where a pattern matches, the rule wins over the model.
"""

from __future__ import annotations

import re

from jobscout.model import Salary

NUM = r"\d{1,3}(?:[.,]\d{3})+|\d+(?:[.,]\d+)?"
CUR = {"$": "USD", "usd": "USD", "us$": "USD", "rp": "IDR", "idr": "IDR", "inr": "INR", "₹": "INR", "€": "EUR",
       "eur": "EUR", "£": "GBP", "gbp": "GBP", "sgd": "SGD", "s$": "SGD", "aud": "AUD", "a$": "AUD", "cad": "CAD",
       "php": "PHP", "₱": "PHP", "myr": "MYR", "rm": "MYR"}
PERIOD = [(r"per\s*hour|/\s*h(ou)?r\b|hourly|an hour|per jam|/jam", "hour"),
          (r"per\s*day|/\s*day|daily|per hari", "day"),
          (r"per\s*week|/\s*w(ee)?k|weekly|per minggu", "week"),
          (r"per\s*month|/\s*mo(nth)?\b|monthly|a month|per bulan|/bulan|/bln|sebulan", "month"),
          (r"per\s*(year|annum)|/\s*y(ea)?r\b|annual(ly)?|a year|per tahun|\bp\.?a\.?\b|lpa|base salary", "year")]


def _num(s: str) -> float:
    if re.fullmatch(r"\d{1,3}([.,]\d{3})+", s):
        return float(re.sub(r"[.,]", "", s))
    return float(s.replace(",", "."))


def find_salary(text: str) -> Salary | None:
    t = text.lower()
    # Indian "3-5 LPA" (lakh per annum)
    m = re.search(rf"({NUM})\s*(?:-|–|to)\s*({NUM})\s*(?:lpa|lakhs?\s*(?:per annum|p\.?a\.?))", t)
    if m:
        return Salary(min=_num(m.group(1)), max=_num(m.group(2)), currency="INR", period="year", multiplier=100000)
    # Indonesian "Rp 18-20 juta / bulan"
    m = re.search(rf"(?:rp\.?|idr)\s*({NUM})\s*(?:-|–|s/d|sampai)\s*({NUM})\s*(juta|jt)", t)
    if m:
        per = next((p for pat, p in PERIOD if re.search(pat, t[m.end():m.end() + 40])), "month")
        return Salary(min=_num(m.group(1)), max=_num(m.group(2)), currency="IDR", period=per, multiplier=1_000_000)
    # generic "<cur> 2,000 - 2,800 <period>" or "$180,000 - $220,000 per year" or "$25/hr"
    cur_pat = "|".join(re.escape(c) for c in sorted(CUR, key=len, reverse=True))
    m = re.search(rf"({cur_pat})\s*({NUM})\s*(k)?(?:\s*(?:-|–|to)\s*(?:{cur_pat})?\s*({NUM})\s*(k)?)?", t)
    if not m:
        return None
    lo, hi = _num(m.group(2)), _num(m.group(4)) if m.group(4) else None
    mult = 1000 if (m.group(3) or m.group(5)) else 1
    window = t[m.end():m.end() + 40]
    per = next((p for pat, p in PERIOD if re.search(pat, window)), None)
    if per is None:   # guess by size only when the window gives nothing: large numbers are annual
        per = "year" if (hi or lo) * mult >= 20000 and CUR[m.group(1)] in ("USD", "EUR", "GBP", "AUD", "CAD", "SGD") else None
    if per is None:
        return None
    return Salary(min=lo, max=hi, currency=CUR[m.group(1)], period=per, multiplier=mult)


TZ_NAMES = {"india standard time": "UTC+5:30", "eastern time": "EST", "pacific time": "PST", "central time": "CST",
            "central european": "CET", "singapore": "UTC+8", "western indonesia": "WIB", "jakarta": "WIB",
            "apac": "UTC+8 (APAC)"}


def find_timezone(text: str) -> str | None:
    m = re.search(r"\b(?:UTC|GMT)\s*[+-−]\s*\d{1,2}(?::\d{2})?", text, re.I)
    if m:
        return m.group(0).upper().replace(" ", "")
    m = re.search(r"\b(EST|EDT|CST|CDT|PST|PDT|MST|CET|CEST|BST|IST|SGT|AEST|JST|WIB)\b", text)
    if m:
        return m.group(1)
    t = text.lower()
    for name, tz in TZ_NAMES.items():
        if name in t:
            return tz
    if re.search(r"\b(anywhere|worldwide|async)\b", t):
        return "anywhere"
    return None


ONLY_ELSEWHERE = re.compile(
    r"(remote\s+(within|in)\s+(the\s+)?(united states|us|usa|uk|canada|eu|europe|india)\s*(only)?|"
    r"\b(us|usa|uk|eu|canada)[- ]only\b|"
    r"(must be|be)\s+(legally\s+)?authori[sz]ed\s+to\s+work\s+in\s+(the\s+)?(us|united states|uk|canada|eu)|"
    r"\bno\s+visa\s+sponsorship\b.*\b(us|united states)\b)", re.I)
OPEN_TO_ID = re.compile(r"\b(worldwide|anywhere|global(ly)?|apac|asia[- ]pacific|southeast asia|asia|indonesia)\b", re.I)
REMOTE = re.compile(r"\b(remote|work from (home|anywhere)|wfh|distributed)\b", re.I)
ONSITE = re.compile(r"\b(on-?site|in-?office|hybrid)\b", re.I)


def find_location(text: str) -> tuple[bool | None, str | None]:
    """(remote, accepts_indonesia) from explicit wording; None where the text is silent."""
    remote = True if REMOTE.search(text) else (False if ONSITE.search(text) else None)
    if ONLY_ELSEWHERE.search(text):
        return remote, "Tidak"
    if OPEN_TO_ID.search(text) and remote:
        return remote, "Ya"
    return remote, None


def years_required(text: str) -> int | None:
    nums = [int(n) for n in re.findall(r"(\d{1,2})\s*\+?\s*(?:years|yrs|tahun)", text, re.I)]
    return max(nums) if nums else None


def requires_phd(text: str) -> bool:
    return bool(re.search(r"\bph\.?d\b", text, re.I)) and not re.search(r"ph\.?d\.?\s*(is\s+)?(a\s+)?(plus|nice|preferred|bonus)", text, re.I)
