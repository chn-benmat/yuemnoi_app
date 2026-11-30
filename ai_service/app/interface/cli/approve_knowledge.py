"""ตรวจและอนุมัติ knowledge/app_knowledge.json หลังแก้เนื้อหาบทความ

ใช้:
  python -m app.interface.cli.approve_knowledge                 # ตรวจอย่างเดียว ไม่แก้ไฟล์
  python -m app.interface.cli.approve_knowledge --approve --approved-by user

ขั้นตอนแก้ knowledge: แก้ข้อความ/แหล่งอ้างอิงใน JSON ตรง ๆ ให้ตรงกับหน้าจอหรือโค้ดของแอป แล้วรันคำสั่งนี้
บทความที่ digest ไม่ตรง (ถูกแก้) จะได้ reviewed_at วันนี้, revision ของไฟล์อ้างอิง และ digest ใหม่
บทความที่ไม่ได้แก้คงการอนุมัติเดิมไว้ ไม่แตะ ส่วนบทความ unverified/draft ไม่ถูกอนุมัติให้อัตโนมัติ
"""
import argparse
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.infrastructure.knowledge.document_schema import ArticleDocument, KnowledgeDocument

SERVICE_ROOT = Path(__file__).resolve().parents[3]
REPO_ROOT = SERVICE_ROOT.parent
DOCUMENT = SERVICE_ROOT / "knowledge" / "app_knowledge.json"


def _digest(article: dict) -> str:
    # คำนวณจากเนื้อหา/แหล่งอ้างอิงด้วยสูตรเดียวกับ schema (ไม่รวมสถานะและการอนุมัติ)
    draft = {**article, "status": "draft", "approval": None}
    return ArticleDocument.model_validate(draft).approval_digest()


def stale_articles(document: dict) -> list[str]:
    """บทความที่อนุมัติไว้แต่เนื้อหาหรือแหล่งอ้างอิงเปลี่ยนหลังอนุมัติ"""
    return [article["id"] for article in document["articles"]
            if article.get("status") == "approved"
            and (article.get("approval") or {}).get("content_sha256") != _digest(article)]


def missing_sources(document: dict, repo_root: Path) -> list[str]:
    """ไฟล์ที่บทความอนุมัติอ้างถึงแต่ไม่มีแล้ว ไฟล์เฉพาะเครื่องที่ไม่ผูก revision (เช่น supabase/) ข้ามได้"""
    missing = []
    for article in document["articles"]:
        if article.get("status") != "approved":
            continue
        for source in article.get("sources", []):
            path = repo_root / source["reference"]
            if not path.exists() and source.get("revision"):
                missing.append(f"{article['id']}: {source['reference']}")
    return missing


def git_revision(repo_root: Path):
    def revision(path: str):
        # ผูก commit ล่าสุดเฉพาะไฟล์ที่ git ติดตาม ไฟล์เฉพาะเครื่องไม่มี revision ให้อ้าง
        tracked = subprocess.run(["git", "ls-files", "--error-unmatch", path], cwd=repo_root,
                                 capture_output=True, text=True)
        if tracked.returncode != 0:
            return None
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo_root, capture_output=True, text=True)
        return head.stdout.strip() or None
    return revision


def approve(document: dict, repo_root: Path, *, approved_by: str, today: str, now: str, revision) -> dict:
    stale = set(stale_articles(document))
    for article in document["articles"]:
        if article["id"] not in stale:
            continue
        for source in article["sources"]:
            if not (repo_root / source["reference"]).exists():
                raise SystemExit(f"{article['id']}: ไม่พบไฟล์อ้างอิง {source['reference']} แก้แหล่งอ้างอิงก่อนอนุมัติ")
            rev = revision(source["reference"])
            if rev:
                source["revision"] = rev
            else:
                source.pop("revision", None)
        article["reviewed_at"] = today
        article["approval"] = {"approved_by": approved_by, "approved_at": now, "content_sha256": _digest(article)}
    KnowledgeDocument.model_validate(document)
    return document


def main(argv=None) -> int:
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--approve", action="store_true", help="อนุมัติบทความที่ถูกแก้ใหม่ (ค่าเริ่มต้นตรวจอย่างเดียว)")
    parser.add_argument("--approved-by", default=None, help="ผู้อนุมัติ ต้องระบุเมื่อใช้ --approve")
    args = parser.parse_args(argv)
    document = json.loads(DOCUMENT.read_text(encoding="utf-8"))
    missing = missing_sources(document, REPO_ROOT)
    stale = stale_articles(document)
    for item in missing:
        print("แหล่งอ้างอิงหาย:", item)
    for item in stale:
        print("ถูกแก้หลังอนุมัติ:", item)
    if not args.approve:
        print("ตรวจเสร็จ" if not (missing or stale) else "มีรายการต้องจัดการ (ใช้ --approve เพื่ออนุมัติบทความที่แก้)")
        return 1 if missing or stale else 0
    if not args.approved_by:
        parser.error("--approve ต้องระบุ --approved-by")
    now = datetime.now(timezone(timedelta(hours=7)))
    approved = approve(document, REPO_ROOT, approved_by=args.approved_by, today=now.date().isoformat(),
                       now=now.isoformat(timespec="seconds"), revision=git_revision(REPO_ROOT))
    DOCUMENT.write_text(json.dumps(approved, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("อนุมัติแล้ว:", ", ".join(stale) or "-")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
