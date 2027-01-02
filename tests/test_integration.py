"""Config flow, setup, sensors and the link sensor."""

import struct
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import SOURCE_BLUETOOTH, SOURCE_USER
from homeassistant.const import CONF_ADDRESS
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.bluetti_local import device as dev_mod
from custom_components.bluetti_local import protocol
from custom_components.bluetti_local.const import DOMAIN
from custom_components.bluetti_local.diagnostics import async_get_config_entry_diagnostics
from custom_components.bluetti_local.registers import decode, unknown

ADDRESS = "1C:DB:D4:54:95:4E"
NAME = "EL3002606110240670"
INFO = SimpleNamespace(name=NAME, address=ADDRESS, rssi=-21, source="nano-c6")

# Values read from an Elite 300 while charging with AC output in use
REGS = {
    100: [993, 653, 25, 1, 220, 220, 0, 1, 1, 0],
    140: [0, 0, 1197, 0, 0, 0, 1873, 0, 64840, 65535],
    1300: [499, 1868, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 1871, 2347, 79, 0, 0, 0, 0],
    1510: [64850, 2344],
    2000: [0, 6668, 5904, 6189, 10, 1, 0, 0, 0, 0],
    2010: [0, 1, 0, 3, 0, 4, 5, 0, 4, 10, 1, 0, 20, 80],
    2070: [0, 0, 32, 4, 20, 0, 2, 0, 0, 0],
    11010: [0, 0, 0, 0, 0, 0, 0, 0, 69, 0],
    6000: [0, 0, 0, 993, 658, 25, 100, 67, 34, 1],
}


class FakeClient:
    """Unencrypted unit answering reads from REGS."""

    def __init__(self):
        self.cb = None
        self.writes = []  # (address, value) for every 0x06 the unit received
        self.regs = {k: list(v) for k, v in REGS.items()}

    async def start_notify(self, _uuid, cb):
        self.cb = cb

    async def write_gatt_char(self, _uuid, data, response=None):
        data = bytes(data)
        if data[1] == 0x06:
            addr, value = struct.unpack("!HH", data[2:6])
            self.writes.append((addr, value))
            for start, vals in self.regs.items():
                if start <= addr < start + len(vals):
                    vals[addr - start] = value
            await self.cb(None, bytearray(data))  # the unit echoes a write
            return
        assert data[1] == 0x03
        start, count = struct.unpack("!HH", data[2:6])
        block = next((s for s in self.regs if s <= start < s + len(self.regs[s])), None)
        vals = (self.regs[block][start - block:] if block is not None else [])
        vals = (vals + [0] * count)[:count]
        body = bytes([1, 3, 2 * count]) + struct.pack(f"!{count}H", *vals)
        await self.cb(None, bytearray(body + struct.pack("<H", protocol.crc16_modbus(body))))

    async def disconnect(self):
        pass


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(protocol, "HANDSHAKE_WAIT", 0)
    monkeypatch.setattr(dev_mod, "WRITE_CHECK_DELAY", 0)


def test_decode():
    out = decode(REGS)
    assert out["battery_level"] == 25
    assert out["time_remaining"] == 220
    assert out["ac_output_power"] == 1197 and out["ac_input_power"] == 1873
    assert out["battery_power"] == -696
    assert out["ac_input_voltage"] == 234.7 and out["ac_input_current"] == 7.9
    assert out["ac_output_voltage"] == 234.4 and out["grid_frequency"] == 49.9
    assert out["charge_window_lower"] == 20 and out["charge_window_upper"] == 80


def test_unknown_lists_unmapped_only():
    unk = unknown(REGS)
    assert unk["100"] == 993 and unk["103"] == 1 and unk["1301"] == 1868
    assert "102" not in unk and "148" not in unk and "149" not in unk and "1313" not in unk


async def test_user_flow(hass):
    with patch(
        "custom_components.bluetti_local.config_flow.async_discovered_service_info",
        return_value=[INFO, SimpleNamespace(name="Other", address="AA", rssi=-1)],
    ):
        r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
        assert r["type"] is FlowResultType.MENU
        r = await hass.config_entries.flow.async_configure(r["flow_id"], {"next_step_id": "device"})
        assert r["type"] is FlowResultType.FORM
        with patch("custom_components.bluetti_local.async_setup_entry", return_value=True):
            r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_ADDRESS: ADDRESS})
    assert r["type"] is FlowResultType.CREATE_ENTRY
    assert r["title"] == NAME and r["data"] == {CONF_ADDRESS: ADDRESS}


async def test_user_flow_nothing_found(hass):
    with patch(
        "custom_components.bluetti_local.config_flow.async_discovered_service_info",
        return_value=[],
    ):
        r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
        r = await hass.config_entries.flow.async_configure(r["flow_id"], {"next_step_id": "device"})
    assert r["type"] is FlowResultType.ABORT and r["reason"] == "no_devices_found"


async def test_bluetooth_discovery(hass):
    r = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=INFO
    )
    assert r["type"] is FlowResultType.FORM and r["step_id"] == "confirm"
    with patch("custom_components.bluetti_local.async_setup_entry", return_value=True):
        r = await hass.config_entries.flow.async_configure(r["flow_id"], {})
    assert r["type"] is FlowResultType.CREATE_ENTRY


async def _setup(hass, connect):
    entry = MockConfigEntry(domain=DOMAIN, title=NAME, data={CONF_ADDRESS: ADDRESS}, unique_id=ADDRESS)
    entry.add_to_hass(hass)
    with patch(
        "custom_components.bluetti_local.coordinator.bluetooth.async_ble_device_from_address",
        return_value=object(),
    ), patch.object(dev_mod, "establish_connection", connect):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry


async def test_setup_reads_sensors(hass, mock_bluetooth_adapters):
    client = FakeClient()
    entry = await _setup(hass, AsyncMock(return_value=client))
    reg = er.async_get(hass)
    battery = reg.async_get_entity_id("sensor", DOMAIN, f"{ADDRESS}_battery_level")
    assert hass.states.get(battery).state == "25"
    ac_in = reg.async_get_entity_id("sensor", DOMAIN, f"{ADDRESS}_ac_input_power")
    assert hass.states.get(ac_in).state == "1873"
    # Every entity starts enabled
    dc_in = reg.async_get(reg.async_get_entity_id("sensor", DOMAIN, f"{ADDRESS}_dc_input_power"))
    assert dc_in.disabled_by is None
    link = reg.async_get_entity_id("binary_sensor", DOMAIN, f"{ADDRESS}_bluetooth_link")
    assert hass.states.get(link).state == "on"
    await hass.async_block_till_done(wait_background_tasks=True)  # first full scan
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["poll_blocks"]["100"][2] == 25
    assert diag["last_poll"] and diag["last_full_scan"] and "full_scan_refreshing" in diag
    # Remaining time is split by direction: battery power -696 W means charging
    empty = reg.async_get_entity_id("sensor", DOMAIN, f"{ADDRESS}_time_to_empty")
    full = reg.async_get_entity_id("sensor", DOMAIN, f"{ADDRESS}_time_to_full")
    assert hass.states.get(empty).state == "unknown"
    assert float(hass.states.get(full).state) == pytest.approx(220 / 60, abs=0.1)
    assert reg.async_get_entity_id("sensor", DOMAIN, f"{ADDRESS}_time_remaining") is None
    state = reg.async_get_entity_id("sensor", DOMAIN, f"{ADDRESS}_battery_state")
    assert hass.states.get(state).state == "charging"  # register 6009 = 1
    level = hass.states.get(reg.async_get_entity_id("sensor", DOMAIN, f"{ADDRESS}_battery_level"))
    assert level.attributes["icon"] == "mdi:battery-charging-20"
    assert diag["full_scan_done"] is True
    assert diag["mapped"]["battery_power"]["value"] == -696
    assert diag["unknown_registers"]["1301"] == 1868
    assert client.writes == []  # nothing is written on setup or polling
    speed = reg.async_get_entity_id("select", DOMAIN, f"{ADDRESS}_charge_speed")
    assert hass.states.get(speed).state == "silent"
    mode = reg.async_get_entity_id("select", DOMAIN, f"{ADDRESS}_working_mode")
    assert hass.states.get(mode).state == "customised_ups"
    assert reg.async_get_entity_id("sensor", DOMAIN, f"{ADDRESS}_charging_mode") is None  # the select shows it
    await hass.services.async_call(
        "select", "select_option", {"entity_id": speed, "option": "turbo"}, blocking=True
    )
    await hass.async_block_till_done()
    assert client.writes == [(2020, 2)]
    assert hass.states.get(speed).state == "turbo"
    assert (await async_get_config_entry_diagnostics(hass, entry))["last_write"]["ok"] is True

    ac = reg.async_get_entity_id("switch", DOMAIN, f"{ADDRESS}_ac_output")
    assert hass.states.get(ac).state == "on"
    await hass.services.async_call("switch", "turn_off", {"entity_id": ac}, blocking=True)
    await hass.async_block_till_done()
    assert client.writes[-1] == (2011, 0) and hass.states.get(ac).state == "off"

    dc = reg.async_get_entity_id("switch", DOMAIN, f"{ADDRESS}_dc_output")
    assert hass.states.get(dc).state == "off"
    await hass.services.async_call("switch", "turn_on", {"entity_id": dc}, blocking=True)
    assert client.writes[-1] == (2012, 1) and hass.states.get(dc).state == "on"

    wifi = reg.async_get_entity_id("binary_sensor", DOMAIN, f"{ADDRESS}_wifi")
    assert hass.states.get(wifi).state == "on"  # 69 = Wi-Fi on
    assert reg.async_get_entity_id("switch", DOMAIN, f"{ADDRESS}_wifi") is None

    sleep = reg.async_get_entity_id("switch", DOMAIN, f"{ADDRESS}_sleep")
    assert hass.states.get(sleep).state == "off"  # 3 = awake
    await hass.services.async_call("switch", "turn_on", {"entity_id": sleep}, blocking=True)
    assert client.writes[-1] == (2013, 4) and hass.states.get(sleep).state == "on"
    await hass.services.async_call("switch", "turn_off", {"entity_id": sleep}, blocking=True)
    assert client.writes[-1] == (2013, 3) and hass.states.get(sleep).state == "off"

    assert reg.async_get_entity_id("switch", DOMAIN, f"{ADDRESS}_child_lock") is None
    lock = reg.async_get_entity_id("lock", DOMAIN, f"{ADDRESS}_child_lock")
    assert hass.states.get(lock).state == "unlocked"  # 32 = unlocked
    await hass.services.async_call("lock", "lock", {"entity_id": lock}, blocking=True)
    assert client.writes[-1] == (2072, 16) and hass.states.get(lock).state == "locked"
    await hass.services.async_call("lock", "unlock", {"entity_id": lock}, blocking=True)
    assert client.writes[-1] == (2072, 32) and hass.states.get(lock).state == "unlocked"

    lift = reg.async_get_entity_id("switch", DOMAIN, f"{ADDRESS}_power_lifting")
    await hass.services.async_call("switch", "turn_on", {"entity_id": lift}, blocking=True)
    assert client.writes[-1] == (2021, 1) and hass.states.get(lift).state == "on"
    # ECO controls stay unavailable, and never write, until ECO's registers are found
    # ECO controls start turned off until their registers are found
    for domain, key in (("switch", "ac_eco"), ("switch", "dc_eco"), ("number", "ac_eco_watts"), ("number", "ac_eco_hours")):
        eco = reg.async_get_entity_id(domain, DOMAIN, f"{ADDRESS}_{key}")
        assert reg.async_get(eco).disabled_by is er.RegistryEntryDisabler.INTEGRATION
        assert hass.states.get(eco) is None
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_setup_when_unit_refuses(hass, mock_bluetooth_adapters):
    await _setup(hass, AsyncMock(side_effect=TimeoutError()))
    reg = er.async_get(hass)
    battery = reg.async_get_entity_id("sensor", DOMAIN, f"{ADDRESS}_battery_level")
    assert hass.states.get(battery).state == "unavailable"
    link = reg.async_get_entity_id("binary_sensor", DOMAIN, f"{ADDRESS}_bluetooth_link")
    state = hass.states.get(link)
    assert state.state == "off" and "TimeoutError" in state.attributes["last_error"]


async def test_link_held_open_and_reopened():
    client = FakeClient()
    connect = AsyncMock(return_value=client)
    device = dev_mod.EliteDevice(NAME, lambda: object(), connect=connect)
    assert (await device.poll())["battery_level"] == 25
    await device.poll()
    assert connect.call_count == 1  # second poll reused the open link
    device._on_disconnect(client)  # the unit dropped the link
    assert not device.connected
    await device.poll()
    assert connect.call_count == 2


async def test_no_adapter_can_connect():
    device = dev_mod.EliteDevice(NAME, lambda: None, connect=AsyncMock())
    with pytest.raises(protocol.ProtocolError):
        await device.poll()


def test_only_allowed_writes_are_built():
    assert protocol.write_command(2020, 2)[:6] == bytes([1, 6, 0x07, 0xE4, 0, 2])
    for address, value in ((2020, 3), (2011, 2), (2022, 50), (2022, 5), (2023, 59), (2019, 25), (2017, 1), (2014, 1), (2012, 2), (2013, 0), (2072, 1), (2072, 0), (11018, 1), (11018, 0)):
        with pytest.raises(protocol.ProtocolError):
            protocol.write_command(address, value)


async def test_write_rejected_by_unit():
    class Refuses(FakeClient):
        async def write_gatt_char(self, uuid, data, response=None):
            if bytes(data)[1] == 0x06:
                body = bytes([1, 0x86, 2])
                await self.cb(None, bytearray(body + struct.pack("<H", protocol.crc16_modbus(body))))
                return
            await super().write_gatt_char(uuid, data, response)

    device = dev_mod.EliteDevice(NAME, lambda: object(), connect=AsyncMock(return_value=Refuses()))
    with pytest.raises(protocol.ProtocolError, match="exception 2"):
        await device.write(2020, 0)


async def test_encrypted_write_roundtrip():
    key = bytes(range(32))

    class Unit:
        def __init__(self):
            self.link = None

        async def write_gatt_char(self, _uuid, data, response=None):
            plain = protocol.Encryption.decrypt(bytes(data), key, None)
            assert plain[1] == 0x06
            await self.link.on_notify(None, bytearray(protocol.Encryption.encrypt(plain, key, None)))

    unit = Unit()
    link = protocol.Link(unit)
    unit.link = link
    link.encrypted = True
    link.enc.secure_key = key
    await link.write(2020, 0)  # raises if the echo doesn't match


async def test_write_lands_although_link_drops():
    """The proxy drops the link waiting for the write's answer; the write still took."""

    class DropsOnWrite(FakeClient):
        async def write_gatt_char(self, uuid, data, response=None):
            if bytes(data)[1] == 0x06:
                addr, value = struct.unpack("!HH", bytes(data)[2:6])
                self.regs[2010][10] = value
                raise RuntimeError("changed connection status while waiting for write response")
            await super().write_gatt_char(uuid, data, response)

    unit = DropsOnWrite()
    connect = AsyncMock(return_value=unit)
    device = dev_mod.EliteDevice(NAME, lambda: object(), connect=connect)
    await device.write(2020, 2)  # no error: the read-back shows Turbo
    assert connect.call_count == 2


async def test_write_that_didnt_land_is_reported():
    class DropsAndIgnores(FakeClient):
        async def write_gatt_char(self, uuid, data, response=None):
            if bytes(data)[1] == 0x06:
                raise RuntimeError("link dropped")
            await super().write_gatt_char(uuid, data, response)

    device = dev_mod.EliteDevice(NAME, lambda: object(), connect=AsyncMock(return_value=DropsAndIgnores()))
    with pytest.raises(protocol.ProtocolError, match="reads"):
        await device.write(2020, 2)


async def test_ac_output_gets_longer_to_start():
    """The AC output register reads 1 only once the inverter is up, after 10 s."""

    class SlowInverter(FakeClient):
        reads_left = None

        async def write_gatt_char(self, uuid, data, response=None):
            data = bytes(data)
            if data[1] == 0x06:
                addr, value = struct.unpack("!HH", data[2:6])
                self.writes.append((addr, value))
                self.reads_left = 15  # echo now, apply after 15 reads
                await self.cb(None, bytearray(data))
                return
            if self.reads_left is not None:
                self.reads_left -= 1
                if self.reads_left == 0:
                    self.regs[2010][1] = 1
            await super().write_gatt_char(uuid, data, response)

    client = SlowInverter()
    client.regs[2010][1] = 0
    device = dev_mod.EliteDevice(NAME, lambda: object(), connect=AsyncMock(return_value=client))
    await device.write(2011, 1)
    assert device.last_write["ok"] is True and device.last_write["read_back"] == [1]

    # Other settings keep the shorter check
    never = SlowNever()
    with pytest.raises(protocol.ProtocolError, match="still reads"):
        await dev_mod.EliteDevice(
            NAME, lambda: object(), connect=AsyncMock(return_value=never)
        ).write(2020, 2)
    assert never.reads == dev_mod.WRITE_CHECKS


class SlowNever(FakeClient):
    """Echoes writes but never applies them."""

    reads = 0

    async def write_gatt_char(self, uuid, data, response=None):
        data = bytes(data)
        if data[1] == 0x06:
            await self.cb(None, bytearray(data))
            return
        self.reads += 1
        await super().write_gatt_char(uuid, data, response)


async def test_poll_reconnects_once_when_link_drops():
    class DropsOnce(FakeClient):
        dropped = False

        async def write_gatt_char(self, uuid, data, response=None):
            if not DropsOnce.dropped:
                DropsOnce.dropped = True
                raise RuntimeError("link dropped")
            await super().write_gatt_char(uuid, data, response)

    connect = AsyncMock(side_effect=lambda *a, **k: DropsOnce())
    device = dev_mod.EliteDevice(NAME, lambda: object(), connect=connect)
    assert (await device.poll())["battery_level"] == 25
    assert connect.call_count == 2


def test_write_without_response_when_allowed():
    char = SimpleNamespace(properties=["write", "write-without-response"])
    client = SimpleNamespace(services=SimpleNamespace(get_characteristic=lambda _u: char))
    assert protocol.write_with_response(client) is False
    char.properties = ["write"]
    assert protocol.write_with_response(client) is None


async def test_earlier_disabled_entities_turned_back_on(hass, mock_bluetooth_adapters):
    reg = er.async_get(hass)
    entry = MockConfigEntry(domain=DOMAIN, unique_id=ADDRESS, data={CONF_ADDRESS: ADDRESS}, title=NAME)
    entry.add_to_hass(hass)
    old = reg.async_get_or_create(
        "sensor", DOMAIN, f"{ADDRESS}_dc_input_power", config_entry=entry,
        disabled_by=er.RegistryEntryDisabler.INTEGRATION,
    )
    dup = reg.async_get_or_create("sensor", DOMAIN, f"{ADDRESS}_charging_mode", config_entry=entry)
    mine = reg.async_get_or_create(
        "sensor", DOMAIN, f"{ADDRESS}_battery_health", config_entry=entry,
        disabled_by=er.RegistryEntryDisabler.USER,
    )
    client = FakeClient()
    with patch.object(dev_mod, "establish_connection", AsyncMock(return_value=client)), patch(
        "custom_components.bluetti_local.coordinator.bluetooth.async_ble_device_from_address",
        return_value=object(),
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert reg.async_get(old.entity_id).disabled_by is None
    assert reg.async_get(dup.entity_id) is None  # duplicate of the Charge speed select
    assert reg.async_get(mine.entity_id).disabled_by is er.RegistryEntryDisabler.USER


async def test_setting_applied_late_is_accepted():
    class Late(FakeClient):
        pending = None
        reads = 0

        async def write_gatt_char(self, uuid, data, response=None):
            data = bytes(data)
            if data[1] == 0x06:
                assert response is True  # setting writes ask for a write response
                self.pending = struct.unpack("!HH", data[2:6])
                await self.cb(None, bytearray(data))
                return
            self.reads += 1
            if self.pending and self.reads > 3:  # the unit applies it a few reads later
                addr, value = self.pending
                self.regs[2010][addr - 2010] = value
            await super().write_gatt_char(uuid, data, response)

    device = dev_mod.EliteDevice(NAME, lambda: object(), connect=AsyncMock(return_value=Late()))
    await device.write(2020, 2)
    assert device.last_write["ok"] is True


async def test_switch_shows_read_back_not_request(hass, mock_bluetooth_adapters):
    class Reverts(FakeClient):
        async def write_gatt_char(self, uuid, data, response=None):
            if bytes(data)[1] == 0x06:
                await self.cb(None, bytearray(bytes(data)))  # echoes, but keeps the old value
                return
            await super().write_gatt_char(uuid, data, response)

    entry = await _setup(hass, AsyncMock(return_value=Reverts()))
    reg = er.async_get(hass)
    lift = reg.async_get_entity_id("switch", DOMAIN, f"{ADDRESS}_power_lifting")
    assert hass.states.get(lift).state == "off"
    with pytest.raises(Exception, match="still reads"):
        await hass.services.async_call("switch", "turn_on", {"entity_id": lift}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(lift).state == "off"
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["last_write"] == {
        "address": 2021, "value": 1, "read_back": [0], "ok": False, "reconnected": False,
    }
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_no_regular_full_readout(hass, mock_bluetooth_adapters):
    """The full readout runs once at start-up and on diagnostics downloads only."""
    from datetime import timedelta

    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    entry = await _setup(hass, AsyncMock(return_value=FakeClient()))
    await hass.async_block_till_done(wait_background_tasks=True)
    device = entry.runtime_data.device
    first = device.last_scan
    device.scan[100] = [0]
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=16))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert device.scan[100] == [0] and device.scan_count == 1 and first
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_stalled_proxy_doesnt_freeze_polling(monkeypatch):
    """A write to the unit that never returns must not hold the link forever."""
    import asyncio

    monkeypatch.setattr(protocol, "SEND_TIMEOUT", 0.05)

    class Stalls(FakeClient):
        stall = False

        async def write_gatt_char(self, uuid, data, response=None):
            if Stalls.stall:
                await asyncio.sleep(3600)
            await super().write_gatt_char(uuid, data, response)

    connect = AsyncMock(side_effect=lambda *a, **k: Stalls())
    device = dev_mod.EliteDevice(NAME, lambda: object(), connect=connect)
    await device.poll()
    Stalls.stall = True
    with pytest.raises(Exception):
        await device.poll()
    Stalls.stall = False
    assert (await device.poll())["battery_level"] == 25


async def test_scan_reads_refused_blocks_one_by_one(monkeypatch):
    """A block with one missing register is refused whole; its others are still read."""
    monkeypatch.setattr(protocol, "READ_TIMEOUT", 0.01)

    class Picky(FakeClient):
        missing = {2095}
        silent_from = 2120  # nothing answers from here on in this range

        async def write_gatt_char(self, uuid, data, response=None):
            data = bytes(data)
            if data[1] == 0x03:
                start, count = struct.unpack("!HH", data[2:6])
                if 2090 <= start < 2200:
                    if start >= self.silent_from:
                        return  # no reply at all
                    if any(a in self.missing for a in range(start, start + count)):
                        body = bytes([1, 0x83, 2])
                        await self.cb(None, bytearray(body + struct.pack("<H", protocol.crc16_modbus(body))))
                        return
                    vals = [a - 2000 for a in range(start, start + count)]
                    body = bytes([1, 3, 2 * count]) + struct.pack(f"!{count}H", *vals)
                    await self.cb(None, bytearray(body + struct.pack("<H", protocol.crc16_modbus(body))))
                    return
            await super().write_gatt_char(uuid, data, response)

    unit = Picky()
    device = dev_mod.EliteDevice(NAME, lambda: object(), connect=AsyncMock(return_value=unit))
    await device.poll()
    await device.full_scan()
    assert 2090 in device.scan_refused
    assert device.scan[2096] == [96] and 2095 not in device.scan  # read one by one
    assert device.scan[2100][0] == 100  # range goes on after a refused block
    assert 2120 in device.scan_refused and 2130 not in device.scan_refused  # stops when silent
    assert device.scan[6000]  # later ranges still read


async def test_sweep_finds_answering_hundreds(monkeypatch):
    monkeypatch.setattr(protocol, "READ_TIMEOUT", 0.01)

    class Sparse(FakeClient):
        """Answers only 100-199 and 4000-4019; silent everywhere else."""

        async def write_gatt_char(self, uuid, data, response=None):
            data = bytes(data)
            if data[1] == 0x03:
                start, count = struct.unpack("!HH", data[2:6])
                if not (100 <= start < 200 or 4000 <= start < 4020):
                    return
                vals = [start + i for i in range(count)]
                body = bytes([1, 3, 2 * count]) + struct.pack(f"!{count}H", *vals)
                await self.cb(None, bytearray(body + struct.pack("<H", protocol.crc16_modbus(body))))
                return
            await super().write_gatt_char(uuid, data, response)

    device = dev_mod.EliteDevice(NAME, lambda: object(), connect=AsyncMock(return_value=Sparse()))
    await device.poll()
    await device.run_sweep(end=5000)
    assert device.sweep_status.startswith("finished")
    assert device.sweep[4000] == list(range(4000, 4010)) and 4010 in device.sweep
    assert 4020 not in device.sweep and 190 in device.sweep
    assert not any(200 <= a < 4000 for a in device.sweep)


async def test_ac_current_zero_without_mains(hass, mock_bluetooth_adapters):
    client = FakeClient()
    client.regs[1300][14] = 0  # AC input voltage 0
    client.regs[1300][15] = 5  # idle current reading
    await _setup(hass, AsyncMock(return_value=client))
    reg = er.async_get(hass)
    cur = reg.async_get_entity_id("sensor", DOMAIN, f"{ADDRESS}_ac_input_current")
    assert float(hass.states.get(cur).state) == 0.0
    btn = reg.async_get_entity_id("button", DOMAIN, f"{ADDRESS}_find_registers")
    assert hass.states.get(btn).attributes["sweep"] == "not run"


async def test_sweep_results_survive_a_reload(hass, mock_bluetooth_adapters, monkeypatch):
    monkeypatch.setattr(dev_mod, "SWEEP_END", 300)
    entry = await _setup(hass, AsyncMock(return_value=FakeClient()))
    coordinator = entry.runtime_data
    coordinator.start_sweep()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert coordinator.device.sweep_status.startswith("finished")
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    device = entry.runtime_data.device
    assert device.sweep_status.startswith("finished") and 100 in device.sweep
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert "100" in diag["register_sweep_blocks"]
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_battery_health_turned_off_once(hass, mock_bluetooth_adapters):
    reg = er.async_get(hass)
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=ADDRESS, data={CONF_ADDRESS: ADDRESS}, title=NAME,
        version=1, minor_version=1,
    )
    entry.add_to_hass(hass)
    health = reg.async_get_or_create("sensor", DOMAIN, f"{ADDRESS}_battery_health", config_entry=entry)
    eco = reg.async_get_or_create("switch", DOMAIN, f"{ADDRESS}_ac_eco", config_entry=entry)
    client = FakeClient()
    with patch.object(dev_mod, "establish_connection", AsyncMock(return_value=client)), patch(
        "custom_components.bluetti_local.coordinator.bluetooth.async_ble_device_from_address",
        return_value=object(),
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert reg.async_get(health.entity_id).disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert reg.async_get(eco.entity_id).disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert entry.minor_version == 3
    assert await hass.config_entries.async_unload(entry.entry_id)



async def test_working_mode_select_writes_mapped_modes(hass, mock_bluetooth_adapters):
    client = FakeClient()
    await _setup(hass, AsyncMock(return_value=client))
    reg = er.async_get(hass)
    mode = reg.async_get_entity_id("select", DOMAIN, f"{ADDRESS}_working_mode")
    for option, value in (("pv_priority_ups", 2), ("time_control_ups", 5), ("standard_ups", 4), ("customised_ups", 1)):
        await hass.services.async_call(
            "select", "select_option", {"entity_id": mode, "option": option}, blocking=True
        )
        assert client.writes[-1] == (2005, value) and hass.states.get(mode).state == option
    assert reg.async_get_entity_id("sensor", DOMAIN, f"{ADDRESS}_working_mode") is None


async def test_charge_upper_limit_number(hass, mock_bluetooth_adapters):
    client = FakeClient()
    await _setup(hass, AsyncMock(return_value=client))
    reg = er.async_get(hass)
    upper = reg.async_get_entity_id("number", DOMAIN, f"{ADDRESS}_charge_window_upper")
    assert float(hass.states.get(upper).state) == 80
    await hass.services.async_call(
        "number", "set_value", {"entity_id": upper, "value": 90}, blocking=True
    )
    assert client.writes[-1] == (2023, 90) and float(hass.states.get(upper).state) == 90
    with pytest.raises(Exception):
        await hass.services.async_call(
            "number", "set_value", {"entity_id": upper, "value": 50}, blocking=True
        )
    assert client.writes[-1] == (2023, 90)
    assert reg.async_get_entity_id("sensor", DOMAIN, f"{ADDRESS}_charge_window_upper") is None
    assert reg.async_get_entity_id("sensor", DOMAIN, f"{ADDRESS}_charge_window_lower") is None
    lower = reg.async_get_entity_id("number", DOMAIN, f"{ADDRESS}_charge_window_lower")
    assert float(hass.states.get(lower).state) == 20
    await hass.services.async_call(
        "number", "set_value", {"entity_id": lower, "value": 15}, blocking=True
    )
    assert client.writes[-1] == (2022, 15) and float(hass.states.get(lower).state) == 15
    with pytest.raises(Exception):
        await hass.services.async_call(
            "number", "set_value", {"entity_id": lower, "value": 60}, blocking=True
        )
    assert client.writes[-1] == (2022, 15)


async def test_backoff_and_restart_of_last_proxy(hass, mock_bluetooth_adapters):
    """After repeated failures it polls less often, and after 10 minutes down it
    presses the restart button of the proxy it last connected through."""
    from datetime import timedelta

    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_mock_service

    client = FakeClient()
    client._connected_scanner = SimpleNamespace(source="8C:FD:49:15:A0:4A", name="nano-c6")
    entry = MockConfigEntry(
        domain=DOMAIN, title=NAME, data={CONF_ADDRESS: ADDRESS}, unique_id=ADDRESS,
        version=1, minor_version=3,
        options={"proxy_restart_buttons": {"8C:FD:49:15:A0:4A": "button.nano_c6_restart"}},
    )
    entry.add_to_hass(hass)
    with patch(
        "custom_components.bluetti_local.coordinator.bluetooth.async_ble_device_from_address",
        return_value=object(),
    ), patch.object(dev_mod, "establish_connection", AsyncMock(return_value=client)):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    coordinator = entry.runtime_data
    assert coordinator.device.last_proxy == {"source": "8C:FD:49:15:A0:4A", "name": "nano-c6"}
    # Our button platform loads HA's button service, so replace it after setup.
    presses = async_mock_service(hass, "button", "press")

    await coordinator.device.disconnect()
    failing = AsyncMock(side_effect=TimeoutError("no answer"))
    with patch(
        "custom_components.bluetti_local.coordinator.bluetooth.async_ble_device_from_address",
        return_value=object(),
    ), patch.object(dev_mod, "establish_connection", failing):
        for _ in range(4):
            await coordinator.async_refresh()
        assert coordinator.failures == 4
        assert coordinator.update_interval == timedelta(seconds=60)
        assert presses == []  # not down for 10 minutes yet
        coordinator.down_since = dt_util.utcnow() - timedelta(minutes=11)
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert [c.data["entity_id"] for c in presses] == ["button.nano_c6_restart"]
        await coordinator.async_refresh()  # not again within 30 minutes
        await hass.async_block_till_done()
        assert len(presses) == 1

    with patch(
        "custom_components.bluetti_local.coordinator.bluetooth.async_ble_device_from_address",
        return_value=object(),
    ), patch.object(dev_mod, "establish_connection", AsyncMock(return_value=FakeClient())):
        await coordinator.async_refresh()
    assert coordinator.failures == 0 and coordinator.down_since is None
    assert coordinator.update_interval == timedelta(seconds=15)
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["last_proxy_restart"]["button"] == "button.nano_c6_restart"
    assert "connection_paths" in diag
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_options_flow_saves_restart_buttons(hass, mock_bluetooth_adapters):
    from homeassistant.components.bluetooth import BaseHaRemoteScanner

    class Proxy(BaseHaRemoteScanner):
        def __init__(self, name, source):
            self.name, self.source, self.connectable = name, source, True

    scanner = Proxy("nano-c6", "8C:FD:49:15:A0:4A")
    named = Proxy("garage-proxy (44:17:93:E9:B8:7E)", "44:17:93:E9:B8:7E")
    local = SimpleNamespace(name="hci0", source="AA:BB:CC:DD:EE:FF", connectable=True)
    entry = await _setup(hass, AsyncMock(return_value=FakeClient()))
    with patch(
        "custom_components.bluetti_local.config_flow.async_current_scanners",
        return_value=[scanner, named, local],
    ):
        result = await hass.config_entries.options.async_init(entry.entry_id)
        assert result["type"] is FlowResultType.FORM
        assert [str(k) for k in result["data_schema"].schema] == [
            "nano-c6 (8C:FD:49:15:A0:4A)",
            "garage-proxy (44:17:93:E9:B8:7E)",
        ]
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"nano-c6 (8C:FD:49:15:A0:4A)": "button.nano_c6_restart"}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["proxy_restart_buttons"] == {"8C:FD:49:15:A0:4A": "button.nano_c6_restart"}
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_hung_poll_counts_as_failed(hass, mock_bluetooth_adapters, monkeypatch):
    """A connection that never finishes still counts as a failed poll."""
    import asyncio

    from custom_components.bluetti_local import coordinator as coord_mod

    monkeypatch.setattr(coord_mod, "POLL_TIMEOUT_SECONDS", 0.05)

    async def hangs(*_a, **_k):
        await asyncio.sleep(3600)

    entry = await _setup(hass, hangs)
    coordinator = entry.runtime_data
    await hass.async_block_till_done(wait_background_tasks=True)
    assert coordinator.down_since is not None  # down from start-up
    assert coordinator.failures == 1
    assert "no answer within" in str(coordinator.last_exception)
    assert coordinator.poll_started is None
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_failed_connect_isnt_doubled():
    connect = AsyncMock(side_effect=TimeoutError())
    device = dev_mod.EliteDevice(NAME, lambda: object(), connect=connect)
    with pytest.raises(TimeoutError):
        await device.poll()
    assert connect.call_count == 1


async def test_restart_button_found_and_used_without_a_connection(hass, mock_bluetooth_adapters):
    """Each proxy's own restart button is found from its device. With no connection
    since start-up, the proxy that hears the unit best is restarted."""
    from datetime import timedelta

    from homeassistant.helpers import device_registry as dr
    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_mock_service

    esp_entry = MockConfigEntry(domain="esphome", title="nano-c6")
    esp_entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=esp_entry.entry_id, identifiers={("esphome", "nano-c6")}
    )
    er.async_get(hass).async_get_or_create(
        "button", "esphome", "nano-c6-restart", device_id=device.id,
        original_device_class="restart", suggested_object_id="nano_c6_restart",
    )
    er.async_get(hass).async_get_or_create(
        "button", "esphome", "nano-c6-other", device_id=device.id,
        suggested_object_id="nano_c6_other",
    )
    MockConfigEntry(
        domain="bluetooth", unique_id="8C:FD:49:15:A0:4A",
        data={"source": "8C:FD:49:15:A0:4A", "source_device_id": device.id},
    ).add_to_hass(hass)

    entry = await _setup(hass, AsyncMock(side_effect=TimeoutError()))
    coordinator = entry.runtime_data
    assert coordinator.restart_buttons() == {"8C:FD:49:15:A0:4A": "button.nano_c6_restart"}
    presses = async_mock_service(hass, "button", "press")
    coordinator.down_since = dt_util.utcnow() - timedelta(minutes=11)
    paths = [{"name": "nano-c6", "source": "8C:FD:49:15:A0:4A", "rssi": -37, "failures": 8}]
    with patch.object(coordinator, "connection_paths", return_value=paths), patch(
        "custom_components.bluetti_local.coordinator.bluetooth.async_ble_device_from_address",
        return_value=object(),
    ), patch.object(dev_mod, "establish_connection", AsyncMock(side_effect=TimeoutError())):
        await coordinator.async_refresh()
        await hass.async_block_till_done()
    assert [c.data["entity_id"] for c in presses] == ["button.nano_c6_restart"]
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["restart_buttons_found_automatically"] == {"8C:FD:49:15:A0:4A": "button.nano_c6_restart"}
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_sleep_reads_zero_as_awake(hass, mock_bluetooth_adapters):
    """The unit reports 0 as well as 3 while awake; only 4 means asleep."""
    client = FakeClient()
    client.regs[2010][3] = 0
    entry = await _setup(hass, AsyncMock(return_value=client))
    sleep = er.async_get(hass).async_get_entity_id("switch", DOMAIN, f"{ADDRESS}_sleep")
    assert hass.states.get(sleep).state == "off"
    await hass.services.async_call("switch", "turn_on", {"entity_id": sleep}, blocking=True)
    assert client.writes[-1] == (2013, 4)
    assert hass.states.get(sleep).state == "on"
    await hass.services.async_call("switch", "turn_off", {"entity_id": sleep}, blocking=True)
    assert client.writes[-1] == (2013, 3)
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_busy_unit_restarts_last_proxy_and_reload_keeps_timer(hass, mock_bluetooth_adapters):
    """Connected, then the unit stops accepting connections (still advertising).
    After 10 minutes the last proxy is restarted, and a reload keeps the down
    time and the restart record."""
    from datetime import timedelta

    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_mock_service

    client = FakeClient()
    client._connected_scanner = SimpleNamespace(source="8C:FD:49:15:A0:4A", name="nano-c6")
    entry = MockConfigEntry(
        domain=DOMAIN, title=NAME, data={CONF_ADDRESS: ADDRESS}, unique_id=ADDRESS,
        version=1, minor_version=3,
        options={"proxy_restart_buttons": {"8C:FD:49:15:A0:4A": "button.nano_c6_restart"}},
    )
    entry.add_to_hass(hass)
    with patch(
        "custom_components.bluetti_local.coordinator.bluetooth.async_ble_device_from_address",
        return_value=object(),
    ), patch.object(dev_mod, "establish_connection", AsyncMock(return_value=client)):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    coordinator = entry.runtime_data
    assert coordinator.down_since is None
    presses = async_mock_service(hass, "button", "press")
    await coordinator.device.disconnect()

    def busy(_hass, _address, connectable=True):
        return None if connectable else object()  # heard, but not connectable

    with patch(
        "custom_components.bluetti_local.coordinator.bluetooth.async_ble_device_from_address",
        side_effect=busy,
    ):
        await coordinator.async_refresh()
        assert "busy" in str(coordinator.last_exception)
        went_down = coordinator.down_since
        assert went_down is not None
        coordinator.down_since = went_down = dt_util.utcnow() - timedelta(minutes=11)
        await coordinator.async_refresh()
        await hass.async_block_till_done()
    assert [c.data["entity_id"] for c in presses] == ["button.nano_c6_restart"]

    with patch(
        "custom_components.bluetti_local.coordinator.bluetooth.async_ble_device_from_address",
        side_effect=busy,
    ):
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
    coordinator = entry.runtime_data
    assert coordinator.down_since == went_down
    assert coordinator.last_restart["button"] == "button.nano_c6_restart"
    assert coordinator.device.last_proxy["source"] == "8C:FD:49:15:A0:4A"
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_unit_not_heard_at_all():
    device = dev_mod.EliteDevice(NAME, lambda: None, heard=lambda: False)
    with pytest.raises(protocol.ProtocolError, match="can hear it"):
        await device.poll()
