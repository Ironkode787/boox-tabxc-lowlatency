#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Reproducible Linux / WSL2 cross-compile script for tcon_sram_load.ko (ARM64 Linux 4.14.190).
# Requires: aarch64-linux-gnu-gcc, make, bc, bison, flex, libssl-dev, python3, curl/git.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENDOR_IN="$REPO_ROOT/vendor_input"
OUT_DIR="$REPO_ROOT/build_out"
KBUILD_IN="$OUT_DIR/kbuild_inputs"
WORK_DIR="${LINUX_WORK_DIR:-$HOME/.cache/tabxc-kbuild-4.14.190}"

if [ ! -f "$VENDOR_IN/boot_b.img" ] || [ ! -f "$VENDOR_IN/kconfig.txt" ]; then
    echo "ERROR: Missing $VENDOR_IN/boot_b.img or $VENDOR_IN/kconfig.txt."
    echo "Run: python3 scripts/extract_from_device.py first."
    exit 1
fi

python3 "$REPO_ROOT/kernel_module/gen_build_inputs.py" \
    "$VENDOR_IN/boot_b.img" \
    "$VENDOR_IN/vendor_modules" \
    "$KBUILD_IN"

mkdir -p "$WORK_DIR"
LINUX_SRC="$WORK_DIR/linux-4.14.190"
KOUT="$WORK_DIR/out"

if [ ! -d "$LINUX_SRC" ]; then
    echo "Downloading mainline Linux 4.14.190 kernel headers..."
    curl -L "https://cdn.kernel.org/pub/linux/kernel/v4.x/linux-4.14.190.tar.xz" -o "$WORK_DIR/linux-4.14.190.tar.xz"
    tar -xf "$WORK_DIR/linux-4.14.190.tar.xz" -C "$WORK_DIR"
fi

mkdir -p "$KOUT"
tr -d '\r' < "$VENDOR_IN/kconfig.txt" > "$KOUT/.config"
sed -i 's/^CONFIG_LOCALVERSION=.*/CONFIG_LOCALVERSION="-perf-g246e79805-dirty"/; s/^CONFIG_LOCALVERSION_AUTO=y/# CONFIG_LOCALVERSION_AUTO is not set/' "$KOUT/.config"

export ARCH=arm64
export CROSS_COMPILE=aarch64-linux-gnu-

make -C "$LINUX_SRC" O="$KOUT" HOSTCFLAGS="-fcommon -w" olddefconfig >/dev/null
make -C "$LINUX_SRC" O="$KOUT" HOSTCFLAGS="-fcommon -w" LOCALVERSION= modules_prepare >/dev/null

MOD_STAGE="$WORK_DIR/mod_sram"
rm -rf "$MOD_STAGE"
mkdir -p "$MOD_STAGE"
cp "$REPO_ROOT/kernel_module/Kbuild" "$REPO_ROOT/kernel_module/tcon_sram_load.c" "$KBUILD_IN/expected.h" "$MOD_STAGE/"
cp "$KBUILD_IN/Module.symvers" "$KOUT/Module.symvers"

make -C "$KOUT" M="$MOD_STAGE" HOSTCFLAGS="-fcommon -w" modules
mkdir -p "$OUT_DIR"
cp "$MOD_STAGE/tcon_sram_load.ko" "$OUT_DIR/tcon_sram_load.ko"
echo "Built $OUT_DIR/tcon_sram_load.ko ($(stat -c%s "$OUT_DIR/tcon_sram_load.ko") bytes)"
