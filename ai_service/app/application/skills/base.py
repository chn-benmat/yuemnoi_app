"""Shared contract for one structured LLM step of the skill pipeline."""
import json
from dataclasses import dataclass, field
from typing import Generic, TypeVar

from pydantic import BaseModel, ValidationError

from app.application.dtos.chat_dto import ChatRequestDTO
from app.application.services.catalog_guidance import validated_schema
from app.application.services.conversation_context import ContextLimits
from app.application.services.turn_inputs import CONTEXT_SOURCE_ID, turn_inputs
from app.domain.exceptions import GuidanceGenerationError
from app.domain.interfaces.generation_stage import GenerationRequest, Provenance, Stage, generation_stage
from app.domain.interfaces.llm_service import LLMServiceInterface
from app.domain.interfaces.skill_documents import SkillDocumentSource

I = TypeVar("I")
O = TypeVar("O", bound=BaseModel)


@dataclass
class SkillContext:
    request: ChatRequestDTO
    conversation: list[dict]
    source_ids: set[str]
    categories: list[str]
    knowledge_index: list[dict]
    # หน่วยเรตจริงของ catalog พร้อมชื่อที่แสดง ({"unit", "label"}) ให้ Understand ผูกหน่วยงบกับหน่วยที่กรองได้จริง
    catalog_units: list[dict] = field(default_factory=list)
    # ชื่อสินค้าที่ว่างให้เช่าในแต่ละหมวด (ไม่มีราคา/รายละเอียด) ให้ Understand ตัดสินว่าคำขออยู่หมวดใดจากของจริง ไม่ใช่จากชื่อหมวด
    category_contents: dict[str, list[str]] = field(default_factory=dict)

    @classmethod
    def from_request(cls, request: ChatRequestDTO, limits: ContextLimits, *,
                     categories: list[str], knowledge_index: list[dict],
                     catalog_units: list[dict] = (), category_contents: dict | None = None) -> "SkillContext":
        # ใช้ helper เดียวกับ planner เดิม รหัสข้อความและการตัดบทสนทนาจึงตรงกันทุกเส้นทาง
        inputs = turn_inputs(request, limits)
        source_ids = set(inputs.source_ids)
        if request.context:
            # prompt ติดรหัส "context" ให้บริบทจาก client ข้อเท็จจริงที่อ้างบริบทนี้จึงต้องผ่านการตรวจที่มา
            source_ids.add(CONTEXT_SOURCE_ID)
        return cls(request=request, conversation=inputs.conversation["messages"], source_ids=source_ids,
                   categories=list(categories), knowledge_index=list(knowledge_index),
                   catalog_units=[dict(unit) for unit in catalog_units],
                   category_contents={key: list(names) for key, names in (category_contents or {}).items()})


@dataclass
class SkillResult(Generic[O]):
    output: O
    provenance: Provenance


class LLMSkill(Generic[I, O]):
    """หนึ่งขั้นที่ให้โมเดลตอบตาม schema แล้วตรวจด้วยกติกา deterministic ก่อนส่งต่อ

    subclass กำหนด skill_id, stage, output_schema แล้ว override payload() และ validate()
    """
    skill_id: str
    stage: Stage
    output_schema: type[O]

    def __init__(self, llm: LLMServiceInterface, docs: SkillDocumentSource, temperature: float):
        self._llm = llm
        self._docs = docs
        self._temperature = temperature

    def payload(self, inputs: I) -> dict:
        raise NotImplementedError

    def schema_for(self, inputs: I) -> type[O]:
        # skill ที่ต้องผูก enum ตามข้อมูลจริง (เช่นรหัสสินค้า) override ได้ ค่าเริ่มต้นใช้ schema คงที่
        return self.output_schema

    def validate(self, output: O, inputs: I) -> None:
        """ยก PydanticCustomError เมื่อผลขัดกับข้อมูลจริงของคำขอ"""

    def request(self, inputs: I, feedback: dict | None = None) -> GenerationRequest:
        # สร้าง prompt ที่เดียว ทั้งการเรียกจริงและ repair preview จึงเห็นข้อมูลชุดเดียวกันเสมอ
        payload = self.payload(inputs)
        if feedback is not None:
            payload = {**payload, "review_feedback": feedback}
        schema = validated_schema(self.schema_for(inputs), lambda output: self.validate(output, inputs))
        return GenerationRequest(prompt=json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                                 schema=schema, system_instruction=self._docs.system_instruction(self.skill_id),
                                 temperature=self._temperature)

    async def run(self, inputs: I, feedback: dict | None = None, *, stage: Stage | None = None) -> SkillResult[O]:
        generation = self.request(inputs, feedback)
        # orchestrator ส่ง stage="repair" ตอนแก้หลัง review ไม่ผ่าน ให้ cascade ใช้โควตาที่จองไว้สำหรับรอบแก้
        with generation_stage(stage or self.stage, downstream=("review",)) as capture:
            output = await self._llm.generate_structured(
                prompt=generation.prompt, schema=generation.schema,
                system_instruction=generation.system_instruction, temperature=generation.temperature)
        try:
            # ตรวจซ้ำเผื่อ adapter ที่คืน model โดยไม่ได้ใช้ schema ที่ส่งไป
            output = generation.schema.model_validate(output.model_dump())
        except (ValidationError, ValueError) as error:
            raise GuidanceGenerationError(f"{self.skill_id}_structured_contract_violation") from error
        if capture.provenance is None:
            # ไม่รู้ว่าโมเดลใดเขียน ก็เลือก reviewer ที่เป็นอิสระไม่ได้ จึงหยุดแทนการเดา
            raise GuidanceGenerationError("review_provenance_unavailable")
        return SkillResult(output=output, provenance=capture.provenance)
