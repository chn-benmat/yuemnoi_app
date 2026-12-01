"""ตัวสร้างข้อมูลและ dependency ปลอมที่ใช้ร่วมกันใน test ของ chat harness (offline ทั้งหมด)"""
from datetime import date, datetime, timezone

from app.application.dtos.chat_dto import ChatRequestDTO
from app.application.harness import ChatHarness
from app.application.services.conversation_context import ContextLimits
from app.core.exceptions import DatabaseException
from app.domain.entities.app_knowledge import KnowledgeArticle, KnowledgeSnapshot, KnowledgeSource
from app.domain.entities.chat_message import ChatMessage
from app.domain.entities.item import Item
from app.domain.entities.skill_documents import SkillDocument
from app.domain.entities.turn import (AnswerDraft, BudgetConstraint, ItemPick, QuestionCoverage, RentalLength,
                                      ReviewIssue, ReviewVerdict, TurnUnderstanding)

LIMITS = ContextLimits(max_messages=12, max_characters=12000)
PRESENTATION = {"currency": "บาท", "amount_format": ",f", "price_template": "{amount} {currency}ต่อ{period}",
                "unit_labels": {"daily": "วัน", "hourly": "ชั่วโมง"},
                "status_labels": {"available": "มีในคลัง", "rented": "กำลังถูกเช่า"}}


def make_request(message: str = "มีกล้องให้เช่าไหม อยากถ่าย vlog", history=(), **fields) -> ChatRequestDTO:
    messages = [m if isinstance(m, ChatMessage) else ChatMessage(role=m[0], content=m[1]) for m in history]
    return ChatRequestDTO(message=message, history=messages, **fields)


def make_item(id: str, category: str = "กล้องและอุปกรณ์ถ่ายภาพ", status: str = "available", rates=None,
              description: str = "", name: str | None = None) -> Item:
    rates = rates or {"daily": 300}
    unit, price = next(iter(rates.items()))
    return Item(id=id, name=name or f"สินค้า {id}", category=category, price=price, type=unit,
                rates=rates, status=status, description=description)


def shop() -> list[Item]:
    """คลังตัวอย่างที่ไม่มีกล้อง แต่มีไฟถ่ายรูปและมือถือที่ใช้ถ่ายวิดีโอได้ (ของทางเลือกข้ามหมวด)"""
    return [
        make_item("light", rates={"hourly": 100}, name="ไฟจัดแสงถ่ายรูป", description="ไฟ LED สำหรับถ่ายรูป"),
        make_item("phone", category="โทรศัพท์และอุปกรณ์สื่อสาร", rates={"daily": 500}, name="Samsung Galaxy S26",
                  description="กล้องหลัง 200MP ถ่ายวิดีโอ 8K"),
        make_item("tent", category="แคมป์ปิงและกิจกรรมกลางแจ้ง", rates={"daily": 250}, name="เต็นท์เดินป่า"),
        make_item("phone2", category="โทรศัพท์และอุปกรณ์สื่อสาร", status="rented", rates={"daily": 400},
                  name="OPPO Reno16 Pro"),
    ]


def article(article_id: str = "policy.fees", content: str = "ค่าบริการแพลตฟอร์ม 5% ของค่าเช่า") -> KnowledgeArticle:
    return KnowledgeArticle(id=article_id, title=f"หัวข้อ {article_id}", content=content,
                            sources=(KnowledgeSource("หน้าจอ", "frontend/lib/x.dart", None, None),),
                            reviewed_at=date(2026, 11, 30), approved_by="owner",
                            approved_at=datetime(2026, 11, 30, tzinfo=timezone.utc), content_sha256="sha")


def understanding(*, tasks=("catalog",), questions=("มีกล้องให้เช่าไหม",), wanted="กล้องสำหรับถ่าย vlog",
                  categories=(), budget=None, search_query=None, rental_length=None,
                  asks_price=False) -> TurnUnderstanding:
    return TurnUnderstanding(restated_need="อยากเช่ากล้องไปถ่าย vlog", questions=list(questions), tasks=list(tasks),
                             wanted=wanted, budget=budget, rental_length=rental_length, categories=list(categories),
                             search_query=search_query, asks_price=asks_price)


def length(amount: float, unit: str) -> RentalLength:
    return RentalLength(amount=amount, unit=unit)


def draft(answer: str = "ตอนนี้ยังไม่มีกล้องให้เช่า แต่มี **Samsung Galaxy S26** ที่ถ่ายวิดีโอได้", picks=(),
          knowledge_ids=(), search_ids=(), replies=("ราคาต่อวันเท่าไร",)) -> AnswerDraft:
    return AnswerDraft(answer=answer, items=[ItemPick(item_id=item_id, match=match, reason="ถ่ายวิดีโอได้")
                                             for item_id, match in picks],
                       knowledge_ids=list(knowledge_ids), search_ids=list(search_ids),
                       suggested_replies=list(replies))


def verdict(*issue_kinds: str, unanswered: bool = False) -> ReviewVerdict:
    return ReviewVerdict(coverage=[QuestionCoverage(question="มีกล้องให้เช่าไหม", answered=not unanswered)],
                         issues=[ReviewIssue(kind=kind, quote="", problem="p", fix="f") for kind in issue_kinds])


def budget(maximum: float, *units: str) -> BudgetConstraint:
    return BudgetConstraint(maximum=maximum, units=list(units))


class StubDocs:
    """แทน SkillDocumentRepository โดยไม่อ่านไฟล์ บันทึก skill ที่ harness ขอ"""

    def __init__(self):
        self.requested: list[list[str]] = []

    def instructions(self, skill_ids) -> str:
        self.requested.append(list(skill_ids))
        return " | ".join(f"instruction:{skill_id}" for skill_id in skill_ids)

    def skill(self, skill_id: str) -> SkillDocument:
        return SkillDocument(version="test", status="draft", skill_id=skill_id,
                             instruction=f"instruction:{skill_id}", review_criteria=f"criteria:{skill_id}")


class MemoryItems:
    """คลังในหน่วยความจำ เปลี่ยนชุดสินค้าระหว่าง turn ได้ด้วย after_reads เพื่อจำลองคลังที่ถูกแก้"""

    def __init__(self, items, *, fail=False, after_reads=None):
        self.items, self.fail, self.after_reads, self.reads = list(items), fail, after_reads or {}, 0

    async def get_all_items(self, *, refresh=False):
        self.reads += 1
        if self.fail:
            raise DatabaseException("down")
        return list(self.after_reads.get(self.reads, self.items))


class MemoryKnowledge:
    def __init__(self, articles=(), digest="doc-sha", digests=None):
        self.articles, self.digest, self.digests, self.reads = tuple(articles), digest, list(digests or []), 0

    async def get_approved_knowledge(self):
        self.reads += 1
        digest = self.digests.pop(0) if self.digests else self.digest
        return KnowledgeSnapshot("app", "v1", digest, self.articles)


class CallGuard:
    """จำลองเพดาน logical call ของ execution guard โดยนับจากการเรียกโมเดลจริงของ FakeLLM"""

    def __init__(self, llm, maximum=6):
        self.llm, self.maximum, self.flows = llm, maximum, []

    def select_flow(self, flow):
        self.flows.append(flow)

    def remaining_logical_calls(self):
        return self.maximum - len(self.llm.calls)


def make_harness(llm, items=None, *, knowledge=None, search=None, guard=None, docs=None, catalog_limit=25,
                 claim_check=False, max_alternatives=3):
    return ChatHarness(llm, items or MemoryItems(shop()), knowledge or MemoryKnowledge([article()]), search,
                       docs or StubDocs(), LIMITS, presentation=PRESENTATION, max_items=3, temperature=0.1,
                       catalog_limit=catalog_limit, search_results=5, execution_guard=guard,
                       claim_check=claim_check, max_alternatives=max_alternatives)
