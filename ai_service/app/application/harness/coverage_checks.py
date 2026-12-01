"""ปัญหาของร่างที่ตัดสินด้วยโค้ดได้แน่นอน ส่งเข้ารอบแก้แทนการพึ่งผู้ตรวจอย่างเดียว

live eval 2026-12-01 ผู้ตรวจปล่อยผ่านกรณีเหล่านี้ทั้งที่ข้อมูลครบ (odd-10, budget-01, budget-02)
ทุกข้อเทียบข้อความกับตัวเลขและชื่อจริงในหลักฐาน การตีความเจตนา (ผู้ใช้ถามราคาไหม) มาจากขั้นเข้าใจคำถาม
ไม่ได้ตัดสินจากคำในข้อความ
"""
from app.application.harness.checks import AMOUNT_PATTERN, fold_text, mention_spans
from app.application.harness.evidence import TurnEvidence
from app.domain.entities.turn import AnswerDraft, ReviewIssue, TurnUnderstanding


def automatic_issues(understanding: TurnUnderstanding, draft: AnswerDraft,
                     evidence: TurnEvidence) -> list[ReviewIssue]:
    return [*_missing_prices(understanding, draft, evidence), *_unstated_periods(draft, evidence),
            *_missing_alternatives(draft, evidence)]


def _missing_prices(understanding: TurnUnderstanding, draft: AnswerDraft,
                    evidence: TurnEvidence) -> list[ReviewIssue]:
    if not understanding.asks_price or not draft.items:
        return []
    items = {item.id: item for item in evidence.items}
    picked = [items[pick.item_id] for pick in draft.items]
    # ราคาของชิ้นหนึ่งคือจำนวนเงินระหว่างชื่อชิ้นนั้นกับชื่อชิ้นถัดไป รวมบรรทัดถัดไปใต้ bullet เดียวกัน
    spans = mention_spans(draft.answer, [item.name for item in evidence.items])
    priced = {name for name, span in spans.items() if AMOUNT_PATTERN.search(span)}
    return [ReviewIssue(kind="unanswered_question", quote="",
                        problem=f"The user asked the price but the reply gives no price for: {item.name}",
                        fix=f"State the price of {item.name} from its prices field.")
            for item in picked if item.name not in priced]


def _unstated_periods(draft: AnswerDraft, evidence: TurnEvidence) -> list[ReviewIssue]:
    fits = evidence.fits_by_period()
    if not fits:
        return []
    text = fold_text(draft.answer)
    missing = [period for period in fits if fold_text(period) not in text]
    if not missing:
        return []
    return [ReviewIssue(kind="unclear", quote="",
                        problem="The user gave no budget period but the reply does not cover: " + ", ".join(missing),
                        fix="Say the budget period was not stated and use budget.fits_by_period to say what fits "
                            "for every period, including a period where nothing fits.")]


def _missing_alternatives(draft: AnswerDraft, evidence: TurnEvidence) -> list[ReviewIssue]:
    if (evidence.budget is None or draft.items or evidence.any_within_budget()
            or not any(item.is_available for item in evidence.items)):
        return []
    return [ReviewIssue(kind="missing_alternatives", quote="",
                        problem="Nothing fits the budget and the reply offers no listing.",
                        fix="Offer the available listings with the smallest over_budget_by that serve the need, "
                            "as alternatives, and say how much over budget they are.")]
