#!/bin/sh
# Kindle Paperwhite 5 (11th Gen, 1236x1648) Weather Station loop
# Fetches the latest GitHub Pages weather PNG, renders it full-screen with no sleep badge,
# and suspends to RAM via rtcwake between refreshes.

WEATHER_URL="https://whaleord.github.io/kindle-weather/weather.png"
IMG_TMP="/tmp/weather_new.png"
IMG_CUR="/tmp/weather.png"
REFRESH_SECS=1800   # 30 minutes
PID_FILE="/tmp/weather_station.pid"
LOG_FILE="/mnt/us/weather_station.log"

log() {
    echo "$(date '+%Y-%m-%d %H:%M:%S') $1" >> "$LOG_FILE"
}

# Find fbink (bundled with KOReader) or fall back to built-in eips
FBINK=""
for cand in /mnt/us/koreader/fbink /usr/bin/fbink /mnt/us/extensions/MRInstaller/bin/PW2/fbink; do
    if [ -x "$cand" ]; then
        FBINK="$cand"
        break
    fi
done

draw_image() {
    if [ -n "$FBINK" ]; then
        "$FBINK" -c -f -g "file=$1,w=1236,h=1648,dither"
    else
        eips -c
        eips -g "$1"
    fi
}

draw_status() {
    if [ -n "$FBINK" ]; then
        "$FBINK" -q -x 2 -y 1 "$1"
    else
        eips 2 1 "$1"
    fi
}

cleanup() {
    log "Exiting Weather Station, restarting framework..."
    rm -f "$PID_FILE"
    lipc-set-prop com.lab126.powerd preventScreenSaver 0 2>/dev/null || true
    start framework 2>/dev/null || start lab126_gui 2>/dev/null || true
    exit 0
}
trap cleanup INT TERM

echo $$ > "$PID_FILE"
log "Starting Weather Station (fbink=${FBINK:-none})"

# Stop stock Kindle UI so the sleep patch / screensaver never draws over our image
lipc-set-prop com.lab126.powerd preventScreenSaver 1 2>/dev/null || true
stop framework 2>/dev/null || true
stop lab126_gui 2>/dev/null || true
sleep 2

# Turn off frontlight to save battery (adjust to e.g. 2 if you want a faint glow)
lipc-set-prop com.lab126.powerd flIntensity 0 2>/dev/null || true

while true; do
    # Ensure Wi-Fi is awake
    lipc-set-prop com.lab126.wifid enable 1 2>/dev/null || true
    lipc-set-prop com.lab126.cmd wirelessEnable 1 2>/dev/null || true

    # Wait up to 30s for Wi-Fi connection
    CONNECTED=0
    for i in $(seq 1 15); do
        if ping -c 1 -W 2 1.1.1.1 >/dev/null 2>&1; then
            CONNECTED=1
            break
        fi
        sleep 2
    done

    if [ "$CONNECTED" -eq 1 ]; then
        if curl -fsSL --max-time 25 "${WEATHER_URL}?t=$(date +%s)" -o "$IMG_TMP" 2>>"$LOG_FILE"; then
            mv -f "$IMG_TMP" "$IMG_CUR"
            draw_image "$IMG_CUR"
            log "Updated weather display"
        else
            log "Download failed"
            rm -f "$IMG_TMP"
        fi
    else
        log "Wi-Fi not connected; skipping refresh"
    fi

    # Turn off Wi-Fi before deep sleep to maximize battery life
    lipc-set-prop com.lab126.cmd wirelessEnable 0 2>/dev/null || true
    sleep 2

    # Deep sleep for REFRESH_SECS using hardware RTC wake (no screensaver!)
    if command -v rtcwake >/dev/null 2>&1; then
        rtcwake -m mem -s "$REFRESH_SECS" 2>>"$LOG_FILE" || sleep "$REFRESH_SECS"
    else
        sleep "$REFRESH_SECS"
    fi
done
