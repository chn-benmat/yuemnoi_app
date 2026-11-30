import json
from pathlib import Path

import pytest

from app.infrastructure.knowledge.document_schema import KnowledgeDocument
from app.interface.cli import approve_knowledge as tool

SERVICE_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = SERVICE_ROOT.parent


def test_every_cited_app_source_still_exists():
    # บทความอ้างหน้าจอ/โค้ดในแอปเป็นหลักฐาน ถ้าไฟล์ถูกย้ายหรือลบ knowledge อาจไม่ตรงแอปแล้ว ต้องตรวจใหม่
    document = json.loads((SERVICE_ROOT / "knowledge" / "app_knowledge.json").read_text(encoding="utf-8"))
    missing = tool.missing_sources(document, REPO_ROOT)
    assert missing == [], f"อัปเดต knowledge: แหล่งอ้างอิงหายไป {missing}"


def _document(tmp_path):
    source = tmp_path / "screen.dart"
    source.write_text("x", encoding="utf-8")
    return {"schema_version": "1", "document_id": "d", "version": "1", "articles": [
        {"id": "a1", "title": "หัวข้อ", "content": "เนื้อหาใหม่ที่แก้แล้ว", "reviewed_at": "2026-01-01",
         "sources": [{"title": "s", "reference": "screen.dart", "locator": "x", "revision": "old"}],
         "status": "approved", "approval": {"approved_by": "user", "approved_at": "2026-01-01T00:00:00+07:00",
                                            "content_sha256": "stale"}}]}


def test_edited_articles_are_reported_then_reapproved(tmp_path):
    document = _document(tmp_path)
    assert tool.stale_articles(document) == ["a1"]
    approved = tool.approve(document, tmp_path, approved_by="user", today="2026-12-01",
                            now="2026-12-01T09:00:00+07:00", revision=lambda path: "abc123")
    KnowledgeDocument.model_validate(approved)
    article = approved["articles"][0]
    assert article["reviewed_at"] == "2026-12-01" and article["sources"][0]["revision"] == "abc123"
    assert tool.stale_articles(approved) == []


def test_approval_refuses_articles_whose_source_is_missing(tmp_path):
    document = _document(tmp_path)
    document["articles"][0]["sources"][0]["reference"] = "gone.dart"
    with pytest.raises(SystemExit):
        tool.approve(document, tmp_path, approved_by="user", today="2026-12-01",
                     now="2026-12-01T09:00:00+07:00", revision=lambda path: None)
