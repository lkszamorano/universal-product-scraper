from __future__ import annotations

import hashlib
import json
from pathlib import PurePosixPath
from urllib.parse import urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup

from core.models import ExtractionResult, ProductRecord, SiteConfig


class ParseContractError(ValueError):
    pass


def canonical_url(url: str) -> str:
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError as exc:
        raise ParseContractError(f"Invalid URL: {exc}") from exc
    if (
        parts.scheme.lower() != "https"
        or not parts.hostname
        or parts.username
        or parts.password
    ):
        raise ParseContractError("Only credential-free HTTPS URLs are accepted")
    host = parts.hostname.lower()
    if ":" in host:
        host = f"[{host}]"
    netloc = host if port in (None, 443) else f"{host}:{port}"
    return urlunsplit(("https", netloc, parts.path or "/", parts.query, ""))


def product_id(url: str) -> str:
    return hashlib.sha256(canonical_url(url).encode("utf-8")).hexdigest()[:16]


def image_filename(url: str, index: int) -> str:
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]
    suffix = PurePosixPath(urlsplit(url).path).suffix.lower()
    if suffix not in {".jpg", ".jpeg", ".png", ".webp", ".avif", ".gif"}:
        suffix = ".bin"
    return f"{index:03d}_{digest}{suffix}"


def _jsonld_documents(soup: BeautifulSoup) -> list[object]:
    documents: list[object] = []
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            documents.append(json.loads(script.string or script.get_text()))
        except json.JSONDecodeError as exc:
            raise ParseContractError(f"Invalid JSON-LD: {exc}") from exc
    return documents


def _products(value: object) -> list[dict[str, object]]:
    found: list[dict[str, object]] = []
    if isinstance(value, list):
        for item in value:
            found.extend(_products(item))
    elif isinstance(value, dict):
        kinds = value.get("@type", [])
        if isinstance(kinds, str):
            kinds = [kinds]
        if isinstance(kinds, list) and "Product" in kinds:
            found.append(value)
        for key, item in value.items():
            if key in {"@graph", "mainEntity"}:
                found.extend(_products(item))
    return found


def _path(value: object, path: str) -> object:
    current = value
    for part in path.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return None
    return current


def _text(value: object) -> str:
    if isinstance(value, dict):
        value = value.get("name", value.get("price", ""))
    if isinstance(value, (str, int, float)):
        return str(value).strip()
    return ""


def _texts(value: object) -> list[str]:
    if isinstance(value, list):
        return [text for item in value for text in _texts(item)]
    text = _text(value)
    return [text] if text else []


def _image_values(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [url for item in value for url in _image_values(item)]
    if isinstance(value, dict):
        candidate = value.get("contentUrl", value.get("url"))
        return _image_values(candidate)
    return []


def _image_url(base_url: str, value: str, domains: tuple[str, ...]) -> str:
    absolute = urljoin(base_url, value.strip())
    normalized = canonical_url(absolute)
    host = urlsplit(normalized).hostname or ""
    if not any(host == domain or host.endswith(f".{domain}") for domain in domains):
        raise ParseContractError(f"Image host {host} is not allowed by config")
    return normalized


def extract_product(
    html: str, source_url: str, config: SiteConfig, collected_at: str
) -> ExtractionResult:
    source_url = canonical_url(source_url)
    host = urlsplit(source_url).hostname or ""
    if not any(
        host == domain or host.endswith(f".{domain}") for domain in config.domains
    ):
        raise ParseContractError(
            f"URL host {host} is not allowed by config {config.name}"
        )
    soup = BeautifulSoup(html, "html.parser")
    needs_jsonld = any(method == "jsonld" for _, method, _ in config.fields) or bool(
        config.images_jsonld
    )
    docs = _jsonld_documents(soup) if needs_jsonld else []
    products = [item for doc in docs for item in _products(doc)]
    if needs_jsonld and len(products) != 1:
        raise ParseContractError(f"Expected one JSON-LD Product, found {len(products)}")
    json_product = products[0] if products else {}

    values: dict[str, str] = {}
    colors: list[str] = []
    for field, method, selector in config.fields:
        if method == "css":
            elements = soup.select(selector)
            if field == "color_names":
                colors.extend(
                    text
                    for element in elements
                    if (text := element.get_text(" ", strip=True))
                )
                value = ""
            else:
                value = elements[0].get_text(" ", strip=True) if elements else ""
        else:
            found = _path(json_product, selector)
            if field == "color_names":
                colors.extend(_texts(found))
                value = ""
            else:
                value = _text(found)
        values[field] = value
    if not values.get("product_name"):
        raise ParseContractError("Product name was not found")

    groups: dict[str, tuple[tuple[str, str], ...]] = {"specs": (), "options": ()}
    for group, row_selector, key_selector, value_selector in config.groups:
        pairs: list[tuple[str, str]] = []
        for row in soup.select(row_selector):
            key = row.select_one(key_selector)
            value_element = row.select_one(value_selector)
            if key and value_element:
                label, content = (
                    key.get_text(" ", strip=True),
                    value_element.get_text(" ", strip=True),
                )
                if label:
                    pairs.append((label, content))
        groups[group] = tuple(pairs)

    image_candidates: list[str] = []
    if config.images_css:
        for element in soup.select(config.images_css):
            raw = element.get(config.image_attribute)
            if isinstance(raw, str) and raw.strip():
                image_candidates.append(raw)
    if config.images_jsonld:
        image_candidates.extend(
            _image_values(_path(json_product, config.images_jsonld))
        )
    images: list[str] = []
    for candidate in image_candidates:
        normalized = _image_url(source_url, candidate, config.domains)
        if normalized not in images:
            images.append(normalized)
    color_names = tuple(
        dict.fromkeys(color.strip() for color in colors if color.strip())
    )
    method = (
        "yaml_css+jsonld"
        if config.images_jsonld or any(item[1] == "jsonld" for item in config.fields)
        else "yaml_css"
    )
    record = ProductRecord(
        source_url,
        config.name,
        values["product_name"],
        values.get("brand", ""),
        values.get("model", ""),
        values.get("displayed_price", ""),
        groups["specs"],
        groups["options"],
        color_names,
        tuple(images),
        (),
        collected_at,
        method,
        "",
    )
    return ExtractionResult(record, product_id(source_url))
