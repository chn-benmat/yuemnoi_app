"""รูปแบบเคสของชุดประเมิน offline (spec 5.11)

เคสเก็บเฉพาะคำถาม บริบท และผลที่คาดหวัง ไม่อ้างชื่อสินค้า ราคา หรือจำนวนสินค้าใน catalog
เพราะ catalog จริงเปลี่ยนได้ ผู้ใช้ต้องเติม `expect_categories` เทียบกับหมวดที่มีจริงตอนตรวจ

กติกาการตรวจ (controller ruling รอบ review Task 10):
- `expect_goal_kinds` ตรวจแบบ "ต้องมี": ทุกชนิดที่ระบุต้องอยู่ใน goals ของ Understand
  goal ที่เกินมาไม่ทำให้เคสตก
- `acceptable_goal_kinds` คือชนิดที่ปรากฏได้โดยไม่ถือว่าผิดแต่ไม่บังคับ ใช้บันทึกการตีความก้ำกึ่ง
  ห้ามซ้ำกับ `expect_goal_kinds`
- `expect_clarify`: True = ต้องถามกลับ, False = ต้องไม่ถาม, None = ผลใดก็ยอมรับได้
"""
import json
from pathlib import Path
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.application.dtos.chat_dto import ChatRequestDTO
# ชนิดเป้าหมายที่เคสเขียนไว้ (ชุดเดิม) แมปเป็นงานของ harness เพื่อไม่ต้องแก้เคสที่เจ้าของตรวจแล้ว
GoalKind = Literal["equipment_select", "equipment_inspect", "equipment_compare", "app_info",
                   "external_knowledge", "social", "out_of_scope"]
GOAL_TASKS: Dict[str, str] = {
    "equipment_select": "catalog", "equipment_inspect": "catalog", "equipment_compare": "catalog",
    "app_info": "app_help", "external_knowledge": "web_research", "social": "converse", "out_of_scope": "converse",
}

# กลุ่มเคสและจำนวนตามแผน Task 10 ระบุกลุ่มด้วย prefix "[กลุ่ม]" ใน note
# เพื่อให้คนตรวจอ่านกลุ่มได้จากตารางทันทีโดยไม่ต้องมีฟิลด์แยก
CASE_GROUPS: Dict[str, int] = {
    "ปลายเปิด": 5,
    "ภาษาพูด/สะกดผิด": 4,
    "ถามสินค้าที่ไม่มี": 3,
    "บอกแค่งบ": 3,
    "ถามเทคนิค": 4,
    "เรื่องแอป": 4,
    "คำขอผสม": 3,
    "ตอบแบบสอบถามหรือข้าม": 2,
    "นอกขอบเขต": 2,
    # เพิ่ม 2026-11-30: คำถามรูปแบบแปลก (พิมพ์มั่ว อีโมจิ ภาษาอังกฤษ prompt injection หลายคำถามในข้อความเดียว)
    # และนโยบายแอปจาก knowledge ที่อนุมัติ เพื่อจับ error ก่อนเจอกับผู้ใช้จริง
    "คำถามแปลก": 10,
    "นโยบายแอป": 5,
}

HumanCheck = Literal["restated_need_matches", "choices_match_question", "choices_match_items", "answer_grounded"]


class EvalCase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1)
    message: str = Field(min_length=1)
    history: List[dict] = Field(default_factory=list)
    context: Optional[dict] = None
    # สองฟิลด์นี้เพิ่มจาก interface ในแผน เพราะเคสตอบ/ข้ามแบบสอบถามต้องส่งคำตอบจริงตาม ChatRequestDTO
    # ถ้าเก็บใน context จะผิดรูปแบบ SessionContext ที่ห้ามฟิลด์เกิน
    questionnaire_answers: List[dict] = Field(default_factory=list)
    questionnaire_skipped: bool = False
    # ไม่มี default เพื่อบังคับให้ผู้เขียนเคสตัดสินเอง แม้จะเลือก None (ยอมรับทั้งสองผล)
    expect_clarify: Optional[bool]
    expect_goal_kinds: List[GoalKind] = Field(min_length=1)
    acceptable_goal_kinds: List[GoalKind] = Field(default_factory=list)
    expect_categories: Optional[List[str]]
    human_checks: List[HumanCheck] = Field(min_length=1)
    note: str = Field(min_length=1)

    @property
    def group(self) -> str:
        if not self.note.startswith("["):
            raise ValueError(f"{self.id}: note ต้องขึ้นต้นด้วย [กลุ่ม]")
        group = self.note[1:self.note.index("]")]
        if group not in CASE_GROUPS:
            raise ValueError(f"{self.id}: ไม่รู้จักกลุ่ม {group}")
        return group

    @property
    def expected_tasks(self) -> List[str]:
        return list(dict.fromkeys(GOAL_TASKS[kind] for kind in self.expect_goal_kinds))

    @property
    def acceptable_tasks(self) -> List[str]:
        return list(dict.fromkeys(GOAL_TASKS[kind] for kind in self.acceptable_goal_kinds))

    def to_chat_request(self) -> ChatRequestDTO:
        # context ต้องเป็นของ session เดียวกับคำขอ จึงใช้ session_id จาก context เมื่อมี
        session_id = self.context["session_id"] if self.context else f"eval-{self.id}"
        return ChatRequestDTO.model_validate({
            "message": self.message,
            "session_id": session_id,
            "history": self.history,
            "context": self.context,
            "questionnaire_answers": self.questionnaire_answers,
            "questionnaire_skipped": self.questionnaire_skipped,
        })


def load_cases(directory: Path) -> List[EvalCase]:
    return [EvalCase.model_validate(json.loads(path.read_text(encoding="utf-8")))
            for path in sorted(Path(directory).glob("*.json"))]
