"""Generate a multi-resolution Windows .ico file (PNG-in-ICO) using only stdlib."""

from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path


def _encode_png(width: int, height: int, rgba: bytes) -> bytes:
    def chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)

    raw_rows = bytearray()
    stride = width * 4
    for y in range(height):
        raw_rows.append(0)
        raw_rows.extend(rgba[y * stride : (y + 1) * stride])

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw_rows), 9)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def _dist_to_segment(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    vx, vy = bx - ax, by - ay
    wx, wy = px - ax, py - ay
    c1 = wx * vx + wy * vy
    if c1 <= 0:
        return math.hypot(px - ax, py - ay)
    c2 = vx * vx + vy * vy
    if c2 <= c1:
        return math.hypot(px - bx, py - by)
    t = c1 / c2
    return math.hypot(px - (ax + t * vx), py - (ay + t * vy))


def _render_icon(size: int) -> bytes:
    buf = bytearray(size * size * 4)
    cx, cy = size / 2.0, size / 2.0
    pad = size * 0.06
    radius = size * 0.22
    half_box = (size / 2.0) - pad - radius

    # Search ring & magnet U motif coordinates
    ring_cx, ring_cy = size * 0.44, size * 0.44
    ring_r = size * 0.22
    ring_thick = max(1.4, size * 0.065)

    for y in range(size):
        for x in range(size):
            px, py = x + 0.5, y + 0.5
            # Signed distance to rounded square
            dx = max(abs(px - cx) - half_box, 0.0)
            dy = max(abs(py - cy) - half_box, 0.0)
            sd_box = math.hypot(dx, dy) - radius

            if sd_box > 0.8:
                continue

            alpha_bg = min(1.0, max(0.0, 0.8 - sd_box))
            # Gradient from #2563EB (top-left) to #1D4ED8 (bottom-right)
            t = (px + py) / (2.0 * size)
            r = int(37 * (1 - t) + 29 * t)
            g = int(99 * (1 - t) + 78 * t)
            b = int(235 * (1 - t) + 216 * t)

            # White magnifying glass circle
            d_ring = abs(math.hypot(px - ring_cx, py - ring_cy) - ring_r) - ring_thick
            # Handle from 45 deg
            hx1 = ring_cx + (ring_r + ring_thick * 0.3) * 0.7071
            hy1 = ring_cy + (ring_r + ring_thick * 0.3) * 0.7071
            hx2 = size * 0.77
            hy2 = size * 0.77
            d_handle = _dist_to_segment(px, py, hx1, hy1, hx2, hy2) - (ring_thick * 1.1)

            # Inner magnet tips (red/cyan accent inside ring)
            d_fg = min(d_ring, d_handle)
            if d_fg < 0.7:
                fg_mix = min(1.0, max(0.0, 0.7 - d_fg))
                r = int(r * (1 - fg_mix) + 255 * fg_mix)
                g = int(g * (1 - fg_mix) + 255 * fg_mix)
                b = int(b * (1 - fg_mix) + 255 * fg_mix)
            else:
                # Subtle inner download arrow inside the ring
                d_shaft = _dist_to_segment(px, py, ring_cx, ring_cy - ring_r * 0.42, ring_cx, ring_cy + ring_r * 0.38) - max(1.0, size * 0.042)
                d_left = _dist_to_segment(px, py, ring_cx - ring_r * 0.34, ring_cy + ring_r * 0.06, ring_cx, ring_cy + ring_r * 0.42) - max(1.0, size * 0.042)
                d_right = _dist_to_segment(px, py, ring_cx + ring_r * 0.34, ring_cy + ring_r * 0.06, ring_cx, ring_cy + ring_r * 0.42) - max(1.0, size * 0.042)
                d_arrow = min(d_shaft, d_left, d_right)
                if d_arrow < 0.7:
                    arr_mix = min(1.0, max(0.0, 0.7 - d_arrow))
                    r = int(r * (1 - arr_mix) + 191 * arr_mix)
                    g = int(g * (1 - arr_mix) + 219 * arr_mix)
                    b = int(b * (1 - arr_mix) + 254 * arr_mix)

            idx = (y * size + x) * 4
            buf[idx] = r
            buf[idx + 1] = g
            buf[idx + 2] = b
            buf[idx + 3] = int(round(alpha_bg * 255))

    return _encode_png(size, size, bytes(buf))


def build_ico(output_path: Path, sizes: tuple[int, ...] = (16, 32, 48, 256)) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    png_blobs = [(sz, _render_icon(sz)) for sz in sizes]

    header = struct.pack("<HHH", 0, 1, len(png_blobs))
    offset = 6 + 16 * len(png_blobs)
    entries = bytearray()
    payload = bytearray()

    for sz, blob in png_blobs:
        w = 0 if sz >= 256 else sz
        h = 0 if sz >= 256 else sz
        entries.extend(struct.pack("<BBBBHHII", w, h, 0, 0, 1, 32, len(blob), offset))
        payload.extend(blob)
        offset += len(blob)

    output_path.write_bytes(header + bytes(entries) + bytes(payload))


if __name__ == "__main__":
    root = Path(__file__).resolve().parent.parent
    out = root / "assets" / "app.ico"
    build_ico(out)
    print(f"Generated icon: {out} ({out.stat().st_size} bytes)")
