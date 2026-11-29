"""AppInfo: answer app-usage questions from approved knowledge articles only."""
from dataclasses import dataclass

from app.application.skills.answer import SkillAnswer, bound_answer, check_ids, id_field, reject_item_tokens
from app.application.skills.base import LLMSkill
from app.domain.entities.understanding import Understanding


@dataclass(frozen=True)
class AppInfoInput:
    understanding: Understanding
    # article ที่อนุมัติแล้วเท่านั้น (มี "id") ผู้เรียกต้องไม่ส่ง draft มา
    articles: list[dict]
    # หัวข้อที่ยังไม่อนุมัติ ส่งให้โมเดลบอกผู้ใช้ว่ายังยืนยันไม่ได้ แต่อ้างเป็นหลักฐานไม่ได้
    unverified_topics: list[str]

    @property
    def article_ids(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(article["id"] for article in self.articles))


class AppInfoSkill(LLMSkill[AppInfoInput, SkillAnswer]):
    skill_id = "app_info"
    stage = "evidence"
    output_schema = SkillAnswer

    def payload(self, inputs: AppInfoInput) -> dict:
        return {
            "understanding": inputs.understanding.model_dump(include={"restated_need", "goals", "known_facts"}),
            "articles": inputs.articles,
            "unverified_topics": inputs.unverified_topics,
        }

    def schema_for(self, inputs: AppInfoInput) -> type[SkillAnswer]:
        # ไม่บังคับให้อ้างอย่างน้อยหนึ่ง article เพราะคำถามอาจเป็นหัวข้อที่ยังไม่อนุมัติทั้งหมด
        return bound_answer("BoundAppInfoAnswer", item_ids=id_field(()), knowledge_ids=id_field(inputs.article_ids),
                            search_ids=id_field(()))

    def validate(self, output: SkillAnswer, inputs: AppInfoInput) -> None:
        check_ids(output, {"knowledge_ids": set(inputs.article_ids)})
        reject_item_tokens(output)
