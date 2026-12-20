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

import http.client
import json
import math
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol
from urllib.parse import urlsplit

USER_AGENT = "watchlab/0.1.0 (+https://github.com/simomistralii/watchlab)"

RETRY_STATUSES = frozenset({408, 429, 500, 502, 503, 504})

# A balance answer is a few hundred bytes. Anything far larger is not one, and
# reading it whole would let a misbehaving endpoint fill memory.
MAX_RESPONSE_BYTES = 1 << 20

# Text an endpoint sends back (an error body, an RPC message) ends up in a
# terminal. Control characters there can rewrite the screen, so they go.
_CONTROL = {code: " " for code in range(32)} | {127: " "} | {code: " " for code in range(0x80, 0xA0)}


def printable(text: str, limit: int | None = None) -> str:
    """Strip control characters (including ANSI escapes' ESC) and collapse whitespace."""
    cleaned = " ".join(text.translate(_CONTROL).split())
    if limit is not None and len(cleaned) > limit:
        cleaned = cleaned[: limit - 3].rstrip() + "..."
    return cleaned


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
        detail = printable(body, 200)
        message = f"HTTP {status} from {urlsplit(url).netloc.rpartition('@')[2] or 'endpoint'}"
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


class _HttpsOnlyRedirects(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only to another https URL, never down to plain http."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        if urlsplit(req.full_url).scheme == "https" and urlsplit(newurl).scheme != "https":
            scheme = urlsplit(newurl).scheme or "a relative"
            raise TransportError(f"refused a redirect from https to {scheme} URL")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _read_limited(stream: Any, limit: int = MAX_RESPONSE_BYTES) -> bytes:
    body: bytes = stream.read(limit + 1)
    if len(body) > limit:
        raise TransportError(f"response is larger than {limit} bytes; not a balance answer")
    return body


class UrllibTransport:
    """The real transport: one urllib request, https redirects only, a capped body."""

    def __init__(self, user_agent: str = USER_AGENT) -> None:
        self.user_agent = user_agent
        self._opener = urllib.request.build_opener(_HttpsOnlyRedirects())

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
            with self._opener.open(request, timeout=timeout) as response:
                return Response(
                    status=response.status,
                    headers=dict(response.headers),
                    body=_read_limited(response),
                    url=url,
                )
        except urllib.error.HTTPError as exc:
            # HTTPError is also a response object. Read it and close it here, so the
            # body is not left to the garbage collector: Python warns about the
            # unclosed response, and a warning is a failing test in this project.
            fp = getattr(exc, "fp", None)
            try:
                body = _read_limited(exc) if fp is not None else b""
            finally:
                if fp is not None:
                    exc.close()
            return Response(
                status=exc.code,
                headers=dict(exc.headers or {}),
                body=body,
                url=url,
            )
        except TransportError:
            raise
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
            raise TransportError(printable(f"{type(exc).__name__}: {exc}", 300)) from exc


def _retry_after(headers: Mapping[str, str]) -> float | None:
    for key, value in headers.items():
        if key.lower() == "retry-after":
            try:
                seconds = float(value)
            except (TypeError, ValueError):
                return None
            # "nan", "inf" and negative numbers parse as floats but are not a
            # wait: time.sleep() raises on them, so treat them as absent.
            if not math.isfinite(seconds) or seconds < 0:
                return None
            return seconds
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
        timeout: float | None = None,
    ) -> Response:
        host = urlsplit(url).netloc.rpartition("@")[2] or url
        for attempt in range(self.max_retries + 1):
            self.limiter.wait(host)
            try:
                response = self.transport.send(
                    method, url, headers=headers, body=body, timeout=timeout or self.timeout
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
        timeout: float | None = None,
        exact: bool = False,
    ) -> Any:
        """POST JSON and decode the answer. ``exact`` reads JSON numbers with a
        fraction as ``Decimal``, for nodes (Bitcoin Core) that send amounts that way."""
        merged = {"Content-Type": "application/json"}
        merged.update(headers or {})
        response = self.request("POST", url, headers=merged, body=payload, timeout=timeout)
        return self._decode(response, exact=exact)

    @staticmethod
    def _decode(response: Response, *, exact: bool = False) -> Any:
        if not response.body:
            host = urlsplit(response.url).netloc.rpartition("@")[2]
            raise JsonError(f"empty response from {host or 'endpoint'}")
        try:
            if exact:
                return json.loads(response.body.decode("utf-8"), parse_float=Decimal)
            return json.loads(response.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise JsonError(f"endpoint returned invalid JSON: {exc}") from exc

    @staticmethod
    def _backoff(attempt: int) -> float:
        return 0.5 * (2.0**attempt)
