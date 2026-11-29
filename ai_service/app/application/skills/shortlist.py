"""Shortlist: let a cheap model narrow too many catalog candidates down to the ones that fit the need."""
from dataclasses import asdict, dataclass
from typing import Literal

from pydantic import BaseModel, create_model
from pydantic_core import PydanticCustomError

from app.application.skills.base import LLMSkill
from app.domain.entities.candidate import CandidateRecord
from app.domain.entities.understanding import Understanding


class ShortlistReason(BaseModel):
    item_id: str
    reason: str


class Shortlist(BaseModel):
    item_ids: list[str]
    # เหตุผลสั้นต่อรหัสที่เลือก ใช้ตรวจย้อนหลังเท่านั้น ไม่ส่งถึงผู้ใช้
    # ใช้ list ของ object แทน dict เพราะ strict native output ของ provider ไม่รับ object ที่ key เปิด
    reasons: list[ShortlistReason]


@dataclass(frozen=True)
class ShortlistInput:
    understanding: Understanding
    records: list[CandidateRecord]
    limit: int

    def __post_init__(self):
        # คำขอที่ไม่มีทางตอบถูก (ไม่มีผู้สมัครหรือเพดานเป็นศูนย์) ต้องหยุดก่อนเสียการเรียกโมเดล
        if self.limit < 1:
            raise ValueError("shortlist limit must be at least 1")
        if not self.records:
            raise ValueError("shortlist needs at least one candidate record")


class ShortlistSkill(LLMSkill[ShortlistInput, Shortlist]):
    skill_id = "shortlist"
    stage = "shortlist"
    output_schema = Shortlist

    def payload(self, inputs: ShortlistInput) -> dict:
        understanding = inputs.understanding
        # ส่งเฉพาะสิ่งที่ใช้คัด: ความต้องการ เงื่อนไข และ record ย่อ ไม่ส่งบทสนทนาทั้งชุดเพื่อให้ขั้นนี้ถูกและเร็ว
        return {
            "understanding": understanding.model_dump(
                include={"restated_need", "goals", "known_facts", "constraints", "categories", "budget"}),
            "limit": inputs.limit,
            "candidates": [asdict(record) for record in inputs.records],
        }

    def schema_for(self, inputs: ShortlistInput) -> type[Shortlist]:
        # ผูกรหัสเป็น enum ของผู้สมัครจริง ให้ provider decoding ตัดรหัสที่แต่งขึ้นตั้งแต่ต้น
        ids = Literal[tuple(dict.fromkeys(record.id for record in inputs.records))]
        reason = create_model("BoundShortlistReason", __base__=ShortlistReason, item_id=(ids, ...))
        return create_model("BoundShortlist", __base__=Shortlist, item_ids=(list[ids], ...),
                            reasons=(list[reason], ...))

    def validate(self, output: Shortlist, inputs: ShortlistInput) -> None:
        known = {record.id for record in inputs.records}
        # ตรวจซ้ำแม้ schema ผูก enum แล้ว เผื่อ adapter ที่ไม่ได้ใช้ schema ที่ส่งไป
        if not set(output.item_ids) <= known:
            raise PydanticCustomError("shortlist_unknown_item", "Shortlist contains an unknown item ID")
        if len(set(output.item_ids)) != len(output.item_ids):
            raise PydanticCustomError("shortlist_duplicate_item", "Shortlist repeats an item ID")
        if not output.item_ids:
            raise PydanticCustomError("shortlist_empty", "Shortlist must keep at least one item")
        if len(output.item_ids) > inputs.limit:
            raise PydanticCustomError("shortlist_limit_exceeded", "Shortlist exceeds the requested limit")
        if not {reason.item_id for reason in output.reasons} <= set(output.item_ids):
            # เหตุผลต้องผูกกับรายการที่เลือกจริง ไม่ใช่รายการที่ถูกตัดทิ้ง
            raise PydanticCustomError("shortlist_reason_for_unselected_item",
                                      "Shortlist reason refers to an item that was not selected")
