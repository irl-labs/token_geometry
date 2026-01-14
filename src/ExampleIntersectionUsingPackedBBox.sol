// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import "./BBoxPacker.sol";
import "./GeometryPayloadBBox.sol";

contract ExampleIntersectionUsingPackedBBox {
    using BBoxPacker for uint128;

    error IntersectingSolarArrayGeometry();

    // Example storage: one bbox per tokenId
    mapping(uint256 => uint128) internal s_bboxPacked;

    // Example token list / counter
    uint256[] internal s_tokenIds;
    uint256 internal s_tokenCount;

    /**
     * @notice Example “mint-time” intersection gate.
     *
     * @dev
     * Option A: pass bbox in and store it (cheapest)
     * Option B: compute bbox from payload and store it (more compute, less trust in caller)
     */
    function checkAndStoreBBoxFromPayload(
        uint256 tokenId,
        GeometryPayloadBBox.Curve curve,
        bytes memory geometryPayload
    ) public {
        uint128 newBBox = GeometryPayloadBBox.bboxFromPayload(curve, geometryPayload);

        // Compare against all existing tokens (O(N)).
        // Long-term: replace this with a spatial index / bins to avoid linear scan.
        for (uint256 i = 0; i < s_tokenCount; i++) {
            uint256 otherId = s_tokenIds[i];
            if (BBoxPacker.overlaps(newBBox, s_bboxPacked[otherId])) {
                revert IntersectingSolarArrayGeometry();
            }
        }

        // If passes, store bbox + record token
        s_bboxPacked[tokenId] = newBBox;
        s_tokenIds.push(tokenId);
        s_tokenCount += 1;
    }

    /**
     * @notice Cheapest version: caller provides bbox lanes; you pack+store.
     * @dev You can optionally verify against payload (debug mode) by comparing to bboxFromPayload.
     */
    function checkAndStoreBBoxProvided(
        uint256 tokenId,
        uint32 minLat,
        uint32 minLon,
        uint32 maxLat,
        uint32 maxLon
    ) public {
        uint128 newBBox = BBoxPacker.pack(minLat, minLon, maxLat, maxLon);

        for (uint256 i = 0; i < s_tokenCount; i++) {
            uint256 otherId = s_tokenIds[i];
            if (BBoxPacker.overlaps(newBBox, s_bboxPacked[otherId])) {
                revert IntersectingSolarArrayGeometry();
            }
        }

        s_bboxPacked[tokenId] = newBBox;
        s_tokenIds.push(tokenId);
        s_tokenCount += 1;
    }
}
