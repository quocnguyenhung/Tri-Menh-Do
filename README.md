# Tri-Menh-Do

Trang web Pre-order 11 suất Beta cho **Tri Mệnh Đồ** (luận giải Bát Tự thuần Manh Phái), thiết kế trắng đen tối giản lấy cảm hứng từ Apple, tích hợp **PayOS** (VietQR + Webhook HMAC-SHA256) và hệ thống gửi email biên lai tự động.

## Cấu trúc thư mục

- `public/` - Giao diện khách hàng 1 trang (`/`) và trang quản trị (`/admin`) phục vụ tĩnh trên Vercel CDN.
- `api/index.py` - Serverless function entrypoint cho Vercel (`/api/*`).
- `server.py` - Máy chủ chạy local bằng Python 3 stdlib (không cần cài thư viện ngoài).
- `backend/` - `settings.py`, `db.py` (SQLite atomic lock 11 suất), `payments.py` (PayOS v2 REST + HMAC-SHA256 webhook), `mailer.py` (outbox / SMTP / Resend), `handlers.py`, `bazi_bridge.py`.
- `config/` - `site_config.json`, `products.json` (chỉnh gói/giá/chủ đề/FAQ không cần sửa code).
- `tests/test_preorder.py` - Kiểm thử end-to-end (PayOS signing, webhook, chống oversell 11 suất, email outbox).
- `docs/ARCHITECTURE.md` - Hướng dẫn cấu hình chạy thật, đăng ký webhook PayOS và mở rộng lâu dài.

## Chạy thử local

```bash
cp .env.example .env
# Điền biến môi trường PayOS / Email trong .env (tệp .env đã được .gitignore)
python3 server.py
```

- Trang khách hàng: `http://127.0.0.1:8787/`
- Trang quản trị: `http://127.0.0.1:8787/admin`

## Deploy lên Vercel

1. Import repo `https://github.com/quocnguyenhung/Tri-Menh-Do` vào Vercel.
2. Vào **Settings -> Environment Variables** và thêm:
   - `DEMO_MODE=false`
   - `ADMIN_TOKEN=<chuỗi_bí_mật_ngẫu_nhiên>`
   - `TRANSFER_PREFIX=TMD`
   - `PAYMENT_PROVIDER=payos`
   - `PAYOS_CLIENT_ID`, `PAYOS_API_KEY`, `PAYOS_CHECKSUM_KEY`
   - `EMAIL_PROVIDER=resend` (kèm `RESEND_API_KEY`, `EMAIL_FROM`) hoặc `smtp` (kèm `SMTP_*`)
3. Sau khi deploy có domain HTTPS, đăng ký webhook URL trên `my.payos.vn`:
   - `https://<domain-vercel-cua-ban>/api/webhooks/payos`

> Lưu ý bảo mật: Tuyệt đối **không** commit tệp `.env` hoặc khóa PayOS lên GitHub.
> Lưu ý dữ liệu Vercel: Vercel serverless có ổ đĩa `/tmp` tạm thời; khi mở bán thật nên gắn thêm cơ sở dữ liệu bền vững (Supabase / Postgres / Vercel KV) để lưu 11 suất và đơn hàng lâu dài.
