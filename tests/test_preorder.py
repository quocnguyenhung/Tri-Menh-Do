#!/usr/bin/env python3
"""Comprehensive end-to-end tests for Tri Mệnh Đồ Pre-order (including PayOS v2 & Vercel)."""

from __future__ import annotations

import base64
import hmac
import hashlib
import json
import sqlite3
import sys
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.bazi_bridge import resolve_topics_for_order
from backend.db import Database
from backend.handlers import AppContext, handle_request
from backend.mailer import Mailer
from backend.payments import (
    build_payos_query_string,
    sign_payos_data,
    sign_payos_payment_request,
    verify_payos_webhook_signature,
)
from backend.settings import load_settings


def _req(ctx: AppContext, method: str, path: str, body: dict | None = None, headers: dict | None = None):
    raw = json.dumps(body).encode("utf-8") if body is not None else b""
    hdrs = {"Content-Type": "application/json", **(headers or {})}
    resp = handle_request(method, path, hdrs, raw, ctx)
    ctype = resp.content_type
    data = json.loads(resp.body.decode("utf-8")) if "application/json" in ctype else resp.body.decode("utf-8")
    return resp.status, data, resp


def _make_ctx(tmp: Path, **overrides) -> AppContext:
    cfg = load_settings(
        db_path=tmp / "test.db",
        outbox_dir=tmp / "outbox",
        overrides={
            "demo_mode": True,
            "slots_total": 11,
            "deadline_iso": (datetime.now(timezone.utc) + timedelta(days=5)).isoformat(),
            "admin_token": "secret-admin",
            "transfer_prefix": "TMD",
            "payment_provider": "manual",  # avoid external HTTP in unit test
            "payos_client_id": "test-client",
            "payos_api_key": "test-api-key",
            "payos_checksum_key": "test-checksum-key",
            "payment_webhook_secret": "sepay-secret-123",
            "email_provider": "outbox",
            **overrides,
        },
    )
    db = Database(cfg.db_path, slots_total=cfg.slots_total)
    mailer = Mailer(cfg, db)
    return AppContext(cfg, db, mailer)


def run_all() -> None:
    # 0. Zero long dashes across UI / config / mailer
    for folder in (ROOT / "public", ROOT / "config"):
        for p in folder.rglob("*"):
            if p.is_file() and p.suffix in (".html", ".css", ".js", ".json"):
                txt = p.read_text(encoding="utf-8")
                assert "—" not in txt and "–" not in txt, f"Found long dash in {p}"
    mailer_txt = (ROOT / "backend" / "mailer.py").read_text(encoding="utf-8")
    assert "—" not in mailer_txt and "–" not in mailer_txt, "Found long dash in mailer.py"

    # 1. PayOS canonical signing check
    sig_req = sign_payos_payment_request(
        amount=100000,
        cancel_url="https://example.com/cancel",
        description="TMD1217ABCD",
        order_code=26121716250042,
        return_url="https://example.com/return",
        checksum_key="secret",
    )
    expected_str = (
        "amount=100000&cancelUrl=https://example.com/cancel"
        "&description=TMD1217ABCD&orderCode=26121716250042"
        "&returnUrl=https://example.com/return"
    )
    expected_sig = hmac.new(b"secret", expected_str.encode(), hashlib.sha256).hexdigest()
    assert sig_req == expected_sig, (sig_req, expected_sig)
    qs = build_payos_query_string({"b": None, "a": "undefined", "c": True})
    assert qs == "a=&b=&c=true", qs

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        ctx = _make_ctx(tmp)

        # 2. Health, config, static assets & traversal guard
        st, d, _ = _req(ctx, "GET", "/api/health")
        assert st == 200 and d["ok"] is True and d["payos_configured"] is True
        st, cfg, _ = _req(ctx, "GET", "/api/config")
        assert st == 200 and cfg["brand"]["name"] == "Tri Mệnh Đồ" and cfg["stats"]["slots_remaining"] == 11
        for p in ("/", "/styles.css", "/app.js", "/admin", "/admin.css", "/admin.js"):
            st, body, _ = _req(ctx, "GET", p)
            assert st == 200 and len(body) > 100, (p, st)
        st, _, _ = _req(ctx, "GET", "/assets/../server.py")
        assert st == 404

        # 2b. Verify no admin/demo/test artifacts, jargon, or word-count bragging in public customer page
        pub_html = (ROOT / "public" / "index.html").read_text(encoding="utf-8")
        for forbidden in (
            'href="/admin"', 'Quản trị', 'btn-simulate-pay', 'success-admin-link',
            'pay-demo-hint', 'nav-demo-pill', '1.500 - 2.500 chữ', '3.500 - 5.000 chữ',
            'Tài Quan', 'Lục Thân',
        ):
            assert forbidden not in pub_html, f"Forbidden customer UI artifact: {forbidden}"

        # 2b2. Verify plain-Vietnamese config without word-count bragging
        for cfg_name in ("site_config.json", "products.json"):
            cfg_txt = (ROOT / "config" / cfg_name).read_text(encoding="utf-8")
            for forbidden in ("1.500 - 2.500 chữ", "3.500 - 5.000 chữ", "Tài Quan", "Lục Thân"):
                assert forbidden not in cfg_txt, f"Forbidden jargon/word-count in {cfg_name}: {forbidden}"

        # 2b3. Verify POST /api/teaser (Lập Xuân boundary + classic date + pillar_hint + invalid date)
        st, tz, _ = _req(ctx, "POST", "/api/teaser", {"day": 15, "month": 8, "year": 1995})
        assert st == 200 and tz["ok"] is True
        pillars = tz["teaser"]["pillars"]
        assert [(p["can"], p["chi"]) for p in pillars] == [("Ất", "Hợi"), ("Giáp", "Thân"), ("Mậu", "Dần")], pillars
        assert tz["teaser"]["day_master"]["can"] == "Mậu" and len(tz["teaser"]["day_master"]["locked"]) == 3
        assert tz["teaser"]["pillar_hint"]["pillar"] == "Mậu Dần" and tz["teaser"]["pillar_hint"]["tag"] == "Tọa Thất Sát"

        # 2026-10-30 is Đinh Sửu (special Manh Phai Day Pillar)
        st, tz_ds, _ = _req(ctx, "POST", "/api/teaser", {"day": 30, "month": 10, "year": 2026})
        assert st == 200 and tz_ds["teaser"]["pillar_hint"]["pillar"] == "Đinh Sửu"
        assert "Nội Thực thần" in tz_ds["teaser"]["pillar_hint"]["tag"]

        st, tz_pre, _ = _req(ctx, "POST", "/api/teaser", {"day": 3, "month": 2, "year": 2000})
        assert st == 200 and [(p["can"], p["chi"]) for p in tz_pre["teaser"]["pillars"]] == [("Kỷ", "Mão"), ("Đinh", "Sửu"), ("Tân", "Mão")]

        st, tz_post, _ = _req(ctx, "POST", "/api/teaser", {"day": 5, "month": 2, "year": 2000})
        assert st == 200 and [(p["can"], p["chi"]) for p in tz_post["teaser"]["pillars"]] == [("Canh", "Thìn"), ("Mậu", "Dần"), ("Quý", "Tỵ")]

        for bad_date in ({"day": 31, "month": 2, "year": 2000}, {"day": 1, "month": 1, "year": 1800}, {"day": 1, "month": 1, "year": 2099}, {}):
            st, _, _ = _req(ctx, "POST", "/api/teaser", bad_date)
            assert st == 400, f"Expected 400 for {bad_date}, got {st}"

        # 2c. Strict 12 Canh giờ validation
        base_order = {
            "product_id": "beta_single",
            "topic_id": "tai-quan",
            "customer_name": "Test Hour",
            "customer_email": "hour@example.com",
            "gender": "Nam",
            "calendar_type": "solar",
            "birth_date": "1991-01-15",
            "consent": True,
        }
        st, _, _ = _req(ctx, "POST", "/api/orders", {**base_order, "birth_hour_slots": []})
        assert st == 400, "Empty birth_hour_slots must fail"
        st, _, _ = _req(ctx, "POST", "/api/orders", {**base_order, "unsure_birth_time": False, "birth_hour_slots": ["thin", "ti"]})
        assert st == 400, "Multiple slots when sure must fail"
        st, _, _ = _req(ctx, "POST", "/api/orders", {**base_order, "unsure_birth_time": True, "birth_hour_slots": ["thin"]})
        assert st == 400, "Single slot when unsure must fail"
        st, _, _ = _req(ctx, "POST", "/api/orders", {**base_order, "unsure_birth_time": True, "birth_hour_slots": ["ty", "dan"]})
        assert st == 400, "Non-consecutive slots must fail"
        st, _, _ = _req(ctx, "POST", "/api/orders", {**base_order, "unsure_birth_time": True, "birth_hour_slots": ["dan", "mao", "thin", "ti"]})
        assert st == 400, "4 slots must fail"

        # 3. Order creation with unsure_birth_time MUST require rectification_info and auto-switch to 1.000.000đ (+ 79k child = 1.079.000đ, drops addon_second_topic)
        rect_payload = {
            "product_id": "beta_single",
            "topic_id": "tai-quan",
            "addon_ids": ["addon_fifth_pillar", "addon_second_topic"],
            "second_topic_id": "hon-nhan",
            "child_birth_year": "2021",
            "total_vnd": 1,
            "customer_name": "=Nguyễn Test",
            "customer_email": "alice@example.com",
            "customer_phone": "0901234567",
            "gender": "Nam",
            "calendar_type": "solar",
            "birth_date": "1991-01-15",
            "birth_hour_slots": ["hoi", "ty", "suu"],
            "unsure_birth_time": True,
            "birth_place": "TP.HCM",
            "consent": True,
        }
        st, _, _ = _req(ctx, "POST", "/api/orders", rect_payload)
        assert st == 400, "Missing rectification_info must fail when unsure_birth_time=True"

        rect_payload["rectification_info"] = {
            "marital_status": "Đã kết hôn",
            "marital_detail": "2018",
            "education": "Kỹ sư phần mềm",
            "family_events": "Cha mẹ còn khỏe, 1 con gái 2021",
            "major_events": "2019 đổi việc, 2022 mở công ty riêng, 2020 mổ ruột thừa",
            "traits_note": "Trầm tính",
        }
        st, created, _ = _req(ctx, "POST", "/api/orders", rect_payload)
        assert st == 201, created
        o1 = created["order"]
        assert o1["order_code"].startswith("TMD-")
        assert o1["product_id"] == "rectify_hour"
        assert isinstance(o1["payos_order_code"], int) and o1["payos_order_code"] > 0
        assert o1["total_vnd"] == 1079000, o1["total_vnd"]
        assert o1["birth_time"] == "Phân vân 3 khung: Giờ Hợi (21:00 - 23:00) -> Giờ Tý (23:00 - 01:00) -> Giờ Sửu (01:00 - 03:00)", o1["birth_time"]
        assert o1["rectification_info"]["education"] == "Kỹ sư phần mềm"
        assert o1["reservation_email_sent"] is True
        assert created["stats"]["slots_remaining"] == 10
        assert resolve_topics_for_order(o1, ctx.settings) == "full"

        # 4. PayOS webhook: bad signature -> 401, test ping (123) -> 200, valid -> PAID + email, duplicate -> idempotent
        bad_wh = {"code": "00", "success": True, "data": {"orderCode": o1["payos_order_code"], "amount": 1079000}, "signature": "bad"}
        st, _, _ = _req(ctx, "POST", "/api/webhooks/payos", bad_wh)
        assert st == 401

        ping_data = {"orderCode": 123, "amount": 3000, "description": "VQRIO123", "code": "00"}
        ping_wh = {"code": "00", "desc": "success", "success": True, "data": ping_data, "signature": sign_payos_data(ping_data, "test-checksum-key")}
        st, pr, _ = _req(ctx, "POST", "/api/webhooks/payos", ping_wh)
        assert st == 200 and pr.get("test_ping") is True

        pay_data = {
            "orderCode": o1["payos_order_code"],
            "amount": 1079000,
            "description": o1["transfer_code"],
            "reference": "FT261217999",
            "counterAccountBankId": None,
            "code": "00",
        }
        pay_wh = {
            "code": "00",
            "desc": "success",
            "success": True,
            "data": pay_data,
            "signature": sign_payos_data(pay_data, "test-checksum-key"),
        }
        assert verify_payos_webhook_signature(pay_wh, "test-checksum-key") is True
        st, wr1, _ = _req(ctx, "POST", "/api/webhooks/payos", pay_wh)
        assert st == 200 and wr1["error"] == 0 and wr1["newly_paid"] is True
        st, wr2, _ = _req(ctx, "POST", "/api/webhooks/payos", pay_wh)
        assert st == 200 and wr2["newly_paid"] is False and wr2["email_result"].get("skipped") is True

        html_files = list((tmp / "outbox").glob(f"*_{o1['order_code']}_payment_confirmed.html"))
        assert len(html_files) == 1
        email_html = html_files[0].read_text(encoding="utf-8")
        assert "Tri Mệnh Đồ" in email_html and "1.079.000đ" in email_html and "Kỹ sư phần mềm" in email_html

        # 5. Lookup, admin auth, SePay fallback underpayment check (422) & valid payment
        st, lk, _ = _req(ctx, "GET", f"/api/orders/lookup?code={o1['order_code']}&email=alice@example.com")
        assert st == 200 and lk["order"]["status"] == "PAID"
        st, _, _ = _req(ctx, "GET", "/api/admin/overview")
        assert st == 401

        st, created2, _ = _req(
            ctx,
            "POST",
            "/api/orders",
            {
                "product_id": "beta_full",
                "customer_name": "Bình",
                "customer_email": "binh@example.com",
                "gender": "Nữ",
                "calendar_type": "solar",
                "birth_date": "1992-09-22",
                "birth_hour_slots": ["ngo"],
                "consent": True,
            },
        )
        o2 = created2["order"]
        assert st == 201 and o2["total_vnd"] == 399000
        st, _, _ = _req(
            ctx,
            "POST",
            "/api/webhooks/payment",
            {"id": "tx-low", "transferType": "in", "transferAmount": 100000, "content": f"CK {o2['transfer_code']}"},
            {"Authorization": "Apikey sepay-secret-123"},
        )
        assert st == 422
        st, _, _ = _req(
            ctx,
            "POST",
            "/api/webhooks/payment",
            {"id": "tx-ok", "transferType": "in", "transferAmount": 399000, "content": f"CK {o2['transfer_code']}"},
            {"Authorization": "Apikey sepay-secret-123"},
        )
        assert st == 200

        # 6. Simulate pay & race condition on last of 11 slots
        for i in range(8):
            st, _, _ = _req(
                ctx,
                "POST",
                "/api/orders",
                {
                    "product_id": "beta_single",
                    "topic_id": "luc-than",
                    "customer_name": f"Khach {i}",
                    "customer_email": f"k{i}@example.com",
                    "gender": "Nam",
                    "calendar_type": "solar",
                    "birth_date": "1990-01-01",
                    "birth_hour_slots": ["thin"],
                    "consent": True,
                },
            )
            assert st == 201

        results: list[int] = []
        lock = threading.Lock()

        def worker(idx: int):
            code, _, _ = _req(
                ctx,
                "POST",
                "/api/orders",
                {
                    "product_id": "beta_single",
                    "topic_id": "ung-ky",
                    "customer_name": f"Race {idx}",
                    "customer_email": f"race{idx}@example.com",
                    "gender": "Nam",
                    "calendar_type": "solar",
                    "birth_date": "1994-04-04",
                    "birth_hour_slots": ["dau"],
                    "consent": True,
                },
            )
            with lock:
                results.append(code)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert results.count(201) == 1 and results.count(409) == 4, results

        # 7. Auto-expiration reopens slot
        conn = ctx.db._connect()
        conn.execute(
            "UPDATE orders SET reserved_until = ? WHERE customer_email = 'k0@example.com'",
            ((datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat(),),
        )
        conn.close()
        st, cfg_after, _ = _req(ctx, "GET", "/api/config")
        assert cfg_after["stats"]["slots_remaining"] == 1

        # 8b. Admin send-report PDF delivery (auth 401, non-PDF 400, valid PDF -> DELIVERED + exact subject + attachment meta)
        fake_pdf = b"%PDF-1.4\n1 0 obj<<>>endobj\n%%EOF\n"
        fake_b64 = "data:application/pdf;base64," + base64.b64encode(fake_pdf).decode("ascii")
        st, _, _ = _req(ctx, "POST", f"/api/admin/orders/{o1['order_code']}/send-report", {"filename": "bao-cao.pdf", "pdf_base64": fake_b64})
        assert st == 401
        st, _, _ = _req(
            ctx,
            "POST",
            f"/api/admin/orders/{o1['order_code']}/send-report",
            {"filename": "fake.pdf", "pdf_base64": base64.b64encode(b"hello world").decode("ascii")},
            headers={"Authorization": "Bearer secret-admin"},
        )
        assert st == 400
        # Unpaid order cannot receive PDF report (409)
        unpaid_o = next(o for o in ctx.db.list_orders() if o["status"] == "PENDING_PAYMENT")
        st, _, _ = _req(
            ctx,
            "POST",
            f"/api/admin/orders/{unpaid_o['order_code']}/send-report",
            {"filename": "r.pdf", "pdf_base64": fake_b64},
            headers={"Authorization": "Bearer secret-admin"},
        )
        assert st == 409, f"Expected 409 for unpaid order, got {st}"
        # Test single-topic subject format helper
        from backend.mailer import render_report_delivery_email
        s_single, h_single, _ = render_report_delivery_email(
            {"order_code": "TMD-TEST-0001", "product_id": "beta_single", "product_name": "1 chủ đề bạn chọn", "topic_name": "Tình yêu & Hôn nhân", "customer_name": "Minh Anh", "customer_email": "ma@example.com"},
            ctx.settings,
            filename="MinhAnh.pdf",
        )
        assert s_single == "Minh Anh - Báo cáo Tình yêu & Hôn nhân", s_single
        assert "1 chủ đề bạn chọn" in h_single and "TMD-TEST-0001" in h_single
        # Valid PDF on PAID full-bundle order o2 -> DELIVERED!
        st, rep_res, _ = _req(
            ctx,
            "POST",
            f"/api/admin/orders/{o2['order_code']}/send-report",
            {"filename": "../Ket qua.pdf", "pdf_base64": fake_b64},
            headers={"Authorization": "Bearer secret-admin"},
        )
        assert st == 200 and rep_res["order"]["status"] == "DELIVERED" and rep_res["email_result"]["ok"] is True, rep_res
        assert "/" not in rep_res["filename"] and rep_res["filename"].endswith(".pdf")
        rep_meta_files = list((tmp / "outbox").glob(f"*_{o2['order_code']}_report_delivery.html.json"))
        assert len(rep_meta_files) == 1
        rep_meta = json.loads(rep_meta_files[0].read_text(encoding="utf-8"))
        assert rep_meta["subject"] == "Bình - Báo cáo Trọn cả 4 chủ đề", rep_meta["subject"]
        assert rep_meta["attachments"][0]["size_bytes"] == len(fake_pdf)
        rep_html = (tmp / "outbox" / rep_meta_files[0].name.removesuffix(".json")).read_text(encoding="utf-8")
        assert o2["order_code"] in rep_html and o2["product_name"] in rep_html

        # 8c. Waitlist, CSV formula guard, outbox traversal guard, prod simulate-pay block
        st, wl, _ = _req(ctx, "POST", "/api/waitlist", {"name": "Dương", "email": "d@example.com", "interest": "Định giờ sinh"})
        assert st == 201 and wl["email_sent"] is True
        st, csv_text, _ = _req(ctx, "GET", "/api/admin/export.csv", headers={"Authorization": "Bearer secret-admin"})
        assert st == 200 and "'=Nguyễn Test" in csv_text
        st, _, _ = _req(ctx, "GET", "/api/admin/outbox?file=../test.db", headers={"Authorization": "Bearer secret-admin"})
        assert st == 400
        prod_ctx = _make_ctx(tmp, demo_mode=False)
        st, _, _ = _req(prod_ctx, "POST", f"/api/orders/{o1['order_code']}/simulate-pay", {"email": "alice@example.com"})
        assert st == 403

        # 9. SQLite schema migration test on legacy table without PayOS columns
        legacy_db = tmp / "legacy.db"
        lconn = sqlite3.connect(str(legacy_db))
        lconn.execute(
            "CREATE TABLE orders (id INTEGER PRIMARY KEY, order_code TEXT UNIQUE, transfer_code TEXT UNIQUE, status TEXT, customer_email TEXT)"
        )
        lconn.commit()
        lconn.close()
        Database(legacy_db, slots_total=11)
        lconn = sqlite3.connect(str(legacy_db))
        cols = {r[1] for r in lconn.execute("PRAGMA table_info(orders)").fetchall()}
        lconn.close()
        assert "payos_order_code" in cols and "payos_checkout_url" in cols

        # 10. Vercel serverless entrypoint import + per-route HTTP body limit test (fixes HTTP 413 on PDF upload)
        import http.client
        from http.server import ThreadingHTTPServer

        import api.index as vercel_entry
        from backend.handlers import MAX_BODY_BYTES, MAX_REPORT_BODY_BYTES, max_body_bytes_for_request
        from server import make_handler_class

        assert issubclass(vercel_entry.handler, BaseHTTPRequestHandler)
        assert max_body_bytes_for_request("POST", "/api/orders") == MAX_BODY_BYTES
        assert max_body_bytes_for_request("GET", "/api/admin/orders/TMD-TEST-0001/send-report") == MAX_BODY_BYTES
        assert max_body_bytes_for_request("POST", "/api/admin/orders/TMD-TEST-0001/send-report") == MAX_REPORT_BODY_BYTES
        assert max_body_bytes_for_request("POST", "/api/admin/orders/TMD-TEST-0001/send-report/?v=1") == MAX_REPORT_BODY_BYTES

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler_class(ctx))
        port = httpd.server_address[1]
        sth = threading.Thread(target=httpd.serve_forever, daemon=True)
        sth.start()
        try:
            # 10a. Normal endpoint > 256 KB returns structured 413 JSON
            conn_http = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            big_order_body = b'{"pad":"' + (b"a" * (MAX_BODY_BYTES + 1024)) + b'"}'
            conn_http.request("POST", "/api/orders", body=big_order_body, headers={"Content-Type": "application/json"})
            r_big = conn_http.getresponse()
            r_big_json = json.loads(r_big.read().decode("utf-8"))
            assert r_big.status == 413 and r_big_json["error"]["code"] == "PAYLOAD_TOO_LARGE", (r_big.status, r_big_json)
            conn_http.close()

            # 10b. send-report with ~500 KB raw PDF (~667 KB JSON) passes gate and delivers (200)
            large_pdf = b"%PDF-1.4\n" + (b"0" * (500 * 1024)) + b"\n%%EOF\n"
            large_payload = json.dumps({
                "filename": "bao-cao-lon.pdf",
                "pdf_base64": "data:application/pdf;base64," + base64.b64encode(large_pdf).decode("ascii"),
            }).encode("utf-8")
            assert len(large_payload) > MAX_BODY_BYTES
            conn_http = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn_http.request(
                "POST",
                f"/api/admin/orders/{o1['order_code']}/send-report",
                body=large_payload,
                headers={"Content-Type": "application/json", "Authorization": "Bearer secret-admin"},
            )
            r_pdf = conn_http.getresponse()
            r_pdf_json = json.loads(r_pdf.read().decode("utf-8"))
            assert r_pdf.status == 200 and r_pdf_json["order"]["status"] == "DELIVERED", (r_pdf.status, r_pdf_json)
            conn_http.close()

            # 10c. send-report above MAX_REPORT_BODY_BYTES returns structured 413 JSON before reading body
            conn_http = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn_http.putrequest("POST", f"/api/admin/orders/{o1['order_code']}/send-report")
            conn_http.putheader("Content-Type", "application/json")
            conn_http.putheader("Content-Length", str(MAX_REPORT_BODY_BYTES + 1))
            conn_http.endheaders()
            r_over = conn_http.getresponse()
            r_over_json = json.loads(r_over.read().decode("utf-8"))
            assert r_over.status == 413 and r_over_json["error"]["code"] == "PAYLOAD_TOO_LARGE", (r_over.status, r_over_json)
            conn_http.close()
        finally:
            httpd.shutdown()
            httpd.server_close()

        # 10d. Verify Vercel handler also enforces per-route 413 JSON (not empty 413)
        import io as _io

        class _FakeHeaders(dict):
            def get(self, k, default=None):
                return super().get(k, default)

        def _invoke_vercel_raw(method: str, path: str, content_len: int) -> tuple[int, str]:
            h = vercel_entry.handler.__new__(vercel_entry.handler)
            h.headers = _FakeHeaders({"Content-Length": str(content_len)})
            h.path = path
            h.rfile = _io.BytesIO(b"")
            h.wfile = _io.BytesIO()
            captured = {"status": 0}
            h.send_response = lambda code, msg=None: captured.__setitem__("status", code)
            h.send_header = lambda k, v: None
            h.end_headers = lambda: None
            h._dispatch(method)
            return captured["status"], h.wfile.getvalue().decode("utf-8")

        vs1, vb1 = _invoke_vercel_raw("POST", "/api/orders", MAX_BODY_BYTES + 1)
        assert vs1 == 413 and json.loads(vb1)["error"]["code"] == "PAYLOAD_TOO_LARGE"
        vs2, vb2 = _invoke_vercel_raw("POST", "/api/admin/orders/TMD-TEST-0001/send-report", MAX_REPORT_BODY_BYTES + 1)
        assert vs2 == 413 and json.loads(vb2)["error"]["code"] == "PAYLOAD_TOO_LARGE"
        vs3, vb3 = _invoke_vercel_raw("POST", "/api/admin/orders/TMD-TEST-0001/send-report", 400_000)
        assert vs3 == 401, (vs3, vb3)

        # 11. Zero native <input type="date"> in public HTML (pure Vietnamese 3-box picker)
        assert 'type="date"' not in (ROOT / "public" / "index.html").read_text(encoding="utf-8")

        # 12. UpstashRedisDatabase adapter behavioral test (in-memory fake REST)
        from backend.redis_db import UpstashRedisDatabase

        rdb = UpstashRedisDatabase("https://fake.upstash.io", "fake-token", slots_total=2)
        store: dict = {}

        def fake_cmd(*args):
            op = args[0]
            if op == "INCR":
                store[args[1]] = int(store.get(args[1], 0)) + 1
                return store[args[1]]
            if op == "GET":
                return store.get(args[1])
            if op == "HSET":
                store.setdefault(args[1], {})[args[2]] = args[3]
                return 1
            if op == "HGET":
                return store.get(args[1], {}).get(args[2])
            if op == "HGETALL":
                d = store.get(args[1], {})
                flat = []
                for k, v in d.items():
                    flat.extend([k, v])
                return flat
            if op == "HLEN":
                return len(store.get(args[1], {}))
            if op == "SADD":
                store.setdefault(args[1], set()).add(args[2])
                return 1
            if op == "SISMEMBER":
                return 1 if args[2] in store.get(args[1], set()) else 0
            if op == "LPUSH":
                store.setdefault(args[1], []).insert(0, args[2])
                return len(store[args[1]])
            if op == "LTRIM":
                store[args[1]] = store.get(args[1], [])[args[2] : args[3] + 1]
                return "OK"
            if op == "LRANGE":
                return store.get(args[1], [])[args[2] : args[3] + 1]
            if op == "EVAL":
                _, _, _, orders_k, tr_k, pay_k, idem_k, oc, tc, pc, now_i, cap_s, consumes_s, ojson, rhash = args
                if idem_k and idem_k in store:
                    saved_h, saved_c = store[idem_k].split("|", 1)
                    if saved_h != rhash:
                        return "ERR:IDEM_CONFLICT"
                    return f"REPLAY:{saved_c}"
                orders_h = store.setdefault(orders_k, {})
                used = 0
                for k, v in list(orders_h.items()):
                    obj = json.loads(v)
                    if obj["status"] == "PENDING_PAYMENT" and obj.get("reserved_until", "") < now_i:
                        obj["status"] = "EXPIRED"
                        orders_h[k] = json.dumps(obj)
                    elif obj.get("consumes_slot") and obj["status"] in ("PAID", "DELIVERED", "AWAITING_CONFIRMATION", "PENDING_PAYMENT"):
                        used += 1
                if consumes_s == "1" and used >= int(cap_s):
                    return "ERR:SOLD_OUT"
                orders_h[oc] = ojson
                store.setdefault(tr_k, {})[tc] = oc
                store.setdefault(pay_k, {})[pc] = oc
                if idem_k:
                    store[idem_k] = f"{rhash}|{oc}"
                return "OK"
            raise AssertionError(f"Unhandled op: {op}")

        rdb._cmd = fake_cmd  # type: ignore[method-assign]
        ro1, r_rep1 = rdb.create_order_with_idempotency(
            {
                "product_id": "beta_single", "product_name": "1 chủ đề bạn chọn",
                "topic_id": "tai-quan", "topic_name": "Tiền bạc & Công việc",
                "subtotal_vnd": 100000, "discount_vnd": 0, "total_vnd": 100000,
                "customer_name": "An", "customer_email": "an@example.com",
                "gender": "Nam", "calendar_type": "solar", "birth_date": "1995-08-15",
                "birth_time": "Giờ Thìn (07:00 - 09:00)", "consumes_slot": True,
            },
            transfer_prefix="TMD",
            reserve_minutes=15,
            idempotency_key="redis-idem-001",
            request_hash="hash-aaa",
        )
        assert r_rep1 is False
        ro1_replay, r_rep2 = rdb.create_order_with_idempotency(
            {
                "product_id": "beta_single", "product_name": "1 chủ đề bạn chọn",
                "topic_id": "tai-quan", "topic_name": "Tiền bạc & Công việc",
                "subtotal_vnd": 100000, "discount_vnd": 0, "total_vnd": 100000,
                "customer_name": "An", "customer_email": "an@example.com",
                "gender": "Nam", "calendar_type": "solar", "birth_date": "1995-08-15",
                "birth_time": "Giờ Thìn (07:00 - 09:00)", "consumes_slot": True,
            },
            transfer_prefix="TMD",
            reserve_minutes=15,
            idempotency_key="redis-idem-001",
            request_hash="hash-aaa",
        )
        assert r_rep2 is True and ro1_replay["order_code"] == ro1["order_code"]
        assert rdb.get_public_stats()["slots_remaining"] == 1
        try:
            rdb.create_order_with_idempotency(
                {"product_id": "beta_single", "product_name": "Other", "subtotal_vnd": 100000, "discount_vnd": 0, "total_vnd": 100000, "customer_name": "An", "customer_email": "an@example.com", "gender": "Nam", "calendar_type": "solar", "birth_date": "1995-08-15", "consumes_slot": True},
                transfer_prefix="TMD",
                reserve_minutes=15,
                idempotency_key="redis-idem-001",
                request_hash="hash-bbb",
            )
            raise AssertionError("Expected IDEMPOTENCY_KEY_REUSED on Redis")
        except Exception as exc:
            assert getattr(exc, "code", "") == "IDEMPOTENCY_KEY_REUSED"

        # 13. SQLite HTTP Idempotency-Key tests (malformed 400, replay 200, conflict 422, concurrent last-slot race)
        idem_ctx = _make_ctx(tmp / "idem", slots_total=1)
        idem_body = {
            "product_id": "beta_single",
            "topic_id": "tai-quan",
            "customer_name": "Trùng Đơn",
            "customer_email": "dup@example.com",
            "gender": "Nam",
            "calendar_type": "solar",
            "birth_date": "1995-08-15",
            "birth_hour_slots": ["thin"],
            "consent": True,
        }
        st, _, _ = _req(idem_ctx, "POST", "/api/orders", idem_body, {"Idempotency-Key": "bad"})
        assert st == 400
        st, _, _ = _req(idem_ctx, "POST", "/api/orders", idem_body, {"Idempotency-Key": "has spaces invalid"})
        assert st == 400

        race_out: list[tuple[int, str, str]] = []
        race_lock = threading.Lock()

        def idem_worker():
            code, payload_res, r_obj = _req(idem_ctx, "POST", "/api/orders", idem_body, {"Idempotency-Key": "client-req-uuid-12345"})
            with race_lock:
                race_out.append((code, payload_res["order"]["order_code"], r_obj.extra_headers.get("Idempotent-Replayed", "")))

        rthreads = [threading.Thread(target=idem_worker) for _ in range(5)]
        for t in rthreads:
            t.start()
        for t in rthreads:
            t.join()
        codes = [x[0] for x in race_out]
        assert codes.count(201) == 1 and codes.count(200) == 4, race_out
        assert len({x[1] for x in race_out}) == 1, race_out
        assert sum(1 for x in race_out if x[2] == "true") == 4, race_out
        assert idem_ctx.db.get_public_stats()["slots_remaining"] == 0

        # Same key, different payload -> 422 IDEMPOTENCY_KEY_REUSED
        st, err_d, _ = _req(
            idem_ctx,
            "POST",
            "/api/orders",
            {**idem_body, "topic_id": "hon-nhan"},
            {"Idempotency-Key": "client-req-uuid-12345"},
        )
        assert st == 422 and err_d["error"]["code"] == "IDEMPOTENCY_KEY_REUSED", (st, err_d)
        rdb.set_payos_details(ro1["order_code"], {"paymentLinkId": "pl1", "checkoutUrl": "https://pay.payos.vn/web/pl1", "bin": "970422"})
        assert rdb.get_order_by_payos_code(ro1["payos_order_code"])["payos_checkout_url"] == "https://pay.payos.vn/web/pl1"
        ro1_paid, is_new = rdb.mark_paid(ro1["order_code"], provider="payos", payment_ref="REF1", amount_vnd=100000)
        assert is_new is True and ro1_paid["status"] == "PAID"
        _, is_new2 = rdb.mark_paid(ro1["order_code"], provider="payos", payment_ref="REF1", amount_vnd=100000)
        assert is_new2 is False
        assert rdb.get_public_stats()["slots_remaining"] == 1
        rdb.create_order(
            {
                "product_id": "beta_single", "product_name": "Pre-order",
                "topic_id": "hon-nhan", "topic_name": "Hôn Nhân",
                "subtotal_vnd": 100000, "discount_vnd": 0, "total_vnd": 100000,
                "customer_name": "Bình", "customer_email": "binh@example.com",
                "gender": "Nữ", "calendar_type": "solar", "birth_date": "1996-02-29",
                "birth_time": "Giờ Ngọ (11:00 - 13:00)", "consumes_slot": True,
            },
            transfer_prefix="TMD",
            reserve_minutes=15,
        )
        try:
            rdb.create_order(
                {
                    "product_id": "beta_single", "product_name": "Pre-order",
                    "subtotal_vnd": 100000, "discount_vnd": 0, "total_vnd": 100000,
                    "customer_name": "Overflow", "customer_email": "o@example.com",
                    "gender": "Nam", "calendar_type": "solar", "birth_date": "1997-01-01",
                    "birth_time": "Giờ Tý (23:00 - 01:00)", "consumes_slot": True,
                },
                transfer_prefix="TMD",
                reserve_minutes=15,
            )
            raise AssertionError("Expected SOLD_OUT on Redis adapter")
        except Exception as exc:
            assert "SOLD_OUT" in str(getattr(exc, "code", ""))

        rdb.add_waitlist(name="Cúc", email="c@example.com", phone="", interest="Định giờ sinh", note="")
        assert rdb.get_public_stats()["waitlist_count"] == 1
        assert rdb.get_admin_stats()["orders_total"] == 2

    print("ALL TRI MENH DO + PAYOS + VERCEL + REDIS TESTS PASSED!")


if __name__ == "__main__":
    run_all()
