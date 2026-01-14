// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

/**
 * @title BBoxPacker
 * @notice Pack/unpack axis-aligned bounding boxes into a single storage slot.
 *
 * @dev
 * Stores four uint32 lanes:
 *   minLatInt, minLonInt, maxLatInt, maxLonInt
 * packed into uint128:
 *   [maxLon | maxLat | minLon | minLat] (each 32 bits)
 *
 * This matches the "shifted+scaled unsigned lane" approach used by token_geometry.
 */
library BBoxPacker {
    function pack(uint32 minLat, uint32 minLon, uint32 maxLat, uint32 maxLon) internal pure returns (uint128) {
        // sanity: mins <= maxs
        require(minLat <= maxLat, "BBox: minLat>maxLat");
        require(minLon <= maxLon, "BBox: minLon>maxLon");

        return uint128(uint256(minLat))
            | (uint128(uint256(minLon)) << 32)
            | (uint128(uint256(maxLat)) << 64)
            | (uint128(uint256(maxLon)) << 96);
    }

    function unpack(uint128 packed)
        internal
        pure
        returns (uint32 minLat, uint32 minLon, uint32 maxLat, uint32 maxLon)
    {
        minLat = uint32(uint128(packed));
        minLon = uint32(uint128(packed >> 32));
        maxLat = uint32(uint128(packed >> 64));
        maxLon = uint32(uint128(packed >> 96));
    }

    /**
     * @notice AABB overlap test in lane space.
     * @dev Equivalent to:
     *   minLat < otherMaxLat && otherMinLat < maxLat &&
     *   minLon < otherMaxLon && otherMinLon < maxLon
     */
    function overlaps(uint128 a, uint128 b) internal pure returns (bool) {
        (uint32 aMinLat, uint32 aMinLon, uint32 aMaxLat, uint32 aMaxLon) = unpack(a);
        (uint32 bMinLat, uint32 bMinLon, uint32 bMaxLat, uint32 bMaxLon) = unpack(b);

        return (aMinLat < bMaxLat) && (bMinLat < aMaxLat) && (aMinLon < bMaxLon) && (bMinLon < aMaxLon);
    }
}
