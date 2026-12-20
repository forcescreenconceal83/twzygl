# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Keep-Alive HTTP helper with safe retries on transient transport errors.

Uses ``requests.Session`` for HTTP/1.1 connection pooling when available and
falls back transparently to ``urllib.request`` in minimal environments.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any

from .base import WireResult

try:
    import requests
except ImportError:  # pragma: no cover - stdlib fallback
    requests = None  # type: ignore[assignment]

RETRYABLE_STATUSES = frozenset({408, 429, 500, 502, 503, 504})


class KeepAliveHttpClient:
    """Pooled JSON HTTP client with bounded retries on transient failures."""

    def __init__(self, *, timeout: float = 30.0, max_retries: int = 3, backoff: float = 0.4):
        self._timeout = timeout
        self._max_retries = max(1, int(max_retries))
        self._backoff = backoff
        self._session = requests.Session() if requests is not None else None

    def request_json(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        body: dict[str, Any] | None = None,
        retryable: bool = True,
        timeout: float | None = None,
    ) -> WireResult:
        attempts = self._max_retries if retryable else 1
        eff_timeout = self._timeout if timeout is None else timeout
        hdrs = dict(headers or {})
        raw_data: bytes | None = None
        if body is not None:
            raw_data = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")

        last = WireResult(0, None, error="no attempts")
        for attempt in range(attempts):
            last = self._once(method, url, hdrs, raw_data, eff_timeout)
            should_retry = (
                attempt + 1 < attempts
                and (last.status == 0 or last.status in RETRYABLE_STATUSES)
            )
            if not should_retry:
                return last
            time.sleep(self._backoff * (2 ** attempt))
        return last

    def _once(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        raw_data: bytes | None,
        timeout: float,
    ) -> WireResult:
        if self._session is not None:
            try:
                resp = self._session.request(
                    method,
                    url,
                    headers=headers,
                    data=raw_data,
                    timeout=timeout,
                )
            except requests.RequestException as exc:  # type: ignore[union-attr]
                return WireResult(0, None, error=type(exc).__name__)
            text = resp.text
            parsed: Any
            try:
                parsed = json.loads(text) if text else {}
            except json.JSONDecodeError:
                parsed = text[:400]
            if 200 <= resp.status_code < 300:
                return WireResult(resp.status_code, parsed)
            return WireResult(resp.status_code, parsed, error=f"HTTP {resp.status_code}")

        req = urllib.request.Request(url, data=raw_data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                text = resp.read().decode("utf-8")
                return WireResult(resp.status, json.loads(text) if text else {})
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                parsed = raw[:400]
            return WireResult(exc.code, parsed, error=f"HTTP {exc.code}")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            return WireResult(0, None, error=type(exc).__name__)
