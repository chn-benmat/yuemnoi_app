import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import get_args

import pytest
from pydantic import ValidationError

from app.domain.interfaces.generation_stage import Stage, generation_stage
from app.infrastructure.llm.groq_client import GroqClient
from app.infrastructure.llm.quota import PersistentQuotaGovernor, QuotaGovernor
from app.infrastructure.runtime.schema import QuotaPolicy, RuntimeDocument
from tests.fakes.approval import as_draft, assert_pending_or_approved

RUNTIME_PATH = Path(__file__).resolve().parents[2] / "config" / "ai_runtime.json"


def _repository_runtime():
    with RUNTIME_PATH.open(encoding="utf-8") as handle:
        return json.load(handle)


@pytest.fixture
def runtime_dict():
    # ใช้เนื้อหาจริงของไฟล์ในรูป draft เสมอ test ที่แก้ค่าจึงไม่ชน digest เมื่อเจ้าของอนุมัติไฟล์แล้ว
    return as_draft(_repository_runtime())


def test_runtime_accepts_skill_pipeline_sections(runtime_dict):
    doc = RuntimeDocument.model_validate(runtime_dict)
    # เจ้าของเลือกใช้ skill pipeline + persona เมื่อ 2026-11-30 หลังประเมินจริง
    assert doc.pipeline == "skills"
    assert doc.retrieve.max_candidates == 25 and doc.retrieve.description_characters == 600
    # เจ้าของอาจลด depth เป็น basic ก่อนอนุมัติได้ (ดู README) จึงตรวจเพียงว่าเป็นค่าที่รองรับ
    assert doc.search.depth in ("basic", "advanced") and doc.search.max_results == 5
    assert doc.search.cache_ttl_seconds == 21600
    assert doc.search.preferred_domains == ()
    assert doc.stages.planning.reasoning_effort == "medium"
    # shortlist รับขั้นตรวจคำอ้าง จึงเรียงโมเดลผู้ตรวจลำดับเดียวกับ review (final review 2026-12-01 ข้อ 1)
    assert doc.stages.shortlist.profiles[0] == doc.stages.review.profiles[0]
    assert doc.stages.shortlist.reasoning_effort == "low"
    assert doc.general.logical_calls == 5 and doc.equipment.logical_calls == 6


def test_equipment_logical_calls_allow_six(runtime_dict):
    runtime_dict["equipment"]["logical_calls"] = 6
    assert RuntimeDocument.model_validate(runtime_dict).equipment.logical_calls == 6
    runtime_dict["equipment"]["logical_calls"] = 7
    with pytest.raises(ValidationError):
        RuntimeDocument.model_validate(runtime_dict)


def test_quota_matches_console(runtime_dict):
    doc = RuntimeDocument.model_validate(runtime_dict)
    q = {p.id: p.quota for p in doc.providers}
    assert q["groq-primary"].requests_per_window == 1000 and q["groq-primary"].tokens_per_window == 250000
    assert q["groq-fallback-1"].tokens_per_window == 250000
    assert q["groq-fallback-2"].tokens_per_window == 282000
    assert all(quota.requests_per_day == 500000 and quota.window_seconds == 60 for quota in q.values())
    assert all(quota.tokens_per_day is None for quota in q.values())


def test_shortlist_route_must_name_known_profiles(runtime_dict):
    runtime_dict["stages"]["shortlist"]["profiles"] = ["unknown-profile"]
    with pytest.raises(ValidationError):
        RuntimeDocument.model_validate(runtime_dict)


def test_stage_literal_includes_shortlist():
    assert get_args(Stage) == ("planning", "shortlist", "evidence", "review", "repair")


# --- workflow อนุมัติ: ฉบับร่างใช้ได้เฉพาะเมื่อเปิด flag และฉบับอนุมัติต้องมี digest ตรง ---

def test_runtime_file_is_draft_or_validly_approved():
    assert_pending_or_approved(_repository_runtime(), RuntimeDocument)


def test_draft_runtime_rejected_without_flag(runtime_dict, monkeypatch):
    monkeypatch.delenv("AI_ALLOW_DRAFT_DOCUMENTS", raising=False)
    with pytest.raises(ValidationError):
        RuntimeDocument.model_validate(runtime_dict)


def test_draft_cannot_be_production_enabled(runtime_dict):
    runtime_dict["production_enabled"] = True
    with pytest.raises(ValidationError):
        RuntimeDocument.model_validate(runtime_dict)


def _approved(runtime_dict):
    draft = RuntimeDocument.model_validate(runtime_dict)
    approved = dict(runtime_dict, status="approved", production_enabled=True)
    approved["approval"] = dict(runtime_dict["approval"], approved_by="owner-under-test",
                                approved_at="2026-11-29T00:00:00+00:00",
                                content_sha256=draft.digest_when_approved())
    return approved


def test_owner_digest_approves_exact_content(runtime_dict, monkeypatch):
    approved = _approved(runtime_dict)
    monkeypatch.delenv("AI_ALLOW_DRAFT_DOCUMENTS", raising=False)
    doc = RuntimeDocument.model_validate(approved)
    assert doc.status == "approved" and doc.approval.approved_by == "owner-under-test"
    approved["general"] = dict(approved["general"], logical_calls=4)
    with pytest.raises(ValidationError):
        RuntimeDocument.model_validate(approved)


def test_approved_status_needs_real_approval(runtime_dict):
    runtime_dict["status"] = "approved"
    runtime_dict["production_enabled"] = True
    with pytest.raises(ValidationError):
        RuntimeDocument.model_validate(runtime_dict)


# --- reasoning effort ต่อ stage ---

def _groq(doc):
    configuration = SimpleNamespace(
        GROQ_API_KEY="unused", GROQ_PRIMARY_MODEL="primary-model", GROQ_FALLBACK_MODEL_1="fallback-1-model",
        GROQ_FALLBACK_MODEL_2="fallback-2-model", GUIDANCE_TEMPERATURE=0.1, STRUCTURED_MAX_OUTPUT_TOKENS=100)
    return GroqClient(api_key="unused", runtime=doc, configuration=configuration)


def test_stage_reasoning_overrides_profile_effort():
    assert GroqClient.select_reasoning_effort(stage_effort="medium", profile_effort="low") == "medium"
    assert GroqClient.select_reasoning_effort(stage_effort=None, profile_effort="low") == "low"
    # โมเดลที่ปิด reasoning ไว้ (none) รับระดับ low/medium/high ไม่ได้ จึงคงค่าของ profile
    assert GroqClient.select_reasoning_effort(stage_effort="medium", profile_effort="none") == "none"
    assert GroqClient.select_reasoning_effort(stage_effort="medium", profile_effort=None) is None


def test_groq_payload_uses_current_stage_reasoning(runtime_dict):
    # ทดสอบกลไก override ด้วย medium เสมอ เพราะเจ้าของอาจตั้ง planning กลับเป็น low ในไฟล์จริงก่อนอนุมัติ
    runtime_dict["stages"]["planning"]["reasoning_effort"] = "medium"
    client = _groq(RuntimeDocument.model_validate(runtime_dict))
    assert client.build_payload("primary-model", "hi")["reasoning_effort"] == "low"
    with generation_stage("planning"):
        assert client.build_payload("primary-model", "hi")["reasoning_effort"] == "medium"
        assert client.build_payload("fallback-2-model", "hi")["reasoning_effort"] == "none"
    with generation_stage("evidence"):
        assert client.build_payload("primary-model", "hi")["reasoning_effort"] == "low"


# --- quota รายวันแบบไม่จำกัด ---

def _policy(**changes):
    values = dict(bucket="b", authority="configured", requests_per_window=10, tokens_per_window=1000,
                  window_seconds=60.0, requests_per_day=100, tokens_per_day=None, day_seconds=86400.0)
    values.update(changes)
    return QuotaPolicy.model_validate(values)


def test_unlimited_daily_tokens_only_bound_by_window():
    clock = [0.0]
    governor = QuotaGovernor([_policy()], clock=lambda: clock[0])

    async def run():
        admitted = 0
        for minute in range(5):
            clock[0] = minute * 61.0
            permit = await governor.reserve("b", 900)
            assert permit is not None
            await governor.finish(permit, None)
            admitted += 900
        assert governor.retry_after("b", 900) == 60.0
        clock[0] += 61.0
        assert governor.retry_after("b", 900) == 0
        assert not governor.cost_exceeds_capacity("b", 1000)
        assert governor.cost_exceeds_capacity("b", 1001)
        return admitted

    assert asyncio.run(run()) == 4500


def test_provider_ledger_survives_console_quota_update(tmp_path):
    # ledger เดิมเก็บเพดานเก่า โหมด provider ไม่ใช้ตัวเลขนี้ตัดสิน จึงต้องโหลดต่อได้และคงประวัติ
    old = _policy(authority="provider", requests_per_window=30, tokens_per_window=8000,
                  requests_per_day=1000, tokens_per_day=200000)
    path = tmp_path / "ledger.json"
    record = {"bucket": "b", "sent": True, "started": time.time() - 10, "tokens": 5, "pending": False, "reservation_id": "r1"}
    path.write_text(json.dumps({"version": 1, "buckets": {"b": {
        "policy": old.model_dump(mode="json"), "records": [record], "cooldown_until": 0, "observed_tokens": None,
        "observed_requests": None, "tokens_reset": 0, "requests_reset": 0, "token_limit": None,
        "request_limit": None, "cooldown_reported": True}}}), encoding="utf-8")
    new = _policy(authority="provider", requests_per_window=1000, tokens_per_window=250000,
                  requests_per_day=500000, tokens_per_day=None)
    governor = PersistentQuotaGovernor([new], path, lock_timeout_seconds=1, poll_seconds=0.01)
    governor._transaction(lambda: None)
    stored = json.loads(path.read_text(encoding="utf-8"))["buckets"]["b"]
    assert stored["policy"]["tokens_per_day"] is None
    assert [r["reservation_id"] for r in stored["records"]] == ["r1"]


def test_configured_ledger_still_rejects_changed_limits(tmp_path):
    from app.core.exceptions import RuntimeConfigurationException
    path = tmp_path / "ledger.json"
    path.write_text(json.dumps({"version": 1, "buckets": {"b": {
        "policy": _policy(tokens_per_day=200000).model_dump(mode="json"), "records": [], "cooldown_until": 0,
        "observed_tokens": None, "observed_requests": None, "tokens_reset": 0, "requests_reset": 0,
        "token_limit": None, "request_limit": None, "cooldown_reported": True}}}), encoding="utf-8")
    governor = PersistentQuotaGovernor([_policy()], path, lock_timeout_seconds=1, poll_seconds=0.01)
    with pytest.raises(RuntimeConfigurationException):
        governor._transaction(lambda: None)


def test_approval_state_check_covers_approved_runtime(runtime_dict):
    assert_pending_or_approved(_approved(runtime_dict), RuntimeDocument)
    assert_pending_or_approved(runtime_dict, RuntimeDocument)
