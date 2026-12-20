"""HTTP with a timeout, a rate limit and honest errors.

Three rules the rest of the package depends on:

* Every request has a timeout. A hung endpoint must not hang the CLI.
* Requests to one host are spaced out. Public endpoints are donated
  infrastructure, and hammering them is how a tool gets an IP banned.
* A failure is a failure. There is no path here that turns an error into a
  zero balance; the caller gets an exception and shows it.

``Transport`` is injectable so tests can run against recorded responses with
no network at all.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import urlsplit

USER_AGENT = "watchlab/0.1.0 (+https://github.com/simomistralii/watchlab)"

RETRY_STATUSES = frozenset({408, 429, 500, 502, 503, 504})


class TransportError(Exception):
    """Network-level failure: DNS, connection reset, TLS or timeout."""


class JsonError(Exception):
    """The endpoint answered with something that is not JSON."""


class HttpError(Exception):
    """The endpoint answered with an error status."""

    def __init__(self, status: int, url: str, body: str = "", retry_after: float | None = None):
        self.status = status
        self.url = url
        self.body = body
        self.retry_after = retry_after
        detail = body.strip().replace("\n", " ")[:200]
        message = f"HTTP {status} from {urlsplit(url).netloc or url}"
        if detail:
            message = f"{message}: {detail}"
        super().__init__(message)


@dataclass(frozen=True)
class Response:
    status: int
    headers: Mapping[str, str]
    body: bytes
    url: str = ""


class Transport(Protocol):
    def send(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        body: bytes | None = None,
        timeout: float = 10.0,
    ) -> Response: ...


class UrllibTransport:
    """The real transport: one urllib request, no redirects beyond the default."""

    def __init__(self, user_agent: str = USER_AGENT) -> None:
        self.user_agent = user_agent

    def send(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        body: bytes | None = None,
        timeout: float = 10.0,
    ) -> Response:
        request = urllib.request.Request(url, data=body, method=method)
        request.add_header("User-Agent", self.user_agent)
        request.add_header("Accept", "application/json")
        for key, value in (headers or {}).items():
            request.add_header(key, value)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return Response(
                    status=response.status,
                    headers=dict(response.headers),
                    body=response.read(),
                    url=url,
                )
        except urllib.error.HTTPError as exc:
            # HTTPError is also a response object. Read it and close it here, so the
            # body is not left to the garbage collector: Python warns about the
            # unclosed response, and a warning is a failing test in this project.
            fp = getattr(exc, "fp", None)
            try:
                body = exc.read() if fp is not None else b""
            finally:
                if fp is not None:
                    exc.close()
            return Response(
                status=exc.code,
                headers=dict(exc.headers or {}),
                body=body,
                url=url,
            )
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise TransportError(f"{type(exc).__name__}: {exc}") from exc


def _retry_after(headers: Mapping[str, str]) -> float | None:
    for key, value in headers.items():
        if key.lower() == "retry-after":
            try:
                return float(value)
            except (TypeError, ValueError):
                return None
    return None


class RateLimiter:
    """Space requests per host, not globally, so two chains do not wait on each other."""

    def __init__(
        self,
        min_interval: float = 1.0,
        *,
        clock: Any = time.monotonic,
        sleep: Any = time.sleep,
    ) -> None:
        self.min_interval = max(0.0, min_interval)
        self._clock = clock
        self._sleep = sleep
        self._next_at: dict[str, float] = {}
        self._lock = threading.Lock()

    def wait(self, host: str) -> None:
        if self.min_interval <= 0:
            return
        with self._lock:
            now = float(self._clock())
            ready = self._next_at.get(host, 0.0)
            delay = max(0.0, ready - now)
            self._next_at[host] = max(now, ready) + self.min_interval
        if delay > 0:
            self._sleep(delay)


class HttpClient:
    """Retries transient failures, never retries a rate limit it cannot wait out."""

    def __init__(
        self,
        transport: Transport | None = None,
        *,
        timeout: float = 10.0,
        max_retries: int = 2,
        max_retry_wait: float = 5.0,
        limiter: RateLimiter | None = None,
        sleep: Any = time.sleep,
        clock: Any = time.monotonic,
    ) -> None:
        self.transport: Transport = transport if transport is not None else UrllibTransport()
        self.timeout = timeout
        self.max_retries = max(0, max_retries)
        self.max_retry_wait = max_retry_wait
        self.limiter = limiter if limiter is not None else RateLimiter(clock=clock, sleep=sleep)
        self._sleep = sleep

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        body: bytes | None = None,
    ) -> Response:
        host = urlsplit(url).netloc or url
        for attempt in range(self.max_retries + 1):
            self.limiter.wait(host)
            try:
                response = self.transport.send(
                    method, url, headers=headers, body=body, timeout=self.timeout
                )
            except TransportError:
                if attempt == self.max_retries:
                    raise
                self._sleep(self._backoff(attempt))
                continue

            if response.status < 400:
                return response

            text = response.body.decode("utf-8", "replace")
            retry_after = _retry_after(response.headers)
            if response.status not in RETRY_STATUSES or attempt == self.max_retries:
                raise HttpError(response.status, url, text, retry_after)
            if retry_after is not None and retry_after > self.max_retry_wait:
                raise HttpError(response.status, url, text, retry_after)
            self._sleep(retry_after if retry_after is not None else self._backoff(attempt))

        raise HttpError(0, url, "retries exhausted without a response")

    def get_json(self, url: str, *, headers: Mapping[str, str] | None = None) -> Any:
        return self._decode(self.request("GET", url, headers=headers))

    def post_json(
        self,
        url: str,
        payload: bytes,
        *,
        headers: Mapping[str, str] | None = None,
    ) -> Any:
        merged = {"Content-Type": "application/json"}
        merged.update(headers or {})
        return self._decode(self.request("POST", url, headers=merged, body=payload))

    @staticmethod
    def _decode(response: Response) -> Any:
        if not response.body:
            raise JsonError(f"empty response from {urlsplit(response.url).netloc or 'endpoint'}")
        try:
            return json.loads(response.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise JsonError(f"endpoint returned invalid JSON: {exc}") from exc

    @staticmethod
    def _backoff(attempt: int) -> float:
        return 0.5 * (2.0**attempt)
