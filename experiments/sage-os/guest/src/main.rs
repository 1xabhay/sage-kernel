//! sage-core as a bare RV32IM program, for the `rv` machine (or `qemu-riscv32`): no
//! operating system, no standard library, three Linux calls.
//!
//! One request per run. It reads descriptor 0 to its end, takes those bytes as one JSON
//! request (`sage_core::call`), writes the JSON answer to descriptor 1 and exits with 0.
//! A panic writes a short line to descriptor 2 and exits with 1. The journal is in the
//! request, so a run keeps nothing: the next request starts a fresh machine.
//!
//! On any other target this is an empty program, so the workspace builds and tests as before.
#![cfg_attr(target_os = "none", no_std, no_main)]

#[cfg(not(target_os = "none"))]
fn main() {}

#[cfg(target_os = "none")]
mod bare {
    extern crate alloc;

    use alloc::vec::Vec;
    use core::alloc::{GlobalAlloc, Layout};
    use core::arch::{asm, naked_asm};
    use core::ptr::addr_of_mut;

    /// Measured (rv/tests/guest.rs fills it and counts what a run leaves alone): no request of
    /// the vectors or of the simulator's histories used more than 9,688 bytes, so this is
    /// about 27 times that. An overrun is not caught.
    const STACK: usize = 256 << 10;
    /// Nothing is ever freed, so this bounds what one request may allocate in all. Measured
    /// over the ten vectors (rv/tests/guest.rs): the dearest request, 09-summary's last
    /// prompt, used 59,271 bytes, so this is about 17 times that.
    // ponytail: a bump allocator; reuse freed blocks if a journal ever needs more than this.
    const ARENA: usize = 1 << 20;

    static mut STACK_BYTES: [u8; STACK] = [0; STACK];
    static mut ARENA_BYTES: [u8; ARENA] = [0; ARENA];
    /// Bytes of the arena handed out so far.
    static mut USED: usize = 0;

    /// The machine starts here with every register zero: the stack pointer goes to the top
    /// of the stack (it grows down), then Rust takes over.
    #[unsafe(naked)]
    #[unsafe(no_mangle)]
    extern "C" fn _start() -> ! {
        naked_asm!(
            "la sp, {stack}",
            "li t0, {size}",
            "add sp, sp, t0",
            "j {main}",
            stack = sym STACK_BYTES,
            size = const STACK,
            main = sym main,
        )
    }

    extern "C" fn main() -> ! {
        let (mut request, mut chunk) = (Vec::new(), [0; 4096]);
        loop {
            let n = call(63, 0, chunk.as_mut_ptr() as usize, chunk.len());
            if n <= 0 {
                break;
            }
            request.extend_from_slice(&chunk[..n as usize]);
        }
        write(1, sage_core::call(&request).as_bytes());
        exit(0)
    }

    /// A Linux call: its number in a7, three arguments, the answer in a0.
    fn call(number: usize, a0: usize, a1: usize, a2: usize) -> isize {
        let answer: isize;
        unsafe {
            asm!("ecall", in("a7") number, inlateout("a0") a0 => answer, in("a1") a1, in("a2") a2);
        }
        answer
    }

    fn write(fd: usize, mut bytes: &[u8]) {
        while !bytes.is_empty() {
            let n = call(64, fd, bytes.as_ptr() as usize, bytes.len());
            if n <= 0 {
                exit(1);
            }
            bytes = &bytes[n as usize..];
        }
    }

    /// Exits with `status`. a1 carries the arena bytes used, for whoever measures: Linux ignores it.
    fn exit(status: usize) -> ! {
        call(93, status, unsafe { USED }, 0);
        loop {}
    }

    struct Bump;

    #[global_allocator]
    static ALLOCATOR: Bump = Bump;

    // One thread and no interrupts, so nothing else touches USED.
    unsafe impl GlobalAlloc for Bump {
        unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
            unsafe {
                let base = addr_of_mut!(ARENA_BYTES) as usize;
                let start = (base + USED).next_multiple_of(layout.align()) - base;
                if start + layout.size() > ARENA {
                    return core::ptr::null_mut();
                }
                USED = start + layout.size();
                (base + start) as *mut u8
            }
        }

        unsafe fn dealloc(&self, _: *mut u8, _: Layout) {}
    }

    #[panic_handler]
    fn panic(_: &core::panic::PanicInfo) -> ! {
        write(2, b"sage-guest: panic\n");
        exit(1)
    }
}
