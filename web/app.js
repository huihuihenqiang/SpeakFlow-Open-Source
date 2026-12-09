import {
  api,
  pageRead,
  clearPageReads,
  esc,
  idPath,
  icon,
  brand,
  notice,
  toast,
  offlineShell,
  clearShelf,
  busy,
} from "./common.js";
import { dashboard, library, queue } from "./practice-home.js";
import { enableDictionary } from "./dictionary.js";
const nativeWorkspace = navigator.userAgent.includes("SpeakFlowWorkspace/1");
const bundledWorkspace = navigator.userAgent.includes("SpeakFlowBundled/1");
if (nativeWorkspace) document.documentElement.dataset.speakflowWorkspace = "1";
if (!nativeWorkspace && navigator.userAgent.includes("SpeakFlowAndroid/1")) document.documentElement.classList.add("speakflow-android");
const app = document.getElementById("app");
const ctx = {
  mode: "ielts",
  style: "guided",
  catalogCache: new Map(),
  minutes: 20,
  me: null,
  settings: {},
  favs: false,
  installEvent: null,
};
const navItems = [
  ["today", "home", "今日练习"],
  ["listen", "headphone", "播客"],
  ["history", "history", "练习记录"],
  ["settings", "user", "我的"],
];
let version = 0,
  cleanup = null;
const historyKey = "speakFlowDepth";
let routeDepth = history.state?.[historyKey] ?? 0;
let routedHash = location.hash;
let backTimer;
history.replaceState({ ...history.state, [historyKey]: routeDepth }, "");

function topLevel(path = location.hash.slice(1)) {
  const [section, id] = path.split("?")[0].split("/").filter(Boolean);
  return !section || section === "settings" ||
    (!id && ["today", "listen", "history"].includes(section));
}

ctx.go = (path, { replace = false, silent = false } = {}) => {
  ctx.liveIntent = path.startsWith("/live/")
    ? decodeURIComponent(path.slice(6))
    : null;
  const next = "#" + (path === "/" ? "/today" : path);
  if (location.hash === next) return;
  if (replace || topLevel(path)) {
    history.replaceState({ ...history.state, [historyKey]: routeDepth }, "", next);
  } else {
    history.pushState({ [historyKey]: routeDepth + 1 }, "", next);
  }
  if (silent) routedHash = next;
  else routeChanged();
};
ctx.back = (fallback = "/today") => {
  if (backTimer) return true;
  if (routeDepth > 0) {
    cancelLaunch();
    backTimer = setTimeout(() => { backTimer = null; }, 1000);
    history.back();
    return true;
  }
  if (!fallback || location.hash === "#" + fallback) return false;
  ctx.go(fallback, { replace: true });
  return true;
};

// The four tabs are peer roots. Android only exits from those roots or when
// a standalone native detail has no previous page inside its WebView.
window.speakflowBack = () => {
  const dialog = app.querySelector("dialog[open]") || document.querySelector("#sheet[open]");
  if (dialog) {
    if (dialog.dispatchEvent(new Event("cancel", { cancelable: true }))) dialog.close();
    return true;
  }
  if (topLevel()) return false;
  const fallback = {
    prepare: "/today", library: "/today", live: "/history",
    listen: "/listen", review: "/history", queue: "/history",
  }[current().parts[0]] || "/today";
  return ctx.back(nativeWorkspace ? fallback : null);
};
ctx.reload = () => render(true);
ctx.connectAccount = () => {
  if (ctx.connecting) toast("正在连接练习室，请稍等。");
  else if (ctx.me?.authenticated) void init();
  else if (ctx.me) login();
  else void init(true);
};
function cancelLaunch() {
  ctx.liveIntent = null;
  ctx.pendingStart?.mic?.cancel();
  ctx.pendingStart = null;
}
window.addEventListener("pagehide", cancelLaunch);
function current() {
  const [route, q] = location.hash.slice(1).split("?");
  return {
    parts: (route || "/today").split("/").filter(Boolean),
    query: new URLSearchParams(q || ""),
  };
}
function resetPage() {
  version++;
  if (cleanup) {
    try {
      Promise.resolve(cleanup()).catch(() => {});
    } finally {
      cleanup = null;
    }
  }
  const d = document.querySelector("#sheet");
  if (d.open) d.close();
  return version;
}
const authChannel =
  "BroadcastChannel" in window ? new BroadcastChannel("speakflow.auth") : null;
authChannel?.addEventListener("message", (e) => {
  if (e.data === "signed-out") {
    clearShelf();
    cancelLaunch();
    clearPageReads();
    ctx.catalogCache.clear();
    ctx.chosenTopic = null;
    ctx.me = null;
    app.replaceChildren();
    init();
  }
});
window.addEventListener("session-close-pending", () => toast("对话已清除，服务端正在确认语音关闭。"));
window.addEventListener("key-configured", (e) => {
  if (ctx.me) ctx.me.configured = !!e.detail;
});
window.addEventListener("pageshow", async (e) => {
  if (!e.persisted) return;
  try {
    const me = await api("/api/me");
    if (!ctx.me || ctx.me.authenticated !== me.authenticated) await init();
    else ctx.me = me;
  } catch {
    // Online/offline handlers own recovery; preserve the paused page.
  }
});
ctx.logout = async () => {
  cancelLaunch();
  await api("/api/logout", "POST");
  authChannel?.postMessage("signed-out");
  clearShelf();
  ctx.me = null;
  ctx.settings = {};
  ctx.catalogCache.clear();
  ctx.favs = false;
  ctx.chosenTopic = null;
  ctx.redrawCover = null;
  ctx.search = "";
  ctx.mode = "ielts";
  ctx.style = "guided";
  app.replaceChildren();
  ctx.go("/today", { replace: true, silent: true });
  await init();
};
window.addEventListener("session-expired", () => {
  clearShelf();
  ctx.catalogCache.clear();
  clearPageReads();
  ctx.chosenTopic = null;
  cancelLaunch();
  ctx.me = { ...ctx.me, authenticated: false };
  resetPage();
  login();
});

function login() {
  document.title = "登录练习室 · SpeakFlow";
  const missing = !ctx.me?.login_configured;
  app.innerHTML = `<div class="login-page">
    <header class="masthead login-header"><div class="mast-inner">${brand()}<span class="mast-context">个人口语练习室</span></div></header>
    <main class="login-layout"><div class="login-art"><img src="/art/nautilus.webp" alt="" fetchpriority="high"><div class="cover-legend"><span>Speaking</span><i></i><span>Interview</span><i></i><span>Everyday English</span></div></div>
      <section class="login-form-panel"><div class="login-inner"><h1>登录练习室</h1><p class="login-lede">首次使用可用一次性配对码绑定此设备。</p>
      <form id="login-form" method="post"><label for="password">配对码或登录密码</label><div class="password-wrap"><input id="password" type="password" name="password" autocomplete="current-password" required maxlength="512" placeholder="输入配对码或密码"><button type="button" class="iconbtn" id="reveal" aria-label="显示密码" aria-pressed="false">${icon("eye")}</button></div><div class="form-message" role="alert"></div><button class="btn primary" type="submit" ${missing ? "disabled" : ""}>进入练习室 ${icon("arrow")}</button></form>
      ${nativeWorkspace ? '<a class="btn secondary" href="speakflow-device://settings">设备设置与离线练习</a>' : ""}
      ${missing ? notice("服务端尚未设置登录密码。请在部署环境配置密码并重启服务。") : ""}</div></section></main></div>`;
  const f = document.querySelector("#login-form"),
    pw = f.querySelector("input"),
    b = f.querySelector("#reveal");
  b.onclick = () => {
    const visible = pw.type === "password";
    pw.type = visible ? "text" : "password";
    b.setAttribute("aria-pressed", visible);
    b.setAttribute("aria-label", visible ? "隐藏密码" : "显示密码");
  };
  f.onsubmit = (e) => {
    e.preventDefault();
    const submit = f.querySelector("[type=submit]");
    busy(submit, async () => {
      try {
        await api("/api/login", "POST", { password: pw.value });
        pw.value = "";
        await init();
      } catch (err) {
        f.querySelector(".form-message").textContent = err.message;
        pw.focus();
      }
    });
  };
}
function shell(page, preserve) {
  const active = ["review", "queue"].includes(page)
    ? "history"
    : ["library","prepare"].includes(page)
      ? "today"
      : page;
  const existing = app.querySelector(".layout");
  if (existing) {
    const old = existing.querySelector("main");
    const pane = old.cloneNode(false);
    // A distinct route pane keeps slow responses isolated. Preserve the visible
    // contents during a preferences refresh until the renderer has new data.
    if (preserve && existing.dataset.page === page) pane.append(...old.childNodes);
    if (!pane.hasChildNodes()) {
      const pending = document.createElement("div");
      pending.className = "load-line";
      pending.setAttribute("role", "status");
      pending.textContent = "正在加载…";
      pane.append(pending);
    }
    old.replaceWith(pane);
    existing.dataset.page = page;
    for (const link of existing.querySelectorAll(".nav-item")) {
      const selected = link.hash === "#/" + active;
      link.classList.toggle("selected", selected);
      if (selected) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    }
    return pane;
  }
  const nav = navItems
    .map(
      ([route, ic, title]) =>
        `<a href="#/${route}" class="nav-item ${active === route ? "selected" : ""}" ${active === route ? 'aria-current="page"' : ""}>${icon(ic)}<span>${title}</span></a>`,
    )
    .join("");
  app.innerHTML = `<div class="layout" data-page="${esc(page)}"><a class="skip" href="#route-pane">跳到主要内容</a>
    <header class="masthead"><div class="mast-inner"><a href="#/today" class="brand-link" aria-label="SpeakFlow 首页">${brand()}</a>
    <nav class="wide-nav" aria-label="主导航">${nav}</nav></div></header>
    <main class="main-pane" id="route-pane" tabindex="-1"><div class="load-line" role="status">正在加载…</div></main><nav class="mobile-nav" aria-label="底部导航">${nav}</nav></div>`;
  app.querySelector(".skip").onclick = (e) => {
    e.preventDefault();
    app.querySelector("main").focus();
  };
  return app.querySelector("#route-pane");
}
async function init(openLogin = false) {
  const token = resetPage();
  const localHome = bundledWorkspace && current().parts[0] === "today";
  ctx.connecting = true;
  if (localHome && !app.querySelector(".deck-face")) {
    void dashboard(shell("today", false), ctx);
  }
  try {
    const me = await api("/api/me?preferences=true");
    if (token !== version) return;
    ctx.me = me;
    if (!me.authenticated) {
      ctx.connecting = false;
      clearShelf();
      if (localHome && !openLogin && current().parts[0] === "today") void ctx.syncHome?.();
      else if (bundledWorkspace && !openLogin && ["library", "settings", "listen", "history"].includes(current().parts[0])) void render(true);
      else login();
      return;
    }
    const prefs = me.settings || await api("/api/settings");
    if (token !== version) return;
    ctx.settings = prefs;
    ctx.minutes = prefs.minutes || 20;
    ctx.connecting = false;
    scheduleTabWarmup();
    if (localHome && current().parts[0] === "today" && app.querySelector(".deck-face")) {
      await ctx.syncHome?.();
    } else await render();
  } catch (err) {
    if (token !== version) return;
    ctx.connecting = false;
    if (bundledWorkspace && current().parts[0] === "today" && app.querySelector(".deck-face")) {
      void ctx.syncHome?.();
      if (openLogin) toast(err.message);
      return;
    }
    if (bundledWorkspace && ["library", "settings", "listen", "history"].includes(current().parts[0])) {
      if (!openLogin) void render(true);
      else toast(err.message);
      return;
    }
    if (!navigator.onLine || /网络连接中断/.test(err.message)) {
      app.innerHTML = offlineShell();
      document.querySelector("#reconnect").onclick = init;
    } else {
      app.innerHTML = `<main class="offline">${brand()}<div class="panel"><h1>练习室暂时无法打开</h1>${notice(err.message)}<button class="btn primary" id="retry">重新连接</button></div></main>`;
      document.querySelector("#retry").onclick = init;
    }
  }
}
async function render(preserve = false) {
  const previousY = window.scrollY;
  const control = document.activeElement;
  const choice = control?.dataset.choice;
  const group = control?.closest("[data-pref]")?.dataset.pref;
  const focusId = control?.id;
  const { parts, query } = current(),
    [page = "today", id] = parts;
  if (bundledWorkspace && ["settings", "listen", "history"].includes(page) && (!ctx.me?.authenticated || !navigator.onLine)) {
    const root = shell(page, false);
    const [title, heading, detail] = {
      settings: ["我的", "设备设置", "更改服务地址，或管理麦克风权限。"],
      listen: ["播客", "离线收听", "在设备设置中可播放随包节目。连接练习室后可收听在线节目。"],
      history: ["练习记录", "连接后查看记录", "连接你的练习室，即可查看此前保存的练习和复盘。"],
    }[page];
    root.innerHTML = `<div class="page-heading"><h1>${title}</h1></div>
      <section class="panel"><h2>${heading}</h2>
      <p>${detail}</p>
      <div class="actions"><a class="btn secondary" href="speakflow-device://settings">设备设置</a>
      <button class="btn primary" data-connect-account>连接练习室</button></div></section>`;
    root.querySelector("[data-connect-account]").onclick = ctx.connectAccount;
    return;
  }
  // During bootstrap, today can rerender its local cards without invalidating
  // the in-flight authentication request.
  if (bundledWorkspace && ["today", "library"].includes(page) && (!ctx.me?.authenticated || !navigator.onLine)) {
    const root = shell(page, preserve);
    if (page === "today") await dashboard(root, ctx);
    else await library(root, ctx);
    return;
  }
  if (!ctx.me?.authenticated) {
    if (ctx.me) login();
    else if (bundledWorkspace && ctx.connecting) shell(page, false);
    return;
  }
  const token = resetPage();
  const pageTitle = {
    today: "今日练习",
    library: "场景库",
    listen: "每日播客",
    prepare: "练前素材",
    history: "练习记录",
    review: "练后复盘",
    queue: "复习队列",
    live: "实时练习",
    settings: "我的",
  };
  document.title = (pageTitle[page] || "口语练习室") + " · SpeakFlow";
  const isLive = page === "live" && id;
  if (!navigator.onLine && !isLive) {
    app.innerHTML = offlineShell();
    document.querySelector("#reconnect").onclick = init;
    return;
  }
  const root = isLive ? document.createElement("main") : shell(page, preserve);
  if (isLive) {
    root.id = "live-root";
    root.tabIndex = -1;
    app.replaceChildren(root);
  }
  if (!preserve) window.scrollTo(0, 0);
  try {
    if (isLive) {
      const mod = await import("./live.js");
      if (token !== version) return;
      const autoConnect = ctx.liveIntent === decodeURIComponent(id);
      ctx.liveIntent = null;
      const launch = ctx.pendingStart?.attempt?.id === decodeURIComponent(id) ? ctx.pendingStart : null;
      ctx.pendingStart = null;
      const done = mod.mountLive(
        root,
        decodeURIComponent(id),
        ctx.go,
        autoConnect,
        ctx,
        launch,
        () => ctx.back("/today"),
      );
      if (token === version) cleanup = typeof done === "function" ? done : null;
      else if (typeof done === "function") await done();
    } else if (page === "today") {
      scheduleTabWarmup();
      await dashboard(root, ctx);
      const warm = () => {
        if (token !== version || navigator.connection?.saveData) return;
        void import("./live.js").catch(() => {});
      };
      if ("requestIdleCallback" in window) requestIdleCallback(warm, {timeout:1500});
      else setTimeout(warm, 300);
    }
    else if (page === "library") await library(root, ctx);
    else if (page === "prepare" && id) {
      const {preparation} = await import("./preparation.js");
      if (version !== token) return;
      const done = await preparation(root, ctx, decodeURIComponent(id), query.get("review"));
      if (version === token) cleanup = done;
      else done?.();
    } else if (page === "listen") {
      const {listenPage} = await import("./podcast.js");
      if (version === token) cleanup = listenPage(root, ctx, id ? decodeURIComponent(id) : null);
    }
    else if (page === "history" || (page === "review" && id)) {
      const { history, review } = await import("./records.js");
      if (version !== token) return;
      if (page === "history") await history(root, ctx);
      else await review(root, ctx, decodeURIComponent(id), query.get("generate") === "1", query.get("close"));
    }
    else if (page === "queue") await queue(root, ctx);
    else if (page === "settings") {
      const { settings } = await import("./settings.js");
      if (version === token) await settings(root, ctx, id);
    }
    else ctx.go("/today");
    if (token === version && preserve) {
      const restored =
        group && choice
          ? root.querySelector(
              `[data-pref="${CSS.escape(group)}"] [data-choice="${CSS.escape(choice)}"]`,
            )
          : focusId
            ? document.getElementById(focusId)
            : null;
      restored?.focus({ preventScroll: true });
      window.scrollTo(0, previousY);
    } else if (token === version && document.activeElement === document.body) {
      root.focus({ preventScroll: true });
    }
  } catch (err) {
    if (token !== version) return;
    root.innerHTML = `<div class="panel load-error"><h2>暂时无法加载</h2>${notice(err.message)}<div class="actions"><button class="btn primary" data-reload>${icon("retry")}重试</button><button class="btn secondary" data-go="/today">返回今日练习</button></div></div>`;
    root.querySelector("[data-reload]").onclick = () => render();
  }
}
function warmTab(route) {
  if (!ctx.me?.authenticated || !navigator.onLine || document.hidden) return;
  if (current().parts[0] === "live" || ctx.pendingStart) return;
  const paths = route === "history" ? ["/api/attempts?summary=true"]
    : route === "settings" ? ["/api/usage", "/api/openai-key"]
    : route === "listen" ? ["/api/podcasts"] : [];
  for (const path of paths) void pageRead(path).catch(() => {});
}
let warmupScheduled = false;
function scheduleTabWarmup() {
  if (warmupScheduled || navigator.connection?.saveData) return;
  warmupScheduled = true;
  const warm = () => {
    warmupScheduled = false;
    for (const route of ["history", "settings", "listen"]) warmTab(route);
  };
  if ("requestIdleCallback" in window) requestIdleCallback(warm, {timeout:1200});
  else setTimeout(warm, 300);
}
document.addEventListener("pointerover", e => {
  const link = e.target.closest?.(".nav-item");
  if (link && e.pointerType === "mouse") warmTab(link.hash.slice(2));
});
document.addEventListener("pointerdown", e => {
  const link = e.target.closest?.(".nav-item");
  if (link) warmTab(link.hash.slice(2));
}, {passive:true});
document.addEventListener("visibilitychange", () => {
  if (document.hidden) cancelLaunch();
});
document.addEventListener("click", (e) => {
  const back = e.target.closest("[data-back-to]");
  if (back) return ctx.back(back.dataset.backTo);
  const button = e.target.closest("[data-go]");
  if (button) return ctx.go(button.dataset.go);
  const link = e.target.closest('a[href^="#/"]');
  if (link && !e.defaultPrevented && e.button === 0 && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey) {
    e.preventDefault();
    ctx.go(link.hash.slice(1));
  }
});
function routeChanged() {
  const previousDepth = routeDepth;
  const nextDepth = history.state?.[historyKey];
  if (Number.isSafeInteger(nextDepth)) routeDepth = nextDepth;
  else history.replaceState({ ...history.state, [historyKey]: ++routeDepth }, "");
  const nextHash = location.hash;
  // A finished practice can replace itself with the same review that launched
  // it. Step past the duplicate entry on a single Back.
  if (backTimer && routeDepth < previousDepth && routeDepth > 0 &&
      nextHash.split("?")[0] === routedHash.split("?")[0]) {
    routedHash = nextHash;
    history.back();
    return;
  }
  clearTimeout(backTimer);
  backTimer = null;
  if (nextHash === routedHash) return;
  routedHash = nextHash;
  const launch = ctx.pendingStart;
  if (launch && (!launch.attempt || location.hash !== "#/live/" + idPath(launch.attempt.id)))
    cancelLaunch();
  void render();
}
window.addEventListener("popstate", routeChanged);
window.addEventListener("hashchange", routeChanged);
window.addEventListener("beforeinstallprompt", (e) => {
  e.preventDefault();
  ctx.installEvent = e;
  if (current().parts.join("/") === "settings/data") render();
});
window.addEventListener("appinstalled", () => {
  ctx.installEvent = null;
  toast("SpeakFlow 已安装。");
});
window.addEventListener("offline", () => {
  if (bundledWorkspace && ["today", "library"].includes(current().parts[0])) {
    // Keep the visible card and its scroll position on a connectivity change.
    void ctx.syncHome?.();
    return;
  }
  if (bundledWorkspace && ["settings", "listen", "history"].includes(current().parts[0])) {
    resetPage();
    ctx.connecting = false;
    void render();
    return;
  }
  if (current().parts[0] !== "live") {
    resetPage();
    ctx.connecting = false;
    app.innerHTML = offlineShell();
    document.querySelector("#reconnect").onclick = init;
  }
});
window.addEventListener("online", () => {
  if (app.querySelector(".offline") || (bundledWorkspace && !ctx.me?.authenticated && !ctx.connecting)) init();
  else if (bundledWorkspace && app.querySelector("[data-connect-account]")) void render();
  else if (bundledWorkspace) void ctx.syncHome?.();
});
if (!bundledWorkspace && "serviceWorker" in navigator && window.isSecureContext) {
  const sw = navigator.serviceWorker;
  let previous = sw.controller;
  sw.addEventListener("controllerchange", () => {
    if (previous && sw.controller !== previous) {
      const link = document.createElement("a");
      link.className = "btn secondary";
      link.textContent = "新版已就绪 · 点此更新";
      link.href = "/update.html";
      document.querySelector(".mast-inner")?.append(link);
    }
    previous = sw.controller;
  });
  sw.register("/sw.js", {updateViaCache:"none"}).then(reg => {
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) reg.update().catch(() => {});
    });
  }).catch(() => {});
}
enableDictionary();
init();
