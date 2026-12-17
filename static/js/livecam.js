(() => {
  const panel = document.querySelector('[data-livecam]');
  if (!panel) return;
  const button = panel.querySelector('[data-livecam-toggle]');
  const status = panel.querySelector('[data-livecam-status]');
  const image = panel.querySelector('[data-livecam-image]');
  let wanted = false, socket, retry, heartbeat, watchdog, objectURL;
  let delay = 1000, lastFrame = 0;
  let loading = false, latestFrame = null;

  function clearImage() {
    loading = false;
    latestFrame = null;
    image.onload = image.onerror = null;
    image.hidden = true;
    image.removeAttribute('src');
    if (objectURL) URL.revokeObjectURL(objectURL);
    objectURL = null;
  }
  function showFrame(frame, ws) {
    loading = true;
    const nextURL = URL.createObjectURL(frame);
    if (objectURL) URL.revokeObjectURL(objectURL);
    objectURL = nextURL;
    function complete(loaded) {
      if (socket !== ws || !wanted || objectURL !== nextURL) return;
      loading = false;
      if (loaded) {
        lastFrame = Date.now();
        image.hidden = false;
        status.textContent = 'Đang xem trực tiếp';
      }
      // Decode one image at a time; overwrite waiting frames instead of queuing.
      const next = latestFrame;
      latestFrame = null;
      if (next) showFrame(next, ws);
    }
    image.onload = () => complete(true);
    image.onerror = () => complete(false);
    image.src = nextURL;
  }
  function stop() {
    wanted = false;
    clearTimeout(retry);
    clearInterval(heartbeat);
    clearInterval(watchdog);
    if (socket) socket.close();
    socket = null;
    clearImage();
    button.textContent = 'Xem trực tiếp';
    status.textContent = 'Camera đang tắt.';
  }
  function connect() {
    if (!wanted) return;
    status.textContent = 'Đang kết nối camera…';
    const ws = new WebSocket(`${location.protocol === 'https:' ? 'wss:' : 'ws:'}//${location.host}${panel.dataset.livecam}`);
    socket = ws;
    ws.onopen = () => {
      delay = 1000;
      lastFrame = Date.now();
      status.textContent = 'Đã kết nối. Đang chờ hình ảnh từ Pi…';
      ws.send('heartbeat');
      heartbeat = setInterval(() => {
        if (ws.readyState === WebSocket.OPEN) ws.send('heartbeat');
      }, 20000);
      watchdog = setInterval(() => {
        if (Date.now() - lastFrame > 8000) {
          clearImage();
          status.textContent = 'Chưa nhận được hình ảnh. Kiểm tra camera và chương trình trên Pi.';
        }
      }, 2000);
    };
    ws.onmessage = event => {
      if (socket !== ws || !wanted) return;
      if (typeof event.data === 'string') {
        const state = JSON.parse(event.data);
        if (state.type === 'status' && !state.online) {
          clearImage();
          status.textContent = 'Pi chưa kết nối livecam. Đang chờ thiết bị…';
        }
        return;
      }
      if (loading) latestFrame = event.data;
      else showFrame(event.data, ws);
    };
    ws.onclose = event => {
      if (socket !== ws) return;
      clearInterval(heartbeat);
      clearInterval(watchdog);
      clearImage();
      if (!wanted) return;
      if ([4403, 4404, 1008].includes(event.code)) {
        stop();
        status.textContent = 'Không có quyền xem hoặc phiên đăng nhập đã hết hạn. Hãy tải lại trang.';
        return;
      }
      status.textContent = 'Mất kết nối. Đang thử kết nối lại…';
      retry = setTimeout(connect, delay);
      delay = Math.min(delay * 2, 15000);
    };
  }
  button.addEventListener('click', () => {
    if (wanted) return stop();
    wanted = true;
    button.textContent = 'Dừng xem';
    connect();
  });
  document.addEventListener('visibilitychange', () => { if (document.hidden) stop(); });
  window.addEventListener('pagehide', stop);
  document.addEventListener('device-panel-change', event => { if (event.detail !== 'monitor') stop(); });
  window.addEventListener('hashchange', () => { if (location.hash && location.hash !== '#monitor') stop(); });
})();
