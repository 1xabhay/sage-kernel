"""The window: what Sage heard and what it said, on this Mac's own screen and nowhere else."""

import asyncio
import json
import urllib.error
import urllib.request

import pytest

from reachy_sage_voice.window import READY, Shown, Window


class FakeClient:
    """A kernel that admits every line and answers with ``effects``."""

    def __init__(self, *effects, admits=200):
        self.effects_, self.admits, self.sent = list(effects), admits, []

    def hello(self, manifest):
        return 200, {"sequence": 0, "features": []}

    def event(self, event, marks=None):
        self.sent.append(event)
        return (self.admits, {}) if event["kind"] == "submitted" else (200, {})

    def effects(self, cursor, wait, offset=0):
        return 200, {"sequence": 1, "effects": self.effects_}


REPLY = {"kind": "reply", "sequence": 7, "turn_id": "t", "text": "Nine, not six.", "stale": False}


@pytest.fixture
def window():
    shown = Window(clock=lambda: 1000.0)
    yield shown
    shown.close()


def texts(window):
    return [(line["who"], line["text"]) for line in window.lines]


def talk(window, *calls, client=None):
    async def go():
        session = Shown(client or FakeClient(REPLY), {}, window, retry_s=0)
        for name, *args in calls:
            await getattr(session, name)(*args)
    asyncio.run(go())


def fetch(url):
    with urllib.request.urlopen(url, timeout=5) as answer:
        return answer.read().decode(), answer.headers


def test_it_shows_the_line_the_kernel_took_and_the_reply(window):
    talk(window, ("start", "t", "When does my mom land?", {}), ("poll", 0, 0))
    assert texts(window) == [("you", "When does my mom land?"), ("sage", "Nine, not six.")]
    assert window.lines[0]["at"] == 1000.0


def test_a_line_the_kernel_refused_is_not_shown_as_heard(window):
    talk(window, ("start", "t", "Hello", {}), client=FakeClient(admits=400))
    assert texts(window) == []


def test_a_stale_reply_is_never_shown_and_one_polled_twice_is_shown_once(window):
    talk(window, ("poll", 0, 0), client=FakeClient({**REPLY, "stale": True}))
    assert texts(window) == []
    talk(window, ("poll", 0, 0), ("poll", 0, 0))
    assert texts(window) == [("sage", "Nine, not six.")]


def test_a_reply_cut_short_shows_only_what_was_said(window):
    talk(window, ("poll", 0, 0), ("result", 7, "interrupted", "Nine,"))
    assert texts(window) == [("sage", "Nine,")]


def test_a_reply_that_was_never_said_goes(window):
    talk(window, ("poll", 0, 0), ("result", 7, "failed"))
    assert texts(window) == []


@pytest.mark.parametrize("line", ["Forget about my mom.", "Sage, please forget about the flight",
                                  "Can you forget that?"])
def test_a_forget_clears_everything_before_it(window, line):
    talk(window, ("start", "t", "My mom lands at six.", {}), ("start", "u", line, {}))
    assert texts(window) == [("you", line)]


def test_do_not_forget_clears_nothing(window):
    talk(window, ("start", "t", "My mom lands at six.", {}),
         ("start", "u", "Don't forget my mom's flight.", {}))
    assert len(window.lines) == 2


def test_only_the_secret_address_answers_and_only_on_this_mac(window):
    window.add("you", "My mom lands at six.")
    assert window.url.startswith("http://127.0.0.1:") and len(window.url.split("/")[3]) >= 22
    page, headers = fetch(window.url)
    assert "default-src 'none'" in headers["Content-Security-Policy"]
    assert "http" not in page.replace("http://www.w3.org", "")  # nothing is loaded from anywhere
    body = json.loads(fetch(window.url + "lines")[0])
    assert body["lines"][0]["text"] == "My mom lands at six."
    root = "/".join(window.url.split("/")[:3])
    for wrong in ("/", "/lines", "/guess/lines"):
        with pytest.raises(urllib.error.HTTPError) as refused:
            fetch(root + wrong)
        assert refused.value.code == 404 and b"mom" not in refused.value.read()


def test_it_shows_how_loud_the_microphone_is_now(window):
    window.level = lambda: 0.25
    assert json.loads(fetch(window.url + "lines")[0])["level"] == 0.25


def test_it_keeps_the_newest_lines_and_never_grows_without_end(window):
    for n in range(300):
        window.add("you", str(n))
    assert len(window.lines) == 200 and window.lines[-1]["text"] == "299"


def status(window):
    return json.loads(fetch(window.url + "lines")[0])["status"]


def test_it_says_ready_once_the_microphone_is_read_and_not_before(window):
    note = [""]
    window.note = lambda: note[0]
    assert status(window) == "Starting"
    note[0] = READY
    assert status(window) == "Ready. Say hello." == READY


def test_while_a_reply_is_coming_it_says_sage_is_thinking_and_then_listening(window):
    now = [1000.0]
    window._clock, window.note = (lambda: now[0]), (lambda: READY)
    window.add("you", "When does my mom land?")
    assert status(window) == "Thinking"
    window.add("sage", "Nine, not six.")
    assert status(window) == "Listening"
    window.add("you", "Thanks")  # a line with no reply does not think for ever
    now[0] += 60
    assert status(window) == "Listening"


def post(url, origin):
    headers = {"Origin": origin} if origin else {}
    request = urllib.request.Request(url, data=b"", method="POST", headers=headers)
    with urllib.request.urlopen(request, timeout=5) as answer:
        return answer.status


def test_stop_ends_talking_only_from_its_own_page():
    stopped = []
    window = Window(stop=lambda: stopped.append("stop"))
    try:
        root = "/".join(window.url.split("/")[:3])
        page, _ = fetch(window.url)
        assert ">Stop<" in page
        assert "If you close this, Sage keeps listening. Press Stop to end." in page
        # Shown in Sage.app too, where there is no command line.
        assert "Terminal" not in page
        assert "asked?'Sage has stopped.'" in page  # a Stop that was pressed is not a fault
        for url, origin in ((window.url + "stop", "http://evil.example"),  # another site
                            (window.url + "stop", "null"), (window.url + "stop", None),
                            (root + "/stop", root), (root + "/guess/stop", root)):
            with pytest.raises(urllib.error.HTTPError) as refused:
                post(url, origin)
            assert refused.value.code in (403, 404), (url, origin)
        with pytest.raises(urllib.error.HTTPError):
            fetch(window.url + "stop")  # a GET stops nothing
        assert stopped == []
        assert post(window.url + "stop", root) == 204
        assert stopped == ["stop"]
    finally:
        window.close()
