import asyncio
from types import SimpleNamespace

import httpx

from app.application.services.candidates import CandidateRecord, candidate_record, retrieve_candidates
from app.domain.entities.item import Item
from app.domain.entities.understanding import BudgetConstraint
from app.infrastructure.cache.memory_cache_service import MemoryCacheService
from app.infrastructure.supabase.supabase_repository import SupabaseRepository


def _item(id, category="กล้อง", status="available", rates=None, description=""):
    rates = rates or {"daily": 300}
    unit, price = next(iter(rates.items()))
    return Item(id=id, name=f"สินค้า {id}", category=category, price=price, type=unit,
                rates=rates, status=status, description=description)


def test_retrieve_filters_unavailable_and_category():
    items = [_item("1"), _item("2", status="rented"), _item("3", category="ไฟ")]

    chosen = retrieve_candidates(items, categories=["กล้อง"], budget=None)

    assert [item.id for item in chosen] == ["1"]


def test_retrieve_budget_uses_listed_units_only():
    daily = _item("1", rates={"daily": 300})
    # มีแค่เรตรายชั่วโมง ห้ามแปลงเป็นรายวันเพื่อให้ผ่านงบรายวัน
    hourly_only = _item("2", rates={"hourly": 50})
    over = _item("3", rates={"daily": 500})

    chosen = retrieve_candidates([daily, hourly_only, over], categories=[],
                                 budget=BudgetConstraint(maximum=400, units=["daily"]))

    assert [item.id for item in chosen] == ["1"]


def test_retrieve_empty_categories_means_all_available():
    items = [_item("1"), _item("2", category="ไฟ"), _item("3", status="rented")]

    chosen = retrieve_candidates(items, categories=[], budget=None)

    assert [item.id for item in chosen] == ["1", "2"]


def test_candidate_record_truncates_description_to_limit():
    item_with_long_desc = _item("1", description="เลนส์ซูม " * 200)

    record = candidate_record(item_with_long_desc, 600)

    assert len(record.description) <= 601
    assert record.description.endswith("…")
    # ตัดที่ขอบคำ จึงไม่มีคำที่ขาดครึ่งก่อนเครื่องหมายต่อท้าย
    assert record.description[:-1].split()[-1] == "เลนส์ซูม"


def test_candidate_record_hard_cuts_text_without_spaces():
    record = candidate_record(_item("1", description="ก" * 700), 600)

    assert len(record.description) == 601
    assert record.description.endswith("…")


def test_candidate_record_ignores_an_early_space_far_from_the_limit():
    # ช่องว่างอยู่ต้นข้อความ ตามด้วยข้อความไทยยาวไม่เว้นวรรค ต้องไม่ตัดเหลือแค่คำแรก
    record = candidate_record(_item("1", description="กล้อง Sony " + "ข" * 700), 600)

    assert len(record.description) - 1 >= 0.6 * 600
    assert record.description.endswith("…")


def test_candidate_record_keeps_short_description_and_fields():
    item = _item("7", category="ไฟ", rates={"hourly": 80, "daily": 300}, description="ไฟ LED")

    record = candidate_record(item, 600)

    assert record == CandidateRecord(id="7", name="สินค้า 7", category="ไฟ", description="ไฟ LED",
                                     rates={"hourly": 80, "daily": 300})


def _runtime(description_characters=10):
    http = SimpleNamespace(timeout_seconds=5, max_connections=1,
                           max_keepalive_connections=1, keepalive_expiry_seconds=1)
    retrieve = SimpleNamespace(max_candidates=25, description_characters=description_characters)
    return SimpleNamespace(http=http, retrieve=retrieve)


def _row(id, description):
    return {"id": id, "item_name": f"สินค้า {id}", "category": "กล้อง", "daily_rate": 300,
            "status": "available", "description": description}


def test_candidate_records_are_computed_with_the_catalog_cache_and_recomputed_on_refresh():
    calls = {"count": 0}
    descriptions = ["สั้น", "ยาวกว่าสิบตัวอักษรแน่นอน มาก"]

    def handler(request):
        description = descriptions[min(calls["count"], 1)]
        calls["count"] += 1
        return httpx.Response(200, json=[_row(1, description)])

    repo = SupabaseRepository(base_url="https://db.example", api_key="key", cache_service=MemoryCacheService(),
                              http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
                              runtime=_runtime())

    async def scenario():
        await repo.get_all_items(refresh=True)
        first = await repo.get_candidate_records()
        # ข้อมูลย่อถูกเตรียมพร้อมการ cache รายการสินค้า จึงไม่ยิง DB ซ้ำ
        assert calls["count"] == 1
        refreshed = await repo.get_candidate_records(refresh=True)
        return first, refreshed

    first, refreshed = asyncio.run(scenario())

    assert first["1"].description == "สั้น"
    assert calls["count"] == 2
    assert refreshed["1"].description.endswith("…")
    assert len(refreshed["1"].description) <= 11


# ---------- งบที่ไม่มีหน่วยจริงใน catalog ต้องไม่ล้างผู้สมัครทั้งหมด ----------

def test_retrieve_budget_without_units_keeps_candidates():
    items = [_item("1", rates={"daily": 300}), _item("2", rates={"daily": 900})]
    # "มีงบ 300" ไม่บอกช่วงเวลา: กรองไม่ได้ ห้ามตอบว่าไม่มีของในงบ
    chosen = retrieve_candidates(items, categories=[], budget=BudgetConstraint(maximum=300, units=[]))
    assert [item.id for item in chosen] == ["1", "2"]


def test_retrieve_budget_with_off_vocabulary_unit_keeps_candidates():
    items = [_item("1", rates={"daily": 300}), _item("2", rates={"daily": 900})]
    chosen = retrieve_candidates(items, categories=[], budget=BudgetConstraint(maximum=300, units=["ต่อเดือน"]))
    assert [item.id for item in chosen] == ["1", "2"]


def test_retrieve_budget_filters_only_on_units_present_in_catalog():
    items = [_item("1", rates={"daily": 300}), _item("2", rates={"daily": 900})]
    chosen = retrieve_candidates(items, categories=[],
                                 budget=BudgetConstraint(maximum=400, units=["ต่อเดือน", "daily"]))
    assert [item.id for item in chosen] == ["1"]


def test_budget_filter_units_reports_usable_units():
    from app.application.services.candidates import budget_filter_units
    items = [_item("1", rates={"daily": 300}), _item("2", rates={"hourly": 50})]
    assert budget_filter_units(items, None) == []
    assert budget_filter_units(items, BudgetConstraint(maximum=1, units=[])) == []
    assert budget_filter_units(items, BudgetConstraint(maximum=1, units=["weekly", "hourly"])) == ["hourly"]
