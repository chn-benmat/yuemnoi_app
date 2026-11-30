import math
from types import SimpleNamespace

from app.core.exceptions import LLMProviderException
from app.infrastructure.llm.cascade_llm_service import CascadeLLMService


def _service():
    return SimpleNamespace(_model_open_until={}, _auth_blocked=set(), runtime=SimpleNamespace(circuit_open_seconds=30))


def _error(status, code="provider_http_error"):
    return LLMProviderException("groq", "m", "x", status, error_code=code)


def test_a_bad_request_does_not_block_the_model_for_other_chats():
    # 400 คือคำขอนี้ผิด (เช่น schema เสีย) ไม่ใช่โมเดลล่ม เคยปิดโมเดลถาวรจนทุกแชตต่อมาได้ review_unavailable
    service = _service()
    CascadeLLMService._failure(service, "groq", "m", _error(400))
    assert service._model_open_until == {}


def test_a_missing_model_is_still_blocked_and_outages_cool_down():
    service = _service()
    CascadeLLMService._failure(service, "groq", "gone", _error(404))
    assert service._model_open_until[("groq", "gone")] == math.inf
    CascadeLLMService._failure(service, "groq", "busy", _error(503))
    assert service._model_open_until[("groq", "busy")] != math.inf
