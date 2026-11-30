"""Internal response assessment; never a human-review certificate."""
from typing import ClassVar, Literal
from pydantic import ConfigDict, Field, model_validator
from pydantic_core import PydanticCustomError
from app.domain.entities.catalog_guidance import GuidanceModel


class ReviewIssue(GuidanceModel):
    kind: Literal["semantic", "neutral_voice", "grounding", "context", "choice", "contract"]
    field_path: str = Field(min_length=1, description='Exact JSON pointer relative to the restored draft root, for example /response or /questions/0/title. Do not prefix /draft.',json_schema_extra={'x-provider-description':True})
    quoted_text: str = Field(min_length=1, description='Exact unchanged substring of the original string at field_path, without surrounding quotation marks or paraphrase.',json_schema_extra={'x-provider-description':True})
    reason: str = Field(min_length=1)


class ResponseChecks(GuidanceModel):
    relevance: bool
    completeness: bool
    neutral_voice: bool
    choice_equivalence: bool
    grounding: bool
    context: bool
    followups: bool


class SkillResponseChecks(ResponseChecks):
    # เฉพาะ skill pipeline: True = draft ตอบตามความหมายจริงของคำขอ; False = ตีความผิด ต้องรัน Understand ใหม่
    request_understood: bool


class ReviewAssessment(GuidanceModel):
    # request_understood มีเฉพาะผลตรวจของ skill pipeline; schema ของ pipeline เดิมไม่มี check นี้
    check: Literal['relevance','completeness','neutral_voice','choice_equivalence','grounding','context','followups',
                   'request_understood']
    reason: str = Field(min_length=1, description='Specific assessment against actual user evidence and original draft text; distinguish assistant authorship from quoted speech.',json_schema_extra={'x-provider-description':True})
    field_paths: list[str] = Field(description='Relevant exact JSON pointers relative to restored draft root. Empty only when that check has no applicable draft field.',json_schema_extra={'x-provider-description':True})
    passed: bool


class ResponseReview(GuidanceModel):
    assessments: list[ReviewAssessment] = Field(default_factory=list)
    semantic_pass: bool
    neutral_voice_pass: bool
    issues: list[ReviewIssue]
    checks: ResponseChecks | None = None
    reviewed_surface_groups: list[Literal['response', 'questions', 'clarification', 'items', 'suggested_replies', 'references', 'search_sources']] = Field(default_factory=list)

    @model_validator(mode="after")
    def consistent_verdict(self):
        semantic_issues = any(i.kind != "neutral_voice" for i in self.issues)
        voice_issues = any(i.kind == "neutral_voice" for i in self.issues)
        # ขัดกันได้ทางเดียวที่อันตราย: "ผ่าน" ทั้งที่ยกปัญหาไว้ ส่วน "ไม่ผ่าน" โดยไม่ยก issue ยังเป็นการปฏิเสธที่มีเหตุผลใน assessment
        if (self.semantic_pass and semantic_issues) or (self.neutral_voice_pass and voice_issues):
            # บอกรอบสำรองว่าต้องแก้อย่างไร (ValueError เปล่าส่งได้แค่ value_error ที่ไม่บอกอะไร)
            raise PydanticCustomError("review_verdict_disagrees_with_issues", "Review verdict must agree with cited issues",
                {"provider_requirement": "Make assessments and issues agree: a failed assessment other than neutral_voice needs at least one "
                 "non-neutral_voice issue, a failed neutral_voice assessment needs a neutral_voice issue, and when those assessments "
                 "all pass list no issue of that kind."})
        if self.checks is not None:
            semantic = all(value for key, value in self.checks.model_dump().items() if key != 'neutral_voice')
            if (self.semantic_pass and not semantic) or (self.neutral_voice_pass and not self.checks.neutral_voice):
                raise PydanticCustomError('review_checks_disagree_with_verdict', 'Review checks must agree with the verdict',
                    {'provider_requirement': 'Make every assessment passed value consistent with the cited issues; '
                        'do not output derived verdict fields.'})
        return self


class NativeResponseReview(GuidanceModel):
    """A single model assessment per check, rather than contradictory verdict copies."""
    model_config = ConfigDict(populate_by_name=True)
    named_assessments: 'NamedReviewAssessments' = Field(alias='assessments',
        description='One assessment for every required named property. Each property identifies its check; do not emit an array or repeated check entries.',
        json_schema_extra={'x-provider-description': True})
    issues: list[ReviewIssue]
    reviewed_surface_groups: list[Literal['response','questions','clarification','items','suggested_replies','references','search_sources']]

    @property
    def assessments(self):
        return [ReviewAssessment(check=name, **assessment.model_dump())
                for name, assessment in self.named_assessments]

    # subclass ที่เพิ่ม check ใช้ model ของ checks ที่ตรงกับ assessment ของตัวเอง
    checks_model: ClassVar[type[ResponseChecks]] = ResponseChecks

    @property
    def checks(self):
        return self.checks_model(**{assessment.check:assessment.passed for assessment in self.assessments})

    @property
    def semantic_pass(self):
        # ผ่านเมื่อทุก check ผ่านและไม่มี issue ยกไว้เท่านั้น ผลขัดกันจึงกลายเป็นการปฏิเสธ (ส่งไป repair) ไม่ใช่ 503
        return (all(assessment.passed for assessment in self.assessments if assessment.check!='neutral_voice')
                and not any(issue.kind != 'neutral_voice' for issue in self.issues))

    @property
    def neutral_voice_pass(self):
        return self.checks.neutral_voice and not any(issue.kind == 'neutral_voice' for issue in self.issues)

    def as_review(self):
        return ResponseReview(assessments=self.assessments,semantic_pass=self.semantic_pass,
            neutral_voice_pass=self.neutral_voice_pass,issues=self.issues,checks=self.checks,
            reviewed_surface_groups=self.reviewed_surface_groups)

    @model_validator(mode='after')
    def assessments_match_checks(self):
        # Derive the public internal verdict from the one validated source of
        # truth. Issues still must agree; no malformed old output is repaired.
        self.as_review()
        return self


class NamedAssessment(GuidanceModel):
    reason: str = Field(min_length=1,
        description='Specific assessment of this check against actual user evidence and original draft text.',
        json_schema_extra={'x-provider-description': True})
    field_paths: list[str] = Field(
        description='Exact JSON pointers at the restored draft root; empty only when this check has no applicable field.',
        json_schema_extra={'x-provider-description': True})
    passed: bool


class NamedReviewAssessments(GuidanceModel):
    model_config = ConfigDict(populate_by_name=True)
    relevance: 'ApplicableAssessment' = Field(
        description='Every segment must serve the actual user purpose. Approved facts do not justify unsolicited platform or implementation explanations. A brief refusal of an out-of-scope request that offers rental or app help, or a short invitation for a message with no determinable purpose, is relevant. In a no-match answer, related catalog items clearly labelled as alternatives that are not the requested kind are relevant.',
        json_schema_extra={'x-provider-description': True})
    completeness: 'ApplicableAssessment' = Field(
        description='Assess prose and displayed questions together. An invitation need not repeat choices or known constraints; material unknowns may require clarification. A correct refusal of an out-of-scope request is complete without doing the forbidden task. For a broad need, judge completeness against what the supplied catalog can rent: equipment the shop does not stock need not be listed when the draft says other needs are not available to rent here. A recommendation shows at most assistant_plan.max_items best-fitting items; it need not list every eligible item. With response_strategy ask, a questionnaire without recommendations is complete; with answer_without_questions, an answer without questions is complete.',
        json_schema_extra={'x-provider-description': True})
    neutral_voice: 'NeutralVoiceAssessment' = Field(alias='ungendered_speaker')
    choice_equivalence: NamedAssessment = Field(
        description='Compare displayed labels, values and periods, including branches. No prose repetition or prior selection is required. No choices: not applicable.',
        json_schema_extra={'x-provider-description': True})
    grounding: NamedAssessment = Field(
        description='Verify actual factual claims. Preference invitations need no catalog citations or repeated constraints; they make no product or availability claim.',
        json_schema_extra={'x-provider-description': True})
    context: NamedAssessment = Field(
        description='Check original needs and selected answers across prose, questions and context. No repeated budget/purpose is required; reasking known needs is a defect.',
        json_schema_extra={'x-provider-description': True})
    followups: NamedAssessment = Field(
        description='Ask only material unknowns. Inspect displayed questions; no prose repetition or needless followup for a complete answer is required. Asking the material unknowns in assistant_plan, or answering with the known facts when none remain or clarification was declined, both satisfy this check. response_strategy ask means only questions whose choices are backed by catalog items are asked; answer_without_questions means the catalog cannot offer distinguishing choices, so recommending the fitting items and saying what is not available is complete without questions.',
        json_schema_extra={'x-provider-description': True})


class ApplicableAssessment(NamedAssessment):
    # คำตอบทุกฉบับมีข้อความให้ตรวจ จึงต้องอ้างฟิลด์จริงก่อนอนุมัติ
    field_paths: list[str] = Field(min_length=1,
        description='Cite at least one exact original draft pointer for this always-applicable check.',
        json_schema_extra={'x-provider-description': True})


class NeutralVoiceAssessment(ApplicableAssessment):
    reason: str = Field(min_length=1,
        description='Inspect assistant-authored speaker expressions and politeness markers for grammatical gender. Conventional or courteous gender-marked wording still fails ungendered voice. Distinguish quoted user/catalog text from assistant speech; cite the actual authored wording rather than accepting the declared register.',
        json_schema_extra={'x-provider-description': True})


NamedReviewAssessments.model_rebuild()
NativeResponseReview.model_rebuild()


class SkillNamedReviewAssessments(NamedReviewAssessments):
    # แยกการตีความคำขอผิดออกจากข้อบกพร่องของข้อความ เพราะแก้ด้วยการเขียนใหม่อย่างเดียวไม่หาย
    request_understood: ApplicableAssessment = Field(
        description='Pass only when the draft serves what the user actually asked in the current message and relevant history: the same goals, item or topic and constraints. Fail when the whole draft rests on a misreading of the request, such as a different goal kind or equipment. Correctly recognising an out-of-scope request and refusing it counts as understood, and so does serving a broad need with the catalog items that fit it. For a message with no determinable purpose, saying it is unclear and inviting the user to state the need counts as understood.',
        json_schema_extra={'x-provider-description': True})


class SkillResponseReview(NativeResponseReview):
    """ผลตรวจของ skill pipeline: เหมือน pipeline เดิมแต่เพิ่ม request_understood เพื่อเลือกวิธี repair"""
    checks_model: ClassVar[type[ResponseChecks]] = SkillResponseChecks
    named_assessments: SkillNamedReviewAssessments = Field(alias='assessments',
        description=NativeResponseReview.model_fields['named_assessments'].description,
        json_schema_extra={'x-provider-description': True})
