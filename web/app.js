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
const APP_VERSION = "0.9.4";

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
 * #/crop      桶裁剪工作台（处理步：逐张裁到训练桶比例）
 * #/caption   打标（处理步：本地 JoyCaption 补打 / 重跑）
 * #/upscale   等比放大（处理步：SeedVR2 / ComfyUI）
 * #/gallery   数据集画廊列表
 * #/gallery/{name}  画廊详情
 * The nav order mirrors the pipeline: 裁剪 → 打标 → 放大.
 */

const VIEWS = ["collect", "review", "crop", "caption", "upscale", "gallery"];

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
  } else if (view === "crop") {
    loadCropPage();
  } else if (view === "caption") {
    loadCaptionPage();
  } else if (view === "upscale") {
    loadUpscalePage();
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
    // the training base is picked per job at the review/crop step now, not in
    // the collect form; the auto-upscale step and the ComfyUI address are the
    // collect-time choices that do persist
    upscale: !!($("f-upscale") || {}).checked,
    comfyuiUrl: (($("ups-comfy-url") || {}).value || "").trim(),
    upscaleWorkflow: (($("ups-workflow") || {}).value || "").trim(),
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
    if (typeof s.upscale === "boolean" && $("f-upscale")) $("f-upscale").checked = s.upscale;
    if (typeof s.comfyuiUrl === "string" && $("ups-comfy-url")) $("ups-comfy-url").value = s.comfyuiUrl;
    if (typeof s.upscaleWorkflow === "string" && $("ups-workflow")) {
      $("ups-workflow").value = s.upscaleWorkflow;
    }
  } catch { /* server unreachable: defaults are fine */ }
}

/* ---------- ComfyUI (the upscale stage runs there, not here) ---------- */

async function loadComfyStatus() {
  const el = $("ups-comfy-status");
  const url = (($("ups-comfy-url") || {}).value || "").trim();
  if (!el) return false;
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
// preset currently attached to the job at the review/crop step (null = no job);
// it is chosen per job there — the collect form no longer asks for one
let jobPresetValue = null;

async function loadPresets() {
  try {
    const body = await fetch("/api/presets").then((r) => r.json());
    presets = body.presets || [];
  } catch { presets = []; }
  const options = '<option value="">不启用（仅出图 + .txt）</option>'
    + presets.map((p) => `<option value="${p.id}" title="${p.note || ""}">`
      + `${p.label}</option>`).join("");
  for (const id of ["pack-preset", "review-preset", "crop-preset"]) {
    const sel = $(id);
    if (!sel) continue;
    const current = sel.value;
    sel.innerHTML = options;
    sel.value = current && presets.some((p) => p.id === current) ? current : "";
  }
  // the upscale step starts from "use the dataset's own recorded preset"
  const upsSel = $("ups-preset");
  if (upsSel) {
    const current = upsSel.value;
    upsSel.innerHTML = '<option value="">沿用数据集记录</option>'
      + presets.map((p) => `<option value="${p.id}">${p.label}</option>`).join("");
    upsSel.value = current;
  }
  // the review/crop step shows the job's own preset, never a form default
  if (jobPresetValue !== null) {
    for (const id of ["review-preset", "crop-preset"]) if ($(id)) $(id).value = jobPresetValue;
  }
}

/* ---------- sources & per-source tags ---------- */

const SOURCES = [
  { id: "danbooru", label: "Danbooru" },
  { id: "bing", label: "Bing" },
  { id: "google", label: "Google" },
  { id: "gelbooru", label: "Gelbooru" },
  { id: "rule34xxx", label: "rule34.xxx" },
];
const SOURCE_DEFAULT_TAGS = {
  danbooru: "hatsune_miku rating:general",
  gelbooru: "hatsune_miku rating:general",
  rule34xxx: "hatsune_miku",
  bing: "hatsune miku anime",
  google: "hatsune miku",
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
  ["f-limit", "f-ratings", "f-mode", "f-trigger", "f-name", "f-upscale", "btn-start"]
    .forEach((id) => { const el = $(id); if (el) el.disabled = disabled; });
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
    upscale: !!($("f-upscale") || {}).checked,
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
  setUpscaleStep(false);   // the job's events reveal whether it opted in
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

// the pipeline's upscale step only exists on jobs that opted in — the step
// strip shrinks to the stages this job actually runs
function setUpscaleStep(visible) {
  const el = document.querySelector('.step[data-stage="upscale"]');
  if (el) el.classList.toggle("hidden", !visible);
}

function setSteps(activeStage, progress) {
  const steps = [...document.querySelectorAll(".step")]
    .filter((el) => !el.classList.contains("hidden"));
  const order = steps.map((el) => el.dataset.stage);
  const activeIdx = order.indexOf(activeStage);
  steps.forEach((el) => {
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
      setUpscaleStep(!!ev.upscale);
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
      renderReviewEmpty(await parkedHint());
      return;
    }
  }
  renderReview(data);
}

/** Nothing is waiting at the gate — say where the shelved ones went instead of
 * leaving a bare empty state. */
async function parkedHint() {
  try {
    const jobs = await fetch("/api/jobs").then((r) => r.json());
    const parked = jobs.filter((j) => j.status === "review" && j.parked);
    if (!parked.length) return undefined;
    return `有 ${parked.length} 个已暂存的采集（${parked.map((j) => j.name).join("、")}）：`
      + "在「数据集画廊」点它们的「继续审核」即可回到上次的审核现场";
  } catch (e) {
    return undefined;
  }
}

async function adoptReviewJob() {
  // landed straight on #/review (e.g. after refresh) with no job connected yet.
  // A parked job is only entered on purpose (its gallery card), never adopted.
  const jobs = await fetch("/api/jobs").then((r) => r.json());
  const waiting = jobs.find((j) => j.status === "review" && !j.parked);
  if (!waiting) return null;
  currentJobName = waiting.name;
  connectJob(waiting.id);
  const body = await fetch(`/api/jobs/${waiting.id}/review`).then((r) => r.json());
  return body.error ? null : body;
}

/** Gallery cards open their own job: with parked collections around, "the
 * newest job waiting for review" is no longer necessarily the one clicked. */
async function openJobReview(name) {
  const jobs = await fetch("/api/jobs").then((r) => r.json());
  const job = jobs.find((j) => j.name === name && j.status === "review")
    || jobs.find((j) => j.name === name);
  if (!job) { uiAlert(`「${name}」当前没有等待审核的任务`); return; }
  currentJobName = job.name;
  connectJob(job.id);
  navigate("#/review");
}

/** 审核门禁：本批要先在「裁剪」页过一遍（可逐张裁或跳过），点
 * 「✂ 裁剪完成，返回审核」之后「确认，开始打标」才解锁。服务端同样拦截
 * approve（补抓产生的新一批图会重新上锁），这里只负责把状态画出来。 */
function setCropGate(done) {
  const badge = $("review-crop-state");
  if (badge) {
    badge.textContent = done ? "裁剪已完成 ✓" : "裁剪未完成";
    badge.className = `status-badge ${done ? "done" : "review"}`;
    badge.title = done
      ? "本批已过裁剪步骤，可以「确认，开始打标」"
      : "请先在「裁剪」页过一遍本批（可逐张裁或跳过），再回来确认";
  }
  const approve = $("btn-review-approve");
  if (approve) {
    approve.disabled = !done;
    approve.title = done
      ? "本地打标：几何整理 + JoyCaption 描述"
      : "需先在「裁剪」页完成本轮裁剪（点「✂ 去裁剪」）";
  }
}

function renderReviewEmpty(note) {
  reviewRenderKey = null;
  reviewGridSig = null;
  jobPresetValue = null;
  setUpscaleStep(false);
  const badge = $("review-crop-state");
  if (badge) { badge.textContent = ""; badge.className = "status-badge review"; }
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
  // the preset lives in the review bar — it drives the bucket-crop estimates
  // and the geometry/训练包 stages — and is editable at the gate
  setJobPreset(data.preset || "");
  setUpscaleStep(!!data.upscale);
  setCropGate(!!data.crop_done);   // 打标门禁：本批裁剪完成后才解锁确认按钮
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
    const meta = reviewMeta(item);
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
        <img src="${reviewMediaUrl(item)}" loading="lazy" alt="">
        <div class="r-meta">${meta}</div>
        ${tags}
        <button class="r-zoom" title="放大查看">🔍</button>
        <button class="r-crop" title="${item.cropped ? "重新裁剪 / 恢复原图" : "裁剪到训练桶的宽高比"}">✂ 裁剪</button>
        <button class="r-reject" title="${delTitle}">✕</button>`;
      el.querySelector(".r-reject").onclick = (e) => { e.stopPropagation(); deleteReviewItem(el, item); };
      el.querySelector(".r-crop").onclick = (e) => { e.stopPropagation(); openCropModal(item); };
      el.querySelector(".r-zoom").onclick = (e) => {
        e.stopPropagation();
        $("modal-img").src = reviewMediaUrl(item);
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
  if (!(await uiConfirm(
    "确定放弃本次任务？已抓取的原图会保留在磁盘上（在画廊里可以「恢复组装」），只是不再走审核/打标流程。",
    {title: "放弃任务", ok: "放弃", danger: true}))) return;
  await fetch(`/api/jobs/${currentJobId}/cancel`, { method: "POST" });
  navigate("#/collect");
}

/** Let go of the job this panel is watching, so the collect form is free for
 * the next collection. Called by 暂存，稍后处理 and by a parked event arriving
 * from another tab. The job keeps its files and review state on disk; the
 * gallery card's 继续审核 picks it back up. */
function detachJob() {
  wsWanted = false;
  if (reconnectTimer) { clearTimeout(reconnectTimer); reconnectTimer = null; }
  reconnectTries = 0;
  if (ws) { try { ws.close(); } catch (e) { /* socket already gone */ } ws = null; }
  currentJobId = null;
  currentJobName = null;
  reviewRenderKey = null;
  reviewGridSig = null;
  setFormDisabled(false);
  setReviewBadge(0);
  hideReviewCta();
  $("run-panel").classList.add("hidden");
  $("run-empty").classList.remove("hidden");
  loadDatasets();
}

async function parkReview() {
  if (!(await uiConfirm(
    "暂存本次任务？抓取结果与审核进度都会保留，之后可在「数据集画廊」点「继续审核」回到这里接着看。",
    {title: "暂存，稍后处理", ok: "暂存"}))) return;
  const name = currentJobName;
  const res = await fetch(`/api/jobs/${currentJobId}/park`, { method: "POST" });
  const data = await res.json();
  if (data.error) { uiAlert(data.error); return; }
  detachJob();
  navigate("#/collect");
  uiAlert(`已暂存${name ? `「${name}」` : ""}：抓取结果与审核进度都保留着，`
    + "随时可在「数据集画廊」点「继续审核」回来。");
}

/* ---------- bucket crop (review) ----------
 * The 「✂ 裁剪」 button opens a draggable crop rectangle over the image. The box
 * is kept as fractions of the source image so it survives any display change;
 * with a ratio selected it stays locked to that aspect **in source pixels**, i.e.
 * to a training-bucket shape, so kohya's bucketing will not silently cut the
 * subject at training time. Saving crops the raw file in place on the server —
 * the pre-crop original stays in _original/ and 「恢复原图」 copies it back — so
 * the caption stage describes exactly the pixels that will be trained on.
 *
 * bucketFitPreview mirrors ldp/trainpack.bucket_fit for the live line; the
 * server returns its own (authoritative) numbers with every save.
 */

// ratio options as their <select> values (w/h in source pixels)
const CROP_RATIO_OPTIONS = ["1", "0.8", "1.25", "0.75", "1.3333",
  "0.6667", "1.5", "0.5625", "1.7778"];
const CROP_RATIO_LABELS = {
  "": "自由", "1": "1:1 正方形", "0.8": "4:5 竖幅", "1.25": "5:4 横幅",
  "0.75": "3:4 竖幅", "1.3333": "4:3 横幅", "0.6667": "2:3 竖幅",
  "1.5": "3:2 横幅", "0.5625": "9:16 竖长", "1.7778": "16:9 横长",
};

// one crop engine serves both surfaces: the review-page modal and the #/crop
// workbench. Only one of them is interactive at a time, so the state below is
// shared; cropHost says which DOM the engine paints into.
let cropHost = "modal";
const CROP_HOST_ELS = {
  modal: { img: "crop-img", rect: "crop-rect", aspect: "crop-aspect",
           info: "crop-info", name: "crop-name", restore: "btn-crop-restore" },
  page: { img: "crop-page-img", rect: "crop-page-rect", aspect: "crop-page-aspect",
          info: "crop-page-info", name: "crop-page-name", restore: "btn-crop-page-restore" },
};
const C = () => {
  const m = CROP_HOST_ELS[cropHost];
  return { img: $(m.img), rect: $(m.rect), aspect: $(m.aspect),
           info: $(m.info), name: $(m.name), restore: $(m.restore) };
};

function fillAspectSelects() {
  const html = Object.entries(CROP_RATIO_LABELS)
    .map(([v, label]) => `<option value="${v}">${label}</option>`).join("");
  for (const id of ["crop-aspect", "crop-page-aspect"]) {
    const sel = $(id);
    if (sel) sel.innerHTML = html;
  }
}

let cropItem = null;                          // review item being cropped
let cropBox = { x: 0, y: 0, w: 1, h: 1 };     // fractions of the source image
let cropAspect = 0;                           // w/h in source pixels; 0 = free
let cropDrag = null;                          // active move/resize session

function reviewMediaUrl(item) {
  return item.cropV ? `${item.url}?v=${item.cropV}` : item.url;
}

function reviewMeta(item) {
  return `${item.source} · ${item.width}×${item.height}`
    + (item.cropped ? " · 已裁剪" : "")
    + (item.rating ? " · " + item.rating : "");
}

function refreshReviewCard(item) {
  const el = $("review-grid").querySelector(`[data-file="${CSS.escape(item.file)}"]`);
  if (!el) return;
  const img = el.querySelector("img");
  if (img) img.src = reviewMediaUrl(item);
  const meta = el.querySelector(".r-meta");
  if (meta) meta.textContent = reviewMeta(item);
  const btn = el.querySelector(".r-crop");
  if (btn) btn.title = item.cropped ? "重新裁剪 / 恢复原图" : "裁剪到训练桶的宽高比";
}

function bucketFitPreview(w, h) {
  const presetId = jobPresetValue || "";
  const p = presets.find((q) => q.id === presetId);
  if (!p || !w || !h) return null;
  // mirrors ldp/trainpack.bucket_fit — keep the two in sync
  const scale = Math.sqrt((p.resolution * p.resolution) / (w * h));
  const snap = (v) => Math.max(p.bucket_steps, Math.round(v / p.bucket_steps) * p.bucket_steps);
  const bw = Math.min(Math.max(snap(w * scale), p.bucket_min), p.bucket_max);
  const bh = Math.min(Math.max(snap(h * scale), p.bucket_min), p.bucket_max);
  const cover = Math.max(bw / w, bh / h);
  const crop = 1 - (bw * bh) / ((w * cover) * (h * cover));
  return { w: bw, h: bh, crop: Math.max(0, crop) };
}

function renderCropInfo() {
  const { img, info } = C();
  const w = Math.round(cropBox.w * img.naturalWidth);
  const h = Math.round(cropBox.h * img.naturalHeight);
  const b = bucketFitPreview(w, h);
  info.textContent = b
    ? `裁剪后 ${w}×${h} · 进桶约 ${b.w}×${b.h}`
      + (b.crop > 0.005 ? ` · 训练时预计再裁 ${(b.crop * 100).toFixed(1)}%` : " · 进桶不再裁剪")
    : `裁剪后 ${w}×${h} · 在审核栏选「训练底座」可预估进桶`;
}

// the aspect lock applies to source pixels; convert it to fraction space
// (the displayed image keeps the source aspect, so the rectangle matches both)
function cropFracRatio() {
  const img = C().img;
  return cropAspect * img.naturalHeight / img.naturalWidth;
}

function clampBox(box) {
  const w = Math.min(Math.max(box.w, 0.02), 1);
  const h = Math.min(Math.max(box.h, 0.02), 1);
  return {
    x: Math.min(Math.max(box.x, 0), 1 - w),
    y: Math.min(Math.max(box.y, 0), 1 - h),
    w, h,
  };
}

function maxCenteredBox() {
  const r = cropFracRatio();
  let w = 1, h = 1 / r;
  if (h > 1) { h = 1; w = r; }
  return { x: (1 - w) / 2, y: (1 - h) / 2, w, h };
}

// re-fit the current box to a newly selected ratio: same center, grown to the
// largest aspect-locked box inside the old one (never jumps to full frame)
function refitToAspect() {
  if (!cropAspect) return;
  const r = cropFracRatio();
  const cx = cropBox.x + cropBox.w / 2;
  const cy = cropBox.y + cropBox.h / 2;
  let w = cropBox.w, h = w / r;
  if (h > cropBox.h) { h = cropBox.h; w = h * r; }
  cropBox = clampBox({ x: cx - w / 2, y: cy - h / 2, w, h });
}

function renderCropRect() {
  const { img, rect } = C();
  if (!img.clientWidth) return;
  rect.style.left = `${cropBox.x * img.clientWidth}px`;
  rect.style.top = `${cropBox.y * img.clientHeight}px`;
  rect.style.width = `${cropBox.w * img.clientWidth}px`;
  rect.style.height = `${cropBox.h * img.clientHeight}px`;
  renderCropInfo();
}

// load one item into whichever surface is active (modal or #/crop workbench)
function loadCropTarget(item) {
  cropItem = item;
  const { img, name, restore } = C();
  img.onload = () => {
    // default: the largest centered crop at the ratio closest to the image
    const natAR = img.naturalWidth / img.naturalHeight;
    const best = CROP_RATIO_OPTIONS
      .map((v) => ({ v, d: Math.abs(Math.log(parseFloat(v) / natAR)) }))
      .sort((a, b) => a.d - b.d)[0];
    C().aspect.value = best.v;
    cropAspect = parseFloat(best.v);
    cropBox = maxCenteredBox();
    renderCropRect();
  };
  // always reload: the pixels may have just changed under a previous crop
  img.src = `${item.url}?t=${Date.now()}`;
  name.textContent = `${item.source} · ${item.width}×${item.height}`;
  restore.classList.toggle("hidden", !item.cropped);
}

function openCropModal(item) {
  if (item.media === "video") return;
  cropHost = "modal";
  cropSource = { kind: "job" };   // the ✂ on a review card is always the job's
  loadCropTarget(item);
  $("crop-modal").classList.remove("hidden");
}

function cropPointerDown(e, mode) {
  e.preventDefault();
  const img = C().img;
  const box = { ...cropBox };
  cropDrag = {
    mode,                                    // "move" | "nw" | "ne" | "sw" | "se"
    bounds: img.getBoundingClientRect(),
    start: box,
    startPt: { x: e.clientX, y: e.clientY },
    anchor: mode === "move" ? null : {
      x: mode.includes("w") ? box.x + box.w : box.x,
      y: mode.includes("n") ? box.y + box.h : box.y,
    },
  };
  window.addEventListener("pointermove", cropPointerMove);
  window.addEventListener("pointerup", cropPointerUp);
}

function cropPointerMove(e) {
  const d = cropDrag;
  if (!d) return;
  const { bounds, start } = d;
  if (d.mode === "move") {
    const dx = (e.clientX - d.startPt.x) / bounds.width;
    const dy = (e.clientY - d.startPt.y) / bounds.height;
    cropBox = clampBox({ ...start, x: start.x + dx, y: start.y + dy });
  } else {
    const fx = (e.clientX - bounds.left) / bounds.width;
    const fy = (e.clientY - bounds.top) / bounds.height;
    const a = d.anchor;
    const leftward = d.mode.includes("w");   // the moving corner is on the left
    const upward = d.mode.includes("n");
    const maxW = leftward ? a.x : 1 - a.x;
    const maxH = upward ? a.y : 1 - a.y;
    const r = cropFracRatio();
    let w = Math.abs(fx - a.x);
    let h = Math.abs(fy - a.y);
    if (r > 0) {
      // the pointer drives the width, the locked height follows — then fit
      // whichever side runs out of room first
      h = w / r;
      if (h > maxH) { h = maxH; w = h * r; }
      if (w > maxW) { w = maxW; h = w / r; }
      w = Math.max(w, 16 / bounds.width, (16 / bounds.height) * r);
      h = w / r;
    } else {
      w = Math.max(w, 16 / bounds.width);
      h = Math.max(h, 16 / bounds.height);
    }
    cropBox = clampBox({
      x: leftward ? a.x - w : a.x,
      y: upward ? a.y - h : a.y,
      w, h,
    });
  }
  renderCropRect();
}

function cropPointerUp() {
  cropDrag = null;
  window.removeEventListener("pointermove", cropPointerMove);
  window.removeEventListener("pointerup", cropPointerUp);
}

function cropStatusLine() {
  return parseHash().view === "crop" ? $("crop-status") : $("review-status");
}

async function saveCrop(advance = false) {
  const host = cropHost;
  const btns = host === "page"
    ? [$("btn-crop-page-save"), $("btn-crop-page-save-next")]
    : [$("btn-crop-save")];
  btns.forEach((b) => { if (b) b.disabled = true; });
  try {
    const res = await fetch(cropUrl(cropItem.file), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ x: cropBox.x, y: cropBox.y, w: cropBox.w, h: cropBox.h }),
      });
    const j = await res.json();
    if (!res.ok || j.error) {
      C().info.textContent = j.error || "裁剪失败：请确认服务已启动";
      return;
    }
    cropItem.width = j.size[0];
    cropItem.height = j.size[1];
    cropItem.cropped = true;
    cropItem.src_size = j.orig_size;
    cropItem.cropV = Date.now();
    const note =
      `已裁剪 ${cropItem.file}：${j.from_size[0]}×${j.from_size[1]} → ${j.size[0]}×${j.size[1]}`
      + (j.bucket ? `（进桶约 ${j.bucket.w}×${j.bucket.h}）` : "（原图备份在 _original/）")
      + (cropSource.kind === "raw" ? " · 回画廊点「重建」后进入数据集" : "");
    if (host === "modal") {
      refreshReviewCard(cropItem);
      $("crop-modal").classList.add("hidden");
    } else {
      updateCropPageAfterSave(advance, note, j);
    }
    const status = cropStatusLine();
    if (status) status.textContent = note;
  } catch {
    C().info.textContent = "裁剪失败：请确认服务已启动";
  } finally {
    btns.forEach((b) => { if (b) b.disabled = false; });
  }
}

async function restoreCrop() {
  if (!cropItem || !cropItem.cropped) return;
  const host = cropHost;
  const btn = C().restore;
  btn.disabled = true;
  try {
    const res = await fetch(cropUrl(cropItem.file), { method: "DELETE" });
    const j = await res.json();
    if (!res.ok || j.error) {
      C().info.textContent = j.error || "恢复失败：请确认服务已启动";
      return;
    }
    cropItem.width = j.size[0];
    cropItem.height = j.size[1];
    cropItem.cropped = false;
    cropItem.cropV = Date.now();
    const note = `已恢复 ${cropItem.file} 原图（${j.size[0]}×${j.size[1]}）`;
    if (host === "modal") {
      refreshReviewCard(cropItem);
      $("crop-modal").classList.add("hidden");
    } else {
      renderCropStrip();
      loadCropItem(cropPageIndex);
    }
    const status = cropStatusLine();
    if (status) status.textContent = note;
  } catch {
    C().info.textContent = "恢复失败：请确认服务已启动";
  } finally {
    btn.disabled = false;
  }
}

// the training-base preset of the job at the review/crop step: editable there
// because the collect form no longer asks for one
async function saveJobPreset(selId) {
  if (!currentJobId) return;
  const preset = ($(selId) || {}).value || "";
  try {
    const res = await fetch(`/api/jobs/${encodeURIComponent(currentJobId)}/preset`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ preset }),
    });
    const j = await res.json();
    if (j.error) { uiAlert(j.error); return; }
    setJobPreset(preset);
    const label = preset
      ? (presets.find((p) => p.id === preset) || {}).label || preset
      : "不启用";
    const status = cropStatusLine();
    if (status) status.textContent =
      `训练底座：${label}（审核通过后按它做几何整理/生成训练包）`;
  } catch {
    uiAlert("设置失败：请确认服务已启动");
  }
}

// the shared "which preset is on the job" bookkeeping for the review/crop step
function setJobPreset(value) {
  jobPresetValue = value || "";
  for (const id of ["review-preset", "crop-preset"]) {
    const sel = $(id);
    if (sel) sel.value = jobPresetValue;
  }
}

/* ---------- #/crop workbench: the bucket-crop processing step ---------- */

let cropPageItems = [];    // image-only review items for the #/crop workbench
let cropPageIndex = 0;
// where the workbench's save/restore calls go: the live review job's batch,
// or the raw dir of a dataset that has no job any more (imported pair
// folders, long-finished datasets — #/crop/<name>).
let cropSource = { kind: "job" };

function cropUrl(file) {
  return cropSource.kind === "job"
    ? `/api/jobs/${encodeURIComponent(currentJobId)}/review/${encodeURIComponent(file)}/crop`
    : `/api/raw/${encodeURIComponent(cropSource.name)}/${encodeURIComponent(file)}/crop`;
}

async function loadCropPage() {
  // an explicit dataset in the hash (#/crop/<name>) wins over a parked job
  const wanted = parseHash().param;
  if (wanted) return loadCropDataset(wanted);
  let data = null;
  if (currentJobId) {
    const res = await fetch(`/api/jobs/${currentJobId}/review`);
    const body = await res.json();
    if (!body.error && body.status === "review") data = body;
  }
  if (!data) {
    const adopted = await adoptReviewJob();
    if (adopted && adopted.status === "review") data = adopted;
  }
  if (!data) return loadCropDataset("");
  cropSource = { kind: "job" };
  $("crop-dataset-wrap").classList.add("hidden");
  $("crop-preset").disabled = false;
  $("btn-crop-goto-review").classList.remove("hidden");
  renderCropPage(data);
}

async function loadCropDataset(name) {
  cropSource = { kind: "raw", name: "" };
  $("crop-dataset-wrap").classList.remove("hidden");
  $("btn-crop-goto-review").classList.add("hidden");
  const sel = $("crop-dataset");
  let list = [];
  try {
    list = await fetch("/api/datasets").then((r) => r.json());
  } catch { list = []; }
  // anything that still has a raw dir: imported/assembled datasets and
  // unregistered collections. A live fetch is skipped — its files are moving.
  const candidates = (Array.isArray(list) ? list : [])
    .filter((d) => !d.live && (d.orphan || d.has_raw !== false));
  sel.innerHTML = '<option value="">（选择数据集）</option>'
    + candidates.map((d) => `<option value="${d.name}">${d.name}（${d.images} 张`
        + `${d.built ? " · 已组装" : ""}）</option>`).join("");
  // a name typed into the hash may point at a raw dir the listing filters out
  if (name && ![...sel.options].some((o) => o.value === name)) {
    sel.appendChild(new Option(name, name));
  }
  if (name) sel.value = name;
  else if (!sel.value && candidates.length) sel.value = candidates[0].name;
  await onCropDatasetChange();
}

async function onCropDatasetChange() {
  const name = $("crop-dataset").value;
  if (!name) {
    cropSource = { kind: "raw", name: "" };
    renderCropEmpty("没有等待人工审核的任务 —— 选一个数据集（含导入的）就能在这里裁到训练桶比例；"
      + "裁完回画廊点「重建」新像素才会进数据集");
    return;
  }
  cropSource = { kind: "raw", name };
  let data = null;
  try {
    const body = await fetch(`/api/raw/${encodeURIComponent(name)}`).then((r) => r.json());
    if (!body.error) data = body;
  } catch { data = null; }
  if (!data) {
    renderCropEmpty(`读不到「${name}」的原图目录`);
    return;
  }
  renderCropPage({ ...data, job_id: null, round: 0, crop_done: false });
}

function renderCropEmpty(note, allowFinish = false) {
  cropPageItems = [];
  setJobPreset("");
  $("crop-preset").disabled = cropSource.kind === "raw";
  $("crop-empty").classList.remove("hidden");
  $("crop-body").classList.add("hidden");
  // no job at all: nothing to finish. A job whose batch has no cuitable image
  // (all videos, say) still keeps the finish button: the gate must stay passable.
  $("crop-actions").classList.toggle("hidden", !allowFinish);
  $("btn-crop-prev").classList.toggle("hidden", allowFinish);
  $("btn-crop-skip").classList.toggle("hidden", allowFinish);
  $("crop-sub").textContent = "";
  $("crop-count").textContent = "";
  $("crop-status").textContent = note || "";
}

function renderCropPage(data) {
  const rawMode = cropSource.kind === "raw";
  setJobPreset(data.preset || "");
  // a dataset keeps its recorded preset until the pack step — the workbench
  // only reads it for the bucket estimate, so the select is read-only here
  $("crop-preset").disabled = rawMode;
  $("crop-actions").classList.remove("hidden");
  $("crop-empty").classList.add("hidden");
  $("crop-body").classList.remove("hidden");
  $("crop-sub").textContent = rawMode
    ? `数据集 ${cropSource.name} · 裁完回画廊点「重建」新像素才会进数据集（原图备份在 _original/）`
    : `任务 ${data.job_id} · 第 ${data.round + 1} 轮`
      + (data.crop_done ? " · 本轮裁剪已完成 ✓" : " · 完成后点「✂ 裁剪完成，返回审核」解锁打标");
  const items = data.items.filter((i) => i.media === "image");
  // stay on the image the user was working on when the listing refreshes
  const keep = cropPageItems[cropPageIndex] && cropPageItems[cropPageIndex].file;
  cropPageItems = items;
  if (!items.length) {
    renderCropEmpty("本批没有可裁剪的图片（视频请先到人工审核页「✂ 截帧」）；"
      + "确认本批无需裁剪就点「✂ 裁剪完成，返回审核」", true);
    return;
  }
  $("btn-crop-prev").classList.remove("hidden");
  $("btn-crop-skip").classList.remove("hidden");
  let idx = keep ? items.findIndex((i) => i.file === keep) : cropPageIndex;
  if (idx < 0) idx = 0;
  renderCropStrip();
  loadCropItem(Math.min(idx, items.length - 1));
}

function renderCropStrip() {
  const strip = $("crop-strip");
  if (!strip) return;
  strip.innerHTML = "";
  cropPageItems.forEach((item, i) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = `strip-item${i === cropPageIndex ? " on" : ""}${item.cropped ? " done" : ""}`;
    b.title = item.file + (item.cropped ? "（已裁剪）" : "");
    b.innerHTML = `<img src="${reviewMediaUrl(item)}" loading="lazy" alt="">`
      + (item.cropped ? '<span class="strip-check">✓</span>' : "");
    b.onclick = () => loadCropItem(i);
    strip.appendChild(b);
  });
  const done = cropPageItems.filter((i) => i.cropped).length;
  const count = $("crop-count");
  if (count) count.textContent = `${cropPageIndex + 1} / ${cropPageItems.length} · 已裁剪 ${done}`;
}

function updateCropPageAfterSave(advance, note, j) {
  renderCropStrip();
  if (advance) {
    if (cropPageIndex < cropPageItems.length - 1) loadCropItem(cropPageIndex + 1);
  } else {
    loadCropItem(cropPageIndex);   // re-show the same image (pixels changed)
  }
}

function loadCropItem(i) {
  if (!cropPageItems.length) return;
  cropPageIndex = Math.max(0, Math.min(i, cropPageItems.length - 1));
  const item = cropPageItems[cropPageIndex];
  cropHost = "page";
  loadCropTarget(item);
  renderCropStrip();
  const status = $("crop-status");
  if (status) status.textContent = item.cropped
    ? `${item.file} 已裁剪（可重新裁剪或恢复原图）`
    : `${item.file} 待裁剪`;
}

/* ---------- #/upscale: the SeedVR2 / ComfyUI processing step ---------- */

async function loadUpscalePage() {
  await loadComfyStatus();
  let list = [];
  try {
    list = await fetch("/api/datasets").then((r) => r.json());
  } catch { list = []; }
  const sel = $("ups-dataset");
  const current = sel.value;
  sel.innerHTML = '<option value="">（选择数据集）</option>'
    + list.filter((d) => d.built && d.has_raw)
         .map((d) => `<option value="${d.name}">${d.name}（${d.images} 张）</option>`).join("");
  if ([...sel.options].some((o) => o.value === current)) sel.value = current;
  onUpsDatasetChange();
}

async function onUpsDatasetChange() {
  const name = $("ups-dataset").value;
  const note = $("ups-note");
  if (!name) {
    note.textContent = "选择数据集后按「开始等比放大」；只有短边低于训练分辨率的图会送进 ComfyUI。";
    return;
  }
  let detail = {};
  try {
    detail = await fetch(`/api/datasets/${encodeURIComponent(name)}`).then((r) => r.json());
  } catch {}
  const recorded = (detail.cfg && detail.cfg.preset) || detail.preset || "";
  const label = recorded
    ? (presets.find((p) => p.id === recorded) || {}).label || recorded
    : "未记录（请在上面选择）";
  note.textContent = `数据集「${name}」记录的训练底座：${label}；放大产物落 _hr/，完成后需「重建」才会进入数据集。`;
  const attached = await attachStageJob(name, "upscale", $("ups-log"), $("ups-status"));
  if (!attached) await describeUpscaleOutput(name, $("ups-log"));
}

async function startUpscale() {
  const name = $("ups-dataset").value;
  if (!name) { uiAlert("请先选择数据集"); return; }
  const btn = $("btn-ups-start");
  btn.disabled = true;
  try {
    const res = await fetch(`/api/datasets/${encodeURIComponent(name)}/stages/upscale`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        preset: $("ups-preset").value || "",
        base_url: (($("ups-comfy-url") || {}).value || "").trim(),
        workflow: (($("ups-workflow") || {}).value || "").trim(),
      }),
    });
    const j = await res.json();
    if (!res.ok || j.error) { uiAlert(j.error || "启动失败"); return; }
    if (!j.job_id) {
      $("ups-status").textContent = "";
      stageLog(j.message || "没有需要放大的图", $("ups-log"));
      return;
    }
    stageLog(`开始：${name} → 目标短边 ${j.target_short_edge ?? "?"}px，`
      + `需处理 ${j.needed ?? "?"}/${j.total ?? "?"} 张`
      + (j.workflow && j.workflow !== "builtin" ? `，工作流 ${j.workflow}` : ""), $("ups-log"));
    pollStageJob(j.job_id, $("ups-log"), $("ups-status"));
  } catch {
    uiAlert("启动失败：请确认服务已启动");
  } finally {
    btn.disabled = false;
  }
}

/* ---------- stage runners shared by #/caption and #/upscale ---------- */

// one event journal + status poller at a time: the timer lives here so a page
// switch never leaves two pollers fighting over the same job
let stageJobTimer = null;

function stageLog(line, el) {
  if (!el) return;
  if (el.textContent.trim() === "等待开始…") el.textContent = "";
  el.textContent += (el.textContent ? "\n" : "") + line;
  el.scrollTop = el.scrollHeight;
}

function describeStageEvent(ev) {
  if (ev.message) return ev.message;
  switch (ev.type) {
    case "caption_start":
      return `打标开始：${ev.total} 张`
        + (ev.already_done ? `（已打标 ${ev.already_done} 张跳过）` : "")
        + ` · ${(ev.model || "").split("/").pop()} · ${ev.mode}`;
    case "caption_image":
      return `[${ev.done}/${ev.total}] ${ev.file}`;
    case "caption_done":
      return `打标完成：成功 ${ev.ok}，失败 ${ev.failed}`;
    case "upscale_start":
      return `排队 ${ev.total} 张…`;
    case "upscale_image":
      return `[${ev.done}/${ev.total}] ${ev.file}`;
    default:
      return null;
  }
}

function pollStageJob(jobId, logEl, statusEl) {
  if (stageJobTimer) clearInterval(stageJobTimer);
  let next = 0;
  const tick = async () => {
    let s;
    try {
      s = await fetch(`/api/jobs/${jobId}?since=${next}`).then((r) => r.json());
    } catch { return; }
    if (s.error) { clearInterval(stageJobTimer); stageJobTimer = null; return; }
    next = s.next;
    (s.events || []).forEach((ev) => {
      const line = describeStageEvent(ev);
      if (line) stageLog(line, logEl);
    });
    const labels = { running: "进行中", queued: "排队中", done: "完成",
                     error: "出错", canceled: "已取消" };
    if (statusEl) statusEl.textContent = s.status === "error"
      ? `出错：${s.error || ""}` : (labels[s.status] || s.status);
    if (["done", "error", "canceled"].includes(s.status)) {
      clearInterval(stageJobTimer);
      stageJobTimer = null;
    }
  };
  tick();
  stageJobTimer = setInterval(tick, 1500);
}

// A stage page must be able to pick up a job it did not start itself: another
// tab, the HTTP API, or an agent can queue one, and a reload must not leave
// the log stuck at 「等待开始…」. Attaches to the live job when there is one,
// otherwise shows the newest finished run so the last result is still readable.
async function attachStageJob(name, kind, logEl, statusEl) {
  let jobs = [];
  try {
    jobs = await fetch("/api/jobs").then((r) => r.json());
  } catch { return false; }
  const mine = jobs.filter((j) => j.kind === kind && j.name === name);
  const live = mine.find((j) => ["queued", "running"].includes(j.status));
  const job = live || mine[0];
  if (!job) return false;
  const when = new Date(job.created * 1000)
    .toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  stageLog(live
    ? `接上进行中的任务 ${job.id}（${when} 开始）`
    : `最近一次任务 ${job.id} · ${job.status}（${when} 开始），下面是它的日志；`
      + "再按「开始」会另起一个新任务", logEl);
  pollStageJob(job.id, logEl, statusEl);
  return true;
}

// The job registry only lives in memory; _hr/ survives restarts. When there is
// no job to attach to, summarise what the last run left on disk so the page
// never sits on a bare 「等待开始…」 after a reload.
async function describeUpscaleOutput(name, logEl) {
  let s;
  try {
    s = await fetch(`/api/datasets/${encodeURIComponent(name)}/stages/upscale`)
      .then((r) => r.json());
  } catch { return; }
  if (s.error || !s.hr_files) return;
  const finished = s.finished
    ? new Date(s.finished * 1000).toLocaleString([], { month: "numeric", day: "numeric",
        hour: "2-digit", minute: "2-digit" })
    : "（清单里没有完成时间）";
  const sum = s.summary || {};
  stageLog(`最近一次放大：${s.preset_label} · 完成 ${finished}`, logEl);
  stageLog(`新生成 ${sum.upscaled ?? "?"} · 复用 ${sum.skipped ?? 0} · 失败 ${sum.failed ?? 0}`
    + (s.workflow ? ` · 工作流 ${s.workflow}` : " · 内置 SeedVR2 图"), logEl);
  stageLog(`_hr/ 现有 ${s.hr_files} 张（该档需要放大 ${s.needed}/${s.total} 张`
    + (s.pending ? `，还差 ${s.pending} 张` : "，已齐") + "）；"
    + "产物在 data/raw/" + name + "/_hr/，按「重建」后才会进入数据集", logEl);
  (s.failures || []).slice(0, 10).forEach((f) => stageLog(`  ✕ ${f.file} ${f.error}`, logEl));
}

// 「✂ 裁剪完成，返回审核」: mark this round's crop step done, then go confirm.
// The mark is what unlocks 「确认，开始打标」 (the server enforces it too); a new
// batch from 补抓替换 clears it, asking for another pass.
async function finishCropping() {
  if (currentJobId) {
    try {
      const res = await fetch(`/api/jobs/${encodeURIComponent(currentJobId)}/crop-done`,
        { method: "POST" });
      const j = await res.json();
      if (j.error) {
        const s = $("crop-status");
        if (s) s.textContent = j.error;
      }
    } catch { /* 服务端在 approve 时还会再拦一次 */ }
  }
  navigate("#/review");
}

/* ---------- #/caption: the local captioning processing step ---------- */

async function loadCaptionPage() {
  let list = [];
  try {
    list = await fetch("/api/datasets").then((r) => r.json());
  } catch { list = []; }
  const sel = $("cap-dataset");
  const current = sel.value;
  sel.innerHTML = '<option value="">（选择数据集）</option>'
    + list.filter((d) => d.built)
         .map((d) => `<option value="${d.name}">${d.name}（已打标 ${d.captioned}/${d.images}）</option>`)
         .join("");
  if ([...sel.options].some((o) => o.value === current)) sel.value = current;
  onCapDatasetChange();
}

async function onCapDatasetChange() {
  const name = $("cap-dataset").value;
  const note = $("cap-note");
  if (!name) {
    note.textContent = "选择数据集后按「开始打标」；默认只补未打标的图，勾「全部重跑」才会覆盖已有描述。";
    return;
  }
  let detail = {};
  try {
    detail = await fetch(`/api/datasets/${encodeURIComponent(name)}`).then((r) => r.json());
  } catch {}
  const items = detail.items || [];
  const done = items.filter((i) => i.captioned).length;
  const mode = (detail.cfg && detail.cfg.mode) || "long";
  const modeSel = $("cap-mode");
  if (modeSel) modeSel.value = mode;
  note.textContent = `数据集「${name}」已打标 ${done}/${items.length}（记录模式：${mode}）；`
    + "描述由本地 JoyCaption 生成，未打标的图会补打，已打标的不重跑（除非勾「全部重跑」）。";
  await attachStageJob(name, "caption", $("cap-log"), $("cap-status"));
}

async function startCaption() {
  const name = $("cap-dataset").value;
  if (!name) { uiAlert("请先选择数据集"); return; }
  const btn = $("btn-cap-start");
  btn.disabled = true;
  try {
    const res = await fetch(`/api/datasets/${encodeURIComponent(name)}/stages/caption`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode: $("cap-mode").value, force: $("cap-force").checked }),
    });
    const j = await res.json();
    if (!res.ok || j.error) { uiAlert(j.error || "启动失败"); return; }
    stageLog(`开始打标：${name}（模式 ${j.mode}${j.force ? "，覆盖全部" : "，仅补未打标"}）`,
             $("cap-log"));
    pollStageJob(j.job_id, $("cap-log"), $("cap-status"));
  } catch {
    uiAlert("启动失败：请确认服务已启动");
  } finally {
    btn.disabled = false;
  }
}

/* ---------- dataset gallery (its own page) ---------- */

let currentDataset = null;
let currentTrigger = "";   // the dataset's stored trigger, pre-fills the export dialog
let currentItems = [];
let currentRawView = false;
let currentHasRaw = false;  // does this dataset still have its raw fetch dir?
let editorFile = null;
let galleryPoll = null;

const STAGE_LABEL = { fetch: "抓取中", caption: "打标中", build: "组装中" };

function liveLabel(d) {
  if (d.stage_status === "review") {
    if (d.parked) return "已暂存 · 待审核";
    return d.dormant ? "待人工审核（中断恢复）" : "待人工审核";
  }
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
             ? `<button class="btn-ghost d-review">${d.parked ? "继续审核" : "前往审核"}</button>` : ""}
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
    if (reviewBtn) reviewBtn.onclick = (e) => { e.stopPropagation(); openJobReview(d.name); };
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
  currentTrigger = data.trigger || "";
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
  // 训练包（几何整理 + TOML + 自检 + 导出）只对已组装的数据集出现
  $("btn-normalize").classList.toggle("hidden", currentRawView);
  $("btn-pack").classList.toggle("hidden", currentRawView);
  $("btn-export").classList.toggle("hidden", currentRawView);
  $("pack-preset").classList.toggle("hidden", currentRawView);
  $("btn-goto-crop").classList.toggle("hidden", !currentHasRaw);
  $("btn-goto-upscale").classList.toggle("hidden", currentRawView);
  $("pack-report").classList.add("hidden");
  // remember the dataset's own preset if it recorded one
  const dsPreset = (data.cfg && data.cfg.preset) || "";
  if (dsPreset && presets.some((p) => p.id === dsPreset)) $("pack-preset").value = dsPreset;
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
on("btn-review-park", parkReview);
on("btn-review-cancel", cancelReview);
on("modal-close", () => $("modal").classList.add("hidden"));
on("modal", (e) => { if (e.target === $("modal")) $("modal").classList.add("hidden"); });
on("btn-capture-frame", captureCurrentFrame);
on("btn-frames-done", submitFrames);
on("btn-frames-even", extractEvenFrames);
on("btn-frames-cancel", closeFrameModal);
on("frame-modal", (e) => { if (e.target === $("frame-modal")) closeFrameModal(); });
on("btn-crop-save", () => saveCrop(false));
on("btn-crop-restore", restoreCrop);
on("btn-crop-close", () => $("crop-modal").classList.add("hidden"));
on("crop-modal", (e) => { if (e.target === $("crop-modal")) $("crop-modal").classList.add("hidden"); });

// #/crop workbench buttons
on("btn-crop-prev", () => loadCropItem(cropPageIndex - 1));
on("btn-crop-next", () => loadCropItem(cropPageIndex + 1));
on("btn-crop-skip", () => loadCropItem(cropPageIndex + 1));
on("btn-crop-goto-review", finishCropping);
on("btn-review-goto-crop", () => navigate("#/crop"));
on("btn-crop-page-save", () => saveCrop(false));
on("btn-crop-page-save-next", () => saveCrop(true));
on("btn-crop-page-restore", restoreCrop);
setHandler("crop-dataset", "change", onCropDatasetChange);

// #/caption page buttons & selects
on("btn-cap-start", startCaption);
setHandler("cap-dataset", "change", onCapDatasetChange);

// #/upscale page buttons & selects
on("btn-ups-check", loadComfyStatus);
on("btn-ups-start", startUpscale);
setHandler("ups-dataset", "change", onUpsDatasetChange);
setHandler("ups-preset", "change", () => {});
setHandler("ups-comfy-url", "change", () => {
  scheduleSaveSettings();
  loadComfyStatus();
});
setHandler("ups-workflow", "change", scheduleSaveSettings);

// selects and crop rectangles use their own events
if ($("review-preset")) $("review-preset").addEventListener("change", () => saveJobPreset("review-preset"));
if ($("crop-preset")) $("crop-preset").addEventListener("change", () => saveJobPreset("crop-preset"));

[["crop-aspect", "modal"], ["crop-page-aspect", "page"]].forEach(([id, host]) => {
  const sel = $(id);
  if (!sel) return;
  sel.addEventListener("change", () => {
    cropHost = host;
    cropAspect = parseFloat(sel.value) || 0;
    refitToAspect();
    renderCropRect();
  });
});

[["crop-rect", "modal"], ["crop-page-rect", "page"]].forEach(([id, host]) => {
  const rect = $(id);
  if (!rect) return;
  rect.addEventListener("pointerdown", (e) => {
    if (e.target.classList.contains("crop-handle")) return;
    cropHost = host;
    cropPointerDown(e, "move");
  });
  rect.querySelectorAll(".crop-handle").forEach((h) =>
    h.addEventListener("pointerdown", (e) => {
      e.stopPropagation();
      cropHost = host;
      cropPointerDown(e, h.dataset.handle);
    }));
});

window.addEventListener("resize", () => {
  if (cropHost === "modal" && $("crop-modal") && !$("crop-modal").classList.contains("hidden")) {
    renderCropRect();
  } else if (parseHash().view === "crop") {
    renderCropRect();
  }
});

window.addEventListener("keydown", (e) => {
  if (parseHash().view !== "crop" || cropDrag) return;
  const tag = (e.target.tagName || "").toLowerCase();
  if (tag === "input" || tag === "textarea" || tag === "select") return;
  if ($("crop-modal") && !$("crop-modal").classList.contains("hidden")) return;
  if (e.key === "ArrowLeft") {
    loadCropItem(cropPageIndex - 1);
    e.preventDefault();
  } else if (e.key === "ArrowRight") {
    loadCropItem(cropPageIndex + 1);
    e.preventDefault();
  }
});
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

// download the assembled jpg + txt pairs as one zip (kohya-ready); the dialog
// can put a trigger word at the head of every caption — a caption that already
// leads with it is moved over, never doubled (server-side, see export_dataset)
on("btn-export", async () => {
  if (!currentDataset) return;
  const trigger = await uiPrompt(
    "要在每行 caption 前加触发词吗？会写成「触发词, 描述」；留空＝按现状导出，行首已有该词不会重复。",
    {title: `导出「${currentDataset}」`, ok: "下载 .zip",
     value: currentTrigger, placeholder: "如 miku，可留空"});
  if (trigger === null) return;
  const q = trigger.trim() ? `?trigger=${encodeURIComponent(trigger.trim())}` : "";
  const a = document.createElement("a");
  a.href = `/api/datasets/${encodeURIComponent(currentDataset)}/export${q}`;
  a.download = "";
  document.body.appendChild(a);
  a.click();
  a.remove();
});

// upscale stage button in gallery toolbar: jump to #/upscale with current dataset preselected
on("btn-goto-upscale", () => {
  const sel = $("ups-dataset");
  if (sel && currentDataset) sel.value = currentDataset;
  navigate("#/upscale");
});

// crop stage button in gallery toolbar: the #/crop workbench on a dataset
// that finished review long ago (or was imported as a pair folder)
on("btn-goto-crop", () => {
  if (currentDataset) navigate(`#/crop/${encodeURIComponent(currentDataset)}`);
});

/* ---------- import a kohya pair folder (01.jpg + 01.txt) ---------- */

let importPick = null;   // {kind: "folder"|"zip", files: File[], label} of the last pick

// dataset names on disk are [\w-] + CJK; a picked folder may hold anything,
// so the *suggested* name is repaired (the user can still type another one)
function sanitizeDatasetName(raw) {
  return (raw || "").replace(/[^\w\u4e00-\u9fff-]+/g, "_").replace(/^_+|_+$/g, "");
}

function openImportDialog() {
  importPick = null;
  $("import-name").value = "";
  $("import-trigger").value = "";
  $("import-picked").textContent = "尚未选择 —— 文件夹或 .zip 都可以，图片与同名 txt 会自动配对";
  $("import-status").textContent = "";
  $("import-folder-input").value = "";
  $("import-zip-input").value = "";
  $("import-modal").classList.remove("hidden");
}

function closeImportDialog() {
  $("import-modal").classList.add("hidden");
}

function onImportPickFolder(e) {
  const all = [...e.target.files];
  const files = all.filter((f) => /\.(jpe?g|png|webp|txt)$/i.test(f.name));
  if (!files.length) {
    importPick = null;
    $("import-picked").textContent = "这个文件夹里没有 jpg / jpeg / png / webp 或 .txt";
    return;
  }
  const first = (all[0] && (all[0].webkitRelativePath || all[0].name)) || "";
  const root = first.split("/")[0] || "";
  const images = files.filter((f) => !/\.txt$/i.test(f.name)).length;
  importPick = { kind: "folder", files, label: root || files.length + " 个文件" };
  $("import-picked").textContent =
    `已选择文件夹 ${root || "（无名字）"}：${images} 张图片 + ${files.length - images} 个 txt`;
  if (!$("import-name").value.trim()) $("import-name").value = sanitizeDatasetName(root);
}

function onImportPickZip(e) {
  const f = e.target.files[0];
  if (!f) return;
  importPick = { kind: "zip", files: [f], label: f.name };
  $("import-picked").textContent =
    `已选择压缩包 ${f.name}（${(f.size / 1048576).toFixed(1)} MB）`;
  if (!$("import-name").value.trim()) {
    $("import-name").value = sanitizeDatasetName(f.name.replace(/\.zip$/i, ""));
  }
}

async function submitImportDataset() {
  if (!importPick) {
    $("import-status").textContent = "请先选择文件夹或 .zip 压缩包";
    return;
  }
  const form = new FormData();
  for (const f of importPick.files) {
    // the relative path is what tells the server the picked folder's name
    form.append("files", f, importPick.kind === "folder"
      ? (f.webkitRelativePath || f.name) : f.name);
  }
  form.append("name", $("import-name").value.trim());
  form.append("trigger", $("import-trigger").value.trim());
  const btn = $("btn-import-ok");
  btn.disabled = true;
  btn.textContent = "导入中…";
  $("import-status").textContent = `正在上传并组装…（${importPick.files.length} 个文件）`;
  try {
    const r = await fetch("/api/datasets/import/upload", { method: "POST", body: form });
    const j = await r.json();
    if (!r.ok || j.error) {
      $("import-status").textContent = j.error || "导入失败：请确认服务已启动";
      return;
    }
    closeImportDialog();
    navigate("#/gallery");   // back to the list, which reloads on route()
    const lines = [`已导入「${j.name}」：${j.imported} 张（已打标 ${j.captioned}）。`];
    const skipped = Object.entries(j.skipped || {})
      .map(([reason, n]) => `${reason} ${n}`).join("、");
    if (skipped) lines.push(`跳过：${skipped}。`);
    if ((j.near_duplicates || []).length) {
      lines.push(`近重复 ${j.near_duplicates.length} 张已保留（只提示、不丢图）：`
        + j.near_duplicates.map((n) => n.file).join("、") + "。");
    }
    await uiAlert(lines.join("\n"), { title: "导入完成" });
  } catch {
    $("import-status").textContent = "导入失败：请确认服务已启动";
  } finally {
    btn.disabled = false;
    btn.textContent = "导入";
  }
}

on("btn-import-dataset", openImportDialog);
on("btn-import-cancel", closeImportDialog);
on("btn-import-ok", submitImportDataset);
on("btn-pick-folder", () => $("import-folder-input").click());
on("btn-pick-zip", () => $("import-zip-input").click());
on("import-modal", (e) => { if (e.target === $("import-modal")) closeImportDialog(); });
setHandler("import-folder-input", "change", onImportPickFolder);
setHandler("import-zip-input", "change", onImportPickZip);
["import-name", "import-trigger"].forEach((id) =>
  setHandler(id, "keydown", (e) => { if (e.key === "Enter") submitImportDataset(); }));

$("upload-input").onchange = (e) => {
  if (e.target.files.length) handleUpload([...e.target.files]);
  e.target.value = "";
};
window.addEventListener("hashchange", route);

// restore the saved controls first so chips/tags render with them applied
loadSettings().then(() => {
  renderSourceChips();
  renderSourceTags();
  fillAspectSelects();
  loadPresets();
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
["f-limit", "f-ratings", "f-mode", "f-trigger", "f-name", "f-upscale"].forEach((id) => {
  const el = $(id);
  if (!el) return;
  el.addEventListener("input", scheduleSaveSettings);
  el.addEventListener("change", scheduleSaveSettings);
});
if ($("ups-comfy-url")) {
  $("ups-comfy-url").addEventListener("change", () => {
    scheduleSaveSettings();
  });
}
if ($("ups-workflow")) {
  $("ups-workflow").addEventListener("input", scheduleSaveSettings);
  $("ups-workflow").addEventListener("change", scheduleSaveSettings);
}
window.addEventListener("beforeunload", () => {
  navigator.sendBeacon("/api/settings",
    new Blob([JSON.stringify(currentSettings())], { type: "application/json" }));
});

// reconnect to a running/paused job after page refresh. Parked jobs are
// skipped on purpose: the user shelved them to do something else first, so
// they must not pull the page to the review gate again (the gallery card's
// 继续审核 is the way back in).
fetch("/api/jobs").then((r) => r.json()).then((jobs) => {
  const active = jobs.find((j) =>
    ["queued", "running", "review"].includes(j.status) && !j.parked);
  if (!active) return;
  currentJobName = active.name;
  connectJob(active.id);
  // a job waiting for review pulls the user to its page (unless they were
  // browsing the gallery, or opened a specific dataset's crop page — both are
  // deliberate places to be, not ways to miss the review gate)
  const here = parseHash();
  if (active.status === "review" && here.view !== "gallery"
      && !(here.view === "crop" && here.param)) {
    navigate("#/review");
  }
});
