//! The bytes the core serialises must not depend on how it was built. The binary turns on
//! serde_json's `preserve_order` and Cargo applies that to every crate built with it; the
//! core built alone, for wasm32 or with no standard library, sorts object keys instead.
//! `make test` runs this both ways.

use sage_core::{Input, Mind, Policy, State, compile, step};
use serde_json::{Value, json};

fn run(state: &mut State, input: Value, now: f64) -> String {
    let input: Input = serde_json::from_value(input).unwrap();
    let facts = step(state, &input, now).unwrap();
    *state = facts.iter().fold(state.clone(), |s, f| s.apply(f));
    serde_json::to_string(&facts).unwrap()
}

#[test]
fn facts_and_prompts_are_the_same_bytes_however_the_core_is_built() {
    let mut s = State::new(Policy {
        owners: vec!["phone".into()],
        ..Policy::default()
    });
    let note = json!({"name": "note", "description": "Write a note.", "tier": "read",
        "inputSchema": {"type": "object", "required": ["title"],
                        "properties": {"title": {"type": "string"}, "body": {"type": "string"}}}});
    run(
        &mut s,
        json!({"kind": "hello", "device": "phone", "manifest": {"tools": [note]}}),
        0.0,
    );
    run(
        &mut s,
        json!({"kind": "message", "device": "phone", "conversation": "c", "id": "1", "text": "Note it"}),
        1.0,
    );
    let facts = run(
        &mut s,
        json!({"kind": "decided", "turn": 3, "calls": [{"tool": "note", "input": {"title": "t", "body": "b"}}]}),
        2.0,
    );
    assert!(
        facts.contains(r#""input":{"body":"b","title":"t"}"#),
        "{facts}"
    );

    let prompt = compile(&s, 3, &Mind { persona: "" }).unwrap();
    assert_eq!(
        serde_json::to_string(&prompt.tools[1]).unwrap(),
        r#"{"description":"Write a note.","inputSchema":{"properties":{"body":{"type":"string"},"title":{"type":"string"}},"required":["title"],"type":"object"},"name":"note"}"#
    );
    assert_eq!(
        prompt.messages[1].content,
        r#"[{"tool":"note","input":{"body":"b","title":"t"}}]"#
    );
    assert_eq!(prompt.hash(), "755433b0e65645fd");
}
