/* Composer tools: model picker + workspace file attachments.
 * Classic script (no build step) loaded before app.js. app.js owns auth and
 * calls PARComposer.setModels() once /api/agent/models answers.
 */
(() => {
  "use strict";

  const MODEL_KEY = "par_selected_model";
  const MAX_FILES = 5;

  const state = {
    models: [],
    defaultModel: "",
    model: localStorage.getItem(MODEL_KEY) || "",
    attachments: [],
    fetchJson: null,
  };

  const $ = (sel) => document.querySelector(sel);

  // ------------------------------------------------------------- menus

  function closeMenus() {
    for (const menu of document.querySelectorAll(".composer .dropdown")) {
      menu.hidden = true;
    }
    for (const id of ["#attach-btn", "#model-picker"]) {
      const button = $(id);
      if (button) button.setAttribute("aria-expanded", "false");
    }
  }

  function toggleMenu(buttonSel, menuSel) {
    const button = $(buttonSel);
    const menu = $(menuSel);
    if (!button || !menu) return;
    const willOpen = menu.hidden;
    closeMenus();
    menu.hidden = !willOpen;
    button.setAttribute("aria-expanded", String(willOpen));
  }

  // --------------------------------------------------------- model picker

  function badgeFor(id) {
    return /free/i.test(id) ? "Free" : "";
  }

  function syncModelLabel() {
    const label = $("#model-label");
    if (label) label.textContent = state.model || "default";
    const badge = $("#model-badge");
    if (badge) badge.hidden = !badgeFor(state.model);
  }

  function renderModelMenu() {
    const menu = $("#model-menu");
    if (!menu) return;
    menu.replaceChildren();

    const models = state.models.length
      ? state.models
      : [{ id: state.defaultModel || "default" }];

    for (const item of models) {
      const option = document.createElement("button");
      option.type = "button";
      option.className = "model-option";
      option.setAttribute("role", "option");
      option.dataset.model = item.id;
      if (item.id === state.model) {
        option.classList.add("is-active");
        option.setAttribute("aria-selected", "true");
      }

      const name = document.createElement("span");
      name.className = "model-name";
      name.textContent = item.id;
      option.appendChild(name);

      const badgeText = badgeFor(item.id);
      if (badgeText) {
        const badge = document.createElement("span");
        badge.className = "model-badge";
        badge.textContent = badgeText;
        option.appendChild(badge);
      }

      option.addEventListener("click", () => selectModel(item.id));
      menu.appendChild(option);
    }
  }

  function selectModel(id) {
    if (!id) return;
    state.model = id;
    localStorage.setItem(MODEL_KEY, id);
    syncModelLabel();
    renderModelMenu();
    closeMenus();
  }

  function setModels(payload) {
    const models = (payload && payload.models) || [];
    state.models = models;
    state.defaultModel = (payload && payload.default_model) || "";
    const ids = models.map((item) => item.id);

    if (!state.model || (ids.length && ids.indexOf(state.model) === -1)) {
      state.model =
        state.defaultModel && ids.indexOf(state.defaultModel) !== -1
          ? state.defaultModel
          : ids[0] || state.defaultModel || "";
      if (state.model) localStorage.setItem(MODEL_KEY, state.model);
    }

    syncModelLabel();
    renderModelMenu();
  }

  // ---------------------------------------------------------- attachments

  function renderAttachments() {
    const box = $("#attachments");
    if (!box) return;
    box.replaceChildren();
    box.hidden = state.attachments.length === 0;

    for (const file of state.attachments) {
      const chip = document.createElement("span");
      chip.className = "attach-chip";
      chip.title = file.truncated ? "แนบแล้ว (ตัดที่ 64KB)" : "แนบเป็น context";

      const name = document.createElement("span");
      name.textContent = file.path;
      chip.appendChild(name);

      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "attach-remove";
      remove.textContent = "×";
      remove.title = "เอาไฟล์ออก";
      remove.addEventListener("click", () => {
        state.attachments = state.attachments.filter((item) => item !== file);
        renderAttachments();
      });
      chip.appendChild(remove);
      box.appendChild(chip);
    }
  }

  function fenceFor(text) {
    return text.indexOf("```") === -1 ? "```" : "````";
  }

  function getWorkspaceContext() {
    if (state.attachments.length === 0) return "";
    const parts = ["ไฟล์ที่แนบจาก workspace:"];
    for (const file of state.attachments) {
      const fence = fenceFor(file.content);
      const note = file.truncated ? " (ตัดเนื้อหาที่เกิน 64KB)" : "";
      parts.push(
        "### " + file.path + note + "\n" + fence + "\n" + file.content + "\n" + fence
      );
    }
    return parts.join("\n\n");
  }

  async function attachPath(rawPath) {
    const path = (rawPath || "").trim();
    if (!path) return;
    const meta = $("#attach-meta");

    if (state.attachments.length >= MAX_FILES) {
      if (meta) meta.textContent = `แนบได้สูงสุด ${MAX_FILES} ไฟล์`;
      return;
    }
    if (state.attachments.some((file) => file.path === path)) {
      if (meta) meta.textContent = "แนบไฟล์นี้แล้ว";
      return;
    }

    if (meta) meta.textContent = "กำลังโหลด...";
    try {
      const response = await state.fetchJson(
        `/api/agent/workspace/file?path=${encodeURIComponent(path)}`
      );
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || `HTTP ${response.status}`);

      state.attachments.push(data);
      renderAttachments();
      const input = $("#attach-path");
      if (input) input.value = "";
      const row = $("#attach-row");
      if (row) row.hidden = true;
      if (meta) {
        meta.textContent = data.truncated
          ? `แนบแล้ว · ${data.path} (ตัดที่ 64KB)`
          : `แนบแล้ว · ${data.path}`;
      }
    } catch (error) {
      if (meta) meta.textContent = `แนบไม่ได้: ${error.message}`;
    }
  }

  function showAttachRow() {
    closeMenus();
    const row = $("#attach-row");
    if (!row) return;
    row.hidden = false;
    const input = $("#attach-path");
    if (input) input.focus();
  }

  // -------------------------------------------------------------- wiring

  function bind() {
    const attachBtn = $("#attach-btn");
    if (attachBtn) {
      attachBtn.addEventListener("click", () =>
        toggleMenu("#attach-btn", "#attach-menu")
      );
    }
    const modelPicker = $("#model-picker");
    if (modelPicker) {
      modelPicker.addEventListener("click", () =>
        toggleMenu("#model-picker", "#model-menu")
      );
    }
    const attachFile = $("#attach-file");
    if (attachFile) attachFile.addEventListener("click", showAttachRow);

    const submit = $("#attach-submit");
    if (submit) {
      submit.addEventListener("click", () => {
        const input = $("#attach-path");
        attachPath(input ? input.value : "");
      });
    }
    const cancel = $("#attach-cancel");
    if (cancel) {
      cancel.addEventListener("click", () => {
        const row = $("#attach-row");
        if (row) row.hidden = true;
        const meta = $("#attach-meta");
        if (meta) meta.textContent = "";
      });
    }
    const input = $("#attach-path");
    if (input) {
      input.addEventListener("keydown", (event) => {
        if (event.key === "Enter") {
          event.preventDefault();
          attachPath(input.value);
        }
        if (event.key === "Escape") {
          const row = $("#attach-row");
          if (row) row.hidden = true;
        }
      });
    }

    document.addEventListener("click", (event) => {
      if (!event.target.closest(".composer .menu-wrap")) closeMenus();
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape") closeMenus();
    });
  }

  window.PARComposer = {
    init(options = {}) {
      state.fetchJson =
        options.fetchJson || ((path) => fetch(path, { credentials: "same-origin" }));
      bind();
      syncModelLabel();
      renderModelMenu();
    },
    setModels,
    getModel() {
      return state.model;
    },
    getWorkspaceContext,
    clearAttachments() {
      state.attachments = [];
      renderAttachments();
    },
  };
})();
