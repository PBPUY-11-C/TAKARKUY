const form = document.querySelector('#recipe-note-form');
if (form) {
  const field = form.elements.namedItem('content');
  const status = document.querySelector('#recipe-note-status');
  const buttons = [...form.querySelectorAll('button')];

  // Mengirim catatan pribadi ke server; isi kosong berarti catatan dihapus.
  async function save(content) {
    buttons.forEach(button => { button.disabled = true; });
    status.textContent = '';
    try {
      const csrf = document.querySelector('[name=csrfmiddlewaretoken]').value;
      const response = await fetch(form.dataset.url, {
        method: 'POST',
        credentials: 'same-origin',
        headers: {'Content-Type': 'application/json', 'X-CSRFToken': csrf},
        body: JSON.stringify({recipe_code: form.dataset.code, content}),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || 'Catatan gagal disimpan.');
      field.value = content;
      const msg = data.saved ? 'Catatan pribadi tersimpan.' : 'Catatan pribadi dihapus.';
      status.textContent = msg;
      window.TakarKuy?.toast(msg, 'success');
    } catch (error) {
      const errMsg = error.message || 'Catatan gagal disimpan.';
      status.textContent = errMsg;
      window.TakarKuy?.toast(errMsg, 'error');
    } finally {
      buttons.forEach(button => { button.disabled = false; });
    }
  }

  form.addEventListener('submit', event => {
    event.preventDefault();
    save(field.value);
  });
  document.querySelector('#clear-recipe-note')?.addEventListener('click', async () => {
    if (!field.value.trim()) { save(''); return; }
    const ok = window.TakarKuy?.confirm
      ? await window.TakarKuy.confirm({
          title: 'Hapus catatan pribadi?',
          body: 'Catatan pribadi untuk resep ini akan dihapus.',
          confirmLabel: 'Hapus',
          danger: true,
        })
      : false;
    if (ok) save('');
  });
}
