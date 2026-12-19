//! Shared by the tests: an assembler for the six RV32 instruction formats, a host with one
//! input and one output, and a runner.
#![allow(dead_code)]

use rv::{Halt, Host, Machine};

// Registers by their ABI names.
pub const ZERO: usize = 0;
pub const RA: usize = 1;
pub const T0: usize = 5;
pub const T1: usize = 6;
pub const T2: usize = 7;
pub const A0: usize = 10;
pub const A1: usize = 11;
pub const A2: usize = 12;
pub const A7: usize = 17;

/// The most negative value, and minus one.
pub const MIN: u32 = 0x8000_0000;
pub const NEG1: u32 = u32::MAX;

/// R-type: funct7 | rs2 | rs1 | funct3 | rd | opcode.
pub fn r(op: u32, f3: u32, f7: u32, rd: usize, rs1: usize, rs2: usize) -> u32 {
    f7 << 25 | (rs2 as u32) << 20 | (rs1 as u32) << 15 | f3 << 12 | (rd as u32) << 7 | op
}

/// I-type: imm[11:0] | rs1 | funct3 | rd | opcode.
pub fn i(op: u32, f3: u32, rd: usize, rs1: usize, imm: i32) -> u32 {
    (imm as u32) << 20 | r(op, f3, 0, rd, rs1, 0)
}

/// S-type: imm[11:5] | rs2 | rs1 | funct3 | imm[4:0] | opcode.
pub fn s(f3: u32, rs1: usize, rs2: usize, imm: i32) -> u32 {
    let imm = imm as u32;
    r(0x23, f3, (imm >> 5) & 0x7f, (imm & 31) as usize, rs1, rs2)
}

/// B-type: imm[12|10:5] | rs2 | rs1 | funct3 | imm[4:1|11] | opcode. The offset is in bytes.
pub fn b(f3: u32, rs1: usize, rs2: usize, offset: i32) -> u32 {
    let o = offset as u32;
    let (high, low) = (
        ((o >> 12) & 1) << 6 | ((o >> 5) & 0x3f),
        ((o >> 1) & 15) << 1 | ((o >> 11) & 1),
    );
    r(0x63, f3, high, low as usize, rs1, rs2)
}

/// U-type: imm[31:12] | rd | opcode. `imm20` is the upper twenty bits.
pub fn u(op: u32, rd: usize, imm20: u32) -> u32 {
    imm20 << 12 | (rd as u32) << 7 | op
}

/// J-type: imm[20|10:1|11|19:12] | rd | opcode. The offset is in bytes.
pub fn j(rd: usize, offset: i32) -> u32 {
    let o = offset as u32;
    let imm = ((o >> 20) & 1) << 31
        | ((o >> 1) & 0x3ff) << 21
        | ((o >> 11) & 1) << 20
        | ((o >> 12) & 0xff) << 12;
    imm | (rd as u32) << 7 | 0x6f
}

// The mnemonics, with operands in assembler order.

macro_rules! register_ops {
    ($($name:ident $f3:literal $f7:literal,)*) => {$(
        pub fn $name(rd: usize, rs1: usize, rs2: usize) -> u32 {
            r(0x33, $f3, $f7, rd, rs1, rs2)
        }
    )*};
}
register_ops! {
    add 0 0, sub 0 0x20, sll 1 0, slt 2 0, sltu 3 0, xor 4 0, srl 5 0, sra 5 0x20, or 6 0, and 7 0,
    mul 0 1, mulh 1 1, mulhsu 2 1, mulhu 3 1, div 4 1, divu 5 1, rem 6 1, remu 7 1,
}

// Loads read `imm(rs1)`; the shifts take their amount as `imm`.
macro_rules! immediate_ops {
    ($($name:ident $op:literal $f3:literal,)*) => {$(
        pub fn $name(rd: usize, rs1: usize, imm: i32) -> u32 {
            i($op, $f3, rd, rs1, imm)
        }
    )*};
}
immediate_ops! {
    jalr 0x67 0, lb 0x03 0, lh 0x03 1, lw 0x03 2, lbu 0x03 4, lhu 0x03 5,
    addi 0x13 0, slti 0x13 2, sltiu 0x13 3, xori 0x13 4, ori 0x13 6, andi 0x13 7,
    slli 0x13 1, srli 0x13 5,
}

/// SRLI with bit 30 set.
pub fn srai(rd: usize, rs1: usize, shamt: i32) -> u32 {
    srli(rd, rs1, shamt | 0x400)
}

// Stores write rs2 to `imm(rs1)`.
macro_rules! stores {
    ($($name:ident $f3:literal,)*) => {$(
        pub fn $name(rs2: usize, rs1: usize, imm: i32) -> u32 {
            s($f3, rs1, rs2, imm)
        }
    )*};
}
stores! { sb 0, sh 1, sw 2, }

macro_rules! branches {
    ($($name:ident $f3:literal,)*) => {$(
        pub fn $name(rs1: usize, rs2: usize, offset: i32) -> u32 {
            b($f3, rs1, rs2, offset)
        }
    )*};
}
branches! { beq 0, bne 1, blt 4, bge 5, bltu 6, bgeu 7, }

pub fn lui(rd: usize, imm20: u32) -> u32 {
    u(0x37, rd, imm20)
}

pub fn auipc(rd: usize, imm20: u32) -> u32 {
    u(0x17, rd, imm20)
}

pub fn jal(rd: usize, offset: i32) -> u32 {
    j(rd, offset)
}

/// `fence iorw, iorw`.
pub const FENCE: u32 = 0x0ff0_000f;
pub const ECALL: u32 = 0x0000_0073;
pub const EBREAK: u32 = 0x0010_0073;

/// Ten words that write "hi\n" to descriptor 1 and exit with status 0. They find the text
/// from their own address, so they run wherever they are loaded.
pub fn hello() -> [u32; 10] {
    [
        addi(A0, ZERO, 1),
        auipc(A1, 0),
        addi(A1, A1, 32),
        addi(A2, ZERO, 3),
        addi(A7, ZERO, 64),
        ECALL,
        addi(A0, ZERO, 0),
        addi(A7, ZERO, 93),
        ECALL,
        u32::from_le_bytes(*b"hi\n\0"),
    ]
}

/// A host with descriptor 0 as its input and 1 as its output, and no other.
#[derive(Default)]
pub struct Io {
    pub input: Vec<u8>,
    pub output: Vec<u8>,
}

impl Host for Io {
    fn read(&mut self, fd: u32, buf: &mut [u8]) -> i32 {
        if fd != 0 {
            return -9;
        }
        let n = buf.len().min(self.input.len());
        for (to, from) in buf.iter_mut().zip(self.input.drain(..n)) {
            *to = from;
        }
        n as i32
    }

    fn write(&mut self, fd: u32, buf: &[u8]) -> i32 {
        if fd != 1 {
            return -9;
        }
        self.output.extend_from_slice(buf);
        buf.len() as i32
    }
}

/// The words as the bytes memory holds.
pub fn bytes(program: &[u32]) -> Vec<u8> {
    program.iter().flat_map(|word| word.to_le_bytes()).collect()
}

/// 4 KiB of memory with the program at address 0.
pub fn machine(program: &[u32]) -> Machine {
    let mut m = Machine::new(4096);
    m.mem[..program.len() * 4].copy_from_slice(&bytes(program));
    m
}

/// Runs the machine to an EBREAK.
pub fn ran(mut m: Machine) -> Machine {
    assert_eq!(m.run(&mut Io::default(), 100), Ok(Halt::Break));
    m
}

/// Sets the registers, runs the program and the EBREAK put after it, and returns the machine.
pub fn exec(regs: &[(usize, u32)], program: &[u32]) -> Machine {
    let mut m = machine(&[program, &[EBREAK]].concat());
    for &(reg, value) in regs {
        m.regs[reg] = value;
    }
    ran(m)
}

/// What a register operation makes of two values.
pub fn binary(op: fn(usize, usize, usize) -> u32, a: u32, b: u32) -> u32 {
    exec(&[(T0, a), (T1, b)], &[op(T2, T0, T1)]).regs[T2]
}
