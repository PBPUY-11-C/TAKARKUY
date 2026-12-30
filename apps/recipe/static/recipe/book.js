const detail = document.querySelector('#recipe-detail');
const csrf = document.querySelector('#csrf-bootstrap [name=csrfmiddlewaretoken]')?.value
  || document.querySelector('[name=csrfmiddlewaretoken]')?.value
  || '';
const message = document.querySelector('#page-message');
// Mengirim POST JSON dengan token CSRF; respons non-OK dilempar sebagai Error berisi pesan server.
async function post(url, payload) {
  const response = await fetch(url, {method: 'POST', credentials: 'same-origin',
    headers: {'Content-Type': 'application/json', 'X-CSRFToken': csrf}, body: JSON.stringify(payload)})
    .catch(() => { throw new Error('Koneksi terputus. Periksa internetmu lalu coba lagi, ya.'); });
  const data = await response.json().catch(() => ({error: 'Sesi halaman ini sudah habis. Muat ulang halaman, ya.'}));
  if (!response.ok) throw new Error(data.error || 'Permintaan gagal.');
  return data;
}
// Menampilkan pesan error di area pesan halaman.
function showError(error) { message.textContent = error.message; message.hidden = false; }
// Pil filter langsung menerapkan pilihan; kotak cari tetap dikirim lewat Enter.
const filterForm = document.querySelector('.search-panel');
filterForm?.addEventListener('change', (event) => { if (event.target.name !== 'q') filterForm.requestSubmit(); });
for (const button of document.querySelectorAll('[data-remove-favorite]')) {
  button.addEventListener('click', async () => {
    button.disabled = true;
    try { await post(button.dataset.url, {recipe_code: button.dataset.removeFavorite, favorite: false}); location.reload(); }
    catch (error) { showError(error); button.disabled = false; }
  });
}
if (detail) {
  const favorite = document.querySelector('#favorite-button');
  favorite.addEventListener('click', async () => {
    favorite.disabled = true;
    try {
      await post(detail.dataset.favoriteUrl, {recipe_code: detail.dataset.code,
        favorite: favorite.getAttribute('aria-pressed') !== 'true'});
      location.reload();
    } catch (error) { showError(error); favorite.disabled = false; }
  });
}
