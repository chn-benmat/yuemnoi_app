"""Resolve explicit catalog evidence tokens such as {{item:ID:field}} into authoritative values."""
from pydantic_core import PydanticCustomError

from app.application.services.catalog_guidance import presented_record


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
            raise PydanticCustomError("plan_unknown_catalog_text_reference", "Unknown catalog text reference")
        if "item:" in remainder:
            raise PydanticCustomError("plan_malformed_catalog_text_reference", "Malformed catalog text reference")
        value = records[item_id][field]
        if not isinstance(value, (str, int, float)):
            raise PydanticCustomError("plan_catalog_text_reference_must_name_a_scalar_field", "Catalog text reference must name a scalar field")
        if referenced_ids is not None:
            referenced_ids.add(item_id)
        output.extend([str(value), remainder])
    return "".join(output)
