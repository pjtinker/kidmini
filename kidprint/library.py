"""The print library: a folder of parent-approved, pre-sliced files.

library/
  dino.bgcode          <- sliced in PrusaSlicer for the MINI (thumbnail is embedded)
  dino.yaml            <- optional: title, kids allowed, sort order, hidden
  rocket.gcode

Thumbnails and estimated time are read straight out of the sliced file, so adding
a model is just "export from PrusaSlicer into this folder".
"""

from __future__ import annotations

import base64
import re
import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path

import yaml

PRINT_EXTS = {".bgcode", ".gcode"}
THUMB_MIME = {0: "image/png", 1: "image/jpeg", 2: "image/qoi"}


@dataclass
class Thumbnail:
    width: int
    height: int
    mime: str
    data: bytes


@dataclass
class LibraryItem:
    id: str
    path: Path
    title: str
    est_seconds: int | None = None
    kids: list[str] = field(default_factory=lambda: ["all"])
    order: int = 100
    hidden: bool = False
    thumbnail: Thumbnail | None = None

    def allowed_for(self, kid_id: str) -> bool:
        return "all" in self.kids or kid_id in self.kids

    def to_json(self):
        return {
            "id": self.id,
            "title": self.title,
            "est_seconds": self.est_seconds,
            "kids": self.kids,
            "has_thumbnail": self.thumbnail is not None,
        }


# ---------------------------------------------------------------- time parsing
_TIME_RE = re.compile(r"(?:(\d+)d)?\s*(?:(\d+)h)?\s*(?:(\d+)m)?\s*(?:(\d+)s)?")


def parse_duration(text: str) -> int | None:
    m = _TIME_RE.fullmatch(text.strip())
    if not m or not any(m.groups()):
        return None
    d, h, mi, s = (int(g or 0) for g in m.groups())
    return ((d * 24 + h) * 60 + mi) * 60 + s


def _est_from_kv(kv: dict[str, str]) -> int | None:
    for key in ("estimated printing time (normal mode)", "estimated printing time"):
        if key in kv:
            return parse_duration(kv[key])
    return None


# ---------------------------------------------------------------- ASCII G-code
def read_gcode_meta(path: Path) -> tuple[list[Thumbnail], int | None]:
    thumbs: list[Thumbnail] = []
    est = None
    text = path.read_text(errors="replace")
    for m in re.finditer(
        r"^; thumbnail(?:_(PNG|JPG|QOI))? begin (\d+)x(\d+) \d+\s*\n(.*?)^; thumbnail(?:_\w+)? end",
        text,
        re.M | re.S,
    ):
        fmt, w, h, body = m.groups()
        b64 = "".join(line.lstrip("; ").strip() for line in body.splitlines())
        mime = {"JPG": "image/jpeg", "QOI": "image/qoi"}.get(fmt or "PNG", "image/png")
        try:
            thumbs.append(Thumbnail(int(w), int(h), mime, base64.b64decode(b64)))
        except ValueError:
            pass
    m = re.search(r"^; estimated printing time \(normal mode\) = (.+)$", text, re.M)
    if m:
        est = parse_duration(m.group(1))
    return thumbs, est


# ---------------------------------------------------------------- binary G-code
# Spec: https://github.com/prusa3d/libbgcode/blob/main/doc/specifications.md
def read_bgcode_meta(path: Path) -> tuple[list[Thumbnail], int | None]:
    data = path.read_bytes()
    if data[:4] != b"GCDE":
        raise ValueError("not a bgcode file")
    _version, checksum_type = struct.unpack_from("<IH", data, 4)
    csum_len = 4 if checksum_type == 1 else 0
    off = 10
    thumbs: list[Thumbnail] = []
    est = None
    while off + 8 <= len(data):
        btype, comp, usize = struct.unpack_from("<HHI", data, off)
        off += 8
        csize = usize
        if comp != 0:
            (csize,) = struct.unpack_from("<I", data, off)
            off += 4
        if btype == 1:  # first G-code block: everything we need comes before it
            break
        plen = 6 if btype == 5 else 2
        params = data[off : off + plen]
        off += plen
        payload = data[off : off + csize]
        off += csize + csum_len
        if comp == 1:
            payload = zlib.decompress(payload)
        elif comp != 0:
            continue  # heatshrink-compressed metadata: skip (not used by default)
        if btype == 5:
            fmt, w, h = struct.unpack("<HHH", params)
            thumbs.append(Thumbnail(w, h, THUMB_MIME.get(fmt, "application/octet-stream"), payload))
        elif btype in (0, 3, 4):  # file / printer / print metadata, INI "key=value"
            kv = dict(
                line.split("=", 1) for line in payload.decode(errors="replace").splitlines() if "=" in line
            )
            est = est or _est_from_kv({k.strip(): v.strip() for k, v in kv.items()})
    return thumbs, est


def decode_qoi(data: bytes) -> tuple[int, int, bytes]:
    """Decode a QOI image (https://qoiformat.org) to raw RGBA. PrusaSlicer's MINI/MK4
    profiles often embed thumbnails as QOI, which browsers can't show."""
    if data[:4] != b"qoif":
        raise ValueError("not QOI")
    w, h = struct.unpack(">II", data[4:12])
    out = bytearray(w * h * 4)
    index = [(0, 0, 0, 0)] * 64
    r, g, b, a = 0, 0, 0, 255
    p, n, total = 14, 0, w * h
    end = len(data) - 8
    while n < total and p < end:
        b1 = data[p]
        p += 1
        run = 1
        if b1 == 0xFE:
            r, g, b = data[p], data[p + 1], data[p + 2]
            p += 3
        elif b1 == 0xFF:
            r, g, b, a = data[p], data[p + 1], data[p + 2], data[p + 3]
            p += 4
        else:
            tag = b1 & 0xC0
            if tag == 0x00:
                r, g, b, a = index[b1]
            elif tag == 0x40:
                r = (r + ((b1 >> 4) & 3) - 2) & 255
                g = (g + ((b1 >> 2) & 3) - 2) & 255
                b = (b + (b1 & 3) - 2) & 255
            elif tag == 0x80:
                b2 = data[p]
                p += 1
                dg = (b1 & 0x3F) - 32
                r = (r + dg - 8 + ((b2 >> 4) & 15)) & 255
                g = (g + dg) & 255
                b = (b + dg - 8 + (b2 & 15)) & 255
            else:
                run = (b1 & 0x3F) + 1
        index[(r * 3 + g * 5 + b * 7 + a * 11) % 64] = (r, g, b, a)
        px = bytes((r, g, b, a)) * run
        out[n * 4 : (n + run) * 4] = px
        n += run
    return w, h, bytes(out)


def _qoi_to_png(t: Thumbnail) -> Thumbnail | None:
    try:
        import cv2
        import numpy as np

        w, h, rgba = decode_qoi(t.data)
        img = cv2.cvtColor(np.frombuffer(rgba, np.uint8).reshape(h, w, 4), cv2.COLOR_RGBA2BGRA)
        return Thumbnail(w, h, "image/png", cv2.imencode(".png", img)[1].tobytes())
    except Exception:
        return None


def pick_thumbnail(thumbs: list[Thumbnail]) -> Thumbnail | None:
    best = max(thumbs, key=lambda t: t.width * t.height, default=None)
    if best and best.mime == "image/qoi":
        return _qoi_to_png(best)
    return best if best and best.mime in ("image/png", "image/jpeg") else None


# ---------------------------------------------------------------- library
def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


class Library:
    def __init__(self, folder: Path):
        self.folder = folder
        self.items: dict[str, LibraryItem] = {}

    def scan(self) -> None:
        items: dict[str, LibraryItem] = {}
        self.folder.mkdir(parents=True, exist_ok=True)
        for p in sorted(self.folder.iterdir()):
            if p.suffix.lower() not in PRINT_EXTS:
                continue
            try:
                thumbs, est = read_bgcode_meta(p) if p.suffix.lower() == ".bgcode" else read_gcode_meta(p)
            except Exception:
                thumbs, est = [], None
            meta = {}
            side = p.with_suffix(".yaml")
            if side.exists():
                meta = yaml.safe_load(side.read_text()) or {}
            title = meta.get("title") or re.sub(r"[_-]+", " ", p.stem).split(" 0.")[0].strip().title()
            item = LibraryItem(
                id=_slug(p.stem),
                path=p,
                title=title,
                est_seconds=meta.get("est_seconds", est),
                kids=meta.get("kids", ["all"]),
                order=meta.get("order", 100),
                hidden=meta.get("hidden", False),
                thumbnail=pick_thumbnail(thumbs),
            )
            items[item.id] = item
        self.items = items

    def list_for(self, kid_id: str | None) -> list[LibraryItem]:
        out = [i for i in self.items.values() if not i.hidden and (kid_id is None or i.allowed_for(kid_id))]
        return sorted(out, key=lambda i: (i.order, i.est_seconds or 0, i.title))

    def get(self, item_id: str) -> LibraryItem | None:
        return self.items.get(item_id)
