"""ทุก skill ต้องผ่าน native_schema ของ provider จริง เพราะ FakeLLM ไม่ได้แปลง schema แบบ strict

skill ใหม่ให้เพิ่มตัวเองใน CASES เพื่อจับ schema ที่ provider ปฏิเสธตั้งแต่ test offline
"""
from functools import partial

import pytest

from app.application.skills.app_info import AppInfoInput, AppInfoSkill
from app.application.skills.catalog_answer import CatalogAnswerInput, CatalogAnswerSkill
from app.application.skills.clarify import ClarifyInput, ClarifySkill
from app.application.skills.converse import ConverseSkill
from app.application.skills.web_research import WebResearchInput, WebResearchSkill
from app.application.skills.shortlist import ShortlistInput, ShortlistSkill
from app.application.skills.understand import UnderstandSkill
from app.domain.entities.candidate import CandidateRecord, candidate_record
from app.domain.entities.catalog_guidance import GuidancePolicy, QuestionnaireChoicePolicy
from app.domain.entities.search_source import SearchOutcome, SearchSource
from app.domain.entities.understanding import Goal, MaterialUnknown, Understanding
from app.infrastructure.llm.provider_client import native_schema
from tests.fakes.fake_llm import FakeLLM
from tests.fakes.fixtures import StubDocs, make_context, make_item


def _shortlist_input() -> ShortlistInput:
    understanding = Understanding(
        restated_need="อยากเช่ากล้อง", goals=[Goal(kind="equipment_select", target="กล้อง")], known_facts=[],
        constraints=[], material_unknowns=[], ambiguity=[], categories=["กล้อง"], budget=None,
        search_query=None, clarification_declined=False, topic_changed=False)
    records = [CandidateRecord(id=f"i{n}", name=f"สินค้า {n}", category="กล้อง", description="") for n in (1, 2)]
    return ShortlistInput(understanding=understanding, records=records, limit=1)


def _clarify_input() -> ClarifyInput:
    understanding = Understanding(
        restated_need="อยากเช่ากล้อง", goals=[Goal(kind="equipment_select", target="กล้อง")], known_facts=[],
        constraints=[], material_unknowns=[MaterialUnknown(dimension=d, why_it_changes_the_answer="เปลี่ยนคำตอบ")
                                           for d in ("usage", "budget_max")],
        ambiguity=[], categories=["กล้อง"], budget=None, search_query=None, clarification_declined=False, topic_changed=False)
    records = [CandidateRecord(id=f"i{n}", name=f"สินค้า {n}", category="กล้อง", description="") for n in (1, 2)]
    return ClarifyInput(understanding=understanding, candidates=records, answered_dimensions=set())



def _answer_understanding(kind: str = "equipment_select") -> Understanding:
    return Understanding(
        restated_need="อยากเช่ากล้อง", goals=[Goal(kind=kind, target="กล้อง")], known_facts=[], constraints=[],
        material_unknowns=[], ambiguity=[], categories=["กล้อง"], budget=None, search_query=None,
        clarification_declined=False, topic_changed=False)


def _search(status: str = "ok") -> SearchOutcome:
    sources = [SearchSource(title="t", url="https://example.test", snippet="s")] if status == "ok" else []
    return SearchOutcome(status=status, sources=sources, query="q")


def _catalog_answer_input(search: SearchOutcome | None = None) -> CatalogAnswerInput:
    items = [make_item(f"i{n}") for n in (1, 2)]
    return CatalogAnswerInput(understanding=_answer_understanding(), mode="compare",
                              candidates=[candidate_record(item, 600) for item in items], search=search,
                              max_items=2, presentation={}, items=items)


def _app_info_input() -> AppInfoInput:
    return AppInfoInput(understanding=_answer_understanding("app_info"),
                        articles=[{"id": "rental-flow", "title": "ขั้นตอน", "content": "เนื้อหา"}],
                        unverified_topics=[])

_POLICY = GuidancePolicy(max_questions=3, max_options=5, title_max_characters=80, option_max_characters=80,
                         max_items=3, generation_attempts=2, temperature=0.1,
                         choice_policy=QuestionnaireChoicePolicy(regular_min=3, regular_max=4,
                                                                 budget_choices_per_period=2,
                                                                 budget_period_labels=["วัน", "ชั่วโมง"]))

_UNITS = ({"unit": "daily", "label": "วัน"}, {"unit": "hourly", "label": "ชั่วโมง"})

# ค่าแรกของแต่ละ case คือ factory ที่รับ (llm, docs, temperature) เพราะบาง skill ต้องการ policy เพิ่ม
CASES = {
    "understand": (UnderstandSkill, make_context),
    "understand_with_units": (UnderstandSkill, lambda: make_context(catalog_units=_UNITS)),
    "shortlist": (ShortlistSkill, _shortlist_input),
    "clarify": (partial(ClarifySkill, policy=_POLICY), _clarify_input),
    "catalog_answer": (CatalogAnswerSkill, _catalog_answer_input),
    "catalog_answer_with_search": (CatalogAnswerSkill, lambda: _catalog_answer_input(_search("ok"))),
    "app_info": (AppInfoSkill, _app_info_input),
    "web_research_ok": (WebResearchSkill,
                        lambda: WebResearchInput(understanding=_answer_understanding("external_knowledge"),
                                                 search=_search("ok"))),
    "web_research_failed": (WebResearchSkill,
                            lambda: WebResearchInput(understanding=_answer_understanding("external_knowledge"),
                                                     search=_search("failed"))),
    "converse": (ConverseSkill, lambda: _answer_understanding("social")),
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_skill_schema_is_valid_native_schema(name):
    skill_class, build_inputs = CASES[name]
    native_schema(skill_class(FakeLLM([]), StubDocs(), 0.1).request(build_inputs()).schema)


def test_shortlist_native_schema_keeps_item_enums():
    document = native_schema(ShortlistSkill(FakeLLM([]), StubDocs(), 0.1).request(_shortlist_input()).schema)
    assert document["properties"]["item_ids"]["items"]["enum"] == ["i1", "i2"]
    reason = document["$defs"]["BoundShortlistReason"]
    assert reason["properties"]["item_id"]["enum"] == ["i1", "i2"] and reason["additionalProperties"] is False


def test_clarify_native_schema_keeps_item_and_dimension_enums():
    skill = ClarifySkill(FakeLLM([]), StubDocs(), 0.1, policy=_POLICY)
    document = native_schema(skill.request(_clarify_input()).schema)
    defs = document["$defs"]
    assert defs["BoundQuestionChoice"]["properties"]["supporting_item_ids"]["items"]["enum"] == ["i1", "i2"]
    assert defs["BoundPlannedQuestion"]["properties"]["dimension"]["enum"] == ["usage", "budget_max"]
    assert defs["BoundPlannedQuestion"]["additionalProperties"] is False


def test_catalog_answer_native_schema_keeps_item_enum_and_cap():
    document = native_schema(CatalogAnswerSkill(FakeLLM([]), StubDocs(), 0.1).request(_catalog_answer_input()).schema)
    assert document["properties"]["item_ids"]["items"]["enum"] == ["i1", "i2"]
    assert document["properties"]["item_ids"]["maxItems"] == 2
    assert document["properties"]["search_ids"]["maxItems"] == 0
    assert document["additionalProperties"] is False


def _budget_units_schema(document):
    budget = next(value for name, value in document["$defs"].items() if name.startswith("BoundBudgetConstraint"))
    return budget["properties"]["units"]


def test_understand_native_schema_binds_budget_units_to_catalog():
    skill = UnderstandSkill(FakeLLM([]), StubDocs(), 0.1)
    units = _budget_units_schema(native_schema(skill.request(make_context(catalog_units=_UNITS)).schema))
    assert units["items"]["enum"] == ["daily", "hourly"]
    # catalog ไม่มีหน่วยเลย หน่วยงบต้องเป็น list ว่างเท่านั้น
    empty = _budget_units_schema(native_schema(skill.request(make_context()).schema))
    assert empty["maxItems"] == 0
