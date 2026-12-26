// @ts-check
(function () {
  const vscode = acquireVsCodeApi();
  const statusEl = document.getElementById("status");
  let saveTimer = null;

  /** [data-path] taşıyan her alanı config'ten gelen değerle doldurur. */
  function fill(cfg) {
    document.querySelectorAll("[data-path]").forEach((el) => {
      const path = el.getAttribute("data-path");
      const value = path.split(".").reduce((o, k) => (o == null ? undefined : o[k]), cfg);
      if (el.type === "checkbox") el.checked = !!value;
      else el.value = value === undefined || value === null ? el.getAttribute("data-default") || "" : value;
    });
  }

  function setStatus(text, cls) {
    statusEl.textContent = text;
    statusEl.className = "status" + (cls ? " " + cls : "");
  }

  function sendChange(el) {
    const path = el.getAttribute("data-path");
    const type = el.getAttribute("data-type") || "string";
    let value;
    if (el.type === "checkbox") value = el.checked;
    else if (type === "number") value = el.value === "" ? undefined : Number(el.value);
    else value = el.value;
    vscode.postMessage({ type: "set", path, value });
  }

  document.addEventListener("input", (e) => {
    const el = e.target;
    if (!el.matches || !el.matches("[data-path]")) return;
    setStatus("Kaydediliyor…", "saving");
    clearTimeout(saveTimer);
    saveTimer = setTimeout(() => sendChange(el), 350);
  });
  document.addEventListener("change", (e) => {
    const el = e.target;
    if (el.matches && el.matches('input[type="checkbox"][data-path]')) sendChange(el);
  });

  document.querySelectorAll("[data-browse]").forEach((btn) => {
    btn.addEventListener("click", () => {
      vscode.postMessage({ type: "browse", targetPath: btn.getAttribute("data-browse"), filters: btn.getAttribute("data-filters") || "" });
    });
  });

  const ciBtn = document.getElementById("runCi");
  if (ciBtn) ciBtn.addEventListener("click", () => {
    document.getElementById("ciResult").textContent = "Çalışıyor…";
    vscode.postMessage({ type: "runCi" });
  });

  const startBtn = document.getElementById("quickStart");
  if (startBtn) startBtn.addEventListener("click", () => vscode.postMessage({ type: "start" }));
  const buildBtn = document.getElementById("quickBuild");
  if (buildBtn) buildBtn.addEventListener("click", () => vscode.postMessage({ type: "build" }));

  function triggerPackage() {
    const resEl = document.getElementById("packageResult");
    if (resEl) resEl.textContent = "Derleniyor ve paketleniyor… (çıktı panelini izleyebilirsiniz)";
    const locked = !!(document.getElementById("pkgLocked") && document.getElementById("pkgLocked").checked);
    vscode.postMessage({ type: "package", locked });
  }
  const pkgBtn = document.getElementById("runPackage");
  if (pkgBtn) pkgBtn.addEventListener("click", triggerPackage);
  const quickPkgBtn = document.getElementById("quickPackage");
  if (quickPkgBtn) quickPkgBtn.addEventListener("click", triggerPackage);
  const openOutBtn = document.getElementById("openOutput");
  if (openOutBtn) openOutBtn.addEventListener("click", () => vscode.postMessage({ type: "openOutput" }));

  window.addEventListener("message", (event) => {
    const msg = event.data;
    if (msg.type === "init") {
      fill(msg.config);
      if (msg.platform) {
        const pEl = document.getElementById("platformInfo");
        if (pEl) pEl.value = `${msg.platform.os} (${msg.platform.arch}) → ${msg.platform.ext}`;
      }
      setStatus("Yüklendi");
    }
    else if (msg.type === "saved") setStatus("Kaydedildi ✓", "saved");
    else if (msg.type === "saveError") setStatus("Kaydedilemedi: " + msg.message, "");
    else if (msg.type === "browsed") { const el = document.querySelector(`[data-path="${msg.targetPath}"]`); if (el) { el.value = msg.value; sendChange(el); } }
    else if (msg.type === "ciResult") document.getElementById("ciResult").textContent = msg.message;
    else if (msg.type === "packageResult") {
      const resEl = document.getElementById("packageResult");
      if (resEl) resEl.textContent = msg.message;
    }
  });

  vscode.postMessage({ type: "ready" });
})();
