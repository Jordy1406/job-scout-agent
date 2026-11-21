"""Master CV: the single source of truth for every claim in Jordy's application documents (Job Hunter Lite, phase 1).

The real file (portfolio_base/master_cv.local.json) is git-ignored: it holds contact details and employer specifics.
portfolio_base/master_cv.example.json is a fictional file with the same shape, used by the tests.
"""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / "portfolio_base" / "master_cv.local.json"
EXAMPLE = ROOT / "portfolio_base" / "master_cv.example.json"


class Evidence(BaseModel):
    file: str                       # path relative to the folder that holds the portfolio repos
    quote: str                      # exact text that must still be in that file


class Fact(BaseModel):
    claim: str
    numbers: list[str] = Field(default_factory=list)
    source: str


class Job(BaseModel):
    company: str
    role: str
    start: str
    end: str
    facts: list[Fact]


class PortfolioItem(BaseModel):
    id: str
    title: str
    category: str
    summary: str
    numbers: list[str] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)


class Education(BaseModel):
    degree: str
    school: str
    years: str


class Profile(BaseModel):
    name: str
    location: str
    contact: dict[str, str]
    years_experience: str
    companies: int
    availability: str
    languages: list[str]


class MasterCV(BaseModel):
    version: str
    profile: Profile
    experience: list[Job]
    portfolio: list[PortfolioItem]
    skills: dict[str, list[str]]
    education: list[Education]
    allowed_wording_numbers: dict = Field(default_factory=dict)

    def all_skills(self) -> set[str]:
        return {s for group in self.skills.values() for s in group}

    def text(self) -> str:
        """Every string in the master, for deriving the numbers a document may use."""
        return json.dumps(self.model_dump(), ensure_ascii=False)


def load(path: Path | None = None) -> MasterCV:
    path = path or (LOCAL if LOCAL.exists() else EXAMPLE)
    return MasterCV.model_validate_json(path.read_text(encoding="utf-8"))


def verify_evidence(master: MasterCV, repos_root: Path) -> list[dict]:
    """Check that every evidence quote is still in its file; a missing quote means the CV claim may be stale."""
    out = []
    for item in master.portfolio:
        for ev in item.evidence:
            path = repos_root / ev.file
            if not path.exists():
                status = "missing file"
            else:
                status = "ok" if ev.quote in path.read_text(encoding="utf-8", errors="replace") else "quote not found"
            out.append({"item": item.id, "file": ev.file, "quote": ev.quote, "status": status})
    return out
