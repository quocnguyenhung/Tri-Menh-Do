"""Payment adapter layer: PayOS v2 REST API + HMAC-SHA256 signing/webhook + VietQR fallback."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import ssl
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

from backend.settings import Settings

PAYOS_USER_AGENT = "TriMenhDo/1.0 (+https://tri-menh-do.vercel.app)"


def _ssl_context() -> ssl.SSLContext:
    cafile = "/etc/ssl/cert.pem" if Path("/etc/ssl/cert.pem").is_file() else None
    return ssl.create_default_context(cafile=cafile) if cafile else ssl.create_default_context()


# ---------- PayOS Canonical Signing & Verification (https://payos.vn/docs/) ----------

def _sort_obj_by_key(obj: dict[str, Any]) -> dict[str, Any]:
    return {k: obj[k] for k in sorted(obj.keys())}


def _normalize_payos_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        sorted_items = [
            _sort_obj_by_key(item) if isinstance(item, dict) else item
            for item in value
        ]
        return json.dumps(sorted_items, separators=(",", ":"), ensure_ascii=False)
    if isinstance(value, dict):
        return json.dumps(_sort_obj_by_key(value), separators=(",", ":"), ensure_ascii=False)
    text = str(value)
    if text in ("null", "undefined"):
        return ""
    return text


def build_payos_query_string(data: dict[str, Any]) -> str:
    """Build PayOS canonical query string sorted alphabetically."""
    sorted_data = _sort_obj_by_key(data)
    return "&".join(f"{k}={_normalize_payos_value(v)}" for k, v in sorted_data.items())


def sign_payos_data(data: dict[str, Any], checksum_key: str) -> str:
    query_str = build_payos_query_string(data)
    return hmac.new(
        checksum_key.encode("utf-8"),
        query_str.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def sign_payos_payment_request(
    *,
    amount: int,
    cancel_url: str,
    description: str,
    order_code: int,
    return_url: str,
    checksum_key: str,
) -> str:
    return sign_payos_data(
        {
            "amount": int(amount),
            "cancelUrl": cancel_url,
            "description": description,
            "orderCode": int(order_code),
            "returnUrl": return_url,
        },
        checksum_key,
    )


def verify_payos_webhook_signature(payload: dict[str, Any], checksum_key: str) -> bool:
    received = str(payload.get("signature") or "").strip().lower()
    data = payload.get("data")
    if not received or not isinstance(data, dict) or not checksum_key:
        return False
    expected = sign_payos_data(data, checksum_key).lower()
    return hmac.compare_digest(expected, received)


def _payos_description(order: dict[str, Any]) -> str:
    raw = str(order.get("transfer_code") or order.get("order_code") or "TMD").upper()
    cleaned = re.sub(r"[^A-Z0-9 ]", "", raw).strip()
    return (cleaned or "TMD")[:25]


def _unix_expired_at(reserved_until_iso: str | None) -> int | None:
    if not reserved_until_iso:
        return None
    try:
        dt = datetime.fromisoformat(reserved_until_iso.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        ts = int(dt.timestamp())
        return ts if ts > int(datetime.now(timezone.utc).timestamp()) else None
    except ValueError:
        return None


def create_payos_payment_link(order: dict[str, Any], settings: Settings) -> dict[str, Any]:
    """Call POST /v2/payment-requests on PayOS and return the normalized data dict."""
    if not settings.payos_configured:
        raise RuntimeError("Thiếu cấu hình PAYOS_CLIENT_ID / PAYOS_API_KEY / PAYOS_CHECKSUM_KEY")

    order_code_int = int(order["payos_order_code"])
    amount = int(order["total_vnd"])
    description = _payos_description(order)
    base = settings.public_base_url.rstrip("/")
    return_url = f"{base}/?payment=return&order={quote(order['order_code'])}"
    cancel_url = f"{base}/?payment=cancel&order={quote(order['order_code'])}"

    signature = sign_payos_payment_request(
        amount=amount,
        cancel_url=cancel_url,
        description=description,
        order_code=order_code_int,
        return_url=return_url,
        checksum_key=settings.payos_checksum_key,
    )

    payload: dict[str, Any] = {
        "orderCode": order_code_int,
        "amount": amount,
        "description": description,
        "items": [
            {
                "name": str(order.get("product_name") or "Tri Menh Do")[:50],
                "quantity": 1,
                "price": amount,
            }
        ],
        "cancelUrl": cancel_url,
        "returnUrl": return_url,
        "buyerName": str(order.get("customer_name") or "")[:60],
        "buyerEmail": str(order.get("customer_email") or "")[:100],
        "signature": signature,
    }
    phone = str(order.get("customer_phone") or "").strip()
    if phone:
        payload["buyerPhone"] = phone[:20]
    exp = _unix_expired_at(order.get("reserved_until"))
    if exp:
        payload["expiredAt"] = exp

    req = urllib.request.Request(
        f"{settings.payos_api_base}/v2/payment-requests",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "x-client-id": settings.payos_client_id,
            "x-api-key": settings.payos_api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": PAYOS_USER_AGENT,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, context=_ssl_context(), timeout=15) as resp:
            parsed = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        raise RuntimeError(f"PayOS HTTP {exc.code}: {detail}") from exc

    if str(parsed.get("code")) != "00" or not isinstance(parsed.get("data"), dict):
        raise RuntimeError(f"PayOS lỗi [{parsed.get('code')}]: {parsed.get('desc') or 'Không tạo được link thanh toán'}")

    return parsed["data"]


def get_payos_payment_link(payos_order_code: int | str, settings: Settings) -> dict[str, Any]:
    """Call GET /v2/payment-requests/{orderCode} to check real-time status from PayOS."""
    if not settings.payos_configured:
        raise RuntimeError("PayOS chưa được cấu hình")
    req = urllib.request.Request(
        f"{settings.payos_api_base}/v2/payment-requests/{quote(str(payos_order_code))}",
        headers={
            "x-client-id": settings.payos_client_id,
            "x-api-key": settings.payos_api_key,
            "Accept": "application/json",
            "User-Agent": PAYOS_USER_AGENT,
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, context=_ssl_context(), timeout=12) as resp:
            parsed = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        raise RuntimeError(f"PayOS GET HTTP {exc.code}: {detail}") from exc
    if str(parsed.get("code")) != "00" or not isinstance(parsed.get("data"), dict):
        raise RuntimeError(f"PayOS lỗi [{parsed.get('code')}]: {parsed.get('desc') or 'Không tra cứu được giao dịch'}")
    return parsed["data"]


def confirm_payos_webhook_url(webhook_url: str, settings: Settings) -> dict[str, Any]:
    """Helper to register the webhook URL with PayOS (POST /confirm-webhook)."""
    if not settings.payos_configured:
        raise RuntimeError("PayOS chưa được cấu hình")
    req = urllib.request.Request(
        f"{settings.payos_api_base}/confirm-webhook",
        data=json.dumps({"webhookUrl": webhook_url}).encode("utf-8"),
        headers={
            "x-client-id": settings.payos_client_id,
            "x-api-key": settings.payos_api_key,
            "Content-Type": "application/json",
            "User-Agent": PAYOS_USER_AGENT,
        },
        method="POST",
    )
    with urllib.request.urlopen(req, context=_ssl_context(), timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


# ---------- Unified Instructions Builder (PayOS / Static VietQR / Demo) ----------

def build_vietqr_instructions(order: dict[str, Any], settings: Settings) -> dict[str, Any]:
    amount = int(order["total_vnd"])
    transfer_code = order["transfer_code"]

    # 1. Active PayOS link attached to this order
    if order.get("payos_checkout_url"):
        bin_code = str(order.get("payos_bin") or "").strip()
        acc_num = str(order.get("payos_account_number") or "").strip()
        acc_name = str(order.get("payos_account_name") or "").strip()
        desc = _payos_description(order)
        qr_url = (
            f"https://img.vietqr.io/image/{quote(bin_code)}-{quote(acc_num)}-compact2.png"
            f"?amount={amount}&addInfo={quote(desc)}&accountName={quote(acc_name)}"
            if (bin_code and acc_num)
            else None
        )
        return {
            "provider": "payos",
            "payos_active": True,
            "payos_order_code": order.get("payos_order_code"),
            "checkout_url": order.get("payos_checkout_url"),
            "qr_payload": order.get("payos_qr_code"),
            "bank_configured": bool(bin_code and acc_num),
            "bank_code": bin_code or "PAYOS",
            "bank_name": f"PayOS VietQR (BIN {bin_code})" if bin_code else "PayOS VietQR",
            "bank_account": acc_num or "Xem trên trang PayOS",
            "bank_owner": acc_name or "Tri Mệnh Đồ",
            "amount_vnd": amount,
            "transfer_content": desc,
            "qr_url": qr_url,
            "can_simulate_demo": settings.demo_mode,
        }

    # 2. Static VietQR configuration fallback
    if settings.bank_configured:
        bank_code = settings.bank_code
        bank_account = settings.bank_account
        bank_owner = settings.bank_owner
        qr_url = (
            f"https://img.vietqr.io/image/{quote(bank_code)}-{quote(bank_account)}-compact2.png"
            f"?amount={amount}&addInfo={quote(transfer_code)}&accountName={quote(bank_owner)}"
        )
        return {
            "provider": settings.payment_provider,
            "payos_active": False,
            "checkout_url": None,
            "bank_configured": True,
            "bank_code": bank_code,
            "bank_name": settings.bank_name or bank_code,
            "bank_account": bank_account,
            "bank_owner": bank_owner,
            "amount_vnd": amount,
            "transfer_content": transfer_code,
            "qr_url": qr_url,
            "can_simulate_demo": settings.demo_mode,
        }

    # 3. Demo / unconfigured fallback
    return {
        "provider": settings.payment_provider,
        "payos_active": False,
        "checkout_url": None,
        "bank_configured": False,
        "bank_code": "DEMO",
        "bank_name": "Ngân hàng (Chưa tạo được link PayOS / chưa điền STK)",
        "bank_account": "Cấu hình PAYOS_* hoặc BANK_* trong .env",
        "bank_owner": "TRI MENH DO",
        "amount_vnd": amount,
        "transfer_content": transfer_code,
        "qr_url": None,
        "can_simulate_demo": settings.demo_mode,
    }


def is_payos_webhook_payload(payload: dict[str, Any]) -> bool:
    return isinstance(payload.get("data"), dict) and "signature" in payload and "orderCode" in payload.get("data", {})


def verify_webhook_secret(headers: dict[str, str], settings: Settings) -> bool:
    """Verify incoming non-PayOS webhook (SePay / generic) using constant-time comparison."""
    expected = settings.payment_webhook_secret
    if not expected:
        return settings.demo_mode

    lower = {k.lower(): v.strip() for k, v in headers.items()}
    candidates: list[str] = []
    if "x-webhook-secret" in lower:
        candidates.append(lower["x-webhook-secret"])
    auth = lower.get("authorization", "")
    if auth.lower().startswith("apikey "):
        candidates.append(auth[7:].strip())
    elif auth.lower().startswith("bearer "):
        candidates.append(auth[7:].strip())

    return any(hmac.compare_digest(c, expected) for c in candidates if c)


def parse_payment_webhook(payload: dict[str, Any], transfer_prefix: str) -> dict[str, Any]:
    """Normalize SePay, Casso-style, or generic JSON webhook payloads."""
    content = str(
        payload.get("content")
        or payload.get("description")
        or payload.get("transferContent")
        or payload.get("data", {}).get("description", "")
        or ""
    )
    transfer_type = str(payload.get("transferType") or "in").lower()
    amount_raw = (
        payload.get("transferAmount")
        or payload.get("amount")
        or payload.get("data", {}).get("amount")
    )
    try:
        amount_vnd = int(round(float(amount_raw))) if amount_raw is not None else None
    except (TypeError, ValueError):
        amount_vnd = None

    external_ref = str(
        payload.get("referenceCode")
        or payload.get("id")
        or payload.get("transaction_id")
        or payload.get("data", {}).get("reference", "")
        or ""
    ).strip() or None

    explicit_order_code = str(payload.get("order_code") or "").strip().upper() or None
    transfer_code = str(payload.get("code") or payload.get("transfer_code") or "").strip().upper() or None

    if not transfer_code and content:
        prefix = re.escape(transfer_prefix.upper())
        m = re.search(rf"\b({prefix}[A-Z0-9]{{6,12}})\b", content.upper())
        if m:
            transfer_code = m.group(1)

    if not explicit_order_code and content:
        prefix = re.escape(transfer_prefix.upper())
        m = re.search(rf"\b({prefix}-\d{{6}}-[A-Z0-9]{{4}})\b", content.upper())
        if m:
            explicit_order_code = m.group(1)

    return {
        "is_incoming": transfer_type in ("in", "credit", "deposit", ""),
        "order_code": explicit_order_code,
        "transfer_code": transfer_code,
        "amount_vnd": amount_vnd,
        "external_ref": external_ref,
        "content": content,
    }
