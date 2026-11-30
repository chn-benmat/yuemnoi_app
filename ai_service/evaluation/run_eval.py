"""ตัวรันประเมินจริงที่คุมค่าใช้จ่าย (Task 11, spec 5.11)

python -m evaluation.run_eval --pipeline {monolith,skills,both} --cases N --max-tokens T
    [--max-usd U] [--max-searches S] [--confirm]

กติกาความปลอดภัย (งบ Groq ของเจ้าของจำกัด จึงต้องหยุดก่อนเสมอเมื่อไม่แน่ใจ):
- ไม่มี --confirm: พิมพ์ค่าประมาณแล้วจบ ไม่ import container และไม่สร้าง network client ใด ๆ
- live turns (เคส x pipeline) เกิน 60 ต่อรอบ: ปฏิเสธ
- โมเดลที่ใช้ได้ตัวใดไม่มีราคาใน config: ไม่ประมาณและไม่รัน; ระหว่างรัน ถ้าพบโมเดลที่ไม่มีราคาให้หยุดทันที
- token สะสมจาก telemetry >= --max-tokens: หยุดทันทีหลัง turn นั้น แล้วยังเขียนผลบางส่วน
- ค่าประมาณเพดาน = --max-tokens + token ประมาณของหนึ่ง turn ถ้าคิดเป็นเงินแล้วเกิน --max-usd (ไม่เกิน 2.00) ให้ปฏิเสธ
  ตัวเลขนี้เป็นค่าประมาณเท่านั้น (6000 token ต่อ call เป็นสมมติฐาน prompt ของ shortlist อาจใหญ่กว่า)
- --max-usd บังคับจริงด้วย SpendGuard: ก่อนส่ง HTTP ทุกครั้งจองเงินตาม upper bound ของ call นั้น
  (UTF-8 bytes ของ payload จริง + max completion tokens คิดที่ราคาของโมเดลนั้น) ถ้าจองแล้วเกินงบที่เหลือ
  จะไม่ส่ง call นั้นและหยุดรอบ หลัง call สำเร็จคิดตาม usage ที่ provider รายงาน ไม่มี usage ให้คิดเต็ม bound
- Tavily ไม่อยู่ในค่าประมาณ USD จึงนับ search ที่ออกไปจริงแยก และหยุดเมื่อครบ --max-searches
"""
import argparse
import asyncio
import json
import sys
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from app.application.dtos.chat_dto import ChatRequestDTO, ChatResponseDTO
from app.core.exceptions import RuntimeConfigurationException
from app.domain.entities.search_source import SearchOutcome
from app.domain.interfaces.chat_diagnostics import diagnostic_scope
from app.domain.interfaces.generation_stage import GENERATION_RECORDING
from app.infrastructure.llm.telemetry import usage_by_model
from evaluation.schema import EvalCase, load_cases

SERVICE_ROOT = Path(__file__).resolve().parents[1]
CASES_DIR = SERVICE_ROOT / "evaluation" / "cases"
# .qa/ อยู่ที่ราก repo และถูก git-ignore ตามกฎ repo
DEFAULT_OUTPUT_DIR = SERVICE_ROOT.parent / ".qa" / "eval"
MAX_LIVE_TURNS = 60
PIPELINES = {"monolith": ["monolith"], "skills": ["skills"], "both": ["monolith", "skills"]}
# ค่า default ตาม interface ของแผน; CLI ใช้ค่าจาก runtime (equipment.logical_calls x (1 + failover)) แทน
DEFAULT_CALLS_PER_TURN = 5
DEFAULT_TOKENS_PER_CALL = 6000
# งบ Groq ของเจ้าของคือ 2.00 USD ต่อเดือน ตัวรันจึงไม่ยอมให้ตั้งเพดานรอบเดียวเกินนี้
MAX_USD_LIMIT = 2.00
DEFAULT_MAX_USD = 0.50
# credit ต่อ search ตามระดับความลึกของ Tavily ใช้แสดงกรณีเลวร้ายสุดเท่านั้น ไม่ใช่การคิดเงิน
TAVILY_CREDITS_PER_SEARCH = {"basic": 1, "advanced": 2}
ANSWER_EXCERPT_CHARACTERS = 200


class RunRefused(Exception):
    """เงื่อนไขความปลอดภัยไม่ผ่าน จึงไม่รัน"""


class MissingPriceError(RunRefused):
    def __init__(self, models):
        self.models = sorted(set(models))
        super().__init__("ไม่มีราคาใน config evaluation.price_per_million_tokens สำหรับโมเดล: " + ", ".join(self.models))


def _price(prices, model):
    entry = prices.get(model)
    if entry is None:
        return None
    entry = entry if isinstance(entry, dict) else entry.model_dump()
    if entry.get("input") is None or entry.get("output") is None:
        return None
    return float(entry["input"]), float(entry["output"])


def worst_rate(prices, models: Iterable[str]) -> float:
    """อัตรา USD ต่อล้าน token ที่แพงที่สุดในโมเดลที่ cascade อาจเลือกใช้ (input หรือ output)"""
    models = list(models)
    missing = [model for model in models if _price(prices, model) is None]
    if missing or not models:
        raise MissingPriceError(missing or ["(ไม่มีโมเดลที่เปิดใช้)"])
    return max(max(_price(prices, model)) for model in models)


def estimate_cost(cases: int, pipelines: int, calls_per_turn: float = DEFAULT_CALLS_PER_TURN,
                  tokens_per_call: int = DEFAULT_TOKENS_PER_CALL, *, prices, models) -> float:
    # cascade เลือกโมเดลตอนรันได้ จึงคิดทุก token ที่อัตราแพงสุดเพื่อไม่ประเมินต่ำเกินจริง
    tokens = cases * pipelines * calls_per_turn * tokens_per_call
    return tokens * worst_rate(prices, models) / 1_000_000


def check_turn_limit(cases: int, pipelines: int) -> None:
    if cases * pipelines > MAX_LIVE_TURNS:
        raise RunRefused(f"live turns {cases * pipelines} เกินเพดาน {MAX_LIVE_TURNS} ต่อรอบ")


@dataclass(frozen=True)
class RuntimeFacts:
    prices: dict
    models: List[str]
    calls_per_turn: int
    search_depth: str
    # เพดาน output ที่ provider ใช้เมื่อ payload ไม่ระบุเอง ใช้คิด upper bound ของ SpendGuard
    max_output_tokens: int = 8192


class SearchCounter:
    """นับ search ที่ออกไปถึง Tavily จริง และกันไม่ให้เกินเพดาน

    ครอบ `_fetch` ของ instance เพราะ cache hit ไม่ถึง `_fetch` และไม่เสีย credit
    นับก่อนเรียก จึงนับ search ที่ล้มด้วย (เชิงอนุรักษ์)
    """

    def __init__(self, limit: int):
        self.limit, self.count = limit, 0

    @property
    def exhausted(self) -> bool:
        return self.count >= self.limit

    def attach(self, service) -> None:
        fetch = service._fetch

        async def counted(query, max_results):
            if self.exhausted:
                # ครบเพดานแล้ว: ไม่เรียก Tavily จริง คืนผลล้มเหลวให้ pipeline จัดการเหมือนบริการล่ม
                return SearchOutcome(status="failed", query=query)
            self.count += 1
            return await fetch(query, max_results)

        service._fetch = counted


class TokenBudget:
    """นับ token จริงที่ provider รายงานหลังแต่ละ turn และคิดค่าใช้จ่ายตามราคาใน config"""

    def __init__(self, max_tokens: int, *, prices):
        self.max_tokens, self.prices = max_tokens, prices
        self.used = 0
        self.cost = 0.0
        self.by_model: Dict[str, Dict[str, int]] = {}

    def add(self, usage: Dict[str, Dict[str, int]]) -> None:
        missing = []
        for model, tokens in usage.items():
            # นับ token ก่อนตรวจราคา เพราะใช้ไปแล้วจริงแม้โมเดลจะไม่มีราคา
            entry = self.by_model.setdefault(model, {"input": 0, "output": 0})
            entry["input"] += tokens["input"]
            entry["output"] += tokens["output"]
            self.used += tokens["input"] + tokens["output"]
            price = _price(self.prices, model)
            if price is None:
                missing.append(model)
                continue
            self.cost += (tokens["input"] * price[0] + tokens["output"] * price[1]) / 1_000_000
        if missing:
            raise MissingPriceError(missing)

    @property
    def exhausted(self) -> bool:
        return self.used >= self.max_tokens


class SpendCapReached(Exception):
    """call ถัดไปอาจทำให้เกิน --max-usd จึงไม่ส่ง"""
    code = "eval_spend_cap_reached"


class SpendGuard:
    """บังคับ --max-usd ก่อนส่ง HTTP แต่ละครั้ง ไม่ใช่หลังจบ turn

    token ของ prompt ไม่เกินจำนวน UTF-8 bytes ของ payload เพราะ tokenizer แบบ byte-level BPE
    (GPT-OSS/Qwen) ใช้อย่างน้อย 1 byte ต่อ token และ bytes ของ JSON key/โครงสร้างที่นับเกินชดเชย token
    ของ chat template จึงเป็น upper bound เชิงอนุรักษ์ ส่วน output ไม่เกิน max_completion_tokens ที่ส่งไปจริง
    call ที่ส่งแล้วคิดตาม usage ที่ provider รายงาน ถ้าไม่มี usage (ล้ม/ถูกปฏิเสธ) คิดเต็ม bound เพราะไม่รู้ยอดจริง
    """

    def __init__(self, max_usd: float, *, prices, max_output_tokens: int):
        self.max_usd, self.prices, self.max_output_tokens = max_usd, prices, max_output_tokens
        self.spent = 0.0
        self.inflight = 0.0
        self.calls = 0
        self.refused: Optional[str] = None

    def _rates(self, model):
        price = _price(self.prices, model)
        if price is None:
            raise MissingPriceError([model])
        return price

    def bound(self, model, payload) -> float:
        input_rate, output_rate = self._rates(model)
        prompt_bytes = len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        output = payload.get("max_completion_tokens") or payload.get("max_tokens") or self.max_output_tokens
        return (prompt_bytes * input_rate + output * output_rate) / 1_000_000

    def _charge(self, model, observation, bound) -> float:
        usage = (observation or {}).get("usage") or {}
        prompt, completion = usage.get("prompt_tokens"), usage.get("completion_tokens")
        if not isinstance(prompt, int) or not isinstance(completion, int):
            return bound
        input_rate, output_rate = self._rates(model)
        return (prompt * input_rate + completion * output_rate) / 1_000_000

    def attach(self, client) -> None:
        post = client.post

        async def guarded(model, payload):
            bound = self.bound(model, payload)
            # นับ call ที่กำลังส่งคู่ขนาน (writer หลาย goal) ด้วย ไม่ให้หลาย call ผ่านด่านพร้อมกันจนเกินงบ
            if self.spent + self.inflight + bound > self.max_usd:
                self.refused = (f"call ถัดไป ({model}) อาจใช้ถึง {bound:.4f} USD เกินงบที่เหลือ "
                                f"{self.max_usd - self.spent - self.inflight:.4f} จาก --max-usd {self.max_usd:.2f}")
                raise SpendCapReached(self.refused)
            self.inflight += bound
            self.calls += 1
            try:
                return await post(model, payload)
            finally:
                observe = getattr(client, "observation", None)
                charged = self._charge(model, observe() if observe else None, bound)
                self.inflight -= bound
                self.spent += charged

        client.post = guarded


@dataclass
class TurnOutcome:
    response: Optional[ChatResponseDTO]
    error: Optional[str]
    latency_seconds: float
    usage: Dict[str, Dict[str, int]]
    # goal ทั้งหมดที่ขั้นตีความคืนมา ใช้ในรายงานประเมินเท่านั้น ไม่อยู่ใน JSON/SSE ของ service
    interpreted_goals: Optional[List[str]] = None


def _find_interpretation(value):
    """หาผลตีความใน result ที่ cascade บันทึก (Understanding ของ skills หรือ decision ของ monolith)"""
    if isinstance(value, dict):
        if isinstance(value.get("goals"), list) and "restated_need" in value:
            return [goal.get("kind", "?") + (f"({goal['target']})" if goal.get("target") else "")
                    for goal in value["goals"] if isinstance(goal, dict)]
        if "intent" in value and "user_goal" in value:
            goals = [f"intent={value['intent']}"]
            if value.get("catalog_operation"):
                goals.append(f"catalog_operation={value['catalog_operation']}")
            goals.extend(f"additional={goal}" for goal in value.get("additional_goals") or [])
            return goals
        children = value.values()
    elif isinstance(value, list):
        children = value
    else:
        return None
    for child in children:
        found = _find_interpretation(child)
        if found is not None:
            return found
    return None


def interpreted_goals(records) -> Optional[List[str]]:
    # ใช้ผลล่าสุด เพราะรอบแก้ที่ตีความใหม่ (misread) แทนความเข้าใจเดิม
    for record in reversed(records):
        found = _find_interpretation(record.get("result"))
        if found is not None:
            return found
    return None


class GuardedPipeline:
    """รันหนึ่ง turn ผ่าน execution guard แบบเดียวกับ ProcessChatMessageUseCase.execute

    ตั้ง diagnostic scope เหมือน endpoint จริง guard จึงใช้ trace id เดียวกันกับแถว telemetry
    ทำให้อ่าน usage เฉพาะของ turn นี้ได้แม้ telemetry เป็น deque ร่วมของทั้ง service
    """

    def __init__(self, use_case, guard, telemetry):
        self._use_case, self._guard, self._telemetry = use_case, guard, telemetry

    async def run_turn(self, request: ChatRequestDTO) -> TurnOutcome:
        response = error = None
        started = time.perf_counter()
        # เปิดการบันทึก generation แบบเดียวกับ CLI diagnostics (อยู่ในหน่วยความจำของตัวรันเท่านั้น) เพื่ออ่าน goal
        # ทั้งหมดที่ขั้นตีความคืนมา DTO ของ service มีแค่ intent หลัก จึงตรวจ goal รองของคำขอผสมจาก DTO ไม่ได้
        records: list = []
        recording = GENERATION_RECORDING.set(records)
        try:
            with diagnostic_scope() as trace:
                try:
                    async with self._guard.turn():
                        response = await self._use_case.execute(request)
                except Exception as exc:
                    # เก็บเฉพาะรหัส ไม่เก็บข้อความ exception ที่อาจมีเนื้อหาจาก provider
                    error = getattr(exc, "code", None) or type(exc).__name__
        finally:
            GENERATION_RECORDING.reset(recording)
        latency = time.perf_counter() - started
        return TurnOutcome(response, error, latency, usage_by_model(list(self._telemetry), trace.trace_id),
                           interpreted_goals(records))


@dataclass
class CaseRow:
    case: EvalCase
    outcomes: Dict[str, TurnOutcome] = field(default_factory=dict)


@dataclass
class RunResult:
    rows: List[CaseRow] = field(default_factory=list)
    stopped_reason: Optional[str] = None


async def run_live(cases: List[EvalCase], pipelines: Dict[str, GuardedPipeline], budget: TokenBudget,
                   result: Optional[RunResult] = None, searches: Optional[SearchCounter] = None,
                   spend: Optional[SpendGuard] = None) -> RunResult:
    result = result if result is not None else RunResult()
    for case in cases:
        row = CaseRow(case)
        result.rows.append(row)
        for name, pipeline in pipelines.items():
            # ตรวจก่อนเริ่ม turn: search ครบเพดานแล้ว turn ถัดไปจะค้นไม่ได้ ผลจะไม่สะท้อน pipeline จริง
            if searches is not None and searches.exhausted:
                result.stopped_reason = f"ใช้ Tavily search ครบเพดาน {searches.count}/{searches.limit}"
                if not row.outcomes:
                    result.rows.pop()
                return result
            outcome = await pipeline.run_turn(case.to_chat_request())
            row.outcomes[name] = outcome
            try:
                budget.add(outcome.usage)
            except MissingPriceError as exc:
                result.stopped_reason = str(exc)
                return result
            if spend is not None and spend.refused:
                # SpendGuard ไม่ส่ง call ที่อาจเกินงบ turn นี้จึงไม่สมบูรณ์ หยุดทั้งรอบ
                result.stopped_reason = f"หยุดก่อนเกิน --max-usd: {spend.refused}"
                return result
            if budget.exhausted:
                result.stopped_reason = f"ใช้ token ครบงบ {budget.used}/{budget.max_tokens}"
                return result
    return result


def _cell(text) -> str:
    return str(text).replace("|", "\\|").replace("\r", " ").replace("\n", " ").strip()


def _describe(outcome: Optional[TurnOutcome]) -> str:
    if outcome is None:
        return "ไม่ได้รัน"
    goals = (f"goals ที่ตีความ: {', '.join(outcome.interpreted_goals) or '-'}"
             if outcome.interpreted_goals is not None else None)
    if outcome.response is None:
        return "<br>".join(_cell(part) for part in [f"ผิดพลาด: {outcome.error}", goals] if part)
    response = outcome.response
    parts = [f"kind: {response.response_kind or response.next_action or '-'}"]
    if goals:
        parts.append(goals)
    if response.context is not None and response.context.user_goal:
        parts.append(f"สรุปความต้องการ: {response.context.user_goal}")
    for question in response.questions:
        choices = [choice.label for choice in question.choices] or list(question.options)
        parts.append(f"ถาม: {question.title} [{' / '.join(choices)}]")
    answer = response.response
    if len(answer) > ANSWER_EXCERPT_CHARACTERS:
        answer = answer[:ANSWER_EXCERPT_CHARACTERS] + "…"
    parts.append(f"ตอบ: {answer}")
    return "<br>".join(_cell(part) for part in parts)


def _expected_goals(case: EvalCase) -> str:
    expected = ", ".join(case.expect_goal_kinds) or "-"
    if case.acceptable_goal_kinds:
        expected += f" (ยอมรับ: {', '.join(case.acceptable_goal_kinds)})"
    return _cell(expected)


def write_report(result: RunResult, budget: TokenBudget, names: List[str], output_dir: Path,
                 stamp: Optional[str] = None, searches: Optional[SearchCounter] = None,
                 spend: Optional[SpendGuard] = None) -> Path:
    stamp = stamp or datetime.now().strftime("%Y%m%d-%H%M%S")
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"{stamp}.md"
    lines = [f"# ผลประเมินจริง {stamp}", "",
             f"- pipeline: {', '.join(names)}",
             f"- เคสที่เริ่มรัน: {len(result.rows)}",
             f"- token ที่ provider รายงาน: {budget.used} / งบ {budget.max_tokens}",
             f"- ค่าใช้จ่ายตามราคาใน config: {budget.cost:.4f} USD (ไม่รวม Tavily)"]
    for model, tokens in sorted(budget.by_model.items()):
        lines.append(f"  - {model}: input {tokens['input']}, output {tokens['output']}")
    if spend is not None:
        lines.append(f"- ยอดที่ SpendGuard คิด (usage จริง หรือ upper bound เมื่อไม่มี usage): {spend.spent:.4f} USD "
                     f"/ --max-usd {spend.max_usd:.2f} จาก {spend.calls} HTTP call")
    if searches is not None:
        lines.append(f"- Tavily search ที่ออกไปจริง: {searches.count} / เพดาน {searches.limit}")
    if result.stopped_reason:
        lines.append(f"- **หยุดก่อนครบ:** {_cell(result.stopped_reason)}")
    lines.append("")
    header = ["case", "group", "message", "expected goals"] + [f"{name} result" for name in names] \
        + [f"{name} latency (s)" for name in names] + [f"{name} score" for name in names] + ["note"]
    lines.append("| " + " | ".join(header) + " |")
    lines.append("|" + "---|" * len(header))
    for row in result.rows:
        outcomes = [row.outcomes.get(name) for name in names]
        cells = [row.case.id, row.case.group, _cell(row.case.message), _expected_goals(row.case)] \
            + [_describe(o) for o in outcomes] \
            + [f"{o.latency_seconds:.1f}" if o else "-" for o in outcomes] + [""] * len(names) + [""]
        lines.append("| " + " | ".join(cells) + " |")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _runtime():
    try:
        from app.core.config import settings
        from app.infrastructure.runtime.documents import ValidatedFile
        from app.infrastructure.runtime.schema import RuntimeDocument
        return settings, ValidatedFile(settings.AI_RUNTIME_PATH, RuntimeDocument).read()[0]
    except RuntimeConfigurationException as exc:
        # runtime อ่านไม่ได้หรือไม่ผ่าน schema (เช่น draft โดยไม่ตั้ง AI_ALLOW_DRAFT_DOCUMENTS) ให้จบแบบปฏิเสธ
        raise RunRefused(f"อ่าน config/ai_runtime.json ไม่ได้ ({exc.code}) ถ้าเป็นฉบับร่างให้ตั้ง "
                         "AI_ALLOW_DRAFT_DOCUMENTS=true ใน environment ก่อน") from None


def runtime_facts() -> RuntimeFacts:
    settings, runtime = _runtime()
    prices = {} if runtime.evaluation is None else {
        model: price.model_dump() for model, price in runtime.evaluation.price_per_million_tokens.items()}
    # ใช้ชื่อโมเดลที่ตั้งจริงหลัง environment override เหมือน cascade ไม่อ่าน API key
    models = list(dict.fromkeys(getattr(settings, p.model_setting) for p in runtime.providers if p.enabled))
    # turn ที่แพงสุดคือ flow equipment ที่ใช้ logical call ครบ และทุก call failover ครบ
    calls = runtime.equipment.logical_calls * (1 + runtime.max_failovers_per_logical_call)
    return RuntimeFacts(prices, models, calls, runtime.search.depth, settings.STRUCTURED_MAX_OUTPUT_TOKENS)


@asynccontextmanager
async def build_live_pipelines(names, searches: SearchCounter, spend: Optional[SpendGuard] = None):
    # import ตรงนี้เท่านั้น: app.core.container สร้าง client จริงตอน import จึงต้องไม่ถูกแตะเมื่อไม่มี --confirm
    from app.core.container import container
    # ครอบก่อนเริ่ม turn ใด ๆ; ทุก use case ใช้ search service instance เดียวกันจาก container
    searches.attach(container.search_service)
    if spend is not None:
        # ครอบจุดส่ง HTTP ของ provider ทุกตัวที่ cascade ใช้ ก่อน start และก่อน turn แรก
        for client in container.llm_service._clients.values():
            spend.attach(client)
    use_cases = {"monolith": container.plan_chat_turn_use_case}
    if "skills" in names:
        use_cases["skills"] = container.build_skill_pipeline()
    try:
        # start อยู่ใน try เพื่อให้ aclose ปิด client ที่เปิดไปแล้วแม้ start ล้มกลางทาง
        await container.start()
        yield {name: GuardedPipeline(use_cases[name], container.execution_guard, container.llm_service.telemetry)
               for name in names}
    finally:
        await container.aclose()


def _positive(value):
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("ต้องมากกว่า 0")
    return number


def _usd(value):
    number = float(value)
    if not number > 0:
        raise argparse.ArgumentTypeError("ต้องมากกว่า 0")
    return number


def parse_args(argv):
    parser = argparse.ArgumentParser(prog="python -m evaluation.run_eval", description=__doc__.splitlines()[0])
    parser.add_argument("--pipeline", choices=sorted(PIPELINES), required=True)
    parser.add_argument("--cases", type=_positive, required=True)
    parser.add_argument("--max-tokens", type=_positive, required=True)
    parser.add_argument("--max-usd", type=_usd, default=DEFAULT_MAX_USD,
                        help=f"เพดานเงิน Groq ของรอบนี้ (default {DEFAULT_MAX_USD:.2f}, ไม่เกิน {MAX_USD_LIMIT:.2f})")
    parser.add_argument("--max-searches", type=_positive, default=None,
                        help="เพดาน Tavily search ที่ออกไปจริง (default = จำนวน live turns)")
    # ข้ามเคสต้นชุด เพื่อรันต่อจากรอบที่หยุดเพราะเพดาน token โดยไม่จ่ายซ้ำกับเคสเดิม
    parser.add_argument("--skip", type=int, default=0, help="ข้าม N เคสแรกก่อนเลือก --cases")
    parser.add_argument("--confirm", action="store_true", help="เรียก API จริง (มีค่าใช้จ่าย)")
    return parser.parse_args(argv)


async def _run(cases, names, budget, searches, output_dir, spend=None):
    result = RunResult()
    try:
        async with build_live_pipelines(names, searches, spend) as pipelines:
            await run_live(cases, pipelines, budget, result, searches, spend)
    finally:
        # เขียนผลเสมอ แม้หยุดกลางทางหรือถูกยกเลิก เพื่อไม่เสีย token ที่ใช้ไปแล้วโดยไม่มีผลให้ตรวจ
        if result.rows:
            path = write_report(result, budget, names, output_dir, searches=searches, spend=spend)
            print(f"เขียนผลที่ {path}")
    return result


def main(argv=None, *, output_dir: Path = DEFAULT_OUTPUT_DIR) -> int:
    args = parse_args(argv)
    names = PIPELINES[args.pipeline]
    turns = args.cases * len(names)
    max_searches = args.max_searches if args.max_searches is not None else turns
    try:
        if args.max_usd > MAX_USD_LIMIT:
            raise RunRefused(f"--max-usd {args.max_usd:.2f} เกินงบ Groq {MAX_USD_LIMIT:.2f} USD ต่อเดือน")
        check_turn_limit(args.cases, len(names))
        cases = load_cases(CASES_DIR)
        if args.skip < 0 or args.skip + args.cases > len(cases):
            raise RunRefused(f"ขอ {args.cases} เคสหลังข้าม {args.skip} แต่มีเพียง {len(cases)} เคส")
        cases = cases[args.skip:args.skip + args.cases]
        facts = runtime_facts()
        rate = worst_rate(facts.prices, facts.models)
        estimate = estimate_cost(args.cases, len(names), calls_per_turn=facts.calls_per_turn,
                                 prices=facts.prices, models=facts.models)
    except RunRefused as exc:
        print(f"ปฏิเสธ: {exc}", file=sys.stderr)
        return 2
    turn_tokens = facts.calls_per_turn * DEFAULT_TOKENS_PER_CALL
    turn_usd = turn_tokens * rate / 1_000_000
    ceiling_usd = args.max_tokens * rate / 1_000_000 + turn_usd
    credits = TAVILY_CREDITS_PER_SEARCH.get(facts.search_depth)
    worst_credits = max_searches * credits if credits is not None else "?"
    print(f"live turns: {turns} ({args.cases} เคส x {len(names)} pipeline)")
    print(f"อัตราแพงสุด: {rate} USD/ล้าน token จาก {', '.join(facts.models)}")
    print(f"ค่าประมาณ Groq (ไม่ใช่เพดานที่รับประกัน): {turns} turns x {facts.calls_per_turn} calls x {DEFAULT_TOKENS_PER_CALL} tokens "
          f"= {turns * turn_tokens} tokens = {estimate:.4f} USD")
    print(f"ค่าประมาณหนึ่ง turn: {facts.calls_per_turn} calls x {DEFAULT_TOKENS_PER_CALL} tokens "
          f"= {turn_tokens} tokens = {turn_usd:.4f} USD")
    print(f"ค่าประมาณเพดาน: --max-tokens {args.max_tokens} + หนึ่ง turn = {args.max_tokens + turn_tokens} tokens "
          f"= {ceiling_usd:.4f} USD (--max-usd {args.max_usd:.2f})")
    print(f"Tavily: ไม่รวมในค่าประมาณ USD ข้างบน; เลวร้ายสุด {max_searches} search x {credits or '?'} credit "
          f"({facts.search_depth}) = {worst_credits} credit; หยุดเมื่อครบ --max-searches {max_searches}")
    print(f"บังคับจริง: ก่อนส่งทุก call จองเงินตาม upper bound ของ payload จริง (UTF-8 bytes + max completion "
          f"tokens) ถ้ายอดที่ใช้ + ที่จองจะเกิน --max-usd {args.max_usd:.2f} จะไม่ส่ง call นั้นและหยุดรอบ")
    print("ตรวจยอดคงเหลือใน Groq console และ Tavily dashboard เองก่อนใช้ --confirm")
    if ceiling_usd > args.max_usd:
        print(f"ปฏิเสธ: ค่าประมาณเพดาน {ceiling_usd:.4f} USD เกิน --max-usd {args.max_usd:.2f} ให้ลด --max-tokens",
              file=sys.stderr)
        return 2
    if not args.confirm:
        print("ไม่มี --confirm จึงไม่เรียก API และไม่สร้าง network client")
        return 0
    budget = TokenBudget(args.max_tokens, prices=facts.prices)
    searches = SearchCounter(max_searches)
    spend = SpendGuard(args.max_usd, prices=facts.prices, max_output_tokens=facts.max_output_tokens)
    result = asyncio.run(_run(cases, names, budget, searches, output_dir, spend))
    print(f"ใช้ token {budget.used} ค่าใช้จ่ายตามราคาใน config {budget.cost:.4f} USD "
          f"(SpendGuard คิด {spend.spent:.4f} USD); "
          f"Tavily search {searches.count}/{searches.limit}")
    if result.stopped_reason:
        print(f"หยุดก่อนครบ: {result.stopped_reason}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    # console ของ Windows อาจไม่ใช่ UTF-8 ข้อความไทยจะกลายเป็น escape จึงตั้ง encoding ก่อนพิมพ์
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
