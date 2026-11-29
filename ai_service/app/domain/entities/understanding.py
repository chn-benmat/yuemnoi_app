from typing import List, Literal, Optional

from pydantic import BaseModel, Field

# นิยามชนิดเป้าหมายตามจุดประสงค์ของคำขอและข้อมูลที่ต้องใช้ตอบ ไม่ใช่ตามคำที่ปรากฏในข้อความ
GoalKind = Literal["equipment_select", "equipment_inspect", "equipment_compare", "app_info",
                   "external_knowledge", "social", "out_of_scope"]


class BudgetConstraint(BaseModel):
    """เพดานงบที่ผู้ใช้ระบุ พร้อมหน่วยเรตที่งบนั้นใช้เทียบ (ไม่แปลงหน่วยให้)"""
    maximum: float = Field(ge=0, allow_inf_nan=False)
    units: List[str] = Field(default_factory=list)


# ฟิลด์ของผล Understand ไม่มีค่า default เพราะ structured output แบบ strict ของ provider
# ต้องให้โมเดลระบุทุกฟิลด์เอง (ค่าว่างต้องเป็นการตัดสินใจของโมเดล ไม่ใช่ค่าที่เราเติมให้)
class Goal(BaseModel):
    kind: GoalKind
    # ชื่อสินค้า หมวด หรือหัวข้อที่ผู้ใช้อ้างถึง เป็น null ได้เมื่อไม่ชี้สิ่งใดเฉพาะ เช่น การทักทาย
    target: Optional[str]


class SourcedFact(BaseModel):
    dimension: str = Field(min_length=1)
    value: str = Field(min_length=1)
    # ทุกข้อเท็จจริงต้องชี้กลับไปยังข้อความหรือคำตอบที่เป็นที่มา validator ตรวจว่ารหัสมีอยู่จริงในคำขอนี้
    source_message_ids: List[str] = Field(min_length=1)


class MaterialUnknown(BaseModel):
    dimension: str = Field(min_length=1)
    # บังคับให้อธิบายเหตุผล เพื่อให้ถามเฉพาะสิ่งที่เปลี่ยนคำตอบได้จริง
    why_it_changes_the_answer: str = Field(min_length=1)


class Understanding(BaseModel):
    """ผลของขั้น Understand: ความเข้าใจคำขอโดยยังไม่เห็นรายการสินค้า"""
    restated_need: str = Field(min_length=1)
    goals: List[Goal] = Field(min_length=1)
    known_facts: List[SourcedFact]
    constraints: List[SourcedFact]
    material_unknowns: List[MaterialUnknown]
    ambiguity: List[str]
    categories: List[str]
    budget: Optional[BudgetConstraint]
    search_query: Optional[str]
    clarification_declined: bool
    # ข้อความนี้เปลี่ยนไปสู่เป้าหมายใหม่หรือไม่ (ตีความความหมายเหมือน topic_changed ของ monolith)
    # คำตอบแบบสอบถามและการตอบครบของชุดก่อนใช้ได้เฉพาะเป้าหมายเดิม การตอบคำถามที่ถามไว้ไม่ใช่การเปลี่ยนเป้าหมาย
    topic_changed: bool
