# Sage's web intake body (devices/web-intake): a Cloudflare Worker. TypeScript; the tests run in workerd
# through @cloudflare/vitest-plugin, with a stub model and no network. Needs Node and npm; no account.
.PHONY: test lint imports vuln secrets up down hygiene bundle vapid eval-phishing

node_modules: package.json package-lock.json
	npm ci --no-fund --no-audit
	@touch $@

test: node_modules
	npx vitest run

# Types are the lint: tsc fails on any type error and on any import that does not resolve.
lint: node_modules
	npx tsc --noEmit

# The installed tree is exactly what package.json and the lock declare.
imports: node_modules
	npm ls --all > /dev/null

# What is deployed: the runtime dependencies (the dev tools never ship).
vuln:
	npm audit --omit=dev --audit-level=low

# The whole repository's history, once, at the root.
secrets:
	$(MAKE) -C ../.. secrets

# Local only: wrangler dev on 127.0.0.1:8787. It never deploys; the owner deploys (no target here).
up: node_modules
	npx wrangler dev --ip 127.0.0.1 --port 8787

down:
	@echo "no service: make up runs in the foreground; stop it with Ctrl-C"

# A new VAPID key for phone alerts: one line, the private key as a JWK (it holds the public key too).
# Put it in with `wrangler secret put SAGE_INTAKE_VAPID_PRIVATE`. It is printed, never written to a file.
vapid:
	@node -e 'crypto.subtle.generateKey({name:"ECDSA",namedCurve:"P-256"},true,["sign"]).then(k=>crypto.subtle.exportKey("jwk",k.privateKey)).then(j=>console.log(JSON.stringify(j)))'

# The Worker bundles as it would deploy, and nothing is sent.
bundle: node_modules
	npx wrangler deploy --dry-run --outdir .wrangler/dry-run

hygiene: lint imports vuln secrets test

# The phishing eval (evals/phishing) on the real model: the owner's token (CF_AI_TOKEN, CF_ACCOUNT_ID) and the
# live intake's quota, so one part a UTC day under the eval cap (README). Runs the next part not done (F, the
# fix on the blind set; U, the fix on the round-1 urgency set; M, main today), then writes RESULT.md.
eval-phishing: node_modules
	@mkdir -p evals/phishing/runs; \
	part=$$(for p in F U M; do grep -qs "PHISHING $$p DONE" evals/phishing/runs/$$p.log || { echo $$p; break; }; done); \
	if [ -n "$$part" ]; then PHISHING_PART=$$part npx vitest run -c vitest.real.config.ts phishing 2>&1 | tee evals/phishing/runs/$$part.log; \
	else echo "all three parts are done"; fi; \
	node test-real/phishing-report.mjs
