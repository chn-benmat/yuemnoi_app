from pydantic import BaseModel

from app.domain.interfaces.generation_stage import CURRENT_GENERATION, Provenance


class FakeLLM:
    """LLM ปลอมสำหรับ test offline: คืนคำตอบตามลำดับที่กำหนดและจดทุกการเรียก

    ตรวจคำตอบกับ schema ที่ได้รับเหมือน provider decoding จริง เพื่อให้ validator ของ skill ถูกเรียกจริง
    """

    def __init__(self, responses: list[BaseModel | Exception], model: str = "fake-a"):
        self.responses = list(responses)
        self.model = model
        self.calls: list[dict] = []

    async def generate_structured(self, prompt, schema, system_instruction=None, temperature=None):
        capture = CURRENT_GENERATION.get()
        stage = capture.name if capture is not None else None
        recovery = capture.recovery_request if capture is not None else None
        self.calls.append({"stage": stage, "prompt": prompt, "system_instruction": system_instruction,
                           "recovery_prompt": recovery.prompt if recovery is not None else None})
        if not self.responses:
            raise AssertionError("FakeLLM ไม่มีคำตอบเหลือสำหรับการเรียกนี้")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        if capture is not None:
            # review ต้องเป็นโมเดลคนละตัวกับผู้เขียน จึงจำลองชื่อโมเดลแยกให้ตรวจได้
            capture.provenance = Provenance("fake", "fake-b" if stage in ("review", "shortlist") else self.model)
        return schema.model_validate(response.model_dump())
