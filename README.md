# token_geometry

A small, stand-alone Python utility for turning Earth-surface polygon geometries into:

1) a deterministic `tokenId` derived from the **centroid** of the geometry, and  
2) a compact, byte-packed representation of the polygon geometry suitable for on-chain storage.

The goal is a simple building block for “tokenizing” spatial claims: an on-chain compressed polygon can represent an area that contains energy infrastructure assets, real estate, natural resources, or other property that can be verified from aerial imagery. The centroid-derived `tokenId` provides a stable, indexable identifier for uniqueness and discovery, while the compressed polygon bytes provide immutability and auditability.

## What’s inside

- `MortonCodes.py` — Z-order / Morton encoding, delta encoding, and a compact sign+magnitude byte packer.
- `HilbertCodes.py` — Hilbert encoding with the same delta and packing conventions, for improved locality over Morton.
- `scripts/` — runnable examples for PostGIS and WKT inputs.
- `scripts/load_uspvdb.py` — postgres database loader for USGS solar array database.
- `src/HilbertCodes.sol` — port to solidity of Hilbert encoding.  NB the unchecked decorator in _rot to cycle overflows.
- `src/MortonCodes.sol` — port to solidity of Morton Z-codes.
- `src/TokenGeometryTestHarness.sol` — Remix ready test suite.


## Background (deep links)

- [Z-order / Morton codes (bit interleaving)](https://en.wikipedia.org/wiki/Z-order_curve)  
- [Hilbert curves and spatial locality (PostGIS discussion)](https://www.crunchydata.com/blog/waiting-for-postgis-3-hilbert-geometry-sorting)  
- [Converting Hilbert index ↔ coordinates (practical discussion referencing Skilling-style methods)](https://www.grant-trebbin.com/2017/03/calculating-hilbert-curve-coordinates.html)  

## Notes on on-chain usage

- Encodings are designed for `uint256`-friendly workflows: indices are unsigned, and delta signs are preserved in the packed byte stream.
- Precision is configurable. Higher precision reduces collisions but increases payload sizes.
- This repo intentionally avoids any blockchain-specific dependencies; it focuses on deterministic geometry encoding.

## Running

pip install -r requirements.txt

Requires a postgres database (`energy`), schema (`solar`) and table (`uspvdb`) created by `scripts/load_uspvdb.py`.  

.env supported:  
- POSTGRES_USERNAME  
- POSTGRES_PASSWORD  
- POSTGRES_IPADDRESS  
- POSTGRES_PORT  
- POSTGRES_DBNAME  
- POSTGRES_SCHEMA  

PYTHONPATH=. python3 scripts/benchmark.py \
  --table solar_arrays \
  --geom-col geom \
  --id-col id \
  --limit 2000 \
  --transform-to-srid 4326 \
  --csv-out benchmark.csv

and for individual id_values use (see python notebook):  

PYTHONPATH=. python3 scripts/walkthru.py \   
    --table uspvdb  \  
    --geom-col geometry   
    --id-col eia_id   
    --id-value 58271   
    --curve both  

## Future work

- 3D encodings (e.g., 3D Hilbert / Morton) for buildings and vertical parcels:
  condominiums, underground/elevated infrastructure, and emergency-response assets.
- Additional geometry types beyond polygons:
  LineStrings (pipelines, roads), points (equipment), and volumetric/tank footprints.
- Solidity ports:
  EVM-friendly decoders/encoders and on-chain verification utilities compatible with `uint256`
  and calldata-efficient `bytes` payload parsing.
