const $ = (id) => document.getElementById(id);
const SERVER = "http://127.0.0.1:8787";

let platforms = [];
let serverOk = false;

async function send(msg) {
  try {
    return await chrome.runtime.sendMessage(msg);
  } catch (err) {
    return { ok: false, error: err.message };
  }
}

async function checkServer() {
  try {
    const res = await fetch(`${SERVER}/api/health`, { cache: "no-store" });
    serverOk = res.ok;
  } catch {
    serverOk = false;
  }
  $("dot").className = "dot " + (serverOk ? "ok" : "bad");
  return serverOk;
}

async function loadPlatforms() {
  try {
    const res = await fetch(`${SERVER}/api/platforms`, { cache: "no-store" });
    const data = await res.json();
    platforms = data.platforms || [];
  } catch {
    platforms = [];
  }
  renderPlatforms();
}

async function renderPlatforms() {
  const box = $("platforms");
  const { pmSelected } = await chrome.storage.local.get("pmSelected");
  const selected = pmSelected || platforms.map((p) => p.code);
  if (!platforms.length) {
    box.textContent = serverOk
      ? "没有启用的平台配置（检查 config/platforms/*.yaml）"
      : "本地服务没起来：先运行 start.bat";
    return;
  }
  box.innerHTML = platforms
    .map(
      (p) =>
        `<label class="chk"><input type="checkbox" data-code="${p.code}" ${
          selected.includes(p.code) ? "checked" : ""
        }/> ${p.name}</label>`
    )
    .join("");
  box.querySelectorAll("input[type=checkbox]").forEach((el) => {
    el.addEventListener("change", saveSelected);
  });
}

async function saveSelected() {
  const codes = Array.from(document.querySelectorAll("#platforms input:checked")).map(
    (el) => el.dataset.code
  );
  await chrome.storage.local.set({ pmSelected: codes });
}

async function loadKeywords() {
  const { pmKeywords } = await chrome.storage.local.get("pmKeywords");
  if (pmKeywords != null) $("keywords").value = pmKeywords;
}

function renderState(state) {
  if (!state) return;
  const { running, paused, index, total, reason, current, stats, log } = state;

  if (!running) {
    $("progress").textContent = total ? `已结束 ${total} 页` : "未开始";
  } else if (paused) {
    $("progress").textContent = `已暂停 ${index}/${total}`;
  } else {
    $("progress").textContent = current
      ? `${current.platformName} · ${current.keyword}（${index + 1}/${total}）`
      : `准备中 ${index}/${total}`;
  }
  $("stats").textContent = stats
    ? `成功 ${stats.ok}｜失败 ${stats.failed}｜${stats.rows} 条`
    : "";
  $("reason").textContent =
    Date.now() < flash.until
      ? flash.text
      : paused && reason
      ? `⚠ ${reason}`
      : "";

  $("start").disabled = running && !paused;
  $("pause").disabled = !running || paused;
  $("resume").disabled = !running || !paused;
  $("stop").disabled = !running;

  const items = (log || []).slice(0, 12);
  $("log").innerHTML = items
    .map((item) => {
      const time = new Date(item.t).toLocaleTimeString("zh-CN", { hour12: false });
      const cls = item.level === "error" ? "error" : item.level === "warn" ? "warn" : "";
      return `<div class="${cls}"><time>${time}</time>${escapeHtml(item.msg)}</div>`;
    })
    .join("");
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

let lastState = null;
// 提示信息要能活过 1.2 秒一次的 refresh()，否则设完下一拍就被清空（看起来像「点了没反应」）
let flash = { text: "", until: 0 };

function setFlash(text, ms = 15000) {
  flash = { text, until: Date.now() + ms };
  $("reason").textContent = text;
}

async function refresh() {
  const res = await send({ type: "status" });
  if (res && res.ok) {
    lastState = res.state;
    renderState(lastState);
  }
}

async function init() {
  await loadKeywords();
  await checkServer();
  await loadPlatforms();
  await refresh();
  setInterval(async () => {
    await checkServer();
    await refresh();
  }, 1200);
}

$("keywords").addEventListener("input", () => {
  chrome.storage.local.set({ pmKeywords: $("keywords").value });
});

$("start").addEventListener("click", async () => {
  if (!(await checkServer())) {
    setFlash("本地服务没起来：先运行 start.bat");
    return;
  }
  const codes = Array.from(document.querySelectorAll("#platforms input:checked")).map(
    (el) => el.dataset.code
  );
  const keywords = $("keywords").value.split(/\n+/).map((s) => s.trim()).filter(Boolean);
  const res = await send({ type: "start", platforms: codes, keywords });
  if (!res || !res.ok) setFlash(`⚠ ${res?.error || "启动失败"}`);
  await refresh();
});

$("pause").addEventListener("click", async () => { await send({ type: "pause" }); await refresh(); });
$("resume").addEventListener("click", async () => { await send({ type: "resume" }); await refresh(); });
$("stop").addEventListener("click", async () => { await send({ type: "stop" }); await refresh(); });

$("capture").addEventListener("click", async () => {
  const btn = $("capture");
  btn.disabled = true;
  setFlash("正在读取当前页…（页面大时要等几秒）", 30000);
  const res = await send({ type: "capture-active" });
  if (res && res.ok) {
    const s = res.summary || {};
    setFlash(
      `✅ ${res.keyword}：入库 ${s.saved} 条` +
        `（卡片 ${res.itemCount ?? "?"}，解析 ${s.parsed ?? "?"}` +
        (s.ads ? `，广告 ${s.ads}` : "") +
        `）`
    );
  } else {
    setFlash(`⚠ ${res?.error || "读取失败"}`);
  }
  btn.disabled = false;
  await refresh();
});

init();
