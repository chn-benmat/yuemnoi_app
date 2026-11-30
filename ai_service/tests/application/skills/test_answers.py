import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.application.services.catalog_guidance import validated_schema
from app.application.services.catalog_text import render_catalog_text
from app.application.skills.answer import SkillAnswer
from app.application.skills.app_info import AppInfoInput, AppInfoSkill
from app.application.skills.catalog_answer import CatalogAnswerInput, CatalogAnswerSkill
from app.application.skills.converse import ConverseSkill
from app.application.skills.web_research import WebResearchInput, WebResearchSkill
from app.domain.entities.candidate import candidate_record
from app.domain.entities.search_source import SearchOutcome, SearchSource
from app.domain.entities.understanding import Goal, Understanding
from app.infrastructure.knowledge.skill_document_repository import SkillFile
from tests.fakes.approval import assert_pending_or_approved
from tests.fakes.fake_llm import FakeLLM
from tests.fakes.fixtures import StubDocs, make_item

ROOT = Path(__file__).resolve().parents[3]
PRESENTATION = {"currency": "บาท", "amount_format": ",f", "price_template": "{amount} {currency}ต่อ{period}",
                "unit_labels": {"daily": "วัน"}, "status_labels": {"available": "ว่าง"}}


def _understanding(kind: str = "equipment_select", **changes) -> Understanding:
    values = dict(restated_need="อยากเช่ากล้องไปถ่ายงานแต่ง", goals=[Goal(kind=kind, target="กล้อง")], known_facts=[],
                  constraints=[], material_unknowns=[], ambiguity=[], categories=["กล้อง"], budget=None,
                  search_query=None, clarification_declined=False, topic_changed=False)
    values.update(changes)
    return Understanding(**values)


def _items(count: int = 3):
    return [make_item(f"i{n}", rates={"daily": 100 * n}, description=f"รายละเอียด {n}") for n in range(1, count + 1)]


def _search(status: str = "ok", count: int = 2) -> SearchOutcome:
    sources = [SearchSource(title=f"แหล่ง {n}", url=f"https://example.test/{n}", snippet=f"ข้อมูล {n}")
               for n in range(count)] if status == "ok" else []
    return SearchOutcome(status=status, sources=sources, query="full frame sensor")


def _catalog_input(mode: str = "recommend", max_items: int = 2, search=None, count: int = 3) -> CatalogAnswerInput:
    items = _items(count)
    return CatalogAnswerInput(understanding=_understanding(), mode=mode,
                              candidates=[candidate_record(item, 600) for item in items], search=search,
                              max_items=max_items, presentation=PRESENTATION, items=items)


def _catalog_skill() -> CatalogAnswerSkill:
    return CatalogAnswerSkill(FakeLLM([]), StubDocs(), 0.1)


def _error_types(error: ValidationError) -> set[str]:
    return {entry["type"] for entry in error.errors()}


def _loose(skill, inputs):
    # schema ที่ไม่ผูก enum ใช้ยืนยันว่า validator ตรวจซ้ำได้เอง แม้ adapter ไม่ใช้ schema ที่ส่งไป
    return validated_schema(SkillAnswer, lambda output: skill.validate(output, inputs))


# ---------- catalog_answer ----------

async def test_catalog_answer_stage_and_rendering():
    answer = SkillAnswer(answer="**{{item:i1:name}}**\n\n- ราคา: {{item:i1:price_display}}", item_ids=["i1"])
    llm = FakeLLM([answer])
    skill = CatalogAnswerSkill(llm, StubDocs(), 0.1)
    inputs = _catalog_input()
    result = await skill.run(inputs)
    assert CatalogAnswerSkill.stage == "evidence" and llm.calls[0]["stage"] == "evidence"
    assert llm.calls[0]["system_instruction"] == "instruction:catalog_answer"
    prompt = json.loads(llm.calls[0]["prompt"])
    assert prompt["mode"] == "recommend" and prompt["max_items"] == 2
    assert [row["id"] for row in prompt["candidates"]] == ["i1", "i2", "i3"]
    assert prompt["candidates"][0]["price_display"] == "100 บาทต่อวัน"
    assert "search_status" not in prompt
    rendered = skill.render(result.output, inputs)
    assert rendered.answer == "**สินค้า i1**\n\n- ราคา: 100 บาทต่อวัน" and rendered.referenced_item_ids == {"i1"}


@pytest.mark.parametrize("text, expected", [
    ("{{item:i1:name}} สินค้า i1 มีสภาพดี", "สินค้า i1 มีสภาพดี"),
    ("สินค้า i1 {{item:i1:name}} มีสภาพดี", "สินค้า i1 มีสภาพดี"),
    ("**{{item:i1:name}}** สินค้า i1", "**สินค้า i1**"),
    ("ทั้ง {{item:i1:name}} และสินค้า i2", "ทั้ง สินค้า i1 และสินค้า i2"),
    ("{{item:i1:name}} สินค้า i10", "สินค้า i1 สินค้า i10"),
])
def test_render_drops_real_name_typed_next_to_name_token(text, expected):
    # ชื่อซ้ำติด token เท่านั้นที่ถูกตัด ชื่อสินค้าอื่นหรือชื่อที่ยาวกว่า (i10) ต้องอยู่ครบ
    items = [make_item("i1"), make_item("i2"), make_item("i10")]
    assert render_catalog_text(text, items, presentation=PRESENTATION) == expected


async def test_catalog_answer_rejects_item_outside_candidates():
    inputs = _catalog_input()
    skill = _catalog_skill()
    with pytest.raises(ValidationError):
        skill.request(inputs).schema.model_validate({"answer": "{{item:ghost:name}}", "item_ids": ["ghost"]})
    with pytest.raises(ValidationError) as error:
        _loose(skill, inputs).model_validate({"answer": "{{item:ghost:name}}", "item_ids": ["ghost"]})
    assert "answer_item_outside_candidates" in _error_types(error.value)
    # token ของสินค้าที่ไม่ใช่ผู้สมัครก็ต้องถูกปฏิเสธ แม้ item_ids จะถูกต้อง
    with pytest.raises(ValidationError) as error:
        _loose(skill, inputs).model_validate({"answer": "{{item:i1:name}} {{item:ghost:name}}", "item_ids": ["i1"]})
    assert "plan_unknown_catalog_text_reference" in _error_types(error.value)


async def test_catalog_answer_caps_items():
    inputs = _catalog_input(max_items=2)
    schema = _catalog_skill().request(inputs).schema
    text = "{{item:i1:name}} {{item:i2:name}} {{item:i3:name}}"
    with pytest.raises(ValidationError):
        schema.model_validate({"answer": text, "item_ids": ["i1", "i2", "i3"]})
    with pytest.raises(ValidationError) as error:
        _loose(_catalog_skill(), inputs).model_validate({"answer": text, "item_ids": ["i1", "i2", "i3"]})
    assert "answer_items_exceed_limit" in _error_types(error.value)
    assert schema.model_validate({"answer": text, "item_ids": ["i1", "i2"]}).item_ids == ["i1", "i2"]


@pytest.mark.parametrize("mode", ["inspect", "compare"])
def test_catalog_answer_inspect_and_compare_keep_candidate_scope_and_cap(mode):
    inputs = _catalog_input(mode=mode, max_items=1)
    skill = _catalog_skill()
    with pytest.raises(ValidationError) as error:
        _loose(skill, inputs).model_validate({"answer": "{{item:ghost:name}}", "item_ids": ["ghost"]})
    assert "answer_item_outside_candidates" in _error_types(error.value)
    with pytest.raises(ValidationError) as error:
        _loose(skill, inputs).model_validate({"answer": "{{item:i1:name}} {{item:i2:name}}", "item_ids": ["i1", "i2"]})
    assert "answer_items_exceed_limit" in _error_types(error.value)


def test_catalog_answer_selected_item_needs_name_token():
    inputs = _catalog_input()
    with pytest.raises(ValidationError) as error:
        _catalog_skill().request(inputs).schema.model_validate({"answer": "กล้องตัวแรกเหมาะ", "item_ids": ["i1"]})
    assert "answer_selected_item_requires_name_reference" in _error_types(error.value)


def test_catalog_answer_rejects_duplicates_and_foreign_ids():
    inputs = _catalog_input()
    skill = _catalog_skill()
    with pytest.raises(ValidationError) as error:
        _loose(skill, inputs).model_validate({"answer": "{{item:i1:name}}", "item_ids": ["i1", "i1"]})
    assert "answer_duplicate_id" in _error_types(error.value)
    with pytest.raises(ValidationError) as error:
        _loose(skill, inputs).model_validate({"answer": "ตอบ", "knowledge_ids": ["rental-flow"]})
    assert "answer_unexpected_knowledge_ids" in _error_types(error.value)


def test_catalog_answer_suggested_replies_render_tokens():
    inputs = _catalog_input()
    with pytest.raises(ValidationError) as error:
        _catalog_skill().request(inputs).schema.model_validate(
            {"answer": "ตอบ", "suggested_replies": ["ดู {{item:ghost:name}}"]})
    assert "plan_unknown_catalog_text_reference" in _error_types(error.value)


def test_catalog_answer_search_ids_bound_to_web_sources():
    inputs = _catalog_input(mode="compare", search=_search("ok", 2))
    skill = _catalog_skill()
    prompt = json.loads(skill.request(inputs).prompt)
    assert prompt["search_status"] == "ok" and [s["id"] for s in prompt["web_sources"]] == ["web:0", "web:1"]
    with pytest.raises(ValidationError) as error:
        _loose(skill, inputs).model_validate({"answer": "ตอบ", "search_ids": ["web:5"]})
    assert "answer_unknown_search_id" in _error_types(error.value)
    assert skill.request(inputs).schema.model_validate({"answer": "ตอบ", "search_ids": ["web:1"]}).search_ids == ["web:1"]


def test_catalog_answer_failed_search_allows_no_citation():
    inputs = _catalog_input(mode="compare", search=_search("failed"))
    skill = _catalog_skill()
    assert json.loads(skill.request(inputs).prompt)["search_status"] == "failed"
    with pytest.raises(ValidationError) as error:
        _loose(skill, inputs).model_validate({"answer": "ตอบ", "search_ids": ["web:0"]})
    assert "answer_unknown_search_id" in _error_types(error.value)


def test_catalog_answer_input_rejects_impossible_request():
    with pytest.raises(ValueError):
        _catalog_input(max_items=0)
    items = _items(2)
    with pytest.raises(ValueError):
        # record ต้องมีสินค้าจริงให้แปลง token เสมอ
        CatalogAnswerInput(understanding=_understanding(), mode="inspect",
                           candidates=[candidate_record(item, 600) for item in items], search=None,
                           max_items=1, presentation=PRESENTATION, items=items[:1])


# ---------- app_info ----------

ARTICLES = [{"id": "rental-flow", "title": "ขั้นตอนการเช่า", "content": "เลือกสินค้าแล้วกดขอเช่า"}]


def _app_inputs() -> AppInfoInput:
    return AppInfoInput(understanding=_understanding("app_info"), articles=ARTICLES, unverified_topics=["deposit"])


async def test_app_info_prompt_and_stage():
    llm = FakeLLM([SkillAnswer(answer="เลือกสินค้าแล้วกดขอเช่า", knowledge_ids=["rental-flow"])])
    result = await AppInfoSkill(llm, StubDocs(), 0.1).run(_app_inputs())
    prompt = json.loads(llm.calls[0]["prompt"])
    assert llm.calls[0]["stage"] == "evidence" and llm.calls[0]["system_instruction"] == "instruction:app_info"
    assert prompt["articles"] == ARTICLES and prompt["unverified_topics"] == ["deposit"]
    assert result.output.knowledge_ids == ["rental-flow"]


def test_app_info_rejects_unapproved_article():
    skill = AppInfoSkill(FakeLLM([]), StubDocs(), 0.1)
    inputs = _app_inputs()
    with pytest.raises(ValidationError):
        skill.request(inputs).schema.model_validate({"answer": "ตอบ", "knowledge_ids": ["deposit"]})
    with pytest.raises(ValidationError) as error:
        _loose(skill, inputs).model_validate({"answer": "ตอบ", "knowledge_ids": ["deposit"]})
    assert "answer_unknown_knowledge_id" in _error_types(error.value)
    for field in ("item_ids", "search_ids"):
        with pytest.raises(ValidationError) as error:
            _loose(skill, inputs).model_validate({"answer": "ตอบ", field: ["x"]})
        assert f"answer_unexpected_{field}" in _error_types(error.value)


def test_app_info_without_articles_has_no_knowledge_ids():
    skill = AppInfoSkill(FakeLLM([]), StubDocs(), 0.1)
    inputs = AppInfoInput(understanding=_understanding("app_info"), articles=[], unverified_topics=["deposit"])
    schema = skill.request(inputs).schema
    assert schema.model_validate({"answer": "ยังยืนยันไม่ได้"}).knowledge_ids == []
    with pytest.raises(ValidationError):
        schema.model_validate({"answer": "ตอบ", "knowledge_ids": ["rental-flow"]})


# ---------- web_research ----------

def _web_skill() -> WebResearchSkill:
    return WebResearchSkill(FakeLLM([]), StubDocs(), 0.1)


@pytest.mark.parametrize("status", ["failed", "empty", "unconfigured"])
async def test_web_research_failed_search_states_limitation(status):
    inputs = WebResearchInput(understanding=_understanding("external_knowledge"), search=_search(status))
    skill = _web_skill()
    with pytest.raises(ValidationError) as error:
        _loose(skill, inputs).model_validate({"answer": "ตอบ", "search_ids": ["web:0"]})
    assert "answer_unknown_search_id" in _error_types(error.value)
    llm = FakeLLM([SkillAnswer(answer="ค้นข้อมูลไม่สำเร็จ")])
    result = await WebResearchSkill(llm, StubDocs(), 0.1).run(inputs)
    assert result.output.search_ids == []
    assert f'"search_status":"{status}"' in llm.calls[0]["prompt"]
    assert llm.calls[0]["stage"] == "evidence" and llm.calls[0]["system_instruction"] == "instruction:web_research"


async def test_web_research_ok_requires_citation():
    inputs = WebResearchInput(understanding=_understanding("external_knowledge"), search=_search("ok", 2))
    skill = _web_skill()
    with pytest.raises(ValidationError):
        skill.request(inputs).schema.model_validate({"answer": "ตอบ", "search_ids": []})
    with pytest.raises(ValidationError) as error:
        _loose(skill, inputs).model_validate({"answer": "ตอบ", "search_ids": []})
    assert "answer_search_requires_citation" in _error_types(error.value)
    llm = FakeLLM([SkillAnswer(answer="ตามแหล่งที่ 1", search_ids=["web:1"])])
    result = await WebResearchSkill(llm, StubDocs(), 0.1).run(inputs)
    prompt = json.loads(llm.calls[0]["prompt"])
    assert prompt["search_status"] == "ok" and prompt["query"] == "full frame sensor"
    assert prompt["web_sources"][1] == {"id": "web:1", "title": "แหล่ง 1", "url": "https://example.test/1",
                                        "domain": "", "snippet": "ข้อมูล 1"}
    assert result.output.search_ids == ["web:1"]
    for field in ("item_ids", "knowledge_ids"):
        with pytest.raises(ValidationError) as error:
            _loose(skill, inputs).model_validate({"answer": "ตอบ", "search_ids": ["web:0"], field: ["x"]})
        assert f"answer_unexpected_{field}" in _error_types(error.value)


def test_web_research_rejects_ok_outcome_without_sources():
    with pytest.raises(ValueError):
        WebResearchInput(understanding=_understanding("external_knowledge"),
                         search=SearchOutcome(status="ok", sources=[], query="q"))


# ---------- converse ----------

async def test_converse_rejects_ids():
    skill = ConverseSkill(FakeLLM([]), StubDocs(), 0.1)
    inputs = _understanding("social")
    for field in ("item_ids", "knowledge_ids", "search_ids"):
        with pytest.raises(ValidationError):
            skill.request(inputs).schema.model_validate({"answer": "สวัสดี", field: ["x"]})
        with pytest.raises(ValidationError) as error:
            _loose(skill, inputs).model_validate({"answer": "สวัสดี", field: ["x"]})
        assert f"answer_unexpected_{field}" in _error_types(error.value)
    llm = FakeLLM([SkillAnswer(answer="สวัสดี", suggested_replies=["อยากเช่ากล้อง"])])
    result = await ConverseSkill(llm, StubDocs(), 0.1).run(inputs)
    prompt = json.loads(llm.calls[0]["prompt"])
    assert llm.calls[0]["stage"] == "evidence" and llm.calls[0]["system_instruction"] == "instruction:converse"
    assert prompt["understanding"]["restated_need"] == "อยากเช่ากล้องไปถ่ายงานแต่ง"
    assert result.output.suggested_replies == ["อยากเช่ากล้อง"]


def test_answer_rejects_blank_text():
    with pytest.raises(ValidationError):
        ConverseSkill(FakeLLM([]), StubDocs(), 0.1).request(_understanding("social")).schema.model_validate(
            {"answer": ""})


# ---------- understand.json follow-up ----------

def test_understand_instruction_names_budget_dimension():
    document = json.loads((ROOT / "knowledge" / "skills" / "understand.json").read_text(encoding="utf-8"))
    assert "budget_max" in document["instruction"]
    assert_pending_or_approved(document, SkillFile)


# ---------- งบที่กรองไม่ได้ไม่ใช่เหตุให้ปฏิเสธคำแนะนำ / skill ที่ไม่มีคลังห้ามมี token สินค้า ----------

@pytest.mark.parametrize("units", [[], ["ต่อเดือน"]])
def test_recommend_guard_ignores_budget_without_catalog_unit(units):
    from app.domain.entities.understanding import BudgetConstraint
    items = _items(3)
    inputs = CatalogAnswerInput(understanding=_understanding(budget=BudgetConstraint(maximum=100, units=units)),
                                mode="recommend", candidates=[candidate_record(item, 600) for item in items],
                                search=None, max_items=2, presentation=PRESENTATION, items=items)
    # i3 ราคา 300/วัน เกิน 100 แต่ผู้ใช้ไม่ได้บอกหน่วยที่ catalog มี จึงยังเทียบงบไม่ได้ ไม่ใช่เกินงบ
    _catalog_skill().request(inputs).schema.model_validate({"answer": "{{item:i3:name}}", "item_ids": ["i3"]})


def test_recommend_guard_still_rejects_over_budget_on_catalog_unit():
    from app.domain.entities.understanding import BudgetConstraint
    items = _items(3)
    inputs = CatalogAnswerInput(understanding=_understanding(budget=BudgetConstraint(maximum=100, units=["daily"])),
                                mode="recommend", candidates=[candidate_record(item, 600) for item in items],
                                search=None, max_items=2, presentation=PRESENTATION, items=items)
    with pytest.raises(ValidationError) as error:
        _catalog_skill().request(inputs).schema.model_validate({"answer": "{{item:i3:name}}", "item_ids": ["i3"]})
    assert "answer_recommended_item_ineligible" in _error_types(error.value)


def _token_cases():
    articles = [{"id": "rent", "title": "เช่า", "content": "เนื้อหา"}]
    return {
        "app_info": (AppInfoSkill(FakeLLM([]), StubDocs(), 0.1),
                     AppInfoInput(understanding=_understanding("app_info"), articles=articles, unverified_topics=[])),
        "web_research": (WebResearchSkill(FakeLLM([]), StubDocs(), 0.1),
                         WebResearchInput(understanding=_understanding("external_knowledge"), search=_search("failed"))),
        "converse": (ConverseSkill(FakeLLM([]), StubDocs(), 0.1), _understanding("social")),
    }


@pytest.mark.parametrize("name", ["app_info", "web_research", "converse"])
@pytest.mark.parametrize("field", ["answer", "suggested_replies"])
def test_non_catalog_skills_reject_raw_item_tokens(name, field):
    skill, inputs = _token_cases()[name]
    token = "ดู {{item:i1:name}}"
    value = {"answer": token} if field == "answer" else {"answer": "สวัสดี", "suggested_replies": [token]}
    for schema in (skill.request(inputs).schema, _loose(skill, inputs)):
        with pytest.raises(ValidationError) as error:
            schema.model_validate(value)
        assert "answer_item_token_without_catalog" in _error_types(error.value)
    # ข้อความปกติยังผ่าน
    skill.request(inputs).schema.model_validate({"answer": "สวัสดี", "suggested_replies": ["อยากเช่ากล้อง"]})
