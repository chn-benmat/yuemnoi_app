# แนวทางสำหรับ agent: ai_service

ใช้กับทุกไฟล์ภายใต้ `ai_service/` รันคำสั่งจากโฟลเดอร์นี้ ใช้ Python 3.12 และ venv ของโปรเจ็กต์ อ่าน `README.md` เมื่อแก้ pipeline, runtime, knowledge หรือ JSON/SSE contract

## สถาปัตยกรรม

- รักษาทิศทาง dependency เข้าสู่ domain: `app/domain/` เป็น entities/ports, `app/application/` เป็น use cases/services, `app/infrastructure/` เป็น adapters และ `app/interface/` เป็น FastAPI/API schemas
- ประกอบ dependencies ที่ `app/core/container.py`; domain ใช้ Pydantic ได้ตามโค้ดเดิม แต่ต้องไม่ขึ้นกับ FastAPI, HTTP client หรือ DB adapter
- ใช้ async I/O สำหรับ network calls และรักษา cancellation/deadline; ใช้ Pydantic v2 API เช่น `model_validate`, `model_dump` และ `model_json_schema`
- คอมเมนต์ที่เพิ่มหรือแก้ให้ใช้ภาษาไทยที่อธิบายเหตุผลหรือข้อจำกัด

## การตีความและความน่าเชื่อถือ

- ให้ structured reasoning ตีความเจตนาและข้อมูลจากข้อความ โดยนิยาม intent ตามเป้าหมายการสื่อสารและข้อมูลที่ยังขาด ห้ามใช้ keyword/regex routing หรือชุดวลีตายตัวแทนการตีความความหมาย
- ดึงสินค้า ประเภท ราคา และสถานะจาก catalog จริงผ่าน repository/cache; ห้ามฝังรายการสินค้า จำนวนสินค้า หรือราคาไว้ใน production logic หรือ prompt
- สร้างคำตอบ คำถามชี้แจง และตัวเลือกจากบริบทกับหลักฐานจริง ห้ามใช้บทสนทนาหรือคำตอบธุรกิจสำเร็จรูปแทน reasoning และห้ามส่งข้อมูล mock ทดแทน dependency ที่ล้มเหลว
- ข้อห้ามข้างต้นใช้กับการตีความและข้อมูลธุรกิจ; ใช้เงื่อนไขปกติ, regex, constants และ config defaults สำหรับ validation, protocol, serialization และ deterministic safety checks ได้
- แนะนำจากความต้องการ งบประมาณ สเปกที่ตรวจได้ และความพร้อมของสินค้า อธิบายข้อจำกัดตามหลักฐานโดยไม่ให้คะแนนพิเศษแก่แบรนด์ เจ้าของ หรือผลประโยชน์ทางการค้า
- ใช้ app knowledge ที่ผ่านการอนุมัติสำหรับข้อเท็จจริงของแอป; ประเด็นที่ยังไม่ยืนยันต้องแสดงข้อจำกัด ไม่แต่งนโยบายเงินมัดจำ คืนเงิน หรือค่าปรับ
- เมื่อไม่มีของที่ผู้ใช้ขอ ให้บอกตรง ๆ ก่อน แล้วเสนอของที่ว่างซึ่งทำงานของผู้ใช้ได้ทั้งหมดหรือบางส่วน (ข้ามหมวดได้) โดยติดป้าย `alternative` และบอกข้อจำกัดตามประกาศ ห้ามนำเสนอเหมือนเป็นของชนิดที่ขอ กติกาอยู่ใน `knowledge/skills/catalog.json`
- persona และ skill อยู่ที่ `knowledge/persona.json` และ `knowledge/skills/*.json` (understand, answer, catalog, app_help, web_research, converse, review) ผ่านการตรวจ schema/digest และโหลดได้เฉพาะเมื่ออนุมัติ หรือเมื่อ process env `AI_ALLOW_DRAFT_DOCUMENTS=true`; ดู digest ด้วย `.\.venv\Scripts\python.exe -m app.infrastructure.runtime.print_digests`

## Runtime และ response contract

- อ่านค่าตั้งผ่าน `app/core/config.py`; provider/model order, review, repair, deadline และ quota อยู่ใน `config/ai_runtime.json` ตรวจ schema ใน `config/schemas/` เมื่อแก้ config
- รักษา Groq provider และ writer/reviewer ที่เป็นอิสระตาม runtime ปัจจุบัน อ้าง configuration แทนการฝังชื่อโมเดล ค่าใช้จ่าย หรือสิทธิ์ใช้จ่ายจากการอนุมัติในอดีต
- `knowledge/interpretation_policy.json` และ `knowledge/app_knowledge.json` มีการตรวจ schema/digest ให้ใช้ workflow ในโค้ดที่เกี่ยวข้องและตรวจความถูกต้องก่อน restart; การแก้ runtime/policy ต้อง restart จึงนำค่ามาใช้
- รักษาประวัติ quota ใน `.state/` ระหว่างการตรวจงาน การล้าง ledger ทำให้การนับการใช้งานคลาดเคลื่อน
- ทุก turn ผ่าน chat harness (`app/application/harness/`): Understand -> ค้นเว็บเมื่อจำเป็น -> Answer -> independent Review -> แก้หนึ่งรอบ ห้ามเผยแพร่ก่อนผู้ตรวจอิสระ (โมเดลคนละตัวกับผู้เขียน) ตรวจแล้ว กติกาเผยแพร่ที่เจ้าของกำหนด (2026-12-01): ปัดตกได้เฉพาะ `wrong_fact` และ `invented_policy` (`BLOCKING_ISSUES` ใน `app/domain/entities/turn.py`) ปัญหาอื่น (ตอบไม่ครบ น้ำเสียง ทางเลือกไม่ครบ ไม่ชัด) ส่งกลับให้แก้หนึ่งรอบแล้วเผยแพร่ ถ้ารอบแก้ทำให้เกิดข้อเท็จจริงผิดให้ใช้ร่างแรกที่ไม่มีปัญหาร้ายแรง SSE ส่ง progress/status ก่อน แล้วส่งคำตอบที่ผ่านตรวจเป็น `ready` ตามด้วย `metadata`, `delta`, `done`; ตรวจ implementation จริงก่อนเปลี่ยน event contract
- เมื่อแก้ API/SSE หรือ `config/chat_client_runtime.json` ให้ตรวจผลต่อ `../backend/` และ `../frontend/` รวมถึง error, timeout และการยกเลิกคำขอ
- เก็บ API keys และ internal service key ใน env ฝั่ง server ปกปิด credentials และข้อความ/ข้อมูลส่วนบุคคลใน diagnostics

## ตรวจงาน

```powershell
.\.venv\Scripts\python.exe main.py
```

- เมื่อต้องติดตั้ง dependencies ใช้ Python ของ venv กับ `-m pip install -r requirements.txt`
- วาง Python tests ใน `tests/` แยกตามส่วนของ `app/` และรันเฉพาะชุดที่มีจริงด้วย `.\.venv\Scripts\python.exe -m pytest tests/<layer>/<test_file>.py -q`
- `tests/` มีชุด offline ที่ใช้ fake LLM/search/repository ทั้งหมด แยกเป็น `tests/application/harness/` (ลำดับขั้น กติกาเผยแพร่ ทางเลือก schema ต่อ turn การตรวจข้อความ), `tests/domain/`, `tests/infrastructure/` (runtime schema, เอกสาร persona/skill, Supabase, Tavily, digest helper) และ `tests/evaluation/` (รูปแบบเคสและด่านกันค่าใช้จ่ายของตัวรัน) รันทั้งชุดได้ด้วย `.\.venv\Scripts\python.exe -m pytest tests -q`; `tests/conftest.py` เปิด `AI_ALLOW_DRAFT_DOCUMENTS=true` ให้เฉพาะชุดทดสอบ ส่วนที่ไม่มีชุดทดสอบให้รายงานว่าขาดแทนการอ้างว่าผ่าน
- `evaluation/cases/*.json` คือเคสประเมินคุณภาพ (ดู `evaluation/cases/REVIEW.md`) และ `evaluation/run_eval.py` คือตัวรันที่มีด่านค่าใช้จ่าย: ไม่ใส่ `--confirm` จะพิมพ์ค่าประมาณแล้วจบโดยไม่สร้าง client ใด ๆ ส่วน `--confirm` เรียก Groq/Tavily จริงและเสียเงิน ห้าม agent รัน `--confirm` จนกว่าเจ้าของจะอนุมัติค่าใช้จ่ายที่ประมาณไว้
- สำหรับ syntax check ใช้ `.\.venv\Scripts\python.exe -m compileall -q app main.py`; ผลนี้ตรวจ syntax เท่านั้น ไม่ยืนยัน runtime, response quality หรือ latency
- ใช้ fake adapters สำหรับการตรวจ offline ตรวจ prerequisites ก่อน live calls ที่ใช้ quota และรายงานคำสั่ง ผลตรวจ กับข้อจำกัดตามจริง
