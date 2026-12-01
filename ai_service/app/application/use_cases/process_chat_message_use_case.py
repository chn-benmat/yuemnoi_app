import asyncio
import json
from typing import AsyncGenerator

from app.application.dtos.chat_dto import ChatRequestDTO, ChatResponseDTO
from app.domain.interfaces.execution_guard import ExecutionGuard
from app.domain.interfaces.generation_stage import Stage, generation_progress

_GENERATION_STATUS_MESSAGES = {
    "planning": "กำลังวิเคราะห์คำถาม",
    "evidence": "กำลังสร้างคำตอบ",
    "review": "กำลังตรวจคำตอบ",
    "repair": "กำลังปรับคำตอบ",
}


class ProcessChatMessageUseCase:
    """ผลที่ผ่านการตรวจหนึ่งชุด ส่งออกได้ทั้ง JSON และ SSE (event เดิมของ client)"""

    def __init__(self, harness, stream_heartbeat_seconds: float, stream_chunk_characters: int,
                 execution_guard: ExecutionGuard | None = None):
        self._harness = harness
        self._heartbeat = stream_heartbeat_seconds
        self._chunk_size = stream_chunk_characters
        self._execution_guard = execution_guard

    async def execute(self, request: ChatRequestDTO) -> ChatResponseDTO:
        if self._execution_guard is not None:
            async with self._execution_guard.turn():
                return await self._harness.execute(request)
        return await self._harness.execute(request)

    @staticmethod
    def _event(name: str, payload: dict) -> str:
        return f"event: {name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"

    async def execute_stream(self, request: ChatRequestDTO) -> AsyncGenerator[str, None]:
        yield self._event("status", {"step": "preparing", "message": "กำลังเตรียมข้อมูล"})
        progress: asyncio.Queue[Stage | None] = asyncio.Queue()

        async def generate_with_progress():
            try:
                with generation_progress(progress.put_nowait):
                    return await self.execute(request)
            finally:
                # จบคิวหลังสถานะทั้งหมด ทั้งกรณีสำเร็จ ล้มเหลว และถูกยกเลิก
                progress.put_nowait(None)

        task = asyncio.create_task(generate_with_progress())
        last_step = None
        try:
            while True:
                try:
                    stage = await asyncio.wait_for(progress.get(), timeout=self._heartbeat)
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                if stage is None:
                    break
                if stage == last_step or stage not in _GENERATION_STATUS_MESSAGES:
                    continue
                last_step = stage
                yield self._event("status", {"step": stage, "message": _GENERATION_STATUS_MESSAGES[stage]})
            result = await task
            payload = result.model_dump(mode="json")
            # ชื่อและ event เดิมเป็นการฉายจากผลที่ตรวจแล้วชุดเดียวกัน
            payload.update(answer=result.response, recommended_items=payload["items"])
            # ส่งคำตอบครบที่ตรวจแล้วก่อนแบ่งตัวอักษร เพื่อวัดเวลารอคำตอบแยกจากการแสดงผล
            yield self._event("ready", payload)
            yield self._event("metadata", {
                "mode": "clarification" if result.questions else "recommendation",
                "recommended_items": payload["items"], "questions": payload["questions"],
                "references": payload["references"],
                "request_scope": result.request_scope,
                "information_sufficient": result.information_sufficient,
                "next_action": result.next_action,
                "response_flow": result.response_flow,
                "response_kind": result.response_kind,
            })
            for start in range(0, len(result.response), self._chunk_size):
                yield self._event("delta", {"text": result.response[start:start + self._chunk_size]})
            yield self._event("done", payload)
            yield "data: [DONE]\n\n"
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
