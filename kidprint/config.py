"""Configuration loading. Everything lives in one YAML file (see config.example.yaml)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml


@dataclass
class PrinterConfig:
    host: str = "http://127.0.0.1:8099"  # PrusaLink base URL (mock printer by default)
    username: str = "maker"  # PrusaLink always uses "maker"
    password: str = ""  # shown on the printer: Settings > Network > PrusaLink
    storage: str = "usb"
    # A tiny G-code file that homes and parks the bed exactly where a normal
    # print ends. Used to put the bed in a known spot before the camera check.
    park_file: str = "tools/park.gcode"


@dataclass
class CameraConfig:
    # "opencv" (USB webcam via v4l2), "rpicam" (Pi ribbon camera such as the
    # Camera Module 3, via rpicam-vid), "http" (snapshot URL, e.g. ESP32-CAM),
    # or "folder" (dev/testing).
    kind: str = "folder"
    device: int | str = 0
    url: str = ""
    folder: str = "dev/camera"
    width: int = 1280
    height: int = 720
    rpicam_args: str = ""  # extra rpicam-vid options, e.g. "--autofocus-mode manual --lens-position 3"


@dataclass
class BedCheckConfig:
    # "diff" = local OpenCV comparison with calibrated empty-bed reference
    # "llm"  = ask a vision model (needs ANTHROPIC_API_KEY)
    # "both" = both must say clear (fail closed)
    mode: str = "diff"
    # Bed polygon in normalized image coords [[x,y],...]; set from the parent page.
    roi: list[list[float]] = field(default_factory=lambda: [[0.2, 0.3], [0.8, 0.3], [0.9, 0.9], [0.1, 0.9]])
    min_blob_area_frac: float = 0.0015  # blob area / ROI area that counts as "something"
    diff_threshold: int = 28  # minimum per-pixel change (0-255) after normalization
    noise_k: float = 4.0  # per-pixel threshold = max(diff_threshold, noise_k * calibrated std)
    consecutive_clear: int = 3  # clear frames in a row needed before READY
    motion_threshold_frac: float = 0.02  # frame-to-frame change that means "hands in the way"
    llm_model: str = "claude-haiku-5-5"


@dataclass
class MonitorConfig:
    # Optional failure detection while printing, via a self-hosted Obico ml_api
    # container (e.g. http://pi.local:3333). Empty = disabled.
    obico_ml_url: str = ""
    obico_pause_threshold: float = 0.6
    obico_consecutive: int = 3
    interval_s: float = 20.0


@dataclass
class Kid:
    id: str
    name: str
    avatar: str = "🦄"
    daily_limit: int = 0  # 0 = unlimited


@dataclass
class Config:
    printer: PrinterConfig = field(default_factory=PrinterConfig)
    camera: CameraConfig = field(default_factory=CameraConfig)
    bed: BedCheckConfig = field(default_factory=BedCheckConfig)
    monitor: MonitorConfig = field(default_factory=MonitorConfig)
    kids: list[Kid] = field(default_factory=lambda: [Kid("kid1", "Kid 1", "🦖"), Kid("kid2", "Kid 2", "🦄")])
    library_dir: str = "library"
    data_dir: str = "data"
    parent_pin: str = "1234"
    ntfy_topic: str = ""  # optional push notifications to a parent's phone via ntfy.sh
    poll_interval_s: float = 2.0
    public_url: str = "http://127.0.0.1:8000"  # how other boxes (Obico ml_api) reach this server
    base_dir: Path = Path(".")

    def path(self, p: str) -> Path:
        q = Path(p)
        return q if q.is_absolute() else (self.base_dir / q)


def _merge(dc, data: dict):
    for k, v in (data or {}).items():
        if hasattr(dc, k):
            setattr(dc, k, v)
    return dc


def load_config(path: str | os.PathLike | None = None) -> Config:
    path = Path(path or os.environ.get("KIDPRINT_CONFIG", "config.yaml"))
    cfg = Config(base_dir=path.parent.resolve() if path.exists() else Path.cwd())
    if not path.exists():
        return cfg
    raw = yaml.safe_load(path.read_text()) or {}
    _merge(cfg.printer, raw.get("printer"))
    _merge(cfg.camera, raw.get("camera"))
    _merge(cfg.bed, raw.get("bed"))
    _merge(cfg.monitor, raw.get("monitor"))
    if "kids" in raw:
        cfg.kids = [Kid(**k) for k in raw["kids"]]
    for k in ("library_dir", "data_dir", "parent_pin", "ntfy_topic", "poll_interval_s", "public_url"):
        if k in raw:
            setattr(cfg, k, raw[k])
    if os.environ.get("PRUSALINK_PASSWORD"):
        cfg.printer.password = os.environ["PRUSALINK_PASSWORD"]
    return cfg
