"""Port for approved persona/skill instructions; the file-backed adapter lives in infrastructure."""
from typing import Protocol

from app.domain.entities.skill_documents import SkillDocument


class SkillDocumentSource(Protocol):
    def instructions(self, skill_ids) -> str:
        """persona + คำสั่งของทุก skill ที่ระบุ (ผ่านการตรวจสถานะอนุมัติแล้ว)"""
        ...

    def skill(self, skill_id: str) -> SkillDocument:
        ...
