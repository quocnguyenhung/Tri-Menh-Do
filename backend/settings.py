"""Environment & JSON configuration loader."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_DIR = BASE_DIR / "config"
DATA_DIR = BASE_DIR / "data"
OUTBOX_DIR = DATA_DIR / "outbox"
FRONTEND_DIR = BASE_DIR / "public"


def _load_dotenv(env_path: Path) -> None:
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        os.environ.setdefault(key, val)


def _as_bool(value: str | None, default: bool = False) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def _as_int(value: str | None, default: int) -> int:
    if value is None or value == "":
        return default
    try:
        return int(value.strip())
    except ValueError:
        return default


def _infer_public_base_url() -> str:
    explicit = os.getenv("PUBLIC_BASE_URL", "").strip()
    if explicit:
        return explicit.rstrip("/")
    prod_host = os.getenv("VERCEL_PROJECT_PRODUCTION_URL", "").strip()
    if prod_host:
        return f"https://{prod_host.rstrip('/')}"
    vercel_host = os.getenv("VERCEL_URL", "").strip()
    if vercel_host:
        return f"https://{vercel_host.rstrip('/')}"
    return "http://127.0.0.1:8787"


@dataclass
class Settings:
    host: str
    port: int
    public_base_url: str
    is_vercel: bool
    demo_mode: bool
    slots_total: int
    deadline_iso: str
    reserve_minutes: int
    admin_token: str
    bank_code: str
    bank_name: str
    bank_account: str
    bank_owner: str
    transfer_prefix: str
    payment_provider: str
    payment_webhook_secret: str
    payos_client_id: str
    payos_api_key: str
    payos_checksum_key: str
    payos_api_base: str
    email_provider: str
    email_from: str
    email_reply_to: str
    admin_notify_email: str
    smtp_host: str
    smtp_port: int
    smtp_use_ssl: bool
    smtp_user: str
    smtp_password: str
    resend_api_key: str
    bazi_script_path: str
    upstash_redis_rest_url: str
    upstash_redis_rest_token: str
    db_path: Path
    outbox_dir: Path
    site_config: dict[str, Any]
    products_config: dict[str, Any]

    @property
    def redis_configured(self) -> bool:
        return bool(self.upstash_redis_rest_url and self.upstash_redis_rest_token)

    @property
    def is_ephemeral_storage(self) -> bool:
        return self.is_vercel and not self.redis_configured

    @property
    def deadline_dt(self) -> datetime:
        parsed = datetime.fromisoformat(self.deadline_iso.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)

    @property
    def bank_configured(self) -> bool:
        return bool(self.bank_code and self.bank_account and self.bank_owner)

    @property
    def payos_configured(self) -> bool:
        return bool(self.payos_client_id and self.payos_api_key and self.payos_checksum_key)

    def get_product(self, product_id: str) -> dict[str, Any] | None:
        for item in self.products_config.get("products", []):
            if item.get("id") == product_id:
                return item
        return None

    def get_addon(self, addon_id: str) -> dict[str, Any] | None:
        for item in self.products_config.get("addons", []):
            if item.get("id") == addon_id:
                return item
        return None

    def get_topic(self, topic_id: str) -> dict[str, Any] | None:
        for item in self.site_config.get("topics", []):
            if item.get("id") == topic_id:
                return item
        return None

    def get_promo(self, code: str) -> dict[str, Any] | None:
        norm = (code or "").strip().upper()
        if not norm:
            return None
        for item in self.site_config.get("promo_codes", []):
            if item.get("active") and str(item.get("code", "")).strip().upper() == norm:
                return item
        return None

    def public_payload(self, stats: dict[str, Any]) -> dict[str, Any]:
        return {
            "server_time_iso": datetime.now(timezone.utc).isoformat(),
            "demo_mode": self.demo_mode,
            "brand": self.site_config.get("brand", {}),
            "campaign": {
                **self.site_config.get("campaign", {}),
                "slots_total": self.slots_total,
                "deadline_iso": self.deadline_iso,
                "reserve_minutes": self.reserve_minutes,
            },
            "stats": stats,
            "hour_slots": self.site_config.get("hour_slots", []),
            "topics": self.site_config.get("topics", []),
            "products": self.products_config.get("products", []),
            "addons": [a for a in self.products_config.get("addons", []) if a.get("enabled", True)],
            "faqs": self.site_config.get("faqs", []),
            "payment": {
                "provider": self.payment_provider,
                "payos_configured": self.payos_configured,
                "bank_configured": self.bank_configured,
                "bank_name": (
                    "VietQR qua PayOS"
                    if self.payment_provider == "payos" and self.payos_configured
                    else (self.bank_name or self.bank_code or "Chế độ Demo (chưa điền STK)")
                ),
                "transfer_prefix": self.transfer_prefix,
            },
            "email": {
                "provider": self.email_provider,
            },
        }


def load_settings(
    *,
    db_path: Path | None = None,
    outbox_dir: Path | None = None,
    overrides: dict[str, Any] | None = None,
) -> Settings:
    _load_dotenv(BASE_DIR / ".env")
    site_config = json.loads((CONFIG_DIR / "site_config.json").read_text(encoding="utf-8"))
    products_config = json.loads((CONFIG_DIR / "products.json").read_text(encoding="utf-8"))
    campaign = site_config.get("campaign", {})

    is_vercel = bool(os.getenv("VERCEL"))
    demo_mode = _as_bool(os.getenv("DEMO_MODE"), default=not is_vercel)
    admin_token = os.getenv("ADMIN_TOKEN", "").strip()
    if not admin_token and demo_mode:
        admin_token = "admin-demo-local"

    default_data_dir = Path("/tmp/trimenhdo-data") if is_vercel else DATA_DIR
    env_db = os.getenv("DB_PATH", "").strip()
    env_outbox = os.getenv("OUTBOX_DIR", "").strip()
    resolved_db = db_path or (Path(env_db) if env_db else (default_data_dir / "preorder.db"))
    resolved_outbox = outbox_dir or (Path(env_outbox) if env_outbox else (default_data_dir / "outbox"))
    resolved_db.parent.mkdir(parents=True, exist_ok=True)
    resolved_outbox.mkdir(parents=True, exist_ok=True)

    payos_client_id = os.getenv("PAYOS_CLIENT_ID", "").strip()
    payos_api_key = os.getenv("PAYOS_API_KEY", "").strip()
    payos_checksum_key = os.getenv("PAYOS_CHECKSUM_KEY", "").strip()
    default_provider = "payos" if (payos_client_id and payos_api_key and payos_checksum_key) else "manual"

    values: dict[str, Any] = dict(
        host=os.getenv("HOST", "127.0.0.1"),
        port=_as_int(os.getenv("PORT"), 8787),
        public_base_url=_infer_public_base_url(),
        is_vercel=is_vercel,
        demo_mode=demo_mode,
        slots_total=_as_int(os.getenv("SLOTS_TOTAL"), int(campaign.get("slots_total", 11))),
        deadline_iso=os.getenv("CAMPAIGN_DEADLINE_ISO") or str(campaign.get("deadline_iso", "2026-12-24T23:59:59+07:00")),
        reserve_minutes=_as_int(os.getenv("RESERVE_MINUTES"), int(campaign.get("reserve_minutes", 15))),
        admin_token=admin_token,
        bank_code=os.getenv("BANK_CODE", "").strip().upper(),
        bank_name=os.getenv("BANK_NAME", "").strip(),
        bank_account=os.getenv("BANK_ACCOUNT", "").strip(),
        bank_owner=os.getenv("BANK_OWNER", "").strip().upper(),
        transfer_prefix=(os.getenv("TRANSFER_PREFIX", "TMD").strip().upper() or "TMD"),
        payment_provider=os.getenv("PAYMENT_PROVIDER", default_provider).strip().lower(),
        payment_webhook_secret=os.getenv("PAYMENT_WEBHOOK_SECRET", "").strip(),
        payos_client_id=payos_client_id,
        payos_api_key=payos_api_key,
        payos_checksum_key=payos_checksum_key,
        payos_api_base=os.getenv("PAYOS_API_BASE", "https://api-merchant.payos.vn").strip().rstrip("/"),
        email_provider=os.getenv("EMAIL_PROVIDER", "outbox").strip().lower(),
        email_from=os.getenv("EMAIL_FROM", "Tri Mệnh Đồ <no-reply@example.com>").strip(),
        email_reply_to=os.getenv("EMAIL_REPLY_TO", "support@trimenhdo.vn").strip(),
        admin_notify_email=os.getenv("ADMIN_NOTIFY_EMAIL", "").strip(),
        smtp_host=os.getenv("SMTP_HOST", "smtp.gmail.com").strip(),
        smtp_port=_as_int(os.getenv("SMTP_PORT"), 465),
        smtp_use_ssl=_as_bool(os.getenv("SMTP_USE_SSL"), default=True),
        smtp_user=os.getenv("SMTP_USER", "").strip(),
        smtp_password=os.getenv("SMTP_PASSWORD", "").strip(),
        resend_api_key=os.getenv("RESEND_API_KEY", "").strip(),
        bazi_script_path=os.getenv(
            "BAZI_SCRIPT_PATH",
            "/Users/quocnguyenhung/.gemini/config/plugins/manh-phai-bazi/skills/manh-phai-luan-menh/scripts/bazi_chart.py",
        ).strip(),
        upstash_redis_rest_url=(
            os.getenv("UPSTASH_REDIS_REST_URL", "").strip()
            or os.getenv("KV_REST_API_URL", "").strip()
        ),
        upstash_redis_rest_token=(
            os.getenv("UPSTASH_REDIS_REST_TOKEN", "").strip()
            or os.getenv("KV_REST_API_TOKEN", "").strip()
        ),
        db_path=resolved_db,
        outbox_dir=resolved_outbox,
        site_config=site_config,
        products_config=products_config,
    )
    if overrides:
        values.update(overrides)
    return Settings(**values)
