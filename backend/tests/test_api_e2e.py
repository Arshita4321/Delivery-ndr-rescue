import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.services.tms import TMSClient


def _mock_eval_tms() -> TMSClient:
    state = {"status": "NDR", "next_attempt": None, "opted_out": False}

    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        assert req.headers.get("Authorization") == "Bearer eval-secret-key"
        if req.method == "GET" and path == "/v1/ndr":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "ndr_id": "NDR-E2E-1",
                            "awb": "DLV-E2E-1",
                            "brand": "Wakefit",
                            "reason_code": "CUSTOMER_NOT_REACHABLE",
                            "attempt_no": 1,
                            "payment_mode": "COD",
                            "cod_amount": 499,
                            "customer": {"name": "Asha Rao", "phone": "9876543210", "preferred_language": "en"},
                            "address": {"line1": "21 Park St", "city": "Mumbai", "pincode": "400013"},
                        }
                    ],
                    "page": 1,
                    "per_page": 50,
                    "total": 1,
                    "next_page": None,
                },
            )
        if req.method == "GET" and path == "/v1/shipments/DLV-E2E-1":
            return httpx.Response(
                200,
                json={
                    "awb": "DLV-E2E-1",
                    "brand": "Wakefit",
                    "status": state["status"],
                    "payment_mode": "COD",
                    "next_attempt": state["next_attempt"],
                    "opted_out": state["opted_out"],
                    "timeline": [],
                },
            )
        if req.method == "POST" and path == "/v1/shipments/DLV-E2E-1/reattempt":
            body = __import__("json").loads(req.content)
            state["status"] = "REATTEMPT_SCHEDULED"
            state["next_attempt"] = {"date": body["date"], "slot": body["slot"]}
            return httpx.Response(200, json={"status": "REATTEMPT_SCHEDULED", "next_attempt": state["next_attempt"]})
        return httpx.Response(404)

    return TMSClient("https://tms.test", api_key="", max_retries=1, transport=httpx.MockTransport(handler))


def test_eval_endpoints_exact_contract_and_ops_dashboard(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'e2e.db'}")
    monkeypatch.setenv("ENABLE_BACKGROUND_WORKER", "false")
    monkeypatch.setenv("ENABLE_EVAL_ENDPOINTS", "true")
    monkeypatch.setenv("LLM_API_KEY", "")

    from app.config import get_settings
    get_settings.cache_clear()

    app = create_app()
    with TestClient(app) as client:
        # Inject mock TMS client for isolated E2E test.
        app.state.tms_client = _mock_eval_tms()

        assert client.get("/health").json() == {"status": "ok"}

        # Endpoint 1: exact contract {"awb", "tms_api_key"} -> {"conversation_id", "messages": [{"text"}]}
        r_start = client.post(
            "/api/eval/conversations",
            json={"awb": "DLV-E2E-1", "tms_api_key": "eval-secret-key"},
        )
        assert r_start.status_code == 200
        start_body = r_start.json()
        assert "conversation_id" in start_body
        assert isinstance(start_body["messages"], list) and "text" in start_body["messages"][0]
        cid = start_body["conversation_id"]

        # Endpoint 2: turn 1 -> asks confirmation
        r_m1 = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "Tomorrow morning please"})
        assert r_m1.status_code == 200
        assert "confirm" in r_m1.json()["messages"][0]["text"].lower()

        # Endpoint 2: turn 2 -> confirms & writes back to TMS
        r_m2 = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "Yes, correct"})
        assert r_m2.status_code == 200
        assert "confirmed" in r_m2.json()["messages"][0]["text"].lower()

        # Ops metrics reflect confirmed rescue
        metrics = client.get("/api/metrics").json()
        assert metrics["total_ndr"] == 1
        assert metrics["contacted"] == 1
        assert metrics["rescued"] == 1
        assert metrics["rescued_pct"] == 100.0

        # Shipment detail exposes timeline & masked phone
        detail = client.get("/api/shipments/DLV-E2E-1").json()
        assert detail["state"] == "RESCUED"
        assert "9876543" not in detail["customer_phone_masked"]
        event_types = [e["event_type"] for e in detail["timeline"]]
        assert "NDR_RECEIVED" in event_types
        assert "TMS_WRITE_CONFIRMED" in event_types

        # Ops takeover pauses AI, then resume returns control
        assert client.post(f"/api/conversations/{cid}/takeover", json={"operator": "Fatima"}).status_code == 200
        assert client.post(f"/api/conversations/{cid}/resume-ai").status_code == 200
