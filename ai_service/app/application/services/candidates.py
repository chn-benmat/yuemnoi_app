from typing import Iterable, List, Optional

# CandidateRecord อยู่ใน domain เพราะ port ของ repository ต้องอ้างถึง และ domain ห้ามพึ่ง application
from app.domain.entities.candidate import CandidateRecord, candidate_record
from app.domain.entities.item import Item
from app.domain.entities.understanding import BudgetConstraint

__all__ = ["CandidateRecord", "candidate_record", "budget_filter_units", "retrieve_candidates"]


def _in_categories(item: Item, wanted: set[str]) -> bool:
    return not wanted or item.category.strip() in wanted


def budget_filter_units(items: Iterable[Item], budget: Optional[BudgetConstraint]) -> list[str]:
    """หน่วยของงบที่มีเรตจริงในชุดสินค้านี้ ว่างเมื่อกรองงบไม่ได้

    เหมือน price_filter_applied ของ planner เดิม: หน่วยที่ผู้ใช้ระบุต้องเป็นหน่วยจริงของ catalog
    ถ้าไม่มี (ไม่ระบุหน่วย หรือหน่วยที่ catalog ไม่มี) ห้ามกรอง เพราะ fits_budget จะตัดทุกชิ้นจนตอบผิดว่าไม่มีของในงบ
    """
    if budget is None:
        return []
    available = set().union(*(item.units for item in items))
    return [unit for unit in dict.fromkeys(budget.units) if unit in available]


def retrieve_candidates(items: List[Item], *, categories: List[str],
                        budget: Optional[BudgetConstraint], selection: bool = True) -> List[Item]:
    """คัดผู้สมัครแบบ deterministic จากสถานะ หมวด และงบ โดยคงลำดับเดิมของ catalog"""
    # หมวดมาจากผลตีความที่อ้างชื่อหมวดจริงใน catalog จึงเทียบแบบตรงตัว ไม่ใช่การจับ keyword
    wanted = {category.strip() for category in categories if category.strip()}
    if not selection:
        # inspect/compare ต้องเห็นสินค้าที่ไม่ว่างหรือเกินงบด้วย เพื่อตอบตามจริงว่าไม่ว่างหรือแพงกว่างบ
        # (เหมือน planner เดิมที่กรองสถานะ/งบเฉพาะงานเลือกสินค้า)
        return [item for item in items if _in_categories(item, wanted)]
    pool = [item for item in items if _in_categories(item, wanted) and item.is_available]
    units = budget_filter_units(pool, budget)
    if not units:
        return pool
    # ใช้ fits_budget เดิมเพื่อเทียบเฉพาะหน่วยจริงที่ผู้ใช้ระบุ ไม่แปลงชั่วโมงเป็นวัน
    return [item for item in pool if item.fits_budget(units, budget.maximum)]
