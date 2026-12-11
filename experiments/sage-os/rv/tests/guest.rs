//! The kernel's core inside the machine: `guest/` is sage-core compiled for bare RV32IM
//! (`make guest`), and what it answers must be, byte for byte, what the core answers here.
//!
//! One request per run: a fresh machine reads the JSON request (`sage_core::call`) from
//! descriptor 0, writes the answer to descriptor 1 and exits with 0. A vector's steps go in
//! one at a time with the journal so far, as a browser page would send them, and every turn
//! a step leaves thinking has its prompt compiled.
//!
//! `SAGE_GUEST` is the guest's ELF file; `make test` builds it and sets the path.

mod common;

use common::Io;
use rv::{Halt, load_elf};
use serde_json::{Value, json};
use std::path::Path;

/// The guest links at 0x10000 and holds a 4 MiB arena and its stack.
const MEMORY: usize = 8 << 20;
const LIMIT: u64 = 1 << 32;

/// What one run cost: instructions, and bytes of the guest's arena (it leaves them in a1).
#[derive(Default, Clone, Copy)]
struct Cost {
    steps: u64,
    arena: u32,
}

fn guest() -> Vec<u8> {
    let path = std::env::var("SAGE_GUEST").expect("SAGE_GUEST: run through `make test`");
    std::fs::read(&path).unwrap_or_else(|e| panic!("{path}: {e}"))
}

/// The guest's answer to `request`.
fn inside(elf: &[u8], request: &str) -> (String, Cost) {
    let mut m = load_elf(MEMORY, elf).expect("a RISC-V ELF32 file that fits in memory");
    let mut io = Io {
        input: request.into(),
        output: vec![],
    };
    let mut steps = 0;
    let stop = loop {
        steps += 1;
        match m.step(&mut io) {
            Ok(None) if steps < LIMIT => {}
            stop => break stop,
        }
    };
    assert_eq!(
        stop,
        Ok(Some(Halt::Exit(0))),
        "pc {:#x} after {steps} instructions, ra {:#x}, output {:?}",
        m.pc,
        m.regs[1],
        String::from_utf8_lossy(&io.output)
    );
    let arena = m.regs[11];
    (String::from_utf8(io.output).unwrap(), Cost { steps, arena })
}

/// Runs a vector's steps through the core here and in the machine. The dearest run's cost.
fn same_bytes(elf: &[u8], name: &str) -> Cost {
    let path = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../vectors")
        .join(name);
    let case: Value = serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap();
    let policy = case.get("policy").cloned().unwrap_or(json!({}));
    let (mut journal, mut most) = (Vec::<Value>::new(), Cost::default());
    let mut ask = |request: Value, at: String| {
        let request = request.to_string();
        let here = sage_core::call(request.as_bytes());
        let (there, cost) = inside(elf, &request);
        assert_eq!(there, here, "{at}");
        if cost.steps > most.steps {
            most = cost;
        }
        serde_json::from_str::<Value>(&here).unwrap()
    };
    for (i, s) in case["steps"].as_array().unwrap().iter().enumerate() {
        let now = s.get("now").cloned().unwrap_or(json!(0));
        let step = json!({"op": "step", "policy": policy, "journal": journal, "input": s["input"], "now": now});
        let answer = ask(step, format!("{name} step {i}"));
        assert_eq!(
            answer.get("refused").map(|r| &r["code"]),
            s.get("refused"),
            "{name} step {i}"
        );
        journal.extend(answer["facts"].as_array().into_iter().flatten().cloned());
        for turn in s["thinking"].as_array().into_iter().flatten() {
            let compile = json!({"op": "compile", "policy": policy, "journal": journal, "turn": turn, "persona": "You are Sage."});
            let prompt = ask(compile, format!("{name} step {i} turn {turn}"));
            assert!(prompt["prompt"].is_object(), "{name} step {i}: {prompt}");
        }
    }
    most
}

#[test]
fn vector_01_runs_inside_the_machine() {
    let elf = guest();
    let started = std::time::Instant::now();
    let most = same_bytes(&elf, "01-turn.json");
    println!(
        "guest: {} bytes; vector 01 in {:?}; its dearest request: {} instructions, {} bytes of arena",
        elf.len(),
        started.elapsed(),
        most.steps,
        most.arena
    );
}
