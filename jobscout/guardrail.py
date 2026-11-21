"""Fact-check guardrail: a CV, resume or cover letter may only use numbers and tools that are in the master CV.

Deterministic on purpose: the check that stops a tailored CV from inventing "+40%" or "Ragas" must not itself be a
model. Three kinds of numbers are checked separately, so a real "12/12" does not let a made-up "9/12" through:
percentages, ratios (a/b) and plain numbers. Tools are checked against a vocabulary of testing and engineering tools:
naming one that is not in the master's skills is a violation.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from jobscout.master import MasterCV

MONTHS = ("January|February|March|April|May|June|July|August|September|October|November|December|"
          "Januari|Februari|Maret|Mei|Juni|Juli|Agustus|Oktober|Desember")
FULL_DATE = re.compile(rf"\b\d{{1,2}}\s+(?:{MONTHS})\s+\d{{4}}\b")      # letter dates: not claims
# a number not glued to letters, @, ^ or # (so K6, pass@1, pass^3, llama3.2 are names, not claims)
NUM = r"(?<![A-Za-z@^#\d.,])\d+(?:[.,]\d+)?"
PERCENT = re.compile(rf"({NUM})\s?%")
RATIO = re.compile(rf"({NUM})\s?/\s?(\d+)(?![\d.])")
PLAIN = re.compile(NUM)

# Tools a tailored CV might be tempted to add. Matched case-insensitively on word boundaries.
TOOL_VOCAB = [
    "Cypress", "Selenium", "Playwright", "Puppeteer", "WebdriverIO", "Appium", "Espresso", "XCUITest", "Detox",
    "Robot Framework", "Katalon", "TestCafe", "Cucumber", "SpecFlow", "TestNG", "JUnit", "pytest", "Jest", "Mocha",
    "Vitest", "Postman", "Newman", "Supertest", "REST Assured", "Karate", "SoapUI", "K6", "JMeter", "Gatling",
    "Locust", "LoadRunner", "Ragas", "DeepEval", "promptfoo", "LangSmith", "Langfuse", "TruLens", "Giskard",
    "Arize", "Ollama", "LangChain", "LlamaIndex", "n8n", "Zapier", "Kubernetes", "Terraform", "Ansible", "AWS",
    "GCP", "Azure", "Docker", "Jenkins", "GitHub Actions", "GitLab CI", "CircleCI", "Allure", "TestRail", "Xray",
    "JIRA", "FastAPI", "Django", "Flask", "Streamlit", "SQLite", "PostgreSQL", "MongoDB", "Kafka", "Python",
    "TypeScript", "JavaScript", "Java", "Kotlin", "Swift", "C#", "Golang", "Rust", "Ruby", "PHP", "Scala",
    "SQL", "ISTQB", "Gemini", "OpenAI", "GPT-4",
]


def _norm(n: str) -> str:
    n = n.replace(",", ".")
    return n.rstrip("0").rstrip(".") if "." in n else n


@dataclass
class Allowed:
    percents: set[str] = field(default_factory=set)
    ratios: set[str] = field(default_factory=set)
    plain: set[str] = field(default_factory=set)
    tools: set[str] = field(default_factory=set)


def allowed_from(master: MasterCV) -> Allowed:
    text = master.text()
    a = Allowed()
    a.percents = {_norm(m) for m in PERCENT.findall(text)}
    for item in [f for j in master.experience for f in j.facts] + list(master.portfolio):
        for n in item.numbers:
            n = n.strip()
            if n.endswith("%"):
                a.percents.add(_norm(n[:-1]))
            elif "/" in n:
                x, y = (s.strip() for s in n.split("/", 1))
                a.ratios.add(f"{_norm(x)}/{_norm(y)}")
    a.ratios |= {f"{_norm(x)}/{_norm(y)}" for x, y in RATIO.findall(text)}
    a.plain = {_norm(m) for m in PLAIN.findall(text)}
    a.plain |= {_norm(n) for n in master.allowed_wording_numbers.get("numbers", [])}
    skills = " | ".join(master.all_skills()).lower()
    a.tools = {t.lower() for t in TOOL_VOCAB if _has_tool(skills, t)}
    return a


def _has_tool(text: str, tool: str) -> bool:
    return re.search(rf"(?<![\w#]){re.escape(tool.lower())}(?![\w#])", text) is not None


@dataclass
class Violation:
    kind: str          # percent | ratio | number | tool
    value: str
    context: str


def check(text: str, allowed: Allowed) -> list[Violation]:
    text = FULL_DATE.sub(" ", " ".join(text.split()))
    out: list[Violation] = []

    def ctx(m: re.Match) -> str:
        return text[max(0, m.start() - 40): m.end() + 40]

    used = []                                            # spans already judged as % or ratio
    for m in PERCENT.finditer(text):
        used.append(m.span())
        if _norm(m.group(1)) not in allowed.percents:
            out.append(Violation("percent", m.group(0), ctx(m)))
    for m in RATIO.finditer(text):
        used.append(m.span())
        if f"{_norm(m.group(1))}/{_norm(m.group(2))}" not in allowed.ratios:
            out.append(Violation("ratio", m.group(0), ctx(m)))
    for m in PLAIN.finditer(text):
        if any(s <= m.start() < e for s, e in used):
            continue
        if _norm(m.group(0)) not in allowed.plain:
            out.append(Violation("number", m.group(0), ctx(m)))
    low = text.lower()
    for tool in TOOL_VOCAB:
        if _has_tool(low, tool) and tool.lower() not in allowed.tools:
            m = re.search(re.escape(tool), text, re.I)
            out.append(Violation("tool", tool, text[max(0, m.start() - 40): m.end() + 40]))
    return out
