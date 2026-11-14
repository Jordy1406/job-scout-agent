"""Read the career tracker: score weights from Settings and existing links for duplicate detection (read-only)."""

from __future__ import annotations

import re
from pathlib import Path

import openpyxl

from jobscout.rules import Weights


def normalize_link(url: str) -> str:
    """Compare links without scheme, 'www.', trailing slash, fragment or tracking parameters."""
    u = url.strip().lower()
    u = re.sub(r"^https?://", "", u)
    u = re.sub(r"^www\.", "", u)
    u = u.split("#")[0]
    u = re.sub(r"[?&](utm_[^=&]+|ref|source|gh_src)=[^&]*", "", u)
    return u.rstrip("/?&")


class Tracker:
    def __init__(self, path: Path):
        wb = openpyxl.load_workbook(path, read_only=True, data_only=False)
        s = wb["Settings"]
        self.weights = Weights(skill=s["B2"].value, pay=s["B3"].value, overlap=s["B4"].value, odds=s["B5"].value,
                               target_pay=s["B6"].value, overlap_ideal=s["B7"].value, cut_a=s["B8"].value,
                               cut_b=s["B9"].value)
        js = wb["Jobs_Remote"]
        header = [c.value for c in next(js.iter_rows(min_row=1, max_row=1))]
        i_id, i_link = header.index("ID"), header.index("Link")
        self.ids, self.links = [], {}
        for row in js.iter_rows(min_row=2, values_only=True):
            if row[i_id]:
                self.ids.append(str(row[i_id]))
                if row[i_link]:
                    self.links[normalize_link(str(row[i_link]))] = str(row[i_id])
        wb.close()

    def next_id(self, offset: int = 0) -> str:
        nums = [int(i[1:]) for i in self.ids if re.fullmatch(r"J\d+", i)]
        return f"J{(max(nums) if nums else 0) + 1 + offset:03d}"

    def duplicate_of(self, link: str) -> str | None:
        return self.links.get(normalize_link(link)) if link else None
