"""Holds the Bluetooth link to one Elite 300 open between polls."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from collections.abc import Callable
from typing import Any

from bleak.backends.device import BLEDevice
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from .protocol import Link, ProtocolError, UnitRefused, open_link
from .registers import POLL_BLOCKS, SCAN_BLOCK, SCAN_RANGES, decode

_LOGGER = logging.getLogger(__name__)

WRITE_CHECKS = 10
# Settings the unit takes longer to apply. The AC output register reads 1 only
# once the inverter has started, which can take longer than 10 seconds.
SLOW_WRITE_CHECKS: dict[int, int] = {2011: 30}
LINK_TIMEOUT = 60.0
SWEEP_END = 13000
WRITE_CHECK_DELAY = 1.0


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class EliteDevice:
    """One Elite 300. Connects on demand and keeps the link for the next poll."""

    def __init__(
        self,
        name: str,
        ble_device_getter: Callable[[], BLEDevice | None],
        connect: Callable[..., Any] | None = None,
        heard: Callable[[], bool] | None = None,
    ) -> None:
        self.name = name
        self._get_ble_device = ble_device_getter
        self._heard = heard
        self._connect = connect
        self._client = None
        self._link: Link | None = None
        self._lock = asyncio.Lock()
        self.connected = False
        self.encrypted: bool | None = None
        self.raw: dict[int, list[int]] = {}
        self.scan: dict[int, list[int]] = {}
        self.scan_refused: list[int] = []
        self.last_write: dict | None = None
        self.last_poll: str | None = None
        self.last_scan: str | None = None
        self.scan_count = 0
        self.sweep: dict[int, list[int]] = {}
        self.sweep_status: str = "not run"
        self.last_proxy: dict | None = None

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
            if self._heard is not None and self._heard():
                # It still advertises, but as not accepting connections.
                raise ProtocolError(
                    "the unit says it's busy: another connection may be holding it"
                )
            raise ProtocolError("no Bluetooth adapter or proxy can hear it right now")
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
        # Which adapter or proxy HA connected through (HA's wrapper keeps it).
        scanner = getattr(client, "_connected_scanner", None)
        if scanner is not None:
            self.last_proxy = {
                "source": getattr(scanner, "source", None),
                "name": getattr(scanner, "name", None),
            }
        try:
            self._link = await asyncio.wait_for(open_link(client), LINK_TIMEOUT)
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
        # Each message to the unit has its own time limit (protocol.SEND_TIMEOUT and
        # READ_TIMEOUT), so a stalled proxy can't hold the link. Connecting and the
        # key exchange can be slow over a distant proxy, so they aren't cut short here.
        async with self._lock:
            return await self._poll_locked()

    async def _poll_locked(self) -> dict[str, float | int]:
        # A failed connection isn't tried again here: the connector already retried it.
        link = await self._ensure_link()
        try:
            blocks = await self._read_blocks(link)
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
        self.last_poll = _now()
        return decode(blocks)

    async def write(self, address: int, value: int) -> None:
        """Write one allowed setting, then read it back to check it took.

        If the link drops during the write, reconnect and read the setting
        back: the write may still have landed.
        """
        async with self._lock:
            link = await self._ensure_link()
            reconnected = False
            self.last_write = None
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
                reconnected = True
            # The unit can take a moment to apply a setting: check a few times.
            res: list[int] | str = "no reply"
            checks = SLOW_WRITE_CHECKS.get(address, WRITE_CHECKS)
            for _ in range(checks):
                await asyncio.sleep(WRITE_CHECK_DELAY)
                res = await link.read(address, 1)
                if isinstance(res, list) and res[0] == value:
                    break
            self.last_write = {
                "address": address,
                "value": value,
                "read_back": res,
                "ok": isinstance(res, list) and res[0] == value,
                "reconnected": reconnected,
            }
            if not self.last_write["ok"]:
                raise ProtocolError(
                    f"the unit still reads {res} at register {address} "
                    f"{round(checks * WRITE_CHECK_DELAY)} seconds after writing {value}"
                )

    async def full_scan(self) -> None:
        """Read every range that answers, one block at a time between polls.

        When the unit refuses a block (one missing register spoils the whole
        read), its registers are read one at a time. A range stops at its first
        block that gets no answer at all.
        """
        blocks: dict[int, list[int]] = {}
        refused: list[int] = []
        for start, end in SCAN_RANGES:
            for addr in range(start, end, SCAN_BLOCK):
                res = await self._scan_read(addr, SCAN_BLOCK)
                if res is None:
                    return  # link dropped; try again next time
                if isinstance(res, list):
                    blocks[addr] = res
                    continue
                refused.append(addr)
                if not res.startswith("exception"):
                    break  # silent: nothing more in this range
                for one in range(addr, addr + SCAN_BLOCK):
                    single = await self._scan_read(one, 1)
                    if single is None:
                        return
                    if isinstance(single, list):
                        blocks[one] = single
        self.scan, self.scan_refused = blocks, refused
        self.last_scan = _now()
        self.scan_count += 1

    async def run_sweep(self, end: int = SWEEP_END) -> None:
        """One-off sweep for diagnostics: try the first block of every hundred,
        and read the rest of any hundred that answers. Reads only.

        Results are kept as they are found, and the status shows how far it got.
        """
        self.sweep = found = {}
        started = _now()
        for base in range(0, end, 100):
            self.sweep_status = f"running since {started}, at register {base} of {end}"
            for addr in range(base, base + 100, SCAN_BLOCK):
                res = await self._scan_read(addr, SCAN_BLOCK)
                if res is None:
                    self.sweep_status = f"stopped at register {addr}: link lost"
                    return
                if isinstance(res, list):
                    found[addr] = res
                    continue
                if not res.startswith("exception"):
                    break  # silent: move on to the next hundred
                for one in range(addr, addr + SCAN_BLOCK):
                    single = await self._scan_read(one, 1)
                    if single is None:
                        self.sweep_status = f"stopped at register {one}: link lost"
                        return
                    if isinstance(single, list):
                        found[one] = single
                if addr == base and not any(base <= a < base + SCAN_BLOCK for a in found):
                    break  # nothing at all at the start of this hundred
        self.sweep_status = f"finished {_now()}"

    async def _scan_read(self, addr: int, count: int) -> list[int] | str | None:
        """One read for the full scan. None means the link is gone."""
        async with self._lock:
            if self._link is None or not self.connected:
                return None
            try:
                return await self._link.read(addr, count)
            except Exception as err:  # noqa: BLE001 - the next poll reconnects
                _LOGGER.debug("%s: scan stopped at %s: %s", self.name, addr, err)
                return None

    async def disconnect(self) -> None:
        client, self._client, self._link = self._client, None, None
        self.connected = False
        if client is not None:
            try:
                await client.disconnect()
            except Exception:  # noqa: BLE001 - already gone is fine
                pass
