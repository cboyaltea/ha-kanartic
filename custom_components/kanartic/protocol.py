"""Midea serial frames, for what the dongle has no command of its own for.

The dongle's telnet console sends any frame as it is (`rawtx`) and prints the answer.
Property and capability numbers come from the msmart-ng library.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

CONTROL, QUERY = 0x02, 0x03

SWING_VERTICAL = 0x0009
SWING_HORIZONTAL = 0x000A
BREEZELESS = 0x0018
BUZZER = 0x001A
SELF_CLEAN = 0x0039
BREEZE_AWAY = 0x0042
BREEZE_CONTROL = 0x0043
POWER_LIMIT = 0x0048
BREEZE_DIRECTION = 0x0058
CASCADE = 0x0059
JET_COOL = 0x0067
OUTDOOR_SILENT = 0x00CD
IECO = 0x00E3
SOUND = 0x022C
ION = 0x021E  # a capability only: it is switched in the unit's state

FOLLOW_ME_BIT = 0x80  # of byte 8 of the state
ION_BIT = 0x20  # of byte 9 of the state


def _crc(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = crc >> 1 ^ (0x8C if crc & 1 else 0)
    return crc


def frame(kind: int, body: bytes) -> bytes:
    length = len(body) + 11
    head = bytes([length, 0xAC, length ^ 0xAC, 0, 0, 0, 0, 3, kind])
    content = head + body + bytes([_crc(body)])
    return b"\xaa" + content + bytes([-sum(content) & 0xFF])


def bodies(received: bytes) -> list[bytes]:
    """The bodies of every whole frame in what the dongle received."""
    found = []
    at = 0
    while (at := received.find(0xAA, at)) >= 0:
        length = received[at + 1] if at + 1 < len(received) else 0
        whole = received[at : at + length + 1]
        if length > 11 and len(whole) == length + 1 and not sum(whole[1:]) & 0xFF:
            found.append(whole[10:-2])
            at += length + 1
        else:
            at += 1
    return found


def read_capabilities(more: bool = False) -> bytes:
    return frame(QUERY, b"\xb5\x01\x01\x01" if more else b"\xb5\x01\x00")


def capabilities(body: bytes) -> tuple[dict[int, bytes], bool]:
    """Capability number -> value, and whether the unit has a second page of them."""
    found, at = {}, 2
    for _ in range(body[1]):
        if at + 3 > len(body):
            break
        size = body[at + 2]
        if size:
            found[int.from_bytes(body[at : at + 2], "little")] = body[at + 3 : at + 3 + size]
        at += 3 + size
    return found, len(body) - at > 1 and bool(body[-2])


def read_properties(numbers: Iterable[int]) -> bytes:
    numbers = list(numbers)
    return frame(
        QUERY, bytes([0xB1, len(numbers)]) + b"".join(n.to_bytes(2, "little") for n in numbers)
    )


def write_properties(values: dict[int, bytes]) -> bytes:
    return frame(
        CONTROL,
        bytes([0xB0, len(values)])
        + b"".join(n.to_bytes(2, "little") + bytes([len(v)]) + v for n, v in values.items()),
    )


@dataclass(frozen=True)
class Property:
    value: bytes
    refused: bool


def properties(body: bytes) -> dict[int, Property]:
    found, at = {}, 2
    for _ in range(body[1]):
        if at + 4 > len(body):
            break
        size = body[at + 3]
        found[int.from_bytes(body[at : at + 2], "little")] = Property(
            body[at + 4 : at + 4 + size], bool(body[at + 2] & 0x10)
        )
        at += 4 + size
    return found


def room_temperature(celsius: float) -> bytes:
    """Tell the unit the temperature measured elsewhere ("Follow Me")."""
    return frame(
        QUERY,
        bytes([0x41, 0x23, 0, 0xFF, 1, round(celsius * 2) + 50, 0, 0, 0, 0, 0]),
    )


def state(status: bytes, *, follow_me: bool | None = None, ion: bool | None = None) -> bytes:
    """The unit's own state (its C0 body) sent back with only these two changed."""
    if follow_me is None:
        follow_me = bool(status[8] & FOLLOW_ME_BIT)
    if ion is None:
        ion = bool(status[9] & ION_BIT)
    target = status[13] & 0x1F or (status[2] & 0x0F) + 4
    body = bytearray(24)
    body[0] = 0x40
    body[1] = 0x02 | status[1] & 0x01
    body[2:7] = status[2:7]
    body[7] = 0x30 | status[7] & 0x0F
    body[8] = status[8] & 0x20 | (FOLLOW_ME_BIT if follow_me else 0)
    body[9] = (0x80 if status[9] & 0x10 else 0) | status[9] & 0x08 | (ION_BIT if ion else 0)
    body[10] = status[10] & 0x07
    body[18] = target
    if len(status) > 21:
        body[19] = status[19] & 0x7F
        body[21] = status[21] & 0x80
    return frame(CONTROL, bytes(body))
