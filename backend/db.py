"""SQLite persistence layer with atomic slot reservation and idempotent payment tracking."""

from __future__ import annotations

import json
import secrets
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ACTIVE_RESERVE_STATUSES = ("PENDING_PAYMENT", "AWAITING_CONFIRMATION")
COUNTED_PAID_STATUSES = ("PAID", "DELIVERED")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).isoformat()


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class DatabaseError(Exception):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


class Database:
    def __init__(self, path: Path, slots_total: int = 11):
        self.path = path
        self.slots_total = slots_total
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=15.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def init_schema(self) -> None:
        conn = self._connect()
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS orders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    order_code TEXT UNIQUE NOT NULL,
                    transfer_code TEXT UNIQUE NOT NULL,
                    status TEXT NOT NULL,
                    product_id TEXT NOT NULL,
                    product_name TEXT NOT NULL,
                    topic_id TEXT,
                    topic_name TEXT,
                    second_topic_id TEXT,
                    second_topic_name TEXT,
                    addons_json TEXT NOT NULL DEFAULT '[]',
                    consumes_slot INTEGER NOT NULL DEFAULT 1,
                    subtotal_vnd INTEGER NOT NULL,
                    discount_vnd INTEGER NOT NULL DEFAULT 0,
                    total_vnd INTEGER NOT NULL,
                    promo_code TEXT,
                    customer_name TEXT NOT NULL,
                    customer_email TEXT NOT NULL,
                    customer_phone TEXT,
                    gender TEXT NOT NULL,
                    calendar_type TEXT NOT NULL DEFAULT 'solar',
                    birth_date TEXT NOT NULL,
                    birth_time TEXT,
                    birth_place TEXT,
                    unsure_birth_time INTEGER NOT NULL DEFAULT 0,
                    rectification_json TEXT,
                    child_birth_year TEXT,
                    main_question TEXT,
                    referral_source TEXT,
                    payment_provider TEXT,
                    payment_ref TEXT,
                    payos_order_code INTEGER UNIQUE,
                    payos_payment_link_id TEXT,
                    payos_checkout_url TEXT,
                    payos_qr_code TEXT,
                    payos_bin TEXT,
                    payos_account_number TEXT,
                    payos_account_name TEXT,
                    paid_at TEXT,
                    reserved_until TEXT,
                    transferred_at TEXT,
                    reservation_email_sent_at TEXT,
                    confirmation_email_sent_at TEXT,
                    delivered_at TEXT,
                    admin_note TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);
                CREATE INDEX IF NOT EXISTS idx_orders_email ON orders(customer_email);
                CREATE INDEX IF NOT EXISTS idx_orders_transfer_code ON orders(transfer_code);

                CREATE TABLE IF NOT EXISTS payment_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    order_code TEXT,
                    provider TEXT NOT NULL,
                    external_ref TEXT,
                    amount_vnd INTEGER,
                    raw_payload_json TEXT NOT NULL,
                    outcome TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE UNIQUE INDEX IF NOT EXISTS idx_payment_ext_ref
                    ON payment_events(provider, external_ref)
                    WHERE external_ref IS NOT NULL AND external_ref != '';

                CREATE TABLE IF NOT EXISTS email_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    order_code TEXT,
                    recipient TEXT NOT NULL,
                    template TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    status TEXT NOT NULL,
                    error_message TEXT,
                    preview_file TEXT,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS waitlist (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT,
                    email TEXT NOT NULL,
                    phone TEXT,
                    interest TEXT NOT NULL,
                    note TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS idx_waitlist_email_interest
                    ON waitlist(email, interest);

                CREATE TABLE IF NOT EXISTS idempotency_keys (
                    idem_key TEXT PRIMARY KEY,
                    request_hash TEXT NOT NULL,
                    order_code TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
            # Lightweight migration for pre-existing local SQLite databases
            existing_cols = {
                row[1] for row in conn.execute("PRAGMA table_info(orders)").fetchall()
            }
            migrations = [
                ("payos_order_code", "INTEGER"),
                ("payos_payment_link_id", "TEXT"),
                ("payos_checkout_url", "TEXT"),
                ("payos_qr_code", "TEXT"),
                ("payos_bin", "TEXT"),
                ("payos_account_number", "TEXT"),
                ("payos_account_name", "TEXT"),
                ("rectification_json", "TEXT"),
            ]
            for col_name, col_type in migrations:
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE orders ADD COLUMN {col_name} {col_type}")
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_orders_payos_code ON orders(payos_order_code) WHERE payos_order_code IS NOT NULL"
            )
        finally:
            conn.close()

    def _expire_stale_tx(self, conn: sqlite3.Connection, now: datetime) -> int:
        now_iso = iso(now)
        cur = conn.execute(
            """
            UPDATE orders
               SET status = 'EXPIRED', updated_at = ?
             WHERE status = 'PENDING_PAYMENT'
               AND reserved_until IS NOT NULL
               AND reserved_until < ?
            """,
            (now_iso, now_iso),
        )
        return cur.rowcount

    def expire_stale(self) -> int:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                count = self._expire_stale_tx(conn, utc_now())
                conn.execute("COMMIT")
                return count
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    def _stats_tx(self, conn: sqlite3.Connection, now: datetime) -> dict[str, Any]:
        now_iso = iso(now)
        paid = conn.execute(
            "SELECT COUNT(*) FROM orders WHERE consumes_slot = 1 AND status IN ('PAID', 'DELIVERED')"
        ).fetchone()[0]
        awaiting = conn.execute(
            "SELECT COUNT(*) FROM orders WHERE consumes_slot = 1 AND status = 'AWAITING_CONFIRMATION'"
        ).fetchone()[0]
        pending = conn.execute(
            """
            SELECT COUNT(*) FROM orders
             WHERE consumes_slot = 1
               AND status = 'PENDING_PAYMENT'
               AND reserved_until IS NOT NULL
               AND reserved_until >= ?
            """,
            (now_iso,),
        ).fetchone()[0]
        waitlist_count = conn.execute("SELECT COUNT(*) FROM waitlist").fetchone()[0]
        revenue = conn.execute(
            "SELECT COALESCE(SUM(total_vnd), 0) FROM orders WHERE status IN ('PAID', 'DELIVERED')"
        ).fetchone()[0]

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

    def get_public_stats(self) -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                now = utc_now()
                self._expire_stale_tx(conn, now)
                stats = self._stats_tx(conn, now)
                conn.execute("COMMIT")
                return {k: v for k, v in stats.items() if k != "revenue_paid_vnd"}
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    def get_admin_stats(self) -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                now = utc_now()
                self._expire_stale_tx(conn, now)
                stats = self._stats_tx(conn, now)
                stats["orders_total"] = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
                stats["emails_sent"] = conn.execute(
                    "SELECT COUNT(*) FROM email_logs WHERE status = 'SENT'"
                ).fetchone()[0]
                stats["unsure_time_count"] = conn.execute(
                    "SELECT COUNT(*) FROM orders WHERE unsure_birth_time = 1 AND status != 'EXPIRED'"
                ).fetchone()[0]
                conn.execute("COMMIT")
                return stats
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    def _generate_codes(self, conn: sqlite3.Connection, transfer_prefix: str, now: datetime) -> tuple[str, str, int]:
        date_part = now.strftime("%y%m%d")
        alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
        base_num = int(now.strftime("%y%m%d%H%M%S")) * 100
        for _ in range(20):
            suffix = "".join(secrets.choice(alphabet) for _ in range(4))
            order_code = f"{transfer_prefix}-{date_part}-{suffix}"
            transfer_code = f"{transfer_prefix}{date_part[2:]}{suffix}"
            payos_order_code = base_num + secrets.randbelow(90) + 10
            exists = conn.execute(
                "SELECT 1 FROM orders WHERE order_code = ? OR transfer_code = ? OR payos_order_code = ?",
                (order_code, transfer_code, payos_order_code),
            ).fetchone()
            if not exists:
                return order_code, transfer_code, payos_order_code
        raise DatabaseError("CODE_GEN_FAILED", "Không sinh được mã đơn duy nhất, vui lòng thử lại.", 500)

    def create_order_with_idempotency(
        self,
        payload: dict[str, Any],
        *,
        transfer_prefix: str,
        reserve_minutes: int,
        idempotency_key: str | None = None,
        request_hash: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                now = utc_now()
                self._expire_stale_tx(conn, now)

                if idempotency_key:
                    cutoff_iso = iso(now - timedelta(hours=24))
                    conn.execute("DELETE FROM idempotency_keys WHERE created_at < ?", (cutoff_iso,))
                    idem_row = conn.execute(
                        "SELECT request_hash, order_code FROM idempotency_keys WHERE idem_key = ?",
                        (idempotency_key,),
                    ).fetchone()
                    if idem_row:
                        if idem_row["request_hash"] != (request_hash or ""):
                            raise DatabaseError(
                                "IDEMPOTENCY_KEY_REUSED",
                                "Khóa Idempotency-Key đã được dùng cho một đơn hàng có nội dung khác.",
                                422,
                            )
                        existing = conn.execute(
                            "SELECT * FROM orders WHERE order_code = ?",
                            (idem_row["order_code"],),
                        ).fetchone()
                        if existing:
                            conn.execute("COMMIT")
                            return self._row_to_dict(existing), True

                if payload.get("consumes_slot", True):
                    stats = self._stats_tx(conn, now)
                    if stats["slots_remaining"] <= 0:
                        raise DatabaseError(
                            "SOLD_OUT",
                            "Cả 11 suất Pre-order hiện đã được giữ chỗ hoặc thanh toán. Bạn có thể đăng ký danh sách chờ.",
                            409,
                        )

                order_code, transfer_code, payos_order_code = self._generate_codes(conn, transfer_prefix, now)
                reserved_until = iso(now + timedelta(minutes=reserve_minutes))
                now_iso = iso(now)

                conn.execute(
                    """
                    INSERT INTO orders (
                        order_code, transfer_code, payos_order_code, status,
                        product_id, product_name,
                        topic_id, topic_name,
                        second_topic_id, second_topic_name,
                        addons_json, consumes_slot,
                        subtotal_vnd, discount_vnd, total_vnd, promo_code,
                        customer_name, customer_email, customer_phone,
                        gender, calendar_type, birth_date, birth_time, birth_place,
                        unsure_birth_time, rectification_json, child_birth_year, main_question, referral_source,
                        reserved_until, created_at, updated_at
                    ) VALUES (?, ?, ?, 'PENDING_PAYMENT', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        order_code,
                        transfer_code,
                        payos_order_code,
                        payload["product_id"],
                        payload["product_name"],
                        payload.get("topic_id"),
                        payload.get("topic_name"),
                        payload.get("second_topic_id"),
                        payload.get("second_topic_name"),
                        json.dumps(payload.get("addons", []), ensure_ascii=False),
                        1 if payload.get("consumes_slot", True) else 0,
                        payload["subtotal_vnd"],
                        payload["discount_vnd"],
                        payload["total_vnd"],
                        payload.get("promo_code"),
                        payload["customer_name"],
                        payload["customer_email"].lower(),
                        payload.get("customer_phone"),
                        payload["gender"],
                        payload["calendar_type"],
                        payload["birth_date"],
                        payload.get("birth_time"),
                        payload.get("birth_place"),
                        1 if payload.get("unsure_birth_time") else 0,
                        json.dumps(payload["rectification_info"], ensure_ascii=False) if payload.get("rectification_info") else None,
                        payload.get("child_birth_year"),
                        payload.get("main_question"),
                        payload.get("referral_source"),
                        reserved_until,
                        now_iso,
                        now_iso,
                    ),
                )
                if idempotency_key:
                    conn.execute(
                        "INSERT INTO idempotency_keys (idem_key, request_hash, order_code, created_at) VALUES (?, ?, ?, ?)",
                        (idempotency_key, request_hash or "", order_code, now_iso),
                    )
                row = conn.execute("SELECT * FROM orders WHERE order_code = ?", (order_code,)).fetchone()
                conn.execute("COMMIT")
                return self._row_to_dict(row), False
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    def create_order(self, payload: dict[str, Any], *, transfer_prefix: str, reserve_minutes: int) -> dict[str, Any]:
        order, _ = self.create_order_with_idempotency(
            payload,
            transfer_prefix=transfer_prefix,
            reserve_minutes=reserve_minutes,
        )
        return order

    def _row_to_dict(self, row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        d = dict(row)
        d["addons"] = json.loads(d.pop("addons_json", "[]") or "[]")
        raw_rect = d.pop("rectification_json", None)
        d["rectification_info"] = json.loads(raw_rect) if raw_rect else None
        d["consumes_slot"] = bool(d.get("consumes_slot"))
        d["unsure_birth_time"] = bool(d.get("unsure_birth_time"))
        return d

    def get_order_by_code(self, order_code: str) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                self._expire_stale_tx(conn, utc_now())
                row = conn.execute("SELECT * FROM orders WHERE order_code = ?", (order_code.strip().upper(),)).fetchone()
                conn.execute("COMMIT")
                return self._row_to_dict(row)
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    def get_order_by_transfer_code(self, transfer_code: str) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                self._expire_stale_tx(conn, utc_now())
                row = conn.execute(
                    "SELECT * FROM orders WHERE UPPER(transfer_code) = ?",
                    (transfer_code.strip().upper(),),
                ).fetchone()
                conn.execute("COMMIT")
                return self._row_to_dict(row)
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    def get_order_by_payos_code(self, payos_order_code: int) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                self._expire_stale_tx(conn, utc_now())
                row = conn.execute(
                    "SELECT * FROM orders WHERE payos_order_code = ?",
                    (int(payos_order_code),),
                ).fetchone()
                conn.execute("COMMIT")
                return self._row_to_dict(row)
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    def set_payos_details(self, order_code: str, data: dict[str, Any]) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                now_iso = iso(utc_now())
                conn.execute(
                    """
                    UPDATE orders
                       SET payos_payment_link_id = ?,
                           payos_checkout_url = ?,
                           payos_qr_code = ?,
                           payos_bin = ?,
                           payos_account_number = ?,
                           payos_account_name = ?,
                           payment_provider = 'payos',
                           updated_at = ?
                     WHERE order_code = ?
                    """,
                    (
                        data.get("paymentLinkId"),
                        data.get("checkoutUrl"),
                        data.get("qrCode"),
                        data.get("bin"),
                        data.get("accountNumber"),
                        data.get("accountName"),
                        now_iso,
                        order_code,
                    ),
                )
                row = conn.execute("SELECT * FROM orders WHERE order_code = ?", (order_code,)).fetchone()
                return self._row_to_dict(row)
            finally:
                conn.close()

    def mark_awaiting_confirmation(self, order_code: str, customer_email: str) -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                now = utc_now()
                self._expire_stale_tx(conn, now)
                row = conn.execute(
                    "SELECT * FROM orders WHERE order_code = ? AND LOWER(customer_email) = ?",
                    (order_code.strip().upper(), customer_email.strip().lower()),
                ).fetchone()
                if not row:
                    raise DatabaseError("NOT_FOUND", "Không tìm thấy đơn hàng khớp mã đơn và email.", 404)
                status = row["status"]
                if status in COUNTED_PAID_STATUSES:
                    conn.execute("COMMIT")
                    return self._row_to_dict(row)
                if status == "EXPIRED":
                    raise DatabaseError(
                        "ORDER_EXPIRED",
                        "Thời gian giữ chỗ 15 phút đã hết. Vui lòng tạo lại đơn mới hoặc liên hệ hỗ trợ nếu bạn đã chuyển khoản.",
                        409,
                    )
                if status == "CANCELLED":
                    raise DatabaseError("ORDER_CANCELLED", "Đơn hàng này đã bị hủy.", 409)
                now_iso = iso(now)
                conn.execute(
                    """
                    UPDATE orders
                       SET status = 'AWAITING_CONFIRMATION',
                           transferred_at = COALESCE(transferred_at, ?),
                           updated_at = ?
                     WHERE order_code = ?
                    """,
                    (now_iso, now_iso, row["order_code"]),
                )
                updated = conn.execute("SELECT * FROM orders WHERE order_code = ?", (row["order_code"],)).fetchone()
                conn.execute("COMMIT")
                return self._row_to_dict(updated)
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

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
        """Mark order PAID idempotently. Returns (order_dict, newly_paid)."""
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                now = utc_now()
                now_iso = iso(now)
                self._expire_stale_tx(conn, now)

                row = conn.execute(
                    "SELECT * FROM orders WHERE order_code = ?",
                    (order_code.strip().upper(),),
                ).fetchone()
                if not row:
                    raise DatabaseError("NOT_FOUND", "Không tìm thấy đơn hàng.", 404)

                # Idempotency check by external ref first
                if payment_ref:
                    dup = conn.execute(
                        "SELECT 1 FROM payment_events WHERE provider = ? AND external_ref = ?",
                        (provider, payment_ref),
                    ).fetchone()
                    if dup and row["status"] in COUNTED_PAID_STATUSES:
                        conn.execute("COMMIT")
                        return self._row_to_dict(row), False

                if row["status"] in COUNTED_PAID_STATUSES:
                    conn.execute("COMMIT")
                    return self._row_to_dict(row), False

                if row["status"] in ("EXPIRED", "CANCELLED") and not allow_expired_override:
                    raise DatabaseError(
                        "ORDER_CLOSED",
                        f"Đơn đang ở trạng thái {row['status']}, cần admin kiểm tra đối soát thủ công.",
                        409,
                    )

                if row["status"] in ("EXPIRED", "CANCELLED") and allow_expired_override and row["consumes_slot"]:
                    stats = self._stats_tx(conn, now)
                    if stats["slots_remaining"] <= 0:
                        # Still allow explicit admin confirmation even if oversold? No, warn cleanly unless needed
                        raise DatabaseError(
                            "SLOTS_FULL",
                            "Quỹ 11 suất hiện đã đầy. Vui lòng tăng SLOTS_TOTAL hoặc hoàn tiền cho khách.",
                            409,
                        )

                if amount_vnd is not None and amount_vnd < row["total_vnd"]:
                    conn.execute(
                        """
                        INSERT INTO payment_events (order_code, provider, external_ref, amount_vnd, raw_payload_json, outcome, created_at)
                        VALUES (?, ?, ?, ?, ?, 'AMOUNT_MISMATCH', ?)
                        """,
                        (
                            row["order_code"],
                            provider,
                            payment_ref,
                            amount_vnd,
                            json.dumps(raw_payload or {}, ensure_ascii=False),
                            now_iso,
                        ),
                    )
                    conn.execute("COMMIT")
                    raise DatabaseError(
                        "AMOUNT_MISMATCH",
                        f"Số tiền nhận ({amount_vnd:,}đ) nhỏ hơn giá trị đơn ({row['total_vnd']:,}đ).",
                        422,
                    )

                conn.execute(
                    """
                    UPDATE orders
                       SET status = 'PAID',
                           payment_provider = ?,
                           payment_ref = COALESCE(?, payment_ref),
                           paid_at = ?,
                           updated_at = ?
                     WHERE order_code = ?
                    """,
                    (provider, payment_ref, now_iso, now_iso, row["order_code"]),
                )
                conn.execute(
                    """
                    INSERT INTO payment_events (order_code, provider, external_ref, amount_vnd, raw_payload_json, outcome, created_at)
                    VALUES (?, ?, ?, ?, ?, 'PAID', ?)
                    """,
                    (
                        row["order_code"],
                        provider,
                        payment_ref,
                        amount_vnd if amount_vnd is not None else row["total_vnd"],
                        json.dumps(raw_payload or {}, ensure_ascii=False),
                        now_iso,
                    ),
                )
                updated = conn.execute("SELECT * FROM orders WHERE order_code = ?", (row["order_code"],)).fetchone()
                conn.execute("COMMIT")
                return self._row_to_dict(updated), True
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    def mark_delivered(self, order_code: str, note: str | None = None) -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                now_iso = iso(utc_now())
                row = conn.execute("SELECT * FROM orders WHERE order_code = ?", (order_code.strip().upper(),)).fetchone()
                if not row:
                    raise DatabaseError("NOT_FOUND", "Không tìm thấy đơn hàng.", 404)
                if row["status"] not in ("PAID", "DELIVERED"):
                    raise DatabaseError("NOT_PAID", "Chỉ có thể đánh dấu Đã giao cho đơn đã thanh toán.", 409)
                conn.execute(
                    """
                    UPDATE orders
                       SET status = 'DELIVERED',
                           delivered_at = COALESCE(delivered_at, ?),
                           admin_note = COALESCE(?, admin_note),
                           updated_at = ?
                     WHERE order_code = ?
                    """,
                    (now_iso, note, now_iso, row["order_code"]),
                )
                updated = conn.execute("SELECT * FROM orders WHERE order_code = ?", (row["order_code"],)).fetchone()
                conn.execute("COMMIT")
                return self._row_to_dict(updated)
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    def cancel_order(self, order_code: str, note: str | None = None) -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                now_iso = iso(utc_now())
                row = conn.execute("SELECT * FROM orders WHERE order_code = ?", (order_code.strip().upper(),)).fetchone()
                if not row:
                    raise DatabaseError("NOT_FOUND", "Không tìm thấy đơn hàng.", 404)
                if row["status"] in ("PAID", "DELIVERED"):
                    raise DatabaseError("ALREADY_PAID", "Không thể hủy đơn đã thanh toán qua nút này.", 409)
                conn.execute(
                    "UPDATE orders SET status = 'CANCELLED', admin_note = COALESCE(?, admin_note), updated_at = ? WHERE order_code = ?",
                    (note, now_iso, row["order_code"]),
                )
                updated = conn.execute("SELECT * FROM orders WHERE order_code = ?", (row["order_code"],)).fetchone()
                conn.execute("COMMIT")
                return self._row_to_dict(updated)
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    def mark_email_sent_on_order(self, order_code: str, field: str) -> None:
        if field not in ("reservation_email_sent_at", "confirmation_email_sent_at"):
            raise ValueError("Invalid email timestamp field")
        with self._lock:
            conn = self._connect()
            try:
                now_iso = iso(utc_now())
                conn.execute(
                    f"UPDATE orders SET {field} = ?, updated_at = ? WHERE order_code = ?",
                    (now_iso, now_iso, order_code),
                )
            finally:
                conn.close()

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
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO email_logs (order_code, recipient, template, subject, provider, status, error_message, preview_file, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (order_code, recipient, template, subject, provider, status, error_message, preview_file, iso(utc_now())),
                )
                return int(cur.lastrowid)
            finally:
                conn.close()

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
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO payment_events (order_code, provider, external_ref, amount_vnd, raw_payload_json, outcome, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        order_code,
                        provider,
                        external_ref,
                        amount_vnd,
                        json.dumps(raw_payload, ensure_ascii=False),
                        outcome,
                        iso(utc_now()),
                    ),
                )
            finally:
                conn.close()

    def list_orders(self, status: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                self._expire_stale_tx(conn, utc_now())
                if status and status.upper() != "ALL":
                    rows = conn.execute(
                        "SELECT * FROM orders WHERE status = ? ORDER BY id DESC",
                        (status.upper(),),
                    ).fetchall()
                else:
                    rows = conn.execute("SELECT * FROM orders ORDER BY id DESC").fetchall()
                conn.execute("COMMIT")
                return [self._row_to_dict(r) for r in rows]
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    def list_email_logs(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT * FROM email_logs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def add_waitlist(self, *, name: str, email: str, phone: str, interest: str, note: str) -> dict[str, Any]:
        clean_email = email.strip().lower()
        clean_interest = interest.strip() or "beta_next"
        now_iso = iso(utc_now())
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO waitlist (name, email, phone, interest, note, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(email, interest) DO UPDATE SET
                        name = excluded.name,
                        phone = excluded.phone,
                        note = excluded.note
                    """,
                    (name.strip(), clean_email, phone.strip(), clean_interest, note.strip(), now_iso),
                )
                row = conn.execute(
                    "SELECT * FROM waitlist WHERE email = ? AND interest = ?",
                    (clean_email, clean_interest),
                ).fetchone()
                return dict(row)
            finally:
                conn.close()

    def list_waitlist(self) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT * FROM waitlist ORDER BY id DESC").fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()
