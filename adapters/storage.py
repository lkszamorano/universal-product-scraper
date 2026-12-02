from __future__ import annotations

import csv
import json
import os
from collections.abc import Iterable
from pathlib import Path

from core.models import ProductRecord

FIELDS = tuple(ProductRecord.__dataclass_fields__)


def read_urls(path: Path) -> list[str]:
    if path.suffix.lower() == ".txt":
        urls = [
            line.strip() for line in path.read_text(encoding="utf-8-sig").splitlines()
        ]
    elif path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            if not reader.fieldnames or "url" not in reader.fieldnames:
                raise ValueError("Input CSV must contain a url column")
            urls = [(row.get("url") or "").strip() for row in reader]
    else:
        raise ValueError("Input must be a .txt or .csv file")
    return list(dict.fromkeys(url for url in urls if url))


def record_row(record: ProductRecord) -> dict[str, str]:
    row = {field: str(getattr(record, field)) for field in FIELDS}
    for field in ("specs", "options"):
        row[field] = json.dumps(dict(getattr(record, field)), ensure_ascii=False)
    for field in ("color_names", "image_urls", "local_image_paths"):
        row[field] = json.dumps(getattr(record, field), ensure_ascii=False)
    return row


def write_products(path: Path, rows: Iterable[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=FIELDS, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        os.replace(temporary, path)
    except OSError:
        if temporary.exists():
            temporary.unlink()
        raise


def save_images(
    root: Path, product_id: str, image_data: tuple[tuple[str, bytes], ...]
) -> tuple[str, ...]:
    folder = root / product_id
    folder.mkdir(parents=True, exist_ok=True)
    paths: list[str] = []
    for filename, content in image_data:
        target = folder / filename
        target.write_bytes(content)
        paths.append(str(target))
    return tuple(paths)
