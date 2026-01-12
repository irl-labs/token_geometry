from __future__ import annotations

import argparse
from typing import Any, List, Tuple

from sqlalchemy import text
from shapely import wkb
from shapely.geometry import Polygon, MultiPolygon

from token_geometry.db import create_pg_engine, load_pg_env
from token_geometry.token_id import token_id_from_geometry_centroid

from token_geometry import MortonCodes as M
from token_geometry import HilbertCodes as H


def _iter_polygons(geom) -> List[Polygon]:
    if isinstance(geom, Polygon):
        return [geom]
    if isinstance(geom, MultiPolygon):
        return list(geom.geoms)
    raise TypeError(f"Expected Polygon/MultiPolygon, got {geom.geom_type}")


def _to_bytes(val) -> bytes:
    if isinstance(val, memoryview):
        return val.tobytes()
    if isinstance(val, (bytes, bytearray)):
        return bytes(val)
    return bytes(val)


def _scaled_int_latlon(
    lat: float,
    lon: float,
    *,
    precision: float,
    lat_shift: int,
    lon_shift: int,
    round_n: int,
) -> Tuple[int, int]:
    lat_i = int(round(precision * (lat + lat_shift), round_n))
    lon_i = int(round(precision * (lon + lon_shift), round_n))
    return lat_i, lon_i


def _encode_polygon_exterior(
    poly: Polygon,
    *,
    curve: str,
) -> Tuple[List[int], List[int], bytes]:
    """
    Returns:
      codes (absolute),
      deltas,
      packed_deltas_bytes
    """
    coords = list(poly.exterior.coords)  # includes closure point

    if curve == "morton":
        latlon_ints = [
            _scaled_int_latlon(
                float(lat),
                float(lon),
                precision=M.PRECISION,
                lat_shift=M.LAT_SHIFT,
                lon_shift=M.LON_SHIFT,
                round_n=M.ROUND,
            )
            for lon, lat in coords
        ]
        codes = [M.encode_morton(lat_i, lon_i) for (lat_i, lon_i) in latlon_ints]
        deltas = M.delta_encode(codes)
        packed = M.pack_deltas(deltas)
        return codes, deltas, packed

    if curve == "hilbert":
        latlon_ints = [
            _scaled_int_latlon(
                float(lat),
                float(lon),
                precision=H.PRECISION,
                lat_shift=H.LAT_SHIFT,
                lon_shift=H.LON_SHIFT,
                round_n=H.ROUND,
            )
            for lon, lat in coords
        ]
        codes = [H.encode_hilbert(lat_i, lon_i) for (lat_i, lon_i) in latlon_ints]
        deltas = H.delta_encode(codes)
        packed = H.pack_deltas(deltas)
        return codes, deltas, packed

    raise ValueError("curve must be 'morton' or 'hilbert'")


def _decode_first_points(
    *,
    curve: str,
    codes: List[int],
    n: int = 8,
) -> List[Tuple[float, float]]:
    """
    Decode first n points back to lon/lat floats for sanity printing.
    """
    if curve == "morton":
        latlon_ints = [M.decode_morton(c) for c in codes[:n]]  # (lat_int, lon_int)
        return [
            (
                round(lon_i / M.PRECISION - M.LON_SHIFT, M.ROUND),
                round(lat_i / M.PRECISION - M.LAT_SHIFT, M.ROUND),
            )
            for (lat_i, lon_i) in latlon_ints
        ]

    if curve == "hilbert":
        latlon_ints = [H.decode_hilbert(c) for c in codes[:n]]  # (lat_int, lon_int)
        return [
            (
                round(lon_i / H.PRECISION - H.LON_SHIFT, H.ROUND),
                round(lat_i / H.PRECISION - H.LAT_SHIFT, H.ROUND),
            )
            for (lat_i, lon_i) in latlon_ints
        ]

    raise ValueError("curve must be 'morton' or 'hilbert'")


def fetch_one_geometry(
    *,
    schema: str,
    table: str,
    geom_col: str,
    id_col: str,
    id_value: Any,
    transform_to_srid: int | None,
) -> dict:
    engine = create_pg_engine()
    full_table = f"{schema}.{table}"

    geom_expr = geom_col
    if transform_to_srid is not None:
        geom_expr = f"ST_Transform({geom_col}, {transform_to_srid})"

    sql = text(f"""
        SELECT
            {id_col} AS id_value,
            ST_AsEWKB({geom_expr}) AS geom_wkb,
            ST_GeometryType({geom_expr}) AS geom_type,
            ST_SRID({geom_expr}) AS srid,
            ST_AsText({geom_expr}) AS wkt
        FROM {full_table}
        WHERE {id_col} = :idv
        LIMIT 1
    """)

    with engine.connect() as conn:
        row = conn.execute(sql, {"idv": id_value}).mappings().first()

    if not row:
        raise SystemExit(f"No row found for {id_col}={id_value} in {full_table}")

    return dict(row)


def walkthrough_for_curve(curve: str, geom) -> None:
    """
    Print intermediate steps for a given curve.
    """
    print(f"\n\n==================== {curve.upper()} WALKTHROUGH ====================\n")

    # centroid token id
    tid = token_id_from_geometry_centroid(geom, curve).token_id
    print(f"{curve} centroid tokenId:", tid)

    polys = _iter_polygons(geom)
    print("Polygon count:", len(polys))

    all_deltas: List[List[int]] = []

    for pi, poly in enumerate(polys):
        coords = list(poly.exterior.coords)

        print(f"\n--- Polygon {pi} ---")
        print("Exterior point count:", len(coords))
        print("First 8 lon/lat coords:")
        for c in coords[:8]:
            print(" ", (round(float(c[0]), 7), round(float(c[1]), 7)))
        if len(coords) > 8:
            print("  ...")

        codes, deltas, packed = _encode_polygon_exterior(poly, curve=curve)

        print("\nFirst 12 indices:")
        for v in codes[:12]:
            print(" ", v)
        if len(codes) > 12:
            print("  ...")

        neg_ct = sum(1 for d in deltas[1:] if d < 0)
        max_abs = max((abs(d) for d in deltas[1:]), default=0)

        print("\nDelta stats (excluding first absolute):")
        print("  negative deltas:", neg_ct, "/", max(len(deltas) - 1, 1))
        print("  max |delta|     :", max_abs)

        print("\nFirst 12 deltas:")
        for d in deltas[:12]:
            print(" ", d)
        if len(deltas) > 12:
            print("  ...")

        print("\nPacked bytes length:", len(packed))
        print("Packed hex (first 80 bytes):", packed[:80].hex() + ("…" if len(packed) > 80 else ""))

        # roundtrip check
        unpacked = (M.unpack_deltas(packed) if curve == "morton" else H.unpack_deltas(packed))
        decoded = (M.delta_decode(unpacked) if curve == "morton" else H.delta_decode(unpacked))
        assert decoded == codes, f"{curve} round-trip mismatch in polygon {pi}"

        print("\nDecoded lon/lat from first 8 points:")
        for c in _decode_first_points(curve=curve, codes=decoded, n=8):
            print(" ", c)

        all_deltas.append(deltas)

    # multipolygon packing
    if curve == "morton":
        packed_multi = M.pack_multipolygon_deltas(all_deltas)
        unpacked_multi = M.unpack_multipolygon_deltas(packed_multi)
    else:
        packed_multi = H.pack_multipolygon_deltas(all_deltas)
        unpacked_multi = H.unpack_multipolygon_deltas(packed_multi)

    print("\n=== Multipolygon packed payload ===")
    print("Total packed bytes:", len(packed_multi))
    print("Hex (first 120 bytes):", packed_multi[:120].hex() + ("…" if len(packed_multi) > 120 else ""))

    print("\nUnpacked polygon streams:", len(unpacked_multi))
    print("First polygon delta count:", len(unpacked_multi[0]) if unpacked_multi else 0)

    # optional reconstruct (hilbert helper exists; morton reconstruct depends on whether you’ve added it)
    if curve == "hilbert":
        mp2 = H.multipolygon_from_unpacked_hilbert_deltas(unpacked_multi)
        print("\nReconstructed MultiPolygon bounds:", mp2.bounds)
        print("Reconstructed WKT preview:", (mp2.wkt[:240] + "…") if len(mp2.wkt) > 240 else mp2.wkt)


def main() -> None:
    cfg = load_pg_env()

    ap = argparse.ArgumentParser(description="Walkthrough: print intermediate encoding steps for a single PostGIS geometry.")
    ap.add_argument("--table", required=True, help="Table name (without schema).")
    ap.add_argument("--schema", default=None, help="Schema (defaults to POSTGRES_SCHEMA env).")
    ap.add_argument("--geom-col", default="geom", help="Geometry column.")
    ap.add_argument("--id-col", default="id", help="ID column.")
    ap.add_argument("--id-value", required=True, help="ID value to fetch (string is OK).")
    ap.add_argument("--transform-to-srid", type=int, default=None, help="Optional ST_Transform SRID (e.g., 4326).")
    ap.add_argument("--curve", choices=["hilbert", "morton", "both"], default="hilbert", help="Which encoding walkthrough to print.")

    args = ap.parse_args()
    schema = args.schema or cfg["schema"]

    # Fetch row
    row = fetch_one_geometry(
        schema=schema,
        table=args.table,
        geom_col=args.geom_col,
        id_col=args.id_col,
        id_value=args.id_value,
        transform_to_srid=args.transform_to_srid,
    )

    geom_wkb = _to_bytes(row["geom_wkb"])
    geom = wkb.loads(geom_wkb)

    print("\n=== token_geometry walkthrough (PostGIS input) ===\n")
    print("schema.table:", f"{schema}.{args.table}")
    print("id filter   :", f"{args.id_col}={args.id_value}")
    print("geom_col    :", args.geom_col)
    print("geom_type   :", row["geom_type"])
    print("srid        :", row["srid"])
    print("WKT preview :", (row["wkt"][:240] + "…") if len(row["wkt"]) > 240 else row["wkt"])
    print("\n--- Shapely geometry ---")
    print("type  :", geom.geom_type)
    print("bounds:", geom.bounds)

    # Print parameters
    print("\n--- Encoding params ---")
    print("Morton:", f"PRECISION={M.PRECISION} LAT_SHIFT={M.LAT_SHIFT} LON_SHIFT={M.LON_SHIFT} ROUND={M.ROUND}")
    print("Hilbert:", f"PRECISION={H.PRECISION} LAT_SHIFT={H.LAT_SHIFT} LON_SHIFT={H.LON_SHIFT} ROUND={H.ROUND} BITS={H.HILBERT_BITS}")

    if args.curve in ("morton", "both"):
        walkthrough_for_curve("morton", geom)
    if args.curve in ("hilbert", "both"):
        walkthrough_for_curve("hilbert", geom)

    print("\nDone.\n")


if __name__ == "__main__":
    main()
