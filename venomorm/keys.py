"""HasUuids, HasVersion4Uuids and HasUlids: string primary keys made in Python.

    class Article(Model, HasUuids):     # ordered UUIDv7, as Laravel 11 makes them
        ...

The key is filled in when the model is created, the model stops expecting an auto-increment
id, and uniqueIds() can name more columns to fill: def uniqueIds(this): return ['id', 'discount_code'].
"""

from __future__ import annotations

import os
import re
import time
import uuid
from typing import Any

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_UUID_PATTERN = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)
_ULID_PATTERN = re.compile(r"^[0-7][0-9A-HJKMNP-TV-Z]{25}$", re.IGNORECASE)


def orderedUuid() -> str:
    """A UUID version 7: a millisecond timestamp first, so new keys sort after old ones and
    database indexes stay compact."""
    milliseconds = time.time_ns() // 1_000_000
    randomBits = int.from_bytes(os.urandom(10), "big")
    value = (milliseconds & ((1 << 48) - 1)) << 80
    value |= 0x7 << 76                                  # version 7
    value |= ((randomBits >> 62) & 0xFFF) << 64          # 12 random bits
    value |= 0b10 << 62                                 # RFC 4122 variant
    value |= randomBits & ((1 << 62) - 1)               # 62 random bits
    return str(uuid.UUID(int=value))


def ulid() -> str:
    """A ULID in lower case, as Laravel stores them: 48 bits of time, 80 random bits, Crockford base 32."""
    value = ((time.time_ns() // 1_000_000) << 80) | int.from_bytes(os.urandom(10), "big")
    characters = []
    for _ in range(26):
        characters.append(_CROCKFORD[value & 31])
        value >>= 5
    return "".join(reversed(characters)).lower()


class HasUniqueIds:
    """What the three key traits share."""

    usesUniqueIds = True

    def uniqueIds(this) -> list[str]:
        return [this.getKeyName()]

    def newUniqueId(this) -> str:
        raise NotImplementedError

    def isValidUniqueId(this, value: Any) -> bool:
        return True

    def setUniqueIds(this) -> None:
        for column in this.uniqueIds():
            if not this.attributes.get(column):
                this.attributes[column] = this.newUniqueId()


class HasUuids(HasUniqueIds):
    def newUniqueId(this) -> str:
        return orderedUuid()

    def isValidUniqueId(this, value: Any) -> bool:
        return isinstance(value, str) and bool(_UUID_PATTERN.match(value))


class HasVersion4Uuids(HasUuids):
    def newUniqueId(this) -> str:
        return str(uuid.uuid4())


class HasUlids(HasUniqueIds):
    def newUniqueId(this) -> str:
        return ulid()

    def isValidUniqueId(this, value: Any) -> bool:
        return isinstance(value, str) and bool(_ULID_PATTERN.match(value))
