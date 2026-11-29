"""Port for approved persona/skill instructions; the file-backed adapter lives in infrastructure."""
from typing import Protocol

from app.domain.entities.skill_documents import SkillDocument


class SkillDocumentSource(Protocol):
    def system_instruction(self, skill_id: str) -> str:
        """persona + คำสั่งของ skill ที่ผ่านการตรวจสถานะอนุมัติแล้ว"""
        ...

    def skill(self, skill_id: str) -> SkillDocument:
        ...
