"""HTTP route handlers for the Pre-order API, Webhook, and Admin console."""

from __future__ import annotations

import base64
import csv
import hashlib
import hmac
import io
import json
import mimetypes
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from backend.bazi_bridge import is_bazi_script_available, resolve_topics_for_order
from backend.bazi_teaser import compute_solar_three_pillars
from backend.db import Database, DatabaseError
from backend.mailer import Mailer
from backend.payments import (
    build_vietqr_instructions,
    create_payos_payment_link,
    get_payos_payment_link,
    is_payos_webhook_payload,
    parse_payment_webhook,
    verify_payos_webhook_signature,
    verify_webhook_secret,
)
from backend.settings import FRONTEND_DIR, Settings

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
YEAR_RE = re.compile(r"^(19|20)\d{2}$")
IDEM_KEY_RE = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")


class AppContext:
    def __init__(self, settings: Settings, db: Database, mailer: Mailer):
        self.settings = settings
        self.db = db
        self.mailer = mailer


class ApiResponse:
    def __init__(
        self,
        status: int,
        body: bytes,
        content_type: str = "application/json; charset=utf-8",
        extra_headers: dict[str, str] | None = None,
    ):
        self.status = status
        self.body = body
        self.content_type = content_type
        self.extra_headers = extra_headers or {}


def json_resp(
    data: dict[str, Any] | list[Any],
    status: int = 200,
    extra_headers: dict[str, str] | None = None,
) -> ApiResponse:
    hdrs = {"Cache-Control": "no-store", **(extra_headers or {})}
    return ApiResponse(
        status=status,
        body=json.dumps(data, ensure_ascii=False).encode("utf-8"),
        content_type="application/json; charset=utf-8",
        extra_headers=hdrs,
    )


def err_resp(code: str, message: str, status: int = 400) -> ApiResponse:
    return json_resp({"ok": False, "error": {"code": code, "message": message}}, status=status)


MAX_BODY_BYTES = 1024 * 256  # 256 KB for regular endpoints
MAX_REPORT_PDF_BYTES = 3 * 1024 * 1024  # 3 MiB raw PDF
MAX_REPORT_BODY_BYTES = 4_350_000  # ~4.35 MB JSON (< Vercel 4.5 MB limit)
SEND_REPORT_PATH_RE = re.compile(r"^/api/admin/orders/[A-Z0-9-]+/send-report$")


def max_body_bytes_for_request(method: str, raw_path: str) -> int:
    if method.upper() == "POST":
        path = urlparse(raw_path).path.rstrip("/") or "/"
        if SEND_REPORT_PATH_RE.fullmatch(path):
            return MAX_REPORT_BODY_BYTES
    return MAX_BODY_BYTES


def payload_too_large_resp(max_bytes: int) -> ApiResponse:
    if max_bytes >= MAX_REPORT_BODY_BYTES:
        msg = "Tệp PDF gửi lên quá lớn (tối đa 3 MB). Vui lòng nén nhẹ PDF rồi thử lại."
    else:
        msg = "Dữ liệu gửi lên vượt quá giới hạn cho phép (256 KB)."
    return json_resp(
        {"ok": False, "error": {"code": "PAYLOAD_TOO_LARGE", "message": msg}},
        status=413,
        extra_headers={"Connection": "close"},
    )


def _sanitize_pdf_filename(raw_name: str, order_code: str) -> str:
    cleaned = re.sub(r'[\r\n"/\\<>:|?*]+', "_", (raw_name or "").strip())
    cleaned = cleaned.strip(" .")
    if not cleaned:
        cleaned = f"bao-cao-{order_code}.pdf"
    if not cleaned.lower().endswith(".pdf"):
        cleaned = f"{cleaned}.pdf"
    return cleaned[:120]


def _csv_safe(value: Any) -> str:
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def _serialize_public_order(order: dict[str, Any], settings: Settings, *, include_payment: bool = True) -> dict[str, Any]:
    out = {
        "order_code": order["order_code"],
        "transfer_code": order["transfer_code"],
        "status": order["status"],
        "product_id": order["product_id"],
        "product_name": order["product_name"],
        "topic_id": order.get("topic_id"),
        "topic_name": order.get("topic_name"),
        "second_topic_id": order.get("second_topic_id"),
        "second_topic_name": order.get("second_topic_name"),
        "addons": order.get("addons", []),
        "subtotal_vnd": order["subtotal_vnd"],
        "discount_vnd": order["discount_vnd"],
        "total_vnd": order["total_vnd"],
        "promo_code": order.get("promo_code"),
        "customer_name": order["customer_name"],
        "customer_email": order["customer_email"],
        "gender": order["gender"],
        "calendar_type": order["calendar_type"],
        "birth_date": order["birth_date"],
        "birth_time": order.get("birth_time"),
        "birth_place": order.get("birth_place"),
        "unsure_birth_time": order.get("unsure_birth_time", False),
        "rectification_info": order.get("rectification_info"),
        "child_birth_year": order.get("child_birth_year"),
        "payment_provider": order.get("payment_provider"),
        "payos_order_code": order.get("payos_order_code"),
        "payos_checkout_url": order.get("payos_checkout_url"),
        "reserved_until": order.get("reserved_until"),
        "transferred_at": order.get("transferred_at"),
        "paid_at": order.get("paid_at"),
        "delivered_at": order.get("delivered_at"),
        "reservation_email_sent": bool(order.get("reservation_email_sent_at")),
        "confirmation_email_sent": bool(order.get("confirmation_email_sent_at")),
        "created_at": order["created_at"],
    }
    if include_payment:
        out["payment"] = build_vietqr_instructions(order, settings)
    return out


def _check_admin(headers: dict[str, str], ctx: AppContext) -> bool:
    expected = ctx.settings.admin_token
    if not expected:
        return False
    lower = {k.lower(): v.strip() for k, v in headers.items()}
    auth = lower.get("authorization", "")
    token = ""
    if auth.lower().startswith("bearer "):
        token = auth[7:].strip()
    elif "x-admin-token" in lower:
        token = lower["x-admin-token"]
    return bool(token) and hmac.compare_digest(token, expected)


def _validate_and_format_hour_slots(
    raw_slots: Any,
    unsure_time: bool,
    ctx: AppContext,
) -> str:
    slots_cfg = ctx.settings.site_config.get("hour_slots", [])
    by_id = {s["id"]: s for s in slots_cfg}

    if not isinstance(raw_slots, list) or len(raw_slots) == 0:
        raise DatabaseError("INVALID_BIRTH_TIME", "Vui lòng chọn giờ sinh (1 trong 12 khung giờ).", 400)

    seen_ids: list[str] = []
    for item in raw_slots:
        sid = str(item or "").strip().lower()
        if sid not in by_id:
            raise DatabaseError("INVALID_BIRTH_TIME", "Khung giờ sinh không hợp lệ.", 400)
        if sid not in seen_ids:
            seen_ids.append(sid)

    if not unsure_time:
        if len(seen_ids) != 1:
            raise DatabaseError(
                "INVALID_BIRTH_TIME",
                "Khi biết rõ giờ sinh, vui lòng chỉ chọn 1 khung giờ (hoặc tích \"Không rõ giờ sinh\" để chọn 2 - 3 khung liên tiếp).",
                400,
            )
        slot = by_id[seen_ids[0]]
        return f"{slot['name']} ({slot['range']})"

    if len(seen_ids) < 2 or len(seen_ids) > 3:
        raise DatabaseError(
            "INVALID_BIRTH_TIME",
            "Khi không rõ giờ sinh chính xác, vui lòng chọn 2 đến 3 khung giờ liên tiếp bạn phân vân (tối đa 3).",
            400,
        )

    idx_to_slot = {int(s["index"]): s for s in slots_cfg}
    idx_set = {int(by_id[sid]["index"]) for sid in seen_ids}
    ordered_indices: list[int] | None = None
    for start in sorted(idx_set):
        seq = [(start + k) % 12 for k in range(len(idx_set))]
        if set(seq) == idx_set:
            ordered_indices = seq
            break
    if ordered_indices is None:
        raise DatabaseError(
            "INVALID_BIRTH_TIME",
            "Các khung giờ phân vân bắt buộc phải liên tiếp nhau (ví dụ: Thìn - Tỵ - Ngọ, hoặc Hợi - Tý - Sửu).",
            400,
        )
    parts = [f"{idx_to_slot[i]['name']} ({idx_to_slot[i]['range']})" for i in ordered_indices]
    return f"Phân vân {len(parts)} khung: " + " -> ".join(parts)


def _validate_rectification_info(raw: Any, required: bool) -> dict[str, str] | None:
    if not required:
        return None
    if not isinstance(raw, dict):
        raise DatabaseError(
            "RECTIFICATION_REQUIRED",
            "Vui lòng điền đầy đủ thông tin các mốc quá khứ để đối chiếu tìm giờ sinh.",
            400,
        )
    marital_status = str(raw.get("marital_status") or "").strip()[:120]
    marital_detail = str(raw.get("marital_detail") or "").strip()[:300]
    education = str(raw.get("education") or "").strip()[:300]
    family_events = str(raw.get("family_events") or "").strip()[:600]
    major_events = str(raw.get("major_events") or "").strip()[:800]
    traits_note = str(raw.get("traits_note") or "").strip()[:400]

    if not marital_status:
        raise DatabaseError("RECTIFICATION_REQUIRED", "Vui lòng chọn tình trạng hôn nhân.", 400)
    if len(education) < 2:
        raise DatabaseError("RECTIFICATION_REQUIRED", "Vui lòng nhập ngành học hoặc bằng cấp cao nhất.", 400)
    if len(family_events) < 4:
        raise DatabaseError("RECTIFICATION_REQUIRED", "Vui lòng chia sẻ ngắn tình trạng cha mẹ / gia đình / con cái.", 400)
    if len(major_events) < 8:
        raise DatabaseError("RECTIFICATION_REQUIRED", "Vui lòng nêu ít nhất 2 mốc biến cố quá khứ (năm đổi việc, tài chính, bệnh/tai nạn...).", 400)

    return {
        "marital_status": marital_status,
        "marital_detail": marital_detail,
        "education": education,
        "family_events": family_events,
        "major_events": major_events,
        "traits_note": traits_note,
    }


def _compute_order_pricing(body: dict[str, Any], ctx: AppContext, *, force_rectify: bool = False) -> dict[str, Any]:
    product_id = "rectify_hour" if force_rectify else str(body.get("product_id") or "").strip()
    product = ctx.settings.get_product(product_id)
    if not product or not product.get("enabled", False):
        raise DatabaseError("INVALID_PRODUCT", "Gói bạn chọn hiện chưa mở bán.", 400)

    topic_id: str | None = None
    topic_name: str | None = None
    if product.get("requires_topic"):
        topic_id = str(body.get("topic_id") or "").strip()
        topic = ctx.settings.get_topic(topic_id)
        if not topic or not topic.get("beta_open", False):
            raise DatabaseError("INVALID_TOPIC", "Vui lòng chọn 1 trong 4 chủ đề hợp lệ.", 400)
        topic_name = topic["name"]

    raw_addons = body.get("addon_ids") or []
    if not isinstance(raw_addons, list):
        raise DatabaseError("INVALID_ADDONS", "Danh sách dịch vụ đi kèm không hợp lệ.", 400)

    selected_addons: list[dict[str, Any]] = []
    seen: set[str] = set()
    second_topic_id: str | None = None
    second_topic_name: str | None = None
    child_birth_year = str(body.get("child_birth_year") or "").strip() or None

    for aid in raw_addons:
        aid = str(aid).strip()
        if not aid or aid in seen:
            continue
        seen.add(aid)
        addon = ctx.settings.get_addon(aid)
        if not addon or not addon.get("enabled", True):
            continue
        applies_to = addon.get("applies_to")
        if applies_to and product_id not in applies_to:
            continue
        if aid == "addon_second_topic":
            st = str(body.get("second_topic_id") or "").strip()
            t2 = ctx.settings.get_topic(st)
            if not t2 or not t2.get("beta_open", False):
                raise DatabaseError("INVALID_SECOND_TOPIC", "Vui lòng chọn chủ đề thứ 2 hợp lệ.", 400)
            if st == topic_id:
                raise DatabaseError("DUPLICATE_TOPIC", "Chủ đề thứ 2 phải khác chủ đề chính.", 400)
            second_topic_id = t2["id"]
            second_topic_name = t2["name"]
        if aid == "addon_fifth_pillar":
            if not child_birth_year or not YEAR_RE.match(child_birth_year):
                raise DatabaseError("INVALID_CHILD_YEAR", "Vui lòng nhập năm sinh bé hợp lệ (ví dụ: 2021).", 400)
        selected_addons.append({"id": addon["id"], "name": addon["name"], "price": int(addon["price"])})

    subtotal = int(product["price"]) + sum(int(a["price"]) for a in selected_addons)
    promo_code_input = str(body.get("promo_code") or "").strip().upper()
    discount = 0
    applied_promo: str | None = None
    if promo_code_input:
        promo = ctx.settings.get_promo(promo_code_input)
        if not promo:
            raise DatabaseError("INVALID_PROMO", "Mã ưu đãi không tồn tại hoặc đã hết hạn.", 400)
        applied_promo = promo["code"].upper()
        if promo.get("type") == "percent":
            discount = int(round(subtotal * (float(promo.get("value", 0)) / 100.0)))
        else:
            discount = int(promo.get("value", 0))
        discount = max(0, min(discount, subtotal))

    total = max(0, subtotal - discount)
    return {
        "product_id": product["id"],
        "product_name": product["name"],
        "consumes_slot": bool(product.get("consumes_slot", True)),
        "topic_id": topic_id,
        "topic_name": topic_name,
        "second_topic_id": second_topic_id,
        "second_topic_name": second_topic_name,
        "addons": selected_addons,
        "child_birth_year": child_birth_year,
        "subtotal_vnd": subtotal,
        "discount_vnd": discount,
        "total_vnd": total,
        "promo_code": applied_promo,
    }


def _parse_json_body(raw_body: bytes) -> dict[str, Any]:
    if not raw_body:
        return {}
    try:
        parsed = json.loads(raw_body.decode("utf-8"))
        if not isinstance(parsed, dict):
            raise ValueError("JSON root must be an object")
        return parsed
    except Exception as exc:
        raise DatabaseError("INVALID_JSON", f"Dữ liệu gửi lên không hợp lệ: {exc}", 400) from exc


def handle_request(
    method: str,
    raw_path: str,
    headers: dict[str, str],
    raw_body: bytes,
    ctx: AppContext,
) -> ApiResponse:
    parsed = urlparse(raw_path)
    path = parsed.path.rstrip("/") or "/"
    query = parse_qs(parsed.query)

    try:
        # ---- Static pages ----
        if method == "GET" and path in ("/", "/index.html"):
            return _serve_static("index.html")
        if method == "GET" and path in ("/admin", "/admin.html"):
            return _serve_static("admin.html")
        if method == "GET" and path.startswith("/assets/"):
            rel = unquote(path[len("/assets/") :])
            return _serve_static(rel)
        if method == "GET" and path in ("/styles.css", "/app.js", "/admin.css", "/admin.js", "/robots.txt", "/sitemap.xml", "/favicon.svg"):
            return _serve_static(path.lstrip("/"))

        # ---- Public API ----
        if method == "GET" and path == "/api/health":
            return json_resp(
                {
                    "ok": True,
                    "server_time_iso": datetime.now(timezone.utc).isoformat(),
                    "demo_mode": ctx.settings.demo_mode,
                    "email_provider": ctx.settings.email_provider,
                    "payment_provider": ctx.settings.payment_provider,
                    "payos_configured": ctx.settings.payos_configured,
                    "storage_backend": getattr(ctx.db, "backend_name", "sqlite"),
                    "ephemeral_storage": ctx.settings.is_ephemeral_storage,
                    "is_vercel": ctx.settings.is_vercel,
                    "bazi_script_available": is_bazi_script_available(ctx.settings),
                }
            )

        if method == "GET" and path == "/api/config":
            stats = ctx.db.get_public_stats()
            return json_resp({"ok": True, **ctx.settings.public_payload(stats)})

        if method == "POST" and path == "/api/teaser":
            body = _parse_json_body(raw_body)
            try:
                day = int(body.get("day"))
                month = int(body.get("month"))
                year = int(body.get("year"))
                if year < 1920 or year > 2026:
                    raise ValueError("year out of range")
                result = compute_solar_three_pillars(year, month, day)
            except Exception:
                return err_resp("INVALID_DATE", "Vui lòng nhập đúng ngày, tháng, năm Dương lịch (1920 - 2026).", 400)
            return json_resp({"ok": True, "teaser": result})

        if method == "POST" and path == "/api/promo/check":
            body = _parse_json_body(raw_body)
            code = str(body.get("code") or "").strip().upper()
            promo = ctx.settings.get_promo(code)
            if not promo:
                return err_resp("INVALID_PROMO", "Mã ưu đãi không hợp lệ hoặc chưa kích hoạt.", 404)
            return json_resp({"ok": True, "promo": promo})

        if method == "POST" and path == "/api/orders":
            if datetime.now(timezone.utc) >= ctx.settings.deadline_dt:
                return err_resp(
                    "CAMPAIGN_ENDED",
                    "Thời gian nhận Pre-order đợt này đã kết thúc. Vui lòng đăng ký danh sách chờ.",
                    409,
                )
            body = _parse_json_body(raw_body)
            raw_product_id = str(body.get("product_id") or "").strip()
            unsure_time = bool(body.get("unsure_birth_time", False)) or raw_product_id == "rectify_hour"
            pricing = _compute_order_pricing(body, ctx, force_rectify=unsure_time)

            name = str(body.get("customer_name") or "").strip()
            email = str(body.get("customer_email") or "").strip().lower()
            phone = str(body.get("customer_phone") or "").strip()
            gender = str(body.get("gender") or "").strip()
            cal_type = str(body.get("calendar_type") or "solar").strip().lower()
            birth_date = str(body.get("birth_date") or "").strip()
            birth_place = str(body.get("birth_place") or "").strip() or None
            birth_time = _validate_and_format_hour_slots(body.get("birth_hour_slots"), unsure_time, ctx)
            rectification_info = _validate_rectification_info(body.get("rectification_info"), unsure_time)
            main_question = str(body.get("main_question") or "").strip()[:1000] or None
            referral = str(body.get("referral_source") or "").strip()[:120] or None
            consent = bool(body.get("consent", False))

            if len(name) < 2:
                return err_resp("INVALID_NAME", "Vui lòng nhập họ tên đầy đủ.", 400)
            if not EMAIL_RE.match(email):
                return err_resp("INVALID_EMAIL", "Địa chỉ email không hợp lệ.", 400)
            if gender not in ("Nam", "Nữ"):
                return err_resp("INVALID_GENDER", "Vui lòng chọn giới tính (Nam hoặc Nữ).", 400)
            if cal_type not in ("solar", "lunar"):
                return err_resp("INVALID_CALENDAR", "Loại lịch không hợp lệ.", 400)
            if not birth_date:
                return err_resp("INVALID_BIRTH_DATE", "Vui lòng nhập ngày tháng năm sinh.", 400)
            if not consent:
                return err_resp("CONSENT_REQUIRED", "Vui lòng xác nhận đồng ý lưu thông tin để nhận bài luận.", 400)

            order_payload = {
                **pricing,
                "customer_name": name,
                "customer_email": email,
                "customer_phone": phone or None,
                "gender": gender,
                "calendar_type": cal_type,
                "birth_date": birth_date,
                "birth_time": birth_time,
                "birth_place": birth_place,
                "unsure_birth_time": unsure_time,
                "rectification_info": rectification_info,
                "main_question": main_question,
                "referral_source": referral,
            }
            idem_key = ""
            for hk, hv in headers.items():
                if hk.lower() == "idempotency-key":
                    idem_key = str(hv or "").strip()
                    break
            if idem_key and not IDEM_KEY_RE.fullmatch(idem_key):
                return err_resp(
                    "INVALID_IDEMPOTENCY_KEY",
                    "Header Idempotency-Key không hợp lệ (8 - 128 ký tự: chữ, số, ., _, :, -).",
                    400,
                )
            request_hash = (
                hashlib.sha256(
                    json.dumps(order_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
                ).hexdigest()
                if idem_key
                else None
            )

            order, replayed = ctx.db.create_order_with_idempotency(
                order_payload,
                transfer_prefix=ctx.settings.transfer_prefix,
                reserve_minutes=ctx.settings.reserve_minutes,
                idempotency_key=idem_key or None,
                request_hash=request_hash,
            )
            if replayed:
                return json_resp(
                    {
                        "ok": True,
                        "idempotent_replay": True,
                        "order": _serialize_public_order(order, ctx.settings),
                        "stats": ctx.db.get_public_stats(),
                        "payos_warning": None,
                    },
                    status=200,
                    extra_headers={"Idempotent-Replayed": "true"},
                )
            payos_error: str | None = None
            if ctx.settings.payment_provider == "payos" and ctx.settings.payos_configured:
                try:
                    payos_data = create_payos_payment_link(order, ctx.settings)
                    updated = ctx.db.set_payos_details(order["order_code"], payos_data)
                    if updated:
                        order = updated
                except Exception as exc:
                    payos_error = str(exc)
                    print(f"[PAYOS ERROR] {order['order_code']}: {payos_error}", flush=True)

            email_result = ctx.mailer.send_reservation_email(order)
            order = ctx.db.get_order_by_code(order["order_code"]) or order
            return json_resp(
                {
                    "ok": True,
                    "order": _serialize_public_order(order, ctx.settings),
                    "stats": ctx.db.get_public_stats(),
                    "payos_warning": payos_error,
                    "email_result": {
                        "ok": email_result.get("ok", False),
                        "provider": email_result.get("provider"),
                    },
                },
                status=201,
            )

        if method == "GET" and path == "/api/orders/lookup":
            code = (query.get("code", [""])[0] or "").strip().upper()
            email = (query.get("email", [""])[0] or "").strip().lower()
            if not code or not EMAIL_RE.match(email):
                return err_resp("INVALID_LOOKUP", "Vui lòng nhập đúng mã đơn và email đặt hàng.", 400)
            order = ctx.db.get_order_by_code(code)
            if not order or order["customer_email"].lower() != email:
                return err_resp("NOT_FOUND", "Không tìm thấy đơn hàng khớp mã đơn và email.", 404)
            return json_resp({"ok": True, "order": _serialize_public_order(order, ctx.settings)})

        m_status = re.fullmatch(r"/api/orders/([A-Z0-9-]+)", path)
        if method == "GET" and m_status:
            code = m_status.group(1)
            email = (query.get("email", [""])[0] or "").strip().lower()
            order = ctx.db.get_order_by_code(code)
            if not order:
                return err_resp("NOT_FOUND", "Không tìm thấy đơn hàng.", 404)
            if email and order["customer_email"].lower() != email:
                return err_resp("FORBIDDEN", "Email không khớp với đơn hàng.", 403)
            # Return minimal polling view unless email matches
            if email:
                return json_resp({"ok": True, "order": _serialize_public_order(order, ctx.settings)})
            return json_resp(
                {
                    "ok": True,
                    "order_code": order["order_code"],
                    "status": order["status"],
                    "paid_at": order.get("paid_at"),
                    "payment_provider": order.get("payment_provider"),
        "payos_order_code": order.get("payos_order_code"),
        "payos_checkout_url": order.get("payos_checkout_url"),
        "reserved_until": order.get("reserved_until"),
                    "confirmation_email_sent": bool(order.get("confirmation_email_sent_at")),
                }
            )

        m_transfer = re.fullmatch(r"/api/orders/([A-Z0-9-]+)/confirm-transfer", path)
        if method == "POST" and m_transfer:
            code = m_transfer.group(1)
            body = _parse_json_body(raw_body)
            email = str(body.get("email") or "").strip().lower()
            if not EMAIL_RE.match(email):
                return err_resp("INVALID_EMAIL", "Vui lòng cung cấp email đặt hàng.", 400)
            order = ctx.db.mark_awaiting_confirmation(code, email)
            return json_resp(
                {
                    "ok": True,
                    "order": _serialize_public_order(order, ctx.settings),
                    "stats": ctx.db.get_public_stats(),
                }
            )

        m_sync = re.fullmatch(r"/api/orders/([A-Z0-9-]+)/sync-payos", path)
        if method == "POST" and m_sync:
            code = m_sync.group(1)
            body = _parse_json_body(raw_body)
            email = str(body.get("email") or "").strip().lower()
            existing = ctx.db.get_order_by_code(code)
            if not existing:
                return err_resp("NOT_FOUND", "Không tìm thấy đơn hàng.", 404)
            if email and existing["customer_email"].lower() != email:
                return err_resp("FORBIDDEN", "Email không khớp với đơn hàng.", 403)
            if existing["status"] in ("PAID", "DELIVERED"):
                return json_resp({"ok": True, "order": _serialize_public_order(existing, ctx.settings), "stats": ctx.db.get_public_stats()})
            if not (ctx.settings.payos_configured and existing.get("payos_order_code")):
                return json_resp({"ok": True, "synced": False, "order": _serialize_public_order(existing, ctx.settings)})

            link_info = get_payos_payment_link(existing["payos_order_code"], ctx.settings)
            payos_status = str(link_info.get("status") or "").upper()
            if payos_status == "PAID":
                amount_paid = int(link_info.get("amountPaid") or link_info.get("amount") or existing["total_vnd"])
                tx_ref = str(link_info.get("id") or existing.get("payos_payment_link_id") or f"PAYOS-{existing['payos_order_code']}")
                order, newly_paid = ctx.db.mark_paid(
                    existing["order_code"],
                    provider="payos",
                    payment_ref=tx_ref,
                    amount_vnd=amount_paid,
                    allow_expired_override=True,
                    raw_payload={"source": "sync_payos", "data": link_info},
                )
                email_res = ctx.mailer.send_payment_confirmed_email(order)
                order = ctx.db.get_order_by_code(code) or order
                return json_resp(
                    {
                        "ok": True,
                        "synced": True,
                        "newly_paid": newly_paid,
                        "payos_status": payos_status,
                        "order": _serialize_public_order(order, ctx.settings),
                        "stats": ctx.db.get_public_stats(),
                        "email_result": email_res,
                    }
                )
            return json_resp(
                {
                    "ok": True,
                    "synced": True,
                    "payos_status": payos_status,
                    "order": _serialize_public_order(existing, ctx.settings),
                    "stats": ctx.db.get_public_stats(),
                }
            )

        m_sim = re.fullmatch(r"/api/orders/([A-Z0-9-]+)/simulate-pay", path)
        if method == "POST" and m_sim:
            if not ctx.settings.demo_mode:
                return err_resp("DEMO_DISABLED", "Chế độ mô phỏng thanh toán đã tắt trên môi trường thật.", 403)
            code = m_sim.group(1)
            body = _parse_json_body(raw_body)
            email = str(body.get("email") or "").strip().lower()
            existing = ctx.db.get_order_by_code(code)
            if not existing:
                return err_resp("NOT_FOUND", "Không tìm thấy đơn hàng.", 404)
            if email and existing["customer_email"].lower() != email:
                return err_resp("FORBIDDEN", "Email không khớp với đơn hàng.", 403)

            order, newly_paid = ctx.db.mark_paid(
                code,
                provider="demo",
                payment_ref=f"DEMO-{code}",
                amount_vnd=existing["total_vnd"],
                raw_payload={"simulated": True, "order_code": code},
            )
            email_res = ctx.mailer.send_payment_confirmed_email(order)
            order = ctx.db.get_order_by_code(code) or order
            return json_resp(
                {
                    "ok": True,
                    "newly_paid": newly_paid,
                    "order": _serialize_public_order(order, ctx.settings),
                    "stats": ctx.db.get_public_stats(),
                    "email_result": email_res,
                }
            )

        if method == "POST" and path == "/api/waitlist":
            body = _parse_json_body(raw_body)
            name = str(body.get("name") or "").strip()[:120]
            email = str(body.get("email") or "").strip().lower()
            phone = str(body.get("phone") or "").strip()[:40]
            interest = str(body.get("interest") or "Đợt Beta tiếp theo").strip()[:120]
            note = str(body.get("note") or "").strip()[:500]
            if not EMAIL_RE.match(email):
                return err_resp("INVALID_EMAIL", "Vui lòng nhập email hợp lệ.", 400)
            entry = ctx.db.add_waitlist(name=name, email=email, phone=phone, interest=interest, note=note)
            mail_res = ctx.mailer.send_waitlist_email(entry)
            return json_resp(
                {
                    "ok": True,
                    "entry": entry,
                    "email_sent": mail_res.get("ok", False),
                    "stats": ctx.db.get_public_stats(),
                },
                status=201,
            )

        if method == "GET" and path in ("/api/webhooks/payment", "/api/webhooks/payos"):
            return json_resp({"ok": True, "endpoint": "payos webhook expects POST"}, status=200)

        # ---- Payment Webhook (PayOS official + SePay / Casso generic) ----
        if method == "POST" and path in ("/api/webhooks/payment", "/api/webhooks/payos"):
            payload = _parse_json_body(raw_body)

            # Branch A: PayOS signed webhook payload
            if path == "/api/webhooks/payos" or is_payos_webhook_payload(payload):
                if not verify_payos_webhook_signature(payload, ctx.settings.payos_checksum_key):
                    return err_resp("INVALID_SIGNATURE", "Chữ ký webhook PayOS không hợp lệ.", 401)
                data = payload.get("data") or {}
                payos_code = data.get("orderCode")
                # PayOS confirm-webhook verification ping uses orderCode 123
                if int(payos_code or 0) == 123:
                    return json_resp({"error": 0, "message": "success", "ok": True, "test_ping": True}, status=200)

                if str(payload.get("code") or "") != "00" or not payload.get("success", True) or str(data.get("code") or "00") != "00":
                    return json_resp({"error": 0, "message": "ignored", "ok": True, "matched": False}, status=200)

                order = None
                if payos_code is not None:
                    try:
                        order = ctx.db.get_order_by_payos_code(int(payos_code))
                    except (TypeError, ValueError):
                        order = None
                if not order and data.get("description"):
                    parsed_desc = parse_payment_webhook({"description": data.get("description")}, ctx.settings.transfer_prefix)
                    if parsed_desc["transfer_code"]:
                        order = ctx.db.get_order_by_transfer_code(parsed_desc["transfer_code"])

                if not order:
                    ctx.db.log_payment_event(
                        order_code=None,
                        provider="payos",
                        external_ref=str(data.get("reference") or payos_code or ""),
                        amount_vnd=int(data["amount"]) if data.get("amount") is not None else None,
                        raw_payload=payload,
                        outcome="ORDER_NOT_MATCHED",
                    )
                    return json_resp({"error": 0, "message": "success", "ok": True, "matched": False}, status=200)

                order, newly_paid = ctx.db.mark_paid(
                    order["order_code"],
                    provider="payos",
                    payment_ref=str(data.get("reference") or data.get("paymentLinkId") or f"PAYOS-{payos_code}"),
                    amount_vnd=int(data["amount"]) if data.get("amount") is not None else None,
                    allow_expired_override=True,
                    raw_payload=payload,
                )
                email_res = (
                    ctx.mailer.send_payment_confirmed_email(order)
                    if (newly_paid or not order.get("confirmation_email_sent_at"))
                    else {"ok": True, "skipped": True}
                )
                return json_resp(
                    {
                        "error": 0,
                        "message": "success",
                        "ok": True,
                        "matched": True,
                        "order_code": order["order_code"],
                        "newly_paid": newly_paid,
                        "email_result": email_res,
                    },
                    status=200,
                )

            # Branch B: Generic / SePay webhook authenticated by API key header
            if not verify_webhook_secret(headers, ctx.settings):
                return err_resp("UNAUTHORIZED", "Sai chữ ký hoặc khóa webhook.", 401)
            normalized = parse_payment_webhook(payload, ctx.settings.transfer_prefix)
            if not normalized["is_incoming"]:
                return json_resp({"ok": True, "ignored": "not_incoming"})

            order = None
            if normalized["order_code"]:
                order = ctx.db.get_order_by_code(normalized["order_code"])
            if not order and normalized["transfer_code"]:
                order = ctx.db.get_order_by_transfer_code(normalized["transfer_code"])

            if not order:
                ctx.db.log_payment_event(
                    order_code=None,
                    provider=ctx.settings.payment_provider,
                    external_ref=normalized["external_ref"],
                    amount_vnd=normalized["amount_vnd"],
                    raw_payload=payload,
                    outcome="ORDER_NOT_MATCHED",
                )
                return json_resp({"ok": True, "matched": False}, status=200)

            order, newly_paid = ctx.db.mark_paid(
                order["order_code"],
                provider=ctx.settings.payment_provider or "webhook",
                payment_ref=normalized["external_ref"],
                amount_vnd=normalized["amount_vnd"],
                allow_expired_override=False,
                raw_payload=payload,
            )
            email_res = ctx.mailer.send_payment_confirmed_email(order) if newly_paid or not order.get("confirmation_email_sent_at") else {"ok": True, "skipped": True}
            return json_resp(
                {
                    "ok": True,
                    "matched": True,
                    "order_code": order["order_code"],
                    "newly_paid": newly_paid,
                    "email_result": email_res,
                }
            )

        # ---- Admin API ----
        if path.startswith("/api/admin/"):
            if not _check_admin(headers, ctx):
                return err_resp("UNAUTHORIZED", "Thiếu hoặc sai ADMIN_TOKEN.", 401)

            if method == "GET" and path == "/api/admin/overview":
                status_filter = (query.get("status", ["ALL"])[0] or "ALL").upper()
                orders = ctx.db.list_orders(status=status_filter)
                for o in orders:
                    o["plugin_topic_arg"] = resolve_topics_for_order(o, ctx.settings)
                return json_resp(
                    {
                        "ok": True,
                        "demo_mode": ctx.settings.demo_mode,
                        "is_vercel": ctx.settings.is_vercel,
                        "storage_backend": getattr(ctx.db, "backend_name", "sqlite"),
                        "ephemeral_storage": ctx.settings.is_ephemeral_storage,
                        "email_provider": ctx.settings.email_provider,
                        "payment_provider": ctx.settings.payment_provider,
                        "payos_configured": ctx.settings.payos_configured,
                        "bank_configured": ctx.settings.bank_configured,
                        "stats": ctx.db.get_admin_stats(),
                        "orders": orders,
                        "waitlist": ctx.db.list_waitlist(),
                        "email_logs": ctx.db.list_email_logs(limit=60),
                    }
                )

            m_confirm = re.fullmatch(r"/api/admin/orders/([A-Z0-9-]+)/confirm", path)
            if method == "POST" and m_confirm:
                code = m_confirm.group(1)
                body = _parse_json_body(raw_body)
                ref = str(body.get("payment_ref") or f"MANUAL-{code}").strip()
                allow_expired = bool(body.get("allow_expired_override", False))
                order, newly_paid = ctx.db.mark_paid(
                    code,
                    provider="manual_admin",
                    payment_ref=ref,
                    allow_expired_override=allow_expired,
                    raw_payload={"admin_confirmed": True, "ref": ref},
                )
                email_res = ctx.mailer.send_payment_confirmed_email(order)
                order = ctx.db.get_order_by_code(code) or order
                return json_resp(
                    {
                        "ok": True,
                        "newly_paid": newly_paid,
                        "order": order,
                        "email_result": email_res,
                        "stats": ctx.db.get_admin_stats(),
                    }
                )

            m_resend = re.fullmatch(r"/api/admin/orders/([A-Z0-9-]+)/resend-email", path)
            if method == "POST" and m_resend:
                code = m_resend.group(1)
                order = ctx.db.get_order_by_code(code)
                if not order:
                    return err_resp("NOT_FOUND", "Không tìm thấy đơn hàng.", 404)
                if order["status"] in ("PAID", "DELIVERED"):
                    email_res = ctx.mailer.send_payment_confirmed_email(order, force=True)
                else:
                    email_res = ctx.mailer.send_reservation_email(order)
                return json_resp({"ok": True, "email_result": email_res})

            m_deliver = re.fullmatch(r"/api/admin/orders/([A-Z0-9-]+)/deliver", path)
            if method == "POST" and m_deliver:
                code = m_deliver.group(1)
                body = _parse_json_body(raw_body)
                note = str(body.get("note") or "").strip() or None
                order = ctx.db.mark_delivered(code, note=note)
                return json_resp({"ok": True, "order": order, "stats": ctx.db.get_admin_stats()})

            m_send_report = re.fullmatch(r"/api/admin/orders/([A-Z0-9-]+)/send-report", path)
            if method == "POST" and m_send_report:
                code = m_send_report.group(1)
                order = ctx.db.get_order_by_code(code)
                if not order:
                    return err_resp("NOT_FOUND", "Không tìm thấy đơn hàng.", 404)
                if order["status"] not in ("PAID", "DELIVERED"):
                    return err_resp("NOT_PAID", "Chỉ có thể gửi báo cáo PDF cho đơn đã thanh toán.", 409)

                body = _parse_json_body(raw_body)
                raw_b64 = str(body.get("pdf_base64") or "").strip()
                if not raw_b64:
                    return err_resp("MISSING_PDF", "Vui lòng chọn tệp PDF báo cáo để gửi.", 400)
                if "," in raw_b64 and raw_b64.startswith("data:"):
                    raw_b64 = raw_b64.split(",", 1)[1].strip()
                try:
                    pdf_bytes = base64.b64decode(raw_b64, validate=True)
                except Exception:
                    return err_resp("INVALID_PDF", "Dữ liệu tệp PDF không hợp lệ.", 400)
                if len(pdf_bytes) > MAX_REPORT_PDF_BYTES:
                    return err_resp(
                        "PDF_TOO_LARGE",
                        "Tệp PDF vượt quá giới hạn 3 MB (giới hạn serverless Vercel). Vui lòng nén nhẹ PDF rồi gửi lại.",
                        413,
                    )
                if not pdf_bytes.startswith(b"%PDF-"):
                    return err_resp("INVALID_PDF", "Tệp tải lên không đúng định dạng PDF.", 400)

                safe_name = _sanitize_pdf_filename(str(body.get("filename") or ""), code)
                email_res = ctx.mailer.send_report_delivery_email(
                    order,
                    pdf_bytes=pdf_bytes,
                    filename=safe_name,
                )
                if not email_res.get("ok"):
                    return err_resp(
                        "EMAIL_SEND_FAILED",
                        f"Gửi email thất bại: {email_res.get('error') or 'Không rõ lỗi SMTP'}.",
                        502,
                    )
                updated_order = ctx.db.mark_delivered(code, note=f"Đã gửi báo cáo PDF: {safe_name}")
                return json_resp(
                    {
                        "ok": True,
                        "order": updated_order,
                        "email_result": email_res,
                        "filename": safe_name,
                        "stats": ctx.db.get_admin_stats(),
                    }
                )

            m_cancel = re.fullmatch(r"/api/admin/orders/([A-Z0-9-]+)/cancel", path)
            if method == "POST" and m_cancel:
                code = m_cancel.group(1)
                body = _parse_json_body(raw_body)
                note = str(body.get("note") or "").strip() or None
                order = ctx.db.cancel_order(code, note=note)
                return json_resp({"ok": True, "order": order, "stats": ctx.db.get_admin_stats()})

            if method == "GET" and path == "/api/admin/outbox":
                filename = (query.get("file", [""])[0] or "").strip()
                if not filename or "/" in filename or "\\" in filename or not filename.endswith(".html"):
                    return err_resp("INVALID_FILE", "Tên file email không hợp lệ.", 400)
                base = ctx.settings.outbox_dir.resolve()
                target = (base / filename).resolve()
                if not target.is_relative_to(base) or not target.is_file():
                    return err_resp("NOT_FOUND", "Không tìm thấy bản xem trước email.", 404)
                return ApiResponse(
                    status=200,
                    body=target.read_bytes(),
                    content_type="text/html; charset=utf-8",
                    extra_headers={"Cache-Control": "no-store", "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline';"},
                )

            if method == "GET" and path == "/api/admin/export.csv":
                orders = ctx.db.list_orders(status="ALL")
                buf = io.StringIO()
                writer = csv.writer(buf)
                writer.writerow(
                    [
                        "order_code",
                        "transfer_code",
                        "status",
                        "product_name",
                        "topic_name",
                        "second_topic_name",
                        "total_vnd",
                        "customer_name",
                        "customer_email",
                        "customer_phone",
                        "gender",
                        "calendar_type",
                        "birth_date",
                        "birth_time",
                        "unsure_birth_time",
                        "rectification_info",
                        "birth_place",
                        "child_birth_year",
                        "main_question",
                        "paid_at",
                        "confirmation_email_sent_at",
                        "created_at",
                    ]
                )
                for o in orders:
                    writer.writerow([_csv_safe(o.get(col)) for col in [
                        "order_code",
                        "transfer_code",
                        "status",
                        "product_name",
                        "topic_name",
                        "second_topic_name",
                        "total_vnd",
                        "customer_name",
                        "customer_email",
                        "customer_phone",
                        "gender",
                        "calendar_type",
                        "birth_date",
                        "birth_time",
                        "unsure_birth_time",
                        "rectification_info",
                        "birth_place",
                        "child_birth_year",
                        "main_question",
                        "paid_at",
                        "confirmation_email_sent_at",
                        "created_at",
                    ]])
                return ApiResponse(
                    status=200,
                    body=("\ufeff" + buf.getvalue()).encode("utf-8"),
                    content_type="text/csv; charset=utf-8",
                    extra_headers={
                        "Content-Disposition": 'attachment; filename="manh-phai-preorder-orders.csv"',
                        "Cache-Control": "no-store",
                    },
                )

            return err_resp("NOT_FOUND", "Endpoint quản trị không tồn tại.", 404)

        return err_resp("NOT_FOUND", f"Không tìm thấy đường dẫn: {path}", 404)

    except DatabaseError as exc:
        return err_resp(exc.code, exc.message, exc.status)
    except Exception as exc:
        return err_resp("INTERNAL_ERROR", f"Lỗi máy chủ: {exc}", 500)


def _serve_static(relative_name: str) -> ApiResponse:
    base = FRONTEND_DIR.resolve()
    target = (base / relative_name).resolve()
    if not target.is_relative_to(base) or not target.is_file():
        return err_resp("NOT_FOUND", "Không tìm thấy tệp.", 404)
    mime, _ = mimetypes.guess_type(str(target))
    if target.suffix == ".js":
        mime = "application/javascript"
    content_type = f"{mime or 'application/octet-stream'}; charset=utf-8" if (mime or "").startswith(("text/", "application/javascript")) else (mime or "application/octet-stream")
    return ApiResponse(
        status=200,
        body=target.read_bytes(),
        content_type=content_type,
        extra_headers={"Cache-Control": "no-cache"},
    )
