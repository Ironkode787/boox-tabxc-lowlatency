#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Pull the user's own stock FW 4.3.1 inputs from a connected rooted Boox Tab X C via ADB.

All pulled vendor files are stored strictly inside `vendor_input/` (gitignored) so
no proprietary binaries are ever tracked by Git.
"""
import argparse
import hashlib
import os
import subprocess
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXPECTED_STOCK_SF_SHA1 = "7e6be0da099cba4056de680a2e2334a1228cb9b9"
EXPECTED_STOCK_DTBO_SHA1 = "5c7e52d51e031220a27c9d01850416bad7ffb81d"


def adb_cmd(adb: str, serial: str | None, args: list[str]) -> list[str]:
    cmd = [adb]
    if serial:
        cmd.extend(["-s", serial])
    cmd.extend(args)
    return cmd


def run_root_sh(adb: str, serial: str | None, script: str) -> bytes:
    payload = script.replace("\r\n", "\n").encode("utf-8")
    return subprocess.check_output(adb_cmd(adb, serial, ["shell", "su -c sh"]), input=payload)


def main():
    ap = argparse.ArgumentParser(description="Extract BYOD firmware inputs from a rooted Boox Tab X C (FW 4.3.1).")
    ap.add_argument("--adb", default="adb", help="Path to adb executable")
    ap.add_argument("--serial", default=None, help="Optional ADB device serial")
    ap.add_argument("--out", default=os.path.join(REPO_ROOT, "vendor_input"), help="Local gitignored output folder")
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    ko_out = os.path.join(args.out, "vendor_modules")
    os.makedirs(ko_out, exist_ok=True)

    inc = run_root_sh(args.adb, args.serial, "getprop ro.build.version.onyxincremental").decode().strip()
    model = run_root_sh(args.adb, args.serial, "getprop ro.product.model").decode().strip()
    print(f"Connected device: model={model}, onyxincremental={inc}")
    if model != "TabXC" or inc != "59":
        sys.exit(f"ABORT: Expected Boox TabXC on FW 4.3.1 (onyxincremental=59), got {model} / {inc}")

    # Stage boot_b, dtbo_b, stock surfaceflinger (from Magisk mirror if overlaid), and /proc/config.gz
    run_root_sh(
        args.adb,
        args.serial,
        r"""
        mkdir -p /data/local/tmp/tabxc_extract
        dd if=/dev/block/by-name/boot_b of=/data/local/tmp/tabxc_extract/boot_b.img bs=4096 2>/dev/null
        dd if=/dev/block/by-name/dtbo_b of=/data/local/tmp/tabxc_extract/dtbo_b_current.img bs=4096 2>/dev/null
        zcat /proc/config.gz > /data/local/tmp/tabxc_extract/kconfig.txt
        if [ -f /sbin/.magisk/mirror/system/bin/surfaceflinger ]; then
            cp /sbin/.magisk/mirror/system/bin/surfaceflinger /data/local/tmp/tabxc_extract/surfaceflinger
        elif [ -f /debug_ramdisk/.magisk/mirror/system/bin/surfaceflinger ]; then
            cp /debug_ramdisk/.magisk/mirror/system/bin/surfaceflinger /data/local/tmp/tabxc_extract/surfaceflinger
        else
            cp /system/bin/surfaceflinger /data/local/tmp/tabxc_extract/surfaceflinger
        fi
        chmod 0644 /data/local/tmp/tabxc_extract/*
        """,
    )

    for remote_name, local_name in [
        ("boot_b.img", "boot_b.img"),
        ("dtbo_b_current.img", "dtbo_b.img"),
        ("kconfig.txt", "kconfig.txt"),
        ("surfaceflinger", "surfaceflinger"),
    ]:
        dst = os.path.join(args.out, local_name)
        subprocess.check_call(adb_cmd(args.adb, args.serial, ["pull", f"/data/local/tmp/tabxc_extract/{remote_name}", dst]))

    subprocess.check_call(adb_cmd(args.adb, args.serial, ["pull", "/vendor/lib/modules/.", ko_out]))
    run_root_sh(args.adb, args.serial, "rm -rf /data/local/tmp/tabxc_extract")

    sf_sha1 = hashlib.sha1(open(os.path.join(args.out, "surfaceflinger"), "rb").read()).hexdigest()
    dtbo_sha1 = hashlib.sha1(open(os.path.join(args.out, "dtbo_b.img"), "rb").read()).hexdigest()
    print(f"Pulled surfaceflinger SHA-1: {sf_sha1}")
    print(f"Pulled dtbo_b.img     SHA-1: {dtbo_sha1}")

    if sf_sha1 != EXPECTED_STOCK_SF_SHA1:
        print(
            f"NOTE: Pulled surfaceflinger ({sf_sha1}) is already patched (expected stock {EXPECTED_STOCK_SF_SHA1}).\n"
            "If rebuilding from stock, temporarily unmount /system/bin/surfaceflinger before pulling."
        )
    if dtbo_sha1 != EXPECTED_STOCK_DTBO_SHA1:
        print(
            f"NOTE: Pulled dtbo_b.img ({dtbo_sha1}) differs from stock ({EXPECTED_STOCK_DTBO_SHA1}) "
            "(likely already flashed with the 20Hz VFP=976 4T patch)."
        )


if __name__ == "__main__":
    main()
