// Serial capture helpers: photo / PDF upload (server reads text, barcodes, QR) and live camera barcode scan.
// Markup: <div data-scan-scope> ... <textarea data-scan-target> ... <div class="scan-tools"></div> ... </div>
// Optional: data-scan-qty="<css selector of the qty input>" on the scope, to auto-fill the right number.
(function () {
  const PRODUCT_CODES = ["ean_13", "ean_8", "upc_a", "upc_e"];

  function scopeOf(el) { return el.closest("[data-scan-scope]"); }
  function targetOf(scope) { return scope.querySelector("[data-scan-target]"); }
  function current(t) { return t.value.split(/[\s,;]+/).map((s) => s.trim().toUpperCase()).filter(Boolean); }
  function needed(scope) {
    const sel = scope.getAttribute("data-scan-qty");
    const q = sel ? scope.querySelector(sel) : null;
    const qty = q ? parseInt(q.value || "1", 10) : 1;
    return Math.max(qty - current(targetOf(scope)).length, 0);
  }
  function add(scope, serial) {
    const t = targetOf(scope);
    const list = current(t);
    serial = serial.trim().toUpperCase();
    if (!serial || list.includes(serial)) return false;
    if (t.tagName === "INPUT") { t.value = serial; } else { list.push(serial); t.value = list.join("\n"); }
    t.dispatchEvent(new Event("change")); t.dispatchEvent(new Event("input"));
    return true;
  }
  function results(scope) {
    let box = scope.querySelector(".scan-results");
    if (!box) {
      box = document.createElement("div");
      box.className = "scan-results";
      scope.querySelector(".scan-tools").after(box);
    }
    return box;
  }
  function show(scope, data, fileName) {
    const box = results(scope);
    const cands = data.candidates || [];
    const head = document.createElement("div");
    head.className = "muted";
    head.textContent = `${fileName}: ${cands.length ? cands.length + " possible serial(s) - tap to add" : "no serial found"}` +
      (data.errors && data.errors.length ? ` (${data.errors.join("; ")})` : "");
    box.appendChild(head);
    let autoLeft = needed(scope);
    cands.forEach((c) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "chip" + (c.exists ? " chip-warn" : "");
      b.title = `${c.source}${c.exists ? " - already in the system" : ""}`;
      b.textContent = `${c.serial}${c.exists ? " (exists)" : ""}`;
      b.onclick = () => { if (add(scope, c.serial)) b.classList.add("chip-on"); };
      box.appendChild(b);
      if (!c.exists && c.confidence >= 0.7 && autoLeft > 0 && add(scope, c.serial)) {
        b.classList.add("chip-on"); autoLeft -= 1;
      }
    });
  }
  async function upload(scope, files) {
    for (const f of files) {
      const fd = new FormData();
      fd.append("file", f);
      results(scope).insertAdjacentHTML("beforeend", `<div class="muted scan-wait">Reading ${f.name}...</div>`);
      try {
        const r = await fetch("/serials/read", { method: "POST", body: fd });
        const data = await r.json();
        scope.querySelectorAll(".scan-wait").forEach((n) => n.remove());
        show(scope, data, f.name);
      } catch (e) {
        scope.querySelectorAll(".scan-wait").forEach((n) => n.remove());
        show(scope, { candidates: [], errors: ["upload failed"] }, f.name);
      }
    }
  }
  async function camera(scope) {
    if (!("BarcodeDetector" in window)) {
      alert("Live scanning works in Chrome / Edge on Android and some desktops. Use 'Photo / PDF' instead.");
      return;
    }
    const overlay = document.createElement("div");
    overlay.className = "scan-overlay";
    overlay.innerHTML = '<video playsinline muted></video><div class="scan-msg">Point at the serial-number barcode or QR</div>' +
      '<div class="scan-found"></div><button type="button">Done</button>';
    document.body.appendChild(overlay);
    const video = overlay.querySelector("video");
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" } });
    } catch (e) { overlay.remove(); alert("Camera not available: " + e.message); return; }
    video.srcObject = stream; await video.play();
    const detector = new BarcodeDetector();
    let running = true;
    const stop = () => { running = false; stream.getTracks().forEach((t) => t.stop()); overlay.remove(); };
    overlay.querySelector("button").onclick = stop;
    const tick = async () => {
      if (!running) return;
      try {
        for (const code of await detector.detect(video)) {
          if (PRODUCT_CODES.includes(code.format)) continue; // product barcode, same on every unit
          let v = code.rawValue.trim();
          const m = v.match(/(?:S\/?N|SERIAL|SERVICE TAG)\s*[:#]?\s*([A-Z0-9-]{5,30})/i);
          if (m) v = m[1];
          if (/^[A-Za-z0-9-]{5,30}$/.test(v) && add(scope, v)) {
            overlay.querySelector(".scan-found").textContent = "Added " + v.toUpperCase();
            if (navigator.vibrate) navigator.vibrate(80);
            if (needed(scope) === 0 && scope.getAttribute("data-scan-qty")) { stop(); return; }
          }
        }
      } catch (e) { /* frame not ready */ }
      setTimeout(tick, 250);
    };
    tick();
  }
  document.addEventListener("click", (ev) => {
    const btn = ev.target.closest("[data-scan]");
    if (!btn) return;
    const scope = scopeOf(btn);
    if (btn.dataset.scan === "camera") camera(scope);
    if (btn.dataset.scan === "photo") {
      const inp = document.createElement("input");
      inp.type = "file"; inp.multiple = true; inp.accept = "image/*,application/pdf";
      inp.onchange = () => upload(scope, inp.files);
      inp.click();
    }
  });
  window.scanToolsHTML = '<button type="button" class="small secondary" data-scan="photo">Photo / PDF of serial</button> ' +
    '<button type="button" class="small secondary" data-scan="camera">Scan barcode with camera</button>';
  function fill() { document.querySelectorAll(".scan-tools:empty").forEach((d) => { d.innerHTML = window.scanToolsHTML; }); }
  document.addEventListener("DOMContentLoaded", fill);
  new MutationObserver(fill).observe(document.documentElement, { childList: true, subtree: true });
})();
