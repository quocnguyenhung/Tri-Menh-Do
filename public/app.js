// Tri Mệnh Đồ - Single-page Pre-order App (PayOS + Zero dependencies + API-driven)

const STATUS_LABEL = {
  PENDING_PAYMENT: 'Chờ thanh toán',
  AWAITING_CONFIRMATION: 'Đang đối soát chuyển khoản',
  PAID: 'Đã thanh toán',
  DELIVERED: 'Đã giao bài luận',
  EXPIRED: 'Hết hạn giữ chỗ',
  CANCELLED: 'Đã hủy',
};

const state = {
  config: null,
  serverOffsetMs: 0,
  countdownTimer: null,
  holdTimer: null,
  pollTimer: null,
  selectedProductId: 'beta_single',
  selectedTopicId: 'tai-quan',
  selectedAddons: new Set(),
  secondTopicId: 'hon-nhan',
  childBirthYear: '',
  gender: 'Nam',
  calendarType: 'solar',
  promo: null,
  activeOrder: null,
  campaignEnded: false,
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

let toastTimeout = null;
function showToast(msg) {
  const el = $('toast');
  el.textContent = msg;
  el.hidden = false;
  clearTimeout(toastTimeout);
  toastTimeout = setTimeout(() => { el.hidden = true; }, 2800);
}

async function apiFetch(url, options = {}) {
  const resp = await fetch(url, {
    headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
    ...options,
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok || data.ok === false) {
    const msg = data?.error?.message || `Lỗi yêu cầu (HTTP ${resp.status})`;
    const err = new Error(msg);
    err.code = data?.error?.code;
    err.status = resp.status;
    throw err;
  }
  return data;
}

function serverNowMs() {
  return Date.now() + state.serverOffsetMs;
}

function renderBrandAndHero() {
  const cfg = state.config;
  const brand = cfg.brand || {};
  const camp = cfg.campaign || {};
  $('nav-brand-name').textContent = brand.name || 'Tri Mệnh Đồ';
  $('footer-brand').textContent = brand.name || 'Tri Mệnh Đồ';
  $('footer-note').textContent = brand.footer_note || '';
  if (brand.support_email) {
    const mail = $('footer-email');
    mail.textContent = brand.support_email;
    mail.href = `mailto:${brand.support_email}`;
  }
  $('hero-badge').textContent = `${camp.badge || 'Đợt Beta'} · ${camp.slots_total} suất`;
  if (camp.subtitle) $('hero-subtitle').textContent = camp.subtitle;
  $('nav-demo-pill').hidden = !cfg.demo_mode;
}

function renderStats(stats) {
  if (!stats) return;
  const total = Number(stats.slots_total || 11);
  const paid = Number(stats.slots_paid || 0);
  const hold = Number(stats.slots_awaiting_confirmation || 0) + Number(stats.slots_reserved_pending || 0);
  const remaining = Number(stats.slots_remaining ?? Math.max(0, total - paid - hold));

  $('slot-headline').textContent = remaining > 0
    ? `Còn ${remaining} / ${total} suất Beta`
    : `Đã hết ${total} / ${total} suất Beta`;

  const metaParts = [];
  if (paid > 0) metaParts.push(`${paid} đã thanh toán`);
  if (hold > 0) metaParts.push(`${hold} đang giữ chỗ`);
  if (remaining > 0) metaParts.push(`${remaining} sẵn sàng đặt ngay`);
  $('slot-meta').textContent = metaParts.join(' · ') || 'Cập nhật trực tiếp từ hệ thống';

  const dotsWrap = $('slot-dots');
  dotsWrap.style.gridTemplateColumns = `repeat(${Math.min(total, 11)}, minmax(0, 1fr))`;
  dotsWrap.innerHTML = '';
  for (let i = 0; i < total; i += 1) {
    const div = document.createElement('div');
    div.className = 'slot-pill';
    if (i < paid) div.classList.add('is-paid');
    else if (i < paid + hold) div.classList.add('is-hold');
    dotsWrap.appendChild(div);
  }

  const soldOut = remaining <= 0 || state.campaignEnded;
  const heroBtn = $('hero-primary-cta');
  if (state.campaignEnded) {
    heroBtn.textContent = 'Hết hạn - Vào danh sách chờ';
    heroBtn.onclick = () => document.getElementById('waitlist').scrollIntoView({ behavior: 'smooth' });
  } else if (soldOut) {
    heroBtn.textContent = 'Hết 11 suất - Đăng ký chờ';
    heroBtn.onclick = () => document.getElementById('waitlist').scrollIntoView({ behavior: 'smooth' });
  } else {
    heroBtn.textContent = 'Mở bản đồ tương lai - 100.000đ';
    heroBtn.onclick = () => openCheckout('beta_single');
  }
}

function startCountdown() {
  clearInterval(state.countdownTimer);
  const deadlineMs = Date.parse(state.config.campaign.deadline_iso);

  const tick = () => {
    const diff = deadlineMs - serverNowMs();
    if (Number.isNaN(diff) || diff <= 0) {
      state.campaignEnded = true;
      $('cd-days').textContent = '00';
      $('cd-hours').textContent = '00';
      $('cd-minutes').textContent = '00';
      $('cd-seconds').textContent = '00';
      $('countdown-label').textContent = 'Đợt Pre-order này đã kết thúc';
      renderStats(state.config.stats);
      clearInterval(state.countdownTimer);
      return;
    }
    const sec = Math.floor(diff / 1000);
    const days = Math.floor(sec / 86400);
    const hours = Math.floor((sec % 86400) / 3600);
    const mins = Math.floor((sec % 3600) / 60);
    const s = sec % 60;
    $('cd-days').textContent = String(days).padStart(2, '0');
    $('cd-hours').textContent = String(hours).padStart(2, '0');
    $('cd-minutes').textContent = String(mins).padStart(2, '0');
    $('cd-seconds').textContent = String(s).padStart(2, '0');
  };
  tick();
  state.countdownTimer = setInterval(tick, 1000);
}

function renderProducts() {
  const products = state.config.products || [];
  const primary = products.filter((p) => p.kind === 'primary' && p.enabled);
  const upcoming = products.filter((p) => !p.enabled || p.kind === 'upcoming');

  $('primary-products').innerHTML = primary
    .map((p) => {
      const dark = Boolean(p.dark_card);
      const btnCls = dark ? 'btn btn-invert btn-lg' : 'btn btn-primary btn-lg';
      const oldPrice = p.original_price && p.original_price > p.price
        ? `<span class="price-old">${esc(fmtVnd(p.original_price))}</span>`
        : '';
      const feats = (p.features || []).map((f) => `<li>${esc(f)}</li>`).join('');
      return `
        <article class="price-card ${dark ? 'is-dark' : ''}">
          <div>
            <div class="price-card-top">
              <span class="card-eyebrow">${esc(p.eyebrow || '')}</span>
              ${p.badge ? `<span class="badge-mono">${esc(p.badge)}</span>` : ''}
            </div>
            <h3>${esc(p.name)}</h3>
            <p class="price-tagline">${esc(p.tagline || '')}</p>
            <div class="price-amount-row">
              <span class="price-now">${esc(fmtVnd(p.price))}</span>
              ${oldPrice}
            </div>
            <ul class="feature-list">${feats}</ul>
          </div>
          <button class="${btnCls}" type="button" data-open-checkout="${esc(p.id)}">${esc(p.cta_label || 'Chọn gói')}</button>
        </article>`;
    })
    .join('');

  $('upcoming-products').innerHTML = upcoming
    .map(
      (p) => `
      <div class="upcoming-bar">
        <div class="upcoming-copy">
          <span class="card-eyebrow">${esc(p.eyebrow || 'Sắp mở')}</span>
          <h3>${esc(p.name)}</h3>
          <p>${esc(p.tagline || '')}</p>
        </div>
        <div class="upcoming-meta">
          <span class="upcoming-price">${esc(fmtVnd(p.price))}</span>
          <button class="btn btn-outline" type="button" data-waitlist-interest="${esc(`${p.name} (${fmtVnd(p.price)})`)}">
            ${esc(p.cta_label || 'Đăng ký chờ')}
          </button>
        </div>
      </div>`
    )
    .join('');

  // Topics strip
  const topics = state.config.topics || [];
  $('topics-grid').innerHTML = topics
    .map(
      (t) => `
      <button type="button" class="topic-tile" data-pick-topic="${esc(t.id)}">
        <span class="topic-tag">${esc(t.tag || '')}</span>
        <strong>${esc(t.name)}</strong>
        <p>${esc(t.subtitle || '')}</p>
      </button>`
    )
    .join('');
}

function renderFaqs() {
  const faqs = state.config.faqs || [];
  $('faq-list').innerHTML = faqs
    .map(
      (item, idx) => `
      <div class="faq-item" data-faq="${idx}">
        <button class="faq-trigger" type="button" aria-expanded="false">
          <span>${esc(item.q)}</span>
          <span class="faq-plus" aria-hidden="true">+</span>
        </button>
        <div class="faq-panel"><p>${esc(item.a)}</p></div>
      </div>`
    )
    .join('');

  document.querySelectorAll('.faq-trigger').forEach((btn) => {
    btn.addEventListener('click', () => {
      const item = btn.closest('.faq-item');
      const panel = item.querySelector('.faq-panel');
      const open = item.classList.toggle('is-open');
      btn.setAttribute('aria-expanded', open ? 'true' : 'false');
      panel.style.maxHeight = open ? `${panel.scrollHeight + 16}px` : '0px';
    });
  });
}

// ---------- Checkout Modal ----------
function setStep(stepNum) {
  $('step-1').hidden = stepNum !== 1;
  $('step-2').hidden = stepNum !== 2;
  $('step-3').hidden = stepNum !== 3;
  const labels = {
    1: 'Bước 1 / 3 · Cấu hình gói',
    2: 'Bước 2 / 3 · Thông tin lá số & Email',
    3: 'Bước 3 / 3 · Thanh toán & Xác nhận',
  };
  $('checkout-step-label').textContent = labels[stepNum];
  $('step-progress-fill').style.width = `${(stepNum / 3) * 100}%`;
}

function computeClientTotal() {
  const product = (state.config.products || []).find((p) => p.id === state.selectedProductId);
  let subtotal = product ? Number(product.price) : 0;
  for (const aid of state.selectedAddons) {
    const addon = (state.config.addons || []).find((a) => a.id === aid);
    if (!addon) continue;
    if (addon.applies_to && !addon.applies_to.includes(state.selectedProductId)) continue;
    subtotal += Number(addon.price);
  }
  let discount = 0;
  if (state.promo) {
    discount = state.promo.type === 'percent'
      ? Math.round(subtotal * (Number(state.promo.value) / 100))
      : Number(state.promo.value);
    discount = Math.min(subtotal, Math.max(0, discount));
  }
  return { subtotal, discount, total: Math.max(0, subtotal - discount) };
}

function renderCheckoutConfig() {
  const primary = (state.config.products || []).filter((p) => p.kind === 'primary' && p.enabled);
  $('co-product-options').innerHTML = primary
    .map(
      (p) => `
      <button type="button" class="choice-card ${p.id === state.selectedProductId ? 'is-selected' : ''}" data-co-product="${esc(p.id)}">
        <strong>${esc(p.name)}</strong>
        <span>${esc(fmtVnd(p.price))}${p.original_price > p.price ? ` · gốc ${esc(fmtVnd(p.original_price))}` : ''}</span>
      </button>`
    )
    .join('');

  const curProd = primary.find((p) => p.id === state.selectedProductId) || primary[0];
  $('co-topic-section').hidden = !curProd?.requires_topic;

  const topics = state.config.topics || [];
  $('co-topic-options').innerHTML = topics
    .map(
      (t) => `
      <button type="button" class="topic-radio ${t.id === state.selectedTopicId ? 'is-selected' : ''}" data-co-topic="${esc(t.id)}">
        <strong>${esc(t.name)}</strong>
        <small>${esc(t.tag || '')}</small>
      </button>`
    )
    .join('');

  const addons = (state.config.addons || []).filter(
    (a) => !a.applies_to || a.applies_to.includes(state.selectedProductId)
  );
  $('co-addons-section').hidden = addons.length === 0;
  $('co-addon-options').innerHTML = addons
    .map((a) => {
      const checked = state.selectedAddons.has(a.id);
      let extra = '';
      if (checked && a.requires_field === 'child_birth_year') {
        extra = `<div class="addon-extra"><input type="text" id="addon-child-year" inputmode="numeric" maxlength="4" placeholder="${esc(a.field_label || 'Năm sinh bé')}" value="${esc(state.childBirthYear)}" /></div>`;
      } else if (checked && a.requires_field === 'second_topic') {
        const opts = topics
          .filter((t) => t.id !== state.selectedTopicId)
          .map((t) => `<option value="${esc(t.id)}" ${t.id === state.secondTopicId ? 'selected' : ''}>${esc(t.name)}</option>`)
          .join('');
        extra = `<div class="addon-extra"><select id="addon-second-topic">${opts}</select></div>`;
      }
      return `
        <div class="addon-item ${checked ? 'is-selected' : ''}">
          <label class="addon-head">
            <input type="checkbox" data-co-addon="${esc(a.id)}" ${checked ? 'checked' : ''} />
            <div class="addon-meta">
              <strong>${esc(a.name)}</strong>
              <span>${esc(a.description || '')}</span>
            </div>
            <span class="addon-price">+${esc(fmtVnd(a.price))}</span>
          </label>
          ${extra}
        </div>`;
    })
    .join('');

  // Bind dynamic handlers inside checkout step 1
  document.querySelectorAll('[data-co-product]').forEach((el) => {
    el.addEventListener('click', () => {
      state.selectedProductId = el.dataset.coProduct;
      if (state.selectedProductId !== 'beta_single') {
        state.selectedAddons.delete('addon_second_topic');
      }
      renderCheckoutConfig();
    });
  });

  document.querySelectorAll('[data-co-topic]').forEach((el) => {
    el.addEventListener('click', () => {
      state.selectedTopicId = el.dataset.coTopic;
      if (state.secondTopicId === state.selectedTopicId) {
        const alt = topics.find((t) => t.id !== state.selectedTopicId);
        if (alt) state.secondTopicId = alt.id;
      }
      renderCheckoutConfig();
    });
  });

  document.querySelectorAll('[data-co-addon]').forEach((el) => {
    el.addEventListener('change', () => {
      if (el.checked) state.selectedAddons.add(el.dataset.coAddon);
      else state.selectedAddons.delete(el.dataset.coAddon);
      renderCheckoutConfig();
    });
  });

  const childInput = $('addon-child-year');
  if (childInput) {
    childInput.addEventListener('input', () => { state.childBirthYear = childInput.value.trim(); });
  }
  const secondSel = $('addon-second-topic');
  if (secondSel) {
    secondSel.addEventListener('change', () => { state.secondTopicId = secondSel.value; });
  }

  const { total, discount } = computeClientTotal();
  $('co-total-display').textContent = discount > 0
    ? `${fmtVnd(total)} (đã giảm ${fmtVnd(discount)})`
    : fmtVnd(total);
}

function openCheckout(productId = 'beta_single', topicId = null) {
  if (state.campaignEnded || state.config?.stats?.sold_out) {
    document.getElementById('waitlist').scrollIntoView({ behavior: 'smooth' });
    showToast('Hiện đã hết suất khả dụng - vui lòng đăng ký danh sách chờ.');
    return;
  }
  state.selectedProductId = productId;
  if (topicId) state.selectedTopicId = topicId;
  $('co-step2-error').hidden = true;
  renderCheckoutConfig();
  setStep(1);
  showModal();
}

function openOrderPayment(order) {
  state.activeOrder = order;
  showModal();
  setStep(3);
  renderPaymentStep(order);
}

function showModal() {
  const modal = $('checkout-modal');
  modal.hidden = false;
  modal.setAttribute('aria-hidden', 'false');
  document.body.style.overflow = 'hidden';
}

function closeModal() {
  const modal = $('checkout-modal');
  modal.hidden = true;
  modal.setAttribute('aria-hidden', 'true');
  document.body.style.overflow = '';
  clearInterval(state.holdTimer);
  clearInterval(state.pollTimer);
}

function renderPaymentStep(order) {
  const isPaid = order.status === 'PAID' || order.status === 'DELIVERED';
  $('pay-pending-view').hidden = isPaid;
  $('pay-success-view').hidden = !isPaid;

  if (isPaid) {
    clearInterval(state.holdTimer);
    clearInterval(state.pollTimer);
    $('success-copy').innerHTML = order.confirmation_email_sent
      ? `Biên lai thanh toán đã được gửi về <strong>${esc(order.customer_email)}</strong>. Bài luận hoàn chỉnh sẽ gửi lại đúng email này trong 24 - 72 giờ.`
      : `Thanh toán đã ghi nhận cho đơn <strong>${esc(order.order_code)}</strong>. Email xác nhận đang được xử lý tới ${esc(order.customer_email)}.`;
    $('success-summary').innerHTML = `
      <div class="lookup-result-row"><span>Mã đơn</span><strong>${esc(order.order_code)}</strong></div>
      <div class="lookup-result-row"><span>Gói</span><strong>${esc(order.product_name)}</strong></div>
      <div class="lookup-result-row"><span>Chủ đề</span><strong>${esc(order.topic_name || 'Toàn bộ 4 chủ đề + Bonus')}</strong></div>
      <div class="lookup-result-row"><span>Số tiền</span><strong>${esc(fmtVnd(order.total_vnd))}</strong></div>
      <div class="lookup-result-row"><span>Trạng thái</span><strong>${esc(STATUS_LABEL[order.status] || order.status)}</strong></div>
    `;
    $('success-admin-link').hidden = !state.config?.demo_mode;
    return;
  }

  const pay = order.payment || {};
  $('pay-order-code').textContent = order.order_code;
  $('pay-bank-name').textContent = pay.bank_name || 'Chưa cấu hình';
  $('pay-bank-account').textContent = pay.bank_account || '-';
  $('pay-bank-owner').textContent = pay.bank_owner || '-';
  $('pay-amount').textContent = fmtVnd(order.total_vnd);
  $('pay-transfer-code').textContent = pay.transfer_content || order.transfer_code;
  $('pay-email-hint').textContent = order.customer_email;

  const payosBtn = $('btn-open-payos');
  const syncBtn = $('btn-sync-payos');
  const manualBtn = $('btn-confirm-transfer');
  if (pay.payos_active && pay.checkout_url) {
    payosBtn.href = pay.checkout_url;
    payosBtn.hidden = false;
    syncBtn.hidden = false;
    manualBtn.hidden = true;
  } else {
    payosBtn.hidden = true;
    syncBtn.hidden = true;
    manualBtn.hidden = false;
  }

  const qrBox = $('qr-box');
  if (pay.bank_configured && pay.qr_url) {
    qrBox.innerHTML = `<img src="${esc(pay.qr_url)}" alt="Mã VietQR chuyển khoản ${esc(order.transfer_code)}" />`;
    const img = qrBox.querySelector('img');
    img.addEventListener('error', () => {
      qrBox.innerHTML = `<div class="qr-placeholder"><strong>Không tải được ảnh VietQR</strong><small>Vui lòng chuyển khoản thủ công theo số tài khoản, số tiền và nội dung bên cạnh.</small></div>`;
    });
  } else {
    qrBox.innerHTML = `
      <div class="qr-placeholder">
        <svg viewBox="0 0 64 64" width="64" height="64" aria-hidden="true">
          <rect x="6" y="6" width="20" height="20" rx="3" fill="none" stroke="#000" stroke-width="3"/>
          <rect x="12" y="12" width="8" height="8" rx="1" fill="#000"/>
          <rect x="38" y="6" width="20" height="20" rx="3" fill="none" stroke="#000" stroke-width="3"/>
          <rect x="44" y="12" width="8" height="8" rx="1" fill="#000"/>
          <rect x="6" y="38" width="20" height="20" rx="3" fill="none" stroke="#000" stroke-width="3"/>
          <rect x="12" y="44" width="8" height="8" rx="1" fill="#000"/>
          <rect x="38" y="38" width="7" height="7" fill="#000"/>
          <rect x="51" y="38" width="7" height="7" fill="#000"/>
          <rect x="38" y="51" width="7" height="7" fill="#000"/>
          <rect x="51" y="51" width="7" height="7" fill="#000"/>
        </svg>
        <strong>Khung VietQR (Chế độ Demo)</strong>
        <small>Điền BANK_CODE, BANK_ACCOUNT &amp; BANK_OWNER trong .env để sinh mã QR thật tự động.</small>
      </div>`;
  }

  const canSim = Boolean(pay.can_simulate_demo);
  $('btn-simulate-pay').hidden = !canSim;
  $('pay-demo-hint').hidden = !canSim;

  if (order.status === 'AWAITING_CONFIRMATION') {
    $('pay-status-line').innerHTML = `Đã ghi nhận bạn báo chuyển khoản. Hệ thống sẽ đối soát và gửi email xác nhận về <strong>${esc(order.customer_email)}</strong>.`;
    $('btn-confirm-transfer').disabled = true;
    $('btn-confirm-transfer').textContent = 'Đang chờ đối soát…';
  } else if (order.status === 'EXPIRED') {
    $('pay-status-line').textContent = 'Thời gian giữ chỗ 15 phút đã hết hạn. Vui lòng tạo lại đơn mới.';
    $('btn-confirm-transfer').disabled = true;
    $('btn-confirm-transfer').textContent = 'Đã hết hạn giữ chỗ';
  } else {
    $('pay-status-line').innerHTML = `Đang chờ xác nhận thanh toán… ${order.reservation_email_sent ? 'Email giữ chỗ đã gửi tới' : 'Vui lòng kiểm tra'} <strong>${esc(order.customer_email)}</strong>.`;
    $('btn-confirm-transfer').disabled = false;
    $('btn-confirm-transfer').textContent = 'Tôi đã chuyển khoản';
  }

  // Hold countdown
  clearInterval(state.holdTimer);
  const untilMs = order.reserved_until ? Date.parse(order.reserved_until) : 0;
  const tickHold = () => {
    if (!untilMs || order.status === 'AWAITING_CONFIRMATION') {
      $('hold-timer').textContent = order.status === 'AWAITING_CONFIRMATION' ? 'Đang đối soát' : '--:--';
      return;
    }
    const diff = untilMs - serverNowMs();
    if (diff <= 0) {
      $('hold-timer').textContent = '00:00';
      clearInterval(state.holdTimer);
      return;
    }
    const sec = Math.floor(diff / 1000);
    $('hold-timer').textContent = `${String(Math.floor(sec / 60)).padStart(2, '0')}:${String(sec % 60).padStart(2, '0')}`;
  };
  tickHold();
  state.holdTimer = setInterval(tickHold, 1000);

  // Poll order status every 4s
  clearInterval(state.pollTimer);
  state.pollTimer = setInterval(async () => {
    try {
      const res = await apiFetch(`/api/orders/${encodeURIComponent(order.order_code)}?email=${encodeURIComponent(order.customer_email)}`);
      if (res.order && res.order.status !== state.activeOrder?.status) {
        state.activeOrder = res.order;
        renderPaymentStep(res.order);
        refreshStats();
      }
    } catch {
      // Ignore transient poll errors
    }
  }, 4000);
}

async function refreshStats() {
  try {
    const cfg = await apiFetch('/api/config');
    state.config = cfg;
    state.serverOffsetMs = Date.parse(cfg.server_time_iso) - Date.now();
    renderStats(cfg.stats);
  } catch {
    // quiet
  }
}

function bindEvents() {
  // Open checkout buttons (delegated)
  document.addEventListener('click', (e) => {
    const openBtn = e.target.closest('[data-open-checkout]');
    if (openBtn) {
      openCheckout(openBtn.dataset.openCheckout);
      return;
    }
    const topicTile = e.target.closest('[data-pick-topic]');
    if (topicTile) {
      openCheckout('beta_single', topicTile.dataset.pickTopic);
      return;
    }
    const wlBtn = e.target.closest('[data-waitlist-interest]');
    if (wlBtn) {
      const sel = $('wl-interest');
      const val = wlBtn.dataset.waitlistInterest;
      if (!Array.from(sel.options).some((opt) => opt.value === val)) {
        const opt = document.createElement('option');
        opt.value = val;
        opt.textContent = val;
        sel.appendChild(opt);
      }
      sel.value = val;
      document.getElementById('waitlist').scrollIntoView({ behavior: 'smooth' });
      $('wl-email').focus();
      return;
    }
    const copyBtn = e.target.closest('[data-copy-target], [data-copy-raw]');
    if (copyBtn) {
      let text = '';
      if (copyBtn.dataset.copyTarget) text = $(copyBtn.dataset.copyTarget).textContent.trim();
      else if (copyBtn.dataset.copyRaw === 'amount' && state.activeOrder) text = String(state.activeOrder.total_vnd);
      if (text) {
        navigator.clipboard?.writeText(text).then(
          () => showToast(`Đã sao chép: ${text}`),
          () => showToast(`Nội dung: ${text}`)
        );
      }
    }
  });

  $('checkout-close').addEventListener('click', closeModal);
  $('btn-done-close').addEventListener('click', () => { closeModal(); refreshStats(); });
  $('checkout-modal').addEventListener('click', (e) => {
    if (e.target === $('checkout-modal')) closeModal();
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !$('checkout-modal').hidden) closeModal();
  });

  $('co-to-step-2').addEventListener('click', () => {
    if (state.selectedAddons.has('addon_fifth_pillar') && !/^(19|20)\d{2}$/.test(state.childBirthYear)) {
      showToast('Vui lòng nhập năm sinh của bé hợp lệ (ví dụ: 2021).');
      return;
    }
    setStep(2);
  });
  $('co-back-step-1').addEventListener('click', () => setStep(1));

  // Promo check
  $('co-promo-apply').addEventListener('click', async () => {
    const code = $('co-promo-input').value.trim().toUpperCase();
    const fb = $('co-promo-feedback');
    if (!code) {
      state.promo = null;
      fb.hidden = true;
      renderCheckoutConfig();
      return;
    }
    try {
      const res = await apiFetch('/api/promo/check', {
        method: 'POST',
        body: JSON.stringify({ code }),
      });
      state.promo = res.promo;
      fb.textContent = `Đã áp dụng mã ${res.promo.code}: ${res.promo.label || ''}`;
      fb.classList.remove('is-error');
      fb.hidden = false;
    } catch (err) {
      state.promo = null;
      fb.textContent = err.message;
      fb.classList.add('is-error');
      fb.hidden = false;
    }
    renderCheckoutConfig();
  });

  // Segmented controls
  document.querySelectorAll('[data-gender]').forEach((btn) => {
    btn.addEventListener('click', () => {
      state.gender = btn.dataset.gender;
      document.querySelectorAll('[data-gender]').forEach((b) => b.classList.toggle('is-active', b === btn));
    });
  });
  document.querySelectorAll('[data-calendar]').forEach((btn) => {
    btn.addEventListener('click', () => {
      state.calendarType = btn.dataset.calendar;
      document.querySelectorAll('[data-calendar]').forEach((b) => b.classList.toggle('is-active', b === btn));
    });
  });
  $('co-unsure-time').addEventListener('change', (e) => {
    $('co-unsure-note').hidden = !e.target.checked;
  });

  // Submit order
  $('step-2').addEventListener('submit', async (e) => {
    e.preventDefault();
    const errBox = $('co-step2-error');
    errBox.hidden = true;
    const submitBtn = $('co-submit-order');
    submitBtn.disabled = true;
    submitBtn.textContent = 'Đang khóa suất…';

    try {
      const payload = {
        product_id: state.selectedProductId,
        topic_id: state.selectedTopicId,
        addon_ids: Array.from(state.selectedAddons),
        second_topic_id: state.selectedAddons.has('addon_second_topic') ? state.secondTopicId : null,
        child_birth_year: state.selectedAddons.has('addon_fifth_pillar') ? state.childBirthYear : null,
        promo_code: state.promo?.code || '',
        customer_name: $('co-name').value.trim(),
        customer_email: $('co-email').value.trim(),
        customer_phone: $('co-phone').value.trim(),
        gender: state.gender,
        calendar_type: state.calendarType,
        birth_date: $('co-birth-date').value,
        birth_time: $('co-birth-time').value,
        birth_place: $('co-birth-place').value.trim(),
        unsure_birth_time: $('co-unsure-time').checked,
        main_question: $('co-question').value.trim(),
        referral_source: $('co-referral').value.trim(),
        consent: $('co-consent').checked,
      };
      const res = await apiFetch('/api/orders', { method: 'POST', body: JSON.stringify(payload) });
      state.config.stats = res.stats;
      renderStats(res.stats);
      openOrderPayment(res.order);
      if (res.payos_warning) {
        $('pay-status-line').textContent = `Chưa tạo được mã PayOS: ${res.payos_warning}`;
        showToast('Chưa tạo được mã PayOS, xem chi tiết trong khung thanh toán.');
      } else {
        showToast('Đã giữ chỗ 15 phút và gửi hướng dẫn về email.');
      }
    } catch (err) {
      errBox.textContent = err.message;
      errBox.hidden = false;
    } finally {
      submitBtn.disabled = false;
      submitBtn.textContent = 'Giữ suất & tạo mã VietQR';
    }
  });

  // Sync PayOS status button
  $('btn-sync-payos').addEventListener('click', async () => {
    if (!state.activeOrder) return;
    const btn = $('btn-sync-payos');
    btn.disabled = true;
    btn.textContent = 'Đang kiểm tra…';
    try {
      const res = await apiFetch(`/api/orders/${encodeURIComponent(state.activeOrder.order_code)}/sync-payos`, {
        method: 'POST',
        body: JSON.stringify({ email: state.activeOrder.customer_email }),
      });
      state.activeOrder = res.order;
      if (res.stats) renderStats(res.stats);
      renderPaymentStep(res.order);
      if (res.order.status === 'PAID' || res.order.status === 'DELIVERED') {
        showToast('PayOS đã xác nhận thanh toán & gửi email biên lai.');
      } else {
        showToast(`Trạng thái PayOS hiện tại: ${res.payos_status || 'PENDING'}.`);
      }
    } catch (err) {
      showToast(err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = 'Kiểm tra thanh toán ngay';
    }
  });

  // I have transferred
  $('btn-confirm-transfer').addEventListener('click', async () => {
    if (!state.activeOrder) return;
    try {
      const res = await apiFetch(`/api/orders/${encodeURIComponent(state.activeOrder.order_code)}/confirm-transfer`, {
        method: 'POST',
        body: JSON.stringify({ email: state.activeOrder.customer_email }),
      });
      state.activeOrder = res.order;
      renderStats(res.stats);
      renderPaymentStep(res.order);
      showToast('Đã báo chuyển khoản thành công.');
    } catch (err) {
      showToast(err.message);
    }
  });

  // Demo simulate payment
  $('btn-simulate-pay').addEventListener('click', async () => {
    if (!state.activeOrder) return;
    const btn = $('btn-simulate-pay');
    btn.disabled = true;
    try {
      const res = await apiFetch(`/api/orders/${encodeURIComponent(state.activeOrder.order_code)}/simulate-pay`, {
        method: 'POST',
        body: JSON.stringify({ email: state.activeOrder.customer_email }),
      });
      state.activeOrder = res.order;
      renderStats(res.stats);
      renderPaymentStep(res.order);
      showToast('Đã mô phỏng thanh toán & gửi email xác nhận.');
    } catch (err) {
      showToast(err.message);
    } finally {
      btn.disabled = false;
    }
  });

  // Lookup
  $('lookup-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const box = $('lookup-result');
    box.hidden = false;
    box.innerHTML = 'Đang tra cứu…';
    try {
      const code = $('lookup-code').value.trim().toUpperCase();
      const email = $('lookup-email').value.trim();
      const res = await apiFetch(`/api/orders/lookup?code=${encodeURIComponent(code)}&email=${encodeURIComponent(email)}`);
      const o = res.order;
      const canReopen = o.status === 'PENDING_PAYMENT' || o.status === 'AWAITING_CONFIRMATION';
      box.innerHTML = `
        <div class="lookup-result-row"><span>Mã đơn</span><strong>${esc(o.order_code)}</strong></div>
        <div class="lookup-result-row"><span>Gói</span><strong>${esc(o.product_name)}</strong></div>
        <div class="lookup-result-row"><span>Số tiền</span><strong>${esc(fmtVnd(o.total_vnd))}</strong></div>
        <div class="lookup-result-row"><span>Trạng thái</span><strong>${esc(STATUS_LABEL[o.status] || o.status)}</strong></div>
        <div class="lookup-result-row"><span>Email xác nhận</span><strong>${o.confirmation_email_sent ? 'Đã gửi' : (o.reservation_email_sent ? 'Đã gửi mail giữ chỗ' : 'Chưa gửi')}</strong></div>
        ${canReopen ? '<div style="margin-top:12px"><button type="button" class="btn btn-primary btn-sm" id="btn-reopen-pay">Mở lại mã thanh toán</button></div>' : ''}
      `;
      const reopen = $('btn-reopen-pay');
      if (reopen) reopen.addEventListener('click', () => openOrderPayment(o));
    } catch (err) {
      box.innerHTML = `<strong>Không tìm thấy:</strong> ${esc(err.message)}`;
    }
  });

  // Waitlist
  $('waitlist-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const fb = $('waitlist-feedback');
    try {
      await apiFetch('/api/waitlist', {
        method: 'POST',
        body: JSON.stringify({
          name: $('wl-name').value.trim(),
          email: $('wl-email').value.trim(),
          phone: $('wl-phone').value.trim(),
          interest: $('wl-interest').value,
        }),
      });
      fb.textContent = 'Đã ghi nhận bạn vào danh sách ưu tiên và gửi email xác nhận.';
      fb.classList.remove('is-error');
      fb.hidden = false;
      $('waitlist-form').reset();
      refreshStats();
    } catch (err) {
      fb.textContent = err.message;
      fb.classList.add('is-error');
      fb.hidden = false;
    }
  });
}

async function init() {
  bindEvents();
  try {
    const cfg = await apiFetch('/api/config');
    state.config = cfg;
    state.serverOffsetMs = Date.parse(cfg.server_time_iso) - Date.now();
    renderBrandAndHero();
    renderProducts();
    renderFaqs();
    startCountdown();
    renderStats(cfg.stats);
    setInterval(refreshStats, 25000);

    // Handle PayOS redirect back: /?payment=return&order=TMD-... or ?payment=cancel&order=...
    const params = new URLSearchParams(window.location.search);
    const payReturn = params.get('payment');
    const returnOrderCode = params.get('order');
    if (payReturn && returnOrderCode) {
      if (payReturn === 'return') {
        showToast(`Đang đồng bộ thanh toán PayOS cho đơn ${returnOrderCode}…`);
        try {
          const sync = await apiFetch(`/api/orders/${encodeURIComponent(returnOrderCode)}/sync-payos`, {
            method: 'POST',
            body: JSON.stringify({}),
          });
          if (sync.order) {
            openOrderPayment(sync.order);
            if (sync.stats) renderStats(sync.stats);
          }
        } catch (err) {
          showToast(err.message);
        }
      } else if (payReturn === 'cancel') {
        $('lookup-code').value = returnOrderCode;
        document.getElementById('lookup').scrollIntoView({ behavior: 'smooth' });
        showToast(`Bạn đã tạm hủy thanh toán cho đơn ${returnOrderCode}.`);
      }
    }
  } catch (err) {
    showToast(`Không tải được cấu hình: ${err.message}`);
  }
}

init();
