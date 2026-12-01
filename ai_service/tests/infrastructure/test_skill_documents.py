import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.exceptions import DocumentNotApproved, RuntimeConfigurationException
from app.domain.entities.skill_documents import SKILL_IDS
from app.infrastructure.knowledge.skill_document_repository import (
    PersonaFile,
    SkillDocumentRepository,
    SkillFile,
)
from tests.fakes.approval import as_draft, assert_pending_or_approved

SERVICE_ROOT = Path(__file__).resolve().parents[2]
PENDING = {"approved_by": None, "approved_at": None, "authorization": "pending owner review", "content_sha256": None}


def _persona(**changes):
    value = {"schema_version": "2", "version": "test", "status": "draft", "production_enabled": False,
             "approval": dict(PENDING), "voice": "voice-under-test", "honesty_rules": ["rule-a", "rule-b"]}
    value.update(changes)
    return value


def _skill(skill_id, **changes):
    value = {"schema_version": "2", "version": "test", "status": "draft", "production_enabled": False,
             "approval": dict(PENDING), "skill_id": skill_id, "instruction": f"instruction-{skill_id}",
             "review_criteria": f"criteria-{skill_id}"}
    value.update(changes)
    return value


def _approve(value, schema):
    # จำลองขั้นตอนที่เจ้าของใส่ digest เอง ใช้เฉพาะใน tmp_path ไม่แตะไฟล์จริง
    digest = schema.model_validate(value, context={"allow_draft": True}).digest_when_approved()
    approved = dict(value, status="approved", production_enabled=True)
    approved["approval"] = {"approved_by": "owner-under-test", "approved_at": "2026-11-29T00:00:00+00:00",
                            "authorization": "owner approved test content", "content_sha256": digest}
    return approved


def _write(directory, persona, skills):
    persona_path = directory / "persona.json"
    persona_path.write_text(json.dumps(persona, ensure_ascii=False), encoding="utf-8")
    skills_dir = directory / "skills"
    skills_dir.mkdir()
    for skill in skills:
        (skills_dir / f"{skill['skill_id']}.json").write_text(json.dumps(skill, ensure_ascii=False), encoding="utf-8")
    return persona_path, skills_dir


@pytest.fixture
def tmp_docs(tmp_path):
    return _write(tmp_path, _persona(), [_skill(skill_id) for skill_id in SKILL_IDS])


@pytest.fixture
def tmp_docs_approved(tmp_path):
    return _write(tmp_path, _approve(_persona(), PersonaFile),
                  [_approve(_skill(skill_id), SkillFile) for skill_id in SKILL_IDS])


@pytest.fixture
def tmp_docs_tampered(tmp_path):
    persona = _approve(_persona(), PersonaFile)
    persona["voice"] = "changed after approval"
    skill = _approve(_skill("catalog"), SkillFile)
    skill["review_criteria"] = "changed after approval"
    return _write(tmp_path, persona, [skill])


def test_draft_rejected_without_flag(tmp_docs):
    repo = SkillDocumentRepository(*tmp_docs, allow_draft=False)
    with pytest.raises(DocumentNotApproved):
        repo.persona()
    with pytest.raises(DocumentNotApproved):
        repo.skill("understand")


def test_draft_rejected_without_flag_even_when_environment_allows(tmp_docs, monkeypatch):
    # คำสั่งของ repository มาก่อน env ของชุดทดสอบ เพื่อให้ production ตั้งค่าได้จุดเดียวผ่าน Settings
    monkeypatch.setenv("AI_ALLOW_DRAFT_DOCUMENTS", "true")
    with pytest.raises(DocumentNotApproved):
        SkillDocumentRepository(*tmp_docs, allow_draft=False).skill("catalog")


def test_draft_allowed_with_flag(tmp_docs):
    assert SkillDocumentRepository(*tmp_docs, allow_draft=True).skill("understand").skill_id == "understand"


def test_draft_allowed_with_flag_without_environment(tmp_docs, monkeypatch):
    monkeypatch.delenv("AI_ALLOW_DRAFT_DOCUMENTS", raising=False)
    repo = SkillDocumentRepository(*tmp_docs, allow_draft=True)
    assert repo.persona().status == "draft"


def test_approved_documents_load_without_flag(tmp_docs_approved, monkeypatch):
    monkeypatch.delenv("AI_ALLOW_DRAFT_DOCUMENTS", raising=False)
    repo = SkillDocumentRepository(*tmp_docs_approved, allow_draft=False)
    assert repo.persona().status == "approved"
    assert repo.skill("web_research").instruction == "instruction-web_research"


def test_system_instruction_starts_with_persona(tmp_docs):
    repo = SkillDocumentRepository(*tmp_docs, allow_draft=True)
    instruction = repo.system_instruction("catalog")
    assert instruction.startswith(repo.persona().voice)
    assert "rule-a" in instruction and "rule-b" in instruction
    assert instruction.endswith("\n\n[catalog]\ninstruction-catalog")


def test_instructions_join_persona_and_every_skill_in_order(tmp_docs):
    repo = SkillDocumentRepository(*tmp_docs, allow_draft=True)
    instruction = repo.instructions(["answer", "catalog", "answer", "app_help"])
    assert instruction.startswith(repo.persona().voice)
    # skill ซ้ำถูกรวมเหลือครั้งเดียว และคงลำดับที่ harness ส่งมา
    assert instruction.count("instruction-answer") == 1
    assert (instruction.index("instruction-answer") < instruction.index("instruction-catalog")
            < instruction.index("instruction-app_help"))


def test_digest_mismatch_rejected(tmp_docs_tampered):
    repo = SkillDocumentRepository(*tmp_docs_tampered, allow_draft=True)
    with pytest.raises(RuntimeConfigurationException) as persona_error:
        repo.persona()
    assert not isinstance(persona_error.value, DocumentNotApproved)
    with pytest.raises(RuntimeConfigurationException) as skill_error:
        repo.skill("catalog")
    assert not isinstance(skill_error.value, DocumentNotApproved)


def test_unknown_skill_rejected(tmp_docs):
    repo = SkillDocumentRepository(*tmp_docs, allow_draft=True)
    with pytest.raises(RuntimeConfigurationException):
        repo.skill("../persona")


def test_skill_id_must_match_file_name(tmp_path):
    persona_path, skills_dir = _write(tmp_path, _persona(), [_skill("converse")])
    (skills_dir / "app_help.json").write_text(json.dumps(_skill("converse")), encoding="utf-8")
    repo = SkillDocumentRepository(persona_path, skills_dir, allow_draft=True)
    with pytest.raises(RuntimeConfigurationException):
        repo.skill("app_help")


def test_draft_cannot_claim_production(tmp_path):
    persona_path, skills_dir = _write(tmp_path, _persona(production_enabled=True), [])
    with pytest.raises(RuntimeConfigurationException):
        SkillDocumentRepository(persona_path, skills_dir, allow_draft=True).persona()


def test_repo_files_validate():
    repo = SkillDocumentRepository(SERVICE_ROOT / "knowledge" / "persona.json", SERVICE_ROOT / "knowledge" / "skills",
                                   allow_draft=True)
    persona = repo.persona()
    assert persona.status in ("draft", "approved") and persona.voice and persona.honesty_rules
    for skill_id in SKILL_IDS:
        skill = repo.skill(skill_id)
        assert skill.skill_id == skill_id and skill.status in ("draft", "approved")
        assert skill.instruction and skill.review_criteria
        assert repo.system_instruction(skill_id).startswith(persona.voice)


def _repo_documents():
    yield PersonaFile, json.loads((SERVICE_ROOT / "knowledge" / "persona.json").read_text(encoding="utf-8"))
    for skill_id in SKILL_IDS:
        path = SERVICE_ROOT / "knowledge" / "skills" / f"{skill_id}.json"
        yield SkillFile, json.loads(path.read_text(encoding="utf-8"))


def test_repo_files_are_drafts_or_validly_approved():
    # ยอมรับทั้งสองสถานะ เพื่อให้การอนุมัติจริงของเจ้าของไม่ทำให้ชุดทดสอบแดง
    for model, value in _repo_documents():
        assert_pending_or_approved(value, model)


def test_repo_files_follow_production_gate():
    repo = SkillDocumentRepository(SERVICE_ROOT / "knowledge" / "persona.json", SERVICE_ROOT / "knowledge" / "skills",
                                   allow_draft=False)
    documents = list(_repo_documents())
    if all(value["status"] == "approved" for _, value in documents):
        # อนุมัติครบแล้ว production ต้องโหลดได้ทุกไฟล์
        repo.preload()
    else:
        # ยังมีไฟล์ draft อยู่ production ต้องไม่ยอม start
        with pytest.raises(DocumentNotApproved):
            repo.preload()


def test_review_skill_names_every_issue_kind_and_blocking_rule():
    from app.domain.entities.turn import BLOCKING_ISSUES, ReviewIssue
    repo = SkillDocumentRepository(SERVICE_ROOT / "knowledge" / "persona.json", SERVICE_ROOT / "knowledge" / "skills",
                                   allow_draft=True)
    review = repo.skill("review")
    kinds = ReviewIssue.model_fields["kind"].annotation.__args__
    # ผู้ตรวจต้องเห็นนิยามของทุกชนิดปัญหาที่ schema รับ และเกณฑ์ต้องบอกว่าชนิดใดปัดตก
    assert all(kind in review.instruction for kind in kinds)
    assert all(kind in review.review_criteria for kind in BLOCKING_ISSUES)


def test_catalog_skill_requires_labelled_alternatives_when_nothing_matches():
    repo = SkillDocumentRepository(SERVICE_ROOT / "knowledge" / "persona.json", SERVICE_ROOT / "knowledge" / "skills",
                                   allow_draft=True)
    catalog = repo.skill("catalog")
    assert "match=alternative" in catalog.instruction and "missing_alternatives" in catalog.review_criteria


@pytest.mark.parametrize("name, schema", [("persona", PersonaFile), ("skill", SkillFile)])
def test_json_schema_files_match_models(name, schema):
    stored = json.loads((SERVICE_ROOT / "config" / "schemas" / f"{name}.schema.json").read_text(encoding="utf-8"))
    assert stored == schema.model_json_schema()


def test_settings_paths_and_no_draft_field():
    fields = Settings.model_fields
    assert "AI_ALLOW_DRAFT_DOCUMENTS" not in fields
    assert fields["PERSONA_PATH"].default == SERVICE_ROOT / "knowledge" / "persona.json"
    assert fields["SKILLS_DIR"].default == SERVICE_ROOT / "knowledge" / "skills"


def test_from_environment_follows_process_flag(tmp_docs, monkeypatch):
    monkeypatch.setenv("AI_ALLOW_DRAFT_DOCUMENTS", "true")
    assert SkillDocumentRepository.from_environment(*tmp_docs).persona().status == "draft"
    # ค่าอื่นที่ pydantic ตีความเป็น True ได้ (1/yes/on) ต้องไม่เปิด draft
    for value in ("1", "yes", "on", ""):
        monkeypatch.setenv("AI_ALLOW_DRAFT_DOCUMENTS", value)
        with pytest.raises(DocumentNotApproved):
            SkillDocumentRepository.from_environment(*tmp_docs).persona()


def test_dotenv_flag_does_not_enable_drafts(tmp_docs, tmp_path, monkeypatch):
    from app.infrastructure.runtime.schema import RuntimeDocument
    runtime_path = SERVICE_ROOT / "config" / "ai_runtime.json"
    runtime = json.loads(runtime_path.read_text(encoding="utf-8"))
    approved_runtime = tmp_path / "ai_runtime.json"
    approved_runtime.write_text(json.dumps(_approve(runtime, RuntimeDocument), ensure_ascii=False), encoding="utf-8")
    dotenv = tmp_path / ".env"
    dotenv.write_text("AI_ALLOW_DRAFT_DOCUMENTS=true\n", encoding="utf-8")
    monkeypatch.delenv("AI_ALLOW_DRAFT_DOCUMENTS", raising=False)
    configured = Settings(_env_file=dotenv, AI_RUNTIME_PATH=approved_runtime)
    # .env มีค่าแต่ Settings ไม่รับ และ process env ยังไม่มี จึงยังปฏิเสธ draft ทุกชนิด
    assert not hasattr(configured, "AI_ALLOW_DRAFT_DOCUMENTS")
    with pytest.raises(DocumentNotApproved):
        SkillDocumentRepository.from_environment(*tmp_docs).persona()
    # ใช้สำเนาฉบับร่างเสมอ เพราะไฟล์ใน repo อาจอนุมัติแล้ว แต่ draft ต้องยังถูกปฏิเสธ
    with pytest.raises(ValueError):
        RuntimeDocument.model_validate(as_draft(runtime))


def test_approval_state_check_accepts_valid_approval_and_rejects_stale_digest():
    # ยืนยันว่าเส้นทาง approved ของ helper ใช้ได้จริงก่อนเจ้าของอนุมัติไฟล์ใน repo
    approved = _approve(_persona(), PersonaFile)
    assert_pending_or_approved(approved, PersonaFile)
    assert_pending_or_approved(_skill("converse"), SkillFile)
    stale = dict(approved, voice="changed after approval")
    with pytest.raises(ValidationError):
        assert_pending_or_approved(stale, PersonaFile)


def test_preload_reads_every_document(tmp_docs_approved):
    persona_path, skills_dir = tmp_docs_approved
    SkillDocumentRepository(persona_path, skills_dir, allow_draft=False).preload()
    # skill เดียวที่ยังเป็น draft ต้องทำให้ preload ล้ม แม้ persona อนุมัติแล้ว
    (skills_dir / "converse.json").write_text(json.dumps(_skill("converse")), encoding="utf-8")
    with pytest.raises(DocumentNotApproved):
        SkillDocumentRepository(persona_path, skills_dir, allow_draft=False).preload()
