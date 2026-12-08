/* Concierge chat widget. Talks to the ChatGateway at CONCIERGE_CHAT.endpoint with a
   publishable key; the gateway returns a signed conversation handle in X-Chat-Handle,
   which is kept in sessionStorage so a reload resumes the conversation. */
(function () {
  "use strict";
  const cfg = window.CONCIERGE_CHAT || {};
  const STORE = "concierge-chat-handle";
  const store = {
    get() { try { return sessionStorage.getItem(STORE); } catch (e) { return null; } },
    set(v) { try { v ? sessionStorage.setItem(STORE, v) : sessionStorage.removeItem(STORE); } catch (e) {} },
  };

  const side = cfg.position === "left" ? "left" : "right";
  const color = cfg.color || "#F72A72";
  const css = document.createElement("style");
  /* Its own palette, not the page's: this widget is meant to be pasted onto a
     site that has never heard of these tokens. It borrows --font-body where
     one exists and falls back to the system stack where it does not. */
  css.textContent = `
    .cc { --cc-surface: #181a28; --cc-raised: #222436; --cc-fg: #f0f0f4; --cc-muted: #a0a0aa;
      --cc-line: rgba(255,255,255,.12);
      font-family: var(--font-body, ui-sans-serif, system-ui, sans-serif); }
    @media (prefers-color-scheme: light) {
      .cc { --cc-surface: #fff; --cc-raised: #F3F4F6; --cc-fg: #1A1A18; --cc-muted: #737371;
        --cc-line: rgba(7,12,45,.12); }
    }
    .cc-bubble { position: fixed; bottom: 20px; ${side}: 20px; width: 56px; height: 56px;
      border-radius: 50%; border: 0; background: ${color}; color: #fff; cursor: pointer;
      display: grid; place-items: center;
      box-shadow: 0 1px 2px rgb(0 0 0 / .3), 0 8px 24px rgb(0 0 0 / .28);
      transition: transform .18s ease, filter .18s ease; }
    .cc-bubble:hover { transform: translateY(-2px); filter: brightness(1.08); }
    .cc-panel { position: fixed; bottom: 88px; ${side}: 20px; width: min(368px, calc(100vw - 40px));
      height: min(480px, calc(100vh - 128px)); display: none; flex-direction: column;
      background: var(--cc-surface); color: var(--cc-fg); border-radius: 14px; overflow: hidden;
      font-size: 15px; line-height: 1.5;
      box-shadow: 0 1px 2px rgb(0 0 0 / .3), 0 12px 32px rgb(0 0 0 / .32); }
    .cc-panel.open { display: flex; }
    .cc-head { background: ${color}; color: #fff; padding: 13px 16px; font-weight: 600;
      letter-spacing: -0.01em; }
    .cc-log { flex: 1; overflow-y: auto; padding: 14px; display: flex; flex-direction: column; gap: 9px; }
    .cc-msg { max-width: 85%; padding: 9px 13px; border-radius: 13px; white-space: pre-wrap; }
    .cc-assistant { background: var(--cc-raised); align-self: flex-start;
      border-bottom-left-radius: 4px; }
    .cc-user { background: ${color}; color: #fff; align-self: flex-end;
      border-bottom-right-radius: 4px; }
    .cc-note { color: var(--cc-muted); font-size: 13px; align-self: center; }
    .cc-form { display: flex; border-top: 1px solid var(--cc-line); background: var(--cc-surface); }
    .cc-form input { flex: 1; border: 0; padding: 13px 14px; font: inherit; outline: none;
      background: none; color: var(--cc-fg); }
    .cc-form input::placeholder { color: var(--cc-muted); }
    .cc-form button { border: 0; background: none; color: ${color}; font: inherit; font-weight: 600;
      padding: 0 16px; cursor: pointer; }
    .cc-form button:hover { filter: brightness(1.12); }`;
  document.head.appendChild(css);

  const bubble = Object.assign(document.createElement("button"), { className: "cc cc-bubble" });
  bubble.innerHTML = '<svg width="26" height="26" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">' +
    '<path d="M4 4h16a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H9l-5 4v-4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z"/></svg>';
  bubble.setAttribute("aria-label", cfg.title || "Chat");
  const panel = document.createElement("section");
  panel.className = "cc cc-panel";
  panel.innerHTML = '<div class="cc-head"></div><div class="cc-log" aria-live="polite"></div>' +
    '<form class="cc-form"><input name="m" autocomplete="off" placeholder="Type a message" aria-label="Message">' +
    '<button type="submit">Send</button></form>';
  panel.querySelector(".cc-head").textContent = cfg.title || "Chat";
  document.body.append(panel, bubble);
  const log = panel.querySelector(".cc-log");
  const form = panel.querySelector("form");

  function show(role, text) {
    const el = document.createElement("div");
    el.className = "cc-msg cc-" + role;
    el.textContent = text;
    log.appendChild(el);
    log.scrollTop = log.scrollHeight;
    return el;
  }

  async function call(body) {
    const handle = store.get();
    if (handle) body.handle = handle;
    const resp = await fetch(cfg.endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: "Bearer " + cfg.key },
      body: JSON.stringify(body),
    });
    const minted = resp.headers.get("X-Chat-Handle");
    if (minted) store.set(minted);
    const data = JSON.parse(await resp.text()); // a slow turn starts with keepalive whitespace
    if (!resp.ok) throw Object.assign(new Error(data.error || resp.status), { status: resp.status });
    if (data.error) throw new Error(data.error.message || "chat error"); // JSON-RPC error under HTTP 200
    return data;
  }

  async function open() {
    if (log.childElementCount) return;
    if (store.get()) {
      try {
        const { messages } = await call({ method: "log" });
        messages.forEach((m) => show(m.role, m.content));
        if (messages.length) return;
      } catch (e) { store.set(null); } // expired or unknown handle: start over
    }
    const note = show("note", "Connecting...");
    try {
      const { greeting } = await call({ method: "start" });
      note.remove();
      if (greeting) show("assistant", greeting);
    } catch (e) { note.textContent = "Chat is unavailable right now."; }
  }

  bubble.addEventListener("click", () => { panel.classList.toggle("open"); if (panel.classList.contains("open")) open(); });
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const text = form.m.value.trim();
    if (!text) return;
    form.m.value = "";
    show("user", text);
    const pending = show("note", "...");
    try {
      const data = await call({ message: text });
      pending.remove();
      show("assistant", (data.result && data.result.response) || "(no reply)");
    } catch (e) {
      pending.textContent = e.status === 429 ? "Too many messages. Try again in a minute." : "Message failed. Try again.";
    }
  });
})();
