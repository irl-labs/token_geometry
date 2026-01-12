// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

/**
 * @title HilbertCodes
 * @notice Hilbert curve (space-filling curve) encoding utilities for uint32 lane coordinates.
 *
 * @dev
 * This library is designed to mirror the Python `token_geometry/HilbertCodes.py` conventions:
 * - Inputs are *already normalized* to unsigned integer lanes:
 *     latInt = round(PRECISION * (lat + LAT_SHIFT))
 *     lonInt = round(PRECISION * (lon + LON_SHIFT))
 * - We map x = lonInt, y = latInt onto a 2^BITS × 2^BITS grid.
 * - The Hilbert index for BITS=32 fits in 64 bits.
 *
 * Packing format (Phase 1):
 * - Deltas are packed as: [header][magnitude bytes...]
 *   header = (sign ? 0x80 : 0x00) | byteLength
 *   byteLength in [1..127]
 *
 * MultiPolygon packing:
 * - Deltas for each polygon are concatenated, followed by a POLYGON_SEPARATOR byte.
 * - Separator is 0x00, which is unambiguous because byteLength is always >= 1.
 *
 * Solidity 0.8+ note:
 * - Classic Hilbert implementations rely on unsigned wrap-around arithmetic during rotation.
 * - Solidity 0.8 reverts on underflow/overflow; we use `unchecked` inside `_rot()`
 *   to preserve the reference algorithm’s behavior.
 */
library HilbertCodes {
    uint8 internal constant BITS = 32;
    bytes1 internal constant POLYGON_SEPARATOR = 0x00;

    // ------------------------------------------------------------
    // Hilbert encode/decode
    // ------------------------------------------------------------

    /**
     * @notice Encode (latInt, lonInt) into a Hilbert index.
     * @dev x = lonInt, y = latInt
     */
    function encode(uint32 latInt, uint32 lonInt) internal pure returns (uint64) {
        return uint64(_xy2d(uint256(lonInt), uint256(latInt)));
    }

    /**
     * @notice Decode Hilbert index back into (latInt, lonInt).
     */
    function decode(uint64 h) internal pure returns (uint32 latInt, uint32 lonInt) {
        (uint256 x, uint256 y) = _d2xy(uint256(h));
        return (uint32(y), uint32(x));
    }

    function _xy2d(uint256 x, uint256 y) private pure returns (uint256 d) {
        uint256 n = uint256(1) << BITS;
        uint256 s = n >> 1;

        while (s > 0) {
            uint256 rx = (x & s) > 0 ? 1 : 0;
            uint256 ry = (y & s) > 0 ? 1 : 0;
            d += s * s * ((3 * rx) ^ ry);
            (x, y) = _rot(s, x, y, rx, ry);
            s >>= 1;
        }
    }

    function _d2xy(uint256 d) private pure returns (uint256 x, uint256 y) {
        uint256 n = uint256(1) << BITS;
        uint256 t = d;
        uint256 s = 1;

        while (s < n) {
            uint256 rx = 1 & (t / 2);
            uint256 ry = 1 & (t ^ rx);
            (x, y) = _rot(s, x, y, rx, ry);
            x += s * rx;
            y += s * ry;
            t /= 4;
            s *= 2;
        }
    }

    /**
     * @dev Rotate/flip quadrant. Uses unchecked arithmetic to match classic wrap-around behavior.
     */
    function _rot(uint256 n, uint256 x, uint256 y, uint256 rx, uint256 ry)
        private
        pure
        returns (uint256, uint256)
    {
        if (ry == 0) {
            if (rx == 1) {
                unchecked {
                    x = (n - 1) - x;
                    y = (n - 1) - y;
                }
            }
            (x, y) = (y, x);
        }
        return (x, y);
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
            require(header != uint8(POLYGON_SEPARATOR), "HilbertCodes: unexpected separator");

            bool neg = (header & 0x80) != 0;
            uint8 byteLen = header & 0x7F;
            require(byteLen >= 1, "HilbertCodes: invalid byteLen");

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
                require(byteLen >= 1, "HilbertCodes: invalid byteLen");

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
        require(byteLen <= 127, "HilbertCodes: delta too large");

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
