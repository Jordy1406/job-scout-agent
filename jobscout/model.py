"""Data contracts. `Extracted` is what the model must return (validated); `JobRow` is one tracker row."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

WorkType = Literal["Full-time", "Part-time", "Contract", "Freelance"]
LegalStatus = Literal["Employee", "Contractor", "EOR", "Belum jelas"]
YesNo = Literal["Ya", "Tidak", "Belum jelas"]
Period = Literal["hour", "day", "week", "month", "year"]


class Salary(BaseModel):
    model_config = ConfigDict(extra="forbid")
    min: float | None = Field(None, ge=0, description="lowest number stated, as written (e.g. 3 for '3 LPA')")
    max: float | None = Field(None, ge=0)
    currency: str | None = Field(None, description="ISO code: USD, IDR, INR, EUR ...")
    period: Period | None = None
    multiplier: float = Field(1, description="1, 1000 for 'k', 100000 for lakh (LPA), 1000000 for 'juta'")


class Extracted(BaseModel):
    """Fields read from the posting text by the model. Unknown = null, never guessed."""
    model_config = ConfigDict(extra="forbid")
    company: str = Field(min_length=1)
    position: str = Field(min_length=1)
    work_type: WorkType | None = None
    legal_status: LegalStatus = "Belum jelas"
    remote: bool | None = None
    accepts_indonesia: YesNo = "Belum jelas"
    timezone: str | None = Field(None, description="e.g. 'UTC+1', 'EST', 'anywhere', as stated")
    salary: Salary | None = None
    requirements: list[str] = Field(default_factory=list, description="main skills / requirements, short phrases")
    skill_match: int = Field(ge=1, le=5, description="fit with Jordy's profile")
    skill_match_reason: str = Field(min_length=10)
    odds: int = Field(ge=1, le=5, description="chance of being accepted (seniority, location, language)")
    odds_reason: str = Field(min_length=10)


TRACKER_COLUMNS = ["ID", "Tgl ditemukan", "Sumber", "Perusahaan", "Posisi", "Link", "Tipe kerja", "Status hukum",
                   "Terima kandidat ID?", "Zona waktu", "Overlap WIB (jam)", "Gaji max (USD/bln)", "Skill match (1-5)",
                   "Peluang (1-5)", "Skor (0-100)", "Prioritas", "Stage", "Next action", "Tgl next", "Catatan"]


class JobRow(BaseModel):
    """One Jobs_Remote row; the CSV uses TRACKER_COLUMNS in this order."""
    id: str
    found: str
    source: str
    company: str
    position: str
    link: str
    work_type: str | None
    legal_status: str
    accepts_indonesia: str
    timezone: str | None
    overlap_wib: float | None
    salary_usd_month: float | None
    skill_match: int
    odds: int
    score: int
    priority: str
    stage: str = "Lead"
    next_action: str = ""
    next_date: str = ""
    notes: str = ""

    def as_tracker(self) -> list:
        return [self.id, self.found, self.source, self.company, self.position, self.link, self.work_type or "",
                self.legal_status, self.accepts_indonesia, self.timezone or "",
                "" if self.overlap_wib is None else self.overlap_wib,
                "" if self.salary_usd_month is None else self.salary_usd_month, self.skill_match, self.odds,
                self.score, self.priority, self.stage, self.next_action, self.next_date, self.notes]
