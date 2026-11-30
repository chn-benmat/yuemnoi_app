"""CatalogAnswer: recommend, inspect or compare from candidate records using authoritative item tokens."""
from dataclasses import asdict, dataclass
from typing import Literal

from pydantic_core import PydanticCustomError

from app.application.services.candidates import budget_filter_units
from app.application.services.catalog_guidance import presented_record
from app.application.services.catalog_text import render_catalog_text
from app.application.skills.answer import (SkillAnswer, bound_answer, check_ids, id_field, reject_gendered_speech,
                                           search_payload, web_sources)
from app.application.skills.base import LLMSkill
from app.domain.entities.candidate import CandidateRecord
from app.domain.entities.item import Item
from app.domain.entities.search_source import SearchOutcome
from app.domain.entities.understanding import Understanding

CatalogMode = Literal["recommend", "inspect", "compare"]


@dataclass(frozen=True)
class CatalogAnswerInput:
    understanding: Understanding
    mode: CatalogMode
    candidates: list[CandidateRecord]
    search: SearchOutcome | None
    max_items: int
    presentation: dict
    # สินค้าจริงของผู้สมัคร ใช้แปลง token ราคา/หน่วย/สถานะ เพราะ CandidateRecord ไม่เก็บ price/type/status
    items: list[Item]
    # คำขอผสม: ส่วนแอปแสดงจากบทความที่อนุมัติแยกต่างหาก (ห้ามแต่งขั้นตอนแอปเอง)
    app_answered_separately: bool = False
    # คำขอผสมกับความรู้ภายนอก: ขั้นนี้ต้องตอบส่วนความรู้จากผลค้นด้วย ไม่ใช่ตอบแค่เรื่องสินค้า
    answer_web_part: bool = False

    def __post_init__(self):
        if self.max_items < 1:
            raise ValueError("catalog answer max_items must be at least 1")
        missing = {record.id for record in self.candidates} - {item.id for item in self.items}
        if missing:
            # token ของผู้สมัครที่ไม่มีสินค้าจริงจะแปลงไม่ได้ทุกครั้ง หยุดก่อนเสียการเรียกโมเดล
            raise ValueError("every candidate record needs its catalog item for token rendering")

    @property
    def candidate_ids(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(record.id for record in self.candidates))

    @property
    def alternative_ids(self) -> tuple[str, ...]:
        """สินค้าที่แนะนำเป็นทางเลือกได้เมื่อไม่มีของตรง: เฉพาะผู้สมัครในหมวดที่ Understand ระบุว่าคำขออยู่

        ไม่มีหมวดที่ตรง (เช่นขอรถตู้) = ไม่มีทางเลือก กันการลากของไม่เกี่ยวมาแนะนำเพียงเพราะมีในคลัง
        """
        wanted = {category.strip() for category in self.understanding.categories if category.strip()}
        return tuple(item.id for item in self.candidate_items() if item.category in wanted)

    def candidate_items(self) -> list[Item]:
        # แปลง token ได้เฉพาะผู้สมัคร สินค้านอกชุดนี้ถือว่าไม่มีหลักฐาน
        wanted = set(self.candidate_ids)
        return [item for item in self.items if item.id in wanted]


@dataclass(frozen=True)
class RenderedAnswer:
    answer: str
    suggested_replies: list[str]
    referenced_item_ids: set[str]


class CatalogAnswerSkill(LLMSkill[CatalogAnswerInput, SkillAnswer]):
    skill_id = "catalog_answer"
    stage = "evidence"
    output_schema = SkillAnswer

    def payload(self, inputs: CatalogAnswerInput) -> dict:
        displays = {item.id: presented_record(item, inputs.presentation) for item in inputs.candidate_items()}
        payload = {
            "mode": inputs.mode,
            "understanding": inputs.understanding.model_dump(
                include={"restated_need", "goals", "known_facts", "constraints", "budget", "clarification_declined"}),
            "max_items": inputs.max_items,
            "app_answered_separately": inputs.app_answered_separately,
            # ทางเลือกเมื่อไม่มีของตรง อ้างได้เฉพาะรหัสเหล่านี้ (ว่าง = ไม่แนะนำทางเลือก ให้ชวนปรับคำขอ)
            "alternative_item_ids": list(inputs.alternative_ids),
            "answer_web_part": inputs.answer_web_part,
            # แนบค่าแสดงผลแบบ scalar ให้โมเดลรู้ว่า token ใดใช้ได้ ส่วนข้อความจริงแปลงจาก catalog ตอน render
            "candidates": [{**asdict(record), **{key: value for key, value in displays[record.id].items()
                                                 if key.endswith("_display") and isinstance(value, str)}}
                           for record in inputs.candidates],
        }
        if inputs.search is not None:
            payload.update(search_payload(inputs.search))
        return payload

    def schema_for(self, inputs: CatalogAnswerInput) -> type[SkillAnswer]:
        return bound_answer(
            "BoundCatalogAnswer",
            item_ids=id_field(inputs.candidate_ids, max_length=inputs.max_items),
            knowledge_ids=id_field(()),
            search_ids=id_field(tuple(web_sources(inputs.search))))

    def validate(self, output: SkillAnswer, inputs: CatalogAnswerInput) -> None:
        check_ids(output, {"item_ids": set(inputs.candidate_ids), "search_ids": set(web_sources(inputs.search))})
        # เพดานใช้กับทุกโหมด รวม inspect/compare เพื่อไม่ให้คำตอบเกินจำนวนที่ UI แสดงได้
        if len(output.item_ids) > inputs.max_items:
            raise PydanticCustomError("answer_items_exceed_limit", "Answer selects more items than allowed")
        if inputs.mode == "recommend":
            # ด่านสุดท้ายแบบ deterministic: คำแนะนำห้ามเลือกสินค้าที่ไม่ว่างหรือเกินงบ แม้ผู้เรียกส่งชุดที่กว้างมา
            budget = inputs.understanding.budget
            items = {item.id: item for item in inputs.candidate_items()}
            # กรองงบเฉพาะหน่วยที่มีเรตจริงในผู้สมัคร กติกาเดียวกับ Retrieve ถ้าไม่มีหน่วยจริงถือว่ายังไม่รู้งบต่อช่วงเวลา
            units = budget_filter_units(items.values(), budget)
            for item_id in output.item_ids:
                item = items.get(item_id)
                if item is not None and (not item.is_available or (
                        units and not item.fits_budget(units, budget.maximum))):
                    raise PydanticCustomError("answer_recommended_item_ineligible",
                                              "A recommendation cannot select an unavailable or over-budget item")
        reject_gendered_speech(output)
        names = {item.id: item.name for item in inputs.candidate_items()}
        # ทั้งงานแนะนำและการถามหาของที่ไม่มี (inspect ที่ไม่พบรายการ) ใช้กติกาทางเลือกเดียวกัน
        if inputs.mode in ("recommend", "inspect") and not output.item_ids:
            self._reject_unrelated_alternatives(output, names, set(inputs.alternative_ids))
        for item_id in output.item_ids:
            # ชื่อต้องมาจากคลัง: token ชื่อ หรือชื่อจริงตรงตัวทุกตัวอักษร (โมเดลบางครั้งพิมพ์ชื่อเต็มแทน token)
            if "{{item:" + item_id + ":name}}" not in output.answer and not (
                    names.get(item_id) and names[item_id] in output.answer):
                # สินค้าที่เลือกต้องอ้างชื่อผ่าน token เพื่อให้ชื่อมาจาก catalog ไม่ใช่โมเดลพิมพ์เอง
                raise PydanticCustomError("answer_selected_item_requires_name_reference",
                                          "Selected item prose requires an authoritative name reference",
                                          {"provider_requirement": "Every selected item ID must appear in the text as {{item:ID:name}} (bold on its own line for recommendations); otherwise remove the ID from the selection."})
        self.render(output, inputs)

    @staticmethod
    def _reject_unrelated_alternatives(output: SkillAnswer, names: dict, allowed: set) -> None:
        """คำตอบที่ไม่มีของตรงอ้างสินค้าได้เฉพาะทางเลือกในหมวดที่ขอ ตรวจทั้ง token และชื่อจริงที่พิมพ์ตรงตัว"""
        texts = (output.answer, *output.suggested_replies)
        cited = {item_id for item_id in names
                 if any("{{item:" + item_id + ":" in text or (names[item_id] and names[item_id] in text) for text in texts)}
        if cited - allowed:
            raise PydanticCustomError("answer_unrelated_alternative", "A no-match answer cites an item outside the requested category",
                {"provider_requirement": "When nothing matches, mention only items listed in alternative_item_ids as clearly "
                                         "labelled alternatives; if that list is empty, mention no items and invite the user "
                                         "to change the request."})

    def render(self, output: SkillAnswer, inputs: CatalogAnswerInput) -> RenderedAnswer:
        """แปลง token เป็นค่าจริงด้วยกลไกเดียวกับ planner เดิม และคืนรหัสสินค้าที่ข้อความอ้างถึง"""
        items = inputs.candidate_items()
        referenced: set[str] = set()
        answer = render_catalog_text(output.answer, items, referenced, inputs.presentation)
        replies = [render_catalog_text(reply, items, referenced, inputs.presentation)
                   for reply in output.suggested_replies]
        return RenderedAnswer(answer=answer, suggested_replies=replies, referenced_item_ids=referenced)
