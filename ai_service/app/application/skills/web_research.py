"""WebResearch: answer external equipment knowledge from search snippets, honestly when search fails."""
from dataclasses import dataclass

from pydantic_core import PydanticCustomError

from app.application.skills.answer import (SkillAnswer, bound_answer, check_ids, id_field, reject_gendered_speech,
                                           reject_item_tokens,
                                           search_payload, web_sources)
from app.application.skills.base import LLMSkill
from app.domain.entities.search_source import SearchOutcome
from app.domain.entities.understanding import Understanding


@dataclass(frozen=True)
class WebResearchInput:
    understanding: Understanding
    search: SearchOutcome

    def __post_init__(self):
        if self.search.status == "ok" and not self.search.sources:
            # ok แต่ไม่มีแหล่งขัดกับสัญญาของ search adapter (ต้องเป็น empty) จึงหยุดแทนการบังคับให้อ้างสิ่งที่ไม่มี
            raise ValueError("search outcome 'ok' must carry at least one source")


class WebResearchSkill(LLMSkill[WebResearchInput, SkillAnswer]):
    skill_id = "web_research"
    stage = "evidence"
    output_schema = SkillAnswer

    def payload(self, inputs: WebResearchInput) -> dict:
        return {
            "understanding": inputs.understanding.model_dump(include={"restated_need", "goals", "known_facts"}),
            **search_payload(inputs.search),
        }

    def schema_for(self, inputs: WebResearchInput) -> type[SkillAnswer]:
        ids = tuple(web_sources(inputs.search))
        # ค้นสำเร็จต้องอ้างแหล่งอย่างน้อยหนึ่ง ค้นไม่สำเร็จ ids ว่างจึงบังคับ list ว่าง
        return bound_answer("BoundWebResearchAnswer", item_ids=id_field(()), knowledge_ids=id_field(()),
                            search_ids=id_field(ids, min_length=1 if ids else 0))

    def validate(self, output: SkillAnswer, inputs: WebResearchInput) -> None:
        allowed = set(web_sources(inputs.search))
        check_ids(output, {"search_ids": allowed})
        reject_item_tokens(output)
        reject_gendered_speech(output)
        if allowed and not output.search_ids:
            raise PydanticCustomError("answer_search_requires_citation",
                                      "A successful search answer must cite at least one source")
