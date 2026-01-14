// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

/**
 * @title GeometryPayloadBBox
 * @notice Compute a multipolygon bounding box from a packed delta payload (Phase 1 format).
 *
 * @dev
 * - Payload format: repeated (header + magnitude bytes) items, polygons separated by 0x00.
 * - Delta stream semantics match token_geometry:
 *     deltas[0] is absolute first code
 *     deltas[i] = codes[i] - codes[i-1]
 * - We stream-parse and stream-delta-decode; no arrays are allocated.
 *
 * Works for either MortonCodes or HilbertCodes libraries (decode to uint32 lanes).
 */
import "./MortonCodes.sol";
import "./HilbertCodes.sol";
import "./BBoxPacker.sol";

library GeometryPayloadBBox {
    using BBoxPacker for uint128;

    bytes1 internal constant POLYGON_SEPARATOR = 0x00;

    enum Curve {
        Morton,
        Hilbert
    }

    /**
     * @notice Compute packed bbox from a payload for the chosen curve.
     * @param curve 0=Morton, 1=Hilbert
     * @param payload Packed multipolygon deltas (Phase 1)
     * @return packedBBox uint128 packed bbox
     */
    function bboxFromPayload(Curve curve, bytes memory payload) internal pure returns (uint128 packedBBox) {
        require(payload.length > 0, "BBox: empty payload");

        // init mins/maxs with sentinel
        uint32 minLat = type(uint32).max;
        uint32 minLon = type(uint32).max;
        uint32 maxLat = 0;
        uint32 maxLon = 0;

        int256 running = 0;
        bool seenPoint = false;

        uint256 i = 0;
        while (i < payload.length) {
            uint8 header = uint8(payload[i]);

            // polygon separator
            if (header == uint8(POLYGON_SEPARATOR)) {
                i += 1;
                continue;
            }

            i += 1;

            bool neg = (header & 0x80) != 0;
            uint8 byteLen = header & 0x7F;
            require(byteLen >= 1, "BBox: invalid byteLen");
            require(i + byteLen <= payload.length, "BBox: truncated delta");

            uint256 absDelta = 0;
            for (uint8 j = 0; j < byteLen; j++) {
                absDelta = (absDelta << 8) | uint8(payload[i + j]);
            }
            i += byteLen;

            int256 delta = neg ? -int256(absDelta) : int256(absDelta);

            // stream delta-decode
            // deltas[0] is absolute; adding it to running==0 works
            running += delta;

            // codes should be unsigned and fit uint64
            require(running >= 0, "BBox: negative code");
            require(uint256(running) <= type(uint64).max, "BBox: code>uint64");

            uint64 code = uint64(uint256(running));

            (uint32 latInt, uint32 lonInt) = _decode(curve, code);

            // update bbox
            if (latInt < minLat) minLat = latInt;
            if (lonInt < minLon) minLon = lonInt;
            if (latInt > maxLat) maxLat = latInt;
            if (lonInt > maxLon) maxLon = lonInt;

            seenPoint = true;
        }

        require(seenPoint, "BBox: no points parsed");

        packedBBox = BBoxPacker.pack(minLat, minLon, maxLat, maxLon);
    }

    function _decode(Curve curve, uint64 code) private pure returns (uint32 latInt, uint32 lonInt) {
        if (curve == Curve.Morton) {
            return MortonCodes.decode(code);
        } else {
            return HilbertCodes.decode(code);
        }
    }
}
