"""Bounded, strictly read-only supplier HTTP client with Retry-After handling."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

logger = logging.getLogger(__name__)

_RETRYABLE_STATUSES = frozenset({429, 502, 503, 504})


@dataclass
class SupplierReadResult:
    """Read-only supplier payload paired with per-attempt telemetry."""

    records: list[dict[str, Any]]
    mode: str
    request_id: str
    attempts: list[dict[str, Any]] = field(default_factory=list)


class SupplierReadError(RuntimeError):
    """Raised when a bounded supplier read fails after exhausting allowed attempts."""

    def __init__(
        self,
        message: str,
        attempts: list[dict[str, Any]],
        http_status: int | None = None,
    ) -> None:
        super().__init__(message)
        self.attempts = attempts
        self.http_status = http_status


def _parse_retry_after(header_value: str | None, max_seconds: float) -> float | None:
    if not header_value:
        return None
    try:
        parsed = float(header_value.strip())
    except ValueError:
        return None
    return max(0.0, min(parsed, max_seconds))


class SupplierReadClient:
    """Read-only HTTP client (`GET` only) with bounded retries for rate limits."""

    def __init__(
        self,
        base_url: str,
        max_attempts: int = 3,
        max_retry_after_seconds: float = 5.0,
        timeout_seconds: float = 10.0,
        sleep_fn: Callable[[float], None] = time.sleep,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.max_attempts = max(1, int(max_attempts))
        self.max_retry_after_seconds = max(0.0, float(max_retry_after_seconds))
        self.timeout_seconds = max(0.1, float(timeout_seconds))
        self.sleep_fn = sleep_fn
        self.transport = transport

    def _get_json_with_retry(
        self,
        path: str,
        params: dict[str, str] | None = None,
        request_id: str | None = None,
    ) -> tuple[dict[str, Any], str, list[dict[str, Any]]]:
        req_id = request_id or f"sup-{uuid.uuid4().hex[:12]}"
        attempts: list[dict[str, Any]] = []
        headers = {"X-Request-ID": req_id}

        with httpx.Client(
            base_url=self.base_url,
            timeout=self.timeout_seconds,
            transport=self.transport,
        ) as client:
            for attempt in range(1, self.max_attempts + 1):
                started = time.perf_counter()
                status_code: int | None = None
                retry_after: float | None = None
                sleep_seconds = 0.0
                error_msg = ""

                try:
                    response = client.get(path, params=params, headers=headers)
                    status_code = response.status_code
                    latency_ms = int((time.perf_counter() - started) * 1000)

                    if 200 <= status_code < 300:
                        payload = response.json()
                        attempts.append(
                            {
                                "attempt": attempt,
                                "method": "GET",
                                "path": path,
                                "http_status": status_code,
                                "retry_after_seconds": None,
                                "sleep_seconds": 0.0,
                                "latency_ms": max(latency_ms, 0),
                                "outcome": "OK",
                                "error": None,
                            }
                        )
                        logger.info(
                            "supplier_read_ok request_id=%s path=%s attempt=%s status=%s latency_ms=%s",
                            req_id,
                            path,
                            attempt,
                            status_code,
                            latency_ms,
                        )
                        return payload, req_id, attempts

                    if status_code not in _RETRYABLE_STATUSES:
                        error_msg = f"non-retryable HTTP {status_code}"
                        attempts.append(
                            {
                                "attempt": attempt,
                                "method": "GET",
                                "path": path,
                                "http_status": status_code,
                                "retry_after_seconds": None,
                                "sleep_seconds": 0.0,
                                "latency_ms": max(latency_ms, 0),
                                "outcome": "FAILED",
                                "error": error_msg,
                            }
                        )
                        logger.warning(
                            "supplier_read_failed request_id=%s path=%s attempt=%s status=%s",
                            req_id,
                            path,
                            attempt,
                            status_code,
                        )
                        raise SupplierReadError(
                            f"Supplier read failed with HTTP {status_code} on {path}",
                            attempts=attempts,
                            http_status=status_code,
                        )

                    retry_after = _parse_retry_after(
                        response.headers.get("Retry-After"),
                        self.max_retry_after_seconds,
                    )
                    error_msg = f"HTTP {status_code}"
                    if attempt < self.max_attempts:
                        sleep_seconds = (
                            retry_after
                            if retry_after is not None
                            else min(float(2 ** (attempt - 1)), self.max_retry_after_seconds)
                        )
                    attempts.append(
                        {
                            "attempt": attempt,
                            "method": "GET",
                            "path": path,
                            "http_status": status_code,
                            "retry_after_seconds": retry_after,
                            "sleep_seconds": sleep_seconds,
                            "latency_ms": max(latency_ms, 0),
                            "outcome": "RETRY" if attempt < self.max_attempts else "EXHAUSTED",
                            "error": error_msg,
                        }
                    )
                    logger.warning(
                        "supplier_read_retry request_id=%s path=%s attempt=%s status=%s retry_after=%s sleep_s=%s",
                        req_id,
                        path,
                        attempt,
                        status_code,
                        retry_after,
                        sleep_seconds,
                    )
                except SupplierReadError:
                    raise
                except httpx.TransportError as exc:
                    latency_ms = int((time.perf_counter() - started) * 1000)
                    error_msg = type(exc).__name__
                    if attempt < self.max_attempts:
                        sleep_seconds = min(float(2 ** (attempt - 1)), self.max_retry_after_seconds)
                    attempts.append(
                        {
                            "attempt": attempt,
                            "method": "GET",
                            "path": path,
                            "http_status": None,
                            "retry_after_seconds": None,
                            "sleep_seconds": sleep_seconds,
                            "latency_ms": max(latency_ms, 0),
                            "outcome": "RETRY" if attempt < self.max_attempts else "EXHAUSTED",
                            "error": error_msg,
                        }
                    )
                    logger.warning(
                        "supplier_read_transport_error request_id=%s path=%s attempt=%s error=%s sleep_s=%s",
                        req_id,
                        path,
                        attempt,
                        error_msg,
                        sleep_seconds,
                    )

                if attempt < self.max_attempts and sleep_seconds > 0:
                    self.sleep_fn(sleep_seconds)

        raise SupplierReadError(
            f"Supplier read exhausted {self.max_attempts} attempts on {path}",
            attempts=attempts,
            http_status=attempts[-1]["http_status"] if attempts else None,
        )

    def health(self) -> dict[str, Any]:
        """Check read-only supplier endpoint health."""

        payload, _req_id, _attempts = self._get_json_with_retry("/health")
        return payload

    def get_supplier_capacity(
        self, supplier_id: str, request_id: str | None = None
    ) -> SupplierReadResult:
        """Read supplier-wide spare capacity records with bounded retry."""

        payload, req_id, attempts = self._get_json_with_retry(
            f"/suppliers/{supplier_id}/capacity",
            request_id=request_id,
        )
        return SupplierReadResult(
            records=list(payload.get("records") or []),
            mode=str(payload.get("mode") or "UNKNOWN"),
            request_id=req_id,
            attempts=attempts,
        )

    def get_component_offers(
        self, component_id: str, request_id: str | None = None
    ) -> SupplierReadResult:
        """Read supplier offer records for a component with bounded retry."""

        payload, req_id, attempts = self._get_json_with_retry(
            "/offers",
            params={"component_id": component_id},
            request_id=request_id,
        )
        return SupplierReadResult(
            records=list(payload.get("records") or []),
            mode=str(payload.get("mode") or "UNKNOWN"),
            request_id=req_id,
            attempts=attempts,
        )
