// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

/**
 * @title TokenGeometryTestHarness
 * @notice Minimal Remix-friendly harness for testing MortonCodes and HilbertCodes.
 *
 * @dev
 * This contract is intentionally small and “callable” from Remix.
 * It provides:
 * - encode/decode roundtrips for both curves
 * - delta+pack+unpack+deltaDecode roundtrip checks
 *
 * Inputs:
 * - latInt/lonInt must be unsigned uint32 lane coordinates (already shifted+scaled).
 */

import "./MortonCodes.sol";
import "./HilbertCodes.sol";

contract TokenGeometryTestHarness {
    // ------------------------------------------------------------
    // Morton baby steps
    // ------------------------------------------------------------

    function mortonEncode(uint32 latInt, uint32 lonInt) external pure returns (uint64 code) {
        return MortonCodes.encode(latInt, lonInt);
    }

    function mortonDecode(uint64 code) external pure returns (uint32 latInt, uint32 lonInt) {
        return MortonCodes.decode(code);
    }

    function mortonRoundtrip(uint32 latInt, uint32 lonInt) external pure returns (bool ok, uint64 code) {
        code = MortonCodes.encode(latInt, lonInt);
        (uint32 lat2, uint32 lon2) = MortonCodes.decode(code);
        ok = (lat2 == latInt && lon2 == lonInt);
    }

    function mortonDeltaPackRoundtrip(uint64[] calldata codes)
        external
        pure
        returns (bool ok, bytes memory packed, int256[] memory deltas, uint64[] memory decodedCodes)
    {
        uint64[] memory m = _copyU64(codes);

        deltas = MortonCodes.deltaEncode(m);
        packed = MortonCodes.packDeltas(deltas);

        int256[] memory unpacked = MortonCodes.unpackDeltas(packed);
        decodedCodes = MortonCodes.deltaDecode(unpacked);

        ok = _eqU64(decodedCodes, m);
    }

    // ------------------------------------------------------------
    // Hilbert baby steps
    // ------------------------------------------------------------

    function hilbertEncode(uint32 latInt, uint32 lonInt) external pure returns (uint64 code) {
        return HilbertCodes.encode(latInt, lonInt);
    }

    function hilbertDecode(uint64 code) external pure returns (uint32 latInt, uint32 lonInt) {
        return HilbertCodes.decode(code);
    }

    function hilbertRoundtrip(uint32 latInt, uint32 lonInt) external pure returns (bool ok, uint64 code) {
        code = HilbertCodes.encode(latInt, lonInt);
        (uint32 lat2, uint32 lon2) = HilbertCodes.decode(code);
        ok = (lat2 == latInt && lon2 == lonInt);
    }

    function hilbertDeltaPackRoundtrip(uint64[] calldata codes)
        external
        pure
        returns (bool ok, bytes memory packed, int256[] memory deltas, uint64[] memory decodedCodes)
    {
        uint64[] memory m = _copyU64(codes);

        deltas = HilbertCodes.deltaEncode(m);
        packed = HilbertCodes.packDeltas(deltas);

        int256[] memory unpacked = HilbertCodes.unpackDeltas(packed);
        decodedCodes = HilbertCodes.deltaDecode(unpacked);

        ok = _eqU64(decodedCodes, m);
    }

    // ------------------------------------------------------------
    // Helpers
    // ------------------------------------------------------------

    function _copyU64(uint64[] calldata arr) private pure returns (uint64[] memory out) {
        out = new uint64[](arr.length);
        for (uint256 i = 0; i < arr.length; i++) out[i] = arr[i];
    }

    function _eqU64(uint64[] memory a, uint64[] memory b) private pure returns (bool) {
        if (a.length != b.length) return false;
        for (uint256 i = 0; i < a.length; i++) {
            if (a[i] != b[i]) return false;
        }
        return true;
    }
}
