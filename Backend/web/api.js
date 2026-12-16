(() => {
  const API = location.protocol.startsWith('http') ? location.origin : 'http://127.0.0.1:8000';
  const PLANT = { tomat: 'Tomat', cabai: 'cabai', jagung: 'Jagung' };
  let token = null;

  const esc = s => String(s ?? '').replace(/[&<>"']/g, c =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const cap = s => { s = String(s || '').trim(); return s.charAt(0).toUpperCase() + s.slice(1); };
  const val = id => document.getElementById(id).value.trim();

  async function req(path, method = 'GET', form) {
    const body = form instanceof FormData ? form : form ? new URLSearchParams(form) : undefined;
    const res = await fetch(API + path, { method, body, headers: token ? { Authorization: 'Bearer ' + token } : {} });
    const data = await res.json().catch(() => ({}));
    if (res.status === 401 && token) { window.logout(); }
    if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Permintaan gagal');
    return data;
  }

  async function load() {
    const admin = appState.currentUser.role === 'admin';
    const diseases = await req(admin ? '/api/admin/diseases' : '/api/creative/diseases');
    let products = [];
    if (admin) {
      products = await req('/api/admin/products');
      const orders = await req('/api/web/orders');
      appState.orders = orders.map(o => ({
        ...o, id: o.id, pembeli: esc(o.pembeli), alamat: esc(o.alamat), metode: esc(o.metode),
        bukti_url: '', status: o.status === 'Menunggu Konfirmasi' ? 'Menunggu Pembayaran' : o.status,
      }));
    }
    appState.products = products.map(p => ({
      id: String(p.id), nama: esc(p.name), kategori: cap(p.category), harga: p.price, stok: p.stock,
      deskripsi: esc(p.label_dose || ''), disease_id: p.disease_id, dose: p.dose_per_hectare, unit: p.unit,
    }));
    appState.diseases = diseases.map(d => ({
      id: String(d.id), tanaman: PLANT[d.plant_name] || d.plant_name, bagian: 'Daun',
      nama_penyakit: esc(d.disease_name), gejala: esc(d.description), penyebab: '-', penanganan: '-',
      obat_ids: products.filter(p => p.disease_id === d.id).map(p => String(p.id)),
    }));
    const assets = await req('/api/creative/assets');
    appState.creativeContents = assets.map(a => ({
      id: String(a.id), judul: esc(a.title), jenis: esc(a.asset_type), file_url: API + '/' + a.file_url,
      ukuran: '-', waktu_unggah: '-', tayang: 0, klik: 0, ar_views: 0,
    }));
    renderContent();
  }

  async function run(job, message) {
    try { await job(); await load(); closeModal(); showToast(message); }
    catch (err) { showToast(err.message, 'danger'); }
  }

  window.handleLogin = async e => {
    e.preventDefault();
    const email = val('login-email').toLowerCase();
    try {
      const r = await req('/api/login', 'POST', { username: email.split('@')[0], password: document.getElementById('login-password').value });
      token = r.token;
      loginAs(r.role, email);
      await load();
    } catch (err) { showToast(err.message, 'danger'); }
  };
  window.quickLogin = () => showToast('Masukkan email dan password asli.', 'warning');
  window.switchRoleDemo = () => window.logout();
  const originalLogout = window.logout;
  window.logout = () => { token = null; originalLogout(); };

  window.saveDisease = (e, id) => {
    e.preventDefault();
    const form = { plant_name: val('d-tanaman').toLowerCase(), disease_name: val('d-nama'), description: val('d-gejala') };
    if (id) return run(() => req('/api/admin/diseases/' + id, 'PUT', form), 'Penyakit diperbarui');
    const label = prompt('Label AI penyakit ini (contoh: tomat_busuk_daun):');
    if (!label) return;
    run(() => req('/api/admin/diseases', 'POST', { ...form, ai_label: label.trim() }), 'Penyakit ditambahkan');
  };
  window.deleteDisease = id => confirm('Hapus penyakit ini?') &&
    run(() => req('/api/admin/diseases/' + id, 'DELETE'), 'Penyakit dihapus');

  const productForm = (p, o = {}) => ({
    name: p.nama, category: p.kategori.toLowerCase(), price: p.harga, stock: p.stok,
    dose_per_hectare: p.dose || 0, unit: p.unit || 'liter', ...o,
  });

  window.saveProduct = (e, id) => {
    e.preventDefault();
    const edit = { nama: val('p-nama'), kategori: val('p-kategori'), harga: Number(val('p-harga')), stok: Number(val('p-stok')) };
    if (id) {
      const old = appState.products.find(p => p.id === id);
      return run(() => req('/api/admin/products/' + id, 'PUT', productForm({ ...old, ...edit })), 'Produk diperbarui');
    }
    const diseaseId = prompt('ID penyakit untuk obat ini:\n' + appState.diseases.map(d => d.id + ' = ' + d.nama_penyakit).join('\n'));
    const dose = prompt('Dosis per hektare (angka saja):');
    const unit = prompt('Satuan (liter atau kg):', 'liter');
    if (!diseaseId || !dose || !unit) return;
    run(() => req('/api/admin/products', 'POST', { ...productForm(edit, { dose_per_hectare: dose, unit }), disease_id: diseaseId }), 'Produk ditambahkan');
  };
  window.deleteProduct = id => confirm('Hapus produk ini?') &&
    run(() => req('/api/admin/products/' + id, 'DELETE'), 'Produk dihapus');
  window.adjustStock = (id, delta) => {
    const p = appState.products.find(x => x.id === id);
    run(() => req('/api/admin/products/' + id, 'PUT', productForm(p, { stock: Math.max(0, p.stok + delta) })), 'Stok diperbarui');
  };

  window.updateOrderStatus = (orderId, status) => {
    const order = appState.orders.find(o => o.id === orderId);
    run(() => Promise.all(order.ids.map(i => req('/api/admin/orders/' + i + '/status', 'PUT', { status }))), 'Status pesanan diperbarui');
  };

  window.submitCreativeContent = e => {
    e.preventDefault();
    const title = val('cr-judul'), type = val('cr-jenis');
    const picker = document.createElement('input');
    picker.type = 'file';
    picker.accept = '.jpg,.jpeg,.png,.webp,.mp4,.glb';
    picker.onchange = () => {
      const diseaseId = prompt('ID penyakit untuk aset ini:\n' + appState.diseases.map(d => d.id + ' = ' + d.nama_penyakit).join('\n'));
      if (!diseaseId || !picker.files[0]) return;
      const form = new FormData();
      form.append('disease_id', diseaseId);
      form.append('title', title);
      form.append('asset_type', type);
      form.append('file', picker.files[0]);
      run(() => req('/api/creative/assets', 'POST', form), 'Aset diunggah');
    };
    picker.click();
  };
  window.deleteCreativeContent = id => confirm('Hapus konten ini?') &&
    run(() => req('/api/creative/assets/' + id, 'DELETE'), 'Konten dihapus');
})();