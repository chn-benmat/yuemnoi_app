from types import SimpleNamespace

import pytest
from pydantic_core import PydanticCustomError

from app.application.use_cases.plan_chat_turn_use_case import PlanChatTurnUseCase


def _plan(message):
    understanding = SimpleNamespace(known_facts=[], user_constraints=[])
    return SimpleNamespace(understanding=understanding, message=message)


@pytest.mark.parametrize("message", ["[]", "{}", " - "])
def test_a_visible_message_without_letters_is_rejected(message):
    # เคยหลุด "[]" ไปเป็นข้อความเหนือแบบสอบถาม ต้องถูกปฏิเสธในขั้นตรวจแผน ให้ผู้ให้บริการสำรองสร้างใหม่
    with pytest.raises(PydanticCustomError, match="Visible message requires meaningful text"):
        PlanChatTurnUseCase._validate_plan(SimpleNamespace(), _plan(message), set(), SimpleNamespace(), None, None)
