from __future__ import annotations

import argparse
import importlib.util
import json
import logging
import os
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from adapters.http_client import HttpClient, ScrapeClient, ScrapeError
from adapters.llm_client import (
    LLMConfigurationError,
    LLMProvider,
    create_llm_provider,
    load_llm_environment,
)
from adapters.storage import read_urls, record_row, save_images, write_products
from core.config_loader import ConfigError, load_configs
from core.llm_prompt import build_prompt, parse_llm_response
from core.models import ProductRecord, SiteConfig
from core.parser import (
    ParseContractError,
    canonical_url,
    extract_product,
    image_filename,
)
from core.resume import read_existing

logger = logging.getLogger(__name__)


def _arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Extract product data from configured sites"
    )
    parser.add_argument("--input", type=Path, default=Path("urls.txt"))
    parser.add_argument("--output", type=Path, default=Path("products.csv"))
    parser.add_argument("--configs-dir", type=Path, default=Path("configs"))
    parser.add_argument("--delay", type=float, default=1.0)
    parser.add_argument("--max-invalid-rate", type=float, default=10.0)
    parser.add_argument("--enable-llm", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--doctor", action="store_true")
    args = parser.parse_args(argv)
    if args.delay < 0:
        parser.error("--delay must be zero or greater")
    if not 0 <= args.max_invalid_rate <= 100:
        parser.error("--max-invalid-rate must be between 0 and 100")
    return args


def _doctor(config_dir: Path, output: Path, enable_llm: bool = False) -> int:
    load_llm_environment()
    missing = [
        name
        for name in ("httpx", "bs4", "yaml", "dotenv")
        if importlib.util.find_spec(name) is None
    ]
    if missing:
        logger.error("Missing dependencies: %s", ", ".join(missing))
        return 1
    try:
        load_configs(config_dir)
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=output.parent):
            pass
        if enable_llm or os.environ.get("LLM_PROVIDER", "").strip():
            create_llm_provider()
    except (ConfigError, LLMConfigurationError, OSError) as exc:
        logger.error("Doctor check failed: %s", exc)
        return 1
    logger.info("Environment, configs, dependencies, and output permissions are ready")
    return 0


def _site_for(url: str, configs: tuple[SiteConfig, ...]) -> SiteConfig | None:
    host = urlsplit(canonical_url(url)).hostname or ""
    matches = [
        config
        for config in configs
        if any(
            host == domain or host.endswith(f".{domain}") for domain in config.domains
        )
    ]
    if len(matches) > 1:
        raise ConfigError(f"Expected one site config for {host}, found {len(matches)}")
    return matches[0] if matches else None


def execute(
    args: argparse.Namespace,
    client_factory: Callable[..., ScrapeClient] | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    llm_factory: Callable[[], LLMProvider] | None = None,
) -> int:
    load_llm_environment()
    configs = load_configs(args.configs_dir)
    urls = read_urls(args.input)
    old_rows, completed = read_existing(args.output) if args.resume else ([], set())
    rows = old_rows if args.resume else []
    image_root = args.output.parent / "images"
    factory = client_factory or HttpClient
    provider_factory = llm_factory or create_llm_provider
    llm_provider: LLMProvider | None = None
    started = time.perf_counter()
    processed = succeeded = skipped = failed = 0
    with factory(delay=args.delay) as client:
        for url in urls:
            processed += 1
            try:
                normalized = canonical_url(url)
                if args.resume and normalized in completed:
                    processed -= 1
                    skipped += 1
                    continue
                rows = [
                    row
                    for row in rows
                    if not row.get("source_url")
                    or canonical_url(row["source_url"]) != normalized
                ]
                timestamp = now().isoformat()
                config = _site_for(normalized, configs)
                if config is not None:
                    user_agent = config.user_agent
                    html = client.fetch(normalized, config.user_agent)
                    result = extract_product(html, normalized, config, timestamp)
                else:
                    if not (
                        args.enable_llm or os.environ.get("LLM_PROVIDER", "").strip()
                    ):
                        raise ConfigError(
                            "No YAML config for domain and LLM fallback is disabled; "
                            "use --enable-llm and configure LLM_PROVIDER"
                        )
                    if llm_provider is None:
                        llm_provider = provider_factory()
                    user_agent = "UniversalProductScraper/1.0"
                    html = client.fetch(normalized, user_agent)
                    result = parse_llm_response(
                        llm_provider.complete(build_prompt(html, normalized)),
                        html,
                        normalized,
                        timestamp,
                    )
                local_paths: tuple[str, ...] = ()
                image_error = ""
                if not args.dry_run:
                    downloaded: list[tuple[str, bytes]] = []
                    for index, image_url in enumerate(result.product.image_urls, 1):
                        try:
                            downloaded.append(
                                (
                                    image_filename(image_url, index),
                                    client.download(image_url, user_agent),
                                )
                            )
                        except ScrapeError as exc:
                            image_error = f"Image download failed: {exc}"
                            logger.error("%s", image_error)
                    local_paths = save_images(
                        image_root, result.product_id, tuple(downloaded)
                    )
                record = replace(
                    result.product,
                    local_image_paths=local_paths,
                    error=image_error,
                )
            except (
                ConfigError,
                ParseContractError,
                ScrapeError,
                LLMConfigurationError,
                OSError,
                ValueError,
            ) as exc:
                logger.error("Failed URL %s: %s", url, exc)
                record = ProductRecord(
                    url,
                    "",
                    "",
                    "",
                    "",
                    "",
                    (),
                    (),
                    (),
                    (),
                    (),
                    now().isoformat(),
                    "error",
                    str(exc),
                )
            rows.append(record_row(record))
            if record.error:
                failed += 1
            else:
                succeeded += 1
            if not args.dry_run:
                write_products(args.output, rows)
    logger.info(
        "Run summary: %s",
        json.dumps(
            {
                "processed": processed,
                "successes": succeeded,
                "ignored": skipped,
                "failures": failed,
                "invalid_rate_percent": round(
                    failed / processed * 100 if processed else 0.0, 2
                ),
                "duration_seconds": round(time.perf_counter() - started, 3),
            },
            sort_keys=True,
        ),
    )
    invalid_rate = failed / processed * 100 if processed else 0.0
    if invalid_rate > args.max_invalid_rate:
        logger.error(
            "Invalid row rate %.2f%% exceeds configured limit %.2f%%",
            invalid_rate,
            args.max_invalid_rate,
        )
        return 1
    if args.dry_run:
        logger.info("Dry run complete; no files were written")
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    args = _arguments(argv)
    if args.doctor:
        return _doctor(args.configs_dir, args.output, args.enable_llm)
    try:
        return execute(args)
    except (ConfigError, LLMConfigurationError, OSError, ValueError) as exc:
        logger.error("%s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
