import { guideList, checkMicrophone } from "./mic-permission.js";
import { editProjectKey } from "./key-editor.js";
import {
  api,
  pageRead,
  showPageReads,
  esc,
  icon,
  notice,
  confirmAction,
  busy,
  at,
  toast,
  heading,
  selection,
  clearShelf,
  loadShelf,
  modal,
  empty,
} from "./common.js";
const subtabs = [
  ["budget", "API 与额度"],
  ["prefs", "练习偏好"],
  ["profile", "面试资料"],
  ["data", "数据与安装"],
];
const fld = (id, label, content, help = "") =>
  `<div class="field"><label for="s-${id}">${esc(label)}</label>${content}${help ? `<small>${esc(help)}</small>` : ""}</div>`;
const sel = (id, options, value) =>
  `<select id="s-${id}" name="${id}">${options.map(([v, l]) => `<option value="${esc(v)}" ${String(v) === String(value) ? "selected" : ""}>${esc(l)}</option>`).join("")}</select>`;
const inp = (id, type, value, more = "") =>
  `<input name="${id}" id="s-${id}" type="${type}" value="${esc(value)}" ${more}>`;
const settingsForm = (title, fields) =>
  `<form id="settings-form" class="panel settings-form"><h2>${esc(title)}</h2>${fields}<div class="actions"><button class="btn primary" type="submit">保存设置</button></div></form>`;
function onSave(root, ctx, read) {
  const form = root.querySelector("#settings-form");
  form.onsubmit = (e) => {
    e.preventDefault();
    busy(form.querySelector("button[type=submit]"), async () => {
      const vals = await read(Object.fromEntries(new FormData(form)));
      if (Object.entries(vals).every(([key, value]) => ctx.settings[key] === value)) {
        toast("设置已保存。");
        return;
      }
      const res = await api("/api/settings", "PATCH", vals);
      Object.assign(ctx.settings, res);
      if (vals.minutes) ctx.minutes = vals.minutes;
      toast("设置已保存。");
    });
  };
}
function preferences(root, ctx) {
  const s = ctx.settings,
    voiceNames = {
      vesper: "Vesper · 英式男声",
      halo: "Halo · 英式女声",
      meridian: "Meridian · 北美男声",
      gleam: "Gleam · 北美女声",
      pearl: "Pearl · 澳洲女声",
      quartz: "Quartz · 澳洲女声",
      ripple: "Ripple · 澳洲男声",
      willow: "Willow · 爱尔兰女声",
      stone: "Stone · 爱尔兰男声",
      beacon: "Beacon · 菲律宾男声",
      delta: "Delta · 美国南部女声",
      cinder: "Cinder · 美国南部男声",
    };
  const vo = (ctx.me.voices || ["vesper", "meridian"]).map((v) => [
    v,
    voiceNames[v] || v,
  ]);
  root.innerHTML = settingsForm(
    "教练与练习",
    `<div class="form-grid">
 ${fld("voice", "教练音色", sel("voice", vo, s.voice))}
 ${fld(
   "accent",
   "口音倾向",
   sel(
     "accent",
     [
       ["voice", "跟随所选音色"],
       ["british", "英式"],
       ["american", "美式"],
     ],
     s.accent,
   ),
 )}
 ${fld(
   "pace",
   "表达速度",
   sel(
     "pace",
     [
       ["slow", "慢一点"],
       ["normal", "自然"],
       ["brisk", "轻快"],
     ],
     s.pace,
   ),
 )}
 ${fld(
   "captions",
   "点开球体时的字幕",
   sel(
     "captions",
     [
       ["both", "双方字幕"],
       ["ai", "只看教练"],
     ],
     s.captions === "ai" ? "ai" : "both",
   ),
   "入场隐藏，点球展开，上滑收起。",
 )}
 ${fld(
   "minutes",
   "默认练习时长",
   sel(
     "minutes",
     [
       [5, "5 分钟"],
       [10, "10 分钟"],
       [20, "20 分钟"],
     ],
     s.minutes,
   ),
 )}
 ${fld(
   "level",
   "练习难度",
   sel(
     "level",
     [
       ["foundation", "基础"],
       ["standard", "标准"],
       ["challenge", "进阶"],
     ],
     s.level,
   ),
 )}
 ${fld(
   "intensity",
   "interview 提问风格",
   sel(
     "intensity",
     [
       ["friendly", "友好"],
       ["standard", "标准"],
       ["probing", "深入追问"],
     ],
     s.intensity,
   ),
 )}
 ${fld("timezone", "每日计划时区", inp("timezone", "text", s.timezone, 'required maxlength="80" placeholder="Asia/Shanghai"'))}
 ${fld("interval_days", "复习间隔（天）", inp("interval_days", "text", (s.interval_days || [1, 3, 7]).join(", "), "required"), "以逗号分隔，例如 1, 3, 7。")}
 </div>${fld("vocabulary", "个人词表", `<textarea id="s-vocabulary" name="vocabulary" rows="3" maxlength="4000" placeholder="每行一个术语">${esc((s.vocabulary || []).join("\n"))}</textarea>`, "用于医学术语、论文题目和模型名称。")}
 ${ctx.me.voice_samples ? `<div class="voice-preview"><button type="button" class="btn secondary" data-listen>${icon("headphone")}试听所选音色</button><audio id="sample" preload="none" controls hidden></audio><small>OpenAI 官方音色样本</small></div>` : ""}`,
  );
  const picker = root.querySelector("#s-voice"),
    preview = root.querySelector(".voice-preview");
  if (preview) {
    const updateSample = () => {
      preview.querySelector("audio").pause();
      preview.querySelector("audio").hidden = true;
      preview.hidden = !ctx.me.voice_samples[picker.value];
    };
    picker.addEventListener("change", updateSample);
    updateSample();
  }
  at(root, "[data-listen]", async () => {
    const a = root.querySelector("audio");
    const file = ctx.me.voice_samples[root.querySelector("#s-voice").value];
    if (!file) throw new Error("该音色暂无试听片段。");
    a.src = file;
    a.hidden = false;
    await a.play();
  });
  onSave(root, ctx, (raw) => {
    const days = raw.interval_days
      .split(/[,，\s]+/)
      .filter(Boolean)
      .map(Number);
    if (!days.length || days.some((n) => !Number.isInteger(n) || n < 1))
      throw new Error("复习间隔须为正整数。");
    return {
      ...raw,
      minutes: Number(raw.minutes),
      interval_days: days,
      vocabulary: raw.vocabulary
        .split("\n")
        .map((x) => x.trim())
        .filter(Boolean),
    };
  });
}
const statusLabels = {
  confirmed: "已确认",
  draft: "待确认",
  preliminary: "初步观察",
};
function factEditor(
  f = { text: "", source: "个人填写", status: "draft", allowed: false },
) {
  return `<fieldset class="fact" data-id="${esc(f.id || "")}" data-version="${esc(f.version || "")}"><div class="fact-head"><legend>资料条目</legend><button class="iconbtn destructive" data-remove type="button" aria-label="移除这条资料">${icon("trash")}</button></div><label>事实或初步观察<textarea required data-value="text" rows="2" maxlength="2000" placeholder="例如，描述一项你亲自完成的工作">${esc(f.text)}</textarea></label><div class="form-grid"><label>来源<input data-value="source" value="${esc(f.source)}" required maxlength="300"></label><label>状态<select data-value="status">${Object.entries(
    statusLabels,
  )
    .map(
      ([v, l]) =>
        `<option value="${v}" ${v === f.status ? "selected" : ""}>${l}</option>`,
    )
    .join(
      "",
    )}</select></label></div><label class="checkline"><input type="checkbox" data-value="allowed" ${f.allowed ? "checked" : ""}>允许教练在面试中使用</label></fieldset>`;
}
async function profile(root, ctx) {
  const fs = await pageRead("/api/facts");
  root.innerHTML = `<form id="profile-form" class="panel settings-form"><h2>面试资料</h2><p>可填写教育背景、项目贡献、结果或导师资料。只有你确认并允许使用的条目会进入练习；初步观察保留“正在验证”的标记。</p><div id="facts">${fs.map(factEditor).join("")}</div><div class="actions"><button type="button" class="btn secondary" data-add>${icon("plus")}添加条目</button><button type="submit" class="btn primary">保存资料</button></div></form>`;
  const holder = root.querySelector("#facts");
  holder.onclick = (e) => {
    const b = e.target.closest("[data-remove]");
    if (b) b.closest(".fact").remove();
  };
  at(root, "[data-add]", () => {
    holder.insertAdjacentHTML("beforeend", factEditor());
    holder.lastElementChild.querySelector("textarea").focus();
  });
  const form = root.querySelector("form");
  form.onsubmit = (e) => {
    e.preventDefault();
    busy(form.querySelector("[type=submit]"), async () => {
      const facts = Array.from(holder.children).map((el) => {
        const o = {};
        if (el.dataset.id) {
          o.id = el.dataset.id;
          o.version = Number(el.dataset.version);
        }
        for (const f of el.querySelectorAll("[data-value]"))
          o[f.dataset.value] =
            f.type === "checkbox" ? f.checked : f.value.trim();
        return o;
      });
      await api("/api/facts", "PUT", { facts });
      toast("面试资料已保存。");
      await ctx.reload();
    });
  };
}
function dollars(value) {
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    minimumFractionDigits: 2,
    maximumFractionDigits: 4,
  }).format(value || 0);
}
async function budget(root, ctx) {
  await showPageReads(root, ["/api/usage", "/api/openai-key"],
    (u, keyStatus) => renderBudget(root, ctx, u, keyStatus),
    "form:focus-within, details[open], [aria-busy=true]");
}
function renderBudget(root, ctx, u, keyStatus) {
  ctx.me.configured = keyStatus.configured;
  const s = ctx.settings;
  const snapshot = u.account_credit;
  const reference = !snapshot && s.credit_reference;
  const available = Math.max(
    0,
    u.budget_usd - u.estimated_usd - u.reserved_usd - u.buffer_usd,
  );
  const checked = snapshot
    ? new Date(snapshot.checked_at * 1000).toLocaleString("zh-CN", {
        timeZone: s.timezone,
      })
    : "";
  root.innerHTML =
    `<section class="panel balance-panel">
      <span class="inline-label">${reference ? "账单截图中的余额 · 待确认" : "账户余额 · 本应用估算"}</span>
      <h2 data-credit-value>${snapshot ? esc(dollars(snapshot.remaining_usd)) : reference ? esc(dollars(reference.amount_usd)) : "设置起始余额"}</h2>
      <p>${snapshot ? "上次校准 " + esc(checked) + " · " + esc(dollars(snapshot.amount_usd)) + "。校准后本应用已计入 " + esc(dollars(snapshot.change_usd)) + "。" : reference ? esc(reference.note) : "填入一次账单余额，之后会随本应用的使用自动扣减。"}</p>
      ${reference ? `<button class="btn secondary" type="button" data-use-reference>确认金额并开始估算</button>` : ""}
      <details><summary>${snapshot ? "重新校准余额" : reference ? "填写其他金额" : "填写余额"}</summary>
      <form data-credit><label for="account-credit">已核对的账户余额（美元）</label>
      <input id="account-credit" type="number" min="0" max="1000000000" step="any" required>
      <button class="btn secondary" type="submit">保存余额</button>
      ${snapshot || reference ? '<button type="button" class="textbtn" data-clear-credit>清除记录</button>' : ""}</form></details>
      <p class="fineprint">项目 Key 无法同步官方余额。切换账户、充值、赠额到期或在其他应用消费后，请重新校准。</p>
    </section>
    <section class="key-panel"><span class="key-seal">${icon("key")}</span><div><h2>OpenAI API Key</h2><p>${keyStatus.source === "saved" ? "已保存在服务器" : keyStatus.source === "environment" ? "已由部署环境配置" : "还未连接你的 OpenAI 项目"}</p></div><div class="key-actions"><button class="btn secondary" type="button" data-key-edit>${keyStatus.configured ? "更换" : "添加 Key"}</button>${keyStatus.source === "saved" ? '<button class="textbtn destructive" type="button" data-key-delete>移除</button>' : ""}</div></section>
    <section class="panel"><span class="inline-label">本应用本期可用预算 · 估算</span><h2>${esc(dollars(available))}</h2>
    <p>从预算 ${esc(dollars(u.budget_usd))} 扣除本期用量、待结算预留和安全缓冲。</p></section>` +
    `<section class="panel usage-summary"><div><span class="inline-label">本应用记录／估算</span><h2>${esc(dollars(u.estimated_usd))}<small> USD</small></h2><p>本期起始 ${esc(String(u.period_start).slice(0, 10))} · 下期起始 ${esc(String(u.period_end).slice(0, 10))}</p></div><div><span class="status-pill">${u.unsettled ? "有用量待确认" : "已记录"}</span><p>预留 ${esc(dollars(u.reserved_usd))}</p></div></section>` +
    settingsForm(
      "账期与额度",
      `<div class="form-grid">${fld("budget_usd", "每月预算（美元）", inp("budget_usd", "number", s.budget_usd, 'min="0" step=".01" required'))}${fld("cycle_day", "每期起始日", inp("cycle_day", "number", s.cycle_day, 'min="1" max="31" step="1" required'), "每月按所选日期开始新账期。")}</div><p class="fineprint">服务端为关闭和未结算调用预留额度。静音期间连接仍可能计费；暂停会请求关闭语音会话。出题、复盘与自定义配图另行计量。</p><p class="fineprint">安全缓冲 ${esc(dollars(u.buffer_usd))} · 费率更新 ${esc(u.price_updated)} <a class="textbtn" href="https://developers.openai.com/api/docs/pricing" target="_blank" rel="noopener noreferrer">官方定价</a></p>`,
    );
  const editKey = root.querySelector("[data-key-edit]");
  editKey.onclick = () => {
    editProjectKey(keyStatus, ctx.reload);
  };
  at(root, "[data-key-delete]", async () => {
    if (
      !(await confirmAction(
        "移除已保存的 API Key？",
        "如果部署环境配置了密钥，应用会恢复使用它。",
        "移除 Key",
      ))
    )
      return;
    const result = await api("/api/openai-key", "DELETE");
    ctx.me.configured = result.configured;
    toast("已移除保存的 API Key。");
    await ctx.reload();
  });
  const creditForm = root.querySelector("[data-credit]");
  async function saveCredit(button, value) {
    await busy(button, async () => {
      Object.assign(
        ctx.settings,
        await api("/api/account-credit", "PUT", { amount_usd: value }),
      );
      await ctx.reload();
    });
  }
  const useReference = root.querySelector("[data-use-reference]");
  if (useReference)
    useReference.onclick = () => saveCredit(useReference, reference.amount_usd);
  creditForm.onsubmit = (e) => {
    e.preventDefault();
    saveCredit(
      creditForm.querySelector('[type="submit"]'),
      creditForm.querySelector("input").valueAsNumber,
    );
  };
  const clear = creditForm.querySelector("[data-clear-credit]");
  if (clear) clear.onclick = () => saveCredit(clear, null);
  onSave(root, ctx, (raw) => ({
    budget_usd: Number(raw.budget_usd),
    cycle_day: Number(raw.cycle_day),
  }));
}
function dataPanel(root, ctx) {
  const offline = loadShelf();
  root.innerHTML = `<section class="panel"><h2>麦克风权限</h2><p>在桌面打开的这个窗口里直接检查，授权后即可用于练习。</p><button class="btn secondary" data-test-mic>检查麦克风</button><p data-mic-status role="status"></p><details data-mic-guide><summary>在哪里打开权限？</summary>${guideList()}</details></section>
 <section class="panel"><h2>导出与清理</h2><p>JSON 包含你的个人资料、练习、文字转录、复盘及用量记录。应用默认不保存原始录音。</p><div class="actions"><a class="btn secondary" href="/api/export" download="speakflow-records.json">${icon("download")}导出完整记录</a><button class="textbtn destructive" data-purge>${icon("trash")}删除所有个人记录</button></div></section>
 ${offline ? `<section class="panel"><h2>已保存的离线题卡</h2><p>${esc(offline.title)}</p><button class="btn secondary" data-clear>移除离线题卡</button></section>` : ""}
 <section class="panel"><h2>添加到手机桌面</h2><p>在安卓 Chrome 中用 HTTPS 打开应用，点右上角 ⋮ 菜单，然后选择“安装应用”或“添加到主屏幕”。选项名称可能因设备而异。</p>${ctx.installEvent ? `<button class="btn secondary" data-install>${icon("phone")}安装 SpeakFlow</button>` : ""}</section>
 <section class="panel"><h2>登录状态</h2>${offline ? "<p>退出会清除当前设备保存的离线题卡。</p>" : ""}<button class="btn secondary" data-signout>${icon("logout")}退出登录</button></section>`;
  at(root, "[data-test-mic]", async () => {
    const guide = root.querySelector("[data-mic-guide]");
    const status = root.querySelector("[data-mic-status]");
    guide.open = !(await checkMicrophone(status));
  });
  at(root, "[data-install]", async () => {
    await ctx.installEvent.prompt();
    await ctx.installEvent.userChoice;
    ctx.installEvent = null;
    await ctx.reload();
  });
  at(root, "[data-clear]", async () => {
    clearShelf();
    await ctx.reload();
  });
  at(root, "[data-signout]", ctx.logout);
  at(root, "[data-purge]", async () => {
    if (
      !(await confirmAction(
        "删除所有个人记录？",
        "此操作会永久删除练习、转录、反馈和个人资料。建议先导出备份。",
        "永久删除",
      ))
    )
      return;
    await api("/api/records", "DELETE", { confirm: "DELETE" });
    ctx.catalogCache.clear();
    ctx.chosenTopic = null;
    clearShelf();
    toast("个人记录已删除。");
    ctx.go("/history");
  });
}
export async function settings(root, ctx, section = "budget") {
  if (!subtabs.some(([v]) => v === section)) section = "budget";
  root.innerHTML =
    heading("我的", "", navigator.userAgent.includes("SpeakFlowWorkspace/1")
      ? '<a class="btn secondary" href="speakflow-device://settings">设备设置</a>' : "") +
    selection("设置栏目", subtabs, section, "settings-tabs") +
    '<div class="settings-body"></div>';
  for (const b of root.querySelectorAll("[data-choice]"))
    b.onclick = () => ctx.go("/settings/" + b.dataset.choice);
  const content = root.querySelector(".settings-body");
  if (section === "prefs") preferences(content, ctx);
  else if (section === "profile") await profile(content, ctx);
  else if (section === "budget") await budget(content, ctx);
  else dataPanel(content, ctx);
}
