"""Shared output contract and evidence-id checks for the answer skills."""
import re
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

# คำลงท้าย/สรรพนามที่ระบุเพศผู้พูด ตรวจเฉพาะตำแหน่งท้ายคำ (ตามด้วยช่องว่าง เครื่องหมาย หรือจบข้อความ)
# เพื่อไม่ให้คำอย่าง "คะแนน" ถูกนับ เป็น safety check ของรูปแบบข้อความ ไม่ใช่การตีความเจตนา
_GENDERED = re.compile(r"(?:ครับ|คับ|ค่ะ|คะ)(?=$|[\s!?.,:;~)\]\"'…])|ดิฉัน")


# อักษรของภาษาอื่นที่หลุดกลางคำตอบภาษาไทย (เคยพบอักษรจีนกลางประโยค) อนุญาตละติน ตัวเลข สัญลักษณ์ และอีโมจิ
_FOREIGN_SCRIPT = re.compile("[Ѐ-ӿ֐-׿؀-ۿऀ-ॿ"
                             "぀-ヿ㐀-鿿가-힯豈-﫿]")


def reject_foreign_script(output: SkillAnswer, *texts: str) -> None:
    for text in (output.answer, *output.suggested_replies, *texts):
        if _FOREIGN_SCRIPT.search(text or ""):
            raise PydanticCustomError("answer_foreign_script", "User-facing Thai text contains another language's script",
                {"provider_requirement": "Write the reply entirely in Thai; keep only brand or model names in Latin "
                                         "letters and never insert Chinese, Japanese, Korean, Arabic or other scripts."})


# รหัสแหล่งเว็บ (web:0) หรือ token เว็บดิบในข้อความผู้ใช้ เป็นรูปแบบภายใน ต้องอ้างผ่าน search_ids เท่านั้น
_INTERNAL_REFERENCE = re.compile(r"\{\{\s*web|(?<![A-Za-z])web:\d")


def reject_internal_references(output: SkillAnswer, *texts: str) -> None:
    for text in (output.answer, *output.suggested_replies, *texts):
        if _INTERNAL_REFERENCE.search(text or ""):
            raise PydanticCustomError("answer_internal_reference", "User-facing text exposes an internal source ID",
                {"provider_requirement": "Cite web sources only by listing their IDs in search_ids; never write web:N "
                                         "or {{web:...}} in the reply text, the app shows source links itself."})


_CITATION_GROUP = re.compile(r"\s*\((?:[^()]*?)(?<![A-Za-z])web:\d+(?:\s*,\s*web:\d+)*\)")
_CITATION_TOKEN = re.compile(r"\{\{\s*web:\d+\s*\}\}")
_CITATION_BARE = re.compile(r"\s*(?<![A-Za-z])web:\d+")


def strip_internal_references(text: str) -> str:
    """ลบเครื่องหมายอ้างอิงแหล่งเว็บแบบภายในออกจากข้อความผู้ใช้ (รูปแบบการแสดงผล ไม่ใช่การตีความ)

    ผู้ใช้เห็นลิงก์แหล่งที่มาจาก search_ids แยกต่างหากอยู่แล้ว การปฏิเสธคำตอบเพราะเครื่องหมายนี้ทำให้ทั้ง turn ล้ม
    """
    text = _CITATION_GROUP.sub("", text or "")
    text = _CITATION_TOKEN.sub(" ", text)
    text = _CITATION_BARE.sub("", text)
    return re.sub(r"[ \t]{2,}", " ", text).strip()


def reject_gendered_speech(output: SkillAnswer, *texts: str) -> None:
    """persona กำหนดผู้พูดไม่ระบุเพศ ตรวจก่อนถึง reviewer เพื่อให้รอบสำรองของขั้นเขียนแก้ได้ทันที"""
    for text in (output.answer, *output.suggested_replies, *texts):
        if _GENDERED.search(text or ""):
            raise PydanticCustomError("answer_gendered_speech", "User-facing text uses a gendered ending or pronoun",
                {"provider_requirement": "Write ungendered Thai: never end sentences with ครับ, คับ, ค่ะ or คะ and never "
                                         "use ดิฉัน; show courtesy through wording instead."})
    reject_foreign_script(output, *texts)


def reject_item_tokens(output: SkillAnswer) -> None:
    """skill ที่ไม่มีผู้สมัครจากคลังห้ามมี token สินค้า เพราะไม่มีสินค้าให้แปลง token จะหลุดถึงผู้ใช้แบบดิบ"""
    if any(ITEM_TOKEN in text for text in (output.answer, *output.suggested_replies)):
        raise PydanticCustomError("answer_item_token_without_catalog",
                                  "This answer skill has no catalog items, so it cannot use item tokens")
