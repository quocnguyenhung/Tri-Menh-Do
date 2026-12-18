#!/usr/bin/env python3
"""Zero-dependency HTTP server for Tri Mệnh Đồ 11-Slot Pre-order."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from backend.db import Database
from backend.handlers import (
    MAX_BODY_BYTES,
    AppContext,
    handle_request,
    max_body_bytes_for_request,
    payload_too_large_resp,
)
from backend.mailer import Mailer
from backend.settings import Settings, load_settings


def make_handler_class(ctx: AppContext):
    class PreorderHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _send_api_response(self, method: str, resp) -> None:
            self.send_response(resp.status)
            self.send_header("Content-Type", resp.content_type)
            self.send_header("Content-Length", str(len(resp.body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "SAMEORIGIN")
            for k, v in resp.extra_headers.items():
                self.send_header(k, v)
            self.end_headers()
            if method != "HEAD":
                self.wfile.write(resp.body)

        def _dispatch(self, method: str) -> None:
            length = 0
            raw_length = self.headers.get("Content-Length")
            if raw_length:
                try:
                    length = int(raw_length)
                    if length < 0:
                        raise ValueError("negative")
                except ValueError:
                    self.send_response(400)
                    self.end_headers()
                    return
            max_bytes = max_body_bytes_for_request(method, self.path)
            if length > max_bytes:
                self.close_connection = True
                self._send_api_response(method, payload_too_large_resp(max_bytes))
                return
            body = self.rfile.read(length) if length > 0 else b""
            hdrs = {k: v for k, v in self.headers.items()}
            resp = handle_request(method, self.path, hdrs, body, ctx)
            self._send_api_response(method, resp)

        def do_GET(self) -> None:  # noqa: N802
            self._dispatch("GET")

        def do_POST(self) -> None:  # noqa: N802
            self._dispatch("POST")

        def do_HEAD(self) -> None:  # noqa: N802
            self._dispatch("HEAD")

        def log_message(self, fmt: str, *args) -> None:
            print(f"[{self.log_date_time_string()}] {fmt % args}")

    return PreorderHandler


def create_database(settings: Settings):
    if settings.redis_configured:
        from backend.redis_db import UpstashRedisDatabase

        return UpstashRedisDatabase(
            settings.upstash_redis_rest_url,
            settings.upstash_redis_rest_token,
            slots_total=settings.slots_total,
        )
    return Database(settings.db_path, slots_total=settings.slots_total)


def create_server(settings: Settings | None = None) -> tuple[ThreadingHTTPServer, AppContext]:
    cfg = settings or load_settings()
    if not cfg.demo_mode and not cfg.admin_token:
        raise RuntimeError("Khi DEMO_MODE=false bắt buộc phải thiết lập ADMIN_TOKEN trong .env")
    db = create_database(cfg)
    mailer = Mailer(cfg, db)
    ctx = AppContext(cfg, db, mailer)
    server = ThreadingHTTPServer((cfg.host, cfg.port), make_handler_class(ctx))
    return server, ctx


def main() -> None:
    server, ctx = create_server()
    cfg = ctx.settings
    print("=" * 60)
    print(f"Tri Mệnh Đồ - Pre-order Server ({cfg.slots_total} suất)")
    print(f"Trang web khách hàng : http://{cfg.host}:{cfg.port}/")
    print(f"Trang quản trị       : http://{cfg.host}:{cfg.port}/admin")
    print(f"Chế độ Demo          : {cfg.demo_mode}")
    print(f"Email Provider       : {cfg.email_provider} (outbox: {cfg.outbox_dir})")
    print(f"Payment Provider     : {cfg.payment_provider} (payos_configured: {cfg.payos_configured})")
    if cfg.demo_mode:
        print(f"ADMIN_TOKEN (demo)   : {cfg.admin_token}")
    print("=" * 60)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nĐã dừng máy chủ.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
