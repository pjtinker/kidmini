"""Is the print bed empty?

Primary method ("diff"): compare the live frame with a calibrated reference of
the empty bed, taken with the bed parked in the same spot (the MINI is a bed
slinger, so the bed must be parked before every check — see tools/park.gcode).

  1. Fine-align the frame to the reference with phase correlation (absorbs a few
     pixels of camera wobble or bed park error).
  2. Match brightness inside the bed area, then diff in LAB colour space, so a
     cloud passing the window doesn't look like a dinosaur.
  3. Per-pixel threshold = max(fixed threshold, k * calibrated noise), which
     ignores the sparkle of a textured PEI sheet.
  4. Clean up with morphology and report blobs bigger than a minimum area.

Optional second opinion ("llm"): ask a vision model to compare the two images.
"both" requires both to agree the bed is clear — it fails closed.
"""

from __future__ import annotations

import base64
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from .config import BedCheckConfig

WORK_W = 640


@dataclass
class BedResult:
    clear: bool | None  # None = can't tell (no calibration, camera dark, error)
    reason: str = ""
    score: float = 0.0  # largest blob area / ROI area
    blobs: list[list[float]] = field(default_factory=list)  # normalized [x, y, w, h]
    motion: bool = False
    method: str = "diff"
    at: float = field(default_factory=time.time)

    def to_json(self):
        return {
            "clear": self.clear,
            "reason": self.reason,
            "score": round(self.score, 5),
            "blobs": self.blobs,
            "motion": self.motion,
            "method": self.method,
            "at": self.at,
        }


def _resize(img: np.ndarray) -> np.ndarray:
    h, w = img.shape[:2]
    if w == WORK_W:
        return img
    return cv2.resize(img, (WORK_W, round(h * WORK_W / w)), interpolation=cv2.INTER_AREA)


def roi_mask(shape, roi: list[list[float]]) -> np.ndarray:
    h, w = shape[:2]
    pts = np.array([[x * w, y * h] for x, y in roi], np.int32)
    m = np.zeros((h, w), np.uint8)
    cv2.fillPoly(m, [pts], 255)
    return m


class BedChecker:
    def __init__(self, cfg: BedCheckConfig, data_dir: Path):
        self.cfg = cfg
        self.data_dir = data_dir
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.ref: np.ndarray | None = None
        self.noise: np.ndarray | None = None
        self._prev: np.ndarray | None = None
        self._load()

    # ------------------------------------------------------------ persistence
    @property
    def _ref_path(self):
        return self.data_dir / "bed_reference.png"

    @property
    def _noise_path(self):
        return self.data_dir / "bed_noise.npy"

    @property
    def _roi_path(self):
        return self.data_dir / "bed_roi.json"

    def _load(self):
        if self._ref_path.exists():
            self.ref = cv2.imread(str(self._ref_path))
        if self._noise_path.exists():
            self.noise = np.load(self._noise_path)
        if self._roi_path.exists():
            self.cfg.roi = json.loads(self._roi_path.read_text())

    @property
    def calibrated(self) -> bool:
        return self.ref is not None

    def set_roi(self, roi: list[list[float]]):
        if len(roi) < 3 or not all(0 <= v <= 1 for p in roi for v in p):
            raise ValueError("roi must be >=3 normalized points")
        self.cfg.roi = roi
        self._roi_path.write_text(json.dumps(roi))

    def calibrate(self, frames: list[np.ndarray]) -> None:
        """Store the median of several empty-bed frames as the reference, plus per-pixel noise."""
        stack = np.stack([_resize(f) for f in frames]).astype(np.float32)
        ref = np.median(stack, axis=0).astype(np.uint8)
        lab = np.stack([cv2.cvtColor(f.astype(np.uint8), cv2.COLOR_BGR2LAB) for f in stack]).astype(np.float32)
        noise = lab[..., 0].std(axis=0) if len(frames) > 1 else np.zeros(ref.shape[:2], np.float32)
        noise = cv2.GaussianBlur(noise, (5, 5), 0)
        self.ref, self.noise = ref, noise
        cv2.imwrite(str(self._ref_path), ref)
        np.save(self._noise_path, noise)
        self._prev = None

    # ------------------------------------------------------------ detection
    def motion(self, img: np.ndarray) -> bool:
        """True if the scene changed a lot since the last frame (hands, a kid's head...)."""
        g = cv2.GaussianBlur(cv2.cvtColor(_resize(img), cv2.COLOR_BGR2GRAY), (9, 9), 0)
        prev, self._prev = self._prev, g
        if prev is None or prev.shape != g.shape:
            return False
        frac = float((cv2.absdiff(prev, g) > 25).mean())
        return frac > self.cfg.motion_threshold_frac

    def check(self, img: np.ndarray) -> BedResult:
        moving = self.motion(img)
        if self.ref is None:
            return BedResult(None, "not calibrated", motion=moving)
        cur = _resize(img)
        if cur.shape != self.ref.shape:
            return BedResult(None, "camera resolution changed; recalibrate", motion=moving)
        if float(cur.mean()) < 15:
            return BedResult(None, "camera image too dark", motion=moving)

        mask = roi_mask(cur.shape, self.cfg.roi)
        roi_area = float((mask > 0).sum()) or 1.0

        # 1. fine alignment (translation only)
        g_ref = cv2.cvtColor(self.ref, cv2.COLOR_BGR2GRAY).astype(np.float32)
        g_cur = cv2.cvtColor(cur, cv2.COLOR_BGR2GRAY).astype(np.float32)
        win = cv2.createHanningWindow(g_ref.shape[::-1], cv2.CV_32F)
        (dx, dy), _resp = cv2.phaseCorrelate(g_ref, g_cur, win)
        if abs(dx) < 20 and abs(dy) < 20 and (abs(dx) > 0.5 or abs(dy) > 0.5):
            M = np.float32([[1, 0, -dx], [0, 1, -dy]])
            cur = cv2.warpAffine(cur, M, cur.shape[1::-1], borderMode=cv2.BORDER_REPLICATE)

        # 2. LAB diff with brightness matching inside the ROI
        a = cv2.cvtColor(cv2.GaussianBlur(self.ref, (5, 5), 0), cv2.COLOR_BGR2LAB).astype(np.float32)
        b = cv2.cvtColor(cv2.GaussianBlur(cur, (5, 5), 0), cv2.COLOR_BGR2LAB).astype(np.float32)
        sel = mask > 0
        gain = np.median(a[..., 0][sel]) / max(np.median(b[..., 0][sel]), 1.0)
        b[..., 0] *= np.clip(gain, 0.5, 2.0)
        d = np.maximum(np.abs(a[..., 0] - b[..., 0]), 2.0 * np.maximum(np.abs(a[..., 1] - b[..., 1]), np.abs(a[..., 2] - b[..., 2])))

        # 3. adaptive threshold
        thr = np.full(d.shape, float(self.cfg.diff_threshold), np.float32)
        if self.noise is not None and self.noise.shape == d.shape:
            thr = np.maximum(thr, self.cfg.noise_k * self.noise)
        binary = ((d > thr) & sel).astype(np.uint8) * 255

        # 4. clean up + blobs
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
        binary = cv2.morphologyEx(binary, cv2.MORPH_OPEN, k)
        binary = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, k, iterations=2)
        contours, _ = cv2.findContours(binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        h, w = binary.shape
        min_area = self.cfg.min_blob_area_frac * roi_area
        blobs, biggest = [], 0.0
        for c in contours:
            area = cv2.contourArea(c)
            biggest = max(biggest, area)
            if area >= min_area:
                x, y, bw, bh = cv2.boundingRect(c)
                blobs.append([x / w, y / h, bw / w, bh / h])
        score = biggest / roi_area
        if blobs:
            return BedResult(False, f"{len(blobs)} object(s) on the bed", score, blobs, moving)
        return BedResult(True, "bed looks empty", score, [], moving)

    # ------------------------------------------------------------ visuals
    def overlay(self, img: np.ndarray, res: BedResult | None) -> np.ndarray:
        out = _resize(img).copy()
        h, w = out.shape[:2]
        pts = np.array([[x * w, y * h] for x, y in self.cfg.roi], np.int32)
        color = (80, 200, 80) if (res and res.clear) else (60, 160, 255)
        cv2.polylines(out, [pts], True, color, 2)
        for x, y, bw, bh in (res.blobs if res else []):
            cx, cy = int((x + bw / 2) * w), int((y + bh / 2) * h)
            r = int(max(bw * w, bh * h) / 2) + 12
            cv2.circle(out, (cx, cy), r, (40, 40, 255), 4)
        return out


# ------------------------------------------------------------ vision-model check
async def llm_check(ref: np.ndarray | None, cur: np.ndarray, model: str) -> BedResult:
    """Ask Claude whether the bed is empty. Needs `pip install anthropic` and ANTHROPIC_API_KEY."""
    try:
        import anthropic
    except ImportError:
        return BedResult(None, "anthropic package not installed", method="llm")
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return BedResult(None, "ANTHROPIC_API_KEY not set", method="llm")

    def jpg_b64(img):
        ok, buf = cv2.imencode(".jpg", _resize(img), [cv2.IMWRITE_JPEG_QUALITY, 85])
        return base64.b64encode(buf.tobytes()).decode()

    content = []
    if ref is not None:
        content += [
            {"type": "text", "text": "Reference photo of the EMPTY print bed:"},
            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": jpg_b64(ref)}},
        ]
    content += [
        {"type": "text", "text": "Current photo of the same 3D printer bed:"},
        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": jpg_b64(cur)}},
        {
            "type": "text",
            "text": (
                "Is there ANY object, printed part, filament strand, purge line, tool or debris on the "
                "removable print sheet? Ignore lighting changes and reflections. If unsure, say not clear. "
                'Reply with JSON only: {"clear": true|false, "reason": "<short>"}'
            ),
        },
    ]
    try:
        client = anthropic.AsyncAnthropic()
        msg = await client.messages.create(model=model, max_tokens=200, messages=[{"role": "user", "content": content}])
        text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
        data = json.loads(text[text.index("{") : text.rindex("}") + 1])
        return BedResult(bool(data.get("clear")), str(data.get("reason", "")), method="llm")
    except Exception as e:  # network, parse, API errors -> unknown, never "clear"
        return BedResult(None, f"vision check failed: {e}", method="llm")
