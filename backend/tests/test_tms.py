import asyncio
import json

import httpx
import pytest

from app.services.tms import TMSClient, TMSError, _KeyRateLimiter


def _make_client(handler, *, max_retries=2, rate_limit_per_min=100) -> TMSClient:
    return TMSClient(
        "https://tms.test",
        api_key="test-key",
        max_retries=max_retries,
        base_backoff=0.01,
        rate_limit_per_min=rate_limit_per_min,
        transport=httpx.MockTransport(handler),
    )


@pytest.mark.asyncio
async def test_get_ndr_pagination():
    def handler(req: httpx.Request) -> httpx.Response:
        assert req.headers["Authorization"] == "Bearer test-key"
        page = int(req.url.params["page"])
        if page == 1:
            return httpx.Response(200, json={"data": [{"awb": "A1"}], "page": 1, "per_page": 1, "total": 2, "next_page": 2})
        return httpx.Response(200, json={"data": [{"awb": "A2"}], "page": 2, "per_page": 1, "total": 2, "next_page": None})

    async with _make_client(handler) as client:
        pages = [item async for item in client.iter_ndrs(per_page=1)]

    assert [p[0] for p in pages] == [1, 2]
    assert [p[1][0]["awb"] for p in pages] == ["A1", "A2"]
    assert pages[-1][2] is None


@pytest.mark.asyncio
async def test_retries_on_500_then_succeeds():
    attempts = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            return httpx.Response(500, json={"error": "boom"})
        return httpx.Response(200, json={"pincode": "560038", "valid": True, "serviceable": True})

    async with _make_client(handler, max_retries=3) as client:
        res = await client.check_pincode("560038")

    assert attempts == 3
    assert res["serviceable"] is True


@pytest.mark.asyncio
async def test_retries_on_429_with_retry_after():
    attempts = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, headers={"Retry-After": "0.02"})
        return httpx.Response(200, json={"pincode": "41102", "valid": False, "serviceable": False})

    async with _make_client(handler, max_retries=2) as client:
        res = await client.check_pincode("41102")

    assert attempts == 2
    assert res["valid"] is False


@pytest.mark.asyncio
async def test_lost_write_response_reconciles_without_double_post():
    post_count = 0
    seen_keys: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal post_count
        if req.method == "POST" and req.url.path == "/v1/shipments/AWB1/reattempt":
            post_count += 1
            seen_keys.append(req.headers.get("Idempotency-Key", ""))
            raise httpx.ReadTimeout("response lost")
        if req.method == "GET" and req.url.path == "/v1/shipments/AWB1":
            return httpx.Response(
                200,
                json={
                    "awb": "AWB1",
                    "status": "RESCHEDULED",
                    "next_attempt": {"date": "2026-12-24", "slot": "morning"},
                    "timeline": [],
                },
            )
        return httpx.Response(404)

    async with _make_client(handler, max_retries=2) as client:
        result = await client.schedule_reattempt(
            "AWB1", "2026-12-24", "morning", "customer confirmed", idempotency_key="op-123"
        )

    assert post_count == 1
    assert seen_keys == ["op-123"]
    assert result["confirmed"] is True
    assert result["reconciled"] is True


@pytest.mark.asyncio
async def test_uncertain_write_reuses_same_idempotency_key_and_stops_uncertain():
    seen_keys: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST":
            seen_keys.append(req.headers.get("Idempotency-Key", ""))
            raise httpx.ReadTimeout("dropped")
        return httpx.Response(200, json={"awb": "AWB2", "status": "NDR", "next_attempt": None, "timeline": []})

    async with _make_client(handler, max_retries=1) as client:
        with pytest.raises(TMSError) as exc_info:
            await client.schedule_reattempt(
                "AWB2", "2026-12-24", "evening", "note", idempotency_key="op-same"
            )

    assert exc_info.value.uncertain_write is True
    assert seen_keys == ["op-same", "op-same"]


@pytest.mark.asyncio
async def test_per_key_write_succeeds_and_4xx_fails_fast():
    calls = 0

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if req.url.path.endswith("/opt-out"):
            assert req.headers["Authorization"] == "Bearer eval-key"
            assert req.headers["Idempotency-Key"] == "opt-1"
            assert json.loads(req.content) == {}
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(400, json={"error": "bad request"})

    async with _make_client(handler, max_retries=3) as client:
        res = await client.opt_out("AWB3", idempotency_key="opt-1", api_key="eval-key")
        assert res["confirmed"] is True
        with pytest.raises(TMSError) as exc_info:
            await client.get_shipment("MISSING")

    assert exc_info.value.status_code == 400
    assert exc_info.value.retryable is False
    assert calls == 2


@pytest.mark.asyncio
async def test_prepaid_reconciles_on_prepaid_pending():
    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path.endswith("/payment-mode"):
            raise httpx.ReadTimeout("dropped")
        return httpx.Response(
            200,
            json={
                "awb": "AWB9",
                "payment_mode": "PREPAID_PENDING",
                "payment_link": "https://pay.dellivery.example/AWB9",
                "timeline": [{"event": "PAYMENT_LINK_SENT", "detail": "https://pay.dellivery.example/AWB9"}],
            },
        )

    async with _make_client(handler, max_retries=1) as client:
        res = await client.switch_to_prepaid("AWB9", idempotency_key="pay-1")

    assert res["confirmed"] is True
    assert res["reconciled"] is True
    assert res["response"]["payment_link"] == "https://pay.dellivery.example/AWB9"


@pytest.mark.asyncio
async def test_rate_limiter_enforces_window():
    limiter = _KeyRateLimiter(max_requests=2, window_seconds=0.15)
    start = asyncio.get_running_loop().time()
    await limiter.acquire("k1")
    await limiter.acquire("k1")
    await limiter.acquire("k1")
    elapsed = asyncio.get_running_loop().time() - start
    assert elapsed >= 0.14
