"""One independent model assessment of the exact final draft. No repair loop."""
import json
from pydantic_core import PydanticCustomError
from app.application.services.catalog_guidance import validated_schema
from app.domain.entities.response_review import NativeResponseReview
from app.domain.interfaces.generation_stage import generation_stage
from app.domain.exceptions import GuidanceGenerationError
from app.application.services.review_input import compact_review_draft, restore_review_draft, compact_planning_input
from app.domain.interfaces.chat_diagnostics import record_diagnostic
from app.application.services.recovery_evidence import request_evidence,catalog_evidence

VISIBLE_TEXT_SURFACES = frozenset(('response', 'questions', 'clarification', 'items',
                                 'suggested_replies', 'references', 'search_sources'))

def visible_text_fields(draft):
    """Stable JSON paths for every user-visible string, including duplicated UI fields."""
    result = {}
    def visit(value, path):
        if isinstance(value, str):
            result[path] = value
        elif isinstance(value, dict):
            for key, child in value.items():
                visit(child, path + "/" + str(key).replace("~", "~0").replace("/", "~1"))
        elif isinstance(value, list):
            for index, child in enumerate(value):
                visit(child, path + "/" + str(index))
    for key in sorted(VISIBLE_TEXT_SURFACES):
        visit(draft.get(key), "/" + key)
    return result


class ResponseReviewService:
    def __init__(self, llm, instruction, temperature, context_limits=None, *, choice_policy=None,
                 review_schema=NativeResponseReview):
        self.llm, self.instruction, self.temperature = llm, instruction, temperature
        self.context_limits = context_limits
        self.choice_policy = choice_policy
        # pipeline เดิมใช้ schema เดิมเสมอ skill pipeline ส่ง subclass ที่มี check request_understood เพิ่ม
        self.review_schema = review_schema

    async def execute(self, request, draft, writers, catalog, articles, web, *, recovery_request=None, catalog_summary=None,
                      choice_evidence=None, presentation=None):
        if not writers or any(writer is None for writer in writers):
            raise GuidanceGenerationError("review_provenance_unavailable")
        data = draft.model_dump(mode="json")
        fields = visible_text_fields(data)
        draft_paths=set()
        def collect_paths(value,path):
            draft_paths.add(path)
            if isinstance(value,dict):
                for key,child in value.items():
                    collect_paths(child,path+'/'+str(key).replace('~','~0').replace('/','~1'))
            elif isinstance(value,list):
                for index,child in enumerate(value):collect_paths(child,path+'/'+str(index))
        collect_paths(data,'')
        groups = sorted({path.split('/')[1] for path in fields})
        # ให้คำถามหลักอ่านได้ตรง ๆ ก่อน alias สำเนาที่ UI/context ใช้ร่วมกัน
        review_data = {'questions': data['questions'], **data}
        projected, draft_references = compact_review_draft(review_data, literal_paths=('/questions',))
        if restore_review_draft(projected, draft_references) != data:
            raise GuidanceGenerationError("review_input_projection_invalid")
        request_data = request_evidence(request,self.context_limits)
        # ให้ผู้ตรวจอ่านข้อความผู้ใช้และคำตอบที่เลือกได้โดยไม่ต้องถอดพจนานุกรม
        def validate(review):
            for assessment in review.assessments:
                if any(path not in draft_paths for path in assessment.field_paths):
                    raise PydanticCustomError('review_unknown_assessment_path','Assessment must reference an existing original draft field or collection',
                        {'provider_requirement': 'Every assessment field_paths entry must be copied from assessment_field_paths or be an existing pointer inside the draft.'})
            for issue in review.issues:
                if issue.field_path not in fields or issue.quoted_text not in fields[issue.field_path]:
                    raise PydanticCustomError("review_unknown_text_span", "Review issue must cite an exact draft span",
                        {"provider_requirement": "Each issue field_path must point to a visible draft string and quoted_text must be copied verbatim as one contiguous substring of that string; when unsure, quote the whole string."})
            if review.semantic_pass and review.neutral_voice_pass:
                if review.checks is None or not all(review.checks.model_dump().values()):
                    raise PydanticCustomError('review_positive_requires_all_checks', 'An approval must assess all quality checks',
                        {'provider_requirement': 'An approval needs every named assessment passed; if any assessment fails, '
                            'mark it failed and report a matching issue.'})
                if sorted(review.reviewed_surface_groups) != groups:
                    raise PydanticCustomError('review_surface_coverage_incomplete', 'An approval must cover every visible surface group',
                        {'provider_requirement': 'An approving review must list reviewed_surface_groups exactly as: ' + ', '.join(groups)})
        # ตรวจ pointer ทุกตำแหน่งกับ draft จริงหลัง decode แทน enum ขนาดใหญ่
        # เพื่อให้อ้างฟิลด์ย่อยได้โดยไม่ทำให้ schema กินงบทั้ง request
        schema = validated_schema(self.review_schema, validate)
        with generation_stage("review", excluded_models=writers, recovery_request=recovery_request) as capture:
            review = await self.llm.generate_structured(prompt=json.dumps(compact_planning_input({
                "request": request_data, "draft": projected, "draft_references": draft_references, 'surface_groups': groups,
                "questionnaire_choice_policy": self.choice_policy.model_dump() if self.choice_policy else None,
                "assessment_field_paths": sorted('/' + name for name in VISIBLE_TEXT_SURFACES if name in data),
                "issue_path_format": "Review only the current restored draft; request/history are evidence. Assessments cite applicable original fields or collections; issues cite exact original strings and spans. Pointers start at the draft root without /draft. Inspect every visible string, assessing prose and separately displayed questions together, including aliased copies. Give specific evidence for every check.",
                **({'catalog_summary': catalog_summary} if catalog_summary is not None
                   else {'catalog': catalog_evidence(catalog,draft,presentation)}),
                "approved_articles": articles, "search_evidence": web,
                # หลักฐานส่วนตัวของผู้ตรวจ: สินค้าที่แต่ละช้อยส์อ้าง ส่งเฉพาะเมื่อผู้เรียกให้มา prompt ของ monolith จึงเหมือนเดิม
                **({'questionnaire_choice_evidence': choice_evidence} if choice_evidence is not None else {}),
            }, literal_paths=('/request', '/draft', '/draft_references')), ensure_ascii=False, separators=(",", ":")), schema=schema,
                system_instruction=self.instruction, temperature=self.temperature)
            review = schema.model_validate(review.model_dump())
            record_diagnostic("review", provider=capture.provenance.provider if capture.provenance else None,
                model=capture.provenance.model if capture.provenance else None, review=review.as_review().model_dump(mode="json"))
            if capture.provenance is None or capture.provenance in writers:
                raise GuidanceGenerationError("review_model_not_independent")
        review=review.as_review()
        if not review.semantic_pass or not review.neutral_voice_pass:
            error = GuidanceGenerationError("response_quality_rejected")
            error.review = review.model_dump(mode="json")
            error.draft = data
            error.writers = [{"provider":writer.provider,"model":writer.model} for writer in writers]
            raise error
        return review
