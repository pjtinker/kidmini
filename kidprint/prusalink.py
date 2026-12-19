"""Minimal async client for the PrusaLink v1 API built into MINI/MINI+ firmware (5.1+).

Spec: https://github.com/prusa3d/Prusa-Link-Web/blob/master/spec/openapi.yaml
Auth is HTTP digest with username "maker" and the password shown on the printer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

import httpx


class PrinterError(Exception):
    pass


class PrinterBusy(PrinterError):
    """409 Conflict: the printer can't start right now (not idle, or a menu is open)."""


@dataclass
class PrinterStatus:
    reachable: bool
    state: str = "UNKNOWN"  # IDLE, BUSY, PRINTING, PAUSED, FINISHED, STOPPED, ERROR, ATTENTION, READY
    job_id: int | None = None
    progress: float = 0.0
    time_remaining: int | None = None
    time_printing: int | None = None
    temp_nozzle: float | None = None
    temp_bed: float | None = None
    raw: dict | None = None


def safe_remote_name(name: str) -> str:
    stem, dot, ext = Path(name).name.rpartition(".")
    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", stem or ext)[:40].strip("_") or "print"
    return f"{stem}.{ext.lower()}" if dot else stem


class PrusaLink:
    def __init__(self, host: str, username: str, password: str, storage: str = "usb", timeout: float = 10.0):
        self.storage = storage
        self._client = httpx.AsyncClient(
            base_url=host.rstrip("/"),
            auth=httpx.DigestAuth(username, password),
            timeout=httpx.Timeout(timeout, write=300.0),
        )

    async def aclose(self):
        await self._client.aclose()

    def _file_url(self, remote_name: str) -> str:
        return f"/api/v1/files/{self.storage}/{quote(remote_name)}"

    async def status(self) -> PrinterStatus:
        try:
            r = await self._client.get("/api/v1/status")
            r.raise_for_status()
        except (httpx.HTTPError, OSError):
            return PrinterStatus(reachable=False)
        data = r.json()
        p, j = data.get("printer", {}), data.get("job") or {}
        prog = j.get("progress", 0) or 0
        return PrinterStatus(
            reachable=True,
            state=str(p.get("state", "UNKNOWN")).upper(),
            job_id=j.get("id"),
            progress=float(prog),
            time_remaining=j.get("time_remaining"),
            time_printing=j.get("time_printing"),
            temp_nozzle=p.get("temp_nozzle"),
            temp_bed=p.get("temp_bed"),
            raw=data,
        )

    async def file_exists(self, remote_name: str) -> bool:
        r = await self._client.head(self._file_url(remote_name))
        return r.status_code == 200

    async def upload(self, local: Path, remote_name: str, print_after: bool = False) -> None:
        data = local.read_bytes()
        r = await self._client.put(
            self._file_url(remote_name),
            content=data,
            headers={
                "Content-Type": "application/octet-stream",
                "Print-After-Upload": "?1" if print_after else "?0",
                "Overwrite": "?1",
            },
        )
        if r.status_code == 409:
            raise PrinterBusy(r.text)
        if r.status_code >= 300:
            raise PrinterError(f"upload failed: {r.status_code} {r.text[:200]}")

    async def start(self, remote_name: str) -> None:
        r = await self._client.post(self._file_url(remote_name))
        if r.status_code == 409:
            raise PrinterBusy(r.text)
        if r.status_code >= 300:
            raise PrinterError(f"start failed: {r.status_code} {r.text[:200]}")

    async def print_file(self, local: Path) -> str:
        """Upload (if not already on the USB stick) and start. Returns the remote name."""
        remote = safe_remote_name(local.name)
        if await self.file_exists(remote):
            await self.start(remote)
        else:
            await self.upload(local, remote, print_after=True)
        return remote

    async def _job_action(self, job_id: int, action: str | None):
        if action is None:
            r = await self._client.delete(f"/api/v1/job/{job_id}")
        else:
            r = await self._client.put(f"/api/v1/job/{job_id}/{action}")
        if r.status_code >= 300:
            raise PrinterError(f"{action or 'stop'} failed: {r.status_code} {r.text[:200]}")

    async def pause(self, job_id: int):
        await self._job_action(job_id, "pause")

    async def resume(self, job_id: int):
        await self._job_action(job_id, "resume")

    async def stop(self, job_id: int):
        await self._job_action(job_id, None)
