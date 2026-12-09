const status = document.querySelector("#status");
async function update() {
  if ("serviceWorker" in navigator) {
    const registration = await navigator.serviceWorker.register("/sw.js", {updateViaCache:"none"});
    await registration.update();
    const worker = registration.installing || registration.waiting || registration.active;
    if (!worker) throw new Error();
    await new Promise((resolve, reject) => {
      const timeout = setTimeout(() => reject(new Error()), 45000);
      function check() {
        if (!["activated","redundant"].includes(worker.state)) return;
        clearTimeout(timeout);
        worker.removeEventListener("statechange", check);
        if (worker.state === "activated") resolve();
        else reject(new Error());
      }
      worker.addEventListener("statechange", check);
      check();
    });
  }
  status.textContent = "更新检查已完成。";
  document.querySelector("#next").hidden = false;
}
update().catch(() => { status.textContent = "更新未完成。请检查网络，再刷新本页重试。"; });
