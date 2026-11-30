import json
from math import isfinite
from typing import Dict, List, Optional
import httpx

from app.core.config import settings
from app.core.exceptions import DatabaseException
from app.core.logging import logger
from app.domain.entities.candidate import CandidateRecord, candidate_record
from app.domain.entities.item import Item
from app.domain.interfaces.cache_service import CacheServiceInterface
from app.domain.interfaces.item_repository import ItemRepositoryInterface
from app.infrastructure.runtime.documents import ValidatedFile
from app.infrastructure.runtime.schema import RuntimeDocument


class SupabaseRepository(ItemRepositoryInterface):
    """Supabase PostgREST repository for item_tb with in-memory caching."""

    CACHE_KEY = "all_items"
    CANDIDATES_CACHE_KEY = "candidate_records"

    def __init__(
        self,
        cache_service: Optional[CacheServiceInterface] = None,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        timeout: Optional[float] = None,
        http_client: Optional[httpx.AsyncClient] = None,
        runtime: Optional[RuntimeDocument] = None,
    ):
        self._cache = cache_service
        self._base_url = (base_url or settings.SUPABASE_URL).rstrip("/")
        self._api_key = api_key or settings.SUPABASE_KEY
        self._runtime = runtime or ValidatedFile(settings.AI_RUNTIME_PATH, RuntimeDocument).read()[0]
        self._timeout = self._runtime.http.timeout_seconds if timeout is None else timeout
        self._http = http_client
        self._owns_http = http_client is None
        # สำเนาล่าสุดเมื่อไม่มี cache service เพื่อให้ get_candidate_records ไม่ต้องคำนวณซ้ำ
        self._records: Optional[Dict[str, CandidateRecord]] = None

    async def start(self):
        if self._http is None:
            cfg = self._runtime.http
            # ใช้ connection เดิมโดยทุก refresh ยังอ่านคลังจริงใหม่
            self._http = httpx.AsyncClient(timeout=self._timeout, limits=httpx.Limits(
                max_connections=cfg.max_connections, max_keepalive_connections=cfg.max_keepalive_connections,
                keepalive_expiry=cfg.keepalive_expiry_seconds))

    async def aclose(self):
        if self._http is not None and self._owns_http:
            await self._http.aclose()
            self._http = None

    def _headers(self) -> dict:
        return {
            "apikey": self._api_key,
            "Authorization": f"Bearer {self._api_key}",
            "Accept": "application/json",
        }

    @staticmethod
    def _rates(row: dict) -> dict[str, float]:
        """อ่านทุกเรตที่ประกาศไว้ เรียงรายชั่วโมงก่อนรายวัน ตัวแรกจึงเป็นเรตหลักเหมือนการ์ดในแอป"""
        rates: dict[str, float] = {}
        for column, unit in (("hourly_rate", "hourly"), ("daily_rate", "daily")):
            raw = row.get(column)
            if raw is None:
                continue
            if isinstance(raw, bool):
                raise DatabaseException("Catalog price is invalid")
            try:
                price = float(raw)
            except (TypeError, ValueError):
                raise DatabaseException("Catalog price is invalid") from None
            if not isfinite(price) or price < 0:
                raise DatabaseException("Catalog price is invalid")
            rates[unit] = price
        if not rates:
            raise DatabaseException("Catalog pricing data is incomplete")
        return rates

    @staticmethod
    def _fee(row: dict, column: str) -> int:
        """คอลัมน์ค่าปรับเป็น integer ไม่ติดลบ ค่าว่างถือเป็น 0 ตามค่าเริ่มต้นของฐานข้อมูล"""
        raw = row.get(column)
        if raw is None:
            return 0
        if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
            raise DatabaseException("Catalog penalty is invalid")
        return raw

    def _map_row_to_item(self, row: dict) -> Item:
        rates = self._rates(row)
        unit, price = next(iter(rates.items()))
        raw_images = row.get("item_image_url")
        image_urls: List[str] = []
        if isinstance(raw_images, list):
            image_urls = [str(url) for url in raw_images if url]
        elif isinstance(raw_images, str) and raw_images.strip():
            try:
                parsed = json.loads(raw_images)
                if isinstance(parsed, list):
                    image_urls = [str(u) for u in parsed if u]
                else:
                    image_urls = [raw_images]
            except Exception:
                image_urls = [raw_images]

        return Item(
            id=str(row.get("id", "")),
            name=row.get("item_name") or "",
            category=row.get("category") or "",
            price=price,
            type=unit,
            rates=rates,
            status=row.get("status") or "unknown",
            image_urls=image_urls,
            description=row.get("description") or "",
            damage_fee=self._fee(row, "damage_fee"),
            late_return_fee=self._fee(row, "late_return_fee"),
            damage_terms=row.get("damage_terms") or "",
        )

    async def get_all_items(self, *, refresh: bool = False) -> List[Item]:
        """Fetch all items from Supabase or cache."""
        if self._cache and not refresh:
            cached = await self._cache.get(self.CACHE_KEY)
            if cached is not None:
                return cached

        endpoint = (f"{self._base_url}/rest/v1/item_tb"
                    "?select=id,item_name,category,hourly_rate,daily_rate,status,item_image_url,description,"
                    "damage_fee,late_return_fee,damage_terms"
                    "&owner_hidden=eq.false&moderation_hidden=eq.false")
        try:
            await self.start()
            resp = await self._http.get(endpoint, headers=self._headers(), timeout=self._timeout)
            if resp.status_code != 200:
                logger.error(f"Supabase returned status {resp.status_code}")
                raise DatabaseException(f"Failed to fetch items from Supabase: status {resp.status_code}")
            rows = resp.json()
            items = [self._map_row_to_item(r) for r in rows]
            # คำนวณข้อมูลย่อครั้งเดียวตอนอ่านคลังใหม่ แทนการคำนวณทุก request
            records = self._candidate_records(items)
            self._records = records
            if self._cache:
                await self._cache.set(self.CACHE_KEY, items, ttl_seconds=settings.CACHE_TTL_SECONDS)
                await self._cache.set(self.CANDIDATES_CACHE_KEY, records, ttl_seconds=settings.CACHE_TTL_SECONDS)
            return items
        except httpx.RequestError as exc:
            logger.error(f"Network error querying Supabase: {exc}")
            raise DatabaseException(f"Network error accessing Supabase: {exc}") from exc

    def _candidate_records(self, items: List[Item]) -> Dict[str, CandidateRecord]:
        limit = self._runtime.retrieve.description_characters
        return {item.id: candidate_record(item, limit) for item in items}

    async def get_candidate_records(self, *, refresh: bool = False) -> Dict[str, CandidateRecord]:
        """ข้อมูลสินค้าแบบย่อที่เตรียมไว้พร้อม cache รายการสินค้า
        dict ที่คืนเป็น state ของ cache ที่ใช้ร่วมกันทุก request ผู้เรียกต้องอ่านอย่างเดียว ห้ามแก้ไข"""
        if not refresh:
            cached = await self._cache.get(self.CANDIDATES_CACHE_KEY) if self._cache else self._records
            if cached is not None:
                return cached
            if self._cache:
                # รายการสินค้ายังอยู่ใน cache แต่ข้อมูลย่อหมดอายุก่อน ให้คำนวณจากชุดเดิมโดยไม่ยิง DB
                items = await self._cache.get(self.CACHE_KEY)
                if items is not None:
                    records = self._candidate_records(items)
                    await self._cache.set(self.CANDIDATES_CACHE_KEY, records, ttl_seconds=settings.CACHE_TTL_SECONDS)
                    return records
        await self.get_all_items(refresh=True)
        return self._records or {}

    async def search_items(self, query: str, category: Optional[str] = None) -> List[Item]:
        """Filter items in memory from cached catalog."""
        items = await self.get_all_items()
        filtered = items
        if category:
            cat_norm = category.strip().lower()
            filtered = [i for i in filtered if cat_norm in i.category.lower()]

        if query:
            q_norm = query.strip().lower()
            filtered = [
                i for i in filtered
                if q_norm in i.name.lower() or q_norm in i.description.lower() or q_norm in i.category.lower()
            ]
        return filtered
