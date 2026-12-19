"""HTTP server: serves the tablet UI and a small JSON API.

    KIDPRINT_CONFIG=config.yaml uvicorn kidprint.app:app --host 0.0.0.0 --port 8000
"""

from __future__ import annotations

import hmac
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .bedcheck import BedChecker
from .camera import make_camera, to_jpeg
from .config import load_config
from .controller import ActionError, Controller
from .library import Library
from .prusalink import PrusaLink

WEB = Path(__file__).resolve().parent.parent / "web"


class PrintReq(BaseModel):
    item_id: str
    kid_id: str


class RoiReq(BaseModel):
    roi: list[list[float]]


class OverrideReq(BaseModel):
    on: bool = True


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def build(cfg=None) -> FastAPI:
    cfg = cfg or load_config()
    printer = PrusaLink(cfg.printer.host, cfg.printer.username, cfg.printer.password, cfg.printer.storage)
    camera = make_camera(cfg.camera, cfg.base_dir)
    library = Library(cfg.path(cfg.library_dir))
    library.scan()
    bed = BedChecker(cfg.bed, cfg.path(cfg.data_dir))
    ctl = Controller(cfg, printer, camera, library, bed)

    @asynccontextmanager
    async def lifespan(app):
        ctl.start()
        yield
        await ctl.stop()
        await printer.aclose()
        camera.close()

    app = FastAPI(title="KidPrint", lifespan=lifespan)
    app.state.ctl = ctl

    @app.exception_handler(ActionError)
    async def action_error(_req: Request, e: ActionError):
        return JSONResponse({"error": str(e), "kid_message": e.kid_message, "state": ctl.state}, status_code=409)

    def parent(x_parent_pin: str = Header(default="")):
        if not hmac.compare_digest(x_parent_pin, str(cfg.parent_pin)):
            raise HTTPException(401, "wrong PIN")

    # ---------------------------------------------------------------- pages
    @app.get("/")
    def index():
        return FileResponse(WEB / "index.html")

    @app.get("/parent")
    def parent_page():
        return FileResponse(WEB / "parent.html")

    app.mount("/static", StaticFiles(directory=WEB), name="static")

    # ---------------------------------------------------------------- kid API
    @app.get("/api/state")
    def state():
        return ctl.snapshot_state()

    @app.get("/api/library")
    def lib(kid: str | None = None):
        return [i.to_json() for i in library.list_for(kid)]

    @app.get("/api/thumb/{item_id}")
    def thumb(item_id: str):
        item = library.get(item_id)
        if not item or not item.thumbnail:
            raise HTTPException(404)
        return Response(item.thumbnail.data, media_type=item.thumbnail.mime, headers={"Cache-Control": "max-age=3600"})

    @app.get("/api/camera.jpg")
    async def camera_jpg(overlay: int = 1):
        try:
            img = await camera.snapshot()
        except Exception as e:
            raise HTTPException(503, f"camera: {e}")
        if overlay:
            img = bed.overlay(img, ctl.bed_result)
        return Response(to_jpeg(img), media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.get("/api/camera/raw.jpg")
    async def camera_raw():
        return await camera_jpg(overlay=0)

    @app.post("/api/print")
    async def do_print(req: PrintReq):
        item = library.get(req.item_id)
        if not item:
            raise HTTPException(404, "no such item")
        await ctl.start_print(item, req.kid_id)
        return ctl.snapshot_state()

    @app.post("/api/park")
    async def do_park():
        await ctl.park()
        return ctl.snapshot_state()

    @app.post("/api/cleared")
    async def cleared():
        what = await ctl.kid_cleared()
        return {"did": what, **ctl.snapshot_state()}

    # ---------------------------------------------------------------- parent API
    @app.get("/api/parent/ping", dependencies=[Depends(parent)])
    def ping():
        return {"ok": True, "roi": cfg.bed.roi, "mode": cfg.bed.mode, "history": ctl.history[-30:][::-1]}

    @app.post("/api/parent/calibrate", dependencies=[Depends(parent)])
    async def calibrate():
        await ctl.calibrate()
        await ctl.tick()
        return ctl.snapshot_state()

    @app.post("/api/parent/roi", dependencies=[Depends(parent)])
    async def set_roi(req: RoiReq):
        try:
            bed.set_roi(req.roi)
        except ValueError as e:
            raise HTTPException(400, str(e))
        return {"roi": cfg.bed.roi}

    @app.post("/api/parent/override", dependencies=[Depends(parent)])
    async def override(req: OverrideReq):
        ctl.set_override(req.on)
        await ctl.tick()
        return ctl.snapshot_state()

    @app.post("/api/parent/job/{action}", dependencies=[Depends(parent)])
    async def job(action: str):
        if action not in ("pause", "resume", "stop"):
            raise HTTPException(400)
        await ctl.job_action(action)
        return {"ok": True}

    @app.post("/api/parent/park", dependencies=[Depends(parent)])
    async def parent_park():
        await ctl.park()
        return ctl.snapshot_state()

    @app.post("/api/parent/rescan", dependencies=[Depends(parent)])
    def rescan():
        library.scan()
        return {"items": len(library.items)}

    return app


def __getattr__(name):  # lazy `kidprint.app:app` for uvicorn
    if name == "app":
        globals()["app"] = build()
        return globals()["app"]
    raise AttributeError(name)
