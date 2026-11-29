"""Print the owner-approval digest of the runtime, persona and every skill file; never modifies any file.

ใช้: python -m app.infrastructure.runtime.print_digests [--root <ai_service>]
"""
import argparse
import json
import sys
from pathlib import Path

from app.domain.entities.skill_documents import SKILL_IDS
from app.infrastructure.knowledge.skill_document_repository import PersonaFile, SkillFile
from app.infrastructure.runtime.schema import RuntimeDocument

SERVICE_ROOT = Path(__file__).resolve().parents[3]


def documents(root: Path):
    # ลำดับตามขั้นตอนอนุมัติใน README: runtime ก่อน แล้ว persona และ skill ทุกตัว
    yield root / "config" / "ai_runtime.json", RuntimeDocument
    yield root / "knowledge" / "persona.json", PersonaFile
    for skill_id in SKILL_IDS:
        yield root / "knowledge" / "skills" / f"{skill_id}.json", SkillFile


def digests(root: Path) -> list[dict]:
    rows = []
    for path, model in documents(root):
        # อ่านอย่างเดียว และเปิด allow_draft เฉพาะใน context ของการ validate นี้ ไม่แตะ process env
        value = json.loads(path.read_text(encoding="utf-8"))
        document = model.model_validate(value, context={"allow_draft": True})
        rows.append({"path": path.relative_to(root).as_posix(), "status": document.status,
                     "content_sha256": document.digest_when_approved()})
    return rows


def main(argv=None) -> int:
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=SERVICE_ROOT)
    args = parser.parse_args(argv)
    for row in digests(args.root):
        print(f"{row['path']}\t{row['status']}\t{row['content_sha256']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
