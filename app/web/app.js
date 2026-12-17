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
  folder: svg('<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>'),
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

let startupFlowReady = false;

const library = {
  filters: { q: "", streamer_id: "", ai_status: "", from: "", to: "", sort: "newest", rec_status: "all" },
  total: 0,
  hasMore: false,
  seq: 0,
  loading: false,
};

function hasLibraryFilters() {
  const f = library.filters;
  return !!(f.q || f.streamer_id || f.ai_status || f.from || f.to || (f.rec_status && f.rec_status !== "all"));
}

function buildLibraryParams(offset, limit) {
  const f = library.filters;
  const p = new URLSearchParams();
  if (f.q) p.set("q", f.q);
  if (f.streamer_id) p.set("streamer_id", f.streamer_id);
  if (f.ai_status) p.set("ai_status", f.ai_status);
  if (f.rec_status && f.rec_status !== "all") p.set("rec_status", f.rec_status);
  if (f.from) p.set("date_from", f.from);
  if (f.to) p.set("date_to", f.to);
  p.set("sort", f.sort || "newest");
  p.set("limit", limit);
  p.set("offset", offset);
  return p;
}

function renderStreamerFilter() {
  const sel = $("#rec-streamer");
  if (!sel) return;
  const current = library.filters.streamer_id;
  sel.innerHTML = '<option value="">全部主播</option>' + state.streamers
    .map((s) => `<option value="${s.id}">${esc(s.nickname || s.web_rid || "未命名")}</option>`)
    .join("");
  const stillThere = [...sel.options].some((o) => o.value === current);
  sel.value = stillThere ? current : "";
  if (!stillThere && current) library.filters.streamer_id = "";
}

async function refreshStreamers() {
  const list = await api("/api/streamers");
  state.fetchedAt = Date.now();
  state.streamers = list;
  const json = JSON.stringify(list);
  if (json !== state.lastStreamers) {
    state.lastStreamers = json;
    renderStreamers();
    renderStreamerFilter();
  } else {
    renderSummary();
  }
}

async function refreshRecordings() {
  const seq = ++library.seq;
  // 定时刷新时保留已经「加载更多」出来的条数
  const limit = Math.min(100, Math.max(20, state.recordings.length || 20));
  const params = buildLibraryParams(0, limit);
  const data = await api(`/api/library/recordings?${params}`);
  if (seq !== library.seq) return;
  state.recordings = data.items;
  library.total = data.total;
  library.hasMore = data.has_more;
  const json = JSON.stringify([params.toString(), data.items]);
  if (json !== state.lastRecordings) {
    state.lastRecordings = json;
    renderRecordings();
  }
}

async function loadLibrary({ append = false, limitCount = 20 } = {}) {
  if (append && library.loading) return;
  const seq = ++library.seq;
  library.loading = true;
  const offset = append ? state.recordings.length : 0;
  const limit = append ? 20 : limitCount;
  const params = buildLibraryParams(offset, limit);
  try {
    const data = await api(`/api/library/recordings?${params}`);
    if (seq !== library.seq) return;
    state.recordings = append ? state.recordings.concat(data.items) : data.items;
    library.total = data.total;
    library.hasMore = data.has_more;
    state.lastRecordings = JSON.stringify([buildLibraryParams(0, limit).toString(), state.recordings]);
    renderRecordings();
  } catch (err) {
    if (seq === library.seq) toast(err.message, "error");
  } finally {
    if (seq === library.seq) library.loading = false;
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
  if (startupFlowReady) armUpdateChecksAfterStartup();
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
  if (st.live_status === "limited") return { cls: "pill-off-window", label: "检测受限" };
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
    const cls = st.live_status === "limited" ? "notice" : "notice is-error";
    notices.push(`<div class="${cls}">${icon("alert")}<span>${esc(st.last_error)}</span></div>`);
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
  const sizeBytes = live ? live.size_bytes : (r.video_cleaned_at ? (r.original_size_bytes || r.size_bytes) : r.size_bytes);
  return `
    <div class="rec-row ${r.status === "recording" ? "is-recording" : ""}" data-id="${r.id}">
      <div class="rec-main">
        <button type="button" class="rec-title rec-title-btn" data-action="detail" title="${esc(r.title || '未命名直播')} · 打开详情">${STATUS_PILL[r.status] || ""}${esc(r.title || "未命名直播")}</button>
        <div class="rec-meta">
          <span>${esc(r.streamer_name || "手动录制")}</span>
          <span>${fmtDate(r.started_at)}</span>
          ${duration}
          <span>${fmtBytes(sizeBytes)}</span>
          ${r.video_cleaned_at ? '<span>视频已清理 · 笔记保留</span>' : ""}
          ${r.error ? `<span class="warn" title="${esc(r.error)}">${esc(r.error)}</span>` : ""}
          ${r.ai_status === "failed" && r.ai_error ? `<span class="warn" title="${esc(r.ai_error)}">AI：${esc(r.ai_error)}</span>` : ""}
        </div>
        ${progressBlock}
      </div>
      <div class="rec-actions">
        ${aiAction}
        ${r.url ? `<button class="btn btn-sm" data-action="play">${icon("play")} 播放</button>` : ""}
        ${r.file_exists ? `<button class="icon-btn" data-action="reveal" title="在访达中显示" aria-label="在访达中显示">${icon("folder")}</button>` : ""}
        ${r.file_exists ? `<button class="icon-btn" data-action="copy-path" title="复制文件路径" aria-label="复制文件路径">${icon("copy")}</button>` : ""}
        ${r.status !== "recording" ? `<button class="icon-btn is-danger" data-action="delete-rec" title="删除" aria-label="删除">${icon("trash")}</button>` : ""}
      </div>
    </div>`;
}

function visibleRecordings() {
  return state.recordings;
}

function renderRecordings() {
  const list = visibleRecordings();
  const box = $("#recordings");
  if (!list.length) {
    const message = hasLibraryFilters()
      ? "没有符合筛选条件的录像，换个关键词或清空筛选试试。"
      : "还没有录像。主播在时段内开播后会自动录到这里。";
    box.innerHTML = `<div class="empty">${icon("video")}<span>${message}</span></div>`;
  } else {
    box.innerHTML = list.map(recRowHTML).join("");
  }
  $("#recordings-meta").textContent = library.total ? `共 ${library.total} 段` : "";
  const wrap = $("#rec-more-wrap");
  wrap.hidden = !list.length;
  $("#rec-more").hidden = !library.hasMore;
  $("#rec-more").disabled = false;
  $("#rec-more").textContent = "加载更多";
  $("#rec-count").textContent = list.length ? `已显示 ${list.length} / ${library.total}` : "";
  const hint = $("#rec-active-hint");
  if (hint) hint.textContent = hasLibraryFilters() ? "已应用筛选条件" : "";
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
const knowledgeDialog = $("#knowledge-dialog");
const confirmDialog = $("#confirm-dialog");
const updateDialog = $("#update-dialog");

let settingsTab = "record";
let settingsDirty = false;

function setSettingsDirty(dirty) {
  settingsDirty = !!dirty;
  const el = $("#settings-save-state");
  if (!el) return;
  el.textContent = settingsDirty ? "有未保存的修改" : "没有未保存的修改";
  el.classList.toggle("is-dirty", settingsDirty);
}

function switchSettingsTab(tab) {
  settingsTab = tab;
  document.querySelectorAll("#settings-tabs button").forEach((b) => {
    const active = b.dataset.stab === tab;
    b.classList.toggle("is-active", active);
    b.setAttribute("aria-selected", active ? "true" : "false");
  });
  document.querySelectorAll("#settings-form .settings-panel").forEach((p) => {
    p.hidden = p.dataset.spanel !== tab;
  });
  const scroll = $("#settings-scroll");
  if (scroll) scroll.scrollTop = 0;
}

async function ensureAiAnalysisReady() {
  let info;
  try {
    info = await api("/api/settings");
  } catch (err) {
    toast(err.message, "error");
    return false;
  }
  const enabled = !!info.ai_enabled;
  const configured = !!(String(info.ai_base_url || "").trim() && String(info.ai_model || "").trim());
  if (enabled && configured) return true;
  const go = await confirmDialogAsk({
    title: enabled ? "AI 配置还没完成" : "AI 学习笔记未启用",
    message: enabled
      ? "还需要填写 AI 接口地址和模型，点「去设置」继续配置，配置好后就能生成 AI 笔记。"
      : "请先在设置里启用 AI 学习笔记并填好接口和模型，再回来生成笔记和问答。",
    ok: "去设置",
    tone: "primary",
  });
  if (go) {
    settingsTab = "ai";
    await openSettings();
  }
  return false;
}

function syncSettingsDependentFields() {
  const f = $("#settings-form").elements;
  const proxyField = $("#proxy-url-field");
  if (proxyField) proxyField.hidden = f.proxy_mode.value !== "custom";
  if (f.retention_days) f.retention_days.disabled = !f.retention_enabled.checked;
}

async function requestCloseSettings() {
  if (!settingsDialog.open) return;
  if (settingsDirty) {
    const ok = await confirmDialogAsk({
      title: "放弃未保存的修改？",
      message: "设置还没有保存，关闭后本次修改会丢失。",
      ok: "放弃修改",
    });
    if (!ok) return;
  }
  settingsDirty = false;
  setSettingsDirty(false);
  closeDialog(settingsDialog);
}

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
    if (e.target === settingsDialog) {
      requestCloseSettings();
      return;
    }
    if (e.target === updateDialog) {
      snoozeCurrentUpdate();
      return;
    }
    closeDialog(e.target);
  }
}, true);

let confirmResolve = null;
function confirmDialogAsk({ title, message, ok = "删除", extra = "", tone = "danger" }) {
  $("#confirm-title").textContent = title;
  $("#confirm-message").textContent = message;
  const okBtn = $("#confirm-ok");
  okBtn.textContent = ok;
  okBtn.className = `btn ${tone === "primary" ? "btn-primary" : "btn-danger"}`;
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

/* ---------- 旧版 App 迁移提示 ---------- */

const legacyAppDialog = $("#legacy-app-dialog");
let legacyRemoving = false;

function renderLegacyApps(apps) {
  $("#legacy-app-list").innerHTML = (apps || []).map((app) => `
    <div class="legacy-app-item">
      <div class="legacy-app-meta">
        <b>${esc(app.name || "直播录制.app")}</b>
        ${app.version ? `<span class="legacy-app-ver">版本 ${esc(app.version)}</span>` : ""}
      </div>
      <code class="legacy-app-path">${esc(app.path || "")}</code>
    </div>`).join("");
}

function showLegacyResult(ok, title, detail) {
  const result = $("#legacy-app-result");
  result.hidden = false;
  result.className = `legacy-app-result ${ok ? "is-ok" : "is-error"}`;
  result.innerHTML = `<div><b>${esc(title)}</b>${detail ? `<span>${esc(detail)}</span>` : ""}</div>`;
}

function resetLegacyDialog() {
  $("#legacy-app-body").hidden = false;
  const result = $("#legacy-app-result");
  result.hidden = true;
  result.className = "legacy-app-result";
  result.innerHTML = "";
  const remove = $("#legacy-app-remove");
  remove.hidden = false;
  remove.disabled = false;
  remove.classList.remove("is-loading");
  remove.textContent = "移除旧版 App";
  delete remove.dataset.idleLabel;
  const later = $("#legacy-app-later");
  later.hidden = false;
  later.disabled = false;
  $("#legacy-app-done").hidden = true;
}

function openLegacyAppDialog(info) {
  resetLegacyDialog();
  renderLegacyApps(info.apps || []);
  if (!legacyAppDialog.open) legacyAppDialog.showModal();
}

async function removeLegacyApps() {
  if (legacyRemoving) return;
  legacyRemoving = true;
  const remove = $("#legacy-app-remove");
  const later = $("#legacy-app-later");
  later.disabled = true;
  setBtnLoading(remove, true, "正在移除…");
  try {
    const res = await api("/api/legacy-app/remove", { method: "POST" });
    const removed = res.removed || [];
    const errors = res.errors || [];
    const remaining = res.remaining || [];
    if (!errors.length && !remaining.length) {
      const names = removed.map((item) => item.name).filter(Boolean).join("、") || "直播录制.app";
      showLegacyResult(true, `已移除旧版「${names}」`, "旧版 App 已移到废纸篓；你的设置、主播、录像、转写和 AI 笔记都完整保留。");
      $("#legacy-app-body").hidden = true;
      remove.hidden = true;
      later.hidden = true;
      const done = $("#legacy-app-done");
      done.hidden = false;
      done.focus();
      return;
    }
    const detail = (errors.map((item) => item.message).filter(Boolean).join("；") || "还有旧版 App 没能移除") +
      "。可以点「重试移除」，或在访达里把旧版 App 拖到废纸篓。";
    if (removed.length) showLegacyResult(false, "部分旧版 App 已移除", detail);
    else showLegacyResult(false, "没能移除旧版 App", detail);
    setBtnLoading(remove, false);
    remove.textContent = "重试移除";
    delete remove.dataset.idleLabel;
    later.disabled = false;
  } catch (err) {
    showLegacyResult(false, "移除失败", `${err.message}。可以点「重试移除」，或在访达里把旧版 App 拖到废纸篓。`);
    setBtnLoading(remove, false);
    remove.textContent = "重试移除";
    delete remove.dataset.idleLabel;
    later.disabled = false;
  } finally {
    legacyRemoving = false;
  }
}

$("#legacy-app-remove").addEventListener("click", removeLegacyApps);
$("#legacy-app-later").addEventListener("click", () => closeDialog(legacyAppDialog));
$("#legacy-app-done").addEventListener("click", () => closeDialog(legacyAppDialog));
legacyAppDialog.addEventListener("close", () => {
  legacyRemoving = false;
  maybeStartTour();
  armUpdateChecksAfterStartup();
});

async function maybeCheckLegacyApp() {
  if (state.serverDown) return false;
  try {
    const info = await api("/api/legacy-app");
    if (!info?.found || !(info.apps || []).length) return false;
    openLegacyAppDialog(info);
    return true;
  } catch {
    return false;
  }
}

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

let checkAllLockedUntil = 0;
$("#check-all").addEventListener("click", async (e) => {
  const btn = e.currentTarget;
  if (Date.now() < checkAllLockedUntil) return;
  checkAllLockedUntil = Date.now() + 3000;
  await withSpinner(btn, async () => {
    try {
      const res = await api("/api/streamers/check-all", { method: "POST" });
      await refreshStreamers();
      if (!res.checked) {
        toast("还没有添加主播", "info");
        return;
      }
      const parts = [`已检测 ${res.checked} 个主播`];
      if (res.live) parts.push(`${res.live} 个直播中`);
      if (res.limited) parts.push(`${res.limited} 个检测受限，稍后自动重试`);
      if (res.errors) parts.push(`${res.errors} 个检测出错`);
      toast(parts.join("，") + "（不会自动开始录制）", (res.errors || res.limited) ? "info" : "success");
    } catch (err) {
      toast(err.message, "error");
    }
  });
});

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
  library.filters.rec_status = btn.dataset.filter;
  document.querySelectorAll("#rec-filter button").forEach((b) => b.classList.toggle("is-active", b === btn));
  state.lastRecordings = "";
  loadLibrary({ limitCount: 20 });
});

let recSearchTimer = null;
function applyLibraryFilterChange() {
  state.lastRecordings = "";
  loadLibrary({ limitCount: 20 });
}
$("#rec-search").addEventListener("input", (e) => {
  clearTimeout(recSearchTimer);
  recSearchTimer = setTimeout(() => {
    library.filters.q = e.target.value.trim();
    applyLibraryFilterChange();
  }, 260);
});
$("#rec-streamer").addEventListener("change", (e) => {
  library.filters.streamer_id = e.target.value;
  applyLibraryFilterChange();
});
$("#rec-ai-status").addEventListener("change", (e) => {
  library.filters.ai_status = e.target.value;
  applyLibraryFilterChange();
});
$("#rec-sort").addEventListener("change", (e) => {
  library.filters.sort = e.target.value;
  applyLibraryFilterChange();
});
$("#rec-from").addEventListener("change", (e) => {
  library.filters.from = e.target.value;
  applyLibraryFilterChange();
});
$("#rec-to").addEventListener("change", (e) => {
  library.filters.to = e.target.value;
  applyLibraryFilterChange();
});
$("#rec-reset").addEventListener("click", () => {
  library.filters = { q: "", streamer_id: "", ai_status: "", from: "", to: "", sort: "newest", rec_status: "all" };
  state.filter = "all";
  $("#rec-search").value = "";
  $("#rec-streamer").value = "";
  $("#rec-ai-status").value = "";
  $("#rec-sort").value = "newest";
  $("#rec-from").value = "";
  $("#rec-to").value = "";
  document.querySelectorAll("#rec-filter button").forEach((b) => b.classList.toggle("is-active", b.dataset.filter === "all"));
  renderStreamerFilter();
  applyLibraryFilterChange();
});
$("#rec-more").addEventListener("click", async () => {
  const btn = $("#rec-more");
  btn.disabled = true;
  btn.textContent = "加载中…";
  await loadLibrary({ append: true });
  btn.disabled = false;
  btn.textContent = "加载更多";
});

$("#recordings").addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-action]");
  if (!btn) return;
  const id = Number(btn.closest("[data-id]").dataset.id);
  const rec = state.recordings.find((r) => r.id === id);
  if (!rec) return;
  const action = btn.dataset.action;
  if (action === "play" || action === "detail") {
    openDetail(id);
  } else if (action === "ai-report") {
    openDetail(id);
  } else if (action === "ai-analyze") {
    if (!(await ensureAiAnalysisReady())) return;
    try {
      await api(`/api/recordings/${id}/analyze`, { method: "POST" });
      state.lastRecordings = "";
      await refreshAll();
      toast("已加入 AI 分析队列", "success");
    } catch (err) {
      toast(err.message, "error");
    }
  } else if (action === "reveal") {
    try {
      await api(`/api/recordings/${id}/reveal`, { method: "POST" });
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

const AI_DEFAULT_HINT = "模型不写死：先选 DeepSeek 或 GLM Coding Plan 预设，填好 API Key 后点「获取模型」，从接口返回的列表选择；获取失败也可以手动填写模型名。";
const DEEPSEEK_BASE_URL = "https://api.deepseek.com/v1";
const GLM_BASE_URL = "https://open.bigmodel.cn/api/coding/paas/v4";
let aiModelsCache = { base: "", models: [] };

function setAiHint(message, type = "") {
  const el = $("#ai-config-hint");
  el.textContent = message;
  el.classList.toggle("is-ok", type === "ok");
  el.classList.toggle("is-error", type === "error");
}

function fillAiModelOptions(models, preferred = "") {
  const sel = $("#s-ai-model-select");
  const input = $("#settings-form").elements.ai_model;
  const current = (preferred || input.value || "").trim();
  let value = models.includes(current) ? current : "";
  if (!value && !current) {
    // 使用接口返回的模型列表做推荐，而不是写死模型名
    const suggestion = models.find((m) => m.toLowerCase() === "deepseek-chat") || (models.length === 1 ? models[0] : "");
    if (suggestion) {
      value = suggestion;
      input.value = suggestion;
      setSettingsDirty(true);
    }
  }
  sel.innerHTML = '<option value="">从接口返回的模型列表选择…</option>' +
    models.map((m) => `<option value="${esc(m)}">${esc(m)}</option>`).join("");
  sel.value = models.includes(value) ? value : "";
}

function syncAiModelSelect() {
  const input = $("#settings-form").elements.ai_model;
  const sel = $("#s-ai-model-select");
  const val = input.value.trim();
  sel.value = [...sel.options].some((o) => o.value === val) ? val : "";
}

async function openSettings() {
  let info;
  try {
    info = await api("/api/settings");
  } catch (err) {
    toast(err.message, "error");
    return;
  }
  const form = $("#settings-form");
  for (const key of ["output_dir", "record_format", "video_quality", "poll_interval_sec", "stall_timeout_sec", "min_free_gb", "retention_days", "proxy_mode", "proxy_url", "ai_base_url", "ai_model", "ai_api_key", "update_manifest_url"]) {
    form.elements[key].value = info[key] ?? "";
  }
  for (const key of ["notify", "keep_original", "ai_enabled", "ai_auto_analyze", "ai_chat_capture", "retention_enabled"]) {
    form.elements[key].checked = !!info[key];
  }
  // 只恢复之前从接口获取、且接口地址没变的模型列表；不会写死任何模型名
  const sel = $("#s-ai-model-select");
  if (aiModelsCache.base && aiModelsCache.base === (info.ai_base_url || "") && aiModelsCache.models.length) {
    fillAiModelOptions(aiModelsCache.models, info.ai_model || "");
  } else {
    sel.innerHTML = '<option value="">点「获取模型」从接口加载可用模型</option>';
    sel.value = "";
  }
  setAiHint(AI_DEFAULT_HINT, "");
  const updateStatus = $("#settings-update-status");
  updateStatus.textContent = `当前版本 ${info.app_version || ""}`;
  updateStatus.classList.remove("is-ok", "is-error");
  $("#settings-update-notes").hidden = true;
  $("#settings-download-update").hidden = true;
  $("#settings-env").innerHTML = [
    info.ffmpeg_ok
      ? `${icon("check")} ffmpeg 可用`
      : `${icon("alert")} <span class="hint is-error">找不到 ffmpeg，请先安装：brew install ffmpeg</span>`,
    `保存目录：<span class="tnum">${esc(info.output_dir_resolved)}</span>`,
    `ffmpeg：<span class="tnum">${esc(info.ffmpeg_resolved)}</span>`,
  ].join(" · ");
  setSettingsDirty(false);
  syncSettingsDependentFields();
  switchSettingsTab(settingsTab || "record");
  settingsDialog.showModal();
}

$("#open-settings").addEventListener("click", openSettings);

$("#settings-tabs").addEventListener("click", (e) => {
  const btn = e.target.closest("[data-stab]");
  if (btn) switchSettingsTab(btn.dataset.stab);
});
$("#settings-form").addEventListener("input", (e) => {
  setSettingsDirty(true);
  if (["proxy_mode", "retention_enabled"].includes(e.target?.name)) syncSettingsDependentFields();
});
$("#settings-form").addEventListener("change", (e) => {
  setSettingsDirty(true);
  if (["proxy_mode", "retention_enabled"].includes(e.target?.name)) syncSettingsDependentFields();
});
$("#settings-cancel").addEventListener("click", requestCloseSettings);
settingsDialog.addEventListener("close", () => {
  settingsDirty = false;
  setSettingsDirty(false);
});
$("#settings-open-diagnostics").addEventListener("click", () => openDiagnostics());

function applyAiPreset(baseUrl, label) {
  const f = $("#settings-form").elements;
  f.ai_base_url.value = baseUrl;
  f.ai_model.value = "";
  aiModelsCache = { base: "", models: [] };
  $("#s-ai-model-select").innerHTML = '<option value="">点「获取模型」从接口加载可用模型</option>';
  $("#s-ai-model-select").value = "";
  setAiHint(`已填入 ${label} 接口地址并清空旧模型。接着填好 API Key，点「获取模型」从接口返回的列表选择模型，再点「测试连接」。`, "");
  setSettingsDirty(true);
}

$("#ai-use-deepseek").addEventListener("click", () => applyAiPreset(DEEPSEEK_BASE_URL, "DeepSeek"));
$("#ai-use-glm").addEventListener("click", () => applyAiPreset(GLM_BASE_URL, "GLM Coding Plan"));

$("#ai-fetch-models").addEventListener("click", async () => {
  const form = $("#settings-form");
  const f = form.elements;
  const base = f.ai_base_url.value.trim();
  if (!base) {
    setAiHint("请先填写 AI 接口地址", "error");
    return;
  }
  const btn = $("#ai-fetch-models");
  btn.disabled = true;
  btn.textContent = "获取中…";
  setAiHint("正在从接口获取模型列表…", "");
  try {
    const res = await api("/api/ai/models", { method: "POST", body: { base_url: base, api_key: f.ai_api_key.value.trim() } });
    const models = res.models || [];
    aiModelsCache = { base: res.base_url || base, models };
    fillAiModelOptions(models, f.ai_model.value.trim());
    setAiHint(`已从接口获取 ${models.length} 个模型，请选择模型或继续手动填写。`, "ok");
  } catch (err) {
    setAiHint(err.message, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "获取模型";
  }
});

$("#s-ai-model-select").addEventListener("change", (e) => {
  const val = e.target.value;
  if (val) {
    $("#settings-form").elements.ai_model.value = val;
    setAiHint(`已选择模型：${val}`, "");
  }
});
$("#s-ai-model").addEventListener("input", syncAiModelSelect);

$("#ai-test-connection").addEventListener("click", async () => {
  const f = $("#settings-form").elements;
  const base = f.ai_base_url.value.trim();
  const model = f.ai_model.value.trim();
  if (!base || !model) {
    setAiHint("请先填写接口地址，并选择或填写模型", "error");
    return;
  }
  const btn = $("#ai-test-connection");
  btn.disabled = true;
  btn.textContent = "测试中…";
  setAiHint("正在测试连接（会发送一条很小的测试请求）…", "");
  try {
    const res = await api("/api/ai/test", { method: "POST", body: { base_url: base, model, api_key: f.ai_api_key.value.trim() } });
    setAiHint(`${icon("check")} 连接成功：模型 ${res.model} 可用（${res.latency_ms} ms）`.replace(/<[^>]+>/g, ""), "ok");
  } catch (err) {
    setAiHint(err.message, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "测试连接";
  }
});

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
    retention_enabled: f.retention_enabled.checked,
    retention_days: Number(f.retention_days.value),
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
    update_manifest_url: f.update_manifest_url.value.trim(),
  };
  try {
    await api("/api/settings", { method: "PUT", body });
    settingsDirty = false;
    setSettingsDirty(false);
    closeDialog(settingsDialog);
    toast("设置已保存", "success");
  } catch (err) {
    toast(err.message, "error");
  }
});

/* ---------- 应用更新检查 ---------- */

let latestUpdateInfo = null;
const UPDATE_LAST_CHECK_KEY = ["douyin", "update-check-v2"].join("-");
const UPDATE_IGNORED_VERSION_KEY = "douyin-update-ignored-version";
const UPDATE_INTERVAL_MS = 24 * 60 * 60 * 1000;
const UPDATE_FAILURE_RETRY_MS = 60 * 60 * 1000;
const UPDATE_SNOOZE_MS = 24 * 60 * 60 * 1000;
const UPDATE_TIMER_MS = 10 * 60 * 1000;
const UPDATE_PROMPT_RETRY_MS = 2000;

let updateCheckInFlight = null;
let updateChecksArmed = false;
let updateTimerStarted = false;
let hasUpdateNotice = false;
let updateSnooze = null;
let updateSnoozeTimer = null;
let updatePromptRetryTimer = null;
let updatePromptedVersion = "";

const cleanVersion = (v) => String(v || "").trim().replace(/^v/i, "");

function openExternal(url) {
  if (!url) return;
  const a = document.createElement("a");
  a.href = url;
  a.target = "_blank";
  a.rel = "noopener";
  a.style.display = "none";
  document.body.appendChild(a);
  a.click();
  setTimeout(() => a.remove(), 800);
}

function updateDownloadUrl(info) {
  return info?.download_url || info?.release_url || "";
}

function setBtnLoading(btn, loading, text = "处理中…") {
  if (!btn) return;
  const label = btn.querySelector(".btn-label");
  if (loading) {
    btn.dataset.idleLabel = label ? label.textContent : btn.textContent.trim();
    btn.classList.add("is-loading");
    btn.disabled = true;
    if (label) label.textContent = text;
    else btn.textContent = text;
  } else {
    btn.classList.remove("is-loading");
    btn.disabled = false;
    if (label) label.textContent = btn.dataset.idleLabel || label.textContent;
    else btn.textContent = btn.dataset.idleLabel || "";
  }
}

function readUpdateCheckState() {
  try {
    const raw = localStorage.getItem(UPDATE_LAST_CHECK_KEY);
    if (raw) {
      const obj = JSON.parse(raw);
      if (obj && typeof obj === "object") {
        return {
          at: Number(obj.at || 0),
          failedAt: Number(obj.failedAt || 0),
          version: String(obj.version || ""),
        };
      }
    }
  } catch {}
  return { at: 0, failedAt: 0, version: "" };
}

function writeUpdateCheckState(state) {
  try { localStorage.setItem(UPDATE_LAST_CHECK_KEY, JSON.stringify(state)); } catch {}
}

function readIgnoredUpdateVersion() {
  try { return localStorage.getItem(UPDATE_IGNORED_VERSION_KEY) || ""; } catch { return ""; }
}

function writeIgnoredUpdateVersion(version) {
  try {
    if (version) localStorage.setItem(UPDATE_IGNORED_VERSION_KEY, String(version));
    else localStorage.removeItem(UPDATE_IGNORED_VERSION_KEY);
  } catch {}
}

function isUpdateVersionIgnored(version) {
  return !!version && readIgnoredUpdateVersion() === String(version);
}

function isUpdateCheckDue() {
  const st = readUpdateCheckState();
  if (st.failedAt > st.at) return Date.now() - st.failedAt >= UPDATE_FAILURE_RETRY_MS;
  return Date.now() - st.at >= UPDATE_INTERVAL_MS;
}

async function fetchUpdateInfo() {
  if (updateCheckInFlight) return updateCheckInFlight;
  const request = (async () => {
    try {
      const info = await api("/api/update/check");
      latestUpdateInfo = info;
      const prev = readUpdateCheckState();
      writeUpdateCheckState({
        at: Date.now(),
        failedAt: 0,
        version: String(info.current_version || prev.version || ""),
      });
      return info;
    } catch (err) {
      const prev = readUpdateCheckState();
      writeUpdateCheckState({ at: prev.at, failedAt: Date.now(), version: prev.version });
      throw err;
    }
  })();
  updateCheckInFlight = request;
  try { return await request; } finally {
    if (updateCheckInFlight === request) updateCheckInFlight = null;
  }
}

function refreshUpdateButtonLabel() {
  const btn = $("#open-update");
  if (!btn || btn.classList.contains("is-loading")) return;
  const label = btn.querySelector(".btn-label");
  if (label) label.textContent = hasUpdateNotice ? "有新版本" : "检查更新";
}

function setUpdateIndicator(on) {
  hasUpdateNotice = !!on;
  const btn = $("#open-update");
  if (btn) {
    btn.classList.toggle("has-update", hasUpdateNotice);
    btn.title = hasUpdateNotice ? "发现新版本，点击查看" : "检查是否有新版本";
  }
  const dot = $("#update-dot");
  if (dot) dot.hidden = !hasUpdateNotice;
  refreshUpdateButtonLabel();
}

function showUpdateBanner(info) {
  const version = cleanVersion(info?.latest_version);
  if (!version) return;
  $("#update-banner-version").textContent = `v${version}`;
  $("#update-banner").hidden = false;
  setUpdateIndicator(true);
}

function hideUpdateBanner() {
  const banner = $("#update-banner");
  if (banner) banner.hidden = true;
  setUpdateIndicator(false);
}

function clearUpdateSnooze() {
  updateSnooze = null;
  clearTimeout(updateSnoozeTimer);
  updateSnoozeTimer = null;
}

function setUpdateSnooze(version, ms = UPDATE_SNOOZE_MS) {
  clearTimeout(updateSnoozeTimer);
  updateSnoozeTimer = null;
  updateSnooze = version ? { version: String(version), until: Date.now() + ms } : null;
  if (!updateSnooze) return;
  const delay = Math.min(Math.max(0, ms), 2147483647);
  updateSnoozeTimer = setTimeout(() => {
    updateSnoozeTimer = null;
    updateSnooze = null;
    const info = latestUpdateInfo;
    if (!info?.update_available) return;
    if (isUpdateVersionIgnored(info.latest_version)) return;
    updatePromptedVersion = "";
    promptUpdateModalWhenIdle(info);
  }, delay);
}

function ignoreUpdateVersion(version) {
  const v = String(version || "");
  if (!v) return;
  writeIgnoredUpdateVersion(v);
  clearUpdateSnooze();
  clearTimeout(updatePromptRetryTimer);
  updatePromptRetryTimer = null;
  hideUpdateBanner();
}

function openUpdateDialog(info) {
  if (!info?.update_available) return;
  latestUpdateInfo = info;
  updatePromptedVersion = String(info.latest_version || "");
  clearTimeout(updatePromptRetryTimer);
  updatePromptRetryTimer = null;
  const version = cleanVersion(info.latest_version);
  $("#update-dialog-version").textContent = version ? `v${version}` : "";
  const current = [];
  if (info.current_version) current.push(`当前版本 ${cleanVersion(info.current_version)}`);
  if (info.published_at) current.push(`发布于 ${String(info.published_at).slice(0, 10)}`);
  const currentEl = $("#update-dialog-current");
  currentEl.textContent = current.join(" · ");
  currentEl.hidden = current.length === 0;
  const notes = String(info.notes || "").trim();
  $("#update-dialog-notes").textContent = notes || "请点击「下载更新」前往发布页查看更新说明。";
  const url = updateDownloadUrl(info);
  const dl = $("#update-dialog-download");
  dl.disabled = !url;
  dl.title = url ? "" : "暂时没有可用的下载地址";
  $("#update-dialog-ignore").disabled = false;
  $("#update-dialog-later").disabled = false;
  showUpdateBanner(info);
  if (!updateDialog.open) updateDialog.showModal();
  dl.focus();
}

function snoozeCurrentUpdate() {
  if (!updateDialog.open) return;
  const info = latestUpdateInfo;
  if (info?.latest_version) {
    const version = String(info.latest_version);
    if (readIgnoredUpdateVersion() === version) writeIgnoredUpdateVersion("");
    setUpdateSnooze(version);
  }
  closeDialog(updateDialog);
}

function promptUpdateModalWhenIdle(info) {
  clearTimeout(updatePromptRetryTimer);
  updatePromptRetryTimer = null;
  if (!info?.update_available) return;
  if (isUpdateVersionIgnored(info.latest_version)) return;
  if (document.hidden) return;
  if (updateDialog.open) return;
  if (updateSnooze && updateSnooze.version === String(info.latest_version) && Date.now() < updateSnooze.until) {
    if (!updateSnoozeTimer) setUpdateSnooze(info.latest_version, updateSnooze.until - Date.now());
    return;
  }
  if (tourActive || legacyAppDialog.open || document.querySelector("dialog[open]")) {
    updatePromptRetryTimer = setTimeout(() => {
      updatePromptRetryTimer = null;
      if (!latestUpdateInfo?.update_available || updateDialog.open) return;
      promptUpdateModalWhenIdle(latestUpdateInfo);
    }, UPDATE_PROMPT_RETRY_MS);
    return;
  }
  openUpdateDialog(info);
}

function promptIfPendingUpdate() {
  if (state.serverDown || document.hidden || tourActive || legacyAppDialog.open) return;
  const info = latestUpdateInfo;
  if (!info?.update_available) return;
  if (isUpdateVersionIgnored(info.latest_version)) return;
  if (updateSnooze) return;
  if (updatePromptedVersion === String(info.latest_version)) return;
  promptUpdateModalWhenIdle(info);
}

async function autoCheckUpdate({ startup = false, force = false } = {}) {
  if (state.serverDown) return null;
  if (!force && !isUpdateCheckDue()) return null;
  try {
    const info = await fetchUpdateInfo();
    if (!info.update_available) {
      hideUpdateBanner();
      return info;
    }
    if (isUpdateVersionIgnored(info.latest_version)) {
      hideUpdateBanner();
      return info;
    }
    showUpdateBanner(info);
    updatePromptedVersion = "";
    if (updateSnooze && updateSnooze.version === String(info.latest_version)) {
      if (Date.now() < updateSnooze.until) {
        if (!updateSnoozeTimer) setUpdateSnooze(info.latest_version, updateSnooze.until - Date.now());
        return info;
      }
      clearUpdateSnooze();
    }
    promptUpdateModalWhenIdle(info);
    return info;
  } catch {
    // 自动检查失败时静默，按重试间隔再查，不打扰使用
    return null;
  }
}

function startUpdateTimer() {
  if (updateTimerStarted) return;
  updateTimerStarted = true;
  setInterval(() => {
    if (!updateChecksArmed || state.serverDown || document.hidden || tourActive || legacyAppDialog.open || updateDialog.open) return;
    if (isUpdateCheckDue()) autoCheckUpdate({ startup: false });
  }, UPDATE_TIMER_MS);
}

function armUpdateChecksAfterStartup() {
  if (updateChecksArmed || state.serverDown) return;
  if (legacyAppDialog.open || tourActive) return;
  if (!parseDetailHash() && !tourSeen()) return; // 等新手引导结束后再检查
  updateChecksArmed = true;
  startUpdateTimer();
  autoCheckUpdate({ startup: true, force: true });
}

function resumeUpdateChecks() {
  if (!updateChecksArmed || state.serverDown || document.hidden || tourActive || legacyAppDialog.open) return;
  if (updateDialog.open) return;
  if (isUpdateCheckDue()) autoCheckUpdate({ startup: false });
  else promptIfPendingUpdate();
}

$("#settings-check-update").addEventListener("click", async () => {
  const btn = $("#settings-check-update");
  const status = $("#settings-update-status");
  const notes = $("#settings-update-notes");
  const dl = $("#settings-download-update");
  setBtnLoading(btn, true, "检查中…");
  status.classList.remove("is-ok", "is-error");
  notes.hidden = true;
  dl.hidden = true;
  try {
    const info = await fetchUpdateInfo();
    if (info.update_available) {
      const version = String(info.latest_version || "");
      if (readIgnoredUpdateVersion() === version) writeIgnoredUpdateVersion("");
      if (updateSnooze && updateSnooze.version === version) clearUpdateSnooze();
      status.textContent = `发现新版本 v${cleanVersion(version)}（当前 ${cleanVersion(info.current_version)}）`;
      status.classList.add("is-ok");
      notes.textContent = info.notes || "点击「下载更新」打开下载页面。";
      notes.hidden = !notes.textContent;
      dl.hidden = !updateDownloadUrl(info);
      showUpdateBanner(info);
    } else {
      hideUpdateBanner();
      status.textContent = `已是最新版本（${info.current_version}）`;
      status.classList.add("is-ok");
    }
  } catch (err) {
    status.textContent = `检查更新失败：${err.message}`;
    status.classList.add("is-error");
    notes.textContent = "检查失败不影响正常使用；可稍后重试，或在上面更换更新检查地址。";
    notes.hidden = false;
  } finally {
    setBtnLoading(btn, false);
  }
});

$("#settings-download-update").addEventListener("click", () => {
  const url = updateDownloadUrl(latestUpdateInfo);
  if (url) openExternal(url);
});

$("#open-update").addEventListener("click", async (e) => {
  const btn = e.currentTarget;
  setBtnLoading(btn, true, "检查中…");
  try {
    const info = await fetchUpdateInfo();
    if (info.update_available) {
      const version = String(info.latest_version || "");
      if (readIgnoredUpdateVersion() === version) writeIgnoredUpdateVersion("");
      if (updateSnooze && updateSnooze.version === version) clearUpdateSnooze();
      openUpdateDialog(info);
    } else {
      hideUpdateBanner();
      toast(`已是最新版本（${info.current_version}）`, "success");
    }
  } catch (err) {
    toast(err.message, "error");
  } finally {
    setBtnLoading(btn, false);
    refreshUpdateButtonLabel();
  }
});

$("#update-banner-download").addEventListener("click", () => {
  const url = updateDownloadUrl(latestUpdateInfo);
  if (url) openExternal(url);
});
$("#update-banner-dismiss").addEventListener("click", () => {
  ignoreUpdateVersion(latestUpdateInfo?.latest_version);
});

$("#update-dialog-download").addEventListener("click", () => {
  const url = updateDownloadUrl(latestUpdateInfo);
  if (url) openExternal(url);
  closeDialog(updateDialog);
});
$("#update-dialog-later").addEventListener("click", snoozeCurrentUpdate);
$("#update-dialog-ignore").addEventListener("click", () => {
  ignoreUpdateVersion(latestUpdateInfo?.latest_version);
  closeDialog(updateDialog);
});

window.addEventListener("liveglean:resume", resumeUpdateChecks);
window.addEventListener("focus", resumeUpdateChecks);

/* ---------- 环境检测与修复 ---------- */

const diagnosticsDialog = $("#diagnostics-dialog");

function renderDiagnostics(report) {
  const checks = report.checks || [];
  const errors = Number(report.errors || 0);
  const warnings = Number(report.warnings || 0);
  const fixable = Number(report.fixable || 0);
  const summary = $("#diagnostics-summary");
  if (!errors && !warnings) {
    summary.innerHTML = '<span class="pill pill-done">全部正常</span><span>录制所需环境已就绪，可以放心使用。</span>';
  } else if (!errors) {
    summary.innerHTML = `<span class="pill pill-unanswered">有 ${warnings} 项需要注意</span><span>没有发现阻塞录制的问题，按下面提示确认即可。</span>`;
  } else {
    summary.innerHTML = `<span class="pill pill-error">发现 ${errors} 个问题</span><span>${warnings ? `另有 ${warnings} 项提示，` : ""}按下面建议处理。</span>`;
  }
  $("#diagnostics-list").innerHTML = checks.map((c) => {
    const status = c.status || "warning";
    const tag = status === "ok" ? "正常" : status === "warning" ? "注意" : "异常";
    return `<div class="diag-row is-${esc(status)}">
      <span class="diag-icon">${status === "ok" ? icon("check") : icon("alert")}</span>
      <div class="diag-main">
        <div class="diag-label">
          <b>${esc(c.label || "")}</b>
          <span class="diag-tag">${tag}</span>
          ${c.fixable ? '<span class="diag-fix-tag">可一键修复</span>' : ""}
        </div>
        <div class="diag-detail">${esc(c.detail || "")}</div>
        ${c.hint ? `<div class="diag-hint">${esc(c.hint)}</div>` : ""}
      </div>
    </div>`;
  }).join("");
  const env = report.environment || {};
  const envParts = [];
  if (env.version) envParts.push(`版本 ${env.version}`);
  if (env.platform) envParts.push(env.platform);
  if (env.port) envParts.push(`端口 ${env.port}`);
  if (env.data_dir) envParts.push(`数据目录 ${env.data_dir}`);
  if (env.log_dir) envParts.push(`日志目录 ${env.log_dir}`);
  $("#diagnostics-env").textContent = envParts.join(" · ");
  const btn = $("#diagnostics-repair");
  btn.disabled = fixable === 0;
  btn.textContent = fixable ? `一键修复（${fixable} 项）` : (errors || warnings ? "需手动处理" : "全部正常");
}

async function loadDiagnostics() {
  const summary = $("#diagnostics-summary");
  const list = $("#diagnostics-list");
  const btn = $("#diagnostics-repair");
  summary.innerHTML = '<span class="pill">检测中…</span><span>正在检查录制环境，请稍候。</span>';
  list.innerHTML = '<div class="diag-empty">正在检测…</div>';
  $("#diagnostics-env").textContent = "";
  btn.disabled = true;
  btn.textContent = "检测中…";
  try {
    const report = await api("/api/diagnostics");
    renderDiagnostics(report);
  } catch (err) {
    summary.innerHTML = '<span class="pill pill-error">检测失败</span>';
    list.innerHTML = `<div class="diag-empty">${esc(err.message)}</div>
      <div class="diag-hint">如果提示请求失败（404）或连不上本地服务，可能是后台服务还是旧版本：点菜单栏红色圆点 →「退出并停止后台录制…」，再重新打开新版 App。</div>`;
    btn.disabled = true;
    btn.textContent = "无法检测";
  }
}

async function openDiagnostics() {
  if (!diagnosticsDialog.open) diagnosticsDialog.showModal();
  await loadDiagnostics();
}

$("#open-diagnostics").addEventListener("click", openDiagnostics);
$("#diagnostics-refresh").addEventListener("click", loadDiagnostics);
$("#diagnostics-repair").addEventListener("click", async () => {
  const btn = $("#diagnostics-repair");
  btn.disabled = true;
  btn.textContent = "修复中…";
  try {
    const res = await api("/api/diagnostics/repair", { method: "POST" });
    renderDiagnostics(res);
    const actions = res.repaired || [];
    const errs = res.repair_errors || [];
    if (errs.length) toast(`部分修复失败：${errs.join("；")}`, "error");
    else if (actions.length) toast(`已修复：${actions.join("、")}`, "success");
    else toast("没有需要自动修复的项目", "info");
    state.lastRecordings = "";
    refreshAll();
  } catch (err) {
    toast(err.message, "error");
    btn.disabled = false;
    btn.textContent = "一键修复";
  }
});

/* ---------- AI 学习笔记 ---------- */


function pillForQa(status) {
  if (status === "answered") return '<span class="pill pill-answered">已回答</span>';
  if (status === "partial") return '<span class="pill pill-partial">部分回答</span>';
  return '<span class="pill pill-unanswered">未回答</span>';
}

function seekButton(sec, label) {
  if (!sec) return "";
  return `<button type="button" class="ts-btn" data-seek="${Number(sec)}" title="跳到录像 ${fmtDuration(sec)}">${label || fmtDuration(sec)}</button>`;
}

function aiReportHTML(rec, data) {
  const report = data.report;
  if (data.status !== "completed" || !report) {
    const messages = {
      queued: "已排队，等待分析…",
      transcribing: "正在转写语音…",
      analyzing: "正在生成学习笔记和问答…",
      failed: `分析失败：${data.error || "未知错误"}`,
      none: "这段录像还没有分析，点「重新分析」开始分析。",
    };
    const running = AI_RUNNING.includes(data.status);
    if (running) {
      const pct = Math.max(0, Math.min(100, Number(data.progress) || 0));
      const stage = data.stage || messages[data.status] || "AI 分析中…";
      return `<div class="ai-empty ai-progress-panel">
        <div class="ai-progress-big">${aiBarHTML(data.status, data.progress)}</div>
        <div class="ai-stage">${esc(stage)}${aiIndeterminate(data.status, data.progress) ? "" : ` ${pct}%`}</div>
        <p class="hint">AI 正在分析，可以离开这个页面，分析会在后台继续。完成后回来就能看到笔记和问答。</p>
      </div>`;
    }
    return `<div class="ai-empty">${esc(messages[data.status] || "还没有分析结果")}</div>`;
  }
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
  return parts.join("");
}

function buildAiMarkdown(rec, data) {
  if (!rec || !data?.report) return "";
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

function aiQuestionsHTML(list) {
  if (!list || !list.length) return "";
  return list.map((item) => {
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

/* ---------- 录像详情页 ---------- */

let detailCurrent = null;
let detailPollTimer = null;
let detailVideoSrc = null;

const AI_STATUS_PILL = {
  completed: '<span class="pill pill-done">AI 已完成</span>',
  failed: '<span class="pill pill-error">AI 失败</span>',
  none: '<span class="pill">未分析</span>',
  queued: '<span class="pill pill-ai">AI 排队中</span>',
  transcribing: '<span class="pill pill-ai">AI 转写中</span>',
  analyzing: '<span class="pill pill-ai">AI 分析中</span>',
};

function parseDetailTarget() {
  const m = location.hash.match(/^#\/recording\/(\d+)(?:\?t=([\d.]+))?$/);
  if (!m) return null;
  return { id: Number(m[1]), startAt: m[2] ? Number(m[2]) : 0 };
}

function parseDetailHash() {
  return parseDetailTarget()?.id ?? null;
}

function openDetail(id, startAt = 0) {
  const next = `#/recording/${id}${startAt > 0 ? `?t=${Math.floor(startAt)}` : ""}`;
  if (location.hash === next) routeDetail();
  else location.hash = next;
}

function stopDetailPolling() {
  if (detailPollTimer) clearTimeout(detailPollTimer);
  detailPollTimer = null;
}

function resetDetailVideo() {
  const video = $("#detail-video");
  if (!video) return;
  video.pause();
  video.removeAttribute("src");
  video.load();
  detailVideoSrc = null;
}

function seekDetail(seconds) {
  const video = $("#detail-video");
  if (!detailVideoSrc) {
    if (detailCurrent?.rec?.video_cleaned_at) toast("这段录像的视频文件已按保留策略清理，笔记和转写仍可查看", "info");
    else toast("这段录像没有可播放的文件", "error");
    return;
  }
  const target = Math.max(0, Number(seconds) || 0);
  const apply = () => {
    try { video.currentTime = target; } catch {}
  };
  if (video.readyState >= 1) apply();
  else video.addEventListener("loadedmetadata", apply, { once: true });
  video.play().catch(() => {});
  $("#detail-video-wrap").scrollIntoView({ behavior: "smooth", block: "center" });
}

function highlightEscaped(text, query) {
  const raw = String(text ?? "");
  if (!query) return esc(raw);
  const lower = raw.toLowerCase();
  const q = query.toLowerCase();
  let out = "";
  let i = 0;
  while (i < raw.length) {
    const idx = lower.indexOf(q, i);
    if (idx < 0) {
      out += esc(raw.slice(i));
      break;
    }
    out += esc(raw.slice(i, idx)) + `<mark>${esc(raw.slice(idx, idx + q.length))}</mark>`;
    i = idx + q.length;
  }
  return out;
}

function renderDetailTranscript() {
  if (!detailCurrent || !detailCurrent.transcript) return;
  const segs = detailCurrent.transcript.segments || [];
  const query = $("#detail-transcript-query").value.trim();
  const lower = query.toLowerCase();
  const list = lower ? segs.filter((s) => String(s.text || "").toLowerCase().includes(lower)) : segs;
  $("#detail-transcript-meta").textContent = segs.length
    ? (query ? `匹配 ${list.length} / ${segs.length} 段` : `共 ${segs.length} 段`)
    : "";
  if (!segs.length) {
    $("#detail-transcript-list").innerHTML = `<div class="ai-empty">${detailCurrent.data.transcript ? "转写内容为空。" : "还没有转写全文。完成一次 AI 分析后，这里会显示带时间戳的完整转写。"}</div>`;
    return;
  }
  if (!list.length) {
    $("#detail-transcript-list").innerHTML = '<div class="ai-empty">没有找到匹配的转写片段。</div>';
    return;
  }
  $("#detail-transcript-list").innerHTML = list.map((seg) => {
    const start = Number(seg.start) || 0;
    return `<button type="button" class="transcript-seg" data-seek="${start}" title="跳到 ${fmtDuration(start)}">
      <span class="transcript-time">${fmtDuration(start)}</span>
      <span class="transcript-text">${highlightEscaped(seg.text || "", query)}</span>
    </button>`;
  }).join("");
}

async function loadDetailTranscript() {
  if (!detailCurrent) return;
  const id = detailCurrent.rec.id;
  if (detailCurrent.transcript) {
    renderDetailTranscript();
    return;
  }
  $("#detail-transcript-list").innerHTML = '<div class="ai-empty">正在加载转写…</div>';
  try {
    const tr = await api(`/api/recordings/${id}/transcript`);
    if (!detailCurrent || detailCurrent.rec.id !== id) return;
    detailCurrent.transcript = tr;
    renderDetailTranscript();
  } catch (err) {
    if (detailCurrent && detailCurrent.rec.id === id) {
      $("#detail-transcript-list").innerHTML = `<div class="ai-empty">${esc(err.message)}</div>`;
    }
  }
}

function setDetailTab(tab) {
  if (!detailCurrent) return;
  detailCurrent.tab = tab;
  document.querySelectorAll("#detail-tabs button").forEach((b) => b.classList.toggle("is-active", b.dataset.dtab === tab));
  $("#detail-panel-ai").hidden = tab !== "ai";
  $("#detail-panel-transcript").hidden = tab !== "transcript";
  if (tab === "transcript") loadDetailTranscript();
}

function renderDetail() {
  if (!detailCurrent) return;
  const { rec, data } = detailCurrent;
  const title = rec.title || "未命名直播";
  document.title = `${title} · 拾播`;
  $("#detail-title").textContent = title;
  $("#detail-sub").textContent = `${rec.streamer_name || "手动录制"} · ${fmtDate(rec.started_at)} · ${fmtDuration(rec.duration_sec)} · ${fmtBytes(rec.size_bytes)}`;
  const aiStatus = data.status || rec.ai_status || "none";
  $("#detail-badges").innerHTML = `${STATUS_PILL[rec.status] || ""}${AI_STATUS_PILL[aiStatus] || ""}${rec.video_cleaned_at ? '<span class="pill pill-unanswered">视频已清理</span>' : ""}`;

  const wrap = $("#detail-video-wrap");
  const video = $("#detail-video");
  const empty = $("#detail-video-empty");
  if (rec.url) {
    empty.hidden = true;
    wrap.classList.remove("is-missing");
    if (detailVideoSrc !== rec.url) {
      detailVideoSrc = rec.url;
      video.src = rec.url;
    }
  } else {
    empty.hidden = false;
    wrap.classList.add("is-missing");
    empty.textContent = rec.video_cleaned_at
      ? "视频文件已按保留策略清理，释放了磁盘空间。AI 笔记、转写和问答文字仍然保留，可继续查看、搜索和提问。"
      : "录像文件不存在或已被移走";
    if (detailVideoSrc) {
      detailVideoSrc = null;
      video.removeAttribute("src");
      video.load();
    }
  }

  const rows = [
    ["主播", rec.streamer_name || "手动录制"],
    ["开始时间", rec.started_at ? rec.started_at.replace("T", " ") : "—"],
    ["时长", fmtDuration(rec.duration_sec)],
    ["大小", rec.video_cleaned_at ? `${fmtBytes(rec.original_size_bytes || rec.size_bytes)}（原大小）` : fmtBytes(rec.size_bytes)],
    ["录制状态", ({ recording: "录制中", completed: "已完成", stopped: "已停止", failed: "失败" })[rec.status] || rec.status || "—"],
  ];
  if (rec.video_cleaned_at) rows.push(["视频文件", `已清理（${String(rec.video_cleaned_at).replace("T", " ").slice(0, 16)}，保留文字笔记）`]);
  if (data.transcript?.engine) {
    rows.push(["转写引擎", data.transcript.engine === "apple-speech" ? "Apple 离线语音" : data.transcript.engine]);
  }
  if (data.report?.model) rows.push(["分析模型", data.report.model]);
  $("#detail-meta").innerHTML = rows.map(([k, v]) => `<div><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join("");
  $("#detail-path").textContent = rec.video_cleaned_at ? "视频文件已清理（原文件已删除，笔记和转写仍保留）" : (rec.file_path || "（无文件路径）");

  const ready = data.status === "completed" && !!data.report;
  $("#detail-copy").disabled = !ready;
  $("#detail-export").disabled = !(data.report || data.transcript || data.questions?.length);
  $("#detail-reanalyze").disabled = rec.status === "recording" || !rec.file_exists;
  $("#detail-delete").disabled = rec.status === "recording";
  $("#detail-play").disabled = !rec.url;
  $("#detail-reveal").disabled = !rec.file_exists;

  $("#detail-ai-body").innerHTML = aiReportHTML(rec, data);
  $("#detail-ask-box").style.display = ready ? "" : "none";
  $("#detail-ask-list").innerHTML = ready ? aiQuestionsHTML(data.questions || []) : "";

  if (detailCurrent.tab === "transcript") {
    if (detailCurrent.transcript) renderDetailTranscript();
    else loadDetailTranscript();
  }
}

function scheduleDetailPolling() {
  stopDetailPolling();
  if (!detailCurrent || !AI_RUNNING.includes(detailCurrent.data.status)) return;
  detailPollTimer = setTimeout(async () => {
    detailPollTimer = null;
    if (!detailCurrent) return;
    const id = detailCurrent.rec.id;
    try {
      const fresh = await api(`/api/recordings/${id}/ai`);
      if (!detailCurrent || detailCurrent.rec.id !== id) return;
      const wasRunning = AI_RUNNING.includes(detailCurrent.data.status);
      detailCurrent.rec = fresh.recording;
      detailCurrent.data = fresh;
      if (wasRunning && !AI_RUNNING.includes(fresh.status)) {
        detailCurrent.transcript = null;
        state.lastRecordings = "";
        refreshAll();
      }
      renderDetail();
      if (AI_RUNNING.includes(fresh.status)) scheduleDetailPolling();
    } catch {
      if (detailCurrent && detailCurrent.rec.id === id) scheduleDetailPolling();
    }
  }, 2000);
}

async function showDetail(id, startAt = 0) {
  stopDetailPolling();
  const view = $("#detail-view");
  if (detailCurrent && detailCurrent.rec.id !== id) resetDetailVideo();
  if (!detailCurrent) resetDetailVideo();
  detailCurrent = null;
  view.hidden = false;
  $(".page").hidden = true;
  $("#detail-title").textContent = "加载中…";
  $("#detail-sub").textContent = "";
  $("#detail-badges").innerHTML = "";
  $("#detail-ai-body").innerHTML = '<div class="ai-empty">正在加载…</div>';
  $("#detail-ask-box").style.display = "none";
  $("#detail-ask-list").innerHTML = "";
  $("#detail-transcript-list").innerHTML = "";
  $("#detail-transcript-meta").textContent = "";
  $("#detail-transcript-query").value = "";
  $("#detail-ask-input").value = "";
  document.querySelectorAll("#detail-tabs button").forEach((b) => b.classList.toggle("is-active", b.dataset.dtab === "ai"));
  $("#detail-panel-ai").hidden = false;
  $("#detail-panel-transcript").hidden = true;
  window.scrollTo(0, 0);
  try {
    const data = await api(`/api/recordings/${id}/ai`);
    if (parseDetailHash() !== id) return;
    detailCurrent = { rec: data.recording, data, transcript: null, tab: "ai" };
    renderDetail();
    scheduleDetailPolling();
    if (startAt > 0) {
      setTimeout(() => {
        if (detailCurrent && detailCurrent.rec.id === id && detailVideoSrc) seekDetail(startAt);
      }, 260);
    }
  } catch (err) {
    toast(err.message, "error");
    if (parseDetailHash() === id) location.hash = "";
  }
}

async function routeDetail() {
  const target = parseDetailTarget();
  if (!target) {
    stopDetailPolling();
    detailCurrent = null;
    resetDetailVideo();
    $("#detail-view").hidden = true;
    $(".page").hidden = false;
    document.title = "拾播 · 直播学习助手";
    return;
  }
  await showDetail(target.id, target.startAt || 0);
}

window.addEventListener("hashchange", routeDetail);

$("#detail-back").addEventListener("click", () => { location.hash = ""; });
$("#detail-tabs").addEventListener("click", (e) => {
  const btn = e.target.closest("[data-dtab]");
  if (btn) setDetailTab(btn.dataset.dtab);
});
$("#detail-ai-body").addEventListener("click", (e) => {
  const btn = e.target.closest("[data-seek]");
  if (btn) seekDetail(Number(btn.dataset.seek) || 0);
});
$("#detail-ask-list").addEventListener("click", (e) => {
  const btn = e.target.closest("[data-seek]");
  if (btn) seekDetail(Number(btn.dataset.seek) || 0);
});
$("#detail-transcript-list").addEventListener("click", (e) => {
  const btn = e.target.closest("[data-seek]");
  if (btn) seekDetail(Number(btn.dataset.seek) || 0);
});
$("#detail-transcript-query").addEventListener("input", () => {
  if (detailCurrent?.transcript) renderDetailTranscript();
});
$("#detail-ask-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!detailCurrent) return;
  const input = $("#detail-ask-input");
  const question = input.value.trim();
  if (!question) return;
  const btn = $("#detail-ask-btn");
  btn.disabled = true;
  btn.textContent = "查找中…";
  try {
    const res = await api(`/api/recordings/${detailCurrent.rec.id}/ask`, { method: "POST", body: { question } });
    if (!detailCurrent) return;
    detailCurrent.data.questions = [res, ...(detailCurrent.data.questions || [])];
    input.value = "";
    $("#detail-ask-list").innerHTML = aiQuestionsHTML(detailCurrent.data.questions);
  } catch (err) {
    toast(err.message, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "提问";
  }
});
$("#detail-copy").addEventListener("click", () => {
  if (!detailCurrent) return;
  const md = buildAiMarkdown(detailCurrent.rec, detailCurrent.data);
  if (md) copyText(md, "Markdown 已复制");
});
$("#detail-copy-path").addEventListener("click", () => {
  if (detailCurrent?.rec?.file_path) copyText(detailCurrent.rec.file_path, "路径已复制");
});
$("#detail-reveal").addEventListener("click", async () => {
  if (!detailCurrent) return;
  try {
    await api(`/api/recordings/${detailCurrent.rec.id}/reveal`, { method: "POST" });
  } catch (err) {
    toast(err.message, "error");
  }
});
$("#open-library-folder").addEventListener("click", async () => {
  try {
    await api("/api/library/reveal", { method: "POST" });
  } catch (err) {
    toast(err.message, "error");
  }
});
function triggerDownload(url) {
  const a = document.createElement("a");
  a.href = url;
  a.style.display = "none";
  document.body.appendChild(a);
  a.click();
  setTimeout(() => a.remove(), 800);
}
$("#detail-export").addEventListener("click", () => {
  if (!detailCurrent) return;
  triggerDownload(`/api/recordings/${detailCurrent.rec.id}/export.md`);
  toast("正在导出 Markdown…", "info");
});
$("#export-all-notes").addEventListener("click", async () => {
  const btn = $("#export-all-notes");
  btn.disabled = true;
  try {
    const info = await api("/api/library/export-count");
    if (!info.count) {
      toast("还没有可导出的 AI 笔记或转写", "info");
      return;
    }
    triggerDownload("/api/library/export.md");
    toast(`正在导出 ${info.count} 场笔记（zip）…`, "success");
  } catch (err) {
    toast(err.message, "error");
  } finally {
    btn.disabled = false;
  }
});
$("#detail-play").addEventListener("click", () => seekDetail(0));
$("#detail-open-knowledge").addEventListener("click", () => $("#open-knowledge").click());
$("#detail-reanalyze").addEventListener("click", async () => {
  if (!detailCurrent) return;
  if (!(await ensureAiAnalysisReady())) return;
  const id = detailCurrent.rec.id;
  try {
    await api(`/api/recordings/${id}/analyze`, { method: "POST" });
    toast("已重新加入 AI 分析队列", "success");
    const fresh = await api(`/api/recordings/${id}/ai`);
    if (!detailCurrent || detailCurrent.rec.id !== id) return;
    detailCurrent.rec = fresh.recording;
    detailCurrent.data = fresh;
    detailCurrent.transcript = null;
    renderDetail();
    scheduleDetailPolling();
    state.lastRecordings = "";
    refreshAll();
  } catch (err) {
    toast(err.message, "error");
  }
});
$("#detail-delete").addEventListener("click", async () => {
  if (!detailCurrent) return;
  const rec = detailCurrent.rec;
  const ok = await confirmDialogAsk({
    title: "删除这段录像？",
    message: rec.title || "未命名直播",
    ok: "删除",
    extra: '<label class="check"><input type="checkbox" id="confirm-delete-file"> 同时删除录像文件</label>',
  });
  if (!ok) return;
  const deleteFile = $("#confirm-delete-file")?.checked;
  try {
    await api(`/api/recordings/${rec.id}?delete_file=${deleteFile ? "true" : "false"}`, { method: "DELETE" });
    state.lastRecordings = "";
    location.hash = "";
    await refreshAll();
    toast(deleteFile ? "录像记录和文件已删除" : "录像记录已删除", "success");
  } catch (err) {
    toast(err.message, "error");
  }
});

/* ---------- 存储与清理 ---------- */

const storageDialog = $("#storage-dialog");

function renderStorage(data) {
  const diskFree = data.disk_free_bytes != null ? fmtBytes(data.disk_free_bytes) : "—";
  const diskTotal = data.disk_total_bytes != null ? fmtBytes(data.disk_total_bytes) : "—";
  const by = (data.by_streamer || []).map((item) => {
    const pct = data.total_bytes ? Math.max(2, Math.round((item.bytes / data.total_bytes) * 100)) : 0;
    return `<div class="storage-bar-row">
      <span class="storage-name" title="${esc(item.streamer_name)}">${esc(item.streamer_name)}</span>
      <div class="storage-bar"><i style="width:${pct}%"></i></div>
      <span class="storage-val tnum">${fmtBytes(item.bytes)} · ${item.count} 段</span>
    </div>`;
  }).join("") || '<div class="hint">还没有录像。</div>';
  const r = data.retention || {};
  const lastAt = r.last_at ? String(r.last_at).replace("T", " ").slice(0, 16) : "";
  const cleanedNote = data.cleaned_count
    ? `<div>累计已清理 ${data.cleaned_count} 段视频文件（原大小约 ${fmtBytes(data.cleaned_bytes)}）；对应笔记、转写和问答仍保留。</div>`
    : "";
  const policyBlock = `
    <div class="storage-policy">
      <div class="storage-policy-head">
        <span>自动清理视频文件</span>
        <span>${r.enabled ? `已开启 · 保留最近 ${r.days} 天` : `已关闭（设置保留 ${r.days} 天）`}</span>
      </div>
      <div>到期会自动删除磁盘上的视频文件（包括未合并分片）释放空间；录像记录、转写、AI 笔记和问答文字会保留，仍可搜索查看。录制中的不会清理。</div>
      <div>下次到期：<b>${r.pending_count ?? 0}</b> 段，约 ${fmtBytes(r.pending_bytes || 0)}${lastAt ? ` · 上次清理 ${esc(lastAt)}：${r.last_cleaned_count ?? 0} 段，释放 ${fmtBytes(r.last_freed_bytes || 0)}` : " · 还没有自动清理记录"}</div>
      ${cleanedNote}
      <div class="storage-policy-actions">
        <button class="btn btn-sm btn-ghost" id="storage-retention-run" type="button" ${r.pending_count ? "" : "disabled"}>立即清理到期视频${r.pending_count ? `（${r.pending_count} 段）` : ""}</button>
        <span class="hint">保留天数或关闭可在「设置」里修改</span>
      </div>
    </div>`;
  $("#storage-body").innerHTML = `
    <div class="storage-stats">
      <div class="storage-stat"><span>录像占用</span><strong>${fmtBytes(data.total_bytes)}</strong><em>${data.count} 段录像${data.cleaned_count ? ` · ${data.cleaned_count} 段视频已清理` : ""}</em></div>
      <div class="storage-stat"><span>磁盘可用</span><strong>${diskFree}</strong><em>磁盘共 ${diskTotal}${data.disk_free_bytes != null && data.disk_free_bytes < 2 * 1024 ** 3 ? " · 空间偏紧" : ""}</em></div>
      <div class="storage-stat"><span>需要关注</span><strong>${data.failed_count + data.missing_count}</strong><em>${data.failed_count} 条失败 · ${data.missing_count} 条缺文件</em></div>
    </div>
    ${policyBlock}
    <div class="storage-dir">
      <span class="ai-label">保存目录</span>
      <div class="detail-path-row">
        <span class="path" id="storage-path"></span>
        <button class="btn btn-sm btn-ghost" id="storage-reveal" type="button">在访达中打开</button>
        <button class="btn btn-sm btn-ghost" id="storage-copy-path" type="button">复制路径</button>
      </div>
    </div>
    <div class="storage-breakdown">
      <div class="ai-label">按主播占用</div>
      ${by}
    </div>`;
  $("#storage-path").textContent = data.output_dir || "";
  $("#storage-copy-path").addEventListener("click", () => copyText(data.output_dir || "", "路径已复制"));
  $("#storage-reveal").addEventListener("click", async () => {
    try {
      await api("/api/library/reveal", { method: "POST" });
    } catch (err) {
      toast(err.message, "error");
    }
  });
  const runBtn = $("#storage-retention-run");
  runBtn?.addEventListener("click", async () => {
    const ok = await confirmDialogAsk({
      title: "立即清理到期视频？",
      message: `会删除超过 ${r.days} 天的视频文件（包括分片）释放磁盘空间，录像记录、转写、AI 笔记和问答文字仍会保留。视频文件删除后无法恢复。`,
      ok: "确认清理",
      extra: '<label class="check"><input type="checkbox" id="confirm-retention-ack"> 我知道到期的视频文件会被永久删除</label>',
    });
    if (!ok) return;
    if (!$("#confirm-retention-ack")?.checked) {
      toast("请先勾选确认再清理", "error");
      return;
    }
    runBtn.disabled = true;
    try {
      const res = await api("/api/maintenance/retention/run", { method: "POST" });
      toast(res.cleaned ? `已清理 ${res.cleaned} 段到期视频，释放 ${fmtBytes(res.freed_bytes)}` : "没有需要清理的到期视频", res.cleaned ? "success" : "info");
      await loadStorage();
      state.lastRecordings = "";
      await refreshAll();
    } catch (err) {
      toast(err.message, "error");
      runBtn.disabled = false;
    }
  });
  const failedHint = $("#storage-failed-hint");
  failedHint.textContent = data.failed_count
    ? `有 ${data.failed_count} 条失败记录，约 ${fmtBytes(data.failed_bytes)}。清理会删除这些记录和残留文件。`
    : "目前没有失败记录。";
  $("#storage-cleanup-failed").disabled = !data.failed_count;
}

async function loadStorage() {
  const body = $("#storage-body");
  body.innerHTML = '<div class="ai-empty">正在统计…</div>';
  try {
    const data = await api("/api/storage");
    renderStorage(data);
  } catch (err) {
    body.innerHTML = `<div class="ai-empty">${esc(err.message)}</div>`;
    $("#storage-failed-hint").textContent = "统计失败";
    $("#storage-cleanup-failed").disabled = true;
  }
}

$("#open-storage").addEventListener("click", async () => {
  storageDialog.showModal();
  await loadStorage();
});
$("#storage-cleanup-failed").addEventListener("click", async () => {
  const ok = await confirmDialogAsk({
    title: "清理失败记录？",
    message: "会删除所有失败的录像记录及其残留文件，不影响成功的录像。",
    ok: "清理",
  });
  if (!ok) return;
  try {
    const res = await api("/api/maintenance/cleanup-failed", { method: "POST" });
    toast(`已清理 ${res.removed} 条失败记录（${fmtBytes(res.bytes)}）`, "success");
    await loadStorage();
    state.lastRecordings = "";
    await refreshAll();
  } catch (err) {
    toast(err.message, "error");
  }
});
$("#storage-prune").addEventListener("click", async () => {
  const days = Number($("#storage-prune-days").value);
  if (!Number.isInteger(days) || days < 1 || days > 3650) {
    toast("请输入 1–3650 之间的天数", "error");
    return;
  }
  const ok = await confirmDialogAsk({
    title: `清理 ${days} 天前的录像？`,
    message: `会删除 ${days} 天之前已结束的录像记录及视频文件，无法恢复。`,
    ok: "确认清理",
    extra: '<label class="check"><input type="checkbox" id="confirm-prune-ack"> 我知道这些录像文件会被永久删除</label>',
  });
  if (!ok) return;
  if (!$("#confirm-prune-ack")?.checked) {
    toast("请先勾选确认再清理", "error");
    return;
  }
  try {
    const res = await api("/api/maintenance/prune", { method: "POST", body: { days } });
    toast(`已清理 ${res.removed} 段旧录像（${fmtBytes(res.bytes)}）`, "success");
    await loadStorage();
    state.lastRecordings = "";
    await refreshAll();
  } catch (err) {
    toast(err.message, "error");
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

function populateKbAskStreamers() {
  const sel = $("#kb-ask-streamer");
  if (!sel) return;
  const current = sel.value;
  sel.innerHTML = '<option value="">全部主播</option>' + state.streamers
    .map((s) => `<option value="${s.id}">${esc(s.nickname || s.web_rid || "未命名")}</option>`).join("");
  sel.value = [...sel.options].some((o) => o.value === current) ? current : "";
}

function renderKnowledgeAnswer(res) {
  const box = $("#kb-ask-result");
  const scope = res.scope || {};
  const parts = [`检索了 ${scope.recordings_searched ?? 0} 场已完成录像`];
  if (res.found) parts.push(`命中 ${scope.matched_recordings ?? 0} 场 · ${(res.citations || []).length} 条引用`);
  else if (scope.matched_sources) parts.push(`在 ${scope.matched_recordings ?? 0} 场里找到 ${scope.matched_sources} 段相关材料，但不足以回答`);
  const scopeText = parts.join("，");
  if (!res.found) {
    box.innerHTML = `<div class="kb-answer-card">
      <div class="ai-label">跨场回答</div>
      <div class="kb-answer-text">${esc(res.answer || "这些录像里没有找到相关内容")}</div>
      <div class="kb-scope">${esc(scopeText)}</div>
    </div>`;
    return;
  }
  const cites = (res.citations || []).map((c) => `
    <button type="button" class="kb-cite" data-rec="${c.recording_id}" data-start="${Number(c.start) || 0}" title="打开录像详情并跳到 ${fmtDuration(c.start)}">
      <span class="kb-cite-head">
        <b>${esc(c.recording_title || "未命名直播")}</b>
        <span>${esc(c.streamer_name || "")}</span>
        <span>${fmtDate(c.started_at)}</span>
        <span class="cite-time">${fmtDuration(c.start)}</span>
        <span>${c.kind === "qa" ? "观众问答" : c.kind === "note" ? "本场笔记" : "口播转写"}</span>
        ${c.verified === false ? '<span class="cite-flag">原话待核对</span>' : ""}
      </span>
      <span class="kb-cite-quote">${esc(c.quote || "")}</span>
    </button>`).join("");
  box.innerHTML = `<div class="kb-answer-card">
    <div class="ai-label">跨场回答</div>
    <div class="kb-answer-text">${esc(res.answer || "")}</div>
    <div class="kb-scope">${esc(scopeText)}${res.confidence ? ` · 置信度 ${Math.round(res.confidence * 100)}%` : ""}</div>
    ${cites ? `<div class="kb-cites">${cites}</div>` : ""}
  </div>`;
}

async function loadKnowledge(query) {
  try {
    if (knowledgeTab === "qa") {
      const groups = await api(`/api/knowledge?q=${encodeURIComponent(query || "")}`);
      renderKnowledge(groups);
    } else if (knowledgeTab === "video") {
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
  $("#knowledge-query").style.display = tab === "ask" ? "none" : "";
  $("#knowledge-list").style.display = tab === "qa" ? "" : "none";
  $("#video-panel").style.display = tab === "video" ? "" : "none";
  $("#ask-panel").style.display = tab === "ask" ? "" : "none";
  if (tab === "ask") populateKbAskStreamers();
  else loadKnowledge($("#knowledge-query").value.trim());
}

$("#open-knowledge").addEventListener("click", () => {
  $("#knowledge-query").value = "";
  populateKbAskStreamers();
  setKnowledgeTab("qa");
  knowledgeDialog.showModal();
});
$("#kb-ask-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = $("#kb-ask-input");
  const question = input.value.trim();
  if (!question) return;
  const streamer = $("#kb-ask-streamer").value;
  const dateFrom = $("#kb-ask-from").value;
  const dateTo = $("#kb-ask-to").value;
  if (dateFrom && dateTo && dateFrom > dateTo) {
    toast("开始日期不能晚于结束日期", "error");
    return;
  }
  const btn = $("#kb-ask-btn");
  btn.disabled = true;
  btn.textContent = "检索中…";
  const box = $("#kb-ask-result");
  box.innerHTML = '<div class="kb-empty">正在本地检索相关片段并请求 AI 归纳，请稍候…</div>';
  try {
    const res = await api("/api/knowledge/ask", {
      method: "POST",
      body: {
        question,
        streamer_id: streamer ? Number(streamer) : null,
        date_from: dateFrom,
        date_to: dateTo,
      },
    });
    renderKnowledgeAnswer(res);
  } catch (err) {
    box.innerHTML = `<div class="kb-answer-card"><div class="kb-answer-text">${esc(err.message)}</div></div>`;
  } finally {
    btn.disabled = false;
    btn.textContent = "跨场提问";
  }
});
$("#kb-ask-result").addEventListener("click", (e) => {
  const btn = e.target.closest(".kb-cite");
  if (!btn) return;
  const id = Number(btn.dataset.rec);
  const start = Number(btn.dataset.start) || 0;
  knowledgeDialog.close();
  openDetail(id, start);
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
  openDetail(id);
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

/* ---------- 新手引导（Guided Tour + Coach Marks） ---------- */

const TOUR_SEEN_KEY = ["douyin", "tour-seen-v1"].join("-");
let tourActive = false;
let tourIndex = 0;
let tourCurrentTarget = null;
let tourResumePending = false;

const TOUR_STEPS = [
  {
    centered: true,
    nextLabel: "开始了解",
    title: "欢迎使用拾播",
    body: "花一分钟带你认识界面。你可以按设定的时间自动录制抖音直播，录完还能用 AI 整理学习笔记和观众问答。",
  },
  {
    target: ".add-bar",
    placement: "below",
    title: "第一步：添加主播",
    body: "把主播主页的分享链接、直播间链接或抖音号粘贴到输入框，点「添加主播」。添加后不会马上开录，可以放心。",
  },
  {
    target: () => document.querySelector(".card [data-action='schedule']") || document.querySelector("#streamers"),
    placement: "below",
    title: "设置监控时段",
    body: () => document.querySelector(".card [data-action='schedule']")
      ? "点卡片上的「定时」，选择星期和时间段。只在时段内检测开播，开播后自动录制，下播自动停止。"
      : "添加主播后，点卡片上的「定时」设置星期和时间段。只在时段内自动检测并录制，下播自动停止。",
  },
  {
    target: "#check-all",
    placement: "below",
    title: "一键检测",
    body: "想看现在谁在直播，点这里一次检测所有主播。只更新状态，不会自动开始录制；要马上录某一场，点卡片上的「立即录制」。",
  },
  {
    target: "#rec-search",
    placement: "below",
    title: "录像库与 AI 笔记",
    body: "录完的直播都会出现在下面。可以搜索标题、AI 笔记和转写内容；点录像标题进入详情页，查看学习笔记、转写全文，还能向这场录屏提问。",
  },
  {
    target: "#open-storage",
    placement: "below",
    title: "存储与清理",
    body: "这里能看到录像占了多少空间，清理失败记录，或者删除很多天之前的旧录像。",
  },
  {
    target: "#open-knowledge",
    placement: "below",
    title: "知识库",
    body: "各场直播里的观众问答会自动汇总到这里，重复问题会合并；也可以导入抖音视频的评论。",
  },
  {
    target: "#open-settings",
    placement: "below",
    title: "设置与 AI 学习笔记",
    body: "在设置里可以选择录制画质、保存目录和 AI 接口。录制结束后默认不会自动分析，需要时在录像详情页点「AI 笔记」手动开始。",
  },
  {
    centered: true,
    nextLabel: "开始使用",
    title: "准备好了",
    body: "先添加一个主播并设置定时就可以开始用了。以后想再看引导，点右上角的「?」按钮。",
  },
];

function tourSeen() {
  try {
    return localStorage.getItem(TOUR_SEEN_KEY) === "1";
  } catch {
    return false;
  }
}

function markTourSeen() {
  try {
    localStorage.setItem(TOUR_SEEN_KEY, "1");
  } catch {}
}

function resolveTourTarget(step) {
  if (!step?.target) return null;
  try {
    const el = typeof step.target === "function" ? step.target() : document.querySelector(step.target);
    if (!el || !el.getClientRects().length) return null;
    return el;
  } catch {
    return null;
  }
}

function positionTour() {
  if (!tourActive) return;
  const step = TOUR_STEPS[tourIndex];
  const card = $("#tour-card");
  const hi = $("#tour-highlight");
  const blocker = $("#tour-blocker");
  const el = step.centered ? null : tourCurrentTarget;
  const rect = el ? el.getBoundingClientRect() : null;
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const margin = 12;

  card.hidden = false;
  const cw = card.offsetWidth;
  const ch = card.offsetHeight;

  if (!rect) {
    hi.hidden = true;
    blocker.classList.add("is-centered");
    card.dataset.placement = "center";
    card.style.left = `${Math.max(margin, (vw - cw) / 2)}px`;
    card.style.top = `${Math.max(margin, (vh - ch) / 2)}px`;
    return;
  }

  blocker.classList.remove("is-centered");
  hi.hidden = false;
  const pad = 6;
  const hx = Math.max(4, rect.left - pad);
  const hy = Math.max(4, rect.top - pad);
  hi.style.left = `${hx}px`;
  hi.style.top = `${hy}px`;
  hi.style.width = `${Math.max(8, Math.min(vw - 8 - hx, rect.width + pad * 2))}px`;
  hi.style.height = `${Math.max(8, Math.min(vh - 8 - hy, rect.height + pad * 2))}px`;

  const gap = 14;
  const below = { x: rect.left + rect.width / 2 - cw / 2, y: rect.bottom + gap };
  const above = { x: rect.left + rect.width / 2 - cw / 2, y: rect.top - gap - ch };
  const right = { x: rect.right + gap, y: rect.top + rect.height / 2 - ch / 2 };
  const left = { x: rect.left - gap - cw, y: rect.top + rect.height / 2 - ch / 2 };
  const fits = {
    below: below.y + ch <= vh - margin,
    above: above.y >= margin,
    right: right.x + cw <= vw - margin,
    left: left.x >= margin,
  };
  const order = step.placement === "above"
    ? ["above", "below", "right", "left"]
    : ["below", "above", "right", "left"];
  const chosenName = order.find((name) => fits[name]);
  const chosen = chosenName ? { name: chosenName, ...({ below, above, right, left }[chosenName]) } : null;
  if (chosen) {
    card.dataset.placement = chosen.name;
    card.style.left = `${Math.min(vw - margin - cw, Math.max(margin, chosen.x))}px`;
    card.style.top = `${Math.min(vh - margin - ch, Math.max(margin, chosen.y))}px`;
  } else {
    card.dataset.placement = "center";
    card.style.left = `${Math.max(margin, (vw - cw) / 2)}px`;
    card.style.top = `${Math.max(margin, (vh - ch) / 2)}px`;
  }
}

function showTourStep(index) {
  if (!tourActive) return;
  tourIndex = Math.max(0, Math.min(TOUR_STEPS.length - 1, index));
  const step = TOUR_STEPS[tourIndex];
  const el = step.centered ? null : resolveTourTarget(step);
  tourCurrentTarget = el;

  document.body.classList.remove("tour-lock");
  if (el) el.scrollIntoView({ block: "center", inline: "nearest", behavior: "auto" });
  document.body.classList.add("tour-lock");

  const title = typeof step.title === "function" ? step.title() : step.title;
  const body = typeof step.body === "function" ? step.body() : step.body;
  $("#tour-step").textContent = `新手引导 · 第 ${tourIndex + 1} / ${TOUR_STEPS.length} 步`;
  $("#tour-title").textContent = title;
  $("#tour-body").textContent = body;
  $("#tour-prev").hidden = tourIndex === 0;
  $("#tour-next").textContent = step.nextLabel || (tourIndex === TOUR_STEPS.length - 1 ? "开始使用" : "下一步");
  $("#tour-dots").innerHTML = TOUR_STEPS.map((_, i) =>
    `<span class="tour-dot ${i === tourIndex ? "is-active" : i < tourIndex ? "is-done" : ""}"></span>`
  ).join("");

  const card = $("#tour-card");
  card.hidden = false;
  positionTour();
  requestAnimationFrame(() => positionTour());
  setTimeout(() => positionTour(), 60);
  card.focus({ preventScroll: true });
}

function endTour() {
  if (!tourActive) return;
  markTourSeen();
  tourActive = false;
  tourCurrentTarget = null;
  document.body.classList.remove("tour-lock");
  $("#tour-blocker").hidden = true;
  $("#tour-highlight").hidden = true;
  $("#tour-card").hidden = true;
  armUpdateChecksAfterStartup();
}

function startTour(force = false) {
  if (tourActive) return;
  if (!force && tourSeen()) return;
  if (parseDetailHash() || !$("#detail-view").hidden) {
    if (tourResumePending) return;
    tourResumePending = true;
    location.hash = "";
    setTimeout(() => {
      tourResumePending = false;
      $("#detail-view").hidden = true;
      $(".page").hidden = false;
      if (!tourActive) startTour(force);
    }, 360);
    return;
  }
  document.querySelectorAll("dialog[open]").forEach((d) => {
    try { d.close(); } catch {}
  });
  tourActive = true;
  tourCurrentTarget = null;
  document.body.classList.add("tour-lock");
  $("#tour-blocker").classList.remove("is-centered");
  $("#tour-blocker").hidden = false;
  $("#tour-highlight").hidden = true;
  $("#tour-card").hidden = false;
  showTourStep(0);
}

function tourNext() {
  if (!tourActive) return;
  if (tourIndex >= TOUR_STEPS.length - 1) {
    endTour();
    return;
  }
  showTourStep(tourIndex + 1);
}

function tourPrev() {
  if (!tourActive || tourIndex <= 0) return;
  showTourStep(tourIndex - 1);
}

function maybeStartTour() {
  if (state.serverDown || tourActive || parseDetailHash() || tourSeen()) return;
  setTimeout(() => {
    if (!tourActive && !parseDetailHash() && !tourSeen() && !state.serverDown) startTour(false);
  }, 500);
}

$("#tour-skip").addEventListener("click", endTour);
$("#tour-prev").addEventListener("click", tourPrev);
$("#tour-next").addEventListener("click", tourNext);
$("#open-tour").addEventListener("click", () => startTour(true));
document.addEventListener("keydown", (e) => {
  if (!tourActive) return;
  if (e.key === "Escape") {
    e.preventDefault();
    endTour();
  } else if (e.key === "ArrowRight") {
    e.preventDefault();
    tourNext();
  } else if (e.key === "ArrowLeft") {
    e.preventDefault();
    tourPrev();
  }
});
window.addEventListener("resize", () => {
  if (tourActive) positionTour();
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
  if (!document.hidden) {
    refreshAll();
    resumeUpdateChecks();
  }
});

tickTimers();
setInterval(tickTimers, 1000);
routeDetail();
refreshAll().finally(schedulePoll).finally(() => {
  maybeCheckLegacyApp().then((shown) => {
    startupFlowReady = true;
    if (!shown) {
      maybeStartTour();
      armUpdateChecksAfterStartup();
    }
  });
});
