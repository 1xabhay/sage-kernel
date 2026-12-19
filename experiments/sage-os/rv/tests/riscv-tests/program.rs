//! One official test as a program: the preprocessed assembly `RV_TEST` names, and nothing
//! of Rust's but the panic handler it insists on. rustc is the assembler and the linker.
#![no_std]
#![no_main]

core::arch::global_asm!(include_str!(env!("RV_TEST")), options(raw));

#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    loop {}
}
