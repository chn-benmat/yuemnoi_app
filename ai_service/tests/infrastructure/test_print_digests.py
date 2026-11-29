"""ตัวช่วยพิมพ์ digest สำหรับเจ้าของ: ต้องพิมพ์ครบทุกไฟล์ ใช้ digest ที่ loader ยอมรับ และไม่แก้ไฟล์ใด"""
import hashlib
import json
from pathlib import Path

from app.domain.entities.skill_documents import SKILL_IDS
from app.infrastructure.knowledge.skill_document_repository import PersonaFile
from app.infrastructure.runtime import print_digests

SERVICE_ROOT = Path(__file__).resolve().parents[2]


def _fingerprints():
    return {path: (hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns)
            for path, _ in print_digests.documents(SERVICE_ROOT)}


def test_print_digests_lists_every_document_without_modifying_files(capsys):
    before = _fingerprints()
    assert print_digests.main(["--root", str(SERVICE_ROOT)]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert _fingerprints() == before
    paths = [line.split("\t")[0] for line in lines]
    assert paths == ["config/ai_runtime.json", "knowledge/persona.json",
                     *(f"knowledge/skills/{skill_id}.json" for skill_id in SKILL_IDS)]
    for line in lines:
        _, status, digest = line.split("\t")
        assert status in ("draft", "approved") and len(digest) == 64


def test_printed_digest_is_the_one_the_loader_accepts(tmp_path):
    value = json.loads((SERVICE_ROOT / "knowledge" / "persona.json").read_text(encoding="utf-8"))
    digest = next(row["content_sha256"] for row in print_digests.digests(SERVICE_ROOT)
                  if row["path"] == "knowledge/persona.json")
    approved = dict(value, status="approved", production_enabled=True)
    approved["approval"] = {"approved_by": "owner-under-test", "approved_at": "2026-11-29T00:00:00+00:00",
                            "authorization": "owner approved test content", "content_sha256": digest}
    # ฉบับอนุมัติด้วย digest ที่พิมพ์ต้องผ่าน loader แม้ปิด draft
    assert PersonaFile.model_validate(approved, context={"allow_draft": False}).status == "approved"
