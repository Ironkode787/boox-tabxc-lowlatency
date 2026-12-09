#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Clean-room BYOD volatile-SRAM bitstream builder (`a1_30hz_divbc_sram.bit`).

ZERO vendor firmware bytes and ZERO cryptographic keys are stored in this repository:
  - Both the builtin `lfcpnx100_tcon_fw_a1.bin` image and its 32-byte key are extracted
    at build time in RAM directly from the user's own `boot_b.img` kernel partition.
  - Applies ONLY:
      1. Fast-Gray EBR Group 2 (rows 9..26) zero-latency left-alignment across 8 lanes
      2. LRAM0 + LRAM1 351-pair bijection left-alignment (0 orphans, 0 illegal code 7,
         100% factory voltage levels, pulse counts, and DC balance preserved)
      3. PLL `0x0e00` MIPI/FIFO drain scaling (`DIVB: 12 -> 8`, `DIVC: 10 -> 6` = 200 MHz)
         leaving e-ink panel driver PLLs (`0x0e02`, `0x0e04`), DDR3 (`0x0e06`), and VCOM untouched
      4. `USERCODE = '30BC'` + full 17,169 Lattice CRC-16 verification.
"""
import argparse
import hashlib
import os
import re
import struct
import zlib
try:
    from Crypto.Cipher import AES as _PyCryptoAES

    def aes256_cbc_decrypt(key: bytes, iv: bytes, ct: bytes) -> bytes:
        return _PyCryptoAES.new(key, _PyCryptoAES.MODE_CBC, iv).decrypt(ct)

    def aes256_cbc_encrypt(key: bytes, iv: bytes, pt: bytes) -> bytes:
        return _PyCryptoAES.new(key, _PyCryptoAES.MODE_CBC, iv).encrypt(pt)
except ImportError:
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    def aes256_cbc_decrypt(key: bytes, iv: bytes, ct: bytes) -> bytes:
        dec = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
        return dec.update(ct) + dec.finalize()

    def aes256_cbc_encrypt(key: bytes, iv: bytes, pt: bytes) -> bytes:
        enc = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
        return enc.update(pt) + enc.finalize()

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXPECTED_A1_FW_SHA1 = "b50eb25893ef537f60661cb61b70759eb68ca716"
EXPECTED_OUT_30BC_SHA1 = "eb16a170066372866df4a0d9b42c27cf978b8850"
KERNEL_KEY_OFFSET = 0x320CF40

A2_LO_ADDRS = [0x212C0000 + i * 0x40000 for i in range(8)]
A2_HI_ADDRS = [0x212E0000 + i * 0x40000 for i in range(8)]
LRAM_ADDRS = (0x2E200000, 0x2E280000)


def crc16_lattice(data: bytes, init: int = 0) -> int:
    crc = init
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x8005) & 0xFFFF if (crc & 0x8000) else (crc << 1) & 0xFFFF
    return crc


def extract_a1_and_key_from_boot(boot_img_path: str) -> tuple[bytes, bytes]:
    b = open(boot_img_path, "rb").read()
    assert b[:8] == b"ANDROID!", f"Invalid Android boot.img header: {boot_img_path}"
    ksz = struct.unpack_from("<I", b, 8)[0]
    pg = struct.unpack_from("<I", b, 36)[0]
    k = b[pg : pg + ksz]
    img = zlib.decompressobj(16 + 15).decompress(k) if k[:2] == b"\x1f\x8b" else k

    aes_key = img[KERNEL_KEY_OFFSET : KERNEL_KEY_OFFSET + 32]
    assert len(aes_key) == 32, "Failed to locate TCON key in kernel Image"

    text_off = struct.unpack_from("<Q", img, 8)[0]
    base = 0xFFFFFF8008000000 + text_off
    rel: dict[int, int] = {}
    for m in re.finditer(rb"\x03\x04\x00\x00\x00\x00\x00\x00", img):
        o = m.start() - 8
        if o % 8 == 0:
            r_off, _, r_add = struct.unpack_from("<QQq", img, o)
            if 0xFFFFFF8008000000 <= r_off < 0xFFFFFF8010000000:
                rel[r_off] = r_add & ((1 << 64) - 1)

    by_target: dict[int, list[int]] = {}
    for r_off, add in rel.items():
        by_target.setdefault(add, []).append(r_off)

    target_name = b"lfcpnx/lfcpnx100_tcon_fw_a1.bin\x00"
    pos = img.find(target_name)
    assert pos >= 0, "Builtin firmware lfcpnx100_tcon_fw_a1.bin not found in kernel Image"
    nva = base + pos
    for slot in by_target.get(nva, []):
        o = slot + 8 - base
        v = struct.unpack_from("<Q", img, o)[0]
        dva = v if v else rel.get(slot + 8, 0)
        size = struct.unpack_from("<Q", img, slot + 16 - base)[0]
        if 0 < size < 0x2000000 and dva:
            fw_a1 = img[dva - base : dva - base + size]
            return fw_a1, aes_key
    raise RuntimeError("Failed to resolve builtin_fw entry for lfcpnx100_tcon_fw_a1.bin")


def unpack_ebr(data: bytes) -> bytearray:
    out = bytearray()
    for i in range(0, len(data), 5):
        w = int.from_bytes(data[i : i + 5], "big")
        for sh in (30, 20, 10, 0):
            out.append((w >> sh) & 0xFF)
    return out


def pack_ebr(u: bytes) -> bytes:
    assert len(u) == 2048
    out = bytearray()
    for i in range(0, 2048, 4):
        w = (u[i] << 30) | (u[i + 1] << 20) | (u[i + 2] << 10) | u[i + 3]
        out.extend(w.to_bytes(5, "big"))
    return bytes(out)


def left_align_fastgray(lo: bytearray, hi: bytearray) -> int:
    tbl = [[[0] * 16 for _ in range(16)] for _ in range(18)]
    for fi, r in enumerate(range(9, 27)):
        for dst in range(16):
            idx = r * 16 + dst
            bl = lo[idx * 4 : (idx + 1) * 4]
            bh = hi[idx * 4 : (idx + 1) * 4]
            for byte_i in range(4):
                for k in range(4):
                    src = byte_i * 4 + k
                    l = (bl[byte_i] >> (2 * k)) & 3
                    h = (bh[byte_i] >> (2 * k)) & 3
                    tbl[fi][dst][src] = (l << 2) | h

    shifted = 0
    for src in range(16):
        for dst in range(16):
            seq = [tbl[fi][dst][src] for fi in range(18)]
            if not any(seq):
                continue
            lz = 0
            while lz < 18 and seq[lz] == 0:
                lz += 1
            if lz > 0:
                new_seq = seq[lz:] + [0] * lz
                for fi in range(18):
                    tbl[fi][dst][src] = new_seq[fi]
                shifted += 1

    for fi, r in enumerate(range(9, 27)):
        for dst in range(16):
            idx = r * 16 + dst
            bl = bytearray(4)
            bh = bytearray(4)
            for byte_i in range(4):
                vl = 0
                vh = 0
                for k in range(4):
                    src = byte_i * 4 + k
                    code = tbl[fi][dst][src]
                    vl |= ((code >> 2) & 1) << (2 * k)
                    vh |= (code & 3) << (2 * k)
                bl[byte_i] = vl
                bh[byte_i] = vh
            lo[idx * 4 : (idx + 1) * 4] = bl
            hi[idx * 4 : (idx + 1) * 4] = bh
    return shifted


def unpack_lram32(data: bytes) -> list[int]:
    out = []
    for i in range(0, len(data), 5):
        w = int.from_bytes(data[i : i + 5], "big")
        assert ((w >> 2) & 0xFF) == 0
        out.append(((w >> 10) << 2) | (w & 3))
    return out


def pack_lram32(words: list[int]) -> bytes:
    out = bytearray()
    for val32 in words:
        w = ((val32 >> 2) << 10) | (val32 & 3)
        out.extend(w.to_bytes(5, "big"))
    return bytes(out)


def map_hi_to_lo(lid: int, wmod4: int, hi_ni: int) -> int:
    if lid == 1 and wmod4 in (1, 3) and hi_ni in (5, 6, 7):
        return hi_ni
    if hi_ni == 0:
        return 4
    return hi_ni - 1


def left_align_both_lrams_bijection(w0: list[int], w1: list[int]):
    v32 = [w0, w1]
    used_lo = set()
    pairs = []
    for lid in (0, 1):
        for wif in range(64):
            for h_ni in range(8):
                if any(((v32[lid][f * 64 + wif] >> (28 - 4 * h_ni)) >> 2) & 3 for f in range(45)):
                    l_ni = map_hi_to_lo(lid, wif % 4, h_ni)
                    key = (lid, wif, l_ni)
                    assert key not in used_lo
                    used_lo.add(key)
                    pairs.append((lid, wif, h_ni, l_ni))

    for lid in (0, 1):
        for wif in range(64):
            for l_ni in range(8):
                if any((v32[lid][f * 64 + wif] >> (28 - 4 * l_ni)) & 1 for f in range(45)):
                    assert (lid, wif, l_ni) in used_lo

    for fs, fe in [(0, 26), (27, 45)]:
        nf = fe - fs
        expected_after = {}
        for lid, wif, h_ni, l_ni in pairs:
            h_sh = 28 - 4 * h_ni
            l_sh = 28 - 4 * l_ni
            seq = []
            for f in range(fs, fe):
                word = v32[lid][f * 64 + wif]
                code = (((word >> l_sh) & 1) << 2) | (((word >> h_sh) >> 2) & 3)
                assert 0 <= code <= 6, f"Illegal drive code {code}"
                seq.append(code)
            if not any(seq):
                expected_after[(lid, wif, h_ni, l_ni)] = seq
                continue
            lz = 0
            while lz < nf and seq[lz] == 0:
                lz += 1
            expected_after[(lid, wif, h_ni, l_ni)] = seq[lz:] + [0] * lz

        for f in range(fs, fe):
            for lid in (0, 1):
                for wif in range(64):
                    v32[lid][f * 64 + wif] = 0

        for (lid, wif, h_ni, l_ni), new_seq in expected_after.items():
            h_sh = 28 - 4 * h_ni
            l_sh = 28 - 4 * l_ni
            for fi, code in enumerate(new_seq):
                v32[lid][(fs + fi) * 64 + wif] |= ((code & 3) << (h_sh + 2)) | (((code >> 2) & 1) << l_sh)


def update_pll_0e00_regs(regs: dict[int, int], new_divb: int, new_divc: int) -> dict[int, int]:
    out = dict(regs)
    v_del = sum(out.get(0x23 + k, 0) << (8 * k) for k in range(6))
    v_div = sum(out.get(0x29 + k, 0) << (8 * k) for k in range(6))
    for idx, new_d in [(1, new_divb), (2, new_divc)]:
        raw_val = new_d - 1
        sh_div = 5 + 7 * idx
        sh_del = 11 + 7 * idx
        v_div = (v_div & ~(0x7F << sh_div)) | (raw_val << sh_div)
        v_del = (v_del & ~(0x7F << sh_del)) | (raw_val << sh_del)
    for k in range(6):
        if (0x23 + k) in out or ((v_del >> (8 * k)) & 0xFF):
            out[0x23 + k] = (v_del >> (8 * k)) & 0xFF
        if (0x29 + k) in out or ((v_div >> (8 * k)) & 0xFF):
            out[0x29 + k] = (v_div >> (8 * k)) & 0xFF
    return out


def verify_all_crc16(pt: bytes) -> int:
    p = 0
    n = len(pt)
    crc = 0
    checks = 0
    cur_addr = 0
    while p < n:
        while p < n and pt[p] == 0xFF:
            p += 1
        if p >= n:
            break
        op = pt[p]
        if op == 0x3B:
            crc = 0
            p += 4
        elif op in (0x79, 0x46, 0x56, 0xCE, 0x5E):
            crc = crc16_lattice(pt[p : p + 4], crc)
            p += 4
        elif op in (0xE2, 0x22, 0xB4):
            crc = crc16_lattice(pt[p : p + 8], crc)
            p += 8
        elif op == 0x82:
            fl = pt[p + 1]
            cnt = struct.unpack_from(">H", pt, p + 2)[0]
            crc = crc16_lattice(pt[p : p + 4], crc)
            p += 4
            has_crc = bool(fl & 0x80)
            dummy = fl & 0x0F
            for _ in range(cnt):
                crc = crc16_lattice(pt[p : p + 112], crc)
                p += 112
                if has_crc:
                    assert struct.unpack_from(">H", pt, p)[0] == crc
                    checks += 1
                    crc = 0
                    p += 2
                if dummy:
                    crc = crc16_lattice(pt[p : p + dummy], crc)
                    p += dummy
        elif op == 0xF6:
            cur_addr = struct.unpack_from(">I", pt, p + 4)[0]
            crc = crc16_lattice(pt[p : p + 8], crc)
            p += 8
        elif op == 0x72:
            cnt = struct.unpack_from(">H", pt, p + 2)[0]
            ws = 1 if (cur_addr >> 24) == 0x0E else 5
            de = p + 4 + cnt * ws
            crc = crc16_lattice(pt[p:de], crc)
            assert struct.unpack_from(">H", pt, de)[0] == crc
            checks += 1
            crc = 0
            p = de + 2
        elif op == 0xC2:
            crc = crc16_lattice(pt[p : p + 8], crc)
            assert struct.unpack_from(">H", pt, p + 8)[0] == crc
            checks += 1
            crc = 0
            p += 10
        else:
            raise ValueError(f"Unknown Nexus opcode {op:#x}")
    return checks


def main():
    ap = argparse.ArgumentParser(description="Build volatile-SRAM 30BC TCON bitstream from user's own boot_b.img.")
    ap.add_argument("--boot", default=os.path.join(REPO_ROOT, "vendor_input", "boot_b.img"))
    ap.add_argument("--output", default=os.path.join(REPO_ROOT, "build_out", "a1_30hz_divbc_sram.bit"))
    args = ap.parse_args()

    raw_a1, aes_key = extract_a1_and_key_from_boot(args.boot)
    body = raw_a1[16:]
    p = body.find(b"\xbf\xb3", 0, 0x400)
    assert p >= 0, "Missing encrypted preamble 0xBFB3"
    i = p + 2
    while body[i] == 0xFF:
        i += 1
    iv = body[i : i + 16]
    end = 0x2FF000
    while body[end - 1] == 0xFF:
        end -= 1
    ct_off = i + 16
    pt = bytearray(aes256_cbc_decrypt(aes_key, iv, body[ct_off:end]))
    assert b"\xe2\x00\x00\x00\x01\x0f\x40\x43" in pt[:64], "LFCPNX-100 VERIFY_ID check failed"
    assert b"\x5e\x00\x00\x00" in pt[-32:], "ISC_PROGRAM_DONE check failed"

    pos = {}
    pll0_pos = {}
    uc_pos = None
    q = 0
    n = len(pt)
    cur_addr = 0
    crc = 0
    while q < n:
        while q < n and pt[q] == 0xFF:
            q += 1
        if q >= n:
            break
        op = pt[q]
        if op == 0x3B:
            crc = 0
            q += 4
        elif op in (0x79, 0x46, 0x56, 0xCE, 0x5E):
            crc = crc16_lattice(pt[q : q + 4], crc)
            q += 4
        elif op in (0xE2, 0x22, 0xB4):
            crc = crc16_lattice(pt[q : q + 8], crc)
            q += 8
        elif op == 0x82:
            fl = pt[q + 1]
            cnt = struct.unpack_from(">H", pt, q + 2)[0]
            crc = crc16_lattice(pt[q : q + 4], crc)
            q += 4
            dummy = fl & 0x0F
            for _ in range(cnt):
                q += 112 + (2 if fl & 0x80 else 0)
                crc = crc16_lattice(pt[q : q + dummy], 0) if dummy else 0
                q += dummy
        elif op == 0xF6:
            cur_addr = struct.unpack_from(">I", pt, q + 4)[0]
            crc = crc16_lattice(pt[q : q + 8], crc)
            q += 8
        elif op == 0x72:
            cnt = struct.unpack_from(">H", pt, q + 2)[0]
            ws = 1 if (cur_addr >> 24) == 0x0E else 5
            ds = q + 4
            de = ds + cnt * ws
            if cur_addr in A2_LO_ADDRS or cur_addr in A2_HI_ADDRS or cur_addr in LRAM_ADDRS:
                pos[cur_addr] = (q, ds, de, crc)
            elif (cur_addr >> 16) == 0x0E00:
                pll0_pos[cur_addr & 0xFF] = (q, ds, de, crc)
            crc = 0
            q = de + 2
        elif op == 0xC2:
            uc_pos = (q, crc)
            crc = 0
            q += 10
        else:
            raise ValueError(f"Unknown opcode {op:#x}")

    for lo_addr, hi_addr in zip(A2_LO_ADDRS, A2_HI_ADDRS):
        q_lo, ds_lo, de_lo, crc_lo = pos[lo_addr]
        q_hi, ds_hi, de_hi, crc_hi = pos[hi_addr]
        lo = unpack_ebr(bytes(pt[ds_lo:de_lo]))
        hi = unpack_ebr(bytes(pt[ds_hi:de_hi]))
        left_align_fastgray(lo, hi)
        pt[ds_lo:de_lo] = pack_ebr(lo)
        pt[ds_hi:de_hi] = pack_ebr(hi)
        struct.pack_into(">H", pt, de_lo, crc16_lattice(pt[q_lo:de_lo], crc_lo))
        struct.pack_into(">H", pt, de_hi, crc16_lattice(pt[q_hi:de_hi], crc_hi))

    q0, ds0, de0, crc0 = pos[0x2E200000]
    q1, ds1, de1, crc1 = pos[0x2E280000]
    w0 = unpack_lram32(bytes(pt[ds0:de0]))
    w1 = unpack_lram32(bytes(pt[ds1:de1]))
    left_align_both_lrams_bijection(w0, w1)
    pt[ds0:de0] = pack_lram32(w0)
    pt[ds1:de1] = pack_lram32(w1)
    struct.pack_into(">H", pt, de0, crc16_lattice(pt[q0:de0], crc0))
    struct.pack_into(">H", pt, de1, crc16_lattice(pt[q1:de1], crc1))

    orig_regs = {r: pt[pll0_pos[r][1]] for r in pll0_pos}
    new_regs = update_pll_0e00_regs(orig_regs, new_divb=8, new_divc=6)
    for r, val in new_regs.items():
        if val != orig_regs.get(r, 0):
            qr, dsr, der, crcr = pll0_pos[r]
            pt[dsr] = val
            struct.pack_into(">H", pt, der, crc16_lattice(pt[qr:der], crcr))

    assert uc_pos is not None
    qu, crcu = uc_pos
    pt[qu + 4 : qu + 8] = b"30BC"
    struct.pack_into(">H", pt, qu + 8, crc16_lattice(pt[qu : qu + 8], crcu))

    checks = verify_all_crc16(bytes(pt))
    ct_mod = aes256_cbc_encrypt(aes_key, iv, bytes(pt))
    out_body = bytearray(body[:end])
    out_body[ct_off:end] = ct_mod
    out_bytes = bytes(out_body) + b"\xff" * 16

    out_sha1 = hashlib.sha1(out_bytes).hexdigest()
    assert out_sha1 == EXPECTED_OUT_30BC_SHA1, f"Unexpected 30BC SHA-1: {out_sha1}"

    os.makedirs(os.path.dirname(args.output), exist_ok=True)
    open(args.output, "wb").write(out_bytes)
    print(f"Wrote {args.output} ({len(out_bytes)} B, CRCs verified={checks}, sha1={out_sha1})")


if __name__ == "__main__":
    main()
