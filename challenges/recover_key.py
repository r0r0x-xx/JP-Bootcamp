#!/usr/bin/env python3
"""Lab 1.9: take the AES-128 key off the firmware image.

    python3 challenges/recover_key.py firmware/binaries/flatsat-course-noradio-v1.0.5.uf2

Accepts a raw .bin or a .uf2, because the repo ships the .uf2 and the build
tree has the .bin. Offsets are reported against the raw image either way.

Entropy is the instinct that fails here, and --entropy measures the failure
instead of asserting it. What works is that an AES-128 key is exactly
sixteen octets and a key chosen by hand is typable.

A candidate becomes a key when it decrypts something. Give it an encrypted
capture and it will say which one:

    python3 challenges/recover_key.py firmware.bin --capture my_capture.bin

Nothing transmits. This reads files.
"""
from __future__ import annotations

import argparse
import math
import pathlib
import re
import struct
import sys

BLOCK = 16
KEY_LEN = 16
PRIMARY_HEADER_LEN = 6

UF2_MAGIC0 = 0x0A324655
UF2_MAGIC1 = 0x9E5D5157
UF2_NOT_MAIN_FLASH = 0x00000001


def load_image(path: pathlib.Path) -> bytes:
    """Raw .bin as it is, .uf2 unpacked back into the flash image."""
    raw = path.read_bytes()
    if len(raw) < 512 or struct.unpack_from("<I", raw, 0)[0] != UF2_MAGIC0:
        return raw

    chunks: dict[int, bytes] = {}
    for off in range(0, len(raw) - 511, 512):
        m0, m1, flags, addr, size = struct.unpack_from("<5I", raw, off)
        if m0 != UF2_MAGIC0 or m1 != UF2_MAGIC1:
            continue
        if flags & UF2_NOT_MAIN_FLASH or size > 476:
            continue
        chunks[addr] = raw[off + 32:off + 32 + size]
    if not chunks:
        return raw

    base = min(chunks)
    end = max(a + len(d) for a, d in chunks.items())
    image = bytearray(end - base)
    for addr, data in chunks.items():
        image[addr - base:addr - base + len(data)] = data
    print(f"  .uf2 unpacked: {len(chunks)} blocks, load address 0x{base:08x}")
    return bytes(image)


def entropy(data: bytes) -> float:
    if not data:
        return 0.0
    counts = [0] * 256
    for byte in data:
        counts[byte] += 1
    n = len(data)
    return -sum((c / n) * math.log2(c / n) for c in counts if c)


def entropy_attempt(image: bytes, key_offset: int | None) -> None:
    """The method almost everybody reaches for, and what it actually ranks."""
    regions = [(m.start(), m.group())
               for m in re.finditer(rb"[^\x00]{8,64}", image)]
    ranked = sorted(regions, key=lambda ob: -entropy(ob[1]))
    print(f"  regions between padding: {len(regions)}")
    print("\n  highest entropy:")
    for off, blob in ranked[:5]:
        print(f"    0x{off:06x}  len={len(blob):3}  H={entropy(blob):.2f}  "
              f"{blob[:16].hex()}")

    if key_offset is None:
        return
    for rank, (off, blob) in enumerate(ranked, 1):
        if off <= key_offset < off + len(blob):
            print(f"\n  the key is region {rank} of {len(ranked)}, "
                  f"H={entropy(blob):.2f}")
            print("  Entropy finds randomness. A key a person typed is not "
                  "random.")
            return
    print("\n  the key is in no region at all: padding split it off")


def candidates(image: bytes) -> list[tuple[int, bytes]]:
    """Exactly sixteen printable octets, isolated on both sides."""
    pattern = rb"(?<![ -~])[ -~]{%d}(?![ -~])" % KEY_LEN
    return [(m.start(), m.group()) for m in re.finditer(pattern, image)]


def note(blob: bytes, image: bytes) -> str:
    """What a candidate looks like. None of this is evidence either way, and
    the key in this image repeats, so discarding repeats discards the key."""
    text = blob.decode("ascii")
    notes = []
    if image.count(blob) > 1:
        notes.append(f"appears {image.count(blob)} times")
    if "%" in text:
        notes.append("format specifier")
    if text.lower() == "0123456789abcdef":
        notes.append("hex alphabet")
    if " " in text and text.replace(" ", "").isupper():
        notes.append("reads as a log message")
    if "_" in text and text.islower():
        notes.append("reads as a symbol name")
    return ", ".join(notes)


def unwrap(plain: bytes) -> bytes | None:
    """The link puts a big-endian length in front and zero-pads the rest."""
    if len(plain) < 2:
        return None
    declared = int.from_bytes(plain[:2], "big")
    if 0 < declared <= len(plain) - 2:
        return plain[2:2 + declared]
    return None


def encrypted_payloads(capture: bytes) -> list[bytes]:
    """Walk SPP and keep the payloads that could be ciphertext."""
    out, i = [], 0
    while i + PRIMARY_HEADER_LEN <= len(capture):
        ident, _seq, length = struct.unpack_from(">HHH", capture, i)
        body = i + PRIMARY_HEADER_LEN
        total = length + 1
        if total <= 0 or body + total > len(capture):
            break
        payload = capture[body:body + total]
        apid = ident & 0x07FF
        if apid != 0x20 and len(payload) >= BLOCK and len(payload) % BLOCK == 0:
            out.append(payload)
        i = body + total
    return out


def trial_decrypt(cands, payloads) -> list[tuple[int, bytes, int]]:
    try:
        from Crypto.Cipher import AES
    except ImportError:
        try:
            from Cryptodome.Cipher import AES
        except ImportError:
            print("  pycryptodome is missing: pip install pycryptodome")
            return []

    winners = []
    for off, key in cands:
        hits = 0
        for payload in payloads:
            plain = AES.new(key, AES.MODE_ECB).decrypt(payload)
            if unwrap(plain) is not None:
                hits += 1
        if hits:
            winners.append((off, key, hits))
    return sorted(winners, key=lambda w: -w[2])


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Recover the FlatSat's static AES-128 key from its image.")
    ap.add_argument("image", type=pathlib.Path, help="firmware .bin or .uf2")
    ap.add_argument("--entropy", action="store_true",
                    help="run the method that fails, and show why")
    ap.add_argument("--capture", type=pathlib.Path,
                    help="an encrypted capture, to settle it by decrypting")
    args = ap.parse_args()

    if not args.image.exists():
        print(f"no such file: {args.image}", file=sys.stderr)
        return 1

    print(f"\n{args.image}")
    image = load_image(args.image)
    print(f"  image: {len(image)} octets\n")

    cands = candidates(image)
    known = next((o for o, b in cands if b == b"PWNsatLabKey1234"), None)

    if args.entropy:
        print("THE INSTINCT THAT FAILS\n")
        entropy_attempt(image, known)
        print()

    print(f"ISOLATED {KEY_LEN}-OCTET PRINTABLE RUNS: {len(cands)}\n")
    for off, blob in cands:
        tag = note(blob, image)
        print(f"    0x{off:06x}  {blob.decode():<16}" + (f"   {tag}" if tag else ""))

    print("\n  Nothing above was discarded, on purpose. Every filter that "
          "looks\n  reasonable throws this key away: it is printable, it is "
          "a word, and\n  it occurs more than once. Only a decryption "
          "settles it.")

    if not args.capture:
        print("\n  To settle it, decrypt something with it:")
        print("    --capture <an encrypted capture>")
        print("  Lab 2.6 turns the secure link on, which is how you get one.\n")
        return 0

    payloads = encrypted_payloads(args.capture.read_bytes())
    print(f"\nTRIAL DECRYPTION against {len(payloads)} payloads from "
          f"{args.capture.name}\n")
    if not payloads:
        print("  nothing in that capture is block-aligned ciphertext.")
        print("  A capture taken with the link off is already readable.\n")
        return 0

    winners = trial_decrypt(cands, payloads)
    if not winners:
        print("  no candidate produced a packet that parses.\n")
        return 1

    for off, key, hits in winners:
        print(f"  0x{off:06x}  {key.decode()}  "
              f"{hits}/{len(payloads)} payloads unwrapped")
    off, key, _ = winners[0]
    print(f"\n  KEY: {key.decode()}  at 0x{off:06x}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
