from app.domain.entities.search_source import SearchOutcome


class FakeSearch:
    """search service ปลอมสำหรับ test offline คืนผลที่กำหนดไว้และจดคำค้นที่ถูกเรียก"""

    def __init__(self, outcome: SearchOutcome):
        self.outcome = outcome
        self.queries: list[str] = []

    async def search(self, query: str, max_results: int) -> SearchOutcome:
        self.queries.append(query)
        return self.outcome
