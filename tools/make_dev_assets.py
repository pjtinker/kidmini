"""Generate fake camera frames and a sample library so KidPrint runs with no hardware.

    python tools/make_dev_assets.py

Creates:
  dev/camera/empty.png, object.png, small.png, darker.png, hand.png, shifted.png
  dev/camera/current.png      (the "live" frame the folder camera serves; copy others over it)
  library/*.bgcode, *.gcode   (tiny files with embedded thumbnails + estimated time)
  web/icon.png
"""

from __future__ import annotations

import base64
import struct
import sys
import zlib
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
W, H = 1280, 720
BED = np.array([[300, 260], [980, 260], [1100, 660], [180, 660]], np.int32)


def scene(seed=0, light=1.0, shift=(0, 0)) -> np.ndarray:
    rng = np.random.default_rng(seed)
    img = np.full((H, W, 3), (70, 64, 60), np.uint8)  # dark workbench
    cv2.rectangle(img, (0, 0), (W, 200), (150, 150, 140), -1)  # wall
    cv2.rectangle(img, (120, 120), (1160, 220), (30, 30, 30), -1)  # printer frame bar
    bed = BED + np.array(shift, np.int32)
    cv2.fillPoly(img, [bed + [0, 12]], (25, 25, 25))  # heatbed edge
    cv2.fillPoly(img, [bed], (60, 120, 160))  # textured PEI sheet (gold-ish in BGR)
    tex = rng.integers(-12, 12, (H, W, 1), dtype=np.int16)  # sheet sparkle
    mask = np.zeros((H, W), np.uint8)
    cv2.fillPoly(mask, [bed], 255)
    img = np.where(mask[..., None] > 0, np.clip(img.astype(np.int16) + tex, 0, 255), img).astype(np.uint8)
    noise = rng.normal(0, 2.0, img.shape)
    img = np.clip(img.astype(np.float32) * light + noise, 0, 255).astype(np.uint8)
    return img


def add_dino(img, center, scale=1.0, color=(80, 200, 60)):
    x, y = center
    s = scale
    cv2.ellipse(img, (x, y), (int(70 * s), int(40 * s)), 0, 0, 360, color, -1)
    cv2.circle(img, (x + int(70 * s), y - int(40 * s)), int(25 * s), color, -1)
    cv2.rectangle(img, (x - int(40 * s), y + int(20 * s)), (x - int(20 * s), y + int(60 * s)), color, -1)
    cv2.rectangle(img, (x + int(20 * s), y + int(20 * s)), (x + int(40 * s), y + int(60 * s)), color, -1)
    # shading so it's 3D-ish
    cv2.ellipse(img, (x, y + int(15 * s)), (int(60 * s), int(15 * s)), 0, 0, 180, tuple(int(c * 0.6) for c in color), -1)
    return img


def make_camera():
    out = ROOT / "dev" / "camera"
    out.mkdir(parents=True, exist_ok=True)
    empty = scene(1)
    cv2.imwrite(str(out / "empty.png"), empty)
    for i in range(2, 4):  # extra empty frames with different noise (for calibration realism)
        cv2.imwrite(str(out / f"empty{i}.png"), scene(i))
    cv2.imwrite(str(out / "object.png"), add_dino(scene(5), (640, 460)))
    cv2.imwrite(str(out / "small.png"), add_dino(scene(6), (820, 560), 0.3, (240, 240, 240)))
    cv2.imwrite(str(out / "darker.png"), scene(7, light=0.8))
    cv2.imwrite(str(out / "shifted.png"), scene(8, shift=(4, 3)))
    hand = scene(9)
    cv2.ellipse(hand, (700, 420), (160, 90), 20, 0, 360, (120, 150, 210), -1)  # a skin-tone blob
    cv2.imwrite(str(out / "hand.png"), hand)
    cv2.imwrite(str(out / "current.png"), empty)


def thumb_png(kind: str, size=300) -> bytes:
    img = np.full((size, size, 3), (255, 239, 243), np.uint8)
    c = size // 2
    if kind == "dino":
        add_dino(img, (c - 20, c + 10), 1.3, (60, 190, 80))
    elif kind == "star":
        pts = []
        for i in range(10):
            r = 120 if i % 2 == 0 else 50
            a = np.pi / 2 + i * np.pi / 5
            pts.append([c + r * np.cos(a), c - r * np.sin(a)])
        cv2.fillPoly(img, [np.array(pts, np.int32)], (60, 200, 255))
    elif kind == "rocket":
        cv2.ellipse(img, (c, c), (45, 120), 0, 0, 360, (90, 90, 230), -1)
        cv2.circle(img, (c, c - 30), 22, (255, 220, 160), -1)
        cv2.fillPoly(img, [np.array([[c - 45, c + 60], [c - 90, c + 130], [c - 30, c + 100]], np.int32)], (60, 60, 200), )
        cv2.fillPoly(img, [np.array([[c + 45, c + 60], [c + 90, c + 130], [c + 30, c + 100]], np.int32)], (60, 60, 200))
    elif kind == "heart":
        cv2.circle(img, (c - 50, c - 30), 60, (120, 90, 255), -1)
        cv2.circle(img, (c + 50, c - 30), 60, (120, 90, 255), -1)
        cv2.fillPoly(img, [np.array([[c - 108, c], [c + 108, c], [c, c + 120]], np.int32)], (120, 90, 255))
    elif kind == "boat":
        cv2.fillPoly(img, [np.array([[50, 190], [250, 190], [210, 240], [90, 240]], np.int32)], (60, 140, 230))
        cv2.fillPoly(img, [np.array([[150, 50], [150, 180], [240, 180]], np.int32)], (250, 250, 250))
        cv2.line(img, (150, 40), (150, 190), (80, 60, 50), 6)
    return cv2.imencode(".png", img)[1].tobytes()


def write_bgcode(path: Path, png: bytes, est: str):
    """Minimal valid-shape bgcode: header, metadata blocks, thumbnail, one G-code block. CRC32 checksums."""

    def block(btype: int, params: bytes, payload: bytes, compress=False) -> bytes:
        if compress:
            comp = zlib.compress(payload)
            hdr = struct.pack("<HHII", btype, 1, len(payload), len(comp))
            body = hdr + params + comp
        else:
            hdr = struct.pack("<HHI", btype, 0, len(payload))
            body = hdr + params + payload
        return body + struct.pack("<I", zlib.crc32(body) & 0xFFFFFFFF)

    ini = lambda d: "".join(f"{k}={v}\n" for k, v in d.items()).encode()
    out = b"GCDE" + struct.pack("<IH", 1, 1)
    out += block(0, struct.pack("<H", 0), ini({"Producer": "KidPrint dev assets"}))
    out += block(3, struct.pack("<H", 0), ini({"printer_model": "MINI", "filament_type": "PLA"}))
    out += block(5, struct.pack("<HHH", 0, 300, 300), png)
    out += block(4, struct.pack("<H", 0), ini({"estimated printing time (normal mode)": est}), compress=True)
    out += block(2, struct.pack("<H", 0), ini({"layer_height": "0.2"}), compress=True)
    out += block(1, struct.pack("<H", 0), b"G28\nG1 Z10\n")
    path.write_bytes(out)


def write_gcode(path: Path, png: bytes, est: str):
    b64 = base64.b64encode(png).decode()
    lines = [f"; {b64[i:i + 78]}" for i in range(0, len(b64), 78)]
    path.write_text(
        "; generated by KidPrint dev assets\n;\n"
        f"; thumbnail begin 300x300 {len(b64)}\n" + "\n".join(lines) + "\n; thumbnail end\n;\n"
        "G28\nG1 Z10\n"
        f"; estimated printing time (normal mode) = {est}\n"
    )


def make_library():
    lib = ROOT / "library"
    lib.mkdir(exist_ok=True)
    write_bgcode(lib / "dino_0.2mm_PLA_MINI_45m.bgcode", thumb_png("dino"), "45m 10s")
    write_bgcode(lib / "star.bgcode", thumb_png("star"), "18m 2s")
    write_bgcode(lib / "rocket.bgcode", thumb_png("rocket"), "1h 52m 0s")
    write_gcode(lib / "heart.gcode", thumb_png("heart"), "12m 40s")
    write_bgcode(lib / "boat.bgcode", thumb_png("boat"), "1h 5m 3s")
    (lib / "rocket.yaml").write_text("title: Big Rocket\nkids: [big]\n")
    (lib / "dino_0.2mm_PLA_MINI_45m.yaml").write_text("title: Dino\norder: 1\n")


def make_icon():
    img = np.full((512, 512, 3), (80, 35, 43), np.uint8)
    cv2.circle(img, (256, 256), 200, (60, 201, 255), -1)
    add_dino(img, (230, 270), 1.6, (126, 194, 46))
    cv2.imwrite(str(ROOT / "web" / "icon.png"), img)


if __name__ == "__main__":
    make_camera()
    make_library()
    make_icon()
    print("dev assets written under", ROOT, file=sys.stderr)
