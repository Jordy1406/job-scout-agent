"""Deterministic parts: salary to USD/month, WIB overlap, tracker score, evidence check of extracted numbers."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from jobscout.model import Salary

# --- salary --------------------------------------------------------------------------------------------------------

def salary_usd_month(s: Salary | None, rates: dict) -> tuple[float | None, str]:
    """Upper end of the stated range in USD per month (the tracker column is 'Gaji max'), plus how it was computed."""
    if s is None or (s.max is None and s.min is None) or not s.currency or not s.period:
        return None, "salary not stated or incomplete"
    cur = s.currency.upper()
    if cur not in rates["per_usd"]:
        return None, f"unknown currency {cur}"
    top = (s.max if s.max is not None else s.min) * s.multiplier
    usd = top / rates["per_usd"][cur] * rates["per_month"][s.period]
    return round(usd), f"{top:,.0f} {cur}/{s.period} ÷ {rates['per_usd'][cur]} × {rates['per_month'][s.period]}"


# --- time zones ----------------------------------------------------------------------------------------------------

ABBR = {"UTC": 0, "GMT": 0, "WIB": 7, "WITA": 8, "WIT": 9, "SGT": 8, "IST": 5.5, "CET": 1, "CEST": 2, "BST": 1,
        "EET": 2, "EST": -5, "EDT": -4, "CST": -6, "CDT": -5, "MST": -7, "PST": -8, "PDT": -7, "AEST": 10, "JST": 9}
ANYWHERE = re.compile(r"\b(anywhere|async|asynchronous|global|worldwide|flexible hours)\b", re.I)


def tz_offset(tz: str | None) -> float | None:
    """'UTC+5:30' -> 5.5, 'EST' -> -5, 'GMT-3' -> -3; None when unknown or 'anywhere'."""
    if not tz:
        return None
    m = re.search(r"\b(UTC|GMT)\s*([+-−])\s*(\d{1,2})(?::(\d{2}))?", tz, re.I)
    if m:
        sign = -1 if m.group(2) in "-−" else 1
        return sign * (int(m.group(3)) + int(m.group(4) or 0) / 60)
    for abbr, off in ABBR.items():
        if re.search(rf"\b{abbr}\b", tz):
            return off
    return None


def overlap_with_wib(tz: str | None, workday_hours: float = 8) -> tuple[float | None, str]:
    """Hours a 09:00-17:00 day in the posting's zone overlaps 09:00-17:00 WIB."""
    if tz and ANYWHERE.search(tz):
        return workday_hours, "async / anywhere: full overlap assumed"
    off = tz_offset(tz)
    if off is None:
        return None, "time zone not stated"
    return max(0.0, workday_hours - abs(7 - off)), f"{tz} is {7 - off:+g} h from WIB"


# --- score (same formula as the tracker's Jobs_Remote!O and P columns) --------------------------------------------

def excel_round(x: float) -> int:
    """Excel ROUND(x, 0) rounds halves away from zero; Python's round() rounds halves to even (62.5 -> 62)."""
    return int(math.floor(x + 0.5 + 1e-9)) if x >= 0 else -int(math.floor(-x + 0.5 + 1e-9))


@dataclass(frozen=True)
class Weights:
    skill: float = 0.40
    pay: float = 0.25
    overlap: float = 0.15
    odds: float = 0.20
    target_pay: float = 1000
    overlap_ideal: float = 4
    cut_a: float = 75
    cut_b: float = 55


def score(skill_match: int, salary_usd: float | None, overlap: float | None, odds: int, accepts_id: str,
          w: Weights) -> tuple[int, str]:
    """Tracker: IF(accepts ID = "Tidak", 0, ROUND(100*(w_s*M/5 + w_p*MIN(1,L/target) + w_o*MIN(1,K/ideal) + w_odds*N/5)))."""
    if accepts_id == "Tidak":
        s = 0
    else:
        raw = 100 * (w.skill * skill_match / 5 + w.pay * min(1, (salary_usd or 0) / w.target_pay)
                     + w.overlap * min(1, (overlap or 0) / w.overlap_ideal) + w.odds * odds / 5)
        s = excel_round(raw)
    return s, ("A" if s >= w.cut_a else "B" if s >= w.cut_b else "C")


# --- evidence ------------------------------------------------------------------------------------------------------

def numbers_in(text: str) -> set[float]:
    out = set()
    for m in re.findall(r"\d[\d.,]*", text):
        digits = m.replace(",", "").replace(".", "") if re.fullmatch(r"\d{1,3}([.,]\d{3})+", m) else m.replace(",", ".")
        try:
            out.add(float(digits))
        except ValueError:
            pass
    return out


def salary_supported(s: Salary | None, text: str) -> bool:
    """Every salary number the model returned must appear in the posting (guards against invented pay)."""
    if s is None:
        return True
    found = numbers_in(text)
    return all(v is None or v in found or round(v) in found for v in (s.min, s.max))
