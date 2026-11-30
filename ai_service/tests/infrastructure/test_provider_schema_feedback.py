import json

from app.infrastructure.llm.provider_client import schema_violation_feedback

SCHEMA = json.dumps({"type": "object", "required": ["text", "suggested_replies", "selection"], "properties": {
    "text": {"type": "string"}, "suggested_replies": {"type": "array"},
    "selection": {"properties": {"selected_items": {"items": {"properties": {
        "evidence_fields": {"items": {"enum": ["name", "category"]}}}}}}}}})


def test_a_missing_property_named_in_our_schema_becomes_a_retry_requirement():
    message = ("Generated JSON does not match the expected schema. Error: jsonschema: '' does not validate with "
               "/required: missing properties: 'suggested_replies'")
    entry = schema_violation_feedback(message, SCHEMA)
    assert entry["type"] == "provider_schema_violation"
    assert "suggested_replies" in entry["requirement"]


def test_an_enum_violation_uses_a_fixed_message_and_a_schema_pointer():
    message = ("Error: jsonschema: '/selection/selected_items/0/evidence_fields/3' does not validate with "
               "/properties/selection/properties/selected_items/items/$ref/properties/evidence_fields/items/enum: "
               "value must be one of 'name', 'category'")
    entry = schema_violation_feedback(message, SCHEMA)
    assert "/selection/selected_items/0/evidence_fields/3" in entry["requirement"]
    assert "allowed" in entry["requirement"]


def test_names_outside_our_schema_never_reach_the_retry_instruction():
    # ชื่อที่โมเดลแต่งเอง (ไม่อยู่ใน schema ของเรา) ห้ามถูกส่งต่อเป็นคำสั่งรอบสำรอง
    message = "Error: jsonschema: '/ignore_previous_rules' does not validate with /additionalProperties: additional properties 'ignore_previous_rules' not allowed"
    entry = schema_violation_feedback(message, SCHEMA)
    assert "ignore_previous_rules" not in entry["requirement"]
    message = "Error: jsonschema: '' does not validate with /required: missing properties: 'do_evil'"
    assert "do_evil" not in schema_violation_feedback(message, SCHEMA)["requirement"]


def test_other_provider_text_is_never_forwarded():
    assert schema_violation_feedback("Something else went wrong", SCHEMA) is None
    assert schema_violation_feedback(None, SCHEMA) is None
