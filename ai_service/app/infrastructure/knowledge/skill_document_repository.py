"""Approval-gated persona and skill instruction files, re-read whenever their bytes change."""

import threading
from pathlib import Path
from typing import Annotated

from pydantic import Field, StringConstraints

from app.core.exceptions import DocumentNotApproved, RuntimeConfigurationException
from app.domain.entities.skill_documents import SKILL_IDS, PersonaDocument, SkillDocument, SkillId
from app.infrastructure.runtime.documents import ValidatedFile
from app.infrastructure.runtime.schema import DraftableDocument, drafts_allowed

NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]

# ตรวจโครงสร้างและ digest ด้วย schema เสมอ ส่วนการยอมรับ draft ตัดสินที่ repository
# จาก process env AI_ALLOW_DRAFT_DOCUMENTS (ผ่าน drafts_allowed()) ไม่ใช่จาก Settings/.env
_STRUCTURAL = {"allow_draft": True}


class PersonaFile(DraftableDocument):
    voice: NonBlank
    honesty_rules: tuple[NonBlank, ...] = Field(min_length=1)


class SkillFile(DraftableDocument):
    skill_id: SkillId
    instruction: NonBlank
    review_criteria: NonBlank


class SkillDocumentRepository:
    def __init__(self, persona_path: Path, skills_dir: Path, *, allow_draft: bool):
        self._allow_draft = allow_draft
        self._persona = ValidatedFile(Path(persona_path), PersonaFile, context=_STRUCTURAL)
        self._skills_dir = Path(skills_dir)
        self._skills: dict[str, ValidatedFile[SkillFile]] = {}
        self._lock = threading.Lock()

    @classmethod
    def from_environment(cls, persona_path: Path, skills_dir: Path) -> "SkillDocumentRepository":
        # ใช้กฎเดียวกับ runtime: เปิด draft ได้เฉพาะ process env AI_ALLOW_DRAFT_DOCUMENTS=true ไม่อ่าน .env
        return cls(persona_path, skills_dir, allow_draft=drafts_allowed())

    def _gate(self, document: DraftableDocument):
        if document.status != "approved" and not self._allow_draft:
            raise DocumentNotApproved()
        return document

    def persona(self) -> PersonaDocument:
        document, _ = self._persona.read()
        self._gate(document)
        return PersonaDocument(version=document.version, status=document.status, voice=document.voice,
                               honesty_rules=list(document.honesty_rules))

    def skill(self, skill_id: str) -> SkillDocument:
        # รับเฉพาะชื่อที่รู้จัก เพื่อไม่ให้ชื่อจากภายนอกกลายเป็น path อื่น
        if skill_id not in SKILL_IDS:
            raise RuntimeConfigurationException("skill_document_unknown")
        with self._lock:
            source = self._skills.get(skill_id)
            if source is None:
                source = ValidatedFile(self._skills_dir / f"{skill_id}.json", SkillFile, context=_STRUCTURAL)
                self._skills[skill_id] = source
        document, _ = source.read()
        if document.skill_id != skill_id:
            raise RuntimeConfigurationException("skill_document_mismatch")
        self._gate(document)
        return SkillDocument(version=document.version, status=document.status, skill_id=document.skill_id,
                             instruction=document.instruction, review_criteria=document.review_criteria)

    def preload(self) -> None:
        """อ่าน persona และทุก skill ทันที ให้ draft/ไฟล์ที่ไม่ผ่าน approval ล้มตอนเริ่ม service ไม่ใช่ล้มทีละ request"""
        self.persona()
        for skill_id in SKILL_IDS:
            self.skill(skill_id)

    def instructions(self, skill_ids) -> str:
        """persona นำหน้า แล้วต่อคำสั่งของทุก skill ที่ turn นี้ใช้ตามลำดับ น้ำเสียงและหลักความซื่อตรงจึงเป็นชุดเดียวทุกขั้น"""
        persona = self.persona()
        rules = "\n".join(f"- {rule}" for rule in persona.honesty_rules)
        parts = [f"{persona.voice}\nHonesty rules:\n{rules}"]
        for skill_id in dict.fromkeys(skill_ids):
            parts.append(f"[{skill_id}]\n{self.skill(skill_id).instruction}")
        return "\n\n".join(parts)

    def system_instruction(self, skill_id: str) -> str:
        return self.instructions([skill_id])
