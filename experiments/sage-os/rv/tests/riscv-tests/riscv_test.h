// The environment the official tests are written against, for the rv machine: the upstream
// one needs privileged mode. A test that passes exits with 0, and one that fails exits with
// the number of the case that failed, both through the Linux exit call.
#ifndef RISCV_TEST_H
#define RISCV_TEST_H

#define RVTEST_RV32U
#define RVTEST_RV64U
#define TESTNUM gp
#define RVTEST_CODE_BEGIN .text; .globl _start; _start:
#define RVTEST_CODE_END
#define RVTEST_PASS li a0, 0; li a7, 93; ecall
#define RVTEST_FAIL mv a0, TESTNUM; li a7, 93; ecall
#define RVTEST_DATA_BEGIN
#define RVTEST_DATA_END

#endif
