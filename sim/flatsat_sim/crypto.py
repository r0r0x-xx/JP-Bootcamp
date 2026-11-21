"""The secure link, from secure_link.cpp.

AES-128-ECB, fixed key, two-octet big-endian length in front of the
plaintext, zero padded to a block. No IV, no counter, no tag.
"""
from __future__ import annotations

BLOCK = 16
META = 2
KEY = b"PWNsatLabKey1234"          # secure_link.cpp:24
MAX_CHUNK = 200                    # SPP_MAX_PAYLOAD_CHUNK


def _library_ecb():
    try:
        from Cryptodome.Cipher import AES
    except ImportError:
        try:
            from Crypto.Cipher import AES
        except ImportError:
            return None

    def run(data: bytes, key: bytes, encrypt: bool) -> bytes:
        c = AES.new(key, AES.MODE_ECB)
        return c.encrypt(data) if encrypt else c.decrypt(data)

    return run


# A pure Python fallback, so the bench starts on a machine that has
# installed nothing.
_SBOX: list[int] = []
_INV_SBOX: list[int] = []
_RCON = (0x00, 0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36)


def _gf_mul(a: int, b: int) -> int:
    r = 0
    while b:
        if b & 1:
            r ^= a
        hi = a & 0x80
        a = (a << 1) & 0xFF
        if hi:
            a ^= 0x1B
        b >>= 1
    return r


def _build_tables() -> None:
    if _SBOX:
        return
    sbox, inv = [0] * 256, [0] * 256
    for i in range(256):
        x = 0
        if i:
            x, e, base = 1, 254, i
            while e:
                if e & 1:
                    x = _gf_mul(x, base)
                base = _gf_mul(base, base)
                e >>= 1
        rot = lambda v, n: ((v << n) | (v >> (8 - n))) & 0xFF  # noqa: E731
        s = 0x63 ^ x ^ rot(x, 1) ^ rot(x, 2) ^ rot(x, 3) ^ rot(x, 4)
        sbox[i], inv[s] = s, i
    _SBOX.extend(sbox)
    _INV_SBOX.extend(inv)


def _expand_key(key: bytes) -> list[int]:
    _build_tables()
    rk = list(key)
    rcon_i = 1
    while len(rk) < 176:
        t = rk[-4:]
        if len(rk) % 16 == 0:
            t = [_SBOX[t[1]] ^ _RCON[rcon_i], _SBOX[t[2]], _SBOX[t[3]], _SBOX[t[0]]]
            rcon_i += 1
        for i in range(4):
            rk.append(rk[-16] ^ t[i])
    return rk


def _shift_rows(s: list[int], inverse: bool = False) -> None:
    if inverse:
        s[1], s[5], s[9], s[13] = s[13], s[1], s[5], s[9]
        s[3], s[7], s[11], s[15] = s[7], s[11], s[15], s[3]
    else:
        s[1], s[5], s[9], s[13] = s[5], s[9], s[13], s[1]
        s[3], s[7], s[11], s[15] = s[15], s[3], s[7], s[11]
    s[2], s[6], s[10], s[14] = s[10], s[14], s[2], s[6]


def _mix_columns(s: list[int], inverse: bool = False) -> None:
    coeff = (0x0E, 0x0B, 0x0D, 0x09) if inverse else (0x02, 0x03, 0x01, 0x01)
    for col in range(4):
        o = col * 4
        a = s[o:o + 4]
        for row in range(4):
            s[o + row] = (
                _gf_mul(a[0], coeff[(0 - row) % 4])
                ^ _gf_mul(a[1], coeff[(1 - row) % 4])
                ^ _gf_mul(a[2], coeff[(2 - row) % 4])
                ^ _gf_mul(a[3], coeff[(3 - row) % 4])
            )


def _block(data: bytes, rk: list[int], encrypt: bool) -> bytes:
    s = list(data)
    if encrypt:
        for i in range(16):
            s[i] ^= rk[i]
        for rnd in range(1, 10):
            for i in range(16):
                s[i] = _SBOX[s[i]]
            _shift_rows(s)
            _mix_columns(s)
            for i in range(16):
                s[i] ^= rk[rnd * 16 + i]
        for i in range(16):
            s[i] = _SBOX[s[i]]
        _shift_rows(s)
        for i in range(16):
            s[i] ^= rk[160 + i]
    else:
        for i in range(16):
            s[i] ^= rk[160 + i]
        for rnd in range(9, 0, -1):
            _shift_rows(s, inverse=True)
            for i in range(16):
                s[i] = _INV_SBOX[s[i]]
            for i in range(16):
                s[i] ^= rk[rnd * 16 + i]
            _mix_columns(s, inverse=True)
        _shift_rows(s, inverse=True)
        for i in range(16):
            s[i] = _INV_SBOX[s[i]]
        for i in range(16):
            s[i] ^= rk[i]
    return bytes(s)


def _pure_ecb(data: bytes, key: bytes, encrypt: bool) -> bytes:
    rk = _expand_key(key)
    return b"".join(_block(data[i:i + 16], rk, encrypt)
                    for i in range(0, len(data), 16))


_ECB = _library_ecb() or _pure_ecb
HAVE_LIBRARY = _library_ecb() is not None


def padded_len(plain_len: int) -> int:
    return (plain_len + META + BLOCK - 1) & ~(BLOCK - 1)


def encode(plain: bytes, key: bytes = KEY) -> bytes | None:
    """None where secureLinkEncodePayload() returns false."""
    total = padded_len(len(plain))
    if total > MAX_CHUNK:
        return None
    buf = len(plain).to_bytes(2, "big") + plain
    return _ECB(buf.ljust(total, b"\x00"), key, True)


def decode(cipher: bytes, key: bytes = KEY) -> bytes | None:
    """None where secureLinkDecodePayload() returns false.

    The length check is the only integrity check in the scheme.
    """
    if not cipher or len(cipher) % BLOCK or len(cipher) > MAX_CHUNK:
        return None
    plain = _ECB(cipher, key, False)
    n = (plain[0] << 8) | plain[1]
    if n > len(cipher) - META or n > MAX_CHUNK:
        return None
    return plain[META:META + n]
