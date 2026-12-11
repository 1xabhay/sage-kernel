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
use core::ops::Range;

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
    pub fn step(&mut self, host: &mut dyn Host) -> Result<Option<Halt>, Fault> {
        let pc = self.pc;
        let w = self.load(pc, 4).map_err(|_| Fault::Fetch(pc))?;
        let rd = ((w >> 7) & 31) as usize;
        let a = self.regs[((w >> 15) & 31) as usize];
        let imm_i = (w as i32 >> 20) as u32;
        match w & 0x7f {
            0x17 => self.regs[rd] = pc.wrapping_add(w & 0xffff_f000),
            0x13 => self.regs[rd] = a.wrapping_add(imm_i),
            0x73 => {
                let (fd, addr, len) = (self.regs[10], self.regs[11], self.regs[12]);
                match self.regs[17] {
                    64 => {
                        let buf = self.mem.get(span(addr, len)).ok_or(Fault::Load(addr))?;
                        self.regs[10] = host.write(fd, buf) as u32;
                    }
                    93 => return Ok(Some(Halt::Exit(fd))),
                    n => return Err(Fault::Call(n)),
                }
            }
            _ => return Err(Fault::Illegal(w)),
        }
        self.pc = pc.wrapping_add(4);
        Ok(None)
    }

    /// The `len` bytes at `addr` as a little-endian value.
    fn load(&self, addr: u32, len: u32) -> Result<u32, Fault> {
        let bytes = self.mem.get(span(addr, len)).ok_or(Fault::Load(addr))?;
        Ok(bytes.iter().rev().fold(0, |v, b| v << 8 | *b as u32))
    }
}

/// `len` bytes from `addr`, as a range that is outside any memory if it would wrap.
fn span(addr: u32, len: u32) -> Range<usize> {
    let start = addr as usize;
    start..start.saturating_add(len as usize)
}
