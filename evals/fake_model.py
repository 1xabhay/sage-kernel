"""The one fake model server of the tests and the prompt lock: stdlib, on 127.0.0.1 at a free port.

`reply(path, body)` says what to send: bytes go out as they are; a list of strings is streamed as Ollama
/api/chat lines, one piece each, the last one done (with `final` merged in), `pace` seconds after each.
A GET has body None. Every request is kept, in order: (path, body) in `requests`, its headers in `headers`.
"""

import contextlib
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeModel:
    def __init__(self, reply, status=200, content_type="application/x-ndjson", final=None, pace=0.0):
        self.requests, self.headers, outer = [], [], self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = self.headers["Content-Length"]
                body = json.loads(self.rfile.read(int(length))) if length else None
                outer.requests.append((self.path, body))
                outer.headers.append(self.headers)
                out = reply(self.path, body)
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.end_headers()
                with contextlib.suppress(BrokenPipeError):  # a reply spoken over: the kernel hung up
                    if isinstance(out, bytes):
                        return self.wfile.write(out)
                    for index, piece in enumerate(out):
                        done = index == len(out) - 1
                        self.wfile.write(json.dumps({"message": {"role": "assistant", "content": piece}, "done": done,
                                                     **((final or {}) if done else {})}).encode() + b"\n")
                        self.wfile.flush()
                        time.sleep(pace)

            do_GET = do_POST

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        if self.thread.is_alive():  # a server that died must not hang the suite
            self.server.shutdown()
        self.server.server_close()
