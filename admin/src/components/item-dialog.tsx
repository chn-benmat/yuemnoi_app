"use client";

import { useEffect, useRef, type ReactNode } from "react";
import { X } from "lucide-react";
import { date, display, formatPrice, type Row } from "@/lib/catalog";
import { Badge } from "./primitives";

// รูปสินค้าอาจมาเป็น array, JSON string หรือ comma-separated ตามแหล่งข้อมูลเดิม
export function imageUrls(value: unknown): string[] {
  if (Array.isArray(value))
    return value.filter((url): url is string => typeof url === "string");
  if (typeof value !== "string" || !value.trim()) return [];
  const trimmed = value.trim();
  try {
    const parsed: unknown = JSON.parse(trimmed);
    return Array.isArray(parsed)
      ? parsed.filter((url): url is string => typeof url === "string")
      : [trimmed];
  } catch {
    return trimmed
      .split(",")
      .map((url) => url.trim())
      .filter(Boolean);
  }
}

export type ItemAction = "approve" | "reject" | "toggle-hidden";

export function itemStatus(r: Row) {
  return r.status === "pending_review" || r.status === "rejected"
    ? r.status
    : r.moderation_hidden
      ? "ซ่อน"
      : r.status;
}

export function ItemDialog({
  row,
  preview,
  busy,
  onClose,
  onAction,
}: {
  row: Row;
  preview: boolean;
  busy: boolean;
  onClose: () => void;
  onAction: (action: ItemAction) => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const images = imageUrls(row.item_image_url);
  const pending = row.status === "pending_review";
  const rejected = row.status === "rejected";

  useEffect(() => {
    const dialog = ref.current;
    dialog?.showModal();
    return () => dialog?.close();
  }, []);

  const fields: [string, ReactNode][] = [
    ["เจ้าของ", display(row.owner_name)],
    ["หมวดหมู่", display(row.category)],
    ["ราคา/ชั่วโมง", formatPrice(row.hourly_rate)],
    ["ราคา/วัน", formatPrice(row.daily_rate)],
    ["วันที่ลงประกาศ", date(row.created_at)],
  ];

  return (
    <dialog
      className="complaint-dialog item-dialog"
      ref={ref}
      aria-labelledby="item-dialog-title"
      onCancel={(event) => {
        event.preventDefault();
        if (!busy) onClose();
      }}
    >
      <div className="dialog-heading">
        <h2 id="item-dialog-title">จัดการสินค้า</h2>
        <button
          type="button"
          className="icon-button"
          aria-label="ปิด"
          disabled={busy}
          onClick={onClose}
        >
          <X size={20} />
        </button>
      </div>
      {images.length > 0 ? (
        <div className="item-gallery">
          {images.map((url, index) => (
            <a key={url + index} href={url} target="_blank" rel="noreferrer">
              <img
                src={url}
                alt={`รูปสินค้า ${index + 1}`}
                onError={(event) => {
                  event.currentTarget.style.visibility = "hidden";
                }}
              />
            </a>
          ))}
        </div>
      ) : (
        <p className="muted">ไม่มีรูปภาพ</p>
      )}
      <div className="complaint-details">
        <div>
          <strong>{display(row.item_name)}</strong>
          <Badge value={itemStatus(row)} />
        </div>
        <p>{display(row.description)}</p>
      </div>
      <dl className="item-fields">
        {fields.map(([label, value]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      <div className="dialog-actions complaint-actions">
        {pending && (
          <>
            <button
              type="button"
              disabled={preview || busy}
              onClick={() => onAction("reject")}
            >
              ปฏิเสธ
            </button>
            <button
              type="button"
              className="primary"
              disabled={preview || busy}
              onClick={() => onAction("approve")}
            >
              {busy ? "กำลังอนุมัติ…" : "อนุมัติและโพสต์"}
            </button>
          </>
        )}
        {!pending && !rejected && (
          <button
            type="button"
            className={row.moderation_hidden ? "primary" : undefined}
            disabled={preview || busy}
            onClick={() => onAction("toggle-hidden")}
          >
            {row.moderation_hidden ? "แสดงอีกครั้ง" : "ซ่อนรายการ"}
          </button>
        )}
        {rejected && <p className="muted">ประกาศนี้ถูกปฏิเสธแล้ว</p>}
      </div>
    </dialog>
  );
}
