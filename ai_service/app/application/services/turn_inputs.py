"""Conversation views, source IDs and answered values shared by the planner and the skill pipeline."""
from dataclasses import dataclass

from app.application.services.conversation_context import ContextLimits, conversation_context, message_source_id
from app.application.services.recovery_evidence import request_evidence

# รหัสแหล่งที่มาของคำตอบแบบสอบถามทั้งชุด ใช้รหัสเดียวกับ planner เดิมเพื่อให้ข้อเท็จจริงอ้างได้แบบเดียวกัน
ANSWERS_SOURCE_ID = "answers"
# รหัสแหล่งที่มาของบริบทจาก client (SessionContext) ตรงกับ id ที่ client_context ติดไว้ใน prompt
CONTEXT_SOURCE_ID = "context"


@dataclass(frozen=True)
class TurnInputs:
    conversation: dict
    request_view: dict
    current_message_id: str
    source_ids: frozenset[str]


def turn_inputs(request, limits: ContextLimits) -> TurnInputs:
    conversation = conversation_context(request.history, limits, include_source_ids=True)
    request_view = request_evidence(request, limits)
    for message, view in zip(conversation['messages'], request_view['history']):
        # Keep the original source IDs and actual selected answer text;
        # completed, unchosen UI controls need no further interpretation.
        message['content'] = view['content']
    current_id = message_source_id('user', request.effective_message)
    sources = {identifier for m in conversation['messages'] for identifier in (m['id'], m['source_id'])} | {current_id}
    if request.questionnaire_answers:
        sources.add(ANSWERS_SOURCE_ID)
    return TurnInputs(conversation, request_view, current_id, frozenset(sources))


def answered_values(request) -> list[dict]:
    # จับคู่ด้วย ID เท่านั้น ให้โมเดลอ่าน label/value จริงแทนการเดาจากข้อความ
    values = []
    if request.context:
        by_id = {question.id: question for question in request.context.questions}
        for answer in request.questionnaire_answers:
            question = by_id[answer.question_id]
            choice = next((choice for choice in question.choices if choice.id == answer.option_id), None)
            values.append({'question_id': question.id, 'dimension': question.dimension,
                           'label': choice.label if choice else answer.text,
                           'value': choice.action_value if choice else answer.text, 'source_id': ANSWERS_SOURCE_ID})
    return values


def client_context(request, request_view: dict) -> dict | None:
    # บริบทจาก client เป็นข้อมูลที่ผู้ใช้ส่งมา ไม่ใช่หลักฐานราคา/สต็อก จึงติดรหัสแยกไว้ให้อ้างได้ชัด
    return {"id": CONTEXT_SOURCE_ID, "data": request_view['context']} if request.context else None
