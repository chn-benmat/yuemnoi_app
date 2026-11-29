"""One allowlist shared by both evaluation surfaces; never provider response bodies."""
SAFE_TELEMETRY_FIELDS = frozenset({"provider", "model", "status", "http_status", "http_attempts", "usage",
    "error_code", "error_type", "elapsed_seconds", "trace_id", "phase", "logical_call_id", "attempt_index",
    "validation_errors", "queue_seconds", "semaphore_queue_seconds", "reserved_tokens", "estimated_tokens",
    "remaining_stage_seconds", "remaining_turn_seconds", "remaining_stage_seconds_after", "assessment", "admission_scope", "retry_after_seconds"})


def safe_telemetry(rows):
    return [{key:value for key,value in row.items() if key in SAFE_TELEMETRY_FIELDS} for row in rows]


def usage_by_model(rows, trace_id):
    """รวม token ที่ provider รายงานของ turn เดียว แยกตามโมเดล เพื่อให้ตัวรันประเมินคุมงบได้

    อ่านเฉพาะ usage ที่ provider ส่งกลับ ไม่ประมาณเอง แถวที่ไม่มี usage (เช่นล้มก่อนได้ response) ไม่นับ
    ถ้ามีแค่ total_tokens ให้นับเป็น output เพราะราคา output สูงกว่า จึงไม่ประเมินต่ำเกินจริง
    แถวที่ไม่มีชื่อโมเดลใช้ "unknown" ซึ่งไม่มีราคา ทำให้ตัวรันหยุดแทนการเดา
    """
    totals = {}
    for row in rows:
        usage = row.get("usage")
        if row.get("trace_id") != trace_id or not isinstance(usage, dict) or not usage:
            continue
        prompt, completion = usage.get("prompt_tokens"), usage.get("completion_tokens")
        if not isinstance(prompt, int) and not isinstance(completion, int):
            prompt, completion = 0, usage.get("total_tokens")
        entry = totals.setdefault(row.get("model") or "unknown", {"input": 0, "output": 0})
        entry["input"] += prompt if isinstance(prompt, int) else 0
        entry["output"] += completion if isinstance(completion, int) else 0
    return totals
