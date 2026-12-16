(() => {
  const vehicle = document.querySelector('[data-shift-vehicle]');
  if (!vehicle) return;
  const form = vehicle.form;
  const primary = form.querySelector('[data-shift-driver="primary"]');
  const secondary = form.querySelector('[data-shift-driver="secondary"]');
  const choices = new Map([primary, secondary].map(select => [select,
    [...select.options].filter(option => option.value).map(option => option.cloneNode(true))]));

  function refresh(select, reset = false) {
    const previous = reset ? '' : select.value;
    const driver = primary.selectedOptions[0]?.dataset.driver;
    const available = choices.get(select).filter(option => option.dataset.vehicle === vehicle.value &&
      (select === primary || !driver || option.dataset.driver !== driver));
    const placeholder = !vehicle.value ? 'Chọn xe trước' : !available.length
      ? 'Xe chưa có phân công tài xế phù hợp' : select === primary ? 'Chọn tài xế' : 'Không có tài xế thứ hai';
    select.replaceChildren(new Option(placeholder, ''), ...available.map(option => option.cloneNode(true)));
    select.value = available.some(option => option.value === previous) ? previous : '';
    if (!vehicle.disabled) select.disabled = !vehicle.value || !available.length;
  }
  vehicle.addEventListener('change', () => {
    refresh(primary, true);
    refresh(secondary, true);
  });
  primary.addEventListener('change', () => refresh(secondary));
  form.addEventListener('reset', () => setTimeout(() => {
    refresh(primary);
    refresh(secondary);
  }, 0));
  refresh(primary);
  refresh(secondary);
})();
