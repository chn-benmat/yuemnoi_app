"""ตัวรันประเมินจริงต้องคุมค่าใช้จ่ายได้โดยไม่เรียก API ใน unit test (ใช้ fake ทั้งหมด)"""
import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

from app.application.dtos.chat_dto import ChatResponseDTO
from app.domain.entities.chat_result import SessionContext
from app.domain.entities.clarification import ChoiceOption, QuestionStep
from app.domain.interfaces.chat_diagnostics import current_diagnostic_trace_id
from app.infrastructure.llm.telemetry import usage_by_model
from app.infrastructure.runtime.execution import TURN_TRACE_ID
from app.infrastructure.runtime.schema import RuntimeDocument
from evaluation import run_eval
from evaluation.run_eval import (MissingPriceError, RunRefused, RuntimeFacts, SearchCounter, TokenBudget,
                                 GuardedPipeline, estimate_cost, run_live)
from evaluation.schema import load_cases

SERVICE_ROOT = Path(__file__).resolve().parents[2]
CASES_DIR = SERVICE_ROOT / "evaluation" / "cases"
RUNTIME_PATH = SERVICE_ROOT / "config" / "ai_runtime.json"
PRICES = {"model-a": {"input": 0.10, "output": 0.50}, "model-b": {"input": 0.20, "output": 0.30}}
# 6 logical calls x (1 + 1 failover) เหมือน runtime จริง
FACTS = RuntimeFacts(PRICES, ["model-a", "model-b"], 12, "advanced")


def _no_network(*_args, **_kwargs):
    raise AssertionError("network client must not be constructed without --confirm")


@pytest.fixture
def offline(monkeypatch, tmp_path):
    """ทุกทางที่สร้าง client จริงถูกแทนด้วยตัวที่ raise เพื่อพิสูจน์ว่าไม่มีการสร้าง"""
    monkeypatch.setattr(run_eval, "build_live_pipelines", _no_network)
    from app.infrastructure.llm import groq_client
    from app.infrastructure.search import tavily_client
    monkeypatch.setattr(groq_client.GroqClient, "__init__", _no_network)
    monkeypatch.setattr(tavily_client.TavilyClient, "__init__", _no_network)
    monkeypatch.setattr(run_eval, "runtime_facts", lambda: FACTS)
    return tmp_path


def test_runner_without_confirm_makes_no_calls(offline, capsys):
    code = run_eval.main(["--pipeline", "both", "--cases", "30", "--max-tokens", "100000"], output_dir=offline)
    assert code == 0
    out = capsys.readouterr().out
    assert "--confirm" in out and "USD" in out
    # หนึ่ง turn เลวร้ายสุด 12 x 6000 = 72000 tokens; เพดานจริง = 100000 + 72000
    assert "72000 tokens = 0.0360 USD" in out
    assert "172000 tokens = 0.0860 USD" in out
    # Tavily ต้องบอกชัดว่าไม่อยู่ในค่าประมาณ และเลวร้ายสุด 60 search x 2 credit
    assert "Tavily: ไม่รวมในค่าประมาณ USD" in out and "60 search x 2 credit" in out and "= 120 credit" in out
    # ไม่มี --confirm จึงไม่เขียนไฟล์ผลด้วย
    assert list(offline.iterdir()) == []


def test_runner_rejects_more_than_60_turns(offline, capsys):
    # both x 31 = 62 live turns เกินเพดาน ต้องปฏิเสธแม้มี --confirm และไม่สร้าง client
    code = run_eval.main(["--pipeline", "both", "--cases", "31", "--max-tokens", "100000", "--confirm"],
                         output_dir=offline)
    assert code == 2
    assert "60" in capsys.readouterr().err


def test_check_turn_limit_allows_exactly_60():
    run_eval.check_turn_limit(30, 2)
    with pytest.raises(RunRefused):
        run_eval.check_turn_limit(61, 1)


def test_estimate_cost_uses_configured_prices():
    # 2 เคส x 1 pipeline x 5 calls x 6000 tokens = 60000 tokens คิดที่อัตราแพงสุด 0.50 USD/ล้าน
    assert estimate_cost(2, 1, prices=PRICES, models=["model-a", "model-b"]) == pytest.approx(0.03)
    assert estimate_cost(2, 1, prices=PRICES, models=["model-b"]) == pytest.approx(0.018)
    assert estimate_cost(1, 2, calls_per_turn=1, tokens_per_call=1_000_000, prices=PRICES,
                         models=["model-a"]) == pytest.approx(1.0)


def test_estimate_cost_refuses_missing_or_null_price():
    with pytest.raises(MissingPriceError):
        estimate_cost(1, 1, prices=PRICES, models=["model-c"])
    with pytest.raises(MissingPriceError):
        estimate_cost(1, 1, prices={"model-a": {"input": None, "output": 0.5}}, models=["model-a"])


def test_runner_refuses_when_price_missing(offline, monkeypatch, capsys):
    monkeypatch.setattr(run_eval, "runtime_facts",
                        lambda: RuntimeFacts({"model-a": {"input": None, "output": None}}, ["model-a"], 12, "advanced"))
    code = run_eval.main(["--pipeline", "skills", "--cases", "1", "--max-tokens", "1000", "--confirm"],
                         output_dir=offline)
    assert code == 2
    assert "model-a" in capsys.readouterr().err


def test_token_budget_counts_all_models():
    budget = TokenBudget(1000, prices=PRICES)
    budget.add({"model-a": {"input": 300, "output": 100}})
    assert not budget.exhausted and budget.used == 400
    budget.add({"model-b": {"input": 500, "output": 100}})
    assert budget.exhausted and budget.used == 1000
    assert budget.cost == pytest.approx((300 * 0.10 + 100 * 0.50 + 500 * 0.20 + 100 * 0.30) / 1_000_000)


def test_token_budget_rejects_unpriced_model():
    budget = TokenBudget(1000, prices=PRICES)
    with pytest.raises(MissingPriceError):
        budget.add({"unknown": {"input": 1, "output": 1}})
    # token ของโมเดลที่ไม่มีราคายังต้องนับ เพราะใช้ไปแล้วจริง
    assert budget.used == 2


def test_usage_by_model_filters_trace_and_sums():
    rows = [
        {"trace_id": "t1", "model": "model-a", "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}},
        {"trace_id": "t1", "model": "model-a", "usage": {"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3}},
        {"trace_id": "t1", "model": "model-b", "usage": {}},
        {"trace_id": "t1", "model": "model-b", "status": "providers_busy"},
        {"trace_id": "t2", "model": "model-a", "usage": {"prompt_tokens": 99, "completion_tokens": 99}},
        {"trace_id": "t1", "usage": {"total_tokens": 7}},
    ]
    assert usage_by_model(rows, "t1") == {"model-a": {"input": 11, "output": 7}, "unknown": {"input": 0, "output": 7}}


# --- fake pipeline ที่จำลอง guard + telemetry ของจริง ---

class FakeGuard:
    def __init__(self):
        self.turns = 0

    @asynccontextmanager
    async def turn(self):
        # guard จริงตั้ง TURN_TRACE_ID จาก diagnostic scope; fake ทำแบบเดียวกัน
        self.turns += 1
        token = TURN_TRACE_ID.set(current_diagnostic_trace_id())
        try:
            yield
        finally:
            TURN_TRACE_ID.reset(token)


def _response(kind="clarification"):
    question = QuestionStep(id="q1", title="ใช้งานแบบไหน", choices=[ChoiceOption(id="a", label="ถ่ายรูป"),
                                                                     ChoiceOption(id="b", label="ถ่ายวิดีโอ")])
    return ChatResponseDTO(response="อยากทราบการใช้งานก่อนครับ", response_kind=kind, questions=[question],
                           context=SessionContext(session_id="s", user_goal="หากล้องสำหรับงานแต่ง"))


class FakeUseCase:
    def __init__(self, telemetry, tokens_per_turn, model="model-a", fail=False):
        self.telemetry, self.tokens, self.model, self.fail, self.calls = telemetry, tokens_per_turn, model, fail, 0

    async def execute(self, request):
        self.calls += 1
        self.telemetry.append({"trace_id": TURN_TRACE_ID.get(), "model": self.model,
                               "usage": {"prompt_tokens": self.tokens - 100, "completion_tokens": 100}})
        if self.fail:
            from app.core.exceptions import AllLLMProvidersExhaustedException
            raise AllLLMProvidersExhaustedException(code="deadline_exceeded")
        return _response()


@pytest.fixture
def fake_telemetry():
    return []


def _pipelines(telemetry, tokens_per_turn, names=("monolith", "skills"), **kwargs):
    guard = FakeGuard()
    use_cases = {name: FakeUseCase(telemetry, tokens_per_turn, **kwargs) for name in names}
    return {name: GuardedPipeline(use_cases[name], guard, telemetry) for name in names}, use_cases, guard


def test_guarded_pipeline_reads_usage_of_its_own_turn(fake_telemetry):
    fake_telemetry.append({"trace_id": "older", "model": "model-a", "usage": {"prompt_tokens": 500}})
    pipelines, _, guard = _pipelines(fake_telemetry, 1000, names=("skills",))
    outcome = asyncio.run(pipelines["skills"].run_turn(load_cases(CASES_DIR)[0].to_chat_request()))
    assert guard.turns == 1
    assert outcome.usage == {"model-a": {"input": 900, "output": 100}}
    assert outcome.response.response_kind == "clarification" and outcome.error is None


def test_runner_stops_at_token_budget(fake_telemetry):
    cases = load_cases(CASES_DIR)[:5]
    pipelines, use_cases, _ = _pipelines(fake_telemetry, 1000)
    budget = TokenBudget(2500, prices=PRICES)
    result = asyncio.run(run_live(cases, pipelines, budget))
    # turn ที่ 3 ทำให้ยอดรวม 3000 >= 2500 จึงหยุดทันที ไม่เริ่ม turn ที่ 4
    assert sum(u.calls for u in use_cases.values()) == 3
    assert result.stopped_reason and "token" in result.stopped_reason
    assert len(result.rows) == 2
    assert set(result.rows[0].outcomes) == {"monolith", "skills"}
    assert set(result.rows[1].outcomes) == {"monolith"}
    assert budget.used == 3000


def test_runner_stops_on_unpriced_model(fake_telemetry):
    cases = load_cases(CASES_DIR)[:3]
    pipelines, use_cases, _ = _pipelines(fake_telemetry, 10, names=("skills",), model="unpriced")
    result = asyncio.run(run_live(cases, pipelines, TokenBudget(10_000, prices=PRICES)))
    assert use_cases["skills"].calls == 1
    assert "unpriced" in result.stopped_reason


def test_runner_records_turn_errors_and_still_counts_tokens(fake_telemetry):
    cases = load_cases(CASES_DIR)[:2]
    pipelines, _, _ = _pipelines(fake_telemetry, 100, names=("monolith",), fail=True)
    budget = TokenBudget(10_000, prices=PRICES)
    result = asyncio.run(run_live(cases, pipelines, budget))
    assert result.stopped_reason is None and budget.used == 200
    assert all(row.outcomes["monolith"].error == "deadline_exceeded" for row in result.rows)


def test_report_writes_table_with_partial_results(fake_telemetry, tmp_path):
    cases = load_cases(CASES_DIR)[:2]
    pipelines, _, _ = _pipelines(fake_telemetry, 1000)
    budget = TokenBudget(2500, prices=PRICES)
    result = asyncio.run(run_live(cases, pipelines, budget))
    path = run_eval.write_report(result, budget, ["monolith", "skills"], tmp_path, stamp="20261129-000000")
    assert path == tmp_path / "20261129-000000.md"
    text = path.read_text(encoding="utf-8")
    header = next(line for line in text.splitlines() if line.startswith("| case"))
    assert header.split("|")[1:4] == [" case ", " group ", " message "]
    assert "monolith result" in header and "skills result" in header and "latency" in header
    assert "หากล้องสำหรับงานแต่ง" in text and "ถ่ายรูป" in text and "clarification" in text
    assert "หยุดก่อนครบ" in text
    assert cases[1].id in text


def test_main_with_confirm_runs_fake_pipelines_and_writes_report(offline, monkeypatch, fake_telemetry):
    @asynccontextmanager
    async def fake_factory(names, searches, spend=None):
        seen.append(searches)
        spends.append(spend)
        pipelines, _, _ = _pipelines(fake_telemetry, 100, names=tuple(names))
        yield pipelines

    seen, spends = [], []

    monkeypatch.setattr(run_eval, "build_live_pipelines", fake_factory)
    code = run_eval.main(["--pipeline", "monolith", "--cases", "2", "--max-tokens", "100000", "--confirm"],
                         output_dir=offline)
    assert code == 0
    [report] = list(offline.glob("*.md"))
    text = report.read_text(encoding="utf-8")
    assert "monolith result" in text and "Tavily search ที่ออกไปจริง: 0 / เพดาน 2" in text
    # --max-searches default = จำนวน live turns
    assert seen[0].limit == 2
    # --confirm ต้องส่ง SpendGuard ที่ใช้ --max-usd (default 0.50) ไปครอบ provider ก่อน turn แรก
    assert spends[0] is not None and spends[0].max_usd == run_eval.DEFAULT_MAX_USD


def _runtime_data(**changes):
    """สำเนา runtime ของ repo ในรูป draft (ไม่ผูกกับ digest ของฉบับที่อนุมัติ) แล้วแก้เฉพาะส่วนที่ test ต้องการ

    เจ้าของจะกรอกราคาและเซ็น runtime ก่อน merge test จึงต้องไม่ขึ้นกับว่าไฟล์จริงยังเป็น null/draft
    """
    from tests.fakes.approval import as_draft
    data = as_draft(json.loads(RUNTIME_PATH.read_text(encoding="utf-8")))
    data.update(changes)
    return data


def _unpriced(data):
    models = data["evaluation"]["price_per_million_tokens"]
    data["evaluation"]["price_per_million_tokens"] = {model: {"input": None, "output": None} for model in models}
    return data


def test_runtime_config_price_table_covers_proposed_models():
    document = RuntimeDocument.model_validate(json.loads(RUNTIME_PATH.read_text(encoding="utf-8")))
    prices = document.evaluation.price_per_million_tokens
    proposed = {p.proposed_model for p in document.providers}
    assert proposed <= set(prices)
    # ราคากรอกทีละคู่: ยังไม่กรอก (null ทั้งคู่) หรือกรอกครบ ไม่ผูกว่าต้องเป็น null ตลอดไป
    assert all((price.input is None) == (price.output is None) for price in prices.values())


def test_runtime_without_evaluation_section_still_validates():
    data = _runtime_data()
    data.pop("evaluation", None)
    assert RuntimeDocument.model_validate(data, context={"allow_draft": True}).evaluation is None


def test_runtime_with_unfilled_prices_refuses(monkeypatch, tmp_path, capsys):
    # fixture ที่ราคาเป็น null ชัดเจน ต้องปฏิเสธแม้ไม่มี --confirm และไม่สร้าง client
    from app.core.config import settings
    runtime = tmp_path / "ai_runtime.json"
    runtime.write_text(json.dumps(_unpriced(_runtime_data()), ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(settings, "AI_RUNTIME_PATH", runtime)
    monkeypatch.setattr(run_eval, "build_live_pipelines", _no_network)
    code = run_eval.main(["--pipeline", "both", "--cases", "30", "--max-tokens", "200000"], output_dir=tmp_path)
    assert code == 2
    assert "price_per_million_tokens" in capsys.readouterr().err


# --- fix round 1: Tavily, overshoot หนึ่ง turn, --max-usd, start/aclose, runtime error ---

class FakeSearchService:
    """ทำตัวเหมือน TavilyClient: search() เรียก _fetch() เมื่อ cache ไม่มี (ไม่มี network)"""

    def __init__(self):
        self.fetched = 0

    async def _fetch(self, query, max_results):
        from app.domain.entities.search_source import SearchOutcome
        self.fetched += 1
        return SearchOutcome(status="ok", query=query)

    async def search(self, query, max_results):
        return await self._fetch(query, max_results)


def test_search_counter_counts_and_blocks_over_limit():
    service, counter = FakeSearchService(), SearchCounter(2)
    counter.attach(service)
    statuses = [asyncio.run(service.search("q", 5)).status for _ in range(3)]
    assert statuses == ["ok", "ok", "failed"]
    # search ที่เกินเพดานไม่ถึง _fetch จริง
    assert service.fetched == 2 and counter.count == 2 and counter.exhausted


class SearchingUseCase(FakeUseCase):
    def __init__(self, telemetry, service):
        super().__init__(telemetry, 10)
        self.service = service

    async def execute(self, request):
        await self.service.search(request.message, 5)
        return await super().execute(request)


def test_runner_stops_when_search_limit_reached(fake_telemetry):
    service, counter = FakeSearchService(), SearchCounter(1)
    counter.attach(service)
    use_case = SearchingUseCase(fake_telemetry, service)
    pipelines = {"skills": GuardedPipeline(use_case, FakeGuard(), fake_telemetry)}
    result = asyncio.run(run_live(load_cases(CASES_DIR)[:3], pipelines, TokenBudget(10_000, prices=PRICES),
                                  searches=counter))
    assert use_case.calls == 1 and service.fetched == 1
    assert "Tavily" in result.stopped_reason
    # ไม่มีแถวว่างของเคสที่ยังไม่ได้เริ่ม
    assert len(result.rows) == 1


def test_runner_refuses_max_usd_above_two(offline, capsys):
    code = run_eval.main(["--pipeline", "skills", "--cases", "1", "--max-tokens", "1000", "--max-usd", "2.01"],
                         output_dir=offline)
    assert code == 2 and "2.00" in capsys.readouterr().err


def test_runner_refuses_when_ceiling_exceeds_max_usd(offline, capsys):
    # 1,000,000 tokens x 0.50 = 0.50 USD + หนึ่ง turn 0.036 = 0.536 > default 0.50
    code = run_eval.main(["--pipeline", "skills", "--cases", "1", "--max-tokens", "1000000", "--confirm"],
                         output_dir=offline)
    assert code == 2
    assert "0.5360" in capsys.readouterr().err
    assert run_eval.main(["--pipeline", "skills", "--cases", "1", "--max-tokens", "1000000",
                          "--max-usd", "0.6"], output_dir=offline) == 0


def test_runtime_facts_reads_worst_turn_from_runtime():
    document = RuntimeDocument.model_validate(json.loads(RUNTIME_PATH.read_text(encoding="utf-8")))
    facts = run_eval.runtime_facts()
    assert facts.calls_per_turn == document.equipment.logical_calls * (1 + document.max_failovers_per_logical_call)
    assert facts.search_depth == document.search.depth
    assert set(facts.prices) == set(document.evaluation.price_per_million_tokens)


def test_runtime_error_maps_to_clean_refusal(monkeypatch, tmp_path, capsys):
    from app.core.exceptions import RuntimeConfigurationException
    from app.infrastructure.runtime.documents import ValidatedFile

    def broken(self):
        raise RuntimeConfigurationException("runtime_document_invalid")

    monkeypatch.setattr(run_eval, "build_live_pipelines", _no_network)
    monkeypatch.setattr(ValidatedFile, "read", broken)
    code = run_eval.main(["--pipeline", "skills", "--cases", "1", "--max-tokens", "1000"], output_dir=tmp_path)
    assert code == 2
    err = capsys.readouterr().err
    assert "runtime_document_invalid" in err and "AI_ALLOW_DRAFT_DOCUMENTS" in err


def test_build_live_pipelines_closes_container_when_start_fails(monkeypatch):
    import sys
    import types

    class FakeContainer:
        def __init__(self):
            self.search_service = FakeSearchService()
            self.plan_chat_turn_use_case = object()
            self.closed = False

        def build_skill_pipeline(self):
            return object()

        async def start(self):
            raise RuntimeError("start failed")

        async def aclose(self):
            self.closed = True

    fake = FakeContainer()
    # แทน module container ทั้งก้อน จึงไม่มีการสร้าง client จริง
    monkeypatch.setitem(sys.modules, "app.core.container", types.SimpleNamespace(container=fake))
    counter = SearchCounter(3)

    async def scenario():
        async with run_eval.build_live_pipelines(["monolith", "skills"], counter):
            pass

    with pytest.raises(RuntimeError):
        asyncio.run(scenario())
    assert fake.closed
    # search service ถูกครอบก่อน start
    asyncio.run(fake.search_service.search("q", 5))
    assert counter.count == 1


# --- codex-fix: --max-usd บังคับก่อนส่งทุก call / goal ทั้งหมดในรายงาน ---

class FakeProviderClient:
    """แทน ProviderClient: post() คือจุดส่ง HTTP และ observation() คืน usage ที่ provider รายงาน"""

    def __init__(self, usage=None, fail=False):
        self.posts, self.usage, self.fail, self._observation = [], usage, fail, None

    async def post(self, model, payload):
        self.posts.append(model)
        self._observation = {"usage": self.usage} if self.usage is not None else {"usage": {}}
        if self.fail:
            raise RuntimeError("provider rejected")
        return "{}"

    def observation(self):
        return self._observation


def _payload(prompt_characters, max_completion_tokens=1000):
    return {"model": "model-a", "messages": [{"role": "user", "content": "ก" * prompt_characters}],
            "max_completion_tokens": max_completion_tokens}


def test_spend_guard_bound_uses_real_prompt_size_and_completion_cap():
    guard = run_eval.SpendGuard(0.5, prices=PRICES, max_output_tokens=3000)
    small, large = guard.bound("model-a", _payload(10)), guard.bound("model-a", _payload(100_000))
    # อักษรไทยหนึ่งตัว = 3 bytes จึงคิด input ของ prompt ใหญ่ที่อย่างน้อย 300000 token ไม่ใช่ 6000 ที่สมมติไว้
    assert large - small == pytest.approx((100_000 - 10) * 3 * 0.10 / 1_000_000)
    assert small >= 1000 * 0.50 / 1_000_000


def test_spend_guard_refuses_call_that_could_exceed_remaining_budget():
    client = FakeProviderClient(usage={"prompt_tokens": 100, "completion_tokens": 50})
    # เพดาน 0.05 USD: prompt 100000 อักษรไทย (~300000 bytes x 0.10/ล้าน = 0.03) + 1000 x 0.50/ล้าน ผ่านครั้งแรก
    guard = run_eval.SpendGuard(0.05, prices=PRICES, max_output_tokens=3000)
    guard.attach(client)
    asyncio.run(client.post("model-a", _payload(100_000)))
    # หลังส่งแล้วคิดตาม usage จริง ไม่ใช่ bound
    assert guard.spent == pytest.approx((100 * 0.10 + 50 * 0.50) / 1_000_000) and guard.inflight == 0
    with pytest.raises(run_eval.SpendCapReached):
        asyncio.run(client.post("model-a", _payload(200_000)))
    # call ที่อาจเกินงบไม่ถึง provider เลย
    assert client.posts == ["model-a"] and guard.refused


def test_spend_guard_charges_full_bound_when_usage_is_unknown():
    client = FakeProviderClient(fail=True)
    guard = run_eval.SpendGuard(0.5, prices=PRICES, max_output_tokens=3000)
    guard.attach(client)
    bound = guard.bound("model-a", _payload(10))
    with pytest.raises(RuntimeError):
        asyncio.run(client.post("model-a", _payload(10)))
    assert guard.spent == pytest.approx(bound) and guard.calls == 1


def test_spend_guard_counts_parallel_inflight_calls():
    class SlowClient(FakeProviderClient):
        async def post(self, model, payload):
            await self.gate.wait()
            return await super().post(model, payload)

    client = SlowClient(usage={"prompt_tokens": 1, "completion_tokens": 1})
    guard = run_eval.SpendGuard(0.0015, prices=PRICES, max_output_tokens=3000)
    guard.attach(client)

    async def scenario():
        client.gate = asyncio.Event()
        first = asyncio.create_task(client.post("model-a", _payload(10, max_completion_tokens=2000)))
        await asyncio.sleep(0)
        # call แรกยังไม่จบ (จองไว้ ~0.001) call ที่สองคู่ขนานต้องไม่ผ่านด่าน แม้ spent ยังเป็น 0
        with pytest.raises(run_eval.SpendCapReached):
            await client.post("model-a", _payload(10, max_completion_tokens=2000))
        client.gate.set()
        await first
    asyncio.run(scenario())
    assert client.posts == ["model-a"]


def test_spend_guard_refuses_unpriced_model_before_sending():
    client = FakeProviderClient()
    guard = run_eval.SpendGuard(0.5, prices=PRICES, max_output_tokens=3000)
    guard.attach(client)
    with pytest.raises(MissingPriceError):
        asyncio.run(client.post("model-z", _payload(10)))
    assert client.posts == []


def test_runner_stops_when_spend_guard_refused(fake_telemetry):
    cases = load_cases(CASES_DIR)[:3]
    pipelines, use_cases, _ = _pipelines(fake_telemetry, 10, names=("skills",))
    spend = run_eval.SpendGuard(0.5, prices=PRICES, max_output_tokens=3000)
    spend.refused = "call ถัดไปเกินงบ"
    result = asyncio.run(run_live(cases, pipelines, TokenBudget(10_000, prices=PRICES), spend=spend))
    assert use_cases["skills"].calls == 1 and "--max-usd" in result.stopped_reason


def test_build_live_pipelines_attaches_spend_guard_to_provider_clients(monkeypatch):
    import sys
    import types

    provider = FakeProviderClient(usage={"prompt_tokens": 1, "completion_tokens": 1})

    class FakeContainer:
        def __init__(self):
            self.search_service = FakeSearchService()
            self.plan_chat_turn_use_case = object()
            self.llm_service = types.SimpleNamespace(_clients={"groq": provider}, telemetry=[])
            self.execution_guard = FakeGuard()

        async def start(self):
            pass

        async def aclose(self):
            pass

    monkeypatch.setitem(sys.modules, "app.core.container", types.SimpleNamespace(container=FakeContainer()))
    spend = run_eval.SpendGuard(0.5, prices=PRICES, max_output_tokens=3000)

    async def scenario():
        async with run_eval.build_live_pipelines(["monolith"], SearchCounter(1), spend):
            await provider.post("model-a", _payload(10))
    asyncio.run(scenario())
    assert spend.calls == 1


def test_estimate_output_is_labelled_as_estimate(offline, capsys):
    assert run_eval.main(["--pipeline", "skills", "--cases", "1", "--max-tokens", "1000"], output_dir=offline) == 0
    out = capsys.readouterr().out
    assert "ค่าประมาณเพดาน" in out and "เพดานจริง" not in out and "บังคับจริง" in out


def test_interpreted_goals_reads_skills_and_monolith_records():
    skills = [{"phase": "planning", "result": {"restated_need": "x", "goals": [
        {"kind": "equipment_select", "target": "กล้อง"}, {"kind": "external_knowledge", "target": None}]}},
              {"phase": "evidence", "result": {"answer": "..."}}]
    assert run_eval.interpreted_goals(skills) == ["equipment_select(กล้อง)", "external_knowledge"]
    monolith = [{"phase": "planning", "result": {"understanding": {
        "intent": "inventory_search", "user_goal": "x", "catalog_operation": "selection",
        "additional_goals": ["วิธีตั้งค่า"]}}}]
    assert run_eval.interpreted_goals(monolith) == ["intent=inventory_search", "catalog_operation=selection",
                                                    "additional=วิธีตั้งค่า"]
    assert run_eval.interpreted_goals([{"phase": "review", "result": {"issues": []}}]) is None


class RecordingUseCase(FakeUseCase):
    """จำลอง cascade ที่บันทึกผล Understand ลง GENERATION_RECORDING เมื่อตัวรันเปิดไว้"""

    async def execute(self, request):
        from app.domain.interfaces.generation_stage import GENERATION_RECORDING
        records = GENERATION_RECORDING.get()
        assert records is not None
        records.append({"phase": "planning", "result": {"restated_need": "x", "goals": [
            {"kind": "equipment_select", "target": "กล้อง"}, {"kind": "external_knowledge", "target": None}]}})
        return await super().execute(request)


def test_report_shows_all_interpreted_goals_next_to_expected(fake_telemetry, tmp_path):
    from app.domain.interfaces.generation_stage import GENERATION_RECORDING
    case = next(c for c in load_cases(CASES_DIR) if c.id == "mixed-01")
    use_case = RecordingUseCase(fake_telemetry, 10)
    pipelines = {"skills": GuardedPipeline(use_case, FakeGuard(), fake_telemetry)}
    budget = TokenBudget(10_000, prices=PRICES)
    result = asyncio.run(run_live([case], pipelines, budget))
    assert result.rows[0].outcomes["skills"].interpreted_goals == ["equipment_select(กล้อง)", "external_knowledge"]
    # การบันทึกเปิดเฉพาะระหว่าง turn ของตัวรัน ไม่ค้างหลังจบ
    assert GENERATION_RECORDING.get() is None
    text = run_eval.write_report(result, budget, ["skills"], tmp_path, stamp="s").read_text(encoding="utf-8")
    header = next(line for line in text.splitlines() if line.startswith("| case"))
    assert "expected goals" in header
    row = next(line for line in text.splitlines() if line.startswith("| mixed-01"))
    assert "equipment_select, external_knowledge" in row
    assert "goals ที่ตีความ: equipment_select(กล้อง), external_knowledge" in row


def test_skip_selects_a_later_slice_and_refuses_past_the_end(offline, capsys):
    # รันต่อจากรอบที่หยุดกลางทางได้ โดยไม่ต้องรันเคสต้นชุดซ้ำ
    total = len(load_cases(CASES_DIR))
    assert run_eval.main(["--pipeline", "both", "--cases", "4", "--skip", "6", "--max-tokens", "100000"],
                         output_dir=offline) == 0
    assert "8 turns" in capsys.readouterr().out
    code = run_eval.main(["--pipeline", "both", "--cases", "2", "--skip", str(total - 1), "--max-tokens", "100000"],
                         output_dir=offline)
    assert code != 0
