#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Clean-room FDT patcher for Boox Tab X C FW 4.3.1 `dtbo_b` partition image.

Patches the user's own stock `dtbo_b.img` (SHA-1: 5c7e52d51e031220a27c9d01850416bad7ffb81d):
  1. Sets `qcom,mdss-dsi-v-front-porch = 976` across all 3 DTB entries
     (1.340 Gbps/lane MIPI D-PHY fast scanout: active 3200x2400 pixels transfer in 35.4 ms
     instead of 49.6 ms while preserving the 50.000 ms / 20.00 Hz frame period).
  2. Replaces `epdc-a2-enhance-default-7t` -> `epdc-a2-enhance-default-4t` in-place so
     the kernel selects `AUTO_MODE_CTRL = 0x04` (4T = 40 ms crisp hybrid drive) by default.
  3. Recomputes the unsigned AVB0 SHA-256 hash descriptor at 0x183000.
"""
import argparse
import hashlib
import os
import struct

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXPECTED_STOCK_DTBO_SHA1 = "5c7e52d51e031220a27c9d01850416bad7ffb81d"
EXPECTED_PATCHED_VFP976_SHA1 = "782564ef09a5e50bb9b6a78143466f92d237168b"

FDT_MAGIC = 0xD00DFEED
FDT_BEGIN_NODE = 1
FDT_END_NODE = 2
FDT_PROP = 3
FDT_NOP = 4
FDT_END = 9


def walk_and_patch_vfp(buf: bytearray, base: int, sz: int, new_vfp: int | None = None) -> dict:
    magic, totalsize, off_struct, off_strings = struct.unpack_from(">4I", buf, base)
    assert magic == FDT_MAGIC and totalsize == sz, f"Invalid FDT header at {base:#x}"
    p = off_struct
    stack: list[str] = []
    found: dict[str, int] = {}

    while p < sz:
        tok = struct.unpack_from(">I", buf, base + p)[0]
        if tok == FDT_BEGIN_NODE:
            p += 4
            e = buf.index(b"\0", base + p) - base
            stack.append(buf[base + p : base + e].decode("latin1"))
            p = (e + 4) & ~3
        elif tok == FDT_END_NODE:
            p += 4
            stack.pop()
        elif tok == FDT_PROP:
            plen, nameoff = struct.unpack_from(">II", buf, base + p + 4)
            vs = p + 12
            pe = (vs + plen + 3) & ~3
            so = base + off_strings + nameoff
            pname = buf[so : buf.index(b"\0", so)].decode("latin1")
            path = "/".join(stack)
            if "qcom,mdss_dsi_sharp_4k_dsc_video/qcom,mdss-dsi-display-timings/timing@0" in path:
                if pname == "qcom,mdss-dsi-v-front-porch":
                    assert plen == 4
                    found["vfp"] = struct.unpack_from(">I", buf, base + vs)[0]
                    if new_vfp is not None:
                        struct.pack_into(">I", buf, base + vs, new_vfp)
                elif pname == "qcom,mdss-dsi-panel-framerate":
                    found["fps"] = struct.unpack_from(">I", buf, base + vs)[0]
            p = pe
        elif tok == FDT_NOP:
            p += 4
        elif tok == FDT_END:
            return found
        else:
            raise ValueError(f"Unknown FDT token {tok:#x}")
    raise ValueError("Missing FDT_END")


def patch_7t_to_4t_in_dtb(buf: bytearray, base: int, sz: int) -> int:
    magic, totalsize, _, off_strings, _, _, _, _, sz_strings, _ = struct.unpack_from(">10I", buf, base)
    assert magic == FDT_MAGIC and totalsize == sz
    s_start = base + off_strings
    s_end = s_start + sz_strings
    target = b"\x00epdc-a2-enhance-default-7t\x00"
    repl = b"\x00epdc-a2-enhance-default-4t\x00"
    cnt = 0
    pos = s_start - 1
    while True:
        idx = buf.find(target, pos, s_end + 1)
        if idx < 0:
            break
        buf[idx : idx + len(target)] = repl
        cnt += 1
        pos = idx + len(repl) - 1
    assert cnt == 1, f"Expected 1 epdc-a2-enhance-default-7t hit in DTB @{base:#x}, got {cnt}"
    return cnt


def update_avb_hash(raw: bytes, buf: bytearray):
    avb_off = 0x183000
    magic, _, _, auth_sz, _, alg = struct.unpack_from(">4sIIQQI", buf, avb_off)
    assert magic == b"AVB0" and auth_sz == 0 and alg == 0
    aux_off = avb_off + 256
    tag, _, img_sz, hash_alg, pn_len, salt_len, dig_len, _ = struct.unpack_from(">QQQ32sIIII", buf, aux_off)
    assert tag == 2 and hash_alg.rstrip(b"\0") == b"sha256" and dig_len == 32
    off = aux_off + 132 + pn_len
    salt = bytes(buf[off : off + salt_len])
    off += salt_len
    stored_old = bytes(buf[off : off + dig_len])
    assert stored_old == hashlib.sha256(salt + raw[:img_sz]).digest(), "Stock AVB0 SHA-256 mismatch"
    buf[off : off + dig_len] = hashlib.sha256(salt + bytes(buf[:img_sz])).digest()


def main():
    ap = argparse.ArgumentParser(description="Patch stock Tab X C 4.3.1 dtbo_b for 20Hz VFP=976 fast scanout + 4T.")
    ap.add_argument("--input", default=os.path.join(REPO_ROOT, "vendor_input", "dtbo_b.img"))
    ap.add_argument("--output", default=os.path.join(REPO_ROOT, "build_out", "dtbo_b_20hz_vfp976_4t_4.3.1.img"))
    ap.add_argument("--vfp", type=int, default=976)
    args = ap.parse_args()

    raw = open(args.input, "rb").read()
    in_sha1 = hashlib.sha1(raw).hexdigest()
    assert in_sha1 == EXPECTED_STOCK_DTBO_SHA1, (
        f"Stock dtbo_b SHA-1 mismatch: got {in_sha1}, expected {EXPECTED_STOCK_DTBO_SHA1}"
    )

    buf = bytearray(raw)
    magic, _, _, entry_sz, entry_cnt, entries_off, _, _ = struct.unpack_from(">8I", buf, 0)
    assert magic == 0xD7B7AB1E and entry_cnt == 3
    for i in range(entry_cnt):
        dsz, doff = struct.unpack_from(">2I", buf, entries_off + i * entry_sz)
        before = walk_and_patch_vfp(buf, doff, dsz, new_vfp=args.vfp)
        patch_7t_to_4t_in_dtb(buf, doff, dsz)
        after = walk_and_patch_vfp(buf, doff, dsz, new_vfp=None)
        assert after["fps"] == 20 and after["vfp"] == args.vfp
        print(f"DTB #{i} @{doff:#x}: {before} -> {after} (7t->4t)")

    update_avb_hash(raw, buf)
    os.makedirs(os.path.dirname(args.output), exist_ok=True)
    open(args.output, "wb").write(buf)
    out_sha1 = hashlib.sha1(buf).hexdigest()
    if args.vfp == 976:
        assert out_sha1 == EXPECTED_PATCHED_VFP976_SHA1, f"Unexpected output SHA-1: {out_sha1}"
    print(f"Wrote {args.output} ({len(buf)} B, sha1={out_sha1})")


if __name__ == "__main__":
    main()
