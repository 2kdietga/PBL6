/* Progressively enhance section links; forms remain usable without JavaScript. */
(() => {
  const navigation = document.querySelector('[data-device-tabs]');
  if (!navigation) return;
  const tabs = [...navigation.querySelectorAll('[data-device-tab]')];
  const panels = [...document.querySelectorAll('[data-device-panel]')];
  const valid = name => tabs.some(tab => tab.dataset.deviceTab === name);
  function activate(name, focus = false) {
    if (!valid(name)) name = 'monitor';
    for (const tab of tabs) {
      const selected = tab.dataset.deviceTab === name;
      tab.setAttribute('aria-selected', String(selected));
      tab.tabIndex = selected ? 0 : -1;
      if (selected && focus) tab.focus();
    }
    for (const panel of panels) panel.hidden = panel.id !== name;
    document.dispatchEvent(new CustomEvent('device-section-change', {detail: name}));
  }
  navigation.setAttribute('role', 'tablist');
  tabs.forEach(tab => {
    tab.id = `tab-${tab.dataset.deviceTab}`;
    tab.setAttribute('role', 'tab');
    tab.setAttribute('aria-controls', tab.dataset.deviceTab);
  });
  panels.forEach(panel => {
    panel.setAttribute('role', 'tabpanel');
    panel.setAttribute('aria-labelledby', `tab-${panel.id}`);
    panel.tabIndex = 0;
  });
  document.querySelector('.device-detail').addEventListener('click', event => {
    const link = event.target.closest('a[href^="#"]');
    if (!link || !valid(link.hash.slice(1)) || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || event.button !== 0) return;
    event.preventDefault();
    history.pushState(null, '', link.hash);
    activate(link.hash.slice(1), true);
  });
  navigation.addEventListener('keydown', event => {
    const current = tabs.indexOf(document.activeElement);
    if (current < 0 || !['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    const index = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1 : (current + (event.key === 'ArrowRight' ? 1 : -1) + tabs.length) % tabs.length;
    history.replaceState(null, '', tabs[index].hash);
    activate(tabs[index].dataset.deviceTab, true);
  });
  window.addEventListener('hashchange', () => activate(location.hash.slice(1)));
  window.addEventListener('popstate', () => activate(location.hash.slice(1)));
  activate(navigation.dataset.initial === 'configuration' ? 'configuration' : location.hash.slice(1));

  const form = document.getElementById('ai-config-form');
  const inputs = [...form.querySelectorAll('input[type="number"]')];
  const baseline = inputs.map(input => input.value);
  const state = document.getElementById('config-edit-state');
  let dirty = false;
  function edited() {
    dirty = inputs.some((input, index) => input.value !== baseline[index]);
    state.textContent = dirty ? 'Có thay đổi chưa lưu' : 'Chưa có thay đổi mới';
  }
  form.addEventListener('input', edited);
  form.addEventListener('reset', () => setTimeout(edited, 0));
  form.addEventListener('submit', () => { dirty = false; });
  window.addEventListener('beforeunload', event => {
    if (!dirty) return;
    event.preventDefault();
    event.returnValue = '';
  });
})();
