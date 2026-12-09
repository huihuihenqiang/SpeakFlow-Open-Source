// Permission prompts belong to the current origin and opening context. Browsers
// expose no portable link to the OS permission screen.
export function microphoneGuide() {
  const standalone = matchMedia("(display-mode: standalone)").matches || navigator.standalone;
  const agent = navigator.userAgent;
  const policy = document.permissionsPolicy || document.featurePolicy;
  if (window.top !== window && policy?.allowsFeature?.("microphone") === false)
    return ["在预览菜单选择「在浏览器中打开」，让 SpeakFlow 单独占一个标签页。", "在新页面点「检查麦克风」或开始练习，按系统提示允许。"];
  if (agent.includes("SpeakFlowAndroid/1")) {
    return ["长按 SpeakFlow 图标 → 应用信息 → 权限 → 麦克风 → 仅在使用中允许。也可以从 App 的设备设置进入系统权限。",
      "已授权却无法收音时，请检查系统快捷设置中的麦克风访问开关，并结束正在使用麦克风的通话。",
      "实时练习页如果显示「使用 Android 系统录音」，点按后将改用手机的录音接口继续同一场语音。"];
  }
  if (/Android/i.test(agent)) {
    const browser = /EdgA/.test(agent) ? "Edge" : /Firefox/.test(agent) ? "Firefox" : /SamsungBrowser/.test(agent) ? "三星浏览器" : "安装时使用的浏览器";
    return [
      standalone ? "长按桌面上的 SpeakFlow 图标 → 应用信息（ⓘ）→ 权限 → 麦克风 → 仅在使用时允许。" : "点地址栏旁的站点信息 → 权限 → 麦克风 → 允许。",
      "如果列表里没有 SpeakFlow，在手机「设置 → 应用」里找到" + browser + "，打开它的麦克风权限。如果权限已开，再检查快捷设置里的「麦克风访问」总开关。",
      "如果用 Chrome 安装，还可在 Chrome 的「设置 → 网站设置 → 麦克风」中找到本站，将它改为允许。回到桌面的 SpeakFlow 重试。",
    ];
  }
  if (/iPhone|iPad|iPod/.test(agent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1))
    return [
      "从主屏幕打开 SpeakFlow，点「检查麦克风」或练习页的「重新请求麦克风」。出现系统询问时选「允许」。",
      "若系统没有询问，打开「设置 → 隐私与安全性 → 麦克风」。若列有 SpeakFlow 或使用的浏览器，打开它的开关。",
      "也可以在 Safari 单独打开同一网址，在地址栏的页面菜单 → 网站设置 → 麦克风中选「询问」或「允许」，然后从 Safari 开始练习。",
    ];
  return ["点浏览器地址栏旁的网站信息图标，打开「权限」并允许麦克风。", "系统隐私设置也要允许该浏览器使用麦克风。回到练习室重试。"];
}

export function guideList() {
  const [first, ...other] = microphoneGuide();
  return "<p>" + first + "</p><details class='mic-alternatives'><summary>找不到这个入口？</summary><ul>" +
    other.map(step => "<li>" + step + "</li>").join("") + "</ul></details>";
}

// A permission check stays on-device and releases every track on resolution,
// including when a slow OS prompt returns after the user has left this screen.
export async function checkMicrophone(status) {
  if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
    status.textContent = "请在支持麦克风的浏览器中通过 HTTPS 打开练习室。";
    return false;
  }
  status.textContent = "请在系统询问时允许使用麦克风。";
  try {
    const stream = await navigator.mediaDevices.getUserMedia({audio: true});
    stream.getTracks().forEach(track => track.stop());
    status.textContent = "麦克风可用，检查已结束。";
    return true;
  } catch (e) {
    status.textContent = e.name === "NotFoundError" ? "没有找到麦克风，请检查设备后重试。"
      : e.name === "NotReadableError" ? "暂时无法读取麦克风，请检查设备是否被占用。"
      : "当前入口尚未获准使用麦克风，请按下面的步骤设置后重试。";
    return false;
  }
}
