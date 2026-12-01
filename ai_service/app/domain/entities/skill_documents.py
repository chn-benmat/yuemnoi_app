"""Persona and skill instructions as loaded values. Storage and approval checks live in infrastructure."""

from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field

# รายชื่อ skill ที่มีไฟล์คำสั่ง ใช้ตรวจชื่อไฟล์ก่อนอ่าน ไม่ใช่การ route ตามข้อความผู้ใช้
# answer คือกติกากลางของการเขียนคำตอบทุกชนิด ส่วน catalog/app_help/web_research/converse ต่อท้ายตามงานของ turn
# claims คือขั้นตรวจคำอ้างต่อประกาศที่แยกจากผู้ตรวจหลัก (live eval 2026-12-01 ผู้ตรวจหลักปล่อยคำอ้างเกินประกาศผ่าน)
SkillId = Literal["understand", "answer", "catalog", "app_help", "web_research", "converse", "review", "claims"]
SKILL_IDS: tuple[str, ...] = get_args(SkillId)

DocumentStatus = Literal["approved", "draft"]


class PersonaDocument(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: str = Field(min_length=1)
    status: DocumentStatus
    voice: str = Field(min_length=1)
    honesty_rules: list[str] = Field(min_length=1)


class SkillDocument(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: str = Field(min_length=1)
    status: DocumentStatus
    skill_id: SkillId
    instruction: str = Field(min_length=1)
    # เกณฑ์เฉพาะ skill ที่ reviewer ต่อท้าย review instruction กลาง
    review_criteria: str = Field(min_length=1)
