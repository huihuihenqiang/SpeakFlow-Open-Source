import { api, esc } from "./common.js";

const cache = new Map();
let sheet, utterance;
function tappedWord(event) {
  const area = event.target.closest("[data-lookup]");
  if (!area || window.getSelection()?.toString()) return "";
  const x = event.clientX,
    y = event.clientY;
  const caret = document.caretPositionFromPoint?.(x, y);
  const fallback = !caret && document.caretRangeFromPoint?.(x, y);
  const node = caret?.offsetNode || fallback?.startContainer;
  const offset = caret?.offset ?? fallback?.startOffset;
  if (!node || node.nodeType !== Node.TEXT_NODE || !area.contains(node))
    return "";
  for (const match of node.textContent.matchAll(
    /[A-Za-z]+(?:[-'’][A-Za-z]+)*/g,
  )) {
    const end = match.index + match[0].length;
    if (offset < match.index || offset > end) continue;
    const range = new Range();
    range.setStart(node, match.index);
    range.setEnd(node, end);
    if (
      [...range.getClientRects()].some(
        (r) => x >= r.left && x <= r.right && y >= r.top && y <= r.bottom,
      )
    )
      return match[0];
  }
  return "";
}
function speak(word, status) {
  if (navigator.userAgent.includes("SpeakFlowAndroid/1")) {
    location.href = "speakflow-tts://say?word=" + encodeURIComponent(word);
    return;
  }
  const synth = window.speechSynthesis;
  const voice = synth
    ?.getVoices()
    .find((v) => v.localService && /^en(?:[-_]|$)/i.test(v.lang));
  if (!voice) {
    status.textContent =
      "设备未提供可用的本地英语声音。安装英语语音后可再点朗读。";
    return;
  }
  synth.cancel();
  utterance = new SpeechSynthesisUtterance(word);
  utterance.voice = voice;
  utterance.lang = voice.lang;
  utterance.onerror = (e) => {
    if (e.error !== "canceled" && e.error !== "interrupted")
      status.textContent = "设备朗读未成功，可点朗读重试。";
  };
  synth.speak(utterance);
}
export function enableDictionary() {
  window.speechSynthesis?.getVoices();
  document.addEventListener(
    "click",
    async (event) => {
      const word = tappedWord(event);
      if (!word) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      document.dispatchEvent(new Event("speakflow:wordlookup"));
      sheet?.close();
      const dialog = document.createElement("dialog");
      sheet = dialog;
      dialog.className = "word-sheet";
      dialog.setAttribute("aria-label", "英文单词释义");
      dialog.innerHTML = `<header><h2 lang="en">${esc(word)}</h2><button type="button" aria-label="关闭词典">×</button></header><div data-entry role="status">正在查词…</div><button type="button" class="btn secondary" data-say>朗读单词</button><p class="fineprint" data-speech role="status"></p>`;
      document.body.append(dialog);
      dialog.querySelector("header button").onclick = () => dialog.close();
      dialog.onclick = (e) => {
        const r = dialog.getBoundingClientRect();
        if (
          e.target === dialog &&
          (e.clientX < r.left ||
            e.clientX > r.right ||
            e.clientY < r.top ||
            e.clientY > r.bottom)
        )
          dialog.close();
      };
      dialog.onclose = () => {
        if (sheet === dialog) {
          sheet = null;
          window.speechSynthesis?.cancel();
        }
        dialog.remove();
      };
      dialog.showModal();
      const pronounce = () =>
        speak(word, dialog.querySelector("[data-speech]"));
      dialog.querySelector("[data-say]").onclick = pronounce;
      pronounce();
      const entry = dialog.querySelector("[data-entry]");
      const key = word.toLowerCase();
      try {
        let result = cache.get(key);
        if (!result) {
          result = await api(
            "/api/dictionary?word=" + encodeURIComponent(word),
          );
          if (cache.size >= 250) cache.delete(cache.keys().next().value);
          cache.set(key, result);
        }
        entry.innerHTML = `<p class="dict-ipa" lang="en">${esc(result.phonetic)}</p>${result.word !== key ? "<small>原形　" + esc(result.word) + "</small>" : ""}${result.meanings.map((m) => "<p>" + esc(m) + "</p>").join("")}${result.surfaceMeanings?.length ? "<small>当前词形</small>" + result.surfaceMeanings.map((m) => "<p>" + esc(m) + "</p>").join("") : ""}<small>ECDICT · 常见释义</small>`;
      } catch (err) {
        entry.textContent = err.message;
      }
    },
    true,
  );
  window.addEventListener("hashchange", () => sheet?.close());
}
