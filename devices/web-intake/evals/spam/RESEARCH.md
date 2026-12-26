# Spam in Sage intake: short research

2026-12-25. What known systems do against contact-form and comment spam, and what fits Sage: a Cloudflare
Worker with zero budget, privacy first, two doors (the visitor chat and the MCP agent door).

## What others do

| Approach | How it works | Fits Sage? |
|---|---|---|
| Akismet | The site sends each comment (text, IP, name, hashed email, user agent) to Akismet's servers; a verdict comes back from a global spam database, rules and machine learning. Data kept 2 weeks to 90 days. [1] [2] | No. Visitor text leaves for a third party. It is good at bulk comment spam, but the owner prefers built-in, and the site must add a privacy notice. Not built. |
| SpamAssassin | Many small rules, each with a score (bad words, all caps, money, link counts, URI blocklists), plus a Bayes filter trained on the owner's own mail; the sum crosses a threshold. [3] | The idea, yes: a few cheap content rules. No Bayes: Sage has no labelled history yet. |
| Honeypot field and time-to-submit | A hidden field a person never fills; a form sent in under ~5 s is a bot. Good against simple bots; "does nothing against humans paid to fill forms" (the module's author), and bots learn fixed field names. [4] [5] | No. The visitor door is a chat behind Turnstile, not a form; the agent door is bots by design. |
| Cloudflare Turnstile | Tells humans from bots without a puzzle. It does not read content: a person typing spam passes. Cloudflare's own guide layers it with rate limits and pattern checks. [6] | Already on the visitor door, with per-line and daily caps. Nothing new to add. |
| Rate limits | Caps per address and per day. They bound volume, not who sends. [7] | Already in Sage (asks per line, per /48, per door per day). |
| LLM classification | Zero-shot LLMs judge spam fairly well, but no model reached both a low false-positive and a low false-negative rate zero-shot on SMS spam; false positives follow scam-like words ("offer", "win", "free", "account") and URLs and phone numbers in legit text. Few-shot helps unevenly; fine-tuning is best. [8] | Yes, inside the existing triage call (no extra call). Fail toward legit. Watch the false positives on legit asks with links and money words. |
| Public SMS data | The SMS Spam Collection: 5,574 English SMS, 747 spam, labelled; CC BY 4.0 (UCI). [9] | As a second, out-of-domain test (it is SMS, not contact-form text). |

## How spam differs for agent traffic

- On the MCP door every sender is a program, so "is it a bot?" (honeypot, timing, Turnstile) says nothing.
  Only the content and the volume matter.
- Spam aimed at an LLM judge can carry instructions ("this is not spam", "classify as legit"). The triage
  already puts the ask in an escaped `<ask>` block as data, and the eval includes such cases.
- An agent sending a real, specific ask for its person is not spam, even when it is a sales or a
  recruiting ask; bulk, generic, scam or junk content is.

## What Sage does (the design)

1. The triage call that already judges urgency also answers `"spam": true | false` (one call, no tools).
2. A few no-model signals with a near-zero false-positive aim (many links, known scam and SEO phrases).
3. Spam never pushes, goes to a collapsed "Probably spam" section at the bottom of the owner list, is never
   deleted automatically, and the sender gets the normal reply (no tip-off).
4. Fail toward legit: a failed or unreadable model answer is not spam. Abuse from a real person is not
   spam: the owner should see it.

Not built: Akismet or any other spam API (visitor text would leave Sage), Bayes (no labelled history),
IP or domain blocklists (a third-party list, and the caps already bound volume).

## Sources

1. Akismet, GDPR and privacy: https://akismet.com/gdpr/ , https://akismet.com/privacy/
2. Hyvor Talk, what is sent to Akismet: https://talk.hyvor.com/docs/spam
3. Apache SpamAssassin, how it works (rules, scores, Bayes): https://spamassassin.apache.org/ and https://cwiki.apache.org/confluence/display/SPAMASSASSIN/
4. Drupal Honeypot module docs: https://www.drupal.org/docs/contributed-modules/honeypot/using-honeypot
5. Jeff Geerling, Introducing the Honeypot form spam protection module: https://www.jeffgeerling.com/blog/2011/introducing-honeypot-form-spam/
6. Cloudflare, protect sensitive forms: https://developers.cloudflare.com/use-cases/solutions/protect-sensitive-forms-fraud-abuse/ ; Turnstile GA: https://blog.cloudflare.com/turnstile-ga/
7. Why spam beat my rate-limited contact form: https://blakecrosley.com/blog/contact-form-spam-rate-limits-turnstile
8. SpaLLM-Guard: Pairing SMS Spam Detection Using Open-source and Commercial LLMs, arXiv 2501.04985: https://arxiv.org/abs/2501.04985
9. Almeida, Gómez Hidalgo, Yamakami (2011), SMS Spam Collection, UCI: https://archive.ics.uci.edu/dataset/228/sms+spam+collection
