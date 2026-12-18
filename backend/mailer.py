"""Email adapter layer (outbox HTML preview / SMTP / Resend) with Apple-inspired B&W receipts."""

from __future__ import annotations

import base64
import html
import json
import re
import smtplib
import ssl
import urllib.error
import urllib.request
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from backend.db import Database
from backend.settings import Settings


def fmt_vnd(amount: int) -> str:
    return f"{int(amount):,}".replace(",", ".") + "đ"


def _fmt_dt(iso_str: str | None) -> str:
    if not iso_str:
        return "-"
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        from datetime import timedelta

        vn = dt.astimezone(timezone(timedelta(hours=7)))
        return vn.strftime("%H:%M · %d/%m/%Y (GMT+7)")
    except ValueError:
        return str(iso_str)


def _esc(val: Any) -> str:
    return html.escape(str(val if val is not None else "-"))


def _base_layout(brand_name: str, eyebrow: str, title: str, lead: str, body_html: str, footer_note: str) -> str:
    return f"""<!doctype html>
<html lang="vi">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>{_esc(title)}</title>
</head>
<body style="margin:0;padding:0;background:#FCFCFA;font-family:-apple-system,BlinkMacSystemFont,'Inter','Helvetica Neue',Arial,sans-serif;color:#141414;-webkit-font-smoothing:antialiased;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#FCFCFA;padding:36px 16px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:560px;background:#FFFFFF;border-radius:20px;overflow:hidden;border:1px solid #E6E4E0;">
          <tr>
            <td style="padding:32px 34px 22px 34px;border-bottom:1px solid #E6E4E0;">
              <div style="font-size:12px;font-weight:600;letter-spacing:0.06em;text-transform:uppercase;color:#706D67;margin-bottom:16px;">
                <span style="display:inline-block;width:7px;height:7px;border-radius:50%;background:#B3261E;margin-right:6px;vertical-align:middle;"></span>{_esc(brand_name)} · {_esc(eyebrow)}
              </div>
              <h1 style="margin:0 0 10px 0;font-family:Georgia,'Times New Roman',serif;font-size:28px;line-height:1.18;font-weight:500;letter-spacing:-0.02em;color:#0D0D0D;">
                {_esc(title)}
              </h1>
              <p style="margin:0;font-size:15px;line-height:1.58;color:#4E4C47;">
                {lead}
              </p>
            </td>
          </tr>
          <tr>
            <td style="padding:26px 34px 32px 34px;">
              {body_html}
            </td>
          </tr>
          <tr>
            <td style="padding:18px 34px 24px 34px;background:#F5F4F0;border-top:1px solid #E6E4E0;font-size:12px;line-height:1.55;color:#706D67;">
              {_esc(footer_note)}
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""


def _order_summary_table(order: dict[str, Any]) -> str:
    topic_label = order.get("topic_name") or "Trọn cả 4 chủ đề"
    if order.get("second_topic_name"):
        topic_label = f"{topic_label} + {order['second_topic_name']}"

    addons = order.get("addons") or []
    addon_rows = "".join(
        f"""
        <tr>
          <td style="padding:8px 0;font-size:13px;color:#4E4C47;">+ {_esc(a.get('name'))}</td>
          <td align="right" style="padding:8px 0;font-size:13px;color:#141414;font-variant-numeric:tabular-nums;">{_esc(fmt_vnd(a.get('price', 0)))}</td>
        </tr>"""
        for a in addons
    )
    discount_row = ""
    if int(order.get("discount_vnd", 0)) > 0:
        discount_row = f"""
        <tr>
          <td style="padding:8px 0;font-size:13px;color:#4E4C47;">Ưu đãi mã {_esc(order.get('promo_code') or '')}</td>
          <td align="right" style="padding:8px 0;font-size:13px;color:#141414;font-variant-numeric:tabular-nums;">-{_esc(fmt_vnd(order['discount_vnd']))}</td>
        </tr>"""

    unsure = " (Chưa chắc giờ sinh - sẽ xác minh trước)" if order.get("unsure_birth_time") else ""
    birth_time = order.get("birth_time") or "Chưa rõ"
    cal = "Âm lịch" if order.get("calendar_type") == "lunar" else "Dương lịch"

    extra_child = ""
    if order.get("child_birth_year"):
        extra_child = f"""
        <tr>
          <td style="padding:6px 0;font-size:13px;color:#706D67;width:40%;">Năm sinh của bé</td>
          <td style="padding:6px 0;font-size:13px;color:#141414;font-weight:500;">{_esc(order['child_birth_year'])}</td>
        </tr>"""

    return f"""
    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#F5F4F0;border:1px solid #E6E4E0;border-radius:14px;padding:18px 20px;margin:0 0 22px 0;">
      <tr>
        <td style="padding:6px 0;font-size:13px;color:#706D67;width:40%;">Mã đơn hàng</td>
        <td style="padding:6px 0;font-size:13px;color:#0D0D0D;font-weight:700;font-variant-numeric:tabular-nums;">{_esc(order['order_code'])}</td>
      </tr>
      <tr>
        <td style="padding:6px 0;font-size:13px;color:#706D67;">Gói đã chọn</td>
        <td style="padding:6px 0;font-size:13px;color:#141414;font-weight:600;">{_esc(order['product_name'])}</td>
      </tr>
      <tr>
        <td style="padding:6px 0;font-size:13px;color:#706D67;">Chủ đề</td>
        <td style="padding:6px 0;font-size:13px;color:#141414;">{_esc(topic_label)}</td>
      </tr>
      <tr>
        <td style="padding:6px 0;font-size:13px;color:#706D67;">Lá số đăng ký</td>
        <td style="padding:6px 0;font-size:13px;color:#141414;">{_esc(order['gender'])} · {_esc(order['birth_date'])} ({cal}) · {_esc(birth_time)}{_esc(unsure)}</td>
      </tr>
      <tr>
        <td style="padding:6px 0;font-size:13px;color:#706D67;">Nơi sinh</td>
        <td style="padding:6px 0;font-size:13px;color:#141414;">{_esc(order.get('birth_place') or 'Chưa ghi')}</td>
      </tr>
      {extra_child}
    </table>
    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="border-top:1px solid #E6E4E0;margin:0 0 22px 0;">
      <tr>
        <td style="padding:12px 0 8px 0;font-size:13px;color:#4E4C47;">{_esc(order['product_name'])}</td>
        <td align="right" style="padding:12px 0 8px 0;font-size:13px;color:#141414;font-variant-numeric:tabular-nums;">{_esc(fmt_vnd(order['subtotal_vnd'] - sum(int(a.get('price', 0)) for a in addons)))}</td>
      </tr>
      {addon_rows}
      {discount_row}
      <tr>
        <td style="padding:12px 0 0 0;border-top:1px solid #0D0D0D;font-size:15px;font-weight:700;color:#0D0D0D;">Tổng thanh toán</td>
        <td align="right" style="padding:12px 0 0 0;border-top:1px solid #0D0D0D;font-size:17px;font-weight:700;color:#0D0D0D;font-variant-numeric:tabular-nums;">{_esc(fmt_vnd(order['total_vnd']))}</td>
      </tr>
    </table>"""


def render_payment_confirmed_email(order: dict[str, Any], settings: Settings) -> tuple[str, str, str]:
    brand = settings.site_config.get("brand", {})
    campaign = settings.site_config.get("campaign", {})
    brand_name = brand.get("name", "Tri Mệnh Đồ")
    sla = campaign.get("delivery_sla", "24 - 72 giờ kể từ khi xác nhận thanh toán")
    voucher = campaign.get(
        "voucher_reward",
        "Gửi nhận xét ngắn sau khi đọc bài để nhận mã giảm 100.000đ khi nâng cấp lên trọn 4 chủ đề.",
    )
    lookup_url = f"{settings.public_base_url}/#lookup"

    subject = f"Xác nhận thanh toán thành công · {order['order_code']}"
    lead = (
        f"Chào <strong>{_esc(order['customer_name'])}</strong>, chúng tôi đã nhận được thanh toán của bạn "
        f"vào lúc <strong>{_esc(_fmt_dt(order.get('paid_at')))}</strong>. Suất Beta của bạn đã được khóa chính thức."
    )
    if order.get("rectification_info"):
        r = order["rectification_info"]
        lead += " Chúng tôi cũng đã nhận đủ các mốc quá khứ để đối chiếu chốt đúng giờ sinh trước khi xuất bài trọn 4 chủ đề."
        extra_rect = (
            f'<div style="border:1px solid #E6E4E0;border-radius:14px;padding:16px 20px;margin-bottom:20px;font-size:13px;line-height:1.6;color:#141414;">'
            f'<div style="font-size:11.5px;font-weight:600;letter-spacing:0.06em;text-transform:uppercase;color:#706D67;margin-bottom:8px;">Mốc đối chiếu dò lại giờ sinh đã gửi</div>'
            f'<div><strong>Hôn nhân:</strong> {_esc(r.get("marital_status"))}{" - " + _esc(r.get("marital_detail")) if r.get("marital_detail") else ""}</div>'
            f'<div><strong>Học vấn / Ngành:</strong> {_esc(r.get("education"))}</div>'
            f'<div><strong>Gia đình:</strong> {_esc(r.get("family_events"))}</div>'
            f'<div><strong>Biến cố chính:</strong> {_esc(r.get("major_events"))}</div>'
            f'</div>'
        )
    else:
        extra_rect = ""

    body = f"""
    {_order_summary_table(order)}
    {extra_rect}
    <div style="border:1px solid #E6E4E0;border-radius:14px;padding:18px 20px;margin-bottom:22px;">
      <div style="font-size:12px;font-weight:600;letter-spacing:0.06em;text-transform:uppercase;color:#706D67;margin-bottom:8px;">
        Các bước tiếp theo
      </div>
      <ol style="margin:0;padding-left:18px;font-size:14px;line-height:1.65;color:#141414;">
        <li>Hệ thống kiểm tra lại thông tin giờ sinh &amp; tiết khí (liên hệ trước nếu bạn đánh dấu chưa chắc giờ sinh).</li>
        <li>Lập cấu trúc Manh Phái thuần túy và người thật rà soát, biên tập từng lá số.</li>
        <li>Gửi bản đọc hoàn chỉnh về email <strong>{_esc(order['customer_email'])}</strong> trong <strong>{_esc(sla)}</strong>.</li>
      </ol>
    </div>
    <div style="background:#0D0D0D;color:#FCFCFA;border-radius:14px;padding:16px 20px;margin-bottom:24px;font-size:13px;line-height:1.55;">
      <strong style="display:block;margin-bottom:4px;">Ưu đãi nâng cấp</strong>
      {_esc(voucher)}
    </div>
    <a href="{_esc(lookup_url)}" style="display:inline-block;background:#0D0D0D;color:#FCFCFA;text-decoration:none;font-size:14px;font-weight:600;padding:12px 24px;border-radius:999px;">
      Tra cứu trạng thái đơn hàng
    </a>
    """
    html_body = _base_layout(
        brand_name,
        "Biên lai thanh toán",
        "Thanh toán đã được xác nhận.",
        lead,
        body,
        f"Bạn nhận email này vì đã đặt suất đợt mở đầu tại {brand_name}. Phản hồi trực tiếp email {settings.email_reply_to} nếu cần sửa thông tin giờ sinh.",
    )
    text_body = (
        f"{brand_name} - Xác nhận thanh toán thành công\n"
        f"Mã đơn: {order['order_code']}\n"
        f"Gói: {order['product_name']}\n"
        f"Số tiền: {fmt_vnd(order['total_vnd'])}\n"
        f"Thời gian thanh toán: {_fmt_dt(order.get('paid_at'))}\n"
        f"Thời gian giao bài: {sla}\n"
        f"Tra cứu: {lookup_url}\n"
    )
    return subject, html_body, text_body


def render_reservation_email(order: dict[str, Any], settings: Settings) -> tuple[str, str, str]:
    brand = settings.site_config.get("brand", {})
    brand_name = brand.get("name", "Tri Mệnh Đồ")
    payos_url = order.get("payos_checkout_url")
    payos_btn = (
        f'<div style="margin:0 0 20px 0;"><a href="{_esc(payos_url)}" style="display:inline-block;background:#0D0D0D;color:#FCFCFA;text-decoration:none;font-size:14px;font-weight:600;padding:12px 24px;border-radius:999px;">Mở trang thanh toán PayOS</a></div>'
        if payos_url
        else ""
    )
    bank_label = (
        f"PayOS VietQR (BIN {order['payos_bin']})"
        if order.get("payos_bin")
        else (settings.bank_name or settings.bank_code or "PayOS / Chưa cấu hình STK")
    )
    acc_label = order.get("payos_account_number") or settings.bank_account or "Xem trên trang PayOS"
    owner_label = order.get("payos_account_name") or settings.bank_owner or "TRI MENH DO"
    subject = f"Đã giữ suất tạm thời ({settings.reserve_minutes} phút) · {order['order_code']}"
    lead = (
        f"Chào <strong>{_esc(order['customer_name'])}</strong>, 1 suất đợt mở đầu đang được giữ tạm cho bạn đến "
        f"<strong>{_esc(_fmt_dt(order.get('reserved_until')))}</strong>."
    )
    if order.get("rectification_info"):
        r = order["rectification_info"]
        lead += " Chúng tôi cũng đã nhận đủ các mốc quá khứ để đối chiếu chốt đúng giờ sinh trước khi xuất bài trọn 4 chủ đề."
        extra_rect = (
            f'<div style="border:1px solid #E6E4E0;border-radius:14px;padding:16px 20px;margin-bottom:20px;font-size:13px;line-height:1.6;color:#141414;">'
            f'<div style="font-size:11.5px;font-weight:600;letter-spacing:0.06em;text-transform:uppercase;color:#706D67;margin-bottom:8px;">Mốc đối chiếu dò lại giờ sinh đã gửi</div>'
            f'<div><strong>Hôn nhân:</strong> {_esc(r.get("marital_status"))}{" - " + _esc(r.get("marital_detail")) if r.get("marital_detail") else ""}</div>'
            f'<div><strong>Học vấn / Ngành:</strong> {_esc(r.get("education"))}</div>'
            f'<div><strong>Gia đình:</strong> {_esc(r.get("family_events"))}</div>'
            f'<div><strong>Biến cố chính:</strong> {_esc(r.get("major_events"))}</div>'
            f'</div>'
        )
    else:
        extra_rect = ""

    body = f"""
    {_order_summary_table(order)}
    {extra_rect}
    {payos_btn}
    <div style="border:1px solid #0D0D0D;border-radius:14px;padding:18px 20px;margin-bottom:22px;">
      <div style="font-size:12px;font-weight:600;letter-spacing:0.06em;text-transform:uppercase;color:#706D67;margin-bottom:8px;">
        Thông tin chuyển khoản
      </div>
      <div style="font-size:14px;line-height:1.75;color:#141414;">
        <div>Ngân hàng: <strong>{_esc(bank_label)}</strong></div>
        <div>Số tài khoản: <strong>{_esc(acc_label)}</strong></div>
        <div>Chủ tài khoản: <strong>{_esc(owner_label)}</strong></div>
        <div>Số tiền: <strong>{_esc(fmt_vnd(order['total_vnd']))}</strong></div>
        <div>Nội dung bắt buộc: <strong style="background:#F5F4F0;padding:2px 8px;border-radius:6px;">{_esc(order['transfer_code'])}</strong></div>
      </div>
    </div>
    <p style="margin:0;font-size:13px;line-height:1.6;color:#706D67;">
      Sau khi thanh toán thành công, hệ thống sẽ gửi thêm một email xác nhận biên lai chính thức về địa chỉ này.
    </p>
    """
    html_body = _base_layout(
        brand_name,
        "Giữ chỗ đơn hàng",
        "Suất của bạn đang chờ thanh toán.",
        lead,
        body,
        f"Nếu quá {settings.reserve_minutes} phút chưa nhận được thanh toán, suất sẽ tự động nhả lại cho người tiếp theo.",
    )
    text_body = (
        f"{brand_name} - Giữ chỗ tạm thời\n"
        f"Mã đơn: {order['order_code']}\n"
        f"Số tiền: {fmt_vnd(order['total_vnd'])}\n"
        f"Nội dung CK: {order['transfer_code']}\n"
        f"Giữ đến: {_fmt_dt(order.get('reserved_until'))}\n"
    )
    return subject, html_body, text_body


def render_waitlist_email(entry: dict[str, Any], settings: Settings) -> tuple[str, str, str]:
    brand_name = settings.site_config.get("brand", {}).get("name", "Tri Mệnh Đồ")
    subject = f"Đã ghi nhận danh sách chờ ưu tiên · {brand_name}"
    lead = (
        f"Chào <strong>{_esc(entry.get('name') or 'bạn')}</strong>, email của bạn đã nằm trong danh sách ưu tiên "
        f"cho mục <strong>{_esc(entry.get('interest'))}</strong>."
    )
    body = """
    <p style="margin:0;font-size:14px;line-height:1.65;color:#141414;">
      Ngay khi có suất trống hoặc đợt mở bán tiếp theo (bao gồm gói Dò lại giờ sinh + Trọn 4 chủ đề),
      chúng tôi sẽ gửi thông báo sớm cho bạn trước khi công bố rộng rãi.
    </p>
    """
    html_body = _base_layout(
        brand_name,
        "Danh sách chờ",
        "Bạn đã vào danh sách ưu tiên.",
        lead,
        body,
        f"Nếu không muốn nhận email khi mở đợt mới, bạn chỉ cần phản hồi email {settings.email_reply_to}.",
    )
    text_body = f"{brand_name}: Đã ghi nhận bạn vào danh sách chờ ({entry.get('interest')})."
    return subject, html_body, text_body


def build_report_topic_label(order: dict[str, Any]) -> str:
    topic = (order.get("topic_name") or "").strip()
    second = (order.get("second_topic_name") or "").strip()
    if topic and second:
        return f"{topic} & {second}"
    if topic:
        return topic
    return (order.get("product_name") or "Trọn cả 4 chủ đề").strip()


def _header_safe(val: str) -> str:
    return re.sub(r"[\r\n]+", " ", str(val or "")).strip()


def render_report_delivery_email(
    order: dict[str, Any],
    settings: Settings,
    *,
    filename: str,
) -> tuple[str, str, str]:
    brand = settings.site_config.get("brand", {})
    campaign = settings.site_config.get("campaign", {})
    brand_name = brand.get("name", "Tri Mệnh Đồ")
    lookup_url = f"{settings.public_base_url}/#lookup"

    customer_name = _header_safe(order.get("customer_name") or "Bạn")
    topic_label = _header_safe(build_report_topic_label(order))
    subject = f"{customer_name} - Báo cáo {topic_label}"

    lead = (
        f"Chào <strong>{_esc(customer_name)}</strong>, bản đọc riêng của bạn đã hoàn tất và được "
        f"đính kèm trực tiếp trong email này (tệp PDF)."
    )

    upgrade_block = ""
    if order.get("product_id") == "beta_single":
        voucher = campaign.get(
            "voucher_reward",
            "Gửi nhận xét ngắn sau khi đọc bài để nhận mã giảm 100.000đ khi nâng cấp lên trọn 4 chủ đề.",
        )
        upgrade_block = f"""
    <div style="background:#0D0D0D;color:#FCFCFA;border-radius:14px;padding:15px 18px;margin-bottom:22px;font-size:13px;line-height:1.55;">
      <strong style="display:block;margin-bottom:3px;">Ưu đãi nâng cấp</strong>
      {_esc(voucher)}
    </div>"""

    body = f"""
    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#F5F4F0;border:1px solid #E6E4E0;border-radius:14px;padding:16px 20px;margin:0 0 20px 0;">
      <tr>
        <td style="padding:6px 0;font-size:13px;color:#706D67;width:38%;">Mã đơn hàng</td>
        <td style="padding:6px 0;font-size:13px;color:#0D0D0D;font-weight:700;font-variant-numeric:tabular-nums;">{_esc(order['order_code'])}</td>
      </tr>
      <tr>
        <td style="padding:6px 0;font-size:13px;color:#706D67;">Tên đơn hàng</td>
        <td style="padding:6px 0;font-size:13px;color:#141414;font-weight:600;">{_esc(order['product_name'])}</td>
      </tr>
      <tr>
        <td style="padding:6px 0;font-size:13px;color:#706D67;">Chủ đề</td>
        <td style="padding:6px 0;font-size:13px;color:#141414;">{_esc(topic_label)}</td>
      </tr>
      <tr>
        <td style="padding:6px 0;font-size:13px;color:#706D67;">Tệp đính kèm</td>
        <td style="padding:6px 0;font-size:13px;color:#141414;font-weight:500;">{_esc(filename)}</td>
      </tr>
    </table>
    <p style="margin:0 0 20px 0;font-size:14.5px;line-height:1.65;color:#141414;">
      Bạn mở hoặc tải tệp PDF đính kèm để lưu giữ và đọc thuận tiện. Nếu có điểm nào cần hỏi thêm hoặc muốn chia sẻ cảm nhận sau khi đọc, bạn chỉ cần phản hồi trực tiếp email này.
    </p>
    {upgrade_block}
    <a href="{_esc(lookup_url)}" style="display:inline-block;background:#0D0D0D;color:#FCFCFA;text-decoration:none;font-size:13.5px;font-weight:600;padding:11px 22px;border-radius:999px;">
      Tra cứu đơn hàng
    </a>
    """
    html_body = _base_layout(
        brand_name,
        "Trả kết quả báo cáo",
        "Báo cáo của bạn đã sẵn sàng.",
        lead,
        body,
        f"Cảm ơn bạn đã tin tưởng {brand_name}. Thông tin ngày giờ sinh của bạn được giữ kín tuyệt đối. Liên hệ {settings.email_reply_to} nếu bạn cần hỗ trợ thêm.",
    )
    text_body = (
        f"Chào {customer_name},\n\n"
        f"Báo cáo của bạn đã hoàn tất và được đính kèm trong email này ({filename}).\n"
        f"Mã đơn: {order['order_code']}\n"
        f"Tên đơn hàng: {order['product_name']}\n"
        f"Chủ đề: {topic_label}\n\n"
        f"Nếu cần trao đổi thêm, bạn chỉ cần phản hồi trực tiếp email này.\n"
        f"Trân trọng,\n{brand_name}\n"
    )
    return subject, html_body, text_body


class Mailer:
    def __init__(self, settings: Settings, db: Database):
        self.settings = settings
        self.db = db

    def send(
        self,
        *,
        to_email: str,
        subject: str,
        html_body: str,
        text_body: str,
        template: str,
        order_code: str | None = None,
        attachments: list[tuple[str, bytes, str]] | None = None,
    ) -> dict[str, Any]:
        provider = self.settings.email_provider
        preview_file: str | None = None

        # Always store preview copy when in outbox mode or demo mode for easy inspection
        if provider == "outbox" or self.settings.demo_mode:
            preview_file = self._save_outbox_copy(
                to_email=to_email,
                subject=subject,
                html_body=html_body,
                text_body=text_body,
                template=template,
                order_code=order_code,
                attachments=attachments,
            )

        try:
            if provider == "outbox":
                status = "SENT"
                error = None
            elif provider == "smtp":
                self._send_smtp(to_email, subject, html_body, text_body, attachments=attachments)
                status = "SENT"
                error = None
            elif provider == "resend":
                self._send_resend(to_email, subject, html_body, text_body, attachments=attachments)
                status = "SENT"
                error = None
            else:
                raise ValueError(f"EMAIL_PROVIDER không hợp lệ: {provider}")
        except Exception as exc:
            status = "FAILED"
            error = str(exc)

        log_id = self.db.log_email(
            order_code=order_code,
            recipient=to_email,
            template=template,
            subject=subject,
            provider=provider,
            status=status,
            error_message=error,
            preview_file=preview_file,
        )
        return {
            "ok": status == "SENT",
            "log_id": log_id,
            "provider": provider,
            "status": status,
            "preview_file": preview_file,
            "error": error,
        }

    def _save_outbox_copy(
        self,
        *,
        to_email: str,
        subject: str,
        html_body: str,
        text_body: str,
        template: str,
        order_code: str | None,
        attachments: list[tuple[str, bytes, str]] | None = None,
    ) -> str:
        self.settings.outbox_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        safe_code = (order_code or "general").replace("/", "_")
        filename = f"{ts}_{safe_code}_{template}.html"
        target = self.settings.outbox_dir / filename
        target.write_text(html_body, encoding="utf-8")

        meta_path = self.settings.outbox_dir / f"{filename}.json"
        meta_path.write_text(
            json.dumps(
                {
                    "to": to_email,
                    "subject": subject,
                    "template": template,
                    "order_code": order_code,
                    "text": text_body,
                    "attachments": [
                        {"filename": fn, "mime": mime, "size_bytes": len(blob)}
                        for fn, blob, mime in (attachments or [])
                    ],
                    "created_at": datetime.now(timezone.utc).isoformat(),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        return filename

    def _send_smtp(
        self,
        to_email: str,
        subject: str,
        html_body: str,
        text_body: str,
        *,
        attachments: list[tuple[str, bytes, str]] | None = None,
    ) -> None:
        if not (self.settings.smtp_host and self.settings.smtp_user and self.settings.smtp_password):
            raise RuntimeError("Thiếu cấu hình SMTP_HOST / SMTP_USER / SMTP_PASSWORD")

        msg = EmailMessage()
        msg["Subject"] = _header_safe(subject)
        msg["From"] = self.settings.email_from
        msg["To"] = to_email
        msg["Reply-To"] = self.settings.email_reply_to
        msg.set_content(text_body)
        msg.add_alternative(html_body, subtype="html")
        for fn, blob, mime in (attachments or []):
            maintype, subtype = mime.split("/", 1) if "/" in mime else ("application", "octet-stream")
            msg.add_attachment(blob, maintype=maintype, subtype=subtype, filename=fn)

        cafile = "/etc/ssl/cert.pem" if Path("/etc/ssl/cert.pem").is_file() else None
        ctx = ssl.create_default_context(cafile=cafile) if cafile else ssl.create_default_context()
        if self.settings.smtp_use_ssl:
            with smtplib.SMTP_SSL(self.settings.smtp_host, self.settings.smtp_port, context=ctx, timeout=15) as server:
                server.login(self.settings.smtp_user, self.settings.smtp_password)
                server.send_message(msg)
        else:
            with smtplib.SMTP(self.settings.smtp_host, self.settings.smtp_port, timeout=15) as server:
                server.starttls(context=ctx)
                server.login(self.settings.smtp_user, self.settings.smtp_password)
                server.send_message(msg)

    def _send_resend(
        self,
        to_email: str,
        subject: str,
        html_body: str,
        text_body: str,
        *,
        attachments: list[tuple[str, bytes, str]] | None = None,
    ) -> None:
        if not self.settings.resend_api_key:
            raise RuntimeError("Thiếu RESEND_API_KEY")
        payload_dict: dict[str, Any] = {
            "from": self.settings.email_from,
            "to": [to_email],
            "reply_to": self.settings.email_reply_to,
            "subject": _header_safe(subject),
            "html": html_body,
            "text": text_body,
        }
        if attachments:
            payload_dict["attachments"] = [
                {"filename": fn, "content": base64.b64encode(blob).decode("ascii")}
                for fn, blob, _ in attachments
            ]
        body = json.dumps(payload_dict).encode("utf-8")
        req = urllib.request.Request(
            "https://api.resend.com/emails",
            data=body,
            headers={
                "Authorization": f"Bearer {self.settings.resend_api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                if resp.status >= 300:
                    raise RuntimeError(f"Resend HTTP {resp.status}: {resp.read().decode('utf-8', 'replace')}")
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"Resend HTTP {exc.code}: {exc.read().decode('utf-8', 'replace')}") from exc

    def _send_admin_order_notice(self, order: dict[str, Any], *, label: str, template: str) -> None:
        if not self.settings.admin_notify_email:
            return
        brand_name = self.settings.site_config.get("brand", {}).get("name", "Tri Mệnh Đồ")
        subject = f"[{label}] {order['order_code']} · {fmt_vnd(order['total_vnd'])}"
        extra = (
            f'<div style="background:#F5F4F0;border:1px solid #E6E4E0;border-radius:10px;padding:14px 16px;margin-bottom:18px;font-size:13px;line-height:1.65;color:#141414;">'
            f'<div><strong>Khách hàng:</strong> {_esc(order["customer_name"])}</div>'
            f'<div><strong>Email:</strong> {_esc(order["customer_email"])}</div>'
            f'<div><strong>SĐT / Zalo:</strong> {_esc(order.get("customer_phone") or "Không để lại")}</div>'
            f'<div><strong>Câu hỏi chính:</strong> {_esc(order.get("main_question") or "Không ghi")}</div>'
            f'<div><strong>Nguồn:</strong> {_esc(order.get("referral_source") or "Không ghi")}</div>'
            f'</div>'
        )
        rect_html = ""
        rect_txt = ""
        if order.get("rectification_info"):
            r = order["rectification_info"]
            rect_html = (
                f'<div style="border:1px solid #0D0D0D;border-radius:10px;padding:14px 16px;margin-bottom:18px;font-size:13px;line-height:1.65;color:#141414;">'
                f'<div style="font-size:11px;font-weight:600;letter-spacing:0.06em;text-transform:uppercase;color:#706D67;margin-bottom:6px;">Mốc đối chiếu dò lại giờ sinh</div>'
                f'<div><strong>Hôn nhân:</strong> {_esc(r.get("marital_status"))}{" - " + _esc(r.get("marital_detail")) if r.get("marital_detail") else ""}</div>'
                f'<div><strong>Ngành học / Bằng cấp:</strong> {_esc(r.get("education"))}</div>'
                f'<div><strong>Gia đình / Con cái:</strong> {_esc(r.get("family_events"))}</div>'
                f'<div><strong>Các năm biến cố lớn:</strong> {_esc(r.get("major_events"))}</div>'
                f'<div><strong>Ngoại hình / Tính cách:</strong> {_esc(r.get("traits_note") or "Không ghi")}</div>'
                f'</div>'
            )
            rect_txt = (
                f"--- DU LIEU TIM GIO SINH ---\n"
                f"Hon nhan: {r.get('marital_status')} {r.get('marital_detail') or ''}\n"
                f"Hoc van: {r.get('education')}\n"
                f"Gia dinh: {r.get('family_events')}\n"
                f"Bien co: {r.get('major_events')}\n"
                f"Dac diem: {r.get('traits_note') or '-'}\n"
            )
        html_body = _base_layout(
            brand_name,
            "Thông báo quản trị",
            label,
            f"Hệ thống vừa ghi nhận đơn <strong>{_esc(order['order_code'])}</strong> từ <strong>{_esc(order['customer_name'])}</strong>.",
            extra + rect_html + _order_summary_table(order),
            "Email thông báo nội bộ tự động từ hệ thống Tri Mệnh Đồ.",
        )
        text_body = (
            f"[{label}] {order['order_code']}\n"
            f"Khách: {order['customer_name']} | Email: {order['customer_email']} | SĐT: {order.get('customer_phone') or '-'}\n"
            f"Gói: {order['product_name']} | Số tiền: {fmt_vnd(order['total_vnd'])}\n"
            f"Ngày giờ sinh: {order['gender']} {order['birth_date']} ({order['calendar_type']}) {order.get('birth_time') or '-'}\n"
            f"Câu hỏi: {order.get('main_question') or '-'}\n"
            f"{rect_txt}"
        )
        self.send(
            to_email=self.settings.admin_notify_email,
            subject=subject,
            html_body=html_body,
            text_body=text_body,
            template=template,
            order_code=order["order_code"],
        )

    def send_reservation_email(self, order: dict[str, Any]) -> dict[str, Any]:
        subject, html_body, text_body = render_reservation_email(order, self.settings)
        res = self.send(
            to_email=order["customer_email"],
            subject=subject,
            html_body=html_body,
            text_body=text_body,
            template="reservation",
            order_code=order["order_code"],
        )
        if res["ok"]:
            self.db.mark_email_sent_on_order(order["order_code"], "reservation_email_sent_at")
        self._send_admin_order_notice(order, label="Đơn mới giữ chỗ", template="admin_notify_reserved")
        return res

    def send_payment_confirmed_email(self, order: dict[str, Any], *, force: bool = False) -> dict[str, Any]:
        if order.get("confirmation_email_sent_at") and not force:
            return {"ok": True, "skipped": True, "reason": "already_sent"}

        subject, html_body, text_body = render_payment_confirmed_email(order, self.settings)
        res = self.send(
            to_email=order["customer_email"],
            subject=subject,
            html_body=html_body,
            text_body=text_body,
            template="payment_confirmed",
            order_code=order["order_code"],
        )
        if res["ok"]:
            self.db.mark_email_sent_on_order(order["order_code"], "confirmation_email_sent_at")

        if res["ok"] and not force:
            self._send_admin_order_notice(order, label="Đơn mới ĐÃ THANH TOÁN", template="admin_notify_paid")
        return res

    def send_report_delivery_email(
        self,
        order: dict[str, Any],
        *,
        pdf_bytes: bytes,
        filename: str,
    ) -> dict[str, Any]:
        subject, html_body, text_body = render_report_delivery_email(
            order,
            self.settings,
            filename=filename,
        )
        return self.send(
            to_email=order["customer_email"],
            subject=subject,
            html_body=html_body,
            text_body=text_body,
            template="report_delivery",
            order_code=order["order_code"],
            attachments=[(filename, pdf_bytes, "application/pdf")],
        )

    def send_waitlist_email(self, entry: dict[str, Any]) -> dict[str, Any]:
        subject, html_body, text_body = render_waitlist_email(entry, self.settings)
        res = self.send(
            to_email=entry["email"],
            subject=subject,
            html_body=html_body,
            text_body=text_body,
            template="waitlist",
            order_code=None,
        )
        if self.settings.admin_notify_email:
            brand_name = self.settings.site_config.get("brand", {}).get("name", "Tri Mệnh Đồ")
            admin_html = _base_layout(
                brand_name,
                "Danh sách chờ mới",
                "Có khách mới đăng ký chờ.",
                f"<strong>{_esc(entry.get('name') or 'Ẩn danh')}</strong> ({_esc(entry['email'])}) vừa đăng ký quan tâm mục <strong>{_esc(entry.get('interest'))}</strong>.",
                f'<p style="margin:0;font-size:14px;color:#141414;">SĐT / Zalo: <strong>{_esc(entry.get("phone") or "Không để lại")}</strong></p>',
                "Email thông báo nội bộ tự động từ hệ thống Tri Mệnh Đồ.",
            )
            self.send(
                to_email=self.settings.admin_notify_email,
                subject=f"[Waitlist mới] {entry['email']} · {entry.get('interest')}",
                html_body=admin_html,
                text_body=f"Waitlist mới: {entry.get('name') or '-'} | {entry['email']} | {entry.get('phone') or '-'} | {entry.get('interest')}",
                template="admin_notify_waitlist",
                order_code=None,
            )
        return res
