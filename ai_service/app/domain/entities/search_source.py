from typing import Literal

from pydantic import BaseModel, Field


class SearchSource(BaseModel):
    """Domain entity representing a web search result source."""
    title: str = ""
    url: str = ""
    link: str = ""
    domain: str = ""
    snippet: str = ""

    def __init__(self, **data):
        super().__init__(**data)
        if not self.url and self.link:
            self.url = self.link
        elif not self.link and self.url:
            self.link = self.url


# สถานะแยก "ค้นแล้วไม่เจอ" ออกจาก "ค้นไม่สำเร็จ" และ "ไม่ได้ตั้งค่า" เพื่อให้คำตอบบอกข้อจำกัดได้ตรงความจริง
SearchStatus = Literal["ok", "empty", "failed", "unconfigured"]


class SearchOutcome(BaseModel):
    """ผลการค้นเว็บพร้อมสถานะ ใช้แทน list เปล่าที่แยกไม่ออกว่าล้มเหลวหรือไม่พบข้อมูล"""
    status: SearchStatus
    sources: list[SearchSource] = Field(default_factory=list)
    query: str
