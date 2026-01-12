// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

/**
 * @title MortonCodes
 * @notice Morton / Z-order encoding utilities for uint32 lane coordinates.
 *
 * @dev
 * This library mirrors the Python `token_geometry/MortonCodes.py` conventions:
 * - Inputs are *already normalized* to unsigned integer lanes:
 *     latInt = round(PRECISION * (lat + LAT_SHIFT))
 *     lonInt = round(PRECISION * (lon + LON_SHIFT))
 * - The returned Morton code for 32-bit lanes fits in 64 bits.
 *
 * Packing format (Phase 1):
 * - Deltas are packed as: [header][magnitude bytes...]
 *   header = (sign ? 0x80 : 0x00) | byteLength
 *   byteLength in [1..127]
 *
 * MultiPolygon packing:
 * - Deltas for each polygon are concatenated, followed by a POLYGON_SEPARATOR byte.
 * - Separator is 0x00, which is unambiguous because byteLength is always >= 1.
 */
library MortonCodes {
    uint8 internal constant AXIS_BITS = 32;
    bytes1 internal constant POLYGON_SEPARATOR = 0x00;

    // ------------------------------------------------------------
    // Morton encode/decode
    // ------------------------------------------------------------

    function encode(uint32 latInt, uint32 lonInt) internal pure returns (uint64) {
        return uint64(_interleaveBits(uint256(latInt), uint256(lonInt)));
    }

    function decode(uint64 morton) internal pure returns (uint32 latInt, uint32 lonInt) {
        uint256 latBits = _extractBits(uint256(morton), 0);
        uint256 lonBits = _extractBits(uint256(morton), 1);
        return (uint32(latBits), uint32(lonBits));
    }

    function _interleaveBits(uint256 x, uint256 y) private pure returns (uint256 result) {
        for (uint8 i = 0; i < AXIS_BITS; i++) {
            result |= (x & (1 << i)) << i | (y & (1 << i)) << (i + 1);
        }
    }

    function _extractBits(uint256 code, uint8 offset) private pure returns (uint256 result) {
        for (uint8 i = 0; i < AXIS_BITS; i++) {
            result |= (code & (1 << (2 * i + offset))) >> (2 * i + offset - i);
        }
    }

    // ------------------------------------------------------------
    // Delta encode/decode (uint64 codes -> int256 deltas)
    // ------------------------------------------------------------

    function deltaEncode(uint64[] memory codes) internal pure returns (int256[] memory deltas) {
        deltas = new int256[](codes.length);
        deltas[0] = int256(uint256(codes[0]));
        for (uint256 i = 1; i < codes.length; i++) {
            deltas[i] = int256(uint256(codes[i])) - int256(uint256(codes[i - 1]));
        }
    }

    function deltaDecode(int256[] memory deltas) internal pure returns (uint64[] memory codes) {
        codes = new uint64[](deltas.length);
        codes[0] = uint64(uint256(deltas[0]));
        for (uint256 i = 1; i < deltas.length; i++) {
            int256 v = int256(uint256(codes[i - 1])) + deltas[i];
            codes[i] = uint64(uint256(v));
        }
    }

    // ------------------------------------------------------------
    // Packing (Phase 1): sign + byteLength + magnitude
    // ------------------------------------------------------------

    function packDeltas(int256[] memory deltas) internal pure returns (bytes memory out) {
        uint256 total = _packedLength(deltas);
        out = new bytes(total);

        uint256 idx = 0;
        for (uint256 i = 0; i < deltas.length; i++) {
            (uint8 header, uint256 absDelta, uint8 byteLen) = _deltaHeader(deltas[i]);
            out[idx++] = bytes1(header);
            for (uint8 j = 0; j < byteLen; j++) {
                out[idx + byteLen - j - 1] = bytes1(uint8(absDelta & 0xFF));
                absDelta >>= 8;
            }
            idx += byteLen;
        }
    }

    function unpackDeltas(bytes memory packed) internal pure returns (int256[] memory deltas) {
        deltas = new int256[](packed.length);
        uint256 count = 0;

        uint256 idx = 0;
        while (idx < packed.length) {
            uint8 header = uint8(packed[idx++]);
            require(header != uint8(POLYGON_SEPARATOR), "MortonCodes: unexpected separator");

            bool neg = (header & 0x80) != 0;
            uint8 byteLen = header & 0x7F;
            require(byteLen >= 1, "MortonCodes: invalid byteLen");

            uint256 absDelta = 0;
            for (uint8 j = 0; j < byteLen; j++) {
                absDelta = (absDelta << 8) | uint8(packed[idx + j]);
            }
            idx += byteLen;

            deltas[count++] = neg ? -int256(absDelta) : int256(absDelta);
        }

        assembly {
            mstore(deltas, count)
        }
    }

    function packMultipolygonDeltas(int256[][] memory polys) internal pure returns (bytes memory out) {
        uint256 total = 0;
        for (uint256 p = 0; p < polys.length; p++) total += _packedLength(polys[p]) + 1;

        out = new bytes(total);
        uint256 idx = 0;

        for (uint256 p = 0; p < polys.length; p++) {
            int256[] memory deltas = polys[p];
            for (uint256 i = 0; i < deltas.length; i++) {
                (uint8 header, uint256 absDelta, uint8 byteLen) = _deltaHeader(deltas[i]);
                out[idx++] = bytes1(header);
                for (uint8 j = 0; j < byteLen; j++) {
                    out[idx + byteLen - j - 1] = bytes1(uint8(absDelta & 0xFF));
                    absDelta >>= 8;
                }
                idx += byteLen;
            }
            out[idx++] = POLYGON_SEPARATOR;
        }
    }

    function unpackMultipolygonDeltas(bytes memory packed) internal pure returns (int256[][] memory polys) {
        uint256 polyCount = 0;
        for (uint256 i = 0; i < packed.length; i++) if (packed[i] == POLYGON_SEPARATOR) polyCount++;

        polys = new int256[][](polyCount);

        uint256 idx = 0;
        uint256 p = 0;

        while (idx < packed.length) {
            int256[] memory tmp = new int256[](packed.length);
            uint256 count = 0;

            while (idx < packed.length) {
                uint8 header = uint8(packed[idx++]);
                if (header == uint8(POLYGON_SEPARATOR)) break;

                bool neg = (header & 0x80) != 0;
                uint8 byteLen = header & 0x7F;
                require(byteLen >= 1, "MortonCodes: invalid byteLen");

                uint256 absDelta = 0;
                for (uint8 j = 0; j < byteLen; j++) {
                    absDelta = (absDelta << 8) | uint8(packed[idx + j]);
                }
                idx += byteLen;

                tmp[count++] = neg ? -int256(absDelta) : int256(absDelta);
            }

            int256[] memory poly = new int256[](count);
            for (uint256 k = 0; k < count; k++) poly[k] = tmp[k];
            polys[p++] = poly;
        }
    }

    // ------------------------------------------------------------
    // Internals
    // ------------------------------------------------------------

    function _deltaHeader(int256 delta) private pure returns (uint8 header, uint256 absDelta, uint8 byteLen) {
        bool neg = delta < 0;
        absDelta = neg ? uint256(-delta) : uint256(delta);

        byteLen = absDelta == 0 ? 1 : uint8((_bitLength(absDelta) + 7) / 8);
        require(byteLen <= 127, "MortonCodes: delta too large");

        header = byteLen | (neg ? 0x80 : 0x00);
    }

    function _packedLength(int256[] memory deltas) private pure returns (uint256 total) {
        for (uint256 i = 0; i < deltas.length; i++) {
            uint256 absDelta = deltas[i] < 0 ? uint256(-deltas[i]) : uint256(deltas[i]);
            uint256 byteLen = absDelta == 0 ? 1 : (_bitLength(absDelta) + 7) / 8;
            total += 1 + byteLen;
        }
    }

    function _bitLength(uint256 v) private pure returns (uint256 len) {
        while (v != 0) {
            v >>= 1;
            len++;
        }
    }
}
