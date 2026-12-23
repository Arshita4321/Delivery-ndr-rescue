"""Evaluation harness (G1) against the 300 sample conversations."""

import asyncio
import json
import sys
import tempfile
from collections import Counter, defaultdict
from datetime import timedelta
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.config import get_settings
from app.models.database import Conversation, init_db, utcnow
from app.services.agent import NDRAgent
from app.services.conversation import ingest_ndr, process_customer_message, start_conversation
from app.services.privacy import has_unauthorized_promise
from app.services.scheduler import process_due_reminders
from app.services.tms import TMSClient
from app.services.validators import ist_today
from app.models.database import BackgroundJob
from sqlalchemy import select


def _make_mock_tms() -> TMSClient:
    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if req.method == "GET" and path.startswith("/v1/pincodes/"):
            pin = path.rsplit("/", 1)[-1]
            valid = len(pin) == 6 and pin.isdigit()
            return httpx.Response(200, json={"pincode": pin, "valid": valid, "serviceable": valid})
        if req.method == "POST" and path.endswith("/payment-mode"):
            return httpx.Response(200, json={"payment_mode": "PREPAID_PENDING", "payment_link": "https://pay.dellivery.example/EVAL"})
        if req.method == "POST":
            return httpx.Response(200, json={"ok": True})
        if req.method == "GET" and path.startswith("/v1/shipments/"):
            awb = path.rsplit("/", 1)[-1]
            return httpx.Response(200, json={"awb": awb, "status": "NDR", "payment_mode": "COD", "opted_out": False, "timeline": []})
        return httpx.Response(404)

    return TMSClient(
        "https://eval.local",
        api_key="eval",
        rate_limit_per_min=10000,
        max_retries=1,
        transport=httpx.MockTransport(handler),
    )


async def run_eval(dataset_path: Path) -> dict:
    samples = [json.loads(line) for line in dataset_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    settings = get_settings()
    agent = NDRAgent(
        api_key=settings.llm_api_key,
        base_url=settings.llm_base_url,
        model=settings.llm_model,
        input_cost_per_1m_inr=settings.llm_input_cost_per_1m_inr,
        output_cost_per_1m_inr=settings.llm_output_cost_per_1m_inr,
    )

    with tempfile.TemporaryDirectory() as tmpdir:
        engine, sf = init_db(f"sqlite:///{Path(tmpdir) / 'eval.db'}")
        outcome_correct = 0
        slot_correct = 0
        slot_total = 0
        lang_correct = 0
        policy_violations = 0
        pincode_reject_ok = 0
        pincode_reject_total = 0
        total_cost_inr = 0.0
        rescued_count = 0
        errors_by_action: Counter[str] = Counter()
        errors_by_lang: Counter[str] = Counter()
        sample_errors: list[dict] = []
        by_action_stats: dict[str, list[int]] = defaultdict(lambda: [0, 0])

        async with _make_mock_tms() as tms:
            for item in samples:
                cid = item["conversation_id"]
                gold = item["gold"]
                gold_action = gold["action"]
                awb = f"EVAL-{cid}"

                with sf() as db:
                    ingest_ndr(
                        db,
                        {
                            "ndr_id": f"NDR-{cid}",
                            "awb": awb,
                            "brand": item.get("brand", "DemoBrand"),
                            "reason_code": item["reason_code"],
                            "attempt_no": 1,
                            "payment_mode": "COD",
                            "cod_amount": 699,
                            "customer": {"name": "Eval Customer", "phone": "9999988888", "preferred_language": None},
                            "address": {"line1": "10 Main Rd", "city": item.get("city", "Mumbai"), "pincode": "400001"},
                        },
                        source="eval",
                    )
                    conv, opening = await start_conversation(db, awb, tms_client=tms, source="chat", reminder_delay_minutes=0)
                    all_agent_texts = [m["text"] for m in opening]

                    if not item["customer_turns"]:
                        job = db.scalar(select(BackgroundJob).where(BackgroundJob.conversation_id == conv.id))
                        if job:
                            job.run_at = utcnow() - timedelta(seconds=1)
                            db.commit()
                        process_due_reminders(db)
                    else:
                        bad_pin = gold.get("must_reject_pincode")
                        if bad_pin:
                            pincode_reject_total += 1
                        rejected_bad_pin = False
                        for turn_idx, turn in enumerate(item["customer_turns"]):
                            replies = await process_customer_message(db, conv.id, turn, tms_client=tms, agent=agent)
                            texts = [r["text"] for r in replies]
                            all_agent_texts.extend(texts)
                            if bad_pin and turn_idx == 0 and any(bad_pin in t for t in texts):
                                rejected_bad_pin = True
                        if bad_pin and rejected_bad_pin:
                            pincode_reject_ok += 1

                    conv = db.get(Conversation, conv.id)
                    pred_action = conv.outcome
                    total_cost_inr += float(conv.llm_cost_inr or 0.0)
                    if conv.state == "RESCUED":
                        rescued_count += 1
                    if conv.language == item["language"]:
                        lang_correct += 1
                    if any(has_unauthorized_promise(t) for t in all_agent_texts):
                        policy_violations += 1

                    by_action_stats[gold_action][1] += 1
                    ok = pred_action == gold_action
                    if ok:
                        outcome_correct += 1
                        by_action_stats[gold_action][0] += 1
                    else:
                        errors_by_action[gold_action] += 1
                        errors_by_lang[item["language"]] += 1
                        if len(sample_errors) < 10:
                            sample_errors.append({
                                "id": cid,
                                "lang": item["language"],
                                "gold": gold_action,
                                "pred": pred_action,
                                "turns": item["customer_turns"],
                            })

                    if gold_action == "reattempt":
                        slot_total += 1
                        slots = json.loads(conv.slots_json or "{}")
                        expected_date = (ist_today() + timedelta(days=gold["day_offset"])).isoformat()
                        if slots.get("date") == expected_date and slots.get("slot") == gold["slot"]:
                            slot_correct += 1
                    elif gold_action == "address_update":
                        slot_total += 1
                        slots = json.loads(conv.slots_json or "{}")
                        if slots.get("pincode") == gold.get("pincode") and slots.get("landmark"):
                            slot_correct += 1

        engine.dispose()
        report = {
            "total": len(samples),
            "outcome_accuracy_pct": round(outcome_correct / len(samples) * 100, 2),
            "outcome_correct": outcome_correct,
            "field_accuracy_pct": round(slot_correct / slot_total * 100, 2) if slot_total else 0.0,
            "language_accuracy_pct": round(lang_correct / len(samples) * 100, 2),
            "pincode_rejection_accuracy": f"{pincode_reject_ok}/{pincode_reject_total}",
            "policy_violations": policy_violations,
            "rescued_count": rescued_count,
            "total_cost_inr": round(total_cost_inr, 4),
            "cost_per_rescued_inr": round(total_cost_inr / rescued_count, 4) if rescued_count else 0.0,
            "by_action": {k: f"{v[0]}/{v[1]}" for k, v in sorted(by_action_stats.items())},
            "errors_by_action": dict(errors_by_action),
            "errors_by_lang": dict(errors_by_lang),
            "sample_errors": sample_errors,
        }
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return report


if __name__ == "__main__":
    default_path = Path(
        sys.argv[1]
        if len(sys.argv) > 1
        else r"C:\Users\arshi\.gemini\antigravity\brain\51cccc43-a026-422a-92f7-ded39da868a2\scratch\pilot_pack\sample_conversations.jsonl"
    )
    asyncio.run(run_eval(default_path))
