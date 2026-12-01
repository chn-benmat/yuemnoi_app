"""การแสดงราคา/สถานะของสินค้า และการผูก validator เข้ากับ schema ของ structured output"""
from decimal import Decimal
from typing import Callable, Type, TypeVar

from pydantic import BaseModel, create_model, model_validator

T = TypeVar("T", bound=BaseModel)


def presented_record(item, presentation=None):
    record = item.model_dump()
    if presentation:
        # ผู้ใช้ตั้งงบเป็นหน่วยใด ให้ราคาหลักที่แสดงเป็นเรตหน่วยนั้นเมื่อประกาศเปิดไว้ ไม่งั้นใช้เรตหลักเดิม
        unit = presentation.get('preferred_unit')
        unit = unit if unit in item.rates else item.type
        price = item.rates.get(unit, item.price)
        amount = format(Decimal(str(price)).normalize(), presentation['amount_format'])
        period = presentation['unit_labels'].get(unit, unit)
        record.update(unit_display=period, status_display=presentation['status_labels'].get(item.status, item.status),
            price_display=presentation['price_template'].format(amount=amount, currency=presentation['currency'], period=period),
            # แสดงทุกเรตเป็นข้อความเดียว ให้คำตอบอ้างราคาตามหน่วยงบของผู้ใช้ได้ ไม่ใช่แค่เรตหลัก
            rates_display=", ".join(presentation['price_template'].format(
                amount=format(Decimal(str(rate)).normalize(), presentation['amount_format']),
                currency=presentation['currency'], period=presentation['unit_labels'].get(unit, unit))
                for unit, rate in item.rates.items()),
            # ค่าปรับต่อครั้งตามฟอร์มลงประกาศ; 0 คือผู้ให้เช่าไม่ได้กำหนด จึงไม่แสดงเป็นยอด 0 บาท
            **{f'{field}_display': (f"{format(Decimal(fee), presentation['amount_format'])} {presentation['currency']}/ครั้ง"
                                    if fee else 'ไม่ได้กำหนด')
               for field, fee in (('damage_fee', item.damage_fee), ('late_return_fee', item.late_return_fee))})
    return record


def validated_schema(base: Type[T], validate: Callable[[T], None]) -> Type[T]:
    # ตรวจกติกา runtime ระหว่าง decode ของ provider ให้ cascade ลองโมเดลสำรองเมื่อผลไม่ผ่าน แทนการเดา
    def check(self):
        validate(self)
        return self
    return create_model(f"Validated{base.__name__}", __base__=base,
                        __validators__={"runtime_contract": model_validator(mode="after")(check)})
