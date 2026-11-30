"""Clarify: ask the material unknowns with choices that are backed by real candidate items."""
from dataclasses import asdict, dataclass
from typing import Literal

from pydantic import Field, create_model
from pydantic_core import PydanticCustomError

from app.application.services.questionnaire import (BUDGET_DIMENSION, question_steps, validate_question_structure,
                                                    validate_unique_questions)
from app.application.skills.answer import SkillAnswer, reject_gendered_speech
from app.application.skills.base import LLMSkill
from app.domain.entities.candidate import CandidateRecord
from app.domain.entities.catalog_guidance import GuidanceModel, GuidancePolicy, QuestionChoice
from app.domain.entities.clarification import QuestionStep
from app.domain.entities.turn_plan import PlannedQuestion, QuestionBranch
from app.domain.entities.understanding import Understanding


class ClarifyOutput(GuidanceModel):
    message: str = Field(min_length=1)
    # ใช้ PlannedQuestion เดิม เพื่อให้ projection ไป QuestionStep ตรงกับ planner ทุกประการ
    questions: list[PlannedQuestion] = Field(min_length=0)
    # ทางออกเมื่อผู้สมัครไม่มีชิ้นใดตรงชนิดที่ขอ (เช่นขอรถตู้แต่คลังมีแต่กล้อง) ช้อยส์ที่ต้องอ้างสินค้าจริงจึงแต่งไม่ได้
    # orchestrator จะเปลี่ยนไปตอบตามจริงว่าไม่มีสินค้าที่ตรง แทนการบังคับถามกลับ
    no_candidate_fits: bool = Field(default=False, description=(
        'True only when none of the supplied candidates is the kind of equipment the user asked for; then return no '
        'questions. False when at least one candidate fits; then ask the open dimensions with candidate-backed choices.'),
        json_schema_extra={'x-provider-description': True})


@dataclass(frozen=True)
class ClarifyInput:
    understanding: Understanding
    candidates: list[CandidateRecord]
    answered_dimensions: set[str]


class ClarifySkill(LLMSkill[ClarifyInput, ClarifyOutput]):
    skill_id = "clarify"
    stage = "evidence"
    output_schema = ClarifyOutput

    def __init__(self, llm, docs, temperature: float, *, policy: GuidancePolicy):
        super().__init__(llm, docs, temperature)
        self._policy = policy

    @staticmethod
    def open_dimensions(inputs: ClarifyInput) -> list[str]:
        """dimension ที่ยังถามได้ เรียงตามลำดับที่ Understand ให้มา"""
        dimensions = [unknown.dimension for unknown in inputs.understanding.material_unknowns]
        dimensions = [d for d in dict.fromkeys(dimensions) if d not in inputs.answered_dimensions]
        if len(inputs.candidates) < 2:
            # ผู้สมัคร 0–1 ชิ้นไม่มีอะไรให้เลือก คำถามเลือกสินค้าจึงไม่ช่วยตัดสินใจ เหลือถามได้แค่งบ
            dimensions = [d for d in dimensions if d == BUDGET_DIMENSION]
        return dimensions

    def should_run(self, inputs: ClarifyInput) -> bool:
        return bool(self.open_dimensions(inputs))

    @staticmethod
    def to_question_steps(output: ClarifyOutput, batch_id: str) -> list[QuestionStep]:
        return question_steps(output.questions, batch_id)

    def payload(self, inputs: ClarifyInput) -> dict:
        policy = self._policy
        return {
            "understanding": inputs.understanding.model_dump(
                include={"restated_need", "goals", "known_facts", "constraints", "material_unknowns", "budget"}),
            "open_dimensions": self.open_dimensions(inputs),
            "answered_dimensions": sorted(inputs.answered_dimensions),
            # ส่ง description และ rates ให้โมเดลแตกช้อยส์จากความต่างของสินค้าจริง ไม่ใช่จากชื่อหมวด
            "candidates": [asdict(record) for record in inputs.candidates],
            "limits": {"questions": policy.max_questions, "choices": policy.max_options,
                       "choice_policy": policy.choice_policy.model_dump() if policy.choice_policy else None,
                       "title_characters": policy.title_max_characters,
                       "choice_characters": policy.option_max_characters},
        }

    def schema_for(self, inputs: ClarifyInput) -> type[ClarifyOutput]:
        dimensions = self.open_dimensions(inputs)
        if not dimensions:
            # ไม่มีเรื่องให้ถาม ผู้เรียกต้องตรวจ should_run ก่อน ไม่ควรเสียการเรียกโมเดล
            raise ValueError("clarify has no open dimension to ask")
        ids = tuple(dict.fromkeys(record.id for record in inputs.candidates))
        # ผูกรหัสสินค้าและ dimension เป็น enum ให้ provider decoding ตัดค่าที่แต่งขึ้นตั้งแต่ต้น
        supporting = (list[Literal[ids]], ...) if ids else (list[str], Field(max_length=0))
        choice = create_model("BoundQuestionChoice", __base__=QuestionChoice, supporting_item_ids=supporting)
        unrestricted = (choice | None, PlannedQuestion.model_fields["unrestricted_choice"])
        branch = create_model("BoundQuestionBranch", __base__=QuestionBranch,
                              choices=(list[choice], QuestionBranch.model_fields["choices"]),
                              unrestricted_choice=unrestricted)
        question = create_model("BoundPlannedQuestion", __base__=PlannedQuestion,
                                dimension=(Literal[tuple(dimensions)], ...),
                                choices=(list[choice], PlannedQuestion.model_fields["choices"]),
                                unrestricted_choice=unrestricted,
                                branches=(list[branch], PlannedQuestion.model_fields["branches"]))
        return create_model("BoundClarifyOutput", __base__=ClarifyOutput,
                            questions=(list[question], Field(min_length=0, max_length=self._policy.max_questions)))

    def validate(self, output: ClarifyOutput, inputs: ClarifyInput) -> None:
        # ข้อความเชิญและหัวข้อคำถามแสดงต่อผู้ใช้ ต้องใช้น้ำเสียงไม่ระบุเพศตาม persona เช่นเดียวกับคำตอบ
        reject_gendered_speech(SkillAnswer(answer=output.message), *(q.title for q in output.questions))
        if output.no_candidate_fits:
            if output.questions:
                raise PydanticCustomError("clarify_no_fit_cannot_ask", "No-fit outcome cannot include questions",
                    {"provider_requirement": "When no_candidate_fits is true return an empty questions list; "
                                             "otherwise set it false and ask with candidate-backed choices."})
            return
        if not output.questions:
            raise PydanticCustomError("clarify_requires_questions", "Clarification must ask or report no fit",
                {"provider_requirement": "Ask every open dimension with candidate-backed choices, or set "
                                         "no_candidate_fits true with no questions when no candidate is the requested kind."})
        open_dimensions = set(self.open_dimensions(inputs))
        candidate_ids = {record.id for record in inputs.candidates}
        validate_unique_questions(output.questions)
        if len(output.questions) > self._policy.max_questions:
            raise PydanticCustomError("plan_question_count_exceeds_limit", "Question count exceeds limit")
        dimensions = {question.dimension for question in output.questions}
        # ตรวจซ้ำแม้ schema ผูก enum แล้ว เผื่อ adapter ที่ไม่ได้ใช้ schema ที่ส่งไป
        if not dimensions <= open_dimensions:
            raise PydanticCustomError("clarify_question_dimension_not_open",
                                      "Each question must address an open material unknown that was not answered")
        # ถามครบในชุดเดียว (กติกาเดิม) แต่ไม่เกินเพดานคำถาม เพราะ Understand อาจให้ unknown มากกว่าที่ UI แสดงได้
        if len(dimensions) != min(len(open_dimensions), self._policy.max_questions):
            raise PydanticCustomError("clarify_questionnaire_must_cover_open_dimensions",
                                      "The questionnaire must ask every open material unknown in one batch")
        for question in output.questions:
            if question.dimension == BUDGET_DIMENSION:
                continue
            for version in (question, *question.branches):
                self._validate_ordinary_choices(version.choices, candidate_ids)
        validate_question_structure(output.questions, candidate_ids, self._policy)

    @staticmethod
    def _validate_ordinary_choices(choices, candidate_ids: set[str]) -> None:
        item_sets = []
        for choice in choices:
            if not choice.supporting_item_ids:
                # ช้อยส์ที่ไม่ผูกสินค้าจริงคือช้อยส์ที่โมเดลแต่งขึ้น เลือกแล้วไม่รู้ว่าจะได้อะไร
                raise PydanticCustomError("clarify_choice_requires_supporting_items",
                                          "Every ordinary choice must cite at least one candidate item",
                    {"provider_requirement": "Every ordinary choice needs supporting_item_ids from the candidates that fit "
                                             "it. If no candidate is the kind of equipment requested, set no_candidate_fits "
                                             "true and return no questions instead of inventing choices."})
            if not set(choice.supporting_item_ids) <= candidate_ids:
                raise PydanticCustomError("clarify_choice_item_outside_candidates",
                                          "Choice cites an item that is not a candidate")
            item_sets.append(frozenset(choice.supporting_item_ids))
        if len(set(item_sets)) < 2:
            # ถ้าเลือกข้อไหนก็ได้สินค้าชุดเดิม คำถามนั้นไม่ช่วยตัดสินใจ แต่ช้อยส์บางข้อที่ได้ของชุดเดียวกันยอมรับได้
            # (คลังเล็ก เช่น 1 วันกับ 2 วันอาจได้เต็นท์ตัวเดียวกัน) ขอเพียงคำถามยังแยกผู้สมัครได้อย่างน้อยสองทาง
            raise PydanticCustomError("clarify_choices_lead_to_same_items",
                                      "Choices in one question must lead to at least two different candidate item sets",
                {"provider_requirement": "At least two choices must lead to different candidate items; if every answer "
                                         "leads to the same items, ask a dimension where candidates differ."})
