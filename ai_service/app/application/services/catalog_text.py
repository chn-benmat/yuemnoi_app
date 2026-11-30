"""Resolve explicit catalog evidence tokens such as {{item:ID:field}} into authoritative values."""
import re

from pydantic_core import PydanticCustomError

from app.application.services.catalog_guidance import presented_record

# บอกโมเดลรอบสำรองว่าต้องแก้ token อย่างไร โดยไม่ส่งค่าที่ผิดกลับไป
_TOKEN_RULE = {"provider_requirement": "Use {{item:ID:FIELD}} only with supplied catalog ids and text or number fields such as name, description, price_display, rates_display, unit_display, status_display, damage_fee_display, late_return_fee_display or damage_terms; never rates, image_urls or other list/object fields."}


def render_catalog_text(text, items, referenced_ids=None, presentation=None):
    """Resolve explicit evidence tokens; never interpret user intent or repair model names."""
    records = {item.id: presented_record(item, presentation) for item in items}
    parts = text.split("{{item:")
    if "item:" in parts[0]:
        raise PydanticCustomError("plan_malformed_catalog_text_reference", "Malformed catalog text reference")
    output = [parts[0]]
    for part in parts[1:]:
        token, separator, remainder = part.partition("}}")
        item_id, colon, field = token.rpartition(":")
        if not separator or not colon or item_id not in records or field not in records[item_id]:
            raise PydanticCustomError("plan_unknown_catalog_text_reference", "Unknown catalog text reference", _TOKEN_RULE)
        if "item:" in remainder:
            raise PydanticCustomError("plan_malformed_catalog_text_reference", "Malformed catalog text reference")
        value = records[item_id][field]
        if not isinstance(value, (str, int, float)):
            raise PydanticCustomError("plan_catalog_text_reference_must_name_a_scalar_field", "Catalog text reference must name a scalar field", _TOKEN_RULE)
        if referenced_ids is not None:
            referenced_ids.add(item_id)
        if field == "name" and str(value).strip():
            # โมเดลบางครั้งพิมพ์ชื่อจริงซ้ำติดกับ token ชื่อ ("{{item:i1:name}} ชื่อ") ผู้ใช้จึงเห็นชื่อสองครั้ง
            # ตัดเฉพาะชื่อที่ตรงตัวและอยู่ติดกัน (คั่นด้วยช่องว่าง/ตัวหนาเท่านั้น) ไม่แตะข้อความอื่น
            output[-1] = _drop_adjacent_name(output[-1], str(value), before=True)
            remainder = _drop_adjacent_name(remainder, str(value), before=False)
        output.extend([str(value), remainder])
    return "".join(output)


def _drop_adjacent_name(text: str, name: str, *, before: bool) -> str:
    """ตัดชื่อสินค้าที่ซ้ำติด token: before=True ตัดท้ายข้อความก่อน token, False ตัดต้นข้อความหลัง token"""
    escaped = re.escape(name)
    if before:
        return re.sub(rf"{escaped}[ \t]*(\*\*)?[ \t]*$", lambda m: m.group(1) or "", text, count=1)
    return re.sub(rf"^(\*\*)?[ \t]*{escaped}(?![^\s.,;:!?)\]*])", lambda m: m.group(1) or "", text, count=1)
