"""Camera sources. All return a BGR numpy image (OpenCV convention)."""

from __future__ import annotations

import asyncio
import collections
import shlex
import subprocess
import threading
from pathlib import Path

import cv2
import httpx
import numpy as np

from .config import CameraConfig


class Camera:
    async def snapshot(self) -> np.ndarray:
        raise NotImplementedError

    def close(self):
        pass


class OpenCVCamera(Camera):
    """USB webcam, or a Raspberry Pi camera exposed through libcamera's v4l2 layer."""

    def __init__(self, cfg: CameraConfig):
        self.cap = cv2.VideoCapture(cfg.device)
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, cfg.width)
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, cfg.height)
        self.lock = threading.Lock()

    def _grab(self) -> np.ndarray:
        with self.lock:
            for _ in range(3):  # drop stale buffered frames
                self.cap.grab()
            ok, frame = self.cap.read()
        if not ok:
            raise RuntimeError("camera read failed")
        return frame

    async def snapshot(self) -> np.ndarray:
        return await asyncio.to_thread(self._grab)

    def close(self):
        self.cap.release()


class HttpCamera(Camera):
    """Any JPEG snapshot URL (ESP32-CAM, mjpg-streamer ?action=snapshot, go2rtc, ...)."""

    def __init__(self, cfg: CameraConfig):
        self.url = cfg.url
        self.client = httpx.AsyncClient(timeout=10)

    async def snapshot(self) -> np.ndarray:
        r = await self.client.get(self.url)
        r.raise_for_status()
        img = cv2.imdecode(np.frombuffer(r.content, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            raise RuntimeError("could not decode snapshot")
        return img


class RpicamCamera(Camera):
    """Raspberry Pi ribbon-cable camera (e.g. Camera Module 3) via `rpicam-vid`.

    Keeps one `rpicam-vid` process streaming MJPEG to stdout and hands out the
    newest frame. Started on first use and restarted if it dies.
    """

    def __init__(self, cfg: CameraConfig, binary: str = "rpicam-vid"):
        self.cmd = [
            binary, "-t", "0", "-n", "--codec", "mjpeg", "--framerate", "5",
            "--width", str(cfg.width), "--height", str(cfg.height),
            *shlex.split(cfg.rpicam_args or ""), "-o", "-",
        ]  # fmt: skip
        self.proc: subprocess.Popen | None = None
        self.cond = threading.Condition()
        self.frame: bytes | None = None
        self.seq = 0
        self.stream_ended = True
        self.stderr: collections.deque[str] = collections.deque(maxlen=5)
        self._err_thread: threading.Thread | None = None

    def _start(self):
        self.close()  # never leave an old rpicam-vid holding the camera
        self.frame, self.stream_ended, self.stderr = None, False, collections.deque(maxlen=5)
        self.proc = subprocess.Popen(self.cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
        threading.Thread(target=self._read_frames, args=(self.proc,), daemon=True).start()
        self._err_thread = threading.Thread(target=self._read_errors, args=(self.proc,), daemon=True)
        self._err_thread.start()

    def _read_frames(self, proc: subprocess.Popen):
        buf = b""
        while chunk := proc.stdout.read(65536):
            buf += chunk
            while (end := buf.find(b"\xff\xd9")) != -1:
                start = buf.rfind(b"\xff\xd8", 0, end)
                if start != -1:
                    with self.cond:
                        if proc is self.proc:
                            self.frame, self.seq = buf[start : end + 2], self.seq + 1
                            self.cond.notify_all()
                buf = buf[end + 2 :]
        with self.cond:
            if proc is self.proc:
                self.stream_ended = True
            self.cond.notify_all()

    def _read_errors(self, proc: subprocess.Popen):
        for line in proc.stderr:
            if (text := line.decode(errors="replace").strip()) and proc is self.proc:
                self.stderr.append(text)

    def _wait_frame(self, timeout: float = 8.0) -> bytes:
        with self.cond:
            if self.proc is None or self.stream_ended or self.proc.poll() is not None:
                self._start()
            seen = self.seq
            # wait for a frame captured after this call, never a stale one
            self.cond.wait_for(lambda: self.seq > seen or self.stream_ended, timeout)
            if self.seq > seen:
                return self.frame
            ended = self.stream_ended
        if ended:
            try:
                self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
            if self._err_thread:
                self._err_thread.join(timeout=1)
            raise RuntimeError(f"rpicam-vid stopped: {self.stderr[-1] if self.stderr else self.proc.returncode}")
        raise RuntimeError("no frame from rpicam-vid")

    async def snapshot(self) -> np.ndarray:
        data = await asyncio.to_thread(self._wait_frame)
        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            raise RuntimeError("could not decode rpicam frame")
        return img

    def close(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.proc.kill()


class FolderCamera(Camera):
    """Dev/test camera: returns whatever image is named `current.jpg` (or .png) in a folder.

    Swap the file to simulate the bed being empty / occupied.
    """

    def __init__(self, cfg: CameraConfig, base: Path):
        self.folder = base / cfg.folder

    async def snapshot(self) -> np.ndarray:
        for name in ("current.png", "current.jpg"):
            p = self.folder / name
            if p.exists():
                img = cv2.imread(str(p))
                if img is not None:
                    return img
        raise RuntimeError(f"no current.png/jpg in {self.folder}")


def make_camera(cfg: CameraConfig, base: Path) -> Camera:
    if cfg.kind == "opencv":
        return OpenCVCamera(cfg)
    if cfg.kind == "http":
        return HttpCamera(cfg)
    if cfg.kind == "rpicam":
        return RpicamCamera(cfg)
    return FolderCamera(cfg, base)


def to_jpeg(img: np.ndarray, quality: int = 80) -> bytes:
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    return buf.tobytes()
