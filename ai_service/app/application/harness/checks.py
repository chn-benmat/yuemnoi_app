"""การตรวจแบบ deterministic ของข้อความที่ผู้ใช้เห็น

เป็น safety check ของรูปแบบข้อความและตัวเลข ไม่ใช่การตีความเจตนา จึงใช้ regex ได้ตามกฎของ repo
การตรวจที่ทำให้ร่างใช้ไม่ได้แน่นอน (คำลงท้ายระบุเพศ อักษรต่างภาษา) อยู่ใน validator ของ schema
เพื่อให้ cascade ลองโมเดลสำรองทันที ส่วนรูปแบบที่แก้ได้เอง (รหัสแหล่งเว็บ) ลบตอนประกอบคำตอบแทนการปฏิเสธ
"""
import re
from decimal import Decimal, InvalidOperation
from typing import Iterable

from pydantic_core import PydanticCustomError

# คำลงท้ายที่ระบุเพศผู้พูด จับเฉพาะท้ายคำ เพื่อไม่ให้คำอย่าง "คะแนน" ถูกนับ ลบออกได้โดยไม่เปลี่ยนความหมาย
# "คับ" ต้องไม่ต่อจาก "บัง" เพราะ "บังคับ" เป็นคำปกติ (เคยถูกตัดจน "ตามข้อบังคับ" กลายเป็น "ตามข้อบัง")
_GENDERED_PARTICLE = re.compile(r"\s*(?:ครับ|(?<!บัง)คับ|ค่ะ|คะ)(?=$|[\s!?.,:;~)\]\"'…])")
# สรรพนามระบุเพศลบเองไม่ได้ (ประโยคจะขาดประธาน) จึงให้โมเดลเขียนใหม่
_GENDERED_PRONOUN = re.compile(r"ดิฉัน")
# อักษรของภาษาอื่นที่หลุดกลางคำตอบภาษาไทย (เคยพบอักษรจีนกลางประโยค) อนุญาตละติน ตัวเลข สัญลักษณ์ และอีโมจิ
_FOREIGN_SCRIPT = re.compile("[Ѐ-ӿ֐-׿؀-ۿऀ-ॿ぀-ヿ㐀-鿿가-힯豈-﫿]")

_CITATION_GROUP = re.compile(r"\s*\((?:[^()]*?)(?<![A-Za-z])web:\d+(?:\s*,\s*web:\d+)*\)")
_CITATION_BRACKET = re.compile(r"\s*\[\s*(?:(?<![A-Za-z])web:\d+(?:\s*,\s*web:\d+)*)?\s*\]")
_CITATION_BARE = re.compile(r"\s*(?<![A-Za-z])web:\d+")

# จำนวนเงินที่ตามด้วยบาทหรือนำหน้าด้วย ฿ เช่น "1,200 บาท" "฿300"
_AMOUNT = re.compile(r"฿\s*(\d[\d,]*(?:\.\d+)?)|(\d[\d,]*(?:\.\d+)?)\s*บาท")
AMOUNT_PATTERN = _AMOUNT
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
# ยอดรวมตามจำนวนชั่วโมง/วันที่ผู้ใช้อาจถาม (เรต x n) ถือว่าตรวจได้จากเรตจริง
_MAX_MULTIPLIER = 90


def check_user_text(texts: Iterable[str]) -> None:
    """ยก PydanticCustomError เมื่อข้อความมีสรรพนามระบุเพศหรืออักษรภาษาอื่น (คำลงท้ายลบได้ใน clean_user_text)"""
    for text in texts:
        if _GENDERED_PRONOUN.search(text or ""):
            raise PydanticCustomError(
                "answer_gendered_speech", "User-facing text uses a gendered pronoun",
                {"provider_requirement": "Write ungendered Thai: never use ดิฉัน or other gendered pronouns and "
                                         "never end sentences with ครับ, คับ, ค่ะ or คะ."})
        if _FOREIGN_SCRIPT.search(text or ""):
            raise PydanticCustomError(
                "answer_foreign_script", "User-facing Thai text contains another language's script",
                {"provider_requirement": "Write the reply entirely in Thai; keep only brand or model names in Latin "
                                         "letters and never insert Chinese, Japanese, Korean, Arabic or other scripts."})


def strip_internal_references(text: str) -> str:
    """ลบรหัสแหล่งเว็บแบบภายใน (web:N) ผู้ใช้เห็นลิงก์แหล่งที่มาจาก search_sources แยกอยู่แล้ว"""
    text = _CITATION_GROUP.sub("", text or "")
    text = _CITATION_BRACKET.sub("", text)
    text = _CITATION_BARE.sub("", text)
    return re.sub(r"[ \t]{2,}", " ", text).strip()


# วรรคตอนแบบ fullwidth (เช่น "；") หลุดมาจากโมเดลได้ แปลงเป็นตัวปกติเพื่อให้อ่านเป็นภาษาไทยได้ตามปกติ
_FULLWIDTH = {code: code - 0xFEE0 for code in range(0xFF01, 0xFF5F)}
_SPACES = {0x00A0: " ", 0x202F: " ", 0x2007: " ", 0x200B: None}
# วรรคตอนจีน/ญี่ปุ่น (U+3000-3002) ไม่อยู่ทั้งในช่วง fullwidth และช่วงอักษรที่ validator ปฏิเสธ จึงเคยหลุดถึงผู้ใช้
# ภาษาไทยคั่นประโยคด้วยช่องว่าง "。" จึงแปลงเป็นช่องว่าง ส่วน "、" แปลงเป็นจุลภาค
_CJK_PUNCTUATION = {0x3000: " ", 0x3001: ", ", 0x3002: " "}
_NORMALIZE = {**_FULLWIDTH, **_SPACES, **_CJK_PUNCTUATION}


def _normalize(text: str) -> str:
    return (text or "").translate(_NORMALIZE)


# ชื่อฟิลด์ของ schema ที่ผู้เขียนเผลอคัดลอกลงข้อความ เช่น (match=alternative, reason="...")
_SCHEMA_FIELD = r"(?:match|reason|item_id|knowledge_ids|search_ids)\s*="
_SCHEMA_GROUP = re.compile(r"\s*[(\[][^()\[\]]*?" + _SCHEMA_FIELD + r"[^()\[\]]*[)\]]")
# รวมตัวคั่นที่นำหน้า (เช่น " – match=alternative") เพื่อไม่ให้เหลือขีดค้างท้ายบรรทัด
_SCHEMA_PAIR = re.compile(r"[ \t]*(?:[–\-,;:][ \t]*)?\b" + _SCHEMA_FIELD + r"\s*(?:\"[^\"]*\"|'[^']*'|[A-Za-z_]+)")
_MATCH_LABEL = re.compile(r"\s*[(\[]\s*(?:alternative|exact)\s*[)\]]")


_EMPTY_GROUP = re.compile(r"\s*[(\[]\s*[,;:]?\s*[)\]]")
# คำที่โมเดลใช้นำหน้ารหัสสินค้าภายใน เช่น "(id 345)" "(รหัสสินค้า 345)" "(รายการ 345)" "(item 345)"
_ITEM_ID_LABEL = r"(?:(?i:id|item(?:[ _]?id)?)|ไอดี|รหัส(?:สินค้า)?|รายการ(?:ที่)?|สินค้า(?:ที่)?)"


def _strip_identifier(text: str, identifier: str, *, labels: str) -> str:
    """ลบเฉพาะรหัสภายในและคำนำหน้า เช่น "(ตามบทความ payment.methods)" ข้อความอื่นในวงเล็บเดียวกันต้องอยู่ครบ

    วงเล็บที่ว่างหลังลบจึงถูกลบตาม ไม่ลบทั้งวงเล็บตั้งแต่แรก เพราะในวงเล็บอาจมีข้อเท็จจริงที่ผู้ใช้ถาม
    """
    token = re.escape(identifier)
    text, removed = re.subn(
        r"[ \t]*(?:" + labels + r")?[ \t]*[:#]?[ \t]*(?<![\w.])" + token + r"(?![\w.])[ \t]*[,;]?", " ", text)
    if removed:
        # คำนำหน้าที่ไม่มีรหัสต่อท้ายแล้วและอยู่ลำพังในวงเล็บ เช่น "(ดูบทความ )" ถือเป็นวงเล็บว่าง
        # ทำเฉพาะเมื่อลบรหัสนี้ไปจริง ข้อความอย่าง "(ดู)" ที่ไม่เคยมีรหัสจึงอยู่ครบ
        text = re.sub(r"([(\[])\s*(?:" + labels + r")\s*([)\]])", r"\1\2", text)
    text = _EMPTY_GROUP.sub("", text)
    # วงเล็บที่เหลือเนื้อหาให้ชิดขอบวงเล็บตามปกติ
    return re.sub(r"([(\[])[ \t]+", r"\1", text)


def clean_user_text(text: str, item_ids=(), article_ids=()) -> str:
    """แก้รูปแบบที่แก้เองได้แทนการปฏิเสธร่าง: รหัสภายใน ชื่อฟิลด์ schema รหัสแหล่งเว็บ คำลงท้ายระบุเพศ วรรคตอน fullwidth"""
    # ช่องว่างพิเศษ (non-breaking/narrow) ทำให้ pattern ที่จับช่องว่างปกติพลาดจนเหลือเศษ เช่น "(ดูบทความ  )"
    text = _normalize(text)
    text = _SCHEMA_GROUP.sub("", text)
    text = _SCHEMA_PAIR.sub("", text)
    text = _MATCH_LABEL.sub("", text)
    for item_id in item_ids:
        # รหัสสินค้าเป็นตัวเลขที่ซ้ำกับราคาได้ จึงลบเฉพาะเมื่อมีคำกำกับในวงเล็บและเป็นรหัสสินค้าจริงของ turn
        # (live 2026-12-01: โมเดลเขียน "(รายการ 345)" นอกจาก "(id 345)")
        text = re.sub(r"\s*[(\[]\s*" + _ITEM_ID_LABEL + r"\s*[:#]?\s*" + re.escape(item_id) + r"\s*[)\]]", "", text)
    for article_id in article_ids:
        text = _strip_identifier(text, article_id, labels="ดูบทความ|ตามบทความ|บทความ|อ้างอิง|ตาม|ดู")
    return strip_internal_references(_GENDERED_PARTICLE.sub("", text))


def clean_reply(text: str, item_ids=(), article_ids=()) -> str:
    """ข้อความตอบต่อแสดงเป็นปุ่ม จึงไม่มีตัวหนาแบบ markdown

    ปุ่มที่มี placeholder ของตัวอย่างใน skill (เช่น "<ชื่ออุปกรณ์ที่สนใจ>") ถูกทิ้งทั้งปุ่ม เพราะผู้ใช้กดแล้วส่งข้อความที่ไม่มีความหมาย
    """
    if _PLACEHOLDER.search(text or ""):
        return ""
    return clean_user_text(text, item_ids, article_ids).replace("**", "").strip()


_PLACEHOLDER = re.compile(r"<[^<>\n]{1,40}>")


# คำยี่ห้อ/รุ่นในชื่อที่สั้นกว่านี้ (เช่น "S26" "Pro") ซ้ำกับคำทั่วไปได้ง่าย จึงไม่นับเป็นการเอ่ยถึงสินค้า
_NAME_WORD_CHARACTERS = 4
# ชื่อภาษาไทยมักเป็นคำเดียวยาว ผู้เขียนย่อเหลือส่วนต้น ("กระเป๋าเดินทาง") จึงนับส่วนต้นที่ยาวอย่างน้อยเท่านี้
_NAME_PREFIX_CHARACTERS = 8


def mentions(text: str, name: str, others=()) -> bool:
    """ข้อความเอ่ยถึงสินค้าชิ้นนี้หรือไม่ เทียบสตริงกับชื่อจริงในคลัง ไม่ใช่การตีความเจตนาของผู้ใช้

    นับเมื่อมีชื่อเต็ม, ส่วนต้นของชื่อที่ยาวพอ หรือคำยี่ห้อ/รุ่น (มีอักษรละตินหรือตัวเลข) โดยส่วนต้นและคำนั้น
    ต้องไม่ใช่ของสินค้าชิ้นอื่นใน turn เดียวกัน คำไทยทั่วไปในชื่อ (เช่น "พร้อมใช้งาน") จึงไม่นับ
    """
    name = _fold(name)
    other_names = [other for other in (_fold(entry) for entry in others) if other and other != name]
    return _mention_at(_fold(text), name, other_names) is not None


def mention_spans(text: str, names: list[str]) -> dict[str, list[str]]:
    """ข้อความ (ผ่าน fold_text) ตั้งแต่จุดที่เอ่ยชื่อสินค้าแต่ละชิ้นจนถึงชื่อชิ้นถัดไป ไม่ตัดตามบรรทัด

    ใช้เมื่อข้อมูลของชิ้นหนึ่งอยู่คนละบรรทัดกับชื่อ เช่น bullet ชื่อแล้วบรรทัดถัดไปเป็นราคา
    ชิ้นที่ข้อความไม่เอ่ยถึงไม่อยู่ในผลลัพธ์
    """
    folded = _fold(text)
    names = list(dict.fromkeys(names))
    folded_names = {name: _fold(name) for name in names}
    starts: dict[str, list[int]] = {}
    for name, folded_name in folded_names.items():
        if not folded_name:
            continue
        # ทุกตำแหน่งที่เอ่ยชื่อเต็ม: บทนำมักเอ่ยชื่อทุกชิ้นก่อน แล้วค่อยลงรายละเอียดทีละชิ้น (final review ข้อ 3)
        positions = [index for index in range(len(folded)) if folded.startswith(folded_name, index)]
        if not positions:
            others = [other for other in folded_names.values() if other != folded_name]
            first = _mention_at(folded, folded_name, others)
            positions = [first] if first is not None else []
        if positions:
            starts[name] = positions
    ordered = sorted({position for positions in starts.values() for position in positions})
    spans = {}
    for name, positions in starts.items():
        spans[name] = []
        for position in positions:
            later = [start for start in ordered if start > position]
            spans[name].append(folded[position:later[0] if later else len(folded)])
    return spans


def statement_containing(text: str, quote: str) -> str:
    """ข้อความย่อย (ตามบรรทัดและจุดจบประโยค) ที่มีคำอ้างนี้ ถ้าหาไม่เจอคืนคำอ้างเอง"""
    target = _fold(quote)
    for part in _STATEMENT_SPLIT.split(text or ""):
        if target and target in _fold(part):
            return part.strip(" -•*")
    return quote


def fold_text(text: str) -> str:
    """แปลงข้อความแบบเดียวกับที่ใช้เทียบชื่อสินค้า (ช่องว่างพิเศษ ตัวพิมพ์) ให้ส่วนอื่นเทียบชื่อด้วยกติกาเดียวกัน"""
    return _fold(text)


def _fold(text: str) -> str:
    # ชื่อในคลังอาจมีช่องว่างพิเศษ/zero-width ที่ clean_user_text ลบจากคำตอบไปแล้ว จึงต้องแปลงแบบเดียวกันก่อนเทียบ
    return _normalize(text).casefold().strip()


def _mention_at(text: str, name: str, other_names: list[str]) -> int | None:
    """ตำแหน่งแรกที่ข้อความ (ผ่าน _fold แล้ว) เอ่ยถึงสินค้าชิ้นนี้ ตามกติกาของ mentions"""
    if not name:
        return None
    if name in text:
        return text.index(name)
    for size in range(len(name) - 1, _NAME_PREFIX_CHARACTERS - 1, -1):
        prefix = name[:size].rstrip()
        if (len(prefix) >= _NAME_PREFIX_CHARACTERS and prefix in text
                and not any(other.startswith(prefix) for other in other_names)):
            return text.index(prefix)
    positions = [text.index(word) for word in name.split()
                 if len(word) >= _NAME_WORD_CHARACTERS and re.search(r"[a-z0-9]", word) and word in text
                 and not any(word in other.split() for other in other_names)]
    return min(positions) if positions else None


# แบ่งคำตอบเป็นข้อความย่อยตามบรรทัด หัวข้อย่อย และจุดจบประโยค เพื่อจับว่าข้อความไหนพูดถึงสินค้าชิ้นใด
_STATEMENT_SPLIT = re.compile(r"\n+|(?<=[.!?])\s+|\s+[-•]\s+|\s+–\s+(?=\*\*)")


def _parts_by_listing(statement: str, folded_names: dict[str, str]) -> list[tuple[str, str]]:
    """ตัดข้อความย่อยตามตำแหน่งที่เอ่ยชื่อสินค้าแต่ละชิ้น

    ภาษาไทยคั่นประโยคด้วยช่องว่าง ย่อหน้าเดียวจึงพูดถึงหลายชิ้นได้ ("เต็นท์ A นอนได้ 4 คน ส่วนเต็นท์ B ...")
    แต่ละชิ้นจึงได้เฉพาะข้อความตั้งแต่ชื่อของมันจนถึงชื่อถัดไป ไม่ใช่ทั้งย่อหน้า
    """
    folded = _fold(statement)
    # ตำแหน่งนับใน folded ถ้าความยาวต่างจากต้นฉบับ (อักขระที่ถูกแปลง) ให้ตัดจาก folded แทน
    source = statement.strip() if len(folded) == len(statement.strip()) else folded
    found = []
    for name, folded_name in folded_names.items():
        others = [other for other in folded_names.values() if other != folded_name]
        position = _mention_at(folded, folded_name, others)
        if position is not None:
            found.append((position, name))
    starts = sorted({position for position, _ in found})
    parts = []
    for position, name in found:
        index = starts.index(position)
        begin = 0 if index == 0 else position
        end = starts[index + 1] if index + 1 < len(starts) else len(source)
        parts.append((name, source[begin:end].strip(" -•*")))
    return parts


def listing_claims(text: str, listings: list[dict], catalog_names=()) -> list[dict]:
    """ประโยคในคำตอบที่พูดถึงสินค้าแต่ละชิ้น จับคู่กับสิ่งที่ประกาศระบุจริง ให้ผู้ตรวจเทียบทีละชิ้น

    เป็นการเทียบชื่อสินค้าแบบสตริงเพื่อจัดหลักฐาน ผู้ตรวจอิสระเป็นผู้ตัดสินว่าคำอ้างขัดกับประกาศหรือไม่
    listings: [{"name", "description", "damage_terms"}] ของสินค้าที่ร่างแนะนำ
    catalog_names: ชื่อสินค้าทุกชิ้นที่ผู้เขียนเห็น ใช้กันไม่ให้ประโยคของชิ้นที่ไม่ได้เลือกแต่ชื่อขึ้นต้นเหมือนกัน
    ถูกนับเป็นคำอ้างของชิ้นที่เลือก (กติกาเดียวกับการเก็บการ์ดใน harness)
    """
    statements = [part.strip(" -•*") for part in _STATEMENT_SPLIT.split(text or "") if part.strip(" -•*")]
    names = list(dict.fromkeys([*(listing["name"] for listing in listings), *catalog_names]))
    folded_names = {name: _fold(name) for name in names}
    about: dict[str, list[str]] = {listing["name"]: [] for listing in listings}
    for statement in statements:
        for name, part in _parts_by_listing(statement, folded_names):
            if name in about and part:
                about[name].append(part)
    claims = []
    for listing in listings:
        if about[listing["name"]]:
            claims.append({"listing": listing["name"], "listing_says": listing["description"],
                           "damage_terms": listing["damage_terms"], "reply_says": about[listing["name"]]})
    return claims


def _decimal(raw: str) -> Decimal | None:
    try:
        return Decimal(raw.replace(",", ""))
    except InvalidOperation:
        return None


def numbers_in(texts: Iterable[str]) -> set[Decimal]:
    found = set()
    for text in texts:
        for raw in _NUMBER.findall(text or ""):
            value = _decimal(raw)
            if value is not None:
                found.add(value)
    return found


def unverified_amounts(text: str, evidence_numbers: set[Decimal], rates: Iterable[float]) -> list[str]:
    """จำนวนเงินในคำตอบที่ไม่พบในหลักฐานและคำนวณจากเรตจริงไม่ได้

    ใช้เป็นหลักฐานประกอบให้ผู้ตรวจอิสระ ไม่ปัดตกเอง เพราะยอดรวมหลายรายการคำนวณได้หลายแบบ
    """
    derivable = {Decimal(str(rate)) * n for rate in rates for n in range(1, _MAX_MULTIPLIER + 1)}
    allowed = evidence_numbers | derivable
    flagged = []
    for match in _AMOUNT.finditer(text or ""):
        raw = match.group(1) or match.group(2)
        value = _decimal(raw)
        if value is not None and value not in allowed and match.group(0).strip() not in flagged:
            flagged.append(match.group(0).strip())
    return flagged
