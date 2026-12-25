# Sage's web intake body (devices/web-intake): a Cloudflare Worker. TypeScript; the tests run in workerd
# through @cloudflare/vitest-plugin, with a stub model and no network. Needs Node and npm; no account.
.PHONY: test lint imports vuln secrets up down hygiene bundle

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

# The Worker bundles as it would deploy, and nothing is sent.
bundle: node_modules
	npx wrangler deploy --dry-run --outdir .wrangler/dry-run

hygiene: lint imports vuln secrets test
