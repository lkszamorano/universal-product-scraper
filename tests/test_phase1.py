from __future__ import annotations

import csv
import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Self

import httpx
import pytest

import main
from adapters.http_client import HttpClient, ScrapeError
from core.config_loader import ConfigError, load_config
from core.models import SiteConfig
from core.parser import (
    ParseContractError,
    extract_product,
    image_filename,
    product_id,
)
from core.resume import read_existing
from tests.scenes import (
    VirtualTime,
    product_html,
    write_config,
    write_partial_csv,
    write_urls,
)


def setup_config(tmp_path: Path) -> SiteConfig:
    write_config(tmp_path / "configs")
    return load_config(tmp_path / "configs" / "synthetic.yaml")


def test_extracts_and_deduplicates_images(tmp_path: Path) -> None:
    config = setup_config(tmp_path)
    result = extract_product(
        product_html(),
        "https://shop.example.com/item",
        config,
        "2026-01-01T00:00:00+00:00",
    )
    assert result.product.product_name == "Synthetic Product"
    assert result.product.brand == "Synthetic"
    assert result.product.displayed_price == "19.99"
    assert result.product.specs == (("Weight", "2 kg"),)
    assert result.product.color_names == ("Blue", "Black")
    assert result.product.image_urls == (
        "https://shop.example.com/images/a.jpg",
        "https://shop.example.com/images/b.webp",
    )
    assert result.product_id == product_id("https://shop.example.com/item")
    assert image_filename(result.product.image_urls[0], 1).endswith(".jpg")


@pytest.mark.parametrize(
    "url,html",
    [
        ("http://shop.example.com/item", product_html()),
        ("https://shop.example.com.evil.test/item", product_html()),
        (
            "https://shop.example.com/item",
            "<html><h1>missing configured selector</h1></html>",
        ),
    ],
)
def test_rejects_contract_violations(tmp_path: Path, url: str, html: str) -> None:
    with pytest.raises(ParseContractError):
        extract_product(html, url, setup_config(tmp_path), "now")


def test_config_rejects_unknown_keys(tmp_path: Path) -> None:
    path = write_config(tmp_path)
    path.write_text(
        path.read_text(encoding="utf-8") + "unexpected: true\n", encoding="utf-8"
    )
    with pytest.raises(ConfigError):
        load_config(path)


def test_resume_only_skips_successful_urls(tmp_path: Path) -> None:
    path = tmp_path / "products.csv"
    write_partial_csv(path)
    _, completed = read_existing(path)
    assert completed == {"https://shop.example.com/done"}


def test_resume_retries_failed_rows_without_refetching_successes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_dir = tmp_path / "configs"
    write_config(config_dir)
    input_path, output_path = tmp_path / "urls.txt", tmp_path / "products.csv"
    write_urls(
        input_path,
        [
            "https://shop.example.com/done",
            "https://shop.example.com/failed",
        ],
    )
    write_partial_csv(output_path)
    fetched: list[str] = []

    class FakeClient:
        def __init__(self, **_: object) -> None:
            pass

        def __enter__(self) -> Self:
            return self

        def __exit__(
            self, exc_type: object, exc_value: object, traceback: object
        ) -> None:
            pass

        def fetch(self, url: str, user_agent: str) -> str:
            fetched.append(url)
            return product_html()

        def download(self, url: str, user_agent: str) -> bytes:
            return b"image"

    monkeypatch.setattr(main, "HttpClient", FakeClient)
    assert (
        main.main(
            [
                "--input",
                str(input_path),
                "--output",
                str(output_path),
                "--configs-dir",
                str(config_dir),
                "--delay",
                "0",
                "--resume",
            ]
        )
        == 0
    )
    assert fetched == ["https://shop.example.com/failed"]
    with output_path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 2
    assert all(not row["error"] for row in rows)


def test_http_retries_transient_status_with_virtual_time() -> None:
    time = VirtualTime()
    responses = [httpx.Response(503), httpx.Response(200)]

    def handler(_: httpx.Request) -> httpx.Response:
        return responses.pop(0)

    with HttpClient(
        delay=0.25,
        sleep=time.sleep,
        random_value=lambda: 0.0,
        transport=httpx.MockTransport(handler),
    ) as client:
        assert client._request("https://shop.example.com/p", "test").status_code == 200
    assert time.sleeps == [0.25, 1.0, 0.25]


def test_http_obeys_robots_txt_without_network() -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(request.url.path)
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /private\n")
        return httpx.Response(200, text="page")

    with HttpClient(delay=0, transport=httpx.MockTransport(handler)) as client:
        assert client.fetch("https://shop.example.com/item", "test") == "page"
        with pytest.raises(ScrapeError, match="Blocked by robots.txt"):
            client.fetch("https://shop.example.com/private", "test")
    assert requested == ["/robots.txt", "/item"]


def test_http_fails_after_retry_limit() -> None:
    with (
        HttpClient(
            delay=0,
            sleep=lambda _: None,
            random_value=lambda: 0,
            transport=httpx.MockTransport(lambda _: httpx.Response(429)),
        ) as client,
        pytest.raises(ScrapeError, match="Transient HTTP 429"),
    ):
        client._request("https://shop.example.com/p", "test")


def test_dry_run_fetches_but_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_dir = tmp_path / "configs"
    write_config(config_dir)
    input_path, output_path = tmp_path / "urls.txt", tmp_path / "products.csv"
    write_urls(input_path, ["https://shop.example.com/item"])
    calls: list[str] = []

    class FakeClient:
        def __init__(self, **_: object) -> None:
            pass

        def __enter__(self) -> Self:
            return self

        def __exit__(
            self, exc_type: object, exc_value: object, traceback: object
        ) -> None:
            pass

        def fetch(self, url: str, user_agent: str) -> str:
            return product_html()

        def download(self, url: str, user_agent: str) -> bytes:
            calls.append("download")
            return b"image"

    monkeypatch.setattr(main, "HttpClient", FakeClient)
    assert (
        main.main(
            [
                "--input",
                str(input_path),
                "--output",
                str(output_path),
                "--configs-dir",
                str(config_dir),
                "--delay",
                "0",
                "--dry-run",
            ]
        )
        == 0
    )
    assert not output_path.exists()
    assert not (tmp_path / "images").exists()
    assert calls == []


def test_url_failure_is_recorded_and_following_url_is_processed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    config_dir = tmp_path / "configs"
    write_config(config_dir)
    input_path, output_path = tmp_path / "urls.txt", tmp_path / "products.csv"
    write_urls(
        input_path,
        ["https://shop.example.com/broken", "https://shop.example.com/valid"],
    )
    fetched: list[str] = []

    class FakeClient:
        def __init__(self, **_: object) -> None:
            pass

        def __enter__(self) -> Self:
            return self

        def __exit__(
            self, exc_type: object, exc_value: object, traceback: object
        ) -> None:
            pass

        def fetch(self, url: str, user_agent: str) -> str:
            fetched.append(url)
            if url.endswith("/broken"):
                raise ScrapeError("synthetic transport failure")
            return product_html()

        def download(self, url: str, user_agent: str) -> bytes:
            return b"image"

    monkeypatch.setattr(main, "HttpClient", FakeClient)
    assert (
        main.main(
            [
                "--input",
                str(input_path),
                "--output",
                str(output_path),
                "--configs-dir",
                str(config_dir),
                "--delay",
                "0",
            ]
        )
        == 1
    )
    assert fetched == [
        "https://shop.example.com/broken",
        "https://shop.example.com/valid",
    ]
    with output_path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert rows[0]["error"] == "synthetic transport failure"
    assert rows[1]["product_name"] == "Synthetic Product"
    assert '"processed": 2' in caplog.text
    assert '"successes": 1' in caplog.text
    assert '"failures": 1' in caplog.text
    assert '"invalid_rate_percent": 50.0' in caplog.text


def test_doctor_checks_configs_and_output_permissions(tmp_path: Path) -> None:
    config_dir = tmp_path / "configs"
    write_config(config_dir)
    assert (
        main.main(
            [
                "--doctor",
                "--configs-dir",
                str(config_dir),
                "--output",
                str(tmp_path / "products.csv"),
            ]
        )
        == 0
    )


def test_doctor_fails_without_site_configs(tmp_path: Path) -> None:
    assert (
        main.main(
            [
                "--doctor",
                "--configs-dir",
                str(tmp_path / "missing"),
                "--output",
                str(tmp_path / "products.csv"),
            ]
        )
        == 1
    )


def test_csv_output_has_utf8_bom(tmp_path: Path) -> None:
    setup_config(tmp_path)
    input_path, output_path = tmp_path / "urls.csv", tmp_path / "products.csv"
    write_urls(input_path, ["https://shop.example.com/item"])

    class FakeClient:
        def __init__(self, **_: object) -> None:
            pass

        def __enter__(self) -> Self:
            return self

        def __exit__(
            self, exc_type: object, exc_value: object, traceback: object
        ) -> None:
            pass

        def fetch(self, url: str, user_agent: str) -> str:
            return product_html()

        def download(self, url: str, user_agent: str) -> bytes:
            return b"image"

    args = main._arguments(
        [
            "--input",
            str(input_path),
            "--output",
            str(output_path),
            "--configs-dir",
            str(tmp_path / "configs"),
            "--delay",
            "0",
        ]
    )
    main.execute(args, FakeClient, lambda: datetime(2026, 1, 1, tzinfo=UTC))
    assert output_path.read_bytes().startswith(b"\xef\xbb\xbf")
    with output_path.open(encoding="utf-8-sig", newline="") as stream:
        row = next(csv.DictReader(stream))
    assert row["product_name"] == "Synthetic Product"
    image_paths = json.loads(row["local_image_paths"])
    assert len(image_paths) == 2
    assert all(Path(path).read_bytes() == b"image" for path in image_paths)
