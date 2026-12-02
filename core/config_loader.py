from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from core.models import SiteConfig


class ConfigError(ValueError):
    pass


class _UniqueKeyLoader(yaml.SafeLoader):
    pass


def _mapping(
    loader: _UniqueKeyLoader, node: yaml.MappingNode, deep: bool = False
) -> dict[Any, Any]:
    result: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)  # type: ignore[no-untyped-call]
        if key in result:
            raise ConfigError(f"Duplicate YAML key: {key}")
        result[key] = loader.construct_object(value_node, deep=deep)  # type: ignore[no-untyped-call]
    return result


_UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping
)


def _mapping_value(value: object, label: str, keys: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) - keys:
        raise ConfigError(f"{label} must be a mapping with keys from {sorted(keys)}")
    return value


def load_config(path: Path) -> SiteConfig:
    try:
        loader = _UniqueKeyLoader(path.read_text(encoding="utf-8"))
        try:
            data = loader.get_single_data()
        finally:
            loader.dispose()  # type: ignore[no-untyped-call]
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"Cannot read config {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path} must contain a YAML mapping")
    allowed = {"name", "domains", "fields", "groups", "images", "user_agent"}
    if set(data) - allowed or not {"name", "domains", "fields", "images"} <= set(data):
        raise ConfigError(f"{path} has missing or unknown top-level keys")
    name, domains = data["name"], data["domains"]
    if not isinstance(name, str) or not name.strip():
        raise ConfigError("name must be a non-empty string")
    if (
        not isinstance(domains, list)
        or not domains
        or any(
            not isinstance(host, str) or not host.strip() or "/" in host
            for host in domains
        )
    ):
        raise ConfigError("domains must be a non-empty list of hostnames")

    fields_data = data["fields"]
    if not isinstance(fields_data, dict) or "product_name" not in fields_data:
        raise ConfigError("fields must define product_name")
    valid_fields = {"product_name", "brand", "model", "displayed_price", "color_names"}
    fields: list[tuple[str, str, str]] = []
    for field, raw_selector in fields_data.items():
        if field not in valid_fields:
            raise ConfigError(f"Unsupported field: {field}")
        selector = _mapping_value(raw_selector, f"fields.{field}", {"css", "jsonld"})
        if len(selector) != 1:
            raise ConfigError(
                f"fields.{field} must define exactly one of css or jsonld"
            )
        method, value = next(iter(selector.items()))
        if not isinstance(value, str) or not value.strip():
            raise ConfigError(f"fields.{field}.{method} must be a non-empty string")
        fields.append((field, method, value))

    groups_data = data.get("groups", {})
    if not isinstance(groups_data, dict) or set(groups_data) - {"specs", "options"}:
        raise ConfigError("groups may contain only specs and options")
    groups: list[tuple[str, str, str, str]] = []
    for group, raw_group in groups_data.items():
        values = _mapping_value(raw_group, f"groups.{group}", {"row", "key", "value"})
        if set(values) != {"row", "key", "value"} or any(
            not isinstance(item, str) or not item.strip() for item in values.values()
        ):
            raise ConfigError(
                f"groups.{group} requires non-empty row, key, and value selectors"
            )
        groups.append((group, values["row"], values["key"], values["value"]))

    images = _mapping_value(data["images"], "images", {"css", "attribute", "jsonld"})
    css, jsonld = images.get("css", ""), images.get("jsonld", "")
    attribute = images.get("attribute", "src")
    if not (isinstance(css, str) and isinstance(jsonld, str) and (css or jsonld)):
        raise ConfigError("images requires a css or jsonld selector")
    if not isinstance(attribute, str) or not attribute:
        raise ConfigError("images.attribute must be a non-empty string")
    user_agent = data.get("user_agent", "UniversalProductScraper/1.0")
    if not isinstance(user_agent, str) or not user_agent.strip():
        raise ConfigError("user_agent must be a non-empty string")
    return SiteConfig(
        name.strip(),
        tuple(host.lower().strip().rstrip(".") for host in domains),
        tuple(fields),
        tuple(groups),
        css,
        attribute,
        jsonld,
        user_agent,
    )


def load_configs(directory: Path) -> tuple[SiteConfig, ...]:
    if not directory.is_dir():
        raise ConfigError(f"Config directory does not exist: {directory}")
    paths = sorted((*directory.glob("*.yaml"), *directory.glob("*.yml")))
    if not paths:
        raise ConfigError(f"No YAML site configs found in {directory}")
    configs = tuple(load_config(path) for path in paths)
    names = [config.name for config in configs]
    if len(names) != len(set(names)):
        raise ConfigError("Site config names must be unique")
    return configs
