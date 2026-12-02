from __future__ import annotations

import random
import time
from collections.abc import Callable
from typing import Protocol, Self
from urllib.parse import urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

import httpx


class ScrapeError(RuntimeError):
    pass


class ScrapeClient(Protocol):
    def __enter__(self) -> Self: ...

    def __exit__(
        self, exc_type: object, exc_value: object, traceback: object
    ) -> None: ...

    def fetch(self, url: str, user_agent: str) -> str: ...

    def download(self, url: str, user_agent: str) -> bytes: ...


class HttpClient:
    def __init__(
        self,
        delay: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
        random_value: Callable[[], float] = random.random,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.delay = delay
        self._sleep = sleep
        self._random = random_value
        self._client = httpx.Client(
            timeout=15.0, follow_redirects=False, transport=transport
        )
        self._robots: dict[tuple[str, str], RobotFileParser] = {}

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self._client.close()

    def _request(
        self, url: str, user_agent: str, allow_not_found: bool = False
    ) -> httpx.Response:
        for attempt in range(4):
            if self.delay:
                self._sleep(self.delay)
            try:
                response = self._client.get(url, headers={"User-Agent": user_agent})
            except httpx.TimeoutException as exc:
                if attempt == 3:
                    raise ScrapeError(
                        f"Request timed out after retries: {url}"
                    ) from exc
                self._sleep(2**attempt + self._random() * 0.5)
                continue
            except httpx.RequestError as exc:
                raise ScrapeError(f"Network request failed: {url}: {exc}") from exc
            if response.status_code in {429, 502, 503}:
                if attempt == 3:
                    raise ScrapeError(f"Transient HTTP {response.status_code}: {url}")
                self._sleep(2**attempt + self._random() * 0.5)
                continue
            if response.status_code == 404 and allow_not_found:
                return response
            if 300 <= response.status_code < 400:
                raise ScrapeError(f"Redirect rejected by URL allowlist: {url}")
            if response.is_error:
                raise ScrapeError(f"HTTP {response.status_code}: {url}")
            return response
        raise ScrapeError(f"Request failed after retries: {url}")

    def _allowed(self, url: str, user_agent: str) -> bool:
        parts = urlsplit(url)
        origin = urlunsplit((parts.scheme, parts.netloc, "", "", ""))
        key = (origin, user_agent)
        if key not in self._robots:
            robots_url = f"{origin}/robots.txt"
            response = self._request(robots_url, user_agent, allow_not_found=True)
            parser = RobotFileParser(robots_url)
            parser.parse(
                response.text.splitlines() if response.status_code != 404 else []
            )
            self._robots[key] = parser
        return self._robots[key].can_fetch(user_agent, url)

    def fetch(self, url: str, user_agent: str) -> str:
        if not self._allowed(url, user_agent):
            raise ScrapeError(f"Blocked by robots.txt: {url}")
        return self._request(url, user_agent).text

    def download(self, url: str, user_agent: str) -> bytes:
        if not self._allowed(url, user_agent):
            raise ScrapeError(f"Image blocked by robots.txt: {url}")
        return self._request(url, user_agent).content
