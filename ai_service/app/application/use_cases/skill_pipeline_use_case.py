"""Skill pipeline: Understand -> Retrieve/Search (+Shortlist) -> Clarify or Answer -> independent Review -> one Repair."""
import asyncio
from dataclasses import asdict, dataclass, field
from uuid import uuid4

from app.application.dtos.chat_dto import ChatRequestDTO, ChatResponseDTO
from app.application.services.candidates import budget_filter_units, candidate_record, retrieve_candidates
from app.application.services.catalog_guidance import catalog_snapshot
from app.application.services.questionnaire import BUDGET_DIMENSION, choice_support
from app.application.services.response_review import ResponseReviewService
from app.application.services.skill_response import FinalStep, StepOutcome, assemble_response
from app.application.skills.answer import web_sources
from app.application.skills.app_info import AppInfoInput, AppInfoSkill
from app.application.skills.base import SkillContext
from app.application.skills.catalog_answer import CatalogAnswerInput, CatalogAnswerSkill
from app.application.skills.clarify import ClarifyInput, ClarifySkill
from app.application.skills.converse import ConverseSkill
from app.application.skills.shortlist import ShortlistInput, ShortlistSkill
from app.application.skills.understand import UnderstandSkill
from app.application.skills.web_research import WebResearchInput, WebResearchSkill
from app.core.exceptions import AllLLMProvidersExhaustedException, DatabaseException
from app.domain.entities.app_knowledge import KnowledgeTopic
from app.domain.entities.response_review import SkillResponseReview
from app.domain.entities.search_source import SearchOutcome
from app.domain.entities.understanding import MaterialUnknown, Understanding
from app.domain.exceptions import GuidanceGenerationError

_CATALOG_MODES = {"equipment_select": "recommend", "equipment_inspect": "inspect", "equipment_compare": "compare"}
# review ใหม่หลัง repair ใช้ 1 call เสมอ
_REVIEW_CALLS = 1


async def gather_or_cancel(*awaitables):
    """เหมือน asyncio.gather แต่เมื่อชิ้นใดล้มจะยกเลิกและรอชิ้นที่ยังค้างก่อนส่ง error ออก

    gather ปกติส่ง error ชิ้นแรกออกทันทีโดยปล่อยพี่น้องทำงานต่อ งานเหล่านั้นอาจยิง provider หลัง turn ล้ม
    และหลุดจาก deadline/โควตาของ turn (cleanup ของ quota เริ่มไปแล้ว) จึงต้องเก็บให้จบใน scope เดียวกัน
    ไม่ใช้ TaskGroup เพราะห่อ error เป็น ExceptionGroup ทำให้รหัส error ที่ชั้นบนจับอยู่เปลี่ยนไป
    """
    tasks = [asyncio.ensure_future(awaitable) for awaitable in awaitables]
    try:
        return await asyncio.gather(*tasks)
    finally:
        pending = [task for task in tasks if not task.done()]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)


def select_flow(u: Understanding) -> str:
    """เลือก flow ของ deadline/logical-call ตามชนิด goal ที่ Understand ตีความ ไม่ใช่ตามคำในข้อความ"""
    kinds = {goal.kind for goal in u.goals}
    if "external_knowledge" in kinds:
        return "technical"
    if any(kind.startswith("equipment_") for kind in kinds):
        return "equipment"
    return "general"


@dataclass
class _Turn:
    request: ChatRequestDTO
    ctx: SkillContext
    knowledge: object
    session_id: str
    warming: asyncio.Task
    snapshot: list | None = None


@dataclass
class _Plan:
    understanding: Understanding
    flow: str
    steps: list[FinalStep]
    search: SearchOutcome | None = None
    # snapshot คลังที่ใช้คัดผู้สมัคร (None เมื่อ turn นี้ไม่มีงานคลัง) ใช้ตรวจ catalog_changed หลัง review
    snapshot: list | None = None
    candidates: list = field(default_factory=list)
    # ชุดผู้สมัครต่อโหมดที่คัดแล้ว ใช้ซ้ำเมื่อเปลี่ยนจากถามกลับไปตอบ โดยไม่อ่านคลังหรือ shortlist ใหม่
    sets: dict = field(default_factory=dict)
    # True เมื่อมีมิติที่ยังไม่รู้แต่ถามด้วยช้อยส์ที่อ้างสินค้าจริงไม่ได้ จึงตอบจากผู้สมัครที่มีแทน
    clarify_dropped: bool = False


class SkillPipelineUseCase:
    def __init__(self, llm, items, knowledge, search, docs, context_limits, guidance_policy,
                 interpretation_policy: dict, runtime, execution_guard=None):
        self._llm, self._items, self._knowledge, self._search, self._docs = llm, items, knowledge, search, docs
        self._limits, self._policy, self._interpretation = context_limits, guidance_policy, interpretation_policy
        self._runtime, self._guard = runtime, execution_guard
        temperature = guidance_policy.temperature
        self._understand = UnderstandSkill(llm, docs, temperature)
        self._shortlist = ShortlistSkill(llm, docs, temperature)
        self._clarify = ClarifySkill(llm, docs, temperature, policy=guidance_policy)
        self._catalog = CatalogAnswerSkill(llm, docs, temperature)
        self._app_info = AppInfoSkill(llm, docs, temperature)
        self._web = WebResearchSkill(llm, docs, temperature)
        self._converse = ConverseSkill(llm, docs, temperature)

    async def _read_catalog(self, refresh=False):
        try:
            return await self._items.get_all_items(refresh=refresh), True
        except DatabaseException:
            return [], False

    async def execute(self, request: ChatRequestDTO) -> ChatResponseDTO:
        if self._guard:
            self._guard.select_flow("general")
        if request.context and len(request.context.model_dump_json()) > self._limits.max_characters:
            raise GuidanceGenerationError("context_too_large")
        knowledge, (items, _) = await asyncio.gather(self._knowledge.get_approved_knowledge(), self._read_catalog())
        if not knowledge.topics:
            # เอกสารรุ่นเก่าไม่มี topic index ใช้บทความที่อนุมัติเป็นหัวข้อ เหมือน planner เดิม
            knowledge = type(knowledge)(knowledge.document_id, knowledge.version, knowledge.document_sha256,
                knowledge.articles, tuple(KnowledgeTopic(a.id, a.title, "approved") for a in knowledge.articles))
        labels = self._interpretation["catalog_presentation"].get("unit_labels", {})
        # ส่งหน่วยเรตจริงของ catalog ให้ Understand ผูกหน่วยงบได้เฉพาะหน่วยที่ Retrieve กรองได้จริง
        units = [{"unit": unit, "label": labels.get(unit, unit)}
                 for unit in sorted(set().union(*(item.units for item in items)))]
        ctx = SkillContext.from_request(request, self._limits, categories=catalog_snapshot(items)["categories"],
                                        knowledge_index=[asdict(topic) for topic in knowledge.topics],
                                        catalog_units=units, category_contents=self._category_contents(items))
        # อ่านคลังจริงแบบ refresh ระหว่าง Understand ให้ snapshot พร้อมใช้คัดผู้สมัครทันทีที่ตีความเสร็จ
        warming = asyncio.create_task(self._read_catalog(refresh=True))
        turn = _Turn(request, ctx, knowledge, request.session_id or uuid4().hex, warming)
        try:
            understood = await self._understand.run(ctx)
            plan = await self._plan(turn, understood.output, ensure=self._ensure_initial)
            # ตรวจงบ logical call ก่อนเขียนรอบแรก: ขั้นสุดท้ายทุกชิ้น + review ต้องพอ ไม่งั้นเสีย token เปล่า
            self._ensure_initial(len(plan.steps) + _REVIEW_CALLS)
            plan, outcomes = await self._run_initial(turn, plan)
            draft = self._assemble(turn, plan, outcomes)
            try:
                await self._review(turn, plan, draft, outcomes, recovery=True)
            except GuidanceGenerationError as rejection:
                if rejection.code != "response_quality_rejected":
                    raise
                plan, draft = await self._repair(turn, plan, rejection)
        finally:
            if not warming.done():
                warming.cancel()
            await asyncio.gather(warming, return_exceptions=True)
        await self._check_freshness(turn, plan)
        return draft

    async def _catalog_snapshot(self, turn: _Turn) -> list:
        if turn.snapshot is None:
            items, available = await turn.warming
            if not available:
                raise GuidanceGenerationError("catalog_unavailable")
            turn.snapshot = items
        return turn.snapshot

    async def _retrieve(self, turn: _Turn, u: Understanding, selections: list[bool], *, stage=None, ensure=None):
        """คืน snapshot และชุดผู้สมัครต่อโหมด: True = งานเลือกสินค้า (กรองสถานะ/งบ), False = inspect/compare (หมวดอย่างเดียว)"""
        snapshot = await self._catalog_snapshot(turn)
        cached = await self._items.get_candidate_records()
        limits = self._runtime.retrieve
        sets = {}
        for selection in selections:
            candidates = retrieve_candidates(snapshot, categories=u.categories, budget=u.budget, selection=selection)
            # record ที่ cache ยังไม่มี (เช่นสินค้าเพิ่งเข้าใน refresh นี้) คำนวณด้วยกติกาเดียวกับ repository
            records = [cached.get(item.id) or candidate_record(item, limits.description_characters)
                       for item in candidates]
            sets[selection] = (candidates, records)
        over = [key for key, (_, records) in sets.items() if len(records) > limits.max_candidates]
        if over and ensure is not None:
            # รอบแก้ต้องพอสำหรับ shortlist ทุกชุด + ขั้นสุดท้ายอย่างน้อยหนึ่งชิ้นต่อชุด + review ใหม่
            ensure(len(over) + len(sets) + _REVIEW_CALLS)

        async def shorten(key):
            # ผู้สมัครเกินเพดานให้ shortlist คัดตามความต้องการ ห้ามตัดตามลำดับ catalog เพราะจะทิ้งสินค้าที่ตรงกว่า
            candidates, records = sets[key]
            shortlist = await self._shortlist.run(ShortlistInput(u, records, limits.max_candidates), stage=stage)
            by_id = {record.id: record for record in records}
            items_by_id = {item.id: item for item in candidates}
            ids = shortlist.output.item_ids
            return [items_by_id[item_id] for item_id in ids], [by_id[item_id] for item_id in ids]

        for key, value in zip(over, await gather_or_cancel(*(shorten(key) for key in over))):
            sets[key] = value
        return snapshot, sets

    async def _run_initial(self, turn: _Turn, plan: _Plan, feedback=None, stage=None, ensure=None):
        """รันขั้นสุดท้ายรอบแรก ถ้า Clarify ทำแบบสอบถามที่อ้างสินค้าจริงไม่ได้ ให้ตอบจากข้อมูลที่มีแทน

        - Clarify รายงานว่าไม่มีผู้สมัครที่ตรงชนิดที่ขอ (เช่นขอรถตู้ในคลังที่ไม่มีรถ) -> ตอบตามจริงว่าไม่มี
        - Clarify ล้มเพราะ structured output ไม่ผ่านทั้งสองโมเดล -> ตอบโดยไม่ถามกลับ แทนการคืน 503
        ความล้มเหลวอื่น (โควตา เวลา provider ล่ม) ยังส่งต่อตามจริง ไม่ถูกกลบ
        """
        # ใช้ทั้งรอบแรกและรอบแก้: Clarify ในรอบแก้ก็รายงาน "ไม่มีผู้สมัครที่ตรง" หรือล้มได้เหมือนกัน
        ensure = ensure or self._ensure_initial
        clarifying = any(step.kind == "clarify" for step in plan.steps)
        try:
            outcomes = await self._run(plan.steps, feedback, stage=stage)
        except AllLLMProvidersExhaustedException as error:
            if not clarifying or error.code != "structured_output_invalid":
                raise
            return await self._answer_without_clarify(turn, plan, stage, ensure)
        clarify = next((outcome for outcome in outcomes if outcome.step.kind == "clarify"), None)
        if clarify is not None and clarify.result.output.no_candidate_fits:
            return await self._answer_without_clarify(turn, plan, stage, ensure)
        return plan, outcomes

    async def _answer_without_clarify(self, turn: _Turn, plan: _Plan, stage=None, ensure=None):
        plan = await self._plan(turn, plan.understanding, allow_clarify=False, reuse=plan)
        plan.clarify_dropped = True
        (ensure or self._ensure_initial)(len(plan.steps) + _REVIEW_CALLS)
        # feedback ของ review อ้างแบบสอบถามเดิม ไม่เกี่ยวกับคำตอบใหม่ จึงไม่ส่งต่อ
        return plan, await self._run(plan.steps, stage=stage)

    async def _plan(self, turn: _Turn, u: Understanding, *, stage=None, ensure=None,
                    allow_clarify: bool = True, reuse: _Plan | None = None) -> _Plan:
        flow = select_flow(u)
        if self._guard:
            self._guard.select_flow(flow)
        kinds = list(dict.fromkeys(goal.kind for goal in u.goals))
        equipment = [kind for kind in kinds if kind in _CATALOG_MODES]
        external = "external_knowledge" in kinds
        # งานเลือกสินค้าได้เฉพาะชุดที่กรองสถานะ/งบ ส่วน inspect/compare ได้ชุดหมวดอย่างเดียวเพื่อตอบได้ว่าไม่ว่าง/เกินงบ
        selections = list(dict.fromkeys(kind == "equipment_select" for kind in equipment))

        def retrieving():
            return self._retrieve(turn, u, selections, stage=stage, ensure=ensure)
        plan = _Plan(u, flow, [])
        sets = {}
        if reuse is not None:
            # เปลี่ยนจากถามกลับเป็นตอบ ใช้ผู้สมัคร/ผลค้นเดิม ไม่เสีย I/O และ shortlist ซ้ำ
            plan.snapshot, sets, plan.search = reuse.snapshot, reuse.sets, reuse.search
            equipment_retrieved = True
        else:
            equipment_retrieved = False
        # ค้นเว็บเป็น task คู่ขนานกับการอ่านคลัง เพราะไม่ขึ้นต่อกันและเป็นงานที่รอ I/O นานที่สุดของ turn
        # ใช้ task แทน gather เพื่อยกเลิกได้เมื่อฝั่งคลังล้ม (เช่นงบไม่พอ shortlist) ไม่ให้ค้นค้างโดยไม่มีใครรอผล
        searching = (asyncio.create_task(self._search.search(u.search_query, self._runtime.search.max_results))
                     if external and not equipment_retrieved else None)
        try:
            if equipment and not equipment_retrieved:
                plan.snapshot, sets = await retrieving()
            if searching is not None:
                plan.search = await searching
        finally:
            if searching is not None:
                if not searching.done():
                    searching.cancel()
                await asyncio.gather(searching, return_exceptions=True)
        # Clarify ช่วยเลือกสินค้า จึงใช้ชุดที่กรองแล้วเมื่อมีงานเลือก ช้อยส์จะไม่อ้างสินค้าที่ไม่ว่าง/เกินงบ
        plan.sets = sets
        plan.candidates, records = (sets.get(True) or sets.get(False)) if sets else ([], [])

        clarify = None
        # ถามกลับเฉพาะงานเลือกสินค้า: ถามสเปกหรือเปรียบเทียบรายการที่ระบุชื่อแล้วไม่มีอะไรให้เลือก
        # (ตัดสินจากชนิด goal ที่ Understand ตีความ ไม่ใช่จากคำในข้อความ)
        if allow_clarify and "equipment_select" in equipment:
            request = turn.request
            # คำตอบและการตอบครบของชุดคำถามก่อนผูกกับเป้าหมายเดิม เมื่อ Understand ตีความว่าเปลี่ยนเป้าหมาย
            # เป้าหมายใหม่ต้องถามมิติที่ยังไม่รู้ของตัวเองได้ (parity กับ decision.topic_changed ของ monolith)
            answered = set() if u.topic_changed else self._answered_dimensions(request)
            inputs = ClarifyInput(self._with_open_budget(u, plan.snapshot), records, answered)
            # ผู้ใช้ข้าม/ปฏิเสธ หรือแบบสอบถามของเป้าหมายเดิมครบแล้ว ห้ามถามซ้ำ ต้องตอบจากข้อมูลที่มี
            completed = request.questionnaire_complete and not u.topic_changed
            declined = u.clarification_declined or completed or request.questionnaire_skipped
            if not declined and self._clarify.should_run(inputs):
                clarify = FinalStep("clarify", "equipment_select", self._clarify, inputs)
        knowledge = turn.knowledge
        for kind in kinds:
            match kind:
                case "equipment_select" | "equipment_inspect" | "equipment_compare":
                    if clarify is not None:
                        if clarify not in plan.steps:
                            plan.steps.append(clarify)
                        continue
                    step_items, step_records = sets[kind == "equipment_select"]
                    plan.steps.append(FinalStep("catalog", kind, self._catalog, CatalogAnswerInput(
                        understanding=u, mode=_CATALOG_MODES[kind], candidates=step_records,
                        # คำถามผสมคลัง + ความรู้ภายนอกตอบรวมในคำตอบเดียวพร้อมอ้างแหล่งเว็บ
                        search=plan.search, max_items=self._policy.max_items,
                        presentation=self._presentation(u, step_items), items=step_items,
                        app_answered_separately="app_info" in kinds,
                        answer_web_part=external and bool(web_sources(plan.search)))))
                case "external_knowledge":
                    if equipment and clarify is None:
                        continue
                    plan.steps.append(FinalStep("web", kind, self._web, WebResearchInput(u, plan.search)))
                case "app_info":
                    # ส่งเฉพาะบทความที่อนุมัติแล้ว หัวข้อที่ยังไม่อนุมัติส่งเฉพาะที่ goal ชี้ถึง (รหัส/ชื่อจาก knowledge index)
                    plan.steps.append(FinalStep("app_info", kind, self._app_info, AppInfoInput(
                        understanding=u, articles=self._articles(knowledge),
                        unverified_topics=self._targeted_unverified(u, knowledge))))
                case "social" | "out_of_scope":
                    if not any(step.kind == "converse" for step in plan.steps):
                        plan.steps.append(FinalStep("converse", kind, self._converse, u))
        return plan

    @staticmethod
    def _category_contents(items, limit: int = 5) -> dict[str, list[str]]:
        """ชื่อสินค้าที่ว่างในแต่ละหมวด (ไม่เกิน limit ต่อหมวด) อ่านจากคลังจริงทุกครั้ง ไม่ฝังรายการไว้ในโค้ด"""
        contents: dict[str, list[str]] = {}
        for item in items:
            if item.is_available and len(contents.setdefault(item.category, [])) < limit:
                contents[item.category].append(item.name)
        return {category: names for category, names in contents.items() if names}

    def _presentation(self, u: Understanding, items) -> dict:
        """ราคาที่แสดงใช้หน่วยงบที่ผู้ใช้ระบุเมื่อคลังมีหน่วยนั้น (กติกาเดียวกับ monolith) ไม่งั้นใช้เรตหลัก"""
        presentation = self._interpretation["catalog_presentation"]
        offered = set().union(*(item.units for item in items)) if items else set()
        unit = next((unit for unit in (u.budget.units if u.budget else []) if unit in offered), None)
        return {**presentation, "preferred_unit": unit} if unit else presentation

    @staticmethod
    def _with_open_budget(u: Understanding, snapshot) -> Understanding:
        """งบที่ไม่มีหน่วยจริงใน catalog กรองไม่ได้ ให้ถือว่าช่วงเวลาของงบยังไม่รู้ เพื่อให้ Clarify ถามงบตาม policy"""
        if (u.budget is None or snapshot is None
                or not any(goal.kind == "equipment_select" for goal in u.goals)
                or any(unknown.dimension == BUDGET_DIMENSION for unknown in u.material_unknowns)):
            return u
        pool = retrieve_candidates(snapshot, categories=u.categories, budget=None)
        if budget_filter_units(pool, u.budget):
            return u
        unknown = MaterialUnknown(dimension=BUDGET_DIMENSION, why_it_changes_the_answer=(
            "งบที่ระบุยังไม่บอกช่วงเวลาที่ตรงกับเรตของสินค้า จึงยังเทียบราคากับงบไม่ได้"))
        return u.model_copy(update={"material_unknowns": [*u.material_unknowns, unknown]})

    @staticmethod
    def _targeted_unverified(u: Understanding, knowledge) -> list[str]:
        # จับคู่ target กับรหัสหรือชื่อหัวข้อแบบตรงตัว (protocol ของ knowledge index ที่ Understand เห็น) ไม่ใช่ keyword
        targets = {(goal.target or "").strip() for goal in u.goals if goal.kind == "app_info"} - {""}
        return [topic.title for topic in knowledge.topics
                if topic.status != "approved" and (topic.id in targets or topic.title.strip() in targets)]

    @staticmethod
    def _articles(knowledge) -> list[dict]:
        return [{"id": article.id, "title": article.title, "content": article.content}
                for article in knowledge.articles]

    @staticmethod
    def _answered_dimensions(request) -> set[str]:
        # context จาก pipeline ใดก็ได้ใช้ QuestionStep รูปเดียวกัน จับคู่คำตอบด้วยรหัสคำถามเท่านั้น
        if not request.context:
            return set()
        answered = {answer.question_id for answer in request.questionnaire_answers}
        return {question.dimension for question in request.context.questions if question.id in answered}

    async def _run(self, steps: list[FinalStep], feedback=None, stage=None) -> list[StepOutcome]:
        # หลาย goal เขียนคู่ขนานแล้วรวมตามลำดับ goal; ทุกชิ้นยังผ่าน review ชุดเดียวกัน
        results = await gather_or_cancel(*(step.skill.run(step.inputs, feedback, stage=stage) for step in steps))
        return [StepOutcome(step, result) for step, result in zip(steps, results)]

    def _assemble(self, turn: _Turn, plan: _Plan, outcomes: list[StepOutcome]) -> ChatResponseDTO:
        return assemble_response(session_id=turn.session_id, understanding=plan.understanding, flow=plan.flow,
                                 outcomes=outcomes, articles={a.id: a for a in turn.knowledge.articles},
                                 search=plan.search, presentation=self._presentation(plan.understanding, plan.snapshot or []),
                                 unavailable_notice=self._interpretation["unavailable_notice"])

    async def _review(self, turn: _Turn, plan: _Plan, draft, outcomes: list[StepOutcome], *, recovery: bool):
        writers = [outcome.result.provenance for outcome in outcomes]
        criteria = "\n\n".join(dict.fromkeys(self._docs.skill(step.skill.skill_id).review_criteria
                                             for step in plan.steps))
        service = ResponseReviewService(self._llm, self._interpretation["review_instruction"] + "\n\n" + criteria,
                                        self._policy.temperature, self._limits,
                                        choice_policy=self._policy.choice_policy, review_schema=SkillResponseReview)
        final = plan.steps[0]
        # ให้ cascade จองโควตารอบแก้ตามขนาด prompt ของขั้นสุดท้ายจริง ก่อนรู้ผล review
        recovery_request = final.skill.request(final.inputs, feedback={}) if recovery else None
        articles = self._articles(turn.knowledge) if any(s.kind == "app_info" for s in plan.steps) else []
        web = [{"id": key, **source.model_dump(mode="json")} for key, source in web_sources(plan.search).items()]
        if plan.snapshot is None:
            # ไม่มีงานคลังใน turn นี้ ผู้ตรวจต้องการเพียงหมวดที่มีจริงเพื่อตัดสินขอบเขต
            catalog, scope = [], {"catalog_summary": {"categories": turn.ctx.categories}}
        else:
            clarifying = any(step.kind == "clarify" for step in plan.steps)
            # แบบสอบถามตรวจกับผู้สมัครที่ช้อยส์อ้าง ส่วนคำตอบตรวจกับคลังทั้งชุดเพื่อจับคำอ้างเรื่องทั้งร้าน
            catalog, scope = (plan.candidates if clarifying else plan.snapshot), {}
        # ช้อยส์ใน DTO ไม่มี supporting_item_ids ส่งแผนที่ช้อยส์ -> สินค้าเป็นหลักฐานส่วนตัวให้ผู้ตรวจตรวจตามเกณฑ์ Clarify
        clarify = next((o for o in outcomes if o.step.kind == "clarify"), None)
        choices = choice_support(clarify.result.output.questions, draft.questions) if clarify else None
        u = plan.understanding
        # unknown มีความหมายเฉพาะงานช่วยเลือก (inspect/compare/แอป ไม่มีอะไรให้ถามกลับ) จึงส่งให้ผู้ตรวจเฉพาะกรณีนั้น
        selecting = any(goal.kind == "equipment_select" for goal in u.goals)
        unknowns = [unknown.dimension for unknown in u.material_unknowns] if selecting else []
        asking = any(step.kind == "clarify" for step in plan.steps)
        # ไม่ถามทั้งที่ยังมี unknown: ถามด้วยช้อยส์ที่อ้างของจริงไม่ได้ (ผู้สมัครน้อย/ไม่ตรง) จึงตอบจากของที่มีโดยตั้งใจ
        unasked = not asking and (plan.clarify_dropped or (unknowns and not u.clarification_declined))
        plan_context = {"restated_need": u.restated_need,
                        "known_facts": [{"dimension": f.dimension, "value": f.value} for f in [*u.known_facts, *u.constraints]],
                        "material_unknowns": unknowns,
                        "clarification_declined": u.clarification_declined, "max_items": self._policy.max_items,
                        "catalog_is_the_whole_shop": plan.snapshot is not None,
                        # บอกผู้ตรวจว่าทำไมจึงถามหรือไม่ถาม: ถามได้เฉพาะคำถามที่มีสินค้าจริงรองรับช้อยส์
                        "response_strategy": ("ask" if asking else "answer_without_questions" if unasked else "answer")}
        try:
            await service.execute(turn.request, draft, writers, catalog, articles, web, plan_context=plan_context,
                                  recovery_request=recovery_request, choice_evidence=choices, **scope)
        except GuidanceGenerationError as rejection:
            if not self._social_rejection_is_tolerable(plan, rejection):
                raise

    # เกณฑ์ที่ใช้กับคำทักทาย/ข้อความไม่ชัดไม่ได้ (คำตอบสั้นเชิงสังคมไม่มีอะไรต้อง "ครบ" หรือถามต่อ)
    # request_understood ยังปัดตกเสมอ: เป็นด่านที่จับกรณี Understand ตีความคำขอเช่าผิดเป็นคำทักทาย
    _SOCIAL_TOLERATED_CHECKS = frozenset({"relevance", "completeness", "followups", "context", "choice_equivalence"})

    def _social_rejection_is_tolerable(self, plan: _Plan, rejection: GuidanceGenerationError) -> bool:
        """เจ้าของกำหนด (2026-11-30) ว่าคำตอบทักทายไม่ต้องถูกปัดตกด้วยเกณฑ์ความครบถ้วน

        ยังผ่าน review อิสระทุกครั้ง และยังปัดตกเมื่อใช้น้ำเสียงระบุเพศหรืออ้างข้อเท็จจริง (grounding)
        ใช้เฉพาะ turn ที่มีแต่ goal social ส่วนงานสินค้า แอป และการปฏิเสธยังใช้เกณฑ์เต็ม
        """
        if rejection.code != "response_quality_rejected":
            return False
        if {goal.kind for goal in plan.understanding.goals} != {"social"}:
            return False
        if any(step.kind != "converse" for step in plan.steps):
            return False
        review = getattr(rejection, "review", None) or {}
        failed = {a.get("check") for a in review.get("assessments", []) if not a.get("passed")}
        issue_kinds = {issue.get("kind") for issue in review.get("issues", [])}
        return failed <= self._SOCIAL_TOLERATED_CHECKS and not issue_kinds & {"neutral_voice", "grounding"}

    def _ensure_initial(self, needed: int) -> None:
        remaining = self._guard.remaining_logical_calls() if self._guard else None
        if remaining is not None and remaining < needed:
            # รอบแรกทำไม่ครบ (หลาย goal / shortlist + review) หยุดก่อนเรียกโมเดล ดีกว่าเสีย token แล้วล้มกลางทาง
            raise GuidanceGenerationError("logical_call_budget_insufficient")

    def _ensure_budget(self, needed: int, rejection: GuidanceGenerationError) -> None:
        remaining = self._guard.remaining_logical_calls() if self._guard else None
        if remaining is not None and remaining < needed:
            # งบไม่พอทำ repair ให้ครบพร้อม review ใหม่ ห้ามเผยแพร่ร่างที่ตรวจไม่ผ่าน คืน error เดิมตามจริง
            raise rejection

    async def _repair(self, turn: _Turn, plan: _Plan, rejection: GuidanceGenerationError):
        review = getattr(rejection, "review", None) or {}
        misread = any(assessment.get("check") == "request_understood" and not assessment.get("passed")
                      for assessment in review.get("assessments", []))
        feedback = review
        if misread:
            # Understand ใหม่ + ขั้นสุดท้ายแต่ละชิ้น + review ใหม่ ต้องพอทั้งหมดก่อนเริ่ม
            self._ensure_budget(1 + len(plan.steps) + _REVIEW_CALLS, rejection)
            understood = await self._understand.run(turn.ctx, feedback=review, stage="repair")
            try:
                # ทุกการเรียกในรอบแก้ใช้ stage repair เพื่อให้ SSE ไม่ย้อนกลับไป planning และ cascade ใช้โควตารอบแก้
                plan = await self._plan(turn, understood.output, stage="repair",
                                        ensure=lambda needed: self._ensure_budget(needed, rejection))
            except AllLLMProvidersExhaustedException as error:
                # flow ใหม่มีเพดานต่ำกว่าที่ใช้ไปแล้ว ถือว่างบไม่พอ ไม่ใช่ความล้มเหลวของ provider
                if error.code != "logical_call_budget_exceeded":
                    raise
                raise rejection from None
            # flow ใหม่อาจลดเพดาน logical call จึงตรวจงบอีกครั้งตามจำนวนขั้นสุดท้ายของแผนใหม่
            self._ensure_budget(len(plan.steps) + _REVIEW_CALLS, rejection)
            # ขั้นสุดท้ายได้ input ใหม่จากความเข้าใจใหม่แล้ว feedback ของร่างเดิมไม่เกี่ยวกับ input นี้
            feedback = None
        else:
            self._ensure_budget(len(plan.steps) + _REVIEW_CALLS, rejection)
        plan, outcomes = await self._run_initial(turn, plan, feedback, stage="repair",
                                                 ensure=lambda needed: self._ensure_budget(needed, rejection))
        draft = self._assemble(turn, plan, outcomes)
        # repair ได้ 1 รอบ ตรวจใหม่ครั้งเดียวโดยผู้ตรวจที่ไม่ใช่ผู้แก้ ถ้าไม่ผ่านให้ error ส่งต่อออกไป
        await self._review(turn, plan, draft, outcomes, recovery=False)
        return plan, draft

    async def _check_freshness(self, turn: _Turn, plan: _Plan):
        if (await self._knowledge.get_approved_knowledge()).document_sha256 != turn.knowledge.document_sha256:
            raise GuidanceGenerationError("knowledge_changed")
        if plan.snapshot is not None:
            # คำตอบและช้อยส์อ้างสินค้าจาก snapshot ก่อน review ถ้าคลังเปลี่ยนระหว่างนั้นต้องไม่เผยแพร่
            fresh = catalog_snapshot(await self._items.get_all_items(refresh=True))
            original = catalog_snapshot(plan.snapshot)
            if {i["id"]: i for i in fresh["items"]} != {i["id"]: i for i in original["items"]}:
                raise GuidanceGenerationError("catalog_changed")
