"""Vercel Python Serverless Function entrypoint for Tri Mệnh Đồ."""

from __future__ import annotations

import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.handlers import (
    AppContext,
    handle_request,
    max_body_bytes_for_request,
    payload_too_large_resp,
)
from backend.mailer import Mailer
from backend.settings import load_settings
from server import create_database

_settings = load_settings()
_db = create_database(_settings)
_mailer = Mailer(_settings, _db)
_ctx = AppContext(_settings, _db, _mailer)


class handler(BaseHTTPRequestHandler):  # noqa: N801 - Vercel requires top-level `handler`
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
        resp = handle_request(method, self.path, hdrs, body, _ctx)
        self._send_api_response(method, resp)

    def do_GET(self) -> None:  # noqa: N802
        self._dispatch("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch("POST")

    def do_HEAD(self) -> None:  # noqa: N802
        self._dispatch("HEAD")
