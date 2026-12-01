"""Production JSON contracts. No phrases, product data or language routing rules."""

import hashlib
import hmac
import json
import math
import os
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, HttpUrl, ValidationInfo, model_validator
from app.domain.entities.catalog_guidance import QuestionnaireChoicePolicy


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


def unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON property")
        result[key] = value
    return result


class Approval(Strict):
    approved_by: str = Field(min_length=1)
    approved_at: AwareDatetime
    authorization: str = Field(min_length=1)
    content_sha256: str = Field(min_length=1)


class ApprovedDocument(Strict):
    schema_version: Literal["2"]
    version: str = Field(min_length=1)
    status: Literal["approved"]
    production_enabled: Literal[True]
    approval: Approval

    def approval_digest(self):
        material = self.model_dump(mode="json", exclude={"approval"})
        return hashlib.sha256(json.dumps(material, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    @model_validator(mode="after")
    def valid_approval(self):
        if not hmac.compare_digest(self.approval.content_sha256.encode("utf-8"), self.approval_digest().encode("ascii")):
            raise ValueError("Configuration changed since approval")
        return self


DRAFT_DOCUMENTS_FLAG = "AI_ALLOW_DRAFT_DOCUMENTS"


def drafts_allowed() -> bool:
    # อ่านจาก process environment ตอน validate เพราะ runtime ถูกโหลดก่อน Settings จะสร้างเสร็จ
    return os.environ.get(DRAFT_DOCUMENTS_FLAG, "").strip().lower() == "true"


class PendingApproval(Strict):
    # ฉบับร่างยังไม่มีผู้อนุมัติและไม่มี digest ที่อ้างว่าเจ้าของรับรองเนื้อหาแล้ว
    approved_by: None
    approved_at: None
    authorization: str = Field(min_length=1)
    content_sha256: None


class DraftableDocument(Strict):
    """Approved documents load in production; drafts only with an explicit development flag."""

    schema_version: Literal["2"]
    version: str = Field(min_length=1)
    status: Literal["approved", "draft"]
    production_enabled: bool
    approval: Approval | PendingApproval

    def _digest(self, material):
        return hashlib.sha256(json.dumps(material, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def approval_digest(self):
        return self._digest(self.model_dump(mode="json", exclude={"approval"}))

    def digest_when_approved(self):
        # digest ที่เจ้าของต้องใส่เมื่ออนุมัติ เนื้อหาเหมือนเดิมแต่ status/production_enabled เป็นฉบับใช้งานจริง
        material = self.model_dump(mode="json", exclude={"approval"})
        material.update(status="approved", production_enabled=True)
        return self._digest(material)

    @model_validator(mode="after")
    def valid_approval(self, info: ValidationInfo):
        if self.status == "approved":
            if not self.production_enabled or not isinstance(self.approval, Approval):
                raise ValueError("Approved configuration needs a complete owner approval")
            if not hmac.compare_digest(self.approval.content_sha256.encode("utf-8"), self.approval_digest().encode("ascii")):
                raise ValueError("Configuration changed since approval")
            return self
        if self.production_enabled or not isinstance(self.approval, PendingApproval):
            raise ValueError("Draft configuration cannot claim approval or production use")
        # loader ที่รับค่าจาก Settings ส่ง allow_draft มาเอง ส่วน runtime ที่โหลดก่อน Settings ใช้ env
        context = info.context if isinstance(info.context, dict) else {}
        allowed = context["allow_draft"] if "allow_draft" in context else drafts_allowed()
        if not allowed:
            raise ValueError("Draft configuration requires owner approval")
        return self


class ScopeDefinitions(Strict):
    broad: str = Field(min_length=1)
    specific: str = Field(min_length=1)
    not_applicable: str = Field(min_length=1)
    independence: str = Field(min_length=1)


class CatalogPresentation(Strict):
    currency: str = Field(min_length=1)
    amount_format: str = Field(min_length=1)
    price_template: str = Field(min_length=1)
    unit_labels: dict[str, str]
    status_labels: dict[str, str]


class QuestionnaireFlowPolicy(Strict):
    single_batch_per_goal: bool


class InterpretationPolicy(ApprovedDocument):
    questionnaire_flow: QuestionnaireFlowPolicy
    questionnaire_choices: QuestionnaireChoicePolicy | None = None
    catalog_presentation: CatalogPresentation
    turn_instruction: str = Field(min_length=1)
    evidence_instruction: str = Field(min_length=1)
    review_instruction: str = Field(min_length=1)
    repair_instruction: str = Field(min_length=1)
    unavailable_notice: str = Field(min_length=1)
    empty_catalog_notice: str = Field(min_length=1)
    scope: ScopeDefinitions
    information_sufficiency: tuple[str, ...] = Field(min_length=1)
    action: tuple[str, ...] = Field(min_length=1)
    context: tuple[str, ...] = Field(min_length=1)
    evidence: tuple[str, ...] = Field(min_length=1)
    neutrality: tuple[str, ...] = Field(min_length=1)


class FlowBudget(Strict):
    target_seconds: float = Field(gt=0)
    hard_deadline_seconds: float = Field(gt=0)
    logical_calls: int = Field(ge=1, le=6)

    @model_validator(mode="after")
    def deadlines(self):
        if self.target_seconds > self.hard_deadline_seconds:
            raise ValueError("Target exceeds deadline")
        return self


class QuotaPolicy(Strict):
    bucket: str = Field(min_length=1)
    scope: Literal["provider", "model"] = "provider"
    authority: Literal["configured", "provider"] = "configured"
    requests_per_window: int = Field(gt=0)
    tokens_per_window: int = Field(gt=0)
    window_seconds: float = Field(gt=0)
    requests_per_day: int = Field(gt=0)
    # None = ผู้ให้บริการไม่จำกัด token รายวัน จึงไม่นับเพดานรายวันในเครื่อง
    tokens_per_day: int | None = Field(gt=0)
    day_seconds: float = Field(gt=0)

    @property
    def daily_token_limit(self) -> float:
        return math.inf if self.tokens_per_day is None else self.tokens_per_day


class ProviderProfile(Strict):
    id: str = Field(min_length=1)
    protocol: Literal["groq_json_schema"]
    endpoint: HttpUrl
    key_setting: Literal["GROQ_API_KEY"]
    model_setting: Literal["GROQ_PRIMARY_MODEL", "GROQ_FALLBACK_MODEL_1", "GROQ_FALLBACK_MODEL_2"]
    proposed_model: str = Field(min_length=1)
    reasoning_effort: Literal["none", "low", "medium", "high"] | None
    enabled: bool
    disabled_reason: str | None
    quota: QuotaPolicy

    @model_validator(mode="after")
    def valid_endpoint(self):
        u = self.endpoint
        if u.scheme != "https" or u.username or u.password or u.query or u.fragment:
            raise ValueError("Unsafe provider endpoint")
        if not self.model_setting.startswith("GROQ_"):
            raise ValueError("Provider setting mismatch")
        if not self.enabled and not self.disabled_reason:
            raise ValueError("Disabled provider needs an operational reason")
        return self


class Limits(Strict):
    messages: int = Field(gt=0)
    characters: int = Field(gt=0)
    questions: int = Field(ge=1, le=3)
    choices_per_question: int = Field(ge=1, le=5)
    items: int = Field(gt=0)
    output_tokens: int = Field(gt=0)
    temperature: float = Field(ge=0, le=2)
    question_title_characters: int = Field(gt=0)
    choice_label_characters: int = Field(gt=0)
    generation_attempts: int = Field(gt=0)


class StreamPolicy(Strict):
    heartbeat_seconds: float = Field(gt=0, le=30)
    chunk_characters: int = Field(gt=0)


class LoadProfile(Strict):
    concurrent_requests: Literal[5]
    batch_interval_seconds: Literal[60]
    certification_batches_per_flow_per_round: Literal[20]
    certification_rounds: Literal[3]
    ui_requests_per_batch: Literal[1]
    transport_requests_per_batch: Literal[4]


class HTTPPolicy(Strict):
    timeout_seconds: float = Field(gt=0)
    logical_call_deadline_seconds: float = Field(gt=0)
    quota_admission_wait_seconds: float = Field(gt=0)
    permission_probe_prompt: str = Field(min_length=1)
    permission_probe_output_tokens: int = Field(gt=0)
    max_connections: int = Field(gt=0)
    max_keepalive_connections: int = Field(ge=0)
    keepalive_expiry_seconds: float = Field(gt=0)
    token_estimation_characters_per_token: float = Field(gt=0)
    token_estimation_safety_factor: float = Field(ge=1)
    telemetry_history: int = Field(gt=0)


class QuotaLedgerPolicy(Strict):
    path: str = Field(min_length=1)
    lock_timeout_seconds: float = Field(gt=0)
    poll_seconds: float = Field(gt=0)


class StageRoute(Strict):
    profiles: tuple[str, ...] = Field(min_length=1)
    p95_seconds: dict[str, float] = Field(default_factory=dict)
    # None = ใช้ reasoning_effort ของ provider profile
    reasoning_effort: Literal["none", "low", "medium", "high"] | None = None

    @model_validator(mode="after")
    def valid_timings(self):
        if len(set(self.profiles)) != len(self.profiles) or not set(self.p95_seconds) <= set(self.profiles):
            raise ValueError("Duplicate or unknown measured profile")
        if any(not 0 < seconds for seconds in self.p95_seconds.values()):
            raise ValueError("Stage timings must be positive")
        return self


class StageRouting(Strict):
    planning: StageRoute
    shortlist: StageRoute
    evidence: StageRoute
    review: StageRoute
    repair: StageRoute
    finalization_reserve_seconds: float = Field(gt=0)
    minimum_attempt_seconds: float = Field(gt=0)
    measurement_artifact: str | None
    initial_review_reserve_tokens: int = Field(gt=0)


class RetrievePolicy(Strict):
    max_candidates: int = Field(gt=0)
    description_characters: int = Field(gt=0)


class SearchPolicy(Strict):
    depth: Literal["basic", "advanced"]
    max_results: int = Field(gt=0, le=20)
    cache_ttl_seconds: float = Field(gt=0)
    preferred_domains: tuple[str, ...]


class ModelPrice(Strict):
    # USD ต่อหนึ่งล้าน token; null = ยังไม่กรอกจากหน้าราคา Groq ตัวรันประเมินจริงจะไม่ประมาณและไม่รัน
    input: float | None = Field(ge=0)
    output: float | None = Field(ge=0)


class EvaluationPolicy(Strict):
    # ใช้เฉพาะ evaluation/run_eval.py ไม่มีผลต่อ production และไม่ใช่เพดานค่าใช้จ่ายของบัญชี
    price_per_million_tokens: dict[str, ModelPrice]


class RuntimeDocument(DraftableDocument):
    knowledge_path: str = Field(min_length=1)
    interpretation_policy_path: str = Field(min_length=1)
    settings_precedence: Literal["explicit_environment_then_dotenv_then_json"]
    model_order_status: Literal["pending_development_measurement", "measured_development"]
    providers: tuple[ProviderProfile, ...] = Field(min_length=1)
    general: FlowBudget
    equipment: FlowBudget
    technical_hard_deadline_seconds: float = Field(gt=0)
    max_failovers_per_logical_call: Literal[1]
    load: LoadProfile
    limits: Limits
    circuit_open_seconds: float = Field(gt=0)
    quota_backoff_seconds: float = Field(gt=0)
    http: HTTPPolicy
    stream: StreamPolicy
    quota_ledger: QuotaLedgerPolicy
    stages: StageRouting
    # ค่าตกค้างจากไฟล์ runtime ที่อนุมัติแล้ว ตั้งแต่ 2026-12-01 ทุก turn ใช้ chat harness ไม่ว่าค่านี้เป็นอะไร
    pipeline: Literal["monolith", "skills"]
    retrieve: RetrievePolicy
    search: SearchPolicy
    # ไม่บังคับ เพื่อให้ runtime ที่อนุมัติไว้ก่อนมีส่วนนี้ยังโหลดได้
    evaluation: EvaluationPolicy | None = None

    @model_validator(mode="after")
    def consistent_providers(self):
        if len({p.id for p in self.providers}) != len(self.providers):
            raise ValueError("Duplicate provider profile ID")
        quotas = {}
        for profile in self.providers:
            if profile.quota.scope == "model":
                # ตรวจโมเดลที่ตั้งค่าจริงอีกครั้งใน cascade หลังใช้ environment overrides
                continue
            previous = quotas.setdefault(profile.quota.bucket, profile.quota)
            if previous != profile.quota:
                raise ValueError("Shared quota bucket must have one policy")
        if self.http.max_keepalive_connections > self.http.max_connections:
            raise ValueError("Keepalive connections exceed pool")
        enabled = {p.id for p in self.providers if p.enabled}
        for route in (self.stages.planning, self.stages.shortlist, self.stages.evidence, self.stages.review,
                      self.stages.repair):
            if not set(route.profiles) <= {p.id for p in self.providers}:
                raise ValueError("Stage route refers to unknown provider profile")
        if self.model_order_status == "measured_development" and not self.stages.measurement_artifact:
            raise ValueError("Measured routing requires its evidence artifact")
        return self
