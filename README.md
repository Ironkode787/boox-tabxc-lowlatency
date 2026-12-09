# Boox Tab X C — Ultra-Low-Latency & Kaleido 3 Fast-Mode Stack (`FW 4.3.1`)

Clean-room, **Bring-Your-Own-Device (BYOD)** low-latency display, input, volatile-SRAM TCON, and Kaleido 3 image-quality stack for the **Onyx Boox Tab X C** (`TabXC`, Snapdragon 855 / `SM8150`, 13.3" `3200×2400` `EC133KH1` Kaleido 3 + IGZO Oxide-TFT panel with Lattice CertusPro-NX `LFCPNX-100` hardware TCON, Firmware **4.3.1** / `ro.build.version.onyxincremental=59`).

> **Clean-Room & Copyright Notice:** This repository contains **100% original source code and scripts** (zero proprietary Onyx/Qualcomm/Lattice binaries, zero firmware images, and zero hardcoded cryptographic keys). Every binary artifact is built locally on your own machine directly from the partitions and binaries pulled off your own Tab X C.

---

## Measured Improvements

| Subsystem | Stock `FW 4.3.1` (`Speed New`) | With `tabxc-lowlatency` `v1.2` |
|---|---|---|
| **Active MIPI DSI frame scanout (`3200×2400`)** | `49.6 ms` (`VFP=16`) | **`35.4 ms`** (`VFP=976`, `1.340 Gbps/lane` @ `20.00 Hz`) |
| **TCON waveform startup dead-delay** | Up to `8` leading `0V` NOP frames (`160–400 ms`) | **`0` leading NOP frames** (351-pair LRAM + 8-lane EBR left-aligned in volatile SRAM; 100% factory voltages & DC balance preserved) |
| **TCON internal FIFO drain clock (`PLL 0x0e00`)** | `120 MHz` (`DIVC=10, DIVB=12`) | **`200 MHz`** (`DIVC=6, DIVB=8` in volatile SRAM; panel driver PLLs `0x0e02`/`0x0e04` untouched) |
| **Android `post2present` scroll latency** | `66–70 ms` on **62.2%** of frames (`BLASTBufferQueue` stuffing) | **`20–28 ms`** single-VSYNC across **94.6–100%** of frames (**`-43 ms`** reduction) |
| **Fast-mode `4T` (`40 ms`) timeout bug** | Drops from `4T` → `2T` (`20 ms` crushed shadows) after 2 min | **Locked Always-On `4T`** (`EnhanceStrategy::setEST` `ET = 30000` min) |
| **Kaleido 3 Fast-Mode GPU Shader** | Legacy 3-uniform Slot 1 stub (`GET_COLOR_TYPE == 1` routing bug) + Display-P3 WCG wrapper | **1-tap branchless Modos v4 SkSL shader** (`~7.5 ms` GPU @ `3200×2400`, un-crushed `4T` shadows, zero-rainbow neutral greys, IGN Blue-Noise dithering, sRGB fast-path) |
| **Onyx Keyboard Case (`onyx-kb-ultra2`) trackpad** | 4s aggressive sleep delay + CFS pointer jitter | **`120 s` instant-wake hold** + `160 ms` 8-core boost + `250 ms` Adreno hold + `CPU1` IRQ isolation |

---

## Hardware & Panel Safety Rules (Read First!)

The Tab X C uses an external Lattice `LFCPNX-100` FPGA TCON on I2C bus 4 (`0x34`) and SPI (`spi1.0`) with its factory configuration and per-panel `VCOM` stored on an external SPI flash (`GD25LB32E`). **Follow these rules strictly:**

1. **NEVER read `/sys/class/ebc/erase` or run bulk reads (`cat /sys/class/ebc/*`, `grep -r /sys/class/ebc`):** On Onyx's kernel driver, the `.show` (**read!**) handler of `/sys/class/ebc/erase` erases the TCON's SPI flash configuration. Safe read-only register dump node: `su -c cat /sys/class/ebc/dump_reg`.
2. **NEVER write `/sys/class/ebc/{otp,aes_key,force_update_fw,reset,overlay,vcom_value,extbuf_test,power,sleep}`.**
3. **NEVER write TCON I2C register `0x08` (`VCOM`) or call `SurfaceFlinger` `SET_VCOM` (`0xff0028`):** Each panel is factory-calibrated for its specific `VCOM`.
4. **Volatile FPGA SRAM ONLY:** `tcon_sram_load.ko` uses exclusively volatile Lattice Nexus SSPI SRAM configuration commands (`0xC6 00`, `0x0E 00`, `0x46`, `0x7A`, `0x26`) — it **never** issues SPI flash passthrough (`0x3A`) or eFUSE commands. Power-cycling or rebooting the tablet always boots 100% untouched factory firmware from SPI flash.
5. **Dual OTA Safety Guard:** Both `post-fs-data.sh` and `service.sh` verify `ro.build.version.onyxincremental == 59` **and** stock `/system/bin/surfaceflinger` `SHA-1 == 7e6be0da099cba4056de680a2e2334a1228cb9b9` before bind-mounting `surfaceflinger_modos` (from a volatile SUID `tmpfs`) or loading `tcon_sram_load.ko`. If you ever install a firmware update, the module automatically becomes a safe no-op instead of bootlooping.
6. **Before taking an Onyx OTA:** Disable/remove the module, restore your stock `boot_b` and `dtbo_b` backups via EDL, apply the OTA, and re-root from the new `boot_b`.

---

## Architecture Overview

### 1. MIPI DSI Fast-Scanout & Default `4T` (`scripts/patch_dtbo.py`)
Stock `dtbo_b` transfers `3200×2400` pixels over `49.6 ms` (`v-front-porch = 16`) inside a `50.0 ms` (`20.00 Hz`) vertical period, leaving almost the entire frame staggered top-to-bottom during transfer. Raising `qcom,mdss-dsi-v-front-porch` to **`976`** scales the Qualcomm 7nm D-PHY link to `1.340 Gbps/lane`, finishing active frame transfer in **`35.4 ms`** (`-14.2 ms` bottom-of-screen latency) while maintaining the exact `50.000 ms` (`20.00 Hz`) TCON state-machine cadence, and flips `epdc-a2-enhance-default-7t` → `epdc-a2-enhance-default-4t` (`AUTO_MODE_CTRL = 0x04`).

### 2. Volatile-SRAM `30BC` TCON Bitstream (`scripts/build_tcon_sram_bitstream.py` + `kernel_module/`)
Extracts the builtin `a1` bitstream from your own `boot_b` kernel image in RAM and applies two clean mathematical transforms:
- **Zero-Latency Waveform Left-Alignment:** Proves and applies the exact 1-to-1 351-pair `(hi, lo)` bit-swizzle bijection across `LRAM0` (`0x2e200000`) and `LRAM1` (`0x2e280000`) plus all 8 `EBR` Fast-Gray lane pairs (`0x212c0000..0x214a0000`, rows `9..26`), shifting leading `0V` (`NOP`) dead-delay frames to the tail while keeping every voltage pulse, order, pulse count, and net DC balance 100% identical to stock.
- **200 MHz FIFO Drain (`PLL 0x0e00`):** Scales internal MIPI/FIFO dividers `DIVB: 12 → 8` (`+50%`) and `DIVC: 10 → 6` (`120 → 200 MHz`, `+67%`), leaving e-ink source/gate PLLs (`0x0e02`, `0x0e04`) and DDR3 (`0x0e06`) untouched.

### 3. Modos v4 Kaleido 3 SkSL Shader & `4T` Lock (`shaders/modos_kaleido3_v4.sksl` + `scripts/patch_surfaceflinger.py`)
On Tab X C, `SurfaceFlinger` (`GET_COLOR_TYPE == 1`) mistakenly routes Fast Mode to Slot 1 (`0x26a503`, a barebones 3-uniform legacy shader) instead of Slot 2 (`0x1ac517`, the 7-uniform Kaleido 3 shader). `patch_surfaceflinger.py` redirects the 4-byte ARM64 constructor call at `0x6d4e7c` (`bl 0x6e9a00` → `bl 0x6e9f44`) and injects our 1-tap branchless **Modos v4** shader:
- **`4T` Shadow-Decompression Curve + Black-Text Toe Anchor:** Lifts crushed `40 ms` dark greys while keeping black text (`< 2%` luma) crisp.
- **Zero-Rainbow Neutral-Grey Chroma Gate:** Suppresses `4096`-color CFA subpixel fringing on near-neutral UI greys (`delta <= 0.020`).
- **Branchless Perceptual Vector Vibrance:** Boosts muted Kaleido 3 colors without expensive per-pixel `RGB↔HSL` branch divergence.
- **Gamma-Aware Hue-Coherent IGN Blue-Noise Dithering:** Smooths photo/gradient banding in `~7.5 ms` GPU time on Adreno 640.

### 4. Android Wave 2 Zero-Stuffing Pipeline (`magisk/system.prop`, `magisk/service.sh`)
- **Single-VSYNC `18.5 ms` App / `12.5 ms` SF Phase Split + `auto_latch_unsignaled=1` + `enable_gl_backpressure=0`:** Keeps total pipeline latency inside a single `50.0 ms` VSYNC (`31.0 ms < 50.0 ms`) while giving `RecyclerView` row binds enough headroom to never trip `BLASTBufferQueue` into `+50 ms` buffer stuffing.
- **sRGB Composition Fast-Path:** Disables redundant `Display-P3` / `WCG` / `HDR` `SkiaGLRenderEngine` color-space wrappers on e-ink.
- **IRQ Core Isolation & Non-Inverting `SCHED_FIFO` Ladder:** Isolates `elan_ts` & touch I2C IRQs (`294`, `426`) onto `CPU2` and keyboard/trackpad IRQ (`448`) onto `CPU1`; silences Elan kernel IRQ `DEBUG` `printk` logging (`tp_print_level=3`); promotes `elan_ts`/`onyx_kb` (`FIFO 55`) > `kgsl_worker_thr` (`FIFO 22`) > `commit_epdc`/`TCON Cmd Submit` (`FIFO 20`) > `crtc_commit` (`FIFO 16`) > `InputReader`/`InputDispatcher` (`FIFO 4`) > `SurfaceFlinger` `touchReader`/`touchConsumer` (`FIFO 2`).

*(Optional tip: Boox's floating **NaviBall** runs as an `AccessibilityService` that forces `InputFilterEnabled: true` in `InputDispatcher`. We promote `android.display`/`android.ui` so it stays fast when enabled, but turning off NaviBall if unused removes that Java JNI hop completely.)*

---

## Repository Layout

```text
boox-tabxc-lowlatency/
├── shaders/
│   └── modos_kaleido3_v4.sksl          # Clean-room 1-tap branchless Kaleido 3 SkSL shader
├── kernel_module/
│   ├── Kbuild                          # Kbuild definition
│   ├── tcon_sram_load.c                # GPL-2.0 volatile-SRAM Lattice LFCPNX-100 SSPI loader
│   ├── gen_build_inputs.py             # Generates expected.h & Module.symvers from your own tablet
│   └── build_ko.sh                     # Reproducible Linux / WSL2 ARM64 kernel module build script
├── magisk/
│   ├── module.prop                     # Magisk module manifest (v1.2)
│   ├── system.prop                     # VSYNC phase durations, sRGB fast-path, 120s trackpad delay
│   ├── post-fs-data.sh                 # Dual OTA-guarded volatile tmpfs bind-mount for surfaceflinger
│   ├── service.sh                      # Boot service: RT ladder, IRQ isolation, SRAM load, 4T + Modos uniforms
│   └── apply_fast.sh                   # Standalone live runtime helper
└── scripts/
    ├── extract_from_device.py          # Pulls stock boot_b, dtbo_b, surfaceflinger, kconfig, & .ko CRCs via ADB
    ├── patch_dtbo.py                   # Builds dtbo_b_20hz_vfp976_4t_4.3.1.img
    ├── patch_surfaceflinger.py         # Builds surfaceflinger_modos
    ├── build_tcon_sram_bitstream.py    # Builds a1_30hz_divbc_sram.bit from your own boot_b.img
    └── build_magisk_module.py          # Packages build_out/tabxc-lowlatency-v1.2-4.3.1.zip
```

---

## Build & Installation Guide (FW `4.3.1` / `onyxincremental=59` Only)

### Prerequisites
- Rooted **Boox Tab X C** (`TabXC`) on **Firmware `4.3.1`** (`ro.build.version.onyxincremental=59`) with Magisk `26+` (tested on Magisk `30.7`, active slot `_b`) and **full EDL backup** of your stock `boot_b` and `dtbo_b` partitions.
- Python `3.10+` with `pip install -r requirements.txt` (`pycryptodome`) and `adb`.
- Linux or WSL2 (Ubuntu/Debian) with `aarch64-linux-gnu-gcc`, `make`, `bc`, `bison`, `flex`, `libssl-dev`, `curl`, `xz-utils` to compile `tcon_sram_load.ko`.

### Step 1 — Pull Your Own Device Inputs (into gitignored `vendor_input/`)
Connect your Tab X C over USB with ADB root enabled:
```bash
python3 scripts/extract_from_device.py
```
*(Always save a backup copy of your stock `vendor_input/boot_b.img` and `vendor_input/dtbo_b.img` (`SHA-1: 5c7e52d51e031220a27c9d01850416bad7ffb81d`) in a safe recovery folder before flashing anything!)*

### Step 2 — Build All Clean-Room Patched Artifacts Locally
```bash
# 1. Build Modos v4 SurfaceFlinger binary (verifies stock SHA-1 -> outputs 34728ae2...)
python3 scripts/patch_surfaceflinger.py

# 2. Build volatile-SRAM 30BC TCON bitstream from your own boot_b.img (outputs eb16a170...)
python3 scripts/build_tcon_sram_bitstream.py

# 3. Build 20 Hz VFP=976 + 4T dtbo_b image (outputs 782564ef...)
python3 scripts/patch_dtbo.py

# 4. Cross-compile tcon_sram_load.ko (in Linux or WSL2)
bash kernel_module/build_ko.sh

# 5. Package flashable Magisk module zip
python3 scripts/build_magisk_module.py
```

### Step 3 — Install Magisk Module & Flash `dtbo_b`
1. **Install the Magisk module:**
   ```bash
   adb push build_out/tabxc-lowlatency-v1.2-4.3.1.zip /data/local/tmp/
   adb shell su -c "magisk --install-module /data/local/tmp/tabxc-lowlatency-v1.2-4.3.1.zip"
   ```
2. **(Recommended) Flash `build_out/dtbo_b_20hz_vfp976_4t_4.3.1.img` to `dtbo_b` via EDL** (`adb reboot edl`, then `edl w dtbo_b build_out/dtbo_b_20hz_vfp976_4t_4.3.1.img --memory=ufs && edl reset`) or via `dd` to `/dev/block/by-name/dtbo_b` after verifying `SHA-1 == 782564ef09a5e50bb9b6a78143466f92d237168b`, then reboot.

### Rollback / Uninstallation
- To disable the Magisk stack at any time: disable or remove **Tab X C Ultra-Low-Latency + Modos v4 Kaleido 3 Stack** in the Magisk app (or `su -c "touch /data/adb/modules/tabxc-lowlatency/disable && reboot"`). Because the TCON bitstream and `SurfaceFlinger` overlay live strictly in volatile SRAM / `tmpfs`, a single reboot returns `SurfaceFlinger` and the Lattice TCON to 100% stock.
- To restore stock `dtbo_b`: flash your backed-up stock `dtbo_b.img` (`SHA-1: 5c7e52d51e031220a27c9d01850416bad7ffb81d`) back to `dtbo_b`.

---

## Acknowledgments & License
- **Acknowledgments:** Architectural inspiration for e-ink shadow tone decompression and spatial blue-noise dithering comes from the open-source research of [**Modos Labs** (`Caster` & `Glider`)](https://github.com/Modos-Labs). Qualcomm EDL recovery workflow uses [**bkerler/edl**](https://github.com/bkerler/edl).
- **License:** All scripts, SkSL shader code, Magisk templates, and documentation are released under the **MIT License** ([`LICENSE`](LICENSE)). The Linux loadable kernel module source under `kernel_module/` is released under **GPL-2.0** ([`LICENSE-GPL-2.0`](LICENSE-GPL-2.0)).
