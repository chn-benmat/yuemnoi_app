from typing import Dict, List, Optional, Protocol
from app.domain.entities.candidate import CandidateRecord
from app.domain.entities.item import Item


class ItemRepositoryInterface(Protocol):
    """Abstract port for accessing rental inventory."""

    async def get_all_items(self, *, refresh: bool = False) -> List[Item]:
        """Retrieve all active rental items from database."""
        ...

    async def search_items(self, query: str, category: Optional[str] = None) -> List[Item]:
        """Search items matching query or category."""
        ...

    async def get_candidate_records(self, *, refresh: bool = False) -> Dict[str, CandidateRecord]:
        """ข้อมูลสินค้าแบบย่อตาม id ที่คำนวณพร้อมการ cache รายการสินค้า refresh=True อ่านคลังจริงใหม่"""
        ...
