"""Read one posting with the local model: structured output constrained by the Pydantic schema, one repair retry."""

from __future__ import annotations

import json
import os

import httpx
import yaml
from pydantic import ValidationError

from jobscout.model import Extracted

OLLAMA = os.getenv("OLLAMA_HOST", "http://localhost:11434")
MODEL = os.getenv("JOBSCOUT_MODEL", "llama3.2:3b")

SYSTEM = """You read one job posting and return JSON that matches the schema. Rules:
- Copy facts from the posting only. If a field is not stated, use null or "Belum jelas". Never guess salary numbers.
- salary: numbers exactly as written, with currency and period; multiplier 1000 for "k", 100000 for lakh/LPA,
  1000000 for "juta". The salary period for "LPA"/"per annum" is "year".
- accepts_indonesia: "Ya" if the posting says remote worldwide/anywhere, APAC, Asia or Indonesia; "Tidak" if it
  restricts to other countries or requires work authorisation elsewhere; otherwise "Belum jelas".
- skill_match 1-5: how well the CANDIDATE PROFILE fits the posting's requirements (5 = nearly all core
  requirements are covered by the profile's strong or AI-quality skills). Give the reason in one or two sentences
  naming the matching and missing requirements.
- odds 1-5: chance this candidate is accepted, considering seniority asked vs 5 years of QA experience,
  location limits and language. Give the reason.

CANDIDATE PROFILE:
{profile}"""


class ExtractionError(Exception):
    pass


def model_schema() -> dict:
    """The Pydantic schema with EVERY field required: with defaults allowed, llama3.2:3b left the factual fields
    null on all samples (first live run, 2026-11-14). Null is still allowed where the type permits it."""
    schema = Extracted.model_json_schema()
    schema["required"] = list(schema["properties"])
    for sub in schema.get("$defs", {}).values():
        if "properties" in sub:
            sub["required"] = list(sub["properties"])
    return schema


def load_profile(path) -> str:
    return yaml.safe_dump(yaml.safe_load(open(path, encoding="utf-8")), allow_unicode=True, sort_keys=False)


def extract(text: str, profile: str, client: httpx.Client | None = None) -> tuple[Extracted, dict]:
    """Return the validated extraction and a trace (attempts, raw outputs) for the log."""
    client = client or httpx.Client(timeout=300)
    messages = [{"role": "system", "content": SYSTEM.format(profile=profile)},
                {"role": "user", "content": f"JOB POSTING:\n{text[:12000]}"}]
    trace = {"model": MODEL, "attempts": []}
    for attempt in (1, 2):
        r = client.post(f"{OLLAMA}/api/chat", json={"model": MODEL, "messages": messages, "stream": False,
                                                    "format": model_schema(),
                                                    "options": {"temperature": 0}})
        r.raise_for_status()
        raw = r.json()["message"]["content"]
        trace["attempts"].append(raw[:4000])
        try:
            return Extracted.model_validate(json.loads(raw)), trace
        except (json.JSONDecodeError, ValidationError) as exc:
            if attempt == 2:
                raise ExtractionError(f"invalid output after 2 attempts: {exc}") from exc
            messages += [{"role": "assistant", "content": raw},
                         {"role": "user", "content": f"That JSON is invalid: {str(exc)[:800]}. Return corrected JSON only."}]
    raise AssertionError("unreachable")
