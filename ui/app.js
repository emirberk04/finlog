// FinLog web UI - plain JavaScript, no framework.
// Pages are switched with the part after # in the address (#/login, #/overview ...).

const API = "";            // same server as the API
const PAGE_SIZE = 20;

const state = { token: null, user: null, accounts: [], txPage: 0, filters: {}, lastTxId: null };
let pollTimer = null;

// ---------- small helpers ----------

const $ = (sel) => document.querySelector(sel);

function store(key, value) {
  try {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, value);
  } catch { /* private mode etc. */ }
}
function load(key) {
  try { return localStorage.getItem(key); } catch { return null; }
}

function esc(text) {
  return String(text ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function money(value, currency = "TRY") {
  return new Intl.NumberFormat("en-GB", { style: "currency", currency, currencyDisplay: "narrowSymbol" }).format(Number(value));
}

function shortDate(iso) {
  return new Date(iso).toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "numeric" });
}
function dateTime(iso) {
  return new Date(iso).toLocaleString("en-GB", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

const TYPE_LABEL = { DEPOSIT: "Money in", PAYMENT: "Payment", WITHDRAWAL: "Cash out" };
const accountById = (id) => state.accounts.find((a) => a.id === id);

function toast(text) {
  const t = $("#toast");
  t.textContent = text;
  t.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (t.hidden = true), 2600);
}

class ApiError extends Error {
  constructor(status, data) {
    super(data.error || "something went wrong");
    this.status = status;
    this.details = data.details || [];
  }
}

async function api(path, options = {}) {
  const headers = { "Content-Type": "application/json" };
  if (state.token) headers.Authorization = `Bearer ${state.token}`;
  let res;
  try {
    res = await fetch(API + path, { ...options, headers });
  } catch {
    throw new ApiError(0, { error: "The server is not reachable. Check your connection and try again." });
  }
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 && state.token) {
    logout("Your session ended, please log in again.");
    throw new ApiError(401, data);
  }
  if (!res.ok) throw new ApiError(res.status, data);
  return data;
}

// show field errors that come from the API (422 details) next to the inputs
function showErrors(form, err, generalEl) {
  form.querySelectorAll(".field-error").forEach((e) => (e.textContent = ""));
  form.querySelectorAll(".invalid").forEach((e) => e.classList.remove("invalid"));
  let shown = false;
  for (const d of err.details || []) {
    const slot = form.querySelector(`.field-error[data-for="${d.field}"]`);
    if (slot) {
      slot.textContent = d.problem.charAt(0).toUpperCase() + d.problem.slice(1);
      form.querySelector(`[name="${d.field}"]`)?.classList.add("invalid");
      shown = true;
    }
  }
  if (generalEl) generalEl.textContent = shown ? "" : err.message.charAt(0).toUpperCase() + err.message.slice(1);
}
function clearErrors(form, generalEl) {
  showErrors(form, { details: [] }, null);
  if (generalEl) generalEl.textContent = "";
}

// ---------- routing ----------

const APP_PAGES = ["overview", "transactions", "reports", "activity"];

function route() {
  const page = location.hash.replace(/^#\/?/, "").split("?")[0] || "";
  clearInterval(pollTimer);

  if (!state.token) {
    if (APP_PAGES.includes(page)) return (location.hash = "#/login");
    $("#app").hidden = true;
    $("#public").hidden = false;
    $("#page-landing").hidden = page !== "";
    $("#page-auth").hidden = !(page === "login" || page === "register");
    if (page === "login" || page === "register") setupAuth(page);
    document.title = "FinLog";
    return;
  }

  if (!APP_PAGES.includes(page)) return (location.hash = "#/overview");
  $("#public").hidden = true;
  $("#app").hidden = false;
  for (const p of APP_PAGES) $(`#page-${p}`).hidden = p !== page;
  document.querySelectorAll(".side-nav a").forEach((a) => a.classList.toggle("active", a.dataset.page === page));
  document.title = `${page.charAt(0).toUpperCase() + page.slice(1)} – FinLog`;
  ({ overview: showOverview, transactions: showTransactions, reports: showReports, activity: showActivity })[page]();
}
window.addEventListener("hashchange", route);

// ---------- login / register ----------

function setupAuth(mode) {
  const form = $("#authForm");
  form.dataset.mode = mode;
  form.reset();
  clearErrors(form, $("#authError"));
  const reg = mode === "register";
  $("#authTitle").textContent = reg ? "Create your account" : "Log in";
  $("#authSub").textContent = reg ? "You only need an e-mail and a password." : "Welcome back.";
  $("#nameField").hidden = !reg;
  $("#authBtn").textContent = reg ? "Create account" : "Log in";
  form.password.autocomplete = reg ? "new-password" : "current-password";
  $("#authSwitch").innerHTML = reg
    ? 'Already have an account? <a href="#/login">Log in</a>'
    : 'New here? <a href="#/register">Create an account</a>';
  (reg ? form.full_name : form.email).focus();
}

$("#authForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target;
  const reg = form.dataset.mode === "register";
  const body = { email: form.email.value, password: form.password.value };
  if (reg) body.full_name = form.full_name.value;
  $("#authBtn").disabled = true;
  try {
    const res = await api(reg ? "/api/auth/register" : "/api/auth/login", { method: "POST", body: JSON.stringify(body) });
    startSession(res.token, res.user);
    location.hash = "#/overview";
    if (reg) toast("Account created. Add your first money account to start.");
  } catch (err) {
    showErrors(form, err, $("#authError"));
  } finally {
    $("#authBtn").disabled = false;
  }
});

function startSession(token, user) {
  if (state.user && state.user.id !== user.id) resetScreens();
  state.token = token;
  state.user = user;
  store("finlog_token", token);
  $("#whoName").textContent = user.full_name;
  $("#whoEmail").textContent = user.email;
}

const TRACKER_EMPTY = '<p class="muted">Your last transaction will show up here, with each step it goes through.</p>';

// remove everything the last user saw, so the next user starts with a clean page
function resetScreens() {
  Object.assign(state, { accounts: [], txPage: 0, filters: {}, lastTxId: null });
  for (const id of ["#accounts", "#recent", "#txBody", "#activity", "#reportTotals", "#catBars", "#statusList", "#txDetail"]) $(id).innerHTML = "";
  $("#tracker").innerHTML = TRACKER_EMPTY;
  for (const f of ["#txForm", "#filterForm", "#reportForm", "#accountForm"]) { $(f).reset(); clearErrors($(f)); }
  for (const id of ["#txError", "#filterError", "#reportError"]) $(id).textContent = "";
}

function logout(message) {
  state.token = null;
  state.user = null;
  resetScreens();
  store("finlog_token", null);
  location.hash = "#/login";
  if (message) setTimeout(() => ($("#authError").textContent = message), 0);
}
$("#logoutBtn").addEventListener("click", () => logout());

// ---------- accounts ----------

async function loadAccounts() {
  state.accounts = await api("/api/accounts");
  const options = state.accounts.map((a) => `<option value="${a.id}">${esc(a.name)} (${a.currency})</option>`).join("");
  const keep = (sel, first) => {
    const el = $(sel);
    const v = el.value;
    el.innerHTML = first + options;
    if ([...el.options].some((o) => o.value === v)) el.value = v;
  };
  keep("#txAccount", "");
  keep("#fAccount", '<option value="">All accounts</option>');
  keep("#rAccount", '<option value="">All accounts</option>');
}

function renderAccounts() {
  const box = $("#accounts");
  if (state.accounts.length === 0) {
    box.innerHTML = `<div class="empty">You have no money account yet. Create one, for example "Main account", to start adding transactions.
      <div style="margin-top:12px"><button class="btn small" onclick="openAccountDialog()">Create an account</button></div></div>`;
    return;
  }
  box.innerHTML = state.accounts.map((a) => `
    <div class="account">
      <div class="name">${esc(a.name)}</div>
      <div class="bal">${money(a.balance, a.currency)}</div>
      <div class="cur">${a.currency} account</div>
    </div>`).join("");
}

function openAccountDialog() {
  const form = $("#accountForm");
  form.reset();
  clearErrors(form);
  $("#accountDialog").showModal();
  form.name.focus();
}
window.openAccountDialog = openAccountDialog;
$("#newAccountBtn").addEventListener("click", openAccountDialog);
$("#cancelAccount").addEventListener("click", () => $("#accountDialog").close());

$("#accountForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target;
  try {
    const acc = await api("/api/accounts", {
      method: "POST",
      body: JSON.stringify({ name: form.name.value, currency: form.currency.value, opening_balance: form.opening_balance.value || 0 }),
    });
    $("#accountDialog").close();
    await loadAccounts();
    $("#txAccount").value = acc.id;
    renderAccounts();
    toast(`Account "${acc.name}" created`);
  } catch (err) {
    showErrors(form, err);
    if (!err.details.length) toast(err.message);
  }
});

// ---------- overview ----------

async function showOverview() {
  $("#hello").textContent = `Hello, ${state.user.full_name.split(" ")[0]}`;
  await loadAccounts();
  renderAccounts();
  await refreshOverview();
  pollTimer = setInterval(refreshOverview, 2000);
}

async function refreshOverview() {
  const page = await api("/api/transactions?limit=6");
  $("#recent").innerHTML = ledgerTable(page.items, true);
  bindRows("#recent");
  const last = state.lastTxId ? page.items.find((t) => t.id === state.lastTxId) || page.items[0] : page.items[0];
  if (last) await renderTracker(last);
  else $("#tracker").innerHTML = TRACKER_EMPTY;
  // balances change when a pending one is processed
  if (page.items.some((t) => t.status !== "PENDING") && state.accounts.length) {
    const fresh = await api("/api/accounts");
    if (JSON.stringify(fresh) !== JSON.stringify(state.accounts)) {
      state.accounts = fresh;
      renderAccounts();
    }
  }
}

async function renderTracker(tx) {
  const logs = await api(`/api/transactions/${tx.id}/logs`);
  const acc = accountById(tx.account_id);
  const cur = acc ? acc.currency : "TRY";
  const sign = tx.type === "DEPOSIT" ? "+" : "−";
  const logOf = (ev) => logs.find((l) => l.event === ev);
  const created = logOf("CREATED");
  const result = logs.find((l) => l.source === "processor");
  const failed = logOf("FAILED");

  const steps = [];
  steps.push(`<li class="done"><b>Saved</b><span>${created ? dateTime(created.created_at) : ""}: stored as pending, event sent to Kafka</span></li>`);
  if (failed) {
    steps.push(`<li class="bad"><b>Could not be sent</b><span>${esc(failed.message)}</span></li>`);
  } else if (tx.status === "PENDING") {
    steps.push(`<li class="wait"><b>Waiting for the processor</b><span>The Kafka consumer will check the balance</span></li>`);
    steps.push(`<li><b>Logged</b><span>The result will be written to the log</span></li>`);
  } else {
    const ok = tx.status === "COMPLETED";
    steps.push(`<li class="${ok ? "done" : "bad"}"><b>${ok ? "Completed" : "Rejected"}</b><span>${tx.processed_at ? dateTime(tx.processed_at) + ": " : ""}${ok ? "balance updated" : esc(tx.reject_reason || "")}</span></li>`);
    steps.push(result
      ? `<li class="done"><b>Logged</b><span>${dateTime(result.created_at)}: written by the log writer</span></li>`
      : `<li class="wait"><b>Logging</b><span>The log message is on its way through Kafka</span></li>`);
  }
  $("#tracker").innerHTML = `
    <div class="t-amount ${tx.type === "DEPOSIT" ? "in" : "out"}">${sign}${money(tx.amount, cur)}</div>
    <div class="t-desc">${TYPE_LABEL[tx.type]}, ${esc(tx.description || tx.category)}${acc ? ", " + esc(acc.name) : ""}</div>
    <ol class="track">${steps.join("")}</ol>`;
}

$("#txForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target;
  clearErrors(form, $("#txError"));
  if (!state.accounts.length) {
    $("#txError").textContent = "Create a money account first.";
    return;
  }
  const amount = form.amount.value.trim().replace(",", ".");
  try {
    const tx = await api("/api/transactions", {
      method: "POST",
      body: JSON.stringify({
        account_id: Number(form.account_id.value),
        type: form.type.value,
        amount: amount || 0,
        category: form.category.value,
        description: form.description.value,
      }),
    });
    state.lastTxId = tx.id;
    form.amount.value = "";
    form.description.value = "";
    toast("Transaction saved");
    await refreshOverview();
  } catch (err) {
    showErrors(form, err, $("#txError"));
    if (err.status === 503) await refreshOverview();
  }
});

// ---------- ledger table (used on overview and transactions) ----------

function ledgerTable(items, compact = false) {
  if (!items.length) {
    return `<table class="ledger"><tbody><tr class="empty-row"><td>No transactions yet.</td></tr></tbody></table>`;
  }
  const rows = items.map((t) => {
    const acc = accountById(t.account_id);
    const cur = acc ? acc.currency : "TRY";
    const isIn = t.type === "DEPOSIT";
    const struck = t.status === "REJECTED" || t.status === "FAILED";
    return `<tr data-id="${t.id}" class="${struck ? "struck" : ""}" tabindex="0">
      <td class="date">${shortDate(t.created_at)}</td>
      ${compact ? "" : `<td>${esc(acc ? acc.name : "")}</td>`}
      <td class="details"><b>${esc(t.description || TYPE_LABEL[t.type])}</b><span>${TYPE_LABEL[t.type]}, ${esc(t.category)}</span></td>
      <td class="num in">${isIn ? money(t.amount, cur) : ""}</td>
      <td class="num out">${isIn ? "" : money(t.amount, cur)}</td>
      <td><span class="status ${t.status}">${t.status.charAt(0) + t.status.slice(1).toLowerCase()}</span></td>
    </tr>`;
  }).join("");
  if (!compact) return rows;
  return `<table class="ledger"><thead><tr><th>Date</th><th>Details</th><th class="num">In</th><th class="num">Out</th><th>Status</th></tr></thead><tbody>${rows}</tbody></table>`;
}

function bindRows(container) {
  $(container).querySelectorAll("tr[data-id]").forEach((tr) => {
    tr.onclick = () => openTx(Number(tr.dataset.id));
    tr.onkeydown = (e) => { if (e.key === "Enter") openTx(Number(tr.dataset.id)); };
  });
}

async function openTx(id) {
  const [tx, logs] = await Promise.all([api(`/api/transactions/${id}`), api(`/api/transactions/${id}/logs`)]);
  const acc = accountById(tx.account_id);
  const cur = acc ? acc.currency : "TRY";
  $("#txTitle").textContent = `Transaction #${tx.id}`;
  $("#txDetail").innerHTML = `
    <dl class="detail-list">
      <dt>Amount</dt><dd class="amount ${tx.type === "DEPOSIT" ? "in" : "out"}"><b>${money(tx.amount, cur)}</b></dd>
      <dt>Type</dt><dd>${TYPE_LABEL[tx.type]}</dd>
      <dt>Account</dt><dd>${esc(acc ? acc.name : tx.account_id)}</dd>
      <dt>Category</dt><dd>${esc(tx.category)}</dd>
      <dt>Description</dt><dd>${esc(tx.description) || "<span class='muted'>none</span>"}</dd>
      <dt>Status</dt><dd><span class="status ${tx.status}">${tx.status}</span>${tx.reject_reason ? `<div class="muted small-text">${esc(tx.reject_reason)}</div>` : ""}</dd>
      <dt>Created</dt><dd>${dateTime(tx.created_at)}</dd>
      <dt>Processed</dt><dd>${tx.processed_at ? dateTime(tx.processed_at) : "<span class='muted'>not yet</span>"}</dd>
    </dl>
    <h2 style="margin-bottom:12px">Log</h2>
    <ol class="track">${logs.map((l) => `<li class="${l.event === "REJECTED" || l.event === "FAILED" ? "bad" : "done"}"><b>${l.event.charAt(0) + l.event.slice(1).toLowerCase()}</b><span>${dateTime(l.created_at)}, by ${esc(l.source)}: ${esc(l.message)}</span></li>`).join("")}</ol>`;
  $("#txDialog").showModal();
}
$("#closeTx").addEventListener("click", () => $("#txDialog").close());

// ---------- transactions page ----------

async function showTransactions() {
  await loadAccounts();
  state.txPage = 0;
  await loadTxPage();
}

async function loadTxPage() {
  const params = new URLSearchParams({ limit: PAGE_SIZE, offset: state.txPage * PAGE_SIZE, ...state.filters });
  try {
    const page = await api("/api/transactions?" + params);
    $("#filterError").textContent = "";
    $("#txBody").innerHTML = page.items.length
      ? ledgerTable(page.items)
      : `<tr class="empty-row"><td colspan="6">${Object.keys(state.filters).length ? "No transactions match these filters." : "No transactions yet. Add one on the Overview page."}</td></tr>`;
    bindRows("#txBody");
    const from = page.total ? page.offset + 1 : 0;
    $("#pageInfo").textContent = `${from}–${page.offset + page.items.length} of ${page.total}`;
    $("#prevPage").disabled = state.txPage === 0;
    $("#nextPage").disabled = page.offset + page.items.length >= page.total;
  } catch (err) {
    $("#filterError").textContent = err.details.length ? err.details.map((d) => `${d.field}: ${d.problem}`).join(", ") : err.message;
  }
}

$("#filterForm").addEventListener("submit", (e) => {
  e.preventDefault();
  state.filters = {};
  for (const [k, v] of new FormData(e.target)) if (v) state.filters[k] = v.replace(",", ".");
  state.txPage = 0;
  loadTxPage();
});
$("#filterForm").addEventListener("reset", () => {
  state.filters = {};
  state.txPage = 0;
  setTimeout(loadTxPage, 0);
});
$("#prevPage").addEventListener("click", () => { state.txPage--; loadTxPage(); });
$("#nextPage").addEventListener("click", () => { state.txPage++; loadTxPage(); });

// ---------- reports page ----------

async function showReports() {
  await loadAccounts();
  await loadReport();
}

async function loadReport() {
  const form = $("#reportForm");
  const params = new URLSearchParams();
  for (const [k, v] of new FormData(form)) if (v) params.set(k, v);
  const acc = accountById(Number(params.get("account_id")));
  const currencies = [...new Set(state.accounts.map((a) => a.currency))];
  const cur = acc ? acc.currency : currencies.length === 1 ? currencies[0] : null;
  const fmt = (v) => (cur ? money(v, cur) : Number(v).toFixed(2));
  try {
    const s = await api("/api/reports/summary?" + params);
    $("#reportError").textContent = cur ? "" : "Your accounts use different currencies, so totals are shown without a currency. Pick one account for exact totals.";
    $("#reportTotals").innerHTML = `
      <div><span>Money in</span><b class="in">${fmt(s.total_deposit)}</b></div>
      <div><span>Money out</span><b class="out">${fmt(Number(s.total_withdrawal) + Number(s.total_payment))}</b></div>
      <div><span>Net</span><b>${fmt(s.net)}</b></div>`;
    const cats = Object.entries(s.spending_by_category).sort((a, b) => b[1] - a[1]);
    const max = Math.max(...cats.map((c) => Number(c[1])), 1);
    $("#catBars").innerHTML = cats.length
      ? cats.map(([c, v]) => `<div class="bar"><span>${esc(c)}</span><div class="track-bg"><div class="fill" style="width:${(Number(v) / max) * 100}%"></div></div><span class="v">${fmt(v)}</span></div>`).join("")
      : `<p class="muted">No spending in this period.</p>`;
    const st = Object.entries(s.count_by_status);
    $("#statusList").innerHTML = st.length
      ? st.map(([k, v]) => `<div class="status-row"><span class="status ${k}">${k.charAt(0) + k.slice(1).toLowerCase()}</span><b>${v}</b></div>`).join("")
      : `<p class="muted">No transactions in this period.</p>`;
  } catch (err) {
    $("#reportError").textContent = err.message;
  }
}
$("#reportForm").addEventListener("submit", (e) => { e.preventDefault(); loadReport(); });

// ---------- kafka activity page ----------

async function showActivity() {
  await loadActivity();
  pollTimer = setInterval(loadActivity, 2000);
}

async function loadActivity() {
  const a = await api("/api/messaging/activity");
  $("#activity").innerHTML = a.messages.length
    ? a.messages.map((m) => `<li>
        <span class="time">${new Date(m.time).toLocaleTimeString("en-GB")}</span>
        <span class="dir ${m.direction}">${m.direction === "sent" ? "Sent" : "Received"}</span>
        <span class="topic">${esc(m.topic)}</span>
        <code>${esc(JSON.stringify(m.value))}</code></li>`).join("")
    : `<li class="none-li"><span class="none">No messages yet. Add a transaction on the Overview page and watch it go through Kafka here.</span></li>`;
}

// ---------- health (shown in the sidebar) ----------

async function loadHealth() {
  try {
    const h = await (await fetch(API + "/health")).json();
    const item = (name, v) => `<div><span class="dot ${v === "ok" ? "" : "down"}"></span>${name} ${v === "ok" ? "working" : "down"}</div>`;
    $("#health").innerHTML = item("Database", h.database) + item("Kafka", h.kafka);
  } catch {
    $("#health").innerHTML = `<div><span class="dot down"></span>Server not reachable</div>`;
  }
}
setInterval(loadHealth, 15000);

// ---------- start ----------

(async function start() {
  const token = load("finlog_token");
  if (token) {
    state.token = token;
    try {
      const user = await api("/api/auth/me");
      startSession(token, user);
    } catch {
      state.token = null;
      store("finlog_token", null);
    }
  }
  loadHealth();
  route();
})();
