/* Personal Agent Runtime - chat-first Web UI
 * Plain fetch + SSE. No build step, no CDN.
 */
(() => {
  "use strict";

  const $ = (sel) => document.querySelector(sel);

  const RISK_LABEL = {
    read_only: "อ่านอย่างเดียว",
    write: "เขียนไฟล์",
    dangerous: "อันตราย",
  };

  const state = {
    sessionId: null,
    busy: false,
    tools: [],
    pendingBubble: null,
  };

  const PREFS_KEY = "par_ui_prefs";
  const LAST_SESSION_KEY = "par_last_session";

  function readPrefs() {
    try {
      const raw = localStorage.getItem(PREFS_KEY);
      return raw ? JSON.parse(raw) : {};
    } catch {
      return {};
    }
  }

  function savePref(key, value) {
    const prefs = readPrefs();
    prefs[key] = value;
    localStorage.setItem(PREFS_KEY, JSON.stringify(prefs));
  }

  function rememberSession(sessionId) {
    if (sessionId) localStorage.setItem(LAST_SESSION_KEY, sessionId);
    else localStorage.removeItem(LAST_SESSION_KEY);
  }

  function applyPrefs() {
    const prefs = readPrefs();
    if (prefs.maxSteps) $("#max-steps").value = prefs.maxSteps;
    if (typeof prefs.mesh === "boolean") $("#enable-mesh").checked = prefs.mesh;
    if (window.innerWidth >= 900 && prefs.sidebarOpen === false) {
      document.body.classList.remove("sidebar-open");
    }
  }

  // ---------------------------------------------------------------- helpers

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function shortId(id, len = 14) {
    if (!id) return "-";
    return id.length > len ? `${id.slice(0, len)}…` : id;
  }

  function formatTime(value) {
    if (!value) return "";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "";
    return date.toLocaleString("th-TH", {
      day: "2-digit",
      month: "short",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  function preview(value, limit = 90) {
    const text = typeof value === "string" ? value : JSON.stringify(value);
    const flat = (text || "").replace(/\s+/g, " ").trim();
    return flat.length > limit ? `${flat.slice(0, limit)}…` : flat;
  }

  function pretty(value) {
    if (value === null || value === undefined) return "";
    if (typeof value === "string") {
      try {
        return JSON.stringify(JSON.parse(value), null, 2);
      } catch {
        return value;
      }
    }
    return JSON.stringify(value, null, 2);
  }

  // Tiny markdown renderer: enough for model output, no CDN, no innerHTML risk
  // (everything is escaped before tags are re-inserted).
  function escapeHtml(text) {
    return String(text)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;");
  }

  function renderInline(text) {
    let html = escapeHtml(text);
    html = html.replace(/`([^`\n]+)`/g, "<code>$1</code>");
    html = html.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
    html = html.replace(/(^|[\s(])\*([^*\n]+)\*/g, "$1<em>$2</em>");
    html = html.replace(/^\s{0,3}#{1,6}\s+(.*)$/gm, "<strong>$1</strong>");
    return html;
  }

  const BULLET_RE = /^\s{0,3}[-*+]\s+(.*)$/;
  const NUMBER_RE = /^\s{0,3}\d+[.)]\s+(.*)$/;

  // Groups consecutive list lines (blank lines between them allowed) into
  // real <ul>/<ol> so the transcript stays compact instead of showing every
  // item separated by an empty line.
  function renderBlocks(text) {
    const lines = text.split("\n");
    const out = [];
    let orderedCount = 0;
    let i = 0;

    while (i < lines.length) {
      const ordered = NUMBER_RE.test(lines[i]) && !BULLET_RE.test(lines[i]);
      const matcher = ordered ? NUMBER_RE : BULLET_RE;

      if (matcher.test(lines[i])) {
        const items = [];
        while (i < lines.length) {
          const match = lines[i].match(matcher);
          if (match) {
            items.push(`<li>${renderInline(match[1].replace(/\s+$/, ""))}</li>`);
            i += 1;
            continue;
          }
          if (lines[i].trim() === "" && i + 1 < lines.length && matcher.test(lines[i + 1])) {
            i += 1;
            continue;
          }
          break;
        }
        if (ordered) {
          // Models often restart numbering at 1 on every item; number the list
          // sequentially instead and keep counting across paragraphs.
          out.push(`<ol start="${orderedCount + 1}">${items.join("")}</ol>`);
          orderedCount += items.length;
        } else {
          out.push(`<ul>${items.join("")}</ul>`);
        }
        continue;
      }

      out.push(renderInline(lines[i]));
      i += 1;
    }

    return out.join("\n");
  }

  function renderMarkdown(raw) {
    if (!raw) return "";
    const segments = String(raw).split("```");
    let html = "";
    for (let i = 0; i < segments.length; i += 1) {
      const segment = segments[i];
      if (i % 2 === 1) {
        // Odd segments are fenced code; an unclosed fence while streaming is
        // still shown as code so the text never jumps around.
        const body = segment.replace(/^[\w+#-]*\n?/, "").replace(/\n$/, "");
        html += `<pre><code>${escapeHtml(body)}</code></pre>`;
      } else {
        html += renderBlocks(segment);
      }
    }
    return html;
  }

  function setStatus(text, kind = "idle") {
    const status = $("#status");
    status.textContent = text;
    status.className = `status ${kind}`;
  }

  function setBusy(value) {
    state.busy = value;
    $("#send").disabled = value;
    $("#prompt").disabled = value;
    setStatus(value ? "กำลังทำงาน..." : "พร้อม", value ? "busy" : "idle");
  }

  // ------------------------------------------------------------ chat scroll
  // Auto-follow stays on until the reader scrolls up; after that incoming
  // tokens never yank the view back to the bottom.

  let autoFollow = true;
  let ignoreScrollUntil = 0;

  function distanceFromBottom() {
    const chat = $("#chat");
    return chat.scrollHeight - chat.scrollTop - chat.clientHeight;
  }

  function updateScrollHint() {
    const button = $("#scroll-bottom");
    if (button) button.classList.toggle("hidden", distanceFromBottom() < 80);
  }

  function scrollChat(force = false) {
    const chat = $("#chat");
    if (force) autoFollow = true;
    if (!autoFollow) {
      updateScrollHint();
      return;
    }
    ignoreScrollUntil = performance.now() + 200;
    chat.scrollTop = chat.scrollHeight;
    updateScrollHint();
  }

  async function api(path, options = {}, _retried = false) {
    const token = localStorage.getItem("par_api_token") || "";
    const headers = {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    };
    if (token) headers.Authorization = `Bearer ${token}`;

    const response = await fetch(path, {
      ...options,
      headers,
    });
    if (response.status === 401 && !_retried) {
      const entered = window.prompt("Enter Personal Agent API Token:");
      if (entered && entered.trim()) {
        localStorage.setItem("par_api_token", entered.trim());
        return api(path, options, true);
      }
    }
    if (!response.ok) {
      let detail = `${response.status} ${response.statusText}`;
      try {
        const body = await response.json();
        if (body && body.detail) detail = body.detail;
      } catch {
        /* keep the status text */
      }
      throw new Error(detail);
    }
    return response;
  }

  // ---------------------------------------------------------------- chrome

  function closeMenus() {
    for (const [button, menu] of [
      ["#tools-btn", "#tools-menu"],
      ["#settings-btn", "#settings-menu"],
    ]) {
      $(menu).hidden = true;
      $(button).setAttribute("aria-expanded", "false");
    }
  }

  function toggleMenu(buttonSel, menuSel) {
    const menu = $(menuSel);
    const willOpen = menu.hidden;
    closeMenus();
    menu.hidden = !willOpen;
    $(buttonSel).setAttribute("aria-expanded", String(willOpen));
  }

  function openSidebar() {
    document.body.classList.add("sidebar-open");
    if (window.innerWidth >= 900) savePref("sidebarOpen", true);
    syncBackdrop();
  }

  function closeSidebar() {
    document.body.classList.remove("sidebar-open");
    if (window.innerWidth >= 900) savePref("sidebarOpen", false);
    syncBackdrop();
  }

  function openApprovals() {
    document.body.classList.add("approvals-open");
    syncBackdrop();
  }

  function closeApprovals() {
    document.body.classList.remove("approvals-open");
    syncBackdrop();
  }

  function syncBackdrop() {
    const shelfOpen =
      document.body.classList.contains("sidebar-open") &&
      window.innerWidth < 900;
    const drawerOpen = document.body.classList.contains("approvals-open");
    $("#backdrop").hidden = !(shelfOpen || drawerOpen);
  }

  // ---------------------------------------------------------------- chat UI

  function removeWelcome() {
    const welcome = document.querySelector(".welcome");
    if (welcome) welcome.remove();
  }

  function addUserMessage(text) {
    removeWelcome();
    const root = el("div", "msg user");
    root.appendChild(el("div", "text", text));
    $("#chat").appendChild(root);
    scrollChat(true);
  }

  function addLogEntry(bubble, kind, label, payload, isError = false) {
    const line = el("div", `log-line ${kind}${isError ? " error" : ""}`);
    line.appendChild(el("span", "log-name", label));
    if (payload !== undefined && payload !== null && payload !== "") {
      const details = document.createElement("details");
      const summary = document.createElement("summary");
      summary.textContent = preview(payload);
      details.appendChild(summary);
      details.appendChild(el("pre", null, pretty(payload)));
      line.appendChild(details);
    }
    bubble.log.appendChild(line);
    bubble.refreshSummary();
    scrollChat();
  }

  function createAgentBubble() {
    removeWelcome();
    const root = el("div", "msg agent");
    root.appendChild(el("div", "avatar", "💘"));

    const body = el("div", "body");

    const details = document.createElement("details");
    details.className = "worklog";
    details.open = true;
    const summary = el("summary", null, "กำลังทำงาน...");
    const log = el("div", "worklog-body");
    details.append(summary, log);

    const text = el("div", "text thinking");
    for (let i = 0; i < 3; i += 1) text.appendChild(el("i"));
    text.appendChild(el("span", null, " กำลังคิด..."));

    const meta = el("div", "msg-meta hidden");

    body.append(details, text, meta);
    root.appendChild(body);
    $("#chat").appendChild(root);
    scrollChat(true);

    let model = "";
    let streaming = false;
    let queue = "";
    let raf = null;
    let pendingFinal = null;

    const cancelTyping = () => {
      queue = "";
      pendingFinal = null;
      if (raf !== null) {
        cancelAnimationFrame(raf);
        raf = null;
      }
    };

    let rawText = "";

    const paint = () => {
      text.innerHTML = renderMarkdown(rawText) || "(ไม่มีคำตอบ)";
    };

    const finalizeText = (value) => {
      streaming = false;
      rawText = value === undefined || value === null ? "" : String(value);
      text.className = "text";
      paint();
      scrollChat();
    };

    // Reads queued chunks a few characters per frame so even large SSE
    // chunks feel like live typing. Markdown is re-rendered per frame so the
    // text never flashes raw ** or ``` markers.
    const flush = () => {
      if (queue.length > 0) {
        const step = Math.max(1, Math.ceil(queue.length / 20));
        rawText += queue.slice(0, step);
        queue = queue.slice(step);
        paint();
        scrollChat();
        raf = requestAnimationFrame(flush);
        return;
      }
      raf = null;
      if (pendingFinal !== null) {
        const value = pendingFinal;
        pendingFinal = null;
        finalizeText(value);
      }
    };

    const showThinking = () => {
      cancelTyping();
      streaming = false;
      text.className = "text thinking";
      text.replaceChildren();
      for (let i = 0; i < 3; i += 1) text.appendChild(el("i"));
      text.appendChild(el("span", null, " กำลังคิด..."));
      scrollChat();
    };

    const bubble = {
      root,
      log,
      summary,
      text,
      meta,
      setText(value) {
        cancelTyping();
        finalizeText(value);
      },
      // Used by final_answer: let any queued characters finish first.
      setFinalText(value) {
        const content = value === undefined || value === null ? "" : String(value);
        if (raf !== null || queue.length > 0) {
          pendingFinal = content;
          return;
        }
        finalizeText(content);
      },
      appendToken(value) {
        if (!value) return;
        if (!streaming) {
          streaming = true;
          rawText = "";
          text.className = "text streaming";
          text.textContent = "";
        }
        queue += value;
        if (raf === null) raf = requestAnimationFrame(flush);
      },
      showThinking,
      addLog(label, kind = "note", payload) {
        addLogEntry(bubble, kind, label, payload);
      },
      commitStream() {
        const content = (rawText + queue).trim();
        if (streaming && content) {
          addLogEntry(bubble, "note", "💬 ข้อความระหว่างทำงาน", content);
        }
        rawText = "";
        showThinking();
      },
      setMeta(value) {
        if (!value) {
          meta.classList.add("hidden");
          return;
        }
        meta.textContent = value;
        meta.classList.remove("hidden");
      },
      setModel(value) {
        model = value || model;
      },
      refreshSummary() {
        const count = log.children.length;
        details.classList.remove("hidden");
        summary.textContent =
          count === 0 ? "กำลังทำงาน..." : `รายละเอียดการทำงาน · ${count} รายการ`;
      },
      finish() {
        details.open = false;
        details.classList.toggle("hidden", log.children.length === 0);
      },
      get model() {
        return model;
      },
    };
    return bubble;
  }

  function renderHistory(messages) {
    const chat = $("#chat");
    chat.replaceChildren();

    const visible = messages.filter(
      (msg) =>
        (msg.role === "user" || msg.role === "assistant") &&
        typeof msg.content === "string" &&
        msg.content.trim().length > 0
    );

    if (visible.length === 0) {
      chat.appendChild(buildWelcome());
      return;
    }

    for (const msg of visible) {
      if (msg.role === "user") {
        const root = el("div", "msg user");
        root.appendChild(el("div", "text", msg.content));
        chat.appendChild(root);
      } else {
        const root = el("div", "msg agent");
        root.appendChild(el("div", "avatar", "💘"));
        const body = el("div", "body");
        const text = el("div", "text");
        text.innerHTML = renderMarkdown(msg.content);
        body.appendChild(text);
        root.appendChild(body);
        chat.appendChild(root);
      }
    }
    scrollChat(true);
  }

  function buildWelcome() {
    const welcome = el("div", "welcome");
    welcome.appendChild(el("div", "welcome-mark", "💘"));
    welcome.appendChild(el("h2", null, "วันนี้ให้ช่วยอะไรดีครับ"));
    welcome.appendChild(
      el("p", null, "พิมพ์คำสั่ง แล้ว agent จะคิด ใช้เครื่องมือ และตอบกลับให้")
    );

    const suggestions = el("div", "suggestions");
    const prompts = [
      "ตอนนี้กี่โมงแล้ว",
      "ช่วยคำนวณ 347 คูณ 29 ให้หน่อย",
      "ช่วยดูว่ามีไฟล์อะไรในโฟลเดอร์นี้บ้าง",
    ];
    for (const prompt of prompts) {
      const button = el("button", null, prompt);
      button.type = "button";
      button.dataset.prompt = prompt;
      suggestions.appendChild(button);
    }
    welcome.appendChild(suggestions);
    return welcome;
  }

  // ---------------------------------------------------------------- streaming

  function parseFrame(frame) {
    let event = "message";
    const dataLines = [];
    for (const line of frame.split("\n")) {
      if (line.startsWith("event:")) {
        event = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trimStart());
      }
    }
    if (dataLines.length === 0) return null;
    try {
      return { event, payload: JSON.parse(dataLines.join("\n")) };
    } catch {
      return null;
    }
  }

  async function streamRun(body, onEvent) {
    const response = await api("/api/agent/run/stream", {
      method: "POST",
      body: JSON.stringify(body),
    });

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      let boundary = buffer.indexOf("\n\n");
      while (boundary !== -1) {
        const frame = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        const parsed = parseFrame(frame);
        if (parsed) onEvent(parsed.event, parsed.payload || {});
        boundary = buffer.indexOf("\n\n");
      }
    }
  }

  function usageLine(usage, steps) {
    if (!usage) return "";
    const total = usage.total_tokens || 0;
    const stepText = steps ? `${steps} step` : "";
    const tokenText = total ? `${total.toLocaleString("th-TH")} tokens` : "";
    return [stepText, tokenText].filter(Boolean).join(" · ");
  }

  function handleAgentEvent(bubble, eventName, payload) {
    const data = payload.data || {};
    switch (eventName) {
      case "run_started":
        bubble.setModel(data.model);
        addLogEntry(bubble, "run", `▶ เริ่มทำงาน (${data.model || "model"})`);
        break;
      case "step_started":
        bubble.showThinking();
        addLogEntry(bubble, "step", `— step ${payload.step_number}`);
        break;
      case "token":
        bubble.appendToken(data.text);
        break;
      case "tool_call":
        bubble.commitStream();
        addLogEntry(bubble, "tool", `→ ${data.name}`, data.arguments);
        break;
      case "tool_result":
        addLogEntry(
          bubble,
          "result",
          `← ${data.name}`,
          data.output,
          Boolean(data.is_error)
        );
        break;
      case "awaiting_approval":
        state.pendingBubble = bubble;
        addLogEntry(bubble, "wait", "⏸ รออนุมัติ", (data.pending_tool_calls || []).map((c) => c.name).join(", ") || "");
        bubble.setText("⏸ หยุดรออนุมัติ — เปิดแผงด้านขวาเพื่อยืนยัน");
        bubble.setMeta("รอการอนุมัติจากพี่โจ");
        bubble.finish();
        openApprovals();
        break;
      case "final_answer":
        bubble.setFinalText(data.answer);
        bubble.setMeta(
          [bubble.model, usageLine(data.usage, payload.step_number)]
            .filter(Boolean)
            .join(" · ")
        );
        bubble.finish();
        break;
      case "max_steps":
        bubble.setText(data.answer || "หยุดเพราะใช้ครบจำนวน step ที่กำหนด");
        bubble.setMeta(usageLine(data.usage, payload.step_number));
        bubble.finish();
        break;
      case "error":
        bubble.setText(`❌ เกิดข้อผิดพลาด: ${data.detail || "unknown error"}`);
        bubble.finish();
        break;
      default:
        break;
    }
  }

  // ---------------------------------------------------------------- run agent

  function checkedToolNames() {
    return Array.from(
      document.querySelectorAll("#tool-list input[type=checkbox]:checked")
    ).map((input) => input.value);
  }

  async function submitPrompt(text) {
    const prompt = (text || "").trim();
    if (!prompt || state.busy) return;

    if (!state.sessionId) {
      state.sessionId = `s-${Date.now().toString(36)}`;
      $("#session-id-label").textContent = state.sessionId;
      $("#session-title").textContent = preview(prompt, 44);
      rememberSession(state.sessionId);
    }

    closeMenus();
    addUserMessage(prompt);
    state.pendingBubble = null;
    const bubble = createAgentBubble();
    setBusy(true);

    const selectedModel = $("#model-select") ? $("#model-select").value : "";
    const payload = {
      prompt,
      session_id: state.sessionId,
      model: selectedModel || undefined,
      max_steps: Number($("#max-steps").value) || 5,
      temperature: 0.7,
      max_tokens: 4096,
      enable_mesh: $("#enable-mesh").checked,
      enabled_tools: checkedToolNames(),
    };

    try {
      await streamRun(payload, (eventName, data) => {
        handleAgentEvent(bubble, eventName, data);
      });
      await Promise.all([loadSessions(), loadApprovals()]);
    } catch (error) {
      bubble.setText(`❌ เรียก agent ไม่สำเร็จ: ${error.message}`);
      bubble.finish();
      setStatus("ผิดพลาด", "error");
    } finally {
      setBusy(false);
      loadSessions().catch(() => {});
    }
  }

  // ---------------------------------------------------------------- sessions

  async function loadSessions() {
    const response = await api("/api/agent/sessions");
    const data = await response.json();
    const list = $("#session-list");
    list.replaceChildren();

    const sessions = data.sessions || [];
    if (sessions.length === 0) {
      list.appendChild(el("li", "empty", "ยังไม่มีเซสชัน"));
      return;
    }

    for (const session of sessions) {
      const item = el("li", "session-item");
      if (session.session_id === state.sessionId) item.classList.add("active");

      const open = el("button", "session-open");
      open.type = "button";
      open.appendChild(el("span", "sid", shortId(session.session_id, 18)));
      open.appendChild(
        el(
          "span",
          "meta",
          `${session.message_count || 0} ข้อความ · ${formatTime(session.updated_at)}`
        )
      );
      open.addEventListener("click", () => openSession(session.session_id));

      const remove = el("button", "delete-btn", "×");
      remove.type = "button";
      remove.title = "ลบเซสชัน";
      remove.addEventListener("click", () => deleteSession(session.session_id));

      item.append(open, remove);
      list.appendChild(item);
    }
  }

  async function openSession(sessionId, silent = false) {
    if (state.busy) return false;
    try {
      const response = await api(
        `/api/agent/sessions/${encodeURIComponent(sessionId)}`
      );
      const data = await response.json();
      state.sessionId = sessionId;
      rememberSession(sessionId);
      $("#session-title").textContent = "เซสชันเดิม";
      $("#session-id-label").textContent = sessionId;
      renderHistory(data.messages || []);
      await loadSessions();
      if (window.innerWidth < 900) closeSidebar();
      return true;
    } catch (error) {
      if (!silent) setStatus(`เปิดเซสชันไม่ได้: ${error.message}`, "error");
      return false;
    }
  }

  async function restoreLastSession() {
    const last = localStorage.getItem(LAST_SESSION_KEY);
    if (!last) return;
    const opened = await openSession(last, true);
    if (!opened) {
      rememberSession(null);
      setStatus("พร้อม", "idle");
    }
  }

  async function deleteSession(sessionId) {
    if (!window.confirm(`ลบเซสชัน ${shortId(sessionId, 18)} ?`)) return;
    try {
      await api(`/api/agent/sessions/${encodeURIComponent(sessionId)}`, {
        method: "DELETE",
      });
      if (state.sessionId === sessionId) newSession();
      await loadSessions();
    } catch (error) {
      setStatus(`ลบไม่ได้: ${error.message}`, "error");
    }
  }

  function newSession() {
    state.sessionId = null;
    state.pendingBubble = null;
    rememberSession(null);
    $("#session-title").textContent = "แชทใหม่";
    $("#session-id-label").textContent = "ยังไม่ได้ระบุ session";
    $("#chat").replaceChildren(buildWelcome());
    $("#prompt").value = "";
    $("#prompt").focus();
    document
      .querySelectorAll(".session-item.active")
      .forEach((node) => node.classList.remove("active"));
    if (window.innerWidth < 900) closeSidebar();
  }

  // ---------------------------------------------------------------- tools

  function renderTools(payload) {
    const info =
      payload.tool_info ||
      (payload.tools || []).map((name) => ({
        name,
        description: "",
        risk_level: "read_only",
      }));

    state.tools = info;
    const list = $("#tool-list");
    list.replaceChildren();
    $("#tool-count").textContent = String(info.length);

    for (const tool of info) {
      const item = el("label", "tool-item");
      const input = document.createElement("input");
      input.type = "checkbox";
      input.value = tool.name;
      // Dangerous shell access stays opt-in; everything else is on by default.
      input.checked = tool.risk_level !== "dangerous";
      item.appendChild(input);

      const meta = el("span");
      meta.appendChild(el("span", "tool-name", tool.name));
      if (tool.description) {
        meta.appendChild(el("span", "tool-desc", tool.description));
      }
      meta.appendChild(
        el(
          "span",
          `risk ${tool.risk_level}`,
          RISK_LABEL[tool.risk_level] || tool.risk_level
        )
      );
      item.appendChild(meta);
      list.appendChild(item);
    }
  }

  async function loadTools() {
    try {
      const response = await api("/api/agent/tools");
      renderTools(await response.json());
    } catch (error) {
      $("#tool-list").replaceChildren(
        el("p", "empty", `โหลดเครื่องมือไม่ได้: ${error.message}`)
      );
    }
  }

  function renderModels(payload) {
    const select = $("#model-select");
    if (!select) return;
    const models = payload.models || [];
    const defaultModel = payload.default_model || "";
    const saved = localStorage.getItem("par_selected_model") || "";
    select.replaceChildren();

    if (models.length === 0) {
      const opt = document.createElement("option");
      opt.value = defaultModel;
      opt.textContent = defaultModel || "default";
      select.appendChild(opt);
      return;
    }

    for (const item of models) {
      const opt = document.createElement("option");
      opt.value = item.id;
      opt.textContent =
        item.id === defaultModel ? `${item.id} (ค่าเริ่มต้น)` : item.id;
      select.appendChild(opt);
    }

    const target =
      models.some((m) => m.id === saved) ? saved : defaultModel || models[0].id;
    select.value = target;
  }

  async function loadModels() {
    try {
      const response = await api("/api/agent/models");
      renderModels(await response.json());
    } catch {
      renderModels({ default_model: "", models: [] });
    }
  }

  // ------------------------------------------------------------ prompt files

  const promptState = {
    file: null,
    content: {},
    maxChars: 8000,
    dirty: {},
  };

  function promptMeta() {
    const text = $("#prompt-editor") ? $("#prompt-editor").value : "";
    const limit = promptState.maxChars || 8000;
    const mark = promptState.dirty[promptState.file] ? " · ยังไม่บันทึก" : "";
    $("#prompt-meta").textContent = `${text.length} / ${limit} ตัวอักษร${mark}`;
  }

  function selectPromptFile(name) {
    const editor = $("#prompt-editor");
    if (!editor) return;
    if (name === promptState.file) return;
    const previous = promptState.file;
    if (previous && editor.value !== promptState.content[previous]) {
      promptState.content[previous] = editor.value;
      promptState.dirty[previous] = true;
    }
    promptState.file = name;
    editor.value = promptState.content[name] || "";
    for (const tab of document.querySelectorAll(".prompt-tab")) {
      const active = tab.dataset.file === name;
      tab.classList.toggle("is-active", active);
      tab.setAttribute("aria-selected", String(active));
    }
    promptMeta();
  }

  function closePromptModal() {
    const modal = $("#prompt-modal");
    if (!modal || modal.hidden) return;
    modal.hidden = true;
    document.body.classList.remove("modal-open");
  }

  async function loadPromptFiles() {
    $("#prompt-meta").textContent = "กำลังโหลด...";
    const response = await api("/api/agent/prompt");
    const data = await response.json();
    const keep = promptState.file || "SOUL.md";
    promptState.maxChars = data.max_chars || 8000;
    promptState.content = data.content || {};
    promptState.dirty = {};
    promptState.file = null;
    selectPromptFile(keep);
  }

  async function openPromptModal() {
    closeMenus();
    const modal = $("#prompt-modal");
    if (!modal) return;
    modal.hidden = false;
    document.body.classList.add("modal-open");
    try {
      await loadPromptFiles();
    } catch (error) {
      $("#prompt-meta").textContent = `โหลดไม่ได้: ${error.message}`;
    }
  }

  async function savePromptFile() {
    const editor = $("#prompt-editor");
    const button = $("#prompt-save");
    const file = promptState.file;
    const content = editor.value;
    button.disabled = true;
    $("#prompt-meta").textContent = "กำลังบันทึก...";
    try {
      const response = await api("/api/agent/prompt", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ file, content }),
      });
      const data = await response.json();
      promptState.content[file] = content;
      promptState.dirty[file] = false;
      promptState.maxChars = data.max_chars || promptState.maxChars;
      promptMeta();
      $("#prompt-meta").textContent = `บันทึก ${file} แล้ว · มีผลกับ run ถัดไป`;
    } catch (error) {
      $("#prompt-meta").textContent = `บันทึกไม่ได้: ${error.message}`;
    } finally {
      button.disabled = false;
    }
  }

  // ---------------------------------------------------------------- approvals

  function approvalCard(approval) {
    const card = el("div", "approval-card");
    const calls = approval.pending_tool_calls || [];

    for (const call of calls) {
      card.appendChild(el("div", "tool-name", call.name));
      card.appendChild(el("pre", null, pretty(call.arguments)));
    }
    if (calls.length === 0) {
      card.appendChild(el("div", "tool-name", "รายการรออนุมัติ"));
    }
    card.appendChild(el("div", "run-id", `run ${shortId(approval.run_id, 16)}`));

    const actions = el("div", "approval-actions");

    const approve = el("button", "approve", "อนุมัติ");
    approve.type = "button";
    approve.addEventListener("click", () => decideApproval(approval.run_id, true));

    const reject = el("button", "reject", "ปฏิเสธ");
    reject.type = "button";
    reject.addEventListener("click", () => decideApproval(approval.run_id, false));

    actions.append(approve, reject);
    card.appendChild(actions);
    return card;
  }

  async function loadApprovals() {
    try {
      const response = await api("/api/agent/approvals");
      const data = await response.json();
      const approvals = data.approvals || [];
      const container = $("#pending-approvals");
      container.replaceChildren();

      $("#approval-count").textContent = String(approvals.length);
      $("#approvals-btn").classList.toggle("hidden", approvals.length === 0);

      if (approvals.length === 0) {
        container.appendChild(el("p", "empty", "ไม่มีรายการ"));
        if (document.body.classList.contains("approvals-open")) closeApprovals();
        return;
      }
      for (const approval of approvals) {
        container.appendChild(approvalCard(approval));
      }
    } catch (error) {
      $("#pending-approvals").replaceChildren(
        el("p", "empty", `โหลดรายการไม่ได้: ${error.message}`)
      );
    }
  }

  // Resumed runs are blocking (no SSE), so replay their steps into the
  // work log once the result comes back.
  function renderResultSteps(bubble, result) {
    for (const step of result.steps || []) {
      bubble.addLog(`— step ${step.step_number}`, "step");
      const results = step.tool_results || [];
      for (const call of step.tool_calls || []) {
        bubble.addLog(`→ ${call.name}`, "tool", call.arguments);
        const record = results.find((r) => r.tool_call_id === call.id);
        if (record) {
          bubble.addLog(
            `← ${record.name}`,
            "result",
            record.output,
            Boolean(record.is_error)
          );
        }
      }
    }
  }

  function resultText(result) {
    if (result.stop_reason === "max_steps") {
      return "⏹ หยุดเพราะใช้ครบจำนวน step ที่กำหนด — ลองเพิ่ม max step ในเมนูตั้งค่า";
    }
    return result.answer || "(ไม่มีคำตอบ)";
  }

  async function decideApproval(runId, approved) {
    if (state.busy) return;
    setBusy(true);

    // Continue inside the bubble that paused, instead of stacking a new one
    // for every approval round.
    const bubble = state.pendingBubble || createAgentBubble();
    state.pendingBubble = bubble;
    bubble.addLog(
      approved ? "✅ อนุมัติแล้ว" : "⛔ ปฏิเสธแล้ว",
      approved ? "run" : "error"
    );
    bubble.setText(approved ? "▶ กำลังทำต่อหลังอนุมัติ..." : "⛔ ปฏิเสธคำสั่งแล้ว กำลังสรุปผล...");
    bubble.setMeta("");

    try {
      const response = await api(
        `/api/agent/approvals/${encodeURIComponent(runId)}`,
        {
          method: "POST",
          body: JSON.stringify({
            approved,
            reason: approved ? null : "ผู้ใช้ปฏิเสธจาก Web UI",
          }),
        }
      );
      const result = await response.json();
      renderResultSteps(bubble, result);

      if (result.stop_reason === "awaiting_approval") {
        bubble.setText("⏸ ยังมีรายการรออนุมัติอีกรอบ — ยืนยันในแผงด้านขวา");
        bubble.setMeta("รอการอนุมัติจากพี่โจ");
        bubble.finish();
        openApprovals();
      } else {
        bubble.setText(resultText(result));
        bubble.setMeta(
          [result.model, usageLine(result.usage, result.total_steps)]
            .filter(Boolean)
            .join(" · ")
        );
        bubble.finish();
        state.pendingBubble = null;
      }
      await Promise.all([loadApprovals(), loadSessions()]);
    } catch (error) {
      bubble.setText(`❌ อนุมัติไม่สำเร็จ: ${error.message}`);
      bubble.finish();
      state.pendingBubble = null;
      setStatus("อนุมัติไม่สำเร็จ", "error");
    } finally {
      setBusy(false);
    }
  }

  // ---------------------------------------------------------------- wiring

  function autoGrow(textarea) {
    textarea.style.height = "auto";
    textarea.style.height = `${Math.min(textarea.scrollHeight, 160)}px`;
  }

  function bind() {
    if (window.innerWidth >= 900) {
      document.body.classList.add("sidebar-open");
    }

    $("#sidebar-toggle").addEventListener("click", () => {
      if (document.body.classList.contains("sidebar-open")) closeSidebar();
      else openSidebar();
    });
    $("#sidebar-close").addEventListener("click", closeSidebar);
    $("#approvals-btn").addEventListener("click", () => {
      if (document.body.classList.contains("approvals-open")) closeApprovals();
      else openApprovals();
    });
    $("#drawer-close").addEventListener("click", closeApprovals);

    $("#scroll-bottom").addEventListener("click", () => scrollChat(true));

    const chat = $("#chat");
    chat.addEventListener(
      "scroll",
      () => {
        if (performance.now() < ignoreScrollUntil) return;
        autoFollow = distanceFromBottom() < 80;
        updateScrollHint();
      },
      { passive: true }
    );
    chat.addEventListener(
      "wheel",
      (event) => {
        if (event.deltaY < 0) {
          autoFollow = false;
          updateScrollHint();
        }
      },
      { passive: true }
    );
    chat.addEventListener("touchmove", updateScrollHint, { passive: true });

    $("#tools-btn").addEventListener("click", () =>
      toggleMenu("#tools-btn", "#tools-menu")
    );
    $("#settings-btn").addEventListener("click", () =>
      toggleMenu("#settings-btn", "#settings-menu")
    );

    $("#backdrop").addEventListener("click", () => {
      closeMenus();
      closeApprovals();
      closeSidebar();
    });

    document.addEventListener("click", (event) => {
      if (!event.target.closest(".menu-wrap")) closeMenus();
      const target = event.target.closest("[data-prompt]");
      if (target) {
        $("#prompt").value = target.dataset.prompt;
        $("#composer").requestSubmit();
      }
    });

    document.addEventListener("keydown", (event) => {
      if (event.key !== "Escape") return;
      closePromptModal();
      closeMenus();
      closeApprovals();
      if (window.innerWidth < 900) closeSidebar();
    });

    window.addEventListener("resize", () => {
      if (window.innerWidth >= 900) {
        document.body.classList.add("sidebar-open");
      }
      syncBackdrop();
      if (autoFollow) scrollChat();
    });

    $("#composer").addEventListener("submit", (event) => {
      event.preventDefault();
      const prompt = $("#prompt").value;
      $("#prompt").value = "";
      autoGrow($("#prompt"));
      submitPrompt(prompt);
    });

    $("#prompt").addEventListener("keydown", (event) => {
      if (event.key === "Enter" && !event.shiftKey) {
        event.preventDefault();
        $("#composer").requestSubmit();
      }
    });

    $("#prompt").addEventListener("input", (event) => autoGrow(event.target));
    $("#new-session").addEventListener("click", newSession);
    $("#refresh-sessions").addEventListener("click", () => loadSessions());

    $("#prompt-open").addEventListener("click", openPromptModal);
    $("#prompt-close").addEventListener("click", closePromptModal);
    $("#prompt-reload").addEventListener("click", () => {
      loadPromptFiles().catch((error) => {
        $("#prompt-meta").textContent = `โหลดไม่ได้: ${error.message}`;
      });
    });
    $("#prompt-save").addEventListener("click", savePromptFile);
    $("#prompt-editor").addEventListener("input", promptMeta);
    for (const tab of document.querySelectorAll(".prompt-tab")) {
      tab.addEventListener("click", () => selectPromptFile(tab.dataset.file));
    }
    $("#prompt-modal").addEventListener("click", (event) => {
      if (event.target === $("#prompt-modal")) closePromptModal();
    });
    const modelSelect = $("#model-select");
    if (modelSelect) {
      modelSelect.addEventListener("change", (event) => {
        localStorage.setItem("par_selected_model", event.target.value);
      });
    }

    $("#max-steps").addEventListener("change", (event) => {
      savePref("maxSteps", Number(event.target.value) || 5);
    });
    $("#enable-mesh").addEventListener("change", (event) => {
      savePref("mesh", event.target.checked);
    });
  }

  async function init() {
    bind();
    applyPrefs();
    syncBackdrop();
    setStatus("พร้อม", "idle");
    await Promise.all([loadModels(), loadTools(), loadSessions(), loadApprovals()]);
    await restoreLastSession();
    autoGrow($("#prompt"));
    updateScrollHint();
  }

  document.addEventListener("DOMContentLoaded", init);
})();
