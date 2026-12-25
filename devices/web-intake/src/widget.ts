// The chat box for the owner's contact page: one script tag, plain DOM, text only (no innerHTML).
//   <script src="https://<your-worker>.workers.dev/widget.js" data-sitekey="<turnstile site key>" defer></script>
export const WIDGET = `(() => {
  const me = document.currentScript;
  const base = new URL(me.src).origin;
  const el = (tag, text) => { const e = document.createElement(tag); if (text) e.textContent = text; return e; };
  const box = el("div"), log = el("div"), form = el("form"), input = el("textarea"), send = el("button", "Send");
  const kept = el("p", "Sage keeps what you write here so the owner can read it. The owner can erase it.");
  const human = el("div");
  box.className = "sage-intake";
  input.maxLength = 2000;
  input.placeholder = "What do you need?";
  input.setAttribute("aria-label", "Message to Sage");
  log.setAttribute("aria-live", "polite");
  form.append(input, send);
  box.append(log, human, form, kept);
  me.after(box);

  let token = "", session = "";
  const say = (who, text) => log.append(el("p", who + ": " + text));
  window.sageIntakeTurnstile = () =>
    turnstile.render(human, { sitekey: me.dataset.sitekey, callback: (t) => (token = t) });
  const ts = el("script");
  ts.src = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit&onload=sageIntakeTurnstile";
  document.head.append(ts);

  const post = async (path, body) => {
    const headers = { "content-type": "application/json" };
    if (session) headers.authorization = "Bearer " + session;
    const res = await fetch(base + path, { method: "POST", headers, body: JSON.stringify(body) });
    return [res.status, await res.json().catch(() => ({}))];
  };

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = input.value.trim();
    if (!text) return;
    send.disabled = true;
    try {
      if (!session) {
        const [status, r] = await post("/visitor/session", { token });
        if (status !== 200) return say("Sage", status === 429 ? "Sage is full today. Please try again tomorrow." : "Please complete the check above first.");
        session = r.session;
        human.remove();
      }
      say("You", text);
      input.value = "";
      const [, r] = await post("/visitor/chat", { text });
      say("Sage", r.reply || "Something went wrong. Please try again.");
      if (r.link) {
        const keep = el("p", "Keep this link to see the reply: "), a = el("a", r.link);
        a.href = r.link;
        keep.append(a);
        log.append(keep);
      }
    } finally {
      send.disabled = false;
    }
  });
})();
`;
