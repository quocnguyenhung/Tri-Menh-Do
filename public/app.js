// Tri Mệnh Đồ - Single-page Editorial Web App (Free 3-pillar Teaser + PayOS + 12 Canh giờ)

const DEFAULT_HOUR_SLOTS = [
  { id: 'ty',   index: 0,  name: 'Giờ Tý',   range: '23:00 - 01:00' },
  { id: 'suu',  index: 1,  name: 'Giờ Sửu',  range: '01:00 - 03:00' },
  { id: 'dan',  index: 2,  name: 'Giờ Dần',  range: '03:00 - 05:00' },
  { id: 'mao',  index: 3,  name: 'Giờ Mão',  range: '05:00 - 07:00' },
  { id: 'thin', index: 4,  name: 'Giờ Thìn', range: '07:00 - 09:00' },
  { id: 'ti',   index: 5,  name: 'Giờ Tỵ',   range: '09:00 - 11:00' },
  { id: 'ngo',  index: 6,  name: 'Giờ Ngọ',  range: '11:00 - 13:00' },
  { id: 'mui',  index: 7,  name: 'Giờ Mùi',  range: '13:00 - 15:00' },
  { id: 'than', index: 8,  name: 'Giờ Thân', range: '15:00 - 17:00' },
  { id: 'dau',  index: 9,  name: 'Giờ Dậu',  range: '17:00 - 19:00' },
  { id: 'tuat', index: 10, name: 'Giờ Tuất', range: '19:00 - 21:00' },
  { id: 'hoi',  index: 11, name: 'Giờ Hợi',  range: '21:00 - 23:00' },
];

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
  selectedHourSlots: [],
  unsureBirthTime: false,
  maritalStatus: 'Độc thân',
  promo: null,
  activeOrder: null,
  campaignEnded: false,
  lastTeaserDate: null,
  idempotencyKey: null,
  idempotencySig: '',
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
  toastTimeout = setTimeout(() => { el.hidden = true; }, 3000);
}

async function apiFetch(url, options = {}) {
  const { headers: optHeaders, ...rest } = options;
  const resp = await fetch(url, {
    ...rest,
    headers: { 'Content-Type': 'application/json', ...(optHeaders || {}) },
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

function getHourSlots() {
  return (state.config?.hour_slots?.length ? state.config.hour_slots : DEFAULT_HOUR_SLOTS);
}

function isConsecutiveRing(indices) {
  if (indices.length <= 1) return true;
  const set = new Set(indices);
  for (const start of indices) {
    let ok = true;
    for (let k = 0; k < indices.length; k += 1) {
      if (!set.has((start + k) % 12)) {
        ok = false;
        break;
      }
    }
    if (ok) return true;
  }
  return false;
}

function orderConsecutiveIndices(indices) {
  const set = new Set(indices);
  for (const start of [...indices].sort((a, b) => a - b)) {
    const seq = Array.from({ length: indices.length }, (_, k) => (start + k) % 12);
    if (seq.every((x) => set.has(x))) return seq;
  }
  return [...indices].sort((a, b) => a - b);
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
  $('hero-badge').textContent = camp.badge || `Đợt mở đầu - Chỉ ${camp.slots_total || 11} suất`;
  if (camp.subtitle) $('hero-subtitle').textContent = camp.subtitle;
}

function renderStats(stats) {
  if (!stats) return;
  const total = Number(stats.slots_total || 11);
  const paid = Number(stats.slots_paid || 0);
  const hold = Number(stats.slots_awaiting_confirmation || 0) + Number(stats.slots_reserved_pending || 0);
  const remaining = Number(stats.slots_remaining ?? Math.max(0, total - paid - hold));

  $('slot-headline').textContent = remaining > 0
    ? `Còn ${remaining} / ${total} suất`
    : `Đã hết ${total} / ${total} suất`;

  const metaParts = [];
  if (paid > 0) metaParts.push(`${paid} đã mua`);
  if (hold > 0) metaParts.push(`${hold} đang giữ`);
  if (remaining > 0 && metaParts.length === 0) metaParts.push('Đang mở');
  $('slot-meta').textContent = metaParts.join(' · ') || 'Cập nhật trực tiếp';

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
  if (heroBtn) {
    if (state.campaignEnded) {
      heroBtn.textContent = 'Hết hạn - Liên hệ email';
      heroBtn.setAttribute('href', 'mailto:trimenhdo@gmail.com');
    } else if (soldOut) {
      heroBtn.textContent = 'Hết 11 suất - Liên hệ email';
      heroBtn.setAttribute('href', 'mailto:trimenhdo@gmail.com');
    } else {
      heroBtn.textContent = 'So sánh 2 gói';
      heroBtn.setAttribute('href', '#packages');
    }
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
      $('countdown-label').textContent = 'Đợt này đã kết thúc';
      renderStats(state.config.stats);
      clearInterval(state.countdownTimer);
      return;
    }
    const sec = Math.floor(diff / 1000);
    $('cd-days').textContent = String(Math.floor(sec / 86400)).padStart(2, '0');
    $('cd-hours').textContent = String(Math.floor((sec % 86400) / 3600)).padStart(2, '0');
    $('cd-minutes').textContent = String(Math.floor((sec % 3600) / 60)).padStart(2, '0');
    $('cd-seconds').textContent = String(sec % 60).padStart(2, '0');
  };
  tick();
  state.countdownTimer = setInterval(tick, 1000);
}

function renderProducts() {
  const products = state.config.products || [];
  const primary = products.filter((p) => p.kind === 'primary' && p.enabled);
  const upcoming = products.filter((p) => !p.enabled || p.kind === 'upcoming' || p.kind === 'addon_bundle');

  const mcEl = $('mobile-compare');
  if (mcEl && primary.length >= 2) {
    mcEl.innerHTML = primary
      .map((p) => {
        const dark = Boolean(p.dark_card);
        return `
          <button type="button" class="mc-pill ${dark ? 'is-dark' : ''}" data-open-checkout="${esc(p.id)}">
            <span class="mc-name">${esc(p.name)}</span>
            <strong class="mc-price">${esc(fmtVnd(p.price))}</strong>
            <span class="mc-old">${esc(p.original_price > p.price ? fmtVnd(p.original_price) : '')}</span>
          </button>`;
      })
      .join('');
  }

  $('primary-products').innerHTML = primary
    .map((p) => {
      const dark = Boolean(p.dark_card);
      const btnCls = dark ? 'btn btn-invert btn-lg' : 'btn btn-primary btn-lg';
      const oldPrice = p.original_price && p.original_price > p.price
        ? `<span class="price-old">${esc(fmtVnd(p.original_price))}</span>`
        : '';
      const savings = p.savings_note
        ? `<p class="price-savings-line">${esc(p.savings_note)}</p>`
        : '<p class="price-savings-line">&nbsp;</p>';
      const feats = (p.features || []).map((f) => `<li>${esc(f)}</li>`).join('');
      return `
        <article class="price-card ${dark ? 'is-dark' : ''}">
          <div class="price-card-body">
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
            ${savings}
            <ul class="feature-list">${feats}</ul>
          </div>
          <button class="${btnCls}" type="button" data-open-checkout="${esc(p.id)}">${esc(p.cta_label || 'Chọn gói')}</button>
        </article>`;
    })
    .join('');

  $('upcoming-products').innerHTML = upcoming
    .map((p) => {
      if (!(p.enabled && p.id === 'rectify_hour')) return '';
      const oldRect = p.original_price && p.original_price > p.price
        ? `<span class="upcoming-old">${esc(fmtVnd(p.original_price))}</span>`
        : '';
      const badgeRect = p.badge ? `<span class="sale-mark">${esc(p.badge)}</span>` : '';
      return `
      <div class="upcoming-bar">
        <div class="upcoming-copy">
          <span class="card-eyebrow">${esc(p.eyebrow || '')}</span>
          <h3>${esc(p.name)}</h3>
          <p>${esc(p.tagline || '')}</p>
        </div>
        <div class="upcoming-meta">
          <div class="upcoming-price-group">
            <span class="upcoming-price">${esc(fmtVnd(p.price))}</span>
            ${oldRect}
            ${badgeRect}
          </div>
          <button class="btn btn-primary" type="button" data-open-rectify="true">${esc(p.cta_label || 'Chọn gói dò giờ sinh →')}</button>
        </div>
      </div>`;
    })
    .join('');

  const topics = state.config.topics || [];
  $('topics-grid').innerHTML = topics
    .map(
      (t) => `
      <button type="button" class="topic-row" data-pick-topic="${esc(t.id)}">
        <div class="topic-row-main">
          <strong>${esc(t.name)}</strong>
          <p>${esc(t.subtitle || '')}</p>
        </div>
        <span class="topic-row-arrow" aria-hidden="true">→</span>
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
        <div class="faq-panel"><div class="faq-panel-inner"><p>${esc(item.a)}</p></div></div>
      </div>`
    )
    .join('');

  document.querySelectorAll('.faq-trigger').forEach((btn) => {
    btn.addEventListener('click', () => {
      const item = btn.closest('.faq-item');
      const open = item.classList.toggle('is-open');
      btn.setAttribute('aria-expanded', open ? 'true' : 'false');
    });
  });
}

// ---------- 12 Canh giờ Picker ----------
function renderHourPicker() {
  const slots = getHourSlots();
  const byId = Object.fromEntries(slots.map((s) => [s.id, s]));
  const selectedIndices = state.selectedHourSlots.map((id) => byId[id]?.index).filter((x) => x !== undefined);

  $('hour-grid').innerHTML = slots
    .map((s) => {
      const isSelected = state.selectedHourSlots.includes(s.id);
      let isMuted = false;
      if (state.unsureBirthTime && !isSelected && selectedIndices.length > 0) {
        if (selectedIndices.length >= 3 || !isConsecutiveRing([...selectedIndices, s.index])) {
          isMuted = true;
        }
      }
      return `
        <button type="button" class="hour-tile ${isSelected ? 'is-selected' : ''} ${isMuted ? 'is-muted' : ''}" data-hour-id="${esc(s.id)}" aria-pressed="${isSelected ? 'true' : 'false'}">
          <strong>${esc(s.name)}</strong>
          <span>${esc(s.range)}</span>
        </button>`;
    })
    .join('');

  const counter = $('hour-counter');
  const hint = $('hour-selection-hint');
  hint.classList.remove('is-warn');

  if (!state.unsureBirthTime) {
    counter.textContent = state.selectedHourSlots.length === 1 ? 'Đã chọn 1/1' : 'Chọn 1 khung giờ';
    hint.textContent = state.selectedHourSlots.length === 1
      ? `Đã chọn: ${byId[state.selectedHourSlots[0]].name} (${byId[state.selectedHourSlots[0]].range}).`
      : 'Chọn đúng 1 khung giờ theo giấy khai sinh hoặc ký ức gia đình.';
  } else {
    counter.textContent = `Đã chọn ${state.selectedHourSlots.length}/3 khung`;
    if (state.selectedHourSlots.length === 0) {
      hint.textContent = 'Tick 2 đến 3 khung giờ liên tiếp bạn phân vân (ví dụ: Thìn - Tỵ - Ngọ, hoặc Hợi - Tý - Sửu).';
    } else {
      const ordered = orderConsecutiveIndices(selectedIndices).map((idx) => slots[idx]);
      hint.textContent = `Đã chọn: ${ordered.map((x) => x.name).join(' -> ')}.${ordered.length < 2 ? ' Chọn thêm ít nhất 1 khung kề bên.' : ''}`;
    }
  }

  $('ty-note').hidden = !state.selectedHourSlots.includes('ty');

  document.querySelectorAll('[data-hour-id]').forEach((btn) => {
    btn.addEventListener('click', () => onHourTileClick(btn.dataset.hourId));
  });
}

function onHourTileClick(slotId) {
  const slots = getHourSlots();
  const byId = Object.fromEntries(slots.map((s) => [s.id, s]));
  const hint = $('hour-selection-hint');

  if (!state.unsureBirthTime) {
    clearFieldInvalid(document.querySelector('.hour-section'));
  state.selectedHourSlots = [slotId];
    renderHourPicker();
    return;
  }

  const cur = [...state.selectedHourSlots];
  if (cur.includes(slotId)) {
    const remaining = cur.filter((id) => id !== slotId);
    const remIdx = remaining.map((id) => byId[id].index);
    // Keep selection always consecutive if user clicks the middle of 3 tiles
    state.selectedHourSlots = isConsecutiveRing(remIdx) ? remaining : [slotId];
    renderHourPicker();
    return;
  }

  if (cur.length >= 3) {
    hint.textContent = 'Chỉ được chọn tối đa 3 khung giờ liên tiếp. Bỏ chọn bớt 1 khung ở đầu trước khi chọn thêm.';
    hint.classList.add('is-warn');
    showToast('Tối đa 3 khung giờ liên tiếp.');
    return;
  }

  const nextIdx = [...cur.map((id) => byId[id].index), byId[slotId].index];
  if (!isConsecutiveRing(nextIdx)) {
    hint.textContent = 'Chỉ chấp nhận các khung giờ liên tiếp nhau (ví dụ: Hợi - Tý - Sửu hoặc Mão - Thìn - Tỵ).';
    hint.classList.add('is-warn');
    showToast('Vui lòng chọn khung giờ liên tiếp kề bên.');
    return;
  }

  state.selectedHourSlots = [...cur, slotId];
  clearFieldInvalid(document.querySelector('.hour-section'));
  renderHourPicker();
}

function effectiveProductId() {
  return state.unsureBirthTime ? 'rectify_hour' : state.selectedProductId;
}

function setStep(stepKey) {
  const key = String(stepKey);
  $('step-1').hidden = key !== '1';
  $('step-2').hidden = key !== '2';
  $('step-rectify').hidden = key !== 'rectify';
  $('step-pay').hidden = key !== 'pay';

  const isFourSteps = state.unsureBirthTime;
  const meta = {
    '1': { label: isFourSteps ? 'Bước 1 / 4 - Chọn gói' : 'Bước 1 / 3 - Chọn gói', pct: isFourSteps ? 25 : 33.3 },
    '2': { label: isFourSteps ? 'Bước 2 / 4 - Ngày giờ sinh & 12 Canh giờ' : 'Bước 2 / 3 - Ngày giờ sinh & Email', pct: isFourSteps ? 50 : 66.6 },
    'rectify': { label: 'Bước 3 / 4 - Dò lại giờ sinh (bắt buộc)', pct: 75 },
    'pay': { label: isFourSteps ? 'Bước 4 / 4 - Thanh toán PayOS' : 'Bước 3 / 3 - Thanh toán PayOS', pct: 100 },
  }[key] || { label: 'Đặt bản đọc', pct: 33.3 };

  $('checkout-step-label').textContent = meta.label;
  $('step-progress-fill').style.width = `${meta.pct}%`;

  const elMap = { '1': 'step-1', '2': 'step-2', 'rectify': 'step-rectify', 'pay': 'step-pay' };
  const body = $(elMap[key])?.querySelector('.modal-body');
  if (body) body.scrollTop = 0;
}

function computeClientTotal(forceRectify = false) {
  const pid = (forceRectify || state.unsureBirthTime) ? 'rectify_hour' : state.selectedProductId;
  const product = (state.config.products || []).find((p) => p.id === pid);
  let subtotal = product ? Number(product.price) : 0;
  for (const aid of state.selectedAddons) {
    const addon = (state.config.addons || []).find((a) => a.id === aid);
    if (!addon) continue;
    if (addon.applies_to && !addon.applies_to.includes(pid)) continue;
    subtotal += Number(addon.price);
  }
  let discount = 0;
  if (state.promo) {
    discount = state.promo.type === 'percent'
      ? Math.round(subtotal * (Number(state.promo.value) / 100))
      : Number(state.promo.value);
    discount = Math.min(subtotal, Math.max(0, discount));
  }
  return { subtotal, discount, total: Math.max(0, subtotal - discount), productId: pid };
}

function syncStepPricingUI() {
  const { total, discount } = computeClientTotal();
  const text = discount > 0 ? `${fmtVnd(total)} (đã giảm ${fmtVnd(discount)})` : fmtVnd(total);
  $('co-total-display').textContent = text;
  $('step2-total-display').textContent = fmtVnd(total);
  $('step3-total-display').textContent = fmtVnd(total);
  $('step2-price-label').textContent = state.unsureBirthTime ? 'Dò lại giờ sinh + Trọn 4 chủ đề' : 'Tổng cộng';
  $('rectify-auto-notice').hidden = !state.unsureBirthTime;
  if (!$('step-2').hidden) {
    $('checkout-step-label').textContent = state.unsureBirthTime
      ? 'Bước 2 / 4 - Ngày giờ sinh & 12 Canh giờ'
      : 'Bước 2 / 3 - Ngày giờ sinh & Email';
    $('step-progress-fill').style.width = state.unsureBirthTime ? '50%' : '66.6%';
  }
  const submitBtn = $('co-submit-order');
  if (submitBtn && !submitBtn.disabled) {
    submitBtn.textContent = state.unsureBirthTime
      ? 'Tiếp tục: Khai mốc quá khứ →'
      : 'Giữ suất & tạo mã QR';
  }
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
        const remainingTopics = topics.filter((t) => t.id !== state.selectedTopicId);
        if (!remainingTopics.some((t) => t.id === state.secondTopicId) && remainingTopics[0]) {
          state.secondTopicId = remainingTopics[0].id;
        }
        const pills = remainingTopics
          .map(
            (t) => `<button type="button" class="second-topic-pill ${t.id === state.secondTopicId ? 'is-selected' : ''}" data-second-topic="${esc(t.id)}" aria-pressed="${t.id === state.secondTopicId ? 'true' : 'false'}">${esc(t.name)}</button>`
          )
          .join('');
        extra = `<div class="addon-extra"><div class="addon-extra-label">${esc(a.field_label || 'Chọn chủ đề thứ 2')}</div><div class="second-topic-grid" role="radiogroup" aria-label="Chọn chủ đề thứ 2">${pills}</div></div>`;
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
  document.querySelectorAll('[data-second-topic]').forEach((el) => {
    el.addEventListener('click', () => {
      state.secondTopicId = el.dataset.secondTopic;
      renderCheckoutConfig();
    });
  });

  syncStepPricingUI();
}

function prefillSolarDate(dateObj) {
  if (!dateObj) return;
  state.calendarType = 'solar';
  document.querySelectorAll('[data-calendar]').forEach((b) => b.classList.toggle('is-active', b.dataset.calendar === 'solar'));
  $('solar-date-field').hidden = false;
  $('lunar-date-field').hidden = true;
  $('co-solar-day').value = String(dateObj.day).padStart(2, '0');
  $('co-solar-month').value = String(dateObj.month).padStart(2, '0');
  $('co-solar-year').value = String(dateObj.year);
}

const LOCK_ICON_SVG = '<svg class="lock-svg" viewBox="0 0 16 16" width="13" height="13" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3.5" y="7" width="9" height="6.5" rx="1.5"/><path d="M5.5 7V5a2.5 2.5 0 0 1 5 0v2"/></svg>';

const ELEMENT_CLASS = {
  'Mộc': 'el-moc',
  'Hỏa': 'el-hoa',
  'Thổ': 'el-tho',
  'Kim': 'el-kim',
  'Thủy': 'el-thuy',
};

function renderTeaserResult(teaser) {
  $('tz-date-display').textContent = teaser.birth_date_display;
  const pillarsHtml = (teaser.pillars || [])
    .map((p) => {
      const dmCls = p.is_day_master ? 'is-dm' : '';
      const canCls = ELEMENT_CLASS[p.can_element] || '';
      const chiCls = ELEMENT_CLASS[p.chi_element] || '';
      return `
        <div class="pillar-col ${dmCls}">
          <div class="pillar-label">${esc(p.label)}</div>
          <div class="pillar-canchi">
            <span class="${canCls}">${esc(p.can)}</span>
            <span class="${chiCls}">${esc(p.chi)}</span>
          </div>
          <div class="pillar-elem">
            <span class="el-pair">
              <span class="${canCls}"><i class="el-dot"></i>${esc(p.can_element)}</span>
              <span aria-hidden="true">·</span>
              <span class="${chiCls}"><i class="el-dot"></i>${esc(p.chi_element)}</span>
            </span>
          </div>
        </div>`;
    })
    .join('');
  const lockedHourHtml = `
    <div class="pillar-col is-locked">
      <div class="pillar-label">Giờ</div>
      <div class="pillar-canchi">${LOCK_ICON_SVG} Đang khóa</div>
      <div class="pillar-elem">Cần giờ sinh</div>
    </div>`;
  $('tz-pillars').innerHTML = pillarsHtml + lockedHourHtml;

  const dm = teaser.day_master || {};
  const dmElCls = ELEMENT_CLASS[dm.element] || '';
  $('tz-dm-tag').innerHTML = `
    <span class="dm-eyebrow">Nhật chủ</span>
    <span class="dm-pill ${dmElCls}">
      <i class="el-dot"></i>
      <span>${esc(dm.can || '')}</span>
      <span class="dm-pill-sep">·</span>
      <span>${esc(dm.element || '')}</span>
      <span class="dm-pill-sep">·</span>
      <span>${esc(dm.image || '')}</span>
    </span>`;
  $('tz-dm-headline').textContent = dm.headline || '';
  $('tz-dm-body').textContent = dm.body || '';

  const hint = teaser.pillar_hint;
  const hintBox = $('tz-pillar-hint');
  if (hintBox && hint) {
    const dayPillar = (teaser.pillars || []).find((p) => p.is_day_master);
    const canCls = dayPillar ? (ELEMENT_CLASS[dayPillar.can_element] || '') : '';
    const chiCls = dayPillar ? (ELEMENT_CLASS[dayPillar.chi_element] || '') : '';
    const pairHtml = dayPillar
      ? `<span class="${canCls}">${esc(dayPillar.can)}</span> <span class="${chiCls}">${esc(dayPillar.chi)}</span>`
      : esc(hint.pillar || '');
    $('tz-hint-head').innerHTML = `<span>Tổ hợp ngày sinh: ${pairHtml}</span><span class="pillar-hint-tag">${esc(hint.tag || '')}</span>`;
    $('tz-hint-text').textContent = hint.text || '';
    $('tz-hint-hook').textContent = hint.hook || '';
    hintBox.hidden = false;
  } else if (hintBox) {
    hintBox.hidden = true;
  }
  $('tz-locked-list').innerHTML = (dm.locked || [])
    .map((q) => `<li>${LOCK_ICON_SVG}<span>${esc(q)}</span></li>`)
    .join('');
  $('tz-disclaimer').textContent = teaser.disclaimer || '';

  const resEl = $('teaser-result');
  resEl.hidden = false;
  resEl.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}

function openCheckout(productId = 'beta_single', topicId = null, startRectify = false) {
  if (state.campaignEnded || state.config?.stats?.sold_out) {
    showToast('Hiện đã hết 11 suất - vui lòng liên hệ trimenhdo@gmail.com.');
    return;
  }
  state.selectedProductId = productId === 'rectify_hour' ? 'beta_full' : productId;
  state.unsureBirthTime = Boolean(startRectify || productId === 'rectify_hour');
  $('co-unsure-time').checked = state.unsureBirthTime;
  if (!state.unsureBirthTime && state.selectedHourSlots.length > 1) {
    state.selectedHourSlots = [state.selectedHourSlots[0]];
  }
  if (topicId) state.selectedTopicId = topicId;
  if (state.lastTeaserDate && !$('co-solar-year').value.trim()) {
    prefillSolarDate(state.lastTeaserDate);
  }
  clearFormErrors($('step-2'), $('co-step2-error'));
  clearFormErrors($('step-rectify'), $('co-rectify-error'));
  renderCheckoutConfig();
  renderHourPicker();
  syncStepPricingUI();
  setStep(state.unsureBirthTime ? '2' : '1');
  showModal();
}

function openOrderPayment(order) {
  state.activeOrder = order;
  state.unsureBirthTime = Boolean(order.unsure_birth_time);
  showModal();
  setStep('pay');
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
      ? `Biên lai thanh toán đã được gửi về <strong>${esc(order.customer_email)}</strong>. Bản đọc hoàn chỉnh sẽ gửi lại đúng email này trong 24 - 72 giờ.`
      : `Thanh toán đã ghi nhận cho đơn <strong>${esc(order.order_code)}</strong>. Email xác nhận đang được xử lý tới ${esc(order.customer_email)}.`;
    $('success-summary').innerHTML = `
      <div class="lookup-result-row"><span>Mã đơn</span><strong>${esc(order.order_code)}</strong></div>
      <div class="lookup-result-row"><span>Gói</span><strong>${esc(order.product_name)}</strong></div>
      <div class="lookup-result-row"><span>Chủ đề đã chọn</span><strong>${esc(order.topic_name || 'Trọn cả 4 chủ đề')}</strong></div>
      <div class="lookup-result-row"><span>Giờ sinh</span><strong>${esc(order.birth_time || '-')}</strong></div>
      <div class="lookup-result-row"><span>Số tiền</span><strong>${esc(fmtVnd(order.total_vnd))}</strong></div>
      <div class="lookup-result-row"><span>Trạng thái</span><strong>${esc(STATUS_LABEL[order.status] || order.status)}</strong></div>
    `;
    return;
  }

  const pay = order.payment || {};
  $('pay-order-code').textContent = order.order_code;
  $('pay-bank-name').textContent = pay.bank_name || '-';
  $('pay-bank-account').textContent = pay.bank_account || '-';
  $('pay-bank-owner').textContent = pay.bank_owner || '-';
  $('pay-amount').textContent = fmtVnd(order.total_vnd);
  $('pay-transfer-code').textContent = pay.transfer_content || order.transfer_code;
  $('pay-email-hint').textContent = order.customer_email;

  const payosBtn = $('btn-open-payos');
  const syncBtn = $('btn-sync-payos');
  const manualBtn = $('btn-confirm-transfer');
  const helperNote = $('pay-helper-note');
  if (pay.payos_active && pay.checkout_url) {
    payosBtn.href = pay.checkout_url;
    payosBtn.hidden = false;
    syncBtn.hidden = false;
    manualBtn.hidden = true;
    helperNote.hidden = false;
  } else {
    payosBtn.hidden = true;
    syncBtn.hidden = true;
    manualBtn.hidden = false;
    helperNote.hidden = true;
  }

  const qrBox = $('qr-box');
  if (pay.bank_configured && pay.qr_url) {
    qrBox.innerHTML = `<img src="${esc(pay.qr_url)}" alt="Mã VietQR chuyển khoản ${esc(pay.transfer_content || order.transfer_code)}" />`;
    const img = qrBox.querySelector('img');
    img.addEventListener('error', () => {
      qrBox.innerHTML = `<div class="qr-placeholder"><strong>Không tải được ảnh QR</strong><small>Bạn vui lòng bấm nút "Mở trang thanh toán PayOS" hoặc chuyển khoản theo thông tin bên cạnh.</small></div>`;
    });
  } else {
    qrBox.innerHTML = `
      <div class="qr-placeholder">
        <strong>Đang chuẩn bị mã thanh toán</strong>
        <small>Vui lòng chuyển khoản theo thông tin bên cạnh hoặc thử lại sau ít giây.</small>
      </div>`;
  }

  if (order.status === 'AWAITING_CONFIRMATION') {
    $('pay-status-line').innerHTML = `Đã ghi nhận thông báo chuyển khoản. Hệ thống sẽ đối soát và gửi email xác nhận về <strong>${esc(order.customer_email)}</strong>.`;
    $('btn-confirm-transfer').disabled = true;
    $('btn-confirm-transfer').textContent = 'Đang chờ đối soát...';
  } else if (order.status === 'EXPIRED') {
    $('pay-status-line').textContent = 'Thời gian giữ chỗ 15 phút đã hết hạn. Vui lòng tạo lại đơn mới.';
    $('btn-confirm-transfer').disabled = true;
    $('btn-confirm-transfer').textContent = 'Đã hết hạn giữ chỗ';
  } else {
    $('pay-status-line').innerHTML = `Đang chờ xác nhận thanh toán... ${order.reservation_email_sent ? 'Email giữ chỗ đã gửi tới' : 'Vui lòng kiểm tra'} <strong>${esc(order.customer_email)}</strong>.`;
    $('btn-confirm-transfer').disabled = false;
    $('btn-confirm-transfer').textContent = 'Tôi đã chuyển khoản';
  }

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
      // silent transient poll retry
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

function getBirthDateValue() {
  if (state.calendarType === 'solar') {
    const d = $('co-solar-day').value.replace(/\D/g, '');
    const m = $('co-solar-month').value.replace(/\D/g, '');
    const y = $('co-solar-year').value.replace(/\D/g, '');
    const dd = Number(d);
    const mm = Number(m);
    const yy = Number(y);
    if (!d || !m || y.length !== 4 || dd < 1 || dd > 31 || mm < 1 || mm > 12 || yy < 1920 || yy > 2026) {
      return '';
    }
    const check = new Date(yy, mm - 1, dd);
    if (check.getFullYear() !== yy || check.getMonth() !== mm - 1 || check.getDate() !== dd) {
      return '';
    }
    return `${yy}-${String(mm).padStart(2, '0')}-${String(dd).padStart(2, '0')}`;
  }
  const d = $('co-lunar-day').value.replace(/\D/g, '');
  const m = $('co-lunar-month').value.replace(/\D/g, '');
  const y = $('co-lunar-year').value.replace(/\D/g, '');
  const dd = Number(d);
  const mm = Number(m);
  const yy = Number(y);
  if (!d || !m || y.length !== 4 || dd < 1 || dd > 30 || mm < 1 || mm > 12 || yy < 1920 || yy > 2026) {
    return '';
  }
  const leap = $('co-lunar-leap').checked ? ', nhuận' : '';
  return `${String(dd).padStart(2, '0')}/${String(mm).padStart(2, '0')}/${yy} (Âm lịch${leap})`;
}

function clearFieldInvalid(el) {
  el?.classList.remove('is-invalid');
  el?.removeAttribute('aria-invalid');
}

function markInvalid(el) {
  if (!el) return;
  el.classList.add('is-invalid');
  el.setAttribute('aria-invalid', 'true');
}

function clearFormErrors(scopeEl, errBoxEl) {
  scopeEl?.querySelectorAll('.is-invalid').forEach(clearFieldInvalid);
  if (errBoxEl) {
    errBoxEl.hidden = true;
    errBoxEl.textContent = '';
  }
}

function showFormError(errBoxEl, message, firstTarget) {
  if (errBoxEl) {
    errBoxEl.textContent = message;
    errBoxEl.classList.add('is-error');
    errBoxEl.hidden = false;
  }
  if (firstTarget) {
    firstTarget.scrollIntoView?.({ behavior: 'smooth', block: 'center' });
    if (typeof firstTarget.focus === 'function' && !firstTarget.matches('div, label')) {
      firstTarget.focus({ preventScroll: true });
    }
  }
}

function bindAutoClearInvalid() {
  document.addEventListener('input', (e) => {
    const t = e.target;
    if (t.matches?.('input, textarea, select')) {
      clearFieldInvalid(t);
      const cell = t.closest('.u-date-cell, .date-cell');
      if (cell) clearFieldInvalid(cell);
      const form = t.closest('form');
      if (form && !form.querySelector('.is-invalid')) {
        form.querySelector('.inline-feedback.is-error')?.setAttribute('hidden', '');
      }
    }
  });
  document.addEventListener('change', (e) => {
    const t = e.target;
    if (t.id === 'co-consent') {
      clearFieldInvalid(t.closest('.consent-row'));
    }
  });
}

function bindEvents() {
  bindAutoClearInvalid();
  // Sample report tabs
  document.querySelectorAll('[data-sample-tab]').forEach((tab) => {
    tab.addEventListener('click', () => {
      const idx = tab.dataset.sampleTab;
      document.querySelectorAll('[data-sample-tab]').forEach((t) => {
        const active = t === tab;
        t.classList.toggle('is-active', active);
        t.setAttribute('aria-selected', active ? 'true' : 'false');
      });
      document.querySelectorAll('[data-sample-pane]').forEach((pane) => {
        pane.hidden = pane.dataset.samplePane !== idx;
      });
    });
  });

  // Delegated buttons
  document.addEventListener('click', (e) => {
    const openBtn = e.target.closest('[data-open-checkout]');
    if (openBtn) {
      openCheckout(openBtn.dataset.openCheckout);
      return;
    }
    const rectifyBtn = e.target.closest('[data-open-rectify]');
    if (rectifyBtn) {
      openCheckout('rectify_hour', null, true);
      return;
    }
    const topicTile = e.target.closest('[data-pick-topic]');
    if (topicTile) {
      openCheckout('beta_single', topicTile.dataset.pickTopic);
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
    renderHourPicker();
    syncStepPricingUI();
    setStep('2');
  });
  $('co-back-step-1').addEventListener('click', () => setStep('1'));
  $('co-back-step-2').addEventListener('click', () => setStep('2'));

  document.querySelectorAll('[data-marital]').forEach((btn) => {
    btn.addEventListener('click', () => {
      state.maritalStatus = btn.dataset.marital;
      document.querySelectorAll('[data-marital]').forEach((b) => b.classList.toggle('is-selected', b === btn));
    });
  });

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

  // Numeric-only + smooth auto-advance on 3-box Vietnamese date pickers
  const bindDateAutoJump = (dayId, monthId, yearId) => {
    const dayEl = $(dayId);
    const monthEl = $(monthId);
    const yearEl = $(yearId);
    if (!dayEl || !monthEl || !yearEl) return;
    [dayEl, monthEl, yearEl].forEach((el) => {
      el.addEventListener('input', () => {
        el.value = el.value.replace(/\D/g, '');
        if (el === dayEl && el.value.length === 2) monthEl.focus();
        else if (el === monthEl && el.value.length === 2) yearEl.focus();
      });
    });
  };
  bindDateAutoJump('tz-day', 'tz-month', 'tz-year');
  bindDateAutoJump('co-solar-day', 'co-solar-month', 'co-solar-year');
  bindDateAutoJump('co-lunar-day', 'co-lunar-month', 'co-lunar-year');

  // Free 3-pillar Teaser form (Unified validation)
  const tzForm = $('teaser-form');
  if (tzForm) {
    tzForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const errEl = $('tz-error');
      clearFormErrors(tzForm, errEl);
      const dEl = $('tz-day');
      const mEl = $('tz-month');
      const yEl = $('tz-year');
      const dRaw = dEl.value.replace(/\D/g, '');
      const mRaw = mEl.value.replace(/\D/g, '');
      const yRaw = yEl.value.replace(/\D/g, '');
      const dd = Number(dRaw);
      const mm = Number(mRaw);
      const yy = Number(yRaw);
      const invalidCells = [];
      if (!dRaw || dd < 1 || dd > 31) invalidCells.push(dEl);
      if (!mRaw || mm < 1 || mm > 12) invalidCells.push(mEl);
      if (yRaw.length !== 4 || yy < 1920 || yy > 2026) invalidCells.push(yEl);
      if (invalidCells.length === 0) {
        const check = new Date(yy, mm - 1, dd);
        if (check.getFullYear() !== yy || check.getMonth() !== mm - 1 || check.getDate() !== dd) {
          invalidCells.push(dEl, mEl, yEl);
        }
      }
      if (invalidCells.length > 0) {
        invalidCells.forEach((inp) => markInvalid(inp.closest('.u-date-cell')));
        const msg = !dRaw && !mRaw && !yRaw
          ? 'Vui lòng nhập ngày sinh Dương lịch (ví dụ: 15 / 08 / 1995).'
          : 'Ngày sinh chưa hợp lệ. Kiểm tra lại các ô được đánh dấu.';
        showFormError(errEl, msg, invalidCells[0]);
        return;
      }

      const btn = $('tz-submit');
      btn.disabled = true;
      btn.textContent = 'Đang xem...';
      try {
        const res = await apiFetch('/api/teaser', {
          method: 'POST',
          body: JSON.stringify({ day: dd, month: mm, year: yy }),
        });
        state.lastTeaserDate = { day: dd, month: mm, year: yy };
        renderTeaserResult(res.teaser);
      } catch (err) {
        showFormError(errEl, err.message, dEl);
      } finally {
        btn.disabled = false;
        btn.innerHTML = 'Xem thử miễn phí <span aria-hidden="true">→</span>';
      }
    });
  }
  $('tz-reset')?.addEventListener('click', () => {
    $('teaser-result').hidden = true;
    clearFormErrors($('teaser-form'), $('tz-error'));
    $('tz-day').focus();
  });
  $('tz-open-checkout')?.addEventListener('click', () => {
    if (state.lastTeaserDate) prefillSolarDate(state.lastTeaserDate);
    openCheckout('beta_single');
  });
  $('tz-open-rectify')?.addEventListener('click', () => {
    if (state.lastTeaserDate) prefillSolarDate(state.lastTeaserDate);
    openCheckout('rectify_hour', null, true);
  });

  // Gender & Calendar segments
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
      $('solar-date-field').hidden = state.calendarType !== 'solar';
      $('lunar-date-field').hidden = state.calendarType !== 'lunar';
    });
  });

  // Unsure birth time toggle -> auto-switches to Dò lại giờ sinh + Trọn 4 chủ đề (1.000.000đ)
  $('co-unsure-time').addEventListener('change', (e) => {
    state.unsureBirthTime = e.target.checked;
    if (!state.unsureBirthTime && state.selectedHourSlots.length > 1) {
      state.selectedHourSlots = [state.selectedHourSlots[0]];
    }
    renderHourPicker();
    syncStepPricingUI();
    if (state.unsureBirthTime) {
      showToast('Đã chuyển sang gói Dò lại giờ sinh + Trọn 4 chủ đề (1.000.000đ).');
    }
  });

  function getOrderIdempotencyKey(payloadObj) {
    const sig = JSON.stringify(payloadObj);
    if (state.idempotencyKey && state.idempotencySig === sig) {
      return state.idempotencyKey;
    }
    const fresh = (globalThis.crypto && typeof globalThis.crypto.randomUUID === 'function')
      ? globalThis.crypto.randomUUID()
      : `tmd-${Date.now()}-${Math.random().toString(36).slice(2, 12)}`;
    state.idempotencyKey = fresh;
    state.idempotencySig = sig;
    return fresh;
  }

  async function submitOrderToApi(rectificationInfo, buttonEl, errBoxEl, defaultLabel) {
    const birthDateVal = getBirthDateValue();
    buttonEl.disabled = true;
    buttonEl.textContent = 'Đang tạo mã QR...';
    try {
      const payload = {
        product_id: effectiveProductId(),
        topic_id: state.selectedTopicId,
        addon_ids: Array.from(state.selectedAddons),
        second_topic_id: (!state.unsureBirthTime && state.selectedAddons.has('addon_second_topic')) ? state.secondTopicId : null,
        child_birth_year: state.selectedAddons.has('addon_fifth_pillar') ? state.childBirthYear : null,
        promo_code: state.promo?.code || '',
        customer_name: $('co-name').value.trim(),
        customer_email: $('co-email').value.trim(),
        customer_phone: $('co-phone').value.trim(),
        gender: state.gender,
        calendar_type: state.calendarType,
        birth_date: birthDateVal,
        birth_hour_slots: state.selectedHourSlots,
        birth_place: $('co-birth-place').value.trim(),
        unsure_birth_time: state.unsureBirthTime,
        rectification_info: rectificationInfo,
        main_question: $('co-question').value.trim(),
        referral_source: $('co-referral').value.trim(),
        consent: $('co-consent').checked,
      };
      const idemKey = getOrderIdempotencyKey(payload);
      const res = await apiFetch('/api/orders', {
        method: 'POST',
        headers: { 'Idempotency-Key': idemKey },
        body: JSON.stringify(payload),
      });
      state.idempotencyKey = null;
      state.idempotencySig = '';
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
      errBoxEl.textContent = err.message;
      errBoxEl.hidden = false;
    } finally {
      buttonEl.disabled = false;
      buttonEl.textContent = defaultLabel;
    }
  }

  // Step 2 submit: unified multi-field validation -> Step 3 (Rectification) OR create order directly
  $('step-2').addEventListener('submit', async (e) => {
    e.preventDefault();
    const form = $('step-2');
    const errBox = $('co-step2-error');
    clearFormErrors(form, errBox);

    const issues = [];
    const nameEl = $('co-name');
    const emailEl = $('co-email');
    if (nameEl.value.trim().length < 2) {
      markInvalid(nameEl);
      issues.push({ el: nameEl, msg: 'Vui lòng nhập họ và tên đầy đủ.' });
    }
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(emailEl.value.trim())) {
      markInvalid(emailEl);
      issues.push({ el: emailEl, msg: 'Vui lòng nhập địa chỉ email hợp lệ.' });
    }

    const birthDateVal = getBirthDateValue();
    if (!birthDateVal) {
      const ids = state.calendarType === 'solar'
        ? ['co-solar-day', 'co-solar-month', 'co-solar-year']
        : ['co-lunar-day', 'co-lunar-month', 'co-lunar-year'];
      ids.forEach((id) => markInvalid($(id)?.closest('.date-cell')));
      issues.push({
        el: $(ids[0]),
        msg: state.calendarType === 'solar'
          ? 'Vui lòng nhập đúng Ngày / Tháng / Năm Dương lịch (ví dụ: 15 / 08 / 1995).'
          : 'Vui lòng nhập đúng Ngày (1-30) / Tháng (1-12) / Năm (1920-2026) Âm lịch.',
      });
    }

    const hourBox = document.querySelector('.hour-section');
    if (state.selectedHourSlots.length === 0) {
      markInvalid(hourBox);
      issues.push({ el: hourBox, msg: 'Vui lòng chọn giờ sinh (1 trong 12 khung giờ).' });
    } else if (state.unsureBirthTime && (state.selectedHourSlots.length < 2 || state.selectedHourSlots.length > 3)) {
      markInvalid(hourBox);
      issues.push({ el: hourBox, msg: 'Khi không rõ giờ sinh chính xác, vui lòng chọn 2 - 3 khung giờ liên tiếp.' });
    }

    if (!$('co-consent').checked) {
      const consentRow = $('co-consent').closest('.consent-row');
      markInvalid(consentRow);
      issues.push({ el: consentRow, msg: 'Vui lòng đánh dấu đồng ý lưu thông tin để nhận bản đọc.' });
    }

    if (issues.length > 0) {
      const summary = issues.length === 1
        ? issues[0].msg
        : `Vui lòng hoàn thiện ${issues.length} mục được đánh dấu bên trên.`;
      showFormError(errBox, summary, issues[0].el);
      return;
    }

    if (state.unsureBirthTime) {
      clearFormErrors($('step-rectify'), $('co-rectify-error'));
      syncStepPricingUI();
      setStep('rectify');
      return;
    }

    await submitOrderToApi(null, $('co-submit-order'), errBox, 'Giữ suất & tạo mã QR');
  });

  // Step 3 (Rectification) submit: unified mandatory past-event validation
  $('step-rectify').addEventListener('submit', async (e) => {
    e.preventDefault();
    const form = $('step-rectify');
    const errBox = $('co-rectify-error');
    clearFormErrors(form, errBox);

    const eduEl = $('rec-education');
    const famEl = $('rec-family');
    const evtEl = $('rec-events');
    const education = eduEl.value.trim();
    const familyEvents = famEl.value.trim();
    const majorEvents = evtEl.value.trim();
    const maritalDetail = $('rec-marital-detail').value.trim();
    const traitsNote = $('rec-traits').value.trim();

    const issues = [];
    if (education.length < 2) {
      markInvalid(eduEl);
      issues.push({ el: eduEl, msg: 'Vui lòng nhập ngành học hoặc bằng cấp cao nhất.' });
    }
    if (familyEvents.length < 4) {
      markInvalid(famEl);
      issues.push({ el: famEl, msg: 'Vui lòng chia sẻ ngắn tình trạng cha mẹ / gia đình / con cái.' });
    }
    if (majorEvents.length < 8) {
      markInvalid(evtEl);
      issues.push({ el: evtEl, msg: 'Vui lòng nêu ít nhất 2 mốc biến cố lớn trong quá khứ.' });
    }
    if (issues.length > 0) {
      const summary = issues.length === 1
        ? issues[0].msg
        : `Vui lòng điền đủ ${issues.length} mục bắt buộc được đánh dấu bên trên.`;
      showFormError(errBox, summary, issues[0].el);
      return;
    }

    await submitOrderToApi(
      {
        marital_status: state.maritalStatus,
        marital_detail: maritalDetail,
        education,
        family_events: familyEvents,
        major_events: majorEvents,
        traits_note: traitsNote,
      },
      $('co-submit-rectify'),
      errBox,
      'Xác nhận & tạo mã QR'
    );
  });

  // Sync PayOS status
  $('btn-sync-payos').addEventListener('click', async () => {
    if (!state.activeOrder) return;
    const btn = $('btn-sync-payos');
    btn.disabled = true;
    btn.textContent = 'Đang kiểm tra...';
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
      btn.textContent = 'Kiểm tra thanh toán';
    }
  });

  // Manual transfer notice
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

  // Lookup (unified validation)
  $('lookup-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const form = $('lookup-form');
    const errEl = $('lookup-error');
    const box = $('lookup-result');
    clearFormErrors(form, errEl);
    box.hidden = true;

    const codeEl = $('lookup-code');
    const emailEl = $('lookup-email');
    const code = codeEl.value.trim().toUpperCase();
    const email = emailEl.value.trim();
    const issues = [];
    if (code.length < 4) {
      markInvalid(codeEl);
      issues.push({ el: codeEl, msg: 'Vui lòng nhập mã đơn hàng (ví dụ: TMD-...).' });
    }
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) {
      markInvalid(emailEl);
      issues.push({ el: emailEl, msg: 'Vui lòng nhập email đã dùng khi đặt đơn.' });
    }
    if (issues.length > 0) {
      const msg = issues.length === 1 ? issues[0].msg : 'Vui lòng nhập cả mã đơn hàng và email đã đặt.';
      showFormError(errEl, msg, issues[0].el);
      return;
    }

    box.hidden = false;
    box.innerHTML = 'Đang tra cứu...';
    try {
      const res = await apiFetch(`/api/orders/lookup?code=${encodeURIComponent(code)}&email=${encodeURIComponent(email)}`);
      const o = res.order;
      const canReopen = o.status === 'PENDING_PAYMENT' || o.status === 'AWAITING_CONFIRMATION';
      box.innerHTML = `
        <div class="lookup-result-row"><span>Mã đơn</span><strong>${esc(o.order_code)}</strong></div>
        <div class="lookup-result-row"><span>Gói</span><strong>${esc(o.product_name)}</strong></div>
        <div class="lookup-result-row"><span>Giờ sinh</span><strong>${esc(o.birth_time || '-')}</strong></div>
        <div class="lookup-result-row"><span>Số tiền</span><strong>${esc(fmtVnd(o.total_vnd))}</strong></div>
        <div class="lookup-result-row"><span>Trạng thái</span><strong>${esc(STATUS_LABEL[o.status] || o.status)}</strong></div>
        ${canReopen ? '<div style="margin-top:12px"><button type="button" class="btn btn-primary btn-sm" id="btn-reopen-pay">Mở lại mã thanh toán</button></div>' : ''}
      `;
      const reopen = $('btn-reopen-pay');
      if (reopen) reopen.addEventListener('click', () => openOrderPayment(o));
    } catch (err) {
      box.hidden = true;
      showFormError(errEl, err.message, codeEl);
    }
  });

  // Lookup only (waitlist section removed for minimalism)
}

// ---------- Auto-gliding Apple Report Carousel (5 slides, PII & Bát Tự redacted) ----------
const SAMPLE_DURATION_MS = 5500;

const AR_ICONS = {
  briefcase: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="7" width="18" height="13" rx="3"/><path d="M8 7V5a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/><path d="M3 13h18"/></svg>',
  heart: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 20.5s-7.5-4.7-9.2-9.2A5.3 5.3 0 0 1 12 6.6a5.3 5.3 0 0 1 9.2 4.7C19.5 15.8 12 20.5 12 20.5z"/></svg>',
  shield: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3l7.5 3v5.5c0 5-3.2 8.7-7.5 9.8-4.3-1.1-7.5-4.8-7.5-9.8V6L12 3z"/><path d="M9 12.2l2 2 4-4"/></svg>',
};

const AR_EL_HEX = {
  kim: ['#4A5565', '#ECEFF4'],
  thuy: ['#0055B3', '#E8F2FF'],
  moc: ['#1B7A39', '#E9F8EE'],
  hoa: ['#C02B24', '#FEECEB'],
  tho: ['#965700', '#FFF4E2'],
};

const AR_EL_OF = {
  'Nhâm': 'thuy', 'Quý': 'thuy', 'Hợi': 'thuy', 'Tý': 'thuy',
  'Canh': 'kim', 'Tân': 'kim', 'Thân': 'kim', 'Dậu': 'kim',
  'Giáp': 'moc', 'Ất': 'moc', 'Dần': 'moc', 'Mão': 'moc',
  'Bính': 'hoa', 'Đinh': 'hoa', 'Tỵ': 'hoa', 'Ngọ': 'hoa',
  'Mậu': 'tho', 'Kỷ': 'tho', 'Thìn': 'tho', 'Tuất': 'tho', 'Sửu': 'tho', 'Mùi': 'tho',
};

const AR_TREND = {
  series: [
    { key: 'career', label: 'Sự nghiệp & Tài', color: '#0071E3', width: 2.1, dash: '' },
    { key: 'love', label: 'Tình cảm', color: '#E33A76', width: 2.1, dash: '5 4' },
    { key: 'health', label: 'Sức khỏe & GĐ', color: '#28A745', width: 2.1, dash: '' },
    { key: 'overall', label: 'Tổng quan', color: '#1D1D1F', width: 3.1, dash: '' },
  ],
  shiftRatio: 0.4575,
  shiftLabel: '2028 · Đổi nhịp giữa vận',
  points: [
    { year: '2027', can: 'Đinh', chi: 'Mùi', offset: -16, overall: 4.2, career: 5.0, love: 4.5, health: 3.5 },
    { year: '2028', can: 'Mậu', chi: 'Thân', offset: -16, overall: 7.6, career: 7.8, love: 8.0, health: 7.0 },
    { year: '2029', can: 'Kỷ', chi: 'Dậu', offset: 22, overall: 7.2, career: 8.2, love: 8.4, health: 5.5 },
    { year: '2030', can: 'Canh', chi: 'Tuất', offset: -18, overall: 4.5, career: 4.8, love: 4.2, health: 4.8 },
    { year: '2031', can: 'Tân', chi: 'Hợi', offset: 22, overall: 7.0, career: 7.5, love: 6.2, health: 6.5 },
  ],
};

const AR_TABLE_ROWS = [
  { year: '2027', can: 'Đinh', chi: 'Mùi', tone: 'red', badge: 'Phòng thủ · Cẩn trọng', work: 'Áp lực kỷ luật; giữ tiền', love: 'Đào hoa mới nhưng khó chốt', health: 'Chú ý cha mẹ, vai gáy, bụng' },
  { year: '2028', can: 'Mậu', chi: 'Thân', tone: 'green', badge: 'Lấy lại nhịp · Rất sáng', work: 'Ổn định, ký kết, học lên', love: 'Rất sáng; dễ gặp người hợp', health: 'Dễ chịu hơn; giữ hô hấp' },
  { year: '2029', can: 'Kỷ', chi: 'Dậu', tone: 'amber', badge: 'Cơ hội lớn + Ma sát', work: 'Đỉnh cơ hội; giữ giấy tờ', love: 'Đỉnh cưới hỏi (nếu đã yêu)', health: 'Hô hấp, răng, stress, mẹ' },
  { year: '2030', can: 'Canh', chi: 'Tuất', tone: 'red', badge: 'Áp lực cao nhất · Phòng thủ', work: 'Cạnh tranh gắt; phòng thủ', love: 'Dễ chững lại hoặc bí bách', health: 'Stress, tim mạch, vai gáy' },
  { year: '2031', can: 'Tân', chi: 'Hợi', tone: 'purple', badge: 'Bước ngoặt · Mở không gian', work: 'Đổi chỗ ở, việc, đi xa', love: 'Bước ngoặt lớn hai mặt', health: 'Nhẹ đầu hơn; giữ đi lại' },
];

const AR_STRATEGIES = [
  {
    tone: 'blue',
    icon: 'briefcase',
    title: 'Công việc & Tiền',
    html: 'Tập trung xây nền ở <b>2028</b>, thu hoạch có kiểm soát giấy tờ ở <b>2029</b>, giữ quỹ dự phòng trước <b>2030</b>, rồi mở rộng không gian ở <b>2031</b>.',
  },
  {
    tone: 'pink',
    icon: 'heart',
    title: 'Tình cảm & Hôn nhân',
    html: 'Cửa đẹp nhất là <b>2028 → 2029</b>. Không cần vội ở 2027 hay 2030 vì lá số vốn hợp kết hôn chín chắn - sau chặng hiện tại vẫn còn cửa rất sáng.',
  },
  {
    tone: 'green',
    icon: 'shield',
    title: 'Sức khỏe & Gia đình',
    html: 'Ưu tiên kiểm tra sức khỏe cha mẹ và an toàn đi lại ở <b>2027</b> (nhất là tháng 07-08), tháng <b>07-08/2030</b> và giữ an toàn xe cộ năm <b>2031</b>.',
  },
];

const AR_2029_BARS = [
  { label: 'Tổng quan', value: 7.2, cls: 'ar-fill-overall' },
  { label: 'Sự nghiệp & Tài', value: 8.2, cls: 'ar-fill-career' },
  { label: 'Tình cảm', value: 8.4, cls: 'ar-fill-love' },
  { label: 'Sức khỏe & GĐ', value: 5.5, cls: 'ar-fill-health' },
];

const AR_2029_AREAS = [
  {
    tone: 'blue',
    icon: 'briefcase',
    title: 'Công việc & Tiền bạc',
    bullets: [
      '<b>Điểm sáng thu nhập & vị trí:</b> cơ hội mở rộng mạng lưới, chốt dự án quan trọng, tăng lương hoặc nắm vai trò có thực quyền hơn.',
      'Song song đó dễ có <b>ma sát với cấp trên, cơ quan quản lý hoặc đối tác</b> - dễ bị hiểu lầm, đặt điều hoặc phải chia lại quyền lợi.',
      'Nguyên tắc vàng của năm: làm đúng quy trình, minh bạch thuế - hợp đồng - chữ ký để giữ trọn thành quả.',
    ],
  },
  {
    tone: 'pink',
    icon: 'heart',
    title: 'Tình cảm & Hôn nhân',
    bullets: [
      '<b>Cửa đính hôn / kết hôn sáng nhất trong 5 năm</b> (đặc biệt nếu đã gắn bó nghiêm túc từ 2028) - dễ về chung nhà hoặc ra mắt chính thức hai bên.',
      'Tuy nhiên quá trình chuẩn bị hoặc chung sống dễ phát sinh <b>tranh luận vụn vặt, áp lực tài chính hoặc ý kiến từ người lớn</b>.',
      'Chậm lại một nhịp khi nóng giận: giữ được sự nhẫn nại thì thành quả tình cảm rất bền.',
    ],
  },
  {
    tone: 'green',
    icon: 'shield',
    title: 'Sức khỏe & Gia đình',
    bullets: [
      'Cơ thể và tinh thần chịu hao tổn nhiều hơn do áp lực kép (vừa làm lớn vừa xử lý ma sát).',
      'Chú ý đường <b>hô hấp, phổi, họng, mũi, răng, xương khớp cổ tay/ngón tay</b> và ngủ kém.',
      'Quan tâm thêm đến sức khỏe và tâm trạng của người thân trong năm nay.',
    ],
  },
];

const AR_2029_DOS = [
  'Mạnh dạn đón cơ hội thăng tiến, hợp tác lớn khi điều khoản đã minh bạch.',
  'Nếu đã yêu sâu từ 2028, chủ động bàn chuyện tương lai / gắn kết chính thức.',
  'Kiểm tra kỹ hợp đồng, biên bản, thuế vụ trước khi đặt bút ký.',
];

const AR_2029_DONTS = [
  'Không phản ứng cảm tính hay tranh cãi tay đôi với cấp trên, đồng nghiệp.',
  'Không làm ăn mập mờ, thỏa thuận miệng hoặc bỏ qua thủ tục pháp lý.',
  'Đừng chủ quan bỏ qua ho kéo dài, đau họng/răng hay dấu hiệu stress.',
];

const AR_2029_MONTHS = [
  { date: '05-06/2029', can: 'Kỷ', chi: 'Tỵ', desc: 'Mở cơ hội lớn, hợp tác đẹp', state: 'good' },
  { date: '06-07/2029', can: 'Canh', chi: 'Ngọ', desc: 'Dễ thị phi, cãi vã nhỏ', state: 'warn' },
  { date: '09-10/2029', can: 'Quý', chi: 'Dậu', desc: 'Đỉnh cơ hội lẫn ma sát', state: 'alert' },
  { date: '10-11/2029', can: 'Giáp', chi: 'Tuất', desc: 'Giữ giấy tờ & sức khỏe', state: 'warn' },
];

// Personal dates & DOB are intentionally excluded; Dai Van names kept as requested
const AR_DAI_VAN = [
  { idx: 1, can: 'Nhâm', chi: 'Tý', title: 'Tuổi thơ & nền học tập', desc: 'Tuổi nhỏ học hành thuận, dễ có thay đổi chỗ ở hoặc nhịp sinh hoạt gia đình nhẹ.', status: '' },
  { idx: 2, can: 'Tân', chi: 'Hợi', title: 'Thiếu niên & đại học', desc: 'Nhiều dịch chuyển, định hướng cá nhân rõ hơn; tình cảm tuổi trẻ có va vấp.', status: '' },
  { idx: 3, can: 'Canh', chi: 'Tuất', title: 'Tái cấu trúc & thử lửa', desc: 'Giai đoạn của báo cáo này. Đổi nhịp rõ giữa chặng, cạnh tranh & trưởng thành mạnh.', status: 'now' },
  { idx: 4, can: 'Kỷ', chi: 'Dậu', title: 'Ổn định & bứt phá', desc: 'Chuyển sang hạn bản thân (35-55). Dễ chốt vững sự nghiệp, tài chính & cửa hôn nhân sáng.', status: 'next' },
  { idx: 5, can: 'Mậu', chi: 'Thân', title: 'Quản lý & vị trí vững', desc: 'Chủ vị mạnh lên, dễ giữ vai trò quản trị; chú ý đừng để áp lực khiến nhịp chậm lại.', status: '' },
  { idx: 6, can: 'Đinh', chi: 'Mùi', title: 'Biến động trung niên', desc: 'Giai đoạn thay đổi lớn về nhịp sống & công việc, ưu tiên chăm sóc sức khỏe.', status: '' },
  { idx: 7, can: 'Bính', chi: 'Ngọ', title: 'Nghỉ ngơi & dưỡng sinh', desc: 'Tuổi hậu vận: sống chậm, giữ tim mạch, huyết áp, mắt và khớp chân.', status: '' },
  { idx: 8, can: 'Ất', chi: 'Tỵ', title: 'An dưỡng & tài sản', desc: 'Giữ chi tiêu gọn gàng, đề phòng hao tán tài chính & giữ gìn sức khỏe tuổi cao.', status: '' },
];

function arCcPair(can, chi) {
  return `<span class="ar-cc-pair">`
    + `<span class="ar-cc ar-cc-${AR_EL_OF[can]} ar-cc-sm">${esc(can)}</span>`
    + `<span class="ar-cc ar-cc-${AR_EL_OF[chi]} ar-cc-sm">${esc(chi)}</span>`
    + `</span>`;
}

function catmullRomToBezier(pts) {
  if (pts.length < 2) return '';
  let d = `M ${pts[0][0].toFixed(2)},${pts[0][1].toFixed(2)}`;
  const t = 0.24; // Exact tension from generate_report.py
  for (let i = 0; i < pts.length - 1; i += 1) {
    const p0 = pts[Math.max(i - 1, 0)];
    const p1 = pts[i];
    const p2 = pts[i + 1];
    const p3 = pts[Math.min(i + 2, pts.length - 1)];
    const cp1x = p1[0] + (p2[0] - p0[0]) * t;
    const cp1y = p1[1] + (p2[1] - p0[1]) * t;
    const cp2x = p2[0] - (p3[0] - p1[0]) * t;
    const cp2y = p2[1] - (p3[1] - p1[1]) * t;
    d += ` C ${cp1x.toFixed(2)},${cp1y.toFixed(2)} ${cp2x.toFixed(2)},${cp2y.toFixed(2)} ${p2[0].toFixed(2)},${p2[1].toFixed(2)}`;
  }
  return d;
}

function renderSampleReportContent() {
  const legendEl = $('sample-chart-legend');
  const chartEl = $('sample-trend-chart');
  if (!legendEl || !chartEl) return;

  legendEl.innerHTML = AR_TREND.series
    .map((s) => (s.dash
      ? `<span class="ar-lg-item"><span class="ar-lg-dashed"></span>${esc(s.label)}</span>`
      : `<span class="ar-lg-item"><span class="ar-lg-line" style="background:${s.color};"></span>${esc(s.label)}</span>`))
    .join('');

  const W = 760;
  const H = 304;
  const padL = 52;
  const padR = 46;
  const padT = 42;
  const padB = 56;
  const pw = W - padL - padR;
  const ph = H - padT - padB;
  const ptsData = AR_TREND.points;
  const xs = ptsData.map((_, i) => padL + pw * (i / Math.max(ptsData.length - 1, 1)));
  const yOf = (v) => padT + ph * (1 - (v - 1) / 9);
  const y10 = yOf(10);
  const y8 = yOf(8);
  const y5 = yOf(5);
  const y1 = yOf(1);

  const gridLines = [2, 4, 6, 8, 10]
    .map((val) => {
      const yy = yOf(val);
      return `<line x1="${padL}" y1="${yy.toFixed(1)}" x2="${W - padR}" y2="${yy.toFixed(1)}" stroke="#EAEAEF" stroke-width="1"/>`
        + `<text x="${padL - 12}" y="${(yy + 4).toFixed(1)}" text-anchor="end" font-size="10.5" fill="#86868B" font-weight="500">${val}</text>`;
    })
    .join('');

  const primaryPts = ptsData.map((p, i) => [xs[i], yOf(p.overall)]);
  const primaryPath = catmullRomToBezier(primaryPts);
  const areaPath = `${primaryPath} L ${xs[xs.length - 1].toFixed(2)},${y1.toFixed(2)} L ${xs[0].toFixed(2)},${y1.toFixed(2)} Z`;

  const pathsSvg = AR_TREND.series
    .map((s) => {
      const pts = ptsData.map((p, i) => [xs[i], yOf(p[s.key])]);
      const pth = catmullRomToBezier(pts);
      const da = s.dash ? `stroke-dasharray="${s.dash}"` : '';
      const dots = pts
        .map(([px, py]) => {
          const r = s.key === 'overall' ? 5.2 : 3.4;
          const bw = s.key === 'overall' ? 2.3 : 1.8;
          return `<circle cx="${px.toFixed(1)}" cy="${py.toFixed(1)}" r="${r}" fill="#FFFFFF" stroke="${s.color}" stroke-width="${bw}"/>`;
        })
        .join('');
      return `<path d="${pth}" fill="none" stroke="${s.color}" stroke-width="${s.width}" stroke-linecap="round" stroke-linejoin="round" ${da}/>${dots}`;
    })
    .join('');

  const valueLabels = primaryPts
    .map(([px, py], i) => {
      const val = ptsData[i].overall.toFixed(1);
      const ly = py + ptsData[i].offset;
      return `<rect x="${(px - 17).toFixed(1)}" y="${(ly - 10).toFixed(1)}" width="34" height="16" rx="8" fill="#1D1D1F"/>`
        + `<text x="${px.toFixed(1)}" y="${(ly + 1.6).toFixed(1)}" text-anchor="middle" font-size="9.5" font-weight="600" fill="#FFFFFF">${val}</text>`;
    })
    .join('');

  const xShift = padL + pw * AR_TREND.shiftRatio;
  const shiftW = Math.max(152, AR_TREND.shiftLabel.length * 5.6 + 22);
  const shiftSvg = `<line x1="${xShift.toFixed(1)}" y1="${padT - 6}" x2="${xShift.toFixed(1)}" y2="${y1.toFixed(1)}" stroke="#5EA2EC" stroke-width="1.3" stroke-dasharray="4 3"/>`
    + `<rect x="${(xShift - shiftW / 2).toFixed(1)}" y="8" width="${shiftW.toFixed(1)}" height="22" rx="11" fill="#E8F2FF" stroke="#B8D6FA" stroke-width="1"/>`
    + `<text x="${xShift.toFixed(1)}" y="22.5" text-anchor="middle" font-size="9.5" font-weight="600" fill="#0055B3">${esc(AR_TREND.shiftLabel)}</text>`;

  const xLabels = ptsData
    .map((p, i) => {
      const cx = xs[i];
      const [cCol, cBg] = AR_EL_HEX[AR_EL_OF[p.can]];
      const [hCol, hBg] = AR_EL_HEX[AR_EL_OF[p.chi]];
      return `<text x="${cx.toFixed(1)}" y="${H - 30}" text-anchor="middle" font-size="13" font-weight="700" fill="#1D1D1F">${esc(p.year)}</text>`
        + `<rect x="${(cx - 42).toFixed(1)}" y="${H - 23}" width="40" height="17" rx="5.5" fill="${cBg}"/>`
        + `<text x="${(cx - 22).toFixed(1)}" y="${H - 11}" text-anchor="middle" font-size="9.5" font-weight="600" fill="${cCol}">${esc(p.can)}</text>`
        + `<rect x="${(cx + 2).toFixed(1)}" y="${H - 23}" width="40" height="17" rx="5.5" fill="${hBg}"/>`
        + `<text x="${(cx + 22).toFixed(1)}" y="${H - 11}" text-anchor="middle" font-size="9.5" font-weight="600" fill="${hCol}">${esc(p.chi)}</text>`;
    })
    .join('');

  chartEl.innerHTML = `<svg class="ar-trend-svg" viewBox="0 0 ${W} ${H}" width="100%" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="Biểu đồ nhịp lên xuống 5 năm 2027 đến 2031">
    <defs>
      <linearGradient id="arOverallGrad" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="#1D1D1F" stop-opacity="0.11"/>
        <stop offset="100%" stop-color="#1D1D1F" stop-opacity="0.00"/>
      </linearGradient>
    </defs>
    <rect x="${padL}" y="${y10.toFixed(1)}" width="${pw}" height="${(y8 - y10).toFixed(1)}" fill="rgba(40,167,69,0.045)" rx="4"/>
    <rect x="${padL}" y="${y5.toFixed(1)}" width="${pw}" height="${(y1 - y5).toFixed(1)}" fill="rgba(255,59,48,0.035)" rx="4"/>
    <path d="${areaPath}" fill="url(#arOverallGrad)"/>
    ${gridLines}
    <text x="${padL + 8}" y="${(y10 + 13).toFixed(1)}" font-size="9" font-weight="600" fill="#368D4D">Thuận lợi (8-10)</text>
    <text x="${padL + 8}" y="${(y8 + 13).toFixed(1)}" font-size="9" font-weight="500" fill="#8E8E93">Chuyển mình (5-7)</text>
    <text x="${padL + 8}" y="${(y1 - 7).toFixed(1)}" font-size="9" font-weight="600" fill="#C84B45">Phòng thủ (1-4)</text>
    ${shiftSvg}
    ${pathsSvg}
    ${valueLabels}
    ${xLabels}
  </svg>`;

  $('sample-summary-tbody').innerHTML = AR_TABLE_ROWS
    .map((r) => `
      <tr>
        <td><b>${esc(r.year)}</b></td>
        <td>${arCcPair(r.can, r.chi)}</td>
        <td><span class="ar-status-pill ar-status-pill-sm ar-tone-${esc(r.tone)}"><span class="ar-status-dot"></span>${esc(r.badge)}</span></td>
        <td>${esc(r.work)}</td>
        <td>${esc(r.love)}</td>
        <td>${esc(r.health)}</td>
      </tr>`)
    .join('');

  $('sample-strat-grid').innerHTML = AR_STRATEGIES
    .map((s) => `
      <div class="ar-card ar-strat-card">
        <div class="ar-strat-head">
          <span class="ar-area-icon ar-ic-${esc(s.tone)}">${AR_ICONS[s.icon]}</span>
          <span class="ar-strat-title">${esc(s.title)}</span>
        </div>
        <p class="ar-strat-text">${s.html}</p>
      </div>`)
    .join('');

  $('sample-score-bars').innerHTML = AR_2029_BARS
    .map((b) => `
      <div class="ar-score-row">
        <span class="ar-score-name">${esc(b.label)}</span>
        <div class="ar-score-track"><div class="ar-score-fill ${b.cls}" style="width:${b.value * 10}%;"></div></div>
        <span class="ar-score-val">${b.value.toFixed(1)}</span>
      </div>`)
    .join('');

  $('sample-areas-grid').innerHTML = AR_2029_AREAS
    .map((a) => `
      <div class="ar-area-card">
        <div class="ar-area-head">
          <span class="ar-area-icon ar-ic-${esc(a.tone)}">${AR_ICONS[a.icon]}</span>
          <span class="ar-area-title">${esc(a.title)}</span>
        </div>
        <ul class="ar-area-list">${a.bullets.map((li) => `<li>${li}</li>`).join('')}</ul>
      </div>`)
    .join('');

  $('sample-dos-list').innerHTML = AR_2029_DOS.map((x) => `<li>${esc(x)}</li>`).join('');
  $('sample-donts-list').innerHTML = AR_2029_DONTS.map((x) => `<li>${esc(x)}</li>`).join('');

  $('sample-months-grid').innerHTML = AR_2029_MONTHS
    .map((m) => `
      <div class="ar-month-chip m-${esc(m.state)}">
        <div class="ar-m-date">${esc(m.date)}</div>
        <div class="ar-m-cc">${arCcPair(m.can, m.chi)}</div>
        <div class="ar-m-desc">${esc(m.desc)}</div>
      </div>`)
    .join('');

  $('sample-daivan-list').innerHTML = AR_DAI_VAN
    .map((dv) => {
      const rowCls = dv.status === 'now' ? 'dv-now' : (dv.status === 'next' ? 'dv-next' : '');
      const pill = dv.status === 'now'
        ? '<span class="ar-dv-pill ar-dv-pill-now">Đang ở đây</span>'
        : (dv.status === 'next' ? '<span class="ar-dv-pill ar-dv-pill-next">Tiếp theo</span>' : '');
      return `
        <div class="ar-dv-row ${rowCls}">
          <span class="ar-dv-idx">${dv.idx}</span>
          <span>${arCcPair(dv.can, dv.chi)}</span>
          <span class="ar-dv-label">${esc(dv.title)}${pill}</span>
          <span class="ar-dv-desc">${esc(dv.desc)}</span>
        </div>`;
    })
    .join('');
}

function initSampleCarousel() {
  renderSampleReportContent();
  const showcase = $('report-showcase');
  const track = $('sample-carousel-track');
  const counter = $('sample-page-counter');
  const chromeEyebrow = $('sample-chrome-eyebrow');
  const progressBar = $('sample-progress-bar');
  const autoToggle = $('sample-auto-toggle');
  const autoLabel = $('sample-auto-label');
  const prevBtn = $('sample-prev');
  const nextBtn = $('sample-next');
  const tabs = Array.from(document.querySelectorAll('.sample-tab'));
  if (!showcase || !track || tabs.length === 0) return;

  const viewport = showcase.querySelector('.carousel-viewport');
  const slides = Array.from(track.querySelectorAll('.report-slide'));
  const total = tabs.length;
  const reducedMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  let current = 0;
  let direction = 1; // ping-pong: 0 -> 1 -> 2 -> 3 -> 4 -> 3 -> 2 -> 1 -> 0
  let inView = true;
  let hovering = false;
  let focusing = false;
  let userPaused = Boolean(reducedMotion);
  let touchPausedUntil = 0;
  let remainingMs = SAMPLE_DURATION_MS;
  let startedAt = 0;
  let timerId = null;

  showcase.style.setProperty('--sample-duration', `${SAMPLE_DURATION_MS}ms`);

  function syncViewportHeight() {
    if (!viewport || !slides[current]) return;
    if (window.innerWidth > 900) {
      // Lock desktop height to tallest slide so pricing below never shifts
      const maxH = slides.reduce((m, el) => Math.max(m, el.offsetHeight), 0);
      viewport.style.height = `${maxH}px`;
    } else {
      viewport.style.height = `${slides[current].offsetHeight}px`;
    }
  }

  function syncPagerButtons() {
    if (prevBtn) prevBtn.disabled = current <= 0;
    if (nextBtn) nextBtn.disabled = current >= total - 1;
  }

  function isPaused() {
    return userPaused || document.hidden || !inView || hovering || focusing || Date.now() < touchPausedUntil;
  }

  function updateBadge() {
    const paused = isPaused();
    showcase.classList.toggle('is-paused', paused);
    if (autoToggle) {
      autoToggle.classList.toggle('is-paused', userPaused);
      autoToggle.setAttribute('aria-pressed', userPaused ? 'true' : 'false');
      autoToggle.setAttribute('aria-label', userPaused ? 'Tiếp tục tự động chuyển trang' : 'Tạm dừng tự động chuyển trang');
    }
    if (autoLabel) {
      if (userPaused) autoLabel.textContent = 'Tiếp tục tự chuyển';
      else if (hovering || focusing || Date.now() < touchPausedUntil) autoLabel.textContent = 'Đang dừng để đọc';
      else autoLabel.textContent = 'Tạm dừng';
    }
  }

  function restartProgress() {
    progressBar.classList.remove('is-running');
    void progressBar.offsetWidth;
    if (!reducedMotion) {
      progressBar.style.setProperty('--sample-duration', `${SAMPLE_DURATION_MS}ms`);
      progressBar.classList.add('is-running');
    }
  }

  function scheduleNext(ms) {
    clearTimeout(timerId);
    timerId = null;
    if (isPaused()) return;
    startedAt = Date.now();
    remainingMs = ms;
    timerId = setTimeout(() => {
      if (current >= total - 1) direction = -1;
      else if (current <= 0) direction = 1;
      goTo(current + direction, false);
    }, ms);
  }

  function pauseTimer() {
    if (timerId) {
      remainingMs = Math.max(400, remainingMs - (Date.now() - startedAt));
      clearTimeout(timerId);
      timerId = null;
    }
    updateBadge();
  }

  function resumeTimer() {
    updateBadge();
    if (!isPaused() && !timerId) {
      scheduleNext(remainingMs);
    }
  }

  function goTo(index, userTriggered) {
    const next = Math.max(0, Math.min(total - 1, index));
    if (userTriggered) {
      // Honor user intent: stop auto-advance once they manually navigate
      userPaused = true;
      clearTimeout(timerId);
      timerId = null;
      if (next >= total - 1) direction = -1;
      else if (next <= 0) direction = 1;
    }
    current = next;
    track.style.transform = `translate3d(-${current * 100}%, 0, 0)`;
    syncViewportHeight();
    syncPagerButtons();
    if (counter) {
      counter.innerHTML = `<span class="ar-counter-word">Trang </span>0${current + 1} / 0${total}`;
    }
    if (chromeEyebrow && slides[current]) {
      chromeEyebrow.textContent = slides[current].dataset.eyebrow || '';
    }
    if (userTriggered && window.innerWidth <= 900) {
      const rect = showcase.getBoundingClientRect();
      if (rect.top < 66) {
        const targetY = Math.max(0, window.scrollY + rect.top - 68);
        window.scrollTo({ top: targetY, behavior: 'smooth' });
      }
    }
    tabs.forEach((btn, idx) => {
      const active = idx === current;
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-selected', active ? 'true' : 'false');
    });
    remainingMs = SAMPLE_DURATION_MS;
    if (userPaused) {
      progressBar.classList.remove('is-running');
      progressBar.style.width = '0%';
    } else {
      restartProgress();
    }
    updateBadge();
    if (!isPaused()) scheduleNext(SAMPLE_DURATION_MS);
  }

  if (autoToggle) {
    autoToggle.addEventListener('click', () => {
      userPaused = !userPaused;
      if (userPaused) {
        pauseTimer();
        progressBar.classList.remove('is-running');
        progressBar.style.width = '0%';
      } else {
        touchPausedUntil = 0;
        remainingMs = SAMPLE_DURATION_MS;
        restartProgress();
        updateBadge();
        scheduleNext(SAMPLE_DURATION_MS);
      }
    });
  }

  if (prevBtn) prevBtn.addEventListener('click', () => goTo(current - 1, true));
  if (nextBtn) nextBtn.addEventListener('click', () => goTo(current + 1, true));

  showcase.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowRight') {
      e.preventDefault();
      goTo(current + 1, true);
    } else if (e.key === 'ArrowLeft') {
      e.preventDefault();
      goTo(current - 1, true);
    } else if (e.key === 'Home') {
      e.preventDefault();
      goTo(0, true);
    } else if (e.key === 'End') {
      e.preventDefault();
      goTo(total - 1, true);
    }
  });

  tabs.forEach((btn) => {
    btn.addEventListener('click', () => {
      goTo(Number(btn.dataset.sampleIndex || 0), true);
    });
  });

  showcase.addEventListener('pointerenter', (e) => {
    if (e.pointerType === 'mouse') {
      hovering = true;
      pauseTimer();
    }
  });
  showcase.addEventListener('pointerleave', (e) => {
    if (e.pointerType === 'mouse') {
      hovering = false;
      resumeTimer();
    }
  });
  showcase.addEventListener('focusin', () => {
    focusing = true;
    pauseTimer();
  });
  showcase.addEventListener('focusout', () => {
    focusing = showcase.contains(document.activeElement);
    if (!focusing) resumeTimer();
  });

  let touchX = null;
  let touchResumeId = null;
  showcase.addEventListener('touchstart', (e) => {
    touchX = e.touches?.[0]?.clientX ?? null;
    touchPausedUntil = Date.now() + 8000;
    pauseTimer();
    clearTimeout(touchResumeId);
    touchResumeId = setTimeout(() => {
      touchPausedUntil = 0;
      resumeTimer();
    }, 8100);
  }, { passive: true });
  showcase.addEventListener('touchend', (e) => {
    if (touchX === null) return;
    const endX = e.changedTouches?.[0]?.clientX ?? touchX;
    const dx = endX - touchX;
    touchX = null;
    if (e.target.closest('.ar-chart-scroll') || e.target.closest('.ar-table-scroll')) return;
    if (Math.abs(dx) > 48) {
      const target = dx < 0 ? Math.min(total - 1, current + 1) : Math.max(0, current - 1);
      goTo(target, true);
    }
  }, { passive: true });

  document.addEventListener('visibilitychange', () => {
    if (document.hidden) pauseTimer();
    else resumeTimer();
  });

  if ('IntersectionObserver' in window) {
    inView = false;
    const io = new IntersectionObserver((entries) => {
      const entry = entries[0];
      inView = Boolean(entry && entry.isIntersecting);
      if (inView) resumeTimer();
      else pauseTimer();
    }, { threshold: 0.2 });
    io.observe(showcase);
  }

  window.addEventListener('resize', syncViewportHeight);
  syncViewportHeight();
  syncPagerButtons();
  requestAnimationFrame(syncViewportHeight);
  if (!userPaused) restartProgress();
  updateBadge();
  if (!isPaused()) scheduleNext(SAMPLE_DURATION_MS);
}

async function init() {
  bindEvents();
  initSampleCarousel();
  renderHourPicker();
  try {
    const cfg = await apiFetch('/api/config');
    state.config = cfg;
    state.serverOffsetMs = Date.parse(cfg.server_time_iso) - Date.now();
    renderBrandAndHero();
    renderProducts();
    renderFaqs();
    renderHourPicker();
    startCountdown();
    renderStats(cfg.stats);
    setInterval(refreshStats, 25000);

    const params = new URLSearchParams(window.location.search);
    const payReturn = params.get('payment');
    const returnOrderCode = params.get('order');
    if (payReturn && returnOrderCode) {
      if (payReturn === 'return') {
        showToast(`Đang đồng bộ thanh toán PayOS cho đơn ${returnOrderCode}...`);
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
