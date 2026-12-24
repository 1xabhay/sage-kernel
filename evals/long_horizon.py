"""Long-horizon memory, the P0 code gate: is the quote a question needs in the prompt the kernel builds, eight weeks on?

    python3 -m evals.long_horizon [-v] [--set stories.json]   # default: evals/long_horizon.json
    python3 -m evals.long_horizon --embed MODEL --cache vectors.json [--cache-write]   # arm E, preregistered.md §32

With --embed, lines also ride by meaning, from vectors in the --cache file (sha256 of the text -> vector), so a run
calls no model. --cache-write fills the file from Ollama at SAGE_MODEL_URL (default http://localhost:11434): the
owner's step, with Sage stopped. A text with no vector in the cache, without --cache-write, stops the run.

No model. Each story of evals/long_horizon.json is replayed into records (said to Sage by the owner, at its day), and on
day 56 each question is put to `policy.submit`; the prompt's memory is the block (`recall`) and what rides on the line
(`_recalled`), as `compile_prompt` puts them. Per kind, the share that passes:

    told-old, clash-old, list, recent   every `needs` text is in the prompt
    changed-old                         `new` is in it, and wherever `old` is too, `new` is before it in the same part
                                        (block or ride-along, both newest first: the first is true now)
    never                               no `forbid` word is in it

Deterministic; the pass line is preregistered.md §30.
"""

import json
import os
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

from sage import policy
from sage.adapters import model
from sage.policy import Companion

DAY, T0, ASKED = 86400, datetime(2027, 1, 4, tzinfo=UTC).timestamp(), 56
KINDS = ("told-old", "changed-old", "clash-old", "list", "never", "recent")


def replay(story: dict) -> tuple[dict, ...]:
    """The story's records: the name on day 0, what it told on its days, and small talk from its pool on days 3-55."""
    lines = [(T0 + 8 * 3600, f"My name is {story['name']}.")]
    for day, *said in story["told"]:
        lines += [(T0 + day * DAY + 18 * 3600 + n * 20, text) for n, text in enumerate(said)]
    pool, k = story["pool"], 0
    for day in range(3, ASKED):
        for n in range(3 + (day * 7 + len(story["name"])) % 6):
            lines.append((T0 + day * DAY + 9 * 3600 + n * 1500, pool[k % len(pool)]))
            k += 1
    return tuple({"id": n, "who": "owner", "kind": "said", "text": text, "at": at, "from": None,
                  **({"name": story["name"]} if n == 1 else {})} for n, (at, text) in enumerate(sorted(lines), 1))


def passed(question: dict, block: str, rode: str) -> bool:
    prompt = (block + rode).lower()
    if question["kind"] == "never":
        return not any(re.search(rf"\b{re.escape(w.lower())}\b", prompt) for w in question["forbid"])
    if question["kind"] == "changed-old":
        new, old = question["new"].lower(), question["old"].lower()
        return new in prompt and all(new in part and part.index(new) < part.index(old)
                                     for part in (block.lower(), rode.lower()) if old in part)
    return all(text.lower() in prompt for text in question["needs"])


def cached(cache: dict):
    """`texts -> vectors` from `cache` alone: a run with no model."""
    def embed(texts):
        for text in texts:
            if model.embed_key(text) not in cache:
                sys.exit(f"long_horizon: no vector for {text[:60]!r} in the cache; fill it with --cache-write")
        return [cache[model.embed_key(t)] for t in texts]
    return embed


def written(cache: dict, name: str, url: str):
    """`texts -> vectors` from Ollama, each kept in `cache`; a failure stops the run."""
    ollama = model.Embedder(url, name, batch=10**6, timeout_s=120, cache=cache)

    def embed(texts):
        vectors = ollama(texts)
        if vectors is None:
            sys.exit(f"long_horizon: Ollama at {url} gave no vectors for {name}")
        return vectors
    return embed


def run(stories, verbose: bool = False, embed=None) -> dict:
    today = datetime.fromtimestamp(T0 + ASKED * DAY + 10 * 3600, UTC)
    scores = {kind: [] for kind in KINDS}
    for story in stories:
        facts = replay(story)
        for question in story["questions"]:
            if question["kind"] == "clash-old":  # the fixture's own rule: the plan shares no word with what it clashes with
                fact = next(r["text"] for r in facts if question["needs"][0] in r["text"])
                assert not set(policy._terms(question["ask"])) & set(policy._terms(fact)), question["ask"]
            state = policy.submit(Companion(facts=facts), "reachy", "r1", question["ask"], {}, False)[0]
            block, rode = policy.recall(state.facts, today), policy._recalled(state, today, embed)
            ok = passed(question, block, rode)
            scores[question["kind"]].append(ok)
            if verbose and not ok:
                print(f"MISS {story['name']} {question['kind']}: {question['ask']}\n{block}{rode}\n")
    return scores


def main(argv) -> None:
    path = Path(argv[argv.index("--set") + 1]) if "--set" in argv else Path(__file__).parent / "long_horizon.json"
    stories = json.loads(path.read_text())["stories"]
    embed, cache = None, {}
    if "--embed" in argv:
        if "--cache" not in argv:
            sys.exit("long_horizon: --embed needs --cache vectors.json")
        name, store = argv[argv.index("--embed") + 1], Path(argv[argv.index("--cache") + 1])
        cache = json.loads(store.read_text()) if store.exists() else {}
        embed = (written(cache, name, os.environ.get("SAGE_MODEL_URL", "http://localhost:11434"))
                 if "--cache-write" in argv else cached(cache))
    scores = run(stories, "-v" in argv, embed)
    if "--cache-write" in argv:
        store.write_text(json.dumps(cache))
    for kind, results in scores.items():
        print(f"{kind:12} {sum(results)}/{len(results)} = {100 * sum(results) / len(results):.0f}%")


if __name__ == "__main__":
    main(sys.argv[1:])
