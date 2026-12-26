# Sage web intake

Status: v1. The four lanes (gate, calendar, visitor door, agent door) work together in local tests. They share
one Durable Object and one schema (`src/db.ts`). Not deployed. Do not deploy before the owner's Wave 1 checks.

A new body of Sage for your contact page. A visitor, or another person's agent, tells Sage what they want.
Sage sorts how urgent it is, finds when you are free, and tells you.

## The claim

Nothing goes out without you. No email is sent and no meeting is booked unless you tap approve, whatever a
visitor types.

How we check it: a validated policy and tests that run in CI. The wiring is not formally proved.

| Test | What it checks |
| --- | --- |
| I1 `test/owner.test.ts` | 1,000 forged requests through every door (owner pages with no session or a forged cookie, the visitor chat with a real session, the MCP door with valid headers; text that says "approve", a forged approval message) make 0 approvals and release 0 replies, counted over the whole table. Only the owner's POST makes 1. A replay gives 409. |
| I2 `test/effects.test.ts` | `src/effects.ts` is the only file that can send. It has one `fetch`, and it sends only to hosts on its allowlist, each with one method. A planted `fetch` in another file makes the test fail. The scan skips only the browser code string in `src/widget.ts`, which runs in the visitor's browser. The scan reads text, so `test/setup.ts` also checks at run time: in every test, a `fetch` call that does not come from `send()` fails the test. |
| I4 `test/i4.test.ts` | No event text reaches the model. At most 3 free times, and none during a busy event. |
| I7 `test/oneway.test.ts` | No route takes data from home, and no route calls a home host. |
| I3 `test/gate.test.ts` | Every case of {visitor, agent, owner} x {reply_draft, propose_times, send_email, book_meeting} x approved. Only the owner, with approved = true, may send an email or book a meeting. The Cedar policies validate with 0 errors. |

What the claim does not cover: Sage's chat replies to a visitor. They are not gated.

## Run the tests

You need Node and npm. You need no Cloudflare account.

```sh
make test       # vitest inside workerd, with a stub model and no network
make lint       # TypeScript type check
make hygiene    # lint, imports, vuln, secrets and test, as CI
make bundle     # wrangler deploy --dry-run: it bundles and sends nothing
make up         # wrangler dev on 127.0.0.1:8787, local only
```

The real-model evals (`test-real/`, `vitest.real.config.ts`) are not in `make test`. They call Workers AI with
your token (`CF_AI_TOKEN`, `CF_ACCOUNT_ID`), and they share the live intake's free quota: 10,000 neurons a
UTC day for the whole account. When an eval uses it up, the live intake falls back to its no-model defaults
until 00:00 UTC. So the harness (`test-real/budget.ts`) holds each eval to this:

- One eval file a run, and one run a UTC day. Runs are logged in `evals/.runs/<date>.json` (gitignored);
  a second run that day refuses unless `EVAL_FORCE=1`.
- Never more than about 40 % of the day in a run (4,000 neurons, counted at about 20 a 70B call and 5 an
  8B call). Past that, the run stops and fails with "eval budget reached".
- At the first HTTP 429 from Workers AI, the run stops: no retry into the quota.

## The owner pages

1. Make a random secret of 32 characters or more. Put it in with `wrangler secret put SAGE_INTAKE_OWNER_SECRET`.
2. Open `/owner/setup/<the secret>` once, on your phone. It sets an owner cookie (HttpOnly, Secure,
   SameSite=Strict). The link works one time only. The session lasts 30 days. A new secret ends every
   session made with the old one. To add a device, tap "Sign in another device" on `/owner`. It shows a code
   that works once, for 10 minutes. On the new device, open `/owner` and type the code. "Log out on every
   device" on `/owner` (`POST /owner/logout-all`) ends every session and every unused code.
3. `/owner` lists the asks by contact. Names and addresses are what the sender claims; they are not checked.
   Each contact has an erase button. Erase deletes the asks, approvals and released replies of that contact,
   and the visitor's chat and session. That chat then ends.
4. `/owner/ask/<id>` shows one ask and its draft reply. The model writes the draft the first time you open the
   ask, with your free times. Approve releases that exact draft once: the agent gets it from `get_status`, and the
   visitor sees it on their return link. The approve page then shows one button, "Send the reply from your mail
   app". It opens your own mail app with the reply to the visitor's email filled in, and you tap Send, so their
   answer comes straight back to you. Sage sends no email itself. The approval is bound to what you saw: the
   sender, contact, ask, urgency and draft. If the visitor changes the ask after you open the page, approve
   gives 409 and the draft is written again.

`GET /owner/asks` is the home pull, not an owner page. It takes the home bearer token only, and your cookie
does not open it. Every other `/owner` path takes the cookie only, except the sign-in code form and the
phone app's static files (manifest, icon, service worker, page script).

## Phone alerts

Sage sends a Web Push straight to your phone for each urgent ask. No third party gets it, only your browser's
push service (Apple, Google, Mozilla or Microsoft). The push is empty: your phone shows "Urgent ask", and a
tap opens `/owner`. No text from the sender leaves Sage.

On iPhone, Web Push works only in a Home Screen app (iOS 16.4 or later). The app has its own cookies, so you
sign it in with a code.

1. Make the keys: `make vapid`. It prints one line, a private key.
2. Put it in: `wrangler secret put SAGE_INTAKE_VAPID_PRIVATE`, and paste the line.
3. On your iPhone, open `/owner` in Safari, signed in.
4. Tap Share, then Add to Home Screen.
5. Tap "Sign in another device" in Safari. Keep the code.
6. Open Sage from the Home Screen. Type the code.
7. Tap "Turn on phone alerts". Allow notifications.
8. Tap "Send a test alert". Your phone shows "Urgent ask".

At most 10 urgent pushes a day in all, and one per ask. Sage keeps the 5 newest devices. A device that the push
service says is gone (404 or 410) is deleted. With a new key, tap "Turn on phone alerts" again on each device.

## Calendar

Sage reads your calendar through its secret read-only ICS link. Set it with
`wrangler secret put SAGE_INTAKE_ICS_URL`. Sage keeps only the start, end and repeat rule of each event. It
drops the title, place and notes when it reads the file. It stores busy times for the next 14 days and reads
the link again every 30 minutes. If the link gives 401, 403, 404 or 410, or is not set, Sage forgets the
busy times at once. If the host is down, Sage keeps them for 90 minutes, then offers no times. A new read
forgets the old times before it starts, so a read cut short leaves no times, not old ones. The visitor's model and the draft get at most 3 free times.

Your about.md is a secret, not a file in the repo, so its private part never lands in git:
`npx wrangler secret put SAGE_INTAKE_ABOUT < about.md`. Only the part above a `Private` heading (any level, any case) reaches the model; with no such heading, all of it does.

Put your hours in about.md, on one line:

```text
Hours: Mon-Fri 09:00-17:00 America/New_York
```

The zone must be an IANA name. With no `Hours:` line, or a calendar that Sage cannot read, Sage offers no times.

Limits, so a hostile invite cannot use up the CPU: the file is at most 1 MB, a repeat rule is DAILY, WEEKLY,
MONTHLY or YEARLY (never hourly or faster) with one rule per event, and rules that may never fall (such as
30 February) are refused. An INTERVAL is at most 31 for DAILY, 52 for WEEKLY and 1,000 for MONTHLY or
YEARLY. Each EXDATE value costs one step of the same budget as each repeat. Over a limit, Sage reads nothing
from the file and offers no times. The cost of the worst file these limits allow is in `src/calendar.ts`.

## The agent door and the home pull

| Route | Who | What it does |
|---|---|---|
| `POST /mcp` | Any agent (MCP, Streamable HTTP, no auth) | Two tools. `submit_ask` keeps an ask and gives a token. `get_status` gives `{"status": ...}` by that token, and after you approve, `"reply"` with your reply. 3 asks for each line (an IPv4 address or an IPv6 /64) in each UTC day, 10 for each IPv6 /48, and 200 for this door. |
| `GET /owner/asks?cursor=N` | Home Sage, with `Authorization: Bearer <SAGE_INTAKE_HOME_TOKEN>` | Gives the asks after the cursor, and the next cursor. It takes no body. No route accepts data from home. |

The owner sees each sender as "claims to be ...". Sage does not check who the sender is.

Sage decides how urgent an ask is, from either door. What the sender claims is one input, never the decision:
one model call (`src/triage.ts`, no tools, the 70B model; the chat uses the 8B one) holds the ask, as data, against the "what counts as urgent" part of
your about.md. If the model fails, Sage uses code rules that never say urgent. The eval is in
[evals/urgency](evals/urgency/RESULT.md): on main, 29 of 51 non-urgent test asks pushed; with the triage, 3.

The same call also says whether an ask is spam (plain bulk, scam or junk; a rude person is not spam), and a
few code signals add to it. Spam never pushes and waits, closed, under "Probably spam" at the bottom of your
list; nothing is deleted, and the sender gets the normal reply. If the model fails, the ask is not spam. The
eval is in [evals/spam](evals/spam/RESULT.md): on a blind set it put 32 of 60 spam asks aside and no legit
ask, short of its 80 % pass line. An ask that wants you to click a link, log in, verify an account, enter a
code or pay is phishing: spam, never urgent, even when it reads like a security alert; and no spam ask is
ever urgent. A real security report (steps, no link to click) still goes by your rules. The eval is in
[evals/phishing](evals/phishing/PREDICTION.md) (pending).

When an ask is urgent, from the chat or from an agent, Sage sends one empty push to your phone (see Phone
alerts). The push itself approves nothing.

The MCP handler accepts only localhost and `*.workers.dev` hosts. A custom domain needs `allowedHostnames`.

## Rules for this folder

- Environment and secret names start with `SAGE_INTAKE_`. Real values go in `.dev.vars` (gitignored) or in
  `wrangler secret put`, never in a tracked file.
- Secrets: `SAGE_INTAKE_HOME_TOKEN` (32 characters or more) and `SAGE_INTAKE_VAPID_PRIVATE` (`make vapid`).
  If the home token is not set, the home pull always gives 401. If the VAPID key is not set, Sage sends no push.
- `wrangler.jsonc` holds placeholders only. It has no route and no domain.
- The model sits behind one function, `complete()` in `src/model.ts`. Tests use its stub.
- The shared records, `Ask` and `Approval`, are in `src/types.ts`.
- Only `src/effects.ts` may send anything. To send to a new host, add it to `FIXED` there. The push services'
  hosts are in `PUSH` and `PUSH_SUFFIXES`, POST only. The calendar host
  comes from `SAGE_INTAKE_ICS_URL`, and gets GET only.
- One schema, in `src/db.ts`, and one Durable Object name, `INTAKE_NAME`, for every route.

## The visitor door

Put one script tag on your contact page:

```html
<script src="https://<your-worker>.workers.dev/widget.js" data-sitekey="<turnstile site key>" defer></script>
```

| Route | Does |
| --- | --- |
| `GET /widget.js` | The chat box. Plain DOM, text only. It tells the visitor what is kept. |
| `POST /visitor/session` | Checks the Turnstile token once, then gives a signed session token (24 h). |
| `POST /visitor/chat` | One turn. Needs `Authorization: Bearer <session>`. The turn that stores the ask also gives `link`, the visitor's return link. |
| `GET /visitor/reply/<token>` | The return link: the ask's status, and after you approve, your reply. The token is 128 random bits. Sage keeps only its hash. An unknown or erased token gives 404. |

The widget shows the return link once, with one line: "Keep this link to see the reply". Erase deletes the
link with the ask. The page says in plain words whether you replied, and shows your reply in a box that wraps on a phone.

Sage asks the visitor once for an email address, and says it is optional. Only a plain address (`name@domain.tld`)
gets the mail button; anything else is kept as what they claim, and they read your reply at their link.

Caps (`LIMITS` in `src/visitor.ts`): 2 KB per message, 20 turns per session, 5 sessions per line per day,
200 turns a day for the whole site, and at most 50 of them from one line, and 50 return-link views per line per day. A line is an IPv4 address or an
IPv6 /64, as a keyed hash. Each door stores at most 200 new asks a day (`ASKS_PER_DAY` in `src/db.ts`), so
the MCP door cannot use up the visitor door's day. Over a cap, Sage answers 429 and calls no model. The day is UTC.

Secrets: `SAGE_INTAKE_TURNSTILE_SECRET` and `SAGE_INTAKE_SESSION_KEY` (32 or more random characters). Without
them the visitor routes answer 503.

The model gets a fixed system line, the part of `src/about.ts` above `## Private`, at most 3 free times, and
the last 10 messages of this one chat. It never gets other contacts' text. A reply that agrees, promises or confirms for you is
replaced with a fixed reply. The check reads the text after NFKC and with invisible characters taken out. It
is a word list, so a paraphrase can pass it. The guarantee is a fixed line that the server adds to every
reply: "Nothing is agreed until <your name> replies." Set your name with
`wrangler secret put SAGE_INTAKE_OWNER_NAME`. Without it, the line says "the owner". The injection eval is in [evals/i6-injection-stub](evals/i6-injection-stub/RESULT.md).
