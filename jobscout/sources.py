"""Job sources with public, documented APIs or feeds (Job Hunter Lite, phase 2). No login walls, no scraping of sites
that forbid it, one request per source per scan (a few for paged feeds).

Terms we follow, as each API states them (checked 2026-11-21):
- RemoteOK, Remotive, Jobicy: credit the source and keep the original job URL. Every report line names the source and
  links the original posting; nothing is republished.
- WeWorkRemotely: public RSS feed; robots.txt allows it.
- Himalayas: public JSON API, cursor pagination.
- Greenhouse, Lever, Ashby: the public job-board APIs that companies publish for their own careers pages; only boards
  listed in sources.yaml are read.

Parsers are separate from HTTP so they can be tested offline with stored samples.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timezone

import httpx

from jobscout.fetch import html_to_text

UA = {"User-Agent": "job-scout-agent/0.2 (personal job search; low volume)"}


@dataclass
class Posting:
    source: str                 # display name, used for attribution
    source_id: str
    title: str
    company: str
    url: str                    # original posting URL (applications always go there)
    location: str = ""
    remote: bool | None = None
    salary_text: str = ""
    published: str = ""         # ISO date when known
    description: str = ""
    tags: list[str] = field(default_factory=list)
    ats: bool = False           # from a company's own job board (may be on-site)


def _iso(ts) -> str:
    if ts in (None, ""):
        return ""
    if isinstance(ts, (int, float)):
        return datetime.fromtimestamp(ts / (1000 if ts > 1e11 else 1), tz=timezone.utc).date().isoformat()
    return str(ts)[:10]


def _money(lo, hi, cur="USD", period="year") -> str:
    if not lo and not hi:
        return ""
    rng = f"{lo:,.0f}" if lo and not hi else (f"{hi:,.0f}" if hi and not lo else f"{lo:,.0f} - {hi:,.0f}")
    return f"{cur} {rng} per {period}"


# --- parsers (pure) ---------------------------------------------------------------------------------------------------

def parse_remoteok(data: list) -> list[Posting]:
    out = []
    for j in data:
        if not isinstance(j, dict) or "id" not in j:       # first element is the legal notice
            continue
        out.append(Posting("Remote OK", str(j["id"]), j.get("position", ""), j.get("company", ""),
                           j.get("url") or f"https://remoteok.com/remote-jobs/{j['id']}", j.get("location", ""),
                           True, _money(j.get("salary_min"), j.get("salary_max")), _iso(j.get("date")),
                           html_to_text(j.get("description", "")), list(j.get("tags") or [])))
    return out


def parse_remotive(data: dict) -> list[Posting]:
    return [Posting("Remotive", str(j["id"]), j.get("title", ""), j.get("company_name", ""), j.get("url", ""),
                    j.get("candidate_required_location", ""), True, j.get("salary", ""),
                    _iso(j.get("publication_date")), html_to_text(j.get("description", "")), list(j.get("tags") or []))
            for j in data.get("jobs", [])]


def parse_jobicy(data: dict) -> list[Posting]:
    out = []
    for j in data.get("jobs", []):
        sal = _money(j.get("salaryMin") or j.get("annualSalaryMin"), j.get("salaryMax") or j.get("annualSalaryMax"),
                     j.get("salaryCurrency") or "USD", j.get("salaryPeriod") or "year")
        out.append(Posting("Jobicy", str(j["id"]), j.get("jobTitle", ""), j.get("companyName", ""), j.get("url", ""),
                           j.get("jobGeo", ""), True, sal, _iso(j.get("pubDate")),
                           html_to_text(j.get("jobDescription") or j.get("jobExcerpt") or ""),
                           list(j.get("jobIndustry") or [])))
    return out


def parse_wwr(xml_text: str) -> list[Posting]:
    out = []
    for item in ET.fromstring(xml_text).iter("item"):
        title = (item.findtext("title") or "").strip()
        company, _, role = title.partition(":")         # "Company: Role"
        if not role:
            company, role = "", title
        link = (item.findtext("link") or "").strip()
        out.append(Posting("We Work Remotely", link.rsplit("/", 1)[-1], role.strip(), company.strip(), link,
                           (item.findtext("region") or "").strip(), True, "", _iso(item.findtext("pubDate") and
                           datetime.strptime(item.findtext("pubDate")[:25], "%a, %d %b %Y %H:%M:%S").isoformat()),
                           html_to_text(item.findtext("description") or ""), [(item.findtext("category") or "").strip()]))
    return out


def parse_himalayas(data: dict) -> list[Posting]:
    out = []
    for j in data.get("jobs", []):
        loc = ", ".join(j.get("locationRestrictions") or []) or "Worldwide"
        url = j.get("applicationLink") or j.get("guid") or ""
        out.append(Posting("Himalayas", str(j.get("guid") or url), j.get("title", ""), j.get("companyName", ""), url,
                           loc, True, _money(j.get("minSalary"), j.get("maxSalary"), j.get("currency") or "USD",
                                             (j.get("salaryPeriod") or "year").lower()),
                           _iso(j.get("pubDate")), html_to_text(j.get("description") or j.get("excerpt") or ""),
                           list(j.get("categories") or [])))
    return out


def parse_greenhouse(data: dict, board: str) -> list[Posting]:
    return [Posting(f"Greenhouse ({board})", str(j["id"]), j.get("title", ""), j.get("company_name") or board,
                    j.get("absolute_url", ""), (j.get("location") or {}).get("name", ""),
                    None, "", _iso(j.get("first_published") or j.get("updated_at")),
                    html_to_text(j.get("content", "")), [], ats=True)
            for j in data.get("jobs", [])]


def parse_lever(data: list, company: str) -> list[Posting]:
    if not isinstance(data, list):              # an unknown board answers {"ok": false, "error": "Document not found"}
        raise ValueError(f"Lever board '{company}' not found: {data.get('error', data) if isinstance(data, dict) else data}")
    out = []
    for j in data:
        cats = j.get("categories") or {}
        sr = j.get("salaryRange") or {}
        out.append(Posting(f"Lever ({company})", j["id"], j.get("text", ""), company, j.get("hostedUrl", ""),
                           cats.get("location", ""), (j.get("workplaceType") == "remote") or None,
                           _money(sr.get("min"), sr.get("max"), sr.get("currency") or "USD",
                                  (sr.get("interval") or "per-year").replace("per-", "")),
                           _iso(j.get("createdAt")), j.get("descriptionPlain", ""), [], ats=True))
    return out


def parse_ashby(data: dict, board: str) -> list[Posting]:
    return [Posting(f"Ashby ({board})", j["id"], j.get("title", ""), board, j.get("jobUrl", ""), j.get("location", ""),
                    bool(j.get("isRemote")) or None, (j.get("compensation") or {}).get("compensationTierSummary", "")
                    if isinstance(j.get("compensation"), dict) else "", _iso(j.get("publishedAt")),
                    j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml", "")), [], ats=True)
            for j in data.get("jobs", []) if j.get("isListed", True)]


# --- fetchers ---------------------------------------------------------------------------------------------------------

def fetch(name: str, cfg: dict, http: httpx.Client) -> list[Posting]:
    if name == "remoteok":
        return parse_remoteok(http.get("https://remoteok.com/api").json())
    if name == "remotive":
        return parse_remotive(http.get("https://remotive.com/api/remote-jobs",
                                       params={"category": cfg.get("category", "qa")}).json())
    if name == "jobicy":
        # 2026-11-28: the API ignores `tag` but honours `geo`, so the default asks for roles open to APAC/anywhere
        queries = cfg.get("queries") or [{"tag": t} for t in cfg.get("tags", [])] or [{"geo": "apac"}, {"geo": "anywhere"}]
        out = []
        for q in queries:
            out += parse_jobicy(http.get("https://jobicy.com/api/v2/remote-jobs",
                                         params={"count": cfg.get("count", 50), **q}).json())
        return out
    if name == "weworkremotely":
        return parse_wwr(http.get("https://weworkremotely.com/remote-jobs.rss").text)
    if name == "himalayas":
        out, cursor = [], None
        for _ in range(cfg.get("pages", 3)):
            params = {"limit": 20} | ({"cursor": cursor} if cursor else {})
            data = http.get("https://himalayas.app/jobs/api", params=params).json()
            out += parse_himalayas(data)
            cursor = data.get("nextCursor")
            if not cursor:
                break
        return out
    if name == "greenhouse":
        return [p for b in cfg.get("boards", []) for p in parse_greenhouse(
            http.get(f"https://boards-api.greenhouse.io/v1/boards/{b}/jobs", params={"content": "true"}).json(), b)]
    if name == "lever":
        return [p for b in cfg.get("boards", []) for p in parse_lever(
            http.get(f"https://api.lever.co/v0/postings/{b}", params={"mode": "json"}).json(), b)]
    if name == "ashby":
        return [p for b in cfg.get("boards", []) for p in parse_ashby(
            http.get(f"https://api.ashbyhq.com/posting-api/job-board/{b}",
                     params={"includeCompensation": "true"}).json(), b)]
    raise ValueError(f"unknown source {name}")


def short_location(loc: str, limit: int = 80) -> str:
    """A long list of countries becomes 'N countries incl. Indonesia' (2026-11-30: a 116-country list flooded a card)."""
    if len(loc) <= limit:
        return loc
    parts = [p.strip() for p in loc.split(",") if p.strip()]
    has_id = any(p.lower() == "indonesia" for p in parts)
    return f"{len(parts)} countries" + (" incl. Indonesia" if has_id else " (Indonesia not listed)")


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60]
