#!/usr/bin/env python3
"""Render a 1236x1648 e-ink weather dashboard PNG for Kindle Paperwhite 5 (11th Gen).

Focused on:
  1. Right-now conditions (temp, feels like, today's H/L, wind, humidity, rain now, sunrise/sunset)
  2. Next 12 hours glanceable strip
  3. 7-day predicted rainfall total + daily bar chart breakdown
"""

from __future__ import annotations

import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFont

# ---------------------------------------------------------------------------
# Configuration (Rohnert Park, CA 94928)
# ---------------------------------------------------------------------------
LOCATION_NAME = os.environ.get("WEATHER_LOCATION", "ROHNERT PARK, CA")
ZIP_CODE = os.environ.get("WEATHER_ZIP", "94928")
LATITUDE = float(os.environ.get("WEATHER_LAT", "38.3396"))
LONGITUDE = float(os.environ.get("WEATHER_LON", "-122.7011"))
TIMEZONE = os.environ.get("WEATHER_TZ", "America/Los_Angeles")

WIDTH = 1236
HEIGHT = 1648

WMO_CODES: dict[int, tuple[str, str]] = {
    0: ("Clear", "clear"),
    1: ("Mostly Clear", "partly_cloudy"),
    2: ("Partly Cloudy", "partly_cloudy"),
    3: ("Overcast", "cloudy"),
    45: ("Fog", "fog"),
    48: ("Freezing Fog", "fog"),
    51: ("Light Drizzle", "drizzle"),
    53: ("Drizzle", "drizzle"),
    55: ("Heavy Drizzle", "drizzle"),
    56: ("Freezing Drizzle", "drizzle"),
    57: ("Freezing Drizzle", "drizzle"),
    61: ("Light Rain", "rain"),
    63: ("Rain", "rain"),
    65: ("Heavy Rain", "heavy_rain"),
    66: ("Freezing Rain", "rain"),
    67: ("Heavy Frz Rain", "heavy_rain"),
    71: ("Light Snow", "snow"),
    73: ("Snow", "snow"),
    75: ("Heavy Snow", "snow"),
    77: ("Snow Grains", "snow"),
    80: ("Light Showers", "rain"),
    81: ("Rain Showers", "rain"),
    82: ("Heavy Showers", "heavy_rain"),
    85: ("Snow Showers", "snow"),
    86: ("Heavy Snow", "snow"),
    95: ("Thunderstorm", "storm"),
    96: ("Thunderstorm", "storm"),
    99: ("Severe Storm", "storm"),
}


# ---------------------------------------------------------------------------
# Font helpers
# ---------------------------------------------------------------------------
def _find_font(bold: bool = False) -> str | None:
    here = Path(__file__).resolve().parent
    candidates = (
        [
            here / "fonts" / "Inter-Bold.ttf",
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
            Path("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
            Path("C:/Windows/Fonts/segoeuib.ttf"),
            Path("C:/Windows/Fonts/arialbd.ttf"),
        ]
        if bold
        else [
            here / "fonts" / "Inter-Regular.ttf",
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
            Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
            Path("C:/Windows/Fonts/segoeui.ttf"),
            Path("C:/Windows/Fonts/arial.ttf"),
        ]
    )
    for p in candidates:
        if p.exists():
            return str(p)
    return None


FONT_REG_PATH = _find_font(bold=False)
FONT_BOLD_PATH = _find_font(bold=True)


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    path = FONT_BOLD_PATH if bold else FONT_REG_PATH
    if path:
        return ImageFont.truetype(path, size)
    return ImageFont.load_default()


# ---------------------------------------------------------------------------
# Data fetching
# ---------------------------------------------------------------------------
def fetch_weather(retries: int = 4) -> dict:
    url = (
        "https://api.open-meteo.com/v1/forecast"
        f"?latitude={LATITUDE}&longitude={LONGITUDE}"
        "&current=temperature_2m,relative_humidity_2m,apparent_temperature,is_day,"
        "precipitation,weather_code,wind_speed_10m,wind_direction_10m"
        "&hourly=temperature_2m,precipitation_probability,precipitation,weather_code"
        "&daily=weather_code,temperature_2m_max,temperature_2m_min,sunrise,sunset,"
        "precipitation_sum,precipitation_probability_max,uv_index_max"
        "&temperature_unit=fahrenheit&wind_speed_unit=mph&precipitation_unit=inch"
        f"&timezone={TIMEZONE.replace('/', '%2F')}"
        "&forecast_days=7"
    )
    delays = [3, 8, 15, 25]
    last_err: Exception | None = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "kindle-weather/1.0"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError) as err:
            last_err = err
            if attempt < retries - 1:
                wait = delays[min(attempt, len(delays) - 1)]
                print(f"Open-Meteo fetch attempt {attempt + 1} failed ({err}); retrying in {wait}s...", file=sys.stderr)
                time.sleep(wait)
    assert last_err is not None
    raise last_err


def fetch_aqi() -> dict | None:
    url = (
        "https://air-quality-api.open-meteo.com/v1/air-quality"
        f"?latitude={LATITUDE}&longitude={LONGITUDE}"
        "&current=us_aqi,pm2_5"
        f"&timezone={TIMEZONE.replace('/', '%2F')}"
    )
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "kindle-weather/1.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def fetch_nws_alerts() -> list[dict]:
    url = f"https://api.weather.gov/alerts/active?point={LATITUDE},{LONGITUDE}"
    try:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "kindle-weather/1.0 (https://github.com/whaleord/kindle-weather)",
                "Accept": "application/geo+json",
            },
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        feats = payload.get("features") or []
        sev_rank = {"Extreme": 0, "Severe": 1, "Moderate": 2, "Minor": 3, "Unknown": 4}
        alerts = []
        for f in feats:
            p = f.get("properties") or {}
            event = (p.get("event") or "").strip()
            if not event:
                continue
            alerts.append(
                {
                    "event": event,
                    "severity": p.get("severity") or "Unknown",
                    "ends": p.get("ends") or p.get("expires") or "",
                }
            )
        alerts.sort(key=lambda a: sev_rank.get(a["severity"], 4))
        return alerts
    except Exception:
        return []


def fetch_spare_the_air() -> bool | None:
    """Return True if a Bay Area Spare the Air Alert is in effect today, False if not, None on error."""
    url = "https://www.sparetheair.org/"
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0 (compatible; kindle-weather/1.0)"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            html = resp.read().decode("utf-8", errors="ignore")

        # 1. Check first panel__7 status box (today's Bay Area status)
        m = re.search(r'class="panel panel__7[^"]*">\s*([^<]+?)\s*</div>', html, re.IGNORECASE)
        if m:
            status = m.group(1).strip().lower()
            if "no alert" in status:
                return False
            if "alert" in status:
                return True

        # 2. Fallback to og:description meta tag
        og = re.search(r'property="og:description"\s+content="([^"]+)"', html, re.IGNORECASE)
        if og:
            desc = og.group(1).lower()
            if "no spare the air alert" in desc:
                return False
            if "spare the air alert" in desc:
                return True
        return None
    except Exception:
        return None


def moon_phase_fraction(dt: datetime) -> float:
    """Return lunar phase fraction in [0, 1): 0=new, 0.25=first quarter, 0.5=full, 0.75=last quarter."""
    ref = datetime(2000, 1, 6, 18, 14, tzinfo=ZoneInfo("UTC"))
    utc_dt = dt.astimezone(ZoneInfo("UTC"))
    days = (utc_dt - ref).total_seconds() / 86400.0
    return (days % 29.53058867) / 29.53058867


def draw_moon_phase(draw: ImageDraw.ImageDraw, cx: int, cy: int, r: int, phase: float) -> None:
    """Draw a crisp 300-DPI e-ink moon phase icon at (cx, cy) with radius r."""
    # Draw filled dark disc (unlit side) + crisp outline
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=30, outline=0, width=2)
    # Scanline render the illuminated portion for pixel-perfect crescents & gibbous phases
    # phase: 0->0.5 waxing (right side lit), 0.5->1.0 waning (left side lit)
    k = math.cos(2.0 * math.pi * phase)  # +1 at new, 0 at quarter, -1 at full
    waxing = phase < 0.5
    for dy in range(-r + 2, r - 1):
        half_w = math.sqrt(max(0.0, (r - 2) ** 2 - dy * dy))
        term_x = k * half_w
        if waxing:
            # Right limb is +half_w, terminator is at term_x
            x0 = int(round(cx + term_x))
            x1 = int(round(cx + half_w))
        else:
            # Left limb is -half_w, terminator is at -term_x
            x0 = int(round(cx - half_w))
            x1 = int(round(cx - term_x))
        if x1 > x0:
            draw.line((x0, cy + dy, x1, cy + dy), fill=255, width=1)
    # Re-stroke clean outer ring
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), outline=0, width=2)


def fmt_alert_end(iso_str: str, tz: ZoneInfo) -> str:
    if not iso_str:
        return ""
    try:
        dt = datetime.fromisoformat(iso_str).astimezone(tz)
        day = dt.strftime("%a")
        hour = dt.hour % 12 or 12
        ampm = "AM" if dt.hour < 12 else "PM"
        return f"Until {day} {hour} {ampm}"
    except Exception:
        return ""


def aqi_category(aqi: int) -> str:
    if aqi <= 50:
        return "GOOD"
    if aqi <= 100:
        return "MODERATE"
    if aqi <= 150:
        return "SENSITIVE"
    if aqi <= 200:
        return "UNHEALTHY"
    if aqi <= 300:
        return "VERY BAD"
    return "HAZARD"


def compass_dir(deg: float) -> str:
    dirs = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    return dirs[int((deg + 22.5) // 45) % 8]


def fmt_time_12h(iso_str: str) -> str:
    dt = datetime.fromisoformat(iso_str)
    hour = dt.hour % 12 or 12
    ampm = "AM" if dt.hour < 12 else "PM"
    return f"{hour}:{dt.minute:02d} {ampm}"


def fmt_hour_short(iso_str: str) -> str:
    dt = datetime.fromisoformat(iso_str)
    hour = dt.hour % 12 or 12
    ampm = "AM" if dt.hour < 12 else "PM"
    return f"{hour} {ampm}"


# ---------------------------------------------------------------------------
# Vector Weather Icons (crisp e-ink shapes)
# ---------------------------------------------------------------------------
def _draw_cloud(draw: ImageDraw.ImageDraw, cx: int, cy: int, scale: float = 1.0, fill: int = 235, outline: int = 0) -> None:
    s = scale
    # Build a clean puffy cloud silhouette using overlapping circles + base rect
    parts = [
        (cx - int(48 * s), cy + int(8 * s), int(34 * s)),
        (cx - int(14 * s), cy - int(18 * s), int(44 * s)),
        (cx + int(34 * s), cy - int(4 * s), int(36 * s)),
        (cx + int(56 * s), cy + int(14 * s), int(26 * s)),
    ]
    w = max(5, int(7 * s))
    # Outer stroke
    for px, py, r in parts:
        draw.ellipse((px - r - w, py - r - w, px + r + w, py + r + w), fill=outline)
    draw.rectangle(
        (cx - int(48 * s), cy + int(4 * s), cx + int(56 * s), cy + int(40 * s) + w),
        fill=outline,
    )
    # Inner fill
    for px, py, r in parts:
        draw.ellipse((px - r, py - r, px + r, py + r), fill=fill)
    draw.rectangle(
        (cx - int(48 * s), cy + int(4 * s), cx + int(56 * s), cy + int(40 * s)),
        fill=fill,
    )


def _draw_sun(draw: ImageDraw.ImageDraw, cx: int, cy: int, r: int = 44) -> None:
    # Rays
    for i in range(8):
        ang = i * math.pi / 4
        x1 = cx + math.cos(ang) * (r + 14)
        y1 = cy + math.sin(ang) * (r + 14)
        x2 = cx + math.cos(ang) * (r + 36)
        y2 = cy + math.sin(ang) * (r + 36)
        draw.line((x1, y1, x2, y2), fill=0, width=8)
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=255, outline=0, width=8)


def _draw_moon(draw: ImageDraw.ImageDraw, cx: int, cy: int, r: int = 56) -> None:
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=0)
    draw.ellipse((cx - r + 26, cy - r - 14, cx + r + 26, cy + r - 14), fill=255)


def draw_weather_icon(draw: ImageDraw.ImageDraw, kind: str, is_day: bool, cx: int, cy: int) -> None:
    if kind == "clear":
        if is_day:
            _draw_sun(draw, cx, cy, r=46)
        else:
            _draw_moon(draw, cx, cy, r=54)
    elif kind == "partly_cloudy":
        if is_day:
            _draw_sun(draw, cx + 36, cy - 34, r=30)
        else:
            _draw_moon(draw, cx + 38, cy - 34, r=34)
        _draw_cloud(draw, cx - 8, cy + 16, scale=0.95, fill=245, outline=0)
    elif kind == "cloudy":
        _draw_cloud(draw, cx + 22, cy - 20, scale=0.78, fill=210, outline=60)
        _draw_cloud(draw, cx - 10, cy + 12, scale=1.0, fill=245, outline=0)
    elif kind == "fog":
        _draw_cloud(draw, cx, cy - 18, scale=0.9, fill=235, outline=0)
        for i, dy in enumerate([34, 54, 74]):
            inset = 12 if i % 2 else 0
            draw.line((cx - 72 + inset, cy + dy, cx + 72 - inset, cy + dy), fill=60, width=7)
    elif kind in ("drizzle", "rain", "heavy_rain"):
        _draw_cloud(draw, cx, cy - 22, scale=0.98, fill=230 if kind != "heavy_rain" else 190, outline=0)
        offsets = [-46, -15, 16, 47] if kind == "heavy_rain" else [-36, 0, 36]
        drop_len = 36 if kind == "heavy_rain" else (28 if kind == "rain" else 18)
        w = 8 if kind == "heavy_rain" else 7
        for i, dx in enumerate(offsets):
            y0 = cy + 32 + (10 if i % 2 else 0)
            draw.line((cx + dx, y0, cx + dx - 10, y0 + drop_len), fill=0, width=w)
    elif kind == "snow":
        _draw_cloud(draw, cx, cy - 22, scale=0.95, fill=240, outline=0)
        for dx, dy in [(-38, 42), (0, 52), (38, 42), (-19, 70), (19, 70)]:
            draw.ellipse((cx + dx - 6, cy + dy - 6, cx + dx + 6, cy + dy + 6), fill=0)
    elif kind == "storm":
        _draw_cloud(draw, cx, cy - 26, scale=0.98, fill=175, outline=0)
        # Lightning bolt
        bolt = [
            (cx + 6, cy + 16),
            (cx - 18, cy + 54),
            (cx + 2, cy + 54),
            (cx - 12, cy + 92),
            (cx + 26, cy + 44),
            (cx + 4, cy + 44),
        ]
        draw.polygon(bolt, fill=0)
    else:
        _draw_cloud(draw, cx, cy, scale=1.0)


# ---------------------------------------------------------------------------
# Main renderer
# ---------------------------------------------------------------------------
def render(
    data: dict,
    out_path: Path,
    aqi_data: dict | None = None,
    alerts: list[dict] | None = None,
    spare_the_air: bool | None = None,
) -> None:
    img = Image.new("L", (WIDTH, HEIGHT), 255)
    draw = ImageDraw.Draw(img)

    tz = ZoneInfo(TIMEZONE)
    now = datetime.now(tz)

    cur = data["current"]
    daily = data["daily"]
    hourly = data["hourly"]

    cur_temp = round(cur["temperature_2m"])
    feels_like = round(cur["apparent_temperature"])
    humidity = round(cur["relative_humidity_2m"])
    wind_speed = round(cur["wind_speed_10m"])
    wind_dir = compass_dir(cur["wind_direction_10m"])
    cur_precip = float(cur.get("precipitation", 0.0) or 0.0)
    cur_code = int(cur["weather_code"])
    is_day = bool(cur.get("is_day", 1))
    cond_label, icon_kind = WMO_CODES.get(cur_code, ("Cloudy", "cloudy"))

    today_hi = round(daily["temperature_2m_max"][0])
    today_lo = round(daily["temperature_2m_min"][0])

    # Choose next sunrise or sunset
    sunrise_dt = datetime.fromisoformat(daily["sunrise"][0]).replace(tzinfo=tz)
    sunset_dt = datetime.fromisoformat(daily["sunset"][0]).replace(tzinfo=tz)
    if now < sunrise_dt:
        sun_label, sun_val = "SUNRISE", fmt_time_12h(daily["sunrise"][0])
    elif now < sunset_dt:
        sun_label, sun_val = "SUNSET", fmt_time_12h(daily["sunset"][0])
    else:
        sun_label = "SUNRISE"
        sun_val = fmt_time_12h(daily["sunrise"][1]) if len(daily["sunrise"]) > 1 else fmt_time_12h(daily["sunrise"][0])

    margin = 64
    right_x = WIDTH - margin

    # -----------------------------------------------------------------------
    # 1. HEADER BAR
    # -----------------------------------------------------------------------
    draw.text((margin, 46), LOCATION_NAME, font=font(34, bold=True), fill=0)
    loc_w = draw.textlength(LOCATION_NAME, font=font(34, bold=True))
    draw.text((margin + loc_w + 16, 51), f"·  {ZIP_CODE}", font=font(27), fill=100)

    date_str = now.strftime("%a, %b %d").upper()
    time_str = fmt_time_12h(now.isoformat())
    header_right = f"{date_str}  ·  {time_str}"
    draw.text((right_x, 51), header_right, font=font(27), fill=75, anchor="ra")
    draw.line((margin, 112, right_x, 112), fill=0, width=3)

    # -----------------------------------------------------------------------
    # 1B. OPTIONAL ALERT / SMOKE / SPARE THE AIR BANNER (0px when quiet, up to 2 lines when active)
    # -----------------------------------------------------------------------
    us_aqi = None
    if aqi_data and isinstance(aqi_data.get("current"), dict):
        raw_aqi = aqi_data["current"].get("us_aqi")
        if raw_aqi is not None:
            us_aqi = round(float(raw_aqi))

    alerts = alerts or []
    smoke_alert = us_aqi is not None and us_aqi > 100

    banner_lines: list[str] = []
    if spare_the_air is True:
        banner_lines.append("SPARE THE AIR ALERT  ·  NO WOOD BURNING TODAY")
    if smoke_alert:
        banner_lines.append(f"AIR QUALITY ALERT  ·  US AQI {us_aqi} ({aqi_category(us_aqi)})")
    for a in alerts:
        end_str = fmt_alert_end(a.get("ends", ""), tz)
        until_part = f"  ·  {end_str}" if end_str else ""
        banner_lines.append(f"{a['event'].upper()}{until_part}")

    # Show up to 2 full lines; only add (+N more) if 3+ items exist
    if len(banner_lines) > 2:
        extra = len(banner_lines) - 2
        banner_lines = [banner_lines[0], f"{banner_lines[1]}  (+{extra} more)"]

    n_banner = len(banner_lines)
    if n_banner == 1:
        b_top, b_bot = 124, 174
        draw.rounded_rectangle((margin, b_top, right_x, b_bot), radius=10, fill=0)
        b_size = 24
        while b_size > 17 and draw.textlength(banner_lines[0], font=font(b_size, bold=True)) > (right_x - margin - 40):
            b_size -= 1
        draw.text((WIDTH // 2, (b_top + b_bot) // 2), banner_lines[0], font=font(b_size, bold=True), fill=255, anchor="mm")
    elif n_banner >= 2:
        b_top, b_bot = 122, 198
        draw.rounded_rectangle((margin, b_top, right_x, b_bot), radius=10, fill=0)
        for li, line in enumerate(banner_lines[:2]):
            b_size = 22
            while b_size > 16 and draw.textlength(line, font=font(b_size, bold=True)) > (right_x - margin - 40):
                b_size -= 1
            ly = b_top + (22 if li == 0 else 54)
            draw.text((WIDTH // 2, ly), line, font=font(b_size, bold=True), fill=(255 if li == 0 else 225), anchor="mm")

    # -----------------------------------------------------------------------
    # 2. RIGHT NOW HERO
    # -----------------------------------------------------------------------
    temp_str = f"{cur_temp}°"
    if n_banner >= 2:
        draw.text((margin - 8, 198), temp_str, font=font(190, bold=True), fill=0)
        sub_str = f"Feels like {feels_like}°   ·   H {today_hi}°   L {today_lo}°"
        draw.text((margin, 412), sub_str, font=font(32), fill=55)
        icon_cx = WIDTH - 250
        icon_cy = 294
        draw_weather_icon(draw, icon_kind, is_day, icon_cx, icon_cy)
        draw.text((icon_cx, 410), cond_label, font=font(35, bold=True), fill=0, anchor="ma")
    elif n_banner == 1:
        draw.text((margin - 8, 176), temp_str, font=font(206, bold=True), fill=0)
        sub_str = f"Feels like {feels_like}°   ·   H {today_hi}°   L {today_lo}°"
        draw.text((margin, 410), sub_str, font=font(33), fill=55)
        icon_cx = WIDTH - 250
        icon_cy = 282
        draw_weather_icon(draw, icon_kind, is_day, icon_cx, icon_cy)
        draw.text((icon_cx, 408), cond_label, font=font(36, bold=True), fill=0, anchor="ma")
    else:
        draw.text((margin - 8, 128), temp_str, font=font(235, bold=True), fill=0)
        sub_str = f"Feels like {feels_like}°   ·   H {today_hi}°   L {today_lo}°"
        draw.text((margin, 398), sub_str, font=font(34), fill=55)
        icon_cx = WIDTH - 250
        icon_cy = 258
        draw_weather_icon(draw, icon_kind, is_day, icon_cx, icon_cy)
        draw.text((icon_cx, 396), cond_label, font=font(38, bold=True), fill=0, anchor="ma")

    # 5-column right-now metrics bar
    bar_top = 474
    bar_bot = 602
    draw.line((margin, bar_top, right_x, bar_top), fill=170, width=2)
    draw.line((margin, bar_bot, right_x, bar_bot), fill=170, width=2)

    if cur_precip >= 0.01:
        rain_now_str = f'{cur_precip:.2f}"/hr'
    elif cur_precip > 0.0 or icon_kind in ("drizzle", "rain", "heavy_rain", "storm"):
        rain_now_str = "Trace"
    elif icon_kind == "snow":
        rain_now_str = "Snow"
    else:
        rain_now_str = "Dry"
    sta_val = "YES" if spare_the_air is True else ("No" if spare_the_air is False else "—")
    metrics = [
        ("WIND", f"{wind_speed} mph {wind_dir}"),
        ("HUMIDITY", f"{humidity}%"),
        ("RAIN NOW", rain_now_str),
        (sun_label, sun_val),
        ("SPARE THE AIR", sta_val),
    ]
    col_w = (right_x - margin) / len(metrics)
    moon_phase = moon_phase_fraction(now)
    for idx, (lbl, val) in enumerate(metrics):
        cx = int(margin + col_w * idx + col_w / 2)
        if idx > 0:
            vx = int(margin + col_w * idx)
            draw.line((vx, bar_top + 18, vx, bar_bot - 18), fill=200, width=2)
        if idx == 3:
            lbl_f = font(19, bold=True)
            lbl_w = draw.textlength(lbl, font=lbl_f)
            total_w = lbl_w + 8 + 22
            start_x = cx - total_w / 2
            draw.text((start_x, bar_top + 23), lbl, font=lbl_f, fill=100, anchor="la")
            draw_moon_phase(draw, int(start_x + lbl_w + 19), bar_top + 33, 10, moon_phase)
        else:
            draw.text((cx, bar_top + 23), lbl, font=font(19, bold=True), fill=100, anchor="ma")

        if idx == 4 and spare_the_air is True:
            # Inverted black pill when Spare the Air Alert is YES
            draw.rounded_rectangle((cx - 52, bar_top + 56, cx + 52, bar_top + 102), radius=8, fill=0)
            draw.text((cx, bar_top + 79), val, font=font(30, bold=True), fill=255, anchor="mm")
        else:
            draw.text((cx, bar_top + 62), val, font=font(30, bold=True), fill=0, anchor="ma")

    # -----------------------------------------------------------------------
    # 3. NEXT 12 HOURS STRIP (6 steps, every 2 hours)
    # -----------------------------------------------------------------------
    draw.text((margin, 632), "NEXT 12 HOURS", font=font(22, bold=True), fill=95)

    # Find first hourly slot >= current hour
    cur_hour_str = now.strftime("%Y-%m-%dT%H:00")
    start_idx = 0
    for i, t in enumerate(hourly["time"]):
        if t >= cur_hour_str:
            start_idx = i + 1  # start at next hour
            break

    slots = []
    for step in range(6):
        hi = start_idx + step * 2
        if hi < len(hourly["time"]):
            slots.append(
                (
                    fmt_hour_short(hourly["time"][hi]),
                    round(hourly["temperature_2m"][hi]),
                    int(hourly["precipitation_probability"][hi] or 0),
                    float(hourly["precipitation"][hi] or 0.0),
                )
            )

    strip_top = 672
    slot_w = (right_x - margin) / max(1, len(slots))
    for idx, (t_lbl, t_val, pop, prec) in enumerate(slots):
        cx = int(margin + slot_w * idx + slot_w / 2)
        draw.text((cx, strip_top), t_lbl, font=font(24, bold=True), fill=80, anchor="ma")
        draw.text((cx, strip_top + 36), f"{t_val}°", font=font(42, bold=True), fill=0, anchor="ma")
        pop_text = f"{pop}%" if prec < 0.01 else f'{pop}% · {prec:.2f}"'
        draw.text((cx, strip_top + 92), pop_text, font=font(22, bold=(pop >= 50)), fill=(0 if pop >= 50 else 105), anchor="ma")

        # Mini rain probability bar
        bar_w = int(slot_w - 42)
        bx0 = cx - bar_w // 2
        by0 = strip_top + 128
        draw.rounded_rectangle((bx0, by0, bx0 + bar_w, by0 + 10), radius=4, fill=230)
        if pop > 0:
            fill_w = max(8, int(bar_w * pop / 100))
            draw.rounded_rectangle((bx0, by0, bx0 + fill_w, by0 + 10), radius=4, fill=(20 if pop >= 40 else 120))

    # -----------------------------------------------------------------------
    # 4. BOTTOM HALF: 7-DAY RAINFALL (WET WEEK) OR 7-DAY TEMP + AQI/UV (DRY WEEK)
    # -----------------------------------------------------------------------
    draw.line((margin, 846, right_x, 846), fill=0, width=5)

    daily_rain = [float(x or 0.0) for x in daily["precipitation_sum"][:7]]
    daily_pop = [int(x or 0) for x in daily["precipitation_probability_max"][:7]]
    daily_dates = daily["time"][:7]
    total_rain = sum(daily_rain)

    badge_w = 340
    badge_h = 104
    badge_x0 = right_x - badge_w
    badge_y0 = 872
    badge_mid_y = badge_y0 + badge_h // 2

    chart_left = margin + 56
    chart_right = right_x
    chart_top = 1072
    chart_bottom = 1412
    chart_h = chart_bottom - chart_top
    n_days = len(daily_dates)
    day_col_w = (chart_right - chart_left) / max(1, n_days)

    if total_rain >= 0.05:
        # ---- WET WEEK: 7-DAY RAINFALL BAR CHART ----
        draw.text((margin, 874), "7-DAY RAINFALL", font=font(46, bold=True), fill=0)
        draw.text((margin, 934), "Predicted daily total (inches)", font=font(26), fill=90)

        draw.rounded_rectangle(
            (badge_x0, badge_y0, right_x, badge_y0 + badge_h),
            radius=16,
            fill=0,
        )
        total_str = f'{total_rain:.2f}"'
        draw.text((badge_x0 + 28, badge_mid_y), total_str, font=font(58, bold=True), fill=255, anchor="lm")
        draw.text((right_x - 24, badge_mid_y - 14), "7-DAY", font=font(20, bold=True), fill=210, anchor="rm")
        draw.text((right_x - 24, badge_mid_y + 14), "TOTAL", font=font(20, bold=True), fill=210, anchor="rm")

        max_day = max(daily_rain) if daily_rain else 0.0
        if max_day <= 0.85:
            y_max = 1.0
        elif max_day <= 1.3:
            y_max = 1.5
        elif max_day <= 1.8:
            y_max = 2.0
        else:
            y_max = math.ceil((max_day * 1.15) * 2) / 2.0

        for frac in (0.5, 1.0):
            gy = int(chart_bottom - chart_h * frac)
            for x in range(chart_left, chart_right, 16):
                draw.line((x, gy, min(x + 8, chart_right), gy), fill=190, width=2)
            lbl_val = y_max * frac
            lbl = f"{lbl_val:.2f}".rstrip("0").rstrip(".") + '"'
            draw.text((chart_left - 12, gy), lbl, font=font(20), fill=120, anchor="rm")

        draw.line((chart_left, chart_bottom, chart_right, chart_bottom), fill=0, width=3)

        bar_w = int(day_col_w * 0.56)
        for i in range(n_days):
            rain = daily_rain[i]
            pop = daily_pop[i]
            dt = datetime.fromisoformat(daily_dates[i])
            day_name = "TODAY" if i == 0 else dt.strftime("%a").upper()
            date_lbl = dt.strftime("%b %d").replace(" 0", " ")

            cx = int(chart_left + day_col_w * i + day_col_w / 2)
            bx0 = cx - bar_w // 2
            bx1 = cx + bar_w // 2

            if rain >= 0.01:
                bh = max(12, int((rain / y_max) * chart_h))
                by0 = chart_bottom - bh
                draw.rounded_rectangle((bx0, by0, bx1, chart_bottom), radius=8, fill=15)
                draw.rectangle((bx0, chart_bottom - 8, bx1, chart_bottom), fill=15)
                val_lbl = f'{rain:.2f}"'
                val_font = font(28, bold=True)
                bbox = draw.textbbox((cx, by0 - 12), val_lbl, font=val_font, anchor="mb")
                draw.rectangle((bbox[0] - 6, bbox[1] - 4, bbox[2] + 6, bbox[3] + 4), fill=255)
                draw.text((cx, by0 - 12), val_lbl, font=val_font, fill=0, anchor="mb")
            else:
                draw.rectangle((bx0, chart_bottom - 4, bx1, chart_bottom), fill=185)
                draw.text((cx, chart_bottom - 14), '0"', font=font(24), fill=155, anchor="mb")

            draw.text((cx, chart_bottom + 20), day_name, font=font(26, bold=True), fill=(0 if i == 0 else 40), anchor="ma")
            draw.text((cx, chart_bottom + 56), date_lbl, font=font(21), fill=105, anchor="ma")
            pop_fill = 0 if pop >= 50 else 130
            draw.text((cx, chart_bottom + 92), f"{pop}%", font=font(24, bold=(pop >= 50)), fill=pop_fill, anchor="ma")
    else:
        # ---- DRY WEEK: 7-DAY HIGH/LOW TEMP RANGE + US AQI & UV ----
        uv_list = daily.get("uv_index_max") or []
        today_uv = round(float(uv_list[0])) if uv_list and uv_list[0] is not None else None
        uv_note = f"  ·  Peak UV {today_uv}" if today_uv is not None else ""

        draw.text((margin, 874), "7-DAY OUTLOOK", font=font(46, bold=True), fill=0)
        draw.text((margin, 934), f'Dry week (0.00" rain){uv_note}', font=font(26), fill=90)

        # Top-right AQI badge (reuses us_aqi parsed above)
        draw.rounded_rectangle(
            (badge_x0, badge_y0, right_x, badge_y0 + badge_h),
            radius=16,
            fill=0,
        )
        if us_aqi is not None:
            draw.text((badge_x0 + 30, badge_mid_y), str(us_aqi), font=font(58, bold=True), fill=255, anchor="lm")
            draw.text((right_x - 24, badge_mid_y - 14), "US AQI", font=font(20, bold=True), fill=210, anchor="rm")
            draw.text((right_x - 24, badge_mid_y + 14), aqi_category(us_aqi), font=font(20, bold=True), fill=255, anchor="rm")
        else:
            draw.text((badge_x0 + 28, badge_mid_y), '0.00"', font=font(54, bold=True), fill=255, anchor="lm")
            draw.text((right_x - 24, badge_mid_y - 14), "7-DAY", font=font(20, bold=True), fill=210, anchor="rm")
            draw.text((right_x - 24, badge_mid_y + 14), "DRY", font=font(20, bold=True), fill=255, anchor="rm")

        daily_hi = [round(float(x)) for x in daily["temperature_2m_max"][:7]]
        daily_lo = [round(float(x)) for x in daily["temperature_2m_min"][:7]]
        daily_codes = [int(x or 0) for x in daily["weather_code"][:7]]

        t_min = min(daily_lo)
        t_max = max(daily_hi)
        # Pad vertical scale to nice 10-degree boundaries with room for labels
        y_lo = math.floor((t_min - 5) / 10) * 10
        y_hi = math.ceil((t_max + 5) / 10) * 10
        if y_hi - y_lo < 20:
            y_hi = y_lo + 20

        range_top = chart_top + 28
        range_bot = chart_bottom - 38
        range_h = range_bot - range_top

        def temp_to_y(t: float) -> int:
            return int(range_bot - ((t - y_lo) / (y_hi - y_lo)) * range_h)

        # Horizontal dashed gridlines at clean 20° or 10° intervals
        step = 20 if (y_hi - y_lo) > 40 else 10
        first_tick = math.ceil(y_lo / step) * step
        for tick in range(first_tick, y_hi + 1, step):
            gy = temp_to_y(tick)
            if range_top - 10 <= gy <= range_bot + 10:
                for x in range(chart_left, chart_right, 16):
                    draw.line((x, gy, min(x + 8, chart_right), gy), fill=195, width=2)
                draw.text((chart_left - 12, gy), f"{tick}°", font=font(20), fill=120, anchor="rm")

        draw.line((chart_left, chart_bottom, chart_right, chart_bottom), fill=0, width=3)

        pill_w = 34
        short_conds = {
            "clear": "Clear",
            "partly_cloudy": "Pt Cldy",
            "cloudy": "Cloudy",
            "fog": "Fog",
            "drizzle": "Drizzle",
            "rain": "Rain",
            "heavy_rain": "Rain",
            "snow": "Snow",
            "storm": "Storm",
        }
        for i in range(n_days):
            hi = daily_hi[i]
            lo = daily_lo[i]
            dt = datetime.fromisoformat(daily_dates[i])
            day_name = "TODAY" if i == 0 else dt.strftime("%a").upper()
            date_lbl = dt.strftime("%b %d").replace(" 0", " ")
            _, kind = WMO_CODES.get(daily_codes[i], ("Clear", "clear"))
            cond_short = short_conds.get(kind, "Clear")

            cx = int(chart_left + day_col_w * i + day_col_w / 2)
            y_top = temp_to_y(hi)
            y_bot = temp_to_y(lo)
            if y_bot - y_top < 18:
                mid = (y_top + y_bot) // 2
                y_top, y_bot = mid - 9, mid + 9

            px0 = cx - pill_w // 2
            px1 = cx + pill_w // 2
            draw.rounded_rectangle((px0, y_top, px1, y_bot), radius=pill_w // 2, fill=(10 if i == 0 else 45))

            # High label above pill (with white knockout over dashed lines)
            hi_str = f"{hi}°"
            hi_f = font(30, bold=True)
            hb = draw.textbbox((cx, y_top - 10), hi_str, font=hi_f, anchor="mb")
            draw.rectangle((hb[0] - 6, hb[1] - 3, hb[2] + 6, hb[3] + 3), fill=255)
            draw.text((cx, y_top - 10), hi_str, font=hi_f, fill=0, anchor="mb")

            # Low label below pill (with white knockout)
            lo_str = f"{lo}°"
            lo_f = font(26)
            lb = draw.textbbox((cx, y_bot + 10), lo_str, font=lo_f, anchor="ma")
            draw.rectangle((lb[0] - 6, lb[1] - 3, lb[2] + 6, lb[3] + 3), fill=255)
            draw.text((cx, y_bot + 10), lo_str, font=lo_f, fill=75, anchor="ma")

            draw.text((cx, chart_bottom + 20), day_name, font=font(26, bold=True), fill=(0 if i == 0 else 40), anchor="ma")
            draw.text((cx, chart_bottom + 56), date_lbl, font=font(21), fill=105, anchor="ma")
            draw.text((cx, chart_bottom + 92), cond_short, font=font(22, bold=(i == 0)), fill=70, anchor="ma")

    # -----------------------------------------------------------------------
    # 5. FOOTER
    # -----------------------------------------------------------------------
    draw.line((margin, 1574, right_x, 1574), fill=200, width=2)
    draw.text((margin, 1590), "Open-Meteo  ·  94928 Rohnert Park", font=font(20), fill=115)
    draw.text((right_x, 1590), f"Updated {time_str}", font=font(20), fill=115, anchor="ra")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, format="PNG", optimize=True)


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    flags = {a for a in sys.argv[1:] if a.startswith("--")}
    out = Path(args[0]) if args else Path("output/weather.png")
    try:
        data = fetch_weather()
    except Exception as err:
        if "--soft-fail" in flags:
            print(f"Skipping render due to transient upstream error: {err}", file=sys.stderr)
            return 0
        raise
    aqi_data = fetch_aqi()
    alerts = fetch_nws_alerts()
    sta = fetch_spare_the_air()
    if "--simulate-dry" in flags:
        data["daily"]["precipitation_sum"] = [0.0] * 7
        data["daily"]["precipitation_probability_max"] = [0] * 7
        data["daily"]["weather_code"] = [0, 1, 2, 0, 0, 45, 1]
    if "--simulate-smoke" in flags:
        aqi_data = {"current": {"us_aqi": 148, "pm2_5": 54.0}}
        alerts = []
        sta = True
    if "--no-alerts" in flags:
        alerts = []
    render(data, out, aqi_data=aqi_data, alerts=alerts, spare_the_air=sta)
    print(f"Rendered {out} ({WIDTH}x{HEIGHT}, alerts={len(alerts)}, spare_the_air={sta})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
