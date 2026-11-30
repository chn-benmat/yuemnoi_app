import json

import pytest
from pydantic import ValidationError

from app.application.services.catalog_guidance import validated_schema
from app.application.skills.clarify import ClarifyInput, ClarifyOutput, ClarifySkill
from app.domain.entities.candidate import CandidateRecord
from app.domain.entities.catalog_guidance import GuidancePolicy, QuestionnaireChoicePolicy
from app.domain.entities.understanding import Goal, MaterialUnknown, Understanding
from tests.fakes.fake_llm import FakeLLM
from tests.fakes.fixtures import StubDocs

POLICY = GuidancePolicy(
    max_questions=3, max_options=5, title_max_characters=80, option_max_characters=80, max_items=3,
    generation_attempts=2, temperature=0.1,
    choice_policy=QuestionnaireChoicePolicy(regular_min=3, regular_max=4, budget_choices_per_period=2,
                                            budget_period_labels=["วัน", "ชั่วโมง"]))


def _understanding(*dimensions: str) -> Understanding:
    return Understanding(
        restated_need="อยากเช่ากล้องไปถ่ายงานแต่ง", goals=[Goal(kind="equipment_select", target="กล้อง")],
        known_facts=[], constraints=[],
        material_unknowns=[MaterialUnknown(dimension=d, why_it_changes_the_answer=f"เปลี่ยนคำตอบ {d}")
                           for d in dimensions],
        ambiguity=[], categories=["กล้อง"], budget=None, search_query=None, clarification_declined=False, topic_changed=False)


def _records(count: int = 4) -> list[CandidateRecord]:
    return [CandidateRecord(id=f"i{n}", name=f"สินค้า {n}", category="กล้อง", description=f"รายละเอียดกล้อง {n}",
                            rates={"daily": 100.0 * n}) for n in range(1, count + 1)]


def _inputs(*dimensions: str, count: int = 4, answered=()) -> ClarifyInput:
    return ClarifyInput(understanding=_understanding(*(dimensions or ("usage",))), candidates=_records(count),
                        answered_dimensions=set(answered))


def _choice(n, items, label=None):
    return {"id": f"c{n}", "label": label or f"แบบที่ {n}", "value": label or f"แบบที่ {n}",
            "supporting_item_ids": list(items)}


def _usage_question(item_sets=(("i1",), ("i2",), ("i3", "i4")), dimension="usage", qid="q1"):
    return {"id": qid, "dimension": dimension, "title": "จะใช้กล้องถ่ายแบบไหน",
            "choices": [_choice(n, items) for n, items in enumerate(item_sets, 1)],
            "unrestricted_choice": None, "branches": []}


def _budget_question(unrestricted=True, qid="q2"):
    labels = ["ไม่เกิน 300 บาทต่อวัน", "ไม่เกิน 600 บาทต่อวัน", "ไม่เกิน 50 บาทต่อชั่วโมง", "ไม่เกิน 100 บาทต่อชั่วโมง"]
    return {"id": qid, "dimension": "budget_max", "title": "งบสูงสุดเท่าไร",
            "choices": [_choice(n, [], label) for n, label in enumerate(labels, 1)],
            "unrestricted_choice": _choice(9, [], "ไม่จำกัดงบ") if unrestricted else None, "branches": []}


def _output(*questions) -> dict:
    return {"message": "ขอถามเพิ่มนิดหน่อยเพื่อเลือกให้ตรงงาน", "questions": list(questions)}


def _skill(llm=None) -> ClarifySkill:
    return ClarifySkill(llm or FakeLLM([]), StubDocs(), 0.1, policy=POLICY)


def _error_types(error: ValidationError) -> set[str]:
    return {entry["type"] for entry in error.errors()}


def _reject(inputs: ClarifyInput, output: dict) -> set[str]:
    with pytest.raises(ValidationError) as error:
        _skill().request(inputs).schema.model_validate(output)
    return _error_types(error.value)


def test_clarify_skipped_when_fewer_than_two_candidates():
    skill = _skill()
    assert not skill.should_run(_inputs("usage", count=1))
    assert not skill.should_run(_inputs("usage", count=0))
    # งบยังถามได้แม้มีสินค้าไม่ถึงสองชิ้น เพราะไม่ใช่การเลือกสินค้า
    assert skill.should_run(_inputs("usage", "budget_max", count=1))
    assert skill.should_run(_inputs("usage", count=2))


def test_clarify_skipped_without_open_unknowns():
    skill = _skill()
    no_unknowns = ClarifyInput(understanding=_understanding(), candidates=_records(), answered_dimensions=set())
    assert not skill.should_run(no_unknowns)
    assert not skill.should_run(_inputs("usage", answered=("usage",)))


async def test_clarify_runs_in_evidence_stage_and_returns_output():
    llm = FakeLLM([ClarifyOutput.model_validate(_output(_usage_question()))])
    result = await _skill(llm).run(_inputs("usage"))
    assert ClarifySkill.stage == "evidence" and llm.calls[0]["stage"] == "evidence"
    assert llm.calls[0]["system_instruction"] == "instruction:clarify"
    assert result.output.questions[0].dimension == "usage"


async def test_clarify_rejects_choice_without_supporting_items():
    types = _reject(_inputs("usage"), _output(_usage_question(item_sets=(("i1",), (), ("i3",)))))
    assert "clarify_choice_requires_supporting_items" in types


async def test_clarify_rejects_choice_ids_outside_candidates():
    inputs = _inputs("usage")
    output = _output(_usage_question(item_sets=(("i1",), ("ghost",), ("i3",))))
    with pytest.raises(ValidationError):
        _skill().request(inputs).schema.model_validate(output)
    # validator ตรวจซ้ำแม้ schema ไม่ได้ผูก Literal (adapter ที่ไม่ใช้ schema ที่ส่งไป)
    skill = _skill()
    loose = validated_schema(ClarifyOutput, lambda o: skill.validate(o, inputs))
    with pytest.raises(ValidationError) as error:
        loose.model_validate(output)
    assert "clarify_choice_item_outside_candidates" in _error_types(error.value)


def test_clarify_schema_binds_candidate_ids_and_open_dimensions():
    document = _skill().request(_inputs("usage", "budget_max", answered=("budget_max",))).schema.model_json_schema()
    defs = document["$defs"]
    assert defs["BoundQuestionChoice"]["properties"]["supporting_item_ids"]["items"]["enum"] == ["i1", "i2", "i3", "i4"]
    # dimension ที่ตอบแล้วถูกตัดออก เหลือค่าเดียว pydantic จึงเขียนเป็น const
    assert defs["BoundPlannedQuestion"]["properties"]["dimension"]["const"] == "usage"


async def test_clarify_rejects_choices_with_identical_item_sets():
    # ทุกช้อยส์นำไปสู่ของชุดเดียวกัน คำถามไม่ช่วยตัดสินใจ (ช้อยส์บางข้อซ้ำกันได้ถ้ายังแยกผู้สมัครได้)
    types = _reject(_inputs("usage"), _output(_usage_question(item_sets=(("i1", "i2"), ("i2", "i1"), ("i1", "i2")))))
    assert "clarify_choices_lead_to_same_items" in types


async def test_clarify_rejects_question_for_answered_dimension():
    inputs = _inputs("usage", "lens", answered=("lens",))
    # schema ผูก dimension เป็น enum จึงตัด dimension ที่ตอบแล้วตั้งแต่ decoding
    with pytest.raises(ValidationError):
        _skill().request(inputs).schema.model_validate(
            _output(_usage_question(), _usage_question(dimension="lens", qid="q2")))
    loose = validated_schema(ClarifyOutput, lambda o: _skill().validate(o, inputs))
    with pytest.raises(ValidationError) as error:
        loose.model_validate(_output(_usage_question(dimension="lens")))
    assert "clarify_question_dimension_not_open" in _error_types(error.value)


async def test_clarify_rejects_dimension_outside_material_unknowns():
    inputs = _inputs("usage")
    loose = validated_schema(ClarifyOutput, lambda o: _skill().validate(o, inputs))
    with pytest.raises(ValidationError) as error:
        loose.model_validate(_output(_usage_question(dimension="color")))
    assert "clarify_question_dimension_not_open" in _error_types(error.value)


async def test_clarify_must_cover_every_open_dimension():
    types = _reject(_inputs("usage", "budget_max"), _output(_usage_question()))
    assert "clarify_questionnaire_must_cover_open_dimensions" in types


async def test_clarify_prompt_includes_candidate_descriptions():
    fake_llm = FakeLLM([ClarifyOutput.model_validate(_output(_usage_question()))])
    await _skill(fake_llm).run(_inputs("usage", "lens", answered=("lens",)))
    prompt = json.loads(fake_llm.calls[0]["prompt"])
    assert prompt["candidates"][0]["description"] == "รายละเอียดกล้อง 1"
    assert prompt["candidates"][0]["rates"] == {"daily": 100.0}
    assert prompt["understanding"]["restated_need"] == "อยากเช่ากล้องไปถ่ายงานแต่ง"
    assert prompt["open_dimensions"] == ["usage"] and prompt["answered_dimensions"] == ["lens"]
    assert prompt["limits"]["choice_policy"]["budget_period_labels"] == ["วัน", "ชั่วโมง"]


async def test_clarify_budget_question_keeps_unrestricted_choice():
    inputs = _inputs("usage", "budget_max")
    assert "plan_budget_requires_an_unrestricted_choice" in _reject(
        inputs, _output(_usage_question(), _budget_question(unrestricted=False)))
    schema = _skill().request(inputs).schema
    output = schema.model_validate(_output(_usage_question(), _budget_question()))
    # ช้อยส์งบไม่ต้องอ้างสินค้า และช้อยส์ไม่จำกัดยังอยู่ครบ
    assert output.questions[1].unrestricted_choice.label == "ไม่จำกัดงบ"


async def test_clarify_enforces_regular_choice_count():
    types = _reject(_inputs("usage"), _output(_usage_question(item_sets=(("i1",), ("i2",)))))
    assert "plan_question_choice_count_mismatch" in types


async def test_clarify_single_candidate_allows_only_budget_question():
    inputs = _inputs("usage", "budget_max", count=1)
    assert _skill().should_run(inputs)
    loose = validated_schema(ClarifyOutput, lambda o: _skill().validate(o, inputs))
    with pytest.raises(ValidationError) as error:
        loose.model_validate(_output(_usage_question(item_sets=(("i1",), ("i1",), ("i1",)))))
    assert "clarify_question_dimension_not_open" in _error_types(error.value)
    output = _skill().request(inputs).schema.model_validate(_output(_budget_question(qid="q1")))
    assert output.questions[0].dimension == "budget_max"


async def test_clarify_rejects_branch_choices_with_identical_item_sets():
    inputs = _inputs("usage", "lens")
    lens = _usage_question(dimension="lens", qid="q2")
    lens["branches"] = [{"source_question_id": "q1", "source_option_id": f"c{n}", "title": "เลนส์แบบไหน",
                         "choices": [_choice(m, ("i1",)) for m in (1, 2, 3)], "unrestricted_choice": None}
                        for n in (1, 2, 3)]
    assert "clarify_choices_lead_to_same_items" in _reject(inputs, _output(_usage_question(), lens))


def test_clarify_to_question_steps_matches_planner_projection():
    output = ClarifyOutput.model_validate(_output(_usage_question(), _budget_question()))
    steps = ClarifySkill.to_question_steps(output, "batch")
    assert [step.id for step in steps] == ["batch:q1", "batch:q2"]
    assert steps[0].dimension == "usage" and steps[0].total_steps == 2
    assert steps[0].choices[0].action_value == "แบบที่ 1"
    # งบส่ง label ทั้งประโยคเพื่อไม่ให้หน่วยหาย และรวมช้อยส์ไม่จำกัดไว้ท้าย
    assert steps[1].choices[-1].label == "ไม่จำกัดงบ"
    assert steps[1].choices[0].action_value == "ไม่เกิน 300 บาทต่อวัน"


def test_clarify_input_requires_open_dimension_for_schema():
    with pytest.raises(ValueError):
        _skill().request(_inputs("usage", answered=("usage",)))
