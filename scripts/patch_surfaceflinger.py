#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Clean-room binary patcher for Boox Tab X C FW 4.3.1 `/system/bin/surfaceflinger`.

Applies two surgical in-place modifications to the user's own stock binary
(SHA-1: 7e6be0da099cba4056de680a2e2334a1228cb9b9):
  1. Redirects `SkiaGLRenderEngine` Slot 1 (`GET_COLOR_TYPE == 1`) constructor branch at
     file offset `0x6d4e7c` (`bl 0x6e9a00` -> `bl 0x6e9f44`, word `0x94005432`) so Tab X C
     executes the full 7-uniform `ColorShader2` pipeline instead of the legacy 3-uniform stub.
  2. Replaces the `ColorShader2` SkSL slot at `[0x1ac517, 0x1ad9c9)` (`5,298` bytes) with our
     clean-room 1-tap branchless Modos v4 Kaleido 3 shader (`shaders/modos_kaleido3_v4.sksl`).
"""
import argparse
import hashlib
import os
import struct

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXPECTED_STOCK_SF_SHA1 = "7e6be0da099cba4056de680a2e2334a1228cb9b9"
EXPECTED_MODOS_SF_SHA1 = "34728ae28b3f23a32d765f8167797ddd4d096114"

SHADER_OFFSET = 0x1AC517
SHADER_MAX_LEN = 5298  # 0x1ad9c9 - 0x1ac517
BL_OFFSET = 0x6D4E7C
OLD_BL_INSN = 0x940052E1  # bl 0x6e9a00 (ColorShader1)
NEW_BL_INSN = 0x94005432  # bl 0x6e9f44 (ColorShader2)


def load_sksl_payload(sksl_path: str) -> bytes:
    raw_text = open(sksl_path, "r", encoding="utf-8").read().replace("\r\n", "\n")
    body_lines = [ln for ln in raw_text.splitlines() if not ln.lstrip().startswith("//")]
    compact = ("\n" + "\n".join(body_lines).strip() + "\n").replace("    ", " ")
    payload = compact.encode("ascii")
    assert len(payload) <= SHADER_MAX_LEN, f"SkSL too long: {len(payload)} > {SHADER_MAX_LEN}"
    return payload


def main():
    ap = argparse.ArgumentParser(description="Patch stock Tab X C 4.3.1 surfaceflinger with Modos v4 Kaleido 3 SkSL.")
    ap.add_argument("--input", default=os.path.join(REPO_ROOT, "vendor_input", "surfaceflinger"))
    ap.add_argument("--shader", default=os.path.join(REPO_ROOT, "shaders", "modos_kaleido3_v4.sksl"))
    ap.add_argument("--output", default=os.path.join(REPO_ROOT, "build_out", "surfaceflinger_modos"))
    args = ap.parse_args()

    orig = open(args.input, "rb").read()
    in_sha1 = hashlib.sha1(orig).hexdigest()
    assert in_sha1 == EXPECTED_STOCK_SF_SHA1, (
        f"Stock surfaceflinger SHA-1 mismatch: got {in_sha1}, expected {EXPECTED_STOCK_SF_SHA1}"
    )
    assert orig[SHADER_OFFSET + SHADER_MAX_LEN] == 0, "Expected null terminator at 0x1ad9c9"

    old_insn = struct.unpack_from("<I", orig, BL_OFFSET)[0]
    assert old_insn == OLD_BL_INSN, f"Unexpected ARM64 instruction at {BL_OFFSET:#x}: {old_insn:#x}"

    sksl_bytes = load_sksl_payload(args.shader)
    padded = sksl_bytes + (b"\x00" * (SHADER_MAX_LEN - len(sksl_bytes)))

    patched = bytearray(orig)
    patched[SHADER_OFFSET : SHADER_OFFSET + SHADER_MAX_LEN] = padded
    struct.pack_into("<I", patched, BL_OFFSET, NEW_BL_INSN)

    out_sha1 = hashlib.sha1(patched).hexdigest()
    assert out_sha1 == EXPECTED_MODOS_SF_SHA1, f"Unexpected patched SHA-1: {out_sha1}"

    os.makedirs(os.path.dirname(args.output), exist_ok=True)
    open(args.output, "wb").write(patched)
    print(f"Wrote {args.output} ({len(patched)} B, sksl={len(sksl_bytes)} B, sha1={out_sha1})")


if __name__ == "__main__":
    main()
