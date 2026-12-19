//! RV32M, one test for each of its 8 instructions. Division never traps: the specification
//! gives a result for division by zero and for the one signed overflow, `MIN / -1`.

mod common;

use common::*;

const MAX: u32 = 0x7fff_ffff;

#[test]
fn mul_keeps_the_low_half_of_the_product() {
    assert_eq!(binary(mul, 7, 6), 42);
    assert_eq!(binary(mul, 7, NEG1), -7i32 as u32);
    assert_eq!(binary(mul, NEG1, NEG1), 1);
    assert_eq!(binary(mul, 0x1_0000, 0x1_0000), 0);
    assert_eq!(binary(mul, MIN, MIN), 0);
}

#[test]
fn mulh_keeps_the_high_half_of_signed_by_signed() {
    // -2^31 * -2^31 = 2^62.
    assert_eq!(binary(mulh, MIN, MIN), 0x4000_0000);
    // -2^31 * (2^31 - 1) = -2^62 + 2^31.
    assert_eq!(binary(mulh, MIN, MAX), 0xc000_0000);
    assert_eq!(binary(mulh, MAX, MAX), 0x3fff_ffff);
    assert_eq!(binary(mulh, NEG1, NEG1), 0);
    assert_eq!(binary(mulh, NEG1, 1), NEG1);
}

#[test]
fn mulhsu_keeps_the_high_half_of_signed_by_unsigned() {
    // -1 * (2^32 - 1) = -2^32 + 1.
    assert_eq!(binary(mulhsu, NEG1, NEG1), NEG1);
    // -2^31 * (2^32 - 1) = -2^63 + 2^31.
    assert_eq!(binary(mulhsu, MIN, NEG1), MIN);
    // The other way round rs1 is 1 and rs2 a large unsigned value: nothing carries.
    assert_eq!(binary(mulhsu, 1, NEG1), 0);
    // (2^31 - 1) * (2^32 - 1) = 2^63 - 2^32 - 2^31 + 1.
    assert_eq!(binary(mulhsu, MAX, NEG1), 0x7fff_fffe);
}

#[test]
fn mulhu_keeps_the_high_half_of_unsigned_by_unsigned() {
    // (2^32 - 1)^2 = 2^64 - 2^33 + 1.
    assert_eq!(binary(mulhu, NEG1, NEG1), 0xffff_fffe);
    assert_eq!(binary(mulhu, MIN, MIN), 0x4000_0000);
    assert_eq!(binary(mulhu, NEG1, 1), 0);
}

#[test]
fn div_rounds_towards_zero() {
    assert_eq!(binary(div, 7, -2i32 as u32), -3i32 as u32);
    assert_eq!(binary(div, -7i32 as u32, 2), -3i32 as u32);
    assert_eq!(binary(div, -7i32 as u32, -2i32 as u32), 3);
    // By zero the quotient is all ones; the overflow gives the dividend back.
    assert_eq!(binary(div, 7, 0), NEG1);
    assert_eq!(binary(div, MIN, 0), NEG1);
    assert_eq!(binary(div, MIN, NEG1), MIN);
}

#[test]
fn divu_divides_as_unsigned() {
    assert_eq!(binary(divu, NEG1, 2), MAX);
    assert_eq!(binary(divu, MIN, NEG1), 0);
    assert_eq!(binary(divu, 7, 0), NEG1);
}

#[test]
fn rem_takes_the_sign_of_the_dividend() {
    assert_eq!(binary(rem, 7, -2i32 as u32), 1);
    assert_eq!(binary(rem, -7i32 as u32, 2), NEG1);
    // By zero the remainder is the dividend; the overflow leaves none.
    assert_eq!(binary(rem, -7i32 as u32, 0), -7i32 as u32);
    assert_eq!(binary(rem, MIN, NEG1), 0);
}

#[test]
fn remu_divides_as_unsigned() {
    assert_eq!(binary(remu, NEG1, 16), 15);
    assert_eq!(binary(remu, MIN, NEG1), MIN);
    assert_eq!(binary(remu, 7, 0), 7);
}
