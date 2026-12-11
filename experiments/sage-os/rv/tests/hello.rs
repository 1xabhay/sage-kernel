//! The first program: ten hand-assembled words that write "hi\n" and exit, run from address 0
//! and then from an ELF file built here by hand.
//!
//! The words come from the assembler in `common`, so that is checked first, against encodings
//! worked out by hand from the format tables of the RISC-V unprivileged specification
//! (chapter "RV32I Base Integer Instruction Set" and the instruction-set listings).

mod common;

use common::*;
use rv::{Halt, load_elf};

#[test]
fn the_assembler_matches_the_specification() {
    // The specification gives these three in full: NOP is ADDI x0, x0, 0, and ECALL and
    // EBREAK are the SYSTEM opcode with immediate 0 and 1.
    assert_eq!(addi(0, 0, 0), 0x0000_0013);
    assert_eq!(ECALL, 0x0000_0073);
    assert_eq!(EBREAK, 0x0010_0073);
    // I-type. addi x1, x0, 1: imm 0x001 | rs1 00000 | 000 | rd 00001 | 0010011.
    assert_eq!(addi(1, 0, 1), 0x0010_0093);
    // lw x5, -4(x2): imm 0xffc | rs1 00010 | 010 | rd 00101 | 0000011.
    assert_eq!(lw(5, 2, -4), 0xffc1_2283);
    // srai x1, x1, 3: 0100000 | shamt 00011 | rs1 00001 | 101 | rd 00001 | 0010011.
    assert_eq!(srai(1, 1, 3), 0x4030_d093);
    // ret, which is jalr x0, 0(x1).
    assert_eq!(jalr(0, 1, 0), 0x0000_8067);
    // R-type. add x3, x1, x2: 0000000 | rs2 00010 | rs1 00001 | 000 | rd 00011 | 0110011.
    assert_eq!(add(3, 1, 2), 0x0020_81b3);
    // sub and mul differ from add only in funct7: 0100000 and 0000001.
    assert_eq!(sub(3, 1, 2), 0x4020_81b3);
    assert_eq!(mul(3, 1, 2), 0x0220_81b3);
    // S-type. sw x2, 8(x1): imm[11:5] 0000000 | rs2 00010 | rs1 00001 | 010 | imm[4:0] 01000 | 0100011.
    assert_eq!(sw(2, 1, 8), 0x0020_a423);
    // B-type. beq x1, x2, -4: imm[12|10:5] 1111111 | 00010 | 00001 | 000 | imm[4:1|11] 11101 | 1100011.
    assert_eq!(beq(1, 2, -4), 0xfe20_8ee3);
    // U-type. lui x5, 0x12345: imm[31:12] | rd 00101 | 0110111.
    assert_eq!(lui(5, 0x12345), 0x1234_52b7);
    // J-type. jal x1, 8: imm[20|10:1|11|19:12] 0 0000000100 0 00000000 | rd 00001 | 1101111.
    assert_eq!(jal(1, 8), 0x0080_00ef);
    // jal x0, -4, a jump back one instruction: 1 1111111110 1 11111111 | 00000 | 1101111.
    assert_eq!(jal(0, -4), 0xffdf_f06f);
}

#[test]
fn hand_assembled_program_writes_and_exits() {
    let (mut m, mut io) = (machine(&hello()), Io::default());
    assert_eq!(m.run(&mut io, 100), Ok(Halt::Exit(0)));
    assert_eq!(io.output, b"hi\n");
}

/// A static ELF32 executable with one segment: the 52-byte file header, one 32-byte program
/// header, then the segment's bytes.
fn elf(vaddr: u32, segment: &[u8]) -> Vec<u8> {
    let len = segment.len() as u32;
    let headers = [
        2 | 243 << 16, // e_type: executable; e_machine: RISC-V
        1,             // e_version
        vaddr,         // e_entry
        52,            // e_phoff
        0,             // e_shoff
        0,             // e_flags
        52 | 32 << 16, // e_ehsize; e_phentsize
        1,             // e_phnum; e_shentsize
        0,             // e_shnum; e_shstrndx
        1,             // p_type: PT_LOAD
        84,            // p_offset
        vaddr,         // p_vaddr
        vaddr,         // p_paddr
        len,           // p_filesz
        len,           // p_memsz
        5,             // p_flags: read and execute
        4,             // p_align
    ];
    // e_ident: the magic, 32-bit, little-endian, version 1, then padding to 16 bytes.
    let ident = b"\x7fELF\x01\x01\x01\0\0\0\0\0\0\0\0\0";
    [ident, bytes(&headers).as_slice(), segment].concat()
}

#[test]
fn an_elf_file_loads_at_its_address_and_runs() {
    // 0x10000 is where the RISC-V linker puts a static program unless told otherwise.
    let file = elf(0x10000, &bytes(&hello()));
    let (mut m, mut io) = (load_elf(0x20000, &file).unwrap(), Io::default());
    assert_eq!(m.pc, 0x10000);
    assert_eq!(m.run(&mut io, 100), Ok(Halt::Exit(0)));
    assert_eq!(io.output, b"hi\n");
}

#[test]
fn a_file_that_is_not_a_riscv_elf32_or_does_not_fit_is_refused() {
    let good = elf(0x10000, &bytes(&hello()));
    assert_eq!(good.len(), 84 + 40);
    // Memory that ends where the segment starts.
    assert!(load_elf(0x10000, &good).is_none());
    // Cut short anywhere.
    for len in 0..good.len() {
        assert!(load_elf(0x20000, &good[..len]).is_none(), "{len} bytes");
    }
    // A 64-bit file, a big-endian one, and one for x86-64 (machine 62).
    for (at, byte) in [(4, 2), (5, 2), (18, 62)] {
        let mut bad = good.clone();
        bad[at] = byte;
        assert!(load_elf(0x20000, &bad).is_none(), "byte {at}");
    }
    // No header byte makes the loader panic, whatever it holds.
    for at in 0..84 {
        for byte in [0, 0x7f, 0xff] {
            let mut bad = good.clone();
            bad[at] = byte;
            let _ = load_elf(0x20000, &bad);
        }
    }
}
