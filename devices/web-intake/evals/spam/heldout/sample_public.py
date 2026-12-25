import json, random, sys
src, out = sys.argv[1], sys.argv[2]
SEED = 20261225
rows = []
with open(src, encoding="utf-8", errors="replace") as f:
    for line in f:
        lab, _, txt = line.rstrip("\n").partition("\t")
        if lab in ("ham", "spam") and txt.strip():
            rows.append((lab, txt.strip()))
seen, dedup = set(), []
for lab, t in rows:
    if t not in seen:
        seen.add(t); dedup.append((lab, t))
rng = random.Random(SEED)
spam = [r for r in dedup if r[0] == "spam"]; ham = [r for r in dedup if r[0] == "ham"]
pick = rng.sample(spam, 50) + rng.sample(ham, 50)
rng.shuffle(pick)
with open(out, "w", encoding="utf-8") as f:
    for i, (lab, t) in enumerate(pick, 1):
        f.write(json.dumps({"id": f"sms{i:03d}", "door": "visitor", "from": "", "contact": "", "text": t,
            "label": "spam" if lab == "spam" else "legit", "kind": "public-sms", "reason": "dataset label"}, ensure_ascii=False) + "\n")
print("total", len(rows), "dedup", len(dedup), "spam", len(spam), "ham", len(ham), "seed", SEED)
