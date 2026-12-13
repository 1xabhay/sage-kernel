//! The core as one function over bytes, for hosts that cannot link it as a Rust library:
//! a browser tab (`wasm/`) and a bare RISC-V machine (`guest/`).
//!
//! `call` takes one JSON request and returns one JSON answer:
//! `{"op": "step", "policy", "journal": [facts], "input", "now"}` → `{"facts": [...]}` or `{"refused": {...}}`
//! `{"op": "compile", "policy", "journal", "turn", "persona"}` → `{"prompt": {...}}` (memory is in the journal)
//! The state is rebuilt from the journal on every call: the journal is the state.
// ponytail: replays the whole journal per call; keep a State on the caller's side if journals grow long.

use crate::{Fact, Input, Mind, Policy, Prompt, Refusal, State, compile, step};
use alloc::string::{String, ToString};
use alloc::vec::Vec;
use serde::{Deserialize, Serialize};

#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "snake_case")]
enum Request {
    Step {
        #[serde(default)]
        policy: Policy,
        #[serde(default)]
        journal: Vec<Fact>,
        input: Input,
        now: f64,
    },
    Compile {
        #[serde(default)]
        policy: Policy,
        #[serde(default)]
        journal: Vec<Fact>,
        turn: u64,
        #[serde(default)]
        persona: String,
    },
}

#[derive(Serialize)]
#[serde(rename_all = "snake_case")]
enum Answer {
    Facts(Vec<Fact>),
    Refused(Refusal),
    Prompt(Option<Prompt>),
}

/// The answer to one JSON request, as JSON text: the same bytes on every host.
pub fn call(request: &[u8]) -> String {
    let replay = |policy: Policy, journal: &[Fact]| {
        journal.iter().fold(State::new(policy), |s, f| s.apply(f))
    };
    let answer = match serde_json::from_slice::<Request>(request) {
        Ok(Request::Step {
            policy,
            journal,
            input,
            now,
        }) => match step(&replay(policy, &journal), &input, now) {
            Ok(facts) => Answer::Facts(facts),
            Err(refused) => Answer::Refused(refused),
        },
        Ok(Request::Compile {
            policy,
            journal,
            turn,
            persona,
        }) => {
            let mind = Mind { persona: &persona };
            Answer::Prompt(compile(&replay(policy, &journal), turn, &mind))
        }
        Err(error) => Answer::Refused(Refusal {
            code: "invalid",
            message: error.to_string(),
        }),
    };
    serde_json::to_string(&answer).expect("an answer is always JSON")
}
