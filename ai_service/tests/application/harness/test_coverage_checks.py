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
    evidence = _evidence(budget_=budget(300))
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
