# Sage web intake

Status: the gate and the owner pages work in tests. The visitor chat and the agent door do not exist yet.
Do not deploy.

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

## Rules for this folder

- Environment and secret names start with `SAGE_INTAKE_`. Real values go in `.dev.vars` (gitignored) or in
  `wrangler secret put`, never in a tracked file.
- `wrangler.jsonc` holds placeholders only. It has no route and no domain.
- The model sits behind one function, `complete()` in `src/model.ts`. Tests use its stub.
- The shared records, `Ask` and `Approval`, are in `src/types.ts`.
- Only `src/effects.ts` may send anything. To send to a new host, add it to `ALLOWED_HOSTS` there.
