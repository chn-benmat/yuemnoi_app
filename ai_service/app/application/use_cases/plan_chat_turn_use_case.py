"""Planning, evidence and independent review with one bounded draft recovery."""
import asyncio
import json
from dataclasses import asdict
from uuid import uuid4
from pydantic import Field, create_model
from typing import Literal
from pydantic_core import PydanticCustomError

from app.application.dtos.chat_dto import ChatResponseDTO, ClarificationDTO, ItemDTO, SearchSourceDTO
# ย้าย render_catalog_text ไป service กลาง ให้ answer skill ใหม่ใช้ตัวเดียวกับ planner เดิม ไม่มีโค้ดซ้ำ
from app.application.services.catalog_text import render_catalog_text
from app.application.services.catalog_guidance import catalog_snapshot, compact_catalog, validated_schema, presented_catalog
from app.application.services.review_input import compact_planning_input, compact_review_draft
from app.application.services.recovery_evidence import request_evidence,catalog_evidence
from app.application.services.questionnaire import question_steps, validate_question_structure, validate_unique_questions
from app.application.services.turn_inputs import turn_inputs, answered_values as build_answered_values, client_context
from app.domain.entities.app_knowledge import KnowledgeTopic
from app.domain.entities.chat_result import EvidenceReference, SessionContext
from app.domain.entities.turn_plan import TurnPlan, NativeTurnPlan, EvidenceAnswer, ReplyRepair, PlannedQuestion, ClarificationStage, CatalogOverviewStage
from app.domain.entities.intent_decision import RequestUnderstanding,NativePlanningUnderstanding,NativeBudgetPeriod,NativeKnownFact
from app.domain.entities.catalog_guidance import SelectionPlan, SelectedItem, PriceRequirement
from app.domain.exceptions import GuidanceGenerationError
from app.core.exceptions import DatabaseException
from app.application.services.response_review import ResponseReviewService, VISIBLE_TEXT_SURFACES
from app.domain.interfaces.generation_stage import generation_stage, GenerationRequest


class PlanChatTurnUseCase:
    def __init__(self, llm, item_repository, knowledge_repository, query_items, search_service,
                 context_limits, guidance_policy, interpretation_policy, execution_guard=None, review_service=None):
        self._llm, self._items, self._knowledge = llm, item_repository, knowledge_repository
        self._query, self._search = query_items, search_service
        self._limits, self._policy = context_limits, guidance_policy
        self._interpretation = interpretation_policy
        self._guard = execution_guard
        self._review = review_service if review_service is not None else ResponseReviewService(
            llm, interpretation_policy["review_instruction"], guidance_policy.temperature, context_limits,
            choice_policy=guidance_policy.choice_policy)

    def _validate_plan(self, plan, valid_sources, request, knowledge, catalog):
        decision = plan.understanding
        for fact in [*decision.known_facts, *decision.user_constraints]:
            if not any(character.isalnum() for character in fact.value):
                raise PydanticCustomError("plan_fact_value_requires_meaningful_text", "Fact value requires meaningful text")
            if not set(fact.source_message_ids) <= valid_sources:
                raise PydanticCustomError("plan_unknown_conversation_evidence_id", "Unknown conversation evidence ID")
        # ข้อความที่ผู้ใช้เห็นต้องมีตัวอักษรจริง กันโมเดลส่งโครงสร้างว่างอย่าง "[]" มาเป็นคำทักก่อนแบบสอบถาม
        if plan.message and not any(character.isalnum() for character in plan.message):
            raise PydanticCustomError("plan_message_requires_meaningful_text", "Visible message requires meaningful text")
        if request.questionnaire_skipped and (not decision.clarification_declined or plan.questions):
            raise PydanticCustomError("plan_skip_cannot_ask_again", "Skip cannot ask again")
        topics = {topic.id: topic for topic in knowledge.topics}
        approved = {article.id for article in knowledge.articles}
        for ids, valid in ((plan.knowledge_ids, approved), (plan.unverified_topic_ids,
                {key for key, topic in topics.items() if topic.status != "approved"})):
            if len(ids) != len(set(ids)) or not set(ids) <= valid:
                raise PydanticCustomError("plan_unknown__duplicate_or_unapproved_topic_id", "Unknown, duplicate or unapproved topic ID")
        # งานคลังกับข้อมูลแอปเป็นคนละเป้าหมาย ต้องมีคำขอเพิ่มเติมที่โมเดลระบุจริง
        if (plan.knowledge_ids or plan.unverified_topic_ids) and decision.catalog_operation != 'none' and not decision.additional_goals:
            raise PydanticCustomError('plan_app_information_requires_a_requested_goal',
                'Catalog answers require separately requested app information before selecting app topics',
                {'provider_requirement': 'A catalog request alone does not request app information. '
                    'Use empty knowledge_ids and unverified_topic_ids unless the actual user also requested a separate app explanation. '
                    'Do not invent additional_goals from available knowledge topics or equipment preferences.'})
        if (plan.knowledge_ids or plan.unverified_topic_ids) and plan.response_mode in ('equipment', 'technical') and not plan.evidence_goal:
            raise PydanticCustomError('plan_mixed_answer_requires_an_equipment_goal',
                'Mixed answers require a separate equipment goal',
                {'provider_requirement': TurnPlan.model_fields['evidence_goal'].description})
        if plan.evidence_goal is not None and not plan.questions and plan.response_mode not in ('equipment', 'technical'):
            raise PydanticCustomError('plan_equipment_goal_requires_evidence',
                'A remaining equipment task requires an evidence stage',
                {'provider_requirement': 'The declared evidence_goal still needs a catalog/technical answer. '
                    'Use the corresponding ready evidence stage, not a document-only or other non-evidence reply. '
                    'Use null only when no equipment task remains.'})
        if bool(plan.questions) != decision.requires_clarification:
            raise PydanticCustomError("plan_questions_disagree_with_action", "Questions disagree with action")
        if len(plan.questions) > self._policy.max_questions:
            raise PydanticCustomError("plan_question_count_exceeds_limit", "Question count exceeds limit")
        dimensions = [q.dimension for q in plan.questions]
        known = {f.dimension for f in [*decision.known_facts, *decision.user_constraints]}
        validate_unique_questions(plan.questions)
        if not set(dimensions) <= set(decision.missing_slots) or set(dimensions) & known:
            raise PydanticCustomError("plan_question_must_address_an_unknown_material_dimension", "Question must address an unknown material dimension")
        if self._interpretation['questionnaire_flow']['single_batch_per_goal']:
            if plan.questions and set(dimensions) != set(decision.missing_slots):
                raise PydanticCustomError('plan_questionnaire_must_cover_all_pending_dimensions',
                    'The questionnaire must cover all material pending dimensions in one batch',
                    {'provider_requirement': 'Include every material unknown in the initial batch within configured limits; '
                        'use conditional branches for dependent answers, and leave optional unknowns unconstrained.'})
            if request.questionnaire_complete and not decision.topic_changed and plan.questions:
                raise PydanticCustomError('plan_completed_questionnaire_cannot_restart',
                    'A completed questionnaire cannot start another batch for the same goal',
                    {'provider_requirement': 'The current goal has completed its questionnaire. Select a ready answer stage '
                        'with no questions. Use the established answers and authoritative evidence; '
                        'leave other preferences unknown and explain material limitations without inventing constraints. '
                        'Answering the planned questionnaire is not a topic change.'})
        actual_ids = {item["id"] for item in catalog["items"]}
        if decision.catalog_operation != "none" and not set(decision.categories) <= set(catalog["categories"]):
            raise PydanticCustomError("plan_unknown_catalog_category_identifier", "Unknown catalog category identifier",
                {"provider_requirement": "categories must be copied exactly from these catalog categories, or left empty: "
                    + ", ".join(catalog["categories"])})
        if request.context and not decision.topic_changed:
            answered = {a.question_id for a in request.questionnaire_answers}
            answered_dimensions = {q.dimension for q in request.context.questions if q.id in answered}
            if answered_dimensions & set(dimensions):
                raise PydanticCustomError("plan_an_answered_question_cannot_be_repeated", "An answered question cannot be repeated")
        validate_question_structure(plan.questions, actual_ids, self._policy)
        if plan.questions and (not plan.message.strip() or plan.response_mode != "clarification"):
            raise PydanticCustomError("plan_questions_require_an_introduction_and_no_synthesis", "Questions require an introduction and no synthesis")
        if plan.response_mode == "clarification" and not plan.questions:
            raise PydanticCustomError("plan_clarification_requires_questions", "Clarification stage requires questions")
        if not plan.questions and plan.response_mode in ("equipment", "technical", "catalog_overview") and plan.message:
            raise PydanticCustomError("plan_ready_evidence_stage_requires_empty_message", "Ready evidence-stage prose belongs to its authoritative synthesis or projection")
        if plan.response_mode == "equipment" and (decision.catalog_operation == "none" or decision.requires_clarification):
            raise PydanticCustomError("plan_equipment_mode_requires_a_ready_catalog_operation", "Equipment mode requires a ready catalog operation")
        if plan.response_mode == "technical" and (not decision.needs_external_search or decision.requires_clarification):
            raise PydanticCustomError("plan_technical_mode_requires_verification", "Technical mode requires verification")
        if plan.response_mode == "catalog_overview" and (decision.catalog_operation == "none" or
                decision.budget_max is not None or decision.target_items or decision.user_constraints or
                decision.excluded_items or decision.needs_external_search):
            raise PydanticCustomError("plan_filtered_inventory_needs_evidence_selection", "Filtered inventory needs evidence selection",
                {'provider_requirement': CatalogOverviewStage.model_fields['response_mode'].description + ' ' +
                    TurnPlan.model_fields['response_mode'].description})
        if not plan.questions and (decision.catalog_operation != "none" or decision.needs_external_search) and plan.response_mode not in ("catalog_overview", "equipment", "technical"):
            raise PydanticCustomError("plan_requested_evidence_cannot_be_bypassed", "Requested evidence cannot be bypassed",
                {"provider_requirement": "With no pending questions, a catalog operation other than none requires response_mode equipment, and needed external verification requires technical; otherwise set catalog_operation none and needs_external_search false."})
        if plan.response_mode == "conversation" and not plan.questions:
            if decision.intent != "general_greeting" or decision.catalog_operation != "none" or plan.knowledge_ids or plan.unverified_topic_ids:
                raise PydanticCustomError("plan_factual_questions_cannot_use_a_social_reply", "Factual questions cannot use a social reply",
                    {"provider_requirement": "conversation is only for a social act with intent general_greeting, catalog_operation none and no knowledge or unverified topic ids. Use information with intent general_information for explanations and out-of-scope refusals, documents for approved app facts, or equipment for catalog facts."})
            if not plan.message.strip():
                raise PydanticCustomError("plan_empty_social_reply", "Empty social reply")
        if plan.response_mode == 'information' and (decision.intent != 'general_information' or
                decision.catalog_operation != 'none' or decision.needs_external_search or plan.knowledge_ids):
            raise PydanticCustomError('plan_information_requires_a_non_catalog_request', 'General information cannot invent catalog or live technical evidence',
                {'provider_requirement': 'information requires intent general_information, catalog_operation none, needs_external_search false '
                    'and empty knowledge_ids; use documents for approved app facts and equipment or technical for evidence.'})
        if plan.response_mode == "documents" and not plan.questions and plan.message:
            raise PydanticCustomError("plan_app_answers_must_come_from_approved_documents", "App answers must come from approved documents")

    @staticmethod
    def _question_steps(planned, batch):
        # ใช้ projection ร่วมกับ ClarifySkill เพื่อให้ QuestionStep ออกมาแบบเดียวกันทุกเส้นทาง
        return question_steps(planned, batch)

    async def execute(self, request):
        if self._guard:
            self._guard.select_flow("general")
        if request.context and len(request.context.model_dump_json()) > self._limits.max_characters:
            raise GuidanceGenerationError("context_too_large")
        # A real snapshot supplies IDs/categories; exact fields are refreshed for cards.
        async def read_catalog(refresh=False):
            try:
                items = await self._items.get_all_items(refresh=True) if refresh else await self._items.get_all_items()
                return items, True
            except DatabaseException:
                return [], False

        knowledge, catalog_read = await asyncio.gather(self._knowledge.get_approved_knowledge(), read_catalog())
        items, catalog_available = catalog_read
        if not knowledge.topics:
            knowledge = type(knowledge)(knowledge.document_id, knowledge.version, knowledge.document_sha256,
                knowledge.articles, tuple(KnowledgeTopic(a.id, a.title, "approved") for a in knowledge.articles))
        catalog = catalog_snapshot(items)
        price_groups = {}
        for item in items:
            if item.is_available:
                for unit, rate in item.rates.items():
                    price_groups.setdefault((item.category, unit), []).append(rate)
        # มุมมองบทสนทนาและรหัสแหล่งที่มาใช้ helper เดียวกับ skill pipeline เพื่อไม่ให้กติกาแยกกันเพี้ยน
        inputs = turn_inputs(request, self._limits)
        conversation, planning_request = inputs.conversation, inputs.request_view
        current_id, sources = inputs.current_message_id, inputs.source_ids
        answered_values = build_answered_values(request)
        payload = {
            # จับคู่ด้วย ID เท่านั้น ให้โมเดลอ่าน label/value จริงก่อนบริบท UI ซ้ำ ๆ
            'answered_values': answered_values,
            # ใช้คำสั่งที่อนุมัติใน system แล้ว ไม่ส่งคำอธิบายขอบเขตตรวจงานซ้ำ
            "limits": {"questions": self._policy.max_questions, "choices": self._policy.max_options,
                "choice_policy": self._policy.choice_policy.model_dump() if self._policy.choice_policy else None,
                "title_characters": self._policy.title_max_characters, "choice_characters": self._policy.option_max_characters},
            "knowledge_index": [asdict(t) for t in knowledge.topics],
            "catalog_summary": {"categories": catalog["categories"], "item_count": len(items),
                "currency": self._interpretation['catalog_presentation']['currency'],
                "unit_labels": self._interpretation['catalog_presentation']['unit_labels'],
                "available_categories": list(dict.fromkeys(i.category for i in items if i.is_available)),
                # ขั้นถามใช้ชนิด/ชื่อจริง ส่วนคุณสมบัติเต็มอ่านในขั้นเลือกก่อนแนะนำเสมอ
                # ค่าปรับเป็นตัวเลขของแต่ละประกาศ ให้ขั้นวางแผนเห็นว่ามีข้อมูลจริงของรายการนั้นอยู่
                "equipment": {"columns": ["id", "name", "category", "damage_fee", "late_return_fee"],
                    "rows": [[i.id, i.name, i.category, i.damage_fee, i.late_return_fee] for i in items if i.is_available]},
                # บอกว่าขั้นหลักฐานอ่านเงื่อนไขของแต่ละประกาศได้ เพื่อให้คำถามค่าปรับของอุปกรณ์ที่ระบุ
                # ไปตรวจรายการจริงแทนการตอบด้วยนโยบายทั่วไป (บอกชนิดข้อมูล ไม่ใช่กฎจับคำ)
                "listing_record_fields": {"fields": ["name", "category", "rates", "status", "description",
                                                     "damage_fee", "late_return_fee", "damage_terms"],
                    "penalty_fees": "lender-set THB per occurrence; 0 means the listing sets no such fee"},
                "prices": {"columns": ["category", "unit", "minimum", "maximum"],
                    "rows": [[category, unit, min(prices), max(prices)] for (category, unit), prices in price_groups.items()]}},
            "catalog_available": catalog_available,
            "conversation": conversation,
            "current_message": {"id": current_id, "content": request.effective_message},
            "client_context": client_context(request, planning_request),
            "questionnaire_answers": {"id": "answers", "data": [a.model_dump() for a in request.questionnaire_answers]},
            "questionnaire_skipped": request.questionnaire_skipped,
            "questionnaire_complete": request.questionnaire_complete,
            "active_question_id": request.active_question_id,
        }
        planning_catalog_summary = payload['catalog_summary']
        payload = compact_planning_input(payload)
        units=tuple(sorted(set().union(*(item.units for item in items))))
        period_schema=create_model('CatalogBudgetPeriod',__base__=NativeBudgetPeriod,
            catalog_unit=(Literal[units] | None if units else type(None),NativeBudgetPeriod.model_fields['catalog_unit']))
        # รหัสหลักฐานมาจากข้อความจริง ป้องกันนำรหัสสินค้าหรือบทความมาอ้างเป็นคำตอบผู้ใช้
        fact_schema=create_model('ConversationSourceFact',__base__=NativeKnownFact,
            source_message_ids=(list[Literal[tuple(sorted(sources))]], Field(min_length=1)))
        understanding_schema=create_model('CatalogRequestUnderstanding',__base__=NativePlanningUnderstanding,
            budget_unit=(period_schema | None,NativePlanningUnderstanding.model_fields['budget_unit']),
            known_facts=(list[fact_schema], ...), user_constraints=(list[fact_schema], ...),
            # validator ต้องการชื่อหมวดตรงกับคลัง จึงผูก enum ใน schema แทนคำอธิบายเดิมที่บอกว่าไม่มี taxonomy ตายตัว
            categories=((list[Literal[tuple(catalog['categories'])]] if catalog['categories'] else list[None]),
                Field(description='Exact catalog categories that fit the requested equipment; empty when none fits or none is needed.',
                      json_schema_extra={'x-provider-description': True})))
        approved_ids=tuple(article.id for article in knowledge.articles)
        unverified_ids=tuple(topic.id for topic in knowledge.topics if topic.status != 'approved')
        # ผูก ID ตามเอกสารจริงโดยคงคำอธิบายขอบเขต ไม่ให้โมเดลเลือกทุกหัวข้อ
        native_plan=create_model('CatalogNativeTurnPlan',__base__=NativeTurnPlan,
            understanding=(understanding_schema,NativeTurnPlan.model_fields['understanding']),
            knowledge_ids=(list[Literal[approved_ids]] if approved_ids else list[None],
                Field(max_length=len(approved_ids), description=NativeTurnPlan.model_fields['knowledge_ids'].description,
                      json_schema_extra={'x-provider-description': True})),
            unverified_topic_ids=(list[Literal[unverified_ids]] if unverified_ids else list[None],
                Field(max_length=len(unverified_ids), description=NativeTurnPlan.model_fields['unverified_topic_ids'].description,
                      json_schema_extra={'x-provider-description': True})))
        schema = validated_schema(native_plan, lambda p: self._validate_plan(p.to_plan(), sources, request, knowledge, catalog))
        # Overlap a real read with remote planning to keep the pooled connection warm.
        # Its snapshot is not used to approve the answer: the final fresh read remains.
        warming = asyncio.create_task(read_catalog(refresh=True))
        try:
            with generation_stage("planning", downstream=("review",)) as planner:
                plan = await self._llm.generate_structured(prompt=json.dumps(payload, ensure_ascii=False, separators=(",", ":")), schema=schema,
                    system_instruction=self._interpretation["turn_instruction"], temperature=self._policy.temperature)
        finally:
            if not warming.done():
                warming.cancel()
            await asyncio.gather(warming, return_exceptions=True)
        if isinstance(plan, NativeTurnPlan):
            plan = schema.model_validate(plan.model_dump()).to_plan()
        else:
            # Internal legacy adapters remain valid; native provider decoding is strict.
            legacy_schema = validated_schema(TurnPlan, lambda p: self._validate_plan(p, sources | {'current', 'context'}, request, knowledge, catalog))
            plan = legacy_schema.model_validate(plan.model_dump())
        decision = plan.understanding
        if not catalog_available and decision.catalog_operation != "none":
            raise GuidanceGenerationError("catalog_unavailable")
        flow = "technical" if plan.response_mode == "technical" else (
            "equipment" if plan.response_mode == "equipment" else "general")
        if self._guard:
            self._guard.select_flow(flow)
        batch = uuid4().hex
        questions = self._question_steps(plan.questions, batch)
        clarification = ClarificationDTO(question=plan.message, missing_dimension=questions[0].dimension,
            options=questions[0].choices, questions=questions) if questions else None
        article_map = {a.id: a for a in knowledge.articles}
        references = [EvidenceReference(id=key, kind="app_knowledge", title=s.title, reference=s.reference,
            reviewed_at=article_map[key].reviewed_at.isoformat(), content_sha256=article_map[key].content_sha256)
            for key in plan.knowledge_ids for s in article_map[key].sources]
        articles = [{"id": key, "content": article_map[key].content} for key in plan.knowledge_ids]
        # ข้อมูลแอปใช้ข้อเท็จจริงฉบับผู้ใช้ที่อนุมัติแล้ว เฉพาะเรื่องที่ร้องขอ
        blocks = [article['content'] for article in articles]
        if plan.unverified_topic_ids or (plan.response_mode == "documents" and not blocks and not questions):
            blocks.append(self._interpretation["unavailable_notice"])
        prefix_blocks = list(blocks)
        presentation = self._interpretation['catalog_presentation']
        response_schema = None
        selection, cited_search, replies = None, [], []
        writers = [planner.provenance]
        review_catalog = items
        web = []
        if plan.response_mode == "catalog_overview":
            overview_items = await self._items.get_all_items(refresh=True)
            review_catalog = overview_items
            if decision.categories:
                overview_items = [i for i in overview_items if i.category in decision.categories]
            if plan.overview_available_only:
                overview_items = [i for i in overview_items if i.is_available]
            overview = catalog_snapshot(overview_items)
            blocks.append("\n".join(overview["categories"]) or self._interpretation["empty_catalog_notice"])
            references.extend(EvidenceReference(id=i.id, kind="catalog", title=i.name, reference=i.id) for i in overview_items)
        if plan.response_mode in ("equipment", "technical"):
            # Evidence combines selection/prose; an independent reviewer follows.
            fresh_items = await self._items.get_all_items(refresh=True) if decision.catalog_operation != "none" else []
            review_catalog = fresh_items
            # Category inference is not authoritative evidence of item identity/function.
            category_items = fresh_items
            candidates = category_items
            if decision.catalog_operation == "selection":
                candidates = [i for i in candidates if i.is_available]
            price_filter_applied = decision.catalog_operation == 'selection' and decision.budget_max is not None and decision.budget_unit in set().union(*(i.units for i in candidates))
            if price_filter_applied:
                candidates = [i for i in candidates if i.fits_budget([decision.budget_unit], decision.budget_max)]
            candidate_ids = {i.id for i in candidates}
            presentation = self._presentation(decision, fresh_items)
            evidence_catalog = presented_catalog(catalog_snapshot(fresh_items), fresh_items, presentation)
            web = (await self._search.search(decision.search_query, max_results=self._policy.max_items)).sources if decision.needs_external_search else []
            web_map = {f"web:{i}": source for i, source in enumerate(web)}

            def validate_answer(answer):
                if len(answer.search_ids) != len(set(answer.search_ids)) or not set(answer.search_ids) <= set(web_map):
                    raise PydanticCustomError("plan_unknown_web_evidence_id", "Unknown web evidence ID")
                if (answer.selection is not None) != (decision.catalog_operation != "none"):
                    raise PydanticCustomError("plan_missing_or_unsolicited_catalog_selection", "Missing or unsolicited catalog selection")
                # Consistency of model-generated conclusions, not an intent classifier.
                expected_fit = "not_assessed"
                if decision.catalog_operation == "selection" and answer.selection is not None:
                    if answer.selection.mode == "items":
                        expected_fit = "meets_request"
                    elif answer.selection.mode == "no_matches":
                        expected_fit = "no_supported_match"
                if answer.request_fit != expected_fit:
                    raise PydanticCustomError("plan_request_fit_disagrees_with_selection_outcome", "Request fit disagrees with selection outcome",
                        {"provider_requirement": "For a selection, request_fit is meets_request when selection.mode is items and no_supported_match when it is no_matches; every other case uses not_assessed."})
                if answer.selection is not None:
                    if not {i.id for i in answer.selection.selected_items} <= candidate_ids:
                        raise PydanticCustomError("plan_selection_exceeds_the_category_and_numeric_candidate_scope", "Selection exceeds the category and numeric candidate scope")
                    self._query.validate_selection(answer.selection, decision, fresh_items)
                    for item in answer.selection.selected_items:
                        if "{{item:" + item.id + ":name}}" not in answer.answer:
                            raise PydanticCustomError("plan_selected_item_prose_requires_an_authoritative_name_reference", "Selected item prose requires an authoritative name reference",
                                {"provider_requirement": "Every selected item ID must appear in the text as {{item:ID:name}} (bold on its own line for recommendations); otherwise remove the ID from the selection."})
                render_catalog_text(answer.answer, fresh_items, presentation=presentation)
                for reply in answer.suggested_replies:
                    render_catalog_text(reply, fresh_items, presentation=presentation)

            allowed_purposes = ["recommendation"] if decision.catalog_operation == "selection" else ["inspection"]
            established_unit = decision.budget_unit if decision.catalog_operation == 'selection' and decision.budget_max is not None and decision.budget_unit in set().union(
                *(item.units for item in fresh_items)) else None
            price_schema = create_model("EstablishedPriceRequirement", __base__=PriceRequirement,
                maximum=(float, Field(ge=decision.budget_max, le=decision.budget_max)), user_unit=(Literal[established_unit], ...),
                catalog_units=(list[Literal[established_unit]], Field(min_length=1))) if established_unit else PriceRequirement
            price_requirement_type = type(None) if decision.catalog_operation != 'selection' or decision.budget_max is None else price_schema | None
            eligible_item = create_model('EligibleSelectedItem', __base__=SelectedItem,
                id=(Literal[tuple(sorted(candidate_ids))], ...)) if candidate_ids else type(None)
            selection_schema = create_model("ResolvedSelectionPlan", __base__=SelectionPlan,
                purpose=(Literal[tuple(allowed_purposes)], ...), price_requirement=(price_requirement_type, ...),
                selected_items=(list[eligible_item], Field(max_length=self._policy.max_items if candidate_ids else 0)))
            grounded_schema = create_model("GroundedEvidenceAnswer", __base__=EvidenceAnswer,
                selection=(selection_schema if decision.catalog_operation != "none" else type(None), ...),
                request_fit=(EvidenceAnswer.model_fields['request_fit'].annotation if decision.catalog_operation == 'selection'
                             else Literal['not_assessed'], EvidenceAnswer.model_fields['request_fit']),
                search_ids=(list[str], Field(max_length=len(web_map))))
            response_schema = validated_schema(grounded_schema, validate_answer)
            with generation_stage("evidence", downstream=("review",)) as evidence_writer:
                answer = await self._generate_evidence(decision, response_schema, allowed_purposes, fresh_items,
                    evidence_catalog, candidate_ids, category_items, candidates, price_filter_applied, web_map, established_unit,
                    understanding=self._evidence_understanding(plan), app_information_projected=bool(prefix_blocks),
                    questionnaire_complete=request.questionnaire_complete)
            # Equipment/technical branches publish evidence prose, not the
            # planning message. Exclude only actual visible-text writers.
            writers = [evidence_writer.provenance]
            answer = response_schema.model_validate(answer.model_dump())
            if answer.selection:
                selection = self._query.selection_from_snapshot(answer.selection, decision, fresh_items)
            cited_search = [web_map[key] for key in answer.search_ids]
            references.extend(EvidenceReference(id=key, kind="web", title=web_map[key].title,
                reference=web_map[key].url or web_map[key].link) for key in answer.search_ids)
            prose_item_ids = set()
            blocks.append(render_catalog_text(answer.answer, fresh_items, prose_item_ids, presentation))
            replies = [render_catalog_text(reply, fresh_items, prose_item_ids, presentation) for reply in answer.suggested_replies]
            references.extend(EvidenceReference(id=i.id, kind="catalog", title=i.name, reference=i.id)
                              for i in fresh_items if i.id in prose_item_ids)
            if selection and selection.mode == "categories":
                blocks.append(" / ".join(selection.available_categories))
        elif plan.message:
            blocks.append(plan.message)
        selected_items = selection.items if selection else []
        cited_catalog_ids = {r.id for r in references if r.kind == "catalog"}
        references.extend(EvidenceReference(id=i.id, kind="catalog", title=i.name, reference=i.id)
                          for i in selected_items if i.id not in cited_catalog_ids)
        context = SessionContext.from_decision(request.session_id or uuid4().hex, decision, questions,
                                             [i.id for i in selected_items])
        response_kind = ('clarification' if questions else {
            'conversation': 'conversation', 'information': 'information', 'documents': 'app_information',
            'technical': 'technical', 'catalog_overview': 'overview',
        }.get(plan.response_mode) or {'comparison': 'comparison', 'inspection': 'item_details',
                                     'selection': 'recommendation'}.get(decision.catalog_operation, 'information'))
        draft = ChatResponseDTO(response="\n\n".join(blocks), intent=decision.intent, response_kind=response_kind,
            request_scope=decision.request_scope, information_sufficient=decision.information_sufficient,
            next_action=decision.next_action, response_flow=flow,
            confidence=decision.confidence, ambiguity_level=decision.ambiguity_level,
            clarification=clarification, questions=questions,
            items=[ItemDTO.from_entity(i, presentation) for i in selected_items],
            search_query=decision.search_query or "", search_sources=[SearchSourceDTO.from_entity(s) for s in cited_search],
            suggested_replies=replies, context=context, references=references)
        web_evidence = [source.model_dump(mode="json") for source in web]
        recovery_request = await self._repair_draft(request, plan, draft, {'issues': [], 'assessments': []},
            review_catalog, articles, web, knowledge, sources, prefix_blocks, selection, response_schema,
            planning_catalog_summary, preview=True)
        review_scope = ({'catalog_summary': planning_catalog_summary}
            if questions or plan.response_mode in ('conversation', 'information', 'documents') else {})
        try:
            await self._review.execute(request, draft, writers, review_catalog, articles, web_evidence,
                recovery_request=recovery_request, presentation=presentation, **review_scope)
        except GuidanceGenerationError as rejection:
            if rejection.code != "response_quality_rejected":
                raise
            # แก้ได้เพียงครั้งเดียวและตรวจ draft ทั้งชุดใหม่ ก่อนเปิดเผยข้อความใด ๆ
            draft, selection, repair_writer = await self._repair_draft(request, plan, draft, rejection.review,
                review_catalog, articles, web, knowledge, sources, prefix_blocks, selection, response_schema,
                planning_catalog_summary)
            await self._review.execute(request, draft, [repair_writer], review_catalog, articles, web_evidence,
                presentation=presentation, **review_scope)
        if (await self._knowledge.get_approved_knowledge()).document_sha256 != knowledge.document_sha256:
            raise GuidanceGenerationError("knowledge_changed")
        if questions or plan.response_mode == "catalog_overview":
            fresh = catalog_snapshot(await self._items.get_all_items(refresh=True))
            original = catalog_snapshot(review_catalog)
            if {i["id"]: i for i in fresh["items"]} != {i["id"]: i for i in original["items"]}:
                raise GuidanceGenerationError("catalog_changed")
        if selection:
            final_selection = await self._query.refresh_selection(selection)
            # Review can cite unselected catalog rows as alternatives. Validate
            # the whole authoritative snapshot after review, including that prose.
            original = catalog_snapshot(review_catalog)
            if {i["id"]: i for i in final_selection.catalog_evidence["items"]} != {i["id"]: i for i in original["items"]}:
                raise GuidanceGenerationError("catalog_changed")
        return draft

    async def _repair_draft(self, request, plan, draft, review, catalog, articles, web,
                            knowledge, sources, prefix_blocks, selection, evidence_schema, planning_catalog_summary, *, preview=False):
        evidence_mode = plan.response_mode in ("equipment", "technical")
        presentation = self._presentation(plan.understanding, catalog)
        projected_mode = plan.response_mode in ("documents", "catalog_overview")
        web_map = {f"web:{index}": source for index, source in enumerate(web)}

        def validate_repair(reply):
            if plan.response_mode == "clarification":
                replacement = plan.model_copy(update={"message": reply.answer, "questions": reply.questions})
                self._validate_plan(replacement, sources | {"current", "context"}, request, knowledge, catalog_snapshot(catalog))
            elif reply.questions:
                raise PydanticCustomError("repair_response_mode_changed", "Recovery cannot introduce a different response mode")
            if evidence_mode:
                evidence_schema.model_validate(reply.model_dump(exclude={"questions"}))
            elif reply.selection is not None or reply.search_ids or reply.request_fit != "not_assessed":
                raise PydanticCustomError("repair_unsolicited_evidence", "Recovery cannot invent a new evidence operation")
            if projected_mode and reply.answer != draft.response:
                raise PydanticCustomError("repair_authoritative_projection_changed", "Approved document and inventory projections remain authoritative")

        question_type = PlannedQuestion
        if plan.questions:
            # ส่งรหัสข้อมูลที่ยังขาดใน schema เพื่อไม่ให้ขั้นแก้ข้อความเปลี่ยนรหัสที่ใช้ต่อบทสนทนา
            question_type = create_model("PendingRepairQuestion", __base__=PlannedQuestion,
                dimension=(Literal[tuple(plan.understanding.missing_slots)], ...))
        fields = {"questions": (list[question_type] if plan.questions else list[None], Field(min_length=1 if plan.questions else 0,
                    max_length=self._policy.max_questions if plan.questions else 0))}
        if evidence_mode:
            fields.update({key:(evidence_schema.model_fields[key].annotation,evidence_schema.model_fields[key])
                           for key in ('selection','request_fit','search_ids')})
        if not evidence_mode:
            fields.update(selection=(type(None), ...), request_fit=(Literal["not_assessed"], ...),
                          search_ids=(list[str], Field(max_length=0)))
            fields['answer'] = (str, Field(alias='text',min_length=1, description=ClarificationStage.model_fields['message'].description
                if plan.response_mode == 'clarification' else 'The complete corrected assistant reply in natural ungendered Thai.',
                json_schema_extra={'x-provider-description': True}))
        if projected_mode:
            fields["answer"] = (Literal[draft.response], Field(alias='text'))
        schema = validated_schema(create_model("BoundedReplyRepair", __base__=ReplyRepair, **fields), validate_repair)
        scoped_evidence = evidence_mode and bool(prefix_blocks)
        request_data = ({'equipment_goal': plan.evidence_goal} if scoped_evidence
                        else request_evidence(request,self._limits))
        # คงข้อความที่มองเห็นทุกฟิลด์ ส่วน metadata ใช้ understanding เดิมที่ส่งแยกไว้
        generated_surfaces = draft.model_dump(mode="json",include=VISIBLE_TEXT_SURFACES)
        if scoped_evidence:
            # ลบเฉพาะ prefix ที่ระบบประกอบเอง ไม่จำแนก/ตัดข้อความด้วยคำสำคัญ
            generated_surfaces['response'] = draft.response.removeprefix('\n\n'.join(prefix_blocks) + '\n\n')
        projected, references = compact_review_draft(generated_surfaces)
        payload = {"request": request_data, "response_mode": plan.response_mode,
            "app_information_projected": evidence_mode and bool(prefix_blocks),
            "questionnaire_complete": request.questionnaire_complete,
            "understanding": self._evidence_understanding(plan) if scoped_evidence else plan.understanding.model_dump(mode="json"),
            "rejected_draft": projected, "draft_references": references,
            "issues": review["issues"],
            "failed_checks": [assessment['check'] for assessment in review.get('assessments',[]) if not assessment['passed']],
            "approved_articles": [] if scoped_evidence else articles, "search_evidence": [dict(id=key, **source.model_dump(mode="json"))
                for key, source in web_map.items()],
            "limits": {"questions": self._policy.max_questions, "choices": self._policy.max_options,
                "choice_policy": self._policy.choice_policy.model_dump() if self._policy.choice_policy else None,
                "title_characters": self._policy.title_max_characters, "choice_characters": self._policy.option_max_characters},
            "catalog_presentation": presentation}
        # แบบสอบถามใช้สรุปเดิม ส่วนคำตอบสินค้าใช้ scalar facts ทั้งคลังและรายละเอียดที่อ้าง
        repair_evidence = ({'catalog_summary': planning_catalog_summary}
            if plan.response_mode in ('clarification', 'conversation', 'information', 'documents')
            else {'catalog': catalog_evidence(catalog,draft,presentation)})
        payload = compact_planning_input({**payload, **repair_evidence})
        prompt = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        if preview:
            return GenerationRequest(prompt, schema, self._interpretation['repair_instruction'], self._policy.temperature)
        with generation_stage("repair", downstream=("review",)) as writer:
            repaired = await self._llm.generate_structured(prompt=prompt,
                schema=schema, system_instruction=self._interpretation["repair_instruction"], temperature=self._policy.temperature)
            repaired = schema.model_validate(repaired.model_dump())
        if writer.provenance is None:
            raise GuidanceGenerationError("review_provenance_unavailable")
        batch = uuid4().hex
        questions = self._question_steps(repaired.questions, batch)
        response = repaired.answer
        references = [reference for reference in draft.references if reference.kind == 'app_knowledge']
        replies = repaired.suggested_replies
        search_sources = []
        if evidence_mode:
            selection = self._query.selection_from_snapshot(repaired.selection, plan.understanding, catalog) if repaired.selection else None
            prose_ids = set()
            response = render_catalog_text(repaired.answer, catalog, prose_ids, presentation)
            replies = [render_catalog_text(reply, catalog, prose_ids, presentation) for reply in replies]
            if selection and selection.mode == "categories":
                response += "\n\n" + " / ".join(selection.available_categories)
            prose_ids.update(item.id for item in (selection.items if selection else []))
            references.extend(EvidenceReference(id=item.id, kind="catalog", title=item.name, reference=item.id)
                for item in catalog if item.id in prose_ids)
            selected_web = [web_map[key] for key in repaired.search_ids]
            search_sources = [SearchSourceDTO.from_entity(source) for source in selected_web]
            references.extend(EvidenceReference(id=key, kind="web", title=web_map[key].title,
                reference=web_map[key].url or web_map[key].link) for key in repaired.search_ids)
        elif projected_mode:
            references = draft.references
        if not projected_mode:
            response = "\n\n".join([*prefix_blocks, response])
        items = selection.items if selection else []
        context = SessionContext.from_decision(draft.context.session_id, plan.understanding, questions, [item.id for item in items])
        clarification = ClarificationDTO(question=repaired.answer, missing_dimension=questions[0].dimension,
            options=questions[0].choices, questions=questions) if questions else None
        result = draft.model_copy(update={"response": response, "questions": questions, "clarification": clarification,
            "items": [ItemDTO.from_entity(item, presentation) for item in items],
            "suggested_replies": replies, "search_sources": search_sources, "references": references, "context": context})
        return result, selection, writer.provenance

    def _presentation(self, decision, items):
        """ราคาที่แสดงใช้หน่วยงบที่ผู้ใช้ระบุแล้ว (ถ้าคลังมีหน่วยนั้น) เพื่อไม่ให้ตอบงบรายวันด้วยเรตรายชั่วโมง"""
        presentation = self._interpretation['catalog_presentation']
        unit = getattr(decision, 'budget_unit', None)
        if getattr(decision, 'budget_max', None) is not None and unit in set().union(*(item.units for item in items)):
            return {**presentation, 'preferred_unit': unit}
        return presentation

    @staticmethod
    def _evidence_understanding(plan):
        if plan.evidence_goal is None:
            return plan.understanding.model_dump(mode='json')
        # แผน AI แยกงานที่ยังต้องตอบไว้แล้ว คงข้อกำหนดและหลักฐานสินค้าเดิม
        return {**plan.understanding.model_dump(mode='json', exclude={
            'user_goal', 'additional_goals', 'decision_reason', 'reference_resolution'}),
            'user_goal': plan.evidence_goal}

    async def _generate_evidence(self, decision, response_schema, allowed_purposes, fresh_items,
                               evidence_catalog, candidate_ids, category_items, candidates, price_filter_applied, web_map, established_unit,
                               *, understanding, app_information_projected, questionnaire_complete):
        return await self._llm.generate_structured(prompt=json.dumps(compact_planning_input({
                "app_information_projected": app_information_projected,
                "questionnaire_complete": questionnaire_complete,
                "selection_required": decision.catalog_operation != "none",
                "allowed_selection_purposes": allowed_purposes,
                "allowed_search_ids": list(web_map),
                "price_contract": {"ceiling": decision.budget_max if decision.catalog_operation == 'selection' else None,
                                   "established_period": decision.budget_unit if decision.catalog_operation == 'selection' else None,
                                   "catalog_periods": sorted(set().union(*(i.units for i in fresh_items))),
                                   "permitted_catalog_periods": [established_unit] if established_unit else [],
                                   "conversion_allowed": False},
                "understanding": understanding, "catalog": compact_catalog(evidence_catalog),
                "catalog_scope": {
                    "inventory_item_count": len(fresh_items), "category_item_count": len(category_items),
                    "available_category_item_count": sum(i.is_available for i in category_items),
                    "candidate_item_count": len(candidates),
                    "full_catalog_included": True,
                    "eligible_item_ids": sorted(candidate_ids),
                    "categories": decision.categories,
                    "available_only": decision.catalog_operation == "selection",
                    "price_filter_applied": price_filter_applied,
                },
                "search_evidence": [{"id": key, **source.model_dump()} for key, source in web_map.items()],
                "max_items": self._policy.max_items, "neutrality": self._interpretation["neutrality"],
            }), ensure_ascii=False, separators=(",", ":")), schema=response_schema, system_instruction=self._interpretation["evidence_instruction"],
                temperature=self._policy.temperature)
