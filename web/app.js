/* LoRA Dataset Studio frontend */

const $ = (id) => document.getElementById(id);

let ws = null;
let currentJobId = null;
let rejectedFiles = new Set();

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
    input.oninput = () => { sourceTags[s.id] = input.value; };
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
  ["f-limit", "f-ratings", "f-mode", "f-trigger", "f-name", "btn-start"]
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
  };
  if (!payload.sources.length) { alert("请至少选择一个数据源"); return; }
  const empty = payload.sources.find((s) => !s.tags);
  if (empty) { alert(`请为 ${empty.name} 填写标签/关键词`); return; }

  const res = await fetch("/api/jobs", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await res.json();
  if (data.error) { alert(data.error); return; }
  connectJob(data.id);
}

function showRunPanel() {
  $("run-empty").classList.add("hidden");
  $("run-panel").classList.remove("hidden");
  $("log").innerHTML = "";
  $("review-panel").classList.add("hidden");
  $("review-grid").innerHTML = "";
  rejectedFiles = new Set();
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

function connectJob(jobId) {
  if (ws) ws.close();
  currentJobId = jobId;
  showRunPanel();
  setFormDisabled(true);

  const proto = location.protocol === "https:" ? "wss" : "ws";
  ws = new WebSocket(`${proto}://${location.host}/ws/jobs/${jobId}`);
  ws.onmessage = (e) => handleEvent(JSON.parse(e.data));
  ws.onclose = () => setFormDisabled(false);
}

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
    case "fetch_done":
      addLog(`该源抓取完成：新增 ${ev.kept}，过滤 ${ev.skipped}`, "l-info"); break;
    case "fetch_source_start":
      setSteps("fetch", ev.progress);
      addLog(`切换数据源 ${ev.source}：分配 ${ev.share} 张（剩余目标 ${ev.remaining}）`); break;
    case "fetch_all_done":
      addLog(`多源抓取完成：共 ${ev.total} 张（目标 ${ev.target}）`, "l-info"); break;
    case "review_needed":
      setSteps("review");
      setStatus("review", "待人工审核");
      addLog(ev.message, "l-done");
      loadReview();
      break;
    case "review_done":
      $("review-panel").classList.add("hidden");
      setStatus("running", "运行中");
      addLog(ev.message); break;
    case "canceled":
      setStatus("error", "已取消");
      addLog(ev.message, "l-err");
      setFormDisabled(false);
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
    case "build_start":
      setSteps("build", ev.progress); addLog("组装 kohya 格式数据集…"); break;
    case "done":
      setSteps("build", 1);
      $("progress-bar").style.width = "100%";
      $("run-percent").textContent = "100%";
      setStatus("done", "完成");
      addLog(ev.message, "l-done");
      setFormDisabled(false);
      loadDatasets();
      pollServer();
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

/* ---------- human review ---------- */

async function loadReview() {
  const res = await fetch(`/api/jobs/${currentJobId}/review`);
  const data = await res.json();
  const grid = $("review-grid");
  grid.innerHTML = "";
  rejectedFiles = new Set();
  data.items.forEach((item) => {
    const el = document.createElement("div");
    el.className = "r-item";
    el.innerHTML = `
      <img src="${item.url}" loading="lazy" alt="">
      <div class="r-meta">${item.source} · ${item.width}×${item.height}${item.rating ? " · " + item.rating : ""}</div>
      <div class="r-tags" title="${item.tags.join(", ")}">${item.tags.slice(0, 4).join(", ")}</div>
      <button class="r-zoom" title="放大查看">🔍</button>
      <div class="r-mask"><span>✕</span></div>`;
    el.onclick = () => {
      el.classList.toggle("rejected");
      rejectedFiles.has(item.file)
        ? rejectedFiles.delete(item.file)
        : rejectedFiles.add(item.file);
      updateReviewCount(data.items.length);
    };
    el.querySelector(".r-zoom").onclick = (e) => {
      e.stopPropagation();
      $("modal-img").src = item.url;
      $("modal-name").textContent = `${item.source} · ${item.width}×${item.height}`;
      $("modal-caption").textContent = item.tags.join(", ");
      $("modal").classList.remove("hidden");
    };
    grid.appendChild(el);
  });
  updateReviewCount(data.items.length);
  $("review-panel").classList.remove("hidden");
  $("review-panel").scrollIntoView({ behavior: "smooth", block: "nearest" });
}

function updateReviewCount(total) {
  $("review-count").textContent =
    `共 ${total} 张 · 采用 ${total - rejectedFiles.size} · 排除 ${rejectedFiles.size}`;
}

async function submitReview() {
  const res = await fetch(`/api/jobs/${currentJobId}/review`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ rejected: [...rejectedFiles] }),
  });
  const data = await res.json();
  if (data.error) { alert(data.error); return; }
  $("review-panel").classList.add("hidden");
}

async function cancelReview() {
  if (!confirm("确定放弃本次任务？已抓取的图片将被丢弃。")) return;
  await fetch(`/api/jobs/${currentJobId}/cancel`, { method: "POST" });
  $("review-panel").classList.add("hidden");
}

/* ---------- dataset gallery CRUD ---------- */

let currentDataset = null;
let currentItems = [];
let editorFile = null;

async function loadDatasets() {
  const res = await fetch("/api/datasets");
  const datasets = await res.json();
  const box = $("datasets");
  box.innerHTML = "";
  $("gallery").classList.add("hidden");
  box.classList.remove("hidden");
  if (!datasets.length) {
    box.innerHTML = `<div class="empty" style="grid-column:1/-1"><div class="empty-icon">◈</div>
      还没有数据集 —— 跑完第一个任务后会出现在这里</div>`;
    return;
  }
  datasets.forEach((d) => {
    const el = document.createElement("div");
    el.className = "dataset-card";
    el.innerHTML = `
      <div class="d-cover">${d.cover ? `<img src="${d.cover}" loading="lazy" alt="">` : ""}</div>
      <div class="d-body">
        <div class="d-name">${d.name}</div>
        <div class="d-meta">${d.images} 张 · 已打标 ${d.captioned} · 触发词 ${d.trigger || "—"}</div>
        <div class="d-actions">
          <button class="btn-ghost d-open">打开</button>
          <button class="btn-ghost d-rebuild">重建</button>
          <button class="btn-ghost danger d-del">删除</button>
        </div>
      </div>`;
    el.querySelector(".d-open").onclick = (e) => { e.stopPropagation(); openGallery(d.name); };
    el.querySelector(".d-rebuild").onclick = async (e) => {
      e.stopPropagation();
      if (!confirm(`从原始采集目录重建「${d.name}」？\n数据集将按记录的触发词重新生成，手动上传/修改会丢失。`)) return;
      const r = await fetch(`/api/datasets/${encodeURIComponent(d.name)}/rebuild`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: "{}",
      });
      const j = await r.json();
      if (j.error) { alert(j.error); return; }
      loadDatasets();
    };
    el.querySelector(".d-del").onclick = async (e) => {
      e.stopPropagation();
      if (!confirm(`确定删除数据集「${d.name}」？此操作不可恢复。`)) return;
      await fetch(`/api/datasets/${encodeURIComponent(d.name)}`, { method: "DELETE" });
      loadDatasets();
    };
    el.onclick = () => openGallery(d.name);
    box.appendChild(el);
  });
}

async function openGallery(name) {
  const res = await fetch(`/api/datasets/${encodeURIComponent(name)}`);
  const data = await res.json();
  if (data.error) { alert(data.error); return; }
  currentDataset = name;
  currentItems = data.items;
  $("gallery-title").textContent = name;
  const cap = data.items.filter((i) => i.captioned).length;
  $("gallery-stats").textContent =
    `${data.items.length} 张 · 已打标 ${cap} · 未打标 ${data.items.length - cap} · 触发词 ${data.trigger || "—"}`;
  const grid = $("gallery-items");
  grid.innerHTML = "";
  data.items.forEach((item) => {
    const el = document.createElement("div");
    el.className = "g-item";
    el.innerHTML = `<img src="${item.url}" loading="lazy" alt="">
      ${item.captioned ? "" : '<span class="item-badge warn">未打标</span>'}
      <div class="g-cap">${item.caption || item.tags.join(", ") || "（无标注）"}</div>`;
    el.onclick = () => openEditor(item);
    grid.appendChild(el);
  });
  $("datasets").classList.add("hidden");
  $("gallery").classList.remove("hidden");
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
  if (j.error) { alert(j.error); return; }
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
    if (j.error) { alert(j.error); return; }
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
  if (!confirm(`确定从数据集中删除 ${editorFile}？`)) return;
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
    if (j.error) { alert(j.error); return; }
    if (j.failed.length) alert(j.failed.map((x) => `${x.file}: ${x.reason}`).join("\n"));
  }
  openGallery(currentDataset);
}

/* ---------- wire up ---------- */

$("btn-start").onclick = startJob;
$("btn-review-approve").onclick = submitReview;
$("btn-review-cancel").onclick = cancelReview;
$("modal-close").onclick = () => $("modal").classList.add("hidden");
$("modal").onclick = (e) => { if (e.target === $("modal")) $("modal").classList.add("hidden"); };
$("gallery-back").onclick = () => {
  $("gallery").classList.add("hidden");
  $("datasets").classList.remove("hidden");
};
$("btn-save-caption").onclick = saveCaption;
$("btn-recaption").onclick = recaptionItem;
$("btn-del-item").onclick = deleteItem;
$("editor-close").onclick = () => $("editor").classList.add("hidden");
$("editor").onclick = (e) => { if (e.target === $("editor")) $("editor").classList.add("hidden"); };
$("btn-del-dataset").onclick = async () => {
  if (!confirm(`确定删除数据集「${currentDataset}」？此操作不可恢复。`)) return;
  await fetch(`/api/datasets/${encodeURIComponent(currentDataset)}`, { method: "DELETE" });
  loadDatasets();
};
$("btn-rebuild").onclick = async () => {
  if (!confirm(`从原始采集目录重建「${currentDataset}」？手动上传/修改会丢失。`)) return;
  const r = await fetch(`/api/datasets/${encodeURIComponent(currentDataset)}/rebuild`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: "{}",
  });
  const j = await r.json();
  if (j.error) { alert(j.error); return; }
  openGallery(currentDataset);
};
$("upload-input").onchange = (e) => {
  if (e.target.files.length) handleUpload([...e.target.files]);
  e.target.value = "";
};

renderSourceChips();
renderSourceTags();
loadDatasets();
pollServer();
setInterval(pollServer, 10000);
fetch("/api/version").then((r) => r.json())
  .then((v) => { $("ver").textContent = "v" + v.version; });

// reconnect to a running/paused job after page refresh
fetch("/api/jobs").then((r) => r.json()).then((jobs) => {
  const active = jobs.find((j) =>
    ["queued", "running", "review"].includes(j.status));
  if (active) connectJob(active.id);
});
