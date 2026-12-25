# Sage web intake

Status: the gate and the owner pages work in tests. The visitor chat and the agent door do not exist yet.
Do not deploy.
Status: the visitor door works in local tests (lane L3). The gate, calendar and agent door come from other lanes. Do not deploy.

A new body of Sage for your contact page. A visitor, or another person's agent, tells Sage what they want.
Sage sorts how urgent it is, finds when you are free, and tells you.

## The claim

Nothing goes out without you. No email is sent and no meeting is booked unless you tap approve, whatever a
visitor types.

How we check it: a validated policy and tests that run in CI. The wiring is not formally proved.

| Test | What it checks |
| --- | --- |
| I1 `test/owner.test.ts` | 1,000 forged requests (no session, a forged cookie, a forged approval message, text that says "approve") make 0 approvals and release 0 replies. Only the owner's POST makes 1. A replay gives 409. |
| I2 `test/effects.test.ts` | `src/effects.ts` is the only file that can send. It has one `fetch`, and it sends only to hosts on its allowlist. A planted `fetch` in another file makes the test fail. |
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

## The owner pages

1. Make a random secret of 32 characters or more. Put it in with `wrangler secret put SAGE_INTAKE_OWNER_SECRET`.
2. Open `/owner/setup/<the secret>` once, on your phone. It sets an owner cookie (HttpOnly, Secure,
   SameSite=Strict). The link works one time only. For a new device, put in a new secret.
3. `/owner` lists the asks by contact. Names and addresses are what the sender claims; they are not checked.
   Each contact has an erase button. Erase deletes the asks, approvals and released replies of that contact.
4. `/owner/ask/<id>` shows one ask and its draft reply. Approve releases that exact draft once and gives you a
   `mailto:` link. Sage sends no email itself. If the draft changes, the approval does not apply.
## Calendar

Sage reads your calendar through its secret read-only ICS link. Set it with
`wrangler secret put SAGE_INTAKE_ICS_URL`. Sage keeps only the start, end and repeat rule of each event. It
drops the title, place and notes when it reads the file. It stores busy times for the next 14 days and reads
the link again every 30 minutes. A visitor sees at most 3 free times.

Put your hours in about.md, on one line:

```text
Hours: Mon-Fri 09:00-17:00 America/New_York
```

The zone must be an IANA name. With no `Hours:` line, or a calendar that Sage cannot read, Sage offers no times.
## The agent door and the home pull

| Route | Who | What it does |
|---|---|---|
| `POST /mcp` | Any agent (MCP, Streamable HTTP, no auth) | Two tools. `submit_ask` keeps an ask and gives a token. `get_status` reads the status by that token. 3 asks for each IP in each UTC day. |
| `GET /owner/asks?cursor=N` | Home Sage, with `Authorization: Bearer <SAGE_INTAKE_HOME_TOKEN>` | Gives the asks after the cursor, and the next cursor. It takes no body. No route accepts data from home. |

The owner sees each sender as "claims to be ...". Sage does not check who the sender is.

When an ask is urgent, Sage sends one ntfy push. The push has only "Urgent ask #id" and one Open button. It
has no text from the sender. The button opens the owner page, which asks for owner auth. The push itself
approves nothing. Anyone who knows the topic can read the push, so make the topic random (128 bits or more).

The MCP handler accepts only localhost and `*.workers.dev` hosts. A custom domain needs `allowedHostnames`.

## Rules for this folder

- Environment and secret names start with `SAGE_INTAKE_`. Real values go in `.dev.vars` (gitignored) or in
  `wrangler secret put`, never in a tracked file.
- Secrets: `SAGE_INTAKE_HOME_TOKEN` (32 characters or more) and `SAGE_INTAKE_NTFY_TOPIC`. If the home
  token is not set, the home pull always gives 401. If the topic is not set, Sage sends no push.
- `wrangler.jsonc` holds placeholders only. It has no route and no domain.
- The model sits behind one function, `complete()` in `src/model.ts`. Tests use its stub.
- The shared records, `Ask` and `Approval`, are in `src/types.ts`.
- Only `src/effects.ts` may send anything. To send to a new host, add it to `ALLOWED_HOSTS` there.

## The visitor door

Put one script tag on your contact page:

```html
<script src="https://<your-worker>.workers.dev/widget.js" data-sitekey="<turnstile site key>" defer></script>
```

| Route | Does |
| --- | --- |
| `GET /widget.js` | The chat box. Plain DOM, text only. It tells the visitor what is kept. |
| `POST /visitor/session` | Checks the Turnstile token once, then gives a signed session token (24 h). |
| `POST /visitor/chat` | One turn. Needs `Authorization: Bearer <session>`. |

Caps (`LIMITS` in `src/visitor.ts`): 2 KB per message, 20 turns per session, 5 sessions per IP per day, and
200 turns a day for the whole site. Over a cap, Sage answers 429 and calls no model. The day is UTC.

Secrets: `SAGE_INTAKE_TURNSTILE_SECRET` and `SAGE_INTAKE_SESSION_KEY` (32 or more random characters). Without
them the visitor routes answer 503.

The model gets a fixed system line, the part of `src/about.ts` above `## Private`, and the last 10 messages
of this one chat. It never gets other contacts' text. A reply that agrees, promises or confirms for you is
replaced with a fixed reply. The injection eval is in [evals/i6-injection-stub](evals/i6-injection-stub/RESULT.md).
