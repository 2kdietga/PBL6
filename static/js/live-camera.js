/* WHEP playback: one expiring viewer per tab; reconnect to renew media auth. */
(() => {
  const root = document.getElementById('live-camera');
  if (!root) return;
  const form = document.getElementById('live-controls');
  const stopButton = document.getElementById('live-stop');
  const video = document.getElementById('live-video');
  const message = document.getElementById('live-message');
  const csrf = form.querySelector('[name=csrfmiddlewaretoken]').value;
  let viewer = null, peer = null, resource = null, timer = null, generation = 0;
  let connecting = false, connectedAt = 0;
  function displayState(state) {
    root.dataset.state = state;
    const heading = root.querySelector('.camera-placeholder h3');
    const description = root.querySelector('.camera-placeholder p');
    if (heading) heading.textContent = ({idle: 'Sẵn sàng quan sát', connecting: 'Đang kết nối camera…', error: 'Chưa kết nối được camera', streaming: 'Đang xem trực tiếp'})[state];
    if (description) description.textContent = state === 'connecting' ? 'Đang chờ thiết bị phát video. Bạn có thể dừng bất cứ lúc nào.' : state === 'error' ? 'Xem thông báo bên dưới để kiểm tra kết nối.' : 'Bấm “Xem trực tiếp” để kết nối với camera.';
  }
  async function control(action, id = viewer) {
    const body = new URLSearchParams({action, csrfmiddlewaretoken: csrf});
    if (id) body.set('viewer_id', id);
    const response = await fetch(root.dataset.url, {method: 'POST', body, credentials: 'same-origin'});
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      throw new Error(data.error || 'Không thể kết nối. Kiểm tra đăng nhập và thử lại.');
    }
    return response.json();
  }
  function disconnect() {
    if (peer) peer.close();
    peer = null;
    if (resource) {
      fetch(resource.url, {method: 'DELETE', headers: {Authorization: `Bearer ${resource.token}`}}).catch(() => {});
      resource = null;
    }
    video.srcObject = null;
    video.hidden = true;
  }
  async function connect(grant, run) {
    if (connecting) return;
    connecting = true;
    disconnect();
    displayState('connecting');
    const pc = new RTCPeerConnection();
    peer = pc;
    pc.addTransceiver('video', {direction: 'recvonly'});
    pc.ontrack = event => {
      if (run !== generation) return;
      video.srcObject = event.streams[0] || new MediaStream([event.track]);
      video.hidden = false;
      displayState('streaming');
      message.textContent = 'Đang xem trực tiếp.';
    };
    try {
      await pc.setLocalDescription(await pc.createOffer());
      await new Promise((resolve, reject) => {
        if (pc.iceGatheringState === 'complete') return resolve();
        const timeout = setTimeout(() => reject(new Error('Không thu thập được kết nối WebRTC.')), 5000);
        pc.onicegatheringstatechange = () => {
          if (pc.iceGatheringState === 'complete') { clearTimeout(timeout); resolve(); }
        };
      });
      if (run !== generation) return;
      const response = await fetch(grant.whep_url, {method: 'POST',
        headers: {'Content-Type': 'application/sdp', Authorization: `Bearer ${grant.token}`},
        body: pc.localDescription.sdp, signal: AbortSignal.timeout(10000)});
      if (!response.ok) throw new Error('Chờ camera phát video; sẽ tự thử lại.');
      const location = response.headers.get('Location');
      if (location) {
        const url = new URL(location, grant.whep_url);
        if (url.origin !== new URL(grant.whep_url).origin) throw new Error('Địa chỉ phiên video không hợp lệ.');
        if (run !== generation) {
          fetch(url, {method: 'DELETE', headers: {Authorization: `Bearer ${grant.token}`}}).catch(() => {});
          return;
        }
        resource = {url: url.href, token: grant.token};
      }
      await pc.setRemoteDescription({type: 'answer', sdp: await response.text()});
      connectedAt = Date.now();
    } catch (error) {
      if (run === generation) { message.textContent = error.message; disconnect(); displayState('error'); }
    } finally { connecting = false; }
  }
  async function tick(run) {
    try {
      const grant = await control('renew');
      if (run !== generation) return;
      if (grant.state === 'error') message.textContent = `Camera: ${grant.error || 'Thiết bị báo lỗi.'}`;
      if (!peer || ['failed', 'disconnected', 'closed'].includes(peer.connectionState) || Date.now() - connectedAt > 240000) {
        await connect(grant, run);
      }
    } catch (error) { if (run === generation) stop(error.message, true); }
    if (run === generation) timer = setTimeout(() => tick(run), 15000);
  }
  function stop(text = 'Đã dừng xem.', failed = false) {
    ++generation;
    clearTimeout(timer);
    const id = viewer;
    viewer = null;
    if (id) control('stop', id).catch(() => {});
    disconnect();
    video.hidden = true;
    form.querySelector('[type=submit]').disabled = false;
    stopButton.disabled = true;
    message.textContent = text;
    displayState(failed ? 'error' : 'idle');
  }
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const run = ++generation;
    form.querySelector('[type=submit]').disabled = true;
    stopButton.disabled = false;
    displayState('connecting');
    message.textContent = 'Đang yêu cầu camera…';
    try {
      const grant = await control('start', null);
      if (run !== generation) { control('stop', grant.viewer_id).catch(() => {}); return; }
      viewer = grant.viewer_id;
      stopButton.disabled = false;
      await connect(grant, run);
      if (run === generation) timer = setTimeout(() => tick(run), 5000);
    } catch (error) { if (run === generation) stop(error.message, true); }
  });
  stopButton.addEventListener('click', () => stop());
  document.addEventListener('device-section-change', event => {
    if (event.detail !== 'monitor' && (viewer || root.dataset.state === 'connecting')) stop('Đã dừng xem khi chuyển mục.');
  });
  window.addEventListener('pagehide', () => {
    if (viewer) navigator.sendBeacon(root.dataset.url, new URLSearchParams({viewer_id: viewer, action: 'stop', csrfmiddlewaretoken: csrf}));
    ++generation;
    clearTimeout(timer);
    disconnect();
  });
})();
