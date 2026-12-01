"""แปลงร่างคำตอบที่ผ่านการตรวจเป็น ChatResponseDTO ตาม contract เดิมของ Go backend และ Flutter"""
from app.application.dtos.chat_dto import ChatResponseDTO, ItemDTO, SearchSourceDTO
from app.application.harness.checks import strip_internal_references
from app.application.harness.evidence import TurnEvidence
from app.domain.entities.chat_result import EvidenceReference, SessionContext
from app.domain.entities.item import Item
from app.domain.entities.turn import AnswerDraft, TurnUnderstanding

# Flutter ตรวจ response_kind/request_scope/response_flow ตามรายการเดิม ค่าเป็น null หรือนอกรายการจะทิ้งคำตอบ
_RESPONSE_KINDS = {"catalog": "recommendation", "app_help": "app_information",
                   "web_research": "technical", "converse": "conversation"}
_SCOPES = {"catalog": "broad", "app_help": "specific", "web_research": "specific", "converse": "not_applicable"}


def select_flow(understanding: TurnUnderstanding) -> str:
    """flow กำหนดเพดาน logical call/deadline ตามงานที่ตีความได้ ไม่ใช่ตามคำในข้อความ"""
    if "web_research" in understanding.tasks:
        return "technical"
    if "catalog" in understanding.tasks:
        return "equipment"
    return "general"


def _main_task(understanding: TurnUnderstanding) -> str:
    # งานที่ต้องใช้ข้อมูลมาก่อนงานคุยทั่วไป เพื่อให้ client แสดงชนิดคำตอบตามเนื้อหาหลัก
    for task in ("catalog", "app_help", "web_research"):
        if task in understanding.tasks:
            return task
    return "converse"


def ordered_picks(draft: AnswerDraft) -> list[str]:
    """ของที่ตรงคำขอแสดงก่อนทางเลือก โดยคงลำดับที่ผู้เขียนเรียงไว้ในแต่ละกลุ่ม"""
    exact = [pick.item_id for pick in draft.items if pick.match == "exact"]
    return exact + [pick.item_id for pick in draft.items if pick.match != "exact"]


def assemble(*, session_id: str, understanding: TurnUnderstanding, draft: AnswerDraft, evidence: TurnEvidence,
             fresh_items: dict[str, Item]) -> ChatResponseDTO:
    item_ids = ordered_picks(draft)
    items = [fresh_items[item_id] for item_id in item_ids]
    articles = {article.id: article for article in evidence.articles}
    web = evidence.web
    references: list[EvidenceReference] = []
    for key in draft.knowledge_ids:
        article = articles[key]
        references.extend(EvidenceReference(id=article.id, kind="app_knowledge", title=source.title,
                                            reference=source.reference, reviewed_at=article.reviewed_at.isoformat(),
                                            content_sha256=article.content_sha256) for source in article.sources)
    for key in draft.search_ids:
        references.append(EvidenceReference(id=key, kind="web", title=web[key].title,
                                            reference=web[key].url or web[key].link))
    references.extend(EvidenceReference(id=item.id, kind="catalog", title=item.name, reference=item.id)
                      for item in items)
    task = _main_task(understanding)
    budget = understanding.budget
    context = SessionContext(
        session_id=session_id, user_goal=understanding.restated_need,
        budget_max=budget.maximum if budget else None,
        # context เดิมเก็บหน่วยงบได้หน่วยเดียว ใช้หน่วยแรกที่ผู้ใช้ระบุ ไม่แปลงหน่วยให้
        budget_unit=budget.units[0] if budget and budget.units else None,
        intended_use=understanding.wanted, categories=list(understanding.categories),
        target_items=[understanding.wanted] if understanding.wanted else [],
        referenced_item_ids=item_ids)
    return ChatResponseDTO(
        response=strip_internal_references(draft.answer), intent=task,
        response_kind=_RESPONSE_KINDS[task], request_scope=_SCOPES[task],
        information_sufficient=True, next_action="answer", response_flow=select_flow(understanding),
        ambiguity_level=0.0, clarification=None, questions=[],
        items=[ItemDTO.from_entity(item, evidence.presentation) for item in items],
        search_query=understanding.search_query or "",
        search_sources=[SearchSourceDTO.from_entity(web[key]) for key in draft.search_ids],
        suggested_replies=[reply for reply in (strip_internal_references(r) for r in draft.suggested_replies) if reply],
        context=context, references=references)
