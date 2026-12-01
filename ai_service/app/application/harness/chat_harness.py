"""Chat harness: Understand -> (ค้นเว็บเมื่อจำเป็น) -> Answer -> Review อิสระ -> แก้หนึ่งรอบเมื่อมีข้อเสนอแก้

กติกาเผยแพร่ (เจ้าของกำหนด 2026-12-01):
- ผู้ตรวจไม่พบปัญหา -> เผยแพร่ร่างแรก
- พบปัญหา -> แก้หนึ่งรอบแล้วตรวจใหม่
- ปัดตก (ไม่เผยแพร่) เฉพาะร่างที่ยังมีข้อเท็จจริงผิดหรือนโยบายที่แต่งขึ้น ปัญหาอื่น (ตอบไม่ครบ น้ำเสียง
  ทางเลือกไม่ครบ) ส่งกลับให้แก้หนึ่งรอบแล้วเผยแพร่ เพื่อไม่ให้ผู้ใช้ได้ error แทนคำตอบที่ถูกต้อง
"""
import asyncio
from uuid import uuid4

from app.application.dtos.chat_dto import ChatRequestDTO, ChatResponseDTO
from app.application.harness.assembly import assemble, ordered_picks, select_flow
from app.application.harness.checks import (clean_reply, clean_user_text, fold_text, listing_claims, mentions,
                                            statement_containing,
                                            unverified_amounts)
from app.application.harness.coverage_checks import automatic_issues
from app.application.harness.evidence import (TurnEvidence, approved_articles, budget_units, catalog_view,
                                              conversation_view, presentation_for)
from app.application.harness.steps import AnswerStep, ClaimCheckStep, ReviewStep, StepResult, UnderstandStep
from app.application.services.conversation_context import ContextLimits
from app.core.exceptions import AllLLMProvidersExhaustedException, DatabaseException
from app.domain.entities.item import Item
from app.domain.entities.search_source import SearchOutcome
from app.domain.entities.turn import (AnswerDraft, ClaimFindings, QuestionCoverage, ReviewIssue, ReviewVerdict,
                                      TurnUnderstanding)
from app.domain.exceptions import GuidanceGenerationError
from app.domain.interfaces.chat_diagnostics import record_diagnostic

# งานของ turn -> เอกสาร skill ที่ต่อท้ายกติกากลางของผู้เขียนและผู้ตรวจ
_TASK_SKILLS = {"catalog": "catalog", "app_help": "app_help", "web_research": "web_research", "converse": "converse"}
# รอบแก้ใช้ 2 logical call เสมอ: เขียนใหม่หนึ่งครั้งและตรวจใหม่หนึ่งครั้ง
_REPAIR_CALLS = 2
# ชื่อสินค้าต่อหมวดที่ขั้นเข้าใจคำถามเห็น พอให้รู้ว่าหมวดมีของชนิดใด โดยไม่ส่งรายละเอียดทั้งร้าน
_OVERVIEW_NAMES_PER_CATEGORY = 8
# ใช้เทียบร่างแรกกับร่างที่แก้ทีละชั้น: ปัญหาที่ปัดตก > เนื้อหาที่ขาด (ไม่ตอบคำถาม/ไม่มีทางเลือก) > เรื่องรูปแบบ
# ไม่รวมเป็นคะแนนเดียว เพราะปัญหารูปแบบหลายข้อจะหนักกว่าคำถามที่ไม่ได้ตอบได้ (code review 2026-12-01)
_MISSING_CONTENT_ISSUES = frozenset({"unanswered_question", "missing_alternatives"})
_MINOR_WEIGHTS = {"irrelevant_item": 2, "voice": 1, "unclear": 1}
# การ์ดที่ถูกตัดเพราะข้อความไม่เอ่ยชื่อ = คำแนะนำหายไปจากคำตอบ จึงนับเป็นเนื้อหาที่ขาดเท่าการไม่ตอบคำถาม
_UNNAMED_CARDS_PROBLEM = "Listings were chosen as cards but the reply never names them, so their cards were removed: "


def _severity(verdict: ReviewVerdict) -> tuple[int, int, int]:
    missing = sum(not entry.answered for entry in verdict.coverage)
    minor = 0
    for issue in verdict.issues:
        if issue.kind in _MISSING_CONTENT_ISSUES or issue.problem.startswith(_UNNAMED_CARDS_PROBLEM):
            missing += 1
        else:
            minor += _MINOR_WEIGHTS.get(issue.kind, 0)
    return len(verdict.blocking), missing, minor


# ป้ายของ issue ที่มาจากขั้นตรวจคำอ้าง ใช้หาคำอ้างเดิมเพื่อตรวจซ้ำในร่างที่แก้
_CLAIM_PREFIX = "Listing claim not supported - "


def _claim_issues(findings: ClaimFindings, answer: str) -> list[ReviewIssue]:
    """คำอ้างเกินประกาศเป็น wrong_fact ตามกติกาเผยแพร่ ทิ้ง finding ที่ quote ไม่อยู่ในร่างจริง (โมเดลถอดความ)
    เพื่อไม่ให้รอบแก้ไล่แก้ข้อความที่ไม่มีอยู่"""
    text = fold_text(answer)
    return [ReviewIssue(kind="wrong_fact", quote=claim.quote,
                        problem=f"{_CLAIM_PREFIX}{claim.listing}: {claim.problem}",
                        fix=f"Describe {claim.listing} only with what its listing states, "
                            "or say the listing does not state it.")
            for claim in findings.unsupported if fold_text(claim.quote) in text]


def _unnamed_cards_issue(names: list[str]) -> ReviewIssue:
    return ReviewIssue(kind="unclear", quote="", problem=_UNNAMED_CARDS_PROBLEM + ", ".join(names),
                       fix="Name each listing you recommend in the reply with its exact name and why it fits the "
                           "need, or leave it out of items if it does not fit.")


class ChatHarness:
    def __init__(self, llm, items, knowledge, search, docs, context_limits: ContextLimits, *, presentation: dict,
                 max_items: int, temperature: float, catalog_limit: int, search_results: int,
                 execution_guard=None, claim_check: bool = True, max_alternatives: int = 2):
        self._items, self._knowledge, self._search = items, knowledge, search
        self._limits, self._presentation = context_limits, presentation
        self._max_items, self._catalog_limit, self._search_results = max_items, catalog_limit, search_results
        self._guard = execution_guard
        self._understand = UnderstandStep(llm, docs, temperature)
        self._answer = AnswerStep(llm, docs, temperature, max_items)
        self._max_alternatives = max_alternatives
        self._review = ReviewStep(llm, docs, temperature)
        self._claims = ClaimCheckStep(llm, docs, temperature)
        self._claim_check = claim_check

    # ---------- ข้อมูลของ turn ----------

    async def _read_catalog(self, refresh: bool = False) -> tuple[list[Item], bool]:
        try:
            return await self._items.get_all_items(refresh=refresh), True
        except DatabaseException:
            return [], False

    def _overview(self, items: list[Item]) -> dict:
        categories: dict[str, list[str]] = {}
        for item in sorted(items, key=lambda entry: not entry.is_available):
            names = categories.setdefault(item.category, [])
            if len(names) < _OVERVIEW_NAMES_PER_CATEGORY:
                names.append(item.name)
        labels = self._presentation.get("unit_labels", {})
        units = sorted(set().union(*(item.units for item in items))) if items else []
        return {"categories": [{"name": name, "items": names} for name, names in categories.items()],
                "rate_units": [{"unit": unit, "label": labels.get(unit, unit)} for unit in units]}

    @staticmethod
    def _normalize(understanding: TurnUnderstanding) -> TurnUnderstanding:
        """เติมค่าที่ขาดแบบ deterministic แทนการปฏิเสธผลตีความ (การปฏิเสธเคยทำให้ทั้ง turn ล้ม)"""
        tasks = list(dict.fromkeys(understanding.tasks))
        query = (understanding.search_query or "").strip() or None
        if "web_research" in tasks and query is None:
            query = understanding.restated_need
        if "web_research" not in tasks:
            query = None
        return understanding.model_copy(update={"tasks": tasks, "search_query": query})

    async def _web(self, understanding: TurnUnderstanding) -> SearchOutcome | None:
        if "web_research" not in understanding.tasks or not understanding.search_query:
            return None
        return await self._search.search(understanding.search_query, self._search_results)

    # ---------- payload ของแต่ละขั้น ----------

    @staticmethod
    def _budget_view(understanding: TurnUnderstanding, evidence: TurnEvidence) -> dict | None:
        """งบของ turn: basis บอกว่า within_budget ของแต่ละประกาศเทียบกับอะไร (ต่อหน่วย / ยอดรวมตามระยะเวลา /
        หน่วยที่ประกาศไม่มีเรต / ไม่รู้ช่วงเวลา) งบไม่บอกช่วงเวลามีรายชื่อที่อยู่ในงบแยกตามช่วงเวลาให้แสดงทั้งสองแบบ"""
        budget = understanding.budget
        if budget is None:
            return None
        fits = evidence.fits_by_period()
        return {"maximum": budget.maximum, "units": budget.units, "basis": evidence.budget_basis(),
                **({"fits_by_period": fits} if fits is not None else {})}

    def _answer_payload(self, request, conversation, understanding: TurnUnderstanding, evidence: TurnEvidence,
                        whole_shop: bool) -> dict:
        return {
            "current_message": request.effective_message,
            "conversation": conversation,
            "restated_need": understanding.restated_need,
            "questions_to_answer": understanding.questions,
            "wanted": understanding.wanted,
            "budget": self._budget_view(understanding, evidence),
            "rental_length": (understanding.rental_length.model_dump() if understanding.rental_length else None),
            "catalog": {"is_whole_shop": whole_shop, "unavailable": evidence.catalog_unavailable,
                        "items": evidence.item_records()},
            "app_articles": evidence.article_records(),
            "topics_without_approved_answer": evidence.unapproved_topics,
            "web": evidence.web_payload(),
            "max_items": self._max_items,
        }

    def _review_payload(self, request, conversation, understanding: TurnUnderstanding, evidence: TurnEvidence,
                        draft: AnswerDraft, whole_shop: bool) -> dict:
        names = {item.id: item.name for item in evidence.items}
        items = {item.id: item for item in evidence.items}
        return {
            "current_message": request.effective_message,
            "conversation": conversation,
            "questions_to_answer": understanding.questions,
            # งบและระยะเวลาชุดเดียวกับที่ผู้เขียนเห็น ผู้ตรวจจึงเทียบคำว่า "อยู่ในงบ" กับผลคำนวณจริงได้
            "budget": self._budget_view(understanding, evidence),
            "rental_length": (understanding.rental_length.model_dump() if understanding.rental_length else None),
            "draft": {
                "answer": draft.answer,
                "items": [{"item_id": pick.item_id, "name": names[pick.item_id], "match": pick.match,
                           "reason": pick.reason} for pick in draft.items],
                "knowledge_ids": draft.knowledge_ids, "search_ids": draft.search_ids,
                "suggested_replies": draft.suggested_replies,
            },
            "evidence": {"catalog_is_whole_shop": whole_shop, "catalog_unavailable": evidence.catalog_unavailable,
                         "catalog": evidence.item_records(),
                         "app_articles": evidence.article_records(),
                         "topics_without_approved_answer": evidence.unapproved_topics,
                         "web": evidence.web_payload()},
            # หลักฐานประกอบจากการตรวจ deterministic ผู้ตรวจเป็นผู้ตัดสินว่าเป็นข้อเท็จจริงผิดหรือไม่
            "automatic_checks": {
                "amounts_not_found_in_evidence": unverified_amounts(
                    draft.answer, evidence.evidence_numbers(request), evidence.rates()),
                # ประโยคที่พูดถึงสินค้าแต่ละชิ้นคู่กับคำอธิบายในประกาศ ให้ผู้ตรวจจับสเปก/สภาพที่ประกาศไม่ได้ระบุหรือขัดกัน
                "listing_claims": listing_claims(draft.answer, [
                    {"name": names[pick.item_id], "description": items[pick.item_id].description,
                     "damage_terms": items[pick.item_id].damage_terms} for pick in draft.items],
                    catalog_names=list(names.values())),
                # ผู้ใช้ไม่ได้บอกว่างบเป็นต่อชั่วโมงหรือต่อวัน ร่างที่ระบุช่วงเวลาเองถือว่าเดา
                "budget_period_stated_by_user": (None if understanding.budget is None
                                                 else evidence.budget_basis() != "period_unknown")},
        }

    # ---------- turn ----------

    async def execute(self, request: ChatRequestDTO) -> ChatResponseDTO:
        if self._guard:
            self._guard.select_flow("general")
        if request.context and len(request.context.model_dump_json()) > self._limits.max_characters:
            raise GuidanceGenerationError("context_too_large")
        knowledge, (cached, cached_ok) = await asyncio.gather(self._knowledge.get_approved_knowledge(),
                                                              self._read_catalog())
        conversation = conversation_view(request, self._limits)
        articles, pending = approved_articles(knowledge)
        # อ่านคลังจริงแบบ refresh คู่ขนานกับขั้นเข้าใจคำถาม ให้คำตอบใช้ราคา/สถานะล่าสุด
        warming = asyncio.create_task(self._read_catalog(refresh=True))
        try:
            if not cached_ok:
                # cache อ่านไม่ได้ชั่วคราว ถ้าไม่รอ refresh ขั้นเข้าใจจะไม่มีหมวดและหน่วยเรตให้ผูก งบและระยะเวลาจะหายไป
                refreshed, refreshed_ok = await warming
                cached = refreshed if refreshed_ok else cached
            categories = tuple(dict.fromkeys(item.category for item in cached if item.category.strip()))
            units = tuple(sorted(set().union(*(item.units for item in cached)))) if cached else ()
            understood = await self._understand.run({
                "current_message": request.effective_message,
                "conversation": conversation,
                "catalog_overview": self._overview(cached),
                "app_topics": [article.title for article in articles],
            }, categories, units)
            understanding = self._normalize(understood.output)
            if self._guard:
                self._guard.select_flow(select_flow(understanding))
            (snapshot, available), search = await asyncio.gather(warming, self._web(understanding))
        finally:
            if not warming.done():
                warming.cancel()
            await asyncio.gather(warming, return_exceptions=True)
        from_cache = False
        if not available and cached_ok:
            # refresh ล้มแต่ cache ของคลังจริงอ่านได้ ตอบจาก cache แทนการตอบ error ทั้ง turn (เป็นข้อมูลจริง ไม่ใช่ mock)
            snapshot, available, from_cache = cached, True, True
        if not available:
            if "catalog" in understanding.tasks:
                raise GuidanceGenerationError("catalog_unavailable")
            snapshot = []
        referenced = request.context.referenced_item_ids if request.context else []
        view = catalog_view(snapshot, understanding, self._catalog_limit, referenced_ids=referenced,
                            message=request.effective_message or "")
        evidence = TurnEvidence(items=view, articles=articles, unapproved_topics=pending,
                                presentation=presentation_for(self._presentation, understanding.budget, view,
                                                              understanding.rental_length),
                                budget=understanding.budget, search=search,
                                filter_units=budget_units(view, understanding.budget),
                                length=understanding.rental_length, catalog_unavailable=not available)
        # คลังอ่านไม่ได้ รายการว่างไม่ใช่ทั้งร้าน มิฉะนั้นผู้เขียนจะตอบว่าร้านไม่มีของ
        whole_shop = available and len(view) == len(snapshot)
        draft = await self._write_and_review(request, conversation, understanding, evidence, whole_shop)
        fresh = await self._check_freshness(knowledge, draft, evidence, from_cache=from_cache)
        return assemble(session_id=request.session_id or uuid4().hex, understanding=understanding, draft=draft,
                        evidence=evidence, fresh_items=fresh)

    async def _write_and_review(self, request, conversation, understanding, evidence, whole_shop) -> AnswerDraft:
        skills = [_TASK_SKILLS[task] for task in understanding.tasks]
        payload = self._answer_payload(request, conversation, understanding, evidence, whole_shop)
        ids = {"item_ids": evidence.item_ids,
               "available_ids": frozenset(item.id for item in evidence.items if item.is_available),
               "article_ids": evidence.article_ids, "web_ids": tuple(evidence.web)}
        first, first_extra = self._tidy(await self._answer.run(self._answer.request(payload, skills, ids)),
                                        evidence, self._max_alternatives)
        # ให้ cascade จองโควตารอบแก้ไว้ก่อนรู้ผลตรวจ ด้วย prompt ที่ใหญ่ราวรอบแก้จริง
        recovery = self._answer.request(payload, skills, ids,
                                        feedback=self._feedback_reserve(understanding, first.output))
        verdict = await self._check(request, conversation, understanding, evidence, first, whole_shop, skills,
                                    recovery, first_extra)
        if not verdict.needs_repair:
            return first.output
        remaining = self._guard.remaining_logical_calls() if self._guard else None
        if remaining is not None and remaining < _REPAIR_CALLS:
            return self._accept_or_reject(first.output, verdict)
        feedback = {**verdict.feedback(), "previous_draft": first.output.model_dump(mode="json")}
        # ขั้นตรวจคำอ้างรันเฉพาะร่างแรก เพื่อให้ทั้ง turn อยู่ในเพดาน logical call ของ runtime (6)
        # ร่างที่แก้ยังถูกนับว่าผิดถ้าคำอ้างเดิมยังอยู่ ส่วนคำอ้างใหม่ในร่างที่แก้เหลือผู้ตรวจหลักเป็นด่าน
        # เทียบทั้งประโยคเดิมที่มีคำอ้าง ไม่ใช่แค่ quote: ร่างที่แก้อาจใช้คำเดิมในประโยคปฏิเสธ
        # ("ประกาศไม่ได้ระบุว่ากล้องใช้งานได้ปกติ") ซึ่งถูกต้องแล้ว (final review ข้อ 4)
        found = [(issue, statement_containing(first.output.answer, issue.quote)) for issue in verdict.issues
                 if issue.problem.startswith(_CLAIM_PREFIX)]
        try:
            second, second_extra = self._tidy(await self._answer.run(
                self._answer.request(payload, skills, ids, feedback=feedback), repair=True), evidence,
                self._max_alternatives)
            second_verdict = await self._check(request, conversation, understanding, evidence, second, whole_shop,
                                               skills, None, second_extra, earlier_claims=found)
        except (AllLLMProvidersExhaustedException, GuidanceGenerationError):
            # รอบแก้ทำไม่สำเร็จ ร่างแรกที่ไม่มีข้อเท็จจริงผิดยังเผยแพร่ได้ ถ้ามีต้องรายงาน error ตามจริง
            if verdict.blocking:
                raise
            return first.output
        if not second_verdict.blocking:
            # live 2026-12-01: รอบแก้เขียน "รายการต่อไปนี้อยู่ในงบ" แล้วไม่มีรายการ แต่ถูกเผยแพร่เพราะไม่มีปัญหาที่ปัดตก
            # จึงเลือกร่างที่ผู้ตรวจพบปัญหาน้อยกว่า เมื่อร่างแรกก็ไม่มีข้อเท็จจริงผิด
            if not verdict.blocking and _severity(verdict) < _severity(second_verdict):
                return first.output
            return second.output
        if not verdict.blocking:
            # ร่างที่แก้แล้วกลับมีข้อเท็จจริงผิด ร่างแรกที่ไม่มีปัญหาร้ายแรงจึงปลอดภัยกว่า
            return first.output
        return self._accept_or_reject(second.output, second_verdict)

    async def _check(self, request, conversation, understanding, evidence, written: StepResult, whole_shop, skills,
                     recovery, extra: list[ReviewIssue],
                     earlier_claims: list[tuple[ReviewIssue, str]] | None = None) -> ReviewVerdict:
        payload = self._review_payload(request, conversation, understanding, evidence, written.output, whole_shop)
        review_request = self._review.request(payload, skills)
        if earlier_claims is not None:
            reviewed = await self._review.run(review_request, written.provenance, recovery)
            text = fold_text(written.output.answer)
            carried = [issue for issue, statement in earlier_claims if fold_text(statement) in text]
            verdict = reviewed.output.model_copy(update={"issues": [*reviewed.output.issues, *carried]})
            return self._finish_verdict(verdict, understanding, evidence, written, reviewed, extra)
        claims = payload["automatic_checks"]["listing_claims"] if self._claims_affordable() else []
        if not claims:
            reviewed = await self._review.run(review_request, written.provenance, recovery)
            return self._finish_verdict(reviewed.output, understanding, evidence, written, reviewed, extra)
        # ตรวจคำอ้างพร้อมผู้ตรวจหลักเพื่อไม่เพิ่มเวลารอ ถ้าผู้ตรวจหลักล้ม ยกเลิกงานตรวจคำอ้างก่อนส่ง error ต่อ
        # เพื่อไม่ให้มี call ค้างหลังจบ turn (final review ข้อ 2)
        checking = asyncio.create_task(self._check_claims(claims, written.provenance))
        try:
            reviewed = await self._review.run(review_request, written.provenance, recovery)
        except BaseException:
            checking.cancel()
            await asyncio.gather(checking, return_exceptions=True)
            raise
        findings = await checking
        verdict = reviewed.output
        if findings is not None:
            verdict = verdict.model_copy(update={"issues": [*verdict.issues,
                                                            *_claim_issues(findings, written.output.answer)]})
        return self._finish_verdict(verdict, understanding, evidence, written, reviewed, extra)

    def _claims_affordable(self) -> bool:
        """ตรวจคำอ้างเมื่อยังเหลือ call พอสำหรับผู้ตรวจ ขั้นตรวจคำอ้าง และรอบแก้ทั้งรอบ (final review ข้อ 7)
        flow general มี 5 call ถ้าตรวจคำอ้างจะไม่เหลือรอบแก้ ปัญหาที่แก้ได้จะถูกเผยแพร่ทั้งอย่างนั้น"""
        if not self._claim_check:
            return False
        remaining = self._guard.remaining_logical_calls() if self._guard else None
        return remaining is None or remaining >= 2 + _REPAIR_CALLS

    async def _check_claims(self, claims: list[dict], writer) -> ClaimFindings | None:
        """ขั้นตรวจคำอ้างเป็นด่านเสริม ผู้ตรวจหลักยังเห็น listing_claims อยู่ ถ้าล้มให้ทั้ง turn เดินต่อ"""
        try:
            return (await self._claims.run(self._claims.request(claims), writer)).output
        except (AllLLMProvidersExhaustedException, GuidanceGenerationError) as error:
            record_diagnostic("review", error_code=getattr(error, "code", None))
            return None

    @staticmethod
    def _finish_verdict(verdict: ReviewVerdict, understanding, evidence, written: StepResult, reviewed: StepResult,
                        extra: list[ReviewIssue]) -> ReviewVerdict:
        # คำถามที่ผู้ตรวจไม่ได้คืนผลมานับว่ายังไม่ได้ตอบ (code review 2026-12-01: coverage สั้นกว่าจำนวนคำถาม
        # เคยทำให้ร่างที่ตอบไม่ครบถูกเผยแพร่) เทียบด้วยข้อความคำถาม ไม่ใช่ตำแหน่ง เพราะผู้ตรวจอาจข้ามข้อกลาง
        # schema ของผู้ตรวจผูก question เป็น enum ของคำถามใน turn ข้อความจึงตรงกันเสมอ
        covered = {entry.question for entry in verdict.coverage}
        missing = [question for question in understanding.questions if question not in covered]
        if missing:
            verdict = verdict.model_copy(update={"coverage": [
                *verdict.coverage, *(QuestionCoverage(question=question, answered=False) for question in missing)]})
        automatic = automatic_issues(understanding, written.output, evidence)
        if automatic:
            # ปัญหาที่โค้ดตัดสินได้แน่นอน (ราคาที่ถูกถาม ช่วงเวลางบ ทางเลือก) ไม่พึ่งว่าผู้ตรวจจะเห็นหรือไม่
            verdict = verdict.model_copy(update={"issues": [*verdict.issues, *automatic]})
        if extra:
            # การ์ดที่ _tidy ตัดไป (ไม่ถูกเอ่ยชื่อ หรือทางเลือกเกินจำนวน) ผู้ตรวจไม่เห็น จึงแจ้งรอบแก้เองแทนการตัดเงียบ ๆ
            verdict = verdict.model_copy(update={"issues": [*verdict.issues, *extra]})
        record_diagnostic("review", provider=reviewed.provenance.provider, model=reviewed.provenance.model,
                          review={"blocking": bool(verdict.blocking),
                                  "issues": [{"kind": issue.kind} for issue in verdict.issues]})
        return verdict

    @staticmethod
    def _feedback_reserve(understanding: TurnUnderstanding, draft: AnswerDraft) -> dict:
        """feedback สำหรับคำนวณขนาดโควตารอบแก้เท่านั้น (ไม่ถูกส่งให้โมเดล)

        prompt รอบแก้จริงมีร่างแรกทั้งชุด คำถามที่ยังไม่ได้ตอบ และ issue จากผู้ตรวจ ถ้าจองจาก feedback ว่าง
        ยอดจองจะเล็กกว่าคำขอจริง การสลับ permit ตอนเริ่มแก้อาจไม่ผ่านจนคำตอบที่แก้ได้กลายเป็น error
        ส่วน issue จริงยาวไม่เกิน output ของผู้ตรวจ ซึ่ง cascade จองเผื่อเป็น margin ให้อีกชั้นแล้ว
        """
        return {"unanswered_questions": list(understanding.questions),
                "issues": [{"kind": "unclear", "quote": draft.answer, "problem": draft.answer, "fix": draft.answer}],
                "previous_draft": draft.model_dump(mode="json")}

    @staticmethod
    def _tidy(written: StepResult, evidence: TurnEvidence,
              max_alternatives: int) -> tuple[StepResult, list[ReviewIssue]]:
        """แก้รูปแบบที่แก้เองได้ก่อนถึงผู้ตรวจ ผู้ตรวจจึงตัดสินจากข้อความเดียวกับที่ผู้ใช้จะเห็น

        - ลบรหัสสินค้า รหัสแหล่งเว็บ คำลงท้ายระบุเพศ และวรรคตอน fullwidth
        - การ์ดต้องเป็นของที่ข้อความพูดถึง ตัดการ์ดที่ไม่ถูกเอ่ยถึงแทนการปฏิเสธร่าง
          (การบังคับอ้างชื่อแบบปฏิเสธเคยเป็นต้นเหตุหลักของ structured_output_invalid)
          และคืนชื่อที่ถูกตัด ให้ harness ส่งเป็นข้อเสนอแก้ในรอบแก้
        """
        draft: AnswerDraft = written.output
        ids = evidence.item_ids
        # validator ของขั้นเขียนรับประกันแล้วว่าข้อความไม่ว่างหลังล้าง จึงไม่ต้องถอยไปใช้ต้นฉบับที่มีคำลงท้ายระบุเพศ
        answer = clean_user_text(draft.answer, ids, evidence.article_ids)
        replies = [reply for reply in (clean_reply(r, ids, evidence.article_ids) for r in draft.suggested_replies)
                   if reply]
        names = {item.id: item.name for item in evidence.items}
        kept = [pick for pick in draft.items
                if mentions(answer, names[pick.item_id], [name for key, name in names.items() if key != pick.item_id])]
        if draft.items and not kept:
            # live 2026-12-01 (budget-02, qa-02): ข้อความเขียน "ตัวเลือกต่อไปนี้" แล้วใส่สินค้าไว้แค่ในการ์ด
            # การตัดการ์ดทั้งหมดทำให้คำตอบค้างที่ "ต่อไปนี้" และรอบแก้ก็เขียนแบบเดิมซ้ำ จึงเติมรายชื่อพร้อมเหตุผล
            # ที่ผู้เขียนให้ไว้ลงข้อความแทน ผู้ตรวจยังเห็นรายการนี้และติได้ถ้าไม่เกี่ยวกับคำขอ
            # (ข้อความที่เอ่ยชื่อบางชิ้นแล้ว ยังตัดการ์ดที่ไม่ถูกเอ่ยถึงตามเดิม เพราะการ์ดนั้นไม่เกี่ยวกับข้อความ)
            lines = []
            for pick in draft.items:
                name = names[pick.item_id]
                reason = clean_user_text(pick.reason, ids, evidence.article_ids)
                # live 2026-12-01: เหตุผลมักขึ้นต้นด้วยชื่อสินค้าซ้ำ ("**ไฟ ...** – ไฟ ... ใช้งานได้ปกติ")
                if reason.casefold().startswith(name.casefold()):
                    reason = reason[len(name):].strip(" -–:,")
                lines.append(f"- **{name}**" + (f" – {reason}" if reason else ""))
            answer = answer + "\n" + "\n".join(lines)
            kept = list(draft.items)
        dropped = [names[pick.item_id] for pick in draft.items if pick not in kept]
        # ทางเลือกเกินจำนวนตัดการ์ดตามลำดับที่ผู้เขียนเรียง แทนการปฏิเสธร่าง (final review ข้อ 8)
        surplus = [pick for pick in kept if pick.match == "alternative"][max_alternatives:]
        kept = [pick for pick in kept if pick not in surplus]
        issues = [_unnamed_cards_issue(dropped)] if dropped else []
        if surplus:
            issues.append(ReviewIssue(
                kind="irrelevant_item", quote="",
                problem="Too many alternatives; these cards were removed: "
                        + ", ".join(names[pick.item_id] for pick in surplus),
                fix=f"Keep at most {max_alternatives} alternatives, the ones that best do the user's job, "
                    "and remove the others from the text."))
        cleaned = draft.model_copy(update={"answer": answer, "suggested_replies": replies, "items": kept})
        return StepResult(cleaned, written.provenance), issues

    @staticmethod
    def _accept_or_reject(draft: AnswerDraft, verdict: ReviewVerdict) -> AnswerDraft:
        if not verdict.blocking:
            return draft
        error = GuidanceGenerationError("response_quality_rejected")
        error.review = verdict.model_dump(mode="json")
        error.draft = draft.model_dump(mode="json")
        raise error

    async def _check_freshness(self, knowledge, draft: AnswerDraft, evidence: TurnEvidence, *,
                               from_cache: bool = False) -> dict[str, Item]:
        """ไม่เผยแพร่ข้อมูลที่เปลี่ยนระหว่างเขียน: knowledge ฉบับใหม่ หรือสินค้าในการ์ดถูกแก้ราคา/สถานะ/ชื่อ"""
        if (await self._knowledge.get_approved_knowledge()).document_sha256 != knowledge.document_sha256:
            raise GuidanceGenerationError("knowledge_changed")
        picked = ordered_picks(draft)
        if not picked:
            return {}
        fresh, available = await self._read_catalog(refresh=True)
        if not available and from_cache:
            # turn นี้ตอบจาก cache เพราะ refresh ล้ม ยืนยันซ้ำไม่ได้ การ์ดจึงใช้ค่าชุดเดียวกับที่ผู้เขียนและผู้ตรวจเห็น
            written = {item.id: item for item in evidence.items}
            return {item_id: written[item_id] for item_id in picked}
        if not available:
            raise GuidanceGenerationError("catalog_unavailable")
        current = {item.id: item for item in fresh}
        written = {item.id: item for item in evidence.items}
        for item_id in picked:
            now, then = current.get(item_id), written[item_id]
            if now is None or (now.name, now.status, now.rates) != (then.name, then.status, then.rates):
                raise GuidanceGenerationError("catalog_changed")
        return {item_id: current[item_id] for item_id in picked}
