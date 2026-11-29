"""ตัวสร้างข้อมูลทดสอบที่ใช้ร่วมกันระหว่าง test ของ skill ต่าง ๆ"""
from app.application.dtos.chat_dto import ChatRequestDTO
from app.application.services.conversation_context import ContextLimits
from app.application.skills.base import SkillContext
from app.domain.entities.chat_message import ChatMessage
from app.domain.entities.item import Item
from app.domain.entities.skill_documents import SkillDocument

LIMITS = ContextLimits(max_messages=12, max_characters=12000)


def make_request(message: str = "อยากเช่ากล้องไปถ่ายงานแต่ง", history=(), **fields) -> ChatRequestDTO:
    messages = [m if isinstance(m, ChatMessage) else ChatMessage(role=m[0], content=m[1]) for m in history]
    return ChatRequestDTO(message=message, history=messages, **fields)


def make_item(id: str, category: str = "กล้อง", status: str = "available", rates=None, description: str = "") -> Item:
    rates = rates or {"daily": 300}
    unit, price = next(iter(rates.items()))
    return Item(id=id, name=f"สินค้า {id}", category=category, price=price, type=unit,
                rates=rates, status=status, description=description)


def make_context(request: ChatRequestDTO | None = None, categories=("กล้อง", "ไฟ"),
                 knowledge_index=({"id": "rental-flow", "title": "ขั้นตอนการเช่า"},),
                 catalog_units=()) -> SkillContext:
    return SkillContext.from_request(request or make_request(), LIMITS, categories=list(categories),
                                     knowledge_index=[dict(topic) for topic in knowledge_index],
                                     catalog_units=catalog_units)


class StubDocs:
    """แทน SkillDocumentRepository โดยไม่อ่านไฟล์ ใช้เมื่อ test ไม่สนเนื้อคำสั่งจริง"""

    def system_instruction(self, skill_id: str) -> str:
        return f"instruction:{skill_id}"

    def skill(self, skill_id: str) -> SkillDocument:
        return SkillDocument(version="test", status="draft", skill_id=skill_id,
                             instruction=f"instruction:{skill_id}", review_criteria=f"criteria:{skill_id}")
