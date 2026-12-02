from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Self

import httpx
import pytest

import main
from adapters.llm_client import (
    ClaudeProvider,
    LLMConfigurationError,
    OpenAIProvider,
    create_llm_provider,
)
from core.llm_prompt import parse_llm_response, sanitize_html
from core.parser import ParseContractError
from tests.scenes import (
    generic_product_html,
    llm_payload,
    llm_response,
    product_html,
    write_config,
    write_urls,
)


def test_sanitizer_removes_noise_and_preserves_product_signals() -> None:
    result = sanitize_html(generic_product_html())
    assert "window.secret" not in result
    assert ".hidden" not in result
    assert "discard" not in result
    assert "Generic Product" in result
    assert '"@type":"Product"' in result
    assert "/images/generic.jpg" in result
    assert "29.50" in result
    assert len(sanitize_html("x" * 100, 12)) == 12


def test_llm_json_is_validated_and_images_must_be_in_page() -> None:
    result = parse_llm_response(
        llm_response(),
        generic_product_html(),
        "https://unknown.example/item",
        "2026-01-01T00:00:00Z",
    )
    assert result.product.extraction_method == "LLM"
    assert result.product.specs == (("Material", "Steel"),)
    assert result.product.image_urls == ("https://unknown.example/images/generic.jpg",)
    with pytest.raises(ParseContractError, match="invalid JSON"):
        parse_llm_response(
            "{", generic_product_html(), "https://unknown.example/item", "now"
        )
    with pytest.raises(ParseContractError, match="duplicate JSON key"):
        parse_llm_response(
            llm_response().replace(
                '"brand": "Sample"', '"brand": "X", "brand": "Sample"'
            ),
            generic_product_html(),
            "https://unknown.example/item",
            "now",
        )
    invalid = llm_payload()
    invalid.pop("model")
    with pytest.raises(ParseContractError, match="exactly the required"):
        parse_llm_response(
            json.dumps(invalid),
            generic_product_html(),
            "https://unknown.example/item",
            "now",
        )
    hallucinated = llm_payload()
    hallucinated["image_urls"] = ["https://attacker.example/image.jpg"]
    with pytest.raises(ParseContractError, match="absent from page"):
        parse_llm_response(
            json.dumps(hallucinated),
            generic_product_html(),
            "https://unknown.example/item",
            "now",
        )


@pytest.mark.parametrize(
    "provider_type,provider_name",
    [
        (OpenAIProvider, "openai"),
        (ClaudeProvider, "claude"),
    ],
)
def test_provider_http_requests_are_mocked(
    provider_type: type[OpenAIProvider | ClaudeProvider], provider_name: str
) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if provider_name == "openai":
            body: dict[str, object] = {
                "choices": [{"message": {"content": llm_response()}}]
            }
        else:
            body = {"content": [{"text": llm_response()}]}
        return httpx.Response(200, json=body)

    provider = provider_type("test-key", "test-model", httpx.MockTransport(handler))
    assert provider.complete("safe test prompt") == llm_response()
    assert len(seen) == 1
    assert seen[0].url.host == (
        "api.openai.com" if provider_name == "openai" else "api.anthropic.com"
    )
    assert json.loads(seen[0].content)["model"] == "test-model"


@pytest.mark.parametrize(
    "provider,key_name",
    [
        ("openai", "OPENAI_API_KEY"),
        ("claude", "ANTHROPIC_API_KEY"),
    ],
)
def test_provider_factory_requires_environment_credentials(
    provider: str, key_name: str
) -> None:
    instance = create_llm_provider(
        {"LLM_PROVIDER": provider, "LLM_MODEL": "model", key_name: "secret"}
    )
    assert isinstance(instance, (OpenAIProvider, ClaudeProvider))
    with pytest.raises(LLMConfigurationError):
        create_llm_provider({"LLM_PROVIDER": provider, "LLM_MODEL": "model"})


def test_yaml_config_is_preferred_and_unknown_domain_uses_llm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configs = tmp_path / "configs"
    write_config(configs)
    input_path, output_path = tmp_path / "urls.txt", tmp_path / "products.csv"
    write_urls(
        input_path,
        [
            "https://shop.example.com/configured",
            "https://unknown.example/item",
        ],
    )
    fetched: list[str] = []
    prompts: list[str] = []

    class Client:
        def __init__(self, **_: object) -> None:
            pass

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_: object) -> None:
            pass

        def fetch(self, url: str, user_agent: str) -> str:
            fetched.append(url)
            return (
                product_html() if "shop.example.com" in url else generic_product_html()
            )

        def download(self, url: str, user_agent: str) -> bytes:
            return b"image"

    class Provider:
        def complete(self, prompt: str) -> str:
            prompts.append(prompt)
            return llm_response()

    args = main._arguments(
        [
            "--input",
            str(input_path),
            "--output",
            str(output_path),
            "--configs-dir",
            str(configs),
            "--delay",
            "0",
            "--enable-llm",
        ]
    )
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    assert main.execute(args, Client, llm_factory=Provider) == 0
    with output_path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert [row["extraction_method"] for row in rows] == ["yaml_css+jsonld", "LLM"]
    assert len(prompts) == 1 and "untrusted_page_data" in prompts[0]
    assert len(fetched) == 2


@pytest.mark.parametrize("provider", [None, "openai"])
def test_missing_llm_configuration_is_recorded_and_other_urls_continue(
    provider: str | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configs = tmp_path / "configs"
    write_config(configs)
    input_path, output_path = tmp_path / "urls.txt", tmp_path / "products.csv"
    write_urls(
        input_path,
        [
            "https://unknown.example/item",
            "https://shop.example.com/configured",
        ],
    )

    class Client:
        def __init__(self, **_: object) -> None:
            pass

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_: object) -> None:
            pass

        def fetch(self, url: str, user_agent: str) -> str:
            return product_html()

        def download(self, url: str, user_agent: str) -> bytes:
            return b""

    if provider:
        monkeypatch.setenv("LLM_PROVIDER", provider)
    else:
        monkeypatch.delenv("LLM_PROVIDER", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.setattr(main, "HttpClient", Client)
    assert (
        main.main(
            [
                "--input",
                str(input_path),
                "--output",
                str(output_path),
                "--configs-dir",
                str(configs),
                "--delay",
                "0",
            ]
        )
        == 1
    )
    with output_path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    expected_error = "OPENAI_API_KEY" if provider else "LLM fallback is disabled"
    assert expected_error in rows[0]["error"]
    assert rows[1]["product_name"] == "Synthetic Product"


def test_doctor_checks_llm_environment_only_when_requested(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configs = tmp_path / "configs"
    write_config(configs)
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    assert (
        main.main(
            [
                "--doctor",
                "--configs-dir",
                str(configs),
                "--output",
                str(tmp_path / "products.csv"),
            ]
        )
        == 0
    )
    assert (
        main.main(
            [
                "--doctor",
                "--enable-llm",
                "--configs-dir",
                str(configs),
                "--output",
                str(tmp_path / "products.csv"),
            ]
        )
        == 1
    )
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    assert (
        main.main(
            [
                "--doctor",
                "--configs-dir",
                str(configs),
                "--output",
                str(tmp_path / "products.csv"),
            ]
        )
        == 1
    )
    monkeypatch.setenv("LLM_MODEL", "test-model")
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-test-key")
    assert (
        main.main(
            [
                "--doctor",
                "--configs-dir",
                str(configs),
                "--output",
                str(tmp_path / "products.csv"),
            ]
        )
        == 0
    )
