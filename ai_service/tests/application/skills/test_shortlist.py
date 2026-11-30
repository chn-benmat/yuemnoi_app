import json

import pytest
from pydantic import ValidationError

from app.application.skills.shortlist import Shortlist, ShortlistInput, ShortlistReason, ShortlistSkill
from app.domain.entities.candidate import CandidateRecord
from app.domain.entities.understanding import Goal, Understanding
from tests.fakes.fake_llm import FakeLLM
from tests.fakes.fixtures import StubDocs



def _understanding() -> Understanding:
    return Understanding(
        restated_need="อยากเช่ากล้องไปถ่ายงานแต่ง", goals=[Goal(kind="equipment_select", target="กล้อง")],
        known_facts=[], constraints=[], material_unknowns=[], ambiguity=[], categories=["กล้อง"],
        budget=None, search_query=None, clarification_declined=False, topic_changed=False)


def _records(count: int = 4) -> list[CandidateRecord]:
    return [CandidateRecord(id=f"i{n}", name=f"สินค้า {n}", category="กล้อง", description=f"รายละเอียด {n}",
                            rates={"daily": 100.0 * n}) for n in range(1, count + 1)]


def _inputs(limit: int = 2, count: int = 4) -> ShortlistInput:
    return ShortlistInput(understanding=_understanding(), records=_records(count), limit=limit)


def _error_types(error: ValidationError) -> set[str]:
    return {entry["type"] for entry in error.errors()}


async def test_shortlist_stage_is_shortlist():
    llm = FakeLLM([Shortlist(item_ids=["i2", "i1"], reasons=[ShortlistReason(item_id="i2", reason="ตรงงาน")])])
    result = await ShortlistSkill(llm, StubDocs(), 0.1).run(_inputs())
    assert ShortlistSkill.stage == "shortlist" and llm.calls[0]["stage"] == "shortlist"
    assert llm.calls[0]["system_instruction"] == "instruction:shortlist"
    assert result.output.item_ids == ["i2", "i1"] and result.provenance.model == "fake-a"


async def test_shortlist_prompt_carries_need_limit_and_records():
    llm = FakeLLM([Shortlist(item_ids=["i1"], reasons=[])])
    await ShortlistSkill(llm, StubDocs(), 0.1).run(_inputs(limit=3))
    prompt = json.loads(llm.calls[0]["prompt"])
    assert prompt["limit"] == 3
    assert prompt["understanding"]["restated_need"] == "อยากเช่ากล้องไปถ่ายงานแต่ง"
    assert [record["id"] for record in prompt["candidates"]] == ["i1", "i2", "i3", "i4"]
    assert prompt["candidates"][0] == {"id": "i1", "name": "สินค้า 1", "category": "กล้อง",
                                       "description": "รายละเอียด 1", "rates": {"daily": 100.0}, "damage_terms": ""}


def test_shortlist_rejects_unknown_ids():
    inputs = _inputs()
    skill = ShortlistSkill(FakeLLM([]), StubDocs(), 0.1)
    schema = skill.request(inputs).schema
    with pytest.raises(ValidationError):
        schema.model_validate({"item_ids": ["i1", "ghost"], "reasons": []})
    # validator ตรวจซ้ำแม้ schema ไม่ได้ผูก Literal ไว้ (เช่น adapter ที่ไม่ใช้ schema ที่ส่งไป)
    from app.application.services.catalog_guidance import validated_schema
    loose = validated_schema(Shortlist, lambda output: skill.validate(output, inputs))
    with pytest.raises(ValidationError) as error:
        loose.model_validate({"item_ids": ["i1", "ghost"], "reasons": []})
    assert "shortlist_unknown_item" in _error_types(error.value)


def test_shortlist_schema_binds_record_ids():
    schema = ShortlistSkill(FakeLLM([]), StubDocs(), 0.1).request(_inputs()).schema
    item_schema = schema.model_json_schema()["properties"]["item_ids"]["items"]
    assert set(item_schema["enum"]) == {"i1", "i2", "i3", "i4"}


def test_shortlist_respects_limit():
    schema = ShortlistSkill(FakeLLM([]), StubDocs(), 0.1).request(_inputs(limit=2)).schema
    with pytest.raises(ValidationError) as error:
        schema.model_validate({"item_ids": ["i1", "i2", "i3"], "reasons": []})
    assert "shortlist_limit_exceeded" in _error_types(error.value)
    with pytest.raises(ValidationError) as error:
        schema.model_validate({"item_ids": [], "reasons": []})
    assert "shortlist_empty" in _error_types(error.value)
    assert schema.model_validate({"item_ids": ["i1", "i2"], "reasons": []}).item_ids == ["i1", "i2"]


def test_shortlist_rejects_duplicate_ids():
    schema = ShortlistSkill(FakeLLM([]), StubDocs(), 0.1).request(_inputs(limit=3)).schema
    with pytest.raises(ValidationError) as error:
        schema.model_validate({"item_ids": ["i1", "i1"], "reasons": []})
    assert "shortlist_duplicate_item" in _error_types(error.value)


async def test_shortlist_invalid_model_output_surfaces_as_error():
    llm = FakeLLM([Shortlist(item_ids=["i1", "i2", "i3"], reasons=[])])
    with pytest.raises(ValidationError):
        await ShortlistSkill(llm, StubDocs(), 0.1).run(_inputs(limit=2))


@pytest.mark.parametrize("limit,count", [(0, 3), (2, 0)])
def test_shortlist_input_rejects_impossible_request(limit, count):
    with pytest.raises(ValueError):
        _inputs(limit=limit, count=count)


def test_shortlist_reasons_must_belong_to_selected_items():
    schema = ShortlistSkill(FakeLLM([]), StubDocs(), 0.1).request(_inputs(limit=2)).schema
    with pytest.raises(ValidationError) as error:
        schema.model_validate({"item_ids": ["i1"], "reasons": [{"item_id": "i2", "reason": "ไม่ได้เลือก"}]})
    assert "shortlist_reason_for_unselected_item" in _error_types(error.value)
    with pytest.raises(ValidationError):
        schema.model_validate({"item_ids": ["i1"], "reasons": [{"item_id": "ghost", "reason": "แต่งขึ้น"}]})
    reason_schema = schema.model_json_schema()["$defs"]["BoundShortlistReason"]["properties"]["item_id"]
    assert set(reason_schema["enum"]) == {"i1", "i2", "i3", "i4"}
