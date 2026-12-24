const DISPATCH_URL =
  "https://api.github.com/repos/whaleord/kindle-weather/actions/workflows/update-weather.yml/dispatches";

function getPacificHour() {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: "America/Los_Angeles",
    hour: "numeric",
    hour12: false,
  }).formatToParts(new Date());
  const h = Number(parts.find((p) => p.type === "hour")?.value ?? 12);
  return h === 24 ? 0 : h;
}

export default {
  async fetch() {
    return new Response("kindle-weather-cron active\n", {
      status: 200,
      headers: { "content-type": "text/plain" },
    });
  },

  async scheduled(event, env, ctx) {
    const hourPT = getPacificHour();
    if (hourPT >= 23 || hourPT < 6) {
      console.log(`Skipping overnight refresh (hourPT=${hourPT})`);
      return;
    }

    if (!env.GH_TOKEN) {
      console.error("Missing GH_TOKEN secret");
      return;
    }

    const resp = await fetch(DISPATCH_URL, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${env.GH_TOKEN}`,
        Accept: "application/vnd.github+json",
        "User-Agent": "kindle-weather-cron/1.0",
        "X-GitHub-Api-Version": "2022-11-28",
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ ref: "main" }),
    });

    if (!resp.ok) {
      const body = await resp.text();
      console.error(`GitHub dispatch failed: ${resp.status} ${body}`);
    } else {
      console.log(`Dispatched update-weather.yml (hourPT=${hourPT})`);
    }
  },
};
