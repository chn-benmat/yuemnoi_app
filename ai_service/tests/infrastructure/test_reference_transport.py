import json

from app.infrastructure.llm.reference_transport import decode_references, encode_references


def test_aliases_rewrite_schema_enum_values_but_never_property_names():
    # รหัสแหล่งที่มา "context" ซ้ำกับชื่อ property ของ schema รีวิว เคยถูกแทนใน required จน Groq ตอบ 400
    prompt = json.dumps({"facts": [{"source_message_ids": ["context", "message:abcdef0123456789"]}]})
    schema = {"type": "object", "required": ["context", "ids"],
              "properties": {"context": {"type": "string"},
                             "ids": {"type": "array", "items": {"enum": ["context", "message:abcdef0123456789"]}}}}
    _, encoded, aliases = encode_references(prompt, schema)
    assert encoded["required"] == ["context", "ids"]
    assert set(encoded["properties"]) == {"context", "ids"}
    handles = encoded["properties"]["ids"]["items"]["enum"]
    assert handles != ["context", "message:abcdef0123456789"]
    assert decode_references(handles, aliases) == ["context", "message:abcdef0123456789"]
