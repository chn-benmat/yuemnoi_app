from dataclasses import dataclass, field
from typing import Dict

from app.domain.entities.item import Item

ELLIPSIS = "…"
# ถอยไปตัดที่ช่องว่างได้เฉพาะเมื่อยังเหลือเนื้อหาอย่างน้อย 60% ของโควตา
# เพราะคำอธิบายภาษาไทยมักมีช่องว่างแค่ช่วงต้นแล้วตามด้วยข้อความยาวไม่เว้นวรรค
# ถ้าถอยไปช่องว่างล่าสุดเสมอ คำอธิบายอาจเหลือไม่กี่ตัวอักษรและโมเดลขาดข้อมูลที่ต้องใช้
MIN_BOUNDARY_RATIO = 0.6


@dataclass(frozen=True)
class CandidateRecord:
    """ข้อมูลสินค้าแบบย่อสำหรับส่งให้โมเดลเลือกผู้สมัคร เก็บเฉพาะฟิลด์ที่ใช้ตัดสินใจ"""
    id: str
    name: str
    category: str
    description: str
    rates: Dict[str, float] = field(default_factory=dict)
    # เงื่อนไขกรณีชำรุดที่ผู้ให้เช่าเขียนไว้ ส่งให้ตอบเรื่องค่าปรับได้ (ยอดเงินส่งเป็น *_fee_display แยก)
    damage_terms: str = ""


def _truncate_at_word(text: str, limit: int) -> str:
    # รวมช่องว่างซ้ำก่อน เพื่อไม่ให้เสียโควตาตัวอักษรไปกับช่องว่าง
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    cut = text[:limit]
    # ถ้าตัวถัดไปไม่ใช่ช่องว่าง แปลว่าตัดกลางคำ ให้ถอยไปที่ช่องว่างล่าสุด
    # ภาษาไทยมักไม่มีช่องว่างคั่นคำ ถ้าช่องว่างอยู่ไกลจากขีดจำกัดเกินไปจึงตัดตามจำนวนตัวอักษรแทน
    if not text[limit].isspace():
        boundary = cut.rfind(" ")
        if boundary >= limit * MIN_BOUNDARY_RATIO:
            cut = cut[:boundary]
    return cut.rstrip() + ELLIPSIS


def candidate_record(item: Item, description_characters: int) -> CandidateRecord:
    return CandidateRecord(
        id=item.id,
        name=item.name,
        category=item.category,
        description=_truncate_at_word(item.description, description_characters),
        # คัดลอก dict เพื่อไม่ให้ record ที่ frozen ผูกกับ dict ที่แก้ไขได้ของ Item
        rates=dict(item.rates),
        damage_terms=_truncate_at_word(item.damage_terms, description_characters),
    )
