#!/system/bin/sh
# SPDX-License-Identifier: MIT
MODDIR=${0%/*}
LOG="$MODDIR/last_boot.log"
EXPECTED_STOCK_SF_SHA1="7e6be0da099cba4056de680a2e2334a1228cb9b9"

echo "[$(date)] tabxc-lowlatency v1.2 post-fs-data.sh starting" > "$LOG"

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
resetprop sys.onyx.idledelay 120000

# Dual OTA safety guard before overlaying /system/bin/surfaceflinger prior to init starting surfaceflinger:
INC="$(getprop ro.build.version.onyxincremental)"
STOCK_SHA1="$(sha1sum /system/bin/surfaceflinger 2>/dev/null | cut -d' ' -f1)"

if [ "$INC" = "59" ] && [ "$STOCK_SHA1" = "$EXPECTED_STOCK_SF_SHA1" ] && [ -f "$MODDIR/surfaceflinger_modos" ]; then
    mkdir -p /dev/sf_modos_tmp
    if mount -t tmpfs -o rw,suid,exec,size=16M,mode=0755 tmpfs /dev/sf_modos_tmp >> "$LOG" 2>&1; then
        cp "$MODDIR/surfaceflinger_modos" /dev/sf_modos_tmp/surfaceflinger
        chown 0:2000 /dev/sf_modos_tmp/surfaceflinger
        chmod 0755 /dev/sf_modos_tmp/surfaceflinger
        chcon u:object_r:surfaceflinger_exec:s0 /dev/sf_modos_tmp/surfaceflinger
        mount -o remount,ro,suid,exec /dev/sf_modos_tmp 2>/dev/null
        if mount -o bind,ro /dev/sf_modos_tmp/surfaceflinger /system/bin/surfaceflinger >> "$LOG" 2>&1 || mount -o bind /dev/sf_modos_tmp/surfaceflinger /system/bin/surfaceflinger >> "$LOG" 2>&1; then
            echo "[$(date)] Mounted Modos v4 surfaceflinger overlay cleanly (SHA1=$(sha1sum /system/bin/surfaceflinger | cut -d' ' -f1))" >> "$LOG"
        else
            echo "[$(date)] Bind-mount of surfaceflinger_modos failed; falling back to stock" >> "$LOG"
        fi
    fi
else
    echo "[$(date)] Skipping surfaceflinger_modos overlay (INC=$INC, STOCK_SHA1=$STOCK_SHA1) for OTA safety" >> "$LOG"
fi
