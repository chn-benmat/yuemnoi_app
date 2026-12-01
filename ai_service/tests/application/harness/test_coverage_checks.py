"""ปัญหาที่ตรวจด้วยโค้ดได้แน่นอน (live eval 2026-12-01): ราคาที่ถูกถาม ช่วงเวลาของงบ และทางเลือกเมื่อไม่มีของในงบ"""
from app.application.harness.coverage_checks import automatic_issues
from app.application.harness.evidence import TurnEvidence, budget_units, presentation_for
from tests.fakes.fixtures import PRESENTATION, budget, draft, length, make_item, shop, understanding


def _evidence(items=None, budget_=None, length_=None) -> TurnEvidence:
    items = shop() if items is None else items
    return TurnEvidence(items=items, articles=[], unapproved_topics=[],
                        presentation=presentation_for(PRESENTATION, budget_, items, length_), budget=budget_,
                        filter_units=budget_units(items, budget_), length=length_)


def test_price_question_without_amount_for_a_pick_is_unanswered():
    # odd-10: "มีกล้องมั้ย ราคาเท่าไหร่" ได้ชื่อมือถือแต่ไม่มีราคา
    written = draft("ไม่มีกล้อง ใช้มือถือแทนได้ มี **Samsung Galaxy S26** และ **ไฟจัดแสงถ่ายรูป**",
                    picks=[("phone", "alternative"), ("light", "alternative")])
    issues = automatic_issues(understanding(asks_price=True), written, _evidence())
    assert [issue.kind for issue in issues] == ["unanswered_question", "unanswered_question"]
    assert "Samsung Galaxy S26" in issues[0].problem
    assert automatic_issues(understanding(asks_price=False), written, _evidence()) == []


def test_price_on_a_following_bullet_counts():
    written = draft("ไม่มีกล้อง ใช้มือถือแทนได้\n- **Samsung Galaxy S26** – ถ่ายวิดีโอได้\n  ราคา 500 บาทต่อวัน",
                    picks=[("phone", "alternative")])
    assert automatic_issues(understanding(asks_price=True), written, _evidence()) == []


def test_unknown_budget_period_must_name_every_period():
    # budget-01: "งบ 300" ได้แค่ราคาต่อชั่วโมงแล้วบอกว่าอยู่ในงบทั้งหมด ไม่พูดถึงต่อวัน
    # ไฟมีทั้งเรตต่อชั่วโมงและต่อวัน เหมือนคลังจริงใน budget-01 จึงต้องพูดถึงทั้งสองช่วง
    items = [make_item("light", rates={"hourly": 100, "daily": 500}, name="ไฟจัดแสงถ่ายรูป")]
    evidence = _evidence(items, budget(300))
    written = draft("งบ 300 บาทเช่าได้ **ไฟจัดแสงถ่ายรูป** 100 บาทต่อชั่วโมง", picks=[("light", "exact")])
    issues = automatic_issues(understanding(budget=budget(300)), written, evidence)
    assert [issue.kind for issue in issues] == ["unclear"] and "ต่อวัน" in issues[0].problem
    # ช่วงต่อวันไม่มีของในงบเลยก็ยังต้องพูดถึง
    both = draft("ถ้าคิดต่อชั่วโมงเช่า **ไฟจัดแสงถ่ายรูป** ได้ ถ้าคิดต่อวันยังไม่มีชิ้นไหนอยู่ในงบ",
                 picks=[("light", "exact")])
    assert automatic_issues(understanding(budget=budget(300)), both, evidence) == []


def test_nothing_within_budget_and_no_items_needs_alternatives():
    # budget-02: "งบพันนึง 3 วัน" ตอบแค่ว่าไม่มีในงบ แล้วไม่เสนอของใกล้งบ
    items = [make_item("light", rates={"daily": 500}, name="ไฟจัดแสงถ่ายรูป")]
    evidence = _evidence(items, budget(1000), length(3, "daily"))
    turn = understanding(budget=budget(1000), rental_length=length(3, "daily"))
    issues = automatic_issues(turn, draft("งบ 1,000 บาท 3 วัน ไม่มีรายการที่อยู่ในงบ"), evidence)
    assert [issue.kind for issue in issues] == ["missing_alternatives"]
    offered = draft("ไม่มีในงบ ใกล้สุดคือ **ไฟจัดแสงถ่ายรูป** รวม 1,500 บาท", picks=[("light", "alternative")])
    assert automatic_issues(turn, offered, evidence) == []
    # มีของในงบแล้ว ไม่ใช่กรณีนี้
    cheap = _evidence(items, budget(2000), length(3, "daily"))
    assert automatic_issues(understanding(budget=budget(2000), rental_length=length(3, "daily")),
                            draft("มีของในงบ"), cheap) == []


def test_price_after_an_intro_that_names_every_pick_counts():
    # final review ข้อ 3: บทนำเอ่ยชื่อทุกชิ้นก่อน แล้วค่อยเป็น bullet พร้อมราคา
    written = draft("แนะนำ **Samsung Galaxy S26** และ **ไฟจัดแสงถ่ายรูป**\n- **Samsung Galaxy S26**\n  ราคา 500 บาทต่อวัน"
                    "\n- **ไฟจัดแสงถ่ายรูป**\n  ราคา 100 บาทต่อชั่วโมง",
                    picks=[("phone", "alternative"), ("light", "alternative")])
    assert automatic_issues(understanding(asks_price=True), written, _evidence()) == []


def test_missing_alternatives_only_counts_listings_in_the_wanted_categories():
    # final review ข้อ 5: ไม่มีโปรเจคเตอร์ และของที่ว่างเป็นเต็นท์คนละหมวด การไม่เสนออะไรคือคำตอบที่ถูก
    items = [make_item("tent", category="แคมป์ปิงและกิจกรรมกลางแจ้ง", rates={"daily": 2999})]
    turn = understanding(budget=budget(500, "daily"), categories=("เครื่องเสียงและอุปกรณ์จัดงาน",))
    assert automatic_issues(turn, draft("ไม่มีโปรเจคเตอร์ให้เช่า"), _evidence(items, budget(500, "daily"))) == []


def test_period_mention_accepts_other_wordings_and_only_picked_units():
    # final review ข้อ 6: "วันละ" ก็คือพูดถึงช่วงวันแล้ว และหน่วยของชิ้นที่ไม่ได้เลือกไม่ต้องพูดถึง
    items = [make_item("light", rates={"hourly": 100, "daily": 500}, name="ไฟจัดแสงถ่ายรูป"),
             make_item("bag", category="อื่น ๆ", rates={"weekly": 200}, name="กระเป๋าใบใหญ่")]
    written = draft("งบ 300 ถ้าคิดชั่วโมงละ 100 เช่า **ไฟจัดแสงถ่ายรูป** ได้ ถ้าวันละ 300 ยังไม่พอ",
                    picks=[("light", "exact")])
    presentation = {**PRESENTATION, "unit_labels": {**PRESENTATION["unit_labels"], "weekly": "สัปดาห์"}}
    evidence = TurnEvidence(items=items, articles=[], unapproved_topics=[],
                            presentation=presentation_for(presentation, budget(300), items), budget=budget(300),
                            filter_units=budget_units(items, budget(300)))
    assert automatic_issues(understanding(budget=budget(300)), written, evidence) == []
