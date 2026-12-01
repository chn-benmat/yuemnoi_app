from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.entities.clarification import QuestionStep


class KnownFact(BaseModel):
    """ข้อเท็จจริงที่ client รุ่นเดิมส่งกลับมาใน SessionContext ต้องคงรูปเดิมเพราะ context ห้ามฟิลด์เกิน"""
    model_config = ConfigDict(extra="forbid")
    dimension: str = Field(min_length=1)
    value: str = Field(min_length=1)
    source_message_ids: List[str] = Field(min_length=1)


class SessionContext(BaseModel):
    """Untrusted current-chat user context, never catalog or policy evidence."""
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(min_length=1)
    user_goal: str
    budget_max: Optional[float] = Field(default=None, ge=0)
    budget_unit: Optional[str] = None
    intended_use: Optional[str] = None
    categories: List[str] = Field(default_factory=list)
    target_items: List[str] = Field(default_factory=list)
    known_facts: List[KnownFact] = Field(default_factory=list)
    user_constraints: List[KnownFact] = Field(default_factory=list)
    excluded_items: List[str] = Field(default_factory=list)
    referenced_item_ids: List[str] = Field(default_factory=list)
    clarification_declined: bool = False
    questions: List[QuestionStep] = Field(default_factory=list, max_length=3)


class QuestionnaireAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question_id: str = Field(min_length=1)
    option_id: Optional[str] = Field(default=None, min_length=1)
    text: Optional[str] = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def one_answer(self):
        if (self.option_id is None) == (self.text is None):
            raise ValueError("Supply either option_id or text")
        return self


class EvidenceReference(BaseModel):
    id: str
    kind: Literal["app_knowledge", "web", "catalog"]
    title: str
    reference: str
    reviewed_at: Optional[str] = None
    content_sha256: Optional[str] = None
