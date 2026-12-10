/* Personal Agent Runtime - Web UI
 * Talks to the FastAPI backend with plain fetch + SSE. No build step, no CDN.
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
  };

  // ---------------------------------------------------------------- helpers

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function shortId(id, len = 10) {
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

  function setStatus(text, kind = "idle") {
    const status = $("#status");
    status.textContent = text;
    status.className = `status ${kind}`;
  }

  function setBusy(value) {
    state.busy = value;
    $("#send").disabled = value;
    $("#prompt").disabled = value;
    if (value) {
      setStatus("กำลังทำงาน...", "busy");
    } else {
      setStatus("พร้อม", "idle");
    }
  }

  function scrollChat() {
    const chat = $("#chat");
    chat.scrollTop = chat.scrollHeight;
  }

  async function api(path, options = {}) {
    const response = await fetch(path, {
      headers: { "Content-Type": "application/json" },
      ...options,
    });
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

  // ---------------------------------------------------------------- chat UI

  function removeWelcome() {
    const welcome = document.querySelector(".welcome");
    if (welcome) welcome.remove();
  }

  function addUserMessage(text) {
    removeWelcome();
    const root = el("div", "msg user");
    root.appendChild(el("div", "avatar", "🧑"));
    const body = el("div", "body");
    body.appendChild(el("div", "text", text));
    root.appendChild(body);
    $("#chat").appendChild(root);
    scrollChat();
  }

  function addLogEntry(logEl, kind, label, payload, isError = false) {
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
    logEl.appendChild(line);
    scrollChat();
  }

  function createAgentBubble() {
    removeWelcome();
    const root = el("div", "msg agent");
    root.appendChild(el("div", "avatar", "💘"));

    const body = el("div", "body");
    const log = el("div", "worklog");
    const text = el("div", "text thinking");
    for (let i = 0; i < 3; i += 1) text.appendChild(el("i"));
    text.appendChild(el("span", null, " กำลังคิด..."));

    body.appendChild(log);
    body.appendChild(text);
    root.appendChild(body);
    $("#chat").appendChild(root);
    scrollChat();

    const setText = (value) => {
      const content = value === undefined || value === null ? "" : String(value);
      text.className = "text";
      text.textContent = content || "(ไม่มีคำตอบ)";
      scrollChat();
    };

    const showThinking = () => {
      text.className = "text thinking";
      text.replaceChildren();
      for (let i = 0; i < 3; i += 1) text.appendChild(el("i"));
      text.appendChild(el("span", null, " กำลังคิด..."));
      scrollChat();
    };

    return { root, log, text, setText, showThinking };
  }

  function renderHistory(messages) {
    removeWelcome();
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
      const root = el("div", `msg ${msg.role === "user" ? "user" : "agent"}`);
      root.appendChild(
        el("div", "avatar", msg.role === "user" ? "🧑" : "💘")
      );
      const body = el("div", "body");
      body.appendChild(el("div", "text", msg.content));
      root.appendChild(body);
      chat.appendChild(root);
    }
    scrollChat();
  }

  function buildWelcome() {
    const welcome = el("div", "welcome");
    const title = el("h2", null, "สวัสดีครับพี่โจ 👋");
    const subtitle = el(
      "p",
      null,
      "พิมพ์คำสั่ง แล้ว agent จะคิด ใช้เครื่องมือ และตอบกลับให้"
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
    welcome.append(title, subtitle, suggestions);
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
      const payload = JSON.parse(dataLines.join("\n"));
      return { event, payload };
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

  function handleAgentEvent(bubble, eventName, payload) {
    const data = payload.data || {};
    switch (eventName) {
      case "run_started":
        addLogEntry(bubble.log, "run", `▶ เริ่มทำงาน (${data.model || "model"})`);
        break;
      case "step_started":
        addLogEntry(bubble.log, "step", `— step ${payload.step_number}`);
        break;
      case "tool_call":
        addLogEntry(bubble.log, "tool", `→ ${data.name}`, data.arguments);
        break;
      case "tool_result":
        addLogEntry(bubble.log, "result", `← ${data.name}`, data.output, data.is_error);
        break;
      case "awaiting_approval":
        bubble.setText("⏸ หยุดรออนุมัติ — ดูการ์ดด้านซ้ายหรือรายการรออนุมัติ");
        break;
      case "final_answer":
        bubble.setText(data.answer);
        break;
      case "max_steps":
        bubble.setText(data.answer || "หยุดเพราะใช้ครบจำนวน step ที่กำหนด");
        break;
      case "error":
        bubble.setText(`❌ เกิดข้อผิดพลาด: ${data.detail || "unknown error"}`);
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
      $("#session-title").textContent = preview(prompt, 40);
    }

    addUserMessage(prompt);
    const bubble = createAgentBubble();
    setBusy(true);

    const payload = {
      prompt,
      session_id: state.sessionId,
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
      open.appendChild(el("span", "sid", shortId(session.session_id, 16)));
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

  async function openSession(sessionId) {
    if (state.busy) return;
    try {
      const response = await api(`/api/agent/sessions/${encodeURIComponent(sessionId)}`);
      const data = await response.json();
      state.sessionId = sessionId;
      $("#session-title").textContent = "เซสชันเดิม";
      $("#session-id-label").textContent = sessionId;
      renderHistory(data.messages || []);
      await loadSessions();
    } catch (error) {
      setStatus(`เปิดเซสชันไม่ได้: ${error.message}`, "error");
    }
  }

  async function deleteSession(sessionId) {
    if (!window.confirm(`ลบเซสชัน ${shortId(sessionId, 16)} ?`)) return;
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
    $("#session-title").textContent = "แชทใหม่";
    $("#session-id-label").textContent = "ยังไม่ได้ระบุ session";
    $("#chat").replaceChildren(buildWelcome());
    $("#prompt").value = "";
    $("#prompt").focus();
    document
      .querySelectorAll(".session-item.active")
      .forEach((node) => node.classList.remove("active"));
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
      const risk = el(
        "span",
        `risk ${tool.risk_level}`,
        RISK_LABEL[tool.risk_level] || tool.risk_level
      );
      meta.appendChild(risk);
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
    card.appendChild(el("div", "hint", `run ${shortId(approval.run_id)}`));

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
      if (approvals.length === 0) {
        container.appendChild(el("p", "empty", "ไม่มีรายการ"));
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

  async function decideApproval(runId, approved) {
    if (state.busy) return;
    setBusy(true);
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
      const bubble = createAgentBubble();
      if (result.stop_reason === "awaiting_approval") {
        bubble.setText("⏸ ยังมีรายการรออนุมัติอีกรอบ");
      } else {
        bubble.setText(result.answer);
      }
      await Promise.all([loadApprovals(), loadSessions()]);
    } catch (error) {
      setStatus(`อนุมัติไม่สำเร็จ: ${error.message}`, "error");
    } finally {
      setBusy(false);
    }
  }

  // ---------------------------------------------------------------- wiring

  function autoGrow(textarea) {
    textarea.style.height = "auto";
    textarea.style.height = `${Math.min(textarea.scrollHeight, 180)}px`;
  }

  function bind() {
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

    document.addEventListener("click", (event) => {
      const target = event.target.closest("[data-prompt]");
      if (!target) return;
      $("#prompt").value = target.dataset.prompt;
      $("#composer").requestSubmit();
    });
  }

  async function init() {
    bind();
    setStatus("พร้อม", "idle");
    await Promise.all([loadTools(), loadSessions(), loadApprovals()]);
  }

  document.addEventListener("DOMContentLoaded", init);
})();
