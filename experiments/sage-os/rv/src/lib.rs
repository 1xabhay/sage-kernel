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

    /// Runs the instruction at `pc`. `Ok(None)` means the program goes on.
    pub fn step(&mut self, host: &mut dyn Host) -> Result<Option<Halt>, Fault> {
        let pc = self.pc;
        let w = self.load(pc, 4).map_err(|_| Fault::Fetch(pc))?;
        let (rd, f3, f7) = (((w >> 7) & 31) as usize, (w >> 12) & 7, w >> 25);
        // The values of rs1 and rs2.
        let a = self.regs[((w >> 15) & 31) as usize];
        let b = self.regs[((w >> 20) & 31) as usize];
        // The immediates, sign-extended from bit 31 of the word.
        let sign = |shift: u32| ((w as i32 >> 31) << shift) as u32;
        let imm_i = (w as i32 >> 20) as u32;
        let imm_s = (imm_i & !31) | ((w >> 7) & 31);
        let imm_b = sign(12) | ((w << 4) & 0x800) | ((w >> 20) & 0x7e0) | ((w >> 7) & 0x1e);
        let imm_j = sign(20) | (w & 0xf_f000) | ((w >> 9) & 0x800) | ((w >> 20) & 0x7fe);
        let illegal = Err(Fault::Illegal(w));
        let mut next = pc.wrapping_add(4);
        match w & 0x7f {
            // LUI, AUIPC.
            0x37 => self.regs[rd] = w & 0xffff_f000,
            0x17 => self.regs[rd] = pc.wrapping_add(w & 0xffff_f000),
            // JAL, JALR.
            0x6f => {
                next = aligned(pc.wrapping_add(imm_j))?;
                self.regs[rd] = pc.wrapping_add(4);
            }
            0x67 if f3 == 0 => {
                next = aligned(a.wrapping_add(imm_i) & !1)?;
                self.regs[rd] = pc.wrapping_add(4);
            }
            // BEQ, BNE, BLT, BGE, BLTU, BGEU.
            0x63 => {
                let taken = match f3 {
                    0 => a == b,
                    1 => a != b,
                    4 => (a as i32) < b as i32,
                    5 => a as i32 >= b as i32,
                    6 => a < b,
                    7 => a >= b,
                    _ => return illegal,
                };
                if taken {
                    next = aligned(pc.wrapping_add(imm_b))?;
                }
            }
            // LB, LH, LW, LBU, LHU.
            0x03 => {
                let addr = a.wrapping_add(imm_i);
                self.regs[rd] = match f3 {
                    0 => self.load(addr, 1)? as i8 as u32,
                    1 => self.load(addr, 2)? as i16 as u32,
                    2 => self.load(addr, 4)?,
                    4 => self.load(addr, 1)?,
                    5 => self.load(addr, 2)?,
                    _ => return illegal,
                };
            }
            // SB, SH, SW.
            0x23 if f3 < 3 => {
                let (addr, len) = (a.wrapping_add(imm_s), 1 << f3);
                let to = self.mem.get_mut(span(addr, len));
                to.ok_or(Fault::Store(addr))?
                    .copy_from_slice(&b.to_le_bytes()[..len as usize]);
            }
            // ADDI, SLTI, SLTIU, XORI, ORI, ANDI, SLLI, SRLI, SRAI.
            0x13 => {
                self.regs[rd] = match (f3, f7) {
                    (0, _) => a.wrapping_add(imm_i),
                    (2, _) => ((a as i32) < imm_i as i32) as u32,
                    (3, _) => (a < imm_i) as u32,
                    (4, _) => a ^ imm_i,
                    (6, _) => a | imm_i,
                    (7, _) => a & imm_i,
                    (1, 0) => a << (imm_i & 31),
                    (5, 0) => a >> (imm_i & 31),
                    (5, 0x20) => (a as i32 >> (imm_i & 31)) as u32,
                    _ => return illegal,
                };
            }
            // ADD, SUB, SLL, SLT, SLTU, XOR, SRL, SRA, OR, AND. A shift uses the low five bits of rs2.
            0x33 => {
                self.regs[rd] = match (f7, f3) {
                    (0, 0) => a.wrapping_add(b),
                    (0x20, 0) => a.wrapping_sub(b),
                    (0, 1) => a << (b & 31),
                    (0, 2) => ((a as i32) < b as i32) as u32,
                    (0, 3) => (a < b) as u32,
                    (0, 4) => a ^ b,
                    (0, 5) => a >> (b & 31),
                    (0x20, 5) => (a as i32 >> (b & 31)) as u32,
                    (0, 6) => a | b,
                    (0, 7) => a & b,
                    // MUL, then MULH, MULHSU, MULHU: the high half of the 64-bit product.
                    (1, 0) => a.wrapping_mul(b),
                    (1, 1) => ((a as i32 as i64 * b as i32 as i64) >> 32) as u32,
                    (1, 2) => ((a as i32 as i64 * b as i64) >> 32) as u32,
                    (1, 3) => ((a as u64 * b as u64) >> 32) as u32,
                    // DIV, DIVU, REM, REMU. None traps: by zero the quotient is all ones and
                    // the remainder the dividend, and MIN / -1 wraps to MIN, remainder 0.
                    (1, 4) if b == 0 => u32::MAX,
                    (1, 4) => (a as i32).wrapping_div(b as i32) as u32,
                    (1, 5) => a.checked_div(b).unwrap_or(u32::MAX),
                    (1, 6) if b == 0 => a,
                    (1, 6) => (a as i32).wrapping_rem(b as i32) as u32,
                    (1, 7) => a.checked_rem(b).unwrap_or(a),
                    _ => return illegal,
                };
            }
            // FENCE: one hart and no devices, so memory is always in order.
            0x0f if f3 == 0 => {}
            // ECALL, with Linux's arguments: a0 the descriptor, a1 the buffer, a2 its length.
            0x73 if w == 0x73 => {
                let (fd, addr, len) = (self.regs[10], self.regs[11], self.regs[12]);
                self.regs[10] = match self.regs[17] {
                    63 => {
                        let buf = self.mem.get_mut(span(addr, len));
                        host.read(fd, buf.ok_or(Fault::Store(addr))?) as u32
                    }
                    64 => {
                        let buf = self.mem.get(span(addr, len));
                        host.write(fd, buf.ok_or(Fault::Load(addr))?) as u32
                    }
                    93 => return Ok(Some(Halt::Exit(fd))),
                    n => return Err(Fault::Call(n)),
                };
            }
            // EBREAK.
            0x73 if w == 0x0010_0073 => return Ok(Some(Halt::Break)),
            _ => return illegal,
        }
        self.regs[0] = 0;
        self.pc = next;
        Ok(None)
    }

    /// The `len` bytes at `addr` as a little-endian value.
    fn load(&self, addr: u32, len: u32) -> Result<u32, Fault> {
        let bytes = self.mem.get(span(addr, len)).ok_or(Fault::Load(addr))?;
        Ok(bytes.iter().rev().fold(0, |v, b| v << 8 | *b as u32))
    }
}

/// A machine with `size` bytes of memory holding a static ELF32 RISC-V executable: each
/// loadable segment at its address, the rest zero, `pc` at the entry point. `None` for any
/// other file, or one that does not fit.
pub fn load_elf(size: usize, elf: &[u8]) -> Option<Machine> {
    let word = |at: u32| Some(u32::from_le_bytes(elf.get(span(at, 4))?.try_into().ok()?));
    let half = |at: u32| Some(word(at)? & 0xffff);
    // The magic, then 32-bit and little-endian; e_machine 243 is RISC-V.
    if elf.get(..6)? != b"\x7fELF\x01\x01" || half(18)? != 243 {
        return None;
    }
    let mut m = Machine::new(size);
    m.pc = word(24)?;
    // e_phnum program headers of e_phentsize bytes each, from e_phoff.
    for i in 0..half(44)? {
        let field = |at: u32| word(word(28)?.wrapping_add(i * half(42)?).wrapping_add(at));
        // PT_LOAD: p_filesz bytes from p_offset go to p_vaddr, and p_memsz bytes must fit there.
        if field(0)? == 1 {
            let (vaddr, filesz) = (field(8)?, field(16)?);
            m.mem.get(span(vaddr, field(20)?))?;
            let to = m.mem.get_mut(span(vaddr, filesz))?;
            to.copy_from_slice(elf.get(span(field(4)?, filesz))?);
        }
    }
    Some(m)
}

/// A jump target, which must be a multiple of four: there are no two-byte instructions.
fn aligned(target: u32) -> Result<u32, Fault> {
    if target.is_multiple_of(4) {
        Ok(target)
    } else {
        Err(Fault::Misaligned(target))
    }
}

/// `len` bytes from `addr`, as a range that is outside any memory if it would wrap.
fn span(addr: u32, len: u32) -> Range<usize> {
    let start = addr as usize;
    start..start.saturating_add(len as usize)
}
