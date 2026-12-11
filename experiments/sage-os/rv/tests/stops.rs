//! The three environment calls, and every way the machine stops without being asked to.
//! A fault leaves `pc` at the instruction that caused it and changes nothing else.

mod common;

use common::*;
use rv::{Fault, Halt, Machine};

/// One environment call with this number and these arguments: what it leaves in a0.
fn call(m: &mut Machine, io: &mut Io, number: u32, args: [u32; 3]) -> Result<u32, Fault> {
    m.mem[..8].copy_from_slice(&bytes(&[ECALL, EBREAK]));
    m.pc = 0;
    for (reg, value) in [(A7, number), (A0, args[0]), (A1, args[1]), (A2, args[2])] {
        m.regs[reg] = value;
    }
    assert_eq!(m.run(io, 9)?, Halt::Break);
    Ok(m.regs[A0])
}

/// How this program stops, and the machine it leaves.
fn stop(regs: &[(usize, u32)], program: &[u32]) -> (Result<Halt, Fault>, Machine) {
    let mut m = machine(program);
    for &(reg, value) in regs {
        m.regs[reg] = value;
    }
    (m.run(&mut Io::default(), 100), m)
}

#[test]
fn write_sends_the_buffer_to_the_host() {
    let (mut m, mut io) = (Machine::new(4096), Io::default());
    m.mem[0x100..0x103].copy_from_slice(b"hey");
    assert_eq!(call(&mut m, &mut io, 64, [1, 0x100, 3]), Ok(3));
    assert_eq!(call(&mut m, &mut io, 64, [1, 0x100, 0]), Ok(0));
    assert_eq!(io.output, b"hey");
    // The other argument registers are as they were.
    assert_eq!((m.regs[A1], m.regs[A2], m.regs[A7]), (0x100, 0, 64));
}

#[test]
fn write_to_an_unknown_descriptor_is_refused_and_the_program_goes_on() {
    let (mut m, mut io) = (Machine::new(4096), Io::default());
    assert_eq!(call(&mut m, &mut io, 64, [7, 0x100, 3]), Ok(-9i32 as u32));
    assert_eq!(io.output, b"");
}

#[test]
fn read_fills_the_buffer_and_comes_up_short_at_the_end_of_input() {
    let (mut m, mut io) = (Machine::new(4096), Io::default());
    io.input = b"abcde".to_vec();
    assert_eq!(call(&mut m, &mut io, 63, [0, 0x100, 4]), Ok(4));
    assert_eq!(m.mem[0x100..0x105], *b"abcd\0");
    assert_eq!(call(&mut m, &mut io, 63, [0, 0x104, 4]), Ok(1));
    assert_eq!(m.mem[0x100..0x106], *b"abcde\0");
    assert_eq!(call(&mut m, &mut io, 63, [0, 0x100, 4]), Ok(0));
    assert_eq!(call(&mut m, &mut io, 63, [3, 0x100, 4]), Ok(-9i32 as u32));
}

#[test]
fn exit_stops_with_the_status() {
    // The status is all of a0, and the instruction after the call never runs.
    let (stopped, m) = stop(&[(A7, 93), (A0, NEG1)], &[ECALL, addi(T0, ZERO, 1)]);
    assert_eq!((stopped, m.regs[T0]), (Ok(Halt::Exit(NEG1)), 0));
}

#[test]
fn a_call_with_its_buffer_outside_memory_stops_the_machine() {
    let (mut m, mut io) = (Machine::new(4096), Io::default());
    io.input = b"abc".to_vec();
    assert_eq!(
        call(&mut m, &mut io, 64, [1, 4094, 3]),
        Err(Fault::Load(4094))
    );
    assert_eq!(
        call(&mut m, &mut io, 63, [0, 4094, 3]),
        Err(Fault::Store(4094))
    );
    assert_eq!(
        call(&mut m, &mut io, 63, [0, NEG1, 2]),
        Err(Fault::Store(NEG1))
    );
    assert_eq!((io.input.len(), io.output.len(), m.pc), (3, 0, 0));
}

#[test]
fn an_unknown_environment_call_stops_the_machine() {
    let (mut m, mut io) = (Machine::new(4096), Io::default());
    // 57 is Linux's close, which this machine does not have.
    assert_eq!(call(&mut m, &mut io, 57, [1, 0, 0]), Err(Fault::Call(57)));
    assert_eq!((m.pc, m.regs[A0]), (0, 1));
}

#[test]
fn an_unknown_instruction_stops_the_machine() {
    let words = [
        0x0000_0000,               // all zeros, defined to be illegal
        0xffff_ffff,               // all ones, the same
        0x0000_0001,               // a compressed instruction (C.NOP)
        0x3020_0073,               // MRET, privileged
        0x0000_1073,               // CSRRW
        0x0000_100f,               // FENCE.I, which is Zifencei
        0x1000_202f,               // LR.W, atomic
        0x0000_0053,               // FADD.S, float
        r(0x33, 0, 0x02, 5, 6, 7), // ADD's place with an unused funct7
        r(0x33, 5, 0x21, 5, 6, 7), // neither SRA nor DIVU
        i(0x67, 1, 5, 6, 0),       // JALR with funct3 1
        i(0x03, 3, 5, 0, 0),       // a load of 8 bytes (RV64's LD)
        i(0x03, 6, 5, 0, 0),       // a load with funct3 6 (RV64's LWU)
        s(3, 0, 5, 0),             // a store of 8 bytes (RV64's SD)
        b(2, 5, 6, 8),             // a branch with funct3 2
        srai(5, 6, 32),            // a shift by 32
        ECALL | 1 << 7,            // ECALL with a destination
    ];
    for word in words {
        let (stopped, m) = stop(&[], &[addi(T0, ZERO, 1), word]);
        assert_eq!(stopped, Err(Fault::Illegal(word)), "{word:#010x}");
        assert_eq!((m.pc, m.regs[T0], m.regs[T1]), (4, 1, 0), "{word:#010x}");
    }
}

#[test]
fn a_fetch_outside_memory_stops_the_machine() {
    // Past the end, and with only the first two of four bytes inside.
    for pc in [4096, 4094, 0xffff_fffc] {
        let mut m = Machine::new(4096);
        m.pc = pc;
        assert_eq!(m.run(&mut Io::default(), 9), Err(Fault::Fetch(pc)));
        assert_eq!(m.pc, pc);
    }
    // A jump out of memory lands, and the fetch there fails.
    let (stopped, m) = stop(&[], &[jal(RA, 0x2000)]);
    assert_eq!(
        (stopped, m.pc, m.regs[RA]),
        (Err(Fault::Fetch(0x2000)), 0x2000, 4)
    );
}

#[test]
fn a_load_outside_memory_stops_the_machine() {
    let (stopped, m) = stop(&[(T0, 4092), (T1, 7)], &[lw(T1, T0, 0), lw(T1, T0, 1)]);
    assert_eq!(stopped, Err(Fault::Load(4093)));
    assert_eq!((m.pc, m.regs[T1]), (4, 0));
    let (stopped, _) = stop(&[(T0, 4096)], &[lbu(T1, T0, -1), lbu(T1, T0, 0)]);
    assert_eq!(stopped, Err(Fault::Load(4096)));
    // An address that would wrap past the top of the address space.
    let (stopped, _) = stop(&[(T0, NEG1)], &[lh(T1, T0, 0)]);
    assert_eq!(stopped, Err(Fault::Load(NEG1)));
}

#[test]
fn a_store_outside_memory_stops_the_machine_and_writes_nothing() {
    let (stopped, m) = stop(&[(T0, 4092), (T1, NEG1)], &[sw(T1, T0, 0), sw(ZERO, T0, 2)]);
    assert_eq!((stopped, m.pc), (Err(Fault::Store(4094)), 4));
    assert_eq!(m.mem[4088..], [0, 0, 0, 0, 0xff, 0xff, 0xff, 0xff]);
    let (stopped, _) = stop(&[(T0, 4095)], &[sb(T1, T0, 0), sh(T1, T0, 0)]);
    assert_eq!(stopped, Err(Fault::Store(4095)));
    let (stopped, _) = stop(&[(T0, NEG1)], &[sw(T1, T0, 0)]);
    assert_eq!(stopped, Err(Fault::Store(NEG1)));
}

#[test]
fn a_jump_to_an_address_not_a_multiple_of_four_stops_the_machine() {
    // The fault is the jump's own: pc stays on it and nothing is linked.
    let (stopped, m) = stop(&[], &[jal(RA, 6)]);
    assert_eq!(
        (stopped, m.pc, m.regs[RA]),
        (Err(Fault::Misaligned(6)), 0, 0)
    );
    // JALR clears bit 0 only: 7 becomes 6.
    let (stopped, m) = stop(&[(T0, 7)], &[jalr(RA, T0, 0)]);
    assert_eq!(
        (stopped, m.pc, m.regs[RA]),
        (Err(Fault::Misaligned(6)), 0, 0)
    );
    // A branch faults only when it is taken.
    let (stopped, m) = stop(&[(T0, 1)], &[beq(T0, ZERO, 6), bne(T0, ZERO, 6)]);
    assert_eq!((stopped, m.pc), (Err(Fault::Misaligned(10)), 4));
}

#[test]
fn a_runaway_program_stops_at_the_step_limit() {
    let mut m = machine(&[addi(T0, T0, 1), jal(ZERO, -4)]);
    assert_eq!(m.run(&mut Io::default(), 1000), Err(Fault::Limit));
    assert_eq!(m.regs[T0], 500);
    // The limit counts instructions: two are enough for two.
    let mut m = machine(&[addi(T0, T0, 1), EBREAK]);
    assert_eq!(m.run(&mut Io::default(), 1), Err(Fault::Limit));
    assert_eq!(m.run(&mut Io::default(), 1), Ok(Halt::Break));
}

#[test]
fn no_program_makes_the_machine_panic() {
    // 2,000 programs of seeded noise under real opcodes, with noise in the registers.
    let opcodes = [
        0x37, 0x17, 0x6f, 0x67, 0x63, 0x03, 0x23, 0x13, 0x33, 0x0f, 0x73,
    ];
    let mut seed = 1u64;
    let mut noise = move || {
        // Knuth's 64-bit linear congruential generator; the high half is the good one.
        seed = seed
            .wrapping_mul(6364136223846793005)
            .wrapping_add(1442695040888963407);
        (seed >> 32) as u32
    };
    for _ in 0..2000 {
        let mut m = Machine::new(256);
        for at in (0..256).step_by(4) {
            let word = (noise() & !0x7f) | opcodes[noise() as usize % opcodes.len()];
            m.mem[at..at + 4].copy_from_slice(&word.to_le_bytes());
        }
        for reg in 1..32 {
            // Half the registers small, so that some addresses are inside memory.
            m.regs[reg] = noise() >> (reg % 2 * 24);
        }
        let _ = m.run(&mut Io::default(), 1000);
        assert_eq!(m.regs[0], 0);
    }
}
