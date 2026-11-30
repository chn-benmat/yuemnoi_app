"""Understand: interpret the request from conversation evidence, without seeing catalog items."""
from typing import Literal, Optional

from pydantic import Field, create_model
from pydantic_core import PydanticCustomError

from app.application.services.recovery_evidence import request_evidence
from app.application.services.turn_inputs import answered_values, client_context
from app.application.services.conversation_context import message_source_id
from app.application.skills.base import LLMSkill, SkillContext
from app.domain.entities.understanding import BudgetConstraint, Understanding


class UnderstandSkill(LLMSkill[SkillContext, Understanding]):
    skill_id = "understand"
    stage = "planning"
    output_schema = Understanding

    def payload(self, ctx: SkillContext) -> dict:
        request = ctx.request
        # ส่งเฉพาะชื่อหมวดที่มีจริง ไม่ส่งรายการสินค้า เพื่อให้ขั้นนี้ตีความความต้องการโดยไม่ยึดสินค้าตัวใดก่อน
        return {
            "current_message": {"id": message_source_id("user", request.effective_message),
                                "content": request.effective_message},
            "conversation": ctx.conversation,
            "answered_values": answered_values(request),
            # มุมมอง context ไม่ขึ้นกับเพดานบทสนทนา จึงสร้างจากคำขอได้โดยไม่ตัดประวัติ
            "client_context": client_context(request, request_evidence(request, None)),
            "categories": ctx.categories,
            "category_contents": ctx.category_contents,
            # หน่วยเรตจริงพร้อมชื่อที่แสดง ให้โมเดลจับคู่ช่วงเวลาของงบกับหน่วยที่ catalog กรองได้ ไม่เดาหน่วยเอง
            "catalog_units": ctx.catalog_units,
            "knowledge_index": ctx.knowledge_index,
            "questionnaire_skipped": request.questionnaire_skipped,
            "questionnaire_complete": request.questionnaire_complete,
        }

    @staticmethod
    def _units(ctx: SkillContext) -> tuple[str, ...]:
        return tuple(dict.fromkeys(unit["unit"] for unit in ctx.catalog_units))

    def schema_for(self, ctx: SkillContext) -> type[Understanding]:
        # ผูกหน่วยงบเป็น enum ของหน่วยจริง หน่วยที่ระบุไม่ได้ต้องเป็น list ว่าง ไม่ใช่ข้อความอิสระที่กรองไม่ได้
        units = self._units(ctx)
        field = ((list[Literal[units]], Field(default_factory=list)) if units
                 else (list[str], Field(default_factory=list, max_length=0)))
        budget = create_model("BoundBudgetConstraint", __base__=BudgetConstraint, units=field)
        return create_model("BoundUnderstanding", __base__=Understanding, budget=(Optional[budget], ...))

    def validate(self, output: Understanding, ctx: SkillContext) -> None:
        if output.budget is not None and not set(output.budget.units) <= set(self._units(ctx)):
            # ตรวจซ้ำเผื่อ adapter ที่ไม่ได้ใช้ schema ที่ส่งไป หน่วยนอก catalog จะทำให้กรองงบไม่ได้
            raise PydanticCustomError("understand_unknown_budget_unit", "Budget unit is not a catalog rate unit")
        for fact in [*output.known_facts, *output.constraints]:
            if not set(fact.source_message_ids) <= ctx.source_ids:
                # อ้างได้เฉพาะข้อความของคำขอนี้ ป้องกันการแต่งที่มาหรืออ้างรหัสสินค้าเป็นคำพูดผู้ใช้
                raise PydanticCustomError("understand_unknown_source_message", "Fact cites an unknown message ID")
        if not set(output.categories) <= set(ctx.categories):
            raise PydanticCustomError("understand_unknown_category", "Category is not in the catalog",
                {"provider_requirement": "categories must be copied exactly from the supplied catalog categories ("
                                         + ", ".join(ctx.categories) + ") or left empty when none fits."})
        if any(goal.kind == "external_knowledge" for goal in output.goals) and not (output.search_query or "").strip():
            raise PydanticCustomError("understand_external_goal_requires_search_query",
                                      "External knowledge goal requires a search query")
        if ctx.request.questionnaire_skipped and not output.clarification_declined:
            # ผู้ใช้กดข้ามแล้ว ห้ามถามซ้ำ ต้องช่วยต่อจากข้อมูลที่มี
            raise PydanticCustomError("understand_skip_must_decline_clarification",
                                      "Skipped questionnaire must mark clarification as declined")
        known = {fact.dimension for fact in [*output.known_facts, *output.constraints]}
        if known & {unknown.dimension for unknown in output.material_unknowns}:
            raise PydanticCustomError("understand_dimension_both_known_and_unknown",
                                      "A dimension cannot be both known and unknown",
                {"provider_requirement": "Use different dimension names for known facts and material unknowns. When only "
                                         "part of something is unknown (for example the budget amount is known but its "
                                         "period is not), name the unknown part separately, such as budget_period."})
