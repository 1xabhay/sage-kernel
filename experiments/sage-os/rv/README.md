# rv

A RISC-V machine in about 260 lines of Rust: RV32IM, user mode only. It is the first step
of running the Sage core on a real instruction set: the core runs in it as a guest
(`../guest`), and nothing else in the experiment uses it yet.

```rust
let mut m = rv::load_elf(1 << 20, &file).unwrap();   // or Machine::new(size) and fill m.mem
match m.run(&mut host, 1_000_000) {
    Ok(Halt::Exit(status)) => ..,   // the exit call
    Ok(Halt::Break) => ..,          // EBREAK
    Err(fault) => ..,               // it cannot go on; m.pc is the instruction at fault
}
```

**The machine.** `Machine { regs, pc, mem }`: 32 registers, a program counter and flat
little-endian memory in a `Vec<u8>`, where address 0 is `mem[0]`. `step` runs one
instruction. It has the 40 instructions of RV32I and the 8 of RV32M; FENCE does nothing
and EBREAK halts. The crate is `no_std` with `alloc` and has no dependencies, because a
later step compiles it for RV32IM and runs it inside itself.

**The three calls.** ECALL takes the Linux call number in a7 and its arguments in a0 to
a2, so a guest that runs here also runs under `qemu-riscv32`:

| a7 | call | a0, a1, a2 | returns in a0 |
|---|---|---|---|
| 63 | read | descriptor, buffer address, length | bytes read; 0 at the end of input |
| 64 | write | descriptor, buffer address, length | bytes written |
| 93 | exit | status | nothing: the machine halts with `Halt::Exit(status)` |

The machine finds the buffer in memory and the host moves the bytes, through the two
methods of the `Host` trait. A host returns a negative Linux errno for what it refuses
(-9, EBADF, for a descriptor it does not have), and the guest reads that in a0.

**Faults.** No guest program makes the machine panic. It stops with a `Fault` that says
why: `Illegal(word)`, `Fetch(addr)`, `Load(addr)`, `Store(addr)` for an access outside
memory, `Misaligned(target)`, `Call(number)` for any other environment call, and `Limit`
when `run` has used its step limit. The instruction at fault changes nothing.

**Choices the specification leaves open.**

- A jump or taken branch to an address that is not a multiple of four is a fault at the
  jump, as the specification requires of a machine without compressed instructions.
- Loads and stores may be at any alignment, as they may in a Linux user program.
- A call whose buffer is outside memory is a fault. Linux would return EFAULT; here a
  wild pointer is a bug to stop at.

**What it lacks, on purpose.** Privileged mode, interrupts and timers, an MMU or any
memory protection (a program can overwrite itself), and the compressed, atomic, float
and CSR instructions: each is `Illegal`. The ELF loader reads program headers only; it
does not relocate, and it leaves the stack pointer at 0 for the guest to set.

**Tests.** `make test` from the experiment's folder runs them in Docker with everything
else. `rv/tests/` has one test for each instruction (`rv32i.rs`, `rv32m.rs`), the calls
and every fault (`stops.rs`), and a hand-assembled program run from address 0 and from a
hand-built ELF file (`hello.rs`). The programs are assembled by the small encoder in
`tests/common/mod.rs`, which is itself checked against encodings worked out by hand
from the specification's format tables.

**Checked against.** Three references that are not this crate, each in `make test`:

- The official instruction tests (`official.rs`): the 43 `rv32ui` and 8 `rv32um` programs
  of [riscv-tests](https://github.com/riscv-software-src/riscv-tests) at commit `61d7d48`,
  fetched as source into the test image (`../Dockerfile.test`) with a checksum and built
  on every run by `tests/riscv-tests/build.sh`. There is no RISC-V compiler: the image's
  gcc expands the macros and rustc assembles and links. `riscv_test.h` there replaces
  the upstream environment, which needs privileged mode. 50 pass. `fence_i` stops at
  FENCE.I, which is the Zifencei extension and illegal here.
- QEMU (`guest.rs`): `qemu-riscv32` 7.2 runs the same guest file, sage-core built for
  bare RV32IM (`../guest`), on every request of the ten golden vectors. Its output and
  exit status must be this machine's, and both must be the bytes the core answers natively.
- The simulator's histories (`guest.rs`): every input of a seed's history
  (`../core/tests/sim.rs`), and the prompt of every turn it leaves thinking, answered in
  the machine and natively, byte for byte. `make test` runs 5 seeds of 200 inputs and
  `make histories` 100.

**Measured** on 2026-12-13 (Mac, Colima) by `make histories`, 100 seeds: 35,267 requests
and 70.3 billion instructions, every answer the same, at 217 million instructions a
second (8 million unoptimised, so the tests build this crate optimised). The dearest
request took 5,067,872 instructions and 463,482 bytes of the guest's 1 MiB arena, which
never frees. No request used more than 9,688 bytes of its 256 KiB stack.
