from typing import Protocol
from app.domain.entities.search_source import SearchOutcome


class SearchServiceInterface(Protocol):
    """Abstract port for web search retrieval."""

    async def search(self, query: str, max_results: int) -> SearchOutcome:
        """ค้นเว็บแล้วคืนผลพร้อมสถานะ ok/empty/failed/unconfigured"""
        ...
