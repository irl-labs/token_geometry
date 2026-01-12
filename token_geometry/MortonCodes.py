"""
token_geometry.MortonCodes
==========================

Morton (Z-order) encoding utilities for tokenizing geographic polygons.

This module provides:
- Coordinate normalization (lon/lat -> non-negative integers)
- Morton encoding/decoding via bit interleaving
- Delta encoding/decoding
- Compact sign+magnitude packing for deltas (Solidity-friendly)
- MultiPolygon packing with a single-byte polygon separator

Design notes
------------
We use a fixed-point representation for latitude/longitude:

- PRECISION = 1e6  (micro-degrees)
  * 1 micro-degree is ~0.111 meters at the equator, which is a pragmatic
    balance between spatial uniqueness and payload size.

- LAT_SHIFT = 90, LON_SHIFT = 180
  * Shifts lon/lat to strictly non-negative values so they can be treated
    as unsigned ints when desired.

- ROUND = 6
  * Matches PRECISION scale.

The bit-interleaving implementation below interleaves up to 32 bits per axis
(64-bit Morton code). This fits easily in uint256 for EVM usage.

Important
---------
This module is library-only. Runnables live in scripts/ to keep import surfaces clean.
"""

from __future__ import annotations

from typing import List

# Fixed-point geographic encoding parameters
PRECISION: float = 1e6
ROUND: int = 6

LAT_SHIFT: int = 90
LON_SHIFT: int = 180

POLYGON_SEPARATOR: int = -1  # packed as 0xFF


def interleave_bits(x: int, y: int) -> int:
    """Interleave up to 32 bits of x and y to form a 64-bit Morton code."""
    result = 0
    for i in range(32):
        result |= (x & (1 << i)) << i | (y & (1 << i)) << (i + 1)
    return result


def extract_bits(morton_code: int, offset: int) -> int:
    """Extract every other bit starting at offset (0 for x, 1 for y)."""
    result = 0
    for i in range(32):
        result |= (morton_code & (1 << (2 * i + offset))) >> (2 * i + offset - i)
    return result


def encode_morton(lat_int: int, lon_int: int) -> int:
    """
    Encode integer latitude/longitude (already shifted/scaled) into a Morton code.

    Parameters
    ----------
    lat_int, lon_int:
        Non-negative fixed-point integer coordinates, typically:
        lat_int = round(PRECISION*(lat + LAT_SHIFT), ROUND)
        lon_int = round(PRECISION*(lon + LON_SHIFT), ROUND)
    """
    return interleave_bits(lat_int, lon_int)


def decode_morton(morton_code: int) -> tuple[int, int]:
    """
    Decode Morton code back to (lat_int, lon_int) integers (shifted/scaled space).
    """
    lat_bits = extract_bits(morton_code, 0)
    lon_bits = extract_bits(morton_code, 1)
    return int(lat_bits), int(lon_bits)


def delta_encode(codes: List[int]) -> List[int]:
    """Delta encode a list of codes: [c0, c1-c0, c2-c1, ...]."""
    deltas = [codes[0]]
    for i in range(1, len(codes)):
        deltas.append(codes[i] - codes[i - 1])
    return deltas


def delta_decode(deltas: List[int]) -> List[int]:
    """Inverse of delta_encode."""
    codes = [deltas[0]]
    for i in range(1, len(deltas)):
        codes.append(codes[i - 1] + deltas[i])
    return codes


def bit_length(value: int) -> int:
    return value.bit_length()


def pack_deltas(deltas: List[int]) -> bytes:
    """
    Pack signed deltas into bytes.

    Format per delta:
      header_byte: [sign bit (0x80) | byte_length (0..127)]
      payload: big-endian magnitude bytes

    This matches the sign+magnitude strategy commonly decoded in Solidity.
    """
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
    """Inverse of pack_deltas."""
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
    """
    Pack a list of polygon delta sequences into a single byte stream,
    inserting POLYGON_SEPARATOR between polygons.

    Separator is encoded as 0xFF.
    """
    packed = bytearray()

    for deltas in multipolygon_deltas:
        packed.extend(pack_deltas(deltas))
        packed.append(POLYGON_SEPARATOR & 0xFF)

    return bytes(packed)


def unpack_multipolygon_deltas(packed_bytes: bytes) -> List[List[int]]:
    """Inverse of pack_multipolygon_deltas."""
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

def multipolygon_from_unpacked_morton_deltas(unpacked_multipolygon_deltas):
    from shapely.geometry import Polygon, MultiPolygon

    polygons=[]
    for morton_delta in unpacked_multipolygon_deltas:   
        lat_lon_pairs = [decode_morton(x) for x in delta_decode(morton_delta)]
        lat_lon_pairs = [(round(y/PRECISION-LON_SHIFT,6),round(x/PRECISION-LAT_SHIFT,ROUND)) for (x,y) in lat_lon_pairs]
    
        polygons.append(Polygon(lat_lon_pairs))  # Recreate the Polygon

    return MultiPolygon(polygons)
