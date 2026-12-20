"""CLI-only read endpoint overrides."""

import os
import re
from urllib.parse import urlsplit

from .client import DEFAULT_ENDPOINTS, Endpoints


def overrides() -> Endpoints:
    result: dict[str, list[tuple[str, str]]] = {}
    for chain in DEFAULT_ENDPOINTS:
        variable = f"WATCHLAB_{chain.upper()}_ENDPOINTS"
        setting = os.getenv(variable)
        if setting is None:
            continue
        urls: dict[str, str] = {}
        for pair in setting.split(","):
            name, _, url = pair.strip().partition("=")
            if not re.fullmatch(r"[a-zA-Z0-9_.-]+", name) or name in urls or not url:
                raise ValueError(f"{variable}: expected unique name=url pairs")
            if not url.isascii() or not url.isprintable() or any(c in url for c in " ?#\\"):
                raise ValueError(f"{variable}: expected a public endpoint without query or fragment")
            try:
                parts = urlsplit(url)
                port = parts.port
            except ValueError:
                raise ValueError(f"{variable}: invalid endpoint address or port") from None
            if parts.scheme not in ("http", "https"):
                raise ValueError(f"{variable}: unsupported scheme {parts.scheme!r}, use http or https")
            if not parts.hostname or parts.username is not None or port == 0 or parts.netloc.endswith(":"):
                raise ValueError(f"{variable}: expected a host without credentials and a valid port")
            urls[name] = url
        result[chain] = list(urls.items())
    return result
