# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Password hashes of .xlsx protection: legacy 16-bit and salted iterated."""

import base64
import hashlib

_HASHES = {
    "SHA-512": "sha512",
    "SHA-384": "sha384",
    "SHA-256": "sha256",
    "SHA-1": "sha1",
    "MD5": "md5",
}


def legacy_hash(password: str) -> str:
    """Excel's legacy 16-bit password hash, upper-case hex (ECMA-376 Part 4)."""
    digest = 0
    for char in reversed(password):
        digest = ((digest >> 14) & 0x01) | ((digest << 1) & 0x7FFF)
        digest ^= ord(char)
    digest = ((digest >> 14) & 0x01) | ((digest << 1) & 0x7FFF)
    digest ^= len(password)
    digest ^= 0xCE4B
    return f"{digest:X}"


def iterated_hash(password: str, algorithm: str, salt: str, spin: int) -> str | None:
    """Base64 salted iterated hash: H0 = H(salt + UTF-16LE password),
    Hn = H(Hn-1 + n as 32-bit LE), as in Apache POI. None if algorithm unknown."""
    name = _HASHES.get(algorithm.upper())
    if name is None:
        return None
    try:
        data = base64.b64decode(salt) if salt else b""
    except ValueError:
        return None
    digest = hashlib.new(name, data + password.encode("utf-16-le")).digest()
    for i in range(max(0, spin)):
        digest = hashlib.new(name, digest + i.to_bytes(4, "little")).digest()
    return base64.b64encode(digest).decode("ascii")
