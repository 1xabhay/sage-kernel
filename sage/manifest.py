"""What a device may be asked to do: its manifest, shaped like MCP `tools/list`, and checks against it."""

import json
import re

NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")
RESERVED = {"reply", "reply_delta", "stop"}
MAX_TOOLS = 64
# Senses a body may have; any it does not declare is stated as missing, so the model never claims it.
SENSES = {"vision": "see", "speech": "hear", "touch": "feel touch"}
# Characters of a reply, enforced by the decoder: two spoken sentences of about 14 words, about 10 s aloud at the
# 16 characters a second the voice measured (1,581 utterances, voice logs to 11-20). The design guessed 220 (14 s).
# ponytail: a guess until the model replay; raise it if evals/companion.py shows over 2% of replies cut at the cap.
MAX_REPLY = 160
MEDIA = ("speech", "text")  # how a body puts out a reply (manifest output); speech when it does not say
MAX_CHARS = 4000  # the most a body may ask for in one reply, as much as a submitted line holds
MAX_BODY = 300  # characters of a body's own description: its parts, including ones it cannot use yet
MAX_CALLED = 8  # names a body may say people call it
WORD = re.compile(r"[a-z]+(?:[ '-][a-z]+)*")  # a spoken form of a part: words, never a pattern
TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _check_parts(parts) -> tuple[dict, ...]:
    """The parts a body says it has: each a name, the words people use for it, and one true sentence about it;
    `off`, optional, is what is true when someone wants it off and the body cannot do that."""
    if not isinstance(parts, list) or len(parts) > MAX_TOOLS:
        raise ValueError(f"manifest.parts must be a list of at most {MAX_TOOLS} parts")
    names = set()
    for part in parts:
        if not isinstance(part, dict) or set(part) - {"off"} != {"name", "words", "say"}:
            raise ValueError("Each part needs a name, words and say, and may have off")
        name, words = part["name"], part["words"]
        if not isinstance(name, str) or not NAME.fullmatch(name) or name in names:
            raise ValueError("Each part needs a unique name matching [a-z][a-z0-9_]{0,63}")
        names.add(name)
        if not (isinstance(words, list) and words and all(isinstance(w, str) and WORD.fullmatch(w) for w in words)):
            raise ValueError(f"Part {name}: words must be a list of plain lower-case words")
        for key in ("say", "off"):
            said = part.get(key, "-")
            if not (isinstance(said, str) and said.strip() and len(said) <= MAX_REPLY):
                raise ValueError(f"Part {name}: {key} must be a sentence of at most {MAX_REPLY} characters")
    return tuple(parts)


def check_manifest(manifest) -> dict:
    """The tools a device declared, as declared (issuing its token was the owner's consent); ValueError if malformed."""
    if not isinstance(manifest, dict):
        raise ValueError("manifest must be an object with senses and tools")
    senses, tools = manifest.get("senses", []), manifest.get("tools", [])
    if not isinstance(senses, list) or not all(isinstance(sense, str) for sense in senses):
        raise ValueError("manifest.senses must be a list of names")
    if "body" in manifest and not (isinstance(manifest["body"], str) and len(manifest["body"]) <= MAX_BODY):
        raise ValueError(f"manifest.body must be text of at most {MAX_BODY} characters")
    output = manifest.get("output", {"medium": "speech"})
    if not (isinstance(output, dict) and output.get("medium") in MEDIA and not set(output) - {"medium", "max_chars"}
            and ("max_chars" not in output or type(output["max_chars"]) is int and 1 <= output["max_chars"] <= MAX_CHARS)):
        raise ValueError(f"manifest.output must be {{medium: speech or text, max_chars?: 1 to {MAX_CHARS}}}")
    if not isinstance(tools, list) or len(tools) > MAX_TOOLS:
        raise ValueError(f"manifest.tools must be a list of at most {MAX_TOOLS} tools")
    names = set()
    for tool in tools:
        name = tool.get("name") if isinstance(tool, dict) else None
        if not isinstance(name, str) or not NAME.fullmatch(name) or name in RESERVED or name in names:
            raise ValueError("Each tool needs a unique name matching [a-z][a-z0-9_]{0,63}, "
                                     "other than reply, reply_delta and stop")
        names.add(name)
        schema = tool.get("inputSchema")
        if not isinstance(schema, dict) or schema.get("type") != "object":
            raise ValueError(f"Tool {name}: inputSchema must be a JSON Schema with type object")
        if not isinstance(tool.get("description", ""), str):
            raise ValueError(f"Tool {name}: description must be text")
        if "max_s" in tool and not (_number(tool["max_s"]) and tool["max_s"] >= 0):
            raise ValueError(f"Tool {name}: max_s must be a number of seconds ≥ 0")
        if not isinstance(tool.get("interruptible", False), bool):
            raise ValueError(f"Tool {name}: interruptible must be true or false")
    if not isinstance(manifest.get("search", True), bool):
        raise ValueError("manifest.search must be true or false")
    called = manifest.get("called")  # the words people use for this body: "move to the robot" (sage/move.py)
    if "called" in manifest and not (isinstance(called, list) and 1 <= len(called) <= MAX_CALLED
                                     and all(isinstance(word, str) and WORD.fullmatch(word) for word in called)):
        raise ValueError(f"manifest.called must be a list of 1 to {MAX_CALLED} plain lower-case words")
    return {"senses": tuple(senses),
            "tools": tuple({key: tool[key] for key in ("name", "description", "inputSchema", "max_s", "interruptible")
                            if key in tool} for tool in tools),
            **({"body": manifest["body"]} if "body" in manifest else {}),
            **({"parts": _check_parts(manifest["parts"])} if "parts" in manifest else {}),
            **({"search": manifest["search"]} if "search" in manifest else {}),
            **({"called": tuple(called)} if "called" in manifest else {}),
            **({"output": dict(output)} if "output" in manifest else {})}


def max_chars(manifest: dict) -> int:
    """The longest reply the body takes, in characters: MAX_REPLY unless its output says."""
    return manifest.get("output", {}).get("max_chars", MAX_REPLY)


def format_schema(tools, max_chars: int = MAX_REPLY) -> dict:
    """The Ollama `format` the model answers in: the reply first, then one optional property per tool. Memory is
    not the model's to write mid-turn: it is written after the conversation (policy.written)."""
    return {"type": "object",
            "properties": {"reply": {"type": "string", "maxLength": max_chars},
                           **{tool["name"]: tool["inputSchema"] for tool in tools}},
            "required": ["reply"], "additionalProperties": False}


def _unlisted(node):
    """`node` for the model to read, without an enum its own description already spells out: the voice's
    emote names were printed twice (~200 tokens of a 4096 context). The answer format keeps the enum."""
    if isinstance(node, list):
        return [_unlisted(item) for item in node]
    if not isinstance(node, dict):
        return node
    spelled = (isinstance(node.get("enum"), list) and isinstance(node.get("description"), str)
               and all(re.search(rf"(?<![\w-]){re.escape(str(v))}(?![\w-])", node["description"]) for v in node["enum"]))
    return {key: _unlisted(value) for key, value in node.items() if not (spelled and key == "enum")}


def describe(device: str, manifest: dict) -> str:
    """The body a turn comes from, for the system message: its description, senses and tools as declared."""
    tools = "; ".join(f"{tool['name']}: {tool.get('description') or 'no description'} "
                      f"Input: {json.dumps(_unlisted(tool['inputSchema']))}" for tool in manifest["tools"]) or "none"
    missing = [verb for sense, verb in SENSES.items() if sense not in manifest["senses"]]
    verbs = f"{', '.join(missing[:-1])}{' or ' if len(missing) > 1 else ''}{missing[-1]}" if missing else ""
    body = manifest.get("body")
    # With a description, a part it cannot use yet (a camera not connected) is named, not denied (owner, 2026-10-22).
    cannot = ("" if not missing else f" Whatever its parts, it cannot {verbs} yet; if asked, say what it has and "
              "what it cannot do yet." if body else f" This body cannot {verbs}; if asked, say so.")
    described = f", described by its maker: {json.dumps(body, ensure_ascii=False)}" if body else "."
    return (f'[Body "{device}"{described} Senses: {", ".join(manifest["senses"]) or "none"}.{cannot} '
            f"Tools, to add to your answer only when one helps: {tools}. Each reply: at most {max_chars(manifest)} characters.]")


def labels(tools) -> tuple[str, ...]:
    """Declared names that are not words (they hold a digit or an underscore): never to be said aloud."""
    found = []

    def walk(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "enum" and isinstance(value, list):
                    found.extend(v for v in value if isinstance(v, str) and re.search(r"[\d_]", v))
                else:
                    walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)
    walk([tool["inputSchema"] for tool in tools])
    return tuple(dict.fromkeys(found))


def check(schema, value, where="input") -> str:
    """What is wrong with `value` under `schema`, or "" when nothing is.

    ponytail: a JSON Schema subset (type, enum, required, properties, additionalProperties: false,
    items, minItems, maxItems); other keywords are ignored. Add them when a device declares one that matters.
    """
    if not isinstance(schema, dict):
        return ""
    kind = schema.get("type")
    if kind in ("number", "integer"):
        fits = _number(value) and (kind == "number" or float(value).is_integer())
    else:
        fits = not isinstance(kind, str) or kind not in TYPES or isinstance(value, TYPES[kind])
    if not fits:
        return f"{where} must be of type {kind}"
    if "enum" in schema and value not in schema["enum"]:
        return f"{where} must be one of {json.dumps(schema['enum'])}"
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                return f"{where}.{key} is required"
        properties = schema.get("properties", {})
        for key, item in value.items():
            if key in properties:
                if problem := check(properties[key], item, f"{where}.{key}"):
                    return problem
            elif schema.get("additionalProperties") is False:
                return f"{where}.{key} is not allowed"
    if isinstance(value, list):
        if _number(schema.get("maxItems")) and len(value) > schema["maxItems"]:
            return f"{where} must have at most {schema['maxItems']} item{'s' * (schema['maxItems'] != 1)}"
        if _number(schema.get("minItems")) and len(value) < schema["minItems"]:
            return f"{where} must have at least {schema['minItems']} item{'s' * (schema['minItems'] != 1)}"
        for index, item in enumerate(value):
            if problem := check(schema.get("items"), item, f"{where}[{index}]"):
                return problem
    return ""


def authorize(name: str, value, tools) -> str:
    """"" for a call the turn's device declared with valid input; else why it was not done."""
    tool = next((tool for tool in tools if tool["name"] == name), None)
    if tool is None:
        return "unavailable, it has no such tool"
    if problem := check(tool["inputSchema"], value):
        return f"invalid input, {problem}"
    return ""
