#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Generate expected.h and Module.symvers locally from the user's own pulled Tab X C files.

Inputs (pulled from user's own tablet into vendor_input/):
  - vendor_input/boot_b.img         (to decompress the running FW 4.3.1 kernel Image)
  - vendor_input/vendor_modules/*.ko (to extract MODVERSIONS symbol CRCs for Module.symvers)

Outputs (written into build_out/kbuild_inputs/, gitignored):
  - build_out/kbuild_inputs/expected.h
  - build_out/kbuild_inputs/Module.symvers
"""
import glob
import os
import struct
import sys
import zlib

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE_VA = 0xFFFFFF8008080000
NCODE = 64

FUNCS = [
    ("lfe5u_flash_read_vcom", 0xFFFFFF80085FF288),
    ("lfe5u_read_reg", 0xFFFFFF80085FF460),
    ("lfe5u_write_reg", 0xFFFFFF80085FFE68),
    ("lfe5u_spi_slave_switch", 0xFFFFFF8008602CD0),
    ("lfe5u_verity_cfg", 0xFFFFFF8008604378),
    ("spi_geni_set_cs_valid_hold", 0xFFFFFF800897D460),
]
DATA_SYMS = [
    ("g_lfe5u", 0xFFFFFF800B4E70F0),
]


def extract_kernel_image(boot_img_path: str) -> bytes:
    b = open(boot_img_path, "rb").read()
    assert b[:8] == b"ANDROID!", f"Not an Android boot image: {boot_img_path}"
    ksz = struct.unpack_from("<I", b, 8)[0]
    pg = struct.unpack_from("<I", b, 36)[0]
    k = b[pg : pg + ksz]
    return zlib.decompressobj(16 + 15).decompress(k) if k[:2] == b"\x1f\x8b" else k


def extract_ko_crcs(ko_dir: str) -> dict[str, int]:
    all_crcs: dict[str, int] = {}
    for p in sorted(glob.glob(os.path.join(ko_dir, "*.ko"))):
        d = open(p, "rb").read()
        e_shoff = struct.unpack_from("<Q", d, 0x28)[0]
        e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", d, 0x3A)
        sh = [struct.unpack_from("<IIQQQQIIQQ", d, e_shoff + i * e_shentsize) for i in range(e_shnum)]
        so = sh[e_shstrndx][4]
        for s in sh:
            nm = d[so + s[0] : d.index(b"\0", so + s[0])].decode("ascii", "replace")
            if nm == "__versions":
                off, size = s[4], s[5]
                for i in range(0, size, 64):
                    crc = struct.unpack_from("<Q", d, off + i)[0]
                    sym = d[off + i + 8 : off + i + 64].split(b"\0", 1)[0].decode("ascii")
                    if sym:
                        all_crcs[sym] = crc
    return all_crcs


def main():
    boot_path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(REPO_ROOT, "vendor_input", "boot_b.img")
    ko_dir = sys.argv[2] if len(sys.argv) > 2 else os.path.join(REPO_ROOT, "vendor_input", "vendor_modules")
    out_dir = sys.argv[3] if len(sys.argv) > 3 else os.path.join(REPO_ROOT, "build_out", "kbuild_inputs")
    os.makedirs(out_dir, exist_ok=True)

    img = extract_kernel_image(boot_path)
    lines = [
        "/* Auto-generated locally from user's own FW 4.3.1 kernel Image - do not commit */",
        f"#define IMG_SLIDE_REF 0x{FUNCS[0][1]:x}UL",
        f"#define NCODE {NCODE}",
        "struct ksym { const char *name; unsigned long img; int is_code; u8 code[NCODE]; unsigned long rt; };",
        "static struct ksym ksyms[] = {",
    ]
    for name, addr in FUNCS:
        chunk = img[addr - BASE_VA : addr - BASE_VA + NCODE]
        hex_bytes = ", ".join(f"0x{x:02x}" for x in chunk)
        lines.append(f'  {{ "{name}", 0x{addr:x}UL, 1, {{ {hex_bytes} }} }},')
    for name, addr in DATA_SYMS:
        lines.append(f'  {{ "{name}", 0x{addr:x}UL, 0, {{ 0 }} }},')
    lines.append("};")
    lines.append("enum { K_READ_VCOM, K_READ_REG, K_WRITE_REG, K_SLAVE_SWITCH, K_VERITY_CFG, K_CS_HOLD, K_G_LFE5U, K_COUNT };")

    exp_path = os.path.join(out_dir, "expected.h")
    with open(exp_path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")

    crcs = extract_ko_crcs(ko_dir)
    assert crcs, f"No .ko symbol CRCs found in {ko_dir}"
    symvers_path = os.path.join(out_dir, "Module.symvers")
    with open(symvers_path, "w", encoding="utf-8", newline="\n") as f:
        for sym, crc in sorted(crcs.items()):
            f.write(f"0x{crc:08x}\t{sym}\tvmlinux\tEXPORT_SYMBOL\n")

    print(f"Generated {exp_path} and {symvers_path} ({len(crcs)} kernel symbol CRCs)")


if __name__ == "__main__":
    main()
