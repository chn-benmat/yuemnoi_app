from types import SimpleNamespace

import pytest
from pydantic_core import PydanticCustomError

from app.application.use_cases.query_items_use_case import QueryItemsUseCase
from app.domain.entities.catalog_guidance import PriceRequirement, SelectedItem, SelectionPlan
from app.domain.entities.item import Item


def _use_case():
    return QueryItemsUseCase(item_repository=None, llm_service=None, policy=SimpleNamespace(max_items=5))


def _plan(maximum):
    return SelectionPlan(
        mode="items", purpose="recommendation",
        selected_items=[SelectedItem(id="1", reason="ตรงงบรายวัน", evidence_fields=["rates"])],
        price_requirement=PriceRequirement(maximum=maximum, user_unit="daily", catalog_units=["daily"],
                                           interpretation="งบต่อวัน"),
        reasoning="เลือกจากเรตรายวัน")


def _decision(maximum):
    return SimpleNamespace(catalog_operation="selection", excluded_items=[], budget_max=maximum, budget_unit="daily")


# ประกาศมีเรตหลักรายชั่วโมง แต่ก็ให้เช่ารายวันด้วย
TRIPOD = Item(id="1", name="ขาตั้งกล้อง", category="กล้อง", price=80, type="hourly",
              rates={"hourly": 80, "daily": 300})


def test_a_daily_budget_accepts_an_item_whose_daily_rate_fits():
    _use_case().validate_selection(_plan(350), _decision(350), [TRIPOD])


def test_a_daily_budget_rejects_an_item_whose_daily_rate_is_over():
    with pytest.raises(PydanticCustomError):
        _use_case().validate_selection(_plan(250), _decision(250), [TRIPOD])


def test_the_catalog_shown_to_the_model_lists_every_rate():
    from app.application.services.catalog_guidance import catalog_snapshot, compact_catalog, presented_catalog

    presentation = {"amount_format": "f", "currency": "บาท", "price_template": "{amount} {currency}/{period}",
                    "unit_labels": {"hourly": "ชั่วโมง", "daily": "วัน"}, "status_labels": {}}
    catalog = compact_catalog(presented_catalog(catalog_snapshot([TRIPOD]), [TRIPOD], presentation))
    row = dict(zip(catalog["columns"], catalog["rows"][0]))

    assert row["rates"] == {"hourly": 80, "daily": 300}
    # เป็นข้อความเดียว เพื่อให้อ้างเป็น token {{item:ID:rates_display}} ได้ (token รับเฉพาะ scalar)
    assert row["rates_display"] == "80 บาท/ชั่วโมง, 300 บาท/วัน"
    # ค่าปรับของประกาศต้องไปถึงโมเดลพร้อมกับเรต
    assert (row["damage_fee"], row["late_return_fee"]) == (0, 0)


def test_every_displayed_rate_and_penalty_renders_as_a_catalog_token():
    from app.application.services.catalog_text import render_catalog_text

    presentation = {"amount_format": "f", "currency": "บาท", "price_template": "{amount} {currency}/{period}",
                    "unit_labels": {"hourly": "ชั่วโมง", "daily": "วัน"}, "status_labels": {}}
    item = TRIPOD.model_copy(update={"damage_fee": 500, "late_return_fee": 100})
    text = "{{item:%s:rates_display}} ปรับชำรุด {{item:%s:damage_fee}} คืนช้า {{item:%s:late_return_fee}}" % ((item.id,) * 3)

    assert render_catalog_text(text, [item], presentation=presentation) ==         "80 บาท/ชั่วโมง, 300 บาท/วัน ปรับชำรุด 500 คืนช้า 100"


PRESENTATION = {"amount_format": ",f", "currency": "บาท", "price_template": "{amount} {currency}/{period}",
                "unit_labels": {"hourly": "ชั่วโมง", "daily": "วัน"}, "status_labels": {}}


def test_price_display_follows_the_budget_unit_the_user_gave():
    from app.application.services.catalog_guidance import presented_record

    # ผู้ใช้ตั้งงบรายวัน ราคาที่แสดงต้องเป็นเรตรายวันของประกาศ ไม่ใช่เรตหลักรายชั่วโมง
    daily = presented_record(TRIPOD, {**PRESENTATION, "preferred_unit": "daily"})
    assert (daily["price_display"], daily["unit_display"]) == ("300 บาท/วัน", "วัน")
    # ไม่มีงบ หรือประกาศไม่มีหน่วยนั้น ใช้เรตหลักตามเดิม
    assert presented_record(TRIPOD, PRESENTATION)["price_display"] == "80 บาท/ชั่วโมง"
    hourly_only = Item(id="2", name="ไฟ", category="กล้อง", price=50, type="hourly", rates={"hourly": 50})
    assert presented_record(hourly_only, {**PRESENTATION, "preferred_unit": "daily"})["price_display"] == "50 บาท/ชั่วโมง"


def test_repair_and_review_evidence_carry_the_display_fields():
    from app.application.services.recovery_evidence import catalog_evidence

    draft = SimpleNamespace(items=[TRIPOD], references=[])
    evidence = catalog_evidence([TRIPOD], draft, {**PRESENTATION, "preferred_unit": "daily"})
    row = dict(zip(evidence["columns"], evidence["rows"][0]))
    # ขั้นแก้/ตรวจต้องเห็นราคาแบบเดียวกับที่ผู้เขียนเห็น จึงอ้าง token display ได้
    assert row["price_display"] == "300 บาท/วัน"
    assert row["rates_display"] == "80 บาท/ชั่วโมง, 300 บาท/วัน"


def test_penalty_fees_have_a_per_occurrence_display():
    from app.application.services.catalog_guidance import presented_record

    item = TRIPOD.model_copy(update={"damage_fee": 2000, "late_return_fee": 0})
    record = presented_record(item, PRESENTATION)
    # ค่าปรับคิดต่อครั้งตามฟอร์มลงประกาศ และ 0 แปลว่าประกาศไม่ได้กำหนด ไม่ใช่ "ปรับ 0 บาท"
    assert record["damage_fee_display"] == "2,000 บาท/ครั้ง"
    assert record["late_return_fee_display"] == "ไม่ได้กำหนด"


def test_a_bad_catalog_token_tells_the_retry_how_to_fix_it():
    from app.application.services.catalog_text import render_catalog_text

    # รอบสำรองได้รับเฉพาะรหัส+ข้อกำหนด จึงต้องบอกว่าฟิลด์ไหนใช้ได้ ไม่งั้นพลาดซ้ำ
    with pytest.raises(PydanticCustomError) as error:
        render_catalog_text("{{item:1:rates}}", [TRIPOD], presentation=PRESENTATION)
    assert "rates_display" in error.value.context["provider_requirement"]


def test_a_selection_may_cite_the_listing_penalty_fields_as_evidence():
    # ผู้เขียนอ้างค่าปรับเป็นหลักฐานของรายการ ถ้า enum ไม่มี Groq จะปฏิเสธทั้งคำตอบ (json_validate_failed)
    item = SelectedItem(id="1", reason="ตอบค่าปรับของรายการ",
                        evidence_fields=["name", "damage_fee", "late_return_fee", "damage_terms"])
    assert item.evidence_fields[1:] == ["damage_fee", "late_return_fee", "damage_terms"]


def test_item_card_numbers_match_the_displayed_budget_rate():
    from app.application.dtos.chat_dto import ItemDTO

    card = ItemDTO.from_entity(TRIPOD, {**PRESENTATION, "preferred_unit": "daily"})
    # ตัวเลขและหน่วยในการ์ดต้องเป็นเรตเดียวกับข้อความราคา ไม่งั้น client ได้ราคาคนละชุดกับในแชต
    assert (card.price, card.type, card.unit, card.price_unit, card.price_display) == (300, "daily", "daily", "daily", "300 บาท/วัน")
    primary = ItemDTO.from_entity(TRIPOD, PRESENTATION)
    assert (primary.price, primary.price_unit) == (80, "hourly")
