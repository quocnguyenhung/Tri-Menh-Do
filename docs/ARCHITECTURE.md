# Kiến trúc & Hướng dẫn mở rộng - Tri Mệnh Đồ

Ứng dụng được thiết kế theo hướng **1 trang web duy nhất, zero external dependencies**, tích hợp **PayOS v2** và sẵn sàng deploy lên **Vercel**.

## 1. Sơ đồ luồng thanh toán PayOS & gửi email

```text
Khách chọn gói (100k / 399k Beta) + Add-ons + Lá số
        |
        v  POST /api/orders (tính giá server, SQLite BEGIN IMMEDIATE khóa 1/11 suất trong 15 phút)
[PENDING_PAYMENT] --> Tạo link PayOS (POST /v2/payment-requests, ký HMAC-SHA256)
        |         --> Gửi Email #1: Giữ chỗ + nút mở trang PayOS (template: reservation)
        |
        |-- Nhánh A (Tự động): PayOS gửi webhook POST /api/webhooks/payos (xác thực checksum key)
        |-- Nhánh B (Đối chiếu chủ động): Return URL / nút "Kiểm tra thanh toán ngay" -> sync-payos
        |-- Nhánh C (Thủ công): Admin bấm "Xác nhận đã thu" tại /admin
        |-- Nhánh D (Demo): Nút mô phỏng (chỉ hoạt động khi DEMO_MODE=true)
                |
                v  Idempotent check (reference + số tiền + trạng thái)
             [PAID] --> Gửi Email #2: Biên lai xác nhận thanh toán (template: payment_confirmed)
                |
                v
         Xuất bài luận bằng manh-phai-bazi (`--topic <plugin_topic_arg>`)
                |
                v
           [DELIVERED]
```

## 2. Chạy thử local

```bash
cp .env.example .env
# Điền biến PayOS / Email trong .env (không commit .env lên GitHub)
python3 server.py
```

- Trang khách hàng: `http://127.0.0.1:8787/`
- Trang quản trị: `http://127.0.0.1:8787/admin` (mật khẩu Demo: `admin-demo-local`)
- Email xem trước lưu tại `data/outbox/` và xem trực tiếp trong `/admin`.

## 3. Deploy lên Vercel & đăng ký Webhook PayOS

1. Đẩy mã nguồn lên GitHub (đảm bảo `.env` và `data/` nằm trong `.gitignore`).
2. Vào Vercel -> **Add New Project** -> Import repo `Tri-Menh-Do`.
3. Vercel tự đọc `vercel.json`:
   - `public/` được phục vụ trực tiếp qua CDN (`/` và `/admin`).
   - `/api/*` chạy qua `api/index.py` (Python serverless `BaseHTTPRequestHandler`).
4. Trong **Settings -> Environment Variables** trên Vercel, thêm:
   - `DEMO_MODE=false`
   - `ADMIN_TOKEN=<chuỗi_ngẫu_nhiên_dài>`
   - `TRANSFER_PREFIX=TMD`
   - `PAYMENT_PROVIDER=payos`
   - `PAYOS_CLIENT_ID`, `PAYOS_API_KEY`, `PAYOS_CHECKSUM_KEY`
   - `EMAIL_PROVIDER=resend` + `RESEND_API_KEY` + `EMAIL_FROM` (hoặc `smtp` + `SMTP_*`)
5. Vào `my.payos.vn` -> Kênh thanh toán -> cấu hình **Webhook URL**:
   - `https://<domain-vercel-cua-ban>/api/webhooks/payos`
   *(Hệ thống đã xử lý sẵn ping kiểm tra `orderCode: 123` của PayOS và trả HTTP 200 JSON.)*

> Lưu ý: Vercel serverless dùng `/tmp` tạm thời nên mỗi container có thể khởi tạo lại SQLite. Trước khi chạy traffic thật nhiều người cùng lúc, nên nối database bền vững (Postgres / Supabase / Upstash Redis) vào `backend/db.py`.

## 4. Cách mở rộng sản phẩm

- **Thêm gói / đổi giá / mở Định giờ sinh (1.000k):** chỉnh `config/products.json` (`"enabled": true`). Giao diện tự render card mới mà không sửa HTML.
- **Đổi số suất / hạn chót:** chỉnh `SLOTS_TOTAL` và `CAMPAIGN_DEADLINE_ISO` trong biến môi trường hoặc `config/site_config.json`.
- **Nối tự động với plugin `manh-phai-bazi`:** dùng `backend/bazi_bridge.py` (`resolve_topics_for_order` + `run_bazi_chart_from_pillars`).
