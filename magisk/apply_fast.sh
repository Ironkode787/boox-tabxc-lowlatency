#!/system/bin/sh
# SPDX-License-Identifier: MIT
MODDIR=${0%/*}
LOG="${LOG:-/data/local/tmp/apply_fast.log}"

resetprop ro.input.resampling 0
resetprop ro.surface_flinger.max_frame_buffer_acquired_buffers 2
resetprop ro.surface_flinger.use_color_management false
resetprop ro.surface_flinger.has_wide_color_display false
resetprop ro.surface_flinger.has_HDR_display false

resetprop debug.sf.auto_latch_unsignaled 1
resetprop debug.sf.latch_unsignaled 1
resetprop debug.sf.enable_gl_backpressure 0
resetprop debug.sf.luma_sampling 0
resetprop debug.sf.predict_hwc_composition_strategy 0

resetprop debug.sf.use_phase_offsets_as_durations 1
resetprop debug.sf.late.app.duration 18500000
resetprop debug.sf.early.app.duration 18500000
resetprop debug.sf.earlyGl.app.duration 18500000
resetprop debug.sf.late.sf.duration 12500000
resetprop debug.sf.early.sf.duration 12500000
resetprop debug.sf.earlyGl.sf.duration 12500000

ELAN_DIR="/sys/devices/platform/soc/c80000.i2c/i2c-5/5-0010/elan_ktf"
if [ -w "$ELAN_DIR/tp_print_level" ]; then
    echo 3 > "$ELAN_DIR/tp_print_level" 2>/dev/null
fi

echo "0:1324800 1:1785600 2:1785600 3:1785600 4:2131200 5:2131200 6:2131200 7:2419200" > /sys/module/cpu_boost/parameters/input_boost_freq
echo 160 > /sys/module/cpu_boost/parameters/input_boost_ms
echo 1 > /sys/module/cpu_boost/parameters/sched_boost_on_input
echo 1 > /dev/stune/top-app/schedtune.prefer_idle
echo 20 > /dev/stune/top-app/schedtune.boost
echo 1 > /dev/stune/foreground/schedtune.prefer_idle
echo 5 > /dev/stune/foreground/schedtune.boost

echo 0 > /sys/class/kgsl/kgsl-3d0/min_pwrlevel
echo 0 > /sys/class/kgsl/kgsl-3d0/bus_split
echo 250 > /sys/class/kgsl/kgsl-3d0/idle_timer
echo 585000000 > /sys/class/devfreq/soc:qcom,kgsl-busmon/min_freq
echo 10 > /sys/class/devfreq/soc:qcom,cpu-llcc-ddr-bw/polling_interval
echo 10 > /sys/class/devfreq/soc:qcom,cpu-cpu-llcc-bw/polling_interval

echo 2 > /proc/irq/294/smp_affinity_list 2>/dev/null
echo 2 > /proc/irq/426/smp_affinity_list 2>/dev/null
echo 1 > /proc/irq/448/smp_affinity_list 2>/dev/null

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

setprop sys.onyx.idledelay 120000
am broadcast -a action.set_idle_delay --ei delay 120000 </dev/null >/dev/null 2>&1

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

service call SurfaceFlinger 1048697 i32 90 i32 30000 i32 30000 >/dev/null 2>&1
service call SurfaceFlinger 1048705 i32 1 >/dev/null 2>&1
service call SurfaceFlinger 1048712 f 0.45 >/dev/null 2>&1
service call SurfaceFlinger 1048720 f 0.08 >/dev/null 2>&1
service call SurfaceFlinger 1048713 f 10.0 >/dev/null 2>&1
service call SurfaceFlinger 16711695 i32 1 i32 30 >/dev/null 2>&1
service call SurfaceFlinger 16711776 i32 62 >/dev/null 2>&1
service call SurfaceFlinger 16711700 >/dev/null 2>&1
