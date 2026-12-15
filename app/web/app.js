"use strict";

/* ---------- 基础工具 ---------- */

const $ = (sel, root = document) => root.querySelector(sel);

const esc = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

const svg = (inner) =>
  `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${inner}</svg>`;

const ICONS = {
  plus: svg('<path d="M5 12h14M12 5v14"/>'),
  trash: svg('<path d="M3 6h18M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2M10 11v6M14 11v6"/>'),
  play: svg('<path d="M6 4l14 8-14 8V4z" fill="currentColor"/>'),
  stop: svg('<rect x="6" y="6" width="12" height="12" rx="2" fill="currentColor" stroke="none"/>'),
  refresh: svg('<path d="M21 12a9 9 0 1 1-2.64-6.36M21 3v6h-6"/>'),
  clock: svg('<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>'),
  radio: svg('<circle cx="12" cy="12" r="2" fill="currentColor" stroke="none"/><path d="M7.8 16.2a6 6 0 0 1 0-8.4M16.2 7.8a6 6 0 0 1 0 8.4M4.9 19.1a10 10 0 0 1 0-14.2M19.1 4.9a10 10 0 0 1 0 14.2"/>'),
  alert: svg('<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3ZM12 9v4M12 17h.01"/>'),
  check: svg('<path d="M20 6 9 17l-5-5"/>'),
  copy: svg('<rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>'),
  external: svg('<path d="M15 3h6v6M10 14 21 3M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>'),
  sun: svg('<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>'),
  moon: svg('<path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/>'),
  users: svg('<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75"/>'),
  video: svg('<path d="m22 8-6 4 6 4V8Z"/><rect x="2" y="6" width="14" height="12" rx="2"/>'),
};
const icon = (name) => ICONS[name] || "";

const WEEKDAYS = ["一", "二", "三", "四", "五", "六", "日"];

function describeDays(days) {
  const d = [...(days || [])].sort((a, b) => a - b);
  if (!d.length) return "未选";
  const key = d.join(",");
  return { "0,1,2,3,4": "工作日", "5,6": "周末", "0,1,2,3,4,5,6": "每天" }[key] || d.map((x) => `周${WEEKDAYS[x]}`).join("");
}

const pad = (n) => String(n).padStart(2, "0");
function fmtDuration(sec) {
  sec = Math.max(0, Math.floor(Number(sec) || 0));
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  return h ? `${h}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
}
function fmtBytes(n) {
  n = Number(n) || 0;
  if (n < 1024) return `${n} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let i = -1;
  do { n /= 1024; i++; } while (n >= 1024 && i < units.length - 1);
  return `${n >= 100 ? n.toFixed(0) : n.toFixed(1)} ${units[i]}`;
}
const fmtClock = (iso) => (iso ? iso.slice(11, 19) : "—");
const fmtDate = (iso) => (iso ? `${iso.slice(5, 7)}-${iso.slice(8, 10)} ${iso.slice(11, 16)}` : "—");
const fmtWeekday = (iso) => `周${WEEKDAYS[(new Date(iso).getDay() + 6) % 7]} ${iso.slice(11, 16)}`;

async function api(path, { method = "GET", body } = {}) {
  let res;
  try {
    res = await fetch(path, {
      method,
      headers: body ? { "Content-Type": "application/json" } : {},
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new Error("连不上本地服务，请确认服务在运行");
  }
  if (!res.ok) {
    let detail = `请求失败（${res.status}）`;
    try {
      const data = await res.json();
      detail = typeof data.detail === "string" ? data.detail : data.detail?.[0]?.msg || detail;
    } catch {}
    throw new Error(detail);
  }
  return res.json();
}

/* ---------- 状态 ---------- */

const state = {
  streamers: [],
  recordings: [],
  filter: "all",
  fetchedAt: Date.now(),
  lastStreamers: "",
  lastRecordings: "",
  serverDown: false,
};

async function refreshStreamers() {
  const list = await api("/api/streamers");
  state.fetchedAt = Date.now();
  state.streamers = list;
  const json = JSON.stringify(list);
  if (json !== state.lastStreamers) {
    state.lastStreamers = json;
    renderStreamers();
  } else {
    renderSummary();
  }
}

async function refreshRecordings() {
  const list = await api("/api/recordings?limit=200");
  state.recordings = list;
  const json = JSON.stringify([state.filter, list]);
  if (json !== state.lastRecordings) {
    state.lastRecordings = json;
    renderRecordings();
  }
}

async function refreshAll() {
  const results = await Promise.allSettled([refreshStreamers(), refreshRecordings()]);
  const failed = results.find((r) => r.status === "rejected");
  if (failed) {
    if (!state.serverDown) toast(failed.reason.message, "error");
    state.serverDown = true;
    $("#summary").innerHTML = '<span class="pill pill-error">服务未连接</span>';
    return;
  }
  state.serverDown = false;
}

let pollTimer = null;
function schedulePoll() {
  clearTimeout(pollTimer);
  const active = state.streamers.some((s) => s.recording)
    || state.recordings.some((r) => AI_RUNNING.includes(r.ai_status));
  pollTimer = setTimeout(async () => {
    await refreshAll();
    schedulePoll();
  }, active ? 3000 : 15000);
}

/* ---------- 渲染：顶部摘要 ---------- */

function renderSummary() {
  const total = state.streamers.length;
  const live = state.streamers.filter((s) => !s.recording && s.state?.live_status === "live").length;
  const rec = state.streamers.filter((s) => s.recording).length;
  const parts = [];
  parts.push(`<strong>${total}</strong> 个主播`);
  if (rec) parts.push(`<strong>${rec}</strong> 个录制中`);
  if (live) parts.push(`<strong>${live}</strong> 个直播中未录`);
  $("#summary").innerHTML = parts.join(" · ");
  $("#streamers-meta").textContent = total ? "" : "";
}

/* ---------- 渲染：主播卡片 ---------- */

function statusOf(s) {
  const st = s.state || {};
  if (s.recording) return { cls: "pill-rec", label: "录制中" };
  if (st.live_status === "live") return { cls: "pill-live", label: "直播中" };
  if (st.live_status === "error") return { cls: "pill-error", label: "检测出错" };
  if (st.live_status === "offline") {
    return st.in_window ? { cls: "pill-idle", label: "未开播" } : { cls: "pill-off-window", label: "等待时段" };
  }
  return st.in_window ? { cls: "pill-idle", label: "待检测" } : { cls: "pill-off-window", label: "等待时段" };
}

function cardHTML(s) {
  const st = s.state || {};
  const rec = s.recording;
  const status = statusOf(s);
  const initial = esc((s.nickname || "?").slice(0, 1));
  const avatar = `<span>${initial}</span>${
    s.avatar_url ? `<img src="${esc(s.avatar_url)}" alt="" referrerpolicy="no-referrer" loading="lazy">` : ""
  }`;
  const chips = (s.schedules || [])
    .map(
      (w) =>
        `<span class="schip"><b>${esc(describeDays(w.days))}</b> ${esc(w.start)}–${esc(w.end)}${
          w.hard_stop ? '<span class="tag">到点停</span>' : ""
        }</span>`
    )
    .join("");
  const scheduleLine = chips || '<span class="schip"><b>全天候</b> 一开播就录</span>';
  const timing = [];
  if (st.next_window_start) timing.push(`下一个时段 ${fmtWeekday(st.next_window_start)}`);
  if (st.in_window && !rec && st.next_check_at && s.enabled) timing.push(`下次检测 ${fmtClock(st.next_check_at)}`);
  const timingLine = timing.length ? `<div class="next-window">${timing.join(" · ")}</div>` : "";
  const lastChecked = st.last_checked_at ? `上次检测 ${fmtClock(st.last_checked_at)}` : "还没检测过";

  let body = "";
  if (rec) {
    body = `
      <div class="rec-panel">
        <span class="pill pill-rec">REC</span>
        <span class="rec-time" data-elapsed="${rec.elapsed_sec}">${fmtDuration(rec.elapsed_sec)}</span>
        <div class="rec-meta">
          <span>已录 <strong>${fmtBytes(rec.size_bytes)}</strong>${rec.part_count > 1 ? ` · 第 ${rec.part_count} 段` : ""}</span>
          <span>${rec.stop_at ? `到点停止 ${fmtClock(rec.stop_at)}` : "录到下播"}</span>
        </div>
      </div>`;
  } else if (st.live_status === "live") {
    body = `<div class="card-title">正在直播：<b>《${esc(st.title || "未命名直播")}》</b></div>`;
  } else {
    body = `<div class="card-title">${esc(lastChecked)}</div>`;
  }

  const notices = [];
  if (st.auto_paused && st.auto_paused_reason !== "added") {
    notices.push(
      `<div class="notice">${icon("alert")}<span>已手动停止，这一场不再自动录制</span><span class="spacer"></span><button class="btn btn-sm" data-action="resume">恢复</button></div>`
    );
  } else if (st.auto_paused && st.auto_paused_reason === "added") {
    notices.push(`<div class="notice">${icon("alert")}<span>本场直播未自动开始录制；需要录制请点「立即录制」</span></div>`);
  }
  if (st.last_error) {
    notices.push(`<div class="notice is-error">${icon("alert")}<span>${esc(st.last_error)}</span></div>`);
  }

  const primary = rec
    ? `<button class="btn btn-sm btn-danger-ghost" data-action="stop">${icon("stop")} 停止录制</button>`
    : st.live_status === "live"
      ? `<button class="btn btn-sm btn-live" data-action="record">${icon("radio")} 立即录制</button>`
      : "";
  const watchLive = st.live_status === "live"
    ? `<button class="btn btn-sm" data-action="live">${icon("play")} 实时看</button>`
    : "";

  return `
    <article class="card ${rec ? "is-recording" : ""} ${s.enabled ? "" : "is-off"}" data-id="${s.id}">
      <div class="card-head">
        <div class="avatar">${avatar}</div>
        <div class="card-id">
          <div class="card-name" title="${esc(s.nickname)}">${esc(s.nickname)}</div>
          <div class="card-sub">
            <span>抖音号 ${esc(s.unique_id || s.web_rid)}</span>
            <a class="link" href="${esc(s.live_url)}" target="_blank" rel="noopener" title="打开直播间">${icon("external")}直播间</a>
          </div>
        </div>
        <span class="pill ${status.cls}">${status.label}</span>
      </div>
      ${body}
      ${notices.join("")}
      <div>
        <div class="schedule-chips">${scheduleLine}</div>
        ${timingLine}
      </div>
      <div class="card-foot">
        ${primary}
        ${watchLive}
        <button class="btn btn-sm" data-action="schedule">${icon("clock")} 定时</button>
        <button class="btn btn-sm btn-ghost" data-action="check" title="立即检测开播状态">${icon("refresh")} 检测</button>
        <span class="spacer"></span>
        <label class="switch" title="启用监控"><input type="checkbox" data-toggle ${s.enabled ? "checked" : ""}><i></i></label>
        <button class="icon-btn is-danger" data-action="delete" aria-label="移除主播" title="移除主播">${icon("trash")}</button>
      </div>
    </article>`;
}

function renderStreamers() {
  const box = $("#streamers");
  if (!state.streamers.length) {
    box.innerHTML = `
      <div class="empty" style="grid-column: 1 / -1">
        ${icon("users")}
        <b>还没有监控任何主播</b>
        <span>把主播主页的分享链接粘贴到上面，点「添加主播」。</span>
      </div>`;
    $("#streamers-meta").textContent = "";
    renderSummary();
    return;
  }
  box.innerHTML = state.streamers.map(cardHTML).join("");
  renderSummary();
}

/* ---------- 渲染：录像库 ---------- */

const STATUS_PILL = {
  recording: '<span class="pill pill-rec">录制中</span>',
  completed: '<span class="pill pill-done">已完成</span>',
  stopped: '<span class="pill">已停止</span>',
  failed: '<span class="pill pill-error">失败</span>',
};

const AI_RUNNING = ["queued", "transcribing", "analyzing"];
const AI_STAGE_DEFAULT = { queued: "排队中", transcribing: "正在转写语音…", analyzing: "正在生成学习笔记和问答…" };

function aiIndeterminate(status, progress) {
  return status === "queued" || status === "analyzing" || (status === "transcribing" && !Number(progress));
}

function aiBarHTML(status, progress) {
  const pct = Math.max(0, Math.min(100, Number(progress) || 0));
  const ind = aiIndeterminate(status, progress);
  return `<div class="ai-bar ${ind ? "is-indeterminate" : ""}"><div class="ai-bar-fill" style="width:${ind ? 40 : pct}%"></div></div>`;
}

function recRowHTML(r) {
  const live = state.streamers.find((s) => s.recording?.id === r.id)?.recording;
  const aiStatus = r.ai_status || "none";
  const aiRunning = AI_RUNNING.includes(aiStatus);
  const aiStage = r.ai_stage || AI_STAGE_DEFAULT[aiStatus] || "";
  const aiPct = Math.max(0, Math.min(100, Number(r.ai_progress) || 0));
  const progressBlock = aiRunning
    ? `<div class="ai-progress-line">${aiBarHTML(aiStatus, r.ai_progress)}<span>${esc(aiStage)}${aiIndeterminate(aiStatus, r.ai_progress) ? "" : ` ${aiPct}%`}</span></div>`
    : "";
  let aiAction = "";
  if (r.status !== "recording") {
    if (["queued", "transcribing", "analyzing"].includes(aiStatus)) {
      aiAction = `<button class="btn btn-sm btn-ghost" data-action="ai-report">AI 分析中</button>`;
    } else if (aiStatus === "completed") {
      aiAction = `<button class="btn btn-sm" data-action="ai-report">AI 笔记</button>`;
    } else if (aiStatus === "failed") {
      aiAction = `<button class="btn btn-sm btn-ghost" data-action="ai-analyze" title="${esc(r.ai_error || "")}">AI 重试</button>`;
    } else {
      aiAction = `<button class="btn btn-sm btn-ghost" data-action="ai-analyze">AI 笔记</button>`;
    }
  }
  const duration = live ? `<span data-elapsed="${live.elapsed_sec}">${fmtDuration(live.elapsed_sec)}</span>` : `<span>${fmtDuration(r.duration_sec)}</span>`;
  return `
    <div class="rec-row ${r.status === "recording" ? "is-recording" : ""}" data-id="${r.id}">
      <div class="rec-main">
        <div class="rec-title" title="${esc(r.title)}">${STATUS_PILL[r.status] || ""}${esc(r.title || "未命名直播")}</div>
        <div class="rec-meta">
          <span>${esc(r.streamer_name || "手动录制")}</span>
          <span>${fmtDate(r.started_at)}</span>
          ${duration}
          <span>${fmtBytes(live ? live.size_bytes : r.size_bytes)}</span>
          ${r.error ? `<span class="warn" title="${esc(r.error)}">${esc(r.error)}</span>` : ""}
          ${r.ai_status === "failed" && r.ai_error ? `<span class="warn" title="${esc(r.ai_error)}">AI：${esc(r.ai_error)}</span>` : ""}
        </div>
        ${progressBlock}
      </div>
      <div class="rec-actions">
        ${aiAction}
        ${r.url ? `<button class="btn btn-sm" data-action="play">${icon("play")} 播放</button>` : ""}
        ${r.file_exists ? `<button class="icon-btn" data-action="copy-path" title="复制文件路径" aria-label="复制文件路径">${icon("copy")}</button>` : ""}
        ${r.status !== "recording" ? `<button class="icon-btn is-danger" data-action="delete-rec" title="删除" aria-label="删除">${icon("trash")}</button>` : ""}
      </div>
    </div>`;
}

function visibleRecordings() {
  if (state.filter === "recording") return state.recordings.filter((r) => r.status === "recording");
  if (state.filter === "finished") return state.recordings.filter((r) => r.status !== "recording");
  return state.recordings;
}

function renderRecordings() {
  const list = visibleRecordings();
  const box = $("#recordings");
  if (!list.length) {
    const message =
      state.filter === "all" ? "还没有录像。主播在时段内开播后会自动录到这里。" : "这个筛选下暂时没有录像。";
    box.innerHTML = `<div class="empty">${icon("video")}<span>${message}</span></div>`;
  } else {
    box.innerHTML = list.map(recRowHTML).join("");
  }
  const total = state.recordings.filter((r) => r.status !== "recording");
  const bytes = total.reduce((sum, r) => sum + (r.size_bytes || 0), 0);
  $("#recordings-meta").textContent = total.length ? `${total.length} 段 · ${fmtBytes(bytes)}` : "";
}

/* ---------- 每秒刷新计时 ---------- */

function tickTimers() {
  const extra = (Date.now() - state.fetchedAt) / 1000;
  document.querySelectorAll("[data-elapsed]").forEach((el) => {
    el.textContent = fmtDuration(Number(el.dataset.elapsed) + extra);
  });
}

/* ---------- 提示条 ---------- */

function toast(message, type = "info") {
  const el = document.createElement("div");
  el.className = `toast ${type !== "info" ? `is-${type}` : ""}`;
  el.innerHTML = `${type === "error" ? icon("alert") : type === "success" ? icon("check") : ""}<span>${esc(message)}</span>`;
  $("#toasts").append(el);
  setTimeout(() => {
    el.style.transition = "opacity .2s";
    el.style.opacity = "0";
    setTimeout(() => el.remove(), 220);
  }, 3200);
}

/* ---------- 对话框通用 ---------- */

const scheduleDialog = $("#schedule-dialog");
const settingsDialog = $("#settings-dialog");
const liveDialog = $("#live-dialog");
const playerDialog = $("#player-dialog");
const aiDialog = $("#ai-dialog");
const knowledgeDialog = $("#knowledge-dialog");
const confirmDialog = $("#confirm-dialog");

function closeDialog(dialog) {
  if (!dialog || !dialog.open || dialog.classList.contains("is-closing")) return;
  dialog.classList.add("is-closing");
  setTimeout(() => {
    dialog.classList.remove("is-closing");
    if (dialog.open) dialog.close();
  }, 140);
}

document.querySelectorAll("[data-close]").forEach((btn) =>
  btn.addEventListener("click", () => closeDialog(btn.closest("dialog")))
);
document.addEventListener("cancel", (e) => {
  if (e.target instanceof HTMLDialogElement) {
    e.preventDefault();
    closeDialog(e.target);
  }
}, true);

let confirmResolve = null;
function confirmDialogAsk({ title, message, ok = "删除", extra = "" }) {
  $("#confirm-title").textContent = title;
  $("#confirm-message").textContent = message;
  $("#confirm-ok").textContent = ok;
  $("#confirm-extra").innerHTML = extra;
  confirmDialog.returnValue = "";
  confirmDialog.showModal();
  return new Promise((resolve) => {
    confirmResolve = resolve;
  });
}
$("#confirm-form").addEventListener("submit", (e) => {
  e.preventDefault();
  confirmDialog.close("ok");
});
confirmDialog.addEventListener("close", () => {
  const resolve = confirmResolve;
  confirmResolve = null;
  resolve?.(confirmDialog.returnValue === "ok");
});

/* ---------- 添加主播 ---------- */

function setAddError(message) {
  const hint = $("#add-hint");
  hint.textContent = message || "添加后设置监控时段，到点自动检测开播并录制，下播自动停止。";
  hint.classList.toggle("is-error", !!message);
  $("#add-input").classList.toggle("is-error", !!message);
}

$("#add-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = $("#add-input");
  const url = input.value.trim();
  if (!url) return;
  const btn = $("#add-btn");
  btn.disabled = true;
  btn.textContent = "正在识别…";
  setAddError("");
  try {
    const s = await api("/api/streamers", { method: "POST", body: { url } });
    input.value = "";
    state.lastStreamers = "";
    await refreshAll();
    if (s.recording) toast(`已添加「${s.nickname}」，正在直播，已经开始录制`, "success");
    else if (s.state?.live_status === "live") toast(`已添加「${s.nickname}」，当前正在直播`, "success");
    else toast(`已添加「${s.nickname}」，点卡片上的「定时」设置监控时段`, "success");
  } catch (err) {
    setAddError(err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = "添加主播";
  }
});
$("#add-input").addEventListener("input", () => setAddError(""));

/* ---------- 主播卡片操作 ---------- */

async function withSpinner(btn, fn) {
  const iconEl = btn.querySelector("svg");
  if (iconEl) iconEl.classList.add("spin");
  btn.disabled = true;
  try {
    await fn();
  } catch (err) {
    toast(err.message, "error");
  } finally {
    if (iconEl) iconEl.classList.remove("spin");
    btn.disabled = false;
  }
}

$("#streamers").addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-action]");
  if (!btn) return;
  const id = Number(btn.closest("[data-id]").dataset.id);
  const s = state.streamers.find((x) => x.id === id);
  if (!s) return;
  const action = btn.dataset.action;
  const reload = async () => {
    state.lastStreamers = "";
    state.lastRecordings = "";
    await refreshAll();
  };
  if (action === "check") {
    await withSpinner(btn, async () => {
      await api(`/api/streamers/${id}/check`, { method: "POST" });
      await reload();
    });
  } else if (action === "record") {
    await withSpinner(btn, async () => {
      await api(`/api/streamers/${id}/record`, { method: "POST" });
      await reload();
      toast(`开始录制「${s.nickname}」`, "success");
    });
  } else if (action === "live") {
    openLive(s);
  } else if (action === "stop") {
    await withSpinner(btn, async () => {
      await api(`/api/streamers/${id}/record`, { method: "DELETE" });
      await reload();
      toast("已停止录制，这一场不再自动录制", "info");
    });
  } else if (action === "resume") {
    await withSpinner(btn, async () => {
      await api(`/api/streamers/${id}/resume`, { method: "POST" });
      await reload();
    });
  } else if (action === "schedule") {
    openSchedule(s);
  } else if (action === "delete") {
    const ok = await confirmDialogAsk({
      title: `移除「${s.nickname}」？`,
      message: "停止监控并删除定时设置。已经录好的文件不受影响。",
      ok: "移除",
    });
    if (!ok) return;
    try {
      await api(`/api/streamers/${id}`, { method: "DELETE" });
      await reload();
    } catch (err) {
      toast(err.message, "error");
    }
  }
});

$("#streamers").addEventListener("change", async (e) => {
  const toggle = e.target.closest("[data-toggle]");
  if (!toggle) return;
  const id = Number(toggle.closest("[data-id]").dataset.id);
  try {
    await api(`/api/streamers/${id}`, { method: "PATCH", body: { enabled: toggle.checked } });
    state.lastStreamers = "";
    await refreshAll();
  } catch (err) {
    toast(err.message, "error");
  }
});

/* ---------- 定时 ---------- */

let scheduleTarget = null;
let scheduleDraft = [];

const newWindow = () => ({ days: [0, 1, 2, 3, 4], start: "09:55", end: "12:00", hard_stop: false });

function openSchedule(s) {
  scheduleTarget = s;
  scheduleDraft = (s.schedules || []).map((w) => ({ days: [...w.days], start: w.start, end: w.end, hard_stop: !!w.hard_stop }));
  $("#schedule-who").textContent = `${s.nickname} · 抖音号 ${s.unique_id || s.web_rid}`;
  renderScheduleDraft();
  scheduleDialog.showModal();
}

function renderScheduleDraft() {
  const list = $("#schedule-list");
  if (!scheduleDraft.length) {
    list.innerHTML = '<div class="schedule-empty">没有时段：全天候检测，一开播就录。</div>';
    return;
  }
  list.innerHTML = scheduleDraft
    .map(
      (w, i) => `
    <div class="schedule-row" data-index="${i}">
      <div class="day-chips">
        ${[0, 1, 2, 3, 4, 5, 6]
          .map(
            (d) =>
              `<button type="button" class="chip ${w.days.includes(d) ? "is-on" : ""}" data-day="${d}" aria-pressed="${w.days.includes(d)}">周${WEEKDAYS[d]}</button>`
          )
          .join("")}
        <span class="chip-spacer"></span>
        <button type="button" class="chip quick" data-quick="workdays">工作日</button>
        <button type="button" class="chip quick" data-quick="all">每天</button>
        <button type="button" class="chip quick" data-quick="weekend">周末</button>
      </div>
      <div class="schedule-times">
        <input type="time" class="input input-sm" value="${esc(w.start)}" data-field="start" required aria-label="开始时间">
        <span class="hint">至</span>
        <input type="time" class="input input-sm" value="${esc(w.end)}" data-field="end" required aria-label="结束时间">
        <label class="check"><input type="checkbox" data-field="hard_stop" ${w.hard_stop ? "checked" : ""}> 到点停止</label>
        <span class="spacer"></span>
        <button type="button" class="icon-btn is-danger" data-remove aria-label="删除这个时段">${icon("trash")}</button>
      </div>
    </div>`
    )
    .join("");
}

const rowOf = (el) => scheduleDraft[Number(el.closest("[data-index]").dataset.index)];

$("#schedule-list").addEventListener("click", (e) => {
  const day = e.target.closest("[data-day]");
  const quick = e.target.closest("[data-quick]");
  const remove = e.target.closest("[data-remove]");
  if (day) {
    const w = rowOf(day), d = Number(day.dataset.day);
    w.days = w.days.includes(d) ? w.days.filter((x) => x !== d) : [...w.days, d].sort();
  } else if (quick) {
    rowOf(quick).days = { workdays: [0, 1, 2, 3, 4], all: [0, 1, 2, 3, 4, 5, 6], weekend: [5, 6] }[quick.dataset.quick];
  } else if (remove) {
    scheduleDraft.splice(Number(remove.closest("[data-index]").dataset.index), 1);
  } else {
    return;
  }
  renderScheduleDraft();
});

$("#schedule-list").addEventListener("input", (e) => {
  const field = e.target.closest("[data-field]");
  if (!field) return;
  rowOf(field)[field.dataset.field] = field.type === "checkbox" ? field.checked : field.value;
});

$("#schedule-add").addEventListener("click", () => {
  scheduleDraft.push(newWindow());
  renderScheduleDraft();
});

$("#schedule-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!scheduleTarget) return;
  if (scheduleDraft.some((w) => !w.days.length)) {
    toast("每个时段至少选一天", "error");
    return;
  }
  if (scheduleDraft.some((w) => !w.start || !w.end || w.start === w.end)) {
    toast("开始和结束时间不能相同", "error");
    return;
  }
  const btn = e.target.querySelector('button[type="submit"]');
  btn.disabled = true;
  try {
    await api(`/api/streamers/${scheduleTarget.id}/schedules`, { method: "PUT", body: { schedules: scheduleDraft } });
    closeDialog(scheduleDialog);
    state.lastStreamers = "";
    await refreshAll();
    toast("定时已保存", "success");
  } catch (err) {
    toast(err.message, "error");
  } finally {
    btn.disabled = false;
  }
});

/* ---------- 录像库 ---------- */

$("#rec-filter").addEventListener("click", (e) => {
  const btn = e.target.closest("[data-filter]");
  if (!btn) return;
  state.filter = btn.dataset.filter;
  document.querySelectorAll("#rec-filter button").forEach((b) => b.classList.toggle("is-active", b === btn));
  state.lastRecordings = "";
  renderRecordings();
});

$("#recordings").addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-action]");
  if (!btn) return;
  const id = Number(btn.closest("[data-id]").dataset.id);
  const rec = state.recordings.find((r) => r.id === id);
  if (!rec) return;
  const action = btn.dataset.action;
  if (action === "play") {
    openPlayer(rec);
  } else if (action === "ai-report") {
    openAiReport(id);
  } else if (action === "ai-analyze") {
    try {
      await api(`/api/recordings/${id}/analyze`, { method: "POST" });
      state.lastRecordings = "";
      await refreshAll();
      toast("已加入 AI 分析队列", "success");
    } catch (err) {
      toast(err.message, "error");
    }
  } else if (action === "copy-path") {
    await copyText(rec.file_path, "路径已复制");
  } else if (action === "delete-rec") {
    const ok = await confirmDialogAsk({
      title: "删除这段录像？",
      message: rec.title || "未命名直播",
      ok: "删除",
      extra: '<label class="check"><input type="checkbox" id="confirm-delete-file"> 同时删除录像文件</label>',
    });
    if (!ok) return;
    const deleteFile = $("#confirm-delete-file")?.checked;
    try {
      await api(`/api/recordings/${id}?delete_file=${deleteFile ? "true" : "false"}`, { method: "DELETE" });
      state.lastRecordings = "";
      await refreshAll();
      toast(deleteFile ? "录像记录和文件已删除" : "录像记录已删除", "success");
    } catch (err) {
      toast(err.message, "error");
    }
  }
});

async function copyText(text, doneMessage) {
  let ok = false;
  try {
    await navigator.clipboard.writeText(text);
    ok = true;
  } catch {}
  if (!ok) {
    // 内置 WebView 里有时拿不到 clipboard API，退回传统复制
    try {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      ok = document.execCommand("copy");
      ta.remove();
    } catch {}
  }
  toast(ok ? doneMessage : "复制失败", ok ? "success" : "error");
}

/* ---------- 播放器 ---------- */

function openPlayer(rec, startAt = 0) {
  $("#player-title").textContent = rec.title || "未命名直播";
  $("#player-sub").textContent = `${rec.streamer_name || "手动录制"} · ${fmtDate(rec.started_at)} · ${fmtDuration(rec.duration_sec)} · ${fmtBytes(rec.size_bytes)}`;
  $("#player-path").textContent = rec.file_path || "";
  const video = $("#player-video");
  video.src = rec.url;
  if (startAt > 0) {
    video.addEventListener("loadedmetadata", () => {
      try { video.currentTime = startAt; } catch {}
    }, { once: true });
  }
  playerDialog.showModal();
  video.play().catch(() => {});
}

playerDialog.addEventListener("close", () => {
  const video = $("#player-video");
  video.pause();
  video.removeAttribute("src");
  video.load();
});

$("#player-copy").addEventListener("click", () => copyText($("#player-path").textContent, "路径已复制"));

/* ---------- 实时预览 ---------- */

let liveStreamer = null;
let livePlayer = null;
let liveRetryTimer = null;

function setLiveState(text, isError = false) {
  const el = $("#live-state");
  el.textContent = text;
  el.classList.toggle("is-error", isError);
}

function setLiveOverlay(title, sub, isError = false) {
  $("#live-overlay-title").textContent = title;
  $("#live-overlay-sub").textContent = sub;
  $("#live-card").classList.toggle("is-error", isError);
}

function resetLiveVisuals() {
  const card = $("#live-card");
  card.classList.remove("is-ready", "is-error");
  $("#live-video").controls = false;
}

function destroyLivePlayer() {
  clearTimeout(liveRetryTimer);
  liveRetryTimer = null;
  if (livePlayer) {
    try {
      livePlayer.pause();
      livePlayer.unload();
      livePlayer.detachMediaElement();
      livePlayer.destroy();
    } catch {}
    livePlayer = null;
  }
  resetLiveVisuals();
  const video = $("#live-video");
  video.pause();
  video.removeAttribute("src");
  video.load();
}

function scheduleLiveRetry(s) {
  clearTimeout(liveRetryTimer);
  liveRetryTimer = setTimeout(() => {
    if (liveDialog.open && liveStreamer && liveStreamer.id === s.id) startLiveStream(s, true);
  }, 2500);
}

function startLiveStream(s, isRetry = false) {
  destroyLivePlayer();
  const video = $("#live-video");
  if (!window.mpegts || !mpegts.getFeatureList().mseLivePlayback) {
    setLiveState("当前环境不支持实时播放", true);
    setLiveOverlay("无法播放实时预览", "当前环境不支持 MSE 播放", true);
    return;
  }
  setLiveState(isRetry ? "重新连接中…" : "连接中…");
  setLiveOverlay(
    isRetry ? "信号中断，正在重连…" : "正在连接直播…",
    isRetry ? "正在重新获取直播流" : "正在获取实时画面，请稍候",
    isRetry
  );
  const url = `/api/streamers/${s.id}/live.flv?t=${Date.now()}`;
  const player = mpegts.createPlayer(
    { type: "flv", isLive: true, url },
    {
      enableWorker: false,
      lazyLoad: false,
      liveBufferLatencyChasing: true,
      liveBufferLatencyMaxLatency: 5,
      liveBufferLatencyMinRemain: 1,
    }
  );
  livePlayer = player;
  player.attachMediaElement(video);
  player.on(mpegts.Events.ERROR, () => {
    if (!liveDialog.open) return;
    resetLiveVisuals();
    setLiveState("连接中断，正在重试…", true);
    setLiveOverlay("信号中断，正在重连…", "请稍候，马上会自动恢复", true);
    scheduleLiveRetry(s);
  });
  player.load();
  const playing = player.play();
  if (playing && playing.catch) {
    playing.catch(() => {
      if (!liveDialog.open) return;
      setLiveState("点击画面开始播放");
      setLiveOverlay("点击画面开始播放", "浏览器限制了自动播放，点一下画面即可", false);
    });
  }
}

function openLive(s) {
  liveStreamer = s;
  $("#live-title").textContent = `${s.nickname}${s.state?.title ? ` · ${s.state.title}` : ""}`;
  resetLiveVisuals();
  setLiveState("连接中…");
  setLiveOverlay("正在连接直播…", "正在获取实时画面，请稍候");
  liveDialog.showModal();
  startLiveStream(s);
}

liveDialog.addEventListener("close", () => {
  liveStreamer = null;
  destroyLivePlayer();
});

liveDialog.addEventListener("click", (e) => {
  if (e.target === liveDialog) closeDialog(liveDialog);
});

$("#live-close").addEventListener("click", () => closeDialog(liveDialog));

const liveVideoEl = $("#live-video");
liveVideoEl.addEventListener("playing", () => {
  if (!liveDialog.open) return;
  const card = $("#live-card");
  card.classList.add("is-ready");
  card.classList.remove("is-error");
  liveVideoEl.controls = true;
  setLiveState("实时播放中");
});
liveVideoEl.addEventListener("waiting", () => {
  if (liveDialog.open && $("#live-card").classList.contains("is-ready")) setLiveState("正在缓冲…");
});
$("#live-stage").addEventListener("click", (e) => {
  if (e.target.closest(".live-close")) return;
  const card = $("#live-card");
  if (!card.classList.contains("is-ready") && liveVideoEl.paused) {
    liveVideoEl.play().then(() => {}).catch(() => {});
  }
});

/* ---------- 设置 ---------- */

async function openSettings() {
  let info;
  try {
    info = await api("/api/settings");
  } catch (err) {
    toast(err.message, "error");
    return;
  }
  const form = $("#settings-form");
  for (const key of ["output_dir", "record_format", "video_quality", "poll_interval_sec", "stall_timeout_sec", "min_free_gb", "proxy_mode", "proxy_url", "ai_base_url", "ai_model", "ai_api_key"]) {
    form.elements[key].value = info[key] ?? "";
  }
  for (const key of ["notify", "keep_original", "ai_enabled", "ai_auto_analyze", "ai_chat_capture"]) {
    form.elements[key].checked = !!info[key];
  }
  $("#settings-env").innerHTML = [
    info.ffmpeg_ok
      ? `${icon("check")} ffmpeg 可用`
      : `${icon("alert")} <span class="hint is-error">找不到 ffmpeg，请先安装：brew install ffmpeg</span>`,
    `保存目录：<span class="tnum">${esc(info.output_dir_resolved)}</span>`,
    `ffmpeg：<span class="tnum">${esc(info.ffmpeg_resolved)}</span>`,
  ].join(" · ");
  settingsDialog.showModal();
}

$("#open-settings").addEventListener("click", openSettings);

$("#settings-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target.elements;
  const body = {
    output_dir: f.output_dir.value.trim(),
    record_format: f.record_format.value,
    video_quality: f.video_quality.value,
    poll_interval_sec: Number(f.poll_interval_sec.value),
    stall_timeout_sec: Number(f.stall_timeout_sec.value),
    min_free_gb: Number(f.min_free_gb.value),
    proxy_mode: f.proxy_mode.value,
    proxy_url: f.proxy_url.value.trim(),
    notify: f.notify.checked,
    keep_original: f.keep_original.checked,
    ai_enabled: f.ai_enabled.checked,
    ai_auto_analyze: f.ai_auto_analyze.checked,
    ai_chat_capture: f.ai_chat_capture.checked,
    ai_base_url: f.ai_base_url.value.trim(),
    ai_model: f.ai_model.value.trim(),
    ai_api_key: f.ai_api_key.value.trim(),
  };
  try {
    await api("/api/settings", { method: "PUT", body });
    closeDialog(settingsDialog);
    toast("设置已保存", "success");
  } catch (err) {
    toast(err.message, "error");
  }
});

/* ---------- AI 学习笔记 ---------- */

let aiCurrent = null;

function pillForQa(status) {
  if (status === "answered") return '<span class="pill pill-answered">已回答</span>';
  if (status === "partial") return '<span class="pill pill-partial">部分回答</span>';
  return '<span class="pill pill-unanswered">未回答</span>';
}

function seekButton(sec, label) {
  if (!sec) return "";
  return `<button type="button" class="ts-btn" data-seek="${Number(sec)}" title="跳到录像 ${fmtDuration(sec)}">${label || fmtDuration(sec)}</button>`;
}

function renderAiReport(rec, data) {
  aiCurrent = { rec, data };
  const title = rec?.title || "AI 学习笔记";
  $("#ai-title").textContent = "AI 学习笔记";
  $("#ai-sub").textContent = rec
    ? `${rec.streamer_name || "手动录制"} · ${rec.title || "未命名直播"} · ${fmtDate(rec.started_at)}`
    : "";
  const body = $("#ai-body");
  const report = data.report;
  if (data.status !== "completed" || !report) {
    $("#ai-ask-box").style.display = "none";
    $("#ai-ask-list").innerHTML = "";
    const messages = {
      queued: "已排队，等待分析…",
      transcribing: "正在转写语音…",
      analyzing: "正在生成学习笔记和问答…",
      failed: `分析失败：${data.error || "未知错误"}`,
      none: "这段录像还没有分析，点「AI 笔记」开始分析。",
    };
    const running = AI_RUNNING.includes(data.status);
    if (running) {
      const pct = Math.max(0, Math.min(100, Number(data.progress) || 0));
      const stage = data.stage || messages[data.status] || "AI 分析中…";
      body.innerHTML = `<div class="ai-empty ai-progress-panel">
        <div class="ai-progress-big">${aiBarHTML(data.status, data.progress)}</div>
        <div class="ai-stage">${esc(stage)}${aiIndeterminate(data.status, data.progress) ? "" : ` ${pct}%`}</div>
        <p class="hint">AI 正在分析。可以关闭窗口，分析会在后台继续，完成后录像行会变成「AI 笔记」。</p>
      </div>`;
    } else {
      body.innerHTML = `<div class="ai-empty">${esc(messages[data.status] || "还没有分析结果")}</div>`;
    }
    $("#ai-copy").disabled = true;
    return;
  }
  $("#ai-copy").disabled = false;
  $("#ai-ask-box").style.display = "";
  renderAiQuestions(data.questions || []);
  const parts = [];
  if (report.summary) {
    parts.push(`<section class="ai-section"><div class="ai-label">一句话总结</div><p class="ai-summary">${esc(report.summary)}</p></section>`);
  }
  if (report.topics?.length) {
    parts.push(`<section class="ai-section"><div class="ai-label">主题</div><div class="ai-topics">${report.topics.map((t) => `<span class="ai-topic">${esc(t)}</span>`).join("")}</div></section>`);
  }
  if (report.key_points?.length) {
    parts.push(`<section class="ai-section"><div class="ai-label">核心知识点</div><ul class="ai-kp">${report.key_points.map((k) => `<li><span class="kp-text">${esc(k.text)}</span>${k.at ? seekButton(k.at) : ""}</li>`).join("")}</ul></section>`);
  }
  const qa = report.qa || [];
  if (qa.length) {
    const items = qa.map((q) => {
      const askers = (q.askers || []).join("、");
      const meta = [];
      if (q.asked_at) meta.push(`<span>提问 ${fmtDuration(q.asked_at)} ${seekButton(q.asked_at)}</span>`);
      if (askers) meta.push(`<span>来自 ${esc(askers)}</span>`);
      if (q.status !== "unanswered" && q.answered_at) meta.push(`<span>回答 ${fmtDuration(q.answered_at)} ${seekButton(q.answered_at)}</span>`);
      if (q.status !== "unanswered" && q.confidence) meta.push(`<span>置信度 ${Math.round(q.confidence * 100)}%</span>`);
      if (q.status !== "unanswered" && q.verified === false) meta.push(`<span>原话待核对</span>`);
      return `<div class="qa-item">
        <div class="qa-q">${pillForQa(q.status)}<span class="q-text">${esc(q.question)}</span></div>
        ${meta.length ? `<div class="qa-meta">${meta.join("")}</div>` : ""}
        ${q.answer ? `<div class="qa-answer">${esc(q.answer)}</div>` : ""}
        ${q.answer_quote ? `<blockquote class="qa-quote">${esc(q.answer_quote)}</blockquote>` : ""}
      </div>`;
    }).join("");
    parts.push(`<section class="ai-section"><div class="ai-label">观众问答（${qa.length}）</div><div class="qa-list">${items}</div></section>`);
  } else {
    parts.push('<section class="ai-section"><div class="ai-label">观众问答</div><div class="ai-empty">这场没有识别到观众问题</div></section>');
  }
  const unanswered = qa.filter((q) => q.status === "unanswered");
  if (unanswered.length) {
    parts.push(`<section class="ai-section"><div class="ai-label">没有回答的问题（${unanswered.length}）</div><ul class="ai-unanswered">${unanswered.map((q) => `<li>${esc(q.question)}</li>`).join("")}</ul></section>`);
  }
  body.innerHTML = parts.join("");
}

function aiMarkdown() {
  if (!aiCurrent?.data?.report || !aiCurrent.rec) return "";
  const { rec, data } = aiCurrent;
  const r = data.report;
  const lines = [`# ${rec.title || "直播笔记"}`, "", `${rec.streamer_name || ""} · ${rec.started_at || ""}`, ""];
  if (r.summary) lines.push(`> ${r.summary}`, "");
  if (r.topics?.length) lines.push(`**主题**：${r.topics.join("、")}`, "");
  if (r.key_points?.length) {
    lines.push("## 核心知识点", "");
    for (const k of r.key_points) lines.push(`- ${k.at ? `[${fmtDuration(k.at)}] ` : ""}${k.text}`);
    lines.push("");
  }
  if (r.qa?.length) {
    lines.push("## 观众问答", "");
    for (const q of r.qa) {
      const status = q.status === "answered" ? "已回答" : q.status === "partial" ? "部分回答" : "未回答";
      lines.push(`### ${q.question}（${status}）`, "");
      if (q.asked_at) lines.push(`- 提问时间：${fmtDuration(q.asked_at)}${q.askers?.length ? `（${q.askers.join("、")}）` : ""}`);
      if (q.answered_at) lines.push(`- 回答时间：${fmtDuration(q.answered_at)}`);
      if (q.answer) lines.push(`- 回答：${q.answer}`);
      if (q.answer_quote) lines.push(`  > ${q.answer_quote}`);
      lines.push("");
    }
  }
  return lines.join("\n");
}

let aiPollTimer = null;
function stopAiPolling() {
  if (aiPollTimer) clearInterval(aiPollTimer);
  aiPollTimer = null;
}

function renderAiQuestions(list) {
  const box = $("#ai-ask-list");
  if (!list || !list.length) {
    box.innerHTML = "";
    return;
  }
  box.innerHTML = list.map((item) => {
    const cites = (item.citations || []).map((c) => {
      const start = Number(c.start) || 0;
      const flag = c.verified === false ? '<span class="cite-flag">待核对</span>' : "";
      return `<button type="button" class="qa-cite" data-seek="${start}">
        <span class="cite-time">${fmtDuration(start)}</span>
        <span class="cite-quote">${esc(c.quote || "")}</span>${flag}
      </button>`;
    }).join("");
    return `<div class="ai-qa-card">
      <div class="ai-qa-q"><span>${esc(item.question)}</span></div>
      <div class="ai-qa-a">${esc(item.answer || "")}</div>
      ${cites ? `<div class="ai-qa-cites">${cites}</div>` : ""}
    </div>`;
  }).join("");
}

async function openAiReport(id) {
  try {
    const data = await api(`/api/recordings/${id}/ai`);
    const rec = state.recordings.find((r) => r.id === id);
    renderAiReport(rec, data);
    aiDialog.showModal();
    if (AI_RUNNING.includes(data.status)) {
      stopAiPolling();
      aiPollTimer = setInterval(async () => {
        if (!aiDialog.open) { stopAiPolling(); return; }
        try {
          const fresh = await api(`/api/recordings/${id}/ai`);
          renderAiReport(state.recordings.find((r) => r.id === id), fresh);
          if (!AI_RUNNING.includes(fresh.status)) {
            stopAiPolling();
            state.lastRecordings = "";
            refreshAll();
          }
        } catch {}
      }, 2000);
    }
  } catch (err) {
    toast(err.message, "error");
  }
}

aiDialog.addEventListener("close", () => {
  stopAiPolling();
});

$("#ai-copy").addEventListener("click", () => copyText(aiMarkdown(), "Markdown 已复制"));
$("#ai-reanalyze").addEventListener("click", async () => {
  if (!aiCurrent?.rec) return;
  try {
    await api(`/api/recordings/${aiCurrent.rec.id}/analyze`, { method: "POST" });
    closeDialog(aiDialog);
    state.lastRecordings = "";
    await refreshAll();
    toast("已重新加入 AI 分析队列", "success");
  } catch (err) {
    toast(err.message, "error");
  }
});
function handleAiSeek(e) {
  const btn = e.target.closest("[data-seek]");
  if (!btn || !aiCurrent?.rec) return;
  aiDialog.close();
  openPlayer(aiCurrent.rec, Number(btn.dataset.seek) || 0);
}
$("#ai-body").addEventListener("click", handleAiSeek);
$("#ai-ask-list").addEventListener("click", handleAiSeek);
$("#ai-ask-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!aiCurrent?.rec) return;
  const input = $("#ai-ask-input");
  const question = input.value.trim();
  if (!question) return;
  const btn = $("#ai-ask-btn");
  btn.disabled = true;
  btn.textContent = "查找中…";
  try {
    const res = await api(`/api/recordings/${aiCurrent.rec.id}/ask`, {
      method: "POST",
      body: { question },
    });
    aiCurrent.data.questions = [res, ...(aiCurrent.data.questions || [])];
    input.value = "";
    renderAiQuestions(aiCurrent.data.questions);
  } catch (err) {
    toast(err.message, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "提问";
  }
});

/* ---------- 知识库 ---------- */

let knowledgeTimer = null;
let knowledgeTab = "qa";

function renderKnowledge(groups) {
  const box = $("#knowledge-list");
  if (!groups.length) {
    box.innerHTML = '<div class="k-empty">还没有问答记录。录完一场直播并生成 AI 笔记后，会自动汇总到这里。</div>';
    return;
  }
  box.innerHTML = groups.map((g) => {
    const sources = (g.sources || []).map((s) => `<button type="button" class="k-source" data-rec="${s.recording_id}">${esc(s.streamer_name || "")} ${fmtDate(s.started_at)}</button>`).join("");
    return `<div class="k-item">
      <div class="k-head"><div class="k-q">${esc(g.question)}</div><span class="k-count">出现 ${g.count} 次</span>${pillForQa(g.status)}</div>
      ${g.answer ? `<div class="k-answer">${esc(g.answer)}</div>` : ""}
      ${g.answer_quote ? `<blockquote class="qa-quote">${esc(g.answer_quote)}</blockquote>` : ""}
      ${sources ? `<div class="k-sources">${sources}</div>` : ""}
    </div>`;
  }).join("");
}

function renderVideoComments(list) {
  const box = $("#video-list");
  if (!list.length) {
    box.innerHTML = '<div class="k-empty">还没有导入视频评论。粘贴一个抖音视频链接试试。</div>';
    return;
  }
  const groups = {};
  for (const c of list) {
    (groups[c.aweme_id] = groups[c.aweme_id] || []).push(c);
  }
  box.innerHTML = Object.entries(groups).map(([awemeId, comments]) => `
    <div class="video-group">
      <div class="video-group-head"><b>视频 ${esc(awemeId)}</b><span>${comments.length} 条评论</span></div>
      ${comments.map((c) => `
        <div class="video-comment">
          <div class="vc-meta"><span>${esc(c.nickname || "观众")}</span>${c.ip_label ? `<span>${esc(c.ip_label)}</span>` : ""}${c.digg_count ? `<span>${c.digg_count} 赞</span>` : ""}</div>
          <div class="vc-text">${esc(c.text)}</div>
        </div>`).join("")}
    </div>`).join("");
}

async function loadKnowledge(query) {
  try {
    if (knowledgeTab === "qa") {
      const groups = await api(`/api/knowledge?q=${encodeURIComponent(query || "")}`);
      renderKnowledge(groups);
    } else {
      const list = await api(`/api/video-comments?q=${encodeURIComponent(query || "")}`);
      renderVideoComments(list);
    }
  } catch (err) {
    toast(err.message, "error");
  }
}

function setKnowledgeTab(tab) {
  knowledgeTab = tab;
  document.querySelectorAll("#knowledge-tabs button").forEach((b) => b.classList.toggle("is-active", b.dataset.ktab === tab));
  $("#knowledge-list").style.display = tab === "qa" ? "" : "none";
  $("#video-panel").style.display = tab === "video" ? "" : "none";
  loadKnowledge($("#knowledge-query").value.trim());
}

$("#open-knowledge").addEventListener("click", () => {
  $("#knowledge-query").value = "";
  setKnowledgeTab("qa");
  knowledgeDialog.showModal();
});
$("#knowledge-query").addEventListener("input", (e) => {
  clearTimeout(knowledgeTimer);
  knowledgeTimer = setTimeout(() => loadKnowledge(e.target.value.trim()), 250);
});
$("#knowledge-list").addEventListener("click", (e) => {
  const btn = e.target.closest("[data-rec]");
  if (!btn) return;
  const id = Number(btn.dataset.rec);
  knowledgeDialog.close();
  openAiReport(id);
});
$("#knowledge-tabs").addEventListener("click", (e) => {
  const btn = e.target.closest("[data-ktab]");
  if (btn) setKnowledgeTab(btn.dataset.ktab);
});
$("#video-fetch").addEventListener("click", async () => {
  const url = $("#video-url").value.trim();
  if (!url) return;
  const btn = $("#video-fetch");
  btn.disabled = true;
  btn.textContent = "导入中…";
  try {
    const res = await api("/api/video-comments/fetch", { method: "POST", body: { url } });
    $("#video-url").value = "";
    await loadKnowledge($("#knowledge-query").value.trim());
    toast(`已导入 ${res.fetched} 条评论（新增 ${res.added} 条）`, "success");
  } catch (err) {
    toast(err.message, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "导入评论";
  }
});

/* ---------- 主题 ---------- */

const isDark = () => {
  const t = document.documentElement.dataset.theme;
  return t ? t === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
};
const renderThemeBtn = () => ($("#theme-toggle").innerHTML = isDark() ? icon("sun") : icon("moon"));
$("#theme-toggle").addEventListener("click", () => {
  const next = isDark() ? "light" : "dark";
  document.documentElement.dataset.theme = next;
  try { localStorage.setItem("theme", next); } catch {}
  renderThemeBtn();
});
renderThemeBtn();

/* ---------- 其他 ---------- */

document.addEventListener("error", (e) => {
  if (e.target instanceof HTMLImageElement && e.target.closest(".avatar")) e.target.remove();
}, true);

document.addEventListener("visibilitychange", () => {
  if (!document.hidden) refreshAll();
});

tickTimers();
setInterval(tickTimers, 1000);
refreshAll().finally(schedulePoll);
