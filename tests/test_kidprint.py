import asyncio
import shutil
import subprocess
import sys
from pathlib import Path

import cv2
import httpx
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from kidprint.bedcheck import BedChecker  # noqa: E402
from kidprint.config import BedCheckConfig, load_config  # noqa: E402
from kidprint.library import Library, parse_duration, read_bgcode_meta  # noqa: E402
from kidprint.prusalink import safe_remote_name  # noqa: E402

CAM = ROOT / "dev" / "camera"
ROI = [[300 / 1280, 260 / 720], [980 / 1280, 260 / 720], [1100 / 1280, 660 / 720], [180 / 1280, 660 / 720]]


@pytest.fixture(scope="session", autouse=True)
def assets():
    subprocess.run([sys.executable, str(ROOT / "tools" / "make_dev_assets.py")], check=True)


def img(name):
    return cv2.imread(str(CAM / f"{name}.png"))


# ----------------------------------------------------------------- library
def test_parse_duration():
    assert parse_duration("1h 2m 3s") == 3723
    assert parse_duration("45m 10s") == 2710
    assert parse_duration("1d 0h 0m 1s") == 86401
    assert parse_duration("soon") is None


def test_bgcode_thumbnail_and_time():
    thumbs, est = read_bgcode_meta(ROOT / "library" / "star.bgcode")
    assert est == 18 * 60 + 2
    assert thumbs and thumbs[0].mime == "image/png" and thumbs[0].data[:8] == b"\x89PNG\r\n\x1a\n"


def test_library_filters_by_kid():
    lib = Library(ROOT / "library")
    lib.scan()
    little = [i.id for i in lib.list_for("little")]
    big = [i.id for i in lib.list_for("big")]
    assert "rocket" not in little and "rocket" in big
    assert little[0].startswith("dino")  # order: 1 in sidecar
    assert all(lib.get(i).thumbnail for i in big)


def test_safe_remote_name():
    assert safe_remote_name("My Dino (v2)!.bgcode") == "My_Dino_v2.bgcode"


# ----------------------------------------------------------------- bed check
@pytest.fixture
def checker(tmp_path):
    b = BedChecker(BedCheckConfig(roi=ROI), tmp_path)
    b.calibrate([img("empty"), img("empty2"), img("empty3")])
    return b


@pytest.mark.parametrize("name,clear", [("empty", True), ("darker", True), ("shifted", True), ("object", False), ("small", False), ("hand", False)])
def test_bed_detection(checker, name, clear):
    checker._prev = None
    assert checker.check(img(name)).clear is clear


def test_uncalibrated_is_unknown(tmp_path):
    assert BedChecker(BedCheckConfig(roi=ROI), tmp_path).check(img("empty")).clear is None


def test_motion(checker):
    checker._prev = None
    checker.check(img("empty"))
    assert checker.check(img("hand")).motion is True


def test_calibration_persists(tmp_path, checker):
    b2 = BedChecker(BedCheckConfig(roi=ROI), checker.data_dir)
    assert b2.calibrated


# ----------------------------------------------------------------- end to end with the mock printer
def test_full_flow(tmp_path):
    """kid prints -> printer finishes -> bed occupied -> kid clears -> READY again."""
    from kidprint.app import build
    from kidprint.mockprinter import create_app

    import uvicorn

    work = tmp_path / "site"
    shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns("data", ".git", "__pycache__", "tests"))
    cfg = load_config(work / "config.dev.yaml")
    cfg.poll_interval_s = 0.2
    cfg.bed.roi = ROI
    cfg.printer.host = "http://127.0.0.1:8199"
    cam = work / "dev" / "camera"

    async def run():
        mock = uvicorn.Server(uvicorn.Config(create_app(speed=300), port=8199, log_level="warning"))
        mt = asyncio.create_task(mock.serve())
        while not mock.started:
            await asyncio.sleep(0.05)
        app = build(cfg)
        ctl = app.state.ctl
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://kp") as c:
            await ctl.tick()
            assert ctl.state == "NEEDS_GROWNUP"  # not calibrated
            r = await c.post("/api/parent/calibrate", headers={"X-Parent-Pin": "1234"})
            assert r.status_code == 200
            for _ in range(3):
                await ctl.tick()
            assert ctl.state == "READY", ctl.reason

            lib = (await c.get("/api/library", params={"kid": "little"})).json()
            r = await c.post("/api/print", json={"item_id": lib[0]["id"], "kid_id": "little"})
            assert r.status_code == 200, r.text
            assert ctl.state == "PRINTING"

            # the part appears on the bed while printing
            shutil.copy(cam / "object.png", cam / "current.png")
            for _ in range(60):
                await ctl.tick()
                if ctl.state != "PRINTING":
                    break
                await asyncio.sleep(0.1)
            assert ctl.state == "NEEDS_CLEARING"
            assert (await c.get("/api/state")).json()["awaiting_pickup"] is True

            # printing now is refused
            r = await c.post("/api/print", json={"item_id": lib[0]["id"], "kid_id": "little"})
            assert r.status_code == 409

            # kid takes it off
            shutil.copy(cam / "empty.png", cam / "current.png")
            for _ in range(3):
                await ctl.tick()
            assert ctl.state == "READY"
            assert ctl.prints_today("little") == 1
            assert (await c.get("/api/camera.jpg")).headers["content-type"] == "image/jpeg"
            assert (await c.get(f"/api/thumb/{lib[0]['id']}")).status_code == 200

            # wrong PIN is rejected
            assert (await c.post("/api/parent/override", json={"on": True}, headers={"X-Parent-Pin": "0"})).status_code == 401
        mock.should_exit = True
        await mt

    asyncio.run(run())


# ----------------------------------------------------------------- QOI thumbnails (PrusaSlicer MINI profile)
def _qoi_encode(img):
    import struct as st

    h, w = img.shape[:2]
    out = bytearray(b"qoif" + st.pack(">IIBB", w, h, 4, 0))
    idx, prev, run = [(0, 0, 0, 0)] * 64, (0, 0, 0, 255), 0
    px = [tuple(int(v) for v in p) for p in img.reshape(-1, 4)]
    for i, p in enumerate(px):
        if p == prev:
            run += 1
            if run == 62 or i == len(px) - 1:
                out.append(0xC0 | (run - 1))
                run = 0
            continue
        if run:
            out.append(0xC0 | (run - 1))
            run = 0
        hh = (p[0] * 3 + p[1] * 5 + p[2] * 7 + p[3] * 11) % 64
        if idx[hh] == p:
            out.append(hh)
        else:
            idx[hh] = p
            out += bytes([0xFF, *p])
        prev = p
    return bytes(out) + b"\x00" * 7 + b"\x01"


def test_qoi_thumbnail_becomes_png():
    import numpy as np

    from kidprint.library import Thumbnail, decode_qoi, pick_thumbnail

    img = np.zeros((24, 48, 4), np.uint8)
    img[..., 3] = 255
    img[4:20, 10:40, :3] = (200, 60, 90)
    data = _qoi_encode(img)
    w, h, raw = decode_qoi(data)
    assert (w, h) == (48, 24) and raw == img.tobytes()
    t = pick_thumbnail([Thumbnail(16, 16, "image/png", b"x"), Thumbnail(48, 24, "image/qoi", data)])
    assert t.mime == "image/png" and t.width == 48


# ----------------------------------------------------------------- rpicam camera
def _fake_rpicam(tmp_path, body: str) -> str:
    script = tmp_path / "fake-rpicam-vid"
    script.write_text(f"#!{sys.executable}\nimport sys, time\n{body}\n")
    script.chmod(0o755)
    return str(script)


def test_rpicam_camera_streams_frames(tmp_path):
    from kidprint.camera import RpicamCamera
    from kidprint.config import CameraConfig

    ok, jpg = cv2.imencode(".jpg", img("empty"))
    (tmp_path / "frame.jpg").write_bytes(jpg.tobytes())
    binary = _fake_rpicam(
        tmp_path,
        f"f = open({str(tmp_path / 'frame.jpg')!r}, 'rb').read()\n"
        "while True:\n"
        "    for part in (f[:1000], f[1000:]):  # frames arrive split across reads\n"
        "        sys.stdout.buffer.write(part); sys.stdout.buffer.flush(); time.sleep(0.02)",
    )
    cam = RpicamCamera(CameraConfig(kind="rpicam", rpicam_args=None), binary=binary)
    try:
        for _ in range(2):
            frame = asyncio.run(cam.snapshot())
            assert frame.shape == img("empty").shape
    finally:
        cam.close()
    assert cam.proc.poll() is not None


def test_rpicam_camera_reports_failure(tmp_path):
    from kidprint.camera import RpicamCamera
    from kidprint.config import CameraConfig

    binary = _fake_rpicam(tmp_path, "print('ERROR: *** no cameras available ***', file=sys.stderr); sys.exit(255)")
    cam = RpicamCamera(CameraConfig(kind="rpicam"), binary=binary)
    with pytest.raises(RuntimeError, match="no cameras available"):
        asyncio.run(cam.snapshot())
