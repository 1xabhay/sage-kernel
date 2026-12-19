//! RV32I, one test for each of its 40 instructions, on the cases the specification spells out.

mod common;

use common::*;
use rv::{Fault, Halt, Machine};

/// Runs the program with these bytes at 0x100 and that address in T0.
fn with_data(data: &[u8], program: &[u32]) -> Machine {
    let mut m = machine(&[program, &[EBREAK]].concat());
    m.mem[0x100..0x100 + data.len()].copy_from_slice(data);
    m.regs[T0] = 0x100;
    ran(m)
}

/// Whether the branch is taken on these values: the instruction it jumps over sets T2.
fn taken(branch: fn(usize, usize, i32) -> u32, a: u32, b: u32) -> bool {
    exec(&[(T0, a), (T1, b)], &[branch(T0, T1, 8), addi(T2, ZERO, 1)]).regs[T2] == 0
}

/// Whether a branch on equal registers goes backwards: 0 jumps to 8, which branches to the EBREAK at 4.
fn goes_back(branch: fn(usize, usize, i32) -> u32) -> bool {
    exec(&[], &[jal(ZERO, 8), EBREAK, branch(T0, T0, -4)]).pc == 4
}

#[test]
fn x0_reads_zero_and_ignores_writes() {
    let m = exec(
        &[(T0, 7)],
        &[
            addi(ZERO, T0, 1),
            add(ZERO, T0, T0),
            lui(ZERO, 1),
            lw(ZERO, ZERO, 0),
            jal(ZERO, 4),
            add(T1, ZERO, T0),
        ],
    );
    assert_eq!((m.regs[ZERO], m.regs[T1]), (0, 7));
}

#[test]
fn lui_fills_the_upper_twenty_bits_and_clears_the_rest() {
    let m = exec(&[(T0, 0xfff)], &[lui(T0, 0xfffff)]);
    assert_eq!(m.regs[T0], 0xffff_f000);
}

#[test]
fn auipc_adds_the_upper_immediate_to_its_own_address() {
    let m = exec(&[], &[addi(0, 0, 0), auipc(T0, 1), auipc(T1, 0xfffff)]);
    assert_eq!(m.regs[T0], 0x1004);
    assert_eq!(m.regs[T1], 0xffff_f008);
}

#[test]
fn jal_links_the_next_instruction_and_jumps_either_way() {
    // 0 jumps forward to 8, which jumps back to the EBREAK at 4.
    let m = exec(&[], &[jal(ZERO, 8), EBREAK, jal(RA, -4)]);
    assert_eq!((m.pc, m.regs[RA]), (4, 12));
}

#[test]
fn jalr_links_and_clears_bit_0_of_the_target() {
    // 11 + 1 = 12, already even: the two instructions between are skipped.
    let m = exec(
        &[(T0, 11)],
        &[jalr(RA, T0, 1), addi(T1, ZERO, 1), addi(T1, ZERO, 2)],
    );
    assert_eq!((m.pc, m.regs[RA], m.regs[T1]), (12, 4, 0));
    // 16 - 7 = 9, and bit 0 is cleared: 8.
    let m = exec(&[(T0, 16)], &[jalr(RA, T0, -7), addi(T1, ZERO, 1)]);
    assert_eq!((m.pc, m.regs[T1]), (8, 0));
    // The target is read before the link is written, so both may be one register.
    let m = exec(&[(T0, 8)], &[jalr(T0, T0, 0), addi(T1, ZERO, 1)]);
    assert_eq!((m.pc, m.regs[T0], m.regs[T1]), (8, 4, 0));
}

#[test]
fn beq_branches_on_equal() {
    assert!(taken(beq, 5, 5));
    assert!(!taken(beq, 5, 6));
    assert!(goes_back(beq));
}

#[test]
fn bne_branches_on_unequal() {
    assert!(taken(bne, 5, 6));
    assert!(!taken(bne, 5, 5));
}

#[test]
fn blt_compares_as_signed() {
    assert!(taken(blt, NEG1, 1));
    assert!(!taken(blt, 1, NEG1));
    assert!(!taken(blt, 3, 3));
}

#[test]
fn bge_compares_as_signed() {
    assert!(taken(bge, 1, NEG1));
    assert!(taken(bge, 3, 3));
    assert!(!taken(bge, NEG1, 1));
    assert!(goes_back(bge));
}

#[test]
fn bltu_compares_as_unsigned() {
    assert!(taken(bltu, 1, NEG1));
    assert!(!taken(bltu, NEG1, 1));
    assert!(!taken(bltu, 3, 3));
}

#[test]
fn bgeu_compares_as_unsigned() {
    assert!(taken(bgeu, NEG1, 1));
    assert!(taken(bgeu, 3, 3));
    assert!(!taken(bgeu, 1, NEG1));
}

#[test]
fn lb_sign_extends_a_byte() {
    let m = with_data(&[0x80, 0x7f], &[lb(T1, T0, 0), lb(T2, T0, 1)]);
    assert_eq!((m.regs[T1], m.regs[T2]), (0xffff_ff80, 0x7f));
}

#[test]
fn lh_sign_extends_two_bytes() {
    let m = with_data(&[0x00, 0x80, 0xff, 0x7f], &[lh(T1, T0, 0), lh(T2, T0, 2)]);
    assert_eq!((m.regs[T1], m.regs[T2]), (0xffff_8000, 0x7fff));
}

#[test]
fn lw_reads_four_bytes_little_endian_at_any_alignment() {
    let data = [0x78, 0x56, 0x34, 0x12, 0xff];
    // The offset is sign-extended: 0x104 - 4.
    let m = with_data(&data, &[addi(T2, T0, 4), lw(T1, T2, -4), lw(T2, T0, 1)]);
    assert_eq!((m.regs[T1], m.regs[T2]), (0x1234_5678, 0xff12_3456));
}

#[test]
fn lbu_zero_extends_a_byte() {
    let m = with_data(&[0x80], &[lbu(T1, T0, 0)]);
    assert_eq!(m.regs[T1], 0x80);
}

#[test]
fn lhu_zero_extends_two_bytes() {
    let m = with_data(&[0x00, 0x80], &[lhu(T1, T0, 0)]);
    assert_eq!(m.regs[T1], 0x8000);
}

#[test]
fn sb_writes_the_low_byte_only() {
    let program = [
        lui(T1, 0x12345),
        addi(T1, T1, 0x678),
        sb(T1, T0, 2),
        sb(T1, T0, -1),
    ];
    let m = with_data(&[0xaa; 4], &program);
    assert_eq!(m.mem[0xff..0x104], [0x78, 0xaa, 0xaa, 0x78, 0xaa]);
}

#[test]
fn sh_writes_the_low_two_bytes_little_endian() {
    let m = with_data(
        &[0xaa; 3],
        &[lui(T1, 0x12345), addi(T1, T1, 0x678), sh(T1, T0, 0)],
    );
    assert_eq!(m.mem[0x100..0x103], [0x78, 0x56, 0xaa]);
}

#[test]
fn sw_writes_four_bytes_little_endian() {
    // Offset 36 has bits in both halves of the split immediate.
    let m = with_data(
        &[],
        &[lui(T1, 0x12345), addi(T1, T1, 0x678), sw(T1, T0, 36)],
    );
    assert_eq!(m.mem[0x123..0x129], [0, 0x78, 0x56, 0x34, 0x12, 0]);
}

#[test]
fn addi_sign_extends_its_immediate_and_wraps() {
    let m = exec(&[(T0, 5)], &[addi(T1, T0, -6), addi(T2, T1, 1)]);
    assert_eq!((m.regs[T1], m.regs[T2]), (NEG1, 0));
}

#[test]
fn slti_compares_as_signed() {
    let m = exec(&[(T0, NEG1)], &[slti(T1, T0, 0), slti(T2, T0, -2)]);
    assert_eq!((m.regs[T1], m.regs[T2]), (1, 0));
}

#[test]
fn sltiu_sign_extends_its_immediate_then_compares_as_unsigned() {
    // 5 < 0xffffffff; and with immediate 1 it tests for zero.
    let m = exec(
        &[(T0, 5)],
        &[sltiu(T1, T0, -1), sltiu(T2, T0, 5), sltiu(A0, ZERO, 1)],
    );
    assert_eq!((m.regs[T1], m.regs[T2], m.regs[A0]), (1, 0, 1));
}

#[test]
fn xori_with_minus_one_inverts() {
    let m = exec(
        &[(T0, 0x0f0f_0f0f)],
        &[xori(T1, T0, -1), xori(T2, T0, 0xff)],
    );
    assert_eq!((m.regs[T1], m.regs[T2]), (0xf0f0_f0f0, 0x0f0f_0ff0));
}

#[test]
fn ori_sign_extends_its_immediate() {
    let m = exec(&[(T0, 0x0f)], &[ori(T1, T0, -256), ori(T2, T0, 0x30)]);
    assert_eq!((m.regs[T1], m.regs[T2]), (0xffff_ff0f, 0x3f));
}

#[test]
fn andi_sign_extends_its_immediate() {
    let m = exec(
        &[(T0, 0x1234_5678)],
        &[andi(T1, T0, -16), andi(T2, T0, 0xff)],
    );
    assert_eq!((m.regs[T1], m.regs[T2]), (0x1234_5670, 0x78));
}

#[test]
fn slli_shifts_left_by_up_to_31() {
    let m = exec(&[(T0, 3)], &[slli(T1, T0, 31), slli(T2, T0, 0)]);
    assert_eq!((m.regs[T1], m.regs[T2]), (MIN, 3));
    // A shift amount with bit 5 set is not an RV32 instruction.
    let word = slli(T1, T0, 32);
    let mut m = machine(&[word]);
    assert_eq!(m.run(&mut Io::default(), 9), Err(Fault::Illegal(word)));
}

#[test]
fn srli_shifts_zeros_in() {
    let m = exec(&[(T0, MIN)], &[srli(T1, T0, 31), srli(T2, T0, 4)]);
    assert_eq!((m.regs[T1], m.regs[T2]), (1, 0x0800_0000));
}

#[test]
fn srai_shifts_the_sign_in() {
    let m = exec(
        &[(T0, MIN), (A0, 0x4000_0000)],
        &[srai(T1, T0, 31), srai(T2, T0, 4), srai(A0, A0, 30)],
    );
    assert_eq!((m.regs[T1], m.regs[T2], m.regs[A0]), (NEG1, 0xf800_0000, 1));
}

#[test]
fn add_wraps() {
    assert_eq!(binary(add, NEG1, 1), 0);
    assert_eq!(binary(add, 0x7fff_ffff, 1), MIN);
}

#[test]
fn sub_wraps() {
    assert_eq!(binary(sub, 0, 1), NEG1);
    assert_eq!(binary(sub, MIN, 1), 0x7fff_ffff);
}

#[test]
fn sll_uses_the_low_five_bits_of_its_amount() {
    assert_eq!(binary(sll, 1, 33), 2);
    assert_eq!(binary(sll, 1, 31), MIN);
    assert_eq!(binary(sll, 1, 32), 1);
}

#[test]
fn slt_compares_as_signed() {
    assert_eq!(binary(slt, NEG1, 1), 1);
    assert_eq!(binary(slt, 1, NEG1), 0);
    assert_eq!(binary(slt, MIN, 0x7fff_ffff), 1);
}

#[test]
fn sltu_compares_as_unsigned() {
    assert_eq!(binary(sltu, NEG1, 1), 0);
    assert_eq!(binary(sltu, 1, NEG1), 1);
    // With x0 as rs1 it tests for non-zero.
    let m = exec(&[(T0, 9)], &[sltu(T1, ZERO, T0), sltu(T2, ZERO, ZERO)]);
    assert_eq!((m.regs[T1], m.regs[T2]), (1, 0));
}

#[test]
fn xor_is_bitwise() {
    assert_eq!(binary(xor, 0b1100, 0b1010), 0b0110);
}

#[test]
fn srl_shifts_zeros_in_and_uses_the_low_five_bits() {
    assert_eq!(binary(srl, MIN, 63), 1);
    assert_eq!(binary(srl, MIN, 32), MIN);
}

#[test]
fn sra_shifts_the_sign_in_and_uses_the_low_five_bits() {
    assert_eq!(binary(sra, MIN, 63), NEG1);
    assert_eq!(binary(sra, 0x4000_0000, 30), 1);
    assert_eq!(binary(sra, MIN, 32), MIN);
}

#[test]
fn or_is_bitwise() {
    assert_eq!(binary(or, 0b1100, 0b1010), 0b1110);
}

#[test]
fn and_is_bitwise() {
    assert_eq!(binary(and, 0b1100, 0b1010), 0b1000);
}

#[test]
fn fence_does_nothing() {
    let m = exec(&[(T0, 1)], &[FENCE, addi(T0, T0, 1)]);
    assert_eq!((m.pc, m.regs[T0]), (8, 2));
    assert_eq!(m.regs.iter().filter(|r| **r != 0).count(), 1);
}

#[test]
fn ecall_asks_the_host_and_goes_on_with_the_answer_in_a0() {
    let mut m = machine(&[ECALL, addi(T0, A0, 0), EBREAK]);
    m.mem[0x100..0x102].copy_from_slice(b"ok");
    for (reg, value) in [(A7, 64), (A0, 1), (A1, 0x100), (A2, 2)] {
        m.regs[reg] = value;
    }
    let mut io = Io::default();
    assert_eq!(m.run(&mut io, 9), Ok(Halt::Break));
    assert_eq!((io.output.as_slice(), m.regs[T0]), (&b"ok"[..], 2));
}

#[test]
fn ebreak_halts_where_it_stands() {
    let mut m = machine(&[addi(T0, ZERO, 1), EBREAK, addi(T0, ZERO, 2)]);
    assert_eq!(m.run(&mut Io::default(), 9), Ok(Halt::Break));
    assert_eq!((m.pc, m.regs[T0]), (4, 1));
}
