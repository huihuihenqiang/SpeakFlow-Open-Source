import {
  api,
  esc,
  idPath,
  icon,
  label,
  modal,
  notice,
  busy,
  at,
  heading,
  metadata,
  selection,
  empty,
} from "./common.js";
import { prepareVoiceAudio, warmMicrophone } from "./rtc.mjs";
import { starterTopics } from "./starter-topics.js";
const skills = {
  coherence: "组织与连贯",
  vocabulary: "词汇",
  grammar: "语法",
  language: "英语表达",
  research_communication: "研究沟通",
};
const modeItems = [
  ["ielts", "口语", "mic"],
  ["phd", "interview", "cap"],
  ["everyday", "生活情景", "compass"],
];
const durations = [
  [5, "5 分钟"],
  [10, "10 分钟"],
  [20, "20 分钟"],
];
const modeGroup = (ctx) =>
  selection("练习模式", modeItems, ctx.mode, "mode-tabs");
function desc(s) {
  return (s.objectives || []).slice(0, 2).join(" · ");
}
function lengthHint(s, minutes) {
  return minutes + " 分钟";
}
function start(ctx, s, reviewItem = null) {
  const query = reviewItem ? "?review=" + idPath(reviewItem) : "";
  ctx.go("/prepare/" + idPath(s.id) + query);
}
export async function beginConversation(ctx, s, reviewItem = null, button = null, preparationRevision = null) {
  if (ctx.pendingStart || document.hidden) return;
  const from = location.hash;
  const label = button?.lastChild;
  const previousLabel = label?.nodeValue;
  if (label?.nodeType === Node.TEXT_NODE) label.nodeValue = "正在进入…";
  const launch = { attempt: null, mic: null };
  ctx.pendingStart = launch;
  try {
    if (ctx.me.configured) {
      launch.mic = warmMicrophone();
      prepareVoiceAudio();
    }
    const body = {scenario_id: s.id, style: "guided", minutes: Number(ctx.minutes)};
    if (reviewItem) body.review_item_id = reviewItem;
    if (preparationRevision != null) body.preparation_revision = preparationRevision;
    const attempt = await api("/api/attempts", "POST", body);
    if (ctx.pendingStart !== launch || location.hash !== from || document.hidden) return;
    launch.attempt = attempt;
    ctx.go("/live/" + idPath(attempt.id));
  } finally {
    if (label?.nodeType === Node.TEXT_NODE) label.nodeValue = previousLabel;
    if (!launch.attempt) {
      launch.mic?.cancel();
      if (ctx.pendingStart === launch) ctx.pendingStart = null;
    }
  }
}
function requireAccount(ctx) {
  if (!navigator.onLine) throw new Error("请连接网络后继续。");
  if (!ctx.me?.authenticated) {
    ctx.connectAccount();
    return false;
  }
  return true;
}
function cueHtml(s) {
  const cue = s.cueCard;
  if (!cue) return "";
  return `<section class="cue"><strong>Part 2 · 任务卡</strong><p lang="en">${esc(cue.promptEn)}</p><ul lang="en">${(cue.bulletPointsEn || []).map((x) => `<li>${esc(x)}</li>`).join("")}</ul></section>`;
}
export function scenarioInfo(s, ctx, reviewItem = null) {
  const d = modal(
    s.titleZh,
    `${s.sourceType === "custom_practice" ? `<img class="custom-art" data-detail-art src="${esc(cover(s))}" alt="">` : ""}<div class="detail-line">${metadata(s)} <span>${esc(label[s.level] || "标准")} · ${esc(lengthHint(s, ctx.minutes))}</span></div><p>${esc(desc(s))}</p><div class="sample-prompt"><span>开场问题</span><p lang="en">${esc(s.openerEn)}</p></div>${cueHtml(s)}<p class="fineprint">${s.sourceType === "curated_practice" ? "原创模板练习题" : "生成练习题"} · 场景版本 ${esc(s.version)}</p>${artButton(s) ? `<div class="art-actions">${artButton(s)}</div>` : ""}<div class="actions"><button class="btn primary" data-start>${icon("mic")}开始练习</button></div>`,
  );
  connectArt(d, s, ctx);
  at(d, "[data-start]", async (button) => {
    if (!requireAccount(ctx)) return;
    await start(ctx, s, reviewItem, button);
    d.close();
  });
}
function setChoices(root, ctx, onChange) {
  for (const holder of root.querySelectorAll("[data-pref]")) {
    for (const b of holder.querySelectorAll("[data-choice]"))
      b.onclick = () =>
        busy(b, async () => {
          const k = holder.dataset.pref;
          const v = b.dataset.choice;
          if (String(ctx[k]) === v) return;
          ctx[k] = k === "minutes" ? Number(v) : v;
          await onChange();
        });
  }
}
const coverNames = [
  "trattoria",
  "rail",
  "reading",
  "campus",
  "kyoto",
  "observatory",
];
const coverGroups = [
  ["food", "meal", "restaurant", "cafe", "trattoria", "shopping"],
  ["rail", "transport", "journey", "river", "directions", "future", "luggage"],
  [
    "reading",
    "book",
    "work-study",
    "teacher",
    "library",
    "mentor",
    "music",
    "skill",
  ],
  ["self60", "self120", "fit", "museum", "hotel", "methods"],
  ["park", "hometown", "weather", "place", "map", "sport", "walk"],
  ["research", "project", "challenge", "evidence", "device", "photo"],
];
function cover(s) {
  if (s.bannerUrl) return s.bannerUrl;
  let i = coverGroups.findIndex((ids) => ids.includes(s.topicId));
  if (i < 0) {
    const hash = Array.from(s.topicId || s.id).reduce(
      (h, c) => (Math.imul(31, h) + c.codePointAt(0)) >>> 0,
      0,
    );
    const choices = s.mode === "phd" ? [2, 3, 5, 4] : [0, 1, 2, 3, 4, 5];
    i = choices[hash % choices.length];
  }
  return "/art/" + coverNames[i] + ".webp";
}
// Home and library share the same short-lived in-memory scenario objects.
function catalog(ctx) {
  const cache = ctx.catalogCache, mode = ctx.mode;
  const hit = cache.get(mode);
  if (hit && Date.now() < hit.expires) return hit.request;
  const query = new URLSearchParams({mode, style: "guided", catalog: "true", unified: "true", summary: "true"});
  const request = api("/api/scenarios?" + query).then(items => {
    const entry = cache.get(mode);
    if (entry?.request === request) entry.items = items;
    return items;
  }).catch(error => {
    if (cache.get(mode)?.request === request) cache.delete(mode);
    throw error;
  });
  cache.set(mode, {request, expires: Date.now() + 45000});
  return request;
}
function availableTopics(ctx) {
  const cached = ctx.me?.authenticated && ctx.catalogCache.get(ctx.mode)?.items;
  return cached?.length ? cached : starterTopics.filter(topic => topic.mode === ctx.mode);
}
function topicSettings(ctx) {
  const d = modal(
    "练习设置",
    `<form id="deck-settings-form">
    <label>练习类别<select name="mode">${modeItems.map(([v, l]) => `<option value="${v}" ${v === ctx.mode ? "selected" : ""}>${esc(l)}</option>`).join("")}</select></label>
    <label data-duration>练习时长<select name="minutes">${durations.map(([v, l]) => `<option value="${v}" ${v === Number(ctx.minutes) ? "selected" : ""}>${l}</option>`).join("")}</select></label>
    <button class="btn primary" type="submit">应用设置</button></form>`,
  );
  const form = d.querySelector("form");
  form.onsubmit = (e) => {
    e.preventDefault();
    if (ctx.mode === form.elements.mode.value && ctx.minutes === Number(form.elements.minutes.value)) {
      d.close();
      return;
    }
    Object.assign(ctx, {
      mode: form.elements.mode.value,
      minutes: Number(form.elements.minutes.value),
    });
    d.close();
    void ctx.reload();
  };
}
function artButton(s) {
  return s.sourceType === "custom_practice" && !s.bannerUrl
    ? `<button type="button" class="btn secondary" data-make-art>${icon("spark")}生成专属封面</button><small class="fineprint">单独调用图像模型，成功后可重复使用。</small>`
    : "";
}
function connectArt(d, s, ctx) {
  const b = d.querySelector("[data-make-art]");
  if (!b) return;
  b.onclick = () =>
    busy(b, async () => {
      b.textContent = "正在绘制封面…";
      try {
        const next = await api(
          "/api/custom-topics/" + idPath(s.id) + "/banner",
          "POST",
        );
        Object.assign(s, next);
        if (d.open && d.contains(b)) {
          const img = d.querySelector("[data-detail-art]");
          if (img) img.src = cover(s);
          b.parentElement.replaceChildren(
            document.createTextNode("专属封面已保存"),
          );
        }
        if (ctx.redrawCover) ctx.redrawCover(s);
      } finally {
        if (b.isConnected) b.textContent = "生成专属封面";
      }
    });
}
function customTopic(ctx) {
  const d = modal(
    "自定义题目",
    `<form id="custom-form">
    <label>想练习什么场景？<textarea name="scene" required minlength="2" maxlength="600" rows="3" placeholder="比如，在罗马的餐厅说明我对坚果过敏，并请服务员推荐一道菜。"></textarea></label>
    <label>练习类别<select name="mode">${modeItems.map(([v, l]) => `<option value="${v}" ${v === ctx.mode ? "selected" : ""}>${esc(l)}</option>`).join("")}</select></label>
    <p class="fineprint">题目会保存在场景库，可另外生成专属封面。也可使用键盘听写。</p>
    <button class="btn primary" type="submit">${icon("spark")}生成题目</button><p data-custom-status role="status"></p></form>`,
  );
  const form = d.querySelector("form"),
    button = form.querySelector("[type=submit]"),
    status = form.querySelector("[data-custom-status]");
  const examples = {
    everyday: "比如，在罗马一家餐厅说明我对坚果过敏，请服务员推荐菜品。",
    ielts: "比如，描述一本改变了我想法的书，并讨论阅读习惯。",
    phd: "比如，面试官追问我的研究样本较小，想练习如何解释局限。",
  };
  const updateExample = () => {
    form.elements.scene.placeholder = examples[form.elements.mode.value];
  };
  form.elements.mode.onchange = updateExample;
  updateExample();
  form.onsubmit = (e) => {
    e.preventDefault();
    void busy(button, async () => {
      status.textContent = "正在为这个场景出题…";
      try {
        const s = await api("/api/custom-topics", "POST", {
          scene: form.elements.scene.value,
          mode: form.elements.mode.value,
          style: ctx.style,
        });
        ctx.catalogCache.delete(s.mode);
        if (!d.open || !d.contains(form)) return;
        ctx.mode = s.mode;
        ctx.chosenTopic = { id: s.id, mode: s.mode, opening };
        await ctx.reload();
        scenarioInfo(s, ctx);
      } catch (err) {
        status.textContent = err.message;
      }
    });
  };
}
// A sideways drag on the photo or a button must never activate its tap action.
function guardCardTaps(card) {
  let pointer, moved = false;
  card.addEventListener("pointerdown", e => {
    if (e.isPrimary && e.button === 0) {
      pointer = {id: e.pointerId, x: e.clientX, y: e.clientY};
      moved = false;
    }
  });
  card.addEventListener("pointermove", e => {
    if (e.pointerId === pointer?.id &&
        Math.hypot(e.clientX - pointer.x, e.clientY - pointer.y) > 12) moved = true;
  });
  card.addEventListener("pointercancel", () => { pointer = null; });
  card.addEventListener("pointerup", () => { pointer = null; });
  card.addEventListener("click", e => {
    if (moved && e.detail) {
      e.preventDefault();
      e.stopImmediatePropagation();
      moved = false;
    }
  }, true);
}
let opening = 0;
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) {
    opening++;
    document.querySelector(".deck-face")?.dispatchEvent(new Event("deck-open"));
  }
});

export async function dashboard(root, ctx) {
  if (!root.isConnected) return;
  let all = availableTopics(ctx);
  const today = () => new Intl.DateTimeFormat("zh-CN", {
    month: "long",
    day: "numeric",
    weekday: "short",
    timeZone: ctx.settings.timezone || "Asia/Shanghai",
  }).format(new Date());
  if (!all.length) {
    root.innerHTML = heading("今日练习", "") + empty("book", "暂无场景", "可以先创建一个想练习的场景。") +
      '<button class="btn primary" id="custom-topic">自定义题目</button>';
    at(root, "#custom-topic", () => customTopic(ctx));
    return;
  }
  const chosen = ctx.chosenTopic;
  const preferred = chosen?.opening === opening && chosen.mode === ctx.mode ? chosen : null;
  let index = preferred ? all.findIndex(topic => topic.id === preferred.id) : -1;
  if (index === -1) index = Math.floor(Math.random() * all.length);
  let s = all[index];
  function remember() {
    ctx.chosenTopic = {id: s.id, mode: s.mode, opening};
  }
  if (!preferred) remember();
  root.innerHTML = `<div class="today-heading"><h1>今日练习</h1><span class="dateline">${esc(today())}</span></div>
    <div class="deck"><div class="deck-leaf back" aria-hidden="true"></div><div class="deck-leaf middle" aria-hidden="true"></div><article class="deck-face" aria-label="今日题卡，点击随机换题" tabindex="0"></article></div>
    <div data-home-connection></div>
    <section class="home-library"><div class="section-title"><h2>场景库</h2><button id="custom-topic" class="new-topic">${icon("plus")}自定义题目</button></div>
    <div class="catalog-modes" data-pref="mode">${modeGroup(ctx)}</div><div class="tiles front-tiles"></div>
    <a class="all-topics" href="#/library">查看全部场景 ${icon("arrow")}</a></section>`;
  const card = root.querySelector(".deck-face");
  function showConnection() {
    const line = root.querySelector("[data-home-connection]");
    if (ctx.connecting) {
      line.replaceChildren();
    } else if (!ctx.me?.authenticated || !navigator.onLine) {
      line.innerHTML = `<button type="button" class="connect-line cover-connect">${icon("offline")}<span>已载入本机题库</span><b>连接练习室</b>${icon("chevron")}</button>
        ${navigator.userAgent.includes("SpeakFlowBundled/1") ? '<a class="textbtn device-connect" href="speakflow-device://settings">设备设置</a>' : ""}`;
      at(line, "button", () => ctx.connectAccount());
    } else if (!ctx.me.configured) {
      line.innerHTML = `<a class="connect-line cover-connect" href="#/settings/budget">${icon("key")}<span>实时语音需要 API Key</span><b>去配置</b>${icon("chevron")}</a>`;
    } else line.replaceChildren();
  }
  function updateTopicControls() {
    const favorite = card.querySelector("#fav");
    favorite.setAttribute("aria-pressed", String(!!s.favorite));
    favorite.setAttribute("aria-label", (s.favorite ? "取消收藏" : "收藏") + "当前题目");
    card.querySelector("[data-length-hint]").textContent = lengthHint(s, ctx.minutes);
  }
  function refreshCard() {
    if (!card.isConnected) return;
    const url = cover(s);
    card.innerHTML = `<img class="deck-photo" alt="" fetchpriority="high" src="${esc(url)}">
      <div class="deck-tools"><button id="cover-settings" class="cover-option" aria-label="练习设置">${icon("sliders")}${esc(label[s.mode])}</button>
      <button id="fav" class="cover-fav" aria-pressed="${!!s.favorite}" aria-label="${s.favorite ? "取消收藏" : "收藏"}当前题目">${icon("bookmark")}</button></div>
      <div class="deck-content"><button class="deck-time" id="preview-today" aria-label="查看当前题卡">${icon("clock")}<span data-length-hint>${esc(lengthHint(s, ctx.minutes))}</span><i></i>题卡 ${icon("chevron")}</button>
      <h2>${esc(s.titleZh)}</h2><p lang="en">${esc(s.openerEn)}</p>
      <div class="deck-actions"><button class="btn cover-start" id="start-today">${icon("mic")}开始练习</button>
      </div></div>`;
    at(card, "#start-today", async (button) => {
      if (!requireAccount(ctx)) return;
      await start(ctx, s, null, button);
    });
    at(card, "#preview-today", () => scenarioInfo(s, ctx));
    at(card, "#cover-settings", () => topicSettings(ctx));
    at(card, "#fav", async (button) => {
      if (!requireAccount(ctx)) return;
      const topic = s, favorite = !s.favorite;
      await api("/api/scenarios/" + idPath(topic.id) + "/favorite?catalog=true", "POST", {favorite});
      topic.favorite = favorite;
      if (s.id === topic.id && card.isConnected) {
        button.setAttribute("aria-pressed", String(favorite));
        button.setAttribute("aria-label", (favorite ? "取消收藏" : "收藏") + "当前题目");
      }
      const tile = root.querySelector('[data-fave="' + CSS.escape(topic.id) + '"]');
      if (tile) {
        tile.setAttribute("aria-pressed", String(favorite));
        tile.setAttribute("aria-label", (favorite ? "取消收藏" : "收藏") + "《" + topic.titleZh + "》");
        tile.classList.toggle("active", favorite);
      }
    });
  }
  function changeTopic() {
    if (all.length < 2) return;
    // Every alternative is equally likely. A tap always produces a different card.
    index = (index + 1 + Math.floor(Math.random() * (all.length - 1))) % all.length;
    s = all[index];
    remember();
    refreshCard();
    if (!matchMedia("(prefers-reduced-motion: reduce)").matches)
      card.animate(
        [
          { opacity: 0.78, transform: "translateY(4px)" },
          { opacity: 1, transform: "none" },
        ],
        { duration: 200, easing: "ease-out" },
      );
  }
  function showList() {
    const box = root.querySelector(".front-tiles");
    const topics = [];
    const candidates = all.filter((x) => x.topicId !== s.topicId);
    const seenArt = new Set([cover(s)]);
    for (const x of candidates) {
      if (seenArt.has(cover(x)) && x.sourceType !== "custom_practice") continue;
      if (!topics.some((y) => y.topicId === x.topicId)) topics.push(x);
      seenArt.add(cover(x));
    }
    for (const x of candidates)
      if (!topics.some((y) => y.topicId === x.topicId)) topics.push(x);
    box.innerHTML = topics.slice(0, 6).map(scenarioTile).join("");
    connectTiles(box, all, ctx, () => {
      refreshCard();
      showList();
    });
  }
  ctx.redrawCover = (updated) => {
    const same = all.find((x) => x.id === updated.id);
    if (same) Object.assign(same, updated);
    if (s.id === updated.id) Object.assign(s, updated);
    refreshCard();
    showList();
  };
  refreshCard();
  guardCardTaps(card);
  card.addEventListener("click", e => {
    if (!e.target.closest("button, a")) changeTopic();
  });
  card.addEventListener("keydown", e => {
    if (e.target === card && ["Enter", " "].includes(e.key)) {
      e.preventDefault();
      changeTopic();
    }
  });
  card.addEventListener("deck-open", () => {
    if (document.querySelector("#sheet[open]")) { remember(); return; }
    if (all.length > 1) changeTopic();
    else remember();
  });
  showList();
  at(root, "#custom-topic", () => { if (requireAccount(ctx)) customTopic(ctx); });
  setChoices(root, ctx, ctx.reload);
  ctx.syncHome = async () => {
    if (!root.isConnected) return;
    showConnection();
    root.querySelector(".dateline").textContent = today();
    updateTopicControls();
    if (!ctx.me?.authenticated || !navigator.onLine) return;
    try {
      const remote = await catalog(ctx);
      if (!root.isConnected || !ctx.me?.authenticated || !remote.length) return;
      const remoteIds = new Set(remote.map(topic => topic.id));
      all = [...remote, ...all.filter(topic => !remoteIds.has(topic.id) && topic.id === s.id)];
      const previousId = s.id;
      const desired = ctx.chosenTopic === preferred && preferred?.id;
      index = all.findIndex(topic => topic.id === (remoteIds.has(desired) ? desired : previousId));
      s = all[index];
      remember();
      if (s.id !== previousId || card.querySelector(".deck-photo").getAttribute("src") !== cover(s)) refreshCard();
      else updateTopicControls();
      showList();
    } catch {
      // The local cards remain available while personal content cannot refresh.
    }
  };
  await ctx.syncHome();
}
function connectTiles(box, all, ctx, redraw) {
  for (const b of box.querySelectorAll("[data-preview]"))
    b.onclick = () =>
      scenarioInfo(
        all.find((x) => x.id === b.dataset.preview),
        ctx,
      );
  for (const b of box.querySelectorAll("[data-fave]"))
    b.onclick = () =>
      busy(b, async () => {
        if (!requireAccount(ctx)) return;
        const x = all.find((s) => s.id === b.dataset.fave);
        await api(
          "/api/scenarios/" + idPath(x.id) + "/favorite?catalog=true",
          "POST",
          { favorite: !x.favorite },
        );
        x.favorite = !x.favorite;
        redraw();
      });
}

function scenarioTile(s) {
  const level = label[s.level] || "标准";
  const objective = s.objectives?.[0];
  const detail =
    objective && s.level !== "standard"
      ? level + " · " + objective
      : objective || level;
  return `<article class="scenario-tile"><button class="tile-main" data-preview="${esc(s.id)}"><img src="${esc(cover(s))}" alt="" width="76" height="80" loading="lazy"><span class="tile-copy"><small>${esc(detail)}</small><strong>${esc(s.titleZh)}</strong><span lang="en">${esc(s.openerEn)}</span></span></button><button class="iconbtn favorite ${s.favorite ? "active" : ""}" data-fave="${esc(s.id)}" aria-label="${s.favorite ? "取消收藏" : "收藏"}《${esc(s.titleZh)}》" aria-pressed="${!!s.favorite}">${icon("bookmark")}</button></article>`;
}
export async function library(root, ctx) {
  if (!root.isConnected) return;
  let all = availableTopics(ctx);
  root.innerHTML =
    heading(
      "场景库",
      "",
      `<button class="new-topic" id="custom-topic">${icon("plus")}自定义题目</button>`,
    ) +
    `<div class="library-toolbar"><div data-pref="mode">${modeGroup(ctx)}</div></div><div class="filter-row"><label class="searchbox">${icon("search")}<input id="search" type="search" aria-label="搜索场景" placeholder="搜索题目或训练目标"></label><button class="btn secondary" id="favorites-only" aria-pressed="${Boolean(ctx.favs)}">${icon("bookmark")}只看收藏</button></div><div class="catalog-title"><h2>练习题目</h2><span id="catalog-count" aria-live="polite"></span></div><div id="tiles" class="tiles"></div>`;
  const box = root.querySelector("#tiles");
  const search = root.querySelector("#search");
  search.value = ctx.search || "";
  const favOnly = root.querySelector("#favorites-only");
  function draw() {
    const q = search.value.trim().toLowerCase();
    const filtered = all.filter(
      (s) =>
        (!ctx.favs || s.favorite) &&
        [s.titleZh, s.openerEn, desc(s)].some((t) =>
          (t || "").toLowerCase().includes(q),
        ),
    );
    root.querySelector("#catalog-count").textContent =
      filtered.length + " 个场景";
    box.innerHTML = filtered.length
      ? filtered.map(scenarioTile).join("")
      : !q && ctx.favs
        ? empty(
            "bookmark",
            "还没有收藏的场景",
            "点题目右侧的书签，就能在这里找到它。",
          )
        : empty("search", "没有匹配的场景", "试试其他关键词或调整筛选条件。");
    connectTiles(box, all, ctx, draw);
  }
  at(root, "#custom-topic", () => { if (requireAccount(ctx)) customTopic(ctx); });
  ctx.redrawCover = (updated) => {
    const match = all.find((x) => x.id === updated.id);
    if (match) Object.assign(match, updated);
    draw();
  };
  favOnly.onclick = () => {
    ctx.favs = !ctx.favs;
    favOnly.setAttribute("aria-pressed", ctx.favs);
    draw();
  };
  search.oninput = () => {
    ctx.search = search.value;
    draw();
  };
  draw();
  setChoices(root, ctx, ctx.reload);
  if (!ctx.me?.authenticated || !navigator.onLine) return;
  try {
    const remote = await catalog(ctx);
    if (root.isConnected && ctx.me?.authenticated) {
      all = remote;
      draw();
    }
  } catch {
    // Browsing public cards and searching them does not require the account service.
  }
}
export async function queue(root, ctx) {
  const today = new Intl.DateTimeFormat("sv-SE", {
    timeZone: ctx.settings.timezone || "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(new Date());
  const [items, scenarios] = await Promise.all([
    api("/api/reviews"),
    api("/api/scenarios"),
  ]);
  root.innerHTML =
    heading("复习队列", "每次复盘最多保留三个练习重点。") +
    (items.length
      ? `<div class="review-grid">${items.map((x) => `<article class="panel"><div class="tile-top"><span class="topic-icon sage">${icon("retry")}</span><span class="subtle">到期 · ${esc(x.due_date)}</span></div><h2>${esc(skills[x.skill] || x.skill)}</h2><p>${esc(x.prompt)}</p><div class="actions"><button class="btn primary" data-same="${esc(x.id)}">原题复练</button><button class="btn secondary" data-transfer="${esc(x.id)}">换题练同一能力</button><button class="textbtn" data-done="${esc(x.id)}" ${x.due_date > today ? "disabled" : ""}>${icon("check")}${x.due_date > today ? "到期后可标记" : "标为已复习"}</button></div></article>`).join("")}</div>`
      : `<div class="panel">${empty("book", "复习队列还是空的", "完成练习并生成有原句证据的反馈后，就会在这里看到复习题。")}</div>`);
  for (const b of root.querySelectorAll("[data-same]"))
    b.onclick = () =>
      busy(b, async () => {
        const x = items.find((v) => v.id === b.dataset.same);
        const s = scenarios.find((v) => v.id === x.scenario_id);
        if (!s) throw new Error("找不到对应的场景版本。");
        scenarioInfo(s, ctx, x.id);
      });
  for (const b of root.querySelectorAll("[data-transfer]"))
    b.onclick = () =>
      busy(b, async () => {
        const s = await api(
          "/api/reviews/" + idPath(b.dataset.transfer) + "/transfer",
          "POST",
        );
        scenarioInfo(s, ctx);
      });
  for (const b of root.querySelectorAll("[data-done]"))
    b.onclick = () =>
      busy(b, async () => {
        await api(
          "/api/reviews/" + idPath(b.dataset.done) + "/complete",
          "POST",
        );
        await ctx.reload();
      });
}
export { start };
