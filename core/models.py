from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SiteConfig:
    name: str
    domains: tuple[str, ...]
    fields: tuple[tuple[str, str, str], ...]
    groups: tuple[tuple[str, str, str, str], ...]
    images_css: str
    image_attribute: str
    images_jsonld: str
    user_agent: str


@dataclass(frozen=True)
class ProductRecord:
    source_url: str
    site: str
    product_name: str
    brand: str
    model: str
    displayed_price: str
    specs: tuple[tuple[str, str], ...]
    options: tuple[tuple[str, str], ...]
    color_names: tuple[str, ...]
    image_urls: tuple[str, ...]
    local_image_paths: tuple[str, ...]
    collected_at: str
    extraction_method: str
    error: str


@dataclass(frozen=True)
class ExtractionResult:
    product: ProductRecord
    product_id: str
