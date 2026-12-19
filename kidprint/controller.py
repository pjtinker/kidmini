"""The brain: one loop that watches the printer and camera and decides what the kids may do.

States (what the tablet shows):
  OFFLINE         printer not reachable
  NEEDS_GROWNUP   error, paused, camera not calibrated, printer screen needs a tap...
  NEEDS_PARK      bed position unknown -> kid taps "Get ready" (homes + parks the bed)
  PARKING         park job running
  NEEDS_CLEARING  something is on the bed -> "Take your toy off!"
  CHECKING        looks empty, confirming over a few frames (or hands in view)
  READY           kids can pick a print
  PRINTING        print running
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from .bedcheck import BedChecker, BedResult, llm_check
from .camera import Camera
from .config import Config
from .library import Library, LibraryItem
from .monitor import FailureMonitor
from .prusalink import PrinterBusy, PrinterError, PrinterStatus, PrusaLink

log = logging.getLogger("kidprint")

ACTIVE = {"PRINTING", "BUSY"}
IDLE_LIKE = {"IDLE", "READY", "FINISHED", "STOPPED"}


class ActionError(Exception):
    def __init__(self, message: str, kid_message: str = "Not right now!"):
        super().__init__(message)
        self.kid_message = kid_message


@dataclass
class CurrentJob:
    kind: str  # "print" | "park"
    item_id: str | None = None
    title: str | None = None
    kid_id: str | None = None
    started: float = field(default_factory=time.time)
    est_seconds: int | None = None


class Controller:
    def __init__(self, cfg: Config, printer: PrusaLink, camera: Camera, library: Library, bed: BedChecker):
        self.cfg = cfg
        self.printer = printer
        self.camera = camera
        self.library = library
        self.bed = bed
        self.state = "OFFLINE"
        self.reason = ""
        self.pstatus = PrinterStatus(reachable=False)
        self.bed_result: BedResult | None = None
        self.bed_parked = False  # do we know the bed is at the park position?
        self.clear_streak = 0
        self.override_clear = False
        self.job: CurrentJob | None = None
        self.last_finished: CurrentJob | None = None
        self.awaiting_pickup = False  # a kid print finished and hasn't been taken off yet
        self.paused_by_monitor = False
        self.camera_error: str | None = None
        self._last_llm: tuple[float, BedResult] | None = None
        self._lock = asyncio.Lock()
        self._task: asyncio.Task | None = None
        self.history_path = cfg.path(cfg.data_dir) / "history.json"
        self.history: list[dict] = json.loads(self.history_path.read_text()) if self.history_path.exists() else []
        self.monitor = FailureMonitor(
            cfg.monitor.obico_ml_url,
            snapshot_url=cfg.public_url.rstrip("/") + "/api/camera/raw.jpg",
            threshold=cfg.monitor.obico_pause_threshold,
            consecutive=cfg.monitor.obico_consecutive,
        )
        self._last_monitor = 0.0
        self._http = httpx.AsyncClient(timeout=10)

    # ------------------------------------------------------------ lifecycle
    def start(self):
        self._task = asyncio.create_task(self._run())

    async def stop(self):
        if self._task:
            self._task.cancel()

    async def _run(self):
        while True:
            try:
                await self.tick()
            except Exception:
                log.exception("tick failed")
            await asyncio.sleep(self.cfg.poll_interval_s)

    # ------------------------------------------------------------ main logic
    def _set(self, state: str, reason: str = ""):
        if state != self.state:
            log.info("state %s -> %s (%s)", self.state, state, reason)
            if state == "NEEDS_GROWNUP":
                asyncio.create_task(self.notify(f"Printer needs a grown-up: {reason}"))
        self.state, self.reason = state, reason

    async def tick(self):
        async with self._lock:
            await self._tick()

    async def _tick(self):
        st = await self.printer.status()
        prev = self.pstatus
        self.pstatus = st
        if not st.reachable:
            self.bed_parked = False
            return self._set("OFFLINE", "Can't reach the printer")

        # a job we were tracking just ended
        if self.job and st.state not in ACTIVE | {"PAUSED"} and prev.state in ACTIVE | {"PAUSED", "UNKNOWN"}:
            await self._job_ended(st.state)
        # someone started a print from the printer itself / PrusaSlicer
        if st.state in ACTIVE and not self.job:
            self.job = CurrentJob(kind="print", title="Grown-up print")

        if st.state in ACTIVE:
            self.clear_streak = 0
            await self._maybe_monitor()
            return self._set("PARKING" if self.job and self.job.kind == "park" else "PRINTING")
        if st.state == "PAUSED":
            why = "Paused: the camera thinks something went wrong" if self.paused_by_monitor else "Print is paused"
            return self._set("NEEDS_GROWNUP", why)
        if st.state in ("ERROR", "ATTENTION"):
            return self._set("NEEDS_GROWNUP", f"Printer says {st.state.lower()}: check its screen")
        if st.state not in IDLE_LIKE:
            return self._set("NEEDS_GROWNUP", f"Printer state {st.state}")

        # printer is idle: is the bed clear?
        if not self.bed.calibrated:
            return self._set("NEEDS_GROWNUP", "Camera not calibrated yet (parent page)")
        if self.override_clear:
            self.awaiting_pickup = False
            return self._set("READY", "A grown-up said the bed is clear")
        if not self.bed_parked:
            return self._set("NEEDS_PARK", "Bed position unknown")

        res = await self._bed_check()
        if res is None:
            return self._set("NEEDS_GROWNUP", f"Camera problem: {self.camera_error}")
        if res.clear is None:
            self.clear_streak = 0
            return self._set("NEEDS_GROWNUP", res.reason)
        if res.clear is False:
            self.clear_streak = 0
            return self._set("NEEDS_CLEARING", res.reason)
        if res.motion:
            self.clear_streak = 0
            return self._set("CHECKING", "Hands in the way")
        self.clear_streak += 1
        if self.clear_streak >= self.cfg.bed.consecutive_clear:
            self.awaiting_pickup = False
            return self._set("READY")
        return self._set("CHECKING", "Making sure the plate is empty")

    async def _bed_check(self, force_llm: bool = False) -> BedResult | None:
        try:
            img = await self.camera.snapshot()
            self.camera_error = None
        except Exception as e:
            self.camera_error = str(e)
            self.bed_result = None
            return None
        res = self.bed.check(img)
        mode = self.cfg.bed.mode
        if mode in ("llm", "both") and (res.clear or mode == "llm"):
            now = time.time()
            if force_llm or not self._last_llm or now - self._last_llm[0] > 15:
                self._last_llm = (now, await llm_check(self.bed.ref, img, self.cfg.bed.llm_model))
            lr = self._last_llm[1]
            if mode == "llm":
                lr.motion = res.motion
                res = lr
            elif lr.clear is not True:  # both: fail closed
                res = BedResult(lr.clear, f"vision check: {lr.reason}", res.score, res.blobs, res.motion, "both")
        self.bed_result = res
        return res

    async def _job_ended(self, state: str):
        job, self.job = self.job, None
        self.monitor.reset()
        self.paused_by_monitor = False
        self.clear_streak = 0
        self.override_clear = False
        if state == "FINISHED":
            self.bed_parked = True  # every print and the park job end in the same pose
        else:
            self.bed_parked = False  # stopped/error: unknown pose, park before checking
        if job and job.kind == "print":
            self.last_finished = job
            self.awaiting_pickup = state == "FINISHED"
            self._record(job, state)
            if state == "FINISHED":
                await self.notify(f"{job.title} finished ({self.kid_name(job.kid_id)})")

    async def _maybe_monitor(self):
        if not self.monitor.enabled or not self.job or self.job.kind != "print":
            return
        now = time.time()
        if now - self._last_monitor < self.cfg.monitor.interval_s:
            return
        self._last_monitor = now
        try:
            if await self.monitor.sample() and self.pstatus.job_id is not None:
                await self.printer.pause(self.pstatus.job_id)
                self.paused_by_monitor = True
                await self.notify("Paused a print: camera thinks it failed")
        except Exception as e:
            log.warning("failure monitor error: %s", e)

    # ------------------------------------------------------------ kid actions
    def prints_today(self, kid_id: str) -> int:
        today = dt.date.today().isoformat()
        return sum(1 for h in self.history if h.get("kid_id") == kid_id and h.get("date") == today)

    def kid(self, kid_id: str | None):
        return next((k for k in self.cfg.kids if k.id == kid_id), None)

    def kid_name(self, kid_id: str | None) -> str:
        k = self.kid(kid_id)
        return k.name if k else "someone"

    async def start_print(self, item: LibraryItem, kid_id: str):
        async with self._lock:
            kid = self.kid(kid_id)
            if not kid:
                raise ActionError("unknown kid")
            if not item.allowed_for(kid_id):
                raise ActionError("not allowed", "That one isn't on your shelf")
            if kid.daily_limit and self.prints_today(kid_id) >= kid.daily_limit:
                raise ActionError("daily limit", "That's all the prints for today. More tomorrow!")
            if self.state != "READY":
                raise ActionError(f"state is {self.state}", "The printer isn't ready yet")
            if not self.override_clear:
                # fresh confirmation right before moving anything
                for _ in range(2):
                    res = await self._bed_check(force_llm=True)
                    if not res or res.clear is not True or res.motion:
                        self.clear_streak = 0
                        self._set("NEEDS_CLEARING" if res and res.clear is False else "CHECKING")
                        raise ActionError("bed not confirmed clear", "Is the plate empty? Let me look again!")
                    await asyncio.sleep(0.4)
            try:
                await self.printer.print_file(item.path)
            except PrinterBusy:
                raise ActionError("printer busy (409)", "Ask a grown-up to press the knob on the printer")
            except (PrinterError, httpx.HTTPError) as e:
                raise ActionError(str(e), "Uh oh, the printer didn't listen. Ask a grown-up!")
            self.job = CurrentJob("print", item.id, item.title, kid_id, est_seconds=item.est_seconds)
            self.override_clear = False
            self.bed_parked = False
            self.clear_streak = 0
            self.pstatus.state = "PRINTING"
            self._set("PRINTING")
            await self.notify(f"{kid.name} started {item.title}")

    async def park(self):
        async with self._lock:
            if self.state not in ("NEEDS_PARK", "NEEDS_GROWNUP", "NEEDS_CLEARING", "CHECKING", "READY"):
                raise ActionError(f"state is {self.state}")
            if self.pstatus.state not in IDLE_LIKE:
                raise ActionError("printer not idle")
            park = self.cfg.path(self.cfg.printer.park_file)
            try:
                await self.printer.print_file(park)
            except PrinterBusy:
                raise ActionError("printer busy (409)", "Ask a grown-up to press the knob on the printer")
            self.job = CurrentJob("park", title="Getting ready")
            self.pstatus.state = "PRINTING"
            self._set("PARKING")

    async def kid_cleared(self) -> str:
        """Kid tapped "I took it off!". Look again; if it still looks busy the bed may
        have been bumped while the plate came off, so re-home it and look from the park pose."""
        async with self._lock:
            res = await self._bed_check()
        if res and res.clear and not res.motion:
            await self.tick()
            return "looked"
        await self.park()
        return "parking"

    # ------------------------------------------------------------ parent actions
    async def calibrate(self, frames: int = 7):
        imgs = []
        for _ in range(frames):
            imgs.append(await self.camera.snapshot())
            await asyncio.sleep(0.3)
        self.bed.calibrate(imgs)
        self.bed_parked = True  # parent confirms the bed is parked + empty when calibrating
        self.clear_streak = 0

    async def job_action(self, action: str):
        jid = self.pstatus.job_id
        if jid is None:
            raise ActionError("no job")
        await {"pause": self.printer.pause, "resume": self.printer.resume, "stop": self.printer.stop}[action](jid)
        if action == "resume":
            self.paused_by_monitor = False

    def set_override(self, on: bool):
        self.override_clear = on
        if on:
            self.bed_parked = True

    # ------------------------------------------------------------ misc
    def _record(self, job: CurrentJob, outcome: str):
        self.history.append(
            {
                "date": dt.date.today().isoformat(),
                "time": dt.datetime.now().isoformat(timespec="seconds"),
                "kid_id": job.kid_id,
                "item_id": job.item_id,
                "title": job.title,
                "outcome": outcome,
            }
        )
        self.history = self.history[-500:]
        self.history_path.parent.mkdir(parents=True, exist_ok=True)
        self.history_path.write_text(json.dumps(self.history, indent=1))

    async def notify(self, text: str):
        if not self.cfg.ntfy_topic:
            return
        try:
            await self._http.post(f"https://ntfy.sh/{self.cfg.ntfy_topic}", content=text.encode())
        except Exception as e:
            log.warning("notify failed: %s", e)

    def snapshot_state(self) -> dict:
        st = self.pstatus
        job = None
        if self.job:
            job = {
                "kind": self.job.kind,
                "title": self.job.title,
                "item_id": self.job.item_id,
                "kid_id": self.job.kid_id,
                "progress": st.progress,
                "time_remaining": st.time_remaining,
            }
        return {
            "state": self.state,
            "reason": self.reason,
            "printer": {"state": st.state, "reachable": st.reachable, "temp_nozzle": st.temp_nozzle, "temp_bed": st.temp_bed},
            "job": job,
            "last_finished": (
                {"title": self.last_finished.title, "kid_id": self.last_finished.kid_id, "item_id": self.last_finished.item_id}
                if self.last_finished
                else None
            ),
            "awaiting_pickup": self.awaiting_pickup,
            "bed": self.bed_result.to_json() if self.bed_result else None,
            "calibrated": self.bed.calibrated,
            "override_clear": self.override_clear,
            "kids": [
                {"id": k.id, "name": k.name, "avatar": k.avatar, "daily_limit": k.daily_limit, "today": self.prints_today(k.id)}
                for k in self.cfg.kids
            ],
        }
