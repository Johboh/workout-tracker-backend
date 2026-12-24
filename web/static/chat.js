"use strict";
/* Chat panel: talks to /chat (server-sent events) and keeps conversations in /chats. Not shown when
   the server has no AI provider. */

(() => {
  const $c = (s) => document.querySelector(s);
  const EXAMPLES = [
    "How did my training go this week?",
    "How has my Romanian Deadlift progressed?",
    "Which exercises have stalled lately?",
    "Compare my rowing pace this month with last month",
    "Am I training all muscle groups evenly?",
  ];
  const chat = {id: null, config: null, busy: false, messages: []};
  const fmtWhen =
      new Intl.DateTimeFormat("en-GB", {day: "numeric", month: "short", hour: "2-digit", minute: "2-digit"});

  function esc(s) {
    return String(s ?? "").replace(
        /[&<>"']/g, (ch) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;", "'": "&#39;"}[ch]));
  }
  function md(text) {
    if (typeof marked === "undefined" || typeof DOMPurify === "undefined") return esc(text).replace(/\n/g, "<br>");
    return DOMPurify.sanitize(marked.parse(text || "", {gfm: true, breaks: true}));
  }

  // ---------- open / close ----------

  async function open(id) {
    await chat.ready;
    $c("#chat-panel").hidden = false;
    document.body.classList.add("chat-open");
    if (id !== undefined) loadChat(id);
    else if (!chat.loaded) loadChat(localStorage.getItem("chat-id"));
    setTimeout(() => $c("#chat-input").focus(), 50);
  }
  function close() {
    $c("#chat-panel").hidden = true;
    document.body.classList.remove("chat-open");
    if (location.hash.startsWith("#chat")) history.replaceState(null, "", location.pathname + location.search);
  }

  // ---------- rendering ----------

  function botHtml(m) {
    const tools = (m.tools || []).map((t) => `<div>${esc(t)}</div>`).join("");
    return (tools ? `<div class="tools">${tools}</div>` : "") + (m.text ? `<div class="md">${md(m.text)}</div>` : "") +
        (m.error ? `<div class="err">${esc(m.error)}</div>` : "");
  }

  function renderMessages() {
    const body = $c("#chat-body");
    if (!chat.messages.length) {
      body.innerHTML =
          `<div class="chat-empty">Ask anything about your workouts. The model looks up what it needs in your
        training data, and each lookup is shown above its answer.</div>
        <div class="chips-row">${
              EXAMPLES.map((q) => `<button class="ask-chip" type="button">${esc(q)}</button>`).join("")}</div>`;
      body.querySelectorAll(".ask-chip").forEach((b) => {
        b.onclick = () => send(b.textContent);
      });
      return;
    }
    body.innerHTML = chat.messages
                         .map(
                             (m) => m.role === "user" ? `<div class="msg user">${esc(m.text)}</div>` :
                                                        `<div class="msg bot">${botHtml(m)}</div>`)
                         .join("");
    body.scrollTop = body.scrollHeight;
  }

  function setTitle(t) { $c("#chat-chat-title").textContent = t || ""; }

  // ---------- chats ----------

  async function loadChat(id) {
    chat.loaded = true;
    showList(false);
    chat.id = null;
    chat.messages = [];
    setTitle("");
    if (id) {
      try {
        const res = await fetch(`/chats/${encodeURIComponent(id)}`);
        if (res.ok) {
          const c = await res.json();
          chat.id = c.id;
          chat.messages = c.messages;
          setTitle(c.title);
        }
      } catch { /* start a new chat */
      }
    }
    if (chat.id) localStorage.setItem("chat-id", chat.id);
    else localStorage.removeItem("chat-id");
    renderMessages();
  }

  async function showList(on) {
    const list = $c("#chat-list");
    $c("#chat-history-btn").classList.toggle("on", on);
    list.hidden = !on;
    $c("#chat-body").hidden = on;
    $c("#chat-form").hidden = on;
    if (!on) return;
    list.innerHTML = `<div class="muted">Loading…</div>`;
    const {chats} = await (await fetch("/chats")).json();
    list.innerHTML = chats.length ? chats
                                        .map((c) => `
      <div class="chat-item${c.id === chat.id ? " cur" : ""}" data-id="${esc(c.id)}">
        <div class="t">${esc(c.title)}<small>${esc(fmtWhen.format(new Date(c.updated_at)))}</small></div>
        <button class="icon-btn del" type="button" title="Delete chat">🗑</button>
      </div>`).join("") :
                                    `<div class="chat-empty">No saved chats yet.</div>`;
    list.querySelectorAll(".chat-item").forEach((el) => {
      el.onclick = () => loadChat(el.dataset.id);
      el.querySelector(".del").onclick = async (ev) => {
        ev.stopPropagation();
        if (!confirm("Delete this chat?")) return;
        await fetch(`/chats/${encodeURIComponent(el.dataset.id)}`, {method: "DELETE"});
        if (el.dataset.id === chat.id) {
          chat.id = null;
          chat.messages = [];
          setTitle("");
          localStorage.removeItem("chat-id");
        }
        showList(true);
      };
    });
  }

  // ---------- sending ----------

  async function send(text) {
    text = (text || "").trim();
    if (!text || chat.busy) return;
    chat.busy = true;
    $c("#chat-send").disabled = true;
    $c("#chat-input").value = "";
    autosize();
    const level = $c("#chat-level").value;
    chat.messages.push({role: "user", text});
    const bot = {role: "assistant", text: "", tools: []};
    chat.messages.push(bot);
    renderMessages();
    const body = $c("#chat-body");
    const el = body.lastElementChild;
    const t0 = Date.now();
    const paint = () => {
      const waiting = !bot.text && !bot.error;
      el.innerHTML = botHtml(bot) +
          (waiting ? `<div class="typing"><span class="spinner"></span>Thinking… ${
                         Math.round((Date.now() - t0) / 1000)} s</div>` :
                     "");
      body.scrollTop = body.scrollHeight;
    };
    paint();
    const timer = setInterval(paint, 1000);
    let savedWorkout = false;  // the chat created or changed one of "My workouts": show it on the page
    try {
      const res = await fetch("/chat", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({message: text, chat_id: chat.id, thinking_level: level}),
      });
      if (!res.ok || !res.body) throw new Error(`HTTP ${res.status}`);
      const reader = res.body.getReader(), dec = new TextDecoder();
      let buf = "";
      for (;;) {
        const {value, done} = await reader.read();
        if (done) break;
        buf += dec.decode(value, {stream: true});
        let i;
        while ((i = buf.indexOf("\n\n")) >= 0) {
          const line = buf.slice(0, i);
          buf = buf.slice(i + 2);
          if (!line.startsWith("data: ")) continue;
          const ev = JSON.parse(line.slice(6));
          if (ev.type === "chat") {
            if (!chat.id) {
              chat.id = ev.id;
              localStorage.setItem("chat-id", ev.id);
              setTitle(text.length > 60 ? text.slice(0, 57) + "…" : text);
            }
          } else if (ev.type === "tool") {
            bot.tools.push(ev.label);
            if (ev.name === "save_workout") savedWorkout = true;
          } else if (ev.type === "text") bot.text += ev.text;
          else if (ev.type === "error") bot.error = ev.message;
          paint();
        }
      }
      if (!bot.text && !bot.error) bot.error = "No answer was returned.";
    } catch (e) {
      bot.error = `Connection problem: ${e.message}`;
    } finally {
      clearInterval(timer);
      paint();
      if (savedWorkout) window.plans?.reload();
      chat.busy = false;
      $c("#chat-send").disabled = false;
      $c("#chat-input").focus();
    }
  }

  function autosize() {
    const ta = $c("#chat-input");
    ta.style.height = "auto";
    ta.style.height = `${Math.min(ta.scrollHeight, 160)}px`;
  }

  // ---------- init ----------

  function init() { chat.ready = setup(); }

  async function setup() {
    const level = $c("#chat-level");
    $c("#chat-fab").onclick = () => open();
    $c("#chat-close-btn").onclick = close;
    $c("#chat-new-btn").onclick = () => loadChat(null);
    $c("#chat-history-btn").onclick = () => showList($c("#chat-list").hidden);
    $c("#chat-form").onsubmit = (e) => {
      e.preventDefault();
      send($c("#chat-input").value);
    };
    $c("#chat-input").addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        send(e.target.value);
      }
    });
    $c("#chat-input").addEventListener("input", autosize);
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && !$c("#chat-panel").hidden) close();
    });
    level.onchange = () => localStorage.setItem("chat-level", level.value);
    try {
      chat.config = await (await fetch("/chat/config")).json();
    } catch {
      chat.config = {enabled: false};
    }
    if (!chat.config.enabled) {
      if (chat.config.problem) console.warn(`The chat is off. ${chat.config.problem}`);
      return;
    }
    $c("#chat-fab").hidden = false;
    $c("#chat-provider").textContent = chat.config.provider;
    $c("#chat-model").textContent = chat.config.model;
    const levels = chat.config.thinking_levels || [], saved = localStorage.getItem("chat-level");
    level.replaceChildren(
        ...levels.map((l) => new Option(l === "xhigh" ? "Extra high" : l[0].toUpperCase() + l.slice(1), l)));
    $c("#chat-level-label").hidden = !levels.length;
    level.value = levels.includes(saved) ? saved : chat.config.default_thinking_level;
    // #chat opens the panel, #chat=<id> opens a saved chat
    const m = /^#chat(?:=(\w+))?$/.exec(location.hash);
    if (m) setTimeout(() => open(m[1] || undefined));
  }

  init();
})();
