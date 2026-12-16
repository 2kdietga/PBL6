"""Optional JPEG livecam side channel; can share frames from the AI capture loop."""
import argparse
import json
import logging
import os
import threading
import time
from urllib.parse import quote, urlsplit, urlunsplit

from websockets.sync.client import connect

logger = logging.getLogger('livecam')


class LiveCamClient:
    def __init__(self, server_url, device_code, device_key, fps=10):
        url = urlsplit(server_url)
        if url.scheme not in ('http', 'https') or not url.netloc:
            raise ValueError('WEB_SERVER_URL must be an http(s) URL')
        self.url = urlunsplit(('wss' if url.scheme == 'https' else 'ws', url.netloc,
                              '/ws/livecam/device/' + quote(device_code, safe='') + '/', '', ''))
        self.key = device_key
        self.interval = 1 / max(1, min(fps, 15))
        self.watching = threading.Event()
        self.stopped = threading.Event()
        self.lock = threading.Lock()
        self.latest = None
        self.thread = None
        self.last_encoded = 0

    @classmethod
    def from_env(cls):
        return cls(os.environ['WEB_SERVER_URL'], os.environ['DEVICE_CODE'],
                   os.environ['DEVICE_API_KEY'], int(os.getenv('LIVECAM_FPS', '10')))

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.stopped.clear()
        self.thread = threading.Thread(target=self.run, name='livecam', daemon=True)
        self.thread.start()

    def publish(self, frame):
        """Call with the current OpenCV BGR frame; never opens another camera."""
        if not self.watching.is_set():
            return
        now = time.monotonic()
        if now - self.last_encoded < self.interval:
            return
        self.last_encoded = now
        import cv2
        height, width = frame.shape[:2]
        if width > 640:
            frame = cv2.resize(frame, (640, round(height * 640 / width)))
        ok, jpeg = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 65])
        if ok and len(jpeg) <= 512 * 1024:
            with self.lock:
                self.latest = jpeg.tobytes()

    def close(self):
        self.stopped.set()
        self.watching.clear()
        if self.thread:
            self.thread.join(timeout=3)

    def run(self):
        delay = 1
        while not self.stopped.is_set():
            try:
                with connect(self.url, additional_headers={'Authorization': 'Bearer ' + self.key},
                             open_timeout=90, close_timeout=2, max_size=4096) as ws:
                    logger.info('Livecam connected')
                    delay = 1
                    last_heartbeat = last_sent = 0
                    pending = False
                    pending_since = 0
                    while not self.stopped.is_set():
                        now = time.monotonic()
                        if now - last_heartbeat >= 20:
                            ws.send('{"type":"heartbeat"}')
                            last_heartbeat = now
                        if pending and now - pending_since > 15:
                            raise TimeoutError('Frame acknowledgement timed out')
                        if self.watching.is_set() and not pending and now - last_sent >= self.interval:
                            with self.lock:
                                jpeg, self.latest = self.latest, None
                            if jpeg:
                                ws.send(jpeg)
                                pending = True
                                pending_since = last_sent = now
                        try:
                            message = json.loads(ws.recv(timeout=0.05))
                        except TimeoutError:
                            continue
                        if message.get('type') == 'ack':
                            pending = False
                        elif message.get('type') == 'state':
                            if message.get('watching'):
                                self.watching.set()
                            else:
                                self.watching.clear()
                                with self.lock:
                                    self.latest = None
            except Exception as exc:
                # Don't log URLs, headers or secrets.
                logger.warning('Livecam disconnected (%s); retry in %ss', type(exc).__name__, delay)
            finally:
                self.watching.clear()
                with self.lock:
                    self.latest = None
            self.stopped.wait(delay)
            delay = min(delay * 2, 30)


def main():
    parser = argparse.ArgumentParser(description='Standalone USB/OpenCV camera livecam test')
    parser.add_argument('--camera', default='0', help='Camera index or a video file for testing')
    args = parser.parse_args()
    import cv2
    from dotenv import load_dotenv
    load_dotenv()
    logging.basicConfig(level=logging.INFO)
    client = LiveCamClient.from_env()
    camera = cv2.VideoCapture(int(args.camera) if args.camera.isdigit() else args.camera)
    if not camera.isOpened():
        raise SystemExit('Cannot open camera. Stop other camera owners or share AI frames instead.')
    camera.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
    camera.set(cv2.CAP_PROP_FRAME_HEIGHT, 360)
    client.start()
    try:
        while True:
            ok, frame = camera.read()
            if not ok:
                raise SystemExit('Cannot read camera frame')
            client.publish(frame)
            time.sleep(client.interval)
    except KeyboardInterrupt:
        pass
    finally:
        client.close()
        camera.release()


if __name__ == '__main__':
    main()
