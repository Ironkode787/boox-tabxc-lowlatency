#!/system/bin/sh
# SPDX-License-Identifier: MIT
MODDIR=${0%/*}
LOG="$MODDIR/last_boot.log"

echo "[$(date)] tabxc-lowlatency v1.2 service.sh starting" >> "$LOG"

# 1. Firmware safety guard: only run on FW 4.3.1 (onyxincremental=59)
INC="$(getprop ro.build.version.onyxincremental)"
if [ "$INC" != "59" ]; then
    echo "[$(date)] Firmware onyxincremental=$INC (!= 59); skipping service tunables for safety" >> "$LOG"
    exit 0
fi

# 2. Wait for boot_completed and EBC TCON driver ready (up to 90s)
i=0
while [ $i -lt 90 ]; do
    if [ "$(getprop sys.boot_completed)" = "1" ] && [ -e /sys/class/ebc/dump_reg ]; then
        break
    fi
    sleep 1
    i=$((i + 1))
done

# 3. Wait for Qualcomm post_boot to finish (up to 15s) so it cannot overwrite CPU/GPU/DDR tunables
j=0
while [ $j -lt 15 ]; do
    if [ "$(getprop vendor.post_boot.parsed)" = "1" ]; then
        break
    fi
    sleep 1
    j=$((j + 1))
done

# 4. Wait for oec_service to be up + 3s settle so OECService boot init finishes before we lock EnhanceStrategy
k=0
while [ $k -lt 20 ]; do
    if service check oec_service 2>/dev/null | grep -q "found"; then
        break
    fi
    sleep 1
    k=$((k + 1))
done
sleep 3

# 5. Silence Elan touchscreen kernel IRQ DEBUG printk overhead (3 = ERROR only)
ELAN_DIR="/sys/devices/platform/soc/c80000.i2c/i2c-5/5-0010/elan_ktf"
if [ -w "$ELAN_DIR/tp_print_level" ]; then
    echo 3 > "$ELAN_DIR/tp_print_level" 2>/dev/null
fi

# 6. Kryo 485 8-core touch & trackpad boost (160ms eliminates 50ms dead-zone vs 150ms kernel lockout) + schedtune
echo "0:1324800 1:1785600 2:1785600 3:1785600 4:2131200 5:2131200 6:2131200 7:2419200" > /sys/module/cpu_boost/parameters/input_boost_freq
echo 160 > /sys/module/cpu_boost/parameters/input_boost_ms
echo 1 > /sys/module/cpu_boost/parameters/sched_boost_on_input
echo 1 > /dev/stune/top-app/schedtune.prefer_idle
echo 20 > /dev/stune/top-app/schedtune.boost
echo 1 > /dev/stune/foreground/schedtune.prefer_idle
echo 5 > /dev/stune/foreground/schedtune.boost

# 7. Adreno 640 active floor (585 MHz) + 250ms trackpad micro-pause hold + synchronous LPDDR4X wakeup (0 mW idle slumber preserved)
echo 0 > /sys/class/kgsl/kgsl-3d0/min_pwrlevel
echo 0 > /sys/class/kgsl/kgsl-3d0/bus_split
echo 250 > /sys/class/kgsl/kgsl-3d0/idle_timer
echo 585000000 > /sys/class/devfreq/soc:qcom,kgsl-busmon/min_freq
echo 10 > /sys/class/devfreq/soc:qcom,cpu-llcc-ddr-bw/polling_interval
echo 10 > /sys/class/devfreq/soc:qcom,cpu-cpu-llcc-bw/polling_interval

# 8. Dedicated IRQ core isolation: Touch (294, 426) -> CPU2, Trackpad/Keyboard (448) -> CPU1
echo 2 > /proc/irq/294/smp_affinity_list 2>/dev/null
echo 2 > /proc/irq/426/smp_affinity_list 2>/dev/null
echo 1 > /proc/irq/448/smp_affinity_list 2>/dev/null

# 9. Non-inverting Real-Time SCHED_FIFO priority ladder across kernel, SurfaceFlinger, and system_server
for p in /proc/[0-9]*; do
    pid=${p#/proc/}
    comm=$(cat "$p/comm" 2>/dev/null)
    case "$comm" in
        irq/*elan_ts*|irq/*onyx_kb*)
            chrt -f -p "$pid" 55 2>/dev/null || renice -n -20 -p "$pid" 2>/dev/null
            ;;
        kgsl_worker_thr*)
            chrt -f -p "$pid" 22 2>/dev/null
            ;;
        commit_epdc|TCON\ Cmd\ Submit)
            chrt -f -p "$pid" 20 2>/dev/null || renice -n -20 -p "$pid" 2>/dev/null
            ;;
        onyx_kb_wq)
            renice -n -20 -p "$pid" 2>/dev/null
            ;;
    esac
done

sf_pid=$(pidof surfaceflinger)
if [ -n "$sf_pid" ]; then
    for tp in /proc/$sf_pid/task/[0-9]*; do
        tid=${tp##*/}
        echo "$tid" > /dev/stune/top-app/tasks 2>/dev/null
        tcomm=$(cat "$tp/comm" 2>/dev/null)
        case "$tcomm" in
            touchReader|touchConsumer)
                chrt -f -p "$tid" 2 2>/dev/null || renice -n -20 -p "$tid" 2>/dev/null
                ;;
        esac
    done
fi

ss_pid=$(pidof system_server)
if [ -n "$ss_pid" ]; then
    for tp in /proc/$ss_pid/task/[0-9]*; do
        tid=${tp##*/}
        tcomm=$(cat "$tp/comm" 2>/dev/null)
        case "$tcomm" in
            InputReader|InputDispatcher)
                echo "$tid" > /dev/stune/top-app/tasks 2>/dev/null
                echo "$tid" > /dev/cpuset/top-app/tasks 2>/dev/null
                chrt -f -p "$tid" 4 2>/dev/null || renice -n -20 -p "$tid" 2>/dev/null
                ;;
            android.display|android.ui|android.anim*)
                echo "$tid" > /dev/stune/top-app/tasks 2>/dev/null
                echo "$tid" > /dev/cpuset/top-app/tasks 2>/dev/null
                renice -n -20 -p "$tid" 2>/dev/null
                ;;
        esac
    done
fi

# 10. Extend Onyx keyboard case trackpad idle delay from 4s to 120s
setprop sys.onyx.idledelay 120000
am broadcast -a action.set_idle_delay --ei delay 120000 </dev/null >/dev/null 2>&1

# 11. Load 30BC (200 MHz FIFO drain + 100% bijection left-aligned waveforms) into VOLATILE FPGA SRAM
if [ -f "$MODDIR/tcon_sram_load.ko" ] && [ -f "$MODDIR/a1_30hz_divbc_sram.bit" ]; then
    rmmod tcon_sram_load 2>/dev/null
    if insmod "$MODDIR/tcon_sram_load.ko" >> "$LOG" 2>&1; then
        cat "$MODDIR/a1_30hz_divbc_sram.bit" > /proc/tcon_sram_data
        echo load > /proc/tcon_sram_ctl
        cat /proc/tcon_sram_info >> "$LOG" 2>&1
        i2cset -f -y 4 0x34 0x04 0x00 b
        echo "[$(date)] SRAM 30BC load complete" >> "$LOG"
    else
        echo "[$(date)] insmod failed" >> "$LOG"
    fi
fi

# 12. Lock 4T EnhanceStrategy Always-On (ET=30000 min) & apply Modos v4 Kaleido 3 global shader uniforms
service call SurfaceFlinger 1048697 i32 90 i32 30000 i32 30000 >/dev/null 2>&1
service call SurfaceFlinger 1048705 i32 1 >/dev/null 2>&1
service call SurfaceFlinger 1048712 f 0.45 >/dev/null 2>&1
service call SurfaceFlinger 1048720 f 0.08 >/dev/null 2>&1
service call SurfaceFlinger 1048713 f 10.0 >/dev/null 2>&1
service call SurfaceFlinger 16711700 >/dev/null 2>&1
echo "[$(date)] Applied Wave 2 RT ladder, IRQ isolation, zero-stuffing VSYNC, 120s idledelay, 4T Always-On lock, and Modos v4 shader uniforms" >> "$LOG"
