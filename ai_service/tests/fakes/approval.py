"""ตรวจสถานะ approval ของเอกสารใน repo โดยไม่ผูกว่าต้องเป็น draft ตลอดไป

เมื่อเจ้าของอนุมัติไฟล์จริงแล้ว ชุดทดสอบต้องยังเขียว จึงยอมรับทั้ง draft และ approved
แต่ตรวจให้ตรงกับสถานะนั้น: approved ต้อง digest ตรงและเปิด production, draft ต้องไม่มีข้อมูลผู้อนุมัติ
"""
import copy


def assert_pending_or_approved(value: dict, model) -> None:
    assert value["status"] in ("draft", "approved")
    approval = value["approval"]
    if value["status"] == "approved":
        assert value["production_enabled"] is True
        assert approval["approved_by"] and approval["approved_at"] and approval["content_sha256"]
        # ฉบับอนุมัติต้องโหลดได้แม้ปิด draft และ digest ต้องตรงกับเนื้อหาปัจจุบัน
        document = model.model_validate(value, context={"allow_draft": False})
        assert document.approval.content_sha256 == document.approval_digest()
    else:
        assert value["production_enabled"] is False
        assert approval["approved_by"] is None and approval["approved_at"] is None
        assert approval["content_sha256"] is None


def as_draft(value: dict) -> dict:
    """คืนสำเนาเนื้อหาเดิมในรูป draft เพื่อให้ test ที่แก้ค่าในไฟล์ไม่ชน digest ของฉบับที่อนุมัติแล้ว"""
    draft = copy.deepcopy(value)
    draft.update(status="draft", production_enabled=False)
    draft["approval"] = {"approved_by": None, "approved_at": None,
                         "authorization": value["approval"]["authorization"], "content_sha256": None}
    return draft
