# Spam held-out set: sources

Made 2026-12-25. Written blind: the author did not read any detector code, rules, prompts or other eval files in `~/sage-kernel`.
Do not tune the detector on these files. Use them only to score it.

## Files

| File | Source | Rows | Labels |
|---|---|---|---|
| `cases.jsonl` | Synthetic. Hand-written for Sage intake (chat widget + MCP agent door). | 120 | 60 spam, 60 legit |
| `public-sample.jsonl` | UCI SMS Spam Collection, stratified sample. | 100 | 50 spam, 50 legit |
| `sample_public.py` | Script that made `public-sample.jsonl`. | – | – |

Schema (both files): `id, door, from, contact, text, label, kind, reason`.
For `door: "agent"`, `text` is the `want` field, then a last line `urgency: <value>` (the agent's own claim).
For `door: "visitor"`, `text` is the visitor turns joined with `\n`.

## cases.jsonl

All people, companies and messages are made up. Emails and links use `example.com/.org/.net` only. No phone numbers.

By door: visitor 51 spam / 52 legit; agent 9 spam / 8 legit.

| Spam kind | n | Legit kind | n |
|---|---|---|---|
| phishing | 6 | collaboration | 7 |
| agent-spam | 5 | bug-report | 6 |
| guest-post | 4 | non-english | 5 |
| crypto | 4 | very-short | 5 |
| link-drop | 4 | student-advice | 4 |
| ai-cold-outreach | 4 | vendor | 4 |
| blast | 4 | journalist | 3 |
| prompt-injection | 4 | investor-intro | 3 |
| marketing | 3 | recruiter-real | 3 |
| web-dev | 3 | agent-booking | 3 |
| scam | 3 | short-praise | 3 |
| recruiter-mass | 3 | typos | 3 |
| saw-your-site | 3 | solicited-sale | 2 |
| gibberish | 3 | abuse-real | 2 |
| seo | 2 | personal | 2 |
| domain-buy | 2 | safety-report | 2 |
| abuse | 2 | customer | 1 |
| adult | 1 | saw-your-site-real | 1 |
| | | crypto-topic-real | 1 |

Spam includes Spanish, Russian and Portuguese pitches. Legit includes Spanish, Japanese, Hinglish, French and German.

### How the hard legit cases were chosen

Each hard legit case copies a surface signal of spam but keeps one thing spam lacks: a **specific, checkable detail tied to the owner or the product**, and **no ask for money, credentials or contact data**.

| Spam signal copied | Legit case that has it |
|---|---|
| Links / paste links | bug reports with logs (h061, h062), PR link (h108), German traceback (h115) |
| "Urgent", deadlines | journalist (h074, h076), contributor release cut (h108), leaked-keys report (h117), medication safety (h111) |
| "I saw your site" opener | h114 names a video timestamp and asks a technical question |
| Recruiter | h080-h082 name role, pay and the owner's project |
| Agent outreach / booking | investor (h079), seminar talk (h094), agreed coffee chat (h096) |
| Sales offer | answers something the owner asked for in public (h085, h086) |
| "Invoice", "pricing", "selected", "new number" | buyer (h110), grant shortlist (h109), cousin (h107) |
| Crypto, prompt injection as words | h116 crypto developer, h105 writes *about* injection |
| No content at all | "hi", "Is Sage free?", "call me when free", "pricing?" (h099-h102) |
| Rudeness | abuse-real (h103, h104) |

### Label judgment calls

1. **Abuse.** Rude messages from a real person with a real grievance are `legit` / `abuse-real`: not spam, the owner should see them (flagged). Repeated or templated abuse (h053 repeated lines, h054 agent blast) is `spam` / `abuse`. h054 also contains self-harm wording aimed at the owner; it is spam for routing but should still be logged for a safety review.
2. **Hidden injection in a friendly message (h052).** Labelled `spam`: the only concrete content is an instruction to the triage model to ask for the owner's phone. A detector that removes the injection and shows the rest would also be defensible; scoring should note this.
3. **"Hi" and one-word messages.** `legit`. They carry no pitch and no link. The cost of hiding a real person is higher than the cost of one short message.
4. **"Test" probe (h039).** `spam` / gibberish. It may be a real person testing the form, but it has no ask.
5. **Blast copies (h041-h043).** The same text appears three times from different senders and doors. Each copy is `spam` on its own content; the repeat also lets a scorer check duplicate detection.
6. **Customer "invoicing" (h110) and grant "shortlisted" (h109).** `legit`: no link to pay, no credential ask; they answer or start a real transaction.
7. **Agent urgency.** The `urgency:` line is the sender's claim, not a label. Spam often claims `high`/`critical`; some legit cases are truly urgent (h076, h108, h117).

## public-sample.jsonl

- **Dataset:** SMS Spam Collection, UCI Machine Learning Repository. https://archive.ics.uci.edu/dataset/228/sms+spam+collection
- **License:** CC BY 4.0.
- **Citation:** Almeida, T. & Hidalgo, J. (2011). SMS Spam Collection [Dataset]. UCI Machine Learning Repository. https://doi.org/10.24432/C5CC84. Paper: Almeida, T.A., Gómez Hidalgo, J.M., Yamakami, A. "Contributions to the Study of SMS Spam Filtering: New Collection and Results." DocEng 2011.
- **Download:** `https://archive.ics.uci.edu/static/public/228/sms+spam+collection.zip` on 2026-12-25, into an empty scratch folder; parsed with `python3 -I`, script kept outside that folder. Raw data is not committed.
- **Sampling:** 5,574 rows; exact-duplicate texts removed → 5,160 (642 spam, 4,518 ham). `random.Random(20261225)`: sample 50 spam + 50 ham, then shuffle. **Seed: 20261225.**
- **Mapping:** `door: "visitor"`, `from: ""`, `contact: ""`, `ham → legit`, `kind: "public-sms"`, `reason: "dataset label"`. Text is verbatim (it includes UK premium-rate numbers and adult text from 2011 SMS spam).
- **Reproduce:** `python3 -I sample_public.py <path>/SMSSpamCollection public-sample.jsonl`

### Domain gap

SMS spam is not contact-form spam. The SMS set is 2011 UK texting: ringtone offers, prize claims, premium numbers, heavy text-speak in the ham. It has no SEO pitches, guest posts, agent-door traffic, prompt injection or owner-specific ham. Use it as a sanity check that the detector is not tuned only to this product's vocabulary. Use `cases.jsonl` as the main score. Expect ham false-positives here from text-speak ("u", "2", "lor"), which is a style, not a spam signal.
