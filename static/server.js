// Account menu: close it on Escape or a click elsewhere.
const accountMenu = document.querySelector('.account-menu');
document.addEventListener('click', event => { if (accountMenu?.open && !accountMenu.contains(event.target)) accountMenu.open = false; });
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && accountMenu?.open) { accountMenu.open = false; accountMenu.querySelector('summary').focus(); }
});

// Label every cell so CSS can show tables as cards on phones.
document.querySelectorAll('.table-scroll table').forEach(table => {
  const labels = [...table.querySelectorAll('thead th')].map(cell => cell.querySelector('.sr-only') ? '' : cell.textContent.trim());
  if (!labels.length) return;
  table.classList.add('stackable');
  table.querySelectorAll('tbody tr').forEach(row => [...row.cells].forEach((cell, index) => {
    if (cell.colSpan === 1) cell.dataset.label = labels[index] || '';
  }));
});
// The whole row opens the record; its title stays a real link for keyboards and new tabs.
document.addEventListener('click', event => {
  const row = event.target.closest('tr[data-href]');
  if (!row || event.target.closest('a,button,input,label,select') || window.getSelection().toString()) return;
  if (event.ctrlKey || event.metaKey) window.open(row.dataset.href, '_blank', 'noopener');
  else window.location.assign(row.dataset.href);
});
document.querySelectorAll('form[data-autosubmit] select').forEach(select => select.addEventListener('change', () => select.form.requestSubmit()));

document.querySelectorAll('input[type="password"]').forEach(input => {
  const wrapper = document.createElement('div');
  wrapper.className = 'password-control';
  input.before(wrapper);
  wrapper.append(input);
  const toggle = document.createElement('button');
  toggle.type = 'button';
  toggle.className = 'password-toggle';
  toggle.textContent = 'Hiện';
  toggle.setAttribute('aria-label', 'Hiện mật khẩu');
  toggle.setAttribute('aria-controls', input.id);
  toggle.setAttribute('aria-pressed', 'false');
  toggle.addEventListener('click', () => {
    const show = input.type === 'password';
    input.type = show ? 'text' : 'password';
    toggle.textContent = show ? 'Ẩn' : 'Hiện';
    toggle.setAttribute('aria-label', show ? 'Ẩn mật khẩu' : 'Hiện mật khẩu');
    toggle.setAttribute('aria-pressed', String(show));
  });
  wrapper.append(toggle);
});
document.querySelectorAll('.has-error input,.has-error select,.has-error textarea').forEach(input => input.setAttribute('aria-invalid', 'true'));
document.querySelector('.form-error-summary')?.focus();
document.querySelectorAll('.dismiss-notice').forEach(button => button.addEventListener('click', () => button.closest('.notice').remove()));

document.querySelectorAll('.bulk-form').forEach(form => {
  const selectAll = form.querySelector('[data-select-all]');
  const rows = [...form.querySelectorAll('[data-select-row]')];
  const count = form.querySelector('[data-selected-count]');
  const deleteButton = form.querySelector('[data-bulk-delete]');
  const refresh = () => {
    const selected = rows.filter(input => input.checked).length;
    count.textContent = String(selected);
    deleteButton.disabled = selected === 0;
    form.querySelector('.bulk-toolbar').hidden = selected === 0;
    selectAll.checked = rows.length > 0 && selected === rows.length;
    selectAll.indeterminate = selected > 0 && selected < rows.length;
  };
  selectAll?.addEventListener('change', () => {
    rows.forEach(input => { input.checked = selectAll.checked; });
    refresh();
  });
  rows.forEach(input => input.addEventListener('change', refresh));
  refresh();
});

const vehicleType = document.querySelector('#id_vehicle_type');
const loadCapacity = document.querySelector('#id_load_capacity');
const passengerCapacity = document.querySelector('#id_passenger_capacity');
if (vehicleType && loadCapacity && passengerCapacity) {
  const loadField = loadCapacity.closest('.field');
  const passengerField = passengerCapacity.closest('.field');
  const refreshVehicleFields = () => {
    const category = vehicleType.selectedOptions[0]?.dataset.category || '';
    const isTruck = category === 'TRUCK';
    const isBus = category === 'BUS';
    loadField.hidden = !isTruck;
    passengerField.hidden = !isBus;
    loadCapacity.disabled = !isTruck;
    passengerCapacity.disabled = !isBus;
    loadCapacity.required = isTruck;
    passengerCapacity.required = isBus;
    loadCapacity.setAttribute('aria-required', String(isTruck));
    passengerCapacity.setAttribute('aria-required', String(isBus));
  };
  vehicleType.addEventListener('change', refreshVehicleFields);
  refreshVehicleFields();
}

document.addEventListener('change', event => {
  const input = event.target;
  if (input.type !== 'file') return;
  const field = input.closest('.field');
  if (!field) return;
  field.querySelectorAll('.upload-preview').forEach(image => image.remove());
  // Preview only the supported number/size; server validation remains authoritative.
  for (const file of Array.from(input.files).slice(0, input.multiple ? 4 : 1)) {
    if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type) || file.size > 5 * 1024 * 1024) continue;
    const image = document.createElement('img');
    image.className = 'upload-preview';
    image.alt = 'Ảnh vừa chọn: ' + file.name;
    const url = URL.createObjectURL(file);
    image.src = url;
    image.onload = image.onerror = () => URL.revokeObjectURL(url);
    field.append(image);
  }
});

document.addEventListener('submit', event => {
  const form = event.target;
  if (event.defaultPrevented || form.method.toLowerCase() !== 'post') return;
  if (form.dataset.busy === 'true') { event.preventDefault(); return; }
  const button = event.submitter;
  if (button?.dataset.confirm && !window.confirm(button.dataset.confirm)) { event.preventDefault(); return; }
  form.dataset.busy = 'true';
  form.setAttribute('aria-busy', 'true');
  // Preserve the submitter's name/value (approve/reject/etc.) in the request.
  // Actual disabled controls would be excluded from the form submission.
  if (button) {
    button.dataset.originalText = button.textContent;
    button.textContent = form.querySelector('input[type="file"]') ? 'Đang lưu…' : 'Đang xử lý…';
    button.setAttribute('aria-busy', 'true');
  }
  form.querySelectorAll('button[type="submit"],button:not([type])').forEach(item => item.setAttribute('aria-disabled', 'true'));
});
window.addEventListener('pageshow', () => {
  document.querySelectorAll('form[data-busy]').forEach(form => {
    delete form.dataset.busy;
    form.removeAttribute('aria-busy');
    form.querySelectorAll('button').forEach(button => {
      button.removeAttribute('aria-disabled');
      button.removeAttribute('aria-busy');
      if (button.dataset.originalText) {
        button.textContent = button.dataset.originalText;
        delete button.dataset.originalText;
      }
    });
  });
});
// Follow background face processing without reloading or discarding an open form.
document.querySelectorAll('[data-face-job]').forEach(panel => {
  async function pollFaceJob() {
    if (panel.dataset.active !== 'true') return;
    try {
      if (!document.hidden) {
        const response = await fetch(panel.dataset.statusUrl, {credentials: 'same-origin', cache: 'no-store', headers: {'Accept': 'application/json'}});
        if (response.status === 403 || response.status === 404 || response.redirected) {
          panel.dataset.active = 'false';
          return;
        }
        if (response.ok) {
          const data = await response.json();
          panel.querySelector('[data-job-label]').textContent = data.label;
          panel.querySelector('[data-job-error]').textContent = data.error;
          panel.querySelector('[data-job-retry]').hidden = data.status !== 'FAILED';
          panel.querySelector('input[name="token"]').value = data.token;
          panel.dataset.active = String(data.active);
          if (data.status === 'DONE') panel.querySelector('[data-job-help]').textContent = 'Ảnh đã xử lý xong và chuyển sang chờ duyệt. Mở lại hồ sơ để xem kết quả; thay đổi chưa lưu trên trang này vẫn được giữ nguyên.';
        }
      }
    } catch (_) { /* Keep the form usable when the network is temporarily unavailable. */ }
    if (panel.dataset.active === 'true') window.setTimeout(pollFaceJob, 5000);
  }
  if (panel.dataset.active === 'true') window.setTimeout(pollFaceJob, 3000);
});
