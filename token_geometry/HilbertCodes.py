"""
token_geometry.HilbertCodes
===========================

Hilbert curve encoding utilities for tokenizing geographic polygons.

This module mirrors the Morton pipeline:
- Same fixed-point lon/lat normalization
- Same delta encode/decode
- Same sign+magnitude packing (Solidity-friendly)
- Same MultiPolygon packing separator scheme

Why Hilbert?
------------
Hilbert ordering generally preserves spatial locality better than Morton/Z-order,
which can improve clustering and reduce "jumps" in code sequences for many shapes.

Implementation notes
--------------------
We map (lon_int, lat_int) onto a 2^BITS x 2^BITS grid. With BITS=32, the Hilbert
index fits in 64 bits, which is EVM-friendly (stored in uint256).

This is a classic 2D Hilbert implementation (Butz-style).
"""

from __future__ import annotations

from typing import List

# Fixed-point geographic encoding parameters (kept identical to MortonCodes)
PRECISION: float = 1e6
ROUND: int = 6

LAT_SHIFT: int = 90
LON_SHIFT: int = 180

# Hilbert grid resolution: 2^BITS per axis.
HILBERT_BITS: int = 32

POLYGON_SEPARATOR: int = -1  # packed as 0xFF


def _rot(n: int, x: int, y: int, rx: int, ry: int) -> tuple[int, int]:
    if ry == 0:
        if rx == 1:
            x = n - 1 - x
            y = n - 1 - y
        x, y = y, x
    return x, y


def encode_hilbert(lat_int: int, lon_int: int, bits: int = HILBERT_BITS) -> int:
    """
    Encode (lat_int, lon_int) in shifted/scaled integer space to an unsigned Hilbert index.

    We use:
      x = lon_int
      y = lat_int

    Values are clamped to [0, 2^bits - 1] for safety.
    """
    if bits <= 0:
        return 0

    n = 1 << bits
    x = lon_int
    y = lat_int

    if x < 0:
        x = 0
    elif x >= n:
        x = n - 1

    if y < 0:
        y = 0
    elif y >= n:
        y = n - 1

    d = 0
    s = n >> 1
    xx, yy = x, y
    while s > 0:
        rx = 1 if (xx & s) else 0
        ry = 1 if (yy & s) else 0
        d += s * s * ((3 * rx) ^ ry)
        xx, yy = _rot(s, xx, yy, rx, ry)
        s >>= 1

    return int(d)


def decode_hilbert(h: int, bits: int = HILBERT_BITS) -> tuple[int, int]:
    """
    Inverse of encode_hilbert.

    Returns:
      (lat_int, lon_int) in shifted/scaled integer space.
    """
    if bits <= 0:
        return 0, 0

    n = 1 << bits
    x = 0
    y = 0
    t = int(h)
    s = 1
    while s < n:
        rx = 1 & (t // 2)
        ry = 1 & (t ^ rx)
        x, y = _rot(s, x, y, rx, ry)
        x += s * rx
        y += s * ry
        t //= 4
        s *= 2

    # x=lon_int, y=lat_int
    return int(y), int(x)


def delta_encode(codes: List[int]) -> List[int]:
    deltas = [codes[0]]
    for i in range(1, len(codes)):
        deltas.append(codes[i] - codes[i - 1])
    return deltas


def delta_decode(deltas: List[int]) -> List[int]:
    codes = [deltas[0]]
    for i in range(1, len(deltas)):
        codes.append(codes[i - 1] + deltas[i])
    return codes


def bit_length(value: int) -> int:
    return value.bit_length()


def pack_deltas(deltas: List[int]) -> bytes:
    packed = bytearray()
    for delta in deltas:
        is_negative = delta < 0
        abs_delta = abs(delta)

        byte_len = max(1, (bit_length(abs_delta) + 7) // 8)
        if byte_len > 127:
            raise ValueError("Delta magnitude too large to encode (byte_len > 127).")

        header = byte_len | (0x80 if is_negative else 0x00)
        packed.append(header)

        for i in reversed(range(byte_len)):
            packed.append((abs_delta >> (i * 8)) & 0xFF)

    return bytes(packed)


def unpack_deltas(packed_bytes: bytes) -> List[int]:
    deltas: List[int] = []
    idx = 0
    n = len(packed_bytes)

    while idx < n:
        header = packed_bytes[idx]
        idx += 1

        is_negative = (header & 0x80) != 0
        byte_len = header & 0x7F

        abs_delta = 0
        for _ in range(byte_len):
            abs_delta = (abs_delta << 8) | packed_bytes[idx]
            idx += 1

        deltas.append(-abs_delta if is_negative else abs_delta)

    return deltas


def pack_multipolygon_deltas(multipolygon_deltas: List[List[int]]) -> bytes:
    packed = bytearray()
    for deltas in multipolygon_deltas:
        packed.extend(pack_deltas(deltas))
        packed.append(POLYGON_SEPARATOR & 0xFF)
    return bytes(packed)


def unpack_multipolygon_deltas(packed_bytes: bytes) -> List[List[int]]:
    polys: List[List[int]] = []
    cur: List[int] = []

    idx = 0
    n = len(packed_bytes)

    while idx < n:
        header = packed_bytes[idx]
        idx += 1

        if header == (POLYGON_SEPARATOR & 0xFF):
            polys.append(cur)
            cur = []
            continue

        is_negative = (header & 0x80) != 0
        byte_len = header & 0x7F

        abs_delta = 0
        for _ in range(byte_len):
            abs_delta = (abs_delta << 8) | packed_bytes[idx]
            idx += 1

        cur.append(-abs_delta if is_negative else abs_delta)

    return polys

def multipolygon_from_unpacked_hilbert_deltas(unpacked_multipolygon_deltas: List[List[int]]):
    """
    Reconstruct a Shapely MultiPolygon from unpacked Hilbert delta streams.

    Notes
    -----
    - This mirrors the Phase 1 encoding approach: each sub-list is a polygon's
      exterior ring delta stream (including closure point if present).
    - Holes/interiors are not represented here (exterior only).
    - Coordinates are reconstructed in lon/lat degrees (EPSG:4326 assumption)
      using the same fixed-point scale/shifts used for encoding.
    """
    from shapely.geometry import Polygon, MultiPolygon

    polygons = []
    for hilbert_delta in unpacked_multipolygon_deltas:
        # delta decode -> absolute hilbert indices
        hilbert_codes = delta_decode(hilbert_delta)

        # hilbert -> (lat_int, lon_int) integer space
        latlon_ints = [decode_hilbert(h) for h in hilbert_codes]

        # integer space -> lon/lat degrees
        lonlat = [
            (
                round(lon_i / PRECISION - LON_SHIFT, ROUND),
                round(lat_i / PRECISION - LAT_SHIFT, ROUND),
            )
            for (lat_i, lon_i) in latlon_ints
        ]

        polygons.append(Polygon(lonlat))

    return MultiPolygon(polygons)
