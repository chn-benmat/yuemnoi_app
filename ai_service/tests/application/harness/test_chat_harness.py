"""chat harness: ลำดับขั้น กติกาเผยแพร่ (ปัดตกเฉพาะข้อเท็จจริงผิด/นโยบายที่แต่ง) และการ์ดของทางเลือก"""
import json

import pytest

from app.core.exceptions import AllLLMProvidersExhaustedException
from app.domain.entities.search_source import SearchOutcome, SearchSource
from app.domain.entities.turn import QuestionCoverage, ReviewVerdict
from app.domain.exceptions import GuidanceGenerationError
from tests.fakes.fake_llm import FakeLLM
from tests.fakes.fake_search import FakeSearch
from tests.fakes.fixtures import (CallGuard, MemoryItems, MemoryKnowledge, StubDocs, article, budget, draft, length,
                                  make_harness, make_item, make_request, shop, understanding, verdict)


def _stages(llm):
    return [call["stage"] for call in llm.calls]


def _payload(llm, index):
    return json.loads(llm.calls[index]["prompt"])


async def test_clean_review_publishes_first_draft_with_full_client_contract():
    llm = FakeLLM([understanding(), draft(picks=[("phone", "alternative")]), verdict()])
    response = await make_harness(llm).execute(make_request())
    assert _stages(llm) == ["planning", "evidence", "review"]
    assert response.response.startswith("ตอนนี้ยังไม่มีกล้องให้เช่า")
    # Flutter ทิ้งคำตอบเมื่อค่ากลุ่มนี้เป็น null หรือนอกรายการ
    assert (response.request_scope, response.information_sufficient, response.next_action,
            response.response_flow, response.response_kind) == ("broad", True, "answer", "equipment", "recommendation")
    assert [item.id for item in response.items] == ["phone"]
    assert response.items[0].price_display == "500 บาทต่อวัน"
    assert response.questions == [] and response.clarification is None
    assert response.context.referenced_item_ids == ["phone"]
    assert response.suggested_replies == ["ราคาต่อวันเท่าไร"]


async def test_writer_sees_whole_shop_across_categories_and_every_question():
    covered = ReviewVerdict(coverage=[QuestionCoverage(question=q, answered=True) for q in ("มีกล้องไหม", "ราคาเท่าไร")],
                            issues=[])
    llm = FakeLLM([understanding(questions=("มีกล้องไหม", "ราคาเท่าไร")), draft(), covered])
    await make_harness(llm).execute(make_request())
    payload = _payload(llm, 1)
    # คลังเล็กส่งทั้งร้าน ผู้เขียนจึงเสนอมือถือ (คนละหมวด) แทนกล้องที่ไม่มีได้
    assert {item["id"] for item in payload["catalog"]["items"]} == {"light", "phone", "tent", "phone2"}
    assert payload["catalog"]["is_whole_shop"] is True
    assert payload["questions_to_answer"] == ["มีกล้องไหม", "ราคาเท่าไร"]
    assert payload["app_articles"][0]["id"] == "policy.fees"
    phone = next(item for item in payload["catalog"]["items"] if item["id"] == "phone")
    assert phone["prices"] == "500 บาทต่อวัน" and phone["available"] is True
    # ผู้ตรวจเห็นคำถามชุดเดียวกับผู้เขียน
    assert _payload(llm, 2)["questions_to_answer"] == ["มีกล้องไหม", "ราคาเท่าไร"]


async def test_exact_matches_are_listed_before_alternatives():
    text = "มี **Samsung Galaxy S26** และ **ไฟจัดแสงถ่ายรูป** ช่วยเรื่องแสง"
    llm = FakeLLM([understanding(), draft(text, picks=[("light", "alternative"), ("phone", "exact")]), verdict()])
    response = await make_harness(llm).execute(make_request())
    assert [item.id for item in response.items] == ["phone", "light"]


async def test_skills_follow_interpreted_tasks():
    docs = StubDocs()
    llm = FakeLLM([understanding(tasks=("catalog", "app_help")), draft(knowledge_ids=("policy.fees",)), verdict()])
    response = await make_harness(llm, docs=docs).execute(make_request("เช่ากล้องได้ไหม ค่าธรรมเนียมเท่าไร"))
    assert docs.requested[0] == ["understand"]
    assert docs.requested[1] == ["answer", "catalog", "app_help"]
    assert "criteria:catalog" in llm.calls[2]["system_instruction"]
    assert "criteria:app_help" in llm.calls[2]["system_instruction"]
    assert [ref.id for ref in response.references if ref.kind == "app_knowledge"] == ["policy.fees"]


async def test_non_blocking_issue_gets_one_repair_and_is_published():
    llm = FakeLLM([understanding(), draft("ร่างแรก"), verdict("unanswered_question", unanswered=True),
                   draft("ร่างที่แก้แล้ว"), verdict("voice")])
    response = await make_harness(llm).execute(make_request())
    assert _stages(llm) == ["planning", "evidence", "review", "repair", "review"]
    assert response.response == "ร่างที่แก้แล้ว"
    repair = _payload(llm, 3)
    assert repair["review_feedback"]["unanswered_questions"] == ["มีกล้องให้เช่าไหม"]
    assert repair["review_feedback"]["previous_draft"]["answer"] == "ร่างแรก"


async def test_recovery_reservation_is_at_least_as_large_as_the_real_repair_prompt():
    # code review 2026-12-01: เดิมจองจาก feedback ว่าง ซึ่งเล็กกว่า prompt รอบแก้จริงที่พกร่างแรกและ issue ไปด้วย
    first = "ร่างแรก " + "รายละเอียด " * 80
    llm = FakeLLM([understanding(), draft(first), verdict("wrong_fact", unanswered=True), draft("ร่างที่แก้"),
                   verdict()])
    await make_harness(llm).execute(make_request())
    reserved = llm.calls[2]["recovery_prompt"]
    repair = llm.calls[3]["prompt"]
    assert llm.calls[3]["stage"] == "repair" and len(reserved) >= len(repair)
    assert json.loads(reserved)["review_feedback"]["previous_draft"]["answer"] == first.strip()


async def test_blocking_issue_fixed_in_repair_is_published():
    llm = FakeLLM([understanding(), draft("ราคา 999 บาท"), verdict("wrong_fact"), draft("ราคา 500 บาทต่อวัน"),
                   verdict()])
    response = await make_harness(llm).execute(make_request())
    assert response.response == "ราคา 500 บาทต่อวัน"


async def test_blocking_issue_left_after_repair_is_rejected():
    llm = FakeLLM([understanding(), draft("ผิด"), verdict("invented_policy"), draft("ยังผิด"),
                   verdict("invented_policy")])
    with pytest.raises(GuidanceGenerationError) as error:
        await make_harness(llm).execute(make_request())
    assert error.value.code == "response_quality_rejected"
    assert error.value.review["issues"][0]["kind"] == "invented_policy"


async def test_repair_that_introduces_wrong_fact_falls_back_to_first_draft():
    llm = FakeLLM([understanding(), draft("ร่างแรก"), verdict("unclear"), draft("ร่างใหม่ที่ผิด"),
                   verdict("wrong_fact")])
    response = await make_harness(llm).execute(make_request())
    assert response.response == "ร่างแรก"


async def test_repaired_draft_with_more_problems_loses_to_the_first_draft():
    # live 2026-12-01: รอบแก้ตอบ "รายการต่อไปนี้อยู่ในงบ" แล้วไม่มีรายการ แต่ถูกเผยแพร่เพราะไม่มีปัญหาที่ปัดตก
    llm = FakeLLM([understanding(), draft("ร่างแรก"), verdict("unclear"), draft("ร่างที่แก้แต่แย่กว่า"),
                   verdict("missing_alternatives", unanswered=True)])
    response = await make_harness(llm).execute(make_request())
    assert response.response == "ร่างแรก"


async def test_repaired_draft_that_answers_everything_beats_many_style_issues():
    # code review 2026-12-01: ผลรวมน้ำหนักเดิมให้ปัญหาน้ำเสียง 6 ข้อหนักกว่าคำถามที่ไม่ได้ตอบ 1 ข้อ
    llm = FakeLLM([understanding(), draft("ร่างแรก"), verdict(unanswered=True), draft("ร่างที่ตอบครบ"),
                   verdict(*["voice"] * 6)])
    assert (await make_harness(llm).execute(make_request())).response == "ร่างที่ตอบครบ"


async def test_repaired_draft_with_fewer_problems_is_published():
    llm = FakeLLM([understanding(), draft("ร่างแรก"), verdict("unclear", "voice"), draft("ร่างที่แก้"),
                   verdict("voice")])
    assert (await make_harness(llm).execute(make_request())).response == "ร่างที่แก้"


async def test_reviewer_gets_each_recommended_listing_with_what_it_says():
    items = MemoryItems([make_item("bag", category="อื่น ๆ", name="กระเป๋าหลุยส์ รุ่นClassic",
                                   description="มีตำหนิเล็กน้อยตรงสายสะพายและซิป")])
    text = "- **กระเป๋าหลุยส์ รุ่นClassic** – สายสะพายและซิปทนทาน\n- ใช้ไปทะเลได้"
    llm = FakeLLM([understanding(), draft(text, picks=[("bag", "alternative")]), verdict()])
    await make_harness(llm, items).execute(make_request("ไปทะเลเช่าอะไรดี"))
    [claim] = _payload(llm, 2)["automatic_checks"]["listing_claims"]
    assert claim["listing_says"] == "มีตำหนิเล็กน้อยตรงสายสะพายและซิป"
    assert claim["reply_says"] == ["กระเป๋าหลุยส์ รุ่นClassic** – สายสะพายและซิปทนทาน"]


async def test_repair_failure_publishes_first_draft_only_without_blocking_issue():
    failure = AllLLMProvidersExhaustedException(code="deadline_exceeded")
    llm = FakeLLM([understanding(), draft("ร่างแรก"), verdict("unclear"), failure])
    assert (await make_harness(llm).execute(make_request())).response == "ร่างแรก"
    llm = FakeLLM([understanding(), draft("ร่างแรก"), verdict("wrong_fact"), failure])
    with pytest.raises(AllLLMProvidersExhaustedException):
        await make_harness(llm).execute(make_request())


async def test_no_call_budget_for_repair_follows_the_same_publish_rule():
    llm = FakeLLM([understanding(), draft("ร่างแรก"), verdict("unclear")])
    response = await make_harness(llm, guard=CallGuard(llm, maximum=4)).execute(make_request())
    assert response.response == "ร่างแรก" and len(llm.calls) == 3
    llm = FakeLLM([understanding(), draft("ร่างแรก"), verdict("wrong_fact")])
    with pytest.raises(GuidanceGenerationError):
        await make_harness(llm, guard=CallGuard(llm, maximum=4)).execute(make_request())


async def test_flow_follows_tasks():
    llm = FakeLLM([understanding(tasks=("converse",), wanted=None), draft("สวัสดี ยินดีช่วยหาของเช่า"), verdict()])
    guard = CallGuard(llm)
    response = await make_harness(llm, guard=guard).execute(make_request("สวัสดี"))
    assert guard.flows == ["general", "general"]
    assert (response.response_kind, response.request_scope, response.response_flow) == (
        "conversation", "not_applicable", "general")


async def test_web_search_runs_only_for_web_task_and_falls_back_to_restated_need():
    sources = [SearchSource(title="วิธีเลือกกล้อง", url="https://example.com/a", snippet="ดูเซนเซอร์")]
    search = FakeSearch(SearchOutcome(status="ok", query="q", sources=sources))
    llm = FakeLLM([understanding(tasks=("web_research",), search_query=" "), draft("ดูขนาดเซนเซอร์",
                   search_ids=("web:0",)), verdict()])
    response = await make_harness(llm, search=search).execute(make_request("เลือกกล้องยังไง"))
    assert search.queries == ["อยากเช่ากล้องไปถ่าย vlog"]
    assert _payload(llm, 1)["web"]["sources"][0]["id"] == "web:0"
    assert [source.url for source in response.search_sources] == ["https://example.com/a"]
    assert response.response_flow == "technical"

    search = FakeSearch(SearchOutcome(status="ok", query="q"))
    llm = FakeLLM([understanding(search_query="ไม่ควรค้น"), draft(), verdict()])
    await make_harness(llm, search=search).execute(make_request())
    assert search.queries == [] and _payload(llm, 1)["web"] is None


async def test_catalog_outage_fails_catalog_turns_but_not_app_questions():
    llm = FakeLLM([understanding(tasks=("app_help",), wanted=None), draft("ค่าธรรมเนียม 5%",
                   knowledge_ids=("policy.fees",)), verdict()])
    response = await make_harness(llm, MemoryItems([], fail=True)).execute(make_request("ค่าธรรมเนียมเท่าไร"))
    assert response.response == "ค่าธรรมเนียม 5%" and response.items == []
    llm = FakeLLM([understanding()])
    with pytest.raises(GuidanceGenerationError) as error:
        await make_harness(llm, MemoryItems([], fail=True)).execute(make_request())
    assert error.value.code == "catalog_unavailable"


async def test_catalog_outage_is_not_shown_as_an_empty_shop():
    # code review 2026-12-01: คลังอ่านไม่ได้แต่ผู้เขียนเห็น is_whole_shop=true กับรายการว่าง จึงอาจตอบว่าร้านไม่มีของ
    llm = FakeLLM([understanding(tasks=("app_help",), wanted=None), draft("คืนช้ามีค่าปรับตามประกาศ"), verdict()])
    await make_harness(llm, MemoryItems([], fail=True)).execute(make_request("คืนช้าโดนปรับไหม"))
    assert _payload(llm, 1)["catalog"] == {"is_whole_shop": False, "unavailable": True, "items": []}
    assert _payload(llm, 2)["evidence"]["catalog_unavailable"] is True
    # คลังอ่านได้ตามปกติ ธงนี้ต้องเป็น false
    llm = FakeLLM([understanding(), draft(), verdict()])
    await make_harness(llm).execute(make_request())
    assert _payload(llm, 1)["catalog"]["unavailable"] is False


async def test_questions_the_reviewer_leaves_out_count_as_unanswered():
    # code review 2026-12-01: ผู้ตรวจคืน coverage สั้นกว่าจำนวนคำถาม ร่างที่ตอบไม่ครบเคยถูกเผยแพร่โดยไม่เข้ารอบแก้
    questions = ("มีลำโพงไหม", "จ่ายเงินยังไง", "คืนช้าโดนปรับเท่าไหร่")

    def covering(*answered: str) -> ReviewVerdict:
        return ReviewVerdict(coverage=[QuestionCoverage(question=q, answered=True) for q in answered], issues=[])

    # ผู้ตรวจข้ามข้อกลาง: ต้องแจ้งรอบแก้ว่าข้อ 2 ยังไม่ได้ตอบ ไม่ใช่ข้อท้าย (code review รอบ 2)
    llm = FakeLLM([understanding(questions=questions), draft("ร่างแรก"), covering(questions[0], questions[2]),
                   draft("ร่างที่ตอบครบ"), covering(*questions)])
    response = await make_harness(llm).execute(make_request())
    assert _stages(llm) == ["planning", "evidence", "review", "repair", "review"]
    assert _payload(llm, 3)["review_feedback"]["unanswered_questions"] == ["จ่ายเงินยังไง"]
    assert response.response == "ร่างที่ตอบครบ"
    # รอบแก้ตอบได้น้อยกว่าร่างแรก ต้องเผยแพร่ร่างแรก
    llm = FakeLLM([understanding(questions=questions), draft("ร่างแรก"), covering(questions[0], questions[2]),
                   draft("ร่างที่แย่ลง"), covering(questions[0])])
    assert (await make_harness(llm).execute(make_request())).response == "ร่างแรก"


def test_review_schema_binds_coverage_to_the_turn_questions():
    from pydantic import ValidationError
    from app.application.harness.steps import ReviewStep
    schema = ReviewStep.schema(("มีลำโพงไหม", "จ่ายเงินยังไง"))
    with pytest.raises(ValidationError):
        schema.model_validate({"coverage": [{"question": "คำถามที่แต่งขึ้น", "answered": True}], "issues": []})
    assert schema.model_validate({"coverage": [], "issues": []}).needs_repair is False
    assert ReviewStep.schema(()) is ReviewVerdict


async def test_card_item_changed_while_writing_is_not_published():
    changed = [make_item("phone", category="โทรศัพท์และอุปกรณ์สื่อสาร", rates={"daily": 900}, name="Samsung Galaxy S26")]
    # อ่านครั้งที่ 3 คือการตรวจความสดหลัง review (1 = cache, 2 = refresh ระหว่างเข้าใจคำถาม)
    items = MemoryItems(shop(), after_reads={3: changed})
    llm = FakeLLM([understanding(), draft(picks=[("phone", "alternative")]), verdict()])
    with pytest.raises(GuidanceGenerationError) as error:
        await make_harness(llm, items).execute(make_request())
    assert error.value.code == "catalog_changed"


async def test_knowledge_changed_while_writing_is_not_published():
    llm = FakeLLM([understanding(), draft(), verdict()])
    knowledge = MemoryKnowledge([article()], digests=["first", "second"])
    with pytest.raises(GuidanceGenerationError) as error:
        await make_harness(llm, knowledge=knowledge).execute(make_request())
    assert error.value.code == "knowledge_changed"


async def test_budget_marks_listings_and_prices_cards_in_the_budget_unit():
    items = MemoryItems([make_item("cam", rates={"hourly": 100, "daily": 600}, name="กล้อง A"),
                         make_item("cam2", rates={"daily": 250}, name="กล้อง B")])
    text = "**กล้อง B** อยู่ในงบ ส่วน **กล้อง A** เกินงบ"
    llm = FakeLLM([understanding(budget=budget(300, "daily")),
                   draft(text, picks=[("cam2", "exact"), ("cam", "alternative")]), verdict()])
    response = await make_harness(llm, items).execute(make_request("กล้องงบไม่เกิน 300 ต่อวัน"))
    flags = {item["id"]: item["within_budget"] for item in _payload(llm, 1)["catalog"]["items"]}
    assert flags == {"cam": False, "cam2": True}
    assert [item.price_display for item in response.items] == ["250 บาทต่อวัน", "600 บาทต่อวัน"]
    assert response.context.budget_max == 300 and response.context.budget_unit == "daily"


def _shop_with_two_rates():
    return MemoryItems([make_item("bag", category="อื่น ๆ", rates={"hourly": 100, "daily": 600}, name="กระเป๋าเดินทาง"),
                        make_item("light", rates={"hourly": 100, "daily": 500}, name="ไฟจัดแสงถ่ายรูป")])


async def test_total_budget_for_a_length_is_compared_with_computed_totals():
    # "งบพันนึง ใช้ 3 วัน": งบรวม 1000 ไม่มีหน่วย + ระยะเวลา 3 วัน ต้องเทียบยอดรวมที่คำนวณจากเรตจริง
    llm = FakeLLM([understanding(budget=budget(1000), rental_length=length(3, "daily")),
                   draft("ยังไม่มีชิ้นไหนอยู่ในงบ ใกล้สุดคือ **ไฟจัดแสงถ่ายรูป** 1,500 บาท 3 วัน",
                         picks=[("light", "alternative")]), verdict()])
    response = await make_harness(llm, _shop_with_two_rates()).execute(make_request("งบพันนึง ใช้ 3 วัน"))
    payload = _payload(llm, 1)
    assert payload["budget"]["basis"] == "total_for_requested_length"
    records = {item["id"]: item for item in payload["catalog"]["items"]}
    assert records["light"]["total_for_requested_length"] == "1,500 บาท (3 วัน)"
    assert records["light"]["within_budget"] is False and records["light"]["over_budget_by"] == "500 บาท"
    assert records["bag"]["over_budget_by"] == "800 บาท"
    # การ์ดแสดงราคาต่อหน่วยของระยะเวลาที่ขอ และยอดรวมนี้ไม่ถูกส่งให้ผู้ตรวจเป็นจำนวนเงินที่ไม่มีที่มา
    assert response.items[0].price_display == "500 บาทต่อวัน"
    assert _payload(llm, 2)["automatic_checks"]["amounts_not_found_in_evidence"] == []


async def test_budget_without_period_is_compared_per_period_instead_of_guessed():
    llm = FakeLLM([understanding(budget=budget(300)), draft(), verdict(), draft(), verdict()])
    await make_harness(llm, _shop_with_two_rates()).execute(make_request("มีงบ 300 เช่าอะไรได้บ้าง"))
    payload = _payload(llm, 1)
    assert payload["budget"]["basis"] == "period_unknown"
    bag = next(item for item in payload["catalog"]["items"] if item["id"] == "bag")
    assert bag["within_budget_by_period"] == {"ต่อชั่วโมง": True, "ต่อวัน": False}
    assert "within_budget" not in bag
    # live 2026-12-01: ผู้เขียนยังเดาว่า "300 บาทต่อชั่วโมง" จึงให้รายชื่อแยกช่วงเวลาและบอกผู้ตรวจตรง ๆ
    assert payload["budget"]["fits_by_period"] == {"ต่อชั่วโมง": ["กระเป๋าเดินทาง", "ไฟจัดแสงถ่ายรูป"], "ต่อวัน": []}
    assert _payload(llm, 2)["automatic_checks"]["budget_period_stated_by_user"] is False


async def test_budget_period_without_rates_in_view_is_not_treated_as_unstated():
    # code review 2026-12-01: "งบ 300 ต่อวัน" แต่ประกาศที่เห็นคิดรายชั่วโมงเท่านั้น เคยถูกนับว่าผู้ใช้ไม่บอกช่วงเวลา
    many = [make_item(f"c{i}", rates={"daily": 300}) for i in range(3)] + \
           [make_item(f"s{i}", category="เครื่องเสียงและอุปกรณ์จัดงาน", rates={"hourly": 100}) for i in range(3)]
    llm = FakeLLM([understanding(budget=budget(300, "daily"), categories=("เครื่องเสียงและอุปกรณ์จัดงาน",)),
                   draft(), verdict(), draft(), verdict()])
    await make_harness(llm, MemoryItems(many), catalog_limit=4).execute(make_request("งบ 300 ต่อวัน มีลำโพงไหม"))
    payload = _payload(llm, 1)
    assert payload["budget"]["basis"] == "unit_not_in_catalog"
    assert "fits_by_period" not in payload["budget"]
    assert _payload(llm, 2)["automatic_checks"]["budget_period_stated_by_user"] is True


async def test_budget_per_unit_reports_how_far_over_each_listing_is():
    llm = FakeLLM([understanding(budget=budget(400, "daily")), draft(), verdict(), draft(), verdict()])
    await make_harness(llm, _shop_with_two_rates()).execute(make_request("ไม่เกินวันละ 400"))
    records = {item["id"]: item for item in _payload(llm, 1)["catalog"]["items"]}
    assert records["light"]["within_budget"] is False and records["light"]["over_budget_by"] == "100 บาทต่อวัน"


async def test_cards_the_answer_never_names_are_dropped_and_sent_to_repair():
    # live 2026-12-01: ถามรถตู้ ได้การ์ดเต็นท์ทั้งที่ข้อความไม่เอ่ยถึงเต็นท์เลย
    # และ "เริ่มทำ YouTube" ได้คำตอบที่ไม่มีสินค้าเลย เพราะการ์ดถูกตัดเงียบ ๆ
    text = "ตอนนี้ไม่มีรถตู้ให้เช่า ลองดู **Samsung Galaxy S26** ได้"
    llm = FakeLLM([understanding(), draft(text, picks=[("tent", "alternative"), ("phone", "alternative")]), verdict(),
                   draft(text, picks=[("phone", "alternative")]), verdict()])
    response = await make_harness(llm).execute(make_request("มีรถตู้ไหม"))
    assert [item["item_id"] for item in _payload(llm, 2)["draft"]["items"]] == ["phone"]
    issues = _payload(llm, 3)["review_feedback"]["issues"]
    assert any("เต็นท์เดินป่า" in issue["problem"] for issue in issues)
    assert [item.id for item in response.items] == ["phone"]


async def test_cards_with_no_names_in_the_text_are_listed_instead_of_dropped():
    # live 2026-12-01 (budget-02, qa-02): "พิจารณาตัวเลือกต่อไปนี้ได้" แล้วไม่มีรายการและการ์ดเลย
    text = "ไม่มีชิ้นไหนอยู่ในงบ แต่สามารถพิจารณาตัวเลือกต่อไปนี้ได้"
    llm = FakeLLM([understanding(), draft(text, picks=[("light", "alternative"), ("phone", "alternative")]),
                   verdict()])
    response = await make_harness(llm).execute(make_request("งบพันนึง ใช้ได้ 3 วัน"))
    expected = text + "\n- **ไฟจัดแสงถ่ายรูป** – ถ่ายวิดีโอได้\n- **Samsung Galaxy S26** – ถ่ายวิดีโอได้"
    assert response.response == expected
    assert [item.id for item in response.items] == ["light", "phone"]
    # ผู้ตรวจเห็นข้อความเดียวกับที่ผู้ใช้จะเห็น และไม่ต้องเสียรอบแก้เพราะการ์ดหาย
    assert _payload(llm, 2)["draft"]["answer"] == expected
    assert _stages(llm) == ["planning", "evidence", "review"]


async def test_listed_card_reason_does_not_repeat_the_listing_name():
    written = draft("ไม่มีชิ้นไหนอยู่ในงบ ตัวเลือกที่ใกล้สุดคือ", picks=[("light", "alternative")])
    written.items[0].reason = "ไฟจัดแสงถ่ายรูป ใช้งานได้ปกติ ราคา 1,500 บาท"
    llm = FakeLLM([understanding(), written, verdict()])
    response = await make_harness(llm).execute(make_request("งบพันนึง ใช้ได้ 3 วัน"))
    assert response.response.endswith("\n- **ไฟจัดแสงถ่ายรูป** – ใช้งานได้ปกติ ราคา 1,500 บาท")


async def test_item_ids_and_markdown_in_replies_are_cleaned_before_review():
    # live 2026-12-01: "**เต็นท์สำหรับเดินป่า** (id 345)" หลุดถึงผู้ใช้
    llm = FakeLLM([understanding(), draft("มี **เต็นท์เดินป่า** (id tent) ให้เช่า", picks=[("tent", "exact")],
                                          replies=("ขอดูราคา **เต็นท์เดินป่า**",)), verdict()])
    response = await make_harness(llm).execute(make_request("มีเต็นท์ไหม"))
    assert _payload(llm, 2)["draft"]["answer"] == "มี **เต็นท์เดินป่า** ให้เช่า"
    assert response.suggested_replies == ["ขอดูราคา เต็นท์เดินป่า"]
    assert [item.id for item in response.items] == ["tent"]


async def test_review_payload_reports_budget_period_only_when_a_budget_exists():
    llm = FakeLLM([understanding(), draft(), verdict()])
    await make_harness(llm).execute(make_request())
    assert _payload(llm, 2)["automatic_checks"]["budget_period_stated_by_user"] is None
    llm = FakeLLM([understanding(budget=budget(500, "daily")), draft(), verdict()])
    await make_harness(llm).execute(make_request("ไม่เกินวันละ 500"))
    assert _payload(llm, 2)["automatic_checks"]["budget_period_stated_by_user"] is True
    assert "fits_by_period" not in _payload(llm, 1)["budget"]


async def test_shortened_thai_name_keeps_its_card_but_shared_words_do_not():
    items = MemoryItems([make_item("bag", category="อื่น ๆ", name="กระเป๋าเดินทางแบบมีล้อเคลื่อนที่ได้"),
                         make_item("sound", category="เครื่องเสียง", name="ชุดรวมเครื่องเสียง พร้อมใช้งาน")])
    text = "แนะนำ **กระเป๋าเดินทาง** ใบนี้ สภาพพร้อมใช้งาน"
    llm = FakeLLM([understanding(), draft(text, picks=[("bag", "exact"), ("sound", "alternative")]), verdict(),
                   draft(text, picks=[("bag", "exact")]), verdict()])
    response = await make_harness(llm, items).execute(make_request("มีกระเป๋าเดินทางไหม"))
    # ชื่อไทยที่ย่อยังได้การ์ด ส่วนคำทั่วไป "พร้อมใช้งาน" ไม่นับว่าเอ่ยถึงชุดเครื่องเสียง
    assert [item.id for item in response.items] == ["bag"]


async def test_failed_cache_read_waits_for_refresh_before_understanding():
    items = MemoryItems(shop())
    original = items.get_all_items

    async def cache_down(*, refresh=False):
        if not refresh:
            from app.core.exceptions import DatabaseException
            raise DatabaseException("cache")
        return await original(refresh=True)
    items.get_all_items = cache_down
    llm = FakeLLM([understanding(rental_length=length(3, "daily")), draft(), verdict()])
    await make_harness(llm, items).execute(make_request("เช่า 3 วัน"))
    # หมวดและหน่วยเรตมาจากคลังที่ refresh ได้ ขั้นเข้าใจจึงผูกระยะเวลา 3 วันได้
    assert {unit["unit"] for unit in _payload(llm, 0)["catalog_overview"]["rate_units"]} == {"daily", "hourly"}
    assert _payload(llm, 1)["rental_length"] == {"amount": 3.0, "unit": "daily"}


async def test_branched_questionnaire_answer_reaches_the_model_with_its_label():
    from app.domain.entities.chat_result import SessionContext
    from app.domain.entities.clarification import ChoiceOption, QuestionStep
    first = QuestionStep(id="q1", title="ใช้ทำอะไร", choices=[ChoiceOption(id="video", label="ถ่ายวิดีโอ")])
    second = QuestionStep(id="q2", title="งบ", branch_question_id="q1", branch_titles={"video": "งบสำหรับวิดีโอ"},
                          choices=[ChoiceOption(id="video:low", label="ไม่เกิน 500")],
                          branch_choices={"video": [ChoiceOption(id="video:low", label="ไม่เกิน 500 ต่อวัน")]})
    context = SessionContext(session_id="s1", user_goal="หากล้อง", questions=[first, second])
    request = make_request("เลือกแล้ว", session_id="s1", context=context,
                           questionnaire_answers=[{"question_id": "q1", "option_id": "video"},
                                                  {"question_id": "q2", "option_id": "video:low"}])
    llm = FakeLLM([understanding(), draft(), verdict()])
    await make_harness(llm).execute(request)
    assert _payload(llm, 0)["conversation"]["questionnaire_answers"] == [
        {"question": "ใช้ทำอะไร", "answer": "ถ่ายวิดีโอ"}, {"question": "งบสำหรับวิดีโอ", "answer": "ไม่เกิน 500 ต่อวัน"}]


async def test_gendered_particle_is_cleaned_before_review_and_publishing():
    llm = FakeLLM([understanding(), draft("ยังไม่มีกล้องครับ", replies=("ราคาเท่าไรคะ",)), verdict()])
    response = await make_harness(llm).execute(make_request())
    assert _payload(llm, 2)["draft"]["answer"] == "ยังไม่มีกล้อง"
    assert response.response == "ยังไม่มีกล้อง" and response.suggested_replies == ["ราคาเท่าไร"]


async def test_reviewer_gets_amounts_missing_from_evidence():
    llm = FakeLLM([understanding(), draft("เช่า 2 วัน 1,000 บาท ส่วนอีกร้าน 777 บาท"), verdict()])
    await make_harness(llm).execute(make_request())
    # 1,000 = 500 x 2 วัน คำนวณได้จากเรตจริง ส่วน 777 ไม่มีที่มา
    assert _payload(llm, 2)["automatic_checks"]["amounts_not_found_in_evidence"] == ["777 บาท"]


async def test_large_catalog_is_narrowed_to_interpreted_categories():
    many = [make_item(f"c{i}", category="กล้องและอุปกรณ์ถ่ายภาพ") for i in range(3)] + \
           [make_item(f"t{i}", category="แคมป์ปิงและกิจกรรมกลางแจ้ง") for i in range(3)]
    llm = FakeLLM([understanding(categories=("แคมป์ปิงและกิจกรรมกลางแจ้ง",)), draft(), verdict()])
    await make_harness(llm, MemoryItems(many), catalog_limit=4).execute(make_request("มีเต็นท์ไหม"))
    payload = _payload(llm, 1)
    assert {item["id"] for item in payload["catalog"]["items"]} == {"t0", "t1", "t2"}
    assert payload["catalog"]["is_whole_shop"] is False


async def test_understand_sees_catalog_overview_and_enum_bound_categories():
    llm = FakeLLM([understanding(), draft(), verdict()])
    await make_harness(llm).execute(make_request())
    overview = _payload(llm, 0)["catalog_overview"]
    assert {entry["name"] for entry in overview["categories"]} == {
        "กล้องและอุปกรณ์ถ่ายภาพ", "โทรศัพท์และอุปกรณ์สื่อสาร", "แคมป์ปิงและกิจกรรมกลางแจ้ง"}
    assert {unit["unit"] for unit in overview["rate_units"]} == {"daily", "hourly"}
    with pytest.raises(Exception):
        await make_harness(FakeLLM([understanding(categories=("หมวดที่ไม่มีจริง",))])).execute(make_request())


async def test_context_from_previous_turn_reaches_both_steps():
    from app.domain.entities.chat_result import SessionContext
    context = SessionContext(session_id="s1", user_goal="หากล้อง", referenced_item_ids=["phone"])
    llm = FakeLLM([understanding(), draft(), verdict()])
    request = make_request("ตัวนี้ราคาเท่าไร", history=[("user", "มีกล้องไหม"), ("assistant", "มี Samsung")],
                           session_id="s1", context=context)
    response = await make_harness(llm).execute(request)
    for index in (0, 1):
        conversation = _payload(llm, index)["conversation"]
        assert conversation["previous_turn"]["referenced_item_ids"] == ["phone"]
        assert [m["content"] for m in conversation["messages"]] == ["มีกล้องไหม", "มี Samsung"]
    assert response.context.session_id == "s1"


async def test_large_catalog_keeps_listings_referenced_last_turn_or_named_now():
    # code review 2026-12-01: คลังใหญ่เกินเพดานตัดชิ้นที่ผู้ใช้อ้างถึง ("อันที่แนะนำเมื่อกี้", ชื่อที่ไม่ว่าง) ทิ้งได้
    from app.domain.entities.chat_result import SessionContext
    many = [make_item(f"t{i}", category="แคมป์ปิงและกิจกรรมกลางแจ้ง") for i in range(4)] + \
           [make_item("cam", name="กล้อง Fujifilm X100", status="rented"), make_item("old")]
    context = SessionContext(session_id="s1", user_goal="หาของแคมป์", referenced_item_ids=["old"])
    llm = FakeLLM([understanding(categories=("แคมป์ปิงและกิจกรรมกลางแจ้ง",)), draft(), verdict()])
    await make_harness(llm, MemoryItems(many), catalog_limit=3).execute(
        make_request("กล้อง Fujifilm X100 ว่างหรือยัง แล้วอันเมื่อกี้ล่ะ", session_id="s1", context=context))
    ids = [item["id"] for item in _payload(llm, 1)["catalog"]["items"]]
    assert ids[:2] == ["cam", "old"] and len(ids) == 3


async def test_reviewer_sees_the_same_budget_and_length_as_the_writer():
    llm = FakeLLM([understanding(budget=budget(300)), draft(), verdict(), draft(), verdict()])
    await make_harness(llm).execute(make_request("งบ 300 มีอะไรบ้าง"))
    assert _payload(llm, 2)["budget"] == _payload(llm, 1)["budget"]
    assert _payload(llm, 2)["budget"]["basis"] == "period_unknown"
    assert _payload(llm, 2)["rental_length"] is None


async def test_fresh_refresh_failure_falls_back_to_the_cached_catalog():
    # cache อ่านได้แต่ refresh ล้ม: ตอบจากคลังจริงใน cache แทนการตอบ error ทั้ง turn
    items = MemoryItems(shop())

    async def refresh_down(*, refresh=False):
        if refresh:
            from app.core.exceptions import DatabaseException
            raise DatabaseException("refresh")
        return shop()
    items.get_all_items = refresh_down
    llm = FakeLLM([understanding(), draft(picks=[("phone", "alternative")]), verdict()])
    response = await make_harness(llm, items).execute(make_request())
    assert [item.id for item in response.items] == ["phone"]
    assert _payload(llm, 1)["catalog"]["unavailable"] is False


def test_short_generic_names_are_not_pinned_by_substring():
    from app.application.harness.evidence import catalog_view
    many = [make_item("lamp", name="ไฟ", category="อื่น ๆ")] + [make_item(f"t{i}") for i in range(4)]
    view = catalog_view(many, understanding(categories=("กล้องและอุปกรณ์ถ่ายภาพ",)), 3, message="มีไฟฉายไหม")
    assert "lamp" not in [item.id for item in view]


async def test_price_question_without_price_goes_to_repair():
    # live 2026-12-01 (odd-10): ผู้ตรวจนับว่าตอบแล้วทั้งที่ไม่มีราคา โค้ดจึงส่งเข้ารอบแก้เอง
    llm = FakeLLM([understanding(asks_price=True), draft(picks=[("phone", "alternative")]), verdict(),
                   draft("ไม่มีกล้อง มี **Samsung Galaxy S26** 500 บาทต่อวัน", picks=[("phone", "alternative")]),
                   verdict()])
    response = await make_harness(llm).execute(make_request("มีกล้องมั้ย ราคาเท่าไหร่"))
    assert _stages(llm) == ["planning", "evidence", "review", "repair", "review"]
    issues = _payload(llm, 3)["review_feedback"]["issues"]
    assert issues[0]["kind"] == "unanswered_question" and "Samsung Galaxy S26" in issues[0]["problem"]
    assert response.response.endswith("500 บาทต่อวัน")


def _claims(*found) -> "ClaimFindings":
    from app.domain.entities.turn import ClaimFindings, UnsupportedClaim
    return ClaimFindings(unsupported=[UnsupportedClaim(listing=listing, quote=quote, problem="not stated")
                                      for listing, quote in found])


_OVERCLAIM = "ไม่มีกล้อง มี **OPPO Reno16 Pro** ประกาศระบุว่ากล้องใช้งานได้ปกติ"


def _oppo_shop():
    return MemoryItems([make_item("oppo", category="โทรศัพท์และอุปกรณ์สื่อสาร", name="OPPO Reno16 Pro",
                                  description="โทรศัพท์ไม่มีตำหนิ ตัวเครื่องสะอาด")])


async def test_claim_check_turns_unsupported_camera_claim_into_repair():
    # live 2026-12-01 (mixed-01): อ้างว่าประกาศระบุกล้อง ทั้งที่ประกาศไม่พูดถึงกล้อง ผู้ตรวจหลักปล่อยผ่าน
    llm = FakeLLM([understanding(), draft(_OVERCLAIM, picks=[("oppo", "alternative")]), verdict(),
                   _claims(("OPPO Reno16 Pro", "ประกาศระบุว่ากล้องใช้งานได้ปกติ")),
                   draft("ไม่มีกล้อง มี **OPPO Reno16 Pro** ซึ่งประกาศไม่ได้ระบุเรื่องกล้อง", picks=[("oppo", "alternative")]),
                   verdict()])
    response = await make_harness(llm, _oppo_shop(), claim_check=True).execute(make_request())
    # ขั้นตรวจคำอ้างรันเฉพาะร่างแรก ทั้ง turn จึงใช้ 6 call ตามเพดานของ runtime
    assert _stages(llm) == ["planning", "evidence", "review", "shortlist", "repair", "review"]
    issue = _payload(llm, 4)["review_feedback"]["issues"][0]
    assert issue["kind"] == "wrong_fact" and issue["quote"] == "ประกาศระบุว่ากล้องใช้งานได้ปกติ"
    assert "ไม่ได้ระบุเรื่องกล้อง" in response.response
    # ขั้นตรวจคำอ้างเห็นคู่ข้อความกับประกาศ และเป็นโมเดลคนละตัวกับผู้เขียน
    assert json.loads(llm.calls[3]["prompt"])["listings"][0]["listing"] == "OPPO Reno16 Pro"
    assert "instruction:claims" in llm.calls[3]["system_instruction"]


async def test_claim_finding_with_quote_not_in_draft_is_ignored():
    llm = FakeLLM([understanding(), draft(_OVERCLAIM, picks=[("oppo", "alternative")]), verdict(),
                   _claims(("OPPO Reno16 Pro", "กล้องคมชัดระดับโปร"))])
    response = await make_harness(llm, _oppo_shop(), claim_check=True).execute(make_request())
    assert _stages(llm) == ["planning", "evidence", "review", "shortlist"] and response.response == _OVERCLAIM


async def test_repair_that_keeps_a_flagged_claim_is_still_rejected():
    # คำอ้างที่ขั้นตรวจเจอในร่างแรกยังถูกนับในร่างที่แก้ แม้ไม่ได้เรียกขั้นตรวจซ้ำ
    llm = FakeLLM([understanding(), draft(_OVERCLAIM, picks=[("oppo", "alternative")]), verdict(),
                   _claims(("OPPO Reno16 Pro", "ประกาศระบุว่ากล้องใช้งานได้ปกติ")),
                   draft(_OVERCLAIM + " สภาพสะอาด", picks=[("oppo", "alternative")]), verdict()])
    with pytest.raises(GuidanceGenerationError) as error:
        await make_harness(llm, _oppo_shop(), claim_check=True).execute(make_request())
    assert error.value.code == "response_quality_rejected"


async def test_claim_check_is_skipped_without_listing_claims():
    llm = FakeLLM([understanding(tasks=("app_help",), wanted=None), draft("จ่ายด้วยเงินสดหรือพร้อมเพย์"), verdict()])
    await make_harness(llm, claim_check=True).execute(make_request("จ่ายเงินยังไง"))
    assert _stages(llm) == ["planning", "evidence", "review"]


async def test_claim_check_failure_does_not_fail_the_turn():
    # final review ข้อ 2: ขั้นตรวจคำอ้างเป็นด่านเสริม ล้มเองแล้วทั้ง turn ต้องไม่ล้ม (ผู้ตรวจหลักยังเห็น listing_claims)
    llm = FakeLLM([understanding(), draft(_OVERCLAIM, picks=[("oppo", "alternative")]), verdict(),
                   AllLLMProvidersExhaustedException(code="all_providers_failed")])
    response = await make_harness(llm, _oppo_shop(), claim_check=True).execute(make_request())
    assert response.response == _OVERCLAIM


async def test_repair_that_denies_the_claim_with_the_same_words_is_published():
    # final review ข้อ 4: ร่างที่แก้ใช้คำเดิมในประโยคปฏิเสธ ต้องไม่ถูกนับว่ายังอ้างเกินประกาศ
    llm = FakeLLM([understanding(), draft(_OVERCLAIM, picks=[("oppo", "alternative")]), verdict(),
                   _claims(("OPPO Reno16 Pro", "กล้องใช้งานได้ปกติ")),
                   draft("ไม่มีกล้อง มี **OPPO Reno16 Pro** แต่ประกาศไม่ได้ระบุว่ากล้องใช้งานได้ปกติหรือไม่",
                         picks=[("oppo", "alternative")]), verdict()])
    response = await make_harness(llm, _oppo_shop(), claim_check=True).execute(make_request())
    assert "ไม่ได้ระบุ" in response.response


async def test_claim_check_is_skipped_when_it_would_leave_no_repair_budget():
    # final review ข้อ 7: flow general มี 5 call ถ้าตรวจคำอ้างจะเหลือไม่พอสำหรับรอบแก้
    llm = FakeLLM([understanding(), draft(_OVERCLAIM, picks=[("oppo", "alternative")]), verdict("unclear"),
                   draft(_OVERCLAIM + " สภาพสะอาด", picks=[("oppo", "alternative")]), verdict()])
    response = await make_harness(llm, _oppo_shop(), claim_check=True, guard=CallGuard(llm, maximum=5)).execute(
        make_request())
    assert _stages(llm) == ["planning", "evidence", "review", "repair", "review"]
    assert response.response.endswith("สภาพสะอาด")


async def test_extra_alternatives_are_trimmed_and_sent_to_repair_instead_of_rejected():
    # final review ข้อ 8: การปฏิเสธร่างเคยเป็นต้นเหตุหลักของ structured_output_invalid
    text = "ไม่มีกล้อง มี **Samsung Galaxy S26** **ไฟจัดแสงถ่ายรูป** และ **เต็นท์เดินป่า**"
    picks = [("phone", "alternative"), ("light", "alternative"), ("tent", "alternative")]
    llm = FakeLLM([understanding(), draft(text, picks=picks), verdict(), draft(text, picks=picks[:2]), verdict()])
    response = await make_harness(llm, max_alternatives=2).execute(make_request())
    feedback = _payload(llm, 3)["review_feedback"]["issues"]
    assert any(issue["kind"] == "irrelevant_item" and "เต็นท์เดินป่า" in issue["problem"] for issue in feedback)
    assert [item.id for item in response.items] == ["phone", "light"]
