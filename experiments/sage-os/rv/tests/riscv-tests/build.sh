#!/bin/sh
# Builds the official instruction tests for the rv machine: rv32ui and rv32um from the
# riscv-tests checkout in $1, one ELF file each in the folder $2 (rv/tests/official.rs runs them).
# gcc only expands the macros, with riscv_test.h from this folder; rustc assembles and links.
set -eu
here=$(dirname "$0")
rm -rf "$2" && mkdir -p "$2"
for source in "$1"/isa/rv32ui/*.S "$1"/isa/rv32um/*.S; do
  name=$(basename "$(dirname "$source")")-$(basename "$source" .S)
  gcc -E -P -undef -x assembler-with-cpp -D__riscv_xlen=32 -I"$here" -I"$1/isa/macros/scalar" \
    "$source" -o "$2/$name.s"
  RV_TEST="$2/$name.s" rustc --edition 2024 --target riscv32im-unknown-none-elf -C panic=abort \
    -o "$2/$name" "$here/program.rs"
done
