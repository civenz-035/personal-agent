/* WhatsApp Gateway (Baileys) status, QR viewer, and test-send modal. */
(() => {
  const openBtn = document.getElementById("whatsapp-open");
  const modal = document.getElementById("whatsapp-modal");
  const closeBtn = document.getElementById("wa-close");
  const refreshBtn = document.getElementById("wa-refresh");
  const resetBtn = document.getElementById("wa-reset");
  const settingsMenu = document.getElementById("settings-menu");
  const settingsBtn = document.getElementById("settings-btn");

  const badgeEl = document.getElementById("wa-badge");
  const phoneEl = document.getElementById("wa-phone");
  const urlEl = document.getElementById("wa-gateway-url");
  const qrWrap = document.getElementById("wa-qr-wrap");
  const qrImg = document.getElementById("wa-qr-img");
  const errorEl = document.getElementById("wa-error");

  const testForm = document.getElementById("wa-test-form");
  const toInput = document.getElementById("wa-to");
  const textInput = document.getElementById("wa-text");
  const sendMeta = document.getElementById("wa-send-meta");

  if (!openBtn || !modal) return;

  // Baileys rotates the QR every ~20s, so keep polling while the modal is open.
  const POLL_MS = 5000;
  let pollTimer = null;
  let inFlight = false;

  function startPolling() {
    if (pollTimer !== null) return;
    pollTimer = window.setInterval(() => {
      if (document.visibilityState !== "visible") return;
      refreshStatus({ silent: true });
    }, POLL_MS);
  }

  function stopPolling() {
    if (pollTimer === null) return;
    window.clearInterval(pollTimer);
    pollTimer = null;
  }

  async function refreshStatus({ silent = false } = {}) {
    if (inFlight) return;
    inFlight = true;

    if (!silent) {
      badgeEl.textContent = "กำลังตรวจสอบ...";
      badgeEl.className = "wa-badge";
      errorEl.textContent = "";
    }

    try {
      const resp = await fetch("/api/channels/baileys/status");
      const data = await resp.json();
      urlEl.textContent = data.gateway_url ? `Gateway: ${data.gateway_url}` : "";

      if (!data.configured) {
        badgeEl.textContent = "ยังไม่ได้ตั้งค่า";
        badgeEl.className = "wa-badge is-warn";
        phoneEl.textContent = "";
        qrWrap.hidden = true;
        errorEl.textContent = data.error || "";
        return;
      }

      if (!data.online) {
        badgeEl.textContent = "Gateway ออฟไลน์";
        badgeEl.className = "wa-badge is-err";
        phoneEl.textContent = "";
        qrWrap.hidden = true;
        errorEl.textContent = data.error || "ไม่สามารถเชื่อมต่อ Baileys gateway ได้";
        return;
      }

      if (data.connected) {
        badgeEl.textContent = "เชื่อมต่อแล้ว";
        badgeEl.className = "wa-badge is-ok";
        phoneEl.textContent = data.phoneNumber ? `เบอร์: ${data.phoneNumber}` : "";
        qrWrap.hidden = true;
      } else if (data.qrDataUrl) {
        badgeEl.textContent = "รอสแกน QR";
        badgeEl.className = "wa-badge is-warn";
        phoneEl.textContent = "";
        qrImg.src = data.qrDataUrl;
        qrWrap.hidden = false;
      } else {
        badgeEl.textContent = "ยังไม่เชื่อมต่อ";
        badgeEl.className = "wa-badge is-warn";
        phoneEl.textContent = "";
        qrWrap.hidden = true;
      }

      if (data.error) {
        errorEl.textContent = data.error;
      }
    } catch (err) {
      badgeEl.textContent = "ตรวจสอบไม่สำเร็จ";
      badgeEl.className = "wa-badge is-err";
      errorEl.textContent = String(err);
    } finally {
      inFlight = false;
    }
  }

  function openModal() {
    if (settingsMenu) settingsMenu.hidden = true;
    if (settingsBtn) settingsBtn.setAttribute("aria-expanded", "false");
    modal.hidden = false;
    refreshStatus();
    startPolling();
  }

  function closeModal() {
    modal.hidden = true;
    stopPolling();
  }

  openBtn.addEventListener("click", openModal);
  closeBtn?.addEventListener("click", closeModal);
  refreshBtn?.addEventListener("click", () => refreshStatus());
  resetBtn?.addEventListener("click", async () => {
    badgeEl.textContent = "กำลังสร้าง QR ใหม่...";
    badgeEl.className = "wa-badge";
    errorEl.textContent = "";
    try {
      const resp = await fetch("/api/channels/baileys/reset", { method: "POST" });
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({}));
        throw new Error(err.detail || resp.statusText);
      }
      setTimeout(() => refreshStatus({ silent: true }), 1800);
      startPolling();
    } catch (err) {
      badgeEl.textContent = "รีเซ็ตไม่สำเร็จ";
      badgeEl.className = "wa-badge is-err";
      errorEl.textContent = String(err);
    }
  });
  modal.addEventListener("click", (ev) => {
    if (ev.target === modal) closeModal();
  });

  testForm?.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const to = (toInput?.value || "").trim();
    const text = (textInput?.value || "").trim();
    if (!to || !text) {
      sendMeta.textContent = "กรุณากรอกเบอร์และข้อความ";
      return;
    }

    sendMeta.textContent = "กำลังส่ง...";
    try {
      const resp = await fetch("/api/channels/baileys/send", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ to, text }),
      });
      const data = await resp.json();
      if (!resp.ok || data.success === false) {
        sendMeta.textContent = data.detail || data.error || "ส่งไม่สำเร็จ";
        return;
      }
      sendMeta.textContent = "ส่งเรียบร้อย";
      if (textInput) textInput.value = "";
    } catch (err) {
      sendMeta.textContent = String(err);
    }
  });
})();
