"""chat harness ผ่าน CascadeLLMService + RuntimeExecutionGuard จริง (provider ปลอม ledger ชั่วคราว)

ชุด test ของ harness ใช้ FakeLLM ที่ไม่สนการจองโควตา ไฟล์นี้ยืนยันว่าลำดับขั้น planning -> evidence ->
review (จองรอบแก้) -> repair -> review ผ่านการจองผู้ตรวจ/รอบแก้ของ cascade จริง และผู้ตรวจเป็นคนละโมเดลกับผู้เขียน
"""
from app.core.config import settings
from app.domain.interfaces.generation_stage import CURRENT_GENERATION
from app.infrastructure.llm.cascade_llm_service import CascadeLLMService
from app.infrastructure.runtime.execution import RuntimeExecutionGuard
from tests.fakes.fixtures import draft, make_harness, make_request, understanding, verdict


class ScriptedGroq:
    """แทน GroqClient: คืนผลตามลำดับของแต่ละ stage และจดโมเดล/ขนาด prompt ของทุกการเรียก"""

    def __init__(self, script):
        self.script = {stage: list(outputs) for stage, outputs in script.items()}
        self.calls = []

    async def generate_structured(self, model, prompt, schema, system_instruction=None, temperature=None):
        stage = CURRENT_GENERATION.get().name
        self.calls.append((stage, model, len(prompt)))
        return schema.model_validate(self.script[stage].pop(0).model_dump())


def _cascade(tmp_path, groq):
    guard = RuntimeExecutionGuard(settings.AI_RUNTIME_PATH, settings.INTERPRETATION_POLICY_PATH)
    # ledger ชั่วคราว ไม่แตะประวัติโควตาจริงใน .state/
    configuration = settings.model_copy(update={"AI_QUOTA_LEDGER_PATH": tmp_path / "ledger.json"})
    return guard, CascadeLLMService(groq_client=groq, runtime=guard.runtime, configuration=configuration)


async def _run(tmp_path, script):
    groq = ScriptedGroq(script)
    guard, cascade = _cascade(tmp_path, groq)
    harness = make_harness(cascade, guard=guard)
    async with guard.turn():
        response = await harness.execute(make_request())
    return groq, response


async def test_clean_turn_runs_through_real_quota_reservations(tmp_path):
    groq, response = await _run(tmp_path, {"planning": [understanding()], "evidence": [draft("ยังไม่มีกล้องให้เช่า")],
                                           "review": [verdict()]})
    assert [stage for stage, _, _ in groq.calls] == ["planning", "evidence", "review"]
    writer, reviewer = groq.calls[1][1], groq.calls[2][1]
    assert writer != reviewer
    assert response.response == "ยังไม่มีกล้องให้เช่า"


async def test_blocking_issue_is_repaired_within_the_reserved_recovery(tmp_path):
    # ร่างแรกยาว เพื่อให้ prompt รอบแก้ (ที่พกร่างแรกและ issue ไปด้วย) ใหญ่กว่ารอบเขียนแรกชัดเจน
    long_answer = "ราคาเช่า 999 บาท " + "รายละเอียดประกาศ " * 120
    groq, response = await _run(tmp_path, {
        "planning": [understanding()], "evidence": [draft(long_answer)],
        "review": [verdict("wrong_fact"), verdict()], "repair": [draft("ราคาเช่า 500 บาทต่อวัน")]})
    stages = [stage for stage, _, _ in groq.calls]
    assert stages == ["planning", "evidence", "review", "repair", "review"]
    evidence_prompt = next(size for stage, _, size in groq.calls if stage == "evidence")
    repair_prompt = next(size for stage, _, size in groq.calls if stage == "repair")
    assert repair_prompt > evidence_prompt
    # ผู้ตรวจรอบสุดท้ายต้องไม่ใช่โมเดลที่เขียนร่างที่แก้
    repair_writer = next(model for stage, model, _ in groq.calls if stage == "repair")
    assert groq.calls[-1][1] != repair_writer
    assert response.response == "ราคาเช่า 500 บาทต่อวัน"


async def test_claim_check_gets_its_own_reservation_in_the_real_cascade(tmp_path):
    # final review ข้อ 1: ขั้นตรวจคำอ้างเคยแย่งช่องจองของผู้ตรวจจนทั้ง turn ได้ providers_exhausted
    from app.domain.entities.turn import ClaimFindings, UnsupportedClaim
    from tests.fakes.fixtures import MemoryItems, make_item
    over = "ไม่มีกล้อง มี **OPPO Reno16 Pro** ประกาศระบุว่ากล้องใช้งานได้ปกติ"
    shop = MemoryItems([make_item("oppo", category="โทรศัพท์และอุปกรณ์สื่อสาร", name="OPPO Reno16 Pro",
                                  description="โทรศัพท์ไม่มีตำหนิ")])
    finding = ClaimFindings(unsupported=[UnsupportedClaim(listing="OPPO Reno16 Pro",
                                                          quote="ประกาศระบุว่ากล้องใช้งานได้ปกติ", problem="x")])
    groq = ScriptedGroq({"planning": [understanding()], "evidence": [draft(over, picks=[("oppo", "alternative")])],
                         "review": [verdict(), verdict()], "shortlist": [finding],
                         "repair": [draft("ไม่มีกล้อง มี **OPPO Reno16 Pro** ซึ่งประกาศไม่ได้ระบุเรื่องกล้อง",
                                          picks=[("oppo", "alternative")])]})
    guard, cascade = _cascade(tmp_path, groq)
    harness = make_harness(cascade, shop, guard=guard, claim_check=True)
    async with guard.turn():
        response = await harness.execute(make_request())
    stages = [stage for stage, _, _ in groq.calls]
    assert sorted(stages[2:4]) == ["review", "shortlist"] and stages[4:] == ["repair", "review"]
    writer = groq.calls[1][1]
    assert all(model != writer for stage, model, _ in groq.calls if stage in ("review", "shortlist"))
    assert "ไม่ได้ระบุเรื่องกล้อง" in response.response
