import { icon } from "./icons.js";
export { icon };
export const esc = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
export const idPath = (id) => encodeURIComponent(String(id));
export const label = {
  ielts: "口语",
  phd: "interview",
  everyday: "生活情景",
  foundation: "基础",
  standard: "标准",
  challenge: "进阶",
  ready: "待开始",
  paused: "已暂停",
  running: "进行中",
  finished: "已结束",
  partial: "未完成全程",
  complete: "已完成",
};
// Small, same-origin display snapshots. Auth and all writes still go to the server.
const pageReads = new Map();
const storedPages = new Set([
  "/api/attempts?summary=true", "/api/podcasts", "/api/usage", "/api/openai-key",
]);
const cachePrefix = "speakflow.page.v1:";
const localPages = navigator.userAgent.includes("SpeakFlowBundled/1");
const refreshAfter = 30_000;
function storedRead(url) {
  if (!localPages || !storedPages.has(url)) return;
  try {
    const value = JSON.parse(localStorage.getItem(cachePrefix + url));
    if (value && Date.now() - value.savedAt < 48 * 60 * 60 * 1000) return value;
  } catch {}
}
export function pageSnapshot(url) {
  return (pageReads.get(url) || storedRead(url))?.data;
}
function storeRead(url, data, savedAt = Date.now()) {
  const entry = {data, savedAt};
  pageReads.set(url, entry);
  if (localPages && storedPages.has(url)) {
    try {
      const json = JSON.stringify(entry);
      if (json.length <= 160_000) localStorage.setItem(cachePrefix + url, json);
      else localStorage.removeItem(cachePrefix + url);
    } catch {}
  }
}
function removeRead(url) {
  pageReads.delete(url);
  if (localPages && storedPages.has(url)) {
    try { localStorage.removeItem(cachePrefix + url); } catch {}
  }
}
export function clearPageReads() {
  pageReads.clear();
  for (const url of storedPages) removeRead(url);
}
export function pageRead(url, {force = false} = {}) {
  const cached = pageReads.get(url) || storedRead(url);
  if (cached?.promise) return cached.promise;
  if (!force && cached && Date.now() - cached.savedAt < refreshAfter)
    return Promise.resolve(cached.data);
  const entry = {...cached, promise: api(url)};
  pageReads.set(url, entry);
  entry.promise.then(
    (data) => {
      if (pageReads.get(url) === entry) {
        storeRead(url, data);
        if (pageReads.size > 24) pageReads.delete(pageReads.keys().next().value);
      }
    },
    () => {
      if (pageReads.get(url) !== entry) return;
      if (cached) pageReads.set(url, cached);
      else pageReads.delete(url);
    }
  );
  return entry.promise;
}
// Paint the last known data immediately and reconcile only when it changed.
export async function showPageReads(root, urls, draw, busySelector = "[aria-busy=true]") {
  const local = urls.map(pageSnapshot);
  const hasLocal = local.every(data => data !== undefined);
  if (hasLocal) draw(...local);
  try {
    const remote = await Promise.all(urls.map(url => pageRead(url)));
    if (root.isConnected && (!hasLocal ||
        (JSON.stringify(remote) !== JSON.stringify(local) &&
         !document.querySelector("#sheet[open]") &&
         !root.querySelector(busySelector)))) draw(...remote);
  } catch (error) {
    if (!hasLocal) throw error;
  }
}
export function rememberPodcastPosition(url, position) {
  const episode = pageSnapshot(url);
  if (episode) storeRead(url, {...episode, position});
  const library = pageSnapshot("/api/podcasts");
  const id = decodeURIComponent(url.split("/").at(-1));
  if (library) storeRead("/api/podcasts", {
    ...library, episodes: library.episodes.map(ep => ep.id === id ? {...ep, position} : ep),
  }, Date.now() - refreshAfter);
}
function invalidateForMutation(url, method) {
  const path = url.split("?")[0];
  if (path === "/api/logout" || path === "/api/login" || path === "/api/records") {
    clearPageReads();
    return;
  }
  if (path.startsWith("/api/podcasts") && !path.endsWith("/progress")) {
    removeRead("/api/podcasts");
    if (method === "DELETE") removeRead(path);
  }
  if (path === "/api/attempts" || path.startsWith("/api/attempts/") ||
      path === "/api/live" || path.endsWith("/finish") || path.endsWith("/close"))
    removeRead("/api/attempts?summary=true");
  if (path === "/api/facts") removeRead(path);
  if (path === "/api/openai-key") removeRead(path);
  if (!/\/(progress|heartbeat|captions)$/.test(path)) removeRead("/api/usage");
}
export async function api(url, method = "GET", body) {
  const timeout = new AbortController();
  const deadline = setTimeout(
    () => timeout.abort(),
    url.startsWith("/api/me") ? 8000 : url.endsWith("/banner") ? 135000 : 90000,
  );
  const opts = {
    method,
    credentials: "same-origin",
    cache: "no-store",
    signal: timeout.signal,
    headers: { Accept: "application/json" },
  };
  if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  let r;
  try {
    r = await fetch(url, opts);
  } catch {
    if (timeout.signal.aborted) throw new Error("请求超时，请检查网络后重试。");
    throw new Error("网络连接中断。请连接网络后重试。");
  } finally {
    clearTimeout(deadline);
  }
  if (!r.ok) {
    let data = {};
    try {
      data = await r.json();
    } catch {}
    if (r.status === 401 && url !== "/api/login")
      window.dispatchEvent(new Event("session-expired"));
    const detail =
      typeof data.detail === "string"
        ? data.detail
        : typeof data.detail?.message === "string"
          ? data.detail.message
          : typeof data.error === "string"
            ? data.error
            : null;
    const e = new Error(
      detail ||
        {
          401: "登录密码不正确。",
          403: "当前请求未获授权。",
          404: "未找到这条记录。",
          409: "状态已更新，请刷新后重试。",
          422: "提交的信息格式不正确。",
          429: "请求过于频繁，请稍后重试。",
          503: "服务暂时不可用，请检查服务端配置。",
        }[r.status] ||
        "暂时无法完成操作，请稍后重试。",
    );
    e.status = r.status;
    throw e;
  }
  if (method !== "GET") invalidateForMutation(url, method);
  if (r.status === 204) return null;
  return await r.json();
}
export function toast(msg) {
  const n = document.querySelector("#toast");
  n.textContent = String(msg);
  n.classList.add("show");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => n.classList.remove("show"), 4500);
}
export const brand = () =>
  '<span class="wordmark"><img alt="" src="/brand.svg" width="32" height="32"><span>SpeakFlow</span></span>';
export const notice = (msg, kind = "") =>
  `<div class="notice ${kind}" role="status">${icon("info")}<span>${esc(msg)}</span></div>`;
export function modal(title, body) {
  const dlg = document.querySelector("#sheet");
  if (dlg.open) dlg.close();
  dlg.innerHTML = `<header><h2 id="sheet-title">${esc(title)}</h2><button class="iconbtn" data-dismiss aria-label="关闭">${icon("x")}</button></header><div class="dialog-body">${body}</div>`;
  dlg.setAttribute("aria-labelledby", "sheet-title");
  dlg.querySelector("[data-dismiss]").onclick = () => dlg.close();
  dlg.onclick = (e) => {
    if (e.target === dlg) {
      const b = dlg.getBoundingClientRect();
      if (
        e.clientX < b.left ||
        e.clientX > b.right ||
        e.clientY < b.top ||
        e.clientY > b.bottom
      )
        dlg.close();
    }
  };
  dlg.showModal();
  return dlg;
}
export function confirmAction(title, description, action = "确认删除") {
  return new Promise((resolve) => {
    const d = modal(
      title,
      `<p>${esc(description)}</p><div class="actions"><button class="btn secondary" data-cancel>取消</button><button class="btn danger" data-confirm>${esc(action)}</button></div>`,
    );
    d.addEventListener("close", () => resolve(false), { once: true });
    d.querySelector("[data-cancel]").onclick = () => d.close();
    d.querySelector("[data-confirm]").onclick = () => {
      resolve(true);
      d.close();
    };
  });
}
export async function busy(btn, fn) {
  if (btn.disabled) return;
  btn.disabled = true;
  btn.setAttribute("aria-busy", "true");
  try {
    await fn();
  } catch (e) {
    toast(e.message);
  } finally {
    btn.disabled = false;
    btn.removeAttribute("aria-busy");
  }
}
export const at = (n, k, f) => {
  const el = n.querySelector(k);
  if (el) el.onclick = (e) => busy(el, () => f(el, e));
};
export const dateFmt = (t, tz, full = false) =>
  new Intl.DateTimeFormat(
    "zh-CN",
    full
      ? {
          timeZone: tz,
          year: "numeric",
          month: "long",
          day: "numeric",
          weekday: "long",
        }
      : {
          timeZone: tz,
          month: "short",
          day: "numeric",
          hour: "2-digit",
          minute: "2-digit",
          hour12: false,
        },
  ).format(t);
export function selection(name, items, current, style = "tabs") {
  return `<div class="${style}" role="group" aria-label="${esc(name)}">${items.map(([id, txt, ico]) => `<button type="button" data-choice="${esc(id)}" class="${String(id) === String(current) ? "sel" : ""}" aria-pressed="${String(id) === String(current)}">${ico ? icon(ico) : ""}${esc(txt)}</button>`).join("")}</div>`;
}
export function empty(ico, title, body) {
  return `<div class="empty"><span class="empty-icon">${icon(ico)}</span><div><strong>${esc(title)}</strong><p>${esc(body)}</p></div></div>`;
}
export function shortDate(a, settings) {
  return dateFmt(
    new Date(a.created_at * 1000),
    settings.timezone || "Asia/Shanghai",
  );
}
export function metadata(s) {
  return `<span class="metadata"><span>${icon(s.mode === "phd" ? "cap" : s.mode === "everyday" ? "compass" : "mic")}${esc(label[s.mode])}</span></span>`;
}
export const heading = (title, sub, actions = "") =>
  `<div class="page-heading"><div><h1>${esc(title)}</h1>${sub ? `<p>${esc(sub)}</p>` : ""}</div>${actions}</div>`;
const shelfKey = "speakflow.offline.lesson";
export function loadShelf() {
  try {
    return JSON.parse(localStorage.getItem(shelfKey) || "null");
  } catch {
    return null;
  }
}
export function clearShelf() {
  try {
    localStorage.removeItem(shelfKey);
  } catch {}
}
export function offlineShell() {
  const s = loadShelf();
  return `<div class="offline"><div>${brand()}</div><section class="panel"><span class="topic-icon">${icon("offline")}</span><h1>当前处于离线状态</h1><p>实时口语练习需要网络连接。</p>${s ? `<hr><h2>已保存的离线题卡</h2><h3>${esc(s.title)}</h3><p lang="en">${esc(s.question)}</p>${s.cue ? `<p lang="en">${esc(s.cue.promptEn)}</p><ul>${(s.cue.bulletPointsEn || []).map((t) => `<li>${esc(t)}</li>`).join("")}</ul>` : ""}` : ""}<button type="button" class="btn primary" id="reconnect">${icon("retry")}重新连接</button></section></div>`;
}
