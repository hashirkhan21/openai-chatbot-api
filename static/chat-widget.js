/*
 * Drop-in chat widget. Add one line to any page of your site:
 *
 *   <script src="https://YOUR-API-HOST/chat-widget.js"
 *           data-api="https://YOUR-API-HOST" data-title="Help"></script>
 *
 * Optional: data-greeting="..." and data-stream="true" (show replies as they are written).
 *
 * No framework, no build step. Replies are inserted as text, never as HTML.
 */
(function () {
  "use strict";
  var script = document.currentScript;
  var API = ((script && script.getAttribute("data-api")) || "").replace(/\/$/, "");
  var TITLE = (script && script.getAttribute("data-title")) || "Chat with us";
  var GREETING = (script && script.getAttribute("data-greeting")) || "Hi! How can I help?";
  // data-stream="true": show the reply while it is written (POST /api/chat/stream).
  // Browsers without stream reading use the normal endpoint.
  var STREAM = !!(script && script.getAttribute("data-stream") === "true" &&
    window.ReadableStream && window.TextDecoder);
  var CLIENT_TIMEOUT_MS = 45000;
  var STORE_KEY = "chatbot_session_id";

  function newId() {
    if (window.crypto && crypto.randomUUID) return crypto.randomUUID().replace(/-/g, "");
    return (Date.now().toString(36) + Math.random().toString(36).slice(2)).slice(0, 32);
  }
  function sessionId() {
    var id = null;
    try { id = localStorage.getItem(STORE_KEY); } catch (e) {}
    if (!id || !/^[A-Za-z0-9_-]{8,64}$/.test(id)) {
      id = newId();
      try { localStorage.setItem(STORE_KEY, id); } catch (e) {}
    }
    return id;
  }

  var css =
    ".cbw-btn{position:fixed;right:20px;bottom:20px;z-index:2147483000;border:0;border-radius:999px;" +
    "padding:12px 18px;background:#1f4fd6;color:#fff;font:600 15px system-ui,sans-serif;cursor:pointer;" +
    "box-shadow:0 4px 14px rgba(0,0,0,.2)}" +
    ".cbw-panel{position:fixed;right:20px;bottom:76px;z-index:2147483000;width:340px;max-width:calc(100vw - 40px);" +
    "height:460px;max-height:calc(100vh - 110px);display:none;flex-direction:column;background:#fff;color:#1b1b1b;" +
    "border-radius:14px;box-shadow:0 8px 30px rgba(0,0,0,.22);font:14px/1.45 system-ui,sans-serif;overflow:hidden}" +
    ".cbw-panel.open{display:flex}" +
    ".cbw-head{display:flex;justify-content:space-between;align-items:center;padding:12px 14px;background:#1f4fd6;color:#fff;font-weight:600}" +
    ".cbw-head button{background:none;border:0;color:#fff;cursor:pointer;font-size:13px;opacity:.9}" +
    ".cbw-log{flex:1;overflow-y:auto;padding:12px;display:flex;flex-direction:column;gap:8px;background:#f6f7f9}" +
    ".cbw-msg{max-width:85%;padding:8px 11px;border-radius:12px;white-space:pre-wrap;word-wrap:break-word}" +
    ".cbw-bot{background:#fff;border:1px solid #e3e5ea;align-self:flex-start}" +
    ".cbw-user{background:#1f4fd6;color:#fff;align-self:flex-end}" +
    ".cbw-note{background:#fff4e5;border:1px solid #f3d19c;align-self:flex-start}" +
    ".cbw-typing{color:#777;font-style:italic;align-self:flex-start}" +
    ".cbw-form{display:flex;gap:6px;padding:10px;border-top:1px solid #e3e5ea}" +
    ".cbw-form textarea{flex:1;resize:none;border:1px solid #cfd3da;border-radius:8px;padding:8px;font:inherit;height:40px}" +
    ".cbw-form button{border:0;border-radius:8px;padding:0 14px;background:#1f4fd6;color:#fff;font-weight:600;cursor:pointer}" +
    ".cbw-form button:disabled{opacity:.5;cursor:default}";

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }

  function mount() {
    var style = el("style");
    style.textContent = css;
    document.head.appendChild(style);

    var btn = el("button", "cbw-btn", TITLE);
    btn.type = "button";
    btn.setAttribute("aria-expanded", "false");
    var panel = el("div", "cbw-panel");
    panel.setAttribute("role", "dialog");
    panel.setAttribute("aria-label", TITLE);
    var head = el("div", "cbw-head");
    head.appendChild(el("span", null, TITLE));
    var resetBtn = el("button", null, "New chat");
    resetBtn.type = "button";
    head.appendChild(resetBtn);
    var log = el("div", "cbw-log");
    log.setAttribute("aria-live", "polite");
    var form = el("form", "cbw-form");
    var input = el("textarea");
    input.placeholder = "Type your question…";
    input.setAttribute("aria-label", "Your message");
    input.maxLength = 2000;
    var send = el("button", null, "Send");
    send.type = "submit";
    form.appendChild(input);
    form.appendChild(send);
    panel.appendChild(head);
    panel.appendChild(log);
    panel.appendChild(form);
    document.body.appendChild(panel);
    document.body.appendChild(btn);

    function add(text, cls) {
      var m = el("div", "cbw-msg " + cls, text);
      log.appendChild(m);
      log.scrollTop = log.scrollHeight;
      return m;
    }
    add(GREETING, "cbw-bot");

    // Show the conversation the server still remembers, e.g. after a page reload.
    var savedId = null;
    try { savedId = localStorage.getItem(STORE_KEY); } catch (e) {}
    if (savedId && /^[A-Za-z0-9_-]{8,64}$/.test(savedId)) {
      fetch(API + "/api/history", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: savedId })
      })
        .then(function (r) { return r.ok ? r.json() : { messages: [] }; })
        .then(function (data) {
          (data.messages || []).forEach(function (m) {
            add(m.text, m.role === "user" ? "cbw-user" : "cbw-bot");
          });
        })
        .catch(function () {});
    }

    btn.addEventListener("click", function () {
      var open = panel.classList.toggle("open");
      btn.setAttribute("aria-expanded", String(open));
      if (open) input.focus();
    });

    resetBtn.addEventListener("click", function () {
      var old = sessionId();
      fetch(API + "/api/reset", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: old })
      }).catch(function () {});
      try { localStorage.setItem(STORE_KEY, newId()); } catch (e) {}
      log.textContent = "";
      add(GREETING, "cbw-bot");
    });

    input.addEventListener("keydown", function (e) {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        form.requestSubmit ? form.requestSubmit() : form.dispatchEvent(new Event("submit"));
      }
    });

    var busy = false;
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var text = input.value.trim();
      if (!text || busy) return;
      busy = true;
      send.disabled = true;
      input.value = "";
      add(text, "cbw-user");
      var typing = add("Typing…", "cbw-typing");

      var ctrl = window.AbortController ? new AbortController() : null;
      var timer = ctrl ? setTimeout(function () { ctrl.abort(); }, CLIENT_TIMEOUT_MS) : null;

      function showError(r) {
        return r.json().catch(function () { return {}; }).then(function (data) {
          var detail = typeof data.detail === "string" ? data.detail : "Something went wrong. Please try again.";
          add(detail, "cbw-note");
        });
      }

      // Reads "data: {...}" events and grows one message as pieces arrive.
      function readStream(r) {
        if (!r.ok || !r.body) return showError(r);
        var reader = r.body.getReader(), decoder = new TextDecoder(), buf = "", msg = null, shown = "";
        function handle(chunk) {
          var line = chunk.trim();
          if (line.indexOf("data: ") !== 0) return;
          var data;
          try { data = JSON.parse(line.slice(6)); } catch (err) { return; }
          if (data.delta) {
            if (!msg) { typing.remove(); msg = add("", "cbw-bot"); }
            shown += data.delta;
            msg.textContent = shown;
            log.scrollTop = log.scrollHeight;
          }
          if (data.done && data.fallback && msg) msg.className = "cbw-msg cbw-note";
        }
        function pump() {
          return reader.read().then(function (res) {
            if (res.done) { handle(buf); return; }
            buf += decoder.decode(res.value, { stream: true });
            var parts = buf.split("\n\n");
            buf = parts.pop();
            parts.forEach(handle);
            return pump();
          });
        }
        return pump();
      }

      fetch(API + (STREAM ? "/api/chat/stream" : "/api/chat"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: sessionId(), message: text }),
        signal: ctrl ? ctrl.signal : undefined
      })
        .then(function (r) {
          if (STREAM) return readStream(r);
          if (!r.ok) return showError(r);
          return r.json().catch(function () { return {}; }).then(function (data) {
            add(data.reply, data.fallback ? "cbw-note" : "cbw-bot");
          });
        })
        .catch(function () {
          add("I couldn't reach the server. Please check your connection and try again.", "cbw-note");
        })
        .then(function () {
          if (timer) clearTimeout(timer);
          typing.remove();
          busy = false;
          send.disabled = false;
          input.focus();
        });
    });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", mount);
  else mount();
})();
