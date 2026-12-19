"""A listener that hangs up mid-reply, on a real server and a fake model. Loads no model.

On 2026-12-14 one hung-up reply left the one generation's lock held: every later reply was a 200
with no audio, for five hours, and /health said ready throughout.

Run with `make test-align` in services.
"""
import asyncio
import json
import socket
import threading
import time
import unittest
from unittest import mock

import app
import httpx
import numpy as np
import uvicorn

FRAME = np.full(1920, 0.1, "float32")
LONG = 500  # frames of a reply nobody hears the end of
BOUND_S = 5  # the next reply is whole within this; a held lock never answers


def pocket(made):
    """Return a generate_audio_stream that makes a frame every 10 ms until it is told to stop."""
    def generate(state, text, stop):
        app._tap.prompts.append([0])
        for _ in range(LONG if "long" in text else 3):
            if stop.is_set():
                return
            time.sleep(0.01)
            made.append(text)
            yield mock.Mock(numpy=mock.Mock(return_value=FRAME))
    return generate


class HungUpListenerTest(unittest.TestCase):
    def setUp(self):
        self.made = []
        model = mock.Mock(generate_audio_stream=pocket(self.made))
        for patch in (mock.patch.object(app, "_model", model),
                      mock.patch.object(app, "state", lambda v: None),
                      mock.patch.object(app, "_tap", app.Tap(mock.Mock())),
                      # No word can be timed here: each sentence goes by the letters' guess.
                      mock.patch.object(app.align, "word_spans", return_value=None),
                      mock.patch.object(app, "_generating", threading.Lock())):
            patch.start()
            self.addCleanup(patch.stop)
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        self.port = sock.getsockname()[1]
        # No lifespan: it would load the real model.
        self.server = uvicorn.Server(uvicorn.Config(app.app, lifespan="off", log_level="critical"))
        serve = self.server.serve(sockets=[sock])
        thread = threading.Thread(target=asyncio.run, args=(serve,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 10)
        self.addCleanup(setattr, self.server, "should_exit", True)
        while not self.server.started:
            time.sleep(0.01)

    def hang_up_mid_reply(self, path):
        """Ask for the long reply, take its first bytes, and close the connection."""
        body = json.dumps({"input": "A long reply.", "voice": "azelma"}).encode()
        with socket.create_connection(("127.0.0.1", self.port), timeout=BOUND_S) as s:
            s.sendall(f"POST {path} HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
                      f"Content-Length: {len(body)}\r\n\r\n".encode() + body)
            got = b""
            while len(got) < 8000:  # the headers and a frame or two
                got += s.recv(4096)

    def test_the_next_reply_is_whole_after_a_listener_hangs_up(self):
        for path in ("/v1/audio/speech", "/dev/captioned_speech"):
            with self.subTest(path):
                self.hang_up_mid_reply(path)
                r = httpx.post(f"http://127.0.0.1:{self.port}/v1/audio/speech", timeout=BOUND_S,
                               json={"input": "Hi.", "voice": "azelma"})
                self.assertEqual(len(r.content), 3 * len(FRAME) * 2)

    def test_the_reply_nobody_hears_stops_being_made(self):
        self.hang_up_mid_reply("/v1/audio/speech")
        time.sleep(1)
        made = len(self.made)
        time.sleep(0.5)
        self.assertEqual(len(self.made), made)
        self.assertLess(made, LONG)

    def test_a_reply_that_waits_too_long_for_the_one_before_fails_and_says_so(self):
        # Whatever holds the lock next time: an error in the log and at the voice, not silence.
        app._generating.acquire()
        with mock.patch.object(app, "BUSY_S", 0.2), self.assertLogs("tts", "ERROR") as logs, \
                self.assertRaises(httpx.RemoteProtocolError):
            httpx.post(f"http://127.0.0.1:{self.port}/v1/audio/speech", timeout=BOUND_S,
                       json={"input": "Hi.", "voice": "azelma"})
        self.assertIn("busy", logs.output[0])


if __name__ == "__main__":
    unittest.main()
