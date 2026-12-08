(() => {
  const popup = document.querySelector('[data-unsaved-popup]');
  const forms = [...document.querySelectorAll('.settings-panel form')];
  if (!popup || !forms.length) return;

  // Serialisasi isi semua form pengaturan (tanpa CSRF, version, action) untuk dibandingkan.
  const snapshot = () => JSON.stringify(forms.map(form => [...new FormData(form)]
    .filter(([name]) => !['csrfmiddlewaretoken', 'version', 'action'].includes(name))));
  const original = snapshot();
  // True bila server menandai form kotor sejak awal atau isi form berubah dari snapshot awal.
  const dirty = () => popup.dataset.initialDirty === 'true' || snapshot() !== original;
  let leaving = false;
  let pending;
  let opener;
  popup.addEventListener('keydown', event => {
    if (event.key !== 'Tab') return;
    const buttons = [...popup.querySelectorAll('button:not(:disabled)')]
      .filter(button => button.getClientRects().length);
    const first = buttons[0];
    const last = buttons[buttons.length - 1];
    if (first && ((event.shiftKey && document.activeElement === first)
      || (!event.shiftKey && document.activeElement === last))) {
      event.preventDefault();
      (event.shiftKey ? last : first).focus();
    }
  });
  // Minta konfirmasi sebelum meninggalkan halaman; dialog modal, atau window.confirm sebagai cadangan.
  function confirmLeave(action) {
    if (typeof popup.showModal !== 'function') {
      if (window.TakarKuy?.confirm) {
        window.TakarKuy.confirm({
          title: 'Perubahan belum disimpan',
          body: 'Tinggalkan halaman ini tanpa menyimpan?',
          confirmLabel: 'Tinggalkan',
          cancelLabel: 'Tetap di sini',
          danger: true,
        }).then((ok) => {
          if (ok) { leaving = true; action(); }
        });
      }
      return;
    }
    pending = action;
    if (!popup.open) {
      opener = document.activeElement;
      popup.showModal();
    }
  }
  popup.querySelector('[data-unsaved-stay]').addEventListener('click', () => popup.close());
  popup.querySelector('[data-unsaved-leave]').addEventListener('click', () => {
    const action = pending;
    leaving = true;
    popup.close();
    action?.();
  });
  popup.addEventListener('close', () => {
    pending = undefined;
    if (!leaving && opener?.isConnected) opener.focus();
    opener = undefined;
  });

  document.addEventListener('click', event => {
    if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey
      || event.shiftKey || event.altKey || leaving || !dirty()) return;
    const link = event.target.closest('a[href]');
    if (!link || link.hasAttribute('download') || (link.target && link.target !== '_self')) return;
    const url = new URL(link.href, window.location.href);
    if (!['http:', 'https:'].includes(url.protocol)) return;
    const samePage = url.origin === location.origin && url.pathname === location.pathname
      && url.search === location.search;
    if (samePage && (url.hash || link.getAttribute('href').startsWith('#'))) return;
    event.preventDefault();
    confirmLeave(() => window.location.assign(url.href));
  });

  document.addEventListener('submit', event => {
    if (forms.includes(event.target) || leaving || !dirty()) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    const form = event.target;
    const submitter = event.submitter;
    confirmLeave(() => submitter ? form.requestSubmit(submitter) : form.requestSubmit());
  }, true);
  document.addEventListener('submit', event => {
    if (forms.includes(event.target) && !event.defaultPrevented) leaving = true;
  });
  window.addEventListener('beforeunload', event => {
    if (leaving || !dirty()) return;
    event.preventDefault();
    event.returnValue = '';
  });
  window.addEventListener('pageshow', () => { leaving = false; });
})();
