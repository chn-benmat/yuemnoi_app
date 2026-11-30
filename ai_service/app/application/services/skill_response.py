"""Project skill pipeline outputs onto the existing ChatResponseDTO contract (JSON/SSE unchanged)."""
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from app.application.dtos.chat_dto import ChatResponseDTO, ClarificationDTO, ItemDTO, SearchSourceDTO
from app.application.skills.answer import strip_internal_references, web_sources
from app.application.skills.base import LLMSkill, SkillResult
from app.application.skills.clarify import ClarifySkill
from app.domain.entities.app_knowledge import KnowledgeArticle
from app.domain.entities.chat_result import EvidenceReference, SessionContext
from app.domain.entities.search_source import SearchOutcome
from app.domain.entities.understanding import Understanding

# ชนิดคำตอบตาม goal แรก ใช้ค่าเดิมของ response_kind เพื่อให้ client แสดงผลแบบเดิม
_RESPONSE_KINDS = {
    "equipment_select": "recommendation", "equipment_inspect": "item_details", "equipment_compare": "comparison",
    "app_info": "app_information", "external_knowledge": "technical",
    "social": "conversation", "out_of_scope": "conversation",
}
# goal ที่เป็นการคุยทั่วไป/นอกขอบเขตไม่มีช่วงผลลัพธ์ให้แคบหรือกว้าง จึงเป็น not_applicable ตามสัญญาเดิม
_CONVERSATIONAL_GOALS = {"social", "out_of_scope"}


def request_scope(understanding: Understanding) -> str:
    """แปลงชนิด goal ที่ Understand ตีความแล้วเป็น request_scope ของ contract เดิม (ไม่อ่านคำในข้อความ)

    Flutter ถอด request_scope พร้อม information_sufficient/next_action/response_flow เป็นกลุ่มเดียว
    ถ้าเป็น null จะโยน FormatException แม้คำตอบผ่าน review แล้ว จึงต้องเติมทุกครั้ง
    ใช้ goal แรกที่ไม่ใช่การคุยทั่วไปเป็นตัวกำหนด: การเลือกสินค้าตามความต้องการเปิดให้หลายรายการเป็นคำตอบได้ (broad)
    ส่วนการดูสินค้าที่อ้างถึง การเทียบ ข้อมูลแอป หรือความรู้ภายนอก ตอบเรื่องที่ชี้เฉพาะแล้ว (specific)
    """
    for goal in understanding.goals:
        if goal.kind in _CONVERSATIONAL_GOALS:
            continue
        return "broad" if goal.kind == "equipment_select" else "specific"
    return "not_applicable"


@dataclass(frozen=True)
class FinalStep:
    """งานเขียนคำตอบหนึ่งชิ้นของ turn: skill ที่รัน input ที่ใช้ และ goal ที่มันตอบ"""
    kind: str  # clarify | catalog | app_info | web | converse
    goal: str
    skill: LLMSkill
    inputs: Any


@dataclass(frozen=True)
class StepOutcome:
    step: FinalStep
    result: SkillResult


def _article_references(article: KnowledgeArticle) -> list[EvidenceReference]:
    # รูปแบบเดียวกับ planner เดิม: หนึ่ง reference ต่อแหล่งที่มาของบทความที่อนุมัติ
    return [EvidenceReference(id=article.id, kind="app_knowledge", title=source.title, reference=source.reference,
                              reviewed_at=article.reviewed_at.isoformat(), content_sha256=article.content_sha256)
            for source in article.sources]


def assemble_response(*, session_id: str, understanding: Understanding, flow: str, outcomes: list[StepOutcome],
                      articles: dict[str, KnowledgeArticle], search: SearchOutcome | None,
                      presentation: dict, unavailable_notice: str) -> ChatResponseDTO:
    blocks: list[str] = []
    replies: list[str] = []
    references: list[EvidenceReference] = []
    questions = []
    clarification = None
    selected = {}
    cited_catalog: set[str] = set()
    cited_web: dict = {}
    web = web_sources(search)

    def cite_item(item):
        if item.id not in cited_catalog:
            cited_catalog.add(item.id)
            references.append(EvidenceReference(id=item.id, kind="catalog", title=item.name, reference=item.id))

    for outcome in outcomes:
        step, output = outcome.step, outcome.result.output
        if step.kind == "clarify":
            questions = ClarifySkill.to_question_steps(output, uuid4().hex)
            blocks.append(output.message)
            clarification = ClarificationDTO(question=output.message, missing_dimension=questions[0].dimension,
                                             options=questions[0].choices, questions=questions)
            continue
        if step.kind == "catalog":
            # ข้อความผู้ใช้เห็นแปลงจาก token ด้วยข้อมูล catalog จริง reference จึงมาจากรหัสที่ข้อความอ้างจริง
            rendered = step.skill.render(output, step.inputs)
            blocks.append(rendered.answer)
            replies.extend(rendered.suggested_replies)
            lookup = {item.id: item for item in step.inputs.candidate_items()}
            for item_id in output.item_ids:
                selected.setdefault(item_id, lookup[item_id])
            if not output.item_ids and step.inputs.mode in ("recommend", "inspect"):
                # ไม่มีของตรง: แสดงสินค้าทางเลือกที่ข้อความอ้างเป็นการ์ด แทนให้แอปขึ้นว่า "ยังไม่เจอ"
                # รับเฉพาะ alternative_ids (หมวดที่ขอและว่างให้เช่า) ที่ validator ตรวจแล้ว จำกัดจำนวนตาม max_items
                allowed = set(step.inputs.alternative_ids)
                alternatives = [item for item in step.inputs.candidate_items()
                                if item.id in allowed and item.id in rendered.referenced_item_ids]
                for item in alternatives[:step.inputs.max_items]:
                    selected.setdefault(item.id, item)
            for item in step.inputs.candidate_items():
                if item.id in rendered.referenced_item_ids or item.id in output.item_ids:
                    cite_item(item)
        elif step.kind == "app_info":
            # ข้อเท็จจริงของแอปแสดงจากบทความที่อนุมัติแบบคำต่อคำเหมือน planner เดิม ไม่เผยแพร่ข้อความที่โมเดลแต่ง
            app_blocks = [articles[key].content for key in output.knowledge_ids]
            if step.inputs.unverified_topics or not app_blocks:
                app_blocks.append(unavailable_notice)
            blocks.extend(app_blocks)
        else:
            blocks.append(output.answer)
            replies.extend(output.suggested_replies)
        for key in output.knowledge_ids:
            references.extend(_article_references(articles[key]))
        for key in output.search_ids:
            if key not in cited_web:
                cited_web[key] = web[key]
                references.append(EvidenceReference(id=key, kind="web", title=web[key].title,
                                                    reference=web[key].url or web[key].link))

    first_goal = understanding.goals[0].kind
    items = list(selected.values())
    return ChatResponseDTO(
        # เครื่องหมายอ้างอิงเว็บแบบภายใน (web:N) ไม่ใช่ข้อความสำหรับผู้ใช้ ลิงก์จริงมาจาก search_ids
        response="\n\n".join(strip_internal_references(block) for block in blocks), intent=first_goal,
        response_kind="clarification" if questions else _RESPONSE_KINDS[first_goal],
        request_scope=request_scope(understanding), information_sufficient=not questions,
        next_action="clarify" if questions else "answer",
        response_flow=flow,
        # DTO เดิมเป็นตัวเลข: มีจุดกำกวมที่ Understand ระบุ = สูง ไม่มี = ต่ำ (ไม่ใช่คะแนนความมั่นใจของโมเดล)
        ambiguity_level=1.0 if understanding.ambiguity else 0.0,
        clarification=clarification, questions=questions,
        items=[ItemDTO.from_entity(item, presentation) for item in items],
        search_query=understanding.search_query or "",
        search_sources=[SearchSourceDTO.from_entity(source) for source in cited_web.values()],
        suggested_replies=[strip_internal_references(reply) for reply in replies],
        context=SessionContext.from_understanding(session_id, understanding, questions, [item.id for item in items]),
        references=references)
