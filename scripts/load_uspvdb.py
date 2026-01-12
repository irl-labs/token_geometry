from __future__ import annotations

import argparse
import os
import shutil
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Tuple

import geopandas as gpd
import requests
from sqlalchemy import text

from token_geometry.db import create_pg_engine, load_pg_env

USPVDB_GEOJSON_ZIP = "https://energy.usgs.gov/uspvdb/assets/data/uspvdbGeoJSON.zip"
USPVDB_SHP_ZIP = "https://energy.usgs.gov/uspvdb/assets/data/uspvdbSHP.zip"


@dataclass(frozen=True)
class SourceSpec:
    kind: str  # "geojson" | "shp"
    url: str


def _download(url: str, dst_path: Path, *, timeout: int = 120) -> Path:
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    if dst_path.exists() and dst_path.stat().st_size > 0:
        return dst_path  # simple local cache

    with requests.get(url, stream=True, timeout=timeout) as r:
        r.raise_for_status()
        tmp = dst_path.with_suffix(dst_path.suffix + ".part")
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(chunk_size=1024 * 1024):
                if chunk:
                    f.write(chunk)
        tmp.replace(dst_path)

    return dst_path


def _extract_zip(zip_path: Path, dst_dir: Path) -> None:
    dst_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as zf:
        zf.extractall(dst_dir)


def _find_single_layer_path(extracted_dir: Path, kind: str) -> Path:
    """
    For GeoJSON: return the first *.geojson or *.json
    For Shapefile: return the first *.shp
    """
    if kind == "geojson":
        candidates = list(extracted_dir.rglob("*.geojson")) + list(extracted_dir.rglob("*.json"))
        if not candidates:
            raise FileNotFoundError("No .geojson/.json found in extracted zip.")
        # prefer .geojson if present
        candidates.sort(key=lambda p: (p.suffix.lower() != ".geojson", len(str(p))))
        return candidates[0]

    if kind == "shp":
        candidates = list(extracted_dir.rglob("*.shp"))
        if not candidates:
            raise FileNotFoundError("No .shp found in extracted zip.")
        candidates.sort(key=lambda p: len(str(p)))
        return candidates[0]

    raise ValueError(f"Unknown kind: {kind}")


def _ensure_schema(engine, schema: str) -> None:
    with engine.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{schema}"'))


def _ensure_geom(gdf: gpd.GeoDataFrame, geom_col: str) -> gpd.GeoDataFrame:
    if geom_col not in gdf.columns:
        # geopandas default is "geometry"
        if "geometry" in gdf.columns:
            gdf = gdf.rename(columns={"geometry": geom_col}).set_geometry(geom_col)
        else:
            raise ValueError(f"Geometry column not found (expected '{geom_col}' or 'geometry').")
    else:
        gdf = gdf.set_geometry(geom_col)
    return gdf


def _ensure_crs(gdf: gpd.GeoDataFrame, target_srid: int) -> gpd.GeoDataFrame:
    """
    Ensure CRS exists and matches target_srid.
    - If CRS missing, set to EPSG:target_srid.
    - If CRS present and differs, reproject to target_srid.
    """
    if gdf.crs is None:
        gdf = gdf.set_crs(epsg=target_srid)
        return gdf

    try:
        # geopandas CRS comparison can be finicky; normalize to EPSG if possible
        epsg = gdf.crs.to_epsg()
    except Exception:
        epsg = None

    if epsg is None:
        # If CRS can't be reduced to EPSG, still try to project using target
        gdf = gdf.to_crs(epsg=target_srid)
        return gdf

    if epsg != target_srid:
        gdf = gdf.to_crs(epsg=target_srid)
    return gdf


def _create_gist_index(engine, schema: str, table: str, geom_col: str) -> None:
    idx_name = f"{table}_{geom_col}_gist_idx"
    with engine.begin() as conn:
        conn.execute(
            text(f'CREATE INDEX IF NOT EXISTS "{idx_name}" ON "{schema}"."{table}" USING GIST ("{geom_col}")')
        )


def _analyze(engine, schema: str, table: str) -> None:
    with engine.begin() as conn:
        conn.execute(text(f'ANALYZE "{schema}"."{table}"'))


def load_uspvdb_to_postgis(
    *,
    schema: str,
    table: str,
    geom_col: str,
    if_exists: str,  # "replace" | "append" | "fail"
    source: SourceSpec,
    target_srid: int,
    cache_dir: Path,
) -> None:
    engine = create_pg_engine()
    _ensure_schema(engine, schema)

    cache_dir.mkdir(parents=True, exist_ok=True)
    zip_name = Path(source.url).name
    zip_path = cache_dir / zip_name

    print(f"Downloading: {source.url}")
    _download(source.url, zip_path)

    with tempfile.TemporaryDirectory(prefix="uspvdb_") as tmp:
        tmp_dir = Path(tmp)
        print(f"Extracting zip: {zip_path} -> {tmp_dir}")
        _extract_zip(zip_path, tmp_dir)

        layer_path = _find_single_layer_path(tmp_dir, source.kind)
        print(f"Reading layer: {layer_path}")

        gdf = gpd.read_file(layer_path)
        gdf = _ensure_geom(gdf, geom_col)
        gdf = _ensure_crs(gdf, target_srid)

        # A small cleanliness step: drop fully-null geometry rows
        gdf = gdf[~gdf[geom_col].isna()].copy()

        print(f"Rows: {len(gdf):,}")
        print(f"Columns: {len(gdf.columns)}")
        print(f"CRS: {gdf.crs}")

        print(f"Loading to PostGIS: {schema}.{table} (if_exists={if_exists})")
        gdf.to_postgis(
            name=table,
            con=engine,
            schema=schema,
            if_exists=if_exists,
            index=False,
        )

    print("Creating GiST index...")
    _create_gist_index(engine, schema, table, geom_col)

    print("Analyzing table...")
    _analyze(engine, schema, table)

    print("Done.")


def main() -> None:
    cfg = load_pg_env()

    ap = argparse.ArgumentParser(description="Create/refresh PostGIS table from USPVDB downloads.")
    ap.add_argument("--schema", default=cfg["schema"], help="Destination schema.")
    ap.add_argument("--table", default="uspvdb", help="Destination table name (no schema).")
    ap.add_argument("--geom-col", default="geometry", help="Destination geometry column name.")
    ap.add_argument(
        "--source",
        choices=["geojson", "shp"],
        default="geojson",
        help="USPVDB source format to download.",
    )
    ap.add_argument(
        "--if-exists",
        choices=["replace", "append", "fail"],
        default="replace",
        help="Behavior if destination table exists.",
    )
    ap.add_argument(
        "--target-srid",
        type=int,
        default=4326,
        help="SRID to store in PostGIS (default 4326).",
    )
    ap.add_argument(
        "--cache-dir",
        default="./cache/uspvdb",
        help="Local cache for downloaded zips.",
    )

    args = ap.parse_args()

    source = SourceSpec(
        kind=args.source,
        url=USPVDB_GEOJSON_ZIP if args.source == "geojson" else USPVDB_SHP_ZIP,
    )

    load_uspvdb_to_postgis(
        schema=args.schema,
        table=args.table,
        geom_col=args.geom_col,
        if_exists=args.if_exists,
        source=source,
        target_srid=args.target_srid,
        cache_dir=Path(args.cache_dir),
    )


if __name__ == "__main__":
    main()
