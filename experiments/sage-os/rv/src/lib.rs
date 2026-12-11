//! rv: a RISC-V RV32IM machine, user mode only. No privileged mode, no interrupts, no MMU,
//! and no compressed, atomic, float or CSR instructions.
//!
//! Memory is flat and little-endian: address 0 is `mem[0]`. `step` runs one instruction and
//! `run` runs until the program stops: `Ok(Halt)` when it asked to, `Err(Fault)` when it
//! cannot go on. No guest program makes the machine panic.
//!
//! The environment calls are Linux's, numbered in a7: read (63), write (64) and exit (93).
//! The machine finds the buffer and the host moves the bytes (`Host`), so a program that
//! runs here also runs under `qemu-riscv32`.

#![no_std]
extern crate alloc;

use alloc::{vec, vec::Vec};

/// Where read and write go. Each gets the descriptor and the guest's buffer and returns the
/// bytes moved, or a negative Linux errno (-9, EBADF, for a descriptor the host does not have).
pub trait Host {
    fn read(&mut self, fd: u32, buf: &mut [u8]) -> i32;
    fn write(&mut self, fd: u32, buf: &[u8]) -> i32;
}

/// How a program stops on purpose.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Halt {
    /// The exit call, with its status.
    Exit(u32),
    /// EBREAK.
    Break,
}

/// Why the machine cannot go on. `pc` stays at the instruction that caused it, and that
/// instruction changed nothing.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Fault {
    /// This instruction word is not RV32IM.
    Illegal(u32),
    /// The instruction at this address is outside memory.
    Fetch(u32),
    /// A read at this address is outside memory.
    Load(u32),
    /// A write at this address is outside memory.
    Store(u32),
    /// A jump or taken branch to this address, which is not a multiple of four.
    Misaligned(u32),
    /// An environment call with this number in a7.
    Call(u32),
    /// `run` reached its step limit.
    Limit,
}

/// The whole machine: x0 to x31, the program counter and the memory.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Machine {
    pub regs: [u32; 32],
    pub pc: u32,
    pub mem: Vec<u8>,
}

impl Machine {
    /// `size` bytes of zeroed memory, every register zero, `pc` at 0.
    pub fn new(size: usize) -> Machine {
        Machine {
            regs: [0; 32],
            pc: 0,
            mem: vec![0; size],
        }
    }

    /// Steps until the program stops, for at most `limit` instructions.
    pub fn run(&mut self, host: &mut dyn Host, limit: u64) -> Result<Halt, Fault> {
        for _ in 0..limit {
            if let Some(halt) = self.step(host)? {
                return Ok(halt);
            }
        }
        Err(Fault::Limit)
    }

    /// Runs the instruction at `pc`.
    pub fn step(&mut self, _host: &mut dyn Host) -> Result<Option<Halt>, Fault> {
        Err(Fault::Illegal(0))
    }
}
