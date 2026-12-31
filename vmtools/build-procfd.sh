#!/bin/sh
# Rebuild procfd-<cpu>.so after editing procfd.c (commit the binaries: VMs have no compiler).
# Needs gcc and, for ARM, aarch64-linux-gnu-gcc (apt install gcc-aarch64-linux-gnu).
set -e
cd "$(dirname "$0")"
FLAGS="-O2 -fPIC -shared -nostdlib -ffreestanding -fno-stack-protector -s -Wl,--build-id=none"
${CC_X86_64:-gcc} $FLAGS -o procfd-x86_64.so procfd.c
${CC_AARCH64:-aarch64-linux-gnu-gcc} $FLAGS -o procfd-aarch64.so procfd.c
