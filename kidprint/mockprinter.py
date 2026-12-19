"""A fake PrusaLink printer for developing without the real MINI on the network.

Implements the subset of the v1 API KidPrint uses, with digest auth, and runs
prints at an accelerated speed. Start it with:

    python -m kidprint.mockprinter --port 8099 --speed 60
"""

from __future__ import annotations

import argparse
import hashlib
import os
import time

from fastapi import FastAPI, Request, Response

USER, PASSWORD, REALM = "maker", os.environ.get("MOCK_PASSWORD", "mockpass"), "Printer API"


class MockState:
    def __init__(self, speed: float):
        self.speed = speed
        self.files: dict[str, bytes] = {}
        self.state = "IDLE"
        self.job_id = 0
        self.job_file: str | None = None
        self.job_total = 0.0
        self.job_started = 0.0
        self.paused_at: float | None = None
        self.paused_total = 0.0

    def _elapsed(self) -> float:
        now = self.paused_at or time.time()
        return (now - self.job_started - self.paused_total) * self.speed

    def tick(self):
        if self.state == "PRINTING" and self._elapsed() >= self.job_total:
            self.state = "FINISHED"

    def start(self, name: str):
        self.tick()
        if self.state in ("PRINTING", "PAUSED", "BUSY"):
            return False
        self.job_id += 1
        self.job_file = name
        self.job_total = 20.0 if "park" in name else 600.0  # "seconds" at speed 1
        self.job_started = time.time()
        self.paused_at, self.paused_total = None, 0.0
        self.state = "PRINTING"
        return True


def create_app(speed: float = 60.0) -> FastAPI:
    app = FastAPI(title="Mock PrusaLink")
    st = MockState(speed)
    app.state.mock = st

    @app.middleware("http")
    async def digest(request: Request, call_next):
        h = request.headers.get("authorization", "")
        if h.startswith("Digest "):
            parts = dict(
                p.strip().split("=", 1) for p in h[7:].split(",") if "=" in p
            )
            parts = {k: v.strip('"') for k, v in parts.items()}
            ha1 = hashlib.md5(f"{USER}:{REALM}:{PASSWORD}".encode()).hexdigest()
            ha2 = hashlib.md5(f"{request.method}:{parts.get('uri')}".encode()).hexdigest()
            if "qop" in parts:
                want = hashlib.md5(
                    f"{ha1}:{parts['nonce']}:{parts['nc']}:{parts['cnonce']}:{parts['qop']}:{ha2}".encode()
                ).hexdigest()
            else:
                want = hashlib.md5(f"{ha1}:{parts['nonce']}:{ha2}".encode()).hexdigest()
            if parts.get("username") == USER and parts.get("response") == want:
                return await call_next(request)
        nonce = hashlib.md5(str(time.time()).encode()).hexdigest()
        return Response(
            status_code=401,
            headers={"WWW-Authenticate": f'Digest realm="{REALM}", nonce="{nonce}", qop="auth"'},
        )

    @app.get("/api/v1/status")
    def status():
        st.tick()
        out = {"printer": {"state": st.state, "temp_nozzle": 215.0 if st.state == "PRINTING" else 25.0, "temp_bed": 60.0 if st.state == "PRINTING" else 24.0}}
        if st.state in ("PRINTING", "PAUSED", "FINISHED", "STOPPED"):
            el = min(st._elapsed(), st.job_total)
            out["job"] = {
                "id": st.job_id,
                "progress": round(100 * el / st.job_total, 1),
                "time_remaining": int((st.job_total - el) / st.speed),
                "time_printing": int(el / st.speed),
            }
        return out

    @app.head("/api/v1/files/{storage}/{name}")
    def head(storage: str, name: str):
        return Response(status_code=200 if name in st.files else 404)

    @app.put("/api/v1/files/{storage}/{name}")
    async def upload(storage: str, name: str, request: Request):
        st.files[name] = await request.body()
        if request.headers.get("print-after-upload") == "?1":
            if not st.start(name):
                return Response("Can't start print now", status_code=409)
        return Response(status_code=201)

    @app.post("/api/v1/files/{storage}/{name}")
    def start(storage: str, name: str):
        if name not in st.files:
            return Response(status_code=404)
        if not st.start(name):
            return Response("Can't start print now", status_code=409)
        return Response(status_code=204)

    @app.put("/api/v1/job/{job_id}/pause")
    def pause(job_id: int):
        if st.state == "PRINTING":
            st.state, st.paused_at = "PAUSED", time.time()
        return Response(status_code=204)

    @app.put("/api/v1/job/{job_id}/resume")
    def resume(job_id: int):
        if st.state == "PAUSED":
            st.paused_total += time.time() - st.paused_at
            st.state, st.paused_at = "PRINTING", None
        return Response(status_code=204)

    @app.delete("/api/v1/job/{job_id}")
    def stop(job_id: int):
        st.state = "STOPPED"
        return Response(status_code=204)

    return app


if __name__ == "__main__":
    import uvicorn

    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8099)
    ap.add_argument("--speed", type=float, default=60.0, help="simulation speed multiplier")
    a = ap.parse_args()
    uvicorn.run(create_app(a.speed), host="127.0.0.1", port=a.port)
