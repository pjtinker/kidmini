"""Optional: failure detection while printing (spaghetti / part knocked off the bed).

Uses the open-source Obico detection model running locally as its `ml_api`
container (from github.com/TheSpaghettiDetective/obico-server). That container
fetches a snapshot URL and returns detections:

    GET {obico_ml_url}/p/?img=<snapshot url>  ->  {"detections": [[label, conf, [xc, yc, w, h]], ...]}

We smooth the score and pause the print after several bad frames in a row.
Treat this as experimental: verify the endpoint against the version you deploy.
"""

from __future__ import annotations

import httpx


class FailureMonitor:
    def __init__(self, ml_url: str, snapshot_url: str, threshold: float, consecutive: int):
        self.ml_url = ml_url.rstrip("/")
        self.snapshot_url = snapshot_url
        self.threshold = threshold
        self.consecutive = consecutive
        self.client = httpx.AsyncClient(timeout=20)
        self.reset()

    def reset(self):
        self.ewm = 0.0
        self.bad = 0
        self.last_p = 0.0

    @property
    def enabled(self) -> bool:
        return bool(self.ml_url)

    async def sample(self) -> bool:
        """Returns True when the print looks failed and should be paused."""
        r = await self.client.get(f"{self.ml_url}/p/", params={"img": self.snapshot_url})
        r.raise_for_status()
        dets = r.json().get("detections", [])
        p = min(1.0, sum(float(d[1]) for d in dets))
        self.last_p = p
        self.ewm = 0.7 * self.ewm + 0.3 * p
        self.bad = self.bad + 1 if self.ewm > self.threshold else 0
        return self.bad >= self.consecutive
