const API_BASE = window.BAKEBOARD_CONFIG?.apiBase || "https://bakeboard-api-uxuq.onrender.com";
const STUDIO_NAME = window.BAKEBOARD_CONFIG?.studioName || "BakeBoard";
const STUDIO_TAG = window.BAKEBOARD_CONFIG?.tagline || "ORDER & PREP LEDGER";

document.title = `${STUDIO_NAME} — Order & Prep Ledger`;
const tagEl = document.getElementById("studio-tag");
const headingEl = document.getElementById("studio-heading");
if (tagEl) tagEl.textContent = STUDIO_TAG;
if (headingEl) headingEl.textContent = STUDIO_NAME;
document.querySelectorAll(".receipt-brand").forEach((el, idx) => {
  if (idx === 0) el.textContent = STUDIO_NAME.toUpperCase();
});
let orders = [];
let activeDraftInvoice = null;
let isSyncing = false;

// 0. SET LIVE DYNAMIC DATES (HEADER PILL + 4 SCHEDULE LANES)
function renderLiveDates() {
  const days = ["SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"];
  const months = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"];
  const now = new Date();

  const headerPill = document.getElementById("today-label");
  if (headerPill) {
    headerPill.textContent = `${days[now.getDay()]} • ${months[now.getMonth()]} ${now.getDate()} • LIVE`;
  }

  const laneDates = document.querySelectorAll(".lane-date");
  laneDates.forEach((el, idx) => {
    const d = new Date(now);
    d.setDate(now.getDate() + idx);
    el.textContent = `${months[d.getMonth()]} ${d.getDate()}`;
  });
}

// 1. FETCH ORDERS FROM PYTHON + TURSO
async function loadOrders(silent = false) {
  try {
    const response = await fetch(`${API_BASE}/api/orders`);
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const latestOrders = await response.json();

    if (JSON.stringify(latestOrders) !== JSON.stringify(orders)) {
      orders = latestOrders;
      renderBoard();
    }
  } catch (err) {
    console.error("Backend connection failed:", err);
    if (!silent) {
      document.getElementById("needs-action-list").innerHTML =
        `<p class="empty-state">⚠️ Waking up server... will auto-refresh shortly.</p>`;
    }
  }
}

// 2. BUILD STUDIO CARD HTML
function createOrderCard(order, index) {
  const isPaid = order.status === "CONFIRMED";
  const isPastCutoff = order.status === "PAST_CUTOFF";

  let statusClass = "";
  if (order.status === "AWAITING_PAYMENT") statusClass = "unpaid";
  if (isPastCutoff) statusClass = "past-cutoff";

  const footerAction = isPaid
    ? `<span class="status-pill">PAID ✓</span>`
    : `
      <div class="btn-group" onclick="event.stopPropagation()">
        <button onclick="copyReminder('${order.id}')">COPY NUDGE</button>
        <button class="btn-confirm" onclick="markPaid('${order.id}')">MARK PAID ✓</button>
      </div>
    `;

  return `
    <div class="order-card ${statusClass}" onclick="openTicket('${order.id}')">
      <div class="card-meta-top">
        <span>NO. 0${index + 1}</span>
        <span>${order.customerHandle}</span>
      </div>

      <div class="card-visual">
        <img class="cake-thumb" src="${order.imageUrl}" alt="Cake reference" />
        <div>
          <div class="cake-title">${order.cakeSpecs}</div>
          <div class="cake-inscription">"${order.cakeText}"</div>
        </div>
      </div>

      <div class="spec-strip">
        <span>${order.deliveryLocation.toUpperCase()}</span>
        <span>${order.deliveryTime}</span>
      </div>

      <div class="card-bottom">
        <span class="price-mono">₹${order.price}</span>
        ${footerAction}
      </div>
    </div>
  `;
}

// 3. RENDER ALL ORDERS INTO COLUMNS
function renderBoard() {
  const containers = {
    needsAction: document.getElementById("needs-action-list"),
    today: document.getElementById("queue-today"),
    tomorrow: document.getElementById("queue-tomorrow"),
    day2: document.getElementById("queue-day2"),
    day3: document.getElementById("queue-day3"),
    pastCutoff: document.getElementById("past-cutoff-list")
  };

  Object.values(containers).forEach(el => (el.innerHTML = ""));
  let cutoffCount = 0;
  let pastCount = 0;

  orders.forEach((order, idx) => {
    const cardHtml = createOrderCard(order, idx);

    if (order.status === "AWAITING_PAYMENT") {
      containers.needsAction.innerHTML += cardHtml;
      cutoffCount++;
    } else if (order.status === "PAST_CUTOFF") {
      containers.pastCutoff.innerHTML += cardHtml;
      pastCount++;
    } else if (order.status === "CONFIRMED") {
      if (order.dayOffset === 0) containers.today.innerHTML += cardHtml;
      if (order.dayOffset === 1) containers.tomorrow.innerHTML += cardHtml;
      if (order.dayOffset === 2) containers.day2.innerHTML += cardHtml;
      if (order.dayOffset === 3) containers.day3.innerHTML += cardHtml;
    }
  });

  document.getElementById("cutoff-count").textContent = cutoffCount;
  document.getElementById("past-count").textContent = pastCount;

  if (!containers.needsAction.innerHTML) {
    containers.needsAction.innerHTML = `<p class="empty-state">NO UNPAID CUTOFF ORDERS TODAY.</p>`;
  }
  ["today", "tomorrow", "day2", "day3"].forEach(key => {
    if (!containers[key].innerHTML) {
      containers[key].innerHTML = `<p class="empty-state">NO CONFIRMED CAKES.</p>`;
    }
  });
}

// 4. BACKEND ACTIONS
async function markPaid(orderId) {
  const target = orders.find(o => o.id === orderId);
  if (!target) return;

  // Move card on screen immediately so there is zero perceived lag
  const previousStatus = target.status;
  target.status = "CONFIRMED";
  renderBoard();

  try {
    const res = await fetch(`${API_BASE}/api/orders/${orderId}/confirm`, {
      method: "PATCH"
    });
    if (!res.ok) {
      target.status = previousStatus;
      renderBoard();
      const errText = await res.text();
      alert(`Mark Paid failed (${res.status}): ${errText}`);
      return;
    }
    await loadOrders();
  } catch (err) {
    target.status = previousStatus;
    renderBoard();
    alert(`Network error while marking paid: ${err.message}`);
  }
}

function copyReminder(orderId) {
  const order = orders.find(o => o.id === orderId);
  if (!order) return;

  const message = `Hi! Just a quick reminder to complete your GPay of ₹${order.price} today so I can confirm your ${order.cakeSpecs} order for ${order.deliveryTime} (${order.deliveryLocation}).`;

  navigator.clipboard.writeText(message).then(() => {
    alert(`Copied reminder for ${order.customerHandle}:\n\n"${message}"`);
  });
}

// 5. OPEN / CLOSE THERMAL RECEIPT SLIP
function openTicket(orderId) {
  const order = orders.find(o => o.id === orderId);
  if (!order) return;

  document.getElementById("ticket-id").textContent = `ORDER ID • ${order.id.toUpperCase()}`;
  document.getElementById("ticket-img").src = order.imageUrl;
  document.getElementById("ticket-title").textContent = order.cakeSpecs;
  document.getElementById("ticket-price").textContent = `₹${order.price}`;
  document.getElementById("ticket-status-stamp").textContent =
    order.status === "CONFIRMED" ? "CONFIRMED • PAID" : "AWAITING GPAY";

  document.getElementById("ticket-details").innerHTML = `
    <div class="receipt-row"><span>CLIENT</span><span>${order.customerHandle}</span></div>
    <div class="receipt-row"><span>INSCRIPTION</span><span>"${order.cakeText}"</span></div>
    <div class="receipt-row"><span>LOCATION</span><span>${order.deliveryLocation}</span></div>
    <div class="receipt-row"><span>DELIVERY TIME</span><span>${order.deliveryTime}</span></div>
  `;

  document.getElementById("ticket-modal").classList.remove("hidden");
}

function closeTicket() {
  document.getElementById("ticket-modal").classList.add("hidden");
}

// 6. LOAD ACTIVE INSTAGRAM INQUIRIES & INVOICE PREVIEW
let lastThreadsSnapshot = "";

async function loadThreads(silent = false) {
  try {
    const res = await fetch(`${API_BASE}/api/threads`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const threads = await res.json();

    const snapshot = JSON.stringify(threads);
    if (snapshot === lastThreadsSnapshot && silent) return;
    lastThreadsSnapshot = snapshot;

    const container = document.getElementById("dm-threads-list");
    document.getElementById("inbox-count").textContent = threads.length;

    if (!threads.length) {
      container.innerHTML = `<p class="empty-state">NO ACTIVE CLIENT INQUIRIES YET.</p>`;
      return;
    }

    container.innerHTML = threads.map(t => {
      const recent = t.messages.slice(-10).map(m => {
        const isBaker = m.sender === "Baker";
        const label = isBaker ? "You" : "Client";
        const imgTag = m.imageUrl
          ? `<div style="margin-top: 4px;"><img src="${m.imageUrl}" alt="Reference" style="width: 56px; height: 56px; object-fit: cover; border-radius: 4px; border: 1px solid #ddd;" /></div>`
          : "";
        return `
          <div style="font-size: 12px; line-height: 1.4; padding: 5px 8px; margin-bottom: 5px; border-radius: 4px; background: ${isBaker ? "#f3f1ed" : "#ffffff"}; border: 1px solid #e6e2da;">
            <strong style="font-size: 11px; color: ${isBaker ? "#666" : "#111"};">${label}:</strong>
            <span>${m.text || ""}</span>
            ${imgTag}
          </div>
        `;
      }).join("");

      return `
        <div class="order-card">
          <div class="card-meta-top">
            <span>CLIENT INQUIRY</span>
            <span>${t.handle}</span>
          </div>
          <div style="margin: 10px 0; max-height: 165px; overflow-y: auto; padding-right: 2px;">${recent}</div>
          <div class="card-bottom">
            <span class="mono" style="font-size:11px; color:#666;">${t.messages.length} MSGS</span>
            <button class="btn-confirm" id="inv-btn-${t.customerId}" onclick="openInvoicePreview('${t.customerId}')">
              GENERATE INVOICE
            </button>
          </div>
        </div>
      `;
    }).join("");
  } catch (err) {
    if (!silent) console.error("Failed to load inquiries:", err);
  }
}

async function openInvoicePreview(customerId) {
  const btn = document.getElementById(`inv-btn-${customerId}`);
  if (btn) {
    btn.disabled = true;
    btn.textContent = "EXTRACTING...";
  }
  try {
    const res = await fetch(`${API_BASE}/api/threads/${customerId}/preview-invoice`, {
      method: "POST"
    });
    const draft = await res.json();
    if (draft.error) {
      alert(draft.error);
      return;
    }

    activeDraftInvoice = draft;
    document.getElementById("inv-handle").textContent = `CLIENT • ${draft.handle.toUpperCase()}`;
    document.getElementById("inv-img").src = draft.imageUrl;
    document.getElementById("inv-specs").value = draft.cakeSpecs || "";
    document.getElementById("inv-text").value = draft.cakeText || "";
    document.getElementById("inv-location").value = draft.deliveryLocation || "";
    document.getElementById("inv-time").value = draft.deliveryTime || "";
    document.getElementById("inv-price").value = draft.price || 0;

    document.getElementById("invoice-modal").classList.remove("hidden");
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "GENERATE INVOICE";
    }
  }
}

function closeInvoiceModal() {
  document.getElementById("invoice-modal").classList.add("hidden");
  activeDraftInvoice = null;
}

async function confirmAndSendInvoice() {
  if (!activeDraftInvoice) return;
  const sendBtn = document.getElementById("confirm-send-btn");
  sendBtn.disabled = true;
  sendBtn.textContent = "SENDING TO INSTAGRAM...";

  const payload = {
    ...activeDraftInvoice,
    cakeSpecs: document.getElementById("inv-specs").value,
    cakeText: document.getElementById("inv-text").value,
    deliveryLocation: document.getElementById("inv-location").value,
    deliveryTime: document.getElementById("inv-time").value,
    price: Number(document.getElementById("inv-price").value) || 0
  };

  try {
    const res = await fetch(`${API_BASE}/api/threads/${payload.customerId}/send-invoice`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    const data = await res.json();
    if (data.status === "sent") {
      closeInvoiceModal();
      await loadThreads();
      await loadOrders();
    } else {
      alert("Failed to send invoice: " + JSON.stringify(data));
    }
  } finally {
    sendBtn.disabled = false;
    sendBtn.textContent = "CONFIRM & SEND TO DM ↗";
  }
}

// 7. BACKGROUND AUTO-REFRESH (EVERY 12 SECONDS)
function startAutoRefresh() {
  setInterval(async () => {
    const paymentModalOpen = !document.getElementById("payment-modal").classList.contains("hidden");
    if (document.hidden || isSyncing || activeDraftInvoice || paymentModalOpen) return;

    isSyncing = true;
    try {
      renderLiveDates();
      await Promise.all([loadThreads(true), loadOrders(true)]);
    } finally {
      isSyncing = false;
    }
  }, 12000);

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && !activeDraftInvoice) {
      renderLiveDates();
      loadThreads(true);
      loadOrders(true);
    }
  });
}

// 8. EDITABLE PAYMENT LINK SETTINGS
async function openPaymentSettings() {
  const modal = document.getElementById("payment-modal");
  const input = document.getElementById("payment-link-input");
  input.value = "Loading...";
  modal.classList.remove("hidden");

  try {
    const res = await fetch(`${API_BASE}/api/settings/payment-link`);
    const data = await res.json();
    input.value = data.paymentLink || "";
  } catch (err) {
    input.value = "";
    alert("Could not load payment link.");
  }
}

function closePaymentSettings() {
  document.getElementById("payment-modal").classList.add("hidden");
}

async function savePaymentSettings() {
  const btn = document.getElementById("save-payment-btn");
  const paymentLink = document.getElementById("payment-link-input").value.trim();
  if (!paymentLink) {
    alert("Please enter a valid UPI link or Razorpay URL.");
    return;
  }

  btn.disabled = true;
  btn.textContent = "SAVING...";
  try {
    const res = await fetch(`${API_BASE}/api/settings/payment-link`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ paymentLink })
    });
    if (res.ok) {
      closePaymentSettings();
    } else {
      alert("Failed to save payment link.");
    }
  } finally {
    btn.disabled = false;
    btn.textContent = "SAVE PAYMENT LINK ✓";
  }
}

renderLiveDates();
loadThreads();
loadOrders();
startAutoRefresh();