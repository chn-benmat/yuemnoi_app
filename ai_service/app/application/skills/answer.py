"""Shared output contract and evidence-id checks for the answer skills."""
from typing import Literal

from pydantic import BaseModel, Field, create_model
from pydantic_core import PydanticCustomError

from app.domain.entities.search_source import SearchOutcome, SearchSource

ID_FIELDS = ("item_ids", "knowledge_ids", "search_ids")


class SkillAnswer(BaseModel):
    # ไม่มี field แบบ dict เพราะ strict native output ของ provider ไม่รับ object ที่ key เปิด
    answer: str = Field(min_length=1)
    item_ids: list[str] = []
    knowledge_ids: list[str] = []
    search_ids: list[str] = []
    suggested_replies: list[str] = []


def web_sources(search: SearchOutcome | None) -> dict[str, SearchSource]:
    """แหล่งเว็บที่อ้างได้ ผลค้นที่ไม่ ok ไม่มีแหล่งให้อ้าง เพื่อไม่ให้คำตอบอ้างว่าค้นมาแล้วทั้งที่ค้นไม่สำเร็จ"""
    if search is None or search.status != "ok":
        return {}
    return {f"web:{index}": source for index, source in enumerate(search.sources)}


def search_payload(search: SearchOutcome) -> dict:
    # ส่งสถานะเสมอ ให้ instruction บอกผู้ใช้ตามจริงเมื่อค้นไม่สำเร็จ แทนการตอบจากความจำของโมเดล
    return {
        "search_status": search.status,
        "query": search.query,
        "web_sources": [{"id": key, **source.model_dump(include={"title", "url", "domain", "snippet"})}
                        for key, source in web_sources(search).items()],
    }


def id_field(allowed: tuple[str, ...], *, min_length: int = 0, max_length: int | None = None):
    """ผูกรหัสเป็น enum ของหลักฐานจริง ถ้าไม่มีหลักฐานให้บังคับเป็น list ว่าง"""
    if not allowed:
        return list[str], Field(default=[], max_length=0)
    limit = len(allowed) if max_length is None else min(max_length, len(allowed))
    return list[Literal[allowed]], Field(default=[], min_length=min_length, max_length=limit)


def bound_answer(name: str, **fields) -> type[SkillAnswer]:
    return create_model(name, __base__=SkillAnswer, **fields)


def check_ids(output: SkillAnswer, allowed: dict[str, set[str]]) -> None:
    """ตรวจซ้ำแม้ schema ผูก enum แล้ว เผื่อ adapter ที่ไม่ได้ใช้ schema ที่ส่งไป

    field ที่ไม่อยู่ใน allowed คือหลักฐานที่ skill นี้ไม่มีสิทธิ์อ้าง ต้องว่างเสมอ
    """
    for field in ID_FIELDS:
        ids = getattr(output, field)
        if len(ids) != len(set(ids)):
            raise PydanticCustomError("answer_duplicate_id", "Answer repeats an evidence ID in {field}",
                                      {"field": field})
        if field not in allowed:
            if ids:
                raise PydanticCustomError(f"answer_unexpected_{field}",
                                          "This answer skill cannot cite {field}", {"field": field})
            continue
        if not set(ids) <= allowed[field]:
            code = {"item_ids": "answer_item_outside_candidates", "knowledge_ids": "answer_unknown_knowledge_id",
                    "search_ids": "answer_unknown_search_id"}[field]
            raise PydanticCustomError(code, "Answer cites an ID that is not in the supplied evidence")


ITEM_TOKEN = "{{item:"


def reject_item_tokens(output: SkillAnswer) -> None:
    """skill ที่ไม่มีผู้สมัครจากคลังห้ามมี token สินค้า เพราะไม่มีสินค้าให้แปลง token จะหลุดถึงผู้ใช้แบบดิบ"""
    if any(ITEM_TOKEN in text for text in (output.answer, *output.suggested_replies)):
        raise PydanticCustomError("answer_item_token_without_catalog",
                                  "This answer skill has no catalog items, so it cannot use item tokens")
