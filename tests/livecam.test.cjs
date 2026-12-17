const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

function setup() {
  const documentEvents = {}, windowEvents = {}, intervals = new Map(), retries = new Map();
  const button = { addEventListener(name, handler) { this[name] = handler; } };
  const status = {};
  const image = { removeAttribute() {} };
  const nodes = { '[data-livecam-toggle]': button, '[data-livecam-status]': status, '[data-livecam-image]': image };
  const panel = { dataset: { livecam: '/ws/livecam/view/1/' }, querySelector: key => nodes[key] };
  const document = { hidden: false, querySelector: () => panel,
    addEventListener(name, handler) { documentEvents[name] = handler; } };
  const sockets = [];
  class WebSocket {
    static OPEN = 1;
    constructor(url) { this.url = url; this.sent = []; sockets.push(this); }
    send(data) { this.sent.push(data); }
    close() { this.closed = true; }
  }
  let next = 0, revoked = [], created = [];
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../static/js/livecam.js'), 'utf8'), {
    document, WebSocket, location: { protocol: 'https:', host: 'demo.onrender.com', hash: '' },
    window: { addEventListener(name, handler) { windowEvents[name] = handler; } },
    URL: { createObjectURL: frame => { created.push(frame); return `blob:${++next}`; },
      revokeObjectURL: url => revoked.push(url) },
    setInterval(fn) { const id = ++next; intervals.set(id, fn); return id; },
    clearInterval(id) { intervals.delete(id); },
    setTimeout(fn) { const id = ++next; retries.set(id, fn); return id; },
    clearTimeout(id) { retries.delete(id); },
  });
  function open() {
    button.click();
    const socket = sockets.at(-1);
    socket.readyState = WebSocket.OPEN;
    socket.onopen();
    return socket;
  }
  return { button, status, image, sockets, open, document, documentEvents, intervals, retries, revoked, created };
}

test('livecam opens only on click, displays without ACKs, and frees resources on stop', () => {
  const ui = setup();
  assert.equal(ui.sockets.length, 0);
  const ws = ui.open();
  assert.equal(ws.url, 'wss://demo.onrender.com/ws/livecam/view/1/');
  assert.deepEqual(ws.sent, ['heartbeat']);
  ws.onmessage({ data: {} });
  assert.deepEqual(ws.sent, ['heartbeat']);
  ui.image.onload();
  assert.deepEqual(ws.sent, ['heartbeat']);
  assert.equal(ui.image.hidden, false);
  ui.button.click();
  assert.equal(ws.closed, true);
  assert.equal(ui.image.hidden, true);
  assert.equal(ui.intervals.size, 0);
  assert.equal(ui.revoked.length, 1);
});

test('slow image decoding keeps only the newest waiting frame', () => {
  const ui = setup();
  const ws = ui.open();
  const frames = [{ id: 1 }, { id: 2 }, { id: 3 }, { id: 4 }];
  for (const frame of frames) ws.onmessage({ data: frame });
  assert.deepEqual(ui.created, [frames[0]]);
  ui.image.onload();
  assert.deepEqual(ui.created, [frames[0], frames[3]]);
  ui.image.onload();
  assert.equal(ui.image.hidden, false);
  assert.deepEqual(ws.sent, ['heartbeat']);
});

test('failed decoding advances to the newest frame and stopping ignores stale loads', () => {
  const ui = setup();
  const ws = ui.open();
  const first = {}, newest = {};
  ws.onmessage({ data: first });
  ws.onmessage({ data: newest });
  ui.image.onerror();
  assert.deepEqual(ui.created, [first, newest]);
  const staleLoad = ui.image.onload;
  ui.button.click();
  staleLoad();
  assert.equal(ui.image.hidden, true);
  assert.deepEqual(ws.sent, ['heartbeat']);
});

test('changing device panel or hiding the browser tab stops the camera', () => {
  const ui = setup();
  const ws = ui.open();
  ui.documentEvents['device-panel-change']({ detail: 'configuration' });
  assert.equal(ws.closed, true);
  const next = ui.open();
  ui.document.hidden = true;
  ui.documentEvents.visibilitychange();
  assert.equal(next.closed, true);
});

test('network disconnect retries and stop cancels pending reconnect', () => {
  const ui = setup();
  const ws = ui.open();
  ws.onclose({ code: 1006 });
  assert.equal(ui.retries.size, 1);
  assert.equal(ui.intervals.size, 0);
  ui.button.click();
  assert.equal(ui.retries.size, 0);
});
