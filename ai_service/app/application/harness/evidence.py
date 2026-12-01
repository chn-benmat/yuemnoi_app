"""ข้อมูลจริงของ turn ที่ส่งให้ผู้เขียนและผู้ตรวจ: บทสนทนา คลังสินค้า บทความแอป และผลค้นเว็บ

ทุกอย่างอ่านจาก repository/cache จริงทุก turn ไม่ฝังรายการสินค้า ราคา หรือนโยบายไว้ในโค้ด
"""
from dataclasses import dataclass, field
from decimal import Decimal

from app.application.dtos.chat_dto import ChatRequestDTO
from app.application.harness.checks import fold_text, numbers_in
from app.application.services.catalog_guidance import presented_record
from app.application.services.conversation_context import ContextLimits, conversation_context
from app.domain.entities.app_knowledge import KnowledgeArticle, KnowledgeSnapshot
from app.domain.entities.item import Item
from app.domain.entities.search_source import SearchOutcome, SearchSource
from app.domain.entities.turn import BudgetConstraint, RentalLength, TurnUnderstanding


def conversation_view(request: ChatRequestDTO, limits: ContextLimits) -> dict:
    """บทสนทนาที่ตัดตามเพดาน พร้อมคำตอบแบบสอบถามจาก client รุ่นเก่า (ถ้ามี) เป็นข้อความที่ผู้ใช้เลือกจริง"""
    view = conversation_context(request.history, limits)
    answers = []
    if request.context:
        questions = {question.id: question for question in request.context.questions}
        chosen = {answer.question_id: answer.option_id for answer in request.questionnaire_answers}
        for answer in request.questionnaire_answers:
            question = questions.get(answer.question_id)
            if question is None:
                continue
            # คำถามแบบมีเงื่อนไขใช้ชุดช้อยส์และหัวข้อตามคำตอบของคำถามต้นทาง (สัญญาเดียวกับ ChatRequestDTO)
            source = chosen.get(question.branch_question_id) if question.branch_question_id else None
            options = [*question.branch_choices.get(source, []), *question.choices]
            choice = next((c for c in options if c.id == answer.option_id), None)
            label = choice.label if choice else answer.text
            if label:
                answers.append({"question": question.branch_titles.get(source, question.title), "answer": label})
    result = {"messages": view["messages"], "omitted_messages": view["omitted_messages"]}
    if answers:
        result["questionnaire_answers"] = answers
    if request.questionnaire_skipped:
        result["questionnaire_skipped"] = True
    if request.context:
        # บริบทจาก client เป็นสิ่งที่ผู้ใช้ส่งมา ใช้ตีความการอ้างถึงรอบก่อน ไม่ใช่หลักฐานราคา/สต็อก
        result["previous_turn"] = request.context.model_dump(
            mode="json", include={"user_goal", "budget_max", "budget_unit", "intended_use", "categories",
                                  "target_items", "referenced_item_ids"})
    return result


def budget_units(items: list[Item], budget: BudgetConstraint | None) -> list[str]:
    """หน่วยของงบที่คลังมีเรตจริง ว่างเมื่อกรองงบไม่ได้ (ไม่ระบุหน่วย หรือหน่วยที่ไม่มีในคลัง)"""
    if budget is None:
        return []
    available = set().union(*(item.units for item in items)) if items else set()
    return [unit for unit in dict.fromkeys(budget.units) if unit in available]


# ความยาวขั้นต่ำของชื่อประกาศที่ใช้ pin เมื่อข้อความเอ่ยชื่อเต็ม (เท่ากับเกณฑ์ส่วนต้นของชื่อใน checks.mentions)
PINNED_NAME_CHARACTERS = 8


def catalog_view(items: list[Item], understanding: TurnUnderstanding | None, limit: int, *,
                 referenced_ids=(), message: str = "") -> list[Item]:
    """สินค้าที่ผู้เขียนเห็นใน turn นี้

    คลังเล็กส่งทั้งร้าน ผู้เขียนจึงเสนอของข้ามหมวดที่ใช้แทนได้จริง เมื่อคลังใหญ่เกินเพดานใช้หมวดที่ขั้นเข้าใจ
    คำถามเลือกไว้ (รวมหมวดของทางเลือก) แล้วให้ของที่ว่างมาก่อน โดยคงลำดับเดิมของคลัง
    ชิ้นที่รอบก่อนแนะนำไว้ (referenced_ids) และชิ้นที่ข้อความเอ่ยชื่อเต็มอยู่หน้าเสมอ แม้ไม่ว่างหรืออยู่นอกหมวด
    (code review 2026-12-01: "อันที่แนะนำเมื่อกี้ยังว่างไหม" เคยได้คำตอบว่าไม่มี เพราะชิ้นนั้นถูกตัดตามเพดาน)
    การเทียบชื่อเต็มเป็นการดึงหลักฐานตามชื่อจริงในคลัง ไม่ใช่การตีความเจตนา
    """
    if len(items) <= limit:
        return list(items)
    referenced = set(referenced_ids)
    text = fold_text(message)
    # ชื่อสั้นอย่าง "ไฟ" ตรงกับคำทั่วไป ("ไฟฉาย" "ไฟฟ้า") จึง pin ตามชื่อเฉพาะชื่อที่ยาวพอจะเป็นชื่อประกาศจริง
    pinned = [item for item in items
              if item.id in referenced
              or (len(name := fold_text(item.name)) >= PINNED_NAME_CHARACTERS and name in text)][:limit]
    kept = {item.id for item in pinned}
    wanted = set(understanding.categories) if understanding else set()
    pool = [item for item in items if item.category in wanted] if wanted else list(items)
    pool = [item for item in (pool or list(items)) if item.id not in kept]
    pool.sort(key=lambda item: not item.is_available)
    return pinned + pool[:limit - len(pinned)]


@dataclass
class TurnEvidence:
    items: list[Item]
    articles: list[KnowledgeArticle]
    unapproved_topics: list[str]
    presentation: dict
    budget: BudgetConstraint | None = None
    search: SearchOutcome | None = None
    filter_units: list[str] = field(default_factory=list)
    length: RentalLength | None = None
    # คลังอ่านไม่ได้ใน turn นี้ รายการว่างจึงไม่ได้แปลว่าร้านไม่มีของ
    catalog_unavailable: bool = False

    def _money(self, value: float) -> str:
        amount = format(Decimal(str(value)).normalize(), self.presentation["amount_format"])
        return f"{amount} {self.presentation['currency']}"

    def _label(self, unit: str) -> str:
        return self.presentation["unit_labels"].get(unit, unit)

    def budget_basis(self) -> str | None:
        """งบของผู้ใช้เทียบกับอะไร: เรตต่อหน่วย / ยอดรวมตามระยะเวลาที่ขอ / หน่วยที่ไม่มีเรต / ยังไม่รู้ช่วงเวลา"""
        if self.budget is None:
            return None
        if self.filter_units:
            return "per_unit"
        if self.length is not None:
            return "total_for_requested_length"
        if self.budget.units:
            # ผู้ใช้บอกช่วงเวลาของงบแล้ว แต่ประกาศที่เห็นไม่มีเรตหน่วยนั้น จึงเทียบงบไม่ได้ ไม่ใช่การไม่บอกช่วงเวลา
            # (ถ้านับเป็น period_unknown ผู้ตรวจจะเห็นว่าผู้ใช้ไม่ได้บอกช่วงเวลาและติร่างที่ใช้หน่วยของผู้ใช้)
            return "unit_not_in_catalog"
        return "period_unknown"

    def fits_by_period(self) -> dict[str, list[str]] | None:
        """งบที่ไม่บอกช่วงเวลา: ชื่อสินค้าที่ว่างและอยู่ในงบแยกตามช่วงเวลา ให้ผู้เขียนแสดงทั้งสองแบบแทนการเดา"""
        if self.budget_basis() != "period_unknown":
            return None
        units = sorted(set().union(*(item.units for item in self.items))) if self.items else []
        return {f"ต่อ{self._label(unit)}": [item.name for item in self.items if item.is_available
                                             and (rate := item.rates.get(unit)) is not None
                                             and rate <= self.budget.maximum]
                for unit in units}

    def any_within_budget(self, items: list[Item] | None = None) -> bool:
        """มีของที่ว่างและอยู่ในงบตามเกณฑ์ของ budget_basis หรือไม่ (หน่วยที่ไม่มีเรตนับว่าไม่มี เพราะไม่แปลงหน่วย)"""
        basis = self.budget_basis()
        available = [item for item in (self.items if items is None else items) if item.is_available]
        if basis == "per_unit":
            return any(item.fits_budget(self.filter_units, self.budget.maximum) for item in available)
        if basis == "total_for_requested_length":
            return any((rate := item.rates.get(self.length.unit)) is not None
                       and rate * self.length.amount <= self.budget.maximum for item in available)
        if basis == "period_unknown":
            return any(rate <= self.budget.maximum for item in available for rate in item.rates.values())
        return False

    def _price_fields(self, item: Item) -> dict:
        """ยอดรวมและผลเทียบงบคำนวณจากเรตจริงทั้งหมด ผู้เขียนจึงไม่ต้องคำนวณหรือเดาช่วงเวลาของงบเอง"""
        fields: dict = {}
        total = None
        if self.length is not None and self.length.unit in item.rates:
            total = item.rates[self.length.unit] * self.length.amount
            amount = format(Decimal(str(self.length.amount)).normalize(), "f")
            fields["total_for_requested_length"] = f"{self._money(total)} ({amount} {self._label(self.length.unit)})"
        basis = self.budget_basis()
        if basis == "per_unit":
            fits = item.fits_budget(self.filter_units, self.budget.maximum)
            fields["within_budget"] = fits
            if not fits:
                over = [(rate - self.budget.maximum, unit) for unit in self.filter_units
                        if (rate := item.rates.get(unit)) is not None]
                if over:
                    gap, unit = min(over)
                    fields["over_budget_by"] = f"{self._money(gap)}ต่อ{self._label(unit)}"
        elif basis == "total_for_requested_length" and total is not None:
            fields["within_budget"] = total <= self.budget.maximum
            if total > self.budget.maximum:
                fields["over_budget_by"] = self._money(total - self.budget.maximum)
        elif basis == "period_unknown":
            fields["within_budget_by_period"] = {
                f"ต่อ{self._label(unit)}": rate <= self.budget.maximum for unit, rate in item.rates.items()}
        return fields

    @property
    def item_ids(self) -> tuple[str, ...]:
        return tuple(item.id for item in self.items)

    @property
    def article_ids(self) -> tuple[str, ...]:
        return tuple(article.id for article in self.articles)

    @property
    def web(self) -> dict[str, SearchSource]:
        # ผลค้นที่ไม่สำเร็จไม่มีแหล่งให้อ้าง คำตอบจึงอ้างว่าค้นมาแล้วไม่ได้
        if self.search is None or self.search.status != "ok":
            return {}
        return {f"web:{index}": source for index, source in enumerate(self.search.sources)}

    def item_records(self) -> list[dict]:
        records = []
        for item in self.items:
            shown = presented_record(item, self.presentation)
            record = {
                "id": item.id, "name": item.name, "category": item.category,
                "available": item.is_available, "status": shown["status_display"],
                "prices": shown["rates_display"],
                "description": item.description,
                "damage_fee": shown["damage_fee_display"], "late_return_fee": shown["late_return_fee_display"],
                "damage_terms": item.damage_terms,
                **self._price_fields(item),
            }
            records.append(record)
        return records

    def article_records(self) -> list[dict]:
        return [{"id": article.id, "title": article.title, "content": article.content} for article in self.articles]

    def web_payload(self) -> dict | None:
        if self.search is None:
            return None
        return {"status": self.search.status, "query": self.search.query,
                "sources": [{"id": key, **source.model_dump(include={"title", "domain", "snippet"})}
                            for key, source in self.web.items()]}

    def evidence_numbers(self, request: ChatRequestDTO) -> set[Decimal]:
        """ตัวเลขทุกตัวที่มีที่มาจริงใน turn นี้ ใช้ตรวจจำนวนเงินในคำตอบ"""
        texts = [request.effective_message, *(message.content for message in request.history)]
        for record in self.item_records():
            texts.extend(str(value) for value in record.values())
        texts.extend(article.content for article in self.articles)
        texts.extend(source.snippet for source in self.web.values())
        return numbers_in(texts)

    def rates(self) -> list[float]:
        return [rate for item in self.items for rate in (*item.rates.values(), item.damage_fee, item.late_return_fee)
                if rate]


def presentation_for(base: dict, budget: BudgetConstraint | None, items: list[Item],
                     length: RentalLength | None = None) -> dict:
    """ราคาบนการ์ดใช้หน่วยงบที่ผู้ใช้ระบุ หรือหน่วยของระยะเวลาที่ขอ เมื่อคลังมีหน่วยนั้น ไม่งั้นใช้เรตหลักของแต่ละประกาศ"""
    unit = next(iter(budget_units(items, budget)), None)
    if unit is None and length is not None and any(length.unit in item.rates for item in items):
        unit = length.unit
    return {**base, "preferred_unit": unit} if unit else dict(base)


def approved_articles(knowledge: KnowledgeSnapshot) -> tuple[list[KnowledgeArticle], list[str]]:
    """บทความที่อนุมัติแล้ว และชื่อหัวข้อที่ยังไม่มีคำตอบที่อนุมัติ (ใช้บอกข้อจำกัดตามจริง)"""
    approved_ids = {article.id for article in knowledge.articles}
    pending = [topic.title for topic in knowledge.topics if topic.status != "approved" and topic.id not in approved_ids]
    return list(knowledge.articles), pending
