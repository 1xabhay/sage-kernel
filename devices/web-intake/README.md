# Sage web intake

Status: scaffold only. Nothing works yet. Do not deploy.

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
