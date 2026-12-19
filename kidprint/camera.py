"""Camera sources. All return a BGR numpy image (OpenCV convention)."""

from __future__ import annotations

import asyncio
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
    return FolderCamera(cfg, base)


def to_jpeg(img: np.ndarray, quality: int = 80) -> bytes:
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    return buf.tobytes()
