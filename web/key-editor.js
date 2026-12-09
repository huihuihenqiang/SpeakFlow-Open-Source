import { api, busy, icon, modal, toast } from "./common.js";

export function editProjectKey(status, saved) {
  if (!window.isSecureContext) {
    toast("请使用 HTTPS 或本机地址打开练习室后添加 Key。");
    return;
  }
  const dialog = modal(
    status.source === "none" ? "添加 API Key" : "更换 API Key",
    `<form id="api-key-form" method="post" autocomplete="off"><label for="api-key">OpenAI 项目 API Key</label><input id="api-key" type="password" autocomplete="off" autocorrect="off" autocapitalize="none" spellcheck="false" maxlength="1024" placeholder="sk-…" required aria-describedby="key-hint"><p class="fineprint" id="key-hint">保存到这台应用服务器后即可使用。模型权限会在练习时验证。</p><a class="textbtn key-origin" href="https://platform.openai.com/api-keys" rel="noopener noreferrer" target="_blank">前往 OpenAI 创建 Key ↗</a><p class="form-message" role="alert"></p><button type="submit" class="btn primary">${icon("lock")}保存 Key</button></form>`,
  );
  const form = dialog.querySelector("form"),
    field = form.querySelector("input");
  dialog.addEventListener(
    "close",
    () => {
      field.value = "";
    },
    { once: true },
  );
  form.onsubmit = (e) => {
    e.preventDefault();
    busy(form.querySelector("button"), async () => {
      const key = field.value.trim();
      field.value = "";
      try {
        const result = await api("/api/openai-key", "PUT", { key });
        window.dispatchEvent(
          new CustomEvent("key-configured", { detail: result.configured }),
        );
        dialog.close();
        toast("API Key 已保存在服务器。");
        await saved(result);
      } catch (error) {
        form.querySelector('[role="alert"]').textContent = error.message;
        field.focus();
      }
    });
  };
}
