from __future__ import annotations

import argparse
import csv
import math
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Tuple

from tqdm import tqdm
from shapely import wkb
from shapely.geometry import Polygon, MultiPolygon

from sqlalchemy import text
from sqlalchemy.engine import Engine

from token_geometry.db import create_pg_engine, load_pg_env
from token_geometry.token_id import token_id_from_geometry_centroid

from token_geometry.MortonCodes import (
    PRECISION as PRECISION_M,
    LAT_SHIFT as LAT_SHIFT_M,
    LON_SHIFT as LON_SHIFT_M,
    ROUND as ROUND_M,
    encode_morton,
    delta_encode as delta_encode_m,
    pack_multipolygon_deltas as pack_multipolygon_deltas_m,
)
from token_geometry.HilbertCodes import (
    PRECISION as PRECISION_H,
    LAT_SHIFT as LAT_SHIFT_H,
    LON_SHIFT as LON_SHIFT_H,
    ROUND as ROUND_H,
    encode_hilbert,
    delta_encode as delta_encode_h,
    pack_multipolygon_deltas as pack_multipolygon_deltas_h,
)


def _scaled_int_latlon(lat: float, lon: float, *, precision: float, lat_shift: int, lon_shift: int, round_n: int) -> Tuple[int, int]:
    lat_i = int(round(precision * (lat + lat_shift), round_n))
    lon_i = int(round(precision * (lon + lon_shift), round_n))
    return lat_i, lon_i


def _iter_polygons(geom) -> List[Polygon]:
    if isinstance(geom, Polygon):
        return [geom]
    if isinstance(geom, MultiPolygon):
        return list(geom.geoms)
    raise TypeError(f"Expected Polygon/MultiPolygon, got {geom.geom_type}")


def _encode_exterior_deltas_morton(geom) -> List[List[int]]:
    """
    Return multipolygon_deltas: List[polygon_deltas]
    One polygon delta stream per polygon exterior ring (closed as given).
    """
    polys = _iter_polygons(geom)
    out: List[List[int]] = []
    for poly in polys:
        coords = list(poly.exterior.coords)  # includes closure
        codes = []
        for lon, lat in coords:
            lat_i, lon_i = _scaled_int_latlon(
                float(lat),
                float(lon),
                precision=PRECISION_M,
                lat_shift=LAT_SHIFT_M,
                lon_shift=LON_SHIFT_M,
                round_n=ROUND_M,
            )
            codes.append(encode_morton(lat_i, lon_i))
        out.append(delta_encode_m(codes))
    return out


def _encode_exterior_deltas_hilbert(geom) -> List[List[int]]:
    polys = _iter_polygons(geom)
    out: List[List[int]] = []
    for poly in polys:
        coords = list(poly.exterior.coords)
        codes = []
        for lon, lat in coords:
            lat_i, lon_i = _scaled_int_latlon(
                float(lat),
                float(lon),
                precision=PRECISION_H,
                lat_shift=LAT_SHIFT_H,
                lon_shift=LON_SHIFT_H,
                round_n=ROUND_H,
            )
            codes.append(encode_hilbert(lat_i, lon_i))
        out.append(delta_encode_h(codes))
    return out


def _percentile(sorted_vals: List[int], p: float) -> int:
    if not sorted_vals:
        return 0
    if p <= 0:
        return sorted_vals[0]
    if p >= 100:
        return sorted_vals[-1]
    k = (len(sorted_vals) - 1) * (p / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return sorted_vals[int(k)]
    d0 = sorted_vals[f] * (c - k)
    d1 = sorted_vals[c] * (k - f)
    return int(round(d0 + d1))


@dataclass
class RowResult:
    id_value: Any
    geom_type: str
    srid: int
    morton_token_id: int
    hilbert_token_id: int
    morton_bytes: int
    hilbert_bytes: int
    polygons: int
    points_total: int


def fetch_geometries(
    engine: Engine,
    *,
    schema: str,
    table: str,
    id_col: str,
    geom_col: str,
    limit: int,
    where: Optional[str],
    transform_to_srid: Optional[int],
) -> Iterable[Dict[str, Any]]:
    """
    Yields dict rows:
      id_value, geom_wkb, geom_type, srid
    """
    full_table = f"{schema}.{table}"

    geom_expr = geom_col
    if transform_to_srid is not None:
        geom_expr = f"ST_Transform({geom_col}, {transform_to_srid})"

    where_sql = f"WHERE {where}" if where else ""
    sql = text(f"""
        SELECT
            {id_col} AS id_value,
            ST_AsEWKB({geom_expr}) AS geom_wkb,
            ST_GeometryType({geom_expr}) AS geom_type,
            ST_SRID({geom_expr}) AS srid
        FROM {full_table}
        {where_sql}
        LIMIT :lim
    """)

    with engine.connect() as conn:
        rows = conn.execute(sql, {"lim": limit}).mappings()
        for r in rows:
            yield dict(r)


def main() -> None:
    ap = argparse.ArgumentParser(description="Benchmark Morton vs Hilbert packed multipolygon delta sizes.")
    ap.add_argument("--table", required=True, help="Table name (without schema).")
    ap.add_argument("--schema", default=None, help="Schema (defaults to POSTGRES_SCHEMA env).")
    ap.add_argument("--id-col", default="id", help="Primary key / identifier column.")
    ap.add_argument("--geom-col", default="geom", help="Geometry column.")
    ap.add_argument("--limit", type=int, default=1000, help="Number of rows to sample.")
    ap.add_argument("--where", default=None, help="Optional SQL WHERE clause (without 'WHERE').")
    ap.add_argument("--transform-to-srid", type=int, default=None, help="If set, ST_Transform geometry to this SRID before encoding (e.g., 4326).")
    ap.add_argument("--csv-out", default=None, help="Optional path to write per-row results CSV.")

    args = ap.parse_args()

    cfg = load_pg_env()
    schema = args.schema or cfg["schema"]

    engine = create_pg_engine()

    results: List[RowResult] = []
    morton_sizes: List[int] = []
    hilbert_sizes: List[int] = []

    rows = list(fetch_geometries(
        engine,
        schema=schema,
        table=args.table,
        id_col=args.id_col,
        geom_col=args.geom_col,
        limit=args.limit,
        where=args.where,
        transform_to_srid=args.transform_to_srid,
    ))

    for r in tqdm(rows, desc="Benchmarking"):
        wkb_val = r["geom_wkb"]
        if isinstance(wkb_val, memoryview):
            wkb_bytes = wkb_val.tobytes()
        else:
            wkb_bytes = bytes(wkb_val)

        geom = wkb.loads(wkb_bytes)

        # tokenIds from centroid
        tid_m = token_id_from_geometry_centroid(geom, "morton").token_id
        tid_h = token_id_from_geometry_centroid(geom, "hilbert").token_id

        # payload sizes
        md = _encode_exterior_deltas_morton(geom)
        hd = _encode_exterior_deltas_hilbert(geom)

        morton_payload = pack_multipolygon_deltas_m(md)
        hilbert_payload = pack_multipolygon_deltas_h(hd)

        morton_b = len(morton_payload)
        hilbert_b = len(hilbert_payload)

        polys = _iter_polygons(geom)
        points_total = sum(len(list(p.exterior.coords)) for p in polys)

        results.append(RowResult(
            id_value=r["id_value"],
            geom_type=r["geom_type"],
            srid=int(r["srid"]),
            morton_token_id=int(tid_m),
            hilbert_token_id=int(tid_h),
            morton_bytes=morton_b,
            hilbert_bytes=hilbert_b,
            polygons=len(polys),
            points_total=points_total,
        ))
        morton_sizes.append(morton_b)
        hilbert_sizes.append(hilbert_b)

    morton_sizes_sorted = sorted(morton_sizes)
    hilbert_sizes_sorted = sorted(hilbert_sizes)

    def summarize(name: str, vals_sorted: List[int]) -> None:
        if not vals_sorted:
            print(f"{name}: no data")
            return
        n = len(vals_sorted)
        mean = sum(vals_sorted) / n
        med = _percentile(vals_sorted, 50)
        p95 = _percentile(vals_sorted, 95)
        mx = vals_sorted[-1]
        mn = vals_sorted[0]
        print(f"\n{name} bytes")
        print(f"  count : {n}")
        print(f"  min   : {mn}")
        print(f"  mean  : {mean:.2f}")
        print(f"  median: {med}")
        print(f"  p95   : {p95}")
        print(f"  max   : {mx}")

    print("\n=== Summary ===")
    summarize("Morton", morton_sizes_sorted)
    summarize("Hilbert", hilbert_sizes_sorted)

    if morton_sizes_sorted and hilbert_sizes_sorted:
        diffs = [h - m for (m, h) in zip(morton_sizes, hilbert_sizes)]
        better = sum(1 for d in diffs if d < 0)
        worse = sum(1 for d in diffs if d > 0)
        same = sum(1 for d in diffs if d == 0)
        avg_delta = sum(diffs) / len(diffs)

        print("\nHilbert vs Morton (bytes)")
        print(f"  Hilbert smaller : {better}")
        print(f"  Hilbert larger  : {worse}")
        print(f"  Same size       : {same}")
        print(f"  Avg (H-M)       : {avg_delta:.2f} bytes")

    if args.csv_out:
        with open(args.csv_out, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow([
                "id_value",
                "geom_type",
                "srid",
                "morton_token_id",
                "hilbert_token_id",
                "morton_bytes",
                "hilbert_bytes",
                "polygons",
                "points_total",
            ])
            for rr in results:
                w.writerow([
                    rr.id_value,
                    rr.geom_type,
                    rr.srid,
                    rr.morton_token_id,
                    rr.hilbert_token_id,
                    rr.morton_bytes,
                    rr.hilbert_bytes,
                    rr.polygons,
                    rr.points_total,
                ])
        print(f"\nWrote CSV: {args.csv_out}")


if __name__ == "__main__":
    main()
