//! The official instruction tests: the rv32ui and rv32um programs of riscv-tests, which every
//! RISC-V machine is expected to pass, run here to their exit call. `riscv-tests/build.sh`
//! builds them from the upstream source, with this folder's `riscv_test.h` as their
//! environment: a program exits with 0 when all its cases pass, and with a case's number
//! when that case fails.
//!
//! One cannot pass. `fence_i` tests FENCE.I, which has left the base instructions for the
//! Zifencei extension, and this machine is RV32IM: it stops there, at an illegal word.
//!
//! `RV_TESTS` is the folder of ELF files; `make test` builds them and sets the path.

mod common;

use common::Io;
use rv::{Fault, Halt, Machine, load_elf};

/// The programs by name: 43 of rv32ui and 8 of rv32um.
fn programs() -> Vec<(String, Machine)> {
    let dir = std::env::var("RV_TESTS").expect("RV_TESTS: run through `make test`");
    let files = std::fs::read_dir(&dir).unwrap_or_else(|e| panic!("{dir}: {e}"));
    let mut programs: Vec<(String, Machine)> = files
        .map(|file| file.unwrap().path())
        // Beside each program is its assembly, a .s file.
        .filter(|path| path.extension().is_none())
        .map(|path| {
            let m = load_elf(1 << 20, &std::fs::read(&path).unwrap());
            let name = path.file_name().unwrap().to_string_lossy().into_owned();
            (name, m.expect("a RISC-V ELF32 file that fits in memory"))
        })
        .collect();
    programs.sort_by(|a, b| a.0.cmp(&b.0));
    programs
}

#[test]
fn every_official_test_passes_but_fence_i() {
    let programs = programs();
    assert_eq!(programs.len(), 51, "rv32ui has 43 tests and rv32um 8");
    let failed: Vec<String> = programs
        .into_iter()
        .filter_map(|(name, mut m)| {
            let stop = m.run(&mut Io::default(), 100_000);
            let expected = match name.as_str() {
                "rv32ui-fence_i" => Err(Fault::Illegal(0x0000_100f)),
                _ => Ok(Halt::Exit(0)),
            };
            (stop != expected).then(|| format!("{name}: {stop:?} at pc {:#x}", m.pc))
        })
        .collect();
    assert!(failed.is_empty(), "{}", failed.join("\n"));
}

/// The tests can fail: on a machine whose ADD is one too many, `add` stops at its first case.
#[test]
fn a_machine_that_adds_wrongly_fails_the_add_test() {
    let (_, mut m) = (programs().into_iter())
        .find(|(name, _)| name == "rv32ui-add")
        .unwrap();
    let stop = loop {
        let at = m.pc as usize;
        let word = u32::from_le_bytes(m.mem[at..at + 4].try_into().unwrap());
        let rd = (word >> 7 & 31) as usize;
        let stop = m.step(&mut Io::default());
        // ADD: opcode 0110011 with funct3 and funct7 zero. x0 stays zero.
        if word & 0xfe00_707f == 0x33 && rd != 0 {
            m.regs[rd] = m.regs[rd].wrapping_add(1);
        }
        if stop != Ok(None) {
            break stop;
        }
    };
    assert_eq!(stop, Ok(Some(Halt::Exit(2))));
}
