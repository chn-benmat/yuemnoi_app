"""Converse: brief social replies and out-of-scope refusals without any evidence."""
from app.application.skills.answer import (SkillAnswer, bound_answer, check_ids, id_field, reject_gendered_speech,
                                           reject_item_tokens)
from app.application.skills.base import LLMSkill
from app.domain.entities.understanding import Understanding


class ConverseSkill(LLMSkill[Understanding, SkillAnswer]):
    skill_id = "converse"
    stage = "evidence"
    output_schema = SkillAnswer

    def payload(self, inputs: Understanding) -> dict:
        # ส่งเฉพาะความเข้าใจคำขอ ไม่มีสินค้า บทความ หรือผลค้น เพราะขั้นนี้ห้ามอ้างข้อเท็จจริงใด
        return {"understanding": inputs.model_dump(include={"restated_need", "goals"})}

    def schema_for(self, inputs: Understanding) -> type[SkillAnswer]:
        return bound_answer("BoundConverseAnswer", item_ids=id_field(()), knowledge_ids=id_field(()),
                            search_ids=id_field(()))

    def validate(self, output: SkillAnswer, inputs: Understanding) -> None:
        check_ids(output, {})
        reject_item_tokens(output)
        reject_gendered_speech(output)
