"use strict";

const POLL_MS = 20000;
const SIGNIFICANT_MIN = 5; // keep in sync with backend FLY_SIGNIFICANT

let lastAlertId = 0;       // highest alert id we have already surfaced
let firstLoad = true;
let nextCheckTs = null;

const $ = (id) => document.getElementById(id);

/* ----------------------------- helpers ----------------------------- */
const FA_DIGITS = ["۰", "۱", "۲", "۳", "۴", "۵", "۶", "۷", "۸", "۹"];
const toFa = (n) =>
  String(n).replace(/\d/g, (d) => FA_DIGITS[+d]);

function airportLocal(epoch, offsetSec) {
  // Render the time as it is at the airport (epoch is UTC, offset in seconds).
  if (!epoch) return null;
  const d = new Date((epoch + (offsetSec || 0)) * 1000);
  const hh = String(d.getUTCHours()).padStart(2, "0");
  const mm = String(d.getUTCMinutes()).padStart(2, "0");
  return `${hh}:${mm}`;
}

function relativeFa(epoch) {
  if (!epoch) return "";
  const diff = Math.round((Date.now() / 1000 - epoch));
  const abs = Math.abs(diff);
  const fut = diff < 0;
  let txt;
  if (abs < 60) txt = "چند لحظه";
  else if (abs < 3600) txt = `${toFa(Math.round(abs / 60))} دقیقه`;
  else if (abs < 86400) txt = `${toFa(Math.round(abs / 3600))} ساعت`;
  else txt = `${toFa(Math.round(abs / 86400))} روز`;
  return fut ? `${txt} دیگر` : `${txt} پیش`;
}

function delayInfo(seconds) {
  // returns {cls, text, icon}
  if (seconds === null || seconds === undefined)
    return { cls: "unknown", text: "وضعیت زمان نامشخص", icon: "•" };
  const min = Math.round(seconds / 60);
  if (min >= SIGNIFICANT_MIN)
    return { cls: "delay", text: `تاخیر ${toFa(min)} دقیقه`, icon: "⏱" };
  if (min <= -SIGNIFICANT_MIN)
    return { cls: "early", text: `تعجیل ${toFa(Math.abs(min))} دقیقه (زودتر)`, icon: "⚡" };
  return { cls: "ontime", text: "سر وقت", icon: "✓" };
}

const STATE_LABEL = {
  scheduled: "زمان‌بندی‌شده",
  departed: "بلند شد",
  airborne: "در حال پرواز",
  arrived: "نشست",
  canceled: "لغو شد",
  error: "خطا در دریافت",
  notfound: "یافت نشد",
  unknown: "نامشخص",
};

/* ----------------------------- rendering ----------------------------- */
function flightCard(f) {
  const s = f.snapshot;
  const num = f.number;
  if (!s) {
    return `<div class="card state-scheduled">
      <div class="card-head">
        <div><div class="flight-no">${num}</div><div class="airline">در حال دریافت اطلاعات…</div></div>
        <button class="remove-btn" data-remove="${num}" title="حذف">✕</button>
      </div>
      <div class="route"><div class="path"><span class="line"></span></div></div>
    </div>`;
  }
  return renderSnapshot(s, num, false);
}

function renderSnapshot(s, num, isHistory) {
  const o = s.origin || {};
  const d = s.destination || {};
  const state = s.state || "unknown";
  const di = delayInfo(s.arr_delay);

  const depActual = airportLocal(s.eff_dep, o.offset);
  const depSched = airportLocal(s.sched_dep, o.offset);
  const arrActual = airportLocal(s.eff_arr, d.offset);
  const arrSched = airportLocal(s.sched_arr, d.offset);

  const depChanged = s.sched_dep && s.eff_dep && s.eff_dep !== s.sched_dep;
  const arrChanged = s.sched_arr && s.eff_arr && s.eff_arr !== s.sched_arr;

  const removeBtn = isHistory
    ? ""
    : `<button class="remove-btn" data-remove="${num}" title="حذف از لیست">✕</button>`;

  const errFoot = s.error
    ? `<span class="err">⚠ ${s.error}</span>`
    : `<span>آخرین بررسی: ${relativeFa(s.updated_at)}</span>`;

  return `<div class="card state-${state}">
    <div class="card-head">
      <div>
        <div class="flight-no">${s.number || num}</div>
        <div class="airline">${s.airline || "—"}${s.aircraft ? " · " + s.aircraft : ""}</div>
      </div>
      <div style="display:flex;gap:8px;align-items:center">
        <span class="badge ${state}">${STATE_LABEL[state] || state}</span>
        ${removeBtn}
      </div>
    </div>

    <div class="route">
      <div class="endpoint">
        <div class="iata">${o.iata || "—"}</div>
        <div class="city">${o.city || o.name || ""}</div>
      </div>
      <div class="path">
        <span class="line"></span><span class="plane">✈</span><span class="line"></span>
      </div>
      <div class="endpoint">
        <div class="iata">${d.iata || "—"}</div>
        <div class="city">${d.city || d.name || ""}</div>
      </div>
    </div>

    <div class="times">
      <div class="time-box">
        <div class="label"><span>🛫 بلند شدن</span></div>
        <div class="clock ${depChanged ? "changed" : ""}">${depActual || "—:—"}</div>
        ${depChanged ? `<div class="sched">برنامه: ${depSched}</div>` : ""}
      </div>
      <div class="time-box">
        <div class="label"><span>🛬 رسیدن</span></div>
        <div class="clock ${arrChanged ? "changed" : ""}">${arrActual || "—:—"}</div>
        ${arrChanged ? `<div class="sched">برنامه: ${arrSched}</div>` : ""}
      </div>
    </div>

    <div class="delay-chip ${di.cls}"><span>${di.icon}</span><span>${di.text}</span></div>

    <div class="card-foot">${errFoot}<span>${s.demo ? "دمو" : ""}</span></div>
  </div>`;
}

function render(state) {
  const flights = state.flights || [];
  const board = $("board");
  const empty = $("boardEmpty");

  if (flights.length === 0) {
    board.innerHTML = "";
    board.appendChild(empty);
  } else {
    board.innerHTML = flights
      .sort((a, b) => (a.number > b.number ? 1 : -1))
      .map(flightCard)
      .join("");
  }

  // stats
  let air = 0, delayed = 0;
  flights.forEach((f) => {
    const s = f.snapshot;
    if (!s) return;
    if (s.state === "airborne") air++;
    if (s.arr_delay !== null && s.arr_delay !== undefined && s.arr_delay >= SIGNIFICANT_MIN * 60) delayed++;
  });
  $("statTotal").textContent = toFa(flights.length);
  $("statAir").textContent = toFa(air);
  $("statDelay").textContent = toFa(delayed);

  // history
  const hist = state.history || [];
  const hw = $("historyWrap");
  if (hist.length) {
    hw.style.display = "";
    $("history").innerHTML = hist
      .map((s) => renderSnapshot(s, s.number, true))
      .join("");
  } else {
    hw.style.display = "none";
  }

  renderAlerts(state.alerts || []);

  // config / meta
  const cfg = state.config || {};
  if (cfg.interval) $("intervalLabel").textContent = toFa(Math.round(cfg.interval / 60));
  $("demoBanner").classList.toggle("hidden", !cfg.demo);
  nextCheckTs = (state.meta && state.meta.next_check) || null;
  updateNextCheck();

  wireRemoveButtons();
}

const ALERT_ICON = {
  delay: "⏱", early: "⚡", arrived: "🛬", departed: "🛫", warn: "⚠", info: "ℹ",
};

function renderAlerts(alerts) {
  const list = $("alertsList");
  if (!alerts.length) {
    list.innerHTML = `<li class="empty">هنوز رویدادی ثبت نشده است.</li>`;
    return;
  }
  list.innerHTML = alerts
    .map(
      (a) => `<li class="alert-${a.type}">
        <span class="alert-ico">${ALERT_ICON[a.type] || "•"}</span>
        <div class="alert-body">
          <div>${a.message}</div>
          <div class="alert-time">${relativeFa(a.ts)}</div>
        </div>
      </li>`
    )
    .join("");

  // Surface new alerts as toasts + notifications (skip the very first load).
  const fresh = alerts.filter((a) => a.id > lastAlertId);
  const maxId = Math.max(lastAlertId, ...alerts.map((a) => a.id));
  if (!firstLoad) {
    fresh.reverse().forEach(notify);
  }
  lastAlertId = maxId;
}

/* ----------------------------- notifications ----------------------------- */
function notify(a) {
  toast(a);
  if ("Notification" in window && Notification.permission === "granted") {
    try {
      new Notification("رهگیر پرواز ✈", { body: a.message });
    } catch (e) { /* ignore */ }
  }
  if (a.type === "delay" || a.type === "arrived") ding();
}

function toast(a) {
  const el = document.createElement("div");
  el.className = `toast ${a.type}`;
  el.innerHTML = `<b>${ALERT_ICON[a.type] || "•"} ${a.message}</b>`;
  $("toasts").appendChild(el);
  setTimeout(() => {
    el.style.transition = "opacity .4s, transform .4s";
    el.style.opacity = "0";
    el.style.transform = "translateX(-20px)";
    setTimeout(() => el.remove(), 400);
  }, 7000);
}

let audioCtx = null;
function ding() {
  try {
    audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
    const o = audioCtx.createOscillator();
    const g = audioCtx.createGain();
    o.connect(g); g.connect(audioCtx.destination);
    o.type = "sine"; o.frequency.value = 880;
    g.gain.setValueAtTime(0.0001, audioCtx.currentTime);
    g.gain.exponentialRampToValueAtTime(0.2, audioCtx.currentTime + 0.02);
    g.gain.exponentialRampToValueAtTime(0.0001, audioCtx.currentTime + 0.5);
    o.start(); o.stop(audioCtx.currentTime + 0.5);
  } catch (e) { /* ignore */ }
}

/* ----------------------------- next check countdown ----------------------------- */
function updateNextCheck() {
  const el = $("nextCheckText");
  if (!nextCheckTs) { el.textContent = "در حال آماده‌سازی…"; return; }
  const diff = Math.round(nextCheckTs - Date.now() / 1000);
  if (diff <= 0) { el.textContent = "در حال بررسی…"; return; }
  const m = Math.floor(diff / 60);
  const s = diff % 60;
  el.textContent = `بررسی بعدی تا ${toFa(m)}:${toFa(String(s).padStart(2, "0"))}`;
}
setInterval(updateNextCheck, 1000);

/* ----------------------------- API ----------------------------- */
async function load() {
  try {
    const r = await fetch("/api/state");
    const state = await r.json();
    render(state);
    firstLoad = false;
  } catch (e) {
    console.error("load failed", e);
  }
}

async function addFlight(e) {
  e.preventDefault();
  const input = $("flightInput");
  const number = input.value.trim();
  const msg = $("formMsg");
  if (!number) return;
  msg.className = "form-msg";
  msg.textContent = "در حال افزودن…";
  try {
    const r = await fetch("/api/flights", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ number }),
    });
    const data = await r.json();
    if (!r.ok) {
      msg.className = "form-msg error";
      msg.textContent = data.error || "خطا در افزودن پرواز";
      return;
    }
    msg.className = "form-msg ok";
    msg.textContent = `پرواز ${data.number} اضافه شد و در حال دریافت اطلاعات است…`;
    input.value = "";
    setTimeout(load, 400);
    setTimeout(load, 2500); // give the immediate fetch time to land
  } catch (e) {
    msg.className = "form-msg error";
    msg.textContent = "خطا در ارتباط با سرور";
  }
}

async function removeFlight(number) {
  await fetch(`/api/flights/${encodeURIComponent(number)}`, { method: "DELETE" });
  load();
}

function wireRemoveButtons() {
  document.querySelectorAll("[data-remove]").forEach((btn) => {
    btn.onclick = () => removeFlight(btn.getAttribute("data-remove"));
  });
}

/* ----------------------------- wiring ----------------------------- */
$("addForm").addEventListener("submit", addFlight);

$("refreshBtn").addEventListener("click", async () => {
  $("refreshBtn").textContent = "… در حال بررسی";
  await fetch("/api/refresh", { method: "POST" });
  setTimeout(() => {
    load();
    $("refreshBtn").textContent = "↻ بررسی الان";
  }, 1500);
});

$("clearAlertsBtn").addEventListener("click", async () => {
  await fetch("/api/alerts/clear", { method: "POST" });
  load();
});

$("notifyBtn").addEventListener("click", async () => {
  if (!("Notification" in window)) {
    alert("مرورگر شما از اعلان پشتیبانی نمی‌کند.");
    return;
  }
  const perm = await Notification.requestPermission();
  $("notifyBtn").textContent = perm === "granted" ? "🔔 اعلان فعال" : "🔔 اعلان‌ها";
});

load();
setInterval(load, POLL_MS);
