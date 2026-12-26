"""The window: what this body heard and what Sage said, on this Mac's own screen.

A page on 127.0.0.1 behind a secret address, open while Sage runs. The lines are held in memory
only: they end with the program, and a "forget" clears them (the kernel does its own forgetting).
ponytail: a page in the browser, no app to build; a native window when someone needs one.
"""

import json
import re
import secrets
import threading
import time
from collections import deque
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from sage_device.kernel import Session

#: The newest lines kept.
KEPT = 200
#: A line that asks Sage to forget. Wider than the kernel's rule: a line too many leaves this
#: window, never the memory, and one too few would show what the person wanted gone.
FORGET = re.compile("(?<!don't )(?<!don\u2019t )(?<!not )(?<!never )\\bforget\\b", re.IGNORECASE)
#: What the page says once the microphone is read: everything is up.
READY = "Ready. Say hello."
#: A line heard this recently with no reply yet shows "Thinking"; after it, a reply is not coming.
THINKING_S = 30
POLICY = ("default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
          "connect-src 'self'")

PAGE = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width"><title>Sage</title>
<style>
:root{color-scheme:light dark;--bg:#f3f1e9;--ink:#20211f;--dim:#6b6c65;--red:#c33c22}
@media (prefers-color-scheme:dark){:root{--bg:#17181b;--ink:#f3efe3;--dim:#9a988f;--red:#ff8a63}}
*{box-sizing:border-box;margin:0}
body{background:var(--bg);color:var(--ink);font:500 1.5rem/1.35 ui-rounded,system-ui,sans-serif;
height:100vh;display:flex;flex-direction:column;max-width:46rem;margin:auto;padding:0 2rem}
ol{list-style:none;padding:2rem 0;flex:1;overflow-y:auto}
li{margin-bottom:1.4rem;overflow-wrap:anywhere}
li.sage{color:var(--red)}
small{display:block;font-size:.875rem;color:var(--dim)}
footer{display:flex;align-items:center;gap:1rem;padding:1.2rem 0 .4rem;font-size:1rem;
color:var(--dim)}
button{margin-left:auto;font:inherit;color:var(--red);background:none;border:1px solid;
border-radius:.5rem;padding:.2rem 1rem;cursor:pointer}
p{font-size:.875rem;color:var(--dim);padding-bottom:1.2rem}
#v{display:flex;align-items:center;gap:4px;height:2.2rem}
#v i{width:4px;height:4px;border-radius:2px;background:var(--red)}
</style>
<ol id="l" aria-live="polite"></ol>
<footer><div id="v" aria-hidden="true"></div><span id="s" role="status">Listening</span>
<button id="x" type="button">Stop</button></footer>
<p>If you close this, Sage keeps listening. Press Stop to end.</p>
<script>
const [list,bars,state]=['l','v','s'].map(id=>document.getElementById(id));
let asked=false,shown='',levels=Array(24).fill(0);
for(let n=0;n<24;n++)bars.append(document.createElement('i'));
function draw(lines){list.replaceChildren(...lines.map(x=>{
  const li=document.createElement('li'),when=document.createElement('small');
  li.className=x.who;
  when.textContent=(x.who==='sage'?'Sage':'You')+', '+new Date(x.at*1000).toLocaleString([],
    {weekday:'long',hour:'numeric',minute:'2-digit'});
  li.append(when,x.text);return li}));list.scrollTop=list.scrollHeight}
async function look(){
  try{
    const now=await(await fetch('lines')).json(),text=JSON.stringify(now.lines);
    if(text!==shown){shown=text;draw(now.lines)}
    levels=[...levels.slice(1),now.level];state.textContent=now.status}
  catch{levels.fill(0);
    state.textContent=asked?'Sage has stopped.':'Sage has stopped by itself. Start it again.'}
  [...bars.children].forEach((b,n)=>b.style.height=4+Math.min(1,levels[n]*8)*30+'px');
  setTimeout(look,100)}
look();
// same-origin: the page's no-referrer policy would otherwise send "Origin: null", which is refused.
document.getElementById('x').onclick=()=>{asked=true;
  fetch('stop',{method:'POST',referrerPolicy:'same-origin'})};
</script></html>"""


class Window:
    """The lines on show, and the page that shows them."""

    def __init__(self, level: Callable[[], float] = lambda: 0.0,
                 clock: Callable[[], float] = time.time,
                 note: Callable[[], str] = lambda: READY,
                 stop: Callable[[], None] = lambda: None) -> None:
        """Serve at once, on a free port; ``level`` says how loud the microphone is, 0 to 1.

        ``note`` is the microphone's word: "" before it is read, ``READY`` once it is, or what is
        wrong with it, shown as it is. ``stop`` is called when Stop is pressed on the page.
        """
        self.level, self._clock, self.note, self.stop = level, clock, note, stop
        self.lines: deque[dict] = deque(maxlen=KEPT)
        path = f"/{secrets.token_urlsafe(16)}/"
        window = self

        class Page(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path == path:
                    status, kind, body = 200, "text/html; charset=utf-8", PAGE
                elif self.path == path + "lines":
                    status, kind = 200, "application/json"
                    body = json.dumps({"level": window.level(), "status": window.status(),
                                       "lines": list(window.lines)})
                else:
                    status, kind, body = 404, "text/plain", "not here"
                self.answer(status, kind, body)

            def do_POST(self) -> None:
                # Only this page stops Sage: the address is secret, and a page on another site
                # (or one rebinding a name to 127.0.0.1) sends its own Origin, never this one.
                if self.path != path + "stop":
                    self.answer(404, "text/plain", "not here")
                elif self.headers.get("Origin") != window.url[:-len(path)]:
                    self.answer(403, "text/plain", "not from this page")
                else:
                    self.answer(204, "text/plain", "")
                    window.stop()

            def answer(self, status: int, kind: str, body: str) -> None:
                data = body.encode()
                self.send_response(status)
                for name, value in (("Content-Type", kind), ("Content-Length", str(len(data))),
                                    ("Cache-Control", "no-store"),
                                    ("Referrer-Policy", "no-referrer"),
                                    ("Content-Security-Policy", POLICY)):
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args) -> None:
                """Log nothing: the address is the secret."""

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Page)
        self._server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self._server.server_port}{path}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def add(self, who: str, text: str) -> dict:
        """Show one more line, "you" or "sage"; return it."""
        line = {"who": who, "text": text, "at": self._clock()}
        self.lines.append(line)
        return line

    def status(self) -> str:
        """Say what Sage is doing: starting, ready, thinking of a reply, or listening."""
        note = self.note()
        if note != READY:
            return note or "Starting"
        if not self.lines:
            return READY
        last = self.lines[-1]
        return "Thinking" if last["who"] == "you" and self._clock() - last["at"] < THINKING_S \
            else "Listening"

    def close(self) -> None:
        """Stop serving."""
        self._server.shutdown()
        self._server.server_close()


class Shown(Session):
    """A kernel session whose lines the window shows."""

    def __init__(self, client, manifest: dict, window: Window, **kwargs) -> None:
        """Take the session's own arguments and the window."""
        super().__init__(client, manifest, **kwargs)
        self._window = window
        self._replies: dict[int, dict] = {}  # sequence: its line on show

    async def start(self, turn_id: str, text: str, *args, **kwargs) -> str:
        """Submit a turn; show the line once the kernel has taken it."""
        admitted = await super().start(turn_id, text, *args, **kwargs)
        if admitted == "admitted":
            if FORGET.search(text):
                self._window.lines.clear()
                self._replies.clear()
            self._window.add("you", text)
        return admitted

    async def poll(self, offset: int, wait: float) -> dict:
        """Poll once; show a reply that has come."""
        body = await super().poll(offset, wait)
        for effect in body["effects"]:
            if effect["kind"] == "reply" and not effect["stale"] \
                    and effect["sequence"] not in self._replies:
                self._replies[effect["sequence"]] = self._window.add("sage", effect["text"])
        return body

    async def result(self, sequence: int | None, status: str, text: str | None = None,
                     **kwargs) -> None:
        """Report a result; a reply cut short keeps only the words that were said."""
        line = self._replies.get(sequence) if sequence is not None else None
        if line is not None and status != "done":
            if text:
                line["text"] = text
            elif line in self._window.lines:
                self._window.lines.remove(line)
        await super().result(sequence, status, text, **kwargs)
