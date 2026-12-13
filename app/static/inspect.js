// Runs inside the app shown in the Sandboxes page's Browser view (app/api/webui.py puts it into the app's pages, nowhere
// else). Tells the page around it what a browser's own tools would show: the address, the console, failed and finished
// requests. Takes back / forward / reload from its toolbar. Outside a frame it does nothing.
(() => {
  if (window.parent === window || window.__loopsmith) return;
  window.__loopsmith = true;
  const post = (kind, data) => window.parent.postMessage({ loopsmith: kind, ...data }, "*");
  const text = (v) => {
    if (typeof v === "string") return v;
    if (v instanceof Error) return v.stack || String(v);
    try { return JSON.stringify(v) ?? String(v); } catch { return String(v); }
  };
  const log = (lvl, msg) => post("log", { lvl, t: Date.now() / 1000, msg: String(msg).slice(0, 2000) });

  for (const [name, lvl] of [["log", "info"], ["info", "info"], ["debug", "info"], ["warn", "warn"], ["error", "error"]]) {
    const own = console[name].bind(console);
    console[name] = (...a) => { own(...a); log(lvl, a.map(text).join(" ")); };
  }
  const file = (u) => String(u || "").split("/").pop().split("?")[0];
  addEventListener("error", (e) => {
    if (e.target && e.target !== window) log("error", `Failed to load ${e.target.src || e.target.href || e.target.tagName}`);
    else log("error", `${e.message}${e.filename ? `  (${file(e.filename)}:${e.lineno})` : ""}`);
  }, true);
  addEventListener("unhandledrejection", (e) => log("error", `Unhandled promise rejection: ${text(e.reason)}`));

  const path = (u) => { try { const x = new URL(u, location.href); return x.origin === location.origin ? x.pathname + x.search : x.href; } catch { return String(u); } };
  const request = (method, url, status, start) => log(status && status < 400 ? "net" : "error",
    `${method.toUpperCase()} ${path(url)}  ${status || "failed"}  ${Math.round(performance.now() - start)} ms`);
  const ownFetch = window.fetch;
  window.fetch = async function (input, init) {
    const start = performance.now(), method = init?.method || input?.method || "GET", url = input?.url || input;
    try {
      const r = await ownFetch.apply(this, arguments);
      request(method, url, r.status, start);
      return r;
    } catch (e) { if (e?.name !== "AbortError") request(method, url, 0, start); throw e; }
  };
  const open = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function (method, url) {
    let start = performance.now();
    this.addEventListener("loadstart", () => { start = performance.now(); }, { once: true });
    this.addEventListener("loadend", () => request(String(method), url, this.status, start), { once: true });
    return open.apply(this, arguments);
  };

  const nav = window.navigation;  // knows this frame's own history; history.back() could leave the page around it
  const here = () => post("page", { path: location.pathname + location.search + location.hash, title: document.title,
    back: !!nav?.canGoBack, forward: !!nav?.canGoForward });
  nav?.addEventListener("currententrychange", () => setTimeout(here));
  addEventListener("popstate", here);
  addEventListener("pageshow", here);
  addEventListener("message", (e) => {
    if (e.source !== window.parent) return;
    if (e.data?.loopsmith === "reload") location.reload();
    if (e.data?.loopsmith === "back" && nav?.canGoBack) nav.back();
    if (e.data?.loopsmith === "forward" && nav?.canGoForward) nav.forward();
  });
  here();
})();
