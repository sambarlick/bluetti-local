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
from custom_components.bluetti_local.registers import decode

ADDRESS = "1C:DB:D4:54:95:4E"
NAME = "EL3002606110240670"
INFO = SimpleNamespace(name=NAME, address=ADDRESS, rssi=-21, source="nano-c6")

# Values from the Elite 300 dump of 23 Dec 2026
REGS = {
    100: [978, 4, 24, 0, 8718, 8718, 0, 1, 1, 0],
    140: [3, 0, 0, 0, 0, 0, 0, 0, 0, 0],
    1300: [499] + [0] * 13 + [2406] + [0] * 5,
    1510: [0, 2400],
    2020: [1, 0, 20, 80],
    6000: [0, 0, 0, 978, 5, 24, 100, 68, 34, 0],
}


class FakeClient:
    """Unencrypted unit answering reads from REGS."""

    def __init__(self):
        self.cb = None

    async def start_notify(self, _uuid, cb):
        self.cb = cb

    async def write_gatt_char(self, _uuid, data):
        assert data[1] == 0x03
        start, count = struct.unpack("!HH", bytes(data[2:6]))
        vals = REGS.get(start, [0] * count)[:count]
        body = bytes([1, 3, 2 * count]) + struct.pack(f"!{count}H", *vals)
        await self.cb(None, bytearray(body + struct.pack("<H", protocol.crc16_modbus(body))))

    async def disconnect(self):
        pass


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(protocol, "HANDSHAKE_WAIT", 0)


def test_decode():
    out = decode(REGS)
    assert out["battery_level"] == 24
    assert out["ac_input_voltage"] == 240.6
    assert out["grid_frequency"] == 49.9
    assert out["charge_window_lower"] == 20 and out["charge_window_upper"] == 80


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
    assert hass.states.get(battery).state == "24"
    # Unconfirmed fields start disabled
    ac_v = reg.async_get(reg.async_get_entity_id("sensor", DOMAIN, f"{ADDRESS}_ac_input_voltage"))
    assert ac_v.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    link = reg.async_get_entity_id("binary_sensor", DOMAIN, f"{ADDRESS}_bluetooth_link")
    assert hass.states.get(link).state == "on"
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["raw_blocks"]["100"][2] == 24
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
    assert (await device.poll())["battery_level"] == 24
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
