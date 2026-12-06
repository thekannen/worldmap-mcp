"""Line-by-line Python transliteration of the bridge's GDScript SHA-256/HMAC.

Checks the algorithm (masking, padding, ~e handling) against hashlib using
64-bit-style ints. It does NOT prove Godot 3.0 runs the GDScript; it only
catches arithmetic mistakes before an engine is available.
"""

from __future__ import annotations

import hashlib
import hmac

import pytest

MASK32 = 0xFFFFFFFF
K = [
    0x428A2F98,
    0x71374491,
    0xB5C0FBCF,
    0xE9B5DBA5,
    0x3956C25B,
    0x59F111F1,
    0x923F82A4,
    0xAB1C5ED5,
    0xD807AA98,
    0x12835B01,
    0x243185BE,
    0x550C7DC3,
    0x72BE5D74,
    0x80DEB1FE,
    0x9BDC06A7,
    0xC19BF174,
    0xE49B69C1,
    0xEFBE4786,
    0x0FC19DC6,
    0x240CA1CC,
    0x2DE92C6F,
    0x4A7484AA,
    0x5CB0A9DC,
    0x76F988DA,
    0x983E5152,
    0xA831C66D,
    0xB00327C8,
    0xBF597FC7,
    0xC6E00BF3,
    0xD5A79147,
    0x06CA6351,
    0x14292967,
    0x27B70A85,
    0x2E1B2138,
    0x4D2C6DFC,
    0x53380D13,
    0x650A7354,
    0x766A0ABB,
    0x81C2C92E,
    0x92722C85,
    0xA2BFE8A1,
    0xA81A664B,
    0xC24B8B70,
    0xC76C51A3,
    0xD192E819,
    0xD6990624,
    0xF40E3585,
    0x106AA070,
    0x19A4C116,
    0x1E376C08,
    0x2748774C,
    0x34B0BCB5,
    0x391C0CB3,
    0x4ED8AA4A,
    0x5B9CCA4F,
    0x682E6FF3,
    0x748F82EE,
    0x78A5636F,
    0x84C87814,
    0x8CC70208,
    0x90BEFFFA,
    0xA4506CEB,
    0xBEF9A3F7,
    0xC67178F2,
]
H0 = [
    0x6A09E667,
    0xBB67AE85,
    0x3C6EF372,
    0xA54FF53A,
    0x510E527F,
    0x9B05688C,
    0x1F83D9AB,
    0x5BE0CD19,
]  # noqa: E501


def _i64(x: int) -> int:
    """Wrap like a GDScript int (signed 64-bit)."""
    x &= (1 << 64) - 1
    return x - (1 << 64) if x >> 63 else x


def rotr(x, n):
    return ((x >> n) | _i64(x << (32 - n))) & MASK32


def sha256(data: bytes) -> bytes:
    msg = bytearray(data)
    bit_length = len(data) * 8
    msg.append(0x80)
    while len(msg) % 64 != 56:
        msg.append(0)
    for i in range(7, -1, -1):
        msg.append((bit_length >> (i * 8)) & 0xFF)
    h = list(H0)
    w = [0] * 64
    for offset in range(0, len(msg), 64):
        for t in range(16):
            o = offset + t * 4
            w[t] = (msg[o] << 24) | (msg[o + 1] << 16) | (msg[o + 2] << 8) | msg[o + 3]
        for t in range(16, 64):
            s0 = rotr(w[t - 15], 7) ^ rotr(w[t - 15], 18) ^ (w[t - 15] >> 3)
            s1 = rotr(w[t - 2], 17) ^ rotr(w[t - 2], 19) ^ (w[t - 2] >> 10)
            w[t] = (w[t - 16] + s0 + w[t - 7] + s1) & MASK32
        a, b, c, d, e, f, g, hh = h
        for t in range(64):
            S1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25)
            ch = (e & f) ^ (_i64(~e) & MASK32 & g)
            temp1 = (hh + S1 + ch + K[t] + w[t]) & MASK32
            S0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22)
            maj = (a & b) ^ (a & c) ^ (b & c)
            temp2 = (S0 + maj) & MASK32
            hh, g, f, e = g, f, e, (d + temp1) & MASK32
            d, c, b, a = c, b, a, (temp1 + temp2) & MASK32
        h = [(x + y) & MASK32 for x, y in zip(h, [a, b, c, d, e, f, g, hh], strict=True)]
    return b"".join(x.to_bytes(4, "big") for x in h)


def hmac_sha256(key: bytes, message: bytes) -> bytes:
    block = sha256(key) if len(key) > 64 else key
    inner = bytearray(b ^ 0x36 for b in block.ljust(64, b"\0"))
    outer = bytearray(b ^ 0x5C for b in block.ljust(64, b"\0"))
    inner += message
    outer += sha256(bytes(inner))
    return sha256(bytes(outer))


@pytest.mark.parametrize("size", [0, 1, 55, 56, 63, 64, 65, 119, 200, 1000])
def test_sha256_matches_hashlib(size):
    data = bytes((i * 7 + 3) & 0xFF for i in range(size))
    assert sha256(data) == hashlib.sha256(data).digest()


@pytest.mark.parametrize("key_size", [0, 32, 64, 65, 100])
def test_hmac_matches_stdlib(key_size):
    key = bytes(range(key_size % 256))[:key_size] or b""
    msg = b"wd-mcp/1|server|" + b"0" * 32 + b"|" + b"f" * 32
    assert hmac_sha256(key, msg) == hmac.new(key, msg, hashlib.sha256).digest()
