import asyncio
import hashlib
import logging
import random
import time
from collections import deque
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx

logger = logging.getLogger(__name__)


class TMSError(Exception):
    """Structured error raised on TMS API failures."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        retryable: bool = False,
        uncertain_write: bool = False,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.retryable = retryable
        self.uncertain_write = uncertain_write


class _KeyRateLimiter:
    """Sliding-window limiter shared per hashed API key."""

    def __init__(self, max_requests: int, window_seconds: float = 60.0) -> None:
        self.max_requests = max(1, max_requests)
        self.window_seconds = window_seconds
        self._buckets: dict[str, tuple[asyncio.Lock, deque[float]]] = {}

    def _bucket(self, api_key: str) -> tuple[asyncio.Lock, deque[float]]:
        # Hash so raw API keys never sit as dict keys or leak in tracebacks.
        key_id = hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:16]
        if key_id not in self._buckets:
            self._buckets[key_id] = (asyncio.Lock(), deque())
        return self._buckets[key_id]

    async def acquire(self, api_key: str) -> None:
        lock, timestamps = self._bucket(api_key)
        async with lock:
            while True:
                now = time.monotonic()
                while timestamps and now - timestamps[0] >= self.window_seconds:
                    timestamps.popleft()
                if len(timestamps) < self.max_requests:
                    timestamps.append(now)
                    return
                wait_for = self.window_seconds - (now - timestamps[0]) + 0.05
                await asyncio.sleep(max(0.05, wait_for))


def _parse_retry_after(header_value: str | None) -> float | None:
    if not header_value:
        return None
    try:
        return max(0.0, float(header_value.strip()))
    except ValueError:
        return None


def _reconcile_reattempt(shipment: dict[str, Any], date: str, slot: str) -> bool:
    nxt = shipment.get("next_attempt")
    if isinstance(nxt, dict):
        if nxt.get("date") == date and nxt.get("slot") == slot:
            return True
    for evt in shipment.get("timeline", []):
        detail = str(evt.get("detail", ""))
        if evt.get("event") in {"REATTEMPT_SCHEDULED", "REATTEMPT"} and date in detail and slot in detail:
            return True
    return False


def _reconcile_address(shipment: dict[str, Any], line1: str, pincode: str) -> bool:
    addr = shipment.get("address") or {}
    if addr.get("pincode") == pincode and addr.get("line1") == line1:
        return True
    return False


def _reconcile_prepaid(shipment: dict[str, Any]) -> bool:
    mode = str(shipment.get("payment_mode", "")).upper()
    if mode in {"PREPAID", "PREPAID_PENDING"}:
        return True
    return any(e.get("event") == "PAYMENT_LINK_SENT" for e in shipment.get("timeline", []))


def _reconcile_rto(shipment: dict[str, Any]) -> bool:
    status = str(shipment.get("status", "")).upper()
    if "RTO" in status:
        return True
    return any("RTO" in str(e.get("event", "")).upper() for e in shipment.get("timeline", []))


def _reconcile_opt_out(shipment: dict[str, Any]) -> bool:
    return bool(shipment.get("opted_out"))


class TMSClient:
    """Async client for the Dellivery TMS API with rate limiting, retries, and reconciliation."""

    def __init__(
        self,
        base_url: str,
        api_key: str = "",
        *,
        rate_limit_per_min: int = 30,
        timeout_seconds: float = 15.0,
        max_retries: int = 3,
        base_backoff: float = 0.5,
        max_retry_after: float = 30.0,
        limiter: _KeyRateLimiter | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.max_retries = max_retries
        self.base_backoff = base_backoff
        self.max_retry_after = max_retry_after
        self._limiter = limiter or _KeyRateLimiter(rate_limit_per_min)
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            timeout=httpx.Timeout(timeout_seconds),
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> "TMSClient":
        return self

    async def __aexit__(self, *_: Any) -> None:
        await self.aclose()

    def _resolve_key(self, api_key: str | None) -> str:
        key = api_key or self.api_key
        if not key:
            raise TMSError("Missing TMS API key", retryable=False)
        return key

    def _backoff(self, attempt: int) -> float:
        return self.base_backoff * (2 ** attempt) + random.uniform(0.0, 0.15)

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
        api_key: str | None = None,
        require_auth: bool = True,
        is_write: bool = False,
    ) -> dict[str, Any]:
        key = self._resolve_key(api_key) if require_auth else ""
        headers: dict[str, str] = {}
        if require_auth:
            headers["Authorization"] = f"Bearer {key}"
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key

        last_err: TMSError | None = None
        for attempt in range(self.max_retries + 1):
            if require_auth:
                await self._limiter.acquire(key)
            try:
                resp = await self._client.request(
                    method, path, params=params, json=json_body, headers=headers
                )
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                # For writes, do not blindly retry inside _request; caller must reconcile first.
                last_err = TMSError(
                    f"TMS network error on {method} {path}: {type(exc).__name__}",
                    retryable=True,
                    uncertain_write=is_write,
                )
                if is_write:
                    raise last_err from exc
                if attempt < self.max_retries:
                    await asyncio.sleep(self._backoff(attempt))
                    continue
                raise last_err from exc

            if 200 <= resp.status_code < 300:
                return resp.json() if resp.content else {}

            if resp.status_code == 429:
                retry_after = _parse_retry_after(resp.headers.get("Retry-After"))
                delay = min(retry_after if retry_after is not None else self._backoff(attempt), self.max_retry_after)
                last_err = TMSError(
                    f"TMS rate limited on {method} {path}",
                    status_code=429,
                    retryable=True,
                )
                if attempt < self.max_retries:
                    logger.warning("TMS 429 on %s %s; sleeping %.2fs", method, path, delay)
                    await asyncio.sleep(delay)
                    continue
                raise last_err

            if resp.status_code >= 500:
                last_err = TMSError(
                    f"TMS server error {resp.status_code} on {method} {path}",
                    status_code=resp.status_code,
                    retryable=True,
                    uncertain_write=is_write,
                )
                if is_write:
                    raise last_err
                if attempt < self.max_retries:
                    logger.warning("TMS %d on %s %s; retry %d", resp.status_code, method, path, attempt + 1)
                    await asyncio.sleep(self._backoff(attempt))
                    continue
                raise last_err

            # 4xx client error (non-429): fail fast with safe detail
            raise TMSError(
                f"TMS rejected {method} {path} ({resp.status_code})",
                status_code=resp.status_code,
                retryable=False,
            )

        raise last_err or TMSError(f"TMS request failed on {method} {path}")

    async def get_ndr_page(
        self,
        *,
        status: str = "open",
        page: int = 1,
        per_page: int = 50,
        awb: str | None = None,
        api_key: str | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"status": status, "page": page, "per_page": per_page}
        if awb:
            params["awb"] = awb
        return await self._request("GET", "/v1/ndr", params=params, api_key=api_key)

    async def iter_ndrs(
        self,
        *,
        status: str = "open",
        per_page: int = 50,
        start_page: int = 1,
        max_pages: int | None = None,
        api_key: str | None = None,
    ) -> AsyncIterator[tuple[int, list[dict[str, Any]], int | None]]:
        page: int | None = start_page
        fetched = 0
        while page is not None:
            resp = await self.get_ndr_page(
                status=status, page=page, per_page=per_page, api_key=api_key
            )
            items = resp.get("data", [])
            next_page = resp.get("next_page")
            yield page, items, next_page
            fetched += 1
            if max_pages is not None and fetched >= max_pages:
                break
            page = next_page

    async def get_ndr_by_awb(self, awb: str, *, api_key: str | None = None) -> dict[str, Any] | None:
        resp = await self._request("GET", "/v1/ndr", params={"awb": awb}, api_key=api_key)
        data = resp.get("data", [])
        return data[0] if data else None

    async def get_shipment(self, awb: str, *, api_key: str | None = None) -> dict[str, Any]:
        return await self._request("GET", f"/v1/shipments/{awb}", api_key=api_key)

    async def check_pincode(self, pincode: str, *, api_key: str | None = None) -> dict[str, Any]:
        return await self._request("GET", f"/v1/pincodes/{pincode}", api_key=api_key)

    async def _write_with_reconcile(
        self,
        awb: str,
        path: str,
        payload: dict[str, Any],
        *,
        idempotency_key: str,
        verify_fn: Callable[[dict[str, Any]], bool],
        api_key: str | None = None,
    ) -> dict[str, Any]:
        if not idempotency_key:
            raise ValueError("idempotency_key is required for TMS writes")

        for attempt in range(self.max_retries + 1):
            try:
                result = await self._request(
                    "POST",
                    path,
                    json_body=payload,
                    idempotency_key=idempotency_key,
                    api_key=api_key,
                    is_write=True,
                )
                return {"confirmed": True, "reconciled": False, "response": result}
            except TMSError as exc:
                if not exc.uncertain_write:
                    raise
                # A timeout or 5xx does not prove the write failed. Check TMS state first.
                try:
                    shipment = await self.get_shipment(awb, api_key=api_key)
                    if verify_fn(shipment):
                        logger.info("Reconciled TMS write %s via shipment state", path)
                        return {"confirmed": True, "reconciled": True, "response": shipment}
                except TMSError:
                    logger.warning("Reconcile read failed after uncertain write on %s", path)

                if attempt < self.max_retries:
                    await asyncio.sleep(self._backoff(attempt))
                    continue
                raise TMSError(
                    f"Write outcome still uncertain for {path}",
                    status_code=exc.status_code,
                    retryable=True,
                    uncertain_write=True,
                ) from exc

        raise TMSError(f"Write failed for {path}", uncertain_write=True)

    async def schedule_reattempt(
        self,
        awb: str,
        date: str,
        slot: str,
        note: str,
        *,
        idempotency_key: str,
        api_key: str | None = None,
    ) -> dict[str, Any]:
        return await self._write_with_reconcile(
            awb,
            f"/v1/shipments/{awb}/reattempt",
            {"date": date, "slot": slot, "note": note},
            idempotency_key=idempotency_key,
            verify_fn=lambda s: _reconcile_reattempt(s, date, slot),
            api_key=api_key,
        )

    async def update_address(
        self,
        awb: str,
        line1: str,
        landmark: str,
        city: str,
        pincode: str,
        *,
        idempotency_key: str,
        api_key: str | None = None,
    ) -> dict[str, Any]:
        return await self._write_with_reconcile(
            awb,
            f"/v1/shipments/{awb}/address",
            {"line1": line1, "landmark": landmark, "city": city, "pincode": pincode},
            idempotency_key=idempotency_key,
            verify_fn=lambda s: _reconcile_address(s, line1, pincode),
            api_key=api_key,
        )

    async def switch_to_prepaid(
        self,
        awb: str,
        *,
        idempotency_key: str,
        api_key: str | None = None,
    ) -> dict[str, Any]:
        return await self._write_with_reconcile(
            awb,
            f"/v1/shipments/{awb}/payment-mode",
            {"mode": "prepaid"},
            idempotency_key=idempotency_key,
            verify_fn=_reconcile_prepaid,
            api_key=api_key,
        )

    async def confirm_rto(
        self,
        awb: str,
        reason: str,
        *,
        idempotency_key: str,
        api_key: str | None = None,
    ) -> dict[str, Any]:
        return await self._write_with_reconcile(
            awb,
            f"/v1/shipments/{awb}/rto",
            {"reason": reason},
            idempotency_key=idempotency_key,
            verify_fn=_reconcile_rto,
            api_key=api_key,
        )

    async def opt_out(
        self,
        awb: str,
        *,
        idempotency_key: str,
        api_key: str | None = None,
    ) -> dict[str, Any]:
        return await self._write_with_reconcile(
            awb,
            f"/v1/shipments/{awb}/opt-out",
            {},
            idempotency_key=idempotency_key,
            verify_fn=_reconcile_opt_out,
            api_key=api_key,
        )

    async def register_webhook(self, url: str, *, api_key: str | None = None) -> dict[str, Any]:
        return await self._request("POST", "/v1/webhooks", json_body={"url": url}, api_key=api_key)

    async def create_sandbox_tenant(self, name: str) -> dict[str, Any]:
        return await self._request(
            "POST", "/v1/sandbox/tenants", json_body={"name": name}, require_auth=False
        )

    async def create_sandbox_ndr(
        self,
        reason_code: str,
        *,
        language: str | None = None,
        customer_name: str = "Test Customer",
        api_key: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"reason_code": reason_code, "customer_name": customer_name}
        if language:
            payload["language"] = language
        return await self._request("POST", "/v1/sandbox/ndr", json_body=payload, api_key=api_key)
