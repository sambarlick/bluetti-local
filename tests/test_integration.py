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
    2010: [0, 1, 0, 0, 0, 4, 5, 0, 4, 10, 1, 0, 20, 80],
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
    # Unconfirmed fields start disabled
    dc_in = reg.async_get(reg.async_get_entity_id("sensor", DOMAIN, f"{ADDRESS}_dc_input_power"))
    assert dc_in.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    link = reg.async_get_entity_id("binary_sensor", DOMAIN, f"{ADDRESS}_bluetooth_link")
    assert hass.states.get(link).state == "on"
    await hass.async_block_till_done(wait_background_tasks=True)  # first full scan
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["raw_blocks"]["100"][2] == 25
    assert diag["full_scan_done"] is True
    assert diag["mapped"]["battery_power"]["value"] == -696
    assert diag["unknown_registers"]["1301"] == 1868
    assert client.writes == []  # nothing is written on setup or polling
    speed = reg.async_get_entity_id("select", DOMAIN, f"{ADDRESS}_charge_speed")
    assert hass.states.get(speed).state == "silent"
    assert hass.states.get(reg.async_get_entity_id("sensor", DOMAIN, f"{ADDRESS}_charging_mode")).state == "silent"
    await hass.services.async_call(
        "select", "select_option", {"entity_id": speed, "option": "turbo"}, blocking=True
    )
    await hass.async_block_till_done()
    assert client.writes == [(2020, 2)]
    assert hass.states.get(speed).state == "turbo"

    ac = reg.async_get_entity_id("switch", DOMAIN, f"{ADDRESS}_ac_output")
    assert hass.states.get(ac).state == "on"
    await hass.services.async_call("switch", "turn_off", {"entity_id": ac}, blocking=True)
    await hass.async_block_till_done()
    assert client.writes[-1] == (2011, 0) and hass.states.get(ac).state == "off"

    watts = reg.async_get_entity_id("number", DOMAIN, f"{ADDRESS}_ac_eco_watts")
    assert hass.states.get(watts).state == "10"
    await hass.services.async_call("number", "set_value", {"entity_id": watts, "value": 25}, blocking=True)
    assert client.writes[-1] == (2019, 25)
    with pytest.raises(Exception):  # outside the allowed range: never sent
        await hass.services.async_call("number", "set_value", {"entity_id": watts, "value": 60}, blocking=True)
    assert client.writes[-1] == (2019, 25)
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
    for address, value in ((2020, 3), (2011, 2), (2022, 20), (2019, 41), (2012, 0)):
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
