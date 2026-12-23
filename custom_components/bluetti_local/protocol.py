"""BLUETTI Bluetooth protocol: MODBUS reads over an encrypted BLE link.

MODBUS function 0x03 (read holding registers) for reading, and 0x06 (write
single register) only for the registers listed in WRITABLE, with the values
listed there.

Encryption handshake based on bluetti-bt-lib by Patrick762 (MIT licence),
itself based on nhurman's bluetti_mqtt work.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import struct
from enum import Enum

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import (
    decode_dss_signature,
    encode_dss_signature,
)
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

READ_TIMEOUT = 3.0
HANDSHAKE_WAIT = 3.0
SEND_TIMEOUT = 5.0  # a proxy can stall a write to the unit; don't wait forever
HANDSHAKE_TIMEOUT = 20.0


class ProtocolError(Exception):
    """The unit refused the link or answered badly."""


class UnitRefused(ProtocolError):
    """The unit answered with a MODBUS exception: it won't take that request."""


NOTIFY_UUID = "0000ff01-0000-1000-8000-00805f9b34fb"
WRITE_UUID = "0000ff02-0000-1000-8000-00805f9b34fb"

# --------------------------------------------------------------------------
# MODBUS (read only)
# --------------------------------------------------------------------------


def crc16_modbus(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


# The only registers that may be written, and the values each accepts.
WRITABLE: dict[int, frozenset[int]] = {
    2011: frozenset({0, 1}),  # AC output
    2012: frozenset({0, 1}),  # DC output
    2005: frozenset({1, 2, 4, 5}),  # working mode
    2013: frozenset({3, 4}),  # sleep: 4 asleep, 3 awake
    2020: frozenset({0, 1, 2}),  # charge speed: Standard, Silent, Turbo
    2022: frozenset(range(10, 41)),  # charge window lower limit, 10-40%
    2023: frozenset(range(60, 101)),  # charge window upper limit, 60-100%
    2021: frozenset({0, 1}),  # power lifting
    2072: frozenset({16, 32}),  # child lock: 16 on, 32 off
}


def write_command(address: int, value: int) -> bytes:
    """MODBUS 0x06 write single register, unit 1, for allowed values only."""
    if value not in WRITABLE.get(address, frozenset()):
        raise ProtocolError(f"writing {value} to register {address} isn't allowed")
    body = struct.pack("!BBHH", 1, 0x06, address, value)
    return body + struct.pack("<H", crc16_modbus(body))


def write_complete(buf: bytes) -> bool:
    return len(buf) >= 5 and buf[1] == 0x86 or len(buf) >= 8


def parse_write_response(buf: bytes, address: int, value: int) -> str | None:
    """None when the unit echoed the write, otherwise a short error."""
    if len(buf) >= 5 and buf[1] == 0x86:
        return f"exception {buf[2]}"
    if len(buf) < 8:
        return f"short reply ({len(buf)} of 8 bytes)"
    frame = bytes(buf[:8])
    if struct.unpack("<H", frame[-2:])[0] != crc16_modbus(frame[:-2]):
        return "bad checksum"
    if frame[:6] != struct.pack("!BBHH", 1, 0x06, address, value):
        return "unexpected reply"
    return None


def read_command(start: int, count: int) -> bytes:
    """MODBUS 0x03 read holding registers, unit 1."""
    body = struct.pack("!BBHH", 1, 0x03, start, count)
    return body + struct.pack("<H", crc16_modbus(body))


def response_complete(buf: bytes, count: int) -> bool:
    if len(buf) >= 5 and buf[1] == 0x83:
        return True
    return len(buf) >= 2 * count + 5


def parse_response(buf: bytes, count: int) -> list[int] | str:
    """Return register values, or a short error text."""
    if len(buf) >= 5 and buf[1] == 0x83:
        return f"exception {buf[2]}"
    need = 2 * count + 5
    if len(buf) < need:
        return f"short reply ({len(buf)} of {need} bytes)"
    frame = bytes(buf[:need])
    if struct.unpack("<H", frame[-2:])[0] != crc16_modbus(frame[:-2]):
        return "bad checksum"
    if frame[1] != 0x03 or frame[2] != 2 * count:
        return "unexpected reply"
    return list(struct.unpack(f"!{count}H", frame[3:-2]))


# --------------------------------------------------------------------------
# Encryption (well-known keys from the BLUETTI app, as used by bluetti-bt-lib)
# --------------------------------------------------------------------------

LOCAL_AES_KEY = "459FC535808941F17091E0993EE3E93D"
PRIVATE_KEY_L1 = "4F19A16E3E87BDD9BD24D3E5495B88041511943CBC8B969ADE9641D0F56AF337"
PUBLIC_KEY_K2 = (
    "3059301306072a8648ce3d020106082a8648ce3d03010703420004A73ABF5D2232C8C1C72E6830"
    "4343C272495E3A8FD6F30EA96DE2F4B3CE60B251EE21AC667CF8A71E18B46B664EAEFFE3C489F2"
    "4F695B6411DB7E22CCC85A8594"
)
SECP_256R1_PUBLIC_PREFIX = "3059301306072a8648ce3d020106082a8648ce3d03010703420004"
KEX_MAGIC = b"**"
AES_BLOCK = 16


class MsgType(Enum):
    CHALLENGE = 1
    CHALLENGE_ACCEPTED = 3
    PEER_PUBKEY = 4
    OUR_PUBKEY = 5
    PUBKEY_ACCEPTED = 6


def hexsum(data: bytes, size: int) -> bytes:
    return (sum(data) % (1 << (8 * size))).to_bytes(size, "big")


def kex_frame(body: bytes) -> bytes:
    return KEX_MAGIC + body + hexsum(body, 2)


def kex_parts(buf: bytes) -> tuple[MsgType | int, bytes] | None:
    """Split a '**' key exchange frame into its type and data. None if not one."""
    if len(buf) < 6 or buf[:2] != KEX_MAGIC:
        return None
    body = buf[2:-2]
    if hexsum(body, 2) != buf[-2:]:
        raise ValueError("key exchange checksum mismatch")
    try:
        kind: MsgType | int = MsgType(body[0])
    except ValueError:
        kind = body[0]  # unknown type: ignored by the caller
    return kind, bytes(body[2:])


class Encryption:
    def __init__(self) -> None:
        self.iv: bytes | None = None
        self.weak_key: bytes | None = None
        self.secure_key: bytes | None = None
        self._my_priv = None
        self._peer_pub = None

    @property
    def ready(self) -> bool:
        return self.secure_key is not None

    def key_iv(self) -> tuple[bytes | None, bytes | None]:
        if self.secure_key is None:
            return self.weak_key, self.iv
        return self.secure_key, None

    @staticmethod
    def decrypt(data: bytes, key: bytes, iv: bytes | None) -> bytes:
        length = (data[0] << 8) + data[1]
        if iv is None:
            iv = hashlib.md5(data[2:6]).digest()
            enc = data[6:]
        else:
            enc = data[2:]
        if len(enc) % AES_BLOCK:
            raise ValueError("not aligned to AES block size")
        dec = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
        return (dec.update(enc) + dec.finalize())[:length]

    @staticmethod
    def encrypt(data: bytes, key: bytes, iv: bytes | None) -> bytes:
        header = len(data).to_bytes(2, "big")
        if iv is None:
            seed = os.urandom(4)
            iv = hashlib.md5(seed).digest()
            header += seed
        data = data + bytes((AES_BLOCK - len(data) % AES_BLOCK) % AES_BLOCK)
        enc = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
        return header + enc.update(data) + enc.finalize()

    @staticmethod
    def expected_length(buf: bytes, iv: bytes | None) -> int | None:
        if len(buf) < 2:
            return None
        length = (buf[0] << 8) + buf[1]
        header = 6 if iv is None else 2
        return header + ((length + AES_BLOCK - 1) // AES_BLOCK) * AES_BLOCK

    def on_challenge(self, data: bytes) -> bytes:
        if len(data) != 4:
            raise ValueError("challenge has wrong length")
        self.iv = hashlib.md5(data[::-1]).digest()
        static = bytes.fromhex(LOCAL_AES_KEY)
        self.weak_key = bytes(a ^ b for a, b in zip(self.iv, static))
        return kex_frame(bytes.fromhex("0204") + self.iv[8:12])

    def on_peer_pubkey(self, data: bytes) -> bytes:
        if len(data) != 128:
            raise ValueError("peer key message has wrong length")
        pub, sig = data[:64], data[64:]
        verifier = serialization.load_der_public_key(bytes.fromhex(PUBLIC_KEY_K2))
        der = encode_dss_signature(
            int.from_bytes(sig[:32], "big"), int.from_bytes(sig[32:], "big")
        )
        verifier.verify(der, pub + self.iv, ec.ECDSA(hashes.SHA256()))
        self._peer_pub = serialization.load_der_public_key(
            bytes.fromhex(SECP_256R1_PUBLIC_PREFIX) + pub
        )
        self._my_priv = ec.generate_private_key(ec.SECP256R1())
        my_pub = self._my_priv.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )[1:]
        signer = ec.derive_private_key(
            int.from_bytes(bytes.fromhex(PRIVATE_KEY_L1), "big"), ec.SECP256R1()
        )
        r, s = decode_dss_signature(
            signer.sign(my_pub + self.iv, ec.ECDSA(hashes.SHA256()))
        )
        body = bytes.fromhex("0580") + my_pub + r.to_bytes(32, "big") + s.to_bytes(32, "big")
        return self.encrypt(kex_frame(body), self.weak_key, self.iv)

    def on_key_accepted(self, data: bytes) -> None:
        if data != b"\x00":
            raise ValueError("unit refused our key")
        self.secure_key = self._my_priv.exchange(ec.ECDH(), self._peer_pub)


# --------------------------------------------------------------------------
# Link: notifications in, commands out
# --------------------------------------------------------------------------


class Link:
    """Handles notifications from the unit and request/response timing."""

    def __init__(self, client) -> None:
        self.client = client
        self.enc = Encryption()
        self.encrypted = False
        self.handshake_error: str | None = None
        self.handshake_done = asyncio.Event()
        self._enc_buf = bytearray()
        self._resp = bytearray()
        self._waiter: asyncio.Future | None = None
        self._done = lambda _buf: False
        # Write without response where the unit allows it: waiting for a GATT
        # write response through a Bluetooth proxy can drop the link.
        self.response: bool | None = None

    async def on_notify(self, _sender, data: bytearray) -> None:
        try:
            await self._handle(bytes(data))
        except Exception as err:  # keep the notify callback alive
            if not self.enc.ready:
                self.handshake_error = f"{type(err).__name__}: {err}"
                self.handshake_done.set()

    async def _handle(self, data: bytes) -> None:
        parts = kex_parts(data)
        if parts is not None:
            self.encrypted = True
            kind, body = parts
            if kind == MsgType.CHALLENGE:
                await self.client.write_gatt_char(
                    WRITE_UUID, self.enc.on_challenge(body), response=self.response
                )
            return

        if self.encrypted:
            self._enc_buf.extend(data)
            key, iv = self.enc.key_iv()
            need = Encryption.expected_length(self._enc_buf, iv)
            if need is None or len(self._enc_buf) < need:
                return
            frame = bytes(self._enc_buf[:need])
            del self._enc_buf[:need]
            plain = Encryption.decrypt(frame, key, iv)
            parts = kex_parts(plain)
            if parts is not None:
                kind, body = parts
                if kind == MsgType.PEER_PUBKEY:
                    await self.client.write_gatt_char(
                        WRITE_UUID, self.enc.on_peer_pubkey(body), response=self.response
                    )
                elif kind == MsgType.PUBKEY_ACCEPTED:
                    self.enc.on_key_accepted(body)
                    self.handshake_done.set()
                return
            data = plain

        self._resp.extend(data)
        if self._waiter and not self._waiter.done() and self._done(self._resp):
            self._waiter.set_result(bytes(self._resp))

    async def _request(self, cmd: bytes, done, response: bool | None = None) -> bytes | None:
        if self.encrypted:
            cmd = Encryption.encrypt(cmd, self.enc.secure_key, None)
        self._resp = bytearray()
        self._enc_buf.clear()
        self._done = done
        self._waiter = asyncio.get_running_loop().create_future()
        await asyncio.wait_for(
            self.client.write_gatt_char(
                WRITE_UUID, cmd, response=self.response if response is None else response
            ),
            SEND_TIMEOUT,
        )
        try:
            return await asyncio.wait_for(self._waiter, READ_TIMEOUT)
        except asyncio.TimeoutError:
            return bytes(self._resp) if self._resp else None

    async def read(self, start: int, count: int) -> list[int] | str:
        buf = await self._request(
            read_command(start, count), lambda b: response_complete(b, count)
        )
        return "no reply" if buf is None else parse_response(buf, count)

    async def write(self, address: int, value: int) -> None:
        """Write one allowed register. Raises ProtocolError if the unit didn't echo it."""
        # Setting changes go with a write response, as other BLUETTI units need.
        buf = await self._request(write_command(address, value), write_complete, response=True)
        error = "no reply" if buf is None else parse_write_response(buf, address, value)
        if error and error.startswith("exception"):
            raise UnitRefused(f"the unit refused the write to register {address}: {error}")
        if error:
            raise ProtocolError(f"write to register {address} failed: {error}")


def write_with_response(client) -> bool | None:
    """False when the write characteristic takes writes without response."""
    try:
        char = client.services.get_characteristic(WRITE_UUID)
    except Exception:  # noqa: BLE001 - no service cache yet: let bleak decide
        return None
    if char is not None and "write-without-response" in char.properties:
        return False
    return None


async def open_link(client) -> Link:
    """Start notifications on a connected client and run the key exchange if asked."""
    link = Link(client)
    link.response = write_with_response(client)
    await client.start_notify(NOTIFY_UUID, link.on_notify)
    # Encrypted units send a challenge straight after notifications start.
    await asyncio.sleep(HANDSHAKE_WAIT)
    if link.encrypted:
        try:
            await asyncio.wait_for(link.handshake_done.wait(), HANDSHAKE_TIMEOUT)
        except asyncio.TimeoutError:
            link.handshake_error = link.handshake_error or "no answer to key exchange"
        if link.handshake_error or not link.enc.ready:
            raise ProtocolError(f"key exchange failed: {link.handshake_error}")
    return link


def swap_string(words: list[int]) -> str:
    raw = b"".join(struct.pack("<H", w) for w in words)
    return raw.split(b"\x00")[0].decode("ascii", "replace").strip()
