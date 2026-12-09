import {
  api,
  pageRead,
  showPageReads,
  esc,
  idPath,
  icon,
  label,
  notice,
  busy,
  at,
  toast,
  heading,
  metadata,
  shortDate,
  empty,
  modal,
  confirmAction,
} from "./common.js";
import { start } from "./practice-home.js";
const condition = (a) => [
  label[a.status],
  a.assisted ? "使用过辅助" : null,
  a.interrupted ? "有中断" : null,
].filter(Boolean).join(" · ");
export async function history(root, ctx) {
  await showPageReads(root, ["/api/attempts?summary=true"],
    items => renderHistory(root, ctx, items), ".revealed, [aria-busy=true]");
}
function renderHistory(root, ctx, items) {
  const groups = new Map();
  const tz = ctx.settings.timezone || "Asia/Shanghai";
  const dates = new Intl.DateTimeFormat("zh-CN", {
    timeZone: tz,
    year: "numeric",
    month: "long",
    day: "numeric",
  });
  const times = new Intl.DateTimeFormat("zh-CN", {
    timeZone: tz,
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
  for (const item of items) {
    const date = dates.format(new Date(item.created_at * 1000));
    if (!groups.has(date)) groups.set(date, []);
    groups.get(date).push(item);
  }
  function entry(a) {
    const ended = a.status === "finished";
    const title = esc(a.scenario?.titleZh || "口语练习");
    const review = "/review/" + idPath(a.id);
    const action = ended ? "查看复盘" : "查看详情";
    const modeIcon = a.mode === "phd" ? "cap" : a.mode === "everyday" ? "compass" : "mic";
    return `<div class="swipe-record" data-record="${esc(a.id)}">
      <button class="swipe-delete" aria-label="删除《${title}》" tabindex="-1">${icon("trash")}删除</button>
      <div class="record-entry">
        <button class="row-action" data-record-detail data-go="${review}" aria-label="${action}《${title}》">
          <span class="record-meta"><span class="record-symbol" data-mode="${esc(a.mode)}">${icon(modeIcon)}</span>
            ${esc(label[a.mode])}<time datetime="${new Date(a.created_at * 1000).toISOString()}">${times.format(new Date(a.created_at * 1000))}</time></span>
          <b class="record-title">${title}</b>
          <span class="record-bottom"><span>${esc(condition(a))}</span>
            <span class="record-state">${action} ${icon("chevron")}</span></span>
        </button>
        <button class="record-delete-visible" data-record-delete aria-label="删除《${title}》">${icon("trash")}</button>
      </div></div>`;
  }
  const emptyHistory = `<div class="empty-page"><img src="/art/book.webp" alt="">${empty("history", "还没有练习记录", "完成第一次练习后，可在这里回看你的表达。")}<button class="btn primary" data-go="/today">前往今日练习${icon("arrow")}</button></div>`;
  root.innerHTML =
    heading(
      "练习记录",
      "",
      `<button class="btn secondary" data-go="/queue">${icon("retry")}复习队列</button>`,
    ) +
    (items.length
      ? `<div class="record-list"><p class="record-gesture visually-hidden">点开查看记录。也可向左滑动并点删除。</p>${[...groups].map(([date, group]) => `<section class="record-day"><div class="record-date"><h2>${esc(date)}</h2><span>${group.length} 场</span></div>${group.map(entry).join("")}</section>`).join("")}</div>`
      : emptyHistory);
  for (const wrap of root.querySelectorAll(".swipe-record")) {
    const row = wrap.querySelector(".record-entry"),
      remove = wrap.querySelector(".swipe-delete");
    let down = null,
      suppressClick = false;
    function open(reveal) {
      wrap.classList.toggle("revealed", reveal);
      remove.tabIndex = reveal ? 0 : -1;
      row.style.removeProperty("--slide");
    }
    row.addEventListener("pointerdown", (e) => {
      if (!e.isPrimary || e.button !== 0) return;
      down = {
        x: e.clientX,
        y: e.clientY,
        initial: wrap.classList.contains("revealed") ? -78 : 0,
      };
      suppressClick = false;
    });
    row.addEventListener("pointermove", (e) => {
      if (!down) return;
      const x = e.clientX - down.x,
        y = e.clientY - down.y;
      if (!down.dragging && Math.abs(y) > 10 && Math.abs(y) > Math.abs(x)) {
        down = null;
        return;
      }
      if (
        !down.dragging &&
        Math.abs(x) > 10 &&
        Math.abs(x) > 1.4 * Math.abs(y)
      ) {
        down.dragging = true;
        row.setPointerCapture(e.pointerId);
      }
      if (down.dragging) {
        row.style.setProperty(
          "--slide",
          Math.max(-78, Math.min(0, down.initial + x)) + "px",
        );
        suppressClick = true;
      }
    });
    row.addEventListener("pointercancel", () => {
      down = null;
      row.style.removeProperty("--slide");
    });
    row.addEventListener("pointerup", (e) => {
      if (down?.dragging) open(down.initial + e.clientX - down.x < -38);
      down = null;
    });
    row.addEventListener(
      "click",
      (e) => {
        if (suppressClick || wrap.classList.contains("revealed")) {
          e.preventDefault();
          e.stopPropagation();
          if (!suppressClick) open(false);
          suppressClick = false;
        }
      },
      true,
    );
    row.addEventListener("keydown", (e) => {
      if (e.key === "ArrowLeft" || e.key === "Delete") {
        e.preventDefault();
        open(true);
        remove.focus();
      }
    });
    async function eraseRecord() {
      const result = await deleteRecord("/api/attempts/" + idPath(wrap.dataset.record));
      if (!wrap.isConnected) return;
      const day = wrap.closest(".record-day");
      wrap.remove();
      const count = day.querySelectorAll(".swipe-record").length;
      if (count) day.querySelector(".record-date > span").textContent = count + " 场";
      else day.remove();
      if (!root.querySelector(".record-day"))
        root.querySelector(".record-list").outerHTML = emptyHistory;
      if (pendingClose(result)) toast("记录已删除，服务端仍在确认语音关闭。");
    }
    remove.onclick = () => busy(remove, eraseRecord);
    at(wrap, "[data-record-delete]", async () => {
      if (await confirmRemoval()) await eraseRecord();
    });

  }
}
async function deleteRecord(endpoint) {
  try {
    return await api(endpoint, "DELETE");
  } catch (error) {
    if (error.status !== 404) throw error;
    // Another tab or device may have removed this record since the list loaded.
    await pageRead("/api/attempts?summary=true", {force:true});
    return {deleted:true};
  }
}
function confirmRemoval() {
  return confirmAction("删除这次练习？","本次转录、回答尝试和复盘将一并移除。如有语音连接，也会请求关闭。");
}
function pendingClose(result) {
  return ["creating","active","closing","unconfirmed"].includes(result.session_status);
}
function evidenceLinks(ids) {
  return (ids || [])
    .map(
      (id, i) =>
        `<button class="ref" type="button" data-ref="${esc(id)}">${icon("message")}${ids.length > 1 ? "原句 " + (i + 1) : "查看原句"}</button>`,
    )
    .join("");
}
const skillLabel = {
  coherence: "组织与连贯",
  vocabulary: "词汇",
  grammar: "语法",
  language: "英语表达",
  research_communication: "研究沟通",
};
function feedbackBody(fb) {
  const strength = fb.strengths || [],
    p = fb.priorities || [];
  return `<div class="feedback-grid">
 ${p.length ? `<section><h2 class="outside-title">下次可以这样说</h2><div class="priorities">${p.map((it) => `<article class="panel"><div class="quote-pair"><div class="original"><span class="skill">你的原句</span><blockquote lang="en">${esc(it.original)}</blockquote></div><div class="rewrite"><span>自然改写</span><p lang="en">${esc(it.improvedEn)}</p></div></div><p><strong>${esc(skillLabel[it.skill] || it.skill)} · </strong>${esc(it.explanationZh)}</p><div class="source-tools">${evidenceLinks(it.evidenceSegmentIds)}${it.retryPromptEn ? `<details><summary>重说任务</summary><p lang="en">${esc(it.retryPromptEn)}</p></details>` : ""}</div></article>`).join("")}</div></section>` : ""}
 ${strength.length ? `<section class="panel strength"><div class="section-title"><h2>做得好的地方</h2>${icon("check")}</div>${strength.map((s) => `<div class="strength-entry"><blockquote lang="en">${esc(s.original)}</blockquote><p><strong>${esc(skillLabel[s.skill] || s.skill)} · </strong>${esc(s.textZh)}</p></div>${evidenceLinks(s.evidenceSegmentIds)}`).join("")}</section>` : ""}
 <section class="panel"><h2>发音观察</h2><p>${fb.pronunciation?.assessed ? esc(fb.pronunciation.basis) : "本次未评估发音。"}</p>${(fb.pronunciation?.observations || []).map((o) => `<p>${esc(o)}</p>`).join("")}</section>
 ${fb.nextPractice?.objective ? `<section class="panel next-practice"><h2>下一次练习</h2><p>${esc(fb.nextPractice.objective)}</p><button class="btn secondary" data-redo>再练这个场景 ${icon("arrow")}</button></section>` : ""}</div>`;
}
const playback = {
  generated: "已生成",
  not_played: "已屏蔽 · 未播放",
  interrupted: "输出被打断",
  playback_uncertain: "播放范围未确认",
  delivery_uncertain: "可能未送达",
  uncertain: "状态未确认",
};
function transcriptRows(parts) {
  return parts.length
    ? parts
        .map(
          (p) =>
            `<article class="segment" data-segment="${esc(p.id)}"><div><b>${p.role === "user" ? "你" : "教练"}</b>${p.role === "assistant" || p.playback === "delivery_uncertain" ? `<small>${esc(playback[p.playback] || "播放范围未确认")}</small>` : ""}${p.text !== p.original ? "<small>已校订</small>" : ""}</div><p lang="en">${esc(p.text)}</p>${p.text !== p.original ? `<details><summary>原始转录</summary><p lang="en">${esc(p.original)}</p></details>` : ""}${p.role === "user" ? `<button class="textbtn" data-edit="${esc(p.id)}">校订识别文字</button>` : ""}</article>`,
        )
        .join("")
    : empty("message", "还没有转录片段", "练习时收到的真实转录会保存在这里。");
}
const answerCondition = {
  independent: "独立作答",
  assisted: "使用过提示或辅助",
  example: "使用过示例",
};
function answerRows(answers) {
  if (!answers.length) return '<p class="subtle">尚无可对照的用户表达。</p>';
  return answers
    .map(
      (a) =>
        `<article class="segment"><div><b>第 ${esc(a.index)} 次回答</b><small>${esc(answerCondition[a.condition] || "辅助情况未记录")}</small></div><p lang="en">${esc(a.question)}</p><blockquote lang="en">${esc(a.text)}</blockquote></article>`,
    )
    .join("");
}
export async function review(root, ctx, id, generate, closeStatus) {
  const endpoint = "/api/attempts/" + idPath(id);
  const [a, parts, fb, hist] = await Promise.all([
    api(endpoint),
    api(endpoint + "/transcript"),
    api(endpoint + "/feedback"),
    api(endpoint + "/answers"),
  ]);
  const ended = a.status === "finished";
  closeStatus = hist.closeStatus || closeStatus;
  let practiceAction;
  if (ended) {
    practiceAction = '<button class="btn primary" data-generate>生成复盘</button>';
  } else if (hist.liveLeaseActive) {
    practiceAction = '<p>语音连接仍在使用或正在关闭。</p><button class="btn secondary" data-check-lease>刷新连接状态</button>';
  } else {
    practiceAction = `<button class="btn primary" data-resume data-go="/live/${idPath(a.id)}">${a.status === "ready" ? "开始练习" : "继续练习"}</button>`;
  }
  root.innerHTML =
    `<button class="textbtn back-link" data-back-to="/history">${icon("back")}返回</button>` +
    heading(ended ? "练后复盘" : "练习详情", "") +
    `<section class="panel review-intro"><div class="review-scenario">${metadata(a)}<h2>${esc(a.scenario?.titleZh || "口语练习")}</h2><p>${esc(condition(a))} · ${esc(shortDate(a, ctx.settings))}</p></div></section>
 ${closeStatus === "pending" ? notice("本机语音已停止，服务端关闭与最终用量待确认。") : closeStatus === "estimated" ? notice("旧会话已回收，最终用量待核对。") : closeStatus === "expired" ? notice("旧会话的服务商时限已过，最终状态与用量仍待核对。") : ""}
 ${a.delivery_uncertain ? notice("练习曾中断，离线前的半句话可能未送达。记录只显示已收到的文字。") : ""}
 ${fb?.evidenceChanged ? `<section class="panel"><h2>转录已更新</h2><p>以下复盘保留生成时的原句。相关复习卡已暂缓，可使用最新文字重新生成。</p><button class="btn secondary" data-update>用最新文字更新复盘</button><div aria-live="polite" id="update-status"></div></section>` : ""}
 <div id="report">${fb ? feedbackBody(fb) : `<section class="panel"><h2>${ended ? "练习反馈" : "本次练习"}</h2><p>${ended ? "使用本次转录生成有原句依据的复盘。" : "本次进度已保存，结束整场练习后可以生成复盘。"}</p>${practiceAction}<div id="feedback-status" aria-live="polite"></div></section>`}</div>
 <details class="panel"><summary>练习统计</summary><div class="metrics"><div class="metric"><b>${Math.floor((a.elapsed_seconds || 0) / 60)}<small>分</small> ${Math.floor((a.elapsed_seconds || 0) % 60)}<small>秒</small></b><span>课程用时</span></div><div class="metric"><b>${esc(a.retry_count || 0)}</b><span>问题重说</span></div><div class="metric"><b>${esc(a.assistance_count || 0)}</b><span>辅助次数</span></div></div></details>
 <details class="panel"><summary><span>回答与重练对照</span></summary><h3>本次回答</h3>${answerRows(hist.answers)}${hist.related.length ? `<label for="compare-attempt">同场景的其他练习</label><select id="compare-attempt"><option value="">选择一次练习</option>${hist.related.map((r) => `<option value="${esc(r.id)}">${esc(shortDate(r, ctx.settings))} · ${esc(condition(r))}</option>`).join("")}</select><div id="other-answers" aria-live="polite"></div>` : ""}</details>
 <details class="panel transcript-panel"><summary><span>${icon("message")}完整转录</span><small>${parts.length} 段</small></summary><div id="segments">${transcriptRows(parts)}</div></details>
 <div class="actions record-actions"><button class="btn secondary" data-redo>${icon("retry")}整场重练</button>${fb ? `<a class="btn secondary" href="${endpoint}/feedback.md" download>${icon("download")}导出 Markdown</a>` : ""}<button class="textbtn destructive" data-delete>${icon("trash")}删除练习</button></div>`;
  at(root, "[data-check-lease]", () => ctx.reload());
  const select = root.querySelector("#compare-attempt");
  if (select)
    select.onchange = async () => {
      const target = select.value,
        box = root.querySelector("#other-answers");
      box.innerHTML = "";
      if (!target) return;
      try {
        const other = await api("/api/attempts/" + idPath(target) + "/answers");
        if (select.value === target) box.innerHTML = answerRows(other.answers);
      } catch (e) {
        if (select.value === target) box.innerHTML = notice(e.message);
      }
    };
  const panel = root.querySelector(".transcript-panel");
  for (const b of root.querySelectorAll("[data-redo]"))
    b.onclick = () => busy(b, () => start(ctx, a.scenario));
  for (const b of root.querySelectorAll("[data-ref]"))
    b.onclick = () => {
      panel.open = true;
      const node = Array.from(root.querySelectorAll("[data-segment]")).find(
        (n) => n.dataset.segment === b.dataset.ref,
      );
      if (node) {
        panel.querySelector(".return-to-note")?.remove();
        const back = document.createElement("button");
        back.className = "textbtn return-to-note";
        back.textContent = "返回这条反馈";
        node.append(back);
        back.onclick = () => {
          back.remove();
          b.focus({ preventScroll: true });
          b.scrollIntoView({ block: "center" });
        };
        back.focus({ preventScroll: true });
        node.scrollIntoView({ block: "center" });
        node.classList.add("highlight");
        setTimeout(() => node.classList.remove("highlight"), 1800);
      } else toast("找不到对应的证据片段。");
    };
  for (const b of root.querySelectorAll("[data-edit]"))
    b.onclick = () => {
      const p = parts.find((x) => x.id === b.dataset.edit);
      const d = modal(
        "校订识别文字",
        `<form><label>原始转录</label><blockquote lang="en">${esc(p.original)}</blockquote><label for="correction">修订文字</label><textarea required maxlength="4000" rows="4" id="correction">${esc(p.text)}</textarea><div class="actions"><button class="btn primary" type="submit">保存修订</button></div></form>`,
      );
      d.querySelector("form").onsubmit = (e) => {
        e.preventDefault();
        busy(d.querySelector("[type=submit]"), async () => {
          await api(endpoint + "/transcript/" + idPath(p.id), "PATCH", {
            text: d.querySelector("textarea").value.trim(),
          });
          d.close();
          await ctx.reload();
        });
      };
    };
  at(root, "[data-delete]", async () => {
    if (await confirmRemoval()) {
      const result = await deleteRecord(endpoint);
      if (pendingClose(result)) toast("记录已删除，服务端仍在确认语音关闭。");
      ctx.go("/history");
    }
  });
  at(root, "[data-update]", async () => {
    const box = root.querySelector("#update-status");
    box.innerHTML = notice("正在使用最新文字更新复盘…");
    try {
      await api(endpoint + "/feedback?use_corrections=true", "POST");
      if (root.isConnected) await ctx.reload();
    } catch (e) {
      box.innerHTML = notice(e.message);
    }
  });
  const btn = root.querySelector("[data-generate]");
  async function generateFeedback() {
    const status = root.querySelector("#feedback-status");
    status.innerHTML = notice("正在根据真实转录生成反馈…");
    try {
      await api(endpoint + "/feedback", "POST");
      if (root.isConnected) await ctx.reload();
    } catch (e) {
      if (status.isConnected) status.innerHTML = notice(e.message);
    }
  }
  if (btn) btn.onclick = () => busy(btn, generateFeedback);
  if (generate && ended && !fb && root.isConnected) {
    ctx.go("/review/" + idPath(id), { replace: true, silent: true });
    if (btn) await busy(btn, generateFeedback);
  }
}
