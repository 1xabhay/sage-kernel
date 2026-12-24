"""devices/claude-code/say.py: the line Sage says when a Claude Code session stops or needs you."""

import importlib.util
import json
import tempfile
import unittest
import unittest.mock
import urllib.request
from pathlib import Path

SAY = Path(__file__).resolve().parent / "say.py"
spec = importlib.util.spec_from_file_location("say", SAY)
say = importlib.util.module_from_spec(spec)
spec.loader.exec_module(say)


def transcript(*texts):
    with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as f:
        for t in texts:
            f.write(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": t}]}}) + "\n")
    return f.name


class Line(unittest.TestCase):
    def test_a_notification_names_the_project_and_says_what_it_needs(self):
        event = {"hook_event_name": "Notification", "cwd": "/work/quila",
                 "message": "Claude needs your permission to use Bash"}
        self.assertEqual(say.line(event), "quila: Claude needs your permission to use Bash")

    def test_a_stop_says_done_and_the_first_sentence_of_the_last_reply(self):
        path = transcript("Old reply.", "**The first proof** is merged (#146). Kani is green.")
        event = {"hook_event_name": "Stop", "cwd": "/w/sage-kernel", "transcript_path": path}
        self.assertEqual(say.line(event), "sage-kernel: done. The first proof is merged.")

    def test_markdown_links_code_and_emoji_are_not_read_aloud(self):
        self.assertEqual(say.plain("`make talk` opens [the window](http://x) 🎉 now"),
                         "make talk opens the window now")

    def test_a_long_line_is_cut_at_a_word_under_160_characters(self):
        event = {"hook_event_name": "Notification", "cwd": "/p", "message": "word " * 80}
        said = say.line(event)
        self.assertLessEqual(len(said), 160)
        self.assertFalse(said.endswith(" "))

    def test_a_stop_with_no_readable_transcript_still_says_done(self):
        event = {"hook_event_name": "Stop", "cwd": "/p/app", "transcript_path": "/nonexistent.jsonl"}
        self.assertEqual(say.line(event), "app: done.")

    def test_only_a_voice_on_this_machine_is_used(self):
        with self.assertRaises(ValueError):
            say.local("https://example.com")
        self.assertEqual(say.local("http://127.0.0.1:8782"), "http://127.0.0.1:8782")

    def test_the_line_never_goes_through_a_proxy_even_when_one_is_set(self):
        with unittest.mock.patch.dict("os.environ", {"http_proxy": "http://192.0.2.9:3128"}):
            fresh = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(fresh)
        proxies = [h.proxies for h in fresh.OPENER.handlers if isinstance(h, urllib.request.ProxyHandler)]
        self.assertFalse(any(proxies))


if __name__ == "__main__":
    unittest.main()
