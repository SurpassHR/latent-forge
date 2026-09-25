/* LoRA Dataset Studio frontend */

const $ = (id) => document.getElementById(id);

// --- dialogs ---------------------------------------------------------------
// window.confirm/alert/prompt can be suppressed by the browser (Firefox/Zen:
// "prevent this page from creating additional dialogs"), and a suppressed
// confirm() returns false — the action then silently does nothing. Everything
// goes through the in-page dialog instead; the native ones are only a fallback
// for a stale page that still has no #dlg markup.
const uiAlert = (msg, opts) => (window.LDS
  ? window.LDS.alert(msg, opts)
  : Promise.resolve(window.alert(msg)));
const uiConfirm = (msg, opts) => (window.LDS
  ? window.LDS.confirm(msg, opts)
  : Promise.resolve(window.confirm(msg) ? { checked: true, action: "ok" } : false));
const uiPrompt = (msg, opts) => (window.LDS
  ? window.LDS.prompt(msg, opts)
  : Promise.resolve(window.prompt(msg, (opts && opts.value) || "")));

// The job parked on a dataset name is what makes deletes fail with 400; the
// delete dialogs offer to drop it when it is only waiting at the review gate.
async function activeJobFor(name) {
  try {
    const jobs = await fetch("/api/jobs").then((r) => r.json());
    return jobs.find((j) => j.name === name
      && ["queued", "running", "review"].includes(j.status)) || null;
  } catch { return null; }
}

const STAGE_CN = { fetch: "抓取/待审核", caption: "打标", build: "组装" };

async function deleteDatasetFlow(name, hasRaw) {
  const job = await activeJobFor(name);
  if (job && job.status !== "review") {
    await uiAlert(`「${name}」的${STAGE_CN[job.stage] || job.stage}任务正在运行，无法中途放弃。\n`
      + "请等它结束（或到「采集」页处理）后再删除。", { title: "现在不能删除" });
    return false;
  }
  const lines = [`数据集目录：data/dataset/${name}`];
  if (job) {
    lines.push(`⚠️ 「${name}」有任务停在审核阶段，删除会先放弃它（原始采集可选择保留）。`);
  }
  lines.push("删除数据集不可恢复。");
  const r = await uiConfirm(lines.join("\n"), {
    title: `删除数据集「${name}」？`,
    ok: job ? "放弃任务并删除" : "删除数据集",
    danger: true,
    checkbox: hasRaw
      ? { label: `同时删除原始采集记录 data/raw/${name}（已抓取的图片，不可恢复）`,
          checked: true }
      : null,
  });
  if (!r) return false;
  if (job) {
    const c = await fetch(`/api/jobs/${job.id}/cancel`, { method: "POST" })
      .then((x) => x.json()).catch(() => ({}));
    if (c.error) { await uiAlert(`放弃任务失败：${c.error}`, { title: "删除已取消" }); return false; }
  }
  const res = await fetch(
    `/api/datasets/${encodeURIComponent(name)}?raw=${r.checked ? 1 : 0}`, { method: "DELETE" });
  const body = await res.json().catch(() => ({}));
  if (body.error) { await uiAlert(`删除失败：${body.error}`, { title: "删除失败" }); return false; }
  if (body.raw_removed) return true;
  if (!r.checked && hasRaw) {
    await uiAlert(`数据集已删除。\n原始采集记录 data/raw/${name} 保留着，`
      + "画廊里会留一张「未登记 · 可恢复」卡片，可「恢复组装」或「丢弃」。");
  }
  return true;
}

async function discardRawFlow(name, images) {
  const job = await activeJobFor(name);
  if (job && job.status !== "review") {
    await uiAlert(`「${name}」的${STAGE_CN[job.stage] || job.stage}任务正在运行，无法丢弃。\n`
      + "请等它结束（或到「采集」页处理）后再试。", { title: "现在不能丢弃" });
    return false;
  }
  const r = await uiConfirm(
    `采集记录：data/raw/${name}（${images} 张已抓取的图片）\n`
    + (job ? "⚠️ 有任务停在审核阶段，丢弃会先放弃它。\n" : "")
    + "此操作不可恢复。",
    { title: `丢弃采集记录「${name}」？`, ok: job ? "放弃任务并丢弃" : "丢弃", danger: true });
  if (!r) return false;
  if (job) {
    const c = await fetch(`/api/jobs/${job.id}/cancel`, { method: "POST" })
      .then((x) => x.json()).catch(() => ({}));
    if (c.error) { await uiAlert(`放弃任务失败：${c.error}`, { title: "丢弃已取消" }); return false; }
  }
  const res = await fetch(`/api/raw/${encodeURIComponent(name)}`, { method: "DELETE" });
  const body = await res.json().catch(() => ({}));
  if (body.error) { await uiAlert(`丢弃失败：${body.error}`, { title: "丢弃失败" }); return false; }
  return true;
}

// one place to attach handlers: a missing element (stale page vs new script)
// must never stop the ones after it from being wired
const on = (id, fn) => {
  const el = $(id);
  if (el) el.onclick = fn;
  return el;
};
const setHandler = (id, event, fn) => {
  const el = $(id);
  if (el) el.addEventListener(event, fn);
  return el;
};

// Tearing down a <video> source (closing the frame modal) aborts the in-flight
// media fetch; Firefox surfaces that abort as an unhandled rejection. It is
// console noise, not a failure — swallow it.
window.addEventListener("unhandledrejection", (e) => {
  const r = e.reason;
  if (r && (r.name === "AbortError" || /media resource/i.test(String(r.message)))) {
    e.preventDefault();
  }
});

// must match ldp.__version__; a mismatch means this open tab is running the
// old UI across a server update and needs a reload
const APP_VERSION = "0.3.9";

let ws = null;
let currentJobId = null;
// how many media items the ✕ threw out in the round currently on screen
let reviewDeleted = 0;
// which review listing is currently rendered ("jobId:round"); the deleted
// counter survives tab switches within a round and resets on a new round
let reviewRenderKey = null;
// signature of the review grid currently on screen (skip needless rebuilds)
let reviewGridSig = null;

/* ---------- views & hash router ----------
 * #/collect   采集表单 + 运行进度
 * #/review    人工审核（整页网格）
 * #/gallery   数据集画廊列表
 * #/gallery/{name}  画廊详情
 */

const VIEWS = ["collect", "review", "gallery"];

function parseHash() {
  const parts = location.hash.replace(/^#\/?/, "").split("/").filter(Boolean);
  return {
    view: VIEWS.includes(parts[0]) ? parts[0] : "collect",
    param: parts[1] ? decodeURIComponent(parts[1]) : null,
  };
}

function navigate(hash) {
  if (location.hash === hash) route();
  else location.hash = hash;
}

function route() {
  const { view, param } = parseHash();
  document.querySelectorAll(".nav-tab").forEach((t) =>
    t.classList.toggle("active", t.dataset.view === view));
  VIEWS.forEach((v) => $(`view-${v}`).classList.toggle("hidden", v !== view));
  if (view === "gallery") {
    if (param) renderGalleryDetail(param);
    else renderGalleryList();
  } else if (view === "review") {
    loadReview();
  }
}

function setReviewBadge(count) {
  const b = $("nav-review-badge");
  if (count > 0) {
    b.textContent = count > 99 ? "99+" : String(count);
    b.classList.remove("hidden");
  } else {
    b.classList.add("hidden");
  }
}

function showReviewCta(message) {
  $("review-cta-text").textContent = message || "抓取完成，等待人工审核";
  $("review-cta").classList.remove("hidden");
}

function hideReviewCta() {
  $("review-cta").classList.add("hidden");
}

/* ---------- persisted control settings (server-side file, no localStorage) ---------- */

let lastTopupCount = 5;
let settingsTimer = null;

function currentSettings() {
  return {
    sources: [...selectedSources],
    sourceTags: { ...sourceTags },
    limit: parseInt($("f-limit").value, 10) || null,
    ratings: $("f-ratings").value,
    mode: $("f-mode").value,
    trigger: $("f-trigger").value.trim(),
    name: $("f-name").value.trim(),
    topupCount: lastTopupCount,
    preset: $("f-preset").value || "",
    comfyuiUrl: $("comfy-url").value.trim(),
  };
}

function scheduleSaveSettings() {
  if (settingsTimer) clearTimeout(settingsTimer);
  settingsTimer = setTimeout(() => {
    fetch("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(currentSettings()),
    }).catch(() => {});
  }, 400);
}

async function loadSettings() {
  try {
    const s = await fetch("/api/settings").then((r) => r.json());
    const known = (id) => SOURCES.some((src) => src.id === id);
    if (Array.isArray(s.sources) && s.sources.some(known)) {
      selectedSources.clear();
      s.sources.filter(known).forEach((id) => selectedSources.add(id));
    }
    if (s.sourceTags && typeof s.sourceTags === "object") {
      Object.entries(s.sourceTags).forEach(([k, v]) => {
        if (known(k) && typeof v === "string") sourceTags[k] = v;
      });
    }
    if (typeof s.limit === "number" && s.limit >= 1) $("f-limit").value = s.limit;
    if (typeof s.ratings === "string") $("f-ratings").value = s.ratings;
    if (typeof s.mode === "string") $("f-mode").value = s.mode;
    if (typeof s.trigger === "string") $("f-trigger").value = s.trigger;
    if (typeof s.name === "string") $("f-name").value = s.name;
    if (typeof s.topupCount === "number" && s.topupCount >= 1) lastTopupCount = s.topupCount;
    if (typeof s.preset === "string") savedPreset = s.preset;
    if (typeof s.comfyuiUrl === "string") $("comfy-url").value = s.comfyuiUrl;
  } catch { /* server unreachable: defaults are fine */ }
}

/* ---------- ComfyUI (the upscale stage runs there, not here) ---------- */

async function loadComfyStatus() {
  const el = $("comfy-status");
  const url = $("comfy-url").value.trim();
  el.textContent = "检测中…";
  el.className = "comfy-status";
  try {
    const s = await fetch(`/api/comfyui/status?url=${encodeURIComponent(url)}`)
      .then((r) => r.json());
    el.textContent = s.reachable ? `● 可达（${s.detail}）` : "○ 不可达";
    el.className = `comfy-status ${s.reachable ? "on" : "off"}`;
    el.title = s.reachable ? s.detail : s.detail;
    return s.reachable;
  } catch {
    el.textContent = "○ 检测失败";
    el.className = "comfy-status off";
    return false;
  }
}

/* ---------- training-base presets (geometry target + kohya bucket params) ---------- */

let presets = [];
let defaultPreset = "";
let savedPreset = null;  // last choice from /api/settings ("" = 不启用)

async function loadPresets() {
  try {
    const body = await fetch("/api/presets").then((r) => r.json());
    presets = body.presets || [];
    defaultPreset = body.default || "";
  } catch { presets = []; defaultPreset = ""; }
  const options = '<option value="">不启用（仅出图 + .txt）</option>'
    + presets.map((p) => `<option value="${p.id}" title="${p.note || ""}">`
      + `${p.label}</option>`).join("");
  for (const id of ["f-preset", "pack-preset"]) {
    const sel = $(id);
    if (!sel) continue;
    const current = sel.value;
    sel.innerHTML = options;
    sel.value = current && presets.some((p) => p.id === current) ? current : "";
  }
  // the saved choice wins; a fresh form starts on the server-side default
  const desired = savedPreset === null ? defaultPreset : savedPreset;
  if (desired && presets.some((p) => p.id === desired)) {
    for (const id of ["f-preset", "pack-preset"]) if ($(id)) $(id).value = desired;
  }
}

/* ---------- sources & per-source tags ---------- */

const SOURCES = [
  { id: "danbooru", label: "Danbooru · 动漫" },
  { id: "bing", label: "Bing · 写实" },
  { id: "gelbooru", label: "Gelbooru · 需key" },
  { id: "rule34xxx", label: "rule34.xxx · 需key" },
];
const SOURCE_DEFAULT_TAGS = {
  danbooru: "hatsune_miku rating:general",
  gelbooru: "hatsune_miku rating:general",
  rule34xxx: "hatsune_miku",
  bing: "hatsune miku anime",
};
const selectedSources = new Set(["danbooru"]);
const sourceTags = {};  // source id -> tags string, kept while toggling chips

function renderSourceChips() {
  const box = $("source-chips");
  box.innerHTML = "";
  SOURCES.forEach((s) => {
    const el = document.createElement("button");
    el.type = "button";
    el.className = `chip ${selectedSources.has(s.id) ? "on" : ""}`;
    el.textContent = s.label;
    el.onclick = () => {
      selectedSources.has(s.id) ? selectedSources.delete(s.id) : selectedSources.add(s.id);
      el.classList.toggle("on");
      renderSourceTags();
      scheduleSaveSettings();
    };
    box.appendChild(el);
  });
}

function renderSourceTags() {
  const box = $("source-tags");
  box.innerHTML = "";
  SOURCES.filter((s) => selectedSources.has(s.id)).forEach((s) => {
    if (!(s.id in sourceTags)) sourceTags[s.id] = SOURCE_DEFAULT_TAGS[s.id];
    const row = document.createElement("div");
    row.className = "st-row";
    const name = document.createElement("span");
    name.className = "st-name";
    name.textContent = s.label.split(" ·")[0];
    const input = document.createElement("input");
    input.className = "st-input";
    input.value = sourceTags[s.id];
    input.placeholder = SOURCE_DEFAULT_TAGS[s.id];
    input.oninput = () => { sourceTags[s.id] = input.value; scheduleSaveSettings(); };
    row.appendChild(name);
    row.appendChild(input);
    box.appendChild(row);
  });
}

/* ---------- server status ---------- */

async function pollServer() {
  const res = await fetch("/api/server");
  const { running } = await res.json();
  const pill = $("server-pill");
  pill.className = `pill ${running ? "on" : "off"}`;
  pill.innerHTML = `<span class="dot"></span>打标服务${running ? "运行中" : "未运行（任务时自动启动）"}`;
}

/* ---------- job control ---------- */

function setFormDisabled(disabled) {
  ["f-limit", "f-ratings", "f-mode", "f-trigger", "f-name", "f-preset", "btn-start"]
    .forEach((id) => ($(id).disabled = disabled));
  document.querySelectorAll("#source-chips .chip")
    .forEach((el) => (el.disabled = disabled));
  document.querySelectorAll("#source-tags .st-input")
    .forEach((el) => (el.disabled = disabled));
}

async function startJob() {
  const sources = [...selectedSources].map((name) => ({
    name,
    tags: (sourceTags[name] || "").trim(),
  }));
  const payload = {
    name: $("f-name").value.trim() || `run_${Date.now().toString(36)}`,
    sources,
    limit: parseInt($("f-limit").value, 10) || 10,
    ratings: $("f-ratings").value,
    mode: $("f-mode").value,
    trigger: $("f-trigger").value.trim(),
    preset: $("f-preset").value || "",
  };
  if (!payload.sources.length) { uiAlert("请至少选择一个数据源"); return; }
  const empty = payload.sources.find((s) => !s.tags);
  if (empty) { uiAlert(`请为 ${empty.name} 填写标签/关键词`); return; }

  const res = await fetch("/api/jobs", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await res.json();
  if (data.error) { uiAlert(data.error); return; }
  currentJobName = payload.name;
  navigate("#/collect");
  connectJob(data.id);
}

function showRunPanel() {
  $("run-empty").classList.add("hidden");
  $("run-panel").classList.remove("hidden");
  $("log").innerHTML = "";
  reviewDeleted = 0;
  hideReviewCta();
  setSteps("", 0);
  $("progress-bar").style.width = "0%";
  $("run-percent").textContent = "0%";
  setStatus("running", "运行中");
}

function setStatus(cls, text) {
  const el = $("run-status");
  el.className = `status-badge ${cls}`;
  el.textContent = text;
}

function setSteps(activeStage, progress) {
  const order = ["fetch", "caption", "build"];
  const activeIdx = order.indexOf(activeStage);
  document.querySelectorAll(".step").forEach((el) => {
    const idx = order.indexOf(el.dataset.stage);
    // review = fetch finished, later stages not started yet
    const isDone = activeStage === "review" ? idx === 0
      : idx < activeIdx || progress >= 1;
    el.classList.toggle("active", idx === activeIdx);
    el.classList.toggle("done", isDone);
    el.querySelector(".step-num").textContent =
      el.classList.contains("done") ? "✓" : String(idx + 1);
  });
}

function addLog(html, cls = "l-info") {
  const el = $("log");
  const line = document.createElement("div");
  line.className = cls;
  line.innerHTML = html;
  el.appendChild(line);
  el.scrollTop = el.scrollHeight;
}

let currentJobName = null;
let reconnectTimer = null;
let reconnectTries = 0;
let wsWanted = false;

function connectJob(jobId) {
  const sameJob = currentJobId === jobId;
  currentJobId = jobId;
  wsWanted = true;
  // Landing on #/review announces the same job twice on load (the page
  // bootstrap and the review page's adopt). Tearing the socket down again
  // aborts the handshake that is still in flight — which Firefox reports as
  // "can't establish a connection... interrupted while the page was loading"
  // — and the abandoned socket then drives a reconnect loop. Never reconnect
  // a job we are already connected to.
  if (sameJob && ws && ws.readyState <= WebSocket.OPEN) {
    setFormDisabled(true);
    return;
  }
  if (ws) { wsWanted = false; ws.close(); }
  wsWanted = true;
  showRunPanel();
  setFormDisabled(true);
  openWs();
}

function openWs() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const sock = new WebSocket(`${proto}://${location.host}/ws/jobs/${currentJobId}`);
  ws = sock;
  sock.onopen = () => { reconnectTries = 0; };
  sock.onmessage = (e) => handleEvent(JSON.parse(e.data));
  // only the socket we still care about may ask for a reconnect: an abandoned
  // socket must not keep firing once a newer one has replaced it. While the
  // job is still ours the form stays locked — a transient drop is not a finish.
  sock.onclose = () => {
    if (sock !== ws) return;
    if (!wsWanted) { setFormDisabled(false); return; }
    if (reconnectTries === 0) addLog("与服务器的实时连接中断，正在重连…", "l-err");
    scheduleReconnect();
  };
}

function scheduleReconnect() {
  if (reconnectTries >= 200) { setFormDisabled(false); return; }
  if (reconnectTimer) clearTimeout(reconnectTimer);
  // short first retry: a handshake lost to a busy socket pool succeeds at
  // once, and a real server restart is noticed within the first second.
  // Jittered so a restart does not get a synchronised retry storm.
  const base = Math.min(6000, 400 * 2 ** Math.min(reconnectTries, 4));
  const delay = Math.round(base * (0.6 + Math.random() * 0.8));
  reconnectTimer = setTimeout(async () => {
    reconnectTimer = null;
    reconnectTries += 1;
    let active = null;
    let reachable = true;
    try {
      const jobs = await fetch("/api/jobs").then((r) => r.json());
      active = jobs.find((j) => j.id === currentJobId)
        || jobs.find((j) => currentJobName && j.name === currentJobName);
    } catch { reachable = false; /* server unreachable: keep retrying */ }
    if (active && ["queued", "running", "review"].includes(active.status)) {
      currentJobName = active.name;
      const wasOtherId = active.id !== currentJobId;
      connectJob(active.id);
      // reconnecting after a restart lands on a dormant job: pull the review
      // listing once, which also resumes it
      if (wasOtherId && active.status === "review" && parseHash().view === "review") {
        loadReview();
      }
    } else if (reachable) {
      setFormDisabled(false);  // the job is gone for good
    } else {
      // the server is still coming back up: dropping the retry here would
      // strand the page on a restart that lasts longer than one backoff
      scheduleReconnect();
    }
  }, delay);
}

const SKIP_LABELS = {
  seen: "本轮已抓过", ext: "格式不符", rating: "分级不符", md5: "重复",
  duplicate: "近邻重复", download: "下载失败", min_size: "尺寸不足",
};

function handleEvent(ev) {
  switch (ev.type) {
    case "log":
      addLog(ev.message); break;
    case "server":
      addLog(ev.message); break;
    case "fetch_start":
      setSteps("fetch", ev.progress); addLog(`开始搜索 ${ev.source}: ${ev.tags.join(" ")}（上限 ${ev.limit} 张）`); break;
    case "fetch_image":
      setSteps("fetch", ev.progress);
      addLog(`<span class="l-cnt">[${ev.kept}/${ev.limit}]</span> ${ev.file} · ${ev.size}`, "l-ok");
      break;
    case "fetch_done": {
      const reasons = Object.entries(ev.skip_reasons || {})
        .map(([k, n]) => `${SKIP_LABELS[k] || k} ${n}`)
        .join(" · ");
      addLog(`该源抓取完成：新增 ${ev.kept}，过滤 ${ev.skipped}${reasons ? `（${reasons}）` : ""}`, "l-info");
      break;
    }
    case "fetch_source_error":
      setSteps("fetch", ev.progress);
      addLog(`源 ${ev.source} 抓取失败：${ev.message}`, "l-err");
      break;
    case "fetch_sources_summary": {
      const parts = Object.entries(ev.counts || {}).map(([k, n]) => `${k} ${n}`);
      const fails = Object.entries(ev.errors || {}).map(([k]) => `${k} 失败`);
      addLog(`各源产出：${parts.join(" · ")}${fails.length ? " · " + fails.join(" · ") : ""}`, "l-info");
      break;
    }
    case "fetch_source_start":
      setSteps("fetch", ev.progress);
      addLog(`切换数据源 ${ev.source}：分配 ${ev.share} 张（剩余目标 ${ev.remaining}）`); break;
    case "fetch_all_done":
      addLog(`多源抓取完成：共 ${ev.total} 张（目标 ${ev.target}）`, "l-info"); break;
    case "review_needed":
      setSteps("review");
      setStatus("review", "待人工审核");
      setReviewBadge(ev.count);
      showReviewCta(ev.message);
      addLog(ev.message, "l-done");
      if (parseHash().view === "review") loadReview();
      break;
    case "review_done":
      setReviewBadge(0);
      hideReviewCta();
      setStatus("running", "运行中");
      if (parseHash().view === "review") navigate("#/collect");
      addLog(ev.message); break;
    case "canceled":
      setReviewBadge(0);
      hideReviewCta();
      setStatus("error", "已取消");
      addLog(ev.message, "l-err");
      setFormDisabled(false);
      wsWanted = false;
      ws.close();
      break;
    case "caption_start":
      setSteps("caption", ev.progress);
      addLog(`本地打标开始：${ev.total} 张（${ev.model.split("/").pop()} · ${ev.mode}）`);
      if (ev.already_done) addLog(`跳过已打标 ${ev.already_done} 张`); break;
    case "caption_image":
      setSteps("caption", ev.progress);
      addLog(`<span class="l-cnt">[${ev.done}/${ev.total}]</span> ${ev.file}`, "l-ok");
      break;
    case "caption_done":
      addLog(`打标完成：成功 ${ev.ok}，失败 ${ev.failed}`); break;
    case "upscale_start":
      addLog(`等比放大开始：${ev.total} 张（预设 ${ev.preset}，目标短边 ${ev.target_short_edge}px）`);
      break;
    case "upscale_image": {
      const bits = [`<span class="l-cnt">[${ev.done}/${ev.total}]</span> ${ev.file}`];
      if (ev.status === "ok") bits.push(`· ${(ev.size || []).join("×")} · ${ev.seconds}s`);
      else if (ev.status === "cached") bits.push("· 已有放大图，跳过");
      else bits.push(`· 失败：${ev.error || ""}`);
      addLog(bits.join(" "), ev.status === "failed" ? "l-err" : "l-ok");
      break;
    }
    case "upscale_done":
      addLog(`等比放大结束：新生成 ${ev.upscaled} · 复用 ${ev.skipped} · 失败 ${ev.failed}`, "l-info");
      break;
    case "build_start":
      setSteps("build", ev.progress); addLog("组装 kohya 格式数据集…"); break;
    case "done":
      setSteps("build", 1);
      $("progress-bar").style.width = "100%";
      $("run-percent").textContent = "100%";
      setStatus("done", "完成");
      setReviewBadge(0);
      hideReviewCta();
      addLog(ev.message, "l-done");
      setFormDisabled(false);
      loadDatasets();
      pollServer();
      wsWanted = false;
      ws.close();
      break;
    case "error":
      setStatus("error", "出错");
      addLog(ev.message, "l-err");
      setFormDisabled(false);
      break;
    case "end":
      break;
  }
  if (typeof ev.progress === "number") {
    $("progress-bar").style.width = `${Math.round(ev.progress * 100)}%`;
    $("run-percent").textContent = `${Math.round(ev.progress * 100)}%`;
  }
}

/* ---------- human review (its own page) ---------- */

async function loadReview() {
  let data = null;
  if (currentJobId) {
    const res = await fetch(`/api/jobs/${currentJobId}/review`);
    const body = await res.json();
    if (!body.error) data = body;
  }
  if (!data || data.status !== "review") {
    const adopted = await adoptReviewJob();
    if (adopted && adopted.status === "review") {
      data = adopted;
    } else if (data && ["queued", "running"].includes(data.status)) {
      // e.g. the user left mid-refetch: the round is still on its way
      renderReviewEmpty("任务进行中（抓取/补抓中），新一批图片就绪后会出现在这里");
      return;
    } else {
      renderReviewEmpty();
      return;
    }
  }
  renderReview(data);
}

async function adoptReviewJob() {
  // landed straight on #/review (e.g. after refresh) with no job connected yet
  const jobs = await fetch("/api/jobs").then((r) => r.json());
  const waiting = jobs.find((j) => j.status === "review");
  if (!waiting) return null;
  currentJobName = waiting.name;
  connectJob(waiting.id);
  const body = await fetch(`/api/jobs/${waiting.id}/review`).then((r) => r.json());
  return body.error ? null : body;
}

function renderReviewEmpty(note) {
  reviewRenderKey = null;
  reviewGridSig = null;
  $("review-empty").classList.remove("hidden");
  $("review-grid").classList.add("hidden");
  $("review-grid").innerHTML = "";
  $("review-actions").classList.add("hidden");
  $("review-count").textContent = "";
  $("review-sub").textContent = "";
  $("review-status").textContent = note || "";
}

function renderReview(data) {
  const key = `${data.job_id}:${data.round}`;
  if (reviewRenderKey !== key) {
    // a new job or a new refetch round starts with a clean slate
    reviewDeleted = 0;
    reviewRenderKey = key;
  }
  // Re-rendering rebuilds every card and re-requests every thumbnail; skip it
  // when the listing is unchanged (the review page is refreshed on each WS
  // event, so this happens a lot).
  const sig = data.items.map((i) => i.file).join("\n");
  const grid = $("review-grid");
  if (reviewGridSig === sig && grid.childElementCount === data.items.length) {
    updateReviewCount();
    return;
  }
  reviewGridSig = sig;
  $("review-empty").classList.add("hidden");
  $("review-grid").classList.remove("hidden");
  $("review-actions").classList.remove("hidden");
  // recover jobs have no recorded source config: refetching is unavailable
  $("btn-review-refetch").classList.toggle("hidden", data.can_refetch === false);
  $("review-sub").textContent = `任务 ${data.job_id} · 第 ${data.round + 1} 轮`;
  $("review-status").textContent = "";
  grid.innerHTML = "";
  data.items.forEach((item) => {
    const el = document.createElement("div");
    el.className = "r-item";
    el.dataset.file = item.file;
    const isVideo = item.media === "video";
    const meta = `${item.source} · ${item.width}×${item.height}${item.rating ? " · " + item.rating : ""}`;
    const tags = `<div class="r-tags" title="${item.tags.join(", ")}">${item.tags.slice(0, 4).join(", ")}</div>`;
    // "delete" is immediate and final for this round: no amber/red state, the
    // card is gone, and only the ✕ button can do it (a stray click on the
    // picture itself must not drop an item)
    const delTitle = isVideo ? "删除该视频（移入 _rejected/）" : "删除该图片（移入 _rejected/）";
    if (isVideo) {
      // Show a server-rendered poster instead of a live <video>: dozens of
      // eager media loads only get a handful of connections per host, so most
      // of them never load at all (Firefox is the strictest about it). The
      // real video loads on demand in the frame modal.
      const thumb = `/api/jobs/${encodeURIComponent(data.job_id)}/review/`
        + `${encodeURIComponent(item.file)}/thumb`;
      el.innerHTML = `
        <div class="r-thumb">
          <img src="${thumb}" loading="lazy" alt="">
          <span class="r-videobadge">▶ 视频</span>
        </div>
        <div class="r-meta">${meta}</div>
        ${tags}
        <button class="r-zoom" title="播放 / 截帧">🔍</button>
        <button class="r-clip" title="截取图像">✂ 截帧</button>
        <button class="r-reject" title="${delTitle}">✕</button>`;
      el.querySelector("img").onerror = () => el.classList.add("no-poster");
      el.querySelector(".r-clip").onclick = (e) => { e.stopPropagation(); openFrameModal(item); };
      el.querySelector(".r-zoom").onclick = (e) => { e.stopPropagation(); openFrameModal(item); };
      el.querySelector(".r-reject").onclick = (e) => { e.stopPropagation(); deleteReviewItem(el, item); };
    } else {
      el.innerHTML = `
        <img src="${item.url}" loading="lazy" alt="">
        <div class="r-meta">${meta}</div>
        ${tags}
        <button class="r-zoom" title="放大查看">🔍</button>
        <button class="r-reject" title="${delTitle}">✕</button>`;
      el.querySelector(".r-reject").onclick = (e) => { e.stopPropagation(); deleteReviewItem(el, item); };
      el.querySelector(".r-zoom").onclick = (e) => {
        e.stopPropagation();
        $("modal-img").src = item.url;
        $("modal-name").textContent = `${item.source} · ${item.width}×${item.height}`;
        $("modal-caption").textContent = item.tags.join(", ");
        $("modal").classList.remove("hidden");
      };
    }
    grid.appendChild(el);
  });
  updateReviewCount();
}

/* ---------- video frame extraction (review) ---------- */

let frameItem = null;
let capturedFrames = [];
let frameLoadTimer = null;

function setFrameStatus(text, isErr) {
  const s = $("frame-status");
  if (!text) { s.classList.add("hidden"); return; }
  s.textContent = text;
  s.classList.toggle("err", !!isErr);
  s.classList.remove("hidden");
}

function openFrameModal(item) {
  frameItem = item;
  capturedFrames = [];
  renderFrameThumbs();
  $("frame-name").textContent = `${item.source} · ${item.file}`;
  const v = $("frame-video");
  setFrameStatus("视频加载中…");
  clearTimeout(frameLoadTimer);
  frameLoadTimer = setTimeout(() => {
    if (v.readyState < 1) {
      setFrameStatus("视频加载超时：浏览器解不开这个文件，用下面的「匀速取帧」"
                     + "（服务器 ffmpeg）一样能截帧", true);
    }
  }, 10000);
  v.onerror = () => setFrameStatus("视频加载失败：浏览器不支持该编码，用下面的「匀速取帧」"
                                   + "（服务器 ffmpeg）一样能截帧", true);
  v.onloadedmetadata = () => {
    clearTimeout(frameLoadTimer);
    if (v.duration) setFrameStatus(`时长 ${v.duration.toFixed(1)} 秒 · ${v.videoWidth}×${v.videoHeight}`);
  };
  // cache-bust so a previously failed load of the same element can retry
  v.src = `${item.url}?t=${Date.now()}`;
  v.load();
  $("frame-modal").classList.remove("hidden");
}

function closeFrameModal() {
  clearTimeout(frameLoadTimer);
  const v = $("frame-video");
  v.pause?.();
  v.onerror = null;
  v.onloadedmetadata = null;
  v.removeAttribute("src");
  v.load();
  $("frame-modal").classList.add("hidden");
  setFrameStatus(null);
  frameItem = null;
  capturedFrames = [];
}

function renderFrameThumbs() {
  const box = $("frame-thumbs");
  box.innerHTML = "";
  capturedFrames.forEach((url, i) => {
    const t = document.createElement("div");
    t.className = "frame-thumb";
    t.innerHTML = `<img src="${url}" alt=""><button title="移除">✕</button>`;
    t.querySelector("button").onclick = () => {
      capturedFrames.splice(i, 1);
      renderFrameThumbs();
    };
    box.appendChild(t);
  });
  $("btn-frames-done").textContent =
    capturedFrames.length ? `完成，采用 ${capturedFrames.length} 帧` : "完成，采用截帧";
}

async function captureCurrentFrame() {
  const v = $("frame-video");
  if (!v.videoWidth) { uiAlert("视频尚未加载完成，请稍候再试"); return; }
  if (v.seeking) {
    await new Promise((res) => v.addEventListener("seeked", res, { once: true }));
  }
  const c = document.createElement("canvas");
  c.width = v.videoWidth;
  c.height = v.videoHeight;
  c.getContext("2d").drawImage(v, 0, 0);
  capturedFrames.push(c.toDataURL("image/jpeg", 0.92));
  renderFrameThumbs();
}

async function extractEvenFrames() {
  const count = parseInt($("frame-even-count").value, 10) || 6;
  const btn = $("btn-frames-even");
  btn.disabled = true;
  btn.textContent = "服务器截帧中…";
  setFrameStatus(`服务器匀速截取 ${count} 帧处理中…`);
  try {
    const res = await fetch(
      `/api/jobs/${currentJobId}/review/${encodeURIComponent(frameItem.file)}/frames/even`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ count }),
      });
    const j = await res.json();
    if (j.error) { uiAlert(j.error); setFrameStatus(null); return; }
    closeFrameModal();
    loadReview();
  } catch (e) {
    setFrameStatus("请求失败：请确认服务已启动", true);
  } finally {
    btn.disabled = false;
    btn.textContent = "匀速取帧（服务器 ffmpeg 处理）";
  }
}

async function submitFrames() {
  if (!capturedFrames.length) { uiAlert("请先截取至少一帧"); return; }
  const btn = $("btn-frames-done");
  btn.disabled = true;
  try {
    const res = await fetch(
      `/api/jobs/${currentJobId}/review/${encodeURIComponent(frameItem.file)}/frames`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ frames: capturedFrames }),
      });
    const j = await res.json();
    if (j.error) { uiAlert(j.error); return; }
    closeFrameModal();
    loadReview();
  } finally {
    btn.disabled = false;
  }
}

function updateReviewCount() {
  const total = $("review-grid").childElementCount;
  $("review-count").textContent = reviewDeleted
    ? `共 ${total} 张 · 已删除 ${reviewDeleted} 张`
    : `共 ${total} 张`;
}

// The ✕ deletes on the spot: the server parks the file in _rejected/ and the
// card is dropped from the grid. Nothing is marked red or "pending" — either
// the media is still in the round or it is gone (recoverable on disk, and the
// number can be fetched back with 补抓替换).
async function deleteReviewItem(el, item) {
  const btn = el.querySelector(".r-reject");
  if (btn) btn.disabled = true;
  let body = {};
  try {
    const res = await fetch(
      `/api/jobs/${currentJobId}/review/${encodeURIComponent(item.file)}`,
      { method: "DELETE" });
    body = await res.json();
    if (!res.ok || body.error) {
      if (btn) btn.disabled = false;
      $("review-status").textContent = body.error || "删除失败：请确认服务已启动";
      return;
    }
  } catch (e) {
    if (btn) btn.disabled = false;
    $("review-status").textContent = "删除失败：请确认服务已启动";
    return;
  }
  reviewDeleted += 1;
  el.remove();
  // keep the "listing unchanged, skip the rebuild" signature in sync with the
  // server, which already reports one item fewer
  reviewGridSig = [...$("review-grid").children].map((c) => c.dataset.file).join("\n");
  updateReviewCount();
  $("review-status").textContent = $("review-grid").childElementCount
    ? `已删除 ${item.file}（移入 _rejected/）`
    : "本轮媒体已全部删除：点「补抓替换」补回数量，或「放弃任务」";
}

async function submitReview(action = "approve") {
  const res = await fetch(`/api/jobs/${currentJobId}/review`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ action }),
  });
  const data = await res.json();
  if (data.error) { uiAlert(data.error); return; }
  if (action === "refetch") {
    $("review-status").textContent = reviewDeleted
      ? `补抓替换中：服务端会补回已删除的 ${reviewDeleted} 张，新图到位后回到本页…`
      : "补抓替换中：新图到位后回到本页…";
  } else {
    // approved: the pipeline moves on to captioning — watch it on the collect view
    navigate("#/collect");
  }
}

async function cancelReview() {
  if (!(await uiConfirm("确定放弃本次任务？", {title: "放弃任务", ok: "放弃", danger: true}))) return;
  await fetch(`/api/jobs/${currentJobId}/cancel`, { method: "POST" });
  navigate("#/collect");
}

/* ---------- dataset gallery (its own page) ---------- */

let currentDataset = null;
let currentItems = [];
let currentRawView = false;
let currentHasRaw = false;  // does this dataset still have its raw fetch dir?
let editorFile = null;
let galleryPoll = null;

const STAGE_LABEL = { fetch: "抓取中", caption: "打标中", build: "组装中" };

function liveLabel(d) {
  if (d.stage_status === "review") return d.dormant ? "待人工审核（中断恢复）" : "待人工审核";
  return STAGE_LABEL[d.stage] || "进行中";
}

function scheduleGalleryPoll(hasLive) {
  if (galleryPoll) { clearTimeout(galleryPoll); galleryPoll = null; }
  if (hasLive) galleryPoll = setTimeout(loadDatasets, 3000);
}

async function loadDatasets() {
  const res = await fetch("/api/datasets");
  const datasets = await res.json();
  scheduleGalleryPoll(Array.isArray(datasets) && datasets.some((d) => d.live));
  // an open detail view must not be reset by background polling
  if ($("gallery-list").classList.contains("hidden")) return;
  renderDatasetList(datasets);
}

function renderGalleryList() {
  $("gallery").classList.add("hidden");
  $("gallery-list").classList.remove("hidden");
  loadDatasets();
}

function renderDatasetList(datasets) {
  const box = $("datasets");
  box.innerHTML = "";
  if (!datasets.length) {
    box.innerHTML = `<div class="empty" style="grid-column:1/-1"><div class="empty-icon">◈</div>
      还没有数据集 —— 任务开始后（抓取/打标/组装任意阶段）都会出现在这里</div>`;
    return;
  }
  datasets.forEach((d) => {
    const el = document.createElement("div");
    el.className = "dataset-card";
    const cover = d.cover ? `<img src="${d.cover}" loading="lazy" alt="">` : '<div class="d-cover-empty">◈</div>';
    const badge = d.live ? `<span class="stage-badge">${liveLabel(d)} ${Math.round((d.progress || 0) * 100)}%</span>`
      : d.orphan ? `<span class="stage-badge">${d.note} · 可恢复</span>` : "";
    const meta = d.orphan
      ? `${d.images} 张 · ${d.note} · 已打标 ${d.captioned}`
      : `${d.images} 张 · 已打标 ${d.captioned} · 触发词 ${d.trigger || "—"}`;
    // Three shapes, three action sets: an assembled dataset (built) can be
    // rebuilt / deleted; a raw collection that still has a job can be discarded
    // (and, while it waits at the gate, pushed to the review page); a plain
    // orphan can be recovered or discarded. Offering 删除 for a collection with
    // no dataset dir only ever produced a 404.
    const built = d.built !== false;
    const actions = built
      ? `<button class="btn-ghost d-open">打开</button>
         <button class="btn-ghost d-rebuild">重建</button>
         <button class="btn-ghost danger d-del">删除数据集</button>`
      : `<button class="btn-ghost d-open">打开</button>
         ${d.live && d.stage_status === "review"
             ? '<button class="btn-ghost d-review">前往审核</button>' : ""}
         ${d.orphan ? '<button class="btn-ghost d-recover">恢复组装</button>' : ""}
         <button class="btn-ghost danger d-del-raw">丢弃采集</button>`;
    el.innerHTML = `
      <div class="d-cover">${cover}${badge}</div>
      <div class="d-body">
        <div class="d-name">${d.name}</div>
        <div class="d-meta">${meta}</div>
        <div class="d-actions">${actions}</div>
      </div>`;
    el.querySelector(".d-open").onclick = (e) => { e.stopPropagation(); openGallery(d.name); };
    const reviewBtn = el.querySelector(".d-review");
    if (reviewBtn) reviewBtn.onclick = (e) => { e.stopPropagation(); navigate("#/review"); };
    const recoverBtn = el.querySelector(".d-recover");
    if (recoverBtn) recoverBtn.onclick = async (e) => {
      e.stopPropagation();
      const trigger = await uiPrompt(`恢复「${d.name}」：请输入触发词（可选，留空跳过）`,
        {title: "恢复组装", ok: "恢复", value: "", placeholder: "触发词，可留空"});
      if (trigger === null) return;
      const r = await fetch(`/api/datasets/${encodeURIComponent(d.name)}/recover`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ trigger: trigger.trim() }),
      });
      const j = await r.json();
      if (j.error) { uiAlert(j.error); return; }
      currentJobName = d.name;
      connectJob(j.job_id);
    };
    const rebuildBtn = el.querySelector(".d-rebuild");
    if (rebuildBtn) rebuildBtn.onclick = async (e) => {
      e.stopPropagation();
      if (!(await uiConfirm(`从原始采集目录重建「${d.name}」？\n数据集将按记录的触发词重新生成，手动上传/修改会丢失。`,
        {title: `重建「${d.name}」？`, ok: "重建"}))) return;
      const r = await fetch(`/api/datasets/${encodeURIComponent(d.name)}/rebuild`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: "{}",
      });
      const j = await r.json();
      if (j.error) { uiAlert(j.error); return; }
      loadDatasets();
    };
    const delBtn = el.querySelector(".d-del");
    if (delBtn) delBtn.onclick = async (e) => {
      e.stopPropagation();
      // one in-page dialog asking both questions at once (and offering to drop
      // a job that is still parked at the review gate)
      if (await deleteDatasetFlow(d.name, d.has_raw !== false)) loadDatasets();
    };
    const delRawBtn = el.querySelector(".d-del-raw");
    if (delRawBtn) delRawBtn.onclick = async (e) => {
      e.stopPropagation();
      if (await discardRawFlow(d.name, d.images)) loadDatasets();
    };
    el.onclick = () => openGallery(d.name);
    box.appendChild(el);
  });
}

function openGallery(name) {
  navigate(`#/gallery/${encodeURIComponent(name)}`);
}

async function renderGalleryDetail(name) {
  const res = await fetch(`/api/datasets/${encodeURIComponent(name)}`);
  const data = await res.json();
  if (data.error) { uiAlert(data.error); navigate("#/gallery"); return; }
  currentDataset = name;
  currentItems = data.items;
  currentRawView = data.built === false;
  currentHasRaw = data.has_raw !== false && !currentRawView;
  $("gallery-title").textContent = name;
  const cap = data.items.filter((i) => i.captioned).length;
  let stats = `${data.items.length} 张 · 已打标 ${cap} · 未打标 ${data.items.length - cap} · 触发词 ${data.trigger || "—"}`;
  if (currentRawView) stats += ` · ${STAGE_LABEL[data.stage] || "进行中"}（组装后可编辑标注）`;
  if (data.live) stats += ` · ● ${liveLabel(data)} ${Math.round((data.progress || 0) * 100)}%`;
  $("gallery-stats").textContent = stats;
  // stage re-run buttons only make sense for an assembled dataset; the
  // recover button only for an unregistered raw collection. Upload/delete
  // target the dataset dir, which does not exist before assembly — the raw
  // view offers 恢复组装 instead, deletion happens via 丢弃 on the card.
  $("btn-recover").classList.toggle("hidden", !data.recoverable);
  $("btn-refetch").classList.toggle("hidden", currentRawView);
  $("btn-recaption-batch").classList.toggle("hidden", currentRawView);
  $("btn-rebuild").classList.toggle("hidden", currentRawView);
  $("btn-del-dataset").classList.toggle("hidden", currentRawView);
  // raw view (no dataset dir yet): the only removal that makes sense is
  // discarding the collection itself
  $("btn-discard-raw").classList.toggle("hidden", !currentRawView);
  $("upload-label").classList.toggle("hidden", currentRawView);
  // 训练包（几何整理 + TOML + 自检）只对已组装的数据集出现
  $("btn-normalize").classList.toggle("hidden", currentRawView);
  $("btn-pack").classList.toggle("hidden", currentRawView);
  $("pack-preset").classList.toggle("hidden", currentRawView);
  $("btn-upscale").classList.toggle("hidden", currentRawView);
  $("comfy-url").classList.toggle("hidden", currentRawView);
  $("comfy-status").classList.toggle("hidden", currentRawView);
  $("pack-report").classList.add("hidden");
  // remember the dataset's own preset if it recorded one
  const dsPreset = (data.cfg && data.cfg.preset) || "";
  if (dsPreset && presets.some((p) => p.id === dsPreset)) $("pack-preset").value = dsPreset;
  if (!currentRawView) loadComfyStatus();
  $("gallery-list").classList.add("hidden");
  $("gallery").classList.remove("hidden");
  const grid = $("gallery-items");
  grid.innerHTML = "";
  data.items.forEach((item) => {
    const el = document.createElement("div");
    el.className = "g-item";
    el.innerHTML = `<img src="${item.url}" loading="lazy" alt="">
      ${item.captioned ? "" : '<span class="item-badge warn">未打标</span>'}
      <div class="g-cap">${item.caption || item.tags.join(", ") || "（无标注）"}</div>`;
    el.onclick = () => (currentRawView ? openZoom(item) : openEditor(item));
    grid.appendChild(el);
  });
}

/* zoom modal for raw-stage items (not yet editable) */
function openZoom(item) {
  $("modal-img").src = item.url;
  $("modal-name").textContent = `${currentDataset} · ${item.file}`;
  $("modal-caption").textContent = item.caption || item.tags.join(", ") || "（尚未打标）";
  $("modal").classList.remove("hidden");
}

/* editor modal for a single dataset item */
function openEditor(item) {
  editorFile = item.file;
  $("editor-img").src = item.url;
  $("editor-name").textContent = `${currentDataset} · ${item.file}`;
  $("editor-tags").innerHTML = item.tags.length
    ? item.tags.map((t) => `<span class="tag-chip">${t}</span>`).join("")
    : '<span class="muted">（无 booru 标签）</span>';
  $("editor-caption").value = item.caption || "";
  updateEditorBadge(item.captioned);
  $("editor").classList.remove("hidden");
}

function updateEditorBadge(captioned) {
  const b = $("editor-badge");
  b.textContent = captioned ? "已打标" : "未打标";
  b.className = `item-badge ${captioned ? "ok" : "warn"}`;
}

async function saveCaption() {
  const res = await fetch(
    `/api/datasets/${encodeURIComponent(currentDataset)}/items/${editorFile}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ caption: $("editor-caption").value }),
    });
  const j = await res.json();
  if (j.error) { uiAlert(j.error); return; }
  $("editor").classList.add("hidden");
  openGallery(currentDataset);
}

async function recaptionItem() {
  const btn = $("btn-recaption");
  btn.disabled = true;
  btn.textContent = "打标中…（首次需启动模型）";
  try {
    const res = await fetch(
      `/api/datasets/${encodeURIComponent(currentDataset)}/items/${editorFile}/recaption`,
      { method: "POST" });
    const j = await res.json();
    if (j.error) { uiAlert(j.error); return; }
    $("editor-caption").value = j.caption;
    updateEditorBadge(true);
    const it = currentItems.find((i) => i.file === editorFile);
    if (it) { it.caption = j.caption; it.captioned = true; }
  } finally {
    btn.disabled = false;
    btn.textContent = "重新打标";
  }
}

async function deleteItem() {
  if (!(await uiConfirm(`确定从数据集中删除 ${editorFile}？`, {title: "删除这一张？", ok: "删除", danger: true}))) return;
  await fetch(`/api/datasets/${encodeURIComponent(currentDataset)}/items/${editorFile}`,
    { method: "DELETE" });
  $("editor").classList.add("hidden");
  openGallery(currentDataset);
}

async function handleUpload(fileList) {
  for (const f of fileList) {
    const fd = new FormData();
    fd.append("files", f);
    const res = await fetch(`/api/datasets/${encodeURIComponent(currentDataset)}/items`,
      { method: "POST", body: fd });
    const j = await res.json();
    if (j.error) { uiAlert(j.error); return; }
    if (j.failed.length) uiAlert(j.failed.map((x) => `${x.file}: ${x.reason}`).join("\n"));
  }
  openGallery(currentDataset);
}

/* ---------- wire up ---------- */

document.querySelectorAll(".nav-tab").forEach((t) => {
  t.onclick = () => navigate(`#/${t.dataset.view}`);
});
on("btn-go-review", () => navigate("#/review"));
on("btn-start", startJob);
on("btn-review-approve", () => submitReview("approve"));
on("btn-review-refetch", () => submitReview("refetch"));
on("btn-review-cancel", cancelReview);
on("modal-close", () => $("modal").classList.add("hidden"));
on("modal", (e) => { if (e.target === $("modal")) $("modal").classList.add("hidden"); });
on("btn-capture-frame", captureCurrentFrame);
on("btn-frames-done", submitFrames);
on("btn-frames-even", extractEvenFrames);
on("btn-frames-cancel", closeFrameModal);
on("frame-modal", (e) => { if (e.target === $("frame-modal")) closeFrameModal(); });
on("gallery-back", () => navigate("#/gallery"));
on("btn-save-caption", saveCaption);
on("btn-recaption", recaptionItem);
on("btn-del-item", deleteItem);
on("editor-close", () => $("editor").classList.add("hidden"));
on("editor", (e) => { if (e.target === $("editor")) $("editor").classList.add("hidden"); });
// geometry pass + training pack for the selected base preset
function showPackReport(text) {
  const el = $("pack-report");
  el.textContent = text;
  el.classList.remove("hidden");
}

on("btn-del-dataset", async () => {
  if (await deleteDatasetFlow(currentDataset, currentHasRaw)) navigate("#/gallery");
});
on("btn-discard-raw", async () => {
  if (await discardRawFlow(currentDataset, currentItems.length)) navigate("#/gallery");
});
$("btn-rebuild").onclick = async () => {
  if (!(await uiConfirm(`从原始采集目录重建「${currentDataset}」？手动上传/修改会丢失。`,
      {title: `重建「${currentDataset}」？`, ok: "重建"}))) return;
  const r = await fetch(`/api/datasets/${encodeURIComponent(currentDataset)}/rebuild`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: "{}",
  });
  const j = await r.json();
  if (j.error) { uiAlert(j.error); return; }
  openGallery(currentDataset);
};
// recover an unregistered raw collection: review -> caption -> build
$("btn-recover").onclick = async () => {
  const trigger = await uiPrompt("请输入触发词（可选，留空跳过）",
    {title: "恢复组装", ok: "恢复", value: "", placeholder: "触发词，可留空"});
  if (trigger === null) return;
  const r = await fetch(`/api/datasets/${encodeURIComponent(currentDataset)}/recover`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ trigger: trigger.trim() }),
  });
  const j = await r.json();
  if (j.error) { uiAlert(j.error); return; }
  currentJobName = currentDataset;
  connectJob(j.job_id);
};
// re-run the fetch stage on an assembled dataset: new images go through
// review (with the reject -> refetch loop) and are appended after captioning
$("btn-refetch").onclick = async () => {
  const raw = await uiPrompt("补抓数量（新图片先进入人工审核，确认后并入数据集）",
    {title: "补抓图片", ok: "开始补抓", value: String(lastTopupCount)});
  if (!raw) return;
  const count = parseInt(raw, 10);
  if (!count || count < 1) { uiAlert("请输入有效数量"); return; }
  const r = await fetch(`/api/datasets/${encodeURIComponent(currentDataset)}/stages/fetch`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ count }),
  });
  const j = await r.json();
  if (j.error) { uiAlert(j.error); return; }
  lastTopupCount = count;
  scheduleSaveSettings();
  currentJobName = currentDataset;
  connectJob(j.job_id);
};
// re-run the caption stage: fill uncaptioned items with the local model
$("btn-recaption-batch").onclick = async () => {
  const n = currentItems.filter((i) => !i.captioned).length;
  if (!n) { uiAlert("所有图片都已有标注；单图可在编辑里「重新打标」覆盖"); return; }
  if (!(await uiConfirm(`对 ${n} 张未打标图片执行本地打标？（已打标的不受影响）`,
      { title: "重跑打标", ok: "开始打标" }))) return;
  const r = await fetch(`/api/datasets/${encodeURIComponent(currentDataset)}/stages/caption`, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({}),
  });
  const j = await r.json();
  if (j.error) { uiAlert(j.error); return; }
  currentJobName = currentDataset;
  connectJob(j.job_id);
};
$("btn-normalize").onclick = async () => {
  const preset = $("pack-preset").value;
  if (!preset) { uiAlert("请先选择训练底座（决定长边上限）"); return; }
  const btn = $("btn-normalize");
  btn.disabled = true;
  btn.textContent = "整理中…";
  try {
    const r = await fetch(`/api/datasets/${encodeURIComponent(currentDataset)}/stages/normalize`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ preset }),
    });
    const j = await r.json();
    if (j.error) { uiAlert(j.error); return; }
    showPackReport(
      `几何整理完成（${j.preset}，长边上限 ${j.long_edge_cap}px）\n`
      + `归一化 ${j.normalized} · 无需处理 ${j.unchanged} · 复用缓存 ${j.cached} · 失败 ${j.failed}\n`
      + `共 ${j.total} 张。${j.note || ""}`);
  } finally {
    btn.disabled = false;
    btn.textContent = "几何整理";
  }
};

$("btn-pack").onclick = async () => {
  const preset = $("pack-preset").value;
  if (!preset) { uiAlert("请先选择训练底座"); return; }
  const btn = $("btn-pack");
  btn.disabled = true;
  btn.textContent = "生成中…";
  try {
    const r = await fetch(`/api/datasets/${encodeURIComponent(currentDataset)}/stages/pack`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ preset }),
    });
    const j = await r.json();
    if (j.error) { uiAlert(j.error); return; }
    const rep = j.report || {};
    const lines = [
      `训练包已生成：${j.train_config} · preflight=${j.status}`,
      `图片 ${rep.images} · 桶内裁剪中位数 ${((rep.bucket || {}).crop_median * 100 || 0).toFixed(1)}%`
        + ` · caption 覆盖 ${((rep.captions || {}).coverage * 100 || 0).toFixed(0)}%`,
      ...(j.warnings || []).map((w) => `- ${w}`),
    ];
    showPackReport(lines.join("\n"));
  } finally {
    btn.disabled = false;
    btn.textContent = "生成训练包";
  }
};

// upscale stage: the heavy lifting happens on the ComfyUI host, the studio
// only queues, polls and collects the results into raw/<name>/_hr/
$("btn-upscale").onclick = async () => {
  const preset = $("pack-preset").value;
  if (!preset) { uiAlert("请先选择训练底座（决定哪些图需要放大、放大到多少）"); return; }
  const reachable = await loadComfyStatus();
  if (!reachable) {
    const go = await uiConfirm(`ComfyUI 不可达（${$("comfy-url").value.trim() || "默认地址"}）。\n`
      + "仍然提交？任务会带着明确错误结束。", {title: "ComfyUI 不可达", ok: "仍然提交"});
    if (!go) return;
  }
  const btn = $("btn-upscale");
  btn.disabled = true;
  btn.textContent = "提交中…";
  try {
    const r = await fetch(`/api/datasets/${encodeURIComponent(currentDataset)}/stages/upscale`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ preset, base_url: $("comfy-url").value.trim() }),
    });
    const j = await r.json();
    if (j.error) { uiAlert(j.error); return; }
    if (!j.job_id) { showPackReport(j.message || "没有需要放大的图"); return; }
    showPackReport(`已提交 ${j.pending}/${j.needed} 张待放大（预设 ${j.preset}，`
      + `目标短边 ${j.target_short_edge}px）；进度见「采集」页日志，`
      + "完成后点「重建」让数据集用上放大图。");
    currentJobName = currentDataset;
    navigate("#/collect");
    connectJob(j.job_id);
  } finally {
    btn.disabled = false;
    btn.textContent = "等比放大";
  }
};

$("upload-input").onchange = (e) => {
  if (e.target.files.length) handleUpload([...e.target.files]);
  e.target.value = "";
};
window.addEventListener("hashchange", route);

// restore the saved controls first so chips/tags render with them applied
loadSettings().then(() => {
  renderSourceChips();
  renderSourceTags();
  loadPresets();  // fills #f-preset / #pack-preset and applies the saved choice
});
route();
loadDatasets();
pollServer();
setInterval(pollServer, 10000);
fetch("/api/version").then((r) => r.json())
  .then((v) => {
    $("ver").textContent = "v" + v.version;
    if (v.version === APP_VERSION) return;
    if (versionLt(APP_VERSION, v.version)) {
      // page older than the server: a plain refresh loads the new UI
      $("stale-banner-text").textContent =
        "页面版本已过期 —— 当前运行的是旧版界面，填写内容可能不会被保存";
      $("btn-stale-reload").textContent = "刷新加载新版";
    } else {
      // server older than the page: static files come from disk (always
      // fresh) but the Python process needs a restart to match
      $("stale-banner-text").textContent =
        `服务端版本（v${v.version}）落后于页面（v${APP_VERSION}），请重启服务端后刷新本页`;
      $("btn-stale-reload").textContent = "刷新页面";
    }
    $("stale-banner").classList.remove("hidden");
  });
on("btn-stale-reload", () => location.reload());

function versionLt(a, b) {
  const pa = a.split(".").map(Number), pb = b.split(".").map(Number);
  for (let i = 0; i < 3; i++) {
    const d = (pa[i] || 0) - (pb[i] || 0);
    if (d) return d < 0;
  }
  return false;
}

// persist every control change (debounced), plus a beacon on page close so
// the last keystrokes are not lost
["f-limit", "f-ratings", "f-mode", "f-trigger", "f-name", "f-preset"].forEach((id) => {
  $(id).addEventListener("input", scheduleSaveSettings);
  $(id).addEventListener("change", scheduleSaveSettings);
});
$("comfy-url").addEventListener("change", () => {
  scheduleSaveSettings();
  loadComfyStatus();
});
window.addEventListener("beforeunload", () => {
  navigator.sendBeacon("/api/settings",
    new Blob([JSON.stringify(currentSettings())], { type: "application/json" }));
});

// reconnect to a running/paused job after page refresh
fetch("/api/jobs").then((r) => r.json()).then((jobs) => {
  const active = jobs.find((j) =>
    ["queued", "running", "review"].includes(j.status));
  if (!active) return;
  currentJobName = active.name;
  connectJob(active.id);
  // a job waiting for review pulls the user to its page (unless they were
  // browsing the gallery and chose to stay there)
  if (active.status === "review" && parseHash().view !== "gallery") {
    navigate("#/review");
  }
});
