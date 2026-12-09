#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Package the locally built BYOD artifacts and `magisk/` scripts into a flashable Magisk .zip."""
import argparse
import hashlib
import os
import zipfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXPECTED_MODOS_SF_SHA1 = "34728ae28b3f23a32d765f8167797ddd4d096114"
EXPECTED_30BC_BIT_SHA1 = "eb16a170066372866df4a0d9b42c27cf978b8850"

UPDATE_BINARY = """#!/sbin/sh
umask 022
ui_print() { echo "$1"; }
require_new_magisk() { ui_print "Please install Magisk v20.4+"; exit 1; }
OUTFD=$2
ZIPFILE=$3
mount /data 2>/dev/null
[ -f /data/adb/magisk/util_functions.sh ] || require_new_magisk
. /data/adb/magisk/util_functions.sh
install_module
exit 0
"""

UPDATER_SCRIPT = "#MAGISK\n"


def read_lf_bytes(path: str) -> bytes:
    data = open(path, "rb").read().replace(b"\r\n", b"\n")
    assert b"\r" not in data, f"CR byte found in {path}"
    return data


def main():
    ap = argparse.ArgumentParser(description="Package tabxc-lowlatency-v1.2-4.3.1.zip from local BYOD build_out/.")
    ap.add_argument("--build-dir", default=os.path.join(REPO_ROOT, "build_out"))
    ap.add_argument("--output", default=os.path.join(REPO_ROOT, "build_out", "tabxc-lowlatency-v1.2-4.3.1.zip"))
    args = ap.parse_args()

    sf_path = os.path.join(args.build_dir, "surfaceflinger_modos")
    bit_path = os.path.join(args.build_dir, "a1_30hz_divbc_sram.bit")
    ko_path = os.path.join(args.build_dir, "tcon_sram_load.ko")

    for req in (sf_path, bit_path, ko_path):
        if not os.path.isfile(req):
            raise FileNotFoundError(
                f"Missing required locally built artifact: {req}\n"
                "Run patch_surfaceflinger.py, build_tcon_sram_bitstream.py, and kernel_module/build_ko.sh first."
            )

    assert hashlib.sha1(open(sf_path, "rb").read()).hexdigest() == EXPECTED_MODOS_SF_SHA1
    assert hashlib.sha1(open(bit_path, "rb").read()).hexdigest() == EXPECTED_30BC_BIT_SHA1

    magisk_dir = os.path.join(REPO_ROOT, "magisk")
    entries: list[tuple[str, bytes, int]] = [
        ("META-INF/com/google/android/update-binary", UPDATE_BINARY.replace("\r\n", "\n").encode("utf-8"), 0o100755),
        ("META-INF/com/google/android/updater-script", UPDATER_SCRIPT.encode("utf-8"), 0o100755),
        ("module.prop", read_lf_bytes(os.path.join(magisk_dir, "module.prop")), 0o100644),
        ("system.prop", read_lf_bytes(os.path.join(magisk_dir, "system.prop")), 0o100644),
        ("post-fs-data.sh", read_lf_bytes(os.path.join(magisk_dir, "post-fs-data.sh")), 0o100755),
        ("service.sh", read_lf_bytes(os.path.join(magisk_dir, "service.sh")), 0o100755),
        ("tcon_sram_load.ko", open(ko_path, "rb").read(), 0o100644),
        ("a1_30hz_divbc_sram.bit", open(bit_path, "rb").read(), 0o100644),
        ("surfaceflinger_modos", open(sf_path, "rb").read(), 0o100755),
    ]

    os.makedirs(os.path.dirname(args.output), exist_ok=True)
    with zipfile.ZipFile(args.output, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arc, payload, mode in entries:
            zi = zipfile.ZipInfo(arc)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = (mode << 16)
            zf.writestr(zi, payload)

    z_sha1 = hashlib.sha1(open(args.output, "rb").read()).hexdigest()
    print(f"Built Magisk zip: {args.output} ({os.path.getsize(args.output)} B, sha1={z_sha1})")


if __name__ == "__main__":
    main()
