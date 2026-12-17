"""Zero-dependency Upstash Redis (REST API) storage backend for persistent Vercel deployments.

Uses Redis Lua scripts (`EVAL`) for atomic 11-slot reservation and automatic expiration
of stale `PENDING_PAYMENT` holds across all serverless containers.
"""

from __future__ import annotations

import json
import secrets
import ssl
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from backend.db import COUNTED_PAID_STATUSES, DatabaseError, iso, utc_now

REDIS_USER_AGENT = "TriMenhDo/1.0 (+https://tri-menh-do.vercel.app)"

_LUA_CREATE_ORDER = """
local orders_key = KEYS[1]
local transfer_idx_key = KEYS[2]
local payos_idx_key = KEYS[3]
local idem_key = KEYS[4]

local order_code = ARGV[1]
local transfer_code = ARGV[2]
local payos_code = ARGV[3]
local now_iso = ARGV[4]
local slots_total = tonumber(ARGV[5])
local consumes_slot = ARGV[6] == '1'
local order_json = ARGV[7]
local req_hash = ARGV[8]

if idem_key ~= '' then
  local existing_idem = redis.call('GET', idem_key)
  if existing_idem then
    local sep = string.find(existing_idem, '|', 1, true)
    if sep then
      local saved_hash = string.sub(existing_idem, 1, sep - 1)
      local saved_code = string.sub(existing_idem, sep + 1)
      if saved_hash ~= req_hash then
        return 'ERR:IDEM_CONFLICT'
      end
      return 'REPLAY:' .. saved_code
    end
  end
end

if redis.call('HEXISTS', orders_key, order_code) == 1 then
  return 'ERR:DUPLICATE_CODE'
end
if redis.call('HEXISTS', transfer_idx_key, transfer_code) == 1 then
  return 'ERR:DUPLICATE_CODE'
end
if redis.call('HEXISTS', payos_idx_key, payos_code) == 1 then
  return 'ERR:DUPLICATE_CODE'
end

local all_vals = redis.call('HVALS', orders_key)
local used = 0
for i = 1, #all_vals do
  local o = cjson.decode(all_vals[i])
  if o.status == 'PENDING_PAYMENT' and o.reserved_until and o.reserved_until < now_iso then
    o.status = 'EXPIRED'
    o.updated_at = now_iso
    redis.call('HSET', orders_key, o.order_code, cjson.encode(o))
  elseif o.consumes_slot then
    if o.status == 'PAID' or o.status == 'DELIVERED' or o.status == 'AWAITING_CONFIRMATION' then
      used = used + 1
    elseif o.status == 'PENDING_PAYMENT' and (not o.reserved_until or o.reserved_until >= now_iso) then
      used = used + 1
    end
  end
end

if consumes_slot and used >= slots_total then
  return 'ERR:SOLD_OUT'
end

redis.call('HSET', orders_key, order_code, order_json)
redis.call('HSET', transfer_idx_key, transfer_code, order_code)
redis.call('HSET', payos_idx_key, payos_code, order_code)
if idem_key ~= '' then
  redis.call('SET', idem_key, req_hash .. '|' .. order_code, 'EX', 86400)
end
return 'OK'
"""


def _ssl_context() -> ssl.SSLContext:
    cafile = "/etc/ssl/cert.pem" if Path("/etc/ssl/cert.pem").is_file() else None
    return ssl.create_default_context(cafile=cafile) if cafile else ssl.create_default_context()


class UpstashRedisDatabase:
    """Drop-in replacement for `backend.db.Database` backed by Upstash Redis REST API."""

    backend_name = "upstash_redis"
    is_persistent = True

    def __init__(self, rest_url: str, rest_token: str, slots_total: int = 11, key_prefix: str = "tmd"):
        self.rest_url = rest_url.rstrip("/")
        self.rest_token = rest_token
        self.slots_total = slots_total
        self.prefix = key_prefix

        self.orders_key = f"{self.prefix}:orders"
        self.transfer_idx_key = f"{self.prefix}:idx:transfer"
        self.payos_idx_key = f"{self.prefix}:idx:payos"
        self.payment_refs_key = f"{self.prefix}:payment_refs"
        self.payment_events_key = f"{self.prefix}:payment_events"
        self.email_logs_key = f"{self.prefix}:email_logs"
        self.email_seq_key = f"{self.prefix}:email_seq"
        self.order_seq_key = f"{self.prefix}:order_seq"
        self.waitlist_key = f"{self.prefix}:waitlist"

    def _cmd(self, *args: Any) -> Any:
        payload = json.dumps(list(args), ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            self.rest_url,
            data=payload,
            headers={
                "Authorization": f"Bearer {self.rest_token}",
                "Content-Type": "application/json",
                "User-Agent": REDIS_USER_AGENT,
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, context=_ssl_context(), timeout=12) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")
            raise RuntimeError(f"Upstash Redis HTTP {exc.code}: {detail}") from exc
        if isinstance(data, dict) and data.get("error"):
            raise RuntimeError(f"Upstash Redis error: {data['error']}")
        return data.get("result") if isinstance(data, dict) else data

    def _load_all_orders_and_expire(self) -> tuple[list[dict[str, Any]], datetime]:
        now = utc_now()
        now_iso = iso(now) or ""
        raw_map = self._cmd("HGETALL", self.orders_key) or []
        orders: list[dict[str, Any]] = []
        # Upstash returns flat list [k1, v1, k2, v2, ...]
        if isinstance(raw_map, dict):
            items = list(raw_map.items())
        else:
            items = [(raw_map[i], raw_map[i + 1]) for i in range(0, len(raw_map) - 1, 2)]

        for _, raw_val in items:
            try:
                order = json.loads(raw_val)
            except Exception:
                continue
            if (
                order.get("status") == "PENDING_PAYMENT"
                and order.get("reserved_until")
                and order["reserved_until"] < now_iso
            ):
                order["status"] = "EXPIRED"
                order["updated_at"] = now_iso
                self._cmd("HSET", self.orders_key, order["order_code"], json.dumps(order, ensure_ascii=False))
            orders.append(order)

        orders.sort(key=lambda o: int(o.get("id") or 0), reverse=True)
        return orders, now

    def _compute_stats(self, orders: list[dict[str, Any]], now: datetime) -> dict[str, Any]:
        now_iso = iso(now) or ""
        paid = 0
        awaiting = 0
        pending = 0
        revenue = 0
        for o in orders:
            st = o.get("status")
            if st in COUNTED_PAID_STATUSES:
                revenue += int(o.get("total_vnd") or 0)
            if not o.get("consumes_slot", True):
                continue
            if st in COUNTED_PAID_STATUSES:
                paid += 1
            elif st == "AWAITING_CONFIRMATION":
                awaiting += 1
            elif st == "PENDING_PAYMENT" and (not o.get("reserved_until") or o["reserved_until"] >= now_iso):
                pending += 1

        waitlist_count = int(self._cmd("HLEN", self.waitlist_key) or 0)
        used = paid + awaiting + pending
        remaining = max(0, self.slots_total - used)
        return {
            "slots_total": self.slots_total,
            "slots_paid": paid,
            "slots_awaiting_confirmation": awaiting,
            "slots_reserved_pending": pending,
            "slots_taken": used,
            "slots_remaining": remaining,
            "sold_out": remaining == 0,
            "waitlist_count": waitlist_count,
            "revenue_paid_vnd": revenue,
        }

    def expire_stale(self) -> int:
        orders, _ = self._load_all_orders_and_expire()
        return sum(1 for o in orders if o.get("status") == "EXPIRED")

    def get_public_stats(self) -> dict[str, Any]:
        orders, now = self._load_all_orders_and_expire()
        stats = self._compute_stats(orders, now)
        return {k: v for k, v in stats.items() if k != "revenue_paid_vnd"}

    def get_admin_stats(self) -> dict[str, Any]:
        orders, now = self._load_all_orders_and_expire()
        stats = self._compute_stats(orders, now)
        logs = self.list_email_logs(limit=200)
        stats["orders_total"] = len(orders)
        stats["emails_sent"] = sum(1 for l in logs if l.get("status") == "SENT")
        stats["unsure_time_count"] = sum(
            1 for o in orders if o.get("unsure_birth_time") and o.get("status") != "EXPIRED"
        )
        return stats

    def _save_order(self, order: dict[str, Any]) -> None:
        self._cmd("HSET", self.orders_key, order["order_code"], json.dumps(order, ensure_ascii=False))

    def create_order_with_idempotency(
        self,
        payload: dict[str, Any],
        *,
        transfer_prefix: str,
        reserve_minutes: int,
        idempotency_key: str | None = None,
        request_hash: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        idem_redis_key = f"{self.prefix}:idem:{idempotency_key}" if idempotency_key else ""
        if idem_redis_key:
            cached = self._cmd("GET", idem_redis_key)
            if isinstance(cached, str) and "|" in cached:
                saved_hash, saved_code = cached.split("|", 1)
                if saved_hash != (request_hash or ""):
                    raise DatabaseError(
                        "IDEMPOTENCY_KEY_REUSED",
                        "Khóa Idempotency-Key đã được dùng cho một đơn hàng có nội dung khác.",
                        422,
                    )
                existing = self.get_order_by_code(saved_code)
                if existing:
                    return existing, True

        now = utc_now()
        date_part = now.strftime("%y%m%d")
        alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
        base_num = int(now.strftime("%y%m%d%H%M%S")) * 100
        reserved_until = iso(now + timedelta(minutes=reserve_minutes))
        now_iso = iso(now) or ""
        consumes_slot = bool(payload.get("consumes_slot", True))
        order_id = int(self._cmd("INCR", self.order_seq_key) or 1)

        for _ in range(15):
            suffix = "".join(secrets.choice(alphabet) for _ in range(4))
            order_code = f"{transfer_prefix}-{date_part}-{suffix}"
            transfer_code = f"{transfer_prefix}{date_part[2:]}{suffix}"
            payos_order_code = base_num + secrets.randbelow(90) + 10

            order: dict[str, Any] = {
                "id": order_id,
                "order_code": order_code,
                "transfer_code": transfer_code,
                "payos_order_code": payos_order_code,
                "payos_payment_link_id": None,
                "payos_checkout_url": None,
                "payos_qr_code": None,
                "payos_bin": None,
                "payos_account_number": None,
                "payos_account_name": None,
                "status": "PENDING_PAYMENT",
                "product_id": payload["product_id"],
                "product_name": payload["product_name"],
                "topic_id": payload.get("topic_id"),
                "topic_name": payload.get("topic_name"),
                "second_topic_id": payload.get("second_topic_id"),
                "second_topic_name": payload.get("second_topic_name"),
                "addons": payload.get("addons", []),
                "consumes_slot": consumes_slot,
                "subtotal_vnd": int(payload["subtotal_vnd"]),
                "discount_vnd": int(payload["discount_vnd"]),
                "total_vnd": int(payload["total_vnd"]),
                "promo_code": payload.get("promo_code"),
                "customer_name": payload["customer_name"],
                "customer_email": payload["customer_email"].lower(),
                "customer_phone": payload.get("customer_phone"),
                "gender": payload["gender"],
                "calendar_type": payload["calendar_type"],
                "birth_date": payload["birth_date"],
                "birth_time": payload.get("birth_time"),
                "birth_place": payload.get("birth_place"),
                "unsure_birth_time": bool(payload.get("unsure_birth_time")),
                "rectification_info": payload.get("rectification_info"),
                "child_birth_year": payload.get("child_birth_year"),
                "main_question": payload.get("main_question"),
                "referral_source": payload.get("referral_source"),
                "payment_provider": None,
                "payment_ref": None,
                "paid_at": None,
                "reserved_until": reserved_until,
                "transferred_at": None,
                "reservation_email_sent_at": None,
                "confirmation_email_sent_at": None,
                "delivered_at": None,
                "admin_note": None,
                "created_at": now_iso,
                "updated_at": now_iso,
            }
            res = self._cmd(
                "EVAL",
                _LUA_CREATE_ORDER,
                4,
                self.orders_key,
                self.transfer_idx_key,
                self.payos_idx_key,
                idem_redis_key,
                order_code,
                transfer_code,
                str(payos_order_code),
                now_iso,
                str(self.slots_total),
                "1" if consumes_slot else "0",
                json.dumps(order, ensure_ascii=False),
                request_hash or "",
            )
            if res == "OK":
                return order, False
            if res == "ERR:IDEM_CONFLICT":
                raise DatabaseError(
                    "IDEMPOTENCY_KEY_REUSED",
                    "Khóa Idempotency-Key đã được dùng cho một đơn hàng có nội dung khác.",
                    422,
                )
            if isinstance(res, str) and res.startswith("REPLAY:"):
                saved_code = res.split(":", 1)[1]
                existing = self.get_order_by_code(saved_code)
                if existing:
                    return existing, True
            if res == "ERR:SOLD_OUT":
                raise DatabaseError(
                    "SOLD_OUT",
                    "Cả 11 suất Pre-order hiện đã được giữ chỗ hoặc thanh toán. Bạn có thể đăng ký danh sách chờ.",
                    409,
                )
        raise DatabaseError("CODE_GEN_FAILED", "Không sinh được mã đơn duy nhất, vui lòng thử lại.", 500)

    def create_order(self, payload: dict[str, Any], *, transfer_prefix: str, reserve_minutes: int) -> dict[str, Any]:
        order, _ = self.create_order_with_idempotency(
            payload,
            transfer_prefix=transfer_prefix,
            reserve_minutes=reserve_minutes,
        )
        return order

    def get_order_by_code(self, order_code: str) -> dict[str, Any] | None:
        raw = self._cmd("HGET", self.orders_key, order_code.strip().upper())
        if not raw:
            return None
        order = json.loads(raw)
        now_iso = iso(utc_now()) or ""
        if order.get("status") == "PENDING_PAYMENT" and order.get("reserved_until") and order["reserved_until"] < now_iso:
            order["status"] = "EXPIRED"
            order["updated_at"] = now_iso
            self._save_order(order)
        return order

    def get_order_by_transfer_code(self, transfer_code: str) -> dict[str, Any] | None:
        code = self._cmd("HGET", self.transfer_idx_key, transfer_code.strip().upper())
        return self.get_order_by_code(str(code)) if code else None

    def get_order_by_payos_code(self, payos_order_code: int) -> dict[str, Any] | None:
        code = self._cmd("HGET", self.payos_idx_key, str(int(payos_order_code)))
        return self.get_order_by_code(str(code)) if code else None

    def set_payos_details(self, order_code: str, data: dict[str, Any]) -> dict[str, Any] | None:
        order = self.get_order_by_code(order_code)
        if not order:
            return None
        order["payos_payment_link_id"] = data.get("paymentLinkId")
        order["payos_checkout_url"] = data.get("checkoutUrl")
        order["payos_qr_code"] = data.get("qrCode")
        order["payos_bin"] = data.get("bin")
        order["payos_account_number"] = data.get("accountNumber")
        order["payos_account_name"] = data.get("accountName")
        order["payment_provider"] = "payos"
        order["updated_at"] = iso(utc_now())
        self._save_order(order)
        return order

    def mark_awaiting_confirmation(self, order_code: str, customer_email: str) -> dict[str, Any]:
        order = self.get_order_by_code(order_code)
        if not order or order["customer_email"].lower() != customer_email.strip().lower():
            raise DatabaseError("NOT_FOUND", "Không tìm thấy đơn hàng khớp mã đơn và email.", 404)
        status = order["status"]
        if status in COUNTED_PAID_STATUSES:
            return order
        if status == "EXPIRED":
            raise DatabaseError(
                "ORDER_EXPIRED",
                "Thời gian giữ chỗ 15 phút đã hết. Vui lòng tạo lại đơn mới hoặc liên hệ hỗ trợ nếu bạn đã chuyển khoản.",
                409,
            )
        if status == "CANCELLED":
            raise DatabaseError("ORDER_CANCELLED", "Đơn hàng này đã bị hủy.", 409)
        now_iso = iso(utc_now())
        order["status"] = "AWAITING_CONFIRMATION"
        order["transferred_at"] = order.get("transferred_at") or now_iso
        order["updated_at"] = now_iso
        self._save_order(order)
        return order

    def mark_paid(
        self,
        order_code: str,
        *,
        provider: str,
        payment_ref: str | None = None,
        amount_vnd: int | None = None,
        allow_expired_override: bool = False,
        raw_payload: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], bool]:
        order = self.get_order_by_code(order_code)
        if not order:
            raise DatabaseError("NOT_FOUND", "Không tìm thấy đơn hàng.", 404)

        ref_key = f"{provider}:{payment_ref}" if payment_ref else None
        if ref_key and self._cmd("SISMEMBER", self.payment_refs_key, ref_key) and order["status"] in COUNTED_PAID_STATUSES:
            return order, False
        if order["status"] in COUNTED_PAID_STATUSES:
            return order, False

        if order["status"] in ("EXPIRED", "CANCELLED") and not allow_expired_override:
            raise DatabaseError(
                "ORDER_CLOSED",
                f"Đơn đang ở trạng thái {order['status']}, cần admin kiểm tra đối soát thủ công.",
                409,
            )
        if order["status"] in ("EXPIRED", "CANCELLED") and allow_expired_override and order.get("consumes_slot", True):
            stats = self.get_public_stats()
            if stats["slots_remaining"] <= 0:
                raise DatabaseError(
                    "SLOTS_FULL",
                    "Quỹ 11 suất hiện đã đầy. Vui lòng tăng SLOTS_TOTAL hoặc hoàn tiền cho khách.",
                    409,
                )

        if amount_vnd is not None and amount_vnd < int(order["total_vnd"]):
            self.log_payment_event(
                order_code=order["order_code"],
                provider=provider,
                external_ref=payment_ref,
                amount_vnd=amount_vnd,
                raw_payload=raw_payload or {},
                outcome="AMOUNT_MISMATCH",
            )
            raise DatabaseError(
                "AMOUNT_MISMATCH",
                f"Số tiền nhận ({amount_vnd:,}đ) nhỏ hơn giá trị đơn ({order['total_vnd']:,}đ).",
                422,
            )

        now_iso = iso(utc_now())
        order["status"] = "PAID"
        order["payment_provider"] = provider
        order["payment_ref"] = payment_ref or order.get("payment_ref")
        order["paid_at"] = now_iso
        order["updated_at"] = now_iso
        self._save_order(order)
        if ref_key:
            self._cmd("SADD", self.payment_refs_key, ref_key)
        self.log_payment_event(
            order_code=order["order_code"],
            provider=provider,
            external_ref=payment_ref,
            amount_vnd=amount_vnd if amount_vnd is not None else int(order["total_vnd"]),
            raw_payload=raw_payload or {},
            outcome="PAID",
        )
        return order, True

    def mark_delivered(self, order_code: str, note: str | None = None) -> dict[str, Any]:
        order = self.get_order_by_code(order_code)
        if not order:
            raise DatabaseError("NOT_FOUND", "Không tìm thấy đơn hàng.", 404)
        if order["status"] not in COUNTED_PAID_STATUSES:
            raise DatabaseError("NOT_PAID", "Chỉ có thể đánh dấu Đã giao cho đơn đã thanh toán.", 409)
        now_iso = iso(utc_now())
        order["status"] = "DELIVERED"
        order["delivered_at"] = order.get("delivered_at") or now_iso
        if note:
            order["admin_note"] = note
        order["updated_at"] = now_iso
        self._save_order(order)
        return order

    def cancel_order(self, order_code: str, note: str | None = None) -> dict[str, Any]:
        order = self.get_order_by_code(order_code)
        if not order:
            raise DatabaseError("NOT_FOUND", "Không tìm thấy đơn hàng.", 404)
        if order["status"] in COUNTED_PAID_STATUSES:
            raise DatabaseError("ALREADY_PAID", "Không thể hủy đơn đã thanh toán qua nút này.", 409)
        order["status"] = "CANCELLED"
        if note:
            order["admin_note"] = note
        order["updated_at"] = iso(utc_now())
        self._save_order(order)
        return order

    def mark_email_sent_on_order(self, order_code: str, field: str) -> None:
        if field not in ("reservation_email_sent_at", "confirmation_email_sent_at"):
            raise ValueError("Invalid email timestamp field")
        order = self.get_order_by_code(order_code)
        if not order:
            return
        now_iso = iso(utc_now())
        order[field] = now_iso
        order["updated_at"] = now_iso
        self._save_order(order)

    def log_email(
        self,
        *,
        order_code: str | None,
        recipient: str,
        template: str,
        subject: str,
        provider: str,
        status: str,
        error_message: str | None = None,
        preview_file: str | None = None,
    ) -> int:
        log_id = int(self._cmd("INCR", self.email_seq_key) or 1)
        entry = {
            "id": log_id,
            "order_code": order_code,
            "recipient": recipient,
            "template": template,
            "subject": subject,
            "provider": provider,
            "status": status,
            "error_message": error_message,
            "preview_file": preview_file,
            "created_at": iso(utc_now()),
        }
        self._cmd("LPUSH", self.email_logs_key, json.dumps(entry, ensure_ascii=False))
        self._cmd("LTRIM", self.email_logs_key, 0, 199)
        return log_id

    def log_payment_event(
        self,
        *,
        order_code: str | None,
        provider: str,
        external_ref: str | None,
        amount_vnd: int | None,
        raw_payload: dict[str, Any],
        outcome: str,
    ) -> None:
        entry = {
            "order_code": order_code,
            "provider": provider,
            "external_ref": external_ref,
            "amount_vnd": amount_vnd,
            "raw_payload": raw_payload,
            "outcome": outcome,
            "created_at": iso(utc_now()),
        }
        self._cmd("LPUSH", self.payment_events_key, json.dumps(entry, ensure_ascii=False))
        self._cmd("LTRIM", self.payment_events_key, 0, 199)

    def list_orders(self, status: str | None = None) -> list[dict[str, Any]]:
        orders, _ = self._load_all_orders_and_expire()
        if status and status.upper() != "ALL":
            return [o for o in orders if o.get("status") == status.upper()]
        return orders

    def list_email_logs(self, limit: int = 50) -> list[dict[str, Any]]:
        raw_list = self._cmd("LRANGE", self.email_logs_key, 0, max(0, limit - 1)) or []
        out = []
        for item in raw_list:
            try:
                out.append(json.loads(item))
            except Exception:
                continue
        return out

    def add_waitlist(self, *, name: str, email: str, phone: str, interest: str, note: str) -> dict[str, Any]:
        clean_email = email.strip().lower()
        clean_interest = interest.strip() or "beta_next"
        field = f"{clean_email}::{clean_interest}"
        existing_raw = self._cmd("HGET", self.waitlist_key, field)
        created_at = iso(utc_now())
        if existing_raw:
            try:
                created_at = json.loads(existing_raw).get("created_at") or created_at
            except Exception:
                pass
        entry = {
            "name": name.strip(),
            "email": clean_email,
            "phone": phone.strip(),
            "interest": clean_interest,
            "note": note.strip(),
            "created_at": created_at,
        }
        self._cmd("HSET", self.waitlist_key, field, json.dumps(entry, ensure_ascii=False))
        return entry

    def list_waitlist(self) -> list[dict[str, Any]]:
        raw_map = self._cmd("HGETALL", self.waitlist_key) or []
        if isinstance(raw_map, dict):
            vals = list(raw_map.values())
        else:
            vals = [raw_map[i + 1] for i in range(0, len(raw_map) - 1, 2)]
        items = []
        for v in vals:
            try:
                items.append(json.loads(v))
            except Exception:
                continue
        items.sort(key=lambda x: x.get("created_at") or "", reverse=True)
        return items
