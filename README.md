# Boox Tab X C low-latency stack

A Magisk module and a patched `dtbo` that cut display latency on the 13.3" Onyx Boox Tab X C (Kaleido 3, 3200×2400, Snapdragon 855, Lattice LFCPNX-100 display controller) and fix the image quality of Fast Mode.

> [!WARNING]
> This can void your warranty. It requires a rooted tablet, flashes a partition over EDL and changes how the display controller drives the panel. You use it at your own risk; see [Safety](#safety) before you start.

- A touch reaches the display output in a median of 55 ms, down from 115 ms on stock.
- Median app-to-screen latency in Android drops from 94 ms to 27 ms.
- The display controller starts moving ink on the first frame, instead of idling for up to 700 ms in Speed mode.
- Fast Mode no longer crushes shadows, fringes grey areas with color, or degrades after two minutes.

Version 1.2. Works on firmware 4.3.1 (`ro.build.version.onyxincremental=59`) only.

The repository contains no Onyx, Qualcomm or Lattice binaries, no firmware dumps and no keys. Every patched file is built on your own computer from files pulled off your own tablet.

## Contents

- [Results](#results)
- [What changes](#what-changes)
- [Safety](#safety)
- [Requirements](#requirements)
- [Build and install](#build-and-install)
- [Uninstall](#uninstall)
- [How it works](#how-it-works)
- [Repository layout](#repository-layout)
- [Credits and license](#credits-and-license)

## Results

### Compositor

Measured on one Tab X C on firmware 4.3.1, scrolling the same RedReader post list on stock and on v1.2. Figures come from `dumpsys SurfaceFlinger --timestats`.

| Metric | Stock | v1.2 |
|---|---|---|
| App-to-screen latency (`post2present`, p50) | 94 ms | 27 ms |
| Frames presented within one 50 ms refresh | 0% | 94.6% |
| Compositor latch to present (p50) | 48 ms | 11 ms |
| App render fence wait (p50) | 13 ms | 2 ms |
| GPU shader time (RenderEngine, p50) | 14 ms | 8 ms |
| First frame after 5.5 s idle (p50) | 90 ms | 27 ms |

### Touch to display

26 single touch steps were injected on the touchscreen's input device while a RedReader post list was open. Each was timed from its kernel event timestamp to the present time of the frame it produced. Stock here means the module disabled and the tablet rebooted; the patched `dtbo` stayed flashed, which does not affect these numbers.

| | Stock | v1.2 |
|---|---|---|
| Minimum | 98 ms | 34 ms |
| Median | 115 ms | 55 ms |
| 90th percentile | 124 ms | 74 ms |
| Maximum | 154 ms | 80 ms |

On v1.2 the spread comes from the 20 Hz refresh. A touch waits up to 50 ms for the next app frame, and that frame is presented about 31 ms after the app starts on it. On stock a finished frame sits in the queue for a median of 89 ms before it is presented, against 24 ms on v1.2.

Three things come on top and are not measured here: the touch controller's own sampling delay, the scanout to the display controller (50 ms on stock, 35 ms on v1.2), and the time the ink takes to move. The last one needs a high-speed camera.

## What changes

| Layer | Stock | v1.2 |
|---|---|---|
| Waveform tables in the display controller | Up to 400–700 ms of idle frames before the first pulse in Speed mode, 800–1100 ms in Regal | No leading idle frames. Same pulses in the same order. |
| Display controller FIFO clocks | 120 / 100 MHz | 200 / 150 MHz |
| MIPI DSI scanout | 954 Mbps per lane, 49.6 ms per frame | 1340 Mbps per lane, 35.4 ms per frame, still 20 Hz |
| SurfaceFlinger buffering | 3 buffers, every frame waits two refreshes | 2 buffers, frames land in one refresh |
| Fast Mode drive | Falls from 4T to 2T after 2 minutes | Locked to 4T |
| Color shader | Legacy 3-uniform shader plus Display-P3 conversion | Custom Kaleido 3 shader on the 7-uniform slot, sRGB only |
| Touch and trackpad interrupts | Almost all on CPU0, debug logging on | Touch on CPU2, trackpad on CPU1, errors only |
| Input boost | CPU0 at 1.32 GHz for 40 ms | All 8 cores for 160 ms, GPU held 250 ms |
| Keyboard case trackpad sleep | After 4 s | After 120 s |
| Input resampling | On | Off |

## Safety

### What is permanent and what is not

- The waveform tables and clock settings are loaded into the display controller's volatile SRAM at boot. The controller's SPI flash is never written. A reboot with the module disabled restores factory behavior.
- The patched `surfaceflinger` is bind-mounted from a tmpfs. `/system` is never written.
- The `dtbo_b` partition is the only thing flashed. Keep a backup of the stock image.
- Drive voltages, pulse counts, DC balance and VCOM are unchanged.

### Firmware guards

- `post-fs-data.sh` mounts the patched `surfaceflinger` only if `onyxincremental` is 59 and the stock binary's SHA-1 matches.
- `service.sh` exits without tuning or loading the kernel module if `onyxincremental` is not 59.
- The kernel module checks the FPGA IDCODE and the kernel functions it calls before it loads anything.
- The properties in `system.prop` are applied regardless of firmware, so disable the module before an OTA.

### Sysfs nodes to leave alone

Reading `/sys/class/ebc/erase` erases the display controller's SPI flash. The read handler does the erase. Never run `cat /sys/class/ebc/*` or `grep -r` over that directory. The safe register dump is `/sys/class/ebc/dump_reg`.

Also never:

- write `/sys/class/ebc/{otp,aes_key,force_update_fw,reset,overlay,vcom_value,extbuf_test,power,sleep}`
- write TCON I2C register `0x08` (VCOM) or call SurfaceFlinger `SET_VCOM` (`0xff0028`); VCOM is calibrated per panel at the factory
- use the Elan touch firmware nodes (`fw_update`, `calibrate`) or TCON SPI flash commands

### Before an Onyx OTA

1. Disable or remove the module.
2. Flash your stock `boot_b` and `dtbo_b` backups over EDL.
3. Install the OTA and root again from the new `boot_b`.

## Requirements

- Rooted Boox Tab X C on firmware 4.3.1, with Magisk 26 or newer (tested on 30.7). The scripts read and write slot `_b`.
- A verified EDL backup of stock `boot_b` and `dtbo_b`, and [bkerler/edl](https://github.com/bkerler/edl) to flash with.
- `adb` and Python 3.10 or newer.
- Linux or WSL2 with `aarch64-linux-gnu-gcc`, `make`, `bc`, `bison`, `flex`, `libssl-dev`, `curl` and `xz-utils`, to build the kernel module.

## Build and install

### 1. Pull files from your tablet

```bash
pip install -r requirements.txt
python3 scripts/extract_from_device.py
```

This copies `boot_b`, `dtbo_b`, `surfaceflinger`, the kernel config and the vendor kernel modules into `vendor_input/`, which is gitignored. Copy `boot_b.img` and `dtbo_b.img` somewhere safe before you flash anything.

### 2. Build

```bash
python3 scripts/patch_surfaceflinger.py
python3 scripts/build_tcon_sram_bitstream.py
python3 scripts/patch_dtbo.py
bash kernel_module/build_ko.sh
python3 scripts/build_magisk_module.py
```

Output goes to `build_out/`. Each script checks the SHA-1 of its input and its output and stops on a mismatch.

| File | SHA-1 |
|---|---|
| Stock `surfaceflinger` | `7e6be0da099cba4056de680a2e2334a1228cb9b9` |
| Stock `dtbo_b.img` | `5c7e52d51e031220a27c9d01850416bad7ffb81d` |
| `surfaceflinger_modos` | `34728ae28b3f23a32d765f8167797ddd4d096114` |
| `a1_30hz_divbc_sram.bit` | `eb16a170066372866df4a0d9b42c27cf978b8850` |
| `dtbo_b_20hz_vfp976_4t_4.3.1.img` | `782564ef09a5e50bb9b6a78143466f92d237168b` |

### 3. Install the module

```bash
adb push build_out/tabxc-lowlatency-v1.2-4.3.1.zip /data/local/tmp/
adb shell su -c "magisk --install-module /data/local/tmp/tabxc-lowlatency-v1.2-4.3.1.zip"
```

### 4. Flash the dtbo

```bash
adb reboot edl
edl w dtbo_b build_out/dtbo_b_20hz_vfp976_4t_4.3.1.img --memory=ufs
edl reset
```

The module writes a log to `/data/adb/modules/tabxc-lowlatency/last_boot.log` on every boot.

## Uninstall

Disable or remove the module in Magisk, or run:

```bash
adb shell su -c "touch /data/adb/modules/tabxc-lowlatency/disable && reboot"
```

After the reboot, SurfaceFlinger and the display controller are back to stock. To undo the scanout change as well, flash your stock `dtbo_b.img` over EDL.

## How it works

### Waveform tables

An e-ink pixel changes shade through a sequence of drive pulses, one per 50 ms frame. In the factory tables, nearly half of the transitions start with idle frames. White to black in Speed mode looks like this, where `0` is no drive:

```text
Stock:  0 0 0 0 0 0 0 0 6 6 6 6 6 6 6 5 5 4
v1.2:   6 6 6 6 6 6 6 5 5 4 0 0 0 0 0 0 0 0
```

`build_tcon_sram_bitstream.py` moves the idle frames to the end of every transition. The pulses and their order are untouched, so the charge delivered to each pixel is the same. It also raises two clock dividers on PLL `0x0e00` so the controller's FIFO drains at 200 MHz instead of 120 MHz. The panel driver and DDR3 PLLs are not modified.

The source bitstream is the `lfcpnx100_tcon_fw_a1.bin` built into your kernel. The script extracts it from your `boot_b.img`, patches it, and recomputes all CRCs. `tcon_sram_load.ko` streams the result into the FPGA's configuration SRAM over SSPI at boot, which takes about 3 seconds.

### DSI scanout

The panel only accepts a 50.000 ms frame period. Anything from 21 Hz upward gives a black screen. Within that period the split between active lines and vertical blanking is free, so `patch_dtbo.py` raises the vertical front porch from 10 to 976 lines. The SoC then has to clock the DSI link faster, and the whole image reaches the controller in 35.4 ms instead of 49.6 ms.

The same script changes the default drive mode from 7T to 4T.

### SurfaceFlinger timing

Stock uses three buffers and wake-up offsets that make every frame miss the next refresh. `system.prop` sets two buffers, an app duration of 18.5 ms and a compositor duration of 12.5 ms. Together that is 31 ms, which fits in one 50 ms refresh.

Shorter app durations of 7 or 13.5 ms were worse. Any frame that took 14–16 ms to draw missed its slot, after which the app rendered a buffer ahead and the rest of the scroll ran one refresh late.

### Shader and Fast Mode

Three things were wrong with stock Fast Mode:

1. The Tab X C reports color type 1, which selects a legacy 3-uniform shader instead of the 7-uniform Kaleido 3 one.
2. `EnhanceStrategy` drops the drive from 4T to 2T after two minutes.
3. Android runs Display-P3 color management on every frame.

`patch_surfaceflinger.py` changes one branch instruction so slot 1 uses the 7-uniform shader, then replaces that shader's source with [`shaders/modos_kaleido3_v4.sksl`](shaders/modos_kaleido3_v4.sksl). The shader samples once per pixel and has no branches. It lifts shadow detail, leaves neutral greys unsaturated to avoid color fringing, and adds blue-noise dither. `service.sh` sets the 2T fallback timeout to 30000 minutes and `system.prop` turns color management off.

### Input and scheduling

`service.sh` does the following at boot:

- Moves touch interrupts to CPU2 and trackpad interrupts to CPU1.
- Sets the Elan touch driver to log errors only.
- Gives input, GPU and display threads `SCHED_FIFO` priorities, with the kernel GPU and display workers above SurfaceFlinger and the input threads to avoid priority inversion.
- Sets the input boost to 160 ms on all 8 cores. The kernel refuses to re-trigger a boost within 150 ms, so the stock 40 ms boost left gaps during continuous movement.
- Extends the keyboard case trackpad idle delay from 4 s to 120 s.

Boox's NaviBall is an accessibility service that routes every input event through an extra Java hop. Turn it off if you don't use it.

Offsets, binder codes and register values are documented in the docstring at the top of each script.

## Repository layout

```text
shaders/
  modos_kaleido3_v4.sksl         Kaleido 3 color shader
kernel_module/
  tcon_sram_load.c               SRAM bitstream loader (GPL-2.0)
  gen_build_inputs.py            Generates expected.h and Module.symvers from your files
  build_ko.sh                    Cross-compiles the module against Linux 4.14.190
  Kbuild
magisk/
  module.prop
  system.prop                    SurfaceFlinger timing, color and input properties
  post-fs-data.sh                Mounts the patched surfaceflinger
  service.sh                     Scheduling, IRQ routing, SRAM load, Fast Mode lock
  apply_fast.sh                  Applies the runtime tuning by hand; not packaged in the zip
scripts/
  extract_from_device.py         Pulls input files over ADB
  patch_surfaceflinger.py        Builds surfaceflinger_modos
  build_tcon_sram_bitstream.py   Builds a1_30hz_divbc_sram.bit
  patch_dtbo.py                  Builds the patched dtbo_b image
  build_magisk_module.py         Packages the Magisk zip
```

## Credits and license

The shadow tone curve and blue-noise dithering in the shader are inspired by the open e-ink controller work of [Modos Labs](https://github.com/Modos-Labs) (Caster and Glider). EDL flashing uses [bkerler/edl](https://github.com/bkerler/edl).

Scripts, shader, Magisk files and documentation are under the [MIT License](LICENSE). The kernel module in `kernel_module/` is under [GPL-2.0](LICENSE-GPL-2.0).
