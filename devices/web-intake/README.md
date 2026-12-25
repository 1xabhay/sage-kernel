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
