# Sage web intake

Status: the visitor door works in local tests (lane L3). The gate, calendar and agent door come from other lanes. Do not deploy.

A new body of Sage for your contact page. A visitor, or another person's agent, tells Sage what they want.
Sage sorts how urgent it is, finds when you are free, and tells you.

## The claim

Nothing goes out without you. No email is sent and no meeting is booked unless you tap approve, whatever a
visitor types.

How we check it: a validated policy and tests that run in CI. The wiring is not formally proved.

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

## Rules for this folder

- Environment and secret names start with `SAGE_INTAKE_`. Real values go in `.dev.vars` (gitignored) or in
  `wrangler secret put`, never in a tracked file.
- `wrangler.jsonc` holds placeholders only. It has no route and no domain.
- The model sits behind one function, `complete()` in `src/model.ts`. Tests use its stub.
- The shared records, `Ask` and `Approval`, are in `src/types.ts`.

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
