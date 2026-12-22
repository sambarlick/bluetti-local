"""Protocol tests (no Bluetooth needed)."""

import asyncio
import struct

import pytest

from custom_components.bluetti_local import protocol as probe


def test_crc_known_value():
    assert probe.crc16_modbus(b"123456789") == 0x4B37


def test_only_read_commands():
    cmd = probe.read_command(110, 6)
    assert cmd[:6] == bytes([1, 3, 0, 110, 0, 6])
    assert struct.unpack("<H", cmd[-2:])[0] == probe.crc16_modbus(cmd[:-2])


# Vectors from bluetti-bt-lib's own encryption tests
CHALLENGE = bytes.fromhex("2a2a01042d61a7cf0209")
PRE = bytes.fromhex(
    "0086ee8d0951524cef340de225cf73fc3c7f7f2c0ae6dd4fb9a53c8e1216216898aa8f3805322759"
    "4babe787c0c4f644bad5c8d6359ea8021dcd147d29edbfe60e22acb28839204a3db511581e306f65"
    "bed5bc977ea8230e42587d1c52db4e645ec23e913f094a80a4c87bced44d37b1da70b893a4f2e67c"
    "398edfc36dc411ec354856d43f4849211875b29d711811afdf75"
)


def test_challenge_vector():
    enc = probe.Encryption()
    kind, body = probe.kex_parts(CHALLENGE)
    assert kind == probe.MsgType.CHALLENGE
    reply = enc.on_challenge(body)
    assert enc.iv.hex() == "896ae63a17142513e81b95f4e9d2f194"
    assert enc.weak_key.hex() == "ccf5230f979d64e2988a756dd73118a9"
    assert reply.hex() == "2a2a0204e81b95f40292"


def test_peer_key_signature_verifies_and_reply_built():
    enc = probe.Encryption()
    enc.on_challenge(probe.kex_parts(CHALLENGE)[1])
    key, iv = enc.key_iv()
    plain = probe.Encryption.decrypt(PRE, key, iv)
    kind, body = probe.kex_parts(plain)
    assert kind == probe.MsgType.PEER_PUBKEY
    reply = enc.on_peer_pubkey(body)  # raises if the unit's signature is wrong
    back = probe.Encryption.decrypt(reply, key, iv)
    kind2, body2 = probe.kex_parts(back)
    assert back[2:4] == bytes.fromhex("0580") and len(body2) == 128


class FakeUnit:
    """Answers MODBUS reads like a BLUETTI unit, optionally encrypted and fragmented."""

    def __init__(self, link_getter, key=None, chunk=20, bad=()):
        self.link_getter = link_getter
        self.key = key
        self.chunk = chunk
        self.bad = set(bad)
        self.writes = []

    async def write_gatt_char(self, _uuid, data, response=None):
        data = bytes(data)
        if self.key:
            data = probe.Encryption.decrypt(data, self.key, None)
        self.writes.append(data)
        assert data[1] == 0x03
        start, count = struct.unpack("!HH", data[2:6])
        if start in self.bad:
            body = bytes([1, 0x83, 2])
        else:
            vals = [start + i for i in range(count)]
            body = bytes([1, 3, 2 * count]) + struct.pack(f"!{count}H", *vals)
        frame = body + struct.pack("<H", probe.crc16_modbus(body))
        if self.key:
            frame = probe.Encryption.encrypt(frame, self.key, None)
        link = self.link_getter()
        for i in range(0, len(frame), self.chunk):
            await link.on_notify(None, bytearray(frame[i : i + self.chunk]))


@pytest.mark.parametrize("key", [None, bytes(range(32))])
def test_read_roundtrip(key):
    async def go():
        holder = {}
        unit = FakeUnit(lambda: holder["link"], key=key, bad={2000})
        link = probe.Link(unit)
        holder["link"] = link
        if key:
            link.encrypted = True
            link.enc.secure_key = key
        assert await link.read(100, 10) == list(range(100, 110))
        assert await link.read(2000, 10) == "exception 2"
        assert await link.read(140, 4) == [140, 141, 142, 143]

    asyncio.run(go())


def test_bad_crc_detected():
    body = bytes([1, 3, 2, 0, 5])
    assert probe.parse_response(body + b"\x00\x00", 1) == "bad checksum"


def test_swap_string():
    words = list(struct.unpack("<3H", b"EL300\x00"))
    assert probe.swap_string(words) == "EL300"
