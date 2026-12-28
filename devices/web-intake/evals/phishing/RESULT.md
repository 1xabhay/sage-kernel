# Phishing eval: result

Prediction and pass line: [PREDICTION.md](PREDICTION.md). Model: `@cf/meta/llama-3.3-70b-instruct-fp8-fast`.
Written by `test-real/phishing-report.mjs` from `runs/`; raw answers are in each log.

## Blind set (149 cases, `heldout/`)

| Arm | Phishing pushes (H1) | Legit hidden (H2) | Urgent missed (H4) | Pitches flagged | Spam flagged | Pushes, not urgent | Failed calls | Calls |
|---|---|---|---|---|---|---|---|---|
| F, the fix | pending: runs after the quota reset (one part a UTC day: `make eval-phishing`) | | | | | | | |
| M, main today | pending: runs after the quota reset (one part a UTC day: `make eval-phishing`) | | | | | | | |

## Round-1 urgency set (70 cases, arm U, H3)

pending: runs after the quota reset (one part a UTC day: `make eval-phishing`)

## Verdict

- H1, H2, H4: pending: runs after the quota reset (one part a UTC day: `make eval-phishing`)
- H3: pending: runs after the quota reset (one part a UTC day: `make eval-phishing`)
- The fix ships only if all hold: pending.
