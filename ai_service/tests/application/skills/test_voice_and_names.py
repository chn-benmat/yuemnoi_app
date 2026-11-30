import pytest
from pydantic_core import PydanticCustomError

from app.application.skills.answer import SkillAnswer, reject_gendered_speech


@pytest.mark.parametrize("text", ["ยินดีช่วยครับ", "มีให้เช่าค่ะ!", "สนใจไหมคะ", "ได้เลยคับ ", "ดิฉันขอแนะนำ"])
def test_gendered_endings_are_rejected_with_a_fix_hint(text):
    # persona กำหนดน้ำเสียงไม่ระบุเพศ ตรวจก่อนถึง reviewer ให้รอบสำรองแก้ได้ทันที
    with pytest.raises(PydanticCustomError) as error:
        reject_gendered_speech(SkillAnswer(answer=text))
    assert "provider_requirement" in error.value.context


@pytest.mark.parametrize("text", ["คะแนนรีวิวดี", "ยินดีช่วยเลือกอุปกรณ์", "ราคา 300 บาทต่อวัน"])
def test_neutral_text_and_words_containing_particles_pass(text):
    # คำว่า "คะแนน" มี "คะ" อยู่ข้างในแต่ไม่ใช่คำลงท้าย จึงต้องไม่ถูกปฏิเสธ
    reject_gendered_speech(SkillAnswer(answer=text))


def test_catalog_answer_accepts_the_exact_catalog_name_without_a_token():
    from app.application.skills.catalog_answer import CatalogAnswerInput, CatalogAnswerSkill
    from app.domain.entities.candidate import candidate_record
    from app.domain.entities.understanding import Goal, Understanding
    from tests.fakes.fixtures import make_item
    item = make_item("i1", rates={"daily": 300}).model_copy(update={"name": "เต็นท์สำหรับเดินป่า"})
    u = Understanding(restated_need="ค่าปรับเต็นท์", goals=[Goal(kind="equipment_inspect", target="เต็นท์")],
                      known_facts=[], constraints=[], material_unknowns=[], ambiguity=[], categories=[], budget=None,
                      search_query=None, clarification_declined=False, topic_changed=False)
    inputs = CatalogAnswerInput(understanding=u, mode="inspect", candidates=[candidate_record(item, 600)], search=None,
                                max_items=3, presentation={"currency": "บาท", "amount_format": ",f",
                                "price_template": "{amount} {currency}ต่อ{period}", "unit_labels": {}, "status_labels": {}},
                                items=[item])
    skill = CatalogAnswerSkill(None, None, 0.1)
    # ชื่อจริงจากคลังตรงตัวทำหน้าที่เดียวกับ token ชื่อ จึงยอมรับ
    skill.validate(SkillAnswer(answer="เต็นท์สำหรับเดินป่า คืนช้าปรับ 125 บาท", item_ids=["i1"]), inputs)
    # ชื่อที่โมเดลแต่งเอง (ไม่ตรงคลัง) ยังถูกปฏิเสธ
    with pytest.raises(PydanticCustomError):
        skill.validate(SkillAnswer(answer="เต็นท์เดินป่ารุ่นดี คืนช้าปรับ 125 บาท", item_ids=["i1"]), inputs)


@pytest.mark.parametrize("text", ["ข้อมูล資料未ระบุ", "ราคา 가격 300", "ok مرحبا"])
def test_foreign_script_leaks_are_rejected(text):
    # คำตอบภาษาไทยเคยหลุดอักษรจีนกลางประโยค ตรวจแบบ deterministic ให้รอบสำรองเขียนใหม่
    from app.application.skills.answer import reject_foreign_script
    with pytest.raises(PydanticCustomError):
        reject_foreign_script(SkillAnswer(answer=text))


def test_thai_with_latin_brand_names_and_symbols_passes():
    from app.application.skills.answer import reject_foreign_script
    reject_foreign_script(SkillAnswer(answer="MacBook Pro ราคา 500 บาท/ชั่วโมง → ดูรายละเอียด 😊 ISO 3200"))


@pytest.mark.parametrize("text", ["ควรพกน้ำ (อ้างอิงจาก web:0, web:1)", "ข้อมูลจากแหล่ง{{web:0}}"])
def test_internal_source_ids_never_reach_the_user(text):
    # รหัสแหล่งอ้างอิงต้องอยู่ใน search_ids แอปแสดงลิงก์แหล่งที่มาเอง ข้อความดิบแบบนี้เคยหลุดถึงผู้ใช้
    from app.application.skills.answer import reject_internal_references
    with pytest.raises(PydanticCustomError):
        reject_internal_references(SkillAnswer(answer=text))
