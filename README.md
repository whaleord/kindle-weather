# Kindle Weather Station (Rohnert Park, 94928)

A minimal, high-contrast e-ink weather dashboard rendered at **1236 × 1648** for Kyle's jailbroken **Kindle Paperwhite 5 (11th Gen)**.

## What's on screen
- **Right Now:** Current temperature, feels like, today's high/low, vector weather icon, wind, humidity, current rain rate, and next sunrise/sunset.
- **Next 12 Hours:** Glanceable 2-hour strip with temperature and rain chance.
- **7-Day Rainfall:** Big total predicted rainfall badge + daily bar chart in inches and rain probability %.

## How it works
1. **GitHub Actions** (`.github/workflows/update-weather.yml`) runs `render_weather.py` every 30 minutes using free [Open-Meteo](https://open-meteo.com/) data and publishes `weather.png` to GitHub Pages:
   - Live PNG: `https://whaleord.github.io/kindle-weather/weather.png`
   - Web preview: `https://whaleord.github.io/kindle-weather/`
2. **Kindle Script** (`kindle/weather_station.sh`) stops the stock Kindle UI (eliminating the sleep badge/screensaver), fetches `weather.png`, renders it full-screen, and suspends via `rtcwake` between refreshes.

## Local Preview
```powershell
uv run --with pillow --with tzdata python render_weather.py output/weather.png
```
