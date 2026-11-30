"""Orchestrator ของ skill pipeline: ลำดับขั้น การ review/repair และการต่อสายตาม flag (offline ทั้งหมด)"""
import asyncio
import json
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from app.application.services.response_review import ResponseReviewService, visible_text_fields
from app.application.services.review_input import restore_planning_input, restore_review_draft
from app.application.skills.answer import SkillAnswer
from app.application.skills.clarify import ClarifyOutput
from app.application.skills.shortlist import Shortlist
from app.application.use_cases.skill_pipeline_use_case import SkillPipelineUseCase, select_flow
from app.domain.entities.app_knowledge import KnowledgeArticle, KnowledgeSnapshot, KnowledgeSource, KnowledgeTopic
from app.domain.entities.candidate import candidate_record
from app.domain.entities.catalog_guidance import GuidancePolicy, QuestionnaireChoicePolicy
from app.domain.entities.chat_result import QuestionnaireAnswer, SessionContext
from app.domain.entities.clarification import ChoiceOption, QuestionStep
from app.domain.entities.intent_decision import KnownFact
from app.domain.entities.response_review import NativeResponseReview, SkillResponseReview
from app.domain.entities.search_source import SearchOutcome, SearchSource
from app.domain.entities.understanding import BudgetConstraint, Goal, MaterialUnknown, SourcedFact, Understanding
from app.domain.exceptions import GuidanceGenerationError
from app.domain.interfaces.generation_stage import generation_stage
from tests.fakes.fake_llm import FakeLLM
from tests.fakes.fake_search import FakeSearch
from tests.fakes.fixtures import LIMITS, StubDocs, make_item, make_request

POLICY = GuidancePolicy(
    max_questions=3, max_options=5, title_max_characters=80, option_max_characters=80, max_items=3,
    generation_attempts=2, temperature=0.1,
    choice_policy=QuestionnaireChoicePolicy(regular_min=3, regular_max=4, budget_choices_per_period=2,
                                            budget_period_labels=["วัน", "ชั่วโมง"]))
PRESENTATION = {"currency": "บาท", "amount_format": ",f", "price_template": "{amount} {currency}ต่อ{period}",
                "unit_labels": {"daily": "วัน"}, "status_labels": {"available": "ว่าง"}}
NOTICE = "ยังไม่มีข้อมูลที่อนุมัติให้ยืนยันคำตอบในหัวข้อนี้"
INTERPRETATION = {"review_instruction": "review-base", "catalog_presentation": PRESENTATION, "unavailable_notice": NOTICE}
MONOLITH_CHECKS = ("relevance", "completeness", "ungendered_speaker", "choice_equivalence", "grounding", "context",
                   "followups")
CHECKS = MONOLITH_CHECKS + ("request_understood",)


# ---------- fakes ----------

class PipelineLLM(FakeLLM):
    """FakeLLM ที่รับ builder (callable) ได้ เพื่อสร้างผล review จาก draft จริงที่ส่งมาตรวจ"""

    async def generate_structured(self, prompt, schema, system_instruction=None, temperature=None):
        if self.responses and not isinstance(self.responses[0], (BaseModel, Exception)):
            builder = self.responses.pop(0)
            self.responses.insert(0, builder(restore_planning_input(json.loads(prompt))))
        return await super().generate_structured(prompt, schema, system_instruction, temperature)


def _draft(payload):
    return restore_review_draft(payload["draft"], payload["draft_references"])


def approve(payload, *, model=SkillResponseReview, checks=CHECKS):
    groups = sorted({path.split("/")[1] for path in visible_text_fields(_draft(payload))})
    ok = {"reason": "ผ่านตามหลักฐาน", "field_paths": ["/response"], "passed": True}
    return model.model_validate(
        {"assessments": {name: dict(ok) for name in checks}, "issues": [], "reviewed_surface_groups": groups})


def reject(check="relevance"):
    def build(payload):
        response = _draft(payload)["response"]
        assessments = {name: {"reason": "ผ่าน", "field_paths": ["/response"], "passed": True} for name in CHECKS}
        assessments[check] = {"reason": "ไม่ตรงคำขอ", "field_paths": ["/response"], "passed": False}
        return SkillResponseReview.model_validate({
            "assessments": assessments, "reviewed_surface_groups": [],
            "issues": [{"kind": "semantic", "field_path": "/response", "quoted_text": response[:3],
                        "reason": "ตอบไม่ตรงสิ่งที่ผู้ใช้ถาม"}]})
    return build


class MemoryItems:
    def __init__(self, items, *, gate=None):
        self.items = list(items)
        self.refreshes = 0
        self.gate = gate

    async def get_all_items(self, *, refresh=False):
        if refresh:
            self.refreshes += 1
        return list(self.items)

    async def search_items(self, query, category=None):
        return []

    async def get_candidate_records(self, *, refresh=False):
        if self.gate is not None:
            await self.gate()
        return {item.id: candidate_record(item, 600) for item in self.items}


class MemoryKnowledge:
    def __init__(self, snapshot=None):
        self.snapshot = snapshot or KnowledgeSnapshot("doc", "1", "sha", ())

    async def get_approved_knowledge(self):
        return self.snapshot


FLOW_CALLS = {"general": 5, "equipment": 6, "technical": 6}


class BudgetGuard:
    """จำลอง logical-call budget ของ ExecutionGuard จากจำนวนครั้งที่ FakeLLM ถูกเรียกจริง

    maximum=None ใช้เพดานตาม flow ล่าสุดเหมือน RuntimeExecutionGuard (general 5, equipment 6)
    """

    def __init__(self, llm, maximum=None):
        self.llm, self.fixed, self.flows = llm, maximum, []

    def select_flow(self, flow):
        self.flows.append(flow)

    def remaining_logical_calls(self):
        maximum = self.fixed if self.fixed is not None else FLOW_CALLS[self.flows[-1]]
        return maximum - len(self.llm.calls)


def _runtime(max_candidates=25):
    return SimpleNamespace(pipeline="skills",
                           retrieve=SimpleNamespace(max_candidates=max_candidates, description_characters=600),
                           search=SimpleNamespace(max_results=5))


def _pipeline(llm, items, *, knowledge=None, search=None, guard=None, max_candidates=25):
    return SkillPipelineUseCase(llm, items, knowledge or MemoryKnowledge(),
                                search or FakeSearch(SearchOutcome(status="empty", query="")), StubDocs(), LIMITS,
                                POLICY, INTERPRETATION, _runtime(max_candidates), execution_guard=guard)


def _u(*unknowns, kinds=("equipment_select",), categories=("กล้อง",), **changes):
    values = dict(restated_need="อยากเช่ากล้องไปเที่ยว", goals=[Goal(kind=k, target="กล้อง") for k in kinds],
                  known_facts=[], constraints=[],
                  material_unknowns=[MaterialUnknown(dimension=d, why_it_changes_the_answer="เปลี่ยนคำตอบ")
                                     for d in unknowns],
                  ambiguity=[], categories=list(categories), budget=None, search_query=None,
                  clarification_declined=False, topic_changed=False)
    values.update(changes)
    return Understanding(**values)


def _camera_items(count=4):
    return [make_item(f"i{n}", rates={"daily": 100 * n}, description=f"กล้องรุ่น {n}")
            for n in range(1, count + 1)] + [make_item("l1", category="ไฟ", status="rented")]


def _clarify(dimension="usage", item_sets=(("i1",), ("i2",), ("i3", "i4"))):
    return ClarifyOutput.model_validate({"message": "ขอถามเพิ่มนิดหน่อยเพื่อเลือกให้ตรงงาน", "questions": [{
        "id": "q1", "dimension": dimension, "title": "จะใช้กล้องถ่ายแบบไหน", "unrestricted_choice": None,
        "branches": [], "choices": [{"id": f"c{n}", "label": f"แบบที่ {n}", "value": f"แบบที่ {n}",
                                     "supporting_item_ids": list(ids)} for n, ids in enumerate(item_sets, 1)]}]})


def _stages(llm):
    return [call["stage"] for call in llm.calls]


def _prompt(llm, index):
    return json.loads(llm.calls[index]["prompt"])


# ---------- orchestration ----------

async def test_pipeline_clarifies_with_candidate_backed_choices():
    llm = PipelineLLM([_u("usage"), _clarify(), approve])
    r = await _pipeline(llm, MemoryItems(_camera_items())).execute(make_request("อยากได้กล้องไปเที่ยว"))
    assert r.questions and r.clarification and r.next_action == "clarify" and r.response_kind == "clarification"
    assert [c.id for c in r.questions[0].choices]
    # ช้อยส์ที่ Clarify เห็นมาจากผู้สมัครจริงที่ Retrieve คัด (ไม่รวมสินค้าที่ไม่ว่าง)
    assert [c["id"] for c in _prompt(llm, 1)["candidates"]] == ["i1", "i2", "i3", "i4"]
    assert _stages(llm) == ["planning", "evidence", "review"]
    assert r.intent == "equipment_select" and r.response_flow == "equipment"
    assert r.context.questions == r.questions and r.context.user_goal == "อยากเช่ากล้องไปเที่ยว"
    # reviewer ได้ instruction กลางต่อด้วยเกณฑ์ของ skill สุดท้าย
    assert llm.calls[2]["system_instruction"] == "review-base\n\ncriteria:clarify"


async def test_pipeline_empty_category_answers_without_questions():
    llm = PipelineLLM([_u("usage", categories=("ไฟ",)),
                       SkillAnswer(answer="ตอนนี้ยังไม่มีไฟที่ว่างให้เช่า"), approve])
    r = await _pipeline(llm, MemoryItems(_camera_items())).execute(make_request("อยากเช่าไฟ"))
    assert not r.questions and r.next_action == "answer" and r.response_kind == "recommendation"
    assert _stages(llm) == ["planning", "evidence", "review"]
    assert _prompt(llm, 1)["candidates"] == []


async def test_pipeline_skipped_questionnaire_never_asks():
    llm = PipelineLLM([_u("usage", clarification_declined=True),
                       SkillAnswer(answer="แนะนำ {{item:i1:name}}", item_ids=["i1"]), approve])
    r = await _pipeline(llm, MemoryItems(_camera_items())).execute(
        make_request("ข้ามไปเลย", questionnaire_skipped=True))
    assert not r.questions and r.items[0].id == "i1"
    assert "สินค้า i1" in r.response
    assert {(ref.kind, ref.id) for ref in r.references} == {("catalog", "i1")}
    assert r.context.referenced_item_ids == ["i1"]
    assert _stages(llm) == ["planning", "evidence", "review"]


async def test_pipeline_no_match_shows_cited_alternatives_as_items():
    # ไม่มีของตรง (item_ids ว่าง) แต่ข้อความอ้างทางเลือกในหมวดที่ขอ: ต้องส่งเป็นรายการให้แอปแสดงการ์ด
    llm = PipelineLLM([_u(clarification_declined=True),
                       SkillAnswer(answer="ยังไม่มีรุ่นที่ตรง\n\nทางเลือกอื่น: {{item:i2:name}}"), approve])
    r = await _pipeline(llm, MemoryItems(_camera_items())).execute(make_request("อยากเช่ากล้องรุ่นพิเศษ"))
    assert [i.id for i in r.items] == ["i2"]
    assert r.context.referenced_item_ids == ["i2"]


async def test_pipeline_shortlists_when_candidates_exceed_limit():
    llm = PipelineLLM([_u("usage"), Shortlist(item_ids=["i3", "i1"], reasons=[]),
                       _clarify(item_sets=(("i1",), ("i3",), ("i1", "i3"))), approve])
    r = await _pipeline(llm, MemoryItems(_camera_items()), max_candidates=2).execute(make_request())
    assert _stages(llm) == ["planning", "shortlist", "evidence", "review"]
    assert _prompt(llm, 1)["limit"] == 2
    # ไม่ตัดรายการทิ้งเอง ผู้สมัครที่ส่งต่อคือรายการที่ shortlist เลือก
    assert [c["id"] for c in _prompt(llm, 2)["candidates"]] == ["i3", "i1"]
    assert r.questions


async def test_pipeline_repairs_final_stage_once():
    llm = PipelineLLM([_u(), SkillAnswer(answer="ร่างแรก {{item:i1:name}}", item_ids=["i1"]), reject(),
                       SkillAnswer(answer="ฉบับแก้ {{item:i2:name}}", item_ids=["i2"]), approve])
    r = await _pipeline(llm, MemoryItems(_camera_items())).execute(make_request())
    assert _stages(llm) == ["planning", "evidence", "review", "repair", "review"]
    assert r.response.startswith("ฉบับแก้") and [i.id for i in r.items] == ["i2"]
    assert _prompt(llm, 3)["review_feedback"]["issues"]
    # รอบตรวจใหม่ต้องเป็นอิสระจากผู้แก้ ไม่ใช่ผู้เขียนร่างแรก
    assert _stages(llm).count("repair") == 1


async def test_pipeline_second_rejection_is_raised():
    llm = PipelineLLM([_u(), SkillAnswer(answer="ร่างแรก"), reject(), SkillAnswer(answer="ร่างสอง"), reject()])
    with pytest.raises(GuidanceGenerationError) as error:
        await _pipeline(llm, MemoryItems(_camera_items())).execute(make_request())
    assert error.value.code == "response_quality_rejected"
    assert _stages(llm) == ["planning", "evidence", "review", "repair", "review"]


async def test_pipeline_misread_reruns_understand_when_budget_allows():
    llm = PipelineLLM([_u(kinds=("social",), categories=()), SkillAnswer(answer="สวัสดีครับผม"),
                       reject("request_understood"),
                       _u(), SkillAnswer(answer="แนะนำ {{item:i1:name}}", item_ids=["i1"]), approve])
    guard = BudgetGuard(llm, maximum=6)
    r = await _pipeline(llm, MemoryItems(_camera_items()), guard=guard).execute(make_request())
    assert _stages(llm) == ["planning", "evidence", "review", "repair", "repair", "review"]
    assert _prompt(llm, 3)["review_feedback"]["assessments"]
    assert r.intent == "equipment_select" and r.items[0].id == "i1"
    # ความเข้าใจใหม่เปลี่ยน flow ต้องแจ้ง guard ใหม่ด้วย
    assert guard.flows[-1] == "equipment"


async def test_pipeline_misread_without_budget_raises():
    llm = PipelineLLM([_u(), SkillAnswer(answer="ร่างแรก"), reject("request_understood")])
    with pytest.raises(GuidanceGenerationError) as error:
        await _pipeline(llm, MemoryItems(_camera_items()), guard=BudgetGuard(llm, maximum=5)).execute(make_request())
    assert error.value.code == "response_quality_rejected"
    assert _stages(llm) == ["planning", "evidence", "review"]


async def test_pipeline_repair_requires_budget_for_every_final_step():
    # สอง goal = เขียน 2 ชิ้น; หลัง review แรกใช้ไป 4 ใน 5 ไม่พอแก้ 2 ชิ้น + review ใหม่
    llm = PipelineLLM([_u(kinds=("social", "app_info"), categories=()), SkillAnswer(answer="สวัสดี"),
                       SkillAnswer(answer="เลือก", knowledge_ids=["rent"]), reject()])
    knowledge = MemoryKnowledge(KnowledgeSnapshot("doc", "1", "sha", (_article("rent"),)))
    with pytest.raises(GuidanceGenerationError) as error:
        await _pipeline(llm, MemoryItems(_camera_items()), knowledge=knowledge,
                        guard=BudgetGuard(llm)).execute(make_request())
    assert error.value.code == "response_quality_rejected" and error.value.review["issues"]
    assert _stages(llm) == ["planning", "evidence", "evidence", "review"]


async def test_pipeline_misread_replan_rechecks_budget_after_flow_change():
    # equipment (6) -> ตีความใหม่เป็น general (5): หลัง Understand ใหม่ใช้ไป 4 เหลือ 1 ไม่พอขั้นสุดท้าย + review
    llm = PipelineLLM([_u(), SkillAnswer(answer="ร่างแรก"), reject("request_understood"),
                       _u(kinds=("social",), categories=())])
    guard = BudgetGuard(llm)
    with pytest.raises(GuidanceGenerationError) as error:
        await _pipeline(llm, MemoryItems(_camera_items()), guard=guard).execute(make_request())
    assert error.value.code == "response_quality_rejected"
    assert _stages(llm) == ["planning", "evidence", "review", "repair"] and guard.flows[-1] == "general"


async def test_pipeline_misread_replan_runs_shortlist_in_repair_stage():
    llm = PipelineLLM([_u(kinds=("social",), categories=()), SkillAnswer(answer="สวัสดี"),
                       reject("request_understood"), _u(), Shortlist(item_ids=["i1", "i2"], reasons=[]),
                       SkillAnswer(answer="แนะนำ {{item:i1:name}}", item_ids=["i1"]), approve])
    await _pipeline(llm, MemoryItems(_camera_items()), max_candidates=2).execute(make_request())
    # SSE ต้องไม่ย้อนจาก repair กลับไป planning/shortlist
    assert _stages(llm) == ["planning", "evidence", "review", "repair", "repair", "repair", "review"]


async def test_pipeline_accepts_monolith_session_context():
    def question(qid, dimension):
        return QuestionStep(id=qid, title=f"ถาม {dimension}", dimension=dimension, options=["ก", "ข", "ค"],
                            choices=[ChoiceOption(id=f"{qid}:c{n}", label=label, action_value=label)
                                     for n, label in enumerate(["ก", "ข", "ค"], 1)])
    # รูปเดียวกับที่ PlanChatTurnUseCase สร้างด้วย SessionContext.from_decision
    context = SessionContext(session_id="s1", user_goal="อยากเช่ากล้อง", categories=["กล้อง"],
                             known_facts=[KnownFact(dimension="trip", value="ไปเที่ยว", source_message_ids=["current"])],
                             questions=[question("b:q1", "usage"), question("b:q2", "lens")])
    request = make_request("ตอบแล้ว", session_id="s1", context=context,
                           questionnaire_answers=[QuestionnaireAnswer(question_id="b:q1", option_id="b:q1:c1")])
    llm = PipelineLLM([_u("usage", "lens", known_facts=[SourcedFact(dimension="trip", value="ไปเที่ยว",
                                                                    source_message_ids=["context"])]),
                       _clarify(dimension="lens"), approve])
    r = await _pipeline(llm, MemoryItems(_camera_items())).execute(request)
    understand_prompt = _prompt(llm, 0)
    assert understand_prompt["answered_values"][0]["dimension"] == "usage"
    assert understand_prompt["client_context"]["id"] == "context"
    # มิติที่ตอบแล้วต้องไม่ถูกถามซ้ำ
    assert _prompt(llm, 1)["open_dimensions"] == ["lens"]
    assert [q.dimension for q in r.questions] == ["lens"] and r.context.session_id == "s1"


async def test_pipeline_parallel_search_and_retrieve():
    search_started, records_started = asyncio.Event(), asyncio.Event()

    class GatedSearch(FakeSearch):
        async def search(self, query, max_results):
            self.max_results = max_results
            search_started.set()
            # ถ้า orchestrator รอผลคลังก่อนค้น หรือค้นก่อนอ่านคลัง จะค้างจน timeout
            await asyncio.wait_for(records_started.wait(), 1)
            return await super().search(query, max_results)

    async def gate():
        records_started.set()
        await asyncio.wait_for(search_started.wait(), 1)

    search = GatedSearch(SearchOutcome(status="ok", query="sensor",
                                       sources=[SearchSource(title="Sensor", url="https://example.test/s", snippet="s")]))
    llm = PipelineLLM([_u(kinds=("equipment_compare", "external_knowledge"), search_query="sensor"),
                       SkillAnswer(answer="{{item:i1:name}} ต่างจาก {{item:i2:name}}", item_ids=["i1", "i2"],
                                   search_ids=["web:0"]), approve])
    r = await _pipeline(llm, MemoryItems(_camera_items(), gate=gate), search=search).execute(make_request())
    assert search.queries == ["sensor"] and search.max_results == 5
    assert _stages(llm) == ["planning", "evidence", "review"]
    assert [s.url for s in r.search_sources] == ["https://example.test/s"]
    assert ("web", "web:0") in {(ref.kind, ref.id) for ref in r.references}
    assert r.response_flow == "technical" and r.response_kind == "comparison"


async def test_pipeline_runs_goals_in_parallel_and_joins_in_goal_order():
    llm = PipelineLLM([_u(kinds=("social", "app_info"), categories=()),
                       SkillAnswer(answer="สวัสดี"), SkillAnswer(answer="วิธีเช่า", knowledge_ids=["rent"]), approve])
    knowledge = MemoryKnowledge(KnowledgeSnapshot("doc", "1", "sha", (_article("rent"),)))
    r = await _pipeline(llm, MemoryItems(_camera_items()), knowledge=knowledge).execute(make_request("สวัสดี เช่ายังไง"))
    # ข้อเท็จจริงของแอปแสดงจากบทความที่อนุมัติแบบคำต่อคำ ไม่ใช่ข้อความที่โมเดลแต่ง
    assert r.response == "สวัสดี\n\nเนื้อหา rent"
    assert _stages(llm) == ["planning", "evidence", "evidence", "review"]
    assert ("app_knowledge", "rent") in {(ref.kind, ref.id) for ref in r.references}
    assert r.response_flow == "general" and r.intent == "social"


def _article(article_id):
    return KnowledgeArticle(id=article_id, title=f"บทความ {article_id}", content=f"เนื้อหา {article_id}",
                            sources=(KnowledgeSource("คู่มือ", "doc://manual", None, None),),
                            reviewed_at=date(2026, 1, 1), approved_by="owner",
                            approved_at=datetime(2026, 1, 1, tzinfo=timezone.utc), content_sha256="x")


async def test_pipeline_passes_only_approved_articles_to_app_info():
    snapshot = KnowledgeSnapshot("doc", "1", "sha", (_article("rent"),),
                                 (KnowledgeTopic("rent", "บทความ rent", "approved"),
                                  KnowledgeTopic("refund", "การคืนเงิน", "draft")))
    goals = [Goal(kind="app_info", target="refund"), Goal(kind="app_info", target="rent")]
    llm = PipelineLLM([_u(categories=(), goals=goals), SkillAnswer(answer="โมเดลแต่งเรื่องคืนเงินเอง",
                                                                    knowledge_ids=["rent"]), approve])
    r = await _pipeline(llm, MemoryItems(_camera_items()), knowledge=MemoryKnowledge(snapshot)).execute(make_request())
    app_prompt = _prompt(llm, 1)
    assert [a["id"] for a in app_prompt["articles"]] == ["rent"]
    # ส่งเฉพาะหัวข้อที่ยังไม่อนุมัติที่ goal ชี้ถึง
    assert app_prompt["unverified_topics"] == ["การคืนเงิน"]
    # เผยแพร่บทความที่อนุมัติแบบคำต่อคำ + ข้อความแจ้งหัวข้อที่ยืนยันไม่ได้ ไม่ใช่ข้อความของโมเดล
    assert r.response == f"เนื้อหา rent\n\n{NOTICE}" and "โมเดลแต่ง" not in r.response


async def test_pipeline_app_info_omits_untargeted_unverified_topics():
    snapshot = KnowledgeSnapshot("doc", "1", "sha", (_article("rent"),),
                                 (KnowledgeTopic("rent", "บทความ rent", "approved"),
                                  KnowledgeTopic("refund", "การคืนเงิน", "draft")))
    llm = PipelineLLM([_u(categories=(), goals=[Goal(kind="app_info", target="rent")]),
                       SkillAnswer(answer="เลือกบทความ", knowledge_ids=["rent"]), approve])
    r = await _pipeline(llm, MemoryItems(_camera_items()), knowledge=MemoryKnowledge(snapshot)).execute(make_request())
    assert _prompt(llm, 1)["unverified_topics"] == [] and r.response == "เนื้อหา rent"


async def test_pipeline_inspect_keeps_unavailable_and_over_budget_items():
    items = [make_item("i1", status="rented", rates={"daily": 900}), make_item("i2", rates={"daily": 100})]
    llm = PipelineLLM([_u(kinds=("equipment_inspect",), budget=BudgetConstraint(maximum=200, units=["daily"])),
                       SkillAnswer(answer="{{item:i1:name}} ตอนนี้ไม่ว่าง", item_ids=["i1"]), approve])
    r = await _pipeline(llm, MemoryItems(items)).execute(make_request("กล้อง i1 ว่างไหม"))
    # inspect ต้องเห็นสินค้าที่ไม่ว่าง/เกินงบ จึงตอบได้ตามจริงว่าไม่ว่าง
    assert [c["id"] for c in _prompt(llm, 1)["candidates"]] == ["i1", "i2"]
    assert r.items[0].id == "i1" and r.response_kind == "item_details"


async def test_pipeline_mixed_select_and_inspect_use_separate_candidate_sets():
    items = [make_item("i1", status="rented"), make_item("i2", rates={"daily": 100}),
             make_item("i3", rates={"daily": 900})]
    llm = PipelineLLM([_u(kinds=("equipment_select", "equipment_inspect"),
                          budget=BudgetConstraint(maximum=200, units=["daily"])),
                       SkillAnswer(answer="แนะนำ {{item:i2:name}}", item_ids=["i2"]),
                       SkillAnswer(answer="{{item:i1:name}} ไม่ว่าง", item_ids=["i1"]), approve])
    r = await _pipeline(llm, MemoryItems(items)).execute(make_request())
    prompts = {_prompt(llm, i)["mode"]: _prompt(llm, i) for i in (1, 2)}
    # คำแนะนำเห็นเฉพาะสินค้าที่ว่างและอยู่ในงบ ส่วน inspect เห็นสินค้าที่ไม่ว่าง/เกินงบด้วย
    assert [c["id"] for c in prompts["recommend"]["candidates"]] == ["i2"]
    assert [c["id"] for c in prompts["inspect"]["candidates"]] == ["i1", "i2", "i3"]
    assert [i.id for i in r.items] == ["i2", "i1"]


async def test_pipeline_mixed_turn_clarifies_from_filtered_candidates():
    items = [make_item("i1", status="rented"), make_item("i2"), make_item("i3")]
    llm = PipelineLLM([_u("usage", kinds=("equipment_select", "equipment_inspect")),
                       _clarify(item_sets=(("i2",), ("i3",), ("i2", "i3"))), approve])
    await _pipeline(llm, MemoryItems(items)).execute(make_request())
    assert [c["id"] for c in _prompt(llm, 1)["candidates"]] == ["i2", "i3"]


def test_recommend_validator_rejects_unavailable_or_over_budget_items():
    from pydantic import ValidationError
    from app.application.skills.catalog_answer import CatalogAnswerInput, CatalogAnswerSkill
    items = [make_item("i1", status="rented"), make_item("i2", rates={"daily": 900}), make_item("i3")]
    skill = CatalogAnswerSkill(FakeLLM([]), StubDocs(), 0.1)

    def inputs(mode):
        return CatalogAnswerInput(understanding=_u(budget=BudgetConstraint(maximum=500, units=["daily"])), mode=mode,
                                  candidates=[candidate_record(i, 600) for i in items], search=None, max_items=3,
                                  presentation=PRESENTATION, items=items)
    for item_id in ("i1", "i2"):
        answer = {"answer": "{{item:" + item_id + ":name}}", "item_ids": [item_id]}
        with pytest.raises(ValidationError) as error:
            skill.request(inputs("recommend")).schema.model_validate(answer)
        assert "answer_recommended_item_ineligible" in {e["type"] for e in error.value.errors()}
        # inspect ยังอ้างสินค้าเดียวกันได้ เพื่อบอกผู้ใช้ตามจริงว่าไม่ว่าง/เกินงบ
        skill.request(inputs("inspect")).schema.model_validate(answer)
    skill.request(inputs("recommend")).schema.model_validate({"answer": "{{item:i3:name}}", "item_ids": ["i3"]})


async def test_pipeline_select_still_filters_availability_and_budget():
    items = [make_item("i1", status="rented"), make_item("i2", rates={"daily": 900}),
             make_item("i3", rates={"daily": 100})]
    llm = PipelineLLM([_u(budget=BudgetConstraint(maximum=200, units=["daily"])),
                       SkillAnswer(answer="แนะนำ {{item:i3:name}}", item_ids=["i3"]), approve])
    await _pipeline(llm, MemoryItems(items)).execute(make_request())
    assert [c["id"] for c in _prompt(llm, 1)["candidates"]] == ["i3"]


async def test_pipeline_rejects_changed_knowledge_after_review():
    class ChangingKnowledge(MemoryKnowledge):
        calls = 0

        async def get_approved_knowledge(self):
            self.calls += 1
            return self.snapshot if self.calls == 1 else KnowledgeSnapshot("doc", "2", "sha2", ())

    llm = PipelineLLM([_u(kinds=("social",), categories=()), SkillAnswer(answer="สวัสดี"), approve])
    with pytest.raises(GuidanceGenerationError) as error:
        await _pipeline(llm, MemoryItems(_camera_items()), knowledge=ChangingKnowledge()).execute(make_request())
    assert error.value.code == "knowledge_changed"


def test_select_flow_follows_goal_kinds():
    assert select_flow(_u(kinds=("equipment_select", "external_knowledge"), search_query="q")) == "technical"
    assert select_flow(_u(kinds=("equipment_inspect",))) == "equipment"
    assert select_flow(_u(kinds=("app_info", "social"))) == "general"


def test_session_context_from_understanding_is_readable_next_turn():
    u = _u("usage", known_facts=[SourcedFact(dimension="trip", value="เที่ยว", source_message_ids=["current"])],
           budget=BudgetConstraint(maximum=500, units=["daily"]))
    context = SessionContext.from_understanding("s9", u, [], ["i1"])
    assert context.user_goal == u.restated_need and context.budget_max == 500 and context.budget_unit == "daily"
    assert context.known_facts[0].dimension == "trip" and context.referenced_item_ids == ["i1"]
    # ส่งกลับเข้ามาเป็นบริบทของรอบถัดไปได้ทั้งสอง pipeline (ผ่าน DTO เดียวกัน)
    request = make_request("ต่อ", session_id="s9", context=SessionContext.model_validate(context.model_dump()))
    assert request.context.categories == ["กล้อง"]


# ---------- review check / guard / cascade / SSE / container ----------

async def test_request_understood_check_is_skills_only():
    from app.application.dtos.chat_dto import ChatResponseDTO
    from app.domain.interfaces.generation_stage import Provenance
    # เส้นทางเดิม (PlanChatTurnUseCase) ใช้ ResponseReviewService ตัวเดียวกัน แต่ schema ต้องเหมือนเดิมทุกประการ
    from app.infrastructure.llm.provider_client import native_schema
    draft = ChatResponseDTO(response="สวัสดี")

    def monolith_approve(payload):
        return approve(payload, model=NativeResponseReview, checks=MONOLITH_CHECKS)
    # pipeline เดิมใช้ schema เดิมทุกประการ ไม่มี request_understood
    service = ResponseReviewService(PipelineLLM([monolith_approve]), "review", 0.1, LIMITS)
    review = await service.execute(make_request(), draft, [Provenance("fake", "fake-a")], [], [], [])
    assert "request_understood" not in review.checks.model_dump()
    assert "request_understood" not in json.dumps(NativeResponseReview.model_json_schema(by_alias=True))
    # skill pipeline ส่ง subclass ที่บังคับ check นี้ และยังผ่าน strict native schema ของ provider
    skills = ResponseReviewService(PipelineLLM([approve]), "review", 0.1, LIMITS, review_schema=SkillResponseReview)
    review = await skills.execute(make_request(), draft, [Provenance("fake", "fake-a")], [], [], [])
    assert review.checks.request_understood is True
    assert "request_understood" in json.dumps(native_schema(SkillResponseReview))


def test_review_json_schema_file_mirrors_model():
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    document = json.loads((root / "config/schemas/response_review.schema.json").read_text(encoding="utf-8"))
    assert document == NativeResponseReview.model_json_schema(by_alias=True)


async def test_runtime_guard_reports_remaining_logical_calls():
    from app.infrastructure.runtime.execution import LOGICAL_CALL_BUDGET, LogicalCallBudget, RuntimeExecutionGuard
    guard = object.__new__(RuntimeExecutionGuard)
    assert guard.remaining_logical_calls() is None
    token = LOGICAL_CALL_BUDGET.set(LogicalCallBudget(maximum=6, used=4))
    try:
        assert guard.remaining_logical_calls() == 2
    finally:
        LOGICAL_CALL_BUDGET.reset(token)


@pytest.mark.parametrize("phase", ["planning", "shortlist"])
async def test_cascade_treats_shortlist_like_planning_for_turn_holds(phase):
    from app.infrastructure.llm.cascade_llm_service import CascadeLLMService
    from app.infrastructure.runtime.execution import TURN_RESOURCES

    class Governor:
        def __init__(self):
            self.calls = []

        async def reserve_many(self, requests):
            self.calls.append(("reserve_many", requests))
            return [SimpleNamespace(sent=False, tokens=1), SimpleNamespace(sent=False, tokens=1)]

        async def wait_reserve(self, bucket, cost, deadline=None):
            self.calls.append(("wait_reserve", bucket))
            return SimpleNamespace(sent=False, tokens=1)

    service = object.__new__(CascadeLLMService)
    service.governor = Governor()
    service._review_candidates = lambda writer: [("fake", "reviewer", SimpleNamespace())]
    service._quota_bucket = lambda profile, provider, model: f"bucket:{model}"
    service._initial_review_cost = lambda profile: 10
    resources = {"cleanup": []}
    token = TURN_RESOURCES.set(resources)
    try:
        with generation_stage(phase):
            await service._turn_permit(phase, "fake", "writer", "bucket:writer", 5, None)
    finally:
        TURN_RESOURCES.reset(token)
    # ขั้นแรกของ turn ต้องจองโควตาผู้ตรวจไว้พร้อมกัน ไม่ใช่จองเฉพาะตัวเอง
    assert service.governor.calls[0][0] == "reserve_many"
    assert ("review_hold", id(service)) in resources


async def test_stream_maps_shortlist_to_planning_status():
    from app.application.dtos.chat_dto import ChatResponseDTO
    from app.application.use_cases.process_chat_message_use_case import ProcessChatMessageUseCase

    class FastPath:
        async def execute(self, request):
            for stage in ("planning", "shortlist", "evidence", "review"):
                with generation_stage(stage):
                    pass
            return ChatResponseDTO(response="ok")

    use_case = ProcessChatMessageUseCase(None, None, None, None, None, LIMITS, None, POLICY, 5, 50,
                                         fast_path=FastPath())
    events = [event async for event in use_case.execute_stream(make_request())]
    steps = [json.loads(e.split("data: ", 1)[1])["step"] for e in events if e.startswith("event: status")]
    assert steps == ["preparing", "planning", "evidence", "review"]
    planning = [json.loads(e.split("data: ", 1)[1]) for e in events if e.startswith("event: status")][1]
    assert planning["message"] == "กำลังวิเคราะห์คำถาม"


@pytest.mark.parametrize("pipeline", ["monolith", "skills"])
def test_container_selects_pipeline_by_flag(monkeypatch, pipeline):
    import app.core.container as container_module
    from app.application.use_cases.plan_chat_turn_use_case import PlanChatTurnUseCase

    class FlaggedGuard(container_module.RuntimeExecutionGuard):
        def __init__(self, *args):
            super().__init__(*args)
            self.runtime = self.runtime.model_copy(update={"pipeline": pipeline})

    monkeypatch.setattr(container_module, "RuntimeExecutionGuard", FlaggedGuard)
    built = container_module.Container()
    expected = SkillPipelineUseCase if pipeline == "skills" else PlanChatTurnUseCase
    assert isinstance(built.process_chat_message_use_case._fast_path, expected)


# ---------- final-fix: งบไม่มีหน่วย / งบ logical call รอบแรก / ยกเลิกการค้น / preload เอกสาร ----------

def _budget_question():
    labels = ["ไม่เกิน 300 บาทต่อวัน", "ไม่เกิน 600 บาทต่อวัน", "ไม่เกิน 50 บาทต่อชั่วโมง", "ไม่เกิน 100 บาทต่อชั่วโมง"]

    def choice(n, label):
        return {"id": f"b{n}", "label": label, "value": label, "supporting_item_ids": []}
    return ClarifyOutput.model_validate({"message": "ขอถามงบอีกนิดนะ", "questions": [{
        "id": "q1", "dimension": "budget_max", "title": "งบสูงสุดต่อช่วงเวลาเท่าไร", "branches": [],
        "choices": [choice(n, label) for n, label in enumerate(labels, 1)],
        "unrestricted_choice": choice(9, "ไม่จำกัดงบ")}]})


async def test_pipeline_budget_without_unit_asks_budget_instead_of_empty_answer():
    # eval budget-01 "มีงบ 300 เช่าอะไรได้บ้าง": ไม่บอกช่วงเวลา หน่วยงบจึงว่าง ต้องไม่ล้างผู้สมัครแล้วตอบว่าไม่มีของ
    llm = PipelineLLM([_u(categories=(), budget=BudgetConstraint(maximum=300, units=[])), _budget_question(), approve])
    r = await _pipeline(llm, MemoryItems(_camera_items())).execute(make_request("มีงบ 300 เช่าอะไรได้บ้าง"))
    understand_prompt = _prompt(llm, 0)
    # Understand เห็นหน่วยจริงของ catalog พร้อมชื่อที่แสดง
    assert understand_prompt["catalog_units"] == [{"unit": "daily", "label": "วัน"}]
    clarify_prompt = _prompt(llm, 1)
    assert clarify_prompt["open_dimensions"] == ["budget_max"]
    assert [c["id"] for c in clarify_prompt["candidates"]] == ["i1", "i2", "i3", "i4"]
    assert [q.dimension for q in r.questions] == ["budget_max"] and r.next_action == "clarify"


async def test_pipeline_budget_without_unit_answers_from_unfiltered_candidates_when_declined():
    llm = PipelineLLM([_u(categories=(), budget=BudgetConstraint(maximum=300, units=[]), clarification_declined=True),
                       SkillAnswer(answer="ลอง {{item:i4:name}}", item_ids=["i4"]), approve])
    r = await _pipeline(llm, MemoryItems(_camera_items())).execute(
        make_request("ข้ามไปเลย", questionnaire_skipped=True))
    # i4 ราคา 400/วัน แต่ยังเทียบกับงบที่ไม่มีหน่วยไม่ได้ จึงยังเป็นผู้สมัครและแนะนำได้
    assert [c["id"] for c in _prompt(llm, 1)["candidates"]] == ["i1", "i2", "i3", "i4"]
    assert [i.id for i in r.items] == ["i4"]


async def test_pipeline_rejects_turn_that_cannot_fit_logical_call_budget_before_writing():
    # สอง goal = เขียน 2 ชิ้น + review 1 แต่หลัง Understand เหลือ 1 call: ต้องหยุดก่อนเสีย token
    llm = PipelineLLM([_u(kinds=("social", "app_info"), categories=())])
    knowledge = MemoryKnowledge(KnowledgeSnapshot("doc", "1", "sha", (_article("rent"),)))
    with pytest.raises(GuidanceGenerationError) as error:
        await _pipeline(llm, MemoryItems(_camera_items()), knowledge=knowledge,
                        guard=BudgetGuard(llm, maximum=2)).execute(make_request())
    assert error.value.code == "logical_call_budget_insufficient"
    assert _stages(llm) == ["planning"]


async def test_pipeline_cancels_search_when_retrieval_fails():
    started, cancelled = asyncio.Event(), asyncio.Event()

    class HangingSearch(FakeSearch):
        async def search(self, query, max_results):
            started.set()
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                cancelled.set()
                raise

    async def gate():
        # ให้การค้นเริ่มก่อน แล้วฝั่งคลังจึงไปเจองบไม่พอสำหรับ shortlist
        await asyncio.wait_for(started.wait(), 1)

    llm = PipelineLLM([_u(kinds=("equipment_compare", "external_knowledge"), search_query="sensor")])
    pipeline = _pipeline(llm, MemoryItems(_camera_items(), gate=gate), search=HangingSearch(SearchOutcome(
        status="empty", query="")), guard=BudgetGuard(llm, maximum=3), max_candidates=2)
    with pytest.raises(GuidanceGenerationError) as error:
        await asyncio.wait_for(pipeline.execute(make_request()), 2)
    assert error.value.code == "logical_call_budget_insufficient"
    # task ค้นต้องถูกยกเลิกและเก็บผลแล้ว ไม่ค้างทำงานต่อโดยไม่มีใครรอ
    assert cancelled.is_set()
    assert _stages(llm) == ["planning"]


def test_container_preloads_skill_documents_at_startup(monkeypatch, tmp_path):
    import app.core.container as container_module
    from app.core.exceptions import DocumentNotApproved
    from app.infrastructure.knowledge.skill_document_repository import SkillDocumentRepository
    from tests.infrastructure.test_skill_documents import _persona, _skill, _write
    from app.domain.entities.skill_documents import SKILL_IDS

    persona_path, skills_dir = _write(tmp_path, _persona(), [_skill(skill_id) for skill_id in SKILL_IDS])

    class FlaggedGuard(container_module.RuntimeExecutionGuard):
        def __init__(self, *args):
            super().__init__(*args)
            self.runtime = self.runtime.model_copy(update={"pipeline": "skills"})

    monkeypatch.setattr(container_module, "RuntimeExecutionGuard", FlaggedGuard)
    # runtime ยังเปิด draft ได้ (conftest) แต่เอกสาร skill ถูกโหลดแบบ production: draft ต้องล้มตอนประกอบ ไม่ใช่ตอน request
    monkeypatch.setattr(container_module.SkillDocumentRepository, "from_environment", classmethod(
        lambda cls, *_: SkillDocumentRepository(persona_path, skills_dir, allow_draft=False)))
    with pytest.raises(DocumentNotApproved):
        container_module.Container()


# ---------- codex-fix: สัญญา understanding ที่ Flutter ถอด ----------

# ค่าที่ ChatUnderstandingModel.fromJson ของ Flutter ยอมรับ (frontend/lib/features/chatbot/data/models/
# chat_understanding_model.dart) ถ้าค่าใดผิดกลุ่ม Flutter โยน FormatException แม้ SSE จะส่ง ready สำเร็จ
FLUTTER_SCOPES = {"broad", "specific", "not_applicable"}
FLUTTER_ACTIONS = {"answer", "clarify"}
FLUTTER_FLOWS = {"general", "equipment", "technical"}
FLUTTER_KINDS = {"clarification", "conversation", "information", "overview", "recommendation", "item_details",
                 "comparison", "technical", "app_information"}


def assert_flutter_understanding(response):
    body = response.model_dump(mode="json")
    group = [body.get(key) for key in ("request_scope", "information_sufficient", "next_action", "response_flow")]
    if all(value is None for value in group):
        return
    assert body["request_scope"] in FLUTTER_SCOPES, body["request_scope"]
    assert isinstance(body["information_sufficient"], bool)
    assert body["next_action"] in FLUTTER_ACTIONS
    assert body["response_flow"] in FLUTTER_FLOWS
    assert body["response_kind"] is None or body["response_kind"] in FLUTTER_KINDS


@pytest.fixture(autouse=True)
def _every_skills_response_decodes_in_flutter(monkeypatch):
    # ห่อ assemble_response ของ pipeline ทุกการทดสอบในไฟล์นี้ ให้ทุกคำตอบที่ประกอบได้ผ่านกฎ decoder ของ Flutter
    import app.application.use_cases.skill_pipeline_use_case as module
    original = module.assemble_response

    def checked(**kwargs):
        response = original(**kwargs)
        assert_flutter_understanding(response)
        return response
    monkeypatch.setattr(module, "assemble_response", checked)


@pytest.mark.parametrize("kinds,expected", [
    (("equipment_select",), "broad"), (("equipment_inspect",), "specific"), (("equipment_compare",), "specific"),
    (("app_info",), "specific"), (("external_knowledge",), "specific"), (("social",), "not_applicable"),
    (("out_of_scope",), "not_applicable"), (("social", "equipment_select"), "broad"),
    (("social", "app_info"), "specific")])
def test_request_scope_follows_interpreted_goals(kinds, expected):
    from app.application.services.skill_response import request_scope
    assert request_scope(_u(kinds=kinds)) == expected


async def test_skills_response_kinds_and_scope_are_in_flutter_lists():
    from app.application.services.skill_response import _RESPONSE_KINDS
    # ทุก goal kind ที่ Understand ส่งได้ต้องแปลงเป็น response_kind ที่ Flutter รู้จัก
    from typing import get_args
    from app.domain.entities.understanding import GoalKind
    assert set(_RESPONSE_KINDS) == set(get_args(GoalKind))
    assert set(_RESPONSE_KINDS.values()) <= FLUTTER_KINDS
    llm = PipelineLLM([_u(kinds=("social",), categories=()), SkillAnswer(answer="สวัสดีครับผม"), approve])
    r = await _pipeline(llm, MemoryItems(_camera_items())).execute(make_request("สวัสดี"))
    assert r.request_scope == "not_applicable"
    assert_flutter_understanding(r)


# ---------- codex-fix: shortlist ใช้ primary ที่ตั้งไว้ได้แม้ถูกจองเป็นผู้ตรวจ ----------

def _held_service(calls):
    from app.infrastructure.llm.cascade_llm_service import CascadeLLMService

    class Governor:
        async def wait_reserve(self, bucket, cost, deadline=None):
            calls.append(("wait_reserve", bucket))
            return SimpleNamespace(sent=False, tokens=cost)

        async def replace_unused_many(self, old, requests):
            calls.append(("replace_unused_many", requests))
            return None

    service = object.__new__(CascadeLLMService)
    service.governor = Governor()
    service._review_candidates = lambda writer: []
    return service


async def test_shortlist_admits_model_held_for_review_without_moving_hold():
    from app.infrastructure.runtime.execution import TURN_RESOURCES
    calls = []
    service = _held_service(calls)
    hold = {"permit": SimpleNamespace(sent=False, tokens=10), "identity": ("groq", "gpt-oss-20b")}
    resources = {"cleanup": [], ("review_hold", id(service)): hold}
    token = TURN_RESOURCES.set(resources)
    try:
        with generation_stage("shortlist"):
            permit = await service._turn_permit("shortlist", "groq", "gpt-oss-20b", "bucket:20b", 5, None)
        # planning ของ monolith (ขั้นที่ไม่ใช่ shortlist) ยังห้ามใช้โมเดลที่จองไว้ตรวจเหมือนเดิม
        with generation_stage("planning"):
            blocked = await service._turn_permit("planning", "groq", "gpt-oss-20b", "bucket:20b", 5, None)
    finally:
        TURN_RESOURCES.reset(token)
    assert permit is not None and calls == [("wait_reserve", "bucket:20b")]
    assert blocked is None
    # hold ของผู้ตรวจยังเป็นโมเดลเดิมและ permit เดิม ไม่ถูกใช้ไปกับ shortlist
    assert resources[("review_hold", id(service))] is hold and hold["identity"] == ("groq", "gpt-oss-20b")


def test_shortlist_keeps_configured_order_while_other_stages_exclude_review_hold():
    calls = []
    service = _held_service(calls)
    hold = {"permit": SimpleNamespace(sent=False), "identity": ("groq", "gpt-oss-20b")}
    resources = {("review_hold", id(service)): hold}
    route = [("groq", "gpt-oss-20b"), ("groq", "qwen")]
    capture = SimpleNamespace(recovery_request=None)
    assert service._order_for_hold("shortlist", list(route), resources, hold, capture) == route
    assert service._order_for_hold("evidence", list(route), resources, hold, capture) == route
    # เส้นทางเดิมของ monolith (planning/repair) ยังตัดโมเดลผู้ตรวจออก
    assert service._order_for_hold("planning", list(route), resources, hold, capture) == [("groq", "qwen")]


# ---------- codex-fix: งานคู่ขนานที่ล้มต้องยกเลิกพี่น้องก่อนคลาย turn ----------

def _failing_and_hanging():
    started, cancelled = asyncio.Event(), asyncio.Event()

    async def hang(*_args, **_kwargs):
        started.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    async def fail(*_args, **_kwargs):
        # รอให้พี่น้องเริ่มทำงานก่อน แล้วจึงล้ม เพื่อจำลอง provider error กลาง turn
        await asyncio.wait_for(started.wait(), 1)
        raise GuidanceGenerationError("provider_failed")
    return hang, fail, cancelled


async def test_parallel_writers_cancel_siblings_when_one_fails():
    from app.application.services.skill_response import FinalStep
    hang, fail, cancelled = _failing_and_hanging()
    pipeline = _pipeline(PipelineLLM([]), MemoryItems([]))
    steps = [FinalStep("converse", "social", SimpleNamespace(run=hang), None),
             FinalStep("app_info", "app_info", SimpleNamespace(run=fail), None)]
    with pytest.raises(GuidanceGenerationError):
        await asyncio.wait_for(pipeline._run(steps), 2)
    # writer ที่ยังค้างต้องถูกยกเลิกและเก็บผลก่อน error ส่งออก ไม่ยิง provider ต่อหลัง turn ล้ม
    assert cancelled.is_set()


async def test_parallel_shortlists_cancel_siblings_when_one_fails():
    hang, fail, cancelled = _failing_and_hanging()
    items = [make_item(f"i{n}", rates={"daily": 100}) for n in range(1, 4)] + [
        make_item(f"r{n}", status="rented") for n in range(1, 4)]
    llm = PipelineLLM([_u(kinds=("equipment_select", "equipment_inspect"))])
    pipeline = _pipeline(llm, MemoryItems(items), max_candidates=2)
    runs = iter([hang, fail])
    pipeline._shortlist = SimpleNamespace(run=lambda *a, **k: next(runs)(*a, **k))
    with pytest.raises(GuidanceGenerationError):
        await asyncio.wait_for(pipeline.execute(make_request()), 2)
    assert cancelled.is_set()


# ---------- codex-fix: คำตอบแบบสอบถามเดิมใช้ได้เฉพาะเป้าหมายเดิม ----------

def _answered_camera_request(message, *, complete):
    def question(qid, dimension):
        return QuestionStep(id=qid, title=f"ถาม {dimension}", dimension=dimension, options=["ก", "ข", "ค"],
                            choices=[ChoiceOption(id=f"{qid}:c{n}", label=label, action_value=label)
                                     for n, label in enumerate(["ก", "ข", "ค"], 1)])
    questions = [question("b:q1", "usage")] + ([] if complete else [question("b:q2", "lens")])
    context = SessionContext(session_id="s1", user_goal="อยากเช่ากล้อง", categories=["กล้อง"], questions=questions)
    return make_request(message, session_id="s1", context=context,
                        questionnaire_answers=[QuestionnaireAnswer(question_id="b:q1", option_id="b:q1:c1")])


def _tent_items():
    return [make_item(f"t{n}", category="เต็นท์", rates={"daily": 100 * n}) for n in range(1, 4)]


async def test_new_goal_does_not_inherit_prior_questionnaire_answers():
    # ผู้ใช้ตอบ usage ของกล้องแล้วพิมพ์เปลี่ยนไปถามเต็นท์ระหว่างแบบสอบถามยังเปิดอยู่
    request = _answered_camera_request("เปลี่ยนใจ อยากเช่าเต็นท์แทน", complete=False)
    llm = PipelineLLM([_u("usage", categories=("เต็นท์",), topic_changed=True),
                       _clarify(item_sets=(("t1",), ("t2",), ("t3",))), approve])
    await _pipeline(llm, MemoryItems(_tent_items())).execute(request)
    # usage ของเต็นท์ยังไม่รู้ ต้องถามได้ ไม่ถูกตัดเพราะเคยตอบให้กล้อง
    assert _prompt(llm, 1)["open_dimensions"] == ["usage"]


async def test_completed_questionnaire_does_not_suppress_clarify_for_new_goal():
    request = _answered_camera_request("ขอเปลี่ยนเป็นเต็นท์", complete=True)
    assert request.questionnaire_complete
    llm = PipelineLLM([_u("usage", categories=("เต็นท์",), topic_changed=True),
                       _clarify(item_sets=(("t1",), ("t2",), ("t3",))), approve])
    r = await _pipeline(llm, MemoryItems(_tent_items())).execute(request)
    assert r.next_action == "clarify" and [q.dimension for q in r.questions] == ["usage"]


async def test_completed_questionnaire_on_same_goal_still_answers():
    request = _answered_camera_request("ตอบครบแล้ว", complete=True)
    llm = PipelineLLM([_u("usage"), SkillAnswer(answer="แนะนำ {{item:i1:name}}", item_ids=["i1"]), approve])
    r = await _pipeline(llm, MemoryItems(_camera_items())).execute(request)
    # เป้าหมายเดิมที่ตอบแบบสอบถามครบแล้วห้ามเริ่มชุดคำถามใหม่ (เหมือน monolith)
    assert not r.questions and r.next_action == "answer"


# ---------- codex-fix: ผู้ตรวจเห็นสินค้าที่แต่ละช้อยส์อ้าง ----------

async def test_reviewer_receives_private_choice_item_mapping():
    llm = PipelineLLM([_u("usage"), _clarify(), approve])
    r = await _pipeline(llm, MemoryItems(_camera_items())).execute(make_request("อยากได้กล้องไปเที่ยว"))
    review_prompt = _prompt(llm, 2)
    evidence = review_prompt["questionnaire_choice_evidence"]
    assert evidence == [{"question_id": r.questions[0].id, "choices": [
        {"id": "c1", "supporting_item_ids": ["i1"]}, {"id": "c2", "supporting_item_ids": ["i2"]},
        {"id": "c3", "supporting_item_ids": ["i3", "i4"]}]}]
    # สัญญา JSON/SSE ไม่เปลี่ยน: DTO สาธารณะยังไม่มี supporting_item_ids
    assert "supporting_item_ids" not in r.model_dump_json()


async def test_answer_review_and_monolith_review_have_no_choice_evidence():
    from app.application.dtos.chat_dto import ChatResponseDTO
    from app.domain.interfaces.generation_stage import Provenance
    llm = PipelineLLM([_u(), SkillAnswer(answer="แนะนำ {{item:i1:name}}", item_ids=["i1"]), approve])
    await _pipeline(llm, MemoryItems(_camera_items())).execute(make_request())
    assert "questionnaire_choice_evidence" not in _prompt(llm, 2)
    # monolith เรียก execute โดยไม่ส่ง choice_evidence: prompt ไม่มีคีย์ใหม่
    monolith = PipelineLLM([lambda payload: approve(payload, model=NativeResponseReview, checks=MONOLITH_CHECKS)])
    await ResponseReviewService(monolith, "review", 0.1, LIMITS).execute(
        make_request(), ChatResponseDTO(response="สวัสดี"), [Provenance("fake", "fake-a")], [], [], [])
    assert "questionnaire_choice_evidence" not in _prompt(monolith, 0)


# ---------- ความทนทานของ Clarify (คำถามที่ไม่มีสินค้าตรง / ถามถึงรายการเฉพาะ) ----------

async def test_inspect_goal_never_clarifies_even_with_unknowns():
    # ถามค่าปรับของรายการที่ระบุ ไม่มีอะไรให้เลือก จึงตอบจากข้อมูลรายการเลย ไม่ถามกลับ
    llm = PipelineLLM([_u("penalty_amount", kinds=("equipment_inspect",)),
                       SkillAnswer(answer="ค่าปรับของ {{item:i1:name}}", item_ids=["i1"]), approve])
    r = await _pipeline(llm, MemoryItems(_camera_items())).execute(make_request("กล้อง 1 คืนช้าปรับเท่าไหร่"))
    assert not r.questions and r.next_action == "answer"
    assert _stages(llm) == ["planning", "evidence", "review"]


async def test_clarify_that_finds_no_fitting_candidate_answers_instead():
    # Clarify เห็นผู้สมัครแล้วไม่มีชิ้นไหนตรงชนิดที่ขอ จึงตอบตามจริงว่าไม่มี แทนการบังคับแต่งช้อยส์
    no_fit = ClarifyOutput.model_validate({"message": "ไม่มีสินค้าที่ตรงชนิดที่ขอ", "questions": [],
                                           "no_candidate_fits": True})
    llm = PipelineLLM([_u("usage"), no_fit, SkillAnswer(answer="ตอนนี้ยังไม่มีรถตู้ให้เช่า"), approve])
    r = await _pipeline(llm, MemoryItems(_camera_items())).execute(make_request("ขอเช่ารถตู้"))
    assert not r.questions and r.next_action == "answer" and r.response == "ตอนนี้ยังไม่มีรถตู้ให้เช่า"
    assert _stages(llm) == ["planning", "evidence", "evidence", "review"]


async def test_clarify_structured_failure_falls_back_to_an_answer():
    from app.core.exceptions import AllLLMProvidersExhaustedException
    llm = PipelineLLM([_u("usage"), AllLLMProvidersExhaustedException(code="structured_output_invalid"),
                       SkillAnswer(answer="แนะนำ {{item:i1:name}}", item_ids=["i1"]), approve])
    r = await _pipeline(llm, MemoryItems(_camera_items())).execute(make_request("อยากได้กล้องไปเที่ยว"))
    assert not r.questions and r.next_action == "answer"
    assert _stages(llm) == ["planning", "evidence", "evidence", "review"]


async def test_clarify_quota_failure_is_not_hidden_by_the_fallback():
    from app.core.exceptions import AllLLMProvidersExhaustedException
    llm = PipelineLLM([_u("usage"), AllLLMProvidersExhaustedException(code="providers_exhausted")])
    with pytest.raises(AllLLMProvidersExhaustedException):
        await _pipeline(llm, MemoryItems(_camera_items())).execute(make_request("อยากได้กล้องไปเที่ยว"))


def test_clarify_must_either_ask_or_report_no_fit():
    from pydantic_core import PydanticCustomError
    from app.application.skills.clarify import ClarifyInput, ClarifySkill
    skill = ClarifySkill(None, StubDocs(), 0.1, policy=POLICY)
    records = [candidate_record(item, 600) for item in _camera_items()[:4]]
    inputs = ClarifyInput(_u("usage"), records, set())
    empty = ClarifyOutput.model_validate({"message": "ถาม", "questions": [], "no_candidate_fits": False})
    with pytest.raises(PydanticCustomError) as error:
        skill.validate(empty, inputs)
    assert "provider_requirement" in error.value.context
    asked_and_no_fit = _clarify().model_copy(update={"no_candidate_fits": True})
    with pytest.raises(PydanticCustomError):
        skill.validate(asked_and_no_fit, inputs)


async def test_answer_prices_follow_the_budget_unit_the_user_gave():
    # งบรายวัน: ราคาที่แสดงทั้งในข้อความและการ์ดต้องเป็นเรตรายวัน แม้ประกาศมีเรตรายชั่วโมงเป็นเรตหลัก
    item = make_item("i1", rates={"hourly": 50, "daily": 300}, description="กล้อง")
    budget = BudgetConstraint(maximum=400, units=["daily"])
    llm = PipelineLLM([_u(budget=budget), SkillAnswer(answer="{{item:i1:name}} {{item:i1:price_display}}",
                                                     item_ids=["i1"]), approve])
    presentation = {**PRESENTATION, "unit_labels": {"daily": "วัน", "hourly": "ชั่วโมง"}}
    pipeline = SkillPipelineUseCase(llm, MemoryItems([item]), MemoryKnowledge(),
                                    FakeSearch(SearchOutcome(status="empty", query="")), StubDocs(), LIMITS, POLICY,
                                    {**INTERPRETATION, "catalog_presentation": presentation}, _runtime())
    r = await pipeline.execute(make_request("งบ 400 ต่อวัน อยากได้กล้อง"))
    assert r.response.endswith("300 บาทต่อวัน")
    assert (r.items[0].price, r.items[0].price_unit) == (300, "daily")


# ---------- reviewer ที่ตัดสินขัดกับตัวเอง: ต้องเป็นการปฏิเสธ ไม่ใช่ 503 และห้ามผ่อนการอนุมัติ ----------

def _assessments(failed=()):
    return {name: {"reason": "เหตุผล", "field_paths": ["/response"], "passed": name not in failed} for name in CHECKS}


def test_failed_check_without_issue_is_a_rejection_not_a_contract_error():
    review = SkillResponseReview.model_validate({"assessments": _assessments(failed=("grounding",)),
                                                 "issues": [], "reviewed_surface_groups": []})
    verdict = review.as_review()
    assert verdict.semantic_pass is False and verdict.neutral_voice_pass is True


def test_cited_issue_with_all_checks_passed_is_still_a_rejection():
    review = SkillResponseReview.model_validate({"assessments": _assessments(), "reviewed_surface_groups": [],
        "issues": [{"kind": "semantic", "field_path": "/response", "quoted_text": "x", "reason": "ไม่ตรง"}]})
    assert review.as_review().semantic_pass is False


def _reject_with_bad_span(payload):
    assessments = _assessments(failed=("relevance",))
    return SkillResponseReview.model_validate({"assessments": assessments, "reviewed_surface_groups": [],
        "issues": [{"kind": "semantic", "field_path": "/response", "quoted_text": "ข้อความที่ไม่มีอยู่จริง",
                    "reason": "ไม่ตรงคำขอ"}]})


async def test_rejection_with_an_inexact_quote_goes_to_repair_instead_of_failing():
    llm = PipelineLLM([_u("usage", categories=("ไฟ",)), SkillAnswer(answer="ร่างแรก"), _reject_with_bad_span,
                       SkillAnswer(answer="ร่างที่แก้แล้ว"), approve])
    r = await _pipeline(llm, MemoryItems(_camera_items())).execute(make_request("อยากเช่าไฟ"))
    assert r.response == "ร่างที่แก้แล้ว"
    assert _stages(llm) == ["planning", "evidence", "review", "repair", "review"]
    # ผู้แก้ได้ข้อความทั้งฟิลด์แทน quote ที่ผิด จึงยังรู้ว่าปัญหาอยู่ตรงไหน
    feedback = _prompt(llm, 3)["review_feedback"]
    assert feedback["issues"][0]["quoted_text"] == "ร่างแรก"


async def test_an_approval_citing_plan_evidence_paths_is_accepted():
    # ผู้ตรวจอ้างหลักฐานจาก assistant_plan ได้ pointer นอกร่างเป็นข้อมูลประกอบ ไม่ใช่เหตุให้ทิ้งผลอนุมัติ
    def cites_plan(payload):
        data = approve(payload).model_dump(by_alias=True)
        data["assessments"]["context"]["field_paths"] = ["/assistant_plan/known_facts"]
        return SkillResponseReview.model_validate(data)
    llm = PipelineLLM([_u("usage", categories=("ไฟ",)), SkillAnswer(answer="ร่างแรก"), cites_plan])
    r = await _pipeline(llm, MemoryItems(_camera_items())).execute(make_request("อยากเช่าไฟ"))
    assert r.response == "ร่างแรก"


async def test_an_approval_that_skips_a_visible_surface_is_still_refused():
    def partial(payload):
        data = approve(payload).model_dump(by_alias=True)
        data["reviewed_surface_groups"] = []
        return SkillResponseReview.model_validate(data)
    llm = PipelineLLM([_u("usage", categories=("ไฟ",)), SkillAnswer(answer="ร่างแรก"), partial])
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        await _pipeline(llm, MemoryItems(_camera_items())).execute(make_request("อยากเช่าไฟ"))


async def test_repair_clarify_reporting_no_fit_answers_instead_of_crashing():
    # รอบแก้ของแบบสอบถามอาจรายงานว่าไม่มีผู้สมัครที่ตรง เคยทำให้ประกอบคำตอบด้วย questions ว่างจน IndexError
    no_fit = ClarifyOutput.model_validate({"message": "ไม่มีสินค้าที่ตรงชนิดที่ขอ", "questions": [],
                                           "no_candidate_fits": True})
    llm = PipelineLLM([_u("usage"), _clarify(), reject(), no_fit, SkillAnswer(answer="ตอนนี้ยังไม่มีของที่ตรง"), approve])
    r = await _pipeline(llm, MemoryItems(_camera_items())).execute(make_request("อยากได้กล้องไปเที่ยว"))
    assert not r.questions and r.response == "ตอนนี้ยังไม่มีของที่ตรง"
    assert _stages(llm) == ["planning", "evidence", "review", "repair", "repair", "review"]


async def test_repair_clarify_structured_failure_falls_back_to_an_answer():
    from app.core.exceptions import AllLLMProvidersExhaustedException
    llm = PipelineLLM([_u("usage"), _clarify(), reject(), AllLLMProvidersExhaustedException(code="structured_output_invalid"),
                       SkillAnswer(answer="แนะนำ {{item:i1:name}}", item_ids=["i1"]), approve])
    r = await _pipeline(llm, MemoryItems(_camera_items())).execute(make_request("อยากได้กล้องไปเที่ยว"))
    assert not r.questions and r.next_action == "answer"


def test_clarify_choices_may_share_items_but_must_still_split_candidates():
    from pydantic_core import PydanticCustomError
    from app.application.skills.clarify import ClarifySkill
    ids = {"i1", "i2", "i3"}
    # จำนวนวัน 1 กับ 2 วันอาจได้เต็นท์ชุดเดียวกัน แต่ 3 วันขึ้นไปได้อีกชุด คำถามยังช่วยแยกผู้สมัคร
    choices = [SimpleNamespace(supporting_item_ids=s) for s in (["i1"], ["i1"], ["i2", "i3"])]
    ClarifySkill._validate_ordinary_choices(choices, ids)
    # ถ้าทุกช้อยส์ได้ของชุดเดียวกัน คำถามนั้นไม่ช่วยตัดสินใจเลย ยังต้องปฏิเสธ
    same = [SimpleNamespace(supporting_item_ids=s) for s in (["i1"], ["i1"], ["i1"])]
    with pytest.raises(PydanticCustomError):
        ClarifySkill._validate_ordinary_choices(same, ids)


async def test_reviewer_sees_the_plan_it_judges_completeness_against():
    # reviewer เคยตัดสินคำขอกว้าง ๆ แบบไม่เห็นแผน (ขอให้ทั้งถามกลับและแนะนำ ขอให้แสดงทุกรายการเกินเพดาน)
    llm = PipelineLLM([_u("usage"), _clarify(), approve])
    await _pipeline(llm, MemoryItems(_camera_items())).execute(make_request("อยากได้กล้องไปเที่ยว"))
    plan = _prompt(llm, 2)["assistant_plan"]
    assert plan["restated_need"] == "อยากเช่ากล้องไปเที่ยว"
    assert plan["material_unknowns"] == ["usage"] and plan["max_items"] == POLICY.max_items
    assert plan["clarification_declined"] is False


async def test_reviewer_is_told_why_unknowns_were_not_asked_after_clarify_fallback():
    no_fit = ClarifyOutput.model_validate({"message": "ไม่มีสินค้าที่ตรง", "questions": [], "no_candidate_fits": True})
    llm = PipelineLLM([_u("usage"), no_fit, SkillAnswer(answer="ตอนนี้ยังไม่มีของที่ตรง"), approve])
    await _pipeline(llm, MemoryItems(_camera_items())).execute(make_request("อยากได้กล้องไปเที่ยว"))
    plan = _prompt(llm, 3)["assistant_plan"]
    assert plan["response_strategy"] == "answer_without_questions"


async def test_reviewer_sees_ask_strategy_for_a_questionnaire():
    llm = PipelineLLM([_u("usage"), _clarify(), approve])
    await _pipeline(llm, MemoryItems(_camera_items())).execute(make_request("อยากได้กล้องไปเที่ยว"))
    assert _prompt(llm, 2)["assistant_plan"]["response_strategy"] == "ask"


async def test_unaskable_unknowns_are_reported_as_answer_without_questions():
    # ผู้สมัครชิ้นเดียว Clarify ถามด้วยช้อยส์ที่อ้างของจริงไม่ได้ จึงตอบแทน ผู้ตรวจต้องรู้ว่าไม่ถามโดยตั้งใจ
    one = [make_item("i1", rates={"daily": 100})]
    llm = PipelineLLM([_u("usage"), SkillAnswer(answer="แนะนำ {{item:i1:name}}", item_ids=["i1"]), approve])
    await _pipeline(llm, MemoryItems(one)).execute(make_request("ไปแคมป์ครั้งแรก"))
    plan = _prompt(llm, 2)["assistant_plan"]
    assert plan["response_strategy"] == "answer_without_questions"


async def test_inspect_plan_does_not_show_unknowns_to_the_reviewer():
    # ถามสเปก/ความจุของรายการที่ระบุ ไม่มีอะไรให้ถามกลับ unknown ที่ Understand ใส่มาไม่ใช่สิ่งที่ต้องถามผู้ใช้
    llm = PipelineLLM([_u("capacity", kinds=("equipment_inspect",)),
                       SkillAnswer(answer="{{item:i1:name}} ไม่ระบุความจุ", item_ids=["i1"]), approve])
    await _pipeline(llm, MemoryItems(_camera_items())).execute(make_request("กล้อง 1 ใช้กี่คน"))
    plan = _prompt(llm, 2)["assistant_plan"]
    assert plan["material_unknowns"] == [] and plan["response_strategy"] == "answer"


async def test_mixed_request_tells_the_writer_which_parts_it_owns():
    # คำขอผสม: ส่วนแอปมาจากบทความที่อนุมัติ ผู้เขียนคำตอบสินค้าห้ามแต่งขั้นตอนแอปเอง และต้องตอบส่วนความรู้เว็บด้วย
    articles = (KnowledgeArticle("a1", "ขั้นตอนเช่า", "เปิดคำขอเช่าจากแชต",
                                 (KnowledgeSource("s", "r", None, None),), date(2026, 1, 1), "user",
                                 datetime(2026, 1, 1, tzinfo=timezone.utc), "x"),)
    knowledge = MemoryKnowledge(KnowledgeSnapshot("doc", "1", "sha", articles))
    search = FakeSearch(SearchOutcome(status="ok", query="q", sources=[
        SearchSource(title="t", url="https://e.x", domain="e.x", snippet="ควรพกน้ำ")]))
    u = _u(kinds=("equipment_select", "app_info", "external_knowledge"), search_query="q")
    llm = PipelineLLM([u, SkillAnswer(answer="แนะนำ {{item:i1:name}} และควรพกน้ำ", item_ids=["i1"], search_ids=["web:0"]),
                       SkillAnswer(answer="ใช้ตามบทความ", knowledge_ids=["a1"]), approve])
    await _pipeline(llm, MemoryItems(_camera_items()), knowledge=knowledge, search=search).execute(
        make_request("เช่ากล้องในแอปยังไง มีกล้องไหม ควรเตรียมอะไรอีก"))
    catalog_prompt = next(_prompt(llm, i) for i in range(len(llm.calls)) if "mode" in _prompt(llm, i))
    assert catalog_prompt["app_answered_separately"] is True
    assert catalog_prompt["answer_web_part"] is True


# ---------- คำทักทาย: เจ้าของกำหนดว่าไม่ต้องปัดตกด้วยเกณฑ์ความครบถ้วน (2026-11-30) ----------

def _social_reject(check, kind="semantic"):
    def build(payload):
        response = _draft(payload)["response"]
        assessments = {name: {"reason": "ผ่าน", "field_paths": ["/response"], "passed": True} for name in CHECKS}
        assessments[check] = {"reason": "ไม่ครบ", "field_paths": ["/response"], "passed": False}
        return SkillResponseReview.model_validate({"assessments": assessments, "reviewed_surface_groups": [],
            "issues": [{"kind": kind, "field_path": "/response", "quoted_text": response[:3], "reason": "x"}]})
    return build


@pytest.mark.parametrize("check", ["completeness", "relevance", "followups", "context"])
async def test_a_greeting_is_not_rejected_for_completeness_style_checks(check):
    llm = PipelineLLM([_u(kinds=("social",), categories=()), SkillAnswer(answer="สวัสดี ยินดีช่วยเรื่องเช่าอุปกรณ์"),
                       _social_reject(check)])
    r = await _pipeline(llm, MemoryItems(_camera_items())).execute(make_request("สวัสดี"))
    assert r.response == "สวัสดี ยินดีช่วยเรื่องเช่าอุปกรณ์"
    assert _stages(llm) == ["planning", "evidence", "review"]


@pytest.mark.parametrize("check,kind", [("ungendered_speaker", "neutral_voice"), ("grounding", "grounding")])
async def test_a_greeting_with_gendered_voice_or_invented_facts_is_still_repaired(check, kind):
    llm = PipelineLLM([_u(kinds=("social",), categories=()), SkillAnswer(answer="สวัสดี"), _social_reject(check, kind),
                       SkillAnswer(answer="สวัสดี ยินดีช่วย"), approve])
    r = await _pipeline(llm, MemoryItems(_camera_items())).execute(make_request("สวัสดี"))
    assert r.response == "สวัสดี ยินดีช่วย" and "repair" in _stages(llm)


async def test_equipment_answers_are_still_rejected_for_completeness():
    llm = PipelineLLM([_u("usage", categories=("ไฟ",)), SkillAnswer(answer="ร่างแรก"), _social_reject("completeness"),
                       SkillAnswer(answer="ร่างที่แก้"), approve])
    r = await _pipeline(llm, MemoryItems(_camera_items())).execute(make_request("อยากเช่าไฟ"))
    assert r.response == "ร่างที่แก้"


async def test_understand_sees_what_each_category_actually_holds():
    # เคยจัดโดรนพ่นยาเข้าหมวดแคมป์ปิงเพราะเห็นแค่ชื่อหมวด ส่งชื่อสินค้าในแต่ละหมวดให้ตัดสินจากของจริง
    llm = PipelineLLM([_u(kinds=("social",), categories=()), SkillAnswer(answer="สวัสดี"), approve])
    await _pipeline(llm, MemoryItems(_camera_items())).execute(make_request("สวัสดี"))
    contents = _prompt(llm, 0)["category_contents"]
    assert contents["กล้อง"] == ["สินค้า i1", "สินค้า i2", "สินค้า i3", "สินค้า i4"]
    assert "ไฟ" not in contents  # ของที่ไม่ว่างให้เช่าไม่ใช่สิ่งที่หมวดนั้น "มีให้เช่า"
