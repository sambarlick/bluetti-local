"""Holds the Bluetooth link to one Elite 300 open between polls."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from bleak.backends.device import BLEDevice
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from .protocol import Link, ProtocolError, UnitRefused, open_link
from .registers import POLL_BLOCKS, SCAN_BLOCK, SCAN_RANGES, decode

_LOGGER = logging.getLogger(__name__)


class EliteDevice:
    """One Elite 300. Connects on demand and keeps the link for the next poll."""

    def __init__(
        self,
        name: str,
        ble_device_getter: Callable[[], BLEDevice | None],
        connect: Callable[..., Any] | None = None,
    ) -> None:
        self.name = name
        self._get_ble_device = ble_device_getter
        self._connect = connect
        self._client = None
        self._link: Link | None = None
        self._lock = asyncio.Lock()
        self.connected = False
        self.encrypted: bool | None = None
        self.raw: dict[int, list[int]] = {}
        self.scan: dict[int, list[int]] = {}
        self.scan_refused: list[int] = []

    def _on_disconnect(self, _client) -> None:
        _LOGGER.debug("%s: Bluetooth link closed", self.name)
        self._client = None
        self._link = None
        self.connected = False

    async def _ensure_link(self) -> Link:
        if self._link is not None and self.connected:
            return self._link
        ble_device = self._get_ble_device()
        if ble_device is None:
            raise ProtocolError("no Bluetooth adapter or proxy can connect to it right now")
        client = await (self._connect or establish_connection)(
            BleakClientWithServiceCache,
            ble_device,
            self.name,
            disconnected_callback=self._on_disconnect,
            max_attempts=3,
            ble_device_callback=self._get_ble_device,
        )
        self._client = client
        self.connected = True
        try:
            self._link = await open_link(client)
        except Exception:
            await self.disconnect()
            raise
        self.encrypted = self._link.encrypted
        return self._link

    async def _read_blocks(self, link: Link) -> dict[int, list[int]]:
        blocks: dict[int, list[int]] = {}
        for start, count in POLL_BLOCKS:
            res = await link.read(start, count)
            if isinstance(res, list):
                blocks[start] = res
            else:
                _LOGGER.debug("%s: block %s: %s", self.name, start, res)
        return blocks

    async def poll(self) -> dict[str, float | int]:
        """Read the poll blocks, reconnecting once if the link drops mid-read."""
        async with self._lock:
            try:
                blocks = await self._read_blocks(await self._ensure_link())
            except ProtocolError:
                raise
            except Exception as err:  # noqa: BLE001 - link dropped; try once more
                _LOGGER.debug("%s: link dropped during poll (%s), reconnecting", self.name, err)
                await self.disconnect()
                blocks = await self._read_blocks(await self._ensure_link())
            if not blocks:
                await self.disconnect()
                raise ProtocolError("the unit didn't answer any reads")
            self.raw = blocks
            return decode(blocks)

    async def write(self, address: int, value: int) -> None:
        """Write one allowed setting, then read it back to check it took.

        If the link drops during the write, reconnect and read the setting
        back: the write may still have landed.
        """
        async with self._lock:
            link = await self._ensure_link()
            try:
                await link.write(address, value)
            except UnitRefused:
                raise
            except Exception as err:  # noqa: BLE001 - checked by the read-back
                _LOGGER.info(
                    "%s: no answer to the write (%s); reconnecting to check it", self.name, err
                )
                await self.disconnect()
                link = await self._ensure_link()
            res = await link.read(address, 1)
            if not isinstance(res, list) or res[0] != value:
                raise ProtocolError(f"register {address} reads {res} after writing {value}")

    async def full_scan(self) -> None:
        """Read every range that answers, one block at a time between polls."""
        blocks: dict[int, list[int]] = {}
        refused: list[int] = []
        for start, end in SCAN_RANGES:
            for addr in range(start, end, SCAN_BLOCK):
                async with self._lock:
                    if self._link is None or not self.connected:
                        return  # link dropped; try again next time
                    try:
                        res = await self._link.read(addr, SCAN_BLOCK)
                    except Exception as err:  # noqa: BLE001 - the next poll reconnects
                        _LOGGER.debug("%s: scan stopped at %s: %s", self.name, addr, err)
                        return
                if isinstance(res, list):
                    blocks[addr] = res
                else:
                    refused.append(addr)
        self.scan, self.scan_refused = blocks, refused

    async def disconnect(self) -> None:
        client, self._client, self._link = self._client, None, None
        self.connected = False
        if client is not None:
            try:
                await client.disconnect()
            except Exception:  # noqa: BLE001 - already gone is fine
                pass
