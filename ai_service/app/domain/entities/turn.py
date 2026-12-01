"""ผลของแต่ละขั้นใน chat harness: เข้าใจคำถาม -> เขียนคำตอบ -> ตรวจอิสระ

ทุกฟิลด์ไม่มีค่า default เพราะ structured output แบบ strict ของ provider บังคับให้โมเดลระบุทุกฟิลด์เอง
ค่าที่ต้องผูกกับข้อมูลจริงของ turn (หมวด หน่วยเรต รหัสสินค้า รหัสบทความ รหัสแหล่งเว็บ)
ถูกแคบลงเป็น enum ต่อ turn ที่ harness ก่อนส่งให้ provider
"""
from typing import List, Literal, Optional

from pydantic import BaseModel, Field

# งานที่ข้อความหนึ่งต้องการ นิยามตามข้อมูลที่ต้องใช้ตอบ ไม่ใช่ตามคำที่ปรากฏในข้อความ
TaskKind = Literal["catalog", "app_help", "web_research", "converse"]
TASK_KINDS: tuple[str, ...] = ("catalog", "app_help", "web_research", "converse")


def described(text: str, **kwargs):
    # provider เห็นคำอธิบายฟิลด์เฉพาะเมื่อมีธงนี้ (ดู native_schema) จึงใช้กับฟิลด์ที่ความหมายไม่ชัดจากชื่อ
    return Field(description=text, json_schema_extra={"x-provider-description": True}, **kwargs)


class BudgetConstraint(BaseModel):
    """เพดานงบที่ผู้ใช้ระบุ พร้อมหน่วยเรตที่งบนั้นใช้เทียบ (ไม่แปลงหน่วยให้)"""
    maximum: float = Field(ge=0, allow_inf_nan=False)
    units: List[str] = described("Rate units this budget is stated per, chosen from the catalog's units; "
                                 "empty when the user gave no period.")


class RentalLength(BaseModel):
    """ระยะเวลาที่ผู้ใช้อยากเช่า ใช้คำนวณยอดรวมจากเรตจริงแบบ deterministic แทนให้โมเดลคูณเอง"""
    amount: float = Field(gt=0, allow_inf_nan=False)
    unit: str = described("Rate unit of this length, chosen from the catalog's units (3 days -> the unit labelled วัน).")


class TurnUnderstanding(BaseModel):
    restated_need: str = described("One Thai sentence: what the user wants from this message, "
                                   "using the conversation to resolve references.", min_length=1)
    questions: List[str] = described(
        "Every distinct question or request in the current message, in the order asked, each rewritten as a "
        "self-contained Thai question. Include every criterion the user named (use, budget, duration, quality).",
        min_length=1, max_length=6)
    tasks: List[TaskKind] = described(
        "catalog: needs rental items (find, recommend, check, compare, price, availability, item fees). "
        "app_help: how the app works or its rules (booking, payment, deposit, refund, fees, account, delivery). "
        "web_research: general or technical knowledge not in the catalog or app articles. "
        "converse: greeting, thanks, small talk, unclear text or anything outside the app.",
        min_length=1, max_length=4)
    wanted: Optional[str] = described(
        "The kind of item or the job the user wants equipment for, in the user's words; null when no item is wanted.")
    budget: Optional[BudgetConstraint]
    rental_length: Optional[RentalLength] = described(
        "How long the user wants to rent when stated (for example 3 days or 5 hours), otherwise null.")
    categories: List[str] = described(
        "Catalog categories whose items could serve the need, including categories with workable substitutes; "
        "empty when no item is wanted.")
    asks_price: bool = described(
        "True when the user asks what something costs (price, rate or total) for the item or kind they want.")
    search_query: Optional[str] = described(
        "A short web search query when web_research is a task, otherwise null.")


class ItemPick(BaseModel):
    item_id: str
    match: Literal["exact", "alternative"] = described(
        "exact: this item is what the user asked for. alternative: not the requested kind but it serves the "
        "user's purpose, or it is the closest option (for example just over budget).")
    reason: str = described("Short Thai reason this item fits the user's need, from its listing.", min_length=1)


class AnswerDraft(BaseModel):
    answer: str = Field(min_length=1)
    items: List[ItemPick] = Field(max_length=3)
    knowledge_ids: List[str]
    search_ids: List[str]
    suggested_replies: List[str] = described(
        "Up to three short follow-up messages the user might send next, written as the user.", max_length=3)


ReviewIssueKind = Literal["wrong_fact", "invented_policy", "unanswered_question", "missing_alternatives",
                          "irrelevant_item", "voice", "unclear"]
# เจ้าของกำหนด (2026-12-01): ปัดตกได้เฉพาะข้อเท็จจริงผิดและนโยบายที่แต่งขึ้น
# ปัญหาอื่นส่งกลับให้แก้หนึ่งรอบแล้วเผยแพร่
BLOCKING_ISSUES = frozenset({"wrong_fact", "invented_policy"})


class ReviewIssue(BaseModel):
    kind: ReviewIssueKind
    quote: str = described("The exact draft text with the problem; empty string when something is missing.")
    problem: str = Field(min_length=1)
    fix: str = described("What the writer must change.", min_length=1)


class UnsupportedClaim(BaseModel):
    """คำอ้างในคำตอบเรื่องประกาศหนึ่งชิ้นที่ประกาศไม่ได้ระบุหรือขัดกับประกาศ (ผลของขั้น claim check)"""
    listing: str
    quote: str = described("The exact words from reply_says that the listing does not support.", min_length=1)
    problem: str = Field(min_length=1)


class ClaimFindings(BaseModel):
    unsupported: List[UnsupportedClaim]


class QuestionCoverage(BaseModel):
    question: str
    answered: bool = described("True only when the draft directly answers this question.")


class ReviewVerdict(BaseModel):
    coverage: List[QuestionCoverage]
    issues: List[ReviewIssue]

    @property
    def blocking(self) -> list[ReviewIssue]:
        return [issue for issue in self.issues if issue.kind in BLOCKING_ISSUES]

    @property
    def needs_repair(self) -> bool:
        return bool(self.issues) or any(not entry.answered for entry in self.coverage)

    def feedback(self) -> dict:
        """ข้อเสนอแก้ที่ส่งให้ผู้เขียนรอบแก้ คำถามที่ยังไม่ได้ตอบถูกนับเป็นปัญหาเสมอ"""
        return {
            "unanswered_questions": [entry.question for entry in self.coverage if not entry.answered],
            "issues": [issue.model_dump() for issue in self.issues],
        }
