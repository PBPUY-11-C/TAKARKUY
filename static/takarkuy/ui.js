(() => {
  let stack;
  let confirmDialog;

  const TOAST_ICONS = {
    success: '<svg class="toast-icon" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="10"/><path d="M8.5 12.5 11 15l4.8-5.5"/></svg>',
    error: '<svg class="toast-icon" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="10"/><path d="M12 7.5v5.5M12 16.5h.01"/></svg>',
    warning: '<svg class="toast-icon" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="10"/><path d="M12 7.5v5.5M12 16.5h.01"/></svg>',
    info: '<svg class="toast-icon" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="10"/><path d="M12 11v5.5M12 7.5h.01"/></svg>',
  };

  function dismissToast(item) {
    if (!item || !item.isConnected || item.classList.contains("leaving")) return;
    item.classList.add("leaving");
    const done = () => item.remove();
    item.addEventListener("animationend", done, { once: true });
    setTimeout(done, 240);
  }

  // Tampilkan toast (maks 3 sekaligus), hilang otomatis setelah 4 detik (7 detik untuk error).
  function toast(message, tone = "success", options = {}) {
    if (!message) return;
    const kind = TOAST_ICONS[tone] ? tone : "success";
    if (!stack) {
      stack = document.createElement("div");
      stack.className = "toast-stack";
      stack.setAttribute("role", "status");
      stack.setAttribute("aria-live", "polite");
      document.body.append(stack);
    }
    const item = document.createElement("div");
    item.className = `toast ${kind}`;
    item.innerHTML = TOAST_ICONS[kind];
    const text = document.createElement("p");
    text.textContent = message;
    item.append(text);

    if (options && options.action && options.action.label && typeof options.action.onClick === "function") {
      const act = document.createElement("button");
      act.type = "button";
      act.className = "toast-action";
      act.textContent = options.action.label;
      act.addEventListener("click", () => {
        options.action.onClick();
        dismissToast(item);
      });
      item.append(act);
    }

    const close = document.createElement("button");
    close.type = "button";
    close.className = "toast-close";
    close.setAttribute("aria-label", "Tutup notifikasi");
    close.textContent = "×";
    close.addEventListener("click", () => dismissToast(item));
    item.append(close);

    stack.append(item);
    while (stack.children.length > 3) stack.firstElementChild.remove();
    const duration = typeof options?.duration === "number" ? options.duration : (kind === "error" ? 7000 : 4000);
    setTimeout(() => dismissToast(item), duration);
  }

  // Dialog konfirmasi kustom pengganti window.confirm (F-08).
  function confirm({ title = "Konfirmasi", body = "", confirmLabel = "Lanjutkan", cancelLabel = "Batal", danger = false } = {}) {
    return new Promise((resolve) => {
      if (!confirmDialog) {
        confirmDialog = document.createElement("dialog");
        confirmDialog.className = "tk-confirm";
        confirmDialog.innerHTML = `
          <div class="tk-confirm-box">
            <h3 class="tk-confirm-title"></h3>
            <p class="tk-confirm-body"></p>
            <div class="tk-confirm-actions">
              <button type="button" class="btn btn-secondary tk-confirm-cancel"></button>
              <button type="button" class="btn tk-confirm-ok"></button>
            </div>
          </div>`;
        document.body.append(confirmDialog);
      }
      const titleEl = confirmDialog.querySelector(".tk-confirm-title");
      const bodyEl = confirmDialog.querySelector(".tk-confirm-body");
      const cancelBtn = confirmDialog.querySelector(".tk-confirm-cancel");
      const okBtn = confirmDialog.querySelector(".tk-confirm-ok");

      titleEl.textContent = title;
      bodyEl.textContent = body;
      bodyEl.hidden = !body;
      cancelBtn.textContent = cancelLabel;
      okBtn.textContent = confirmLabel;
      okBtn.className = `btn tk-confirm-ok ${danger ? "btn-danger-solid" : "btn-primary"}`;

      const finish = (result) => {
        confirmDialog.removeEventListener("cancel", onCancel);
        cancelBtn.removeEventListener("click", onCancel);
        okBtn.removeEventListener("click", onOk);
        if (confirmDialog.open) confirmDialog.close();
        resolve(result);
      };
      const onCancel = (e) => { if (e && e.preventDefault) e.preventDefault(); finish(false); };
      const onOk = () => finish(true);

      confirmDialog.addEventListener("cancel", onCancel);
      cancelBtn.addEventListener("click", onCancel);
      okBtn.addEventListener("click", onOk);
      if (typeof confirmDialog.showModal === "function") {
        confirmDialog.showModal();
      } else {
        confirmDialog.setAttribute("open", "");
      }
      okBtn.focus();
    });
  }

  // Simpan pesan ke sessionStorage agar muncul sebagai toast setelah halaman berikutnya dimuat.
  function flash(message, tone = "success") {
    try { sessionStorage.setItem("takarkuy-flash", JSON.stringify({ message, tone })); } catch {  }
  }

  window.TakarKuy = { toast, flash, confirm };

  // Samakan aria-checked semua tombol tema dengan tema aktif di <html>.
  function syncThemeButtons() {
    const dark = document.documentElement.dataset.theme === "dark";
    document.querySelectorAll("[data-theme-toggle]").forEach((button) => {
      button.setAttribute("aria-checked", String(dark));
    });
  }

  document.addEventListener("click", (event) => {
    if (!event.target.closest("[data-theme-toggle]")) return;
    const theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem("takarkuy-theme", theme); } catch {  }
    syncThemeButtons();
  });
  document.addEventListener("DOMContentLoaded", syncThemeButtons);

  document.addEventListener("submit", (event) => {
    const form = event.target;
    const confirmText = form.dataset.confirm;
    if (confirmText && !form.dataset.confirmed) {
      event.preventDefault();
      const isDanger = /hapus|keluar/i.test(confirmText);
      confirm({
        title: isDanger ? "Konfirmasi" : "Lanjutkan?",
        body: confirmText,
        confirmLabel: /hapus/i.test(confirmText) ? "Hapus" : "Lanjutkan",
        danger: isDanger,
      }).then((ok) => {
        if (!ok) return;
        form.dataset.confirmed = "1";
        form.requestSubmit ? form.requestSubmit() : form.submit();
      });
      return;
    }
    delete form.dataset.confirmed;
    if (event.defaultPrevented) return;
    const button = event.submitter || form.querySelector('[type="submit"]');
    if (!button || button.dataset.noBusy !== undefined) return;
    setTimeout(() => {
      button.setAttribute("aria-busy", "true");
      button.disabled = true;
    });
  });

  window.addEventListener("pageshow", () => {
    document.querySelectorAll('[aria-busy="true"]').forEach((button) => {
      button.removeAttribute("aria-busy");
      button.disabled = false;
    });
  });

  document.addEventListener("keydown", (event) => {
    if (event.key !== "/" || event.ctrlKey || event.metaKey || event.altKey) return;
    const target = event.target;
    if (target.closest("input, textarea, select, [contenteditable]")) return;
    const search = document.querySelector("[data-search-shortcut]");
    if (!search) return;
    event.preventDefault();
    search.focus();
    search.select();
  });

  document.addEventListener("DOMContentLoaded", () => {
    try {
      const saved = JSON.parse(sessionStorage.getItem("takarkuy-flash") || "null");
      sessionStorage.removeItem("takarkuy-flash");
      if (saved) toast(saved.message, saved.tone);
    } catch {  }
    document.querySelectorAll("[data-flash]").forEach((element) => toast(element.textContent.trim(), element.dataset.flash));
  });
})();
