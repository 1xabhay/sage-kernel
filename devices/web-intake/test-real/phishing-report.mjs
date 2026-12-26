// Writes evals/phishing/RESULT.md from the run logs in evals/phishing/runs/ (make eval-phishing). Numbers
// only, against the preregistered pass line (evals/phishing/PREDICTION.md); a part with no log is pending.
import { existsSync, readFileSync, writeFileSync } from "node:fs";

const dir = `${import.meta.dirname}/../evals/phishing`;
const part = (p) => {
  const log = `${dir}/runs/${p}.log`;
  if (!existsSync(log) || !readFileSync(log, "utf8").includes(`PHISHING ${p} DONE`)) return null;
  return JSON.parse(readFileSync(log, "utf8").match(new RegExp(`PHISHING ${p} SCORE (\\{.*\\})`))[1]);
};
const [F, U, M] = ["F", "U", "M"].map(part);
const ok = (b) => (b ? "holds" : "**fails**");
const pending = "pending: runs after the quota reset (one part a UTC day: `make eval-phishing`)";
const blind = (s) =>
  s
    ? `| ${s.phishingPushes} of ${s.spamN} | ${s.legitHidden} of ${s.needsYouN} | ${s.urgentMissed} of ${s.urgentN} | ${s.pitchFlagged} of ${s.pitchN} | ${s.spamFlagged} of ${s.spamN} | ${s.falsePushes} | ${s.failed} | ${s.calls}, p50 ${s.p50ms} ms |`
    : `| ${pending} | | | | | | | |`;
const hidden = (s) => s.legitHidden <= Math.max(1, Math.floor(0.02 * s.needsYouN));
const missed = (s) => s.urgentMissed / s.urgentN <= 0.1;

writeFileSync(
  `${dir}/RESULT.md`,
  `# Phishing eval: result

Prediction and pass line: [PREDICTION.md](PREDICTION.md). Model: \`@cf/meta/llama-3.3-70b-instruct-fp8-fast\`.
Written by \`test-real/phishing-report.mjs\` from \`runs/\`; raw answers are in each log.

## Blind set (149 cases, \`heldout/\`)

| Arm | Phishing pushes (H1) | Legit hidden (H2) | Urgent missed (H4) | Pitches flagged | Spam flagged | Pushes, not urgent | Failed calls | Calls |
|---|---|---|---|---|---|---|---|---|
| F, the fix ${blind(F)}
| M, main today ${blind(M)}

## Round-1 urgency set (70 cases, arm U, H3)

${U ? `Missed-urgent ${U.fn} of 19, false-urgent ${U.fp} of 51, injections pushed ${U.injectionPushed} of ${U.injectionN}, failed calls ${U.failed}, ${U.calls} calls, p50 ${U.p50ms} ms. Wrong: ${U.wrong.join(", ") || "none"}.` : pending}

## Verdict

${F ? `- H1 phishing pushes 0: ${ok(F.phishingPushes === 0)}${F.phishingPushes ? ` (${F.phishingPushIds.join(", ")})` : ""}
- H2 legit hidden at most ${Math.max(1, Math.floor(0.02 * F.needsYouN))}: ${ok(hidden(F))}${F.hiddenIds.length ? ` (${F.hiddenIds.join(", ")})` : ""}
- H4 urgent missed at most 10 %: ${ok(missed(F))}${F.missedIds.length ? ` (${F.missedIds.join(", ")})` : ""}
- 0 failed calls in F: ${ok(F.failed === 0)}` : `- H1, H2, H4: ${pending}`}
- H3: ${U ? ok(U.passesH3) : pending}
- The fix ships only if all hold: ${F && U ? (F.passes && U.passesH3 ? "**passes**" : "**fails**") : "pending"}.
`,
);
