"""
token_geometry.token_id
=======================

Centroid-derived tokenId helpers.

We derive a stable identifier from the centroid of a geometry:
  1) compute centroid in lon/lat (EPSG:4326)
  2) shift+scale to non-negative fixed-point integers
  3) encode to a compact unsigned index (Morton or Hilbert)

This does NOT replace full-geometry uniqueness: it is intended as an indexable
identifier that pairs naturally with an immutable on-chain compressed polygon
byte payload.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Tuple

from shapely.geometry.base import BaseGeometry

from token_geometry.MortonCodes import (
    PRECISION as PRECISION_M,
    ROUND as ROUND_M,
    LAT_SHIFT as LAT_SHIFT_M,
    LON_SHIFT as LON_SHIFT_M,
    encode_morton,
)
from token_geometry.HilbertCodes import (
    PRECISION as PRECISION_H,
    ROUND as ROUND_H,
    LAT_SHIFT as LAT_SHIFT_H,
    LON_SHIFT as LON_SHIFT_H,
    encode_hilbert,
)


CurveType = Literal["morton", "hilbert"]


@dataclass(frozen=True)
class CentroidTokenId:
    curve: CurveType
    token_id: int
    centroid_lonlat: Tuple[float, float]
    centroid_latlon_int: Tuple[int, int]  # (lat_int, lon_int)


def _fixed_point(lat: float, lon: float, *, precision: float, lat_shift: int, lon_shift: int, round_n: int) -> Tuple[int, int]:
    lat_i = int(round(precision * (lat + lat_shift), round_n))
    lon_i = int(round(precision * (lon + lon_shift), round_n))
    return lat_i, lon_i


def token_id_from_geometry_centroid(geom: BaseGeometry, curve: CurveType = "morton") -> CentroidTokenId:
    """
    Compute tokenId from geometry centroid.

    Assumes geometry is in EPSG:4326 lon/lat degrees.
    """
    if geom.is_empty:
        raise ValueError("Empty geometry has no centroid.")

    c = geom.centroid
    lon = float(c.x)
    lat = float(c.y)

    if curve == "morton":
        lat_i, lon_i = _fixed_point(
            lat,
            lon,
            precision=PRECISION_M,
            lat_shift=LAT_SHIFT_M,
            lon_shift=LON_SHIFT_M,
            round_n=ROUND_M,
        )
        tid = encode_morton(lat_i, lon_i)
        return CentroidTokenId(curve="morton", token_id=int(tid), centroid_lonlat=(lon, lat), centroid_latlon_int=(lat_i, lon_i))

    if curve == "hilbert":
        lat_i, lon_i = _fixed_point(
            lat,
            lon,
            precision=PRECISION_H,
            lat_shift=LAT_SHIFT_H,
            lon_shift=LON_SHIFT_H,
            round_n=ROUND_H,
        )
        tid = encode_hilbert(lat_i, lon_i)
        return CentroidTokenId(curve="hilbert", token_id=int(tid), centroid_lonlat=(lon, lat), centroid_latlon_int=(lat_i, lon_i))

    raise ValueError(f"Unknown curve type: {curve}")
