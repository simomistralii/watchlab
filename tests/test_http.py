from __future__ import annotations

import pytest
from support import FakeClock, FakeTransport, json_response, no_limit

from watchlab.http import (
    HttpClient,
    HttpError,
    JsonError,
    RateLimiter,
    Response,
    TransportError,
)


def test_rate_limiter_spaces_requests_to_the_same_host() -> None:
    clock = FakeClock()
    limiter = RateLimiter(min_interval=1.0, clock=clock, sleep=clock.sleep)
    limiter.wait("a.example")
    assert clock.sleeps == []
    limiter.wait("a.example")
    assert clock.sleeps == [1.0]
    limiter.wait("b.example")
    assert clock.sleeps == [1.0]


def test_rate_limiter_can_be_disabled() -> None:
    clock = FakeClock()
    limiter = RateLimiter(min_interval=0, clock=clock, sleep=clock.sleep)
    limiter.wait("a.example")
    limiter.wait("a.example")
    assert clock.sleeps == []


def test_retries_a_server_error_then_succeeds() -> None:
    responses = [
        json_response({}, status=503),
        json_response({}, status=502),
        json_response({"ok": True}),
    ]
    transport = FakeTransport(lambda method, url, body: responses.pop(0))
    clock = FakeClock()
    client = HttpClient(transport, max_retries=2, sleep=clock.sleep, clock=clock, limiter=no_limit(clock))
    assert client.get_json("https://example.test/x") == {"ok": True}
    assert len(transport.calls) == 3
    assert clock.sleeps == [0.5, 1.0]


def test_client_errors_are_not_retried() -> None:
    transport = FakeTransport(lambda method, url, body: json_response({}, status=404))
    client = HttpClient(transport, max_retries=2)
    with pytest.raises(HttpError) as caught:
        client.get_json("https://example.test/x")
    assert caught.value.status == 404
    assert len(transport.calls) == 1


def test_a_rate_limit_that_is_too_long_is_reported_not_waited_out() -> None:
    transport = FakeTransport(
        lambda method, url, body: json_response({}, status=429, headers={"Retry-After": "120"})
    )
    clock = FakeClock()
    client = HttpClient(
        transport,
        max_retries=2,
        max_retry_wait=5.0,
        sleep=clock.sleep,
        clock=clock,
        limiter=no_limit(clock),
    )
    with pytest.raises(HttpError) as caught:
        client.get_json("https://example.test/x")
    assert caught.value.status == 429
    assert caught.value.retry_after == 120
    assert clock.sleeps == []


def test_a_short_rate_limit_is_waited_out_then_retried() -> None:
    responses = [
        json_response({}, status=429, headers={"Retry-After": "2"}),
        json_response({"ok": True}),
    ]
    transport = FakeTransport(lambda method, url, body: responses.pop(0))
    clock = FakeClock()
    client = HttpClient(transport, max_retries=2, sleep=clock.sleep, clock=clock, limiter=no_limit(clock))
    assert client.get_json("https://example.test/x") == {"ok": True}
    assert clock.sleeps == [2.0]


def test_transport_errors_are_retried_then_raised() -> None:
    def fail(method: str, url: str, body: bytes | None) -> Response:
        raise TransportError("connection reset")

    transport = FakeTransport(fail)
    clock = FakeClock()
    client = HttpClient(transport, max_retries=1, sleep=clock.sleep, clock=clock, limiter=no_limit(clock))
    with pytest.raises(TransportError):
        client.get_json("https://example.test/x")
    assert len(transport.calls) == 2


def test_a_timeout_is_passed_to_the_transport() -> None:
    seen: list[float] = []

    class Recorder:
        def send(self, method: str, url: str, *, headers=None, body=None, timeout: float = 10.0) -> Response:
            seen.append(timeout)
            return json_response({})

    HttpClient(Recorder(), timeout=3.5).get_json("https://example.test/x")
    assert seen == [3.5]


@pytest.mark.parametrize("body", [b"", b"not json", b"<html>oops</html>"])
def test_a_non_json_answer_is_a_json_error(body: bytes) -> None:
    transport = FakeTransport(lambda method, url, request_body: Response(200, {}, body, "https://example.test/x"))
    with pytest.raises(JsonError):
        HttpClient(transport).get_json("https://example.test/x")


def test_post_sets_a_json_content_type() -> None:
    captured: dict[str, object] = {}

    class Recorder:
        def send(self, method: str, url: str, *, headers=None, body=None, timeout: float = 10.0) -> Response:
            captured["method"] = method
            captured["headers"] = dict(headers or {})
            captured["body"] = body
            return json_response({"result": "0x0"})

    HttpClient(Recorder()).post_json("https://example.test/rpc", b'{"method":"eth_getBalance"}')
    assert captured["method"] == "POST"
    assert captured["headers"]["Content-Type"] == "application/json"  # type: ignore[index]
    assert captured["body"] == b'{"method":"eth_getBalance"}'


class _FakeUrlopen:
    def __init__(self, status: int = 200, body: bytes = b'{"ok": true}') -> None:
        self.status = status
        self.body = body
        self.headers = {"Content-Type": "application/json"}

    def __enter__(self) -> _FakeUrlopen:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def read(self, size: int = -1) -> bytes:
        return self.body if size < 0 else self.body[:size]


def _patch_open(monkeypatch: pytest.MonkeyPatch, fake: object) -> None:
    """Answer every request the transport's opener makes with ``fake``."""
    import urllib.request

    def open_(self: object, request: object, data: object = None, timeout: object = None) -> object:
        return fake(request, timeout=timeout)  # type: ignore[operator]

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", open_)


def test_urllib_transport_returns_the_response(monkeypatch: pytest.MonkeyPatch) -> None:
    from watchlab import http as http_module

    seen: dict[str, object] = {}

    def fake_urlopen(request, timeout=None):  # type: ignore[no-untyped-def]
        seen["url"] = request.full_url
        seen["timeout"] = timeout
        seen["user_agent"] = request.get_header("User-agent")
        return _FakeUrlopen()

    _patch_open(monkeypatch, fake_urlopen)
    response = http_module.UrllibTransport().send("GET", "https://example.test/x", timeout=4.0)
    assert response.status == 200
    assert response.body == b'{"ok": true}'
    assert seen["timeout"] == 4.0
    assert str(seen["user_agent"]).startswith("watchlab/")


def test_urllib_transport_turns_an_http_error_into_a_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import urllib.error

    from watchlab import http as http_module

    def fake_urlopen(request, timeout=None):  # type: ignore[no-untyped-def]
        raise urllib.error.HTTPError(
            request.full_url, 503, "Service Unavailable", {}, None  # type: ignore[arg-type]
        )

    _patch_open(monkeypatch, fake_urlopen)
    response = http_module.UrllibTransport().send("GET", "https://example.test/x")
    assert response.status == 503


def test_the_http_error_body_is_read_and_the_response_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import io
    import urllib.error

    from watchlab import http as http_module

    class Closed(io.BytesIO):
        closed_on_purpose = False

        def close(self) -> None:
            self.closed_on_purpose = True
            super().close()

    fp = Closed(b'{"error": "down"}')

    def fake_urlopen(request, timeout=None):  # type: ignore[no-untyped-def]
        raise urllib.error.HTTPError(request.full_url, 503, "Service Unavailable", {}, fp)

    _patch_open(monkeypatch, fake_urlopen)
    response = http_module.UrllibTransport().send("GET", "https://example.test/x")
    assert response.status == 503
    assert response.body == b'{"error": "down"}'
    assert fp.closed_on_purpose, "the error response must be closed, not left to the collector"


def test_urllib_transport_turns_a_network_error_into_a_transport_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import urllib.error

    from watchlab import http as http_module

    def fake_urlopen(request, timeout=None):  # type: ignore[no-untyped-def]
        raise urllib.error.URLError("name resolution failed")

    _patch_open(monkeypatch, fake_urlopen)
    with pytest.raises(TransportError):
        http_module.UrllibTransport().send("GET", "https://example.test/x")


def test_a_slow_endpoint_times_out_as_a_transport_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:

    from watchlab import http as http_module

    def fake_urlopen(request, timeout=None):  # type: ignore[no-untyped-def]
        raise TimeoutError("timed out")

    _patch_open(monkeypatch, fake_urlopen)
    with pytest.raises(TransportError):
        http_module.UrllibTransport().send("GET", "https://example.test/x", timeout=0.01)
