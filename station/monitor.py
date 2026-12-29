"""Read-only dashboard server with a latest-frame MJPEG feed from RAM."""
import argparse
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import time
from urllib.parse import unquote, urlsplit

from .results import inventory


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, preview_path=None, session=None, **kwargs):
        self.preview_path = preview_path
        self.session = Path(session).resolve() if session else None
        super().__init__(*args, **kwargs)

    def translate_path(self, path):
        route = unquote(urlsplit(path).path)
        if self.session:
            if route.startswith('/archive/files/'):
                relative = route[len('/archive/files/'):]
                target = (self.session/relative).resolve()
                if (target.is_relative_to(self.session) and target.is_file()
                        and (target.relative_to(self.session).as_posix().startswith('documents/') or target == self.session/'session.json')
                        and target.suffix.lower() in {'.json', '.png', '.jpg', '.jpeg', '.wav'}):
                    return str(target)
                return str(self.session/'monitor'/'.unavailable-archive-file')
            if route == '/.http-probe':
                return str(self.session/'monitor/.http-probe')
            if route.startswith('/status/') or route == '/latest.jpg':
                target = (self.session/'monitor'/route.lstrip('/')).resolve()
                boundary = self.session if route == '/latest.jpg' else self.session/'monitor'
                if target.is_relative_to(boundary):
                    return str(target)
                return str(self.session/'monitor'/'.unavailable-status')
        return super().translate_path(path)

    def do_GET(self):
        if self.path.split('?', 1)[0] == '/archive/index.json' and self.session:
            data = json.dumps(inventory(self.session)).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if self.path.split('?', 1)[0] != '/live.mjpg' or self.preview_path is None:
            return super().do_GET()
        self.send_response(200)
        self.send_header('Content-Type', 'multipart/x-mixed-replace; boundary=frame')
        self.send_header('Cache-Control', 'no-store, no-cache, must-revalidate')
        self.end_headers()
        previous = None
        try:
            while True:
                try:
                    stamp = self.preview_path.stat().st_mtime_ns
                    if stamp != previous:
                        data = self.preview_path.read_bytes()
                        self.wfile.write(b'--frame\r\nContent-Type: image/jpeg\r\nContent-Length: '+str(len(data)).encode()+b'\r\n\r\n'+data+b'\r\n')
                        self.wfile.flush()
                        previous = stamp
                except FileNotFoundError:
                    pass
                time.sleep(.02)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--session', type=Path, required=True)
    p.add_argument('--port', type=int, default=8080)
    p.add_argument('--bind', default='127.0.0.1')
    args = p.parse_args()
    if not (args.session/'session.json').is_file():
        p.error('--session must point to an existing capture session containing session.json')
    c = json.loads((args.session/'config.json').read_text()) if (args.session/'config.json').is_file() else {}
    status = args.session/'monitor/status/session.json'
    stopped = status.is_file() and json.loads(status.read_text()).get('state') in ('stopped', 'error')
    ram = None if stopped else c.get('monitor', {}).get('live_preview_directory')
    dashboard = Path(__file__).resolve().parent.parent/'dashboard/dist'
    if not (dashboard/'index.html').is_file():
        dashboard = args.session/'monitor'
    handler = partial(Handler, directory=str(dashboard), session=args.session, preview_path=Path(ram)/'latest.jpg' if ram else None)
    with ThreadingHTTPServer((args.bind, args.port), handler) as server:
        server.serve_forever()


if __name__ == '__main__':
    main()
