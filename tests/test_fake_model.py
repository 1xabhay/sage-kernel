"""evals/fake_model.py: the one stdlib model server the tests and the prompt lock share."""

import json
import unittest
import urllib.request

from evals.fake_model import FakeModel


def call(url, body=None):
    data = None if body is None else json.dumps(body).encode()
    with urllib.request.urlopen(urllib.request.Request(url, data)) as response:
        return response.read()


class FakeModelTests(unittest.TestCase):
    def test_pieces_stream_as_ollama_chat_lines_and_each_request_is_kept(self):
        fake = FakeModel(lambda path, body: ["Hel", "lo", ""], final={"eval_count": 2})
        self.addCleanup(fake.close)
        lines = [json.loads(line) for line in call(fake.url + "/api/chat", {"a": 1}).splitlines()]
        self.assertEqual([line["message"]["content"] for line in lines], ["Hel", "lo", ""])
        self.assertEqual([line["done"] for line in lines], [False, False, True])
        self.assertEqual(lines[-1]["eval_count"], 2)
        self.assertEqual((fake.requests, fake.headers[0]["Content-Type"]),
                         ([("/api/chat", {"a": 1})], "application/x-www-form-urlencoded"))

    def test_bytes_go_out_as_they_are_and_a_get_has_no_body(self):
        fake = FakeModel(lambda path, body: json.dumps([path, body]).encode())
        self.addCleanup(fake.close)
        self.assertEqual(json.loads(call(fake.url + "/api/ps")), ["/api/ps", None])
