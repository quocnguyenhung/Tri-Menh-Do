// Admin Mini-Console JS

const STATUS_LABEL = {
  PENDING_PAYMENT: 'Chờ CK',
  AWAITING_CONFIRMATION: 'Đang đối soát',
  PAID: 'Đã thanh toán',
  DELIVERED: 'Đã giao',
  EXPIRED: 'Hết hạn',
  CANCELLED: 'Đã hủy',
};

const $ = (id) => document.getElementById(id);

function esc(value) {
  return String(value ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

function fmtVnd(amount) {
  return `${Number(amount || 0).toLocaleString('vi-VN')}đ`;
}

let toastTimer = null;
function showToast(msg) {
  const el = $('toast');
  el.textContent = msg;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, 2800);
}

function getToken() {
  return sessionStorage.getItem('mpb_admin_token') || '';
}

function setToken(tok) {
  if (tok) sessionStorage.setItem('mpb_admin_token', tok);
  else sessionStorage.removeItem('mpb_admin_token');
}

async function adminFetch(url, options = {}) {
  const tok = getToken();
  const resp = await fetch(url, {
    ...options,
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${tok}`,
      ...(options.headers || {}),
    },
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok || data.ok === false) {
    const fallback = resp.status === 413
      ? 'Tệp PDF gửi lên quá lớn (tối đa 3 MB). Vui lòng nén nhẹ PDF rồi thử lại.'
      : `HTTP ${resp.status}`;
    const err = new Error(data?.error?.message || fallback);
    err.status = resp.status;
    throw err;
  }
  return data;
}

function badgeClass(status) {
  if (status === 'PAID') return 'badge badge-paid';
  if (status === 'DELIVERED') return 'badge badge-delivered';
  if (status === 'AWAITING_CONFIRMATION') return 'badge badge-awaiting';
  return 'badge';
}

const MAX_PDF_BYTES = 3 * 1024 * 1024;
let ordersByCode = new Map();
let activeReportOrder = null;
let selectedPdfFile = null;

function buildReportSubject(o) {
  const topic = o.topic_name
    ? (o.second_topic_name ? `${o.topic_name} & ${o.second_topic_name}` : o.topic_name)
    : (o.product_name || 'Trọn cả 4 chủ đề');
  return `${o.customer_name || 'Bạn'} - Báo cáo ${topic}`;
}

function fmtSize(bytes) {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

function renderOverview(data) {
  const s = data.stats;
  const storagePill = data.storage_backend === 'upstash_redis'
    ? '<span class="env-pill">Lưu trữ: <strong>Upstash Redis (bền vững)</strong></span>'
    : (data.ephemeral_storage
      ? '<span class="env-pill">Lưu trữ: <strong>/tmp (tạm trên Vercel - nên gắn Upstash Redis)</strong></span>'
      : '<span class="env-pill">Lưu trữ: <strong>SQLite (bền vững local)</strong></span>');
  $('env-strip').innerHTML = `
    <span class="env-pill">Demo Mode: <strong>${data.demo_mode ? 'Bật' : 'Tắt (Prod)'}</strong></span>
    <span class="env-pill">Email: <strong>${esc(data.email_provider)}</strong></span>
    <span class="env-pill">Thanh toán: <strong>${esc(data.payment_provider)}</strong></span>
    <span class="env-pill">PayOS: <strong>${data.payos_configured ? 'Đã cấu hình' : 'Chưa cấu hình'}</strong></span>
    ${storagePill}
  `;

  $('kpi-grid').innerHTML = `
    <div class="kpi-card is-dark"><span>Suất còn lại / Tổng</span><strong>${s.slots_remaining} / ${s.slots_total}</strong></div>
    <div class="kpi-card"><span>Đã thanh toán (doanh thu)</span><strong>${esc(fmtVnd(s.revenue_paid_vnd))}</strong></div>
    <div class="kpi-card"><span>Đang giữ / Đối soát</span><strong>${s.slots_reserved_pending + s.slots_awaiting_confirmation}</strong></div>
    <div class="kpi-card"><span>Email đã gửi · Chưa chắc giờ</span><strong>${s.emails_sent} · ${s.unsure_time_count}</strong></div>
  `;

  const orders = data.orders || [];
  ordersByCode = new Map(orders.map((o) => [o.order_code, o]));
  if (orders.length === 0) {
    $('orders-tbody').innerHTML = '<tr><td colspan="7" class="muted">Chưa có đơn hàng nào.</td></tr>';
  } else {
    $('orders-tbody').innerHTML = orders
      .map((o) => {
        const canConfirm = o.status === 'PENDING_PAYMENT' || o.status === 'AWAITING_CONFIRMATION';
        const canOverride = o.status === 'EXPIRED';
        const canSendReport = o.status === 'PAID' || o.status === 'DELIVERED';
        const canDeliver = o.status === 'PAID';
        const canCancel = o.status === 'PENDING_PAYMENT' || o.status === 'AWAITING_CONFIRMATION';
        const topic = o.topic_name
          ? `${o.topic_name}${o.second_topic_name ? ` + ${o.second_topic_name}` : ''}`
          : 'Trọn cả 4 chủ đề';
        const unsureTag = o.unsure_birth_time ? ' · <strong>Chưa chắc giờ</strong>' : '';
        const childTag = o.child_birth_year ? `<span class="cell-sub">Năm sinh bé: ${esc(o.child_birth_year)}</span>` : '';
        const rectTag = o.rectification_info
          ? `<span class="cell-sub"><strong>Mốc dò giờ:</strong> ${esc(o.rectification_info.marital_status)} | ${esc(o.rectification_info.education)} | ${esc(o.rectification_info.family_events)} | ${esc(o.rectification_info.major_events)}</span>`
          : '';
        return `
          <tr>
            <td>
              <strong>${esc(o.order_code)}</strong>
              <span class="cell-sub">CK: <code>${esc(o.transfer_code)}</code></span>
            </td>
            <td>
              <strong>${esc(o.customer_name)}</strong>
              <span class="cell-sub">${esc(o.customer_email)}${o.customer_phone ? ` · ${esc(o.customer_phone)}` : ''}</span>
              <span class="cell-sub">${esc(o.gender)} · ${esc(o.birth_date)} (${o.calendar_type === 'lunar' ? 'Âm' : 'Dương'}) · ${esc(o.birth_time || '-')}${unsureTag}</span>
              ${childTag}
              ${rectTag}
            </td>
            <td>
              <strong>${esc(o.product_name)}</strong>
              <span class="cell-sub">${esc(topic)}</span>
              <span class="cell-sub">plugin: <code>--topic ${esc(o.plugin_topic_arg)}</code></span>
            </td>
            <td><strong>${esc(fmtVnd(o.total_vnd))}</strong></td>
            <td><span class="${badgeClass(o.status)}">${esc(STATUS_LABEL[o.status] || o.status)}</span></td>
            <td>
              <span class="cell-sub">Giữ chỗ: ${o.reservation_email_sent_at ? 'Đã gửi' : '-'}</span>
              <span class="cell-sub">Xác nhận: ${o.confirmation_email_sent_at ? '<strong>Đã gửi</strong>' : '-'}</span>
              <span class="cell-sub">Báo cáo: ${o.delivered_at ? '<strong>Đã giao</strong>' : '-'}</span>
            </td>
            <td>
              <div class="actions-cell">
                ${canConfirm ? `<button class="btn btn-primary btn-sm" data-confirm="${esc(o.order_code)}">Xác nhận đã thu</button>` : ''}
                ${canSendReport ? `<button class="btn ${o.status === 'PAID' ? 'btn-primary' : 'btn-outline'} btn-sm" data-send-report="${esc(o.order_code)}">${o.status === 'PAID' ? 'Gửi báo cáo PDF' : 'Gửi lại PDF'}</button>` : ''}
                ${canOverride ? `<button class="btn btn-outline btn-sm" data-confirm-exp="${esc(o.order_code)}">Duyệt quá hạn</button>` : ''}
                ${canDeliver ? `<button class="btn btn-outline btn-sm" data-deliver="${esc(o.order_code)}">Đánh dấu đã giao</button>` : ''}
                <button class="btn btn-outline btn-sm" data-resend="${esc(o.order_code)}">Gửi lại biên lai</button>
                ${canCancel ? `<button class="btn btn-outline btn-sm" data-cancel="${esc(o.order_code)}">Hủy đơn</button>` : ''}
              </div>
            </td>
          </tr>`;
      })
      .join('');
  }

  const logs = data.email_logs || [];
  $('email-logs-list').innerHTML = logs.length
    ? logs
        .map(
          (l) => `
          <div class="list-row">
            <div>
              <strong>${esc(l.subject)}</strong>
              <small>${esc(l.recipient)} · ${esc(l.provider)} · ${esc(l.status)}${l.error_message ? ` (${esc(l.error_message)})` : ''}</small>
            </div>
            ${l.preview_file ? `<button class="btn btn-outline btn-sm" data-preview="${esc(l.preview_file)}" data-subject="${esc(l.subject)}">Xem</button>` : ''}
          </div>`
        )
        .join('')
    : '<p class="muted">Chưa có email nào được ghi nhận.</p>';

  const wl = data.waitlist || [];
  $('waitlist-list').innerHTML = wl.length
    ? wl
        .map(
          (w) => `
          <div class="list-row">
            <div>
              <strong>${esc(w.email)}${w.name ? ` · ${esc(w.name)}` : ''}</strong>
              <small>${esc(w.interest)}${w.phone ? ` · ${esc(w.phone)}` : ''}</small>
            </div>
          </div>`
        )
        .join('')
    : '<p class="muted">Danh sách chờ hiện đang trống.</p>';
}

async function loadOverview() {
  const status = $('status-filter').value;
  try {
    const data = await adminFetch(`/api/admin/overview?status=${encodeURIComponent(status)}`);
    $('login-view').hidden = true;
    $('dash-view').hidden = false;
    $('btn-export-csv').hidden = false;
    $('btn-logout').hidden = false;
    renderOverview(data);
  } catch (err) {
    if (err.status === 401) {
      setToken('');
      $('login-view').hidden = false;
      $('dash-view').hidden = true;
      $('btn-export-csv').hidden = true;
      $('btn-logout').hidden = true;
      $('login-err').textContent = 'ADMIN_TOKEN không chính xác.';
      $('login-err').hidden = false;
    } else {
      showToast(err.message);
    }
  }
}

async function openPreview(filename, subject) {
  const tok = getToken();
  const resp = await fetch(`/api/admin/outbox?file=${encodeURIComponent(filename)}`, {
    headers: { Authorization: `Bearer ${tok}` },
  });
  if (!resp.ok) {
    showToast('Không tải được bản xem trước email.');
    return;
  }
  const htmlText = await resp.text();
  $('preview-title').textContent = subject || 'Xem trước Email';
  $('preview-iframe').srcdoc = htmlText;
  $('preview-modal').hidden = false;
}

$('login-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  $('login-err').hidden = true;
  setToken($('token-input').value.trim());
  await loadOverview();
});

$('btn-logout').addEventListener('click', () => {
  setToken('');
  location.reload();
});

$('btn-refresh').addEventListener('click', loadOverview);
$('status-filter').addEventListener('change', loadOverview);

$('btn-export-csv').addEventListener('click', async () => {
  const resp = await fetch('/api/admin/export.csv', {
    headers: { Authorization: `Bearer ${getToken()}` },
  });
  if (!resp.ok) {
    showToast('Xuất CSV thất bại.');
    return;
  }
  const blob = await resp.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = 'manh-phai-preorder-orders.csv';
  a.click();
  URL.revokeObjectURL(url);
});

function resetReportModal() {
  activeReportOrder = null;
  selectedPdfFile = null;
  $('rep-pdf-input').value = '';
  $('rep-dropzone').classList.remove('has-file', 'is-drag');
  $('rep-file-label').textContent = 'Chọn tệp PDF báo cáo (tối đa 3 MB)';
  $('rep-file-hint').textContent = 'Bấm để chọn file hoặc kéo thả tệp .pdf vào đây';
  $('rep-err').hidden = true;
  $('rep-submit').disabled = true;
  $('rep-submit').textContent = 'Gửi báo cáo & chốt Đã giao';
  $('report-modal').hidden = true;
}

function openReportModal(orderCode) {
  const o = ordersByCode.get(orderCode);
  if (!o) return;
  resetReportModal();
  activeReportOrder = o;
  $('rep-recipient').textContent = `${o.customer_name} (${o.customer_email})`;
  $('rep-order').textContent = `${o.order_code} · ${o.product_name}`;
  $('rep-subject').textContent = buildReportSubject(o);
  $('report-modal').hidden = false;
}

function setSelectedPdf(file) {
  const errEl = $('rep-err');
  errEl.hidden = true;
  if (!file) return;
  const isPdf = file.type === 'application/pdf' || file.name.toLowerCase().endsWith('.pdf');
  if (!isPdf) {
    selectedPdfFile = null;
    $('rep-submit').disabled = true;
    errEl.textContent = 'Chỉ chấp nhận tệp định dạng .pdf.';
    errEl.hidden = false;
    return;
  }
  if (file.size > MAX_PDF_BYTES) {
    selectedPdfFile = null;
    $('rep-submit').disabled = true;
    errEl.textContent = `Tệp ${fmtSize(file.size)} vượt quá giới hạn 3 MB của Vercel. Vui lòng nén nhẹ PDF rồi tải lại.`;
    errEl.hidden = false;
    return;
  }
  selectedPdfFile = file;
  $('rep-dropzone').classList.add('has-file');
  $('rep-file-label').textContent = file.name;
  $('rep-file-hint').textContent = `${fmtSize(file.size)} · Sẵn sàng gửi tới ${activeReportOrder?.customer_email || ''}`;
  $('rep-submit').disabled = false;
}

$('report-close').addEventListener('click', resetReportModal);
$('report-cancel').addEventListener('click', resetReportModal);
$('report-modal').addEventListener('click', (e) => {
  if (e.target === $('report-modal')) resetReportModal();
});
$('rep-pdf-input').addEventListener('change', (e) => {
  setSelectedPdf(e.target.files?.[0] || null);
});
const dropzone = $('rep-dropzone');
['dragenter', 'dragover'].forEach((ev) => {
  dropzone.addEventListener(ev, (e) => {
    e.preventDefault();
    dropzone.classList.add('is-drag');
  });
});
['dragleave', 'drop'].forEach((ev) => {
  dropzone.addEventListener(ev, (e) => {
    e.preventDefault();
    dropzone.classList.remove('is-drag');
  });
});
dropzone.addEventListener('drop', (e) => {
  setSelectedPdf(e.dataTransfer?.files?.[0] || null);
});

$('report-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  if (!activeReportOrder || !selectedPdfFile) return;
  const errEl = $('rep-err');
  const submitBtn = $('rep-submit');
  errEl.hidden = true;
  submitBtn.disabled = true;
  submitBtn.textContent = 'Đang gửi email...';
  try {
    const dataUrl = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result || ''));
      reader.onerror = () => reject(new Error('Không đọc được tệp PDF.'));
      reader.readAsDataURL(selectedPdfFile);
    });
    const code = activeReportOrder.order_code;
    const recipient = activeReportOrder.customer_email;
    await adminFetch(`/api/admin/orders/${encodeURIComponent(code)}/send-report`, {
      method: 'POST',
      body: JSON.stringify({
        filename: selectedPdfFile.name,
        pdf_base64: dataUrl,
      }),
    });
    resetReportModal();
    showToast(`Đã gửi báo cáo PDF tới ${recipient} và chuyển Đã giao.`);
    await loadOverview();
  } catch (err) {
    errEl.textContent = err.message;
    errEl.hidden = false;
    submitBtn.disabled = false;
    submitBtn.textContent = 'Gửi báo cáo & chốt Đã giao';
  }
});

$('preview-close').addEventListener('click', () => {
  $('preview-modal').hidden = true;
  $('preview-iframe').srcdoc = '';
});

document.addEventListener('click', async (e) => {
  const confirmBtn = e.target.closest('[data-confirm]');
  if (confirmBtn) {
    const code = confirmBtn.dataset.confirm;
    confirmBtn.disabled = true;
    try {
      await adminFetch(`/api/admin/orders/${encodeURIComponent(code)}/confirm`, { method: 'POST', body: JSON.stringify({}) });
      showToast(`Đã xác nhận thanh toán & gửi email cho ${code}.`);
      await loadOverview();
    } catch (err) {
      showToast(err.message);
      confirmBtn.disabled = false;
    }
    return;
  }
  const expBtn = e.target.closest('[data-confirm-exp]');
  if (expBtn) {
    const code = expBtn.dataset.confirmExp;
    try {
      await adminFetch(`/api/admin/orders/${encodeURIComponent(code)}/confirm`, {
        method: 'POST',
        body: JSON.stringify({ allow_expired_override: true }),
      });
      showToast(`Đã duyệt quá hạn & gửi email cho ${code}.`);
      await loadOverview();
    } catch (err) {
      showToast(err.message);
    }
    return;
  }
  const deliverBtn = e.target.closest('[data-deliver]');
  if (deliverBtn) {
    const code = deliverBtn.dataset.deliver;
    try {
      await adminFetch(`/api/admin/orders/${encodeURIComponent(code)}/deliver`, { method: 'POST', body: JSON.stringify({}) });
      showToast(`Đã đánh dấu đã giao: ${code}.`);
      await loadOverview();
    } catch (err) {
      showToast(err.message);
    }
    return;
  }
  const resendBtn = e.target.closest('[data-resend]');
  if (resendBtn) {
    const code = resendBtn.dataset.resend;
    try {
      await adminFetch(`/api/admin/orders/${encodeURIComponent(code)}/resend-email`, { method: 'POST', body: JSON.stringify({}) });
      showToast(`Đã gửi lại email cho ${code}.`);
      await loadOverview();
    } catch (err) {
      showToast(err.message);
    }
    return;
  }
  const cancelBtn = e.target.closest('[data-cancel]');
  if (cancelBtn) {
    const code = cancelBtn.dataset.cancel;
    try {
      await adminFetch(`/api/admin/orders/${encodeURIComponent(code)}/cancel`, { method: 'POST', body: JSON.stringify({}) });
      showToast(`Đã hủy đơn ${code} và nhả lại suất.`);
      await loadOverview();
    } catch (err) {
      showToast(err.message);
    }
    return;
  }
  const sendReportBtn = e.target.closest('[data-send-report]');
  if (sendReportBtn) {
    openReportModal(sendReportBtn.dataset.sendReport);
    return;
  }
  const previewBtn = e.target.closest('[data-preview]');
  if (previewBtn) {
    await openPreview(previewBtn.dataset.preview, previewBtn.dataset.subject);
  }
});

if (getToken()) {
  loadOverview();
}
