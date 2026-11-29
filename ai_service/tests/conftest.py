import os

# runtime ฉบับร่างรอเจ้าของอนุมัติ ชุดทดสอบ offline จึงต้องเปิดโหมด draft ก่อน import settings
# production ยังปฏิเสธ draft เพราะค่านี้ไม่ได้ตั้งไว้ใน environment ของ service
os.environ.setdefault("AI_ALLOW_DRAFT_DOCUMENTS", "true")
