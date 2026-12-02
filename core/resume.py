from __future__ import annotations

import csv
from pathlib import Path

from core.parser import canonical_url


def read_existing(path: Path) -> tuple[list[dict[str, str]], set[str]]:
    if not path.exists():
        return [], set()
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"source_url", "error"}
        if not reader.fieldnames or not required <= set(reader.fieldnames):
            raise ValueError(f"{path} must include source_url and error columns")
        rows = [dict(row) for row in reader]
    completed = {
        canonical_url(row["source_url"])
        for row in rows
        if row.get("source_url") and not row.get("error", "").strip()
    }
    return rows, completed
