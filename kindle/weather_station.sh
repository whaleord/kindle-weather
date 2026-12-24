#!/bin/sh
# Kindle Paperwhite 5 (11th Gen, 1236x1648) Weather Station daemon
# - Stops stock Kindle UI (lab126_gui) so the sleep patch/screensaver never appears
# - Fetches https://whaleord.github.io/kindle-weather/weather.png every 15 min (6 AM - 11 PM)
# - Deep-sleeps overnight (11 PM - 6 AM) via hardware rtcwake to maximize battery life
# - Hold power button (~7-10s) to reboot back into normal Kindle mode anytime

WEATHER_URL="https://whaleord.github.io/kindle-weather/weather.png"
IMG_TMP="/tmp/weather_new.png"
IMG_CUR="/tmp/weather.png"
PID_FILE="/tmp/weather_station.pid"
LOG_FILE="/mnt/us/weather_station/weather.log"
FBINK="/mnt/us/koreader/fbink"

DAY_REFRESH_SECS=900    # 15 minutes (6:00 AM - 10:59 PM)
NIGHT_START_HOUR=23     # 11:00 PM
NIGHT_END_HOUR=6        # 6:00 AM

mkdir -p /mnt/us/weather_station

log() {
    # Keep log compact (last ~200 lines)
    if [ -f "$LOG_FILE" ] && [ "$(wc -l < "$LOG_FILE" 2>/dev/null || echo 0)" -gt 250 ]; then
        tail -n 100 "$LOG_FILE" > "${LOG_FILE}.tmp" && mv -f "${LOG_FILE}.tmp" "$LOG_FILE"
    fi
    echo "$(date '+%Y-%m-%d %H:%M:%S') $1" >> "$LOG_FILE"
}

draw_image() {
    eips -c
    eips -f -g "$1"
    if [ -x "$FBINK" ]; then
        BATT="$(gasgauge-info -c 2>/dev/null || true)"
        BATT_NUM="$(echo "$BATT" | tr -dc '0-9')"
        if [ -n "$BATT_NUM" ] && [ "$BATT_NUM" -lt 15 ]; then
            "$FBINK" -q -m -y -1 -S 2 -i " CHARGE SOON (${BATT}) " 2>/dev/null || true
        elif [ -n "$BATT" ]; then
            "$FBINK" -q -m -y -1 -S 2 "Batt ${BATT}" 2>/dev/null || true
        fi
    fi
}

calc_sleep_secs() {
    # Strip leading zeros safely for sh arithmetic
    H="$(date +%H | sed 's/^0*//')"
    M="$(date +%M | sed 's/^0*//')"
    S="$(date +%S | sed 's/^0*//')"
    H="${H:-0}"
    M="${M:-0}"
    S="${S:-0}"

    if [ "$H" -ge "$NIGHT_START_HOUR" ]; then
        # Sleep from now until tomorrow 06:00
        NOW_SECS=$(( H * 3600 + M * 60 + S ))
        TARGET_SECS=$(( (24 + NIGHT_END_HOUR) * 3600 ))
        echo $(( TARGET_SECS - NOW_SECS ))
    elif [ "$H" -lt "$NIGHT_END_HOUR" ]; then
        # Sleep from now until today 06:00
        NOW_SECS=$(( H * 3600 + M * 60 + S ))
        TARGET_SECS=$(( NIGHT_END_HOUR * 3600 ))
        echo $(( TARGET_SECS - NOW_SECS ))
    else
        echo "$DAY_REFRESH_SECS"
    fi
}

# Prevent duplicate instances
if [ -f "$PID_FILE" ]; then
    OLD_PID="$(cat "$PID_FILE" 2>/dev/null || true)"
    if [ -n "$OLD_PID" ] && kill -0 "$OLD_PID" 2>/dev/null; then
        kill "$OLD_PID" 2>/dev/null || true
        sleep 1
    fi
fi
echo $$ > "$PID_FILE"

log "Starting Weather Station (PID=$$)"

# Stop KOReader if running, then stop stock Kindle UI (lab126_gui) cleanly
# Trap SIGTERM while stopping lab126_gui so we don't get killed by its teardown
trap "" TERM
lipc-set-prop com.lab126.powerd preventScreenSaver 1 2>/dev/null || true
killall reader.lua 2>/dev/null || true
stop lab126_gui 2>/dev/null || true
usleep 1250000 2>/dev/null || sleep 2
trap - TERM

# Turn off frontlight so battery lasts weeks
lipc-set-prop com.lab126.powerd flIntensity 0 2>/dev/null || true

while true; do
    # Wake Wi-Fi
    lipc-set-prop com.lab126.cmd wirelessEnable 1 2>/dev/null || true

    # Wait up to 35s for Wi-Fi
    CONNECTED=0
    for i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18; do
        if ping -c 1 -W 2 1.1.1.1 >/dev/null 2>&1; then
            CONNECTED=1
            break
        fi
        sleep 2
    done

    if [ "$CONNECTED" -eq 1 ]; then
        if curl -fsSL --max-time 25 "${WEATHER_URL}?t=$(date +%s)" -o "$IMG_TMP" 2>>"$LOG_FILE"; then
            NEW_MD5="$(md5sum "$IMG_TMP" 2>/dev/null | awk '{print $1}')"
            OLD_MD5="$(md5sum "$IMG_CUR" 2>/dev/null | awk '{print $1}')"
            if [ -n "$NEW_MD5" ] && [ "$NEW_MD5" = "$OLD_MD5" ]; then
                rm -f "$IMG_TMP"
                log "Image unchanged; skipped flash"
            else
                mv -f "$IMG_TMP" "$IMG_CUR"
                draw_image "$IMG_CUR"
                log "Refreshed display (batt=$(gasgauge-info -c 2>/dev/null || echo ?))"
            fi
        else
            log "Download failed"
            rm -f "$IMG_TMP"
        fi
    else
        log "Wi-Fi not ready after 35s; skipping refresh"
    fi

    # Turn Wi-Fi off before deep sleep to save battery
    lipc-set-prop com.lab126.cmd wirelessEnable 0 2>/dev/null || true
    sleep 2

    SLEEP_SECS="$(calc_sleep_secs)"
    log "Sleeping ${SLEEP_SECS}s"

    # Deep sleep via hardware RTC wake (no screensaver!)
    if command -v rtcwake >/dev/null 2>&1; then
        rtcwake -m mem -s "$SLEEP_SECS" 2>>"$LOG_FILE" || sleep "$SLEEP_SECS"
    else
        sleep "$SLEEP_SECS"
    fi
done
