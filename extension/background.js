// 检索页快照采集器 · background service worker
// 职责：开一个专用标签页，按队列串行导航 → 等页面稳定 → （可选）点「销量」→ 滚动 → 读 DOM → POST 给本地服务。
// 边界：不自动登录、不碰滑块/验证码；撞到就暂停整批，等人处理。

const SERVER = "http://127.0.0.1:8787";

const DEFAULT_STATE = {
  running: false,
  paused: false,
  reason: "",
  queue: [],          // [{platform, platformName, keyword}]
  index: 0,
  total: 0,
  tabId: null,
  startedAt: 0,
  finishedAt: 0,
  current: null,
  log: [],
  stats: { ok: 0, failed: 0, rows: 0 },
  fromRequestId: null, // 网页投来的请求 id，跑完要回报
};

let state = { ...DEFAULT_STATE };
let busy = false;
let capturing = false;

// ---------------------------------------------------------------- 状态
async function loadState() {
  const { pmState } = await chrome.storage.local.get("pmState");
  if (pmState) state = { ...DEFAULT_STATE, ...pmState };
  return state;
}

async function saveState() {
  await chrome.storage.local.set({ pmState: state });
}

function broadcast() {
  chrome.runtime.sendMessage({ type: "state", state }).catch(() => {});
}

function log(msg, level = "info") {
  state.log.unshift({ t: Date.now(), msg, level });
  state.log = state.log.slice(0, 300);
  saveState();
  broadcast();
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function randDelay(batch) {
  const min = Number(batch?.min_delay_sec ?? 3);
  const max = Number(batch?.max_delay_sec ?? 8);
  return (min + Math.random() * Math.max(0, max - min)) * 1000;
}

// ---------------------------------------------------------------- 服务端
async function api(path, options = {}) {
  const res = await fetch(SERVER + path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new Error(`本地服务 ${res.status}: ${text.slice(0, 200)}`);
  }
  return res.json();
}

async function getPlatforms() {
  const data = await api("/api/platforms");
  return data.platforms || [];
}

// ---------------------------------------------------------------- 标签页
function waitTabComplete(tabId, timeoutMs = 45000) {
  return new Promise((resolve, reject) => {
    let settled = false;
    const timer = setTimeout(() => {
      cleanup();
      reject(new Error("页面加载超时"));
    }, timeoutMs);

    function cleanup() {
      settled = true;
      clearTimeout(timer);
      chrome.tabs.onUpdated.removeListener(listener);
    }

    function listener(id, info) {
      if (id === tabId && info.status === "complete" && !settled) {
        cleanup();
        resolve();
      }
    }

    chrome.tabs.onUpdated.addListener(listener);
    chrome.tabs.get(tabId).then((tab) => {
      if (!settled && tab.status === "complete") {
        cleanup();
        resolve();
      }
    }).catch(() => {});
  });
}

async function ensureTab() {
  if (state.tabId != null) {
    try {
      await chrome.tabs.get(state.tabId);
      return state.tabId;
    } catch {
      state.tabId = null;
    }
  }
  const tab = await chrome.tabs.create({ url: "about:blank", active: false });
  state.tabId = tab.id;
  await saveState();
  return tab.id;
}

// ---------------------------------------------------------------- 注入到页面的函数
// 注意：这些函数会被序列化后注入，不能引用外部变量。
function pmCapture(cfg) {
  const sel = cfg.selectors || {};
  let blocked = false;
  if (sel.sign_block) {
    try {
      blocked = !!document.querySelector(sel.sign_block);
    } catch {
      blocked = false;
    }
  }
  // 兜底：风控页标题常含「验证」，登录页标题含「登录」
  try {
    const t = document.title || "";
    if (/验证|安全中心|captcha|robot/i.test(t)) blocked = true;
    if (/^\s*登录/.test(t)) blocked = true;
  } catch {
    /* ignore */
  }
  let itemCount = 0;
  if (sel.item_list) {
    try {
      itemCount = document.querySelectorAll(sel.item_list).length;
    } catch {
      itemCount = 0;
    }
  }
  return {
    blocked,
    itemCount,
    title: document.title,
    url: location.href,
    html: document.documentElement.outerHTML,
  };
}

function pmClickSort(cfg) {
  if (cfg.sort_click) {
    try {
      const el = document.querySelector(cfg.sort_click);
      if (el) {
        el.click();
        return { clicked: true, how: "selector" };
      }
    } catch {
      /* 选择器无效就走文字兜底 */
    }
  }
  const text = (cfg.sort_text || "").trim();
  if (text) {
    const visible = Array.from(
      document.querySelectorAll("a,span,button,li,div")
    ).filter(
      (el) =>
        el.offsetParent !== null &&
        el.children.length === 0 &&
        el.textContent.trim() === text
    );
    for (const el of visible) {
      const target = el.closest("a") || el;
      target.click();
      return { clicked: true, how: "text" };
    }
  }
  return { clicked: false };
}

async function pmScroll(cfg) {
  const sel = cfg.selectors || {};
  const list = [].concat(sel.item_list || []).filter(Boolean);
  const count = () => {
    let max = 0;
    for (const s of list) {
      try {
        max = Math.max(max, document.querySelectorAll(s).length);
      } catch {
        /* 选择器无效就跳过 */
      }
    }
    return max;
  };
  const times = Math.max(0, Math.min(10, Number(cfg.scroll || 0)));
  let stable = 0;
  let last = count();
  for (let i = 0; i < times && stable < 2; i += 1) {
    window.scrollBy(0, Math.round(window.innerHeight * 0.9));
    // 滚动后等卡片数稳定（懒加载典型 300–800ms 一批）
    for (let wait = 0; wait < 6; wait += 1) {
      await new Promise((r) => setTimeout(r, 350));
      const now = count();
      if (now !== last) {
        last = now;
        stable = 0;
      } else {
        stable += 1;
      }
      if (stable >= 2) break;
    }
  }
  window.scrollTo(0, 0);
  return { cards: count(), scrolled: times };
}

async function inject(tabId, func, args) {
  const results = await chrome.scripting.executeScript({
    target: { tabId },
    func,
    args,
  });
  return results && results[0] ? results[0].result : null;
}

// ---------------------------------------------------------------- 单个任务
function buildUrl(platform, keyword) {
  const template = platform.search?.url_template || "";
  return template
    .replace("{kw}", encodeURIComponent(keyword))
    .replace("{page}", "1");
}

async function processTask(task, attempt = 1) {
  const tabId = await ensureTab();
  const url = buildUrl(task.platform, task.keyword);

  log(`打开 ${task.platformName} · ${task.keyword}（第 ${state.index + 1}/${state.total} 条）`);
  await chrome.tabs.update(tabId, { url, active: false });
  await waitTabComplete(tabId);
  await sleep(1200); // 等首屏渲染/懒加载脚本就位

  if (task.platform.sort_click || task.platform.sort_text) {
    const clicked = await inject(tabId, pmClickSort, [task.platform]).catch(() => null);
    if (clicked && clicked.clicked) {
      log(`已点击「销量」排序（${clicked.how}）`);
      await sleep(1800); // 等重排
    } else {
      log(`没有点到「销量」排序，按当前排序采集`, "warn");
    }
  }

  if (task.platform.scroll) {
    await inject(tabId, pmScroll, [task.platform]).catch(() => {});
  }

  const page = await inject(tabId, pmCapture, [task.platform]);
  if (!page) throw new Error("读不到页面内容");

  if (page.blocked) {
    state.paused = true;
    state.reason = `${task.platformName} 需要人工处理（登录 / 验证）`;
    await saveState();
    broadcast();
    await chrome.tabs.update(tabId, { active: true });
    await chrome.windows.update((await chrome.tabs.get(tabId)).windowId, { focused: true });
    log(`已暂停：${state.reason}`, "warn");
    return { paused: true };
  }

  if (!page.itemCount) {
    throw new Error(`页面上没找到商品卡片（${url}）`);
  }

  const summary = await api("/api/ingest", {
    method: "POST",
    body: JSON.stringify({
      platform: task.platform.code,
      keyword: task.keyword,
      url: page.url,
      html: page.html,
      captured_at: new Date().toISOString(),
    }),
  });

  state.stats.rows += summary.saved || 0;
  if (summary.ok) state.stats.ok += 1;
  else state.stats.failed += 1;

  log(
    `${task.platformName} · ${task.keyword} → ${summary.saved} 条` +
      (summary.ads ? `（其中广告 ${summary.ads}）` : "") +
      (summary.error ? `｜${summary.error}` : ""),
    summary.ok ? "info" : "error"
  );
  return { summary };
}

// ---------------------------------------------------------------- 队列
async function runLoop() {
  if (busy) return;
  busy = true;
  try {
    while (state.running && state.index < state.queue.length) {
      if (state.paused) break;
      const task = state.queue[state.index];
      state.current = task;
      await saveState();
      broadcast();

      let done = false;
      for (let attempt = 1; attempt <= 2 && !done; attempt += 1) {
        try {
          const result = await processTask(task, attempt);
          if (result && result.paused) {
            done = false;
            break;
          }
          done = true;
        } catch (err) {
          log(`${task.platformName} · ${task.keyword} 第 ${attempt} 次失败：${err.message}`, "error");
          if (attempt === 2) {
            state.stats.failed += 1;
            done = true;
          } else {
            await sleep(3000);
          }
        }
      }

      if (state.paused) break; // 暂停时停在当前任务，恢复后重跑它
      state.index += 1;
      await saveState();
      broadcast();

      if (state.index < state.queue.length) {
        const wait = randDelay(state.batch);
        log(`等待 ${(wait / 1000).toFixed(1)} 秒后继续`);
        await sleep(wait);
      }
    }

    if (state.running && state.index >= state.queue.length) {
      state.running = false;
      state.paused = false;
      state.reason = "";
      state.finishedAt = Date.now();
      log(`整批完成：成功 ${state.stats.ok} 页，失败 ${state.stats.failed} 页`);
      await saveState();
      broadcast();
      await closeTaskTab();
      await finishRequest(state.stats.failed ? "partial" : "ok");
    }
  } finally {
    busy = false;
    broadcast();
  }
}

async function closeTaskTab() {
  if (state.tabId != null) {
    try {
      await chrome.tabs.remove(state.tabId);
    } catch {
      /* 用户可能已经关掉了 */
    }
    state.tabId = null;
    await saveState();
  }
}

// ---------------------------------------------------------------- 对外动作
async function start({ platforms: platformCodes, keywords }) {
  if (state.running && !state.paused) {
    return { ok: false, error: "已经有一批在跑，先停掉再开始" };
  }
  const platforms = await getPlatforms();
  const chosen = platforms.filter((p) => platformCodes.includes(p.code));
  if (!chosen.length) return { ok: false, error: "没有勾选任何平台" };

  const words = keywords.map((k) => k.trim()).filter(Boolean);
  if (!words.length) return { ok: false, error: "关键词为空" };

  const settings = await api("/api/platforms").catch(() => null);
  const batch = settings?.batch || {};
  const maxPer = Number(batch.max_keywords_per_platform ?? 20);
  if (words.length > maxPer) {
    return { ok: false, error: `每个平台最多 ${maxPer} 个关键词，请分批` };
  }

  const queue = [];
  for (const platform of chosen) {
    for (const keyword of words) {
      queue.push({ platform, platformName: platform.name, keyword });
    }
  }

  state = {
    ...DEFAULT_STATE,
    running: true,
    paused: false,
    queue,
    index: 0,
    total: queue.length,
    startedAt: Date.now(),
    tabId: state.tabId,
    log: state.log,
    batch,
    stats: { ok: 0, failed: 0, rows: 0 },
    fromRequestId: state.fromRequestId,
  };
  await saveState();
  broadcast();
  log(`开始采集：${chosen.map((p) => p.name).join(" + ")} × ${words.length} 个词，共 ${queue.length} 页`);
  runLoop();
  return { ok: true, total: queue.length };
}

async function pause(reason = "手动暂停") {
  if (!state.running) return { ok: false, error: "没有在跑的批次" };
  state.paused = true;
  state.reason = reason;
  await saveState();
  broadcast();
  log(`已暂停：${reason}`, "warn");
  return { ok: true };
}

async function resume() {
  if (!state.running) return { ok: false, error: "没有在跑的批次" };
  state.paused = false;
  state.reason = "";
  await saveState();
  broadcast();
  log("继续采集");
  runLoop();
  return { ok: true };
}

async function stop() {
  state.running = false;
  state.paused = false;
  state.reason = "";
  state.current = null;
  state.finishedAt = Date.now();
  await saveState();
  broadcast();
  log("已停止");
  await closeTaskTab();
  await finishRequest("stopped");
  return { ok: true };
}

// 手动模式：读当前标签页（不导航），用于 M0 验证与临时补数
async function captureActive(tabId) {
  if (capturing) return { ok: false, error: "上一次读取还没结束，稍等一秒" };
  capturing = true;
  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    const target = tabId ?? tab?.id;
    if (!target) return { ok: false, error: "没有活动标签页" };

    const pageUrl = tab?.url || "";
    const platforms = await getPlatforms();
    const platform = platforms.find((p) => {
      try {
        return new URL(pageUrl).hostname.endsWith(new URL(buildUrl(p, "x")).hostname);
      } catch {
        return false;
      }
    });
    if (!platform) return { ok: false, error: "当前页面不是已配置平台的搜索页" };

    // 关键词三个来源：URL 参数 → 搜索框 → 页面标题
    const guess = await chrome.scripting.executeScript({
      target: { tabId: target },
      func: () => {
        const q = new URLSearchParams(location.search);
        const fromUrl = ["keyword", "q", "key", "wd"]
          .map((n) => (q.get(n) || "").trim())
          .find(Boolean) || "";
        const el = document.querySelector("input#key, input[name='keyword'], input[name='q'], input#q");
        const fromInput = el && el.value ? String(el.value).trim() : "";
        const parts = String(document.title || "").split(/\s*[-_|]\s*/);
        const title = (parts[0] || "").trim();
        return { fromUrl, fromInput, title };
      },
    }).then((r) => r?.[0]?.result || {}).catch(() => ({}));

    const generic = /^(搜索|商品搜索|search|results)$/i;
    const keyword =
      guess.fromUrl ||
      guess.fromInput ||
      (guess.title && !generic.test(guess.title) ? guess.title : "") ||
      "（未识别关键词）";

    const page = await inject(target, pmCapture, [platform]);
    if (!page) return { ok: false, error: "读不到页面内容" };
    if (page.blocked) {
      log(`当前页需要人工处理（登录 / 验证）：${page.title}`, "warn");
      return { ok: false, error: "当前页是登录或验证页面，先手动过一下" };
    }

    const summary = await api("/api/ingest", {
      method: "POST",
      body: JSON.stringify({
        platform: platform.code,
        keyword,
        url: page.url,
        html: page.html,
        captured_at: new Date().toISOString(),
      }),
    });

    log(
      `只读当前页 · ${keyword} → ${summary.saved} 条` +
        `（卡片 ${page.itemCount} / 解析 ${summary.parsed}）` +
        (summary.error ? `｜${summary.error}` : ""),
      summary.ok ? "info" : "error"
    );
    state.lastCapture = { keyword, at: Date.now(), ...summary };
    await saveState();
    broadcast();
    return { ok: summary.ok, keyword, itemCount: page.itemCount, summary };
  } catch (err) {
    log(`只读当前页失败：${err.message}`, "error");
    return { ok: false, error: err.message };
  } finally {
    capturing = false;
  }
}

// ---------------------------------------------------------------- 消息 & 生命周期
chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  (async () => {
    try {
      switch (msg.type) {
        case "status":
          sendResponse({ ok: true, state });
          break;
        case "start":
          sendResponse(await start(msg));
          break;
        case "pause":
          sendResponse(await pause(msg.reason));
          break;
        case "resume":
          sendResponse(await resume());
          break;
        case "stop":
          sendResponse(await stop());
          break;
        case "capture-active":
          sendResponse(await captureActive(msg.tabId));
          break;
        case "server":
          sendResponse(await api(msg.path || "/api/health"));
          break;
        default:
          sendResponse({ ok: false, error: `未知消息 ${msg.type}` });
      }
    } catch (err) {
      sendResponse({ ok: false, error: err.message });
    }
  })();
  return true; // 异步回复
});

// ------------------------------------------------------------ 网页投来的抓取请求
// 网页（http://127.0.0.1:8787）点「抓取」只是投一个请求；这里每 30 秒问一次，
// 有就接单并照常串行跑，跑完把结果回报给服务，网页那边自动刷新。
async function pollQueue() {
  if (busy || (state.running && !state.paused)) return;
  let data;
  try {
    data = await api("/api/capture-queue");
  } catch {
    return; // 服务没开是常态，安静跳过
  }
  const req = data && data.pending;
  if (!req || req.status !== "pending") return;

  state.fromRequestId = req.id;
  await saveState();
  const ack = (body) =>
    api("/api/capture-queue/ack", { method: "POST", body: JSON.stringify(body) }).catch(() => {});

  log(`网页端请求：${req.platforms.join("/")} × ${req.keywords.length} 个词`);
  const res = await start({ platforms: req.platforms, keywords: req.keywords });
  if (res.ok) {
    await ack({ id: req.id, status: "running" });
  } else {
    log(`未能开始：${res.error}`, "error");
    await ack({ id: req.id, status: "rejected", error: res.error, done: true });
    state.fromRequestId = null;
    await saveState();
  }
}

async function finishRequest(status) {
  const id = state.fromRequestId;
  state.fromRequestId = null;
  await saveState();
  if (!id) return;
  await api("/api/capture-queue/ack", {
    method: "POST",
    body: JSON.stringify({ id, status, done: true }),
  }).catch(() => {});
}

chrome.runtime.onInstalled.addListener(() => {
  chrome.alarms.create("pm-tick", { periodInMinutes: 1 });
  chrome.alarms.create("pm-poll", { periodInMinutes: 0.5 });
});

chrome.runtime.onStartup.addListener(() => {
  chrome.alarms.create("pm-tick", { periodInMinutes: 1 });
  chrome.alarms.create("pm-poll", { periodInMinutes: 0.5 });
});

// service worker 被回收后，靠 alarm 把队列接着跑起来
chrome.alarms.onAlarm.addListener(async (alarm) => {
  await loadState();
  if (alarm.name === "pm-poll") {
    await pollQueue();
    return;
  }
  if (alarm.name !== "pm-tick") return;
  if (state.running && !state.paused && !busy) runLoop();
});

chrome.tabs.onRemoved.addListener(async (tabId) => {
  if (tabId !== state.tabId) return;
  state.tabId = null;
  if (state.running) {
    state.paused = true;
    state.reason = "采集用的标签页被关闭了";
    await saveState();
    broadcast();
    log("采集用的标签页被关闭，已暂停；重新开始会再开一个", "error");
  }
});

loadState();

// 扩展重载后 onInstalled 不一定触发，这里兜底保证轮询闹钟存在
chrome.alarms.get("pm-poll", (alarm) => {
  if (!alarm) chrome.alarms.create("pm-poll", { periodInMinutes: 0.5 });
});
