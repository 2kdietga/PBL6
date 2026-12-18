(() => {
  const root = document.querySelector('[data-iot-status]');
  if (!root) return;
  const date = value => {
    if (!value || value === '—') return 'Chưa có dữ liệu';
    const parsed = new Date(value);
    return Number.isNaN(parsed.getTime()) ? 'Chưa có dữ liệu' : parsed.toLocaleString('vi-VN');
  };
  const labels = JSON.parse(document.getElementById('device-parameter-labels')?.textContent || '{}');
  const connectionFilter = document.getElementById('device-connection');
  function filterRows() {
    if (!connectionFilter) return;
    let visible = 0;
    for (const row of root.querySelectorAll('tr[data-device-id]')) {
      row.hidden = Boolean(connectionFilter.value && row.querySelector('[data-field="connection"]').textContent !== connectionFilter.value);
      if (!row.hidden) visible++;
    }
    document.querySelectorAll('[data-visible-count]').forEach(element => { element.textContent = visible; });
    document.getElementById('device-empty').hidden = visible > 0;
    for (const metric of document.querySelectorAll('.device-metric')) {
      const selected = (new URL(metric.href).searchParams.get('connection') || '') === connectionFilter.value;
      metric.classList.toggle('is-selected', selected);
      if (selected) metric.setAttribute('aria-current', 'true');
      else metric.removeAttribute('aria-current');
    }
  }
  connectionFilter?.addEventListener('change', () => {
    filterRows();
    const url = new URL(location.href);
    if (connectionFilter.value) url.searchParams.set('connection', connectionFilter.value);
    else url.searchParams.delete('connection');
    history.replaceState(null, '', url);
  });
  async function refresh() {
    try {
      const controller = new AbortController();
      const timeout = window.setTimeout(() => controller.abort(), 10000);
      let response;
      try {
        response = await fetch(root.dataset.iotStatus, {headers: {'Accept': 'application/json'}, cache: 'no-store', signal: controller.signal});
      } finally { window.clearTimeout(timeout); }
      if (!response.ok) throw new Error('status');
      const data = await response.json();
      const workerState = document.getElementById('worker-state');
      workerState.textContent = data.worker_available ? 'Kênh điều khiển · Đã kết nối' : 'Kênh điều khiển · Mất kết nối';
      workerState.dataset.state = data.worker_available ? 'connected' : 'disconnected';
      for (const row of data.devices) {
        for (const element of root.querySelectorAll(`[data-device-id="${row.id}"]`)) {
          for (const target of element.querySelectorAll('[data-field]')) {
            const key = target.dataset.field;
            if (key === 'connection') target.dataset.state = ({Online: 'online', Offline: 'offline', 'Mất tín hiệu': 'stale'})[row[key]] || 'unknown';
            if (key === 'ai') target.dataset.state = ({'Đang chạy': 'online', 'Đã dừng': 'offline'})[row[key]] || 'unknown';
            if (key === 'sync') target.dataset.state = ({'Đã áp dụng': 'online', 'Bị từ chối': 'offline', 'Chờ gửi': 'pending', 'Chờ xác nhận': 'pending'})[row[key]] || 'unknown';
            target.textContent = ['heartbeat', 'applied_at', 'updated_at'].includes(key) ? date(row[key]) : row[key];
          }
        }
      }
      for (const count of document.querySelectorAll('[data-count]')) {
        count.textContent = count.dataset.count === 'total' ? data.devices.length : data.devices.filter(row => row.connection === count.dataset.count).length;
      }
      filterRows();
      const refreshState = document.getElementById('iot-refresh-state');
      if (refreshState) refreshState.textContent = `Cập nhật lúc ${new Date().toLocaleTimeString('vi-VN')} · mỗi 5 giây`;
      const formVersion = document.querySelector('[name="version"]');
      const warning = document.getElementById('iot-stale-form');
      if (warning && formVersion && data.devices.length) warning.hidden = Number(formVersion.value) === data.devices[0].desired;
      const applied = document.getElementById('iot-applied');
      if (applied && data.applied_parameters) {
        applied.replaceChildren();
        for (const [key, value] of Object.entries(data.applied_parameters)) {
          const term = document.createElement('dt'), description = document.createElement('dd');
          term.textContent = labels[key] || key; description.textContent = value;
          applied.append(term, description);
        }
        if (!applied.children.length) {
          const empty = document.createElement('dd'); empty.textContent = 'Chưa có xác nhận cho bộ 6 thông số.'; applied.append(empty);
        }
      }
      const events = document.getElementById('iot-events');
      if (events && data.events) {
        events.replaceChildren();
        for (const event of data.events) {
          const item = document.createElement('li');
          const time = document.createElement('time'), message = document.createElement('span');
          time.textContent = date(event.created_at); time.dateTime = event.created_at;
          message.textContent = event.message;
          item.append(time, message); events.append(item);
        }
        if (!events.children.length) {
          const empty = document.createElement('li'); empty.className = 'device-event-empty'; empty.textContent = 'Chưa có sự kiện. Các cập nhật từ Pi sẽ xuất hiện tại đây.'; events.append(empty);
        }
      }
    } catch (_) {
      const workerState = document.getElementById('worker-state');
      workerState.textContent = 'Kênh điều khiển · Chưa xác định';
      workerState.dataset.state = 'unknown';
      const refreshState = document.getElementById('iot-refresh-state');
      if (refreshState) refreshState.textContent = 'Chưa cập nhật được dữ liệu · đang thử lại';
    } finally {
      window.setTimeout(refresh, 5000);
    }
  }
  refresh();
})();
