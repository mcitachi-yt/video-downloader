#!/usr/bin/env python3
"""Generate the Edge/Chrome extension icons (no Pillow needed)."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

OUT_DIR = Path(__file__).resolve().parent.parent / "extension" / "icons"
SIZES = (16, 32, 48, 128)
SS = 4  # supersampling factor per axis


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def in_rounded_rect(x: float, y: float, r: float = 0.24) -> bool:
    qx = abs(x - 0.5) - (0.5 - r)
    qy = abs(y - 0.5) - (0.5 - r)
    dx = max(qx, 0.0)
    dy = max(qy, 0.0)
    dist = (dx * dx + dy * dy) ** 0.5 + min(max(qx, qy), 0.0) - r
    return dist <= 0.0


def in_triangle(px: float, py: float, a, b, c) -> bool:
    def sign(p1, p2, p3):
        return (p1[0] - p3[0]) * (p2[1] - p3[1]) - (p2[0] - p3[0]) * (p1[1] - p3[1])

    d1 = sign((px, py), a, b)
    d2 = sign((px, py), b, c)
    d3 = sign((px, py), c, a)
    neg = d1 < 0 or d2 < 0 or d3 < 0
    pos = d1 > 0 or d2 > 0 or d3 > 0
    return not (neg and pos)


TRI = ((0.50, 0.73), (0.24, 0.44), (0.76, 0.44))


def in_arrow(x: float, y: float) -> bool:
    if 0.40 <= x <= 0.60 and 0.18 <= y <= 0.52:
        return True
    return in_triangle(x, y, *TRI)


def in_tray(x: float, y: float) -> bool:
    return 0.25 <= x <= 0.75 and 0.79 <= y <= 0.87


def sample(x: float, y: float):
    """Return (r, g, b, a) for a point in the unit square, or None if transparent."""
    if not in_rounded_rect(x, y):
        return None
    if in_arrow(x, y) or in_tray(x, y):
        return (255, 255, 255, 255)
    t = (x + y) / 2.0
    r = lerp(79, 124, t)
    g = lerp(140, 92, t)
    b = lerp(255, 255, t)
    return (r, g, b, 255)


def render(size: int) -> bytes:
    rows = []
    step = 1.0 / (size * SS)
    for py in range(size):
        row = bytearray()
        for px in range(size):
            acc_r = acc_g = acc_b = acc_a = 0.0
            for oy in range(SS):
                y = (py * SS + oy + 0.5) * step
                for ox in range(SS):
                    x = (px * SS + ox + 0.5) * step
                    s = sample(x, y)
                    if s is not None:
                        acc_r += s[0]
                        acc_g += s[1]
                        acc_b += s[2]
                        acc_a += s[3]
            n = SS * SS
            alpha = acc_a / n
            if alpha <= 0:
                row += bytes((0, 0, 0, 0))
            else:
                # Premultiplied averages: divide colour by number of covered samples.
                covered = acc_a / 255.0
                row += bytes(
                    (
                        round(acc_r / covered),
                        round(acc_g / covered),
                        round(acc_b / covered),
                        round(alpha),
                    )
                )
        rows.append(b"\x00" + bytes(row))
    raw = b"".join(rows)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for size in SIZES:
        path = OUT_DIR / f"icon{size}.png"
        path.write_bytes(render(size))
        print(f"wrote {path} ({path.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
