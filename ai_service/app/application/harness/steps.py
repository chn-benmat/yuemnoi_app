"""สามขั้นที่เรียกโมเดลของ harness: Understand, Answer (ใช้ซ้ำเป็น Repair) และ Review

แต่ละขั้นสร้าง GenerationRequest จากที่เดียว ทั้งการเรียกจริงและการจองโควตารอบแก้จึงเห็น prompt ชุดเดียวกัน
schema ถูกผูก enum ตามข้อมูลจริงของ turn และตรวจซ้ำหลัง decode เผื่อ adapter ที่ไม่ได้ใช้ schema ที่ส่งไป
"""
import json
from dataclasses import dataclass
from typing import List, Literal, Optional

from pydantic import BaseModel, Field, ValidationError, create_model
from pydantic_core import PydanticCustomError

from app.application.harness.checks import check_user_text, clean_user_text
from app.application.services.catalog_guidance import validated_schema
from app.domain.entities.turn import (AnswerDraft, BudgetConstraint, ClaimFindings, ItemPick, QuestionCoverage, RentalLength,
                                      ReviewVerdict, TurnUnderstanding, UnsupportedClaim, described)
from app.domain.exceptions import GuidanceGenerationError
from app.domain.interfaces.generation_stage import GenerationRequest, Provenance, Stage, generation_stage
from app.domain.interfaces.llm_service import LLMServiceInterface


def _choices(values: tuple[str, ...], description: str | None = None):
    """list ของค่าที่เลือกได้จากข้อมูลจริง ถ้าไม่มีค่าให้เลือกบังคับเป็น list ว่าง"""
    extra = {"description": description, "json_schema_extra": {"x-provider-description": True}} if description else {}
    if not values:
        return List[str], Field(max_length=0, **extra)
    return List[Literal[values]], Field(max_length=len(values), **extra)


def _dumps(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


@dataclass
class StepResult:
    output: BaseModel
    provenance: Provenance


async def _generate(llm: LLMServiceInterface, request: GenerationRequest, stage: Stage, *,
                    excluded=(), recovery_request: GenerationRequest | None = None) -> StepResult:
    with generation_stage(stage, downstream=() if stage == "review" else ("review",), excluded_models=excluded,
                          recovery_request=recovery_request) as capture:
        output = await llm.generate_structured(prompt=request.prompt, schema=request.schema,
                                               system_instruction=request.system_instruction,
                                               temperature=request.temperature)
    try:
        output = request.schema.model_validate(output.model_dump())
    except (ValidationError, ValueError) as error:
        raise GuidanceGenerationError(f"{stage}_structured_contract_violation") from error
    if capture.provenance is None:
        # ไม่รู้ว่าโมเดลใดเขียน ก็เลือกผู้ตรวจที่เป็นอิสระไม่ได้ จึงหยุดแทนการเดา
        raise GuidanceGenerationError("review_provenance_unavailable")
    return StepResult(output, capture.provenance)


class UnderstandStep:
    """อ่านข้อความแล้วแตกเป็นรายการคำถามที่ต้องตอบ งานที่ต้องใช้ และเงื่อนไขของผู้ใช้"""

    def __init__(self, llm: LLMServiceInterface, docs, temperature: float):
        self._llm, self._docs, self._temperature = llm, docs, temperature

    @staticmethod
    def schema(categories: tuple[str, ...], units: tuple[str, ...]) -> type[TurnUnderstanding]:
        budget = create_model("TurnBudget", __base__=BudgetConstraint,
                              units=_choices(units, BudgetConstraint.model_fields["units"].description))
        fields = {"budget": (Optional[budget], ...),
                  "categories": _choices(categories, TurnUnderstanding.model_fields["categories"].description)}
        if units:
            length = create_model("TurnRentalLength", __base__=RentalLength, unit=(Literal[units], described(
                RentalLength.model_fields["unit"].description)))
            fields["rental_length"] = (Optional[length], described(
                TurnUnderstanding.model_fields["rental_length"].description))
        else:
            # คลังว่างไม่มีหน่วยให้ผูก ระยะเวลาจึงคำนวณอะไรไม่ได้ ต้องเป็น null
            fields["rental_length"] = (None, described(TurnUnderstanding.model_fields["rental_length"].description))
        return create_model("TurnUnderstandingOutput", __base__=TurnUnderstanding, **fields)

    def request(self, payload: dict, categories: tuple[str, ...], units: tuple[str, ...]) -> GenerationRequest:
        return GenerationRequest(prompt=_dumps(payload), schema=self.schema(categories, units),
                                 system_instruction=self._docs.instructions(["understand"]),
                                 temperature=self._temperature)

    async def run(self, payload: dict, categories: tuple[str, ...], units: tuple[str, ...]) -> StepResult:
        return await _generate(self._llm, self.request(payload, categories, units), "planning")


class AnswerStep:
    """เขียนคำตอบหนึ่งชิ้นที่ตอบทุกคำถาม ใช้ทั้งรอบแรก (evidence) และรอบแก้ (repair)"""

    def __init__(self, llm: LLMServiceInterface, docs, temperature: float, max_items: int, max_alternatives: int = 2):
        self._llm, self._docs, self._temperature, self._max_items = llm, docs, temperature, max_items
        self._max_alternatives = max_alternatives

    def schema(self, item_ids: tuple[str, ...], available_ids: frozenset[str], article_ids: tuple[str, ...],
               web_ids: tuple[str, ...]) -> type[AnswerDraft]:
        if item_ids:
            pick = create_model("AnswerItemPick", __base__=ItemPick, item_id=(Literal[item_ids], ...))
            items = (List[pick], Field(max_length=min(self._max_items, len(item_ids))))
        else:
            items = (List[ItemPick], Field(max_length=0))
        knowledge_type, knowledge_field = _choices(article_ids)
        search_type, search_field = _choices(web_ids)
        base = create_model("AnswerDraftOutput", __base__=AnswerDraft, items=items,
                            knowledge_ids=(knowledge_type, knowledge_field),
                            search_ids=(search_type, search_field))

        def validate(draft: AnswerDraft) -> None:
            ids = [pick.item_id for pick in draft.items]
            if len(ids) != len(set(ids)):
                raise PydanticCustomError("answer_duplicate_item", "An item is listed twice")
            if sum(pick.match == "alternative" for pick in draft.items) > self._max_alternatives:
                # live 2026-12-01: ทางเลือกเยอะเกินทำให้มีของที่ไม่ช่วยงานปนมา จึงจำกัดจำนวนแทนการให้ผู้ตรวจตัดเอง
                raise PydanticCustomError(
                    "answer_too_many_alternatives", "Too many alternative items",
                    {"provider_requirement": f"Offer at most {self._max_alternatives} alternatives, the ones that "
                                             "best do the user's job."})
            if any(pick.match == "alternative" and pick.item_id not in available_ids for pick in draft.items):
                # ทางเลือกต้องเช่าได้จริง ของที่ไม่ว่างแสดงได้เฉพาะเมื่อผู้ใช้ถามถึงชิ้นนั้นเอง (exact)
                raise PydanticCustomError(
                    "answer_unavailable_alternative", "An alternative item is not available to rent",
                    {"provider_requirement": "Offer as alternatives only items whose available field is true."})
            for field_name in ("knowledge_ids", "search_ids"):
                values = getattr(draft, field_name)
                if len(values) != len(set(values)):
                    raise PydanticCustomError("answer_duplicate_id", "An evidence ID is listed twice")
            check_user_text([draft.answer, *draft.suggested_replies])
            if not clean_user_text(draft.answer, item_ids, article_ids):
                # คำตอบที่มีแต่คำลงท้าย/รหัสภายในจะว่างหลังล้าง ให้ cascade ลองเขียนใหม่ แทนการเผยแพร่ต้นฉบับ
                raise PydanticCustomError(
                    "answer_empty_after_cleanup", "The reply has no content besides endings or internal codes",
                    {"provider_requirement": "Write a complete Thai reply to the questions; endings such as ค่ะ or "
                                             "internal IDs alone are not a reply."})
        return validated_schema(base, validate)

    def request(self, payload: dict, skills: list[str], ids: dict, feedback: dict | None = None) -> GenerationRequest:
        if feedback is not None:
            payload = {**payload, "review_feedback": feedback}
        return GenerationRequest(prompt=_dumps(payload), schema=self.schema(**ids),
                                 system_instruction=self._docs.instructions(["answer", *skills]),
                                 temperature=self._temperature)

    async def run(self, request: GenerationRequest, *, repair: bool = False) -> StepResult:
        return await _generate(self._llm, request, "repair" if repair else "evidence")


class ClaimCheckStep:
    """ตรวจคำอ้างต่อประกาศทีละชิ้นเป็นงานเดียว ใช้โมเดลกลุ่มผู้ตรวจและต้องไม่ใช่โมเดลเดียวกับผู้เขียน

    live eval 2026-12-01 ผู้ตรวจหลักที่ต้องตรวจทุกเรื่องพร้อมกันปล่อยคำอ้างเกินประกาศผ่าน (กล้องมือถือ, ไฟสีสัน)
    """

    def __init__(self, llm: LLMServiceInterface, docs, temperature: float):
        self._llm, self._docs, self._temperature = llm, docs, temperature

    @staticmethod
    def schema(names: tuple[str, ...]) -> type[ClaimFindings]:
        claim = create_model("TurnUnsupportedClaim", __base__=UnsupportedClaim, listing=(Literal[names], ...))
        return create_model("ClaimFindingsOutput", __base__=ClaimFindings, unsupported=(List[claim], ...))

    def request(self, claims: list[dict]) -> GenerationRequest:
        names = tuple(dict.fromkeys(claim["listing"] for claim in claims))
        return GenerationRequest(prompt=_dumps({"listings": claims}), schema=self.schema(names),
                                 system_instruction=self._docs.instructions(["claims"]),
                                 temperature=self._temperature)

    async def run(self, request: GenerationRequest, writer: Provenance) -> StepResult:
        result = await _generate(self._llm, request, "review", excluded=(writer,))
        if result.provenance == writer:
            raise GuidanceGenerationError("review_model_not_independent")
        return result


class ReviewStep:
    """ผู้ตรวจอิสระ (โมเดลคนละตัวกับผู้เขียน) ตรวจร่างกับคำถามและหลักฐานชุดเดียวกับที่ผู้เขียนเห็น"""

    def __init__(self, llm: LLMServiceInterface, docs, temperature: float):
        self._llm, self._docs, self._temperature = llm, docs, temperature

    @staticmethod
    def schema(questions: tuple[str, ...]) -> type[ReviewVerdict]:
        """ผูก coverage.question เป็น enum ของคำถามใน turn ให้ harness จับคู่ผลตรวจกับคำถามด้วยข้อความได้แน่นอน

        ไม่บังคับจำนวนขั้นต่ำ เพราะ coverage ที่ขาดถูกเติมเป็นยังไม่ได้ตอบใน harness แทนการทำให้ทั้ง turn ล้ม
        """
        if not questions:
            return ReviewVerdict
        coverage = create_model("TurnQuestionCoverage", __base__=QuestionCoverage,
                                question=(Literal[questions], ...))
        return create_model("ReviewVerdictOutput", __base__=ReviewVerdict,
                            coverage=(List[coverage], Field(max_length=len(questions))))

    def request(self, payload: dict, skills: list[str]) -> GenerationRequest:
        # เกณฑ์ตรวจเฉพาะงานของ turn ต่อท้ายคำสั่งกลางของผู้ตรวจ
        criteria = [self._docs.skill(skill).review_criteria for skill in ["answer", *skills]]
        instruction = self._docs.instructions(["review"]) + "\n\nSkill criteria for this turn:\n" + "\n".join(
            f"- {text}" for text in criteria)
        questions = tuple(dict.fromkeys(payload["questions_to_answer"]))
        return GenerationRequest(prompt=_dumps(payload), schema=self.schema(questions),
                                 system_instruction=instruction, temperature=self._temperature)

    async def run(self, request: GenerationRequest, writer: Provenance,
                  recovery_request: GenerationRequest | None) -> StepResult:
        result = await _generate(self._llm, request, "review", excluded=(writer,),
                                 recovery_request=recovery_request)
        if result.provenance == writer:
            raise GuidanceGenerationError("review_model_not_independent")
        return result
