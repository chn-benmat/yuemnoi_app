import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.application.services.conversation_context import message_source_id
from app.application.skills.understand import UnderstandSkill
from app.domain.entities.chat_result import QuestionnaireAnswer, SessionContext
from app.domain.entities.clarification import ChoiceOption, QuestionStep
from app.domain.entities.understanding import Goal, MaterialUnknown, SourcedFact, Understanding
from app.domain.exceptions import GuidanceGenerationError
from app.domain.interfaces.generation_stage import CURRENT_GENERATION, GenerationRequest, Provenance, generation_stage
from app.infrastructure.knowledge.skill_document_repository import SkillDocumentRepository
from tests.fakes.fake_llm import FakeLLM
from tests.fakes.fixtures import StubDocs, make_context, make_request

ROOT = Path(__file__).resolve().parents[3]
MESSAGE = "อยากเช่ากล้องไปถ่ายงานแต่ง"


def _understanding(**changes) -> Understanding:
    values = dict(
        restated_need="อยากเช่ากล้องไปถ่ายงานแต่ง",
        goals=[Goal(kind="equipment_select", target="กล้อง")],
        known_facts=[SourcedFact(dimension="intended_use", value="ถ่ายงานแต่ง",
                                 source_message_ids=[message_source_id("user", MESSAGE)])],
        constraints=[], material_unknowns=[], ambiguity=[], categories=["กล้อง"],
        budget=None, search_query=None, clarification_declined=False, topic_changed=False)
    values.update(changes)
    return Understanding(**values)


@pytest.fixture
def ctx():
    return make_context(make_request(MESSAGE))


@pytest.fixture
def fake_llm():
    return FakeLLM([_understanding()])


@pytest.fixture
def docs():
    # ใช้ไฟล์คำสั่งจริง (draft) เพื่อยืนยันว่า skill อ่าน understand.json ได้; conftest เปิดโหมด draft ไว้
    return SkillDocumentRepository.from_environment(ROOT / "knowledge" / "persona.json", ROOT / "knowledge" / "skills")


def _error_types(error: ValidationError) -> set[str]:
    return {entry["type"] for entry in error.errors()}


async def test_understand_prompt_contains_categories_not_items(ctx, fake_llm, docs):
    await UnderstandSkill(fake_llm, docs, 0.1).run(ctx)
    p = json.loads(fake_llm.calls[0]["prompt"])
    assert p["categories"] == ctx.categories and "equipment" not in p
    assert p["current_message"] == {"id": message_source_id("user", MESSAGE), "content": MESSAGE}
    assert p["knowledge_index"] == ctx.knowledge_index
    assert {"conversation", "answered_values", "client_context", "questionnaire_skipped",
            "questionnaire_complete"} <= p.keys()
    assert "review_feedback" not in p


async def test_understand_uses_planning_stage(ctx, fake_llm, docs):
    result = await UnderstandSkill(fake_llm, docs, 0.1).run(ctx)
    assert fake_llm.calls[0]["stage"] == "planning"
    assert fake_llm.calls[0]["system_instruction"] == docs.system_instruction("understand")
    assert result.provenance.model == "fake-a"
    assert result.output.restated_need == "อยากเช่ากล้องไปถ่ายงานแต่ง"


async def test_understand_request_matches_run_prompt(ctx, fake_llm):
    skill = UnderstandSkill(fake_llm, StubDocs(), 0.1)
    preview = skill.request(ctx, feedback={"issues": ["goal_missing"]})
    await skill.run(ctx, feedback={"issues": ["goal_missing"]})
    assert isinstance(preview, GenerationRequest)
    assert preview.prompt == fake_llm.calls[0]["prompt"]
    assert preview.system_instruction == "instruction:understand" and preview.temperature == 0.1
    assert json.loads(preview.prompt)["review_feedback"] == {"issues": ["goal_missing"]}


async def test_understand_rejects_unknown_category(ctx, docs):
    llm = FakeLLM([_understanding(categories=["โดรน"])])
    with pytest.raises(ValidationError) as error:
        await UnderstandSkill(llm, docs, 0.1).run(ctx)
    assert "understand_unknown_category" in _error_types(error.value)


async def test_understand_rejects_fact_from_unknown_message(ctx, docs):
    fact = SourcedFact(dimension="intended_use", value="ถ่ายงานแต่ง", source_message_ids=["h99"])
    llm = FakeLLM([_understanding(known_facts=[fact])])
    with pytest.raises(ValidationError) as error:
        await UnderstandSkill(llm, docs, 0.1).run(ctx)
    assert "understand_unknown_source_message" in _error_types(error.value)


async def test_understand_accepts_history_and_answer_sources(docs):
    question = QuestionStep(id="b:q1", dimension="intended_use", title="ใช้ทำอะไร", options=["งานแต่ง"],
                            choices=[ChoiceOption(id="c1", label="งานแต่ง", action_value="wedding")])
    request = make_request(MESSAGE, history=[("user", "สวัสดี"), ("assistant", "สวัสดีค่ะ")], session_id="s1",
                           context=SessionContext(session_id="s1", user_goal="เช่ากล้อง", questions=[question]),
                           questionnaire_answers=[QuestionnaireAnswer(question_id="b:q1", option_id="c1")])
    context = make_context(request)
    fact = SourcedFact(dimension="intended_use", value="งานแต่ง", source_message_ids=["h0", "answers"])
    llm = FakeLLM([_understanding(known_facts=[fact])])
    await UnderstandSkill(llm, docs, 0.1).run(context)
    prompt = json.loads(llm.calls[0]["prompt"])
    assert prompt["answered_values"] == [{"question_id": "b:q1", "dimension": "intended_use", "label": "งานแต่ง",
                                          "value": "wedding", "source_id": "answers"}]
    assert prompt["questionnaire_complete"] is True and prompt["client_context"]["id"] == "context"
    assert [m["id"] for m in prompt["conversation"]] == ["h0", "h1"]


async def test_understand_external_goal_requires_query(ctx, docs):
    llm = FakeLLM([_understanding(goals=[Goal(kind="external_knowledge", target="เซนเซอร์ฟูลเฟรม")])])
    with pytest.raises(ValidationError) as error:
        await UnderstandSkill(llm, docs, 0.1).run(ctx)
    assert "understand_external_goal_requires_search_query" in _error_types(error.value)


async def test_understand_skip_forces_declined(docs):
    context = make_context(make_request(MESSAGE, questionnaire_skipped=True))
    llm = FakeLLM([_understanding(clarification_declined=False)])
    with pytest.raises(ValidationError) as error:
        await UnderstandSkill(llm, docs, 0.1).run(context)
    assert "understand_skip_must_decline_clarification" in _error_types(error.value)
    assert json.loads(llm.calls[0]["prompt"])["questionnaire_skipped"] is True


async def test_understand_rejects_known_dimension_listed_as_unknown(ctx, docs):
    unknown = MaterialUnknown(dimension="intended_use", why_it_changes_the_answer="งานต่างกันใช้กล้องต่างกัน")
    llm = FakeLLM([_understanding(material_unknowns=[unknown])])
    with pytest.raises(ValidationError) as error:
        await UnderstandSkill(llm, docs, 0.1).run(ctx)
    assert "understand_dimension_both_known_and_unknown" in _error_types(error.value)


async def test_understanding_requires_a_goal():
    with pytest.raises(ValidationError):
        _understanding(goals=[])


async def test_run_requires_provenance(ctx):
    class SilentLLM:
        """จำลอง adapter ที่ไม่บอกว่าโมเดลใดตอบ ทำให้ review เลือกโมเดลอิสระไม่ได้"""
        async def generate_structured(self, prompt, schema, system_instruction=None, temperature=None):
            return schema.model_validate(_understanding().model_dump())

    with pytest.raises(GuidanceGenerationError) as error:
        await UnderstandSkill(SilentLLM(), StubDocs(), 0.1).run(ctx)
    assert error.value.code == "review_provenance_unavailable"


async def test_run_enforces_contract_on_unvalidated_adapter(ctx):
    class LooseLLM:
        """adapter ที่คืนผลโดยไม่ใช้ schema ที่ได้รับ skill ต้องตรวจเองซ้ำ"""
        async def generate_structured(self, prompt, schema, system_instruction=None, temperature=None):
            CURRENT_GENERATION.get().provenance = Provenance("fake", "fake-a")
            return _understanding(categories=["โดรน"])

    with pytest.raises(GuidanceGenerationError) as error:
        await UnderstandSkill(LooseLLM(), StubDocs(), 0.1).run(ctx)
    assert error.value.code == "understand_structured_contract_violation"


async def test_fake_llm_review_stage_uses_independent_model():
    llm = FakeLLM([_understanding(), RuntimeError("boom")])
    with generation_stage("review") as capture:
        await llm.generate_structured("p", Understanding)
    assert capture.provenance.model == "fake-b"
    with pytest.raises(RuntimeError):
        await llm.generate_structured("p", Understanding)


async def test_client_context_is_a_citable_source():
    question = QuestionStep(id="b:q1", dimension="intended_use", title="ใช้ทำอะไร", options=["งานแต่ง"],
                            choices=[ChoiceOption(id="c1", label="งานแต่ง", action_value="wedding")])
    request = make_request(MESSAGE, session_id="s1",
                           context=SessionContext(session_id="s1", user_goal="เช่ากล้อง", questions=[question]))
    context = make_context(request)
    assert "context" in context.source_ids
    fact = SourcedFact(dimension="user_goal", value="เช่ากล้อง", source_message_ids=["context"])
    llm = FakeLLM([_understanding(known_facts=[fact])])
    result = await UnderstandSkill(llm, StubDocs(), 0.1).run(context)
    assert result.output.known_facts == [fact]
    assert json.loads(llm.calls[0]["prompt"])["client_context"]["id"] == "context"


def test_context_source_absent_without_client_context(ctx):
    assert "context" not in ctx.source_ids


def test_understand_instruction_names_fact_fields_and_declined_flag(docs):
    instruction = docs.system_instruction("understand")
    for field in ("clarification_declined", "topic_changed", "dimension", "value", "source_message_ids", "\"context\""):
        assert field in instruction


# ---------- หน่วยงบผูกกับหน่วยเรตจริงของ catalog ----------

_UNITS = ({"unit": "daily", "label": "วัน"}, {"unit": "hourly", "label": "ชั่วโมง"})


async def test_understand_prompt_lists_catalog_units_with_labels(fake_llm, docs):
    ctx = make_context(make_request(MESSAGE), catalog_units=_UNITS)
    await UnderstandSkill(fake_llm, docs, 0.1).run(ctx)
    assert json.loads(fake_llm.calls[0]["prompt"])["catalog_units"] == [dict(unit) for unit in _UNITS]


def test_understand_budget_units_must_be_catalog_units():
    from app.domain.entities.understanding import BudgetConstraint
    skill = UnderstandSkill(FakeLLM([]), StubDocs(), 0.1)
    ctx = make_context(make_request(MESSAGE), catalog_units=_UNITS)
    schema = skill.request(ctx).schema
    for units in ([], ["daily"]):
        value = _understanding(budget=BudgetConstraint(maximum=300, units=units)).model_dump()
        assert schema.model_validate(value).budget.units == units
    with pytest.raises(ValidationError):
        schema.model_validate(_understanding(budget=BudgetConstraint(maximum=300, units=["ต่อเดือน"])).model_dump())
    # validator ตรวจซ้ำได้เองแม้ adapter ไม่ใช้ schema ที่ผูก enum
    from app.application.services.catalog_guidance import validated_schema
    loose = validated_schema(Understanding, lambda output: skill.validate(output, ctx))
    with pytest.raises(ValidationError) as error:
        loose.model_validate(_understanding(budget=BudgetConstraint(maximum=300, units=["weekly"])).model_dump())
    assert "understand_unknown_budget_unit" in _error_types(error.value)
