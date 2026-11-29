from typing import List, Optional
from urllib.parse import urlparse
import httpx

from app.core.config import settings
from app.core.logging import logger
from app.domain.entities.search_source import SearchOutcome, SearchSource
from app.domain.interfaces.cache_service import CacheServiceInterface
from app.domain.interfaces.search_service import SearchServiceInterface
from app.infrastructure.runtime.schema import SearchPolicy


def _normalize(query: str) -> str:
    return " ".join(query.lower().split())


def _domain(url: str) -> str:
    if not url:
        return ""
    try:
        return urlparse(url).netloc.replace("www.", "")
    except Exception:
        return ""


class TavilyClient(SearchServiceInterface):
    """Asynchronous client for Tavily Search API."""

    API_URL = "https://api.tavily.com/search"

    def __init__(self, api_key: Optional[str] = None, timeout: float = 15.0, *, policy: SearchPolicy,
                 cache: CacheServiceInterface | None = None, transport: httpx.AsyncBaseTransport | None = None):
        # api_key="" หมายถึงตั้งใจไม่ใช้ Tavily จึงใช้ค่าจาก settings เฉพาะเมื่อไม่ได้ส่งมาเลย
        self._api_key = settings.TAVILY_API_KEY if api_key is None else api_key
        self._timeout = timeout
        self._policy = policy
        self._cache = cache
        self._transport = transport

    def _cache_key(self, normalized: str, max_results: int) -> str:
        return f"tavily:{self._policy.depth}:{max_results}:{normalized}"

    def _order(self, sources: List[SearchSource]) -> List[SearchSource]:
        preferred = tuple(d.lower() for d in self._policy.preferred_domains)
        if not preferred:
            return sources

        def is_preferred(source: SearchSource) -> bool:
            domain = source.domain.lower()
            return any(domain == d or domain.endswith(f".{d}") for d in preferred)

        # sorted เป็น stable sort จึงรักษาลำดับความเกี่ยวข้องเดิมของ Tavily ภายในแต่ละกลุ่ม
        return sorted(sources, key=lambda s: not is_preferred(s))

    async def search(self, query: str, max_results: int) -> SearchOutcome:
        query = query.strip()
        if not self._api_key:
            return SearchOutcome(status="unconfigured", query=query)
        normalized = _normalize(query)
        if not normalized:
            return SearchOutcome(status="empty", query=query)

        key = self._cache_key(normalized, max_results)
        if self._cache is not None:
            cached = await self._cache.get(key)
            if isinstance(cached, SearchOutcome):
                return cached.model_copy(update={"query": query})

        outcome = await self._fetch(query, max_results)
        # ไม่ cache ผลที่ล้มเหลว เพื่อให้รอบถัดไปลองค้นใหม่ได้ทันทีเมื่อบริการกลับมา
        if self._cache is not None and outcome.status != "failed":
            await self._cache.set(key, outcome, max(1, int(self._policy.cache_ttl_seconds)))
        return outcome

    async def _fetch(self, query: str, max_results: int) -> SearchOutcome:
        payload = {
            "api_key": self._api_key,
            "query": query,
            "search_depth": self._policy.depth,
            "max_results": max_results,
            "include_answer": False,
        }

        try:
            async with httpx.AsyncClient(timeout=self._timeout, transport=self._transport) as client:
                resp = await client.post(self.API_URL, json=payload)
                if resp.status_code != 200:
                    # ไม่ log เนื้อหา response หรือ payload เพราะอาจสะท้อน API key กลับมา
                    logger.warning(f"Tavily search failed with status {resp.status_code}")
                    return SearchOutcome(status="failed", query=query)
                # แปลงและตรวจรูปผลภายในขอบเขต error เดียวกัน HTTP 200 ที่เนื้อหาผิดรูปคือ dependency ล้มที่กู้ได้
                # ไม่ใช่ exception ที่ทำให้ทั้งแชตล้ม
                sources = _parse_sources(resp.json())
        except Exception as exc:
            # log เฉพาะชนิด exception เพราะข้อความ error อาจมี payload ที่มี API key
            logger.warning(f"Error during Tavily search execution: {type(exc).__name__}")
            return SearchOutcome(status="failed", query=query)

        if sources is None:
            logger.warning("Tavily search returned malformed results")
            return SearchOutcome(status="failed", query=query)
        if not sources:
            return SearchOutcome(status="empty", query=query)
        return SearchOutcome(status="ok", sources=self._order(sources), query=query)


_TEXT_FIELDS = ("url", "title", "content")


def _parse_sources(body) -> Optional[List[SearchSource]]:
    """คืนแหล่งที่ใช้ได้, [] เมื่อค้นแล้วไม่พบ, None เมื่อผลผิดรูปจนใช้ไม่ได้

    ข้ามเฉพาะแถวที่ผิดรูป (ไม่ใช่ object หรือฟิลด์ข้อความเป็น null/ไม่ใช่ข้อความ) เมื่อยังมีแถวที่ดี
    เพราะแถวที่ดียังเป็นหลักฐานจริง แต่ถ้ามีผลกลับมาแล้วใช้ไม่ได้เลย ถือว่าค้นไม่สำเร็จ ไม่ใช่ "ไม่พบ"
    เพื่อไม่ให้คำตอบบอกผู้ใช้ผิดว่าไม่มีข้อมูล
    """
    if not isinstance(body, dict):
        return None
    results = body.get("results", [])
    if not isinstance(results, list):
        return None
    sources: List[SearchSource] = []
    for item in results:
        if not isinstance(item, dict):
            continue
        values = {name: item.get(name, "") for name in _TEXT_FIELDS}
        if not all(isinstance(value, str) for value in values.values()):
            continue
        url = values["url"]
        sources.append(SearchSource(title=values["title"], url=url, link=url, domain=_domain(url),
                                    snippet=values["content"]))
    if results and not sources:
        return None
    return sources
