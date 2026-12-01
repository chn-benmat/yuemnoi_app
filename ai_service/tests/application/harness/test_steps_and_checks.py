"""schema ต่อ turn ของแต่ละขั้น และการตรวจข้อความแบบ deterministic"""
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.application.harness.checks import (check_user_text, clean_user_text, listing_claims, mentions,
                                            strip_internal_references, unverified_amounts)
from app.application.harness.steps import AnswerStep, UnderstandStep
from app.domain.entities.turn import ReviewVerdict
from app.infrastructure.llm.provider_client import native_schema
from tests.fakes.fixtures import draft, understanding, verdict


def _answer_schema(item_ids=("a", "b"), available=("a",), articles=("policy.fees",), web=()):
    return AnswerStep(None, None, 0.1, 3).schema(tuple(item_ids), frozenset(available), tuple(articles), tuple(web))


def _validate(schema, model):
    return schema.model_validate(model.model_dump())


def test_answer_schema_binds_ids_to_turn_evidence():
    schema = _answer_schema()
    assert _validate(schema, draft("ok", picks=[("a", "exact")], knowledge_ids=("policy.fees",))).items[0].item_id == "a"
    with pytest.raises(ValidationError):
        _validate(schema, draft("ok", picks=[("zzz", "exact")]))
    with pytest.raises(ValidationError):
        _validate(schema, draft("ok", search_ids=("web:0",)))
    with pytest.raises(ValidationError):
        _validate(schema, draft("ok", picks=[("a", "exact"), ("a", "alternative")]))


def test_unavailable_listing_cannot_be_an_alternative_but_can_be_the_asked_item():
    schema = _answer_schema()
    assert _validate(schema, draft("ok", picks=[("b", "exact")])).items[0].item_id == "b"
    with pytest.raises(ValidationError) as error:
        _validate(schema, draft("ok", picks=[("b", "alternative")]))
    assert "answer_unavailable_alternative" in str(error.value)


@pytest.mark.parametrize("text", ["ดิฉันแนะนำตัวนี้", "กล้อง相机"])
def test_answer_rejects_gendered_pronoun_and_foreign_script(text):
    with pytest.raises(ValidationError):
        _validate(_answer_schema(), draft(text))


@pytest.mark.parametrize("text, cleaned", [
    ("มีให้เช่าครับ", "มีให้เช่า"), ("ได้ค่ะ ราคา 500 บาทนะคะ", "ได้ ราคา 500 บาทนะ"),
    ("สนใจไหมคะ? ดูเพิ่มได้ (web:0)", "สนใจไหม? ดูเพิ่มได้"), ("คะแนนรีวิวดีมาก", "คะแนนรีวิวดีมาก"),
    # "บังคับ" ลงท้ายด้วย "คับ" แต่เป็นคำปกติ การตัดทำให้ "ไม่บังคับ" กลายเป็น "ไม่บัง"
    ("ช่องนี้ไม่บังคับกรอก แต่แนะนำ", "ช่องนี้ไม่บังคับกรอก แต่แนะนำ"), ("ช่องนี้ไม่บังคับ", "ช่องนี้ไม่บังคับ"), ("ตามข้อบังคับ, ค่าปรับ", "ตามข้อบังคับ, ค่าปรับ"),
    ("ได้เลยคับ", "ได้เลย")])
def test_gendered_particles_and_web_codes_are_cleaned_instead_of_rejected(text, cleaned):
    assert clean_user_text(text) == cleaned


@pytest.mark.parametrize("text, cleaned", [
    ("**เต็นท์** (id 345) มีในคลัง", "**เต็นท์** มีในคลัง"), ("รุ่นนี้ [ID: 345] ว่าง", "รุ่นนี้ ว่าง"),
    ("(รหัสสินค้า 345) พร้อมเช่า", "พร้อมเช่า"), ("ราคา 345 บาท", "ราคา 345 บาท"),
    # live 2026-12-01 (mixed-03): "(รายการ 345)" หลุดถึงผู้ใช้
    ("มี **เต็นท์** (รายการ 345) ให้เช่า", "มี **เต็นท์** ให้เช่า"), ("**เต็นท์** (Item ID: 345) ว่าง", "**เต็นท์** ว่าง"),
    ("ดูข้อ (รายการ 3) ด้านล่าง", "ดูข้อ (รายการ 3) ด้านล่าง"),
    ("ISO สูง；ภาพสว่าง", "ISO สูง;ภาพสว่าง")])
def test_item_ids_and_fullwidth_punctuation_are_cleaned(text, cleaned):
    assert clean_user_text(text, ("345",)) == cleaned


@pytest.mark.parametrize("text, cleaned", [
    # live 2026-12-01: ชื่อฟิลด์ schema และรหัสบทความหลุดในคำตอบ
    ('**OPPO Reno16 Pro**: กล้องดี (match=alternative, reason="กล้องคุณภาพสูง") ราคา 300 บาท',
     "**OPPO Reno16 Pro**: กล้องดี ราคา 300 บาท"),
    ("- **เต็นท์** – พักค้างคืน (alternative)", "- **เต็นท์** – พักค้างคืน"),
    ("ชำระเมื่อรับอุปกรณ์ (ตามบทความ payment.methods)", "ชำระเมื่อรับอุปกรณ์"),
    ("ตามบทความ policy.fees ค่าบริการ 5%", "ค่าบริการ 5%"),
    ("เลือกแบบ match=exact ได้", "เลือกแบบ ได้"),
    ("- **OPPO** – มือถือ (ใช้แทนกล้อง) – match=alternative\n- **Samsung** – match=alternative",
     "- **OPPO** – มือถือ (ใช้แทนกล้อง)\n- **Samsung**"),
    ("ดูนโยบายค่าธรรมเนียมได้ในแอป", "ดูนโยบายค่าธรรมเนียมได้ในแอป")])
def test_schema_field_names_and_article_ids_are_cleaned(text, cleaned):
    assert clean_user_text(text, ("345",), ("payment.methods", "policy.fees")) == cleaned


def test_article_id_cleanup_handles_narrow_no_break_spaces():
    # live 2026-12-01: โมเดลใช้ U+202F ระหว่างคำกับรหัส ระบบเดิมลบแค่รหัสและเหลือ "(ดูบทความ  )"
    text = "ชำระด้วยเงินสดหรือพร้อมเพย์ (ดูบทความ payment.methods). ค่าปรับ 100 บาท"
    assert clean_user_text(text, (), ("payment.methods",)) == "ชำระด้วยเงินสดหรือพร้อมเพย์. ค่าปรับ 100 บาท"


def test_article_id_cleanup_keeps_the_facts_in_the_same_parentheses():
    # code review 2026-12-01: เดิมลบทั้งวงเล็บ ค่าปรับที่ผู้ใช้ถามจึงหายไปด้วย
    text = "ค่าปรับคืนช้า (ตาม policy.late_return คิดวันละ 100 บาท) จ่ายเมื่อคืน"
    assert clean_user_text(text, (), ("policy.late_return",)) == "ค่าปรับคืนช้า (คิดวันละ 100 บาท) จ่ายเมื่อคืน"


def test_cjk_punctuation_is_converted_to_thai_spacing():
    # live 2026-12-01: "、" และ "。" ไม่ถูกทั้งปฏิเสธและแปลง จึงหลุดถึงผู้ใช้
    text = "เต็นท์นี้เหมาะกับครอบครัว。ราคา 300 บาท、มัดจำ 500 บาท。"
    assert clean_user_text(text) == "เต็นท์นี้เหมาะกับครอบครัว ราคา 300 บาท, มัดจำ 500 บาท"


def test_label_in_parentheses_stays_when_no_article_id_was_removed():
    # code review 2026-12-01: "(ดู)" ถูกลบทุกครั้งที่ turn มีบทความ แม้ไม่เคยมีรหัสอยู่ตรงนั้น
    text = "กดปุ่มรายละเอียด (ดู) ที่มุมขวา"
    assert clean_user_text(text, (), ("payment.methods",)) == text


@pytest.mark.parametrize("text", ["ค่ะ", "ครับ (id a)"])
def test_answer_that_is_empty_after_cleanup_is_rejected_for_a_retry(text):
    with pytest.raises(ValidationError) as error:
        _validate(_answer_schema(), draft(text))
    assert "answer_empty_after_cleanup" in str(error.value)


def test_answer_allows_words_that_only_contain_the_letters():
    # "คะแนน" มี "คะ" แต่ไม่ใช่คำลงท้าย
    assert _validate(_answer_schema(), draft("คะแนนรีวิวยังไม่มี iPhone 16")).answer


def test_empty_catalog_and_no_web_force_empty_lists():
    schema = _answer_schema(item_ids=(), available=(), articles=(), web=())
    assert _validate(schema, draft("ยังไม่มีของในคลัง")).items == []
    with pytest.raises(ValidationError):
        _validate(schema, draft("ok", knowledge_ids=("policy.fees",)))


def test_understand_schema_binds_categories_and_budget_units():
    schema = UnderstandStep.schema(("กล้อง",), ("daily",))
    from tests.fakes.fixtures import budget
    assert _validate(schema, understanding(categories=("กล้อง",), budget=budget(300, "daily"))).budget.units == ["daily"]
    with pytest.raises(ValidationError):
        _validate(schema, understanding(budget=budget(300, "weekly")))
    empty = UnderstandStep.schema((), ())
    with pytest.raises(ValidationError):
        _validate(empty, understanding(categories=("กล้อง",)))


@pytest.mark.parametrize("schema", [UnderstandStep.schema(("กล้อง", "อื่น ๆ"), ("daily", "hourly")),
                                    UnderstandStep.schema((), ()), _answer_schema(), ReviewVerdict])
def test_schemas_convert_to_strict_provider_format(schema):
    document = native_schema(schema)
    # strict output ต้องระบุทุก property เป็น required และห้าม key เกิน
    assert set(document["required"]) == set(document["properties"])
    assert document["additionalProperties"] is False


def test_review_verdict_blocks_only_wrong_facts_and_invented_policy():
    assert not verdict().needs_repair
    assert verdict(unanswered=True).needs_repair and not verdict(unanswered=True).blocking
    assert [issue.kind for issue in verdict("voice", "wrong_fact", "invented_policy").blocking] == [
        "wrong_fact", "invented_policy"]
    assert verdict("unclear", unanswered=True).feedback()["unanswered_questions"] == ["มีกล้องให้เช่าไหม"]


def test_unverified_amounts_allows_evidence_and_rate_multiples():
    evidence = {Decimal("500"), Decimal("5")}
    text = "วันละ 500 บาท 3 วัน 1,500 บาท ค่าปรับ ฿5 แต่ร้านอื่น 1,234 บาท"
    assert unverified_amounts(text, evidence, [500.0]) == ["1,234 บาท"]
    assert unverified_amounts("ไม่มีราคา", evidence, []) == []


def test_internal_web_codes_are_removed_from_user_text():
    assert strip_internal_references("เลือกเซนเซอร์ใหญ่ (web:0, web:1) และเลนส์ไว [web:2] web:3") == \
        "เลือกเซนเซอร์ใหญ่ และเลนส์ไว"


@pytest.mark.parametrize("text, name, expected", [
    ("แนะนำ **Samsung Galaxy S26**", "Samsung Galaxy S26", True),
    ("ลองดู Galaxy รุ่นนี้", "Samsung Galaxy S26", True),
    ("ไฟ Advance Photo ใช้ถ่ายสินค้าได้", "ไฟสำหรับจัดไฟถ่ายรูป Advance Photo System Limited", True),
    ("ไม่มีรถตู้ให้เช่า", "เต็นท์สำหรับเดินป่า", False),
    ("รุ่น Pro ราคาดี", "OPPO Reno16 Pro", False),
])
def test_mentions_matches_full_name_or_long_name_words(text, name, expected):
    assert mentions(text, name) is expected


_SHOP = ["กระเป๋าเดินทางแบบมีล้อเคลื่อนที่ได้", "กระเป๋าหลุยส์ รุ่นClassic", "ชุดรวมเครื่องเสียง พร้อมใช้งาน",
         "MacBook Pro", "OPPO Reno16 Pro"]


@pytest.mark.parametrize("text, name, expected", [
    ("แนะนำ **กระเป๋าเดินทาง**", "กระเป๋าเดินทางแบบมีล้อเคลื่อนที่ได้", True),
    ("แนะนำ **กระเป๋า** ใบนี้", "กระเป๋าเดินทางแบบมีล้อเคลื่อนที่ได้", False),
    ("**กระเป๋าหลุยส์** หรูมาก", "กระเป๋าเดินทางแบบมีล้อเคลื่อนที่ได้", False),
    ("อีกชิ้นพร้อมใช้งาน", "ชุดรวมเครื่องเสียง พร้อมใช้งาน", False),
    ("**ชุดรวมเครื่องเสียง** มีไมค์", "ชุดรวมเครื่องเสียง พร้อมใช้งาน", True),
    ("ใช้ Reno16 ถ่ายได้", "OPPO Reno16 Pro", True),
])
def test_mentions_uses_unshared_prefixes_and_brand_words_only(text, name, expected):
    assert mentions(text, name, [other for other in _SHOP if other != name]) is expected


def test_mentions_ignores_zero_width_and_no_break_spaces_in_catalog_names():
    # clean_user_text ลบอักขระเหล่านี้จากคำตอบแล้ว ชื่อในคลังจึงต้องถูกแปลงแบบเดียวกันก่อนเทียบ
    assert mentions("แนะนำ **เต็นท์โดม 4 คน**", "เต็นท์​โดม 4 คน")
    assert mentions("แนะนำ **ชุดรวมเครื่องเสียง พร้อมใช้งาน**", "ชุดรวมเครื่องเสียง พร้อมใช้งาน")


def _listing(name):
    return {"name": name, "description": f"ประกาศของ {name}", "damage_terms": ""}


def test_listing_claims_split_one_thai_paragraph_by_listing_name():
    # ภาษาไทยคั่นประโยคด้วยช่องว่าง ย่อหน้าเดียวที่พูดถึงสองชิ้นต้องไม่ผูกคำอ้างของชิ้นหนึ่งกับอีกชิ้น
    text = "**เต็นท์ A** นอนได้ 4 คน ส่วน **เต็นท์ B** เหมาะกับ 2 คน"
    claims = {claim["listing"]: claim["reply_says"] for claim in
              listing_claims(text, [_listing("เต็นท์ A"), _listing("เต็นท์ B")])}
    assert claims == {"เต็นท์ A": ["เต็นท์ A** นอนได้ 4 คน ส่วน"], "เต็นท์ B": ["เต็นท์ B** เหมาะกับ 2 คน"]}


def test_listing_claims_skip_statements_about_unpicked_listings_with_the_same_prefix():
    text = "- **กระเป๋าเดินทาง 28 นิ้ว** มีล้อ 4 ล้อ\n- **กระเป๋าเดินทาง 24 นิ้ว** น้ำหนักเบา"
    [claim] = listing_claims(text, [_listing("กระเป๋าเดินทาง 24 นิ้ว")],
                             catalog_names=["กระเป๋าเดินทาง 24 นิ้ว", "กระเป๋าเดินทาง 28 นิ้ว"])
    assert claim["reply_says"] == ["กระเป๋าเดินทาง 24 นิ้ว** น้ำหนักเบา"]


def test_understand_schema_binds_rental_length_unit_and_forces_null_without_units():
    from tests.fakes.fixtures import length
    schema = UnderstandStep.schema(("กล้อง",), ("daily",))
    assert _validate(schema, understanding(rental_length=length(3, "daily"))).rental_length.amount == 3
    with pytest.raises(ValidationError):
        _validate(schema, understanding(rental_length=length(3, "weekly")))
    with pytest.raises(ValidationError):
        _validate(UnderstandStep.schema((), ()), understanding(rental_length=length(3, "daily")))


def test_check_user_text_accepts_neutral_thai():
    check_user_text(["ได้เลย มีให้เช่า", "ราคาต่อวันเท่าไร"])


def test_reply_with_template_placeholder_is_dropped():
    # live 2026-12-01 (policy-04): "<ชื่ออุปกรณ์ที่สนใจ>" จากตัวอย่างใน skill หลุดเป็นปุ่มตอบต่อ
    from app.application.harness.checks import clean_reply
    assert clean_reply("ขอดูค่าปรับของ <ชื่ออุปกรณ์ที่สนใจ>") == ""
    assert clean_reply("ราคา < 500 ไหม") == "ราคา < 500 ไหม"


def test_answer_rejects_more_alternatives_than_allowed():
    # live 2026-12-01: คำถามปลายเปิดได้การ์ด 6 ใบ หลายชิ้นเป็นของที่ไม่ช่วยงาน (ไฟถ่ายรูปไว้ดูบอล)
    from pydantic import ValidationError
    from app.domain.entities.turn import AnswerDraft, ItemPick
    schema = AnswerStep(None, None, 0.1, 6, max_alternatives=2).schema(
        ("a", "b", "c"), frozenset({"a", "b", "c"}), (), ())

    def picks(*matches):
        return AnswerDraft(answer="มี a b c", items=[ItemPick(item_id=i, match=m, reason="r")
                                                     for i, m in zip("abc", matches)],
                           knowledge_ids=[], search_ids=[], suggested_replies=[])
    with pytest.raises(ValidationError):
        _validate(schema, picks("alternative", "alternative", "alternative"))
    assert _validate(schema, picks("exact", "alternative", "alternative"))
