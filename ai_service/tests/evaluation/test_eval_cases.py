import json
from collections import Counter
from pathlib import Path

from app.application.dtos.chat_dto import ChatRequestDTO
from evaluation.schema import CASE_GROUPS, EvalCase, load_cases

CASES_DIR = Path(__file__).resolve().parents[2] / "evaluation" / "cases"


def test_all_cases_validate_and_cover_groups():
    cases = load_cases(CASES_DIR)
    assert len(cases) >= 30
    ids = [case.id for case in cases]
    assert len(ids) == len(set(ids))
    # จำนวนต่อกลุ่มต้องตรงตามแผน เพื่อให้ผลวัดแต่ละอาการเทียบกันได้ระหว่างรอบ
    counts = Counter(case.group for case in cases)
    assert counts == Counter(CASE_GROUPS)


def test_case_file_name_matches_id():
    for path in sorted(CASES_DIR.glob("*.json")):
        case = EvalCase.model_validate(json.loads(path.read_text(encoding="utf-8")))
        assert path.stem == case.id


def test_every_case_loads_as_chat_request():
    # เคสต้องส่งเข้า pipeline จริงได้ในรอบ live โดยไม่ต้องแปลงรูปแบบเพิ่ม
    for case in load_cases(CASES_DIR):
        request = case.to_chat_request()
        assert isinstance(request, ChatRequestDTO)
        assert request.effective_message == case.message.strip()


def test_questionnaire_cases_carry_real_answer_or_skip():
    group_cases = [case for case in load_cases(CASES_DIR) if case.group == "ตอบแบบสอบถามหรือข้าม"]
    requests = [case.to_chat_request() for case in group_cases]
    assert any(request.questionnaire_complete for request in requests)
    assert any(request.questionnaire_skipped for request in requests)


CLARIFY_LABELS = {True: "ถาม", False: "ไม่ถาม", None: "ถามหรือไม่ถามก็ได้"}


def _review_rows() -> dict:
    rows = {}
    for line in (CASES_DIR / "REVIEW.md").read_text(encoding="utf-8").splitlines():
        if not line.startswith("| ") or line.startswith("| id ") or line.startswith("| ---"):
            continue
        # คอลัมน์อาจมี "\|" ที่ escape ไว้ จึงแทนชั่วคราวก่อนแยกคอลัมน์
        cells = [cell.strip().replace("\0", "|") for cell in line.replace("\\|", "\0").strip("|").split("|")]
        rows[cells[0]] = cells
    return rows


def test_review_table_matches_every_case():
    # ตารางคือสิ่งที่ผู้ใช้ตรวจ ถ้าข้อความหรือความคาดหวังไม่ตรงกับ JSON ผู้ใช้จะอนุมัติเคสผิดตัว
    rows = _review_rows()
    cases = load_cases(CASES_DIR)
    assert set(rows) == {case.id for case in cases}
    for case in cases:
        _, group, message, clarify, goals, acceptable, _note = rows[case.id]
        assert group == case.group
        assert message.startswith(case.message)
        assert clarify == CLARIFY_LABELS[case.expect_clarify]
        assert goals == ", ".join(case.expect_goal_kinds)
        assert acceptable == (", ".join(case.acceptable_goal_kinds) or "-")


def test_goal_kind_tolerances_are_consistent():
    kinds = {kind for case in load_cases(CASES_DIR) for kind in case.expect_goal_kinds}
    # ชุดต้องวัดการตีความคำขอที่อ้างสินค้าจากคำตอบก่อนหน้าด้วย ไม่ใช่แค่การเลือกของใหม่
    assert {"equipment_inspect", "equipment_compare"} <= kinds
    for case in load_cases(CASES_DIR):
        assert not set(case.expect_goal_kinds) & set(case.acceptable_goal_kinds)
