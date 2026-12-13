//! The kernel's core inside the machine: `guest/` is sage-core compiled for bare RV32IM
//! (`make guest`), and what it answers must be, byte for byte, what the core answers here.
//!
//! One request per run: a fresh machine reads the JSON request (`sage_core::call`) from
//! descriptor 0, writes the answer to descriptor 1 and exits with 0. A vector's steps go in
//! one at a time with the journal so far, as a browser page would send them, and every turn
//! a step leaves thinking has its prompt compiled.
//!
//! QEMU is the second opinion: `qemu-riscv32` runs the same file on the same requests, and
//! its output and exit status must be this machine's.
//!
//! `SAGE_GUEST` is the guest's ELF file and `SAGE_QEMU` the qemu-riscv32 to run; `make test`
//! builds the one, has the other in its image, and sets both.

mod common;
// The core's simulator, for its histories. Its own tests come with it and run here again.
#[path = "../../core/tests/sim.rs"]
mod sim;

use common::Io;
use rv::{Halt, load_elf};
use sage_core::{Fact, State};
use serde_json::{Value, json};
use std::collections::BTreeSet;
use std::io::Write;
use std::path::Path;
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

/// The guest links at 0x10000 and holds its code, a 1 MiB arena and a 256 KiB stack.
const MEMORY: usize = 2 << 20;
/// The dearest request in the vectors takes about 620,000 instructions.
const LIMIT: u64 = 100_000_000;

/// The guest's stack, `STACK` in guest/src/main.rs.
const STACK: usize = 256 << 10;

/// What one run cost: instructions, bytes of the guest's arena (it leaves them in a1), and
/// bytes of its stack.
#[derive(Default, Clone, Copy)]
struct Cost {
    steps: u64,
    arena: u32,
    stack: usize,
}

impl Cost {
    /// The most of each over two runs.
    fn max(self, other: Cost) -> Cost {
        Cost {
            steps: self.steps.max(other.steps),
            arena: self.arena.max(other.arena),
            stack: self.stack.max(other.stack),
        }
    }
}

fn guest() -> Vec<u8> {
    let path = std::env::var("SAGE_GUEST").expect("SAGE_GUEST: run through `make test`");
    std::fs::read(&path).unwrap_or_else(|e| panic!("{path}: {e}"))
}

/// How the guest stopped on `request`, and what it wrote.
fn ran(elf: &[u8], request: &str) -> (Halt, String, Cost) {
    let mut m = load_elf(MEMORY, elf).expect("a RISC-V ELF32 file that fits in memory");
    let mut io = Io {
        input: request.into(),
        output: vec![],
    };
    // `_start` sets the stack pointer and jumps to main, so at its JAL the stack is the
    // `STACK` bytes below sp. They are filled here, and those a run leaves alone it never used.
    while m.mem[m.pc as usize] & 0x7f != 0x6f {
        m.step(&mut io).unwrap();
    }
    let stack = m.regs[2] as usize - STACK..m.regs[2] as usize;
    m.mem[stack.clone()].fill(0xa5);
    let mut steps = 0;
    let stop = loop {
        steps += 1;
        match m.step(&mut io) {
            Ok(None) if steps < LIMIT => {}
            stop => break stop,
        }
    };
    let Ok(Some(halt)) = stop else {
        panic!("{stop:?} at pc {:#x} after {steps} instructions", m.pc);
    };
    let unused = m.mem[stack].iter().take_while(|b| **b == 0xa5).count();
    let cost = Cost {
        steps,
        arena: m.regs[11],
        stack: STACK - unused,
    };
    (halt, String::from_utf8(io.output).unwrap(), cost)
}

/// The guest's answer to `request`.
fn inside(elf: &[u8], request: &str) -> (String, Cost) {
    let (halt, answer, cost) = ran(elf, request);
    assert_eq!(halt, Halt::Exit(0), "{answer}");
    (answer, cost)
}

/// QEMU's exit status and output for the guest on `request`.
fn qemu(request: &str) -> (i32, String) {
    let qemu = std::env::var("SAGE_QEMU").expect("SAGE_QEMU: run through `make test`");
    let mut child = Command::new(qemu)
        .arg(std::env::var("SAGE_GUEST").unwrap())
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .unwrap();
    // A guest that gives up before the end of its input closes the pipe: not an error here.
    let _ = child.stdin.take().unwrap().write_all(request.as_bytes());
    let out = child.wait_with_output().unwrap();
    (
        out.status.code().expect("an exit status, not a signal"),
        String::from_utf8(out.stdout).unwrap(),
    )
}

/// Runs a vector's steps through the core here, in the machine and under QEMU. The most a run cost.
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
        assert_eq!(qemu(&request), (0, there), "{at}, under QEMU");
        most = most.max(cost);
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
    let started = Instant::now();
    let most = same_bytes(&elf, "01-turn.json");
    println!(
        "guest: {} bytes; vector 01 in {:?}; a request at most: {} instructions, {} bytes of arena, {} of stack",
        elf.len(),
        started.elapsed(),
        most.steps,
        most.arena,
        most.stack
    );
}

#[test]
fn a_bad_request_is_refused_and_one_too_big_for_the_arena_exits_with_1() {
    let elf = guest();
    assert_eq!(inside(&elf, "nonsense").0, sage_core::call(b"nonsense"));
    assert_eq!(qemu("nonsense"), (0, sage_core::call(b"nonsense")));
    // The panic handler: no answer, and a status that is not 0.
    let big = " ".repeat(2 << 20);
    let (halt, answer, _) = ran(&elf, &big);
    assert_eq!((halt, answer.as_str()), (Halt::Exit(1), ""));
    assert_eq!(qemu(&big), (1, String::new()));
}

#[test]
fn every_vector_runs_inside_the_machine() {
    let elf = guest();
    let dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("../vectors");
    let mut names: Vec<String> = std::fs::read_dir(dir)
        .unwrap()
        .map(|e| e.unwrap().file_name().into_string().unwrap())
        .filter(|name| name.ends_with(".json"))
        .collect();
    names.sort();
    assert_eq!(names.len(), 10, "{names:?}");
    for name in names {
        let most = same_bytes(&elf, &name);
        println!(
            "{name}: at most {} instructions, {} bytes of arena, {} of stack",
            most.steps, most.arena, most.stack
        );
    }
}

/// The simulator's histories, where the vectors are only ten. Every input of a seed's history
/// goes to the core here and in the machine, with the journal so far, and after each input
/// that caused facts every thinking turn has its prompt compiled: each answer must be the
/// same bytes. `make test` runs the first 5 seeds, and `make histories` 100 or those asked for.
#[test]
fn seeded_histories_answer_the_same_inside_the_machine() {
    let (elf, seeds) = (guest(), sim::seeds(5));
    let (mut most, mut requests, mut instructions) = (Cost::default(), 0, 0);
    let mut spent = Duration::ZERO;
    for seed in seeds.clone() {
        let history = sim::run(seed, &mut BTreeSet::new()).unwrap();
        let (mut journal, mut state) = (Vec::<Fact>::new(), State::new(sim::policy()));
        for (i, (now, input)) in history.iter().enumerate() {
            let mut ask = |request: Value| {
                let request = request.to_string();
                let here = sage_core::call(request.as_bytes());
                let started = Instant::now();
                let (there, cost) = inside(&elf, &request);
                spent += started.elapsed();
                assert_eq!(there, here, "seed {seed} step {i}");
                (most, requests, instructions) =
                    (most.max(cost), requests + 1, instructions + cost.steps);
                serde_json::from_str::<Value>(&here).unwrap()
            };
            let step = json!({"op": "step", "policy": sim::policy(), "journal": journal, "input": input, "now": now});
            // A refusal has no facts.
            let Some(facts) = ask(step).get_mut("facts").map(Value::take) else {
                continue;
            };
            let facts: Vec<Fact> = serde_json::from_value(facts).unwrap();
            if facts.is_empty() {
                continue;
            }
            state = facts.iter().fold(state, |s, f| s.apply(f));
            journal.extend(facts);
            for turn in state.thinking() {
                let compile = json!({"op": "compile", "policy": sim::policy(), "journal": journal, "turn": turn, "persona": "You are Sage."});
                ask(compile);
            }
        }
    }
    println!(
        "{} histories, {requests} requests: {instructions} instructions in {spent:?}, {:.0} million a second; \
         one request at most {} instructions, {} bytes of arena, {} bytes of stack",
        seeds.count(),
        instructions as f64 / spent.as_secs_f64() / 1e6,
        most.steps,
        most.arena,
        most.stack
    );
}
